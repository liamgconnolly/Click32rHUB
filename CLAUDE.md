# Click32rHUB

Turn a Cooler Master MasterHUB into a remote for an LG webOS TV: first tethered to a host, then untethered on
an ESP32-S3 powered by a LiFePO4 cell.

## Where things are
- `docs/ARCHITECTURE.md`: chosen design, alternatives, open questions. Read it before proposing a change.
- `docs/DECISIONS.md`: dated decisions by the owner (create on first decision).
- `LESSONS.md`: rules learned the hard way. Read before any bench test or purchase.
- `firmware/` (ESP32-S3, TinyUSB host) and `host/` (tethered tools): to be added.

## Ethos: triple-check before anything relies on it
- Power: current budget per hub module, LiFePO4 charge and cut-off voltages, boost converter limits. A wrong
  number here damages hardware or a cell.
- USB: hub topology, device speeds and HID report layouts are measured on the real device, never assumed from
  another product.
- TV control: pairing keys and the TV's address stay out of the repo.
- A measurement that contradicts the architecture is a stop-and-ask: update the doc, then re-check what depended
  on it.

## Reporting order (top line of every status or result)
1. Does a key press on the hub reach the TV (yes / no / partly), and the end-to-end latency.
2. Idle and active current draw, and projected battery life.
3. What changed since last report, and what is blocked.

## Hard rules
- This repo is public. No personal data, credentials, pairing keys, IP or MAC addresses, or serial numbers.
- Commits use the GitHub noreply address as author. Messages describe only the change: no co-author trailer,
  no tool or AI attribution, no session links. Same for PR titles and bodies.
- Branch names describe the work; never a model or tool name.
- Work goes on a branch; only a reviewed merge reaches `main`. Big changes (design, power, pass rules,
  direction) are merged only by the owner.
- Every bench test has a written purpose, hypothesis and expected numbers before it runs.
