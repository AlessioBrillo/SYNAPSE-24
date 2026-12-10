# MVP-2.21 — Day-one truth: what would break on the first power-on

**Status:** SYNAPSE branch `feat/mvp2-21-day-one-truth`, Averyn pull request #243 (`fix/synapse-contract-2-4`,
re-pinned to 2.4; `check_averyn_pin.py` reports 12 files match). No board, sensor, radio, phone or person was
used. Hardware verification (G1) is still open.

## Why this increment

A new audit (firmware, Averyn, docs and kit; every finding checked in the source, the ESP-IDF v5.5.5 source
included) found defects that no earlier increment had seen and that the first bench day would hit:

- **A reconnect broke the data.** The band restarts every sequence counter at each connection
  (`ble_research_service.c` `synapse_research_service_on_connect`, `ble_gatt_server.c` on disconnect), and
  the contract did not say so. Averyn discarded up to a minute of frames as "late" (a step back of 64 frames
  or less) or read the reconnect as a reboot; the Python host counted ~65 000 phantom lost frames unless it
  was reset; the virtual band did the opposite of the firmware, so it could not catch it.
- **The calibration shell exited at start.** `fgets(stdin)` on UART0 with no UART driver installed returns
  at once: `band-bench` could not calibrate any unit.
- Every boot reported a ring overflow; OTA logged "init failed" on every USB-flashed band, its health check
  confirmed at its first call, and its "three-strike" counter could never reach two; NimBLE's HCI was
  initialised twice and `nimble_port_init()` was not checked; the main stack was 4096 B; the GPS could not
  work on an M10.
- Kit: the battery power path was not documented (a 4.2 V cell on the 3V3 pin is above the 3.6 V limit);
  T10 used up both end-of-life IMUs; an AD0-high band failed T03/T04 unless someone edited a tracked file.

## What changed

1. **Contract 2.4 `link_start`.** Raw-frame `flags` bit 2 and feature `flags` bit 4: the first frame of a
   stream since the connection opened. The sequence restarts there; the device clock does not, so a
   timestamp that fell is a reboot and one that kept running is a reconnect. Firmware sets it; the Python
   decoder counts `reconnects` (and the validator reports `drops_by_reason.link_reconnects`); the virtual
   band restarts its sequences per connection like the firmware; vectors and fixtures carry it, with two raw
   reconnect scenarios (before and after the 64-frame window) and a reconnect in the L1 session.
2. **`ecg_signal_absent`** (feature/status `flags` bit 5): the AD8232 stuck-input verdict that only reached
   the log. `dropped_frames` of the status is documented as refused-and-retried notifications, not a loss.
3. **Calibration shell:** `uart_driver_install` + `uart_vfs_dev_use_driver` on the console UART.
4. **No boot loss:** the sensor tasks start just before their consumers (factory test or main loop).
5. **OTA:** the factory partition is "nothing to confirm"; the counter is gone (the v5.5.5 bootloader marks a
   `PENDING_VERIFY` image `ABORTED` at the next reset: one unconfirmed reset rolls back); confirmation needs 10
   loss-free seconds after a baseline taken at 20 s.
6. **Robustness:** main stack 8192 B plus a one-time "main stack" high-water line; NimBLE initialised once
   and checked, security manager set before the host task; the esp_timer callback uses the task-context
   notify; IMU poll rates must divide 1000 and stay ≤ 100 Hz, gyro equal to accel (validator, Kconfig).
7. **Connection parameters:** `hardware.yaml` now says what the band asks for (15–30 ms, 4 s; 7.5 ms is below
   Apple's accessory floor), held by a test.
8. **MAX-M10S:** UART opened at the 9600 power-up default, one UBX-CFG-VALSET (NMEA off, NAV-PVT 1 Hz, UART1 at
   the target baud, RAM only) sent at 9600 and at the target rate, frame checked on the host
   (`tests/test_ubx_cfg_host.py`).
9. **Bench selection:** `bringup.firmware.build_variant` is `${SYNAPSE_BUILD_VARIANT:-band-bench}`; validator,
   bench suite and flasher expand it. CI greps the `band-bench` variant tag like `band-bench-ad0`'s.
   `check_averyn_pin.py` also checks Averyn's backend copy of the session fixtures (12 files).
10. **Kit and docs:** LiPo → INA219 → 3.3 V buck-boost → 3V3 (USB off), 2000 mAh soak cell, second-pod
    sensors, three ICM-20948, the T10 procedure on one PC, no wire between the pods, the MAX30102 1.8 V
    pull-ups, the UART port, the gain file written as UTF-8, GPIO 21, stale citations, Roadmap, PDR-04.

## Proven / not proven

- **On the host:** the decoder, oracle, virtual band and fixtures agree on reconnects; the research service
  (C, host gate) flags the first frame of each link; the VALSET frame; the IMU limits; the variant selector.
- **Compiled only:** every ESP-IDF file touched (shell, `app_main`, OTA, NimBLE, scheduler, GPS).
- **Not on a board:** all of it. `FIRST_HARDWARE_DAY.md` §3.9b lists what to look for.

## Debt declared

- **Averyn iOS** does not count refused control writes yet (Android does): the Swift change needs a Mac to
  compile, and an uncompiled Swift change stays a draft there.
- **Test instruments** are not purchase rows (multimeter, ~100 Ω 1 % load for T09, generator for T15, an HR
  reference: a 30 s count resolves 2 bpm, the T07 limit). Whether the measured gain is required for G1
  (`DESIGN_FREEZE.md` says yes, the matrix says optional) is still open.
- Two LabRecorder processes on one PC for T10: unverified.
- OS pairing vs `bleak`'s own connection with no bonding: unverified; `device_profile.py` never calls `pair()`.
- The ECG/battery ADC1 collision in `band-product`, the 30 s watchdog, T08, the Woodpecker server not
  configured on this host, iOS never compiled, Averyn's mobile apps without a signals window or status
  decoding, raw timestamps not used by Averyn: unchanged.
- `tests/test_ubx_cfg_host.py` runs in the suite, not in `host_c_gate.py`'s 13 modules.

## Gate

Run in pieces on 2026-12-10 (memory on this host); the Woodpecker server is not configured here, so no server
check exists yet.

- Linux container (`ghcr.io/astral-sh/uv:python3.11-bookworm`): ruff check/format, mypy (3), `check_contract`
  (209), `generate_contracts --check`, `check_interfaces`, `check_baseline_claim`, phase1 dry-run, format
  conformance, OTA chain: green. Suite in 5 chunks: 1870 passed, coverage 84.43 %; three failures of this
  increment (tests that read `build_variant` literally, a doc line with GPIO 27) fixed and rerun green;
  `test_lsl_live_sync.py` failed once under load and passed 3 of 3 alone. Device-onboarding scripts
  85.05 %; SDK 89.29 %; host C gate 205 passed / 0 skipped (204 + the `link_start` test), parser 2 / 0.
- `gcc_probe.py` on the host: green.
- `firmware-band`: the six variants built with the local ESP-IDF v5.5.5 (`ninja -j2`, incremental build
  directories, fresh `sdkconfig`), with every grep of `ci.yml`, the new `band-bench` variant grep included.
  No new compiler warning in the files changed. Not the `espressif/idf` image.
- Averyn (#243), same day: `gradlew check`, `assembleDebug`, `lintDebug`, web `check` (68 tests) and
  `build`, markdownlint on the changelog: green. Not run: lychee, Spectral (OpenAPI unchanged), gitleaks.

## Repository hygiene (same pull request)

The notice-only GitHub Actions workflow is gone (it showed a green check that meant nothing and used runner
minutes); the stale `.opencode` agent skills (they described scripts that do not exist and GitHub Actions as the
gate) are gone, so `AGENTS.md` is the only agent entry point and now opens with a map and the rules that bite.
The README opens with a plain-language section for people who find the project by chance. The PR template
matches the real gate; issue templates link the status and the security policy; merged branches are deleted
on GitHub and the repository now deletes them on merge.
