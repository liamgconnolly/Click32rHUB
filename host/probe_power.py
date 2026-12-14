"""Can the hub put the TV into deep standby? Run with hub2tv stopped: uv run probe_power.py --tv <ip>

Reads Quick Start+ (option/quickStartMode) and "Turn on via Wi-Fi" (network/wolwowlOnOff), then checks
that Quick Start+ can be switched with the unsigned client by writing the other value, reading it back
and restoring it. It changes nothing for good and does not switch the TV off.

To learn whether Wake-on-LAN still works from deep standby, do it by hand afterwards: turn Quick Start+
off on the TV, switch off with POWER on the hub, wait 2 minutes, then press POWER again.
"""
import argparse
import asyncio
import pathlib

from aiowebostv import WebOsClient

from probe_settings import probe, read


async def main(tv):
    key_file = pathlib.Path(__file__).with_name("tv_key.txt")
    client = WebOsClient(tv, key_file.read_text().strip() if key_file.exists() else None)
    client.signed_manifest = False
    await client.connect()
    try:
        for category, key in (("option", "quickStartMode"), ("network", "wolwowlOnOff")):
            try:
                print(f"READ {category}/{key} = {await read(client, category, key)!r}")
            except Exception as e:
                print(f"FAIL READ {category}/{key}: {type(e).__name__}: {e}")
        print(await probe(client, "QUICK START+", "option", "quickStartMode", ["on", "off"]))
    finally:
        await client.disconnect()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tv", required=True, help="TV IP address")
    asyncio.run(main(p.parse_args().tv))
