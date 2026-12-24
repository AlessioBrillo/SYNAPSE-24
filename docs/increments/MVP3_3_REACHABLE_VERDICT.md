# MVP-3.3 — The bench must be able to give a verdict

**Status: software and documents done. Nothing here ran on a board, a chip or a phone.**

## Why

A fourth audit followed the path that will really run (`band-kit2`, the PC, Android, Averyn, the report). The drivers and the
codec held up on reading. What was left was mostly in the rules: they rejected a healthy kit, and no kit could reach `G1: PASS`.

## What was wrong, and what changed

| # | Defect | Evidence | Change |
|---|---|---|---|
| A1 | `G1: PASS` could not be reached: one report had to be the six-hour soak **and** carry a PASS `hr_accuracy`, and `bench_suite.py` had no way to pass the reference | Command run: `unrecognized arguments: --session-overrides` | The soak has its own gate profile (integrity, duration, power, configuration). `bench_suite.py heart-rate` writes T06, T07 and T08 from five seated minutes; T07 must be signed. The verdict reads both |
| A2 | T05, T11 and T13 required PPG quality off the body, where there is no pulse | Simulated: noise passes about half of the 30 s windows, and the gate takes the worst of up to 12 | Reported, not required, in the `bench` profile |
| A3 | The factory test runs on USB with the battery unplugged; the INA219 then reads 0 V and the result was FAIL | Read in the code; host C test | The part is judged on its registers and the line says `battery not connected`. That it sits on the supply is proved on battery (T09) |
| A4 | `--monitor` read the console at the flashing speed (921600); the firmware writes at 115200 | ESP-IDF 5.5.5, `serial_ext.py` | The monitor takes the speed from the project |
| A5 | The mean power of a soak was the mean of its last hour | 1:10 scale: 200 mW reported, 515 true | Computed on the whole session, from the spool |
| B1 | The INA219 averaged 4 ms of current once a second | Configuration register | 128 samples, 68 ms |
| B2 | Every boot logged a false `ble_gap_adv_start failed` | Advertising was started twice | Nothing to do when it is already running or a client is connected |
| B3 | The check of a six-hour file is silent and slow | Measured on synthetic files, see below | A message before it starts; stamped chunks are read at once |
| B4 | Guides: a 1000 mAh cell the kit does not have, no `--export`, no way to make the log T03 asks for | Read | Corrected |
| C1 | The report from an Averyn export analysed only the ECG | `averyn_report.py` | Heart rate from ECG, infrared and green over the same windows, and motion. It also works before the ECG board arrives |

No contract file changed: **Averyn needs no re-pin** (`check_averyn_pin.py`: 12 files match). The worker's `hrv_trends` payload is the same.

## Proven / not proven

- Proven on the host only: the table above, by tests that failed before (`tests/test_acceptance_reachable_mvp3_3.py`,
  `tests/test_averyn_report.py`, `tests/test_ina219_host.py`). A4 and B2 are checked on the command and on the source, not on a port or a radio.
- Not proven: a real INA219 without a battery, the monitor on a real port, which light works on a wrist.
- Not read: OTA, FIT, model training, the planned pods, iOS.

## Gate (Windows host, 2026-12-24)

- Suite in twelve blocks, plus the MIT-BIH baseline over 48 records on its own: **1974 passed, 27 skipped** (TensorFlow, datasets, one
  Windows path, one unwritten test, as before), coverage 85.0 %. SDK: 70 passed, 89 %. Onboarding scripts: 188 passed, 80.4 % (the limit is 80).
- Host C gate: 234 passed, **0 skipped**; parser group: 9 passed, 0 skipped; gcc compiles the same sources.
- ruff, mypy, contract, interface and baseline checks, the dry run and the Averyn pin: green.
- **All seven firmware profiles compile** (ESP-IDF v5.5.5), on their existing build directories, not clean ones as in CI.
- The real LabRecorderCLI 1.18.1 with a synthetic band in real time, 5 minutes: 195,609 samples sent, 195,609 in its file. `tier0_sync_10ms` read
  13.6 ms and fails there, as in MVP-3.2: it is the simulated radio, and it is not required on live runs.
- The check of a recorded file takes 11.5 s for 30 minutes: **about 2 to 3 minutes for six hours, by extrapolation**. The plan said 16
  minutes: that figure came from a measurement on a loaded PC and was wrong. It also needs about 1.3 GB of memory by the same extrapolation.
- **Not run:** the Woodpecker server, which does not start for this repository. This is the local equivalent, not a server run.

## Debt carried

- The PPG quality score tells little: in simulation strong motion passes it too. To be set again on real data.
- Averyn refuses raw files over 48 MiB, about 5.4 hours by calculation: a whole night cannot be uploaded.
- T01 refuses a cell above 4.20 V; one fresh from the charger may read slightly more.
- `synapse_signal_quality.c` holds an invented ECG quality (0.8). It is not sent: the field on the wire is "not available".
- What MVP-3.2 carries: encryption (PDR-10), automatic analysis from Averyn (L3), 6-8 ms of false RMSSD from the PPG.

## Next step

Order the whole kit now. **Time A**, without waiting for the ECG board: flash, bus, radio, PC, phone, Averyn. **Time B**, with it: the full
procedure. Both are in `docs/hardware/FIRST_HARDWARE_DAY.md` §3.
