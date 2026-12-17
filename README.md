<div align="center">

<img src="docs/logo.jpg" width="800" alt="Click32rHUB banner: a mid-century TV remote morphing into a MasterHUB with labelled key screens, three glowing knobs and a dial showing volume 35">

## 
## 

**A Cooler Master MasterHUB, turned into a TV remote.**

Keys, knobs and a dial with screens that drive an LG webOS TV over Wi-Fi, first from a PC and then untethered on an
ESP32-S3 and a battery.

## 
## 

[![Licence: AGPL-3.0-or-later](https://img.shields.io/badge/licence-AGPL--3.0--or--later-blue)](LICENSE)
![Hardware: Cooler Master MasterHUB](https://img.shields.io/badge/hardware-Cooler%20Master%20MasterHUB-555)
![TV: LG webOS (tested on C5)](https://img.shields.io/badge/TV-LG%20webOS%20(tested%20on%20C5)-a50034)
![Host: Windows and Linux](https://img.shields.io/badge/host-Windows%20%7C%20Linux-0078d4)
![Firmware: ESP-IDF 6.1 on ESP32-S3](https://img.shields.io/badge/firmware-ESP--IDF%206.1%20on%20ESP32--S3-e7352c)
![Status: work in progress](https://img.shields.io/badge/status-work%20in%20progress-orange)

[What it does](#what-it-does) · [Using it](#using-it) · [How it works](#how-it-works) ·
[Principles](#principles) · [Layout](#repository-layout) · [Building](#building-and-testing) · [Roadmap](#roadmap) ·
[Licence](#licence-and-credits)

</div>

Click32rHUB makes a **Cooler Master MasterHUB** (its 15-key screen, its knobs and its dial with a round screen) into a
remote control for an **LG webOS TV**. It talks to the TV over Wi-Fi with LG's own network remote protocol: no IR, no
cloud, no app on a phone. Each key shows what it does on its own screen, and the dial shows the volume.

It is written for any LG webOS TV that accepts the network remote, but it has only been tested on one: an **LG C5** on
current firmware.

It comes in two stages:

1. **Tethered:** the hub plugs into a PC, and a Python program on the PC drives the TV. This works today.
2. **Untethered:** the hub plugs into an ESP32-S3 in a 3D-printed case with a rechargeable cell, so it sits on the
   couch with no cable. The goal is at least 10 days per charge.

> [!NOTE]
> The PC remote works on the real hub and TV. The battery version is being built: its firmware parts exist and wait for
> their first bench runs. The [roadmap](#roadmap) shows what is done. Click32rHUB is a personal project, not affiliated
> with Cooler Master or LG.

## What it does

<p align="center"><img src="docs/keypad.png" width="640" alt="The key screens and dial screen as drawn by the PC remote: POWER, arrows, OK, HOME, BACK, MORE and six app keys, and a dial showing volume 35"></p>

| Control | Main page | MORE pages |
|---|---|---|
| 15-key screen | POWER, arrows, OK, HOME, BACK, MORE and six app keys | playback, input, TV menu and settings; screen off, hub dim, sound mode, audio out, OLED light, reset |
| Knob 1 | right / left, press for OK | |
| Knob 2 | down / up, press for BACK | |
| Knob 3 | fast-forward / rewind, press for play / pause | |
| Dial | volume, press for mute; the round screen shows volume, mute and play state | |

- **POWER** turns the TV on with Wake-on-LAN at a tap, and off with a half-second hold.
- **App keys** show the TV's own app logos and open the app.
- **Hold to repeat** on arrows, volume, rewind and fast-forward, like a TV remote. Fast knob spins are capped, so menus
  do not overshoot.
- **TV off:** every key goes dark except POWER, ready to turn the TV on.
- **Lights:** the base glows dimly in the colour of the app on screen, and the knob rings light only while turned.
- **Hot-plug:** modules can be pulled and reseated while it runs.

## Using it

1. On the TV, turn on **Turn on via Wi-Fi** and **LG Connect Apps** (the names vary with the firmware;
   [firmware/tv_client/README.md](firmware/tv_client/README.md#tv-settings) lists them).
2. Plug the MasterHUB into a PC and close the official MasterHUB app, which would hold the hub.
3. Start the remote (see [Building](#building-and-testing)) and accept the pairing prompt on the TV the first time.

The pairing key stays on the PC in a file that is never committed.

## How it works

```mermaid
flowchart LR
  hub[MasterHUB modules, USB HID] --> host[PC today, ESP32-S3 later]
  host -->|key images, dial screen, LEDs| hub
  host -->|SSAP over WebSocket, Wi-Fi| tv[LG webOS TV]
  host -->|Wake-on-LAN| tv
  tv -->|volume, app, power state| host
```

1. **Hub:** each MasterHUB module is its own USB HID device. The keys and the dial are put in software mode; then key
   presses, knob turns and dial turns arrive as input reports, and the program draws every key and the dial screen as
   small JPEG images.
2. **TV:** the program pairs with the TV once and then sends buttons, volume, app launches and settings over the TV's
   SSAP WebSocket, with no signed manifest needed.
3. **State back:** the TV reports volume, mute, the app on screen and its power state, which drive the dial, the base
   colour and the TV-off screen.
4. **Power:** Wake-on-LAN turns the TV on. In standby the TV stops answering, so the program polls only while awake.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the full design: the options weighed, the USB and SSAP details, and
the ESP32 and power choices.

## Principles

- **Real hardware only.** Every claim about latency, battery life or what works on the TV comes from a run on the real
  hub and the real TV.
- **Battery life first.** On the battery build, anything that would keep the radio or the chip awake loses to a longer
  charge. The TV is checked only while the remote is in use, never to wake it up.
- **Wi-Fi only.** The TV is driven over the network. No IR blaster and no cloud service.
- **Every key says what it does.** Each key shows its function as text or as the app's own logo, so nobody has to
  learn a chart.
- **Nothing private in the repo.** No pairing keys, addresses or serial numbers are ever committed; they live in
  ignored files or in the board's flash.

## Repository layout

```text
host/                    the PC remote (uv project, Python 3.12): hub2tv.py, key and dial images, tests, TV probes
firmware/tv_client/      ESP-IDF: LG webOS client with a serial console (ESP32-S3 and classic ESP32)
firmware/tr003_hub_probe/  ESP-IDF: TinyUSB host probe for the MasterHUB on an ESP32-S3
docs/                    architecture, the logo and the key screen picture
LESSONS.md               project rules learned the hard way
```

## Building and testing

The PC remote is a [uv](https://docs.astral.sh/uv/) project in `host/`; uv fetches Python and the packages on first
run.

```powershell
cd host
uv run hub2tv.py --dry          # no TV: check every module reports events
uv run hub2tv.py --tv <TV-IP>   # accept the prompt on the TV the first time
uv run pytest                   # decoding, images, key repeat, pages, TV-off rule
```

Options: `--brightness 10-100` for the screens, `--dial-rotate 0|90|180|270` and `--rotate180` to match how the
modules are mounted. [host/README.md](host/README.md) has the details.

The firmware is built with ESP-IDF 6.1:

- [firmware/tv_client/README.md](firmware/tv_client/README.md): build, flash and console commands for the TV client.
- [firmware/tr003_hub_probe/README.md](firmware/tr003_hub_probe/README.md): the USB host probe, its wiring and its
  log.

## Roadmap

- [x] Read every MasterHUB module and draw on the key and dial screens from a PC
- [x] Drive an LG C5 over Wi-Fi: buttons, volume, apps, input, settings, Wake-on-LAN
- [x] PC remote: key images, MORE pages, knob map, LEDs, TV-off screen, hot-plug
- [ ] TV client firmware on the ESP32-S3: first bench run
- [ ] MasterHUB over USB host on the ESP32-S3: first bench run
- [ ] One firmware with everything the PC remote does
- [ ] Battery board, deep sleep and motion wake; measured days per charge
- [ ] 3D-printed case

## Licence and credits

Code: AGPL-3.0-or-later; see [LICENSE](LICENSE). Hardware design files (case, schematics, wiring), once they are
added: CERN-OHL-S-2.0; see [LICENSE-HARDWARE](LICENSE-HARDWARE). Click32rHUB is Copyright (C) 2026 Liam G. Connolly. Anyone may use,
change and share it, but changed versions, including ones run as a network service, must be shared under the same
licence.


- [Przemotar/hubdeck](https://github.com/Przemotar/hubdeck): the open MasterHUB driver whose protocol notes made this
  possible.
- [Nicsilver/LGPower](https://github.com/Nicsilver/LGPower) and
  [heroslender/lg-remote](https://github.com/heroslender/lg-remote): LG webOS TV control.
- [aiowebostv](https://github.com/home-assistant-libs/aiowebostv), [hidapi](https://github.com/trezor/cython-hidapi),
  [Pillow](https://python-pillow.org/), [TinyUSB](https://github.com/hathach/tinyusb) and
  [ESP-IDF](https://github.com/espressif/esp-idf), under their own licences.

MasterHUB is a trademark of Cooler Master; Zenith and Space Command are trademarks of their owner, shown in the banner
as a nod to the classic remote; LG and webOS are trademarks of LG Electronics. App logos shown on the keys
are fetched from the TV at run time and are never stored in this repository.
