// Host test for lgtv_proto.c. Build and run on a PC from this folder (see README.md):
//   gcc -I../main -I../cJSON test_proto.c ../main/lgtv_proto.c ../cJSON/cJSON.c -o test_proto && ./test_proto
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "lgtv_proto.h"

static char got[512];
static void on_item(const char *id, const char *name, void *ctx) {
  (void) ctx;
  strcat(got, id);
  strcat(got, "=");
  strcat(got, name);
  strcat(got, ";");
}

int main(void) {
  // MAC parsing and the magic packet
  uint8_t mac[6], pkt[LGTV_WOL_LEN];
  assert(lgtv_mac_parse("00:1A:2b:3c:4D:5e", mac));
  assert(mac[0] == 0x00 && mac[1] == 0x1A && mac[5] == 0x5E);
  assert(lgtv_mac_parse("00-1a-2b-3c-4d-5e", mac));
  assert(!lgtv_mac_parse("00:1a:2b:3c:4d", mac));
  assert(!lgtv_mac_parse("00:1a:2b:3c:4d:5e:", mac));
  assert(!lgtv_mac_parse("00:1a:2b:3c:4d:5g", mac));
  lgtv_wol_packet(mac, pkt);
  for (int i = 0; i < 6; i++) assert(pkt[i] == 0xFF);
  for (int i = 0; i < 16; i++) assert(memcmp(pkt + 6 + i * 6, mac, 6) == 0);

  // MAC list merge: normalised, no duplicates, bounded
  char list[LGTV_MACS_LEN] = "";
  assert(lgtv_mac_merge(list, "00-1A-2B-3C-4D-5E"));
  assert(!lgtv_mac_merge(list, "00:1a:2b:3c:4d:5e"));
  assert(lgtv_mac_merge(list, "00:1a:2b:3c:4d:5f"));
  assert(!strcmp(list, "00:1a:2b:3c:4d:5e,00:1a:2b:3c:4d:5f"));
  assert(!lgtv_mac_merge(list, "junk"));
  assert(lgtv_mac_merge(list, "00:00:00:00:00:01") && lgtv_mac_merge(list, "00:00:00:00:00:02"));
  assert(!lgtv_mac_merge(list, "00:00:00:00:00:03")); // full at 4
  assert(strlen(list) < LGTV_MACS_LEN);

  // Registration: unsigned, flat permissions, PROMPT, key only when given
  for (int k = 0; k < 2; k++) {
    char *js = lgtv_register_json("reg", k ? "0123456789abcdef" : NULL);
    cJSON *r = cJSON_Parse(js);
    assert(r);
    assert(!strcmp(cJSON_GetObjectItem(r, "type")->valuestring, "register"));
    assert(!strcmp(cJSON_GetObjectItem(r, "id")->valuestring, "reg"));
    cJSON *p = cJSON_GetObjectItem(r, "payload");
    assert(!strcmp(cJSON_GetObjectItem(p, "pairingType")->valuestring, "PROMPT"));
    assert(cJSON_IsFalse(cJSON_GetObjectItem(p, "forcePairing")));
    cJSON *key = cJSON_GetObjectItem(p, "client-key");
    assert(k ? (key && !strcmp(key->valuestring, "0123456789abcdef")) : key == NULL);
    cJSON *m = cJSON_GetObjectItem(p, "manifest");
    assert(!cJSON_GetObjectItem(m, "signatures") && !cJSON_GetObjectItem(m, "signed"));
    cJSON *perms = cJSON_GetObjectItem(m, "permissions");
    assert(cJSON_GetArraySize(perms) == 37);
    int power = 0, write = 0;
    for (int i = 0; i < cJSON_GetArraySize(perms); i++) {
      const char *s = cJSON_GetArrayItem(perms, i)->valuestring;
      for (int j = 0; j < i; j++) assert(strcmp(s, cJSON_GetArrayItem(perms, j)->valuestring)); // unique
      power |= !strcmp(s, "CONTROL_POWER");
      write |= !strcmp(s, "WRITE_SETTINGS");
    }
    assert(power && write);
    cJSON_Delete(r);
    free(js);
  }

  // Pointer frames
  char buf[64];
  assert(lgtv_ptr_button(buf, sizeof buf, "UP") > 0 && !strcmp(buf, "type:button\nname:UP\n\n"));
  assert(lgtv_ptr_button(buf, sizeof buf, "up") < 0);
  assert(lgtv_ptr_button(buf, sizeof buf, "UP\nname:X") < 0);
  assert(lgtv_ptr_button(buf, sizeof buf, "") < 0);
  assert(lgtv_ptr_move(buf, sizeof buf, -5, 12) > 0 && !strcmp(buf, "type:move\ndx:-5\ndy:12\ndown:0\n\n"));

  // List scan, fed one byte at a time to cross every chunk boundary; nested objects and escapes ignored
  const char *frame =
    "{\"type\":\"response\",\"id\":\"42\",\"payload\":{\"returnValue\":true,\"launchPoints\":["
    "{\"id\":\"netflix\",\"title\":\"Netflix\",\"params\":{\"id\":\"inner\"},\"icons\":[\"a\",\"b\"]},"
    "{\"title\":\"Say \\\"hi\\\"\", \"id\" : \"com.x.app\"}],"
    "\"devices\":[{\"id\":\"HDMI_1\",\"label\":\"HDMI 1\"}]}}";
  lgtv_scan_t sc;
  lgtv_scan_init(&sc, on_item, NULL);
  for (const char *c = frame; *c; c++) lgtv_scan_feed(&sc, c, 1);
  assert(!strcmp(got, "netflix=Netflix;com.x.app=Say \"hi\";HDMI_1=HDMI 1;"));
  assert(!strcmp(sc.top_id, "42"));
  assert(sc.depth == 0);

  puts("test_proto: all passed");
  return 0;
}
