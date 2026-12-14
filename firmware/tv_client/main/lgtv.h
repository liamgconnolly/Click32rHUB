// LG webOS TV client: SSAP over wss://TV:3001, pointer input socket, Wake-on-LAN, pairing key in NVS.
// Every call returns at once; results and round-trip times are printed on the console.
// Request calls return the request id (>= 0) or -1 if the TV is not connected.
#pragma once
#include <stdbool.h>

void lgtv_init(void);            // after nvs_flash_init() and esp_netif/event loop setup
void lgtv_net_up(bool up);       // Wi-Fi got / lost an IP address
void lgtv_status(void);

// Setup (stored in NVS)
void lgtv_set_ip(const char *ip);
bool lgtv_add_mac(const char *mac); // false if malformed
void lgtv_clear_macs(void);
void lgtv_forget(void);          // erase the client key; the next connect asks the TV for pairing
void lgtv_pair(void);            // connect again now, also after a refused or timed-out prompt

// Pointer socket (no reply from the TV; the time printed is the local send time)
bool lgtv_button(const char *name); // UP DOWN LEFT RIGHT ENTER BACK HOME MENU EXIT INFO 0-9 RED ... VOLUMEUP MUTE
bool lgtv_move(int dx, int dy);
bool lgtv_click(void);

// SSAP requests
int lgtv_request(const char *uri, const char *payload_json); // payload may be NULL
int lgtv_volume_up(void);
int lgtv_volume_down(void);
int lgtv_mute_toggle(void);
int lgtv_channel_up(void);
int lgtv_channel_down(void);
int lgtv_power_off(void);
int lgtv_screen_off(void);
int lgtv_screen_on(void);
int lgtv_launch(const char *app_id);
int lgtv_switch_input(const char *input_id);
int lgtv_list_apps(void);
int lgtv_list_inputs(void);
void lgtv_wol_only(const char *kind); // one WoL kind only: bcast, subnet, unicast or tvnet
void lgtv_power_on(void);        // Wake-on-LAN (or turnOnScreen when only the screen is off)
