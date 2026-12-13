// Pure protocol helpers for the LG webOS client: no ESP-IDF calls, so test/test_proto.c builds them on a PC.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define LGTV_WOL_LEN 102
#define LGTV_MACS_LEN 80 // up to 4 MACs, comma separated

// "aa:bb:cc:dd:ee:ff" or "AA-BB-..." -> 6 bytes. false if malformed.
bool lgtv_mac_parse(const char *s, uint8_t mac[6]);
// 6 x 0xFF, then the MAC 16 times
void lgtv_wol_packet(const uint8_t mac[6], uint8_t out[LGTV_WOL_LEN]);
// Adds mac (normalised to lowercase aa:bb:..) to the comma separated list if new and valid.
// Returns true if the list changed.
bool lgtv_mac_merge(char list[LGTV_MACS_LEN], const char *mac);

// Register frame, unsigned manifest, flat permission list, pairingType PROMPT. client_key may be NULL.
// Returns malloc'd text, caller frees.
char *lgtv_register_json(const char *id, const char *client_key);

// Pointer socket frames. Return length, or -1 if the name/buffer is invalid.
int lgtv_ptr_button(char *buf, size_t n, const char *name);
int lgtv_ptr_move(char *buf, size_t n, int dx, int dy);

// Streaming scan of a response for list items ({"id","title"} launch points or {"id","label"} inputs,
// at depth 4: root / payload / array / item). Works on chunks, so a 100 KB app list needs no big buffer.
typedef void (*lgtv_item_cb)(const char *id, const char *name, void *ctx);
typedef struct {
  int depth;
  bool in_str, esc, after_str;
  int slen;
  char str[96];
  char key[16];
  char id[96], name[96];
  char top_id[16]; // the frame's "id", for matching the request
  lgtv_item_cb cb;
  void *ctx;
} lgtv_scan_t;
void lgtv_scan_init(lgtv_scan_t *s, lgtv_item_cb cb, void *ctx);
void lgtv_scan_feed(lgtv_scan_t *s, const char *p, size_t n);
