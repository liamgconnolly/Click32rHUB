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
KEYS, DIAL, KNOBS, ROLLERS = 0x01FE, 0x0206, 0x0202, 0x0204
NAMES = {KEYS: "keys", DIAL: "dial", KNOBS: "knobs", ROLLERS: "rollers"}
# Software mode on (keys/dial only). Never send the "00" form and never read a feature report from
# these two modules before this: both can wedge the module until it is reseated (hubdeck PROTOCOL.md).
SOFTWARE_MODE = {KEYS: [0x03, 0x3A, 0x01], DIAL: [0x03, 0x49, 0x01]}
FEATURE_LEN = 32  # report id + 31 bytes

# Draft button map (F10, for Liam to change). Keys: index 0 is top-left as you look at the hub, 5 per row.
ROTATED_180 = False  # --rotate180 if the keys module sits upside down in the base
KEY_MAP = {  # volume and mute live on the dial; columns 4 and 5 hold the six most recent apps
    0: "POWER", 1: "UP",
    5: "LEFT", 6: "ENTER", 7: "RIGHT",
    10: "HOME", 11: "DOWN", 12: "BACK",
}
APP_KEYS = [3, 4, 8, 9, 13, 14]  # most recent first, as the user sees the keys
RECENT_FILE = pathlib.Path(__file__).with_name("recent_apps.txt")  # gitignored
SKIP_APPS = {"", "com.webos.app.home", "com.webos.app.homeconnect", "com.webos.app.livemenuplayer",
             "amazon.alexa.view"}  # Alexa is a voice overlay, not something to launch from a key
KEEP_SYSTEM = ("com.webos.app.livetv", "com.webos.app.hdmi")  # system apps that are worth a key
system_apps = set()  # launch points the TV marks systemApp (Storage Manager, Camera, ...)
app_info = {}  # app id -> (title, icon PNG bytes or None), filled from the TV's launch points


def remember_app(recent, app_id):
    """Most recent first, six at most, no launcher/home entries. Returns True if the list changed."""
    if not app_id or app_id in SKIP_APPS or (app_id in system_apps and not app_id.startswith(KEEP_SYSTEM)):
        return False
    new = [app_id] + [a for a in recent if a != app_id]
    new = new[:len(APP_KEYS)]
    changed = new != recent
    recent[:] = new
    return changed


def map_apps(recent):
    for idx in APP_KEYS:
        KEY_MAP.pop(idx, None)
    for idx, app_id in zip(APP_KEYS, recent):
        KEY_MAP[idx] = "APP:" + app_id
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


def decode(pid, report, state):
    """One input report -> list of action names. `state` keeps the last key snapshot."""
    if len(report) < 6 or report[0] != 0x01:
        return []
    tag, event, count = report[1], report[4], report[5]
    vals = list(report[6:6 + count])
    if pid == KEYS and tag == 0x34 and event == 0x02:
        old = state.get("keys", [0] * count)
        state["keys"] = vals
        return [KEY_MAP[view(i)] for i, v in enumerate(vals) if v and not old[i] and view(i) in KEY_MAP]
    if pid == DIAL and tag == 0x44:
        if event == 0x03 and vals:
            return ["VOLUMEUP" if vals[0] == 0 else "VOLUMEDOWN"]
        if event == 0x04 and vals and vals[0] == 1:
            return ["MUTE"]
    if pid == KNOBS and tag == 0x2A:
        # Knob 1: rewind / fast-forward, press play/pause. Knobs 2 and 3: pointer X / Y, press click.
        if event == 0x00:  # turn: 0xFF none, 1 clockwise, anything else counter-clockwise
            pairs = [("FASTFORWARD", "REWIND"), ("MOVE_RIGHT", "MOVE_LEFT"), ("MOVE_DOWN", "MOVE_UP")]
            return [pairs[i][0] if v == 1 else pairs[i][1] for i, v in enumerate(vals[:3]) if v != 0xFF]
        if event == 0x03:
            return [("PLAYPAUSE", "CLICK", "CLICK")[i] for i, v in enumerate(vals[:3]) if v == 1][:1]
    if pid == ROLLERS and tag == 0x2A and event == 0x01:  # not in the fitted layout; PC test only
        # Like knobs: 0xFF none, 1 one way, 0 the other (seen on hardware 2026-12-13).
        pairs = [("DOWN", "UP"), ("RIGHT", "LEFT")]
        return [pairs[i][0] if v == 1 else pairs[i][1] for i, v in enumerate(vals[:2]) if v != 0xFF]
    return []


REPEAT = {"UP", "DOWN", "LEFT", "RIGHT", "VOLUMEUP", "VOLUMEDOWN"}  # hold to repeat, like a TV remote
REPEAT_DELAY_NS, REPEAT_EVERY_NS = 400_000_000, 100_000_000


def key_repeats(state, now):
    """Actions due from held keys. Call after each keys report and on read timeouts; `state` is decode()'s."""
    nxt = state.setdefault("next", {})
    held = {i for i, v in enumerate(state.get("keys", [])) if v and KEY_MAP.get(view(i)) in REPEAT}
    for i in list(nxt):
        if i not in held:
            del nxt[i]
    due = []
    for i in held:
        if i not in nxt:
            nxt[i] = now + REPEAT_DELAY_NS  # just pressed: decode() already sent the first step
        elif now >= nxt[i]:
            due.append(KEY_MAP[view(i)])
            nxt[i] += REPEAT_EVERY_NS
    return due


BASE = 0x01F6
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

    def write_to(pid, pkt):
        dev = handles.get(pid)
        if dev is None:
            path = next((d["path"] for d in hid.enumerate(VID, pid)), None)
            if path is None:
                return
            dev = handles[pid] = hid.device()
            dev.open_path(path)
        try:
            dev.write(pkt)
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
            out(BASE, 0x2D, 0, *scale(colour, BASE_LEVEL))
            sent = {i: None for i in sent}  # repaint lit rings in the new colour
        elif kind == "keys":
            paint_keys(out_keys, arg)
        elif kind == "dial":
            dial = arg
        if dial is not None and dial != dial_sent and now - dial_at >= 0.1:  # newest state, 10 frames/s at most
            import icons
            vol, muted, play, app_id = dial
            data = icons.dial_jpeg(vol, muted, colour, play, app_info.get(app_id, (None, None))[1])
            for pkt in image_packets(0, data, 0x45):
                write_to(DIAL, pkt)
            dial_sent, dial_at = dial, now
        for i in events:
            events[i] = [t for t in events[i] if now - t <= KNOB_WINDOW_S]
            shown[i] = knob_step(shown[i], knob_target(events[i], now))
            rgb = scale(colour, shown[i] ** GAMMA)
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
        if name and name.startswith("APP:"):
            title, png = app_info.get(name[4:], (name[4:], None))
            data = icons.app_jpeg(title, png, ROTATED_180)
        else:
            data = icons.jpeg(name, ROTATED_180) if name else icons.blank()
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
    if pid == KEYS:
        paint_keys(dev.write, range(15))
    return dev


STOP = threading.Event()  # set on exit: readers close their handles before Python tears down


def reader(pid, loop, queue, raw_log):
    """One thread per module type: (re)opens it, so a module can be pulled and reseated while running."""
    dev, state = None, {}
    while not STOP.is_set():
        if dev is None:
            try:
                dev = open_module(pid)
            except OSError:
                dev = None
            if dev is None:
                STOP.wait(1)
                continue
            print(f"{NAMES[pid]}: ready")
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


POINTER_STEP = 20  # pixels per knob detent; shortcut: fixed step, add acceleration if F7 corner time fails
MOVES = {"MOVE_RIGHT": (POINTER_STEP, 0), "MOVE_LEFT": (-POINTER_STEP, 0),
         "MOVE_DOWN": (0, POINTER_STEP), "MOVE_UP": (0, -POINTER_STEP)}
playing = True  # assume something is playing; first knob-1 press pauses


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


async def load_app_info(client, apps):
    """Titles and icons of the TV's apps; an icon that will not load leaves a text-only key."""
    import urllib.parse
    import urllib.request

    def fetch(url, app_id):
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                return r.read()
        except Exception as e:
            print(f"icon for {app_id} not loaded: {urllib.parse.urlsplit(url).netloc} {getattr(e, 'code', '')} "
                  f"{type(e).__name__}")
            return None
    for app_id, a in apps.items():
        url = a.get("largeIcon") or a.get("icon")
        app_info[app_id] = (a.get("title", app_id), await asyncio.to_thread(fetch, url, app_id) if url else None)


MAC_FILE = pathlib.Path(__file__).with_name("tv_mac.txt")  # gitignored, like tv_key.txt


async def connect(client):
    """Connect if the TV answers (it answers nothing in standby); remember its MACs for Wake-on-LAN."""
    try:
        await client.connect()
    except Exception as e:
        print(f"TV not reachable ({e!r}); POWER wakes it")
        return False
    pathlib.Path(__file__).with_name("tv_key.txt").write_text(client.client_key)
    if client.mac_addresses:
        MAC_FILE.write_text("\n".join(client.mac_addresses.values()))
    return True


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
        if await connect(client):
            print("TV connected after WoL")
            return
    raise RuntimeError("TV did not answer within 30 s of Wake-on-LAN")


async def send(client, action):
    global playing
    if action == "POWER":
        await power(client)
    elif action.startswith("APP:"):
        await client.launch_app(action[4:])
    elif action in MOVES:
        await client.move(*MOVES[action])
    elif action == "CLICK":
        await client.click()
    elif action == "PLAYPAUSE":
        await (client.pause() if playing else client.play())
        playing = not playing
    elif action in ("VOLUMEUP", "VOLUMEDOWN"):
        await volume_step(client, 1 if action == "VOLUMEUP" else -1)
    elif action == "MUTE":
        await client.set_mute(not await client.get_muted())
    else:
        await client.button(action)  # pointer input socket


async def main(args):
    client = None
    if not args.dry:
        from aiowebostv import WebOsClient
        key_file = pathlib.Path(__file__).with_name("tv_key.txt")
        client = WebOsClient(args.tv, key_file.read_text().strip() if key_file.exists() else None)
        client.signed_manifest = False  # webOS 25/26 can drop the old signed manifest without an error
        print("connecting; accept the prompt on the TV if one appears")

        recent = RECENT_FILE.read_text().split() if RECENT_FILE.exists() else []
        map_apps(recent)

        async def on_state(state):  # base colour and the recent-app keys follow the foreground app
            changed = False
            if state.apps and not app_info:  # first launch point list: titles and icons, seed short history
                await load_app_info(client, state.apps)
                system_apps.update(i for i, a in state.apps.items() if a.get("systemApp"))
                seed = [i for i in state.apps if i not in system_apps and i not in SKIP_APPS]  # launcher order
                recent[:] = [i for i in recent if i not in system_apps or i.startswith(KEEP_SYSTEM)]
                recent.extend(i for i in seed if i not in recent)
                del recent[len(APP_KEYS):]
                changed = True
            if state.current_app_id != on_state.last:
                on_state.last = state.current_app_id
                leds.put(("app", state.current_app_id))
                changed |= remember_app(recent, state.current_app_id)
            play = next((m.get("playState") for m in state.media_state or []), None)
            leds.put(("dial", (state.volume, bool(state.muted), play, state.current_app_id)))
            if changed:
                RECENT_FILE.write_text("\n".join(recent))
                map_apps(recent)
                leds.put(("keys", APP_KEYS))
        on_state.last = None
        await client.register_state_update_callback(on_state)
        await connect(client)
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
                t, module, action = await queue.get()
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
    p.add_argument("--rotate180", action="store_true", help="keys module mounted upside down")
    a = p.parse_args()
    ROTATED_180 = a.rotate180
    if not a.dry and not a.tv:
        p.error("--tv is required unless --dry")
    try:
        asyncio.run(main(a))
    except KeyboardInterrupt:
        print("stopped")
