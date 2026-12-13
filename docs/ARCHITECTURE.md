# MasterHUB as an LG C5 remote: architecture

Status: research write-up, 2026-12-13. Nothing here has been run against real hardware yet.
Tags: **[C]** confirmed in source code or docs (cited), **[I]** inferred or estimated.

## The short version

- The MasterHUB is **not a keyboard** and **not one USB device**. Its base holds about 9 internal USB 2.0 hubs
  (3 tiers), and every module (keys, dial, knobs, rollers, faders) is its own vendor HID device. Keys and dial do
  nothing until the host switches them into "software mode". [C]
- The LG side is well understood and already runs on ESP32s: SSAP over `wss://TV:3001` with an **unsigned**
  pairing manifest (webOS 25/26 rejects the old signed one), a second "pointer" socket for arrow/OK/back keys,
  and Wake-on-LAN for power on. IR (LG NEC codes) is a simple, line-of-sight backup. [C]
- The owner's **Elegoo ESP32 3-pack is the classic ESP32-WROOM-32** (CP2102 USB-serial). It has no USB host
  hardware, so it **cannot read the MasterHUB**. It is fine for the TV side (Wi-Fi SSAP and IR). [C]
- To host the MasterHUB from a microcontroller you need an **ESP32-S3** (full-speed USB OTG host) running
  **TinyUSB** host with nested-hub support. Espressif's own `usb_host` stack likely runs out of its 8 host
  channels on this device tree. Nobody has tried an S3 on a MasterHUB yet; that is the main risk. [C]/[I]
- Fallback host: a **Raspberry Pi Zero 2 W** running the existing Linux drivers (hubdeck / openmasterhub).
  Works on day one, but costs battery life.
- **Battery reality:** if the MasterHUB stays powered, a 1500 mAh LiFePO4 cell lasts **hours, not weeks**
  (~4–10 h). Weeks need the hub switched off and a separate wake button. [I]

## Recommended path

1. **Prove it on a PC first (no purchases).** Run hubdeck or openmasterhub on a computer and map key/dial events
   to TV commands with a small Python script using `aiowebostv` (it has the webOS 25/26 pairing fixes). This
   proves the whole loop and settles which buttons do what.
2. **Answer the hardware unknowns** while it's plugged into the PC (see "Captures needed" below). The key one is
   whether the keys and dial modules still work when forced to full-speed USB, because the ESP32-S3 is full-speed
   only.
3. **Build the TV-control firmware on the Elegoo ESP32 you already have.** SSAP + Wake-on-LAN + an IR LED. Use
   `smart-remote-plus-cyd` as the reference (classic ESP32, arduinoWebSockets, handles webOS 26 unsigned and PIN
   pairing). This code ports straight to an S3 later.
4. **Buy an ESP32-S3 board** (ESP32-S3-DevKitC-1 N16R8 or clone, ~$15; it has a separate UART port for logs, which
   matters because the native USB port is busy hosting). Bring up TinyUSB host with hubs, start with the easy
   full-speed modules (knobs/rollers), then keys/dial in software mode.
5. **Power stage last**, once real current figures are measured.

If step 2 shows the keys module won't run at full speed, or step 4 can't enumerate the hub tree, switch the host
to a Pi Zero 2 W (optionally keeping an ESP32 as a low-power IR/wake helper).

## Power drives the design

- **The MasterHUB itself is likely the biggest load.** The keys and dial modules each request 288 mA, plus ~9 hub
  chips. Whatever the host is, keeping the hub powered drains a 1500 mAh cell in hours. So the battery design is:
  hub **off** (boost converter disabled) until a wake button is pressed, then on for the session, then off after
  ~30–60 s idle. [C]/[I]
- **ESP32-S3** deep sleeps at ~10–20 µA with the hub off and wakes in ~1–2 s (Wi-Fi + TLS) or instantly for IR.
  That is what gets weeks to months per charge. [C]/[I]
- **Raspberry Pi Zero 2 W** (the Linux fallback) idles around 100–120 mA, has no real deep sleep and takes ~15–30 s
  to boot, so it can't use the switch-off trick without a long wait on every wake. Treat it as a bench/tethered
  fallback only, not the battery build. [I]
- **Raspberry Pi Pico W / Pico 2 W** (microcontroller, not Linux) is a possible alternative to the S3: its RP2040 /
  RP2350 has a full-speed USB host with TinyUSB and Wi-Fi, so it has the same full-speed and nested-hub questions
  as the S3. Its sleep current is worse than the S3's (low mA rather than µA) and ESP32 has more LG reference
  code, so the S3 stays the recommendation. [I]
- To keep the hub's draw down while on: use solid key colours rather than images, LEDs dim or off, and measure
  (see "Captures needed").

## Option comparison

| Option | MasterHUB host | TV control | Pros | Cons |
|---|---|---|---|---|
| **A. ESP32-S3 does everything** (recommended target) | S3 + TinyUSB host, nested hubs | SSAP over wss, WoL, IR LED | One cheap board, can deep-sleep with hub off | Untested on this device; full-speed risk for keys module; custom vendor-HID driver |
| B. Pi Zero 2 W | Linux + hubdeck/openmasterhub (libusb) | aiowebostv / bscpylgtv | Existing drivers work; high-speed USB; easiest software | ~100–250 mA idle, no deep sleep, boot time; battery in hours |
| C. Classic ESP32 + MAX3421E host chip | USB Host Shield library | SSAP / IR | Uses the existing board | Same full-speed limit, weak hub/multi-device support; not worth it |
| D. Tethered (no battery) | PC or Pi on USB power | any | Simplest | Not untethered |

## MasterHUB USB details

Sources: `Przemotar/hubdeck` (PROTOCOL.md, `crates/mh-protocol`), `hoxton314/openmasterhub` (docs/PROTOCOL.md,
docs/HARDWARE.md), `projectzero7/cooltek-sdk-probe`.

- **Topology:** Prolific `067b:2586` USB 2.0 hubs, ~9 of them in 3 tiers; each module is a separate device, and the
  port path tells you the slot. Upstream is USB-C. [C]
- **IDs:** VID `0x2516`. PIDs: base `0x01F6`, 15-key screen `0x01FE`, faders `0x0200`, knobs `0x0202`, rollers
  `0x0204`, dial screen `0x0206`. [C]
- **Interface:** one HID interface per device, interrupt EP1 IN and EP2 OUT. All usages are vendor `0xFF00`.
  Input report `0x01` is 63 bytes; output report `0x02` is 63 bytes (319 on keys); feature reports 31 bytes. [C]
- **Speeds:** base, faders, rollers full speed; **keys module high speed** (320-byte OUT endpoint). Dial and knobs
  not documented. [C]/[I]
- **Input frames** `[01, tag, lenLE16, event_id, count, values...]` [C]:
  - Keys: tag `0x34`, `02 0F s0..s14`, full snapshot of 15 keys on each press/release (index 0 top-left).
  - Dial: tag `0x44`, turn `03 01 dir` (0 = clockwise), press `04 01 state`.
  - Knobs: tag `0x2A`, turn `00 03 k0 k1 k2` (`0xFF` none, 1 cw), press `03 03 p0 p1 p2`.
  - Rollers: tag `0x2A`, `01 02 r1 r2`. Faders: tag `0x2A`, `02 05 v1..v5` (0–100).
- **Init:**
  - Send HID `SET_IDLE(0)` to every module (rollers stay silent without it). [C]
  - Keys / dial: feature `03 3A 01` (keys) or `03 49 01` (dial), wait ~600 ms, send again. Redo after every replug. [C]
  - **Never** read a feature report from keys/dial before software mode is on (locks the module until reseated).
    **Never** send `03 3A 00` / `03 49 00` (module may ignore software mode until power-cycled). [C]
  - No keep-alive needed. [C]
- **Output:** on the interrupt OUT endpoint (the base hangs on control-pipe SET_REPORT). LED colour
  `02 2D group idx R G B 0`; keep under ~25 updates/s. Key screens take chunked baseline JPEGs, but solid colour
  per key (`03 37 idx R G B`) avoids JPEG entirely and suits full-speed USB. [C]
- **Power:** keys and dial each request 288 mA; nothing else measured. Plain 5 V, no USB PD needed. [C]/[I]

## LG C5 control details

Sources: `Nicsilver/LGPower` (WebOsClient.kt), `home-assistant-libs/aiowebostv`, `bscpylgtv`,
`smart-remote-plus-cyd`, `esp32-webos-remote`, `lgtv-ip-control`.

- **Transport:** `wss://TV:3001/`, self-signed cert, skip verification. Fall back to `ws://TV:3000` only for old
  firmware. [C]
- **Pairing sequence:** hello → `ssap://system/getSystemInfo` → `register` with an **unsigned** manifest (flat
  `permissions` list) and `pairingType` `PROMPT` (accept on TV) or `PIN` (TV shows 8 digits; send
  `ssap://pairing/setPin`). Save `client-key` in NVS and send it on every later register. Do not re-register in a
  loop. [C]
- **Why unsigned:** webOS 26 answers the old `com.lge.test` signed manifest with "blacklisted certificate", and
  webOS 25/26 can drop it silently. You lose only `WRITE_SETTINGS`. [C]
- **Commands (main socket):** `audio/volumeUp|volumeDown|setMute`, `system/turnOff`, `tv/switchInput`,
  `system.launcher/launch {"id":...}`, `tv/channelUp|channelDown`. [C]
- **Navigation keys:** request `ssap://com.webos.service.networkinput/getPointerInputSocket`, open the returned
  `socketPath`, send text frames `type:button\nname:UP\n\n` (UP, DOWN, LEFT, RIGHT, ENTER, BACK, HOME, MENU,
  VOLUMEUP, VOLUMEDOWN, MUTE, PLAY, PAUSE...). Send volume as buttons if a soundbar is on ARC. [C]
- **Power on:** Wake-on-LAN magic packet (UDP 9) to broadcast and the TV IP, for both Wi-Fi and wired MACs, 3
  rounds 100 ms apart. TV settings: Wake on LAN / "Turn on via Wi-Fi", plus Quick Start+ / Always Ready. [C]
- **Keep sockets open** with a 10–15 s ping. Cold start from deep sleep to first key is roughly 1.5–4 s. [I]
- **TLS on ESP32:** two concurrent TLS sockets work on a classic ESP32 (reference projects do it); ~35–50 KB heap
  each. [C]/[I]
- **IR backup:** NEC, address `0x04` (`0x20DF....`). Power toggle `0x20DF10EF`, OK `0x20DF22DD` [C]. Others
  (VOL+ `20DF40BF`, VOL− `20DFC03F`, MUTE `20DF906F`, arrows, BACK) are from memory, so capture them first. [I]
- **Not suitable:** HDMI-CEC (needs a cable to the TV), ThinQ cloud (internet + latency). LG IP control (TCP 9761,
  AES keycode) is a lighter alternative but unverified on a C5. [I]

## ESP32 hardware and power

- **Host-capable chips:** ESP32-S2, S3, P4 only. Classic ESP32, C2, C3, C5, C6, H2 cannot host. On an S3, native
  USB is GPIO19 (D−) / GPIO20 (D+). [C]
- **Software:** TinyUSB host (`CFG_TUH_HUB` ≥ 9, `CFG_TUH_DEVICE_MAX` ≥ 16), with a small vendor-HID driver. ESP-IDF
  `usb_host` supports multi-level hubs from v5.4 but the S3 has 8 host channels and each device needs one, so the
  ~15-device tree likely won't fit. Reference: `davemhammer/HammerDeck` (S3 hosting a Stream Deck). [C]/[I]
- **5 V for the hub:** most S3 boards don't output 5 V on their USB port from a battery. Use a **TPS61023** boost
  (Adafruit MiniBoost 5V 1A; true output disconnect when EN is low, so a GPIO can switch the hub fully off),
  optionally an AP2553/TPS2553 current limit. Avoid MT3608 and IP5306 power-bank boards. [C]/[I]
- **LiFePO4 charging:** BQ25070 (3.5 V float) or CN3058 (3.6 V). With a 3.5–3.6 V float the cell can feed the S3's
  3V3 pin directly (S3 max 3.6 V); remove the board's power LED. Use a protected cell. [C]/[I]

```
USB-C 5V ─> BQ25070 (3.5 V float) ─┬─> LiFePO4 cell (protection, 2.5 V cutoff)
                                   ├─> ESP32-S3 3V3 pin              [wake button -> RTC GPIO]
                                   └─> TPS61023 boost (EN=GPIO) ─> 5 V ─> current limit ─> MasterHUB VBUS
                                       ESP32-S3 GPIO19/20 (D−/D+) ───────────────────────────> MasterHUB D−/D+
                                       ESP32 GPIO ─> transistor ─> IR LED (optional backup / power toggle)
```

**Battery estimates** [I] (90 % usable, 85 % boost efficiency, ESP awake with Wi-Fi ~40 mA, hub current unmeasured):

| Scenario | 1500 mAh | 600 mAh |
|---|---|---|
| Hub always on, 50 mA at 5 V | ~10 h | ~4 h |
| Hub always on, 150 mA at 5 V | ~4 h | ~1.7 h |
| Hub off + wake button + deep sleep, 20 × 60 s/day | ~26 days | ~10 days |
| Same, 10 × 30 s/day | ~3 months | ~5–6 weeks |

The USB host stops in light/deep sleep and has no remote wakeup, so "press any MasterHUB key to wake" is not
possible with the hub powered down; a wake button (or a tilt/motion switch) is needed for long life.

## Captures needed (MasterHUB on a Linux PC)

1. `lsusb -t`, `lsusb -v -d 2516:`, `lsusb -v -d 067b:2586`: hub count/depth, bMaxPower, endpoint sizes for knobs
   and dial.
2. Force full speed (plug through a USB 1.1 hub) and check that keys and dial still enumerate, enter software mode,
   report keys and take `03 37` colours. **This decides whether an ESP32-S3 can work.**
3. USB-C power meter: idle, LEDs full white, screens on.
4. Optional usbmon/Wireshark capture of the init on the firmware.

## Open questions for the owner

1. Which modules do you have (15-key screen, dial, knobs, rollers, faders)?
2. Is a separate wake/power button acceptable? Without one, battery life is hours.
3. TV firmware: webOS 25 or 26 (Settings › Support › Software Update)? Is the TV wired or Wi-Fi, and is Wake on LAN
   / Quick Start+ on?
4. Do you want app launch and input switching (needs Wi-Fi SSAP) or just navigation and volume (IR is enough)?
5. Battery: cell size (18650 or 14500), capacity, protection board?

## Repos studied

Przemotar/hubdeck, hoxton314/openmasterhub, projectzero7/cooltek-sdk-probe, goniszewski/OpenStreamHub,
Nicsilver/LGPower, heroslender/lg-remote (ConnectSDK wrapper, no webOS 25/26 fixes), aiowebostv, bscpylgtv,
smart-remote-plus-cyd, esp32-webos-remote (still sends the signed manifest), lgtv-ip-control,
davemhammer/HammerDeck, hathach/tinyusb.
