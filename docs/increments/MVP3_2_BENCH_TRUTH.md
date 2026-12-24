# MVP-3.2 — The bench must not reject a healthy kit

**Status: software and documents done. Nothing here ran on a board, a chip or a phone.**

## Why

A third audit read what MVP-3.1 had read only in part: the GATT server, the calibration path, the recorder and the verdicts of the
bench tools. Most defects have one cause: the tests used stand-ins (a fake recorder, BLE stubs, a clock without jitter) that accept
what the real thing refuses.

## What was wrong, and what changed

| # | Defect | Evidence | Change |
|---|---|---|---|
| F1 | Reports carried local time without a zone; the verdicts read it as UTC | Reproduced: a green report written now was "in the future", so T05, T11, T12 and T13 failed in Italy | Reports carry UTC with its zone |
| F2 | LabRecorderCLI was started with options it does not have, before the streams existed, and killed at the end | Source of 1.18.1: `file.xdf 'query' ...`, exit code 2 when a query matches nothing | Real arguments; started once the outlets exist, first sample only when it listens to all of them, stopped with Enter |
| F3 | The device-config readback took 626 bytes before any value; an ATT attribute holds 512 | Counted from the format | Format 2: two-letter keys, fixed values by position. The longest one is checked by a host C test. One decoder, `synapse24/hardware/device_config.py` |
| F4 | `tier0_sync_10ms` was required, and its figure is the PC's radio | Simulated: passes at a 15 ms connection interval, often fails at 45-60 ms | Measured and reported, not required while there is one pod |
| F5 | The rate gate counted samples that arrived before the run and divided by the requested time | Read in the code | Rate from the samples' own times; a stream that stops early fails on its span |
| F6 | A dropped BLE link was not noticed: a soak would go on for hours without data | No disconnect callback | The run ends at once and fails (`ble_link_held`) |
| F7 | The negotiated MTU was read from an attribute bleak does not have | bleak 0.22.3 | `mtu_size` |
| F8 | The guides did not say that T05 and T13 need the battery | On USB the current does not cross the INA219 | Guides |
| F9 | The guides asked to pair the PC, and the band keeps no keys | `sm_bonding = 0`; the effect on Windows is not proven | First day over USB only, no pairing |
| F10 | **The clock map was wrong by about half a second after one minute**, and by up to 15 s later | Found by the rehearsal of F2, then simulated with the jitter of a radio: the drift was fitted on six exchanges made within a second, and the outlier filter then threw the good ones away | Equal clock rates until the exchanges span 300 s; 3 ms after a minute, 49 ms at worst (60 ms interval). The clock is calibrated before the first sample, and a correction never moves a frame before the previous one |
| F11 | A stream that stays silent made the whole recording "not valid" | Seen in the rehearsal: pyxdf returns one row without values | An empty stream has no samples |

F10 and F11 were not in the plan: the rehearsal found them. F10 would have stretched every time in the recording, heart rate included, by a random amount of about 1 %.

## The rehearsal

`validate_phase1_entry.py`'s soak path with the **real LabRecorderCLI 1.18.1** (zip checked against GitHub's digest) and a synthetic
band that sends its frames in real time, with random delays of 2 to 30 ms on the sync exchanges, for 5 minutes on this host:
195,678 samples sent, 195,678 in the recorder's file; ECG 500.0 Hz; steps between ECG samples from 1.27 to 2.32 ms, none
backwards; recorder exit code 0. `tier0_sync_10ms` read 12.7 ms, which is F4 with a healthy band.

## Proven / not proven

- Proven on the host only: the table above, by tests that failed before (`tests/test_bench_truth_mvp3_2.py`).
- Not proven: a real radio, a real NimBLE long read, a real six-hour soak, whether Windows drops the link after a pairing (F9).
- Not read: OTA and FIT (off in `band-kit2`), model training, the planned pods, iOS.

## Gate (Windows host, 2026-12-24)

- Suite in twelve blocks, plus the MIT-BIH baseline over 48 records on its own: **1951 passed, 27 skipped** (TensorFlow, datasets and
  Windows paths, as before), coverage 84.7 %. Two blocks were run again: one lost its processes when the host ran out of memory, one
  had a test that expected a drift from exchanges spanning 210 s, now 330 s.
- Host C gate: 233 passed, **0 skipped**; parser group: 9 passed, 0 skipped; gcc compiles the same sources. SDK: 70 passed, 89 %.
  Onboarding scripts: 187 passed, 82 %. ruff, mypy, contract, interface and baseline checks and the dry run: green.
- **All seven firmware profiles compile** (ESP-IDF v5.5.5), incremental builds on their existing directories, not clean ones as in CI.
- **Not run:** the Woodpecker server, which does not start for this repository. This is the local equivalent, not a server run.

## Debt carried

- The clock map can still move by tens of ms when it starts to estimate the drift (after 300 s) on a slow link.
- If LabRecorder dies in the middle of a soak, it is noticed at the end, from the missing samples.
- What MVP-3.1 carries: 6-8 ms of false RMSSD from the PPG, encryption (PDR-10), automatic analysis from Averyn (L3).

## Next step

Order the kit, then `docs/hardware/FIRST_HARDWARE_DAY.md` §3, stopping at the first red step.
