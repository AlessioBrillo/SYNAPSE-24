# MVP-2.20 — Arrival truth: what Averyn shows, which image ran, what the docs claim

**Status:** SYNAPSE branch `feat/mvp2-20-arrival-truth`, Averyn branch `fix/synapse-arrival-truth`.
No board, sensor, radio, phone or person was used. Hardware verification (G1) is still open.

## Why this increment

A re-audit after MVP-2.19 found no missing driver that blocks the first hardware day, but places where the
system would say something false on it: a battery of "-1 %", a modelled power shown as measured, a status
frame that could not name its firmware, and a declared debt that did not exist.

The ICM-42688-P driver announced for 2.20 moves to MVP-2.21: the G1 rig is built on the ICM-20948, and a
driver for a part that is not on the bench cannot be proven.

## What changed

1. **`fw_build`** is the first 4 bytes of the ELF SHA256, big-endian: the hex of the boot line
   "ELF file SHA256". It was always 0. No contract change (the field existed). No gate rule reads it.
2. **I2C debt withdrawn.** MVP-2.19 said the 9-clock bus clear was missing. It is not: on the ESP32-S3
   `i2c_master_bus_reset()` runs the hardware bus clear (IDF v5.5.5 `i2c_master.c`, `s_i2c_hw_fsm_reset(..., true)`,
   `SOC_I2C_SUPPORT_HW_CLR_BUS=1`). Verified in the source, not on a bus.
3. **IMU filter and rates.** The gyro DLPF is 11.6 Hz, not the ~24 Hz of the comment (the value is kept).
   `check_contract.py` now holds both DLPF registers to `hardware.yaml` and refuses a gyro poll rate that differs
   from the accelerometer's (one task polls both). The two Kconfig rates got a `range`.
4. **Vectors:** a POWER frame with `power_is_model` and battery `-1`, and `power_is_model` in every raw
   expectation. Contract version unchanged (2.3): only `vectors/raw_frame_v1.json` has a new hash.
5. **`scripts/check_averyn_pin.py <averyn>`:** compares Averyn's nine vendored files with `contracts/`.
   Manual (the pipeline has no Averyn checkout).
6. **Averyn:** battery `-1` is null instead of "-1 %"; `modelPowerFrames` reaches the API and the web view says
   the power is modelled; stream metadata, accepted control writes, heart-rate measurements and the feature
   sequence wrap are now replayed from the vectors.

## Critical analysis, unchanged from MVP-2.19

The device choices and their limits (AD8232 on the polled ADC, MAX30102 on a wrist, ICM-20948 EOL, INA219 for
the bench only, no FIFO/interrupt/light sleep against the 5 mW target, Just Works pairing) are in
`MVP2_19_FIRST_POWER_ON.md` and still hold. None can be settled before G1 is measured.

## Debt declared

- Nothing here ran on a board; `fw_build` on the wire is proven only by the source guard and the build.
- The drift check runs only when someone runs it.
- The device-side refusals of the control point are the firmware's: Averyn replays only the accepted writes.
- Averyn's iOS and Android apps do not show the Synapse signals window, so only the web view carries the label.

## Gate

Run in pieces on 2026-12-08, because the host ran short of memory twice. The Woodpecker server is not
configured on this host (`woodpecker-cli` has no context), so no server check exists for this increment.

- Linux container (`ghcr.io/astral-sh/uv:python3.11-bookworm`): ruff, mypy (3), contract, interface and
  baseline checks, phase1 dry-run, format conformance, OTA chain; the suite in 14 chunks, coverage 84.43 %;
  device-onboarding scripts 85.22 %; SDK 89.32 %; host C gate 204 passed / 0 skipped, parser 2 / 0.
- Two failures in the first suite pass. One was this increment's: the vector hash quoted in
  `AVERYN_INTERFACE.md` was stale (fixed, its test rerun). The other did not reproduce in two reruns of its
  chunk; that first pass also skipped four more tests for datasets not cached, so a failed download is the
  likely cause, not a proven one.
- `gcc_probe.py` on the host: green.
- `firmware-band`: the six variants built with the local ESP-IDF v5.5.5 (`ninja -j2`, incremental build
  directories, fresh `sdkconfig`), with every grep of `ci.yml`. Not the `espressif/idf` image.
- Averyn, same day: `gradlew check`, `assembleDebug`, web check and build, markdownlint, OpenAPI lint,
  links, gitleaks: green.
