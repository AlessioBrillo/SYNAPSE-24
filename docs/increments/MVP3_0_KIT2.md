# MVP-3.0 — Kit 2.0: audit, decisions and the road to the first bench day

**Status: the software is done (P1, P3, P4, worker side of P6); P2 is deferred, P5 withdrawn; P7 needs the kit.**
Nothing here ran on a board: the new drivers are compiled and host-tested against simulated chips.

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
| D2 | **PPG: MAX30101** (red, IR, green; same register family as the MAX30102). The green channel is a **new stream**, `ppg_green`; `ppg` stays red + IR (changed on 2026-12-23, see "Contract 2.5"). |
| D3 | **IMU: ICM-42688-P**, no magnetometer. The `mag` stream stays in the contract and is silent on this kit (changed on 2026-12-23). |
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
| P3 | Contract 2.5: one added raw stream, `ppg_green`; backward compatible, no Averyn change required | **done** |
| P4 | Drivers MAX30001/MAX30003, MAX30101 (green LED), ICM-42688-P in the image `band-kit2` | **done, compiled and host-tested; no real chip** |
| P5 | ~~PPG parabolic peak interpolation~~ | **dropped**: already implemented |
| P6 | Worker reads the Averyn sidecar; one HRV source of truth | **worker side done, host-tested** (`read_sidecar_hrv`, `tests/test_worker_sidecar.py`); Averyn does not call it yet (ADR-0011), `raw_ingest.py` arrival-time fallback unchanged |
| P7 | Bench-day vertical slice (needs the kit) | blocked on the order |

**Ready for hardware means this increment merged with the gate green.** P7 is the first measurement.

## P2 finding: the cleanup is not a leaf deletion

Mapping the importers showed the planned-hardware code is woven into the gate: `scripts/validate_phase1_entry.py`
imports the tier state machine, `cerelog_eeg`, the clock models and the power budget; the Phase-0 baseline uses
`sleep_edf`; `hardware/registry.py` imports every pod; `check_contract`, `export`, `worker` and the test fixtures
mention the in-ear and fNIRS pods. Removing it is a multi-day refactor that cannot be verified on this host
(the firmware step and parts of the C host gate do not run here), and it does not move the bench day closer.
Decision: keep the `archive/pre-3.0` tag as the restore point, delete nothing now, and remove the code only when
a change forces it (P3 for the contract, P4 for the drivers). PDR-07 / PDR-08 therefore stay open.

## Contract 2.5: smaller than planned

The plan was ECG at 512 Hz, a 3-channel PPG and no `mag`: three breaking changes. The datasheets made two of them unnecessary
and an additive layout avoids the third:

- **ECG stays at 500 Hz.** It is a native rate of the MAX30001/MAX30003 (FMSTR = 01), so nothing downstream moves.
- **Green is a stream of its own** (`ppg_green`, id 0x08). Widening `ppg` to three channels would have made every existing
  recording, fixture and Averyn build misread the interleaved samples.
- **`mag` stays and is silent**, like any stream whose sensor is not fitted. No zeros are sent in its place.
- **`bioz` and `rr_hw` are not in the contract.** Neither has a consumer, and the MAX30001 board is out of stock. Add them
  when a board is on the bench.

## What the drivers do (P4)

- **ECG** (`ecg_max3000x.c`): 500 sps, gain 20, 0.5–100 Hz, DC lead-off, SPI on GPIO 12/11/13/14 (SCLK/MOSI/MISO/CS). The FIFO is
  polled every 20 ms and never read past its last sample. Sample times follow the sensor's crystal (`ecg_fifo_clock.h`): with polls up
  to 15 ms late and a crystal 50 ppm off, simulated R-R intervals keep a standard deviation below 0.15 ms. The 32.3 ms filter delay is removed.
  An overflow or a dead data line is a counted hole or an error, never a flat ECG.
- **PPG** (`ppg_max30102.cpp`): multi-LED mode when a green current is set. The MAX30101 and the MAX30102 share their part id,
  so a MAX30102 flashed with `band-kit2` cannot be detected: its third channel would be ambient light.
- **IMU** (`imu_icm42688.c`): sampled at 100 Hz, polled at 50 Hz, 20 Hz filters, WHO_AM_I `0x47` required. The FIFO is not used.
- The bench tools know the variant: `SYNAPSE_BUILD_VARIANT=band-kit2` makes the validator expect `ppg_green` and no `mag`.

## Proven / not proven

- Proven on the host only, with synthetic ECG: `hrv_trends` on a raw sidecar returns the known HR and RMSSD, keeps
  lost frames as holes, continues across a reconnect and refuses a band restart. No real recording was analysed.
- The frame timestamp is the first sample's: the audit called this undefined, but the SDK and the decoder already say it.
- Not proven: that real chips behave like their datasheets. The simulated ones were written from the same documents as the
  drivers, so an error of reading would be in both.
- Register facts come from the manufacturers' datasheets: MAX30001, MAX30003 and MAX30101 (Maxim, archived copies: the Analog Devices
  site did not answer from this host) and TDK DS-000347 rev 1.8 for the ICM-42688-P. A first note in this increment cited a
  distributor's PDF as the TDK datasheet: it describes another chip sold under the same name. Corrected.
- The MAX30001 breakout is out of stock: the MAX30003 is the fallback for the first bench day (`PROCUREMENT.md`, Kit 2.0).

## Gate (Windows host, 2026-12-23, final code)

- Full suite in eight blocks: **1906 passed, 27 skipped** (TensorFlow, datasets, Windows paths), coverage 84.5 %. Three of the passes are
  tests that pinned the 2.4 contract (hashes, outlets, number of variants) and were updated after the run, then rerun alone.
- Host C gate: 225 passed, 0 skipped (14 modules, `test_firmware_kit2_host.py` is new); parser group: 2 passed. SDK: 70 passed, 89 %.
  Onboarding scripts: 184 passed, 85 %. ruff, mypy, contract, interface and baseline checks: green.
- **All seven firmware profiles compile** with the local ESP-IDF v5.5.5, and the `sdkconfig` assertions of the CI step hold. `band-kit2`
  (675 kB) was a full build; the other six were incremental builds on their MVP-2.21 directories, not clean ones as in CI.
- **Not run:** the Woodpecker server. No check starts for this repository, and `woodpecker-cli` is not configured on this host.
  This is the local equivalent of the gate, not a server run.

## Debt carried

- The smoke-kit drivers and images stay next to the new ones, and the G1 SOP measures the AD8232 (gain, noise). The gain steps
  (T15) do not apply to the MAX3000x, whose gain is fixed; the ECG readback keys (`ecg_adc_ch`, `ecg_gain_x100`) are meaningless there.
  Rewrite the SOP and drop the old kit after the first Kit 2.0 bench day.
- Averyn does not record `ppg_green` until it re-pins to 2.5.
- PDR-07 and PDR-08 (Cerelog impedance, in-ear source) stay open: the code is still there (see P2 finding).
