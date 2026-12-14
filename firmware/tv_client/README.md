# TV client (LG webOS over Wi-Fi)

Bench firmware for the TV half of the remote. An ESP32 joins the home Wi-Fi and controls an LG webOS TV
(tested target: LG C5, webOS 25/26) the way the LG phone apps do. There is no MasterHUB here: commands come
as text lines on the UART console, so it runs on a bare board. The MasterHUB firmware will later call the
same `lgtv_*` functions (`main/lgtv.h`) instead of the console.

What it does:
- Connects to `wss://TV:3001/` (the TV's certificate is self-signed and is not checked), registers with the
  unsigned manifest (webOS 25/26 ignore the old signed one), `pairingType` PROMPT.
- First time: the TV shows a prompt; accept it with the TV remote. The client key is stored in flash (NVS)
  and sent on every later connect, so the TV does not ask again.
- Opens the TV's pointer input socket for remote buttons (UP, ENTER, BACK, HOME, ...), pointer moves and clicks.
- Sends SSAP requests: volume, mute, channel, power off, screen off/on, launch app, switch input, list apps
  and inputs. Subscribes to the TV's power state and volume.
- Power on by Wake-on-LAN. The TV's Wi-Fi and wired MAC addresses are learned from the TV the first time it
  is connected and stored, or can be typed in.
- Pings every 5 s and reconnects by itself after a Wi-Fi drop or a TV restart (no prompt, stored key).
- Prints each request id, the reply type and the round-trip time in ms, so a bench log gives latency numbers.

Nothing personal is compiled in: Wi-Fi name and password, TV address, MACs and the client key are entered on
the console and kept only in the board's flash.

## Boards

| Board | Target | Console |
|-------|--------|---------|
| Arduino Nano ESP32 (the real target) | `esp32s3` | UART0: D1/TX = GPIO43, D0/RX = GPIO44, through an external CP2102. The native USB-C port is kept free for the MasterHUB host later. |
| ESP32-WROOM-32 dev board (for example Elegoo, CP2102 on board) | `esp32` | UART0 = the board's own USB serial port |

Nano wiring (same as `tr003_hub_probe`):
```
CP2102 (3.3 V levels)      Nano ESP32
  RXD  <------------------  D1 / TX (GPIO43)
  TXD  ------------------>  D0 / RX (GPIO44)
  GND  -------------------  GND
```
Terminal: 115200 8N1.

## Build

ESP-IDF **v6.1.1**. Two libraries are not stored in this repository; clone them into this folder (both are
git-ignored), at these commits:

```
git clone --filter=blob:none https://github.com/espressif/esp-protocols.git esp-protocols
git -C esp-protocols checkout e8532df2003ca813d9e2b91f0958dc9ff8811c32
git clone https://github.com/DaveGamble/cJSON.git cJSON
git -C cJSON checkout c859b25da02955fef659d658b8f324b5cde87be3
```
(`esp_websocket_client` 1.8.0 from esp-protocols; cJSON v1.7.19, which ESP-IDF 6 no longer ships.)
`-DESP_PROTOCOLS_PATH=...` and `-DCJSON_PATH=...` point the build at checkouts elsewhere.

Windows PowerShell with the ESP-IDF Installation Manager (EIM): activate ESP-IDF first with
`. C:\Espressif\tools\Microsoft.v6.1.1.PowerShell_profile.ps1` (export.ps1 from the esp-idf folder fails there
with a missing python_env).

Command line (Linux, or the activated PowerShell above), in this folder:
```
idf.py set-target esp32s3     # Nano ESP32
idf.py build
```
```
idf.py set-target esp32       # classic ESP32 board
idf.py build
```
`set-target` wipes the previous target's build, so switch with it; or keep both side by side with
`idf.py -B build_s3 ...` and `idf.py -B build_esp32 ...` (set-target once per folder).

VSCodium / VS Code (Espressif's ESP-IDF extension, `espressif.esp-idf-extension`, from Open VSX or the Marketplace):
1. Install the extension, run **ESP-IDF: Configure ESP-IDF Extension**, choose **Express**, ESP-IDF **v6.1.1**.
2. Clone the two libraries into this folder (the four `git` lines above, in a terminal).
3. **File > Open Folder** on this folder (`firmware/tv_client`, not the repo root).
4. Status bar: set the target (**esp32s3** for the Nano, **esp32** for the classic board), then **Build** (wrench icon).
5. Flash as below: pick the port in the status bar, flash method **UART**, **Flash** (lightning icon).
   **Monitor** opens the console (on the Nano, point it at the CP2102 port).

Host test of the protocol helpers (Wake-on-LAN packet, MAC list, registration JSON, pointer frames, list scanner),
any PC with gcc, after cloning cJSON:
```
cd test
gcc -I../main -I../cJSON test_proto.c ../main/lgtv_proto.c ../cJSON/cJSON.c -o test_proto && ./test_proto
```

## Adafruit QT Py ESP32-S3 (N4R2)

Its only USB port is the native USB, so this build puts the console and flashing on it (USB-Serial-JTAG) and
sets 4 MB flash. Use a separate build folder:
```
idf.py -B build_qtpy -DSDKCONFIG=build_qtpy/sdkconfig -DSDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.qtpy" set-target esp32s3 build
idf.py -B build_qtpy -p COM7 flash monitor
```
(use the COM port Windows shows for the board). No boot button needed while this firmware runs; if a flash ever
fails, hold BOOT, tap RESET, release BOOT and flash again. In VSCodium, run the commands above in the
extension's ESP-IDF terminal (**ESP-IDF: Open ESP-IDF Terminal**). This build cannot host the MasterHUB (the port is the console).

## Flash

Classic ESP32 board: plug it in and run `idf.py -p COM5 flash monitor` (Linux: `/dev/ttyUSB0`). The board's
CP2102 resets it into the bootloader by itself (on some boards hold **BOOT** while flashing starts).

Nano ESP32: the console is on the CP2102, and the firmware does not use the native USB port, so put the board
into the ESP32-S3 ROM bootloader every time, as for `tr003_hub_probe`:
1. Plug the Nano straight into the PC with its USB-C port.
2. Short the **B1** pad to **GND**, press **RST**, remove the short. The board appears as a USB JTAG/serial device.
3. `idf.py -p COM5 flash` (use the port that appeared; Linux `/dev/ttyACM0`).
4. Press **RST**. Open the console on the CP2102 port: `idf.py -p COM6 monitor`, PuTTY, or the extension's Monitor.

This overwrites the Arduino bootloader. To use the board from the Arduino IDE again, use Arduino's recovery
procedure for the Nano ESP32.

## TV settings

On the TV (menu names from webOS 25; older firmware has them in slightly different places):
- **Settings > General > Devices > External Devices > TV On With Mobile > Turn on via Wi-Fi: On.** Needed for
  Wake-on-LAN; on a wired TV this also wakes it over Ethernet.
- **Quick Start+: On** (Settings > General > Devices, or System > Additional Settings), and **Always Ready**
  if you use it. Keeps the network alive in standby so the TV wakes and reconnects quickly.
- **LG Connect Apps** (or "Mobile TV On" / network remote control on some firmware): On, so the TV accepts
  remote-control connections.
- Give the TV a fixed address (DHCP reservation in the router), since the firmware connects to its IP.

## First run

On the console (examples use documentation placeholders; use your own values):
```
wifi MyNetwork my-wifi-password
tv 192.0.2.10
```
The board joins Wi-Fi, connects to the TV and the TV shows a pairing prompt. Accept it with the TV remote.
The console prints `paired: client key stored`, `registered`, then `pointer socket open` with the free heap
with both TLS sockets up. After a reset or a TV restart it reconnects without a prompt.

If the prompt was refused or not answered in time, the firmware stops asking (it never prompts in a loop) and
waits for `pair`. `forget` erases the stored key; the next connect asks again. PIN pairing (the TV showing
digits to type in) is not implemented: the LG apps this follows use the prompt only.

MAC addresses for power on are learned from the TV on the first connect (`learned TV MACs: ...`). If the TV
was never connected, add them by hand: `mac 00:00:5e:00:53:01` (the TV shows them under
Settings > General > About This TV / Network).

## Commands

| Command | What it does |
|---------|--------------|
| `wifi <ssid> <password>` | Save Wi-Fi and connect. Quote an SSID with spaces: `wifi "My Net" pass` |
| `tv <ip>` | Save the TV address and reconnect |
| `mac <aa:bb:cc:dd:ee:ff>` / `mac clear` | Add a TV MAC for Wake-on-LAN (up to 4) / remove all |
| `pair` | Connect again after a refused or timed-out prompt |
| `forget` | Erase the client key (the TV asks again on the next connect) |
| `status` | Wi-Fi/TV/key/MAC state, power state, volume, free heap |
| `up` `down` `left` `right` `ok` `back` `home` `menu` `exit` `info` | Remote buttons (pointer socket) |
| `btn <NAME>` | Any pointer button: `0`-`9`, `RED` `GREEN` `YELLOW` `BLUE`, `PLAY` `PAUSE` `STOP` `REWIND` `FASTFORWARD`, `VOLUMEUP` `VOLUMEDOWN` `MUTE`, `CHANNELUP` `CHANNELDOWN`, `ASTERISK`, `CC`, `DASH`, ... |
| `move <dx> <dy>` / `click` | Pointer move / click |
| `vol+` `vol-` `mute` | `ssap://audio/volumeUp`, `volumeDown`, `setMute` (toggles from the subscribed mute state) |
| `ch+` `ch-` | `ssap://tv/channelUp`, `channelDown` |
| `on` | Wake-on-LAN (3 rounds 100 ms apart to 255.255.255.255, the subnet broadcast, the TV's IP and the TV's /24 broadcast if different, for each MAC); if only the screen is off, `turnOnScreen` instead |
| `wol <kind>` | One Wake-on-LAN kind only, to find which wakes the TV: `bcast` (255.255.255.255), `subnet` (this board's subnet broadcast), `unicast` (TV IP), `tvnet` (the TV's /24 broadcast, for a TV on another subnet) |
| `off` | `ssap://system/turnOff` |
| `screenoff` / `screenon` | `com.webos.service.tvpower/power/turnOffScreen` / `turnOnScreen` |
| `apps` / `launch <app id>` | List launch points (id and title) / launch one, e.g. `launch netflix` |
| `inputs` / `input <input id>` | List external inputs / switch, e.g. `input HDMI_1` |
| `req <ssap uri> [json]` | Any SSAP request, e.g. `req ssap://settings/getSystemSettings {"category":"picture","keys":["pictureMode"]}` |

If the TV's own speakers are not used (soundbar on ARC/optical), `vol+`/`vol-`/`mute` may be ignored; the
pointer keys `btn VOLUMEUP` / `btn VOLUMEDOWN` / `btn MUTE` reach the soundbar over CEC.

## Log and latency

```
req id=7 uri=ssap://audio/volumeUp
rsp id=7 uri=ssap://audio/volumeUp type=response rtt_ms=41
ptr button UP sent send_ms=2
power state=Active
heap with both sockets up: free=... min=... largest=...
```
(Numbers illustrative.) `rtt_ms` runs from the call (the key press) to the TV's reply. Pointer buttons get no
reply from the TV, so `send_ms` is only the local send time; measure those end to end on the TV. A request
without a reply after 10 s prints `type=timeout`.

## Not done yet

- Picture mode and sound mode pickers. LGPower sets them through a notification-alert workaround
  (`system.notifications/createAlert` + `closeAlert` with a `luna://com.webos.settingsservice/setSystemSettings`
  action), since the unsigned manifest does not get `WRITE_SETTINGS`. Reading works today with `req`.
- PIN pairing, text input (IME), brightness, the plain `ws://TV:3000` fallback (webOS 25/26 use 3001).
