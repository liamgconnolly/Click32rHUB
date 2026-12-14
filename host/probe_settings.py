"""Which MORE-page settings work on this TV with the unsigned client? Run: uv run probe_settings.py --tv <ip>

For each setting: read it, write the next value, read it back, then put the original back. Prints PASS or FAIL.
Settings are written through the createAlert workaround (an alert whose close action calls the luna settings
service), as LG's own phone apps and bscpylgtv do, because the unsigned manifest may lack WRITE_SETTINGS.
"""
import argparse
import asyncio
import pathlib

from aiowebostv import WebOsClient

SETTINGS = [  # (label, category, key, values to try)
    ("PICTURE MODE", "picture", "pictureMode", ["standard", "cinema", "vivid", "eco", "filmMaker", "game", "sports"]),
    ("OLED LIGHT", "picture", "backlight", ["30", "60", "100"]),
    ("SOUND MODE", "sound", "soundMode", ["standard", "aiSoundPlus", "movie", "clearVoice", "music", "sports", "game"]),
    ("SLEEP TIMER", "time", "sleepTimer", ["off", "30", "60", "90", "120"]),
    ("CAPTIONS", "caption", "captionEnable", ["off", "on"]),
]
SOUND_OUTPUTS = ["tv_speaker", "external_arc", "external_optical", "bt_soundbar"]


async def luna(client, uri, params):
    """Run a luna call through an alert that is closed straight away (its onclose runs the call)."""
    action = {"uri": "luna://" + uri, "params": params}
    alert = await client.request("system.notifications/createAlert",
                                 {"message": " ", "buttons": [{"label": "", **{"onClick": action["uri"]},
                                                               "params": params}],
                                  "onclose": action, "onfail": action})
    await client.request("system.notifications/closeAlert", {"alertId": alert["alertId"]})


async def read(client, category, key):
    res = await client.request("settings/getSystemSettings", {"category": category, "keys": [key]})
    return res.get("settings", {}).get(key)


async def write(client, category, key, value):
    await luna(client, "com.webos.settingsservice/setSystemSettings", {"category": category, "settings": {key: value}})


async def probe(client, label, category, key, values):
    try:
        old = await read(client, category, key)
    except Exception as e:
        return f"FAIL {label}: read refused ({type(e).__name__}: {e})"
    new = next((v for v in values if v != old), None)
    try:
        await write(client, category, key, new)
        await asyncio.sleep(1.5)
        got = await read(client, category, key)
    except Exception as e:
        return f"FAIL {label}: write refused ({type(e).__name__}: {e}); was {old!r}"
    finally:
        try:
            await write(client, category, key, old)
        except Exception:
            pass
    return f"{'PASS' if got == new else 'FAIL'} {label}: {old!r} -> wrote {new!r}, read back {got!r} (restored)"


async def probe_sound_output(client):
    try:
        old = await client.get_sound_output()
        for new in (o for o in SOUND_OUTPUTS if o != old):
            try:
                await client.change_sound_output(new)
            except Exception:
                continue  # that output is not available on this TV
            await asyncio.sleep(1.5)
            got = await client.get_sound_output()
            await client.change_sound_output(old)
            return f"{'PASS' if got == new else 'FAIL'} SOUND OUT: {old!r} -> {new!r}, read back {got!r} (restored)"
        return f"FAIL SOUND OUT: no other output accepted; current {old!r}"
    except Exception as e:
        return f"FAIL SOUND OUT: {type(e).__name__}: {e}"


async def probe_cc_button(client):
    try:
        await client.button("CC")
        await asyncio.sleep(2)
        await client.button("BACK")  # close whatever it opened
        return "SENT CAPTIONS (pointer CC button): watch the TV, did a caption menu or toggle appear?"
    except Exception as e:
        return f"FAIL CAPTIONS (pointer CC button): {type(e).__name__}: {e}"


async def main(tv):
    key_file = pathlib.Path(__file__).with_name("tv_key.txt")
    client = WebOsClient(tv, key_file.read_text().strip() if key_file.exists() else None)
    client.signed_manifest = False
    await client.connect()
    try:
        for s in SETTINGS:
            print(await probe(client, *s))
        print(await probe_sound_output(client))
        print(await probe_cc_button(client))
    finally:
        await client.disconnect()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tv", required=True, help="TV IP address")
    asyncio.run(main(p.parse_args().tv))
