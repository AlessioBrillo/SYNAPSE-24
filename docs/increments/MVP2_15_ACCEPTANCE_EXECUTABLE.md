# MVP-2.15 — Accettazione eseguibile al primo banco

**Status:** implementation complete on this branch; hardware verification (G1)
still open. No board, sensor, radio, phone or person was used in this
increment. This increment does **not** claim G1 is closed: it makes every G1
acceptance row executable, unambiguous and fail-closed so that the first bench
day cannot produce a green verdict from a red or missing measurement.

`docs/hardware/STATUS.md` remains the single source of truth.

## What changed

1. **The acceptance documents match the code (M1).** T08/RMSSD is
   `investigational` everywhere: the measured MAE, the 5 ms threshold and the
   FAIL/PASS status stay in the gate report, but a FAIL never blocks G1 and is
   never rewritten as a PASS. `hr_accuracy` remains required. `BRINGUP_SOP.md`
   now says the research service exposes seven characteristics but only six are
   notify-capable — SYNC is READ/WRITE and must not be subscribed — and removes
   the wrong `std × nominal / configured` noise formula: the wire value is
   already electrode-referred, so `true_noise_uv == std_uv`.
2. **T09 is an executable command (M2).** `g1_measure.py ina219` takes the
   multimeter voltage, the known load, the INA219 current with and without the
   load, and a verifier. It computes `1000 × V / R` mA (Ohm's law in mA, not
   amperes), checks `I₁ − I₀` within ±5 %, refuses bad inputs and writes a
   signed `evidence/T09_*.json`. The matrix, playbook and SOP no longer tell the
   tester to put that hand value into `--bench-values` (which accepts only the
   two current rows).
3. **The 150–600 mW envelope is a gate (M3).** `config/hardware.yaml` declares
   `power_budget.kit_envelope_mw`; `check_contract.py` pins its numeric bounds
   and the required gate name in both live and bench profiles; the validator's
   new `measured_power_in_kit_envelope` gate reads the measured POWER mean from
   this recording. It is N/A on a synthetic run, FAIL when the measurement is
   missing or outside the envelope, and never confused with G3's 5 mW system
   target.
4. **A 30-minute zero-drop window exists (M4).** `bench_suite.py drops-window`
   defaults to 1800 s, writes `evidence/T13_*.json`, and fails on a stale or
   short report, a rehearsal, a sequence gap, a dropped byte, or a missing
   drop counter. A green 60 s report cannot close it.
5. **The full config readback has an evidence harness (M5).**
   `bench_suite.py config-readback` performs three attempts, parses the last
   JSON object, records its length and SHA-256, compares every required key
   against the set in `check_contract.py`, and fails closed on a truncated
   payload, a missing key or a zero serial. It proves the host-side parse;
   only a real NimBLE long-read with a board can close that part of T04.
6. **The radio and baseline prerequisites are honest (M6/M7).**
   `virtual_band.py --probe` prints import-safe guidance about the
   peripheral-capable dongle, the Windows `0x180A` restriction and the debug
   Android phone needed by `check_phone_capture.py pull`. The runbook records
   those manual prerequisites. `validate_baseline.py --verify-data` prints
   expected dataset paths and checksum-pin status, verifies integrity and
   refuses to score; WESAD is still `partial` (issue #45).
7. **Governance claims are no longer stale (M8).** `DECISIONS.md`, the firmware
   README and the provisioning header now say OTA has verification/rollback
   but no remote transfer, and that Wi-Fi/cloud provisioning is not
   implemented. The pre-acquisition gate prints the €190 budget; the FIT
   comments say SPIFFS; `app_main.c` says ESP-IDF 5.5.5. Archived increment
   documents remain immutable.

## Verification (final tree, 2026-11-30)

Local gate replay in the Woodpecker container (`ci-local`, with Git Bash on
PATH). GitHub Actions is notice-only; the server check remains authoritative.

- `ruff check`/`ruff format --check`: clean; mypy green over `synapse24`, the
  SDK, `worker` and `backend`.
- `check_contract.py`: **201 checks OK**; generated contracts, interfaces and
  baseline claim green; phase-1 dry run PASS.
- Full suite: **1769 passed, 31 skipped**, coverage **84.40 %** over
  `src`/`worker`/`backend` (≥80 %). The skips are dataset-absent and
  TensorFlow-gated tests.
- Device-onboarding scripts suite: **126 passed, 87.09 %** (≥80 %). SDK suite:
  **70 passed, 89.32 %** (≥80 %).
- Firmware host C gate: **204 passed, 0 skipped, 0 failed**; compiled-parser
  gate: **2 passed, 0 skipped**. No OS-policy skip, so no Linux-only replay
  was needed beyond this container run.
- The `firmware-band` step was replayed separately in
  `espressif/idf:v5.5.5`, copying the tree into the container filesystem and
  sourcing `/opt/esp/idf/export.sh`: all six configurations built with their
  `sdkconfig` assertions (`FIRMWARE_BAND_LOCAL_OK`). `ci-local`'s own
  `firmware-band` step still cannot run on this host (`idf.py` is not on that
  container's PATH), and the server `ci/woodpecker/push/ci` check remains the
  authoritative result; no server was reachable from this machine.

## Not proven / deferred

- G1 remains open: no board, sensor, BLE link, phone, long-read on real NimBLE,
  INA219 known-load measurement, IMU bias at rest, PPG LED sweep, human session
  or six-hour soak. The new commands are the harness for those measurements,
  not the measurements themselves.
- G3 (5 mW system target), remote OTA transfer and its independent crypto
  review, PDR-02 bonding, PDR-03/04/06, and PDR-07/08 (G2) are unchanged.
- WESAD stays `partial` until the manually downloaded dataset is verified
  (issue #45).
- Cost constants duplicated in test helpers, the OTA C verifier host gate, and
  corrections to archived increment documents were explicitly left out of this
  increment.
