# MVP-3.1 — From Kit 2.0 to the first bench day, and from an Averyn recording to a report

**Status: software and documents done. Nothing here ran on a board, a chip or a phone.**

## Why

MVP-3.0 chose the kit and wrote its drivers. This second audit looked for what would make a **healthy** kit fail the bench, and for
what stands between a recording stored by Averyn and an analysis of it.

Audited: the acquisition firmware (ECG, PPG and IMU drivers, scheduler, raw service, `app_main`, tier FSM), the worker, the host
decoder, the contracts, the bench documents, the band side of Averyn. Read only in part: GATT server, OTA, FIT, HTTP backend,
calibration, training, iOS. The code of the `planned` pods was not reviewed again (MVP-3.0, P2).

## What was wrong, and what changed

| # | Defect | Evidence | Change |
|---|---|---|---|
| E1 | The R-peak detector ran on the unfiltered ECG and lost the beats in moderate noise. The bench noise bound (30 µV) lies in the range where it fails | MIT-BIH 100 and 105 with added noise, R wave 10 times the noise: 53 % and 9 % of the beats found | A 30 Hz zero-phase low-pass, used **only** when noise is measured and it finds more beats |
| E2 | The worker did not recognise the file name of an Averyn export (`<id>.raw.bin`) | `OSError: Invalid XDF file` | Both names accepted; an unreadable file is an error without the server path |
| E3 | One restart of the band made a whole recording unusable | the contract's own 60 s session was refused | Analysed in stretches, no window across a restart; `restarts`, `lost_frames`, `coverage` in the payload (`hrv-trends-py-v2`) |
| E4 | PPG samples carried the time of the poll, not the sensor's | simulation: false RMSSD of 13–18 ms with the sensor clock 0.5–1 % off | Timeline counted on the sensor's clock (`ecg_fifo_clock.h`): 6–8 ms |
| E4b | A PPG poll later than the whole FIFO lost 32 samples **without counting them** (found while fixing E4) | the pointers only show the excess over 32 | The jump of the timeline is counted as loss |
| E5 | Both electrodes on one forearm: a failure would not tell a broken chain from an absent signal | `BRINGUP_SOP.md` §0 | Lead I (both wrists) first; the forearm is measured with `g1_measure.py ecg` and judged by no threshold |
| E6 | The kit to order was 2.0, the procedures and the default image were the old kit's | SOP, first-day guide, tester manual | Kit 2.0 is the only path and the default; T10 and T15 are N/A on it; the old kit is in `SMOKE_KIT_V1.md` |
| E7 | Averyn stores the raw signals and nothing analyses them | no call to the worker | Manual bridge: `scripts/averyn_report.py` on an account export. The automatic path (L3) waits for its own ADR and the DPIA |
| E8 | Averyn was pinned to contract 2.4 and dropped the green channel | `check_averyn_pin.py`: 3 files in drift | Re-pin to 2.5 in Averyn (its own pull request) |
| E9 | Raw, feature and status notifications are not encrypted | characteristics with `NOTIFY` only | PDR-10: blocks anyone but the maintainer wearing the band |

**E1 is not the fix that was planned.** The plan was NeuroKit's `ecg_clean` on every signal. Measured on the 48 MIT-BIH records it made
clean rhythms worse: record 119, one of the two of the Phase 0 gate, went from 2.9 to 6.2 ms of RMSSD error (limit 5). With the
conditional low-pass, all 48 full records keep exactly the beats they had, and no threshold moved.

## Proven / not proven

- Proven on the host: beat detection on real ECG with added noise (R/noise 20, 10, 5); the PPG driver against a simulated chip with
  its clock off by ±1 %, late polls, overflow and failed reads; an export-shaped zip to a report, with the contract's session.
- Not proven: that the real MAX30101 clock behaves like the simulated one; that the added noise looks like the front end's; how large
  an ECG is on a single forearm (no figure was found, so none is claimed); a real export from a real phone.

## Gate (Windows host, 2026-12-23)

- Suite in eight blocks: **1936 passed, 27 skipped** (TensorFlow, WESAD and Sleep-EDF not on this machine, Windows paths), coverage
  82.9 % without counting the one block that was split and rerun. It includes the MIT-BIH baseline over all 48 records (13 minutes
  here: the time goes into writing XDF files, not into the detector). After the last change to the detector its users were rerun.
- Host C gate: 233 passed, **0 skipped**; parser group: 2 passed; the sources also compile with gcc. SDK: 70 passed, 89 %. Onboarding
  scripts: 187 passed, 82 %. ruff, mypy, contract, interface, baseline checks and the dry run: green.
- **All seven firmware profiles compile** (ESP-IDF v5.5.5), incremental builds on their existing directories, not clean ones as in CI.
- Averyn, for the re-pin: `check_averyn_pin.py` finds no drift; contract, band backend and web tests pass. Its full gate was not run.
- **Not run:** the Woodpecker server, which does not start for this repository. This is the local equivalent, not a server run.

## Debt carried

- 6–8 ms of false RMSSD remain in the PPG timeline at 0.5–1 % of clock error. `CONFIG_SYNAPSE_RR_ENABLE` stays off.
- The detector makes one choice (filtered or not) for a whole recording.
- The green PPG is recorded and counted, not analysed: the algorithm is chosen on real data.
- L3, encryption (PDR-10), and the code of the planned pods.

## Next step: the first bench day

Order the kit, then `docs/hardware/FIRST_HARDWARE_DAY.md` §3, stopping at the first red step: factory self-tests; noise with shorted
inputs; 60 s and 30 min without loss; lead I within 2 bpm of the strap; 10 min through Averyn and `averyn_report.py`; the forearm as
a measurement.

