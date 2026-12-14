# TR-003 hub probe (gate G1)

Bench firmware for an Arduino Nano ESP32 acting as a full-speed USB host for the MasterHUB. It answers one
question: can a full-speed host enumerate and drive the whole MasterHUB hub tree, including the keys module?

It logs to UART0:
- every mount and unmount: address, VID:PID, speed, parent hub and port, port path, interfaces, endpoints, bMaxPower
- every HID input report in hex, with module name, `millis()` and a decoded line
- a summary every 5 s: device count, hub count, which modules are mounted, which expected ones are missing

It puts the keys and dial modules into software mode (`03 3A 01` / `03 49 01`, sent twice 600 ms apart),
paints each of the 15 keys a different colour (`03 37 idx R G B`) and flashes a pressed key white and back.

Stack: upstream TinyUSB host (DWC2 driver) on ESP-IDF 6.1.

## Build

Tested with ESP-IDF v6.1.1 and TinyUSB commit `f2710fc64efe8ead185861ac586bd4d7cf1339c1`.

Linux:
```
# once: ESP-IDF (see Espressif's install guide), then in this folder:
git clone https://github.com/hathach/tinyusb.git tinyusb
git -C tinyusb checkout f2710fc64efe8ead185861ac586bd4d7cf1339c1

. $HOME/esp/esp-idf/export.sh
idf.py set-target esp32s3
idf.py build
```

Windows: same commands (without `export.sh`) in PowerShell after
`. C:\Espressif\tools\Microsoft.v6.1.1.PowerShell_profile.ps1` (ESP-IDF Installation Manager install; its export.ps1
fails with a missing python_env).

`-DTINYUSB_PATH=/some/other/tinyusb` uses a checkout elsewhere.

VSCodium / VS Code (Espressif's ESP-IDF extension, `espressif.esp-idf-extension`, from Open VSX or the Marketplace):
1. Install the extension, run **ESP-IDF: Configure ESP-IDF Extension**, choose **Express**, ESP-IDF **v6.1.1**.
2. Clone TinyUSB into this folder at the commit above (the two `git` lines).
3. **File > Open Folder** on this folder (`firmware/tr003_hub_probe`, not the repo root).
4. Status bar: set target **esp32s3**, then **Build** (wrench icon).
5. To flash, put the board in the ROM bootloader (below), pick its port in the status bar, set the flash
   method to **UART**, press **Flash** (lightning icon). Open the UART log with any serial terminal on the
   CP2102 port at 115200 (the extension's **Monitor** works if pointed at that port).

PlatformIO is not used: its ESP32 platform does not ship ESP-IDF 6.1, which this TinyUSB host build needs.

## Flash

The native USB-C port runs the USB host, so the firmware hides it from the PC. To flash, put the
board into the ESP32-S3 ROM bootloader every time:

1. Plug the Nano straight into the PC (no OTG adapter).
2. Short the **B1** pad to **GND**, press **RST**, remove the short. The board appears as a USB JTAG/serial device.
3. `idf.py -p /dev/ttyACM0 flash` (Windows: `idf.py -p COM5 flash`, use the port that appears).
4. Press **RST**. The firmware starts and the PC port disappears.

This overwrites the Arduino bootloader. To use the board from the Arduino IDE again, use Arduino's
recovery procedure for the Nano ESP32.

## Wiring

```
CP2102 (3.3 V levels)      Nano ESP32
  RXD  <------------------  D1 / TX (GPIO43)
  TXD  ------------------>  D0 / RX (GPIO44)
  GND  -------------------  GND
```
Terminal: 115200 8N1, for example `idf.py -p /dev/ttyUSB0 monitor` (with the CP2102 port) or PuTTY.

USB: Nano USB-C -> USB-C OTG adapter -> MasterHUB base. The hub tree gets 5 V from an external supply,
not from the Nano: the Nano cannot supply VBUS for the whole tree. Check that your adapter, or the
supply, also powers the Nano, or power the Nano from VIN. All grounds common.

## What the log looks like

```
TR-003 MasterHUB host probe, TinyUSB 0.21.0, HUB TREE mode: hubs=12 devices=16 hid=16 ep_slots=48
[812] MOUNT addr=17 067B:2586 hub speed=FS hub=0 port=0 path=root hubs_above=0 bcdUSB=0200 class=09
    config value=1 bMaxPower=100 mA
    itf 0 alt 0 class 09 sub 00 proto 00 eps 1
      ep 81 INT  mps 1 interval 255
[1530] MOUNT addr=3 2516:01FE keys speed=FS hub=19 port=2 path=root.1.2 hubs_above=2 bcdUSB=0200 class=00
    config value=1 bMaxPower=500 mA
    itf 0 alt 0 class 03 sub 00 proto 00 eps 2
      ep 81 INT  mps 64 interval 1
      ep 02 INT  mps 64 interval 1
[1534] HID mount addr=3 idx=0 itf=0 keys report_desc_len=34 starts: 06 00 FF 09 01 A1
[1535] SET_FEATURE addr=3 keys: 03 3A 01 -> queued
[1537] SET_FEATURE addr=3 keys done: OK
[4210] IN addr=3 keys len=21: 01 34 0F 00 02 0F 00 00 01 00 ... | keys down: 2
[5000] SUMMARY devices=5 hubs=9 modules: base@1(rx=0) keys@3(rx=4) knobs@4(rx=0) rollers@5(rx=12) dial@6(rx=2) missing: none
```
(Numbers above are illustrative.)

Lines to look for:
- `!! >64 is illegal at full speed` after an endpoint: the module offers a high-speed-sized endpoint at full speed.
- `ERROR ... cannot queue interrupt IN` or `<function> <line>: ASSERT FAILED`: a firmware limit,
  not hardware. `hcd_edpt_xfer` means no free host channel; `hcd_edpt_open` means no free endpoint slot
  (raise `CFG_TUH_DWC2_ENDPOINT_MAX`); "All addresses are occupied" means raise `CFG_TUH_HUB`.
- `SET_FEATURE ... FAILED`: the module stalled or did not answer the feature report.
- A module that mounts but never shows `IN` lines when used: no input reports.

## Single-module mode

For fault isolation, plug ONE module (for example keys) straight into the OTG adapter, no hubs.
This build has no hub driver at all, so a failure here is the module at full speed, not hub depth or channels:

```
idf.py -B build_single -DSINGLE_MODULE=1 build
idf.py -B build_single -p /dev/ttyACM0 flash
```
The banner says `SINGLE MODULE (no hub driver)`. Logging is the same.

## Limits found in TinyUSB (`f2710fc`)

- Host channels: the S3 core has 8. TinyUSB takes one per transfer and frees it on completion or NAK
  (`channel_alloc`, `src/portable/synopsys/dwc2/hcd_dwc2.c:365`); a NAKed interrupt IN is retried
  at its next interval, so idle modules do not hold a channel. Running out makes `hcd_edpt_xfer` fail
  (`hcd_dwc2.c:2192`), which this firmware logs.
- Endpoint slots: `CFG_TUH_DWC2_ENDPOINT_MAX` (default 16) counts every open endpoint, EP0 included.
  The full tree needs about 34, so this build sets 48.
- Hub depth: TinyUSB has no tier limit of its own; only the hub count (`CFG_TUH_HUB`) and the USB limit
  of 5 hubs in a chain apply.
