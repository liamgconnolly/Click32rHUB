# host: PC tools

`hub2tv.py` is the TR-001 PC proof: MasterHUB keys, dial and knobs drive an LG webOS TV over Wi-Fi.

Uses [uv](https://docs.astral.sh/uv/) (it fetches Python and the dependencies on first run). Windows PowerShell:
```
cd host
uv run hub2tv.py --dry              # no TV: check every module prints events
uv run hub2tv.py --tv 192.0.2.10    # your TV's IP; accept the prompt on the TV the first time
```
Quit the official MasterHUB app, HubDeck and OpenMasterHUB first (only one program can drive the hub).
Linux works the same; it needs read/write access to the hidraw nodes (udev rule or sudo).

Outputs (gitignored, never commit them): `tv_key.txt` (pairing key), `presses.csv` (per-press latency),
`raw_reports.log` (raw HID reports). Tests: `uv run pytest`.
