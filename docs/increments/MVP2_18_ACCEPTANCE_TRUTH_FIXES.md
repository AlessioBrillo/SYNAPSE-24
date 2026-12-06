# MVP-2.18 — Acceptance Truth Fixes and Polish

**Status:** implementation complete on this branch; hardware verification (G1) still open. No board, sensor, radio, phone or person was used in this increment. This increment addresses remaining hardware-acceptance friction points and CLI/firmware refinements discovered during pre-hardware staging:
1. **INA219 Fallback Telemetry:** `synapse_power.c` now guards `synapse_power_has_measured_current()` with `g_ina_last_read_ok`, correctly falling back to estimated power telemetry when the INA219 I2C read fails or times out.
2. **CLI Argument Forwarding:** `bench_suite.py sensors` correctly forwards `--config` to parse hardware bringup configs and variant wiring.
3. **Acceptance Aggregation Freshness & T08 Non-Blocking Status:** `g1_acceptance.py` enforces a 7-day freshness check on report timestamps and classifies T08 (RMSSD of the PPG against NeuroKit2 on the ECG, `rmssd_accuracy`; not an impedance test, corrected in MVP-2.19) as investigational (non-blocking).
4. **Serial Normalization in Calibration Transport:** `calibration_record.py` normalizes and uppercase-compares serial numbers across calibration transport bundles and records.
5. **Documentation & Runbooks:** Corrected `FIRST_HARDWARE_DAY.md` command examples for noise, gain, and soak execution.

`docs/hardware/STATUS.md` remains the single source of truth.
