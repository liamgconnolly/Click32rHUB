# host: PC tools

`hub2tv.py` is the TR-001 PC proof: MasterHUB keys, dial and knobs drive an LG webOS TV over Wi-Fi.

Windows (PowerShell, Python 3.10+ from python.org):
```
cd host
py -m pip install -r requirements.txt
py hub2tv.py --dry              # no TV: check every module prints events
py hub2tv.py --tv 192.0.2.10    # your TV's IP; accept the prompt on the TV the first time
```
Quit the official MasterHUB app, HubDeck and OpenMasterHUB first (only one program can drive the hub).
Linux works the same with `python3`; it needs read/write access to the hidraw nodes (udev rule or sudo).

Outputs (gitignored, never commit them): `tv_key.txt` (pairing key), `presses.csv` (per-press latency),
`raw_reports.log` (raw HID reports). Tests: `py -m pytest`.
