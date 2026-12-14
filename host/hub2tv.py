#!/usr/bin/env python3
"""TR-001 (gate G0) PC proof: MasterHUB input -> LG webOS TV over Wi-Fi.

  uv run hub2tv.py --tv <TV IP>           run; first run asks you to accept pairing on the TV
  uv run hub2tv.py --dry                 no TV: print decoded events only

Writes press timings to presses.csv. The pairing key goes to tv_key.txt (gitignored, never commit it).
Quit the official MasterHUB app, HubDeck and OpenMasterHUB first: only one program can drive the hub.
Windows and Linux. macOS is not supported here: it never sends SET_IDLE, so the rollers stay silent.
"""
import argparse
import asyncio
import csv
import pathlib
import queue as thread_queue
import threading
import time

import hid

VID = 0x2516
KEYS, DIAL, KNOBS, ROLLERS, BASE = 0x01FE, 0x0206, 0x0202, 0x0204, 0x01F6
NAMES = {KEYS: "keys", DIAL: "dial", KNOBS: "knobs", ROLLERS: "rollers", BASE: "base"}  # base: hot-plug only
# Software mode on (keys/dial only). Never send the "00" form and never read a feature report from
# these two modules before this: both can wedge the module until it is reseated (hubdeck PROTOCOL.md).
SOFTWARE_MODE = {KEYS: [0x03, 0x3A, 0x01], DIAL: [0x03, 0x49, 0x01]}
FEATURE_LEN = 32  # report id + 31 bytes
BACKLIGHT = {DIAL: 0x44}  # feature 03 <cmd> 0..100; never 0, it can wedge the module (hubdeck)
# The keys' 03 34 N had no visible effect on hardware (2026-12-14), so key images are dimmed in icons.KEY_LEVEL.
SCREEN_LEVEL = 60  # --brightness

# Draft button map (F10, for Liam to change). Keys: index 0 is top-left as you look at the hub, 5 per row.
ROTATED_180 = False  # --rotate180 if the keys module sits upside down in the base
KEY_MAP = {  # volume and mute live on the dial; columns 4 and 5 hold six fixed apps
    0: "POWER", 1: "UP",
    5: "LEFT", 6: "ENTER", 7: "RIGHT",
    10: "HOME", 11: "DOWN", 12: "BACK",
}
APPS = {  # Liam's six, alphabetical in reading order; ids are the TV's launch point ids
    3: ("Apple TV", "com.apple.appletv"), 4: ("HBO Max", "com.wbd.stream"),
    8: ("Hulu", "hulu"), 9: ("Netflix", "netflix"),
    13: ("Paramount+", "com.cbs-all-access.webapp.prod"), 14: ("Peacock", "com.peacock.tv"),
}
APP_KEYS = list(APPS)
KEY_MAP.update({idx: "APP:" + app_id for idx, (_, app_id) in APPS.items()})
APP_NAME = {app_id: name for name, app_id in APPS.values()}
# Key 2 opens the MORE pages: TV and hub controls in columns 4-5, the nav keys stay put.
PAGES = [  # the gear steps main -> MORE 1 -> MORE 2 -> main (Liam 2026-12-14)
    {2: "MORE", **{idx: "APP:" + app_id for idx, (_, app_id) in APPS.items()}},
    {2: "MORE", 3: "REWIND", 4: "FASTFORWARD", 8: "PLAYPAUSE", 9: "INPUT", 13: "MENU", 14: "SETTINGS"},
    {2: "CLOSE", 3: "SCREEN", 4: "DIM", 8: "SNDMODE", 9: "SOUNDOUT", 13: "OLED", 14: "RESET"},
    # Probe on the C5 (2026-12-14): picture mode writes are ignored, sleepTimer is refused, captions did nothing.
]
PAGE_KEYS = list(PAGES[0])
KEY_MAP.update(PAGES[0])
page = {"n": 0, "used": 0.0}  # open page, last input time (back to main after PAGE_IDLE_S)
PAGE_IDLE_S = 30
sublabel = {}  # action -> live state shown under its name (current input, DIM level, ...)
DIM_LEVELS = {"LOW": 35, "MED": 60, "HIGH": 100}
SOUND_OUTPUTS = {"tv_speaker": "TV", "external_arc": "ARC", "bt_soundbar": "BT"}
SETTING_OF = {"SNDMODE": "SOUND MODE", "OLED": "OLED LIGHT"}
POWER_OFF_HOLD = True  # Liam 2026-12-14: switching off needs a 0.5 s hold, switching on stays one tap
HOLD_NS = {"RESET": 1_000_000_000, "POWER": 500_000_000}
tv_on = [False]  # from the TV's power state; read by the key reader to decide whether POWER needs a hold


def hold_ns(name):
    """How long `name` must be held before it acts, or None if it acts on press."""
    if name == "POWER" and not (POWER_OFF_HOLD and tv_on[0]):
        return None
    return HOLD_NS.get(name)


def set_tv_on(on):
    """Repaint for the TV's state when it changes; while off, only POWER shows and works."""
    if on != tv_on[0]:
        tv_on[0] = on
        if not on and page["n"]:
            show_page(0)
        leds.put(("tv", on))
        print("TV on" if on else "TV off: keypad shows POWER only")


def show_page(n):
    page["n"] = n
    for idx, name in PAGES[n].items():
        if name:
            KEY_MAP[idx] = name
        else:
            KEY_MAP.pop(idx, None)
    sublabel["MORE"] = f"{n} / {len(PAGES) - 1}" if n else "SETTINGS"
    sublabel["CLOSE"] = f"{n} / {n}"
    leds.put(("keys", PAGE_KEYS))


def local(action):
    """Hub-side actions on the main loop. Returns True if the action needs nothing from the TV."""
    page["used"] = time.monotonic()
    if action in ("MORE", "CLOSE"):
        show_page((page["n"] + 1) % len(PAGES))
        return True
    if action == "DIM":
        names = list(DIM_LEVELS)
        level = names[(names.index(sublabel.get("DIM", "MED")) + 1) % len(names)]
        sublabel["DIM"] = level
        leds.put(("dim", DIM_LEVELS[level]))
        return True
    if action == "RESET":
        RESET_GEN[0] += 1
        leds.put(("reset", None))
    return False
app_info = {}  # app id -> (title, icon PNG bytes or None), filled from the TV's launch points


OUT_LEN, CHUNK = 320, 312  # keys output report (incl. report id) and JPEG bytes per packet


def image_packets(idx, data, cmd=0x36):
    """Image upload: output report 02 <cmd> seq(LE16) len(LE16) idx last + JPEG chunk (hubdeck PROTOCOL.md).
    cmd 0x36 = one 72x72 key, 0x45 = the dial's 240x240 screen (idx 0)."""
    pkts = []
    for seq, off in enumerate(range(0, len(data), CHUNK)):
        part = data[off:off + CHUNK]
        last = off + CHUNK >= len(data)
        hdr = bytes([0x02, cmd, seq & 0xFF, seq >> 8, len(part) & 0xFF, len(part) >> 8, idx, int(last)])
        pkts.append((hdr + part).ljust(OUT_LEN, b"\0"))
    return pkts


def view(i):
    """Module key index <-> index as seen by the user (the 180 degree turn is its own inverse)."""
    return 14 - i if ROTATED_180 else i


KNOB_NAV_GAP_S = 1 / 15  # knobs 1 and 2: at most ~15 menu moves a second (Liam 2026-12-14)


def decode(pid, report, state):
    """One input report -> list of action names. `state` keeps the last key snapshot."""
    if len(report) < 6 or report[0] != 0x01:
        return []
    tag, event, count = report[1], report[4], report[5]
    vals = list(report[6:6 + count])
    if pid == KEYS and tag == 0x34 and event == 0x02:
        old = state.get("keys", [0] * count)
        state["keys"] = vals
        return [KEY_MAP[view(i)] for i, v in enumerate(vals)
                if v and not old[i] and view(i) in KEY_MAP and hold_ns(KEY_MAP[view(i)]) is None]
    if pid == DIAL and tag == 0x44:
        if event == 0x03 and vals:
            return ["VOLUMEUP" if vals[0] == 0 else "VOLUMEDOWN"]
        if event == 0x04 and vals and vals[0] == 1:
            return ["MUTE"]
    if pid == KNOBS and tag == 0x2A:
        # Knob 1: right / left, press OK. Knob 2: down / up, press BACK. Knob 3: fast-forward / rewind, press play/pause.
        if event == 0x00:  # turn: 0xFF none, 1 clockwise, anything else counter-clockwise
            pairs = [("RIGHT", "LEFT"), ("DOWN", "UP"), ("FASTFORWARD", "REWIND")]
            out, now = [], time.monotonic()
            for i, v in enumerate(vals[:3]):
                if v == 0xFF:
                    continue
                if i < 2 and now - state.get(("nav", i), -1.0) < KNOB_NAV_GAP_S:
                    continue  # fast spin: drop the excess instead of queueing a tail of menu moves
                state[("nav", i)] = now
                out.append(pairs[i][0] if v == 1 else pairs[i][1])
            return out
        if event == 0x03:
            return [("ENTER", "BACK", "PLAYPAUSE")[i] for i, v in enumerate(vals[:3]) if v == 1][:1]
    if pid == ROLLERS and tag == 0x2A and event == 0x01:  # not in the fitted layout; PC test only
        # Like knobs: 0xFF none, 1 one way, 0 the other (seen on hardware 2026-12-13).
        pairs = [("DOWN", "UP"), ("RIGHT", "LEFT")]
        return [pairs[i][0] if v == 1 else pairs[i][1] for i, v in enumerate(vals[:2]) if v != 0xFF]
    return []


REPEAT = {"UP", "DOWN", "LEFT", "RIGHT", "VOLUMEUP", "VOLUMEDOWN", "REWIND", "FASTFORWARD"}  # hold to repeat, like a TV remote
REPEAT_DELAY_NS, REPEAT_EVERY_NS = 400_000_000, 100_000_000


def key_repeats(state, now):
    """Actions due from held keys (repeats, and hold-to-act keys once). Call on read timeouts; `state` is decode()'s."""
    nxt = state.setdefault("next", {})
    held = {i for i, v in enumerate(state.get("keys", []))
            if v and (KEY_MAP.get(view(i)) in REPEAT or hold_ns(KEY_MAP.get(view(i))) is not None)}
    for i in list(nxt):
        if i not in held:
            del nxt[i]
    due = []
    for i in held:
        name = KEY_MAP[view(i)]
        if i not in nxt:  # just pressed: decode() already sent a repeat key's first step
            nxt[i] = now + (REPEAT_DELAY_NS if name in REPEAT else hold_ns(name))
        elif now >= nxt[i]:
            due.append(name)
            nxt[i] = nxt[i] + REPEAT_EVERY_NS if name in REPEAT else float("inf")  # a hold acts once
    return due


LED_GROUP = {BASE: 0, KNOBS: 2}  # 02 2D <group> <idx> R G B <save=0>; base idx 0, knobs 0-2 (hubdeck PROTOCOL.md)
BASE_LEVEL = 0.12  # base edge dim
KNOB_WINDOW_S, KNOB_FULL_RATE, KNOB_MAX = 0.5, 50.0, 0.6  # target = detents/s over the window, full at 50/s
KNOB_ATTACK, KNOB_RELEASE, GAMMA = 0.25, 0.12, 2.2  # per 40 ms step toward the target; perceptual -> LED


def knob_target(times, now):
    """Perceived brightness 0..KNOB_MAX from spin speed (a press counts as one detent); 0 when still."""
    rate = sum(1 for t in times if now - t <= KNOB_WINDOW_S) / KNOB_WINDOW_S
    return KNOB_MAX * min(1.0, rate / KNOB_FULL_RATE) ** 0.5 if rate else 0.0


def knob_step(shown, target):
    """One smoothing step: eases toward the target instead of jumping; snaps to 0 when nearly dark."""
    nxt = shown + (target - shown) * (KNOB_ATTACK if target > shown else KNOB_RELEASE)
    return 0.0 if target == 0 and nxt < 0.02 else nxt
APP_COLOUR = {  # foreground app id (substring) -> colour; first match wins
    "netflix": (229, 9, 20), "youtube": (255, 0, 0), "disney": (20, 60, 210), "amazon": (0, 168, 225),
    "hulu": (28, 231, 131), "hbo": (100, 40, 220), "max": (100, 40, 220), "plex": (229, 160, 13),
    "spotify": (30, 215, 96), "livetv": (255, 140, 0), "hdmi": (255, 255, 255),
}
leds = thread_queue.SimpleQueue()  # ("knob", i) on knob use, ("app", app_id) on app change


def app_colour(app_id):
    return next((c for k, c in APP_COLOUR.items() if k in (app_id or "").lower()), (255, 255, 255))


def scale(rgb, level):
    return tuple(round(v * level) for v in rgb)


def led_worker():
    """Owns its own HID handles for base and knobs (a write on the reader's handle waits for its read)."""
    handles, colour = {}, (255, 255, 255)
    events = {0: [], 1: [], 2: []}  # per knob: recent event times
    shown, sent = {0: 0.0, 1: 0.0, 2: 0.0}, {0: None, 1: None, 2: None}  # eased level, last colour written

    light, level = 1.0, SCREEN_LEVEL  # HUB DIM: LED scale (1.0 at the default level), screen percent

    def lit():
        return light if tv_on[0] else 0.0  # TV off: LEDs dark

    def dial_backlight(percent):
        write_to(DIAL, bytes([0x03, BACKLIGHT[DIAL], percent]).ljust(FEATURE_LEN, b"\0"), feature=True)

    def write_to(pid, pkt, feature=False):
        dev = handles.get(pid)
        if dev is None:
            path = next((d["path"] for d in hid.enumerate(VID, pid)), None)
            if path is None:
                return
            dev = handles[pid] = hid.device()
            dev.open_path(path)
        try:
            dev.send_feature_report(pkt) if feature else dev.write(pkt)
        except OSError:
            handles.pop(pid).close()

    def out_keys(pkt):
        write_to(KEYS, pkt)

    dial, dial_sent, dial_at = None, None, 0.0  # latest dial state, last one drawn, when

    def out(pid, cmd, idx, *vals):
        dev = handles.get(pid)
        if dev is None:
            path = next((d["path"] for d in hid.enumerate(VID, pid)), None)
            if path is None:
                return
            dev = handles[pid] = hid.device()
            dev.open_path(path)
            for i in ((0,) if pid == BASE else (0, 1, 2)):  # static mode, then off/dim (new handle = maybe replugged)
                dev.write(bytes([0x02, 0x2C, LED_GROUP[pid], i, 1, 0]).ljust(64, b"\0"))
                dev.write(bytes([0x02, 0x2D, LED_GROUP[pid], i, *(scale(colour, BASE_LEVEL) if pid == BASE
                                                                   else (0, 0, 0)), 0]).ljust(64, b"\0"))
        try:
            dev.write(bytes([0x02, cmd, LED_GROUP[pid], idx, *vals, 0]).ljust(64, b"\0"))
        except OSError:
            handles.pop(pid).close()
        time.sleep(0.04)  # stay under ~25 LED reports a second

    out(BASE, 0x2D, 0, *scale(colour, BASE_LEVEL))
    out(KNOBS, 0x2D, 0, 0, 0, 0)
    while not STOP.is_set():
        try:
            kind, arg = leds.get(timeout=0.04)
        except thread_queue.Empty:
            kind = None
        now = time.monotonic()
        if kind == "knob":
            events[arg].append(now)
        elif kind == "app":
            colour = app_colour(arg)
            out(BASE, 0x2D, 0, *scale(colour, min(1.0, BASE_LEVEL * lit())))
            sent = {i: None for i in sent}  # repaint lit rings in the new colour
        elif kind == "keys":
            paint_keys(out_keys, arg)
        elif kind == "dim":  # key pixels, dial backlight, LEDs
            import icons
            icons.KEY_LEVEL, light, level = arg / 100, arg / SCREEN_LEVEL, arg
            paint_keys(out_keys, range(15))
            dial_backlight(level)
            out(BASE, 0x2D, 0, *scale(colour, min(1.0, BASE_LEVEL * lit())))
            sent = {i: None for i in sent}
        elif kind == "ready":  # our handle to a replugged module is stale; reopen it on the next write
            if arg in handles:
                handles.pop(arg).close()
            if arg == DIAL:
                dial_sent = None
            elif arg == KNOBS:
                sent = {i: None for i in sent}
            elif arg == BASE:
                out(BASE, 0x2D, 0, *scale(colour, min(1.0, BASE_LEVEL * lit())))
        elif kind == "reset":  # drop every handle; readers reopen theirs, ours reopen on next write
            for dev in handles.values():
                dev.close()
            handles.clear()
            time.sleep(1.5)  # readers re-send software mode (~1.2 s) before the dial is drawn again
            dial_sent, sent = None, {i: None for i in sent}
        elif kind == "tv":  # TV switched off or on: off leaves only the POWER key lit
            import icons
            paint_keys(out_keys, range(15))
            if arg:
                dial_backlight(level)
            else:
                for pkt in image_packets(0, icons.dial_off(), 0x45):
                    write_to(DIAL, pkt)
                dial_backlight(10)  # lowest safe level: 0 can wedge the dial
            out(BASE, 0x2D, 0, *scale(colour, min(1.0, BASE_LEVEL * lit())))
            dial_sent, sent = None, {i: None for i in sent}
        elif kind == "dial":
            dial = arg
        if tv_on[0] and dial is not None and dial != dial_sent and now - dial_at >= 0.1:  # newest state, 10 frames/s at most
            import icons
            vol, muted, play, app_id = dial
            data = icons.dial_jpeg(vol, muted, colour, play, app_info.get(app_id, (None, None))[1])
            for pkt in image_packets(0, data, 0x45):
                write_to(DIAL, pkt)
            dial_sent, dial_at = dial, now
        for i in events:
            events[i] = [t for t in events[i] if now - t <= KNOB_WINDOW_S]
            shown[i] = knob_step(shown[i], knob_target(events[i], now))
            rgb = scale(colour, min(1.0, shown[i] * lit()) ** GAMMA)
            if rgb != sent[i]:
                out(KNOBS, 0x2D, i, *rgb)
                sent[i] = rgb
    for dev in handles.values():
        dev.close()


def paint_keys(write, idxs):
    """Upload the images for keys idxs (as the user sees them); unmapped keys go black."""
    import icons
    for idx in idxs:
        name = KEY_MAP.get(idx)
        if not tv_on[0]:
            data = icons.jpeg("POWER", ROTATED_180, "TURN ON", icons.STANDBY_BG) if name == "POWER" else icons.blank()
        elif name and name.startswith("APP:"):
            title, png = app_info.get(name[4:], (APP_NAME.get(name[4:], name[4:]), None))
            data = icons.app_jpeg(title, png, ROTATED_180)
        else:
            bg = icons.PAGE_BG if page["n"] and idx in PAGE_KEYS[1:] else icons.BG
            data = icons.jpeg(name, ROTATED_180, sublabel.get(name), bg) if name else icons.blank()
        for pkt in image_packets(view(idx), data):
            write(pkt)


def open_module(pid):
    """Open and initialise one module; None if it is not plugged in. Re-run after every replug."""
    path = next((d["path"] for d in hid.enumerate(VID, pid)), None)
    if path is None:
        return None
    dev = hid.device()
    dev.open_path(path)
    if pid in SOFTWARE_MODE:
        for _ in range(2):  # send twice ~600 ms apart, as hubdeck does
            dev.send_feature_report(bytes(SOFTWARE_MODE[pid]).ljust(FEATURE_LEN, b"\0"))
            time.sleep(0.6)
    if pid in BACKLIGHT:
        dev.send_feature_report(bytes([0x03, BACKLIGHT[pid], SCREEN_LEVEL]).ljust(FEATURE_LEN, b"\0"))
    if pid == KEYS:
        paint_keys(dev.write, range(15))
    return dev


STOP = threading.Event()  # set on exit: readers close their handles before Python tears down
RESET_GEN = [0]  # bumped by RESET: every module is reopened and re-initialised


def reader(pid, loop, queue, raw_log):
    """One thread per module type: (re)opens it, so a module can be pulled and reseated while running."""
    dev, state, gen = None, {}, RESET_GEN[0]
    while not STOP.is_set():
        if gen != RESET_GEN[0] and dev is not None:  # RESET: close, then reopen and re-initialise below
            dev.close()
            dev, gen = None, RESET_GEN[0]
        if dev is None:
            try:
                dev = open_module(pid)
            except OSError:
                dev = None
            if dev is None:
                STOP.wait(1)
                continue
            print(f"{NAMES[pid]}: ready")
            leds.put(("ready", pid))  # a replugged module comes back blank: redraw its screen and LEDs
            state = {}
        try:
            report = bytes(dev.read(64, 20 if state.get("next") else 200))
        except OSError as e:
            if STOP.is_set():
                break
            print(f"{NAMES[pid]}: lost ({e}), waiting for it to come back")
            dev.close()
            dev = None
            STOP.wait(0.5)  # Ctrl+C also breaks reads: give main time to set STOP before any reopen
            continue
        t = time.perf_counter_ns()
        if pid == KEYS:
            for action in key_repeats(state, t) if not report else []:
                loop.call_soon_threadsafe(queue.put_nowait, (t, NAMES[pid], action))
        if not report:
            continue
        n = 6 + report[5] if len(report) >= 6 else len(report)  # header + every value (all 15 keys)
        raw_log.write(f"{t} {NAMES[pid]} {report[:n].hex(' ')}\n")
        for action in decode(pid, report, state):
            loop.call_soon_threadsafe(queue.put_nowait, (t, NAMES[pid], action))
        if pid == KNOBS and len(report) >= 9 and report[1] == 0x2A and report[4] in (0x00, 0x03):
            for i, v in enumerate(report[6:9]):  # turn: anything but 0xFF; press: 1
                if (v != 0xFF) if report[4] == 0x00 else (v == 1):
                    leds.put(("knob", i))
        if pid == KEYS:
            key_repeats(state, t)  # arm or clear repeat timers for the new snapshot
    if dev is not None:
        dev.close()


def watchdog(main_id, ticks, log):
    """Find the ~230 ms stalls: when the event loop misses its 10 ms tick, log where the main thread is."""
    import sys
    import traceback
    while not STOP.wait(0.02):
        lag = time.perf_counter() - ticks[0]
        if lag > 0.08 and not ticks[1]:
            ticks[1] = True  # one stack per stall
            frame = sys._current_frames().get(main_id)
            log.write(f"{time.perf_counter_ns()} stall {lag * 1000:.0f} ms so far, main thread at:\n")
            log.write("".join(traceback.format_stack(frame)) if frame else "  (no frame)\n")
            log.flush()


async def tick(ticks):
    while True:
        ticks[0], ticks[1] = time.perf_counter(), False
        await asyncio.sleep(0.01)


playing = True  # assume something is playing; first knob-3 press pauses


vol = {"delta": 0, "batch": None}


async def flush_volume(client):
    """Send all volume steps queued so far as one request: a fast dial spin is one or two TV calls, not dozens."""
    try:
        while vol["delta"]:
            d, vol["delta"] = vol["delta"], 0
            if abs(d) == 1:
                await (client.volume_up() if d > 0 else client.volume_down())
                continue
            cur = client.tv_state.volume
            if cur is None:
                cur = await client.get_volume()
            target = max(0, min(100, cur + d))
            await client.set_volume(target)
            client.tv_state.volume = target  # the subscription update can lag behind the next batch
    finally:
        vol["batch"] = None


async def volume_step(client, d):
    vol["delta"] += d
    if vol["batch"] is None:
        vol["batch"] = asyncio.create_task(flush_volume(client))
    await asyncio.shield(vol["batch"])  # returns once the batch holding this step is acknowledged


async def load_app_info(tv, apps):
    """Titles and icons of the TV's apps; an icon that will not load leaves a text-only key."""
    import ssl
    import urllib.parse
    import urllib.request
    tv_tls = ssl.create_default_context()  # the TV serves icons with its self-signed cert, like the wss socket
    tv_tls.check_hostname, tv_tls.verify_mode = False, ssl.CERT_NONE

    def fetch(url, app_id):
        tls = tv_tls if urllib.parse.urlsplit(url).hostname == tv else None
        try:
            with urllib.request.urlopen(url, timeout=3, context=tls) as r:
                return r.read()
        except Exception as e:
            print(f"icon for {app_id} not loaded: {urllib.parse.urlsplit(url).netloc} {getattr(e, 'code', '')} "
                  f"{type(e).__name__}")
            return None
    for name, app_id in APPS.values():
        if app_id not in apps:
            print(f"{name} ({app_id}) is not installed on the TV; its key shows the name")
    for app_id, a in apps.items():
        url = a.get("largeIcon") or a.get("icon")
        app_info[app_id] = (a.get("title", app_id), await asyncio.to_thread(fetch, url, app_id) if url else None)


MAC_FILE = pathlib.Path(__file__).with_name("tv_mac.txt")  # gitignored, like tv_key.txt
KEY_FILE = pathlib.Path(__file__).with_name("tv_key.txt")


async def connect(client, tries=3):
    """Connect if the TV answers (it answers nothing in standby); remember its MACs for Wake-on-LAN.
    Retries briefly: right after a restart the TV can still hold the old session and close the handshake (1008)."""
    for wait in [0.4, 1.2, None][3 - tries:]:  # pauses between tries; None = last try
        try:
            await client.connect()
            break
        except Exception as e:
            if wait is None:
                print(f"TV not reachable ({e!r}); POWER wakes it")
                return False
            await asyncio.sleep(wait)
    KEY_FILE.write_text(client.client_key)
    if client.mac_addresses:
        MAC_FILE.write_text("\n".join(client.mac_addresses.values()))
    if client.is_connected():  # the first state callbacks run inside connect(), before it counts as up
        set_tv_on(bool(client.tv_state.is_on))
    return True


async def tv_answers(host):
    """True if anything listens on the TV's SSAP port. In standby the TV answers nothing at all, while an on TV
    can still refuse our handshake for a few seconds after a restart (CLOSE 1008): that is on, not off."""
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, 3001), 1.5)
    except (OSError, TimeoutError):
        return False
    w.close()
    return True


REFUSED_OFF_S = 10  # port open but every handshake refused (1008) this long = Active Standby, i.e. off


async def watch_tv(client):
    """Decide on/off while our socket is down. Nothing on the port = off (deep standby). Port open but every
    handshake refused (CLOSE 1008) = Active Standby after power_off, also off, once it lasts REFUSED_OFF_S;
    an on TV refuses only for a few seconds after a hard-killed client, so the state is held until then.
    Retries every second while the port answers (so a TV woken by its own remote is back within ~1 s),
    every 5 s when nothing answers; a handshake that works means on."""
    refused_since = None
    while True:
        if client.is_connected():
            refused_since = None
            set_tv_on(bool(client.tv_state.is_on))
            await asyncio.sleep(5)
            continue
        answers = await tv_answers(client.host)
        if not answers:
            refused_since = None
            set_tv_on(False)
        elif not await connect(client, tries=1):
            refused_since = refused_since or time.monotonic()
            if time.monotonic() - refused_since > REFUSED_OFF_S:
                set_tv_on(False)
        await asyncio.sleep(1 if answers else 5)  # a refused handshake costs the TV nothing


async def power(client):
    """POWER key: off when the TV is on, else Wake-on-LAN by every route, then reconnect."""
    if client.is_connected() and client.tv_state.is_on:
        await client.power_off()
        return
    macs = MAC_FILE.read_text().split() if MAC_FILE.exists() else None
    if not macs:
        raise RuntimeError("no TV MAC yet: connect once while the TV is on, or put it in tv_mac.txt")
    tv_net = client.host.rsplit(".", 1)[0] + ".255"  # shortcut: assumes the TV's subnet is a /24
    for target in ("255.255.255.255", tv_net, client.host):  # which one works across subnets is under test
        await client.turn_on(macs, broadcast_address=target)
    print(f"WoL sent to {len(macs)} MAC(s) via 255.255.255.255, {tv_net} and {client.host}")
    for _ in range(15):  # the TV takes a few seconds to answer after waking
        await asyncio.sleep(2)
        if await connect(client, tries=1):
            print("TV connected after WoL")
            return
    raise RuntimeError("TV did not answer within 30 s of Wake-on-LAN")


def _next(options, current):
    return options[(options.index(current) + 1) % len(options)] if current in options else options[0]


async def next_input(client):
    inputs = list((client.tv_state.inputs or {}).values())
    pool = [i for i in inputs if i.get("connected")] or inputs
    if pool:
        ids = [i["appId"] for i in pool]
        nxt = pool[ids.index(_next(ids, client.tv_state.current_app_id))]
        await client.set_input(nxt["id"])


async def next_sound_output(client):
    names = list(SOUND_OUTPUTS)
    out = client.tv_state.sound_output
    for _ in names:  # skip outputs this TV refuses (nothing on ARC, no soundbar paired)
        out = _next(names, out)
        try:
            await client.change_sound_output(out)
            return
        except Exception:
            continue


async def next_setting(client, action):
    import probe_settings as ps
    label, category, key, values = next(x for x in ps.SETTINGS if x[0] == SETTING_OF[action])
    value = _next(values, str(await ps.read(client, category, key)))  # OLED light reads back as an int
    await ps.write(client, category, key, value)
    sublabel[action] = value.upper()[:10]
    leds.put(("keys", PAGE_KEYS))


async def send(client, action):
    global playing
    if action == "POWER":
        await power(client)
    elif action.startswith("APP:"):
        await client.launch_app(action[4:])
    elif action == "PLAYPAUSE":
        await (client.pause() if playing else client.play())
        playing = not playing
    elif action in ("VOLUMEUP", "VOLUMEDOWN"):
        await volume_step(client, 1 if action == "VOLUMEUP" else -1)
    elif action == "MUTE":
        await client.set_mute(not await client.get_muted())
    elif action == "INPUT":
        await next_input(client)
    elif action == "SETTINGS":
        await client.launch_app("com.palm.app.settings")
    elif action == "SCREEN":
        await client.set_screen_state(not client.tv_state.is_screen_on)
    elif action == "SOUNDOUT":
        await next_sound_output(client)
    elif action in SETTING_OF:
        await next_setting(client, action)
    elif action == "RESET":
        await client.disconnect()
        await connect(client)
    else:
        await client.button(action)  # pointer input socket


async def main(args):
    client = None
    if not args.dry:
        from aiowebostv import WebOsClient
        key_file = KEY_FILE
        client = WebOsClient(args.tv, key_file.read_text().strip() if key_file.exists() else None)
        client.signed_manifest = False  # webOS 25/26 can drop the old signed manifest without an error
        print("connecting; accept the prompt on the TV if one appears")

        async def on_state(state):  # base colour follows the foreground app; app keys get the TV's logos
            if state.apps and not app_info:  # first launch point list
                await load_app_info(args.tv, state.apps)
                leds.put(("keys", APP_KEYS))
            set_tv_on(bool(state.is_on))  # a dropped socket is caught by watch_tv
            inputs = state.inputs or {}
            live = {"INPUT": inputs.get(state.current_app_id, {}).get("label", "TV")[:10].upper(),
                    "SOUNDOUT": SOUND_OUTPUTS.get(state.sound_output, str(state.sound_output or "--"))[:10].upper(),
                    "SCREEN": "OFF" if state.is_screen_on else "ON"}  # what a press will do
            if any(sublabel.get(k) != v for k, v in live.items()):
                sublabel.update(live)
                if page["n"]:
                    leds.put(("keys", PAGE_KEYS))
            if state.current_app_id != on_state.last:
                on_state.last = state.current_app_id
                leds.put(("app", state.current_app_id))
            play = next((m.get("playState") for m in state.media_state or []), None)
            leds.put(("dial", (state.volume, bool(state.muted), play, state.current_app_id)))
        on_state.last = None
        await client.register_state_update_callback(on_state)
        await connect(client)
        if not tv_on[0]:
            print("TV off: keypad shows POWER only")
        leds.put(("tv", tv_on[0]))  # a TV that is off at start: POWER-only keypad, dark dial and LEDs
    else:
        tv_on[0] = True  # --dry: no TV, show the normal keypad
    loop, queue = asyncio.get_running_loop(), asyncio.Queue()
    # print() blocks when stdout is a pipe that is read in batches (uv run relays it): 90-107 ms stalls.
    console = thread_queue.SimpleQueue()
    threading.Thread(target=lambda: [print(console.get()) for _ in iter(int, 1)], daemon=True).start()
    # Block-buffered files: a flush per line stalled the readers in fast spins (up to 235 ms on Windows).
    with open("raw_reports.log", "a") as raw_log, open("presses.csv", "a", newline="") as f, \
            open("stalls.log", "a") as stall_log:
        threads = [threading.Thread(target=reader, args=(pid, loop, queue, raw_log), daemon=True) for pid in NAMES]
        ticks = [time.perf_counter(), False]
        threads.append(threading.Thread(target=led_worker, daemon=True))
        threads.append(threading.Thread(target=watchdog, args=(threading.get_ident(), ticks, stall_log), daemon=True))
        for th in threads:
            th.start()
        ticker = asyncio.create_task(tick(ticks))
        watcher = asyncio.create_task(watch_tv(client)) if client else None
        print("waiting for modules (quit any other hub app if none show up)")
        out = csv.writer(f)
        if f.tell() == 0:
            out.writerow(["t_event_ns", "module", "action", "t_dequeue_ns", "t_ack_ns", "latency_ms", "error"])
        async def handle(t, module, action, t_dq):
            err = ""
            if client:
                try:
                    await send(client, action)
                except Exception as e:  # log and keep going: a dropped press is a measured failure, not a crash
                    err = repr(e)
            ack = time.perf_counter_ns()
            out.writerow([t, module, action, t_dq, ack, round((ack - t) / 1e6, 1), err])
            console.put(f"{module:8} {action:11} {(ack - t) / 1e6:6.1f} ms (queued {(t_dq - t) / 1e6:.1f}) {err}")

        # Each event is sent without waiting for the previous TV reply, so fast dial spins do not queue up.
        # Sends still leave in press order: each task reaches its socket write in the order it was started.
        tasks = set()
        try:
            while True:
                try:
                    t, module, action = await asyncio.wait_for(queue.get(), 1)
                except TimeoutError:
                    if page["n"] and time.monotonic() - page["used"] > PAGE_IDLE_S:
                        show_page(0)
                    continue
                if client and not tv_on[0] and action != "POWER":
                    continue  # TV off: the other keys and knobs do nothing
                if local(action):
                    console.put(f"{module:8} {action:11} page {page['n']}")
                    continue
                task = asyncio.create_task(handle(t, module, action, time.perf_counter_ns()))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        finally:
            STOP.set()
            for th in threads:
                th.join(2)  # readers wake within 200 ms and close their own handles


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tv", help="TV IP address")
    p.add_argument("--dry", action="store_true", help="no TV, print events only")
    p.add_argument("--brightness", type=int, default=SCREEN_LEVEL, help="key and dial screens, 10-100")
    p.add_argument("--dial-rotate", type=int, choices=[0, 90, 180, 270], default=0,
                   help="turn the dial image clockwise to match how the dial is mounted")
    p.add_argument("--app-style", choices=["panel", "full"], default="full", help="app keys: full logo or a panel matching the other keys")
    p.add_argument("--rotate180", action="store_true", help="keys module mounted upside down")
    a = p.parse_args()
    ROTATED_180 = a.rotate180
    SCREEN_LEVEL = max(10, min(100, a.brightness))
    import icons
    icons.KEY_LEVEL = SCREEN_LEVEL / 100
    icons.APP_STYLE = a.app_style
    icons.DIAL_ROTATE = a.dial_rotate
    if not a.dry and not a.tv:
        p.error("--tv is required unless --dry")
    try:
        asyncio.run(main(a))
    except KeyboardInterrupt:
        print("stopped")
