#include "lgtv_proto.h"
#include <ctype.h>
#include <stdio.h>
#include <string.h>
#include "cJSON.h"

bool lgtv_mac_parse(const char *s, uint8_t mac[6]) {
  for (int i = 0; i < 6; i++) {
    if (!isxdigit((unsigned char) s[0]) || !isxdigit((unsigned char) s[1])) return false;
    unsigned v;
    sscanf(s, "%2x", &v);
    mac[i] = (uint8_t) v;
    s += 2;
    if (i < 5 && *s != ':' && *s != '-') return false;
    if (i < 5) s++;
  }
  return *s == '\0';
}

void lgtv_wol_packet(const uint8_t mac[6], uint8_t out[LGTV_WOL_LEN]) {
  memset(out, 0xFF, 6);
  for (int i = 0; i < 16; i++) memcpy(out + 6 + i * 6, mac, 6);
}

bool lgtv_mac_merge(char list[LGTV_MACS_LEN], const char *mac) {
  uint8_t m[6];
  if (!lgtv_mac_parse(mac, m)) return false;
  char norm[18];
  snprintf(norm, sizeof norm, "%02x:%02x:%02x:%02x:%02x:%02x", m[0], m[1], m[2], m[3], m[4], m[5]);
  if (strstr(list, norm)) return false;
  size_t len = strlen(list);
  if (len + (len ? 1 : 0) + 17 >= LGTV_MACS_LEN) return false;
  if (len) list[len++] = ',';
  strcpy(list + len, norm);
  return true;
}

// webOS 25/26 silently drops registrations that carry the legacy signed manifest. The unsigned manifest with
// aiowebostv's two permission lists merged into one pairs on old and new firmware (same as LGPower).
static const char *const PERMISSIONS[] = {
  "APP_TO_APP", "CLOSE", "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK",
  "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_MEDIA_RECORDING", "CONTROL_INPUT_TEXT", "CONTROL_INPUT_TV",
  "CONTROL_MOUSE_AND_KEYBOARD", "CONTROL_POWER", "CONTROL_TV_SCREEN", "LAUNCH", "LAUNCH_WEBAPP",
  "READ_APP_STATUS", "READ_COUNTRY_INFO", "READ_CURRENT_CHANNEL", "READ_INPUT_DEVICE_LIST",
  "READ_INSTALLED_APPS", "READ_LGE_SDX", "READ_LGE_TV_INPUT_EVENTS", "READ_NETWORK_STATE",
  "READ_NOTIFICATIONS", "READ_POWER_STATE", "READ_RUNNING_APPS", "READ_SETTINGS", "READ_TV_CHANNEL_LIST",
  "READ_TV_CURRENT_TIME", "READ_UPDATE_INFO", "SEARCH", "TEST_OPEN", "TEST_PROTECTED", "TEST_SECURE",
  "UPDATE_FROM_REMOTE_APP", "WRITE_NOTIFICATION_ALERT", "WRITE_NOTIFICATION_TOAST", "WRITE_SETTINGS",
};

char *lgtv_register_json(const char *id, const char *client_key) {
  cJSON *root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "id", id);
  cJSON_AddStringToObject(root, "type", "register");
  cJSON *p = cJSON_AddObjectToObject(root, "payload");
  cJSON_AddBoolToObject(p, "forcePairing", false);
  cJSON_AddStringToObject(p, "pairingType", "PROMPT");
  if (client_key && client_key[0]) cJSON_AddStringToObject(p, "client-key", client_key);
  cJSON *m = cJSON_AddObjectToObject(p, "manifest");
  cJSON_AddNumberToObject(m, "manifestVersion", 1);
  cJSON_AddStringToObject(m, "appVersion", "1.1");
  cJSON_AddItemToObject(m, "permissions",
                        cJSON_CreateStringArray(PERMISSIONS, sizeof PERMISSIONS / sizeof PERMISSIONS[0]));
  char *out = cJSON_PrintUnformatted(root);
  cJSON_Delete(root);
  return out;
}

int lgtv_ptr_button(char *buf, size_t n, const char *name) {
  if (!name[0] || strlen(name) > 24) return -1;
  for (const char *c = name; *c; c++) {
    if (!isupper((unsigned char) *c) && !isdigit((unsigned char) *c) && *c != '_') return -1;
  }
  int len = snprintf(buf, n, "type:button\nname:%s\n\n", name);
  return len < (int) n ? len : -1;
}

int lgtv_ptr_move(char *buf, size_t n, int dx, int dy) {
  int len = snprintf(buf, n, "type:move\ndx:%d\ndy:%d\ndown:0\n\n", dx, dy);
  return len < (int) n ? len : -1;
}

void lgtv_scan_init(lgtv_scan_t *s, lgtv_item_cb cb, void *ctx) {
  memset(s, 0, sizeof *s);
  s->cb = cb;
  s->ctx = ctx;
}

static void copy(char *dst, size_t n, const char *src) { snprintf(dst, n, "%s", src); }

static void string_value(lgtv_scan_t *s) {
  if (s->depth == 1 && !strcmp(s->key, "id")) copy(s->top_id, sizeof s->top_id, s->str);
  if (s->depth != 4) return;
  if (!strcmp(s->key, "id")) copy(s->id, sizeof s->id, s->str);
  if (!strcmp(s->key, "title") || !strcmp(s->key, "label")) copy(s->name, sizeof s->name, s->str);
}

void lgtv_scan_feed(lgtv_scan_t *s, const char *p, size_t n) {
  for (size_t i = 0; i < n; i++) {
    char c = p[i];
    if (s->in_str) {
      if (s->esc) s->esc = false;
      else if (c == '\\') { s->esc = true; continue; }
      else if (c == '"') { s->in_str = false; s->after_str = true; continue; }
      if (s->slen < (int) sizeof s->str - 1) { s->str[s->slen++] = c; s->str[s->slen] = '\0'; }
      continue;
    }
    if (c == ' ' || c == '\t' || c == '\n' || c == '\r') continue;
    if (s->after_str) {
      s->after_str = false;
      if (c == ':') { copy(s->key, sizeof s->key, s->str); continue; }
      string_value(s);
    }
    switch (c) {
      case '"': s->in_str = true; s->slen = 0; s->str[0] = '\0'; break;
      case '{': case '[': s->depth++; break;
      case '}':
        if (s->depth == 4) {
          if (s->id[0] && s->cb) s->cb(s->id, s->name, s->ctx);
          s->id[0] = s->name[0] = '\0';
        }
        s->depth--;
        break;
      case ']': s->depth--; break;
      default: break;
    }
  }
}
