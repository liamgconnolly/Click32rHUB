// TinyUSB host configuration for the TR-003 MasterHUB probe (ESP32-S3, full-speed OTG, host only)
#ifndef TUSB_CONFIG_H_
#define TUSB_CONFIG_H_

#define CFG_TUSB_OS_INC_PATH  freertos/

// 1: TinyUSB prints "<function> <line>: ASSERT FAILED" on internal errors. Needed to tell
// "no free host channel" (hcd_edpt_xfer) or "no free endpoint slot" (hcd_edpt_open) from hardware faults.
#define CFG_TUSB_DEBUG        1

#define CFG_TUH_ENABLED       1
#define CFG_TUH_MAX_SPEED     OPT_MODE_FULL_SPEED
#define BOARD_TUH_RHPORT      0

// Full configuration descriptors of hubs and modules must fit (the report descriptor read reuses it too)
#define CFG_TUH_ENUMERATION_BUFSIZE 512

#if SINGLE_MODULE
  #define CFG_TUH_HUB         0
  #define CFG_TUH_DEVICE_MAX  1
  #define CFG_TUH_HID         4
#else
  // MasterHUB tree: about 9 Prolific hubs in 3 tiers, 5 to 6 modules. Headroom on every count.
  #define CFG_TUH_HUB         12
  #define CFG_TUH_DEVICE_MAX  16
  #define CFG_TUH_HID         16
#endif

// Software endpoint slots in the DWC2 driver: one per open endpoint INCLUDING each device's EP0.
// Default 16 is too small: 9 hubs x (EP0 + INT IN) + 5 modules x (EP0 + IN + OUT) + address 0 = 34.
// These are not hardware channels: the 8 S3 channels are taken per transfer.
#define CFG_TUH_DWC2_ENDPOINT_MAX 48

#define CFG_TUH_HID_EPIN_BUFSIZE  64
#define CFG_TUH_HID_EPOUT_BUFSIZE 64

#endif
