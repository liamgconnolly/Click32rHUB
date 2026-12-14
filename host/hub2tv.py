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
ROTATED_180 = True  # keys module sits upside down in Liam's base: its own key 0 is at his bottom-right
KEY_MAP = {
    0: "HOME", 1: "UP", 2: "BACK", 3: "VOLUMEUP", 4: "MUTE",
    5: "LEFT", 6: "ENTER", 7: "RIGHT", 8: "VOLUMEDOWN",
    11: "DOWN",
}
KEY_COLOUR = {"HOME": (0, 80, 255), "BACK": (255, 120, 0), "ENTER": (0, 200, 0), "MUTE": (255, 0, 0)}
NAV_COLOUR, VOL_COLOUR = (255, 255, 255), (255, 0, 255)  # (160, 0, 255) showed as plain blue on the keys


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


def open_modules():
    mods = {}
    for d in hid.enumerate(VID):
        if d["product_id"] in NAMES and d["product_id"] not in mods:
            dev = hid.device()
            dev.open_path(d["path"])
            mods[d["product_id"]] = dev
    for pid, cmd in SOFTWARE_MODE.items():
        if pid in mods:
            for _ in range(2):  # send twice ~600 ms apart, as hubdeck does
                mods[pid].send_feature_report(bytes(cmd).ljust(FEATURE_LEN, b"\0"))
                time.sleep(0.6)
    if KEYS in mods:
        for idx, name in KEY_MAP.items():
            r, g, b = KEY_COLOUR.get(name, VOL_COLOUR if "VOLUME" in name else NAV_COLOUR)
            mods[KEYS].send_feature_report(bytes([0x03, 0x37, view(idx), r, g, b]).ljust(FEATURE_LEN, b"\0"))
    return mods


def reader(pid, dev, loop, queue, raw_log):
    state = {}
    while True:
        report = bytes(dev.read(64, 1000))
        if not report:
            continue
        t = time.perf_counter_ns()
        n = 6 + report[5] if len(report) >= 6 else len(report)  # header + every value (all 15 keys)
        raw_log.write(f"{t} {NAMES[pid]} {report[:n].hex(' ')}\n")
        for action in decode(pid, report, state):
            loop.call_soon_threadsafe(queue.put_nowait, (t, NAMES[pid], action))


POINTER_STEP = 20  # pixels per knob detent; shortcut: fixed step, add acceleration if F7 corner time fails
MOVES = {"MOVE_RIGHT": (POINTER_STEP, 0), "MOVE_LEFT": (-POINTER_STEP, 0),
         "MOVE_DOWN": (0, POINTER_STEP), "MOVE_UP": (0, -POINTER_STEP)}
playing = True  # assume something is playing; first knob-1 press pauses


async def send(client, action):
    global playing
    if action in MOVES:
        await client.move(*MOVES[action])
    elif action == "CLICK":
        await client.click()
    elif action == "PLAYPAUSE":
        await (client.pause() if playing else client.play())
        playing = not playing
    elif action == "VOLUMEUP":
        await client.volume_up()
    elif action == "VOLUMEDOWN":
        await client.volume_down()
    elif action == "MUTE":
        await client.set_mute(not await client.get_muted())
    else:
        await client.button(action)  # pointer input socket


async def main(args):
    mods = open_modules()
    print("found:", ", ".join(NAMES[p] for p in mods) or "nothing (is another hub app running?)")
    client = None
    if not args.dry:
        from aiowebostv import WebOsClient
        key_file = pathlib.Path(__file__).with_name("tv_key.txt")
        client = WebOsClient(args.tv, key_file.read_text().strip() if key_file.exists() else None)
        client.signed_manifest = False  # webOS 25/26 can drop the old signed manifest without an error
        print("connecting; accept the prompt on the TV if one appears")
        await client.connect()
        key_file.write_text(client.client_key)
    loop, queue = asyncio.get_running_loop(), asyncio.Queue()
    # Block-buffered files: a flush per line stalled the readers in fast spins (up to 235 ms on Windows).
    with open("raw_reports.log", "a") as raw_log, open("presses.csv", "a", newline="") as f:
        for pid, dev in mods.items():
            threading.Thread(target=reader, args=(pid, dev, loop, queue, raw_log), daemon=True).start()
        out = csv.writer(f)
        if f.tell() == 0:
            out.writerow(["t_event_ns", "module", "action", "t_dequeue_ns", "t_ack_ns", "latency_ms", "error"])
        while True:
            t, module, action = await queue.get()
            t_dq = time.perf_counter_ns()  # t_dq - t = time waiting in the queue behind earlier events
            err = ""
            if client:
                try:
                    await send(client, action)
                except Exception as e:  # log and keep going: a dropped press is a measured failure, not a crash
                    err = repr(e)
            ack = time.perf_counter_ns()
            out.writerow([t, module, action, t_dq, ack, round((ack - t) / 1e6, 1), err])
            print(f"{module:8} {action:11} {(ack - t) / 1e6:6.1f} ms (queued {(t_dq - t) / 1e6:.1f}) {err}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tv", help="TV IP address")
    p.add_argument("--dry", action="store_true", help="no TV, print events only")
    a = p.parse_args()
    if not a.dry and not a.tv:
        p.error("--tv is required unless --dry")
    asyncio.run(main(a))
