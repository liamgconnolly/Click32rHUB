// LG webOS client. One manager task owns both sockets (create, tear down, back off); the socket tasks only
// parse what the TV sends and set event bits; callers on any task send through lgtv_* under s_lock.
#include "lgtv.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_websocket_client.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "nvs.h"
#include "lgtv_proto.h"

static const char *TAG = "lgtv";
#define NVS_NS        "lgtv"
#define TV_PORT       3001
#define RX_MAX        6144      // bigger frames (the app list) are scanned in chunks, never buffered
#define PENDING_MAX   8
#define REQ_TIMEOUT_US 10000000 // 10 s
#define REG_TIMEOUT_US 60000000 // time to answer the pairing prompt
#define BACKOFF_MAX_MS 8000     // keeps a reconnect after a TV restart within 15 s (L4)

#define EV_NET        BIT0 // level: Wi-Fi has an IP
#define EV_NET_DOWN   BIT1
#define EV_MAIN_DEAD  BIT2
#define EV_REGISTERED BIT3
#define EV_PTR_PATH   BIT4
#define EV_PTR_DEAD   BIT5
#define EV_RESTART    BIT6
#define EV_WAKE       BIT7

enum { K_PLAIN, K_LIST };
typedef struct {
  int id, kind;
  int64_t t0;
  char uri[64];
} pending_t;

static char s_ip[40], s_key[72], s_macs[LGTV_MACS_LEN], s_ptr_path[192];
static char s_power[24] = "unknown", s_processing[40];
static volatile int s_volume = -1, s_muted = -1;
static volatile bool s_registered, s_ptr_up, s_prompted, s_pair_blocked;
static esp_websocket_client_handle_t s_main, s_ptr;
static SemaphoreHandle_t s_lock; // s_main/s_ptr handles vs teardown by the manager
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED; // pending table
static EventGroupHandle_t s_ev;
static pending_t s_pend[PENDING_MAX];
static int s_next_id = 1;
static int64_t s_ptr_retry_at;

// Receive assembly, used only by the main socket task
static char s_rx[RX_MAX + 1];
static int s_rx_len;
static bool s_rx_scan;
static lgtv_scan_t s_scan;
static int s_items;

static int64_t now_us(void) { return esp_timer_get_time(); }

static void nvs_load(const char *key, char *buf, size_t n) {
  nvs_handle_t h;
  buf[0] = '\0';
  if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) return;
  if (nvs_get_str(h, key, buf, &n) != ESP_OK) buf[0] = '\0';
  nvs_close(h);
}

static void nvs_save(const char *key, const char *val) { // val NULL or "" erases
  nvs_handle_t h;
  if (nvs_open(NVS_NS, NVS_READWRITE, &h) != ESP_OK) return;
  if (val && val[0]) nvs_set_str(h, key, val);
  else nvs_erase_key(h, key);
  nvs_commit(h);
  nvs_close(h);
}

static void log_heap(const char *when) {
  printf("heap %s: free=%u min=%u largest=%u\n", when, (unsigned) esp_get_free_heap_size(),
         (unsigned) esp_get_minimum_free_heap_size(), (unsigned) heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
}

// ---- pending requests ----

static pending_t *pend_take(int id) { // caller holds s_mux
  for (int i = 0; i < PENDING_MAX; i++) {
    if (s_pend[i].id == id) return &s_pend[i];
  }
  return NULL;
}

// Removes the entry; returns false if the id was not pending
static bool pend_finish(int id, pending_t *out) {
  taskENTER_CRITICAL(&s_mux);
  pending_t *p = id > 0 ? pend_take(id) : NULL;
  if (p) { *out = *p; p->id = 0; }
  taskEXIT_CRITICAL(&s_mux);
  return p != NULL;
}

static void pend_sweep(bool all) {
  int64_t t = now_us();
  for (int i = 0; i < PENDING_MAX; i++) {
    pending_t p = {0};
    taskENTER_CRITICAL(&s_mux);
    if (s_pend[i].id && (all || t - s_pend[i].t0 > REQ_TIMEOUT_US)) { p = s_pend[i]; s_pend[i].id = 0; }
    taskEXIT_CRITICAL(&s_mux);
    if (p.id) printf("rsp id=%d uri=%s type=%s rtt_ms=%lld\n", p.id, p.uri, all ? "dropped" : "timeout",
                     (t - p.t0) / 1000);
  }
}

// ---- sending ----

static bool main_send(const char *txt) {
  bool ok = false;
  xSemaphoreTake(s_lock, portMAX_DELAY);
  if (s_main && esp_websocket_client_is_connected(s_main)) {
    ok = esp_websocket_client_send_text(s_main, txt, strlen(txt), pdMS_TO_TICKS(1000)) >= 0;
  }
  xSemaphoreGive(s_lock);
  return ok;
}

// Fixed-text requests from the socket tasks and the manager (no user strings, so no escaping needed)
static void send_fixed(esp_websocket_client_handle_t c, const char *id, const char *type, const char *uri) {
  char buf[160];
  int n = snprintf(buf, sizeof buf, "{\"id\":\"%s\",\"type\":\"%s\",\"uri\":\"%s\"}", id, type, uri);
  if (c) esp_websocket_client_send_text(c, buf, n, pdMS_TO_TICKS(1000));
  else main_send(buf);
}

// Takes ownership of payload. Records the time first, so rtt covers press to reply.
static int send_req(int kind, const char *uri, cJSON *payload) {
  int64_t t0 = now_us();
  if (!s_registered) {
    printf("req uri=%s FAILED: TV not connected\n", uri);
    cJSON_Delete(payload);
    return -1;
  }
  int id = -1;
  taskENTER_CRITICAL(&s_mux);
  pending_t *p = pend_take(0);
  if (p) {
    id = p->id = s_next_id++;
    p->kind = kind;
    p->t0 = t0;
    snprintf(p->uri, sizeof p->uri, "%s", uri);
  }
  taskEXIT_CRITICAL(&s_mux);
  if (id < 0) {
    printf("req uri=%s FAILED: %d requests already waiting\n", uri, PENDING_MAX);
    cJSON_Delete(payload);
    return -1;
  }
  cJSON *root = cJSON_CreateObject();
  char ids[12];
  snprintf(ids, sizeof ids, "%d", id);
  cJSON_AddStringToObject(root, "id", ids);
  cJSON_AddStringToObject(root, "type", "request");
  cJSON_AddStringToObject(root, "uri", uri);
  cJSON_AddItemToObject(root, "payload", payload ? payload : cJSON_CreateObject());
  char *txt = cJSON_PrintUnformatted(root);
  cJSON_Delete(root);
  bool ok = txt && main_send(txt);
  free(txt);
  if (!ok) {
    pending_t gone;
    pend_finish(id, &gone);
    printf("req id=%d uri=%s FAILED: send error\n", id, uri);
    return -1;
  }
  printf("req id=%d uri=%s\n", id, uri);
  return id;
}

static bool ptr_send(const char *frame, int len, const char *what) {
  int64_t t0 = now_us();
  bool ok = false;
  if (len > 0) {
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (s_ptr && s_ptr_up) ok = esp_websocket_client_send_text(s_ptr, frame, len, pdMS_TO_TICKS(1000)) == len;
    xSemaphoreGive(s_lock);
  }
  printf("ptr %s %s send_ms=%lld\n", what, ok ? "sent" : (len > 0 ? "FAILED: pointer not connected" : "FAILED: bad name"),
         (now_us() - t0) / 1000);
  return ok;
}

// ---- receiving ----

static void print_item(const char *id, const char *name, void *ctx) {
  (void) ctx;
  printf("  %-40s %s\n", id, name);
  s_items++;
}

static const char *str_of(cJSON *o, const char *k) {
  const char *s = cJSON_GetStringValue(cJSON_GetObjectItem(o, k));
  return s ? s : "";
}

static void on_registered(esp_websocket_client_handle_t c, cJSON *payload) {
  const char *key = str_of(payload, "client-key");
  if (key[0] && strcmp(key, s_key)) {
    snprintf(s_key, sizeof s_key, "%s", key);
    nvs_save("key", s_key);
    printf("paired: client key stored\n");
  }
  s_prompted = false;
  s_registered = true;
  printf("registered\n");
  send_fixed(c, "sub_power", "subscribe", "ssap://com.webos.service.tvpower/power/getPowerState");
  send_fixed(c, "sub_vol", "subscribe", "ssap://audio/getVolume");
  send_fixed(c, "ptr", "request", "ssap://com.webos.service.networkinput/getPointerInputSocket");
  // The TV reports its Wi-Fi and its wired MAC; only the live one wakes it, so both are kept
  if (!strchr(s_macs, ',')) send_fixed(c, "macs", "request", "ssap://com.webos.service.connectionmanager/getinfo");
  xEventGroupSetBits(s_ev, EV_REGISTERED);
}

static void handle_msg(esp_websocket_client_handle_t c, const char *text) {
  cJSON *j = cJSON_Parse(text);
  if (!j) return;
  const char *type = str_of(j, "type"), *id = str_of(j, "id");
  cJSON *payload = cJSON_GetObjectItem(j, "payload");
  cJSON *rv = cJSON_GetObjectItem(payload, "returnValue");
  bool failed = !strcmp(type, "error") || cJSON_IsFalse(rv);
  const char *err = str_of(payload, "errorText");
  if (!err[0]) err = str_of(j, "error");

  if (!strcmp(id, "reg")) {
    if (!strcmp(type, "registered")) {
      on_registered(c, payload);
    } else if (!strcmp(str_of(payload, "pairingType"), "PROMPT")) {
      s_prompted = true;
      printf("PAIRING: accept the prompt on the TV with the TV remote\n");
    } else if (!strcmp(type, "error")) {
      printf("registration error: %s\n", err);
      if (s_prompted) {
        s_pair_blocked = true; // never prompt again by itself
        printf("pairing refused or timed out; type 'pair' to try again\n");
      }
      xEventGroupSetBits(s_ev, EV_MAIN_DEAD);
    }
  } else if (!strcmp(id, "ptr")) {
    const char *path = str_of(payload, "socketPath");
    if (path[0] && !failed) {
      snprintf(s_ptr_path, sizeof s_ptr_path, "%s", path);
      xEventGroupSetBits(s_ev, EV_PTR_PATH);
    } else {
      printf("pointer socket refused: %s\n", err);
    }
  } else if (!strcmp(id, "macs")) {
    bool changed = false;
    const char *ifs[] = {"wifiInfo", "wiredInfo"};
    for (int i = 0; i < 2; i++) {
      changed |= lgtv_mac_merge(s_macs, str_of(cJSON_GetObjectItem(payload, ifs[i]), "macAddress"));
    }
    if (changed) {
      nvs_save("macs", s_macs);
      printf("learned TV MACs: %s\n", s_macs);
    }
  } else if (!strcmp(id, "sub_power")) {
    const char *st = str_of(payload, "state"), *pr = str_of(payload, "processing");
    if (st[0] && (strcmp(st, s_power) || strcmp(pr, s_processing))) {
      snprintf(s_power, sizeof s_power, "%s", st);
      snprintf(s_processing, sizeof s_processing, "%s", pr);
      printf("power state=%s%s%s\n", s_power, pr[0] ? " processing=" : "", pr);
    }
  } else if (!strcmp(id, "sub_vol")) {
    cJSON *vs = cJSON_GetObjectItem(payload, "volumeStatus");
    cJSON *src = vs ? vs : payload;
    cJSON *v = cJSON_GetObjectItem(src, "volume"), *m = cJSON_GetObjectItem(src, vs ? "muteStatus" : "muted");
    if (cJSON_IsNumber(v)) s_volume = v->valueint;
    if (cJSON_IsBool(m)) s_muted = cJSON_IsTrue(m);
    printf("volume=%d muted=%d\n", s_volume, s_muted);
  } else {
    pending_t p;
    if (pend_finish(atoi(id), &p)) {
      printf("rsp id=%d uri=%s type=%s%s%s%s rtt_ms=%lld\n", p.id, p.uri, type, failed ? " FAILED" : "",
             err[0] ? " err=" : "", err, (now_us() - p.t0) / 1000);
      if (p.kind == K_LIST && !failed) {
        lgtv_scan_init(&s_scan, print_item, NULL);
        s_items = 0;
        lgtv_scan_feed(&s_scan, text, strlen(text));
        printf("  (%d items)\n", s_items);
      }
    }
  }
  cJSON_Delete(j);
}

static void main_event(void *arg, esp_event_base_t base, int32_t ev, void *data) {
  esp_websocket_event_data_t *d = data;
  switch (ev) {
    case WEBSOCKET_EVENT_CONNECTED: {
      ESP_LOGI(TAG, "socket open, registering%s", s_key[0] ? " with stored key" : " (pairing)");
      char *reg = lgtv_register_json("reg", s_key);
      if (reg) esp_websocket_client_send_text(d->client, reg, strlen(reg), pdMS_TO_TICKS(1000));
      free(reg);
      break;
    }
    case WEBSOCKET_EVENT_DATA:
      if (d->op_code != 0x1) break; // text only; shortcut: one SSAP message per frame (no continuation frames)
      if (d->payload_offset == 0) {
        s_rx_len = 0;
        s_rx_scan = d->payload_len > RX_MAX;
        lgtv_scan_init(&s_scan, print_item, NULL);
        s_items = 0;
      }
      if (s_rx_scan) {
        lgtv_scan_feed(&s_scan, d->data_ptr, d->data_len);
      } else if (s_rx_len + d->data_len <= RX_MAX) {
        memcpy(s_rx + s_rx_len, d->data_ptr, d->data_len);
        s_rx_len += d->data_len;
      }
      if (d->payload_offset + d->data_len < d->payload_len) break;
      if (s_rx_scan) { // only list replies get this big
        pending_t p;
        if (pend_finish(atoi(s_scan.top_id), &p)) {
          printf("rsp id=%d uri=%s type=response bytes=%d rtt_ms=%lld\n  (%d items)\n", p.id, p.uri,
                 d->payload_len, (now_us() - p.t0) / 1000, s_items);
        }
      } else {
        s_rx[s_rx_len] = '\0';
        handle_msg(d->client, s_rx);
      }
      break;
    case WEBSOCKET_EVENT_ERROR:
      ESP_LOGW(TAG, "main socket error: http=%d tls=0x%x errno=%d", d->error_handle.esp_ws_handshake_status_code,
               (unsigned) d->error_handle.esp_tls_last_esp_err, d->error_handle.esp_transport_sock_errno);
      break;
    case WEBSOCKET_EVENT_DISCONNECTED:
    case WEBSOCKET_EVENT_CLOSED:
      s_registered = false;
      break;
    case WEBSOCKET_EVENT_FINISH:
      s_registered = false;
      xEventGroupSetBits(s_ev, EV_MAIN_DEAD);
      break;
  }
}

static void ptr_event(void *arg, esp_event_base_t base, int32_t ev, void *data) {
  if (ev == WEBSOCKET_EVENT_CONNECTED) {
    s_ptr_up = true;
    printf("pointer socket open\n");
    log_heap("with both sockets up");
  } else if (ev == WEBSOCKET_EVENT_DISCONNECTED || ev == WEBSOCKET_EVENT_CLOSED) {
    s_ptr_up = false;
  } else if (ev == WEBSOCKET_EVENT_FINISH) {
    s_ptr_up = false;
    xEventGroupSetBits(s_ev, EV_PTR_DEAD);
  }
}

// ---- connection manager ----

static esp_websocket_client_handle_t open_ws(const char *uri, esp_event_handler_t handler, const char *name,
                                             int stack, bool need_pong) {
  esp_websocket_client_config_t cfg = {
    .uri = uri,
    .disable_auto_reconnect = true, // the manager reconnects, with backoff
    .skip_cert_common_name_check = true,
    .buffer_size = 2048,
    .task_stack = stack,
    .task_name = name,
    .network_timeout_ms = 5000,
    // Ping every 5 s, give up 5 s after an unanswered ping: a dead link is noticed within ~11 s
    .ping_interval_sec = 5,
    .pingpong_timeout_sec = 5,
    .disable_pingpong_discon = !need_pong, // unknown whether the pointer socket answers pings
  };
  esp_websocket_client_handle_t h = esp_websocket_client_init(&cfg);
  if (!h) return NULL;
  esp_websocket_register_events(h, WEBSOCKET_EVENT_ANY, handler, NULL);
  if (esp_websocket_client_start(h) != ESP_OK) {
    esp_websocket_client_destroy(h);
    return NULL;
  }
  return h;
}

static void close_ws(esp_websocket_client_handle_t *slot) {
  xSemaphoreTake(s_lock, portMAX_DELAY);
  esp_websocket_client_handle_t h = *slot;
  *slot = NULL;
  xSemaphoreGive(s_lock);
  if (h) esp_websocket_client_destroy(h); // waits for the socket task to end
}

static void manager_task(void *arg) {
  int backoff_ms = 0;
  bool hinted = false;
  for (;;) {
    xEventGroupWaitBits(s_ev, EV_NET, false, true, portMAX_DELAY);
    if (!s_ip[0] || s_pair_blocked) {
      if (!hinted) printf(s_ip[0] ? "waiting for 'pair'\n" : "no TV address: use 'tv <ip>'\n");
      hinted = true;
      xEventGroupWaitBits(s_ev, EV_RESTART, true, false, portMAX_DELAY);
      continue;
    }
    hinted = false;
    xEventGroupClearBits(s_ev, EV_NET_DOWN | EV_MAIN_DEAD | EV_REGISTERED | EV_PTR_PATH | EV_PTR_DEAD | EV_RESTART);
    char uri[64];
    snprintf(uri, sizeof uri, "wss://%s:%d/", s_ip, TV_PORT);
    ESP_LOGI(TAG, "connecting to %s", uri);
    s_prompted = false;
    esp_websocket_client_handle_t h = open_ws(uri, main_event, "lgtv_main", 6144, true);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_main = h;
    xSemaphoreGive(s_lock);

    int64_t t_start = now_us();
    bool reg = false;
    while (h) {
      EventBits_t b = xEventGroupWaitBits(
        s_ev, EV_NET_DOWN | EV_MAIN_DEAD | EV_REGISTERED | EV_PTR_PATH | EV_PTR_DEAD | EV_RESTART, true, false,
        pdMS_TO_TICKS(1000));
      pend_sweep(false);
      if (b & EV_REGISTERED) {
        reg = true;
        backoff_ms = 0;
      }
      if (b & (EV_NET_DOWN | EV_MAIN_DEAD | EV_RESTART)) break;
      if (!reg && now_us() - t_start > REG_TIMEOUT_US) {
        printf("no registration within %d s\n", REG_TIMEOUT_US / 1000000);
        if (s_prompted) {
          s_pair_blocked = true;
          printf("pairing prompt not answered; type 'pair' to try again\n");
        }
        break;
      }
      if (b & EV_PTR_PATH) {
        close_ws(&s_ptr);
        xEventGroupClearBits(s_ev, EV_PTR_DEAD); // that was the old socket ending
        b &= ~EV_PTR_DEAD;
        esp_websocket_client_handle_t p = open_ws(s_ptr_path, ptr_event, "lgtv_ptr", 4096, false);
        xSemaphoreTake(s_lock, portMAX_DELAY);
        s_ptr = p;
        xSemaphoreGive(s_lock);
        if (!p) s_ptr_retry_at = now_us() + 2000000;
      }
      if (b & EV_PTR_DEAD) {
        close_ws(&s_ptr);
        s_ptr_retry_at = now_us() + 2000000; // not at once: a pointer socket that keeps failing must not spin
        printf("pointer socket closed\n");
      }
      if (s_ptr_retry_at && now_us() > s_ptr_retry_at && s_registered) {
        s_ptr_retry_at = 0;
        send_fixed(NULL, "ptr", "request", "ssap://com.webos.service.networkinput/getPointerInputSocket");
      }
    }
    s_registered = false;
    s_ptr_retry_at = 0;
    close_ws(&s_ptr);
    close_ws(&s_main);
    pend_sweep(true);
    if (reg) {
      backoff_ms = 500;
    } else {
      backoff_ms = backoff_ms ? backoff_ms * 2 : 1000;
      if (backoff_ms > BACKOFF_MAX_MS) backoff_ms = BACKOFF_MAX_MS;
    }
    ESP_LOGI(TAG, "disconnected, retry in %d ms", backoff_ms);
    xEventGroupWaitBits(s_ev, EV_RESTART | EV_WAKE, true, false, pdMS_TO_TICKS(backoff_ms));
  }
}

// ---- public API ----

void lgtv_init(void) {
  s_lock = xSemaphoreCreateMutex();
  s_ev = xEventGroupCreate();
  nvs_load("ip", s_ip, sizeof s_ip);
  nvs_load("key", s_key, sizeof s_key);
  nvs_load("macs", s_macs, sizeof s_macs);
  xTaskCreate(manager_task, "lgtv_mgr", 4096, NULL, 5, NULL);
}

void lgtv_net_up(bool up) {
  if (up) {
    xEventGroupSetBits(s_ev, EV_NET);
  } else {
    xEventGroupClearBits(s_ev, EV_NET);
    xEventGroupSetBits(s_ev, EV_NET_DOWN);
  }
}

void lgtv_status(void) {
  printf("tv=%s key=%s macs=%s\n", s_ip[0] ? s_ip : "(none)", s_key[0] ? "stored" : "none",
         s_macs[0] ? s_macs : "(none)");
  printf("main=%s pointer=%s%s%s\n", s_registered ? "registered" : (s_main ? "connecting" : "down"),
         s_ptr_up ? "up" : "down", s_prompted ? " pairing-prompt-shown" : "",
         s_pair_blocked ? " pairing-blocked(type 'pair')" : "");
  printf("power=%s%s%s volume=%d muted=%d\n", s_power, s_processing[0] ? " processing=" : "", s_processing,
         s_volume, s_muted);
  log_heap("now");
}

void lgtv_set_ip(const char *ip) {
  struct in_addr a;
  if (!inet_aton(ip, &a)) {
    printf("not an IPv4 address: %s\n", ip);
    return;
  }
  snprintf(s_ip, sizeof s_ip, "%s", ip);
  nvs_save("ip", s_ip);
  xEventGroupSetBits(s_ev, EV_RESTART);
}

bool lgtv_add_mac(const char *mac) {
  uint8_t m[6];
  if (!lgtv_mac_parse(mac, m)) return false;
  if (lgtv_mac_merge(s_macs, mac)) nvs_save("macs", s_macs);
  return true;
}

void lgtv_clear_macs(void) {
  s_macs[0] = '\0';
  nvs_save("macs", NULL);
}

void lgtv_forget(void) {
  s_key[0] = '\0';
  nvs_save("key", NULL);
  s_pair_blocked = false;
  xEventGroupSetBits(s_ev, EV_RESTART);
}

void lgtv_pair(void) {
  if (s_registered) {
    printf("already paired and connected\n");
    return;
  }
  s_pair_blocked = false;
  xEventGroupSetBits(s_ev, EV_RESTART);
}

bool lgtv_button(const char *name) {
  char f[64];
  char what[40];
  snprintf(what, sizeof what, "button %s", name);
  return ptr_send(f, lgtv_ptr_button(f, sizeof f, name), what);
}

bool lgtv_move(int dx, int dy) {
  char f[64];
  return ptr_send(f, lgtv_ptr_move(f, sizeof f, dx, dy), "move");
}

bool lgtv_click(void) { return ptr_send("type:click\n\n", 12, "click"); }

int lgtv_request(const char *uri, const char *payload_json) {
  cJSON *p = NULL;
  if (payload_json && payload_json[0] && !(p = cJSON_Parse(payload_json))) {
    printf("payload is not valid JSON\n");
    return -1;
  }
  return send_req(K_PLAIN, uri, p);
}

int lgtv_volume_up(void) { return send_req(K_PLAIN, "ssap://audio/volumeUp", NULL); }
int lgtv_volume_down(void) { return send_req(K_PLAIN, "ssap://audio/volumeDown", NULL); }
int lgtv_channel_up(void) { return send_req(K_PLAIN, "ssap://tv/channelUp", NULL); }
int lgtv_channel_down(void) { return send_req(K_PLAIN, "ssap://tv/channelDown", NULL); }
int lgtv_power_off(void) { return send_req(K_PLAIN, "ssap://system/turnOff", NULL); }
int lgtv_screen_off(void) { return send_req(K_PLAIN, "ssap://com.webos.service.tvpower/power/turnOffScreen", NULL); }
int lgtv_screen_on(void) { return send_req(K_PLAIN, "ssap://com.webos.service.tvpower/power/turnOnScreen", NULL); }
int lgtv_list_apps(void) { return send_req(K_LIST, "ssap://com.webos.applicationManager/listLaunchPoints", NULL); }
int lgtv_list_inputs(void) { return send_req(K_LIST, "ssap://tv/getExternalInputList", NULL); }

int lgtv_mute_toggle(void) {
  // The getVolume subscription keeps s_muted current; unknown counts as not muted
  cJSON *p = cJSON_CreateObject();
  cJSON_AddBoolToObject(p, "mute", s_muted != 1);
  return send_req(K_PLAIN, "ssap://audio/setMute", p);
}

int lgtv_launch(const char *app_id) {
  cJSON *p = cJSON_CreateObject();
  cJSON_AddStringToObject(p, "id", app_id);
  return send_req(K_PLAIN, "ssap://system.launcher/launch", p);
}

int lgtv_switch_input(const char *input_id) {
  cJSON *p = cJSON_CreateObject();
  cJSON_AddStringToObject(p, "inputId", input_id);
  return send_req(K_PLAIN, "ssap://tv/switchInput", p);
}

static const char *WOL_NAMES[] = {"bcast", "subnet", "unicast", "tvnet"};

// which: -1 = all kinds, else one index of WOL_NAMES (to find which one wakes the TV)
static void wol_send(int which) {
  uint8_t macs[4][6];
  int n = 0;
  char list[LGTV_MACS_LEN];
  snprintf(list, sizeof list, "%s", s_macs);
  for (char *save, *tok = strtok_r(list, ",", &save); tok && n < 4; tok = strtok_r(NULL, ",", &save)) {
    if (lgtv_mac_parse(tok, macs[n])) n++;
  }
  if (!n) {
    printf("wol: no TV MAC known; use 'mac aa:bb:cc:dd:ee:ff' or connect once while the TV is on\n");
    return;
  }
  // Limited broadcast, our subnet's directed broadcast, unicast to the TV (works while ARP still knows it),
  // and a directed broadcast to the TV's /24 for a TV on another subnet (routers often drop it)
  uint32_t targets[4] = {INADDR_BROADCAST, 0, 0, 0};
  esp_netif_ip_info_t ip;
  esp_netif_t *sta = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
  if (sta && esp_netif_get_ip_info(sta, &ip) == ESP_OK && ip.ip.addr) targets[1] = ip.ip.addr | ~ip.netmask.addr;
  struct in_addr tv;
  if (inet_aton(s_ip, &tv)) {
    targets[2] = tv.s_addr;
    targets[3] = tv.s_addr | htonl(0xFF); // shortcut: assumes the TV's subnet is a /24
    if (targets[3] == targets[1]) targets[3] = 0; // same subnet: already covered
  }
  for (int t = 0; t < 4; t++)
    if (which >= 0 && t != which) targets[t] = 0;

  int sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
  if (sock < 0) {
    printf("wol: no socket\n");
    return;
  }
  int on = 1;
  setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &on, sizeof on);
  int sent = 0;
  for (int round = 0; round < 3; round++) { // a dozing TV or access point can miss one packet
    if (round) vTaskDelay(pdMS_TO_TICKS(100));
    for (int m = 0; m < n; m++) {
      uint8_t pkt[LGTV_WOL_LEN];
      lgtv_wol_packet(macs[m], pkt);
      for (int t = 0; t < 4; t++) {
        if (!targets[t]) continue;
        struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(9), .sin_addr.s_addr = targets[t]};
        if (sendto(sock, pkt, sizeof pkt, 0, (struct sockaddr *) &to, sizeof to) == sizeof pkt) sent++;
      }
    }
  }
  close(sock);
  printf("wol: %d packets sent for %d MAC(s) via", sent, n);
  for (int t = 0; t < 4; t++)
    if (targets[t]) printf(" %s", WOL_NAMES[t]);
  printf("\n");
}

void lgtv_power_on(void) {
  if (s_registered && !strcmp(s_power, "Screen Off")) {
    lgtv_screen_on();
    return;
  }
  if (s_registered && !strcmp(s_power, "Active") && !s_processing[0]) {
    printf("TV is already on\n");
    return;
  }
  wol_send(-1);
  xEventGroupSetBits(s_ev, EV_WAKE); // skip the reconnect backoff
}

void lgtv_wol_only(const char *kind) {
  for (int t = 0; t < 4; t++) {
    if (!strcmp(kind, WOL_NAMES[t])) {
      wol_send(t);
      xEventGroupSetBits(s_ev, EV_WAKE);
      return;
    }
  }
  printf("wol: kind is bcast, subnet, unicast or tvnet\n");
}
