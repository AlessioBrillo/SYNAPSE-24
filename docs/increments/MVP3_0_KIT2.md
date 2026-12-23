# MVP-3.0 — Kit 2.0: audit, decisions and the road to the first bench day

**Status: in progress. P1 and the worker side of P6 are done; P2 is deferred, P5 withdrawn; P3, P4 and P7 are not started.**
Nothing here ran on a board and no driver for the new parts exists yet.

## Why

Twenty-one MVP-2.x increments hardened the host path while no board was ever powered. An audit of the
whole codebase (decisions, architecture, firmware, logic) found that the remaining risk is not in the
host gate but in assumptions only a bench can test, and that several of them are wrong by design:

- the ECG is sampled in software (`vTaskDelayUntil` + `adc_oneshot_read`, `firmware/common/scheduler/sensor_scheduler.cpp`):
  jitter from the BLE stack goes straight into R-R intervals, and the frame carries one timestamp;
- the PPG part (MAX30102, red + IR) is a finger sensor, used on a forearm, at 50 Hz (the audit also
  claimed there was no peak interpolation: wrong, see D8);
- the 5 mW system target (G3) cannot be met by an ESP32-S3 that streams raw (kit envelope 150–600 mW);
- about 5–6 k lines of host code and the on-device triage serve hardware whose status is `planned`;
- nothing computes HRV from the raw ECG that Averyn stores (`SynapseRecording.kt`): the worker reads only FIT/XDF.

## Decisions (2026-12-22, owner: maintainer)

| # | Decision |
|---|---|
| D1 | **ECG front end: MAX30001** (ECG 18-bit, bio-impedance, hardware R-R detector, FIFO, SPI) replaces the AD8232 + ESP32 ADC. |
| D2 | **PPG: MAX30101** (red, IR, green; same register family as the MAX30102). The PPG stream goes from 2 to 3 channels. |
| D3 | **IMU: ICM-42688-P**, no magnetometer. The `mag` stream leaves the contract. |
| D4 | **One pod.** The second pod (head-pod sync, G2) leaves the kit and the critical path. |
| D5 | **G3 (5 mW) is a requirement of a future SoC**, not of this kit. The kit has only the measured 150–600 mW envelope. |
| D6 | **Analysis lives in the SYNAPSE worker**, reading the Averyn raw sidecar; band features are for live display only. |
| D7 | Code for `planned` hardware (head pod, in-ear, EEG/fNIRS, Cerelog, triage, GPS, tier FSM) is kept restorable by the local tag `archive/pre-3.0`; removal is deferred (see P2 finding). |
| D8 | ~~PPG peak interpolation~~ **withdrawn**: the audit claimed it was missing, but `synapse_rr.c:139-151` already fits a parabola through the three samples around the peak. The 50 vs 100 Hz question is decided after the bench. |

## Plan

| Step | What | State |
|---|---|---|
| P1 | Decisions written, Kit 2.0 shopping list (`PROCUREMENT.md`, `DECISIONS.md`, `DESIGN_FREEZE.md`) | done |
| P2 | Scope cleanup behind the `archive/pre-3.0` tag (tag created) | **re-scoped, nothing deleted**: see below |
| P3 | Contract 2.5: ECG 512 Hz, PPG 3 channels, no mag, `bioz` stream only if the MAX30001 is the board bought; one Averyn re-pin | not started: waits for the ECG board and the Analog Devices datasheets (see below) |
| P4 | Drivers MAX30001, MAX30101, ICM-42688-P with host tests | not started |
| P5 | ~~PPG parabolic peak interpolation~~ | **dropped**: already implemented |
| P6 | Worker reads the Averyn sidecar; one HRV source of truth | **worker side done, host-tested** (`read_sidecar_hrv`, `tests/test_worker_sidecar.py`); Averyn does not call it yet (ADR-0011), `raw_ingest.py` arrival-time fallback unchanged |
| P7 | Bench-day vertical slice (needs the kit) | blocked on P1–P6 and the order |

**Ready for hardware means P1–P6 merged with the gate green.** P7 is the first measurement.

## P2 finding: the cleanup is not a leaf deletion

Mapping the importers showed the planned-hardware code is woven into the gate: `scripts/validate_phase1_entry.py`
imports the tier state machine, `cerelog_eeg`, the clock models and the power budget; the Phase-0 baseline uses
`sleep_edf`; `hardware/registry.py` imports every pod; `check_contract`, `export`, `worker` and the test fixtures
mention the in-ear and fNIRS pods. Removing it is a multi-day refactor that cannot be verified on this host
(the firmware step and parts of the C host gate do not run here), and it does not move the bench day closer.
Decision: keep the `archive/pre-3.0` tag as the restore point, delete nothing now, and remove the code only when
a change forces it (P3 for the contract, P4 for the drivers). PDR-07 / PDR-08 therefore stay open.

## Proven / not proven

- Proven on the host only, with synthetic ECG: `hrv_trends` on a raw sidecar returns the known HR and RMSSD, keeps
  lost frames as holes, continues across a reconnect and refuses a band restart. No real recording was analysed.
- The frame timestamp is the first sample's: the audit called this undefined, but the SDK and the decoder already say it.
- Not proven: that MAX30001 / MAX30101 / ICM-42688-P do what the plan assumes; no driver, no pin map
  (the SPI pins for the MAX30001 are chosen in P3, outside flash/PSRAM), no contract change yet.
- Part facts, checked 2026-12-23. ICM-42688-P: 2 kB FIFO, I²C/SPI and VDDIO 1.71–3.6 V read in the TDK datasheet.
  MAX30001 / MAX30003: 18-bit ADC, R-R detector and 85 µW come from the ProtoCentral pages, **not from the datasheet**.
  The Analog Devices site did not answer from this host, so ECG sample rates (512 sps), FIFO depth and every
  MAX30101 register fact are **unverified**. P3 must not freeze a rate before those datasheets are read:
  a wrong one costs a second Averyn re-pin.
- The MAX30001 breakout is out of stock: the MAX30003 is the fallback for the first bench day (`PROCUREMENT.md`, Kit 2.0).

## Gate (Windows host, 2026-12-22, P1 + P6)

- Green: ruff, mypy, contract and interface checks, baseline claim, phase-1 dry run, SDK suite (70 passed, 89 %),
  onboarding scripts (184 passed, 85 %), host C gate (205 passed, 0 skipped) and the parser group (2 passed).
- Full suite, final code, 2026-12-23, in six blocks with 2 workers (one uninterrupted run was stopped by the host for lack of
  memory): all 1901 tests accounted for, 1874 passed and 27 skipped (TensorFlow, datasets, Windows paths). Four of the passes needed
  a rerun: `tests/test_lsl_live_sync.py` hit its 2 s LSL time-correction timeout while the host had about 0.5 GB of free RAM, and
  passed 10/10 with 2.3 GB free. That file and the code under it are identical to `master`.
- Phase-1 dry run, format conformance and signed OTA as separate steps: 25 passed.
- **Not run:** the server pipeline (no Woodpecker check started for PR #120) and `firmware-band`. No file under `firmware/` or
  `config/` changed. Not merge-ready until the server gate is green or the maintainer accepts the gap.

## Debt carried

- The in-tree firmware, SOP, tests and the G1 table still describe the AD8232 / MAX30102 / ICM-20948 smoke kit
  until P3–P4 replace them. Do not order from the old table.
- PDR-07 and PDR-08 (Cerelog impedance, in-ear source) stay open: the code is still there (see P2 finding).
