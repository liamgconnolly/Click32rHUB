from hub2tv import CHUNK, DIAL, KEY_MAP, KEYS, KNOBS, OUT_LEN, ROLLERS, decode, image_packets, view
import icons


def frame(tag, event, vals):
    return bytes([0x01, tag, 0, 0, event, len(vals), *vals])


def test_keys_rising_edge_only():
    s = {}
    down = [0] * 15
    down[view(1)] = 1  # second key from the left in the top row, as seen by the user
    assert decode(KEYS, frame(0x34, 0x02, down), s) == ["UP"]
    assert decode(KEYS, frame(0x34, 0x02, down), s) == []  # held, no repeat
    assert decode(KEYS, frame(0x34, 0x02, [0] * 15), s) == []  # release


def test_dial_and_knobs():
    assert decode(DIAL, frame(0x44, 0x03, [0]), {}) == ["VOLUMEUP"]
    assert decode(DIAL, frame(0x44, 0x03, [1]), {}) == ["VOLUMEDOWN"]
    assert decode(DIAL, frame(0x44, 0x04, [1]), {}) == ["MUTE"]
    assert decode(DIAL, frame(0x44, 0x04, [0]), {}) == []
    assert decode(KNOBS, frame(0x2A, 0x00, [1, 0xFF, 0xFF]), {}) == ["RIGHT"]
    assert decode(KNOBS, frame(0x2A, 0x00, [0xFF, 0, 0xFF]), {}) == ["UP"]
    assert decode(KNOBS, frame(0x2A, 0x00, [0xFF, 0xFF, 1]), {}) == ["FASTFORWARD"]
    s = {}
    assert decode(KNOBS, frame(0x2A, 0x00, [0xFF, 1, 0xFF]), s) == ["DOWN"]
    assert decode(KNOBS, frame(0x2A, 0x00, [0xFF, 1, 0xFF]), s) == []  # within 1/15 s: dropped
    assert decode(KNOBS, frame(0x2A, 0x03, [1, 0, 0]), {}) == ["ENTER"]
    assert decode(KNOBS, frame(0x2A, 0x03, [0, 1, 0]), {}) == ["BACK"]
    assert decode(KNOBS, frame(0x2A, 0x03, [0, 0, 1]), {}) == ["PLAYPAUSE"]
    assert decode(ROLLERS, frame(0x2A, 0x01, [1, 0xFF]), {}) == ["DOWN"]
    assert decode(ROLLERS, frame(0x2A, 0x01, [0xFF, 0]), {}) == ["LEFT"]


def test_ignores_other_reports():
    assert decode(KEYS, bytes([0x02, 0x34, 0, 0, 2, 0]), {}) == []
    assert decode(KNOBS, b"\x01", {}) == []


def test_roller_frames_captured_on_hardware():
    # TR-001 run 1 (2026-12-13): 01 2a 04 00 01 02 r1 r2, zero padded to 64 bytes
    def cap(r1, r2):
        return bytes([0x01, 0x2A, 0x04, 0x00, 0x01, 0x02, r1, r2]).ljust(64, b"\0")
    assert decode(ROLLERS, cap(0x01, 0xFF), {}) == ["DOWN"]
    assert decode(ROLLERS, cap(0x00, 0xFF), {}) == ["UP"]
    assert decode(ROLLERS, cap(0xFF, 0x01), {}) == ["RIGHT"]
    assert decode(ROLLERS, cap(0xFF, 0x00), {}) == ["LEFT"]


def test_icons_are_baseline_72px_jpegs_and_chunk_right():
    from PIL import Image
    import io
    for name in KEY_MAP.values():
        data = icons.jpeg(name, rotate_180=True)
        img = Image.open(io.BytesIO(data))
        assert img.size == (72, 72) and not img.info.get("progressive")
        pkts = image_packets(7, data)
        assert all(len(p) == OUT_LEN and p[:2] == b"\x02\x36" and p[6] == 7 for p in pkts)
        assert [p[7] for p in pkts] == [0] * (len(pkts) - 1) + [1]
        assert b"".join(p[8:8 + (p[4] | p[5] << 8)] for p in pkts) == data
        assert all((p[4] | p[5] << 8) <= CHUNK for p in pkts)


def test_volume_steps_coalesce_into_one_set_volume():
    import asyncio
    import hub2tv

    class TV:
        def __init__(self):
            self.calls, self.tv_state = [], type("S", (), {"volume": 10})()

        async def volume_up(self):
            self.calls.append("up")
            await asyncio.sleep(0.01)

        async def volume_down(self):
            self.calls.append("down")

        async def set_volume(self, v):
            self.calls.append(v)
            await asyncio.sleep(0.01)

    async def spin():
        tv = TV()
        await asyncio.gather(*(hub2tv.send(tv, "VOLUMEUP") for _ in range(6)))
        return tv.calls

    calls = asyncio.run(spin())
    assert calls == [16]  # six steps queued before the first send: one set_volume to 10 + 6


def test_hold_right_repeats_until_release():
    from hub2tv import key_repeats
    ms = 1_000_000
    right = [k for k, v in KEY_MAP.items() if v == "RIGHT"][0]
    s, down = {}, [0] * 15
    down[view(right)] = 1
    assert decode(KEYS, frame(0x34, 0x02, down), s) == ["RIGHT"]
    assert key_repeats(s, 0) == []  # armed
    assert key_repeats(s, 399 * ms) == []
    assert key_repeats(s, 400 * ms) == ["RIGHT"]
    assert key_repeats(s, 450 * ms) == []
    assert key_repeats(s, 500 * ms) == ["RIGHT"]
    decode(KEYS, frame(0x34, 0x02, [0] * 15), s)
    assert key_repeats(s, 600 * ms) == []  # released
    ok = [k for k, v in KEY_MAP.items() if v == "ENTER"][0]
    down = [0] * 15
    down[view(ok)] = 1
    decode(KEYS, frame(0x34, 0x02, down), s)
    assert key_repeats(s, 0) == [] and key_repeats(s, 10_000 * ms) == []  # OK never repeats


def test_app_colours():
    from hub2tv import app_colour, scale
    assert app_colour("netflix") == (229, 9, 20)
    assert app_colour("com.webos.app.hdmi2") == (255, 255, 255)
    assert app_colour(None) == (255, 255, 255)
    assert scale((255, 0, 100), 0.12) == (31, 0, 12)


def test_knob_brightness_eases_and_goes_dark():
    from hub2tv import KNOB_MAX, knob_step, knob_target
    assert knob_target([], 10.0) == 0.0
    assert 0 < knob_target([9.9], 10.0) < knob_target([10.0 - i * 0.02 for i in range(20)], 10.0) <= KNOB_MAX
    level, steps = 0.0, []
    for _ in range(10):
        level = knob_step(level, KNOB_MAX)
        steps.append(level)
    assert all(b - a < 0.16 for a, b in zip([0.0] + steps, steps))  # no big jumps
    for _ in range(60):
        level = knob_step(level, 0.0)
    assert level == 0.0


def test_fixed_app_keys_and_logo():
    import io
    from PIL import Image
    import icons
    from hub2tv import APP_KEYS, KEY_MAP
    assert APP_KEYS == [3, 4, 8, 9, 13, 14]
    assert KEY_MAP[3] == "APP:com.apple.appletv" and KEY_MAP[14] == "APP:com.peacock.tv"
    assert KEY_MAP[0] == "POWER" and KEY_MAP[12] == "BACK"
    logo = io.BytesIO()
    Image.new("RGB", (130, 80), (0, 200, 0)).save(logo, "PNG")
    key = Image.open(io.BytesIO(icons.app_jpeg("Hulu", logo.getvalue())))
    assert key.size == (72, 72) and key.getpixel((36, 36))[1] > 150  # logo fills the key
    assert icons.app_jpeg("Hulu", None)[:2] == b"\xff\xd8"


def test_dial_screen_is_a_240px_baseline_jpeg():
    from PIL import Image
    import io
    data = icons.dial_jpeg(37, False, (229, 9, 20), "playing")
    img = Image.open(io.BytesIO(data))
    assert img.size == (240, 240) and not img.info.get("progressive")
    pkts = image_packets(0, data, 0x45)
    assert pkts[0][:2] == b"\x02\x45" and b"".join(p[8:8 + (p[4] | p[5] << 8)] for p in pkts) == data


def test_more_pages_and_holds():
    import hub2tv
    from hub2tv import KEY_MAP, key_repeats, local
    assert local("MORE") and KEY_MAP[3] == "REWIND" and KEY_MAP[9] == "INPUT"
    local("MORE")
    assert KEY_MAP[2] == "CLOSE" and KEY_MAP[9] == "SOUNDOUT" and KEY_MAP[14] == "RESET"
    assert local("CLOSE") and KEY_MAP[3] == "APP:com.apple.appletv" and KEY_MAP[2] == "MORE"
    down = [0] * 15
    down[0] = 1  # POWER
    hub2tv.tv_on[0] = False
    assert decode(KEYS, frame(0x34, 0x02, down), {}) == ["POWER"]  # switching on is one tap
    hub2tv.tv_on[0] = True
    s = {}
    assert decode(KEYS, frame(0x34, 0x02, down), s) == []  # switching off needs a hold
    assert key_repeats(s, 0) == [] and key_repeats(s, 400_000_000) == []
    assert key_repeats(s, 500_000_000) == ["POWER"] and key_repeats(s, 2_000_000_000) == []  # acts once
    hub2tv.tv_on[0] = False


def test_connect_shows_tv_on_without_a_later_state_event(tmp_path, monkeypatch):
    import asyncio
    import types
    import hub2tv
    monkeypatch.setattr(hub2tv, "KEY_FILE", tmp_path / "key")
    monkeypatch.setattr(hub2tv, "MAC_FILE", tmp_path / "mac")
    hub2tv.tv_on[0] = False

    async def connect():
        pass  # state callbacks already ran inside here in real life; none come afterwards
    client = types.SimpleNamespace(connect=connect, client_key="k", mac_addresses={}, is_connected=lambda: True,
                                   tv_state=types.SimpleNamespace(is_on=True))
    assert asyncio.run(hub2tv.connect(client)) and hub2tv.tv_on[0]
    hub2tv.tv_on[0] = False


def test_refused_handshakes_mean_off_after_10_s(monkeypatch):
    import asyncio
    import types
    import hub2tv
    clock, log = [0.0], []

    async def answers(host):
        return True  # Active Standby: port 3001 open

    async def refused(client, tries=3):
        return False  # every handshake gets CLOSE 1008

    async def sleep(s):
        clock[0] += s
        log.append((clock[0], hub2tv.tv_on[0]))
        if clock[0] > 20:
            raise asyncio.CancelledError
    monkeypatch.setattr(hub2tv, "tv_answers", answers)
    monkeypatch.setattr(hub2tv, "connect", refused)
    monkeypatch.setattr(hub2tv.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(hub2tv.asyncio, "sleep", sleep)
    hub2tv.tv_on[0] = True
    client = types.SimpleNamespace(is_connected=lambda: False, host="tv")
    try:
        asyncio.run(hub2tv.watch_tv(client))
    except asyncio.CancelledError:
        pass
    assert all(on for t, on in log if t <= 10) and not log[-1][1]  # held for 10 s, then off
    hub2tv.tv_on[0] = False
