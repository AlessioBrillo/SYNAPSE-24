# MVP-3.0 — Kit 2.0: audit, decisions and the road to the first bench day

**Status: in progress. Step P1 (decisions and shopping list) is written; P2–P7 are not started.**
Nothing here ran on a board and no driver for the new parts exists yet.

## Why

Twenty-one MVP-2.x increments hardened the host path while no board was ever powered. An audit of the
whole codebase (decisions, architecture, firmware, logic) found that the remaining risk is not in the
host gate but in assumptions only a bench can test, and that several of them are wrong by design:

- the ECG is sampled in software (`vTaskDelayUntil` + `adc_oneshot_read`, `firmware/common/scheduler/sensor_scheduler.cpp`):
  jitter from the BLE stack goes straight into R-R intervals, and the frame carries one timestamp;
- the PPG part (MAX30102, red + IR) is a finger sensor, used on a forearm, at 50 Hz with no peak
  interpolation (20 ms IBI quantisation inflates RMSSD);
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
| D7 | Code for `planned` hardware (head pod, in-ear, EEG/fNIRS, Cerelog, triage, GPS, tier FSM) is archived on the tag `archive/pre-3.0`, then removed from `master`. |
| D8 | PPG peak interpolation now (no contract change); the 100 Hz question is decided after the bench. |

## Plan

| Step | What | State |
|---|---|---|
| P1 | Decisions written, Kit 2.0 shopping list (`PROCUREMENT.md`, `DECISIONS.md`, `DESIGN_FREEZE.md`) | **this commit** |
| P2 | Scope cleanup behind the `archive/pre-3.0` tag | not started |
| P3 | Contract 2.5: ECG 512 Hz, PPG 3 channels, no mag, `bioz` stream, `timestamp_us` = first sample; one Averyn re-pin | not started |
| P4 | Drivers MAX30001, MAX30101, ICM-42688-P with host tests | not started |
| P5 | PPG parabolic peak interpolation (`synapse_rr.c`) | not started |
| P6 | Worker reads the Averyn sidecar; one HRV source of truth | not started |
| P7 | Bench-day vertical slice (needs the kit) | blocked on P1–P6 and the order |

**Ready for hardware means P1–P6 merged with the gate green.** P7 is the first measurement.

## Proven / not proven

- Proven: nothing new. This step changes documents only.
- Not proven: that MAX30001 / MAX30101 / ICM-42688-P do what the plan assumes; no driver, no pin map
  (the SPI pins for the MAX30001 are chosen in P3, outside flash/PSRAM), no contract change yet.
- Open before ordering: **stock and lifecycle of the exact breakout boards** (see `PROCUREMENT.md`, Kit 2.0).

## Debt carried

- The in-tree firmware, SOP, tests and the G1 table still describe the AD8232 / MAX30102 / ICM-20948 smoke kit
  until P3–P4 replace them. Do not order from the old table.
- PDR-07 and PDR-08 (Cerelog impedance, in-ear source) stop being open risks once P2 removes that code.
