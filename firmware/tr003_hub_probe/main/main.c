// TR-003 / gate G1: can a full-speed USB host (ESP32-S3) enumerate and drive the whole MasterHUB tree?
// Logs every mount/unmount with descriptors, every HID input report, and a summary every 5 s on UART0.
// Puts the keys and dial modules into software mode and paints each key a distinct colour.
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_timer.h"
#include "esp_private/usb_phy.h"
#include "tusb.h"

#define MH_VID      0x2516
#define PID_BASE    0x01F6
#define PID_KEYS    0x01FE
#define PID_FADERS  0x0200
#define PID_KNOBS   0x0202
#define PID_ROLLERS 0x0204
#define PID_DIAL    0x0206

#define MAX_ADDR    (CFG_TUH_DEVICE_MAX + CFG_TUH_HUB) // hubs get addresses above CFG_TUH_DEVICE_MAX
#define KEY_COUNT   15
#define STEP_DONE   0xFF
#define FEATURE_LEN 32 // feature report 0x03, padded, including the report id

static const struct { uint16_t pid; const char *name; bool expected; } MODULES[] = {
  {PID_BASE, "base", true},   {PID_KEYS, "keys", true},   {PID_FADERS, "faders", false},
  {PID_KNOBS, "knobs", true}, {PID_ROLLERS, "rollers", true}, {PID_DIAL, "dial", true},
};

static const uint8_t KEY_RGB[KEY_COUNT][3] = {
  {255, 0, 0},   {255, 64, 0},  {255, 128, 0}, {255, 192, 0}, {255, 255, 0},
  {128, 255, 0}, {0, 255, 0},   {0, 255, 128}, {0, 255, 255}, {0, 128, 255},
  {0, 0, 255},   {128, 0, 255}, {255, 0, 255}, {255, 0, 128}, {128, 128, 128},
};

typedef struct {
  bool mounted;
  uint16_t vid, pid;
  uint8_t dev_class;
  uint32_t reports;
  char path[32];
  uint16_t cfg_len;
  uint8_t cfg[CFG_TUH_ENUMERATION_BUFSIZE];
} devinfo_t;

// One per HID interface. step: 0 = first mode command, 1 = second (600 ms later), 2..16 = key colours.
typedef struct {
  bool used, busy;
  uint8_t daddr, idx, step;
  uint16_t pid;
  uint32_t next_ms;
  uint8_t keys[KEY_COUNT];
  int8_t flash_key;   // key to flash white, -1 none
  uint8_t flash_phase; // 0 idle, 1 send white, 2 white sent, 3 send colour back, 4 colour sent
  uint8_t buf[FEATURE_LEN];
} module_t;

static devinfo_t devs[MAX_ADDR + 1];
static module_t mods[CFG_TUH_HID];

static uint32_t now_ms(void) { return (uint32_t) (esp_timer_get_time() / 1000); }

static const char *dev_name(uint16_t vid, uint16_t pid) {
  if (vid == 0x067B && pid == 0x2586) return "hub";
  if (vid != MH_VID) return "other";
  for (size_t i = 0; i < TU_ARRAY_SIZE(MODULES); i++) {
    if (MODULES[i].pid == pid) return MODULES[i].name;
  }
  return "mh-unknown";
}

static const char *speed_name(uint8_t daddr) {
  switch (tuh_speed_get(daddr)) {
    case TUSB_SPEED_FULL: return "FS";
    case TUSB_SPEED_LOW: return "LS";
    case TUSB_SPEED_HIGH: return "HS";
    default: return "??";
  }
}

// "root.3.2" = root port, then hub port 3, then hub port 2. Returns the number of hubs above the device.
static int port_path(uint8_t daddr, char *out, size_t n) {
  uint8_t ports[8];
  int k = 0;
  tuh_bus_info_t bi;
  while (k < 8 && tuh_bus_info_get(daddr, &bi) && bi.hub_addr != 0) {
    ports[k++] = bi.hub_port;
    daddr = bi.hub_addr;
  }
  int len = snprintf(out, n, "root");
  for (int i = k - 1; i >= 0 && len < (int) n; i--) len += snprintf(out + len, n - len, ".%u", ports[i]);
  return k;
}

static void print_hex(const uint8_t *p, uint16_t len) {
  for (uint16_t i = 0; i < len; i++) printf("%02X ", p[i]);
}

//--------------------------------------------------------------------+
// Mount / unmount
//--------------------------------------------------------------------+

bool tuh_enum_descriptor_configuration_cb(uint8_t daddr, uint8_t cfg_index, const tusb_desc_configuration_t *desc) {
  (void) cfg_index;
  if (daddr <= MAX_ADDR) {
    devinfo_t *d = &devs[daddr];
    d->cfg_len = tu_min16(tu_le16toh(desc->wTotalLength), sizeof(d->cfg));
    memcpy(d->cfg, desc, d->cfg_len);
  }
  return true;
}

static void print_config(const devinfo_t *d) {
  static const char *XFER[] = {"CTRL", "ISO", "BULK", "INT"};
  const uint8_t *p = d->cfg, *end = d->cfg + d->cfg_len;
  bool fs = (tusb_speed_t) tuh_speed_get((uint8_t) (d - devs)) == TUSB_SPEED_FULL;
  if (d->cfg_len >= 9) printf("    config value=%u bMaxPower=%u mA\n", p[5], p[8] * 2u);
  while (p + 2 <= end && p[0] >= 2 && p + p[0] <= end) {
    if (p[1] == TUSB_DESC_INTERFACE && p[0] >= 9) {
      printf("    itf %u alt %u class %02X sub %02X proto %02X eps %u\n", p[2], p[3], p[5], p[6], p[7], p[4]);
    } else if (p[1] == TUSB_DESC_ENDPOINT && p[0] >= 7) {
      uint16_t mps = (uint16_t) (p[4] | (p[5] << 8)) & 0x7FF;
      printf("      ep %02X %-4s mps %u interval %u%s\n", p[2], XFER[p[3] & 3], mps, p[6],
             (fs && mps > 64) ? "  !! >64 is illegal at full speed" : "");
    }
    p += p[0];
  }
}

void tuh_mount_cb(uint8_t daddr) {
  tusb_desc_device_t dd;
  if (daddr > MAX_ADDR || !tuh_descriptor_get_device_local(daddr, &dd)) {
    printf("[%lu] MOUNT addr=%u (no device descriptor)\n", now_ms(), daddr);
    return;
  }
  devinfo_t *d = &devs[daddr];
  tuh_bus_info_t bi = {0};
  tuh_bus_info_get(daddr, &bi);
  d->mounted = true;
  d->vid = dd.idVendor;
  d->pid = dd.idProduct;
  d->dev_class = dd.bDeviceClass;
  d->reports = 0;
  int tier = port_path(daddr, d->path, sizeof(d->path));
  printf("[%lu] MOUNT addr=%u %04X:%04X %s speed=%s hub=%u port=%u path=%s hubs_above=%d bcdUSB=%04X class=%02X\n",
         now_ms(), daddr, d->vid, d->pid, dev_name(d->vid, d->pid), speed_name(daddr), bi.hub_addr, bi.hub_port,
         d->path, tier, dd.bcdUSB, dd.bDeviceClass);
  print_config(d);
}

void tuh_umount_cb(uint8_t daddr) {
  if (daddr > MAX_ADDR) return;
  devinfo_t *d = &devs[daddr];
  printf("[%lu] UNMOUNT addr=%u %04X:%04X %s path=%s reports=%lu\n", now_ms(), daddr, d->vid, d->pid,
         dev_name(d->vid, d->pid), d->path, d->reports);
  d->mounted = false;
}

//--------------------------------------------------------------------+
// HID: mount, input reports, feature reports
//--------------------------------------------------------------------+

static module_t *find_mod(uint8_t daddr, uint8_t idx) {
  for (size_t i = 0; i < TU_ARRAY_SIZE(mods); i++) {
    if (mods[i].used && mods[i].daddr == daddr && mods[i].idx == idx) return &mods[i];
  }
  return NULL;
}

static void arm_in(uint8_t daddr, uint8_t idx) {
  if (!tuh_hid_receive_report(daddr, idx)) {
    printf("[%lu] ERROR addr=%u idx=%u: cannot queue interrupt IN. If the device is still attached this is "
           "a FIRMWARE limit (no free DWC2 host channel / endpoint slot), see the ASSERT line above.\n",
           now_ms(), daddr, idx);
  }
}

void tuh_hid_mount_cb(uint8_t daddr, uint8_t idx, const uint8_t *desc, uint16_t desc_len) {
  uint16_t vid = 0, pid = 0;
  tuh_vid_pid_get(daddr, &vid, &pid);
  tuh_itf_info_t info = {0};
  tuh_hid_itf_get_info(daddr, idx, &info);
  printf("[%lu] HID mount addr=%u idx=%u itf=%u %s report_desc_len=%u starts: ", now_ms(), daddr, idx,
         info.desc.bInterfaceNumber, dev_name(vid, pid), desc_len);
  print_hex(desc, tu_min16(desc_len, 6));
  printf("\n");

  for (size_t i = 0; i < TU_ARRAY_SIZE(mods); i++) {
    if (!mods[i].used) {
      module_t *m = &mods[i];
      memset(m, 0, sizeof(*m));
      m->used = true;
      m->daddr = daddr;
      m->idx = idx;
      m->pid = (vid == MH_VID) ? pid : 0;
      m->flash_key = -1;
      // Keys and dial need software mode. Never read a feature report from them before it (wedges the module).
      m->step = (m->pid == PID_KEYS || m->pid == PID_DIAL) ? 0 : STEP_DONE;
      m->next_ms = now_ms();
      break;
    }
  }
  arm_in(daddr, idx); // TinyUSB already sent SET_IDLE(0) during enumeration (hid_host.c process_set_config)
}

void tuh_hid_umount_cb(uint8_t daddr, uint8_t idx) {
  module_t *m = find_mod(daddr, idx);
  if (m) m->used = false;
}

static bool send_feature(module_t *m, const uint8_t *payload, uint8_t len) {
  memset(m->buf, 0, sizeof(m->buf));
  m->buf[0] = 0x03; // report id
  memcpy(m->buf + 1, payload, len);
  printf("[%lu] SET_FEATURE addr=%u %s: ", now_ms(), m->daddr, dev_name(MH_VID, m->pid));
  print_hex(m->buf, len + 1);
  if (!tuh_hid_set_report(m->daddr, m->idx, 0x03, HID_REPORT_TYPE_FEATURE, m->buf, FEATURE_LEN)) {
    printf("-> not queued, retry in 100 ms\n");
    m->next_ms = now_ms() + 100;
    return false;
  }
  printf("-> queued\n");
  m->busy = true;
  return true;
}

static bool send_key_colour(module_t *m, uint8_t key, const uint8_t rgb[3]) {
  const uint8_t p[] = {0x37, key, rgb[0], rgb[1], rgb[2]};
  return send_feature(m, p, sizeof(p));
}

void tuh_hid_set_report_complete_cb(uint8_t daddr, uint8_t idx, uint8_t report_id, uint8_t report_type, uint16_t len) {
  (void) report_id; (void) report_type;
  module_t *m = find_mod(daddr, idx);
  if (!m) return;
  m->busy = false;
  printf("[%lu] SET_FEATURE addr=%u %s done: %s\n", now_ms(), daddr, dev_name(MH_VID, m->pid),
         len ? "OK" : "FAILED (stall or bus error)");
  if (m->step == STEP_DONE) { // key flash round trip
    if (m->flash_phase == 2) { m->flash_phase = 3; m->next_ms = now_ms() + 150; }
    else if (m->flash_phase == 4) { m->flash_phase = 0; m->flash_key = -1; }
    return;
  }
  if (m->step == 0) {
    m->step = 1;
    m->next_ms = now_ms() + 600; // the module needs the mode command twice, 600 ms apart
  } else if (m->step == 1) {
    m->step = (m->pid == PID_KEYS) ? 2 : STEP_DONE;
  } else if (++m->step >= 2 + KEY_COUNT) {
    m->step = STEP_DONE;
    printf("[%lu] keys addr=%u: all %u key colours sent\n", now_ms(), daddr, KEY_COUNT);
  }
}

// Runs the software-mode and colour sequence, one control transfer at a time per module.
static void service_modules(void) {
  for (size_t i = 0; i < TU_ARRAY_SIZE(mods); i++) {
    module_t *m = &mods[i];
    if (!m->used || m->busy || (int32_t) (now_ms() - m->next_ms) < 0) continue;
    if (m->step <= 1) {
      // 03 3A 01 / 03 49 01 only: the 00 variants and brightness 0 must never be sent
      const uint8_t mode[] = {m->pid == PID_KEYS ? 0x3A : 0x49, 0x01};
      send_feature(m, mode, sizeof(mode));
    } else if (m->step < 2 + KEY_COUNT) {
      send_key_colour(m, m->step - 2, KEY_RGB[m->step - 2]);
    } else if (m->flash_phase == 1) {
      static const uint8_t WHITE[3] = {255, 255, 255};
      if (send_key_colour(m, (uint8_t) m->flash_key, WHITE)) m->flash_phase = 2;
    } else if (m->flash_phase == 3) {
      if (send_key_colour(m, (uint8_t) m->flash_key, KEY_RGB[m->flash_key])) m->flash_phase = 4;
    }
  }
}

static void print_vals(const char *label, const uint8_t *v, uint8_t n) {
  printf("%s", label);
  for (uint8_t i = 0; i < n; i++) {
    if (v[i] == 0xFF) printf(" -");
    else printf(" %d", (int8_t) v[i]);
  }
}

// Frame: [01, tag, len lo, len hi, event, count, values...]
static void decode(module_t *m, const uint8_t *r, uint16_t len) {
  if (len < 6 || r[0] != 0x01) return;
  uint8_t tag = r[1], ev = r[4], n = (uint8_t) tu_min16(r[5], len - 6);
  const uint8_t *v = r + 6;
  printf(" | ");
  if (tag == 0x34 && ev == 0x02) {
    printf("keys down:");
    for (uint8_t k = 0; k < n && k < KEY_COUNT; k++) {
      if (v[k]) printf(" %u", k);
      if (m && v[k] && !m->keys[k] && m->step == STEP_DONE && m->flash_phase == 0) {
        m->flash_key = (int8_t) k; // flash the first newly pressed key white, then back
        m->flash_phase = 1;
        m->next_ms = now_ms();
      }
      if (m) m->keys[k] = v[k];
    }
  } else if (tag == 0x44 && ev == 0x03 && n >= 1) {
    printf("dial turn dir=0x%02X", v[0]);
  } else if (tag == 0x44 && ev == 0x04 && n >= 1) {
    printf("dial press state=%u", v[0]);
  } else if (tag == 0x2A && ev == 0x00) {
    print_vals("knobs turn", v, n);
  } else if (tag == 0x2A && ev == 0x03) {
    print_vals("knobs press", v, n);
  } else if (tag == 0x2A && ev == 0x01) {
    print_vals("rollers", v, n);
  } else {
    printf("tag=0x%02X event=0x%02X count=%u", tag, ev, r[5]);
  }
}

void tuh_hid_report_received_cb(uint8_t daddr, uint8_t idx, const uint8_t *report, uint16_t len) {
  uint16_t vid = 0, pid = 0;
  tuh_vid_pid_get(daddr, &vid, &pid);
  if (daddr <= MAX_ADDR) devs[daddr].reports++;
  printf("[%lu] IN addr=%u %s len=%u: ", now_ms(), daddr, dev_name(vid, pid), len);
  print_hex(report, len);
  decode(find_mod(daddr, idx), report, len);
  printf("\n");
  arm_in(daddr, idx);
}

void tuh_hid_report_failed_cb(uint8_t daddr, uint8_t idx, xfer_result_t result) {
  printf("[%lu] IN addr=%u idx=%u FAILED result=%d\n", now_ms(), daddr, idx, (int) result);
  if (result != XFER_RESULT_STALLED && result != XFER_RESULT_ABORTED) arm_in(daddr, idx);
}

//--------------------------------------------------------------------+
// Summary and main loop
//--------------------------------------------------------------------+

static void summary(void) {
  int ndev = 0, nhub = 0;
  for (int a = 1; a <= MAX_ADDR; a++) {
    if (devs[a].mounted) (devs[a].dev_class == TUSB_CLASS_HUB) ? nhub++ : ndev++;
  }
  printf("[%lu] SUMMARY devices=%d hubs=%d modules:", now_ms(), ndev, nhub);
  char missing[64] = "";
  for (size_t i = 0; i < TU_ARRAY_SIZE(MODULES); i++) {
    bool found = false;
    for (int a = 1; a <= MAX_ADDR; a++) {
      if (devs[a].mounted && devs[a].vid == MH_VID && devs[a].pid == MODULES[i].pid) {
        printf(" %s@%d(rx=%lu)", MODULES[i].name, a, devs[a].reports);
        found = true;
      }
    }
    if (!found && MODULES[i].expected) {
      strlcat(missing, " ", sizeof(missing));
      strlcat(missing, MODULES[i].name, sizeof(missing));
    }
  }
  printf(" missing:%s\n", missing[0] ? missing : " none");
}

static void usb_host_task(void *arg) {
  (void) arg;
  const tusb_rhport_init_t host_init = {.role = TUSB_ROLE_HOST, .speed = TUSB_SPEED_AUTO};
  if (!tusb_init(BOARD_TUH_RHPORT, &host_init)) {
    printf("ERROR: TinyUSB host init failed\n");
    vTaskDelete(NULL);
  }
  uint32_t last = now_ms();
  for (;;) {
    tuh_task_ext(10, false);
    service_modules();
    if (now_ms() - last >= 5000) {
      last = now_ms();
      summary();
    }
  }
}

void app_main(void) {
  printf("\nTR-003 MasterHUB host probe, TinyUSB %d.%d.%d, %s mode: hubs=%d devices=%d hid=%d ep_slots=%d\n",
         TUSB_VERSION_MAJOR, TUSB_VERSION_MINOR, TUSB_VERSION_REVISION,
         SINGLE_MODULE ? "SINGLE MODULE (no hub driver)" : "HUB TREE", CFG_TUH_HUB, CFG_TUH_DEVICE_MAX, CFG_TUH_HID,
         CFG_TUH_DWC2_ENDPOINT_MAX);

  // Route the internal full-speed PHY (GPIO19/20) to the OTG controller in host mode
  const usb_phy_config_t phy_conf = {
    .controller = USB_PHY_CTRL_OTG,
    .target = USB_PHY_TARGET_INT,
    .otg_mode = USB_OTG_MODE_HOST,
    .otg_speed = USB_PHY_SPEED_UNDEFINED,
  };
  usb_phy_handle_t phy;
  if (usb_new_phy(&phy_conf, &phy) != ESP_OK) {
    printf("ERROR: usb_new_phy failed\n");
    return;
  }
  xTaskCreate(usb_host_task, "usbh", 8192, NULL, configMAX_PRIORITIES - 2, NULL);
}
