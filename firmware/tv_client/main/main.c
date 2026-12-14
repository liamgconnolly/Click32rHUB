// TV client bench firmware: controls an LG webOS TV over Wi-Fi from line commands on the UART console.
// The MasterHUB firmware will later call the same lgtv_* API instead of the console.
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/uart.h"
#include "driver/uart_vfs.h"
#if CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#define console_read(c) usb_serial_jtag_read_bytes((c), 1, portMAX_DELAY)
#else
#define console_read(c) uart_read_bytes(CONSOLE_UART, (c), 1, portMAX_DELAY)
#endif
#include "esp_event.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "lgtv.h"

#define CONSOLE_UART CONFIG_ESP_CONSOLE_UART_NUM

static const char HELP[] =
  "setup:   wifi <ssid> <password>   (quote an SSID with spaces: wifi \"My Net\" pass)\n"
  "         tv <ip>   mac <aa:bb:cc:dd:ee:ff> | mac clear   pair   forget   status\n"
  "keys:    up down left right ok back home menu exit info   btn <NAME>   (pointer socket)\n"
  "pointer: move <dx> <dy>   click\n"
  "tv:      vol+ vol- mute   ch+ ch-   on off screenoff screenon\n"
  "         apps   launch <app id>   inputs   input <input id>   req <ssap uri> [json payload]\n";

static const struct { const char *cmd, *button; } KEYS[] = {
  {"up", "UP"},     {"down", "DOWN"}, {"left", "LEFT"}, {"right", "RIGHT"}, {"ok", "ENTER"},
  {"back", "BACK"}, {"home", "HOME"}, {"menu", "MENU"}, {"exit", "EXIT"},   {"info", "INFO"},
};

static bool s_have_ssid;
static int s_last_reason = -1;

static void wifi_apply(const char *ssid, const char *pass) {
  wifi_config_t wc = {0};
  snprintf((char *) wc.sta.ssid, sizeof wc.sta.ssid, "%s", ssid);
  snprintf((char *) wc.sta.password, sizeof wc.sta.password, "%s", pass);
  wc.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
  s_have_ssid = ssid[0] != '\0';
  esp_wifi_set_config(WIFI_IF_STA, &wc);
}

static void on_net(void *arg, esp_event_base_t base, int32_t id, void *data) {
  if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START && s_have_ssid) {
    esp_wifi_connect();
  } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
    int reason = ((wifi_event_sta_disconnected_t *) data)->reason;
    if (reason != s_last_reason) printf("wifi: disconnected (reason %d), retrying\n", reason);
    s_last_reason = reason;
    lgtv_net_up(false);
    if (s_have_ssid) esp_wifi_connect();
  } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
    printf("wifi: got " IPSTR "\n", IP2STR(&((ip_event_got_ip_t *) data)->ip_info.ip));
    s_last_reason = -1;
    lgtv_net_up(true);
  }
}

static void wifi_start(void) {
  esp_netif_init();
  esp_event_loop_create_default();
  esp_netif_create_default_wifi_sta();
  wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
  ESP_ERROR_CHECK(esp_wifi_init(&cfg));
  esp_wifi_set_storage(WIFI_STORAGE_RAM); // credentials live in our own NVS namespace
  esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_net, NULL);
  esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_net, NULL);
  esp_wifi_set_mode(WIFI_MODE_STA);

  char ssid[33] = "", pass[65] = "";
  nvs_handle_t h;
  if (nvs_open("wifi", NVS_READONLY, &h) == ESP_OK) {
    size_t n = sizeof ssid;
    nvs_get_str(h, "ssid", ssid, &n);
    n = sizeof pass;
    nvs_get_str(h, "pass", pass, &n);
    nvs_close(h);
  }
  wifi_apply(ssid, pass);
  if (!s_have_ssid) printf("wifi: not configured, use 'wifi <ssid> <password>'\n");
  ESP_ERROR_CHECK(esp_wifi_start());
  esp_wifi_set_ps(WIFI_PS_NONE); // modem sleep adds up to a beacon interval to every press
}

static void cmd_wifi(char *args) {
  char *ssid = args, *pass;
  if (*args == '"') {
    ssid = args + 1;
    pass = strchr(ssid, '"');
    if (!pass) { printf("missing closing quote\n"); return; }
    *pass++ = '\0';
  } else {
    pass = strchr(args, ' ');
    if (pass) *pass++ = '\0';
  }
  if (!pass) pass = "";
  while (*pass == ' ') pass++;
  if (!ssid[0] || strlen(ssid) > 32 || strlen(pass) > 64) { printf("usage: wifi <ssid> <password>\n"); return; }
  nvs_handle_t h;
  if (nvs_open("wifi", NVS_READWRITE, &h) == ESP_OK) {
    nvs_set_str(h, "ssid", ssid);
    nvs_set_str(h, "pass", pass);
    nvs_commit(h);
    nvs_close(h);
  }
  printf("wifi: saved, connecting to %s\n", ssid);
  esp_wifi_disconnect();
  wifi_apply(ssid, pass);
  esp_wifi_connect();
}

// Reads one line with echo and backspace; returns its length (0 for an empty line)
static int read_line(char *buf, int n) {
  int len = 0;
  for (;;) {
    uint8_t c;
    if (console_read(&c) != 1) continue;
    if (c == '\r' || c == '\n') {
      buf[len] = '\0';
      if (len) putchar('\n');
      return len;
    }
    if ((c == 8 || c == 127) && len) {
      len--;
      fputs("\b \b", stdout);
    } else if (c >= 32 && c < 127 && len < n - 1) {
      buf[len++] = (char) c;
      putchar(c);
    }
    fflush(stdout);
  }
}

static void run(char *line) {
  char *rest = strchr(line, ' ');
  if (rest) {
    *rest++ = '\0';
    while (*rest == ' ') rest++;
  } else {
    rest = "";
  }
  const char *c = line;
  for (size_t i = 0; i < sizeof KEYS / sizeof KEYS[0]; i++) {
    if (!strcmp(c, KEYS[i].cmd)) { lgtv_button(KEYS[i].button); return; }
  }
  if (!strcmp(c, "help") || !strcmp(c, "?")) fputs(HELP, stdout);
  else if (!strcmp(c, "status")) lgtv_status();
  else if (!strcmp(c, "wifi")) cmd_wifi(rest);
  else if (!strcmp(c, "tv") && *rest) lgtv_set_ip(rest);
  else if (!strcmp(c, "mac") && !strcmp(rest, "clear")) lgtv_clear_macs();
  else if (!strcmp(c, "mac") && *rest) printf(lgtv_add_mac(rest) ? "mac: added\n" : "mac: expected aa:bb:cc:dd:ee:ff\n");
  else if (!strcmp(c, "pair")) lgtv_pair();
  else if (!strcmp(c, "forget")) { lgtv_forget(); printf("client key erased\n"); }
  else if (!strcmp(c, "btn") && *rest) {
    for (char *p = rest; *p; p++) *p = (char) toupper((unsigned char) *p);
    lgtv_button(rest);
  }
  else if (!strcmp(c, "move")) {
    int dx, dy;
    if (sscanf(rest, "%d %d", &dx, &dy) == 2) lgtv_move(dx, dy);
    else printf("usage: move <dx> <dy>\n");
  }
  else if (!strcmp(c, "click")) lgtv_click();
  else if (!strcmp(c, "vol+")) lgtv_volume_up();
  else if (!strcmp(c, "vol-")) lgtv_volume_down();
  else if (!strcmp(c, "mute")) lgtv_mute_toggle();
  else if (!strcmp(c, "ch+")) lgtv_channel_up();
  else if (!strcmp(c, "ch-")) lgtv_channel_down();
  else if (!strcmp(c, "on")) lgtv_power_on();
  else if (!strcmp(c, "wol") && *rest) lgtv_wol_only(rest);
  else if (!strcmp(c, "off")) lgtv_power_off();
  else if (!strcmp(c, "screenoff")) lgtv_screen_off();
  else if (!strcmp(c, "screenon")) lgtv_screen_on();
  else if (!strcmp(c, "apps")) lgtv_list_apps();
  else if (!strcmp(c, "inputs")) lgtv_list_inputs();
  else if (!strcmp(c, "launch") && *rest) lgtv_launch(rest);
  else if (!strcmp(c, "input") && *rest) lgtv_switch_input(rest);
  else if (!strcmp(c, "req") && *rest) {
    char *payload = strchr(rest, ' ');
    if (payload) *payload++ = '\0';
    lgtv_request(rest, payload);
  }
  else printf("unknown command or missing argument, type 'help'\n");
}

void app_main(void) {
  esp_err_t err = nvs_flash_init();
  if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
    nvs_flash_erase();
    err = nvs_flash_init();
  }
  ESP_ERROR_CHECK(err);

#if CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG // QT Py ESP32-S3: its only port is the native USB
  usb_serial_jtag_driver_config_t usb = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
  ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
  usb_serial_jtag_vfs_use_driver();
#else
  ESP_ERROR_CHECK(uart_driver_install(CONSOLE_UART, 256, 0, 0, NULL, 0));
  uart_vfs_dev_use_driver(CONSOLE_UART);
#endif

  printf("\nLG webOS TV client. Type 'help'.\n");
  lgtv_init();
  wifi_start();

  static char line[256];
  for (;;) {
    if (read_line(line, sizeof line)) run(line);
  }
}
