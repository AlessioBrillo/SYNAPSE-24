# MVP-3.7 — One kit, and simulated data told apart

**Status: in progress; nothing ran on a board.**

## Why

A review on 2026-12-29, before the board is ordered, found: the product image still builds the old kit's drivers; Averyn would store the
75 bpm of `band-sim` as a real measurement; the first-day guide and the tester manual still described an unencrypted link. The owner
decided: only the Kit 2.0 band; the old kit and the unused band features (all but OTA) go; Averyn says when data is simulated; a wiring
sheet now, the enclosure after G1; the first radio tests are on the owner's iPhone, because Averyn gained iOS parity the same day
(Averyn #359).

## Order and state

| Step | What | State |
|---|---|---|
| 1 | Full gate and merge of the virtual radio (#129) | done (merged 2026-12-29) |
| 2 | Documents: encrypted link, iPhone as the phone | done here |
| 3 | Averyn (both apps), `averyn_report.py`, virtual band: hardware revision `band-sim` marks a recording as simulated | done here and in Averyn |
| 4a | Old kit removed (AD8232, MAX30102, ICM-20948; `band-core`, `band-bench`, `band-bench-ad0`) | to do |
| 4b | Unused features removed (GPS, TMP117, FIT on the band, provisioning, edge AI, `band-full`); OTA stays | to do |
| 5 | `docs/hardware/WIRING_KIT2.md`, checked against `config/hardware.yaml` | to do |

## Proven / not proven

- Read in Averyn's code, not run: the iOS screen names, the ZIP layout (`synapse/<id>.synapse-raw.bin`, which `averyn_report.py` reads),
  the unsigned `.ipa` of the `ios.yml` workflow.
- Simulated data, on the host only: Averyn's shared tests cover the mark, the ZIP and the refused health export; `averyn_report.py`
  and the virtual band's `simulated` scenario are tested here. No emulator run, no phone, no board.
- Not proven: everything with a radio or a phone. No iPhone has run Averyn.
