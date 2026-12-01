# MVP-2.16 — Chiusura operativa dell'accettazione di banco

**Status:** implementation complete; hardware verification (G1) still open. No
board, sensor, radio, phone or person was used in this increment. This increment
closes the software-side gaps that could turn the first bench day into a false
green or leave the tester without an executable row. It does **not** claim G1 is
closed.

`docs/hardware/STATUS.md` remains the single source of truth.

## What changed

1. **One status pointer again.** `AGENTS.md` claimed MVP-2.14 while `STATUS.md`
   said MVP-2.15, so `tests/test_docs_status_pointers.py` failed on the final
   tree. The pointer now names MVP-2.15 and the test also checks that every
   document declaring a "latest" increment names the corresponding increment
   document.
2. **Every acceptance row is documented.** T13 (30-minute zero-drop window) and
   T04b (full device-config readback) existed in `bench_suite.py` and `STATUS.md`
   but were absent from `G1_TEST_MATRIX.md`, `TESTER_PLAYBOOK.md` and
   `PROCUREMENT.md`. They now have exact commands, pass criteria, evidence paths
   and a test that requires the full ID set T01…T13 + T04b in both tester
   documents. T04b is explicitly marked as a host-side harness: the real NimBLE
   long-read still needs a board.
3. **T03 proves the flashed variant, not just the addresses.** `bench_suite.py`
   resolves `bringup.firmware.build_variant` to the expected IMU address using
   the validator's canonical `VARIANT_IMU_ADDR` map, reads the compiled variant
   from the fresh boot log, and fails when variant, expected address and
   observed address diverge (or the log has no variant). An AD0-high breakout
   flashed with `band-bench` can no longer pass T03.
4. **T04b binds the readback to this band.** A structurally valid but foreign
   `cal_serial`, or a `build_variant` different from the bringup selection, now
   fails the evidence. The payload hash, contract keys and three-attempt limit
   are unchanged.
5. **T13 means "at least 30 minutes".** The window gate accepts a longer live
   run (e.g. a 3600 s window) and requires a measured `elapsed_s >= 1800`; the
   exact-duration rule stays in place for T05/T11/T12. A report that only
   repeats the requested duration cannot close the row.
6. **T09 is fail-closed in the exit code.** `g1_measure.py ina219` writes the
   signed evidence either way, but returns 0 on PASS and 1 on FAIL, so an
   automated caller cannot mistake a red measurement for a green one.
7. **The runbooks stop contradicting the code.** `BRINGUP_SOP.md` no longer
   says a missing RMSSD reference fails a live run: `hr_accuracy` remains
   required, `rmssd_accuracy` stays investigational with its measurement and
   FAIL status reported. The playbook now says `device_profile.py example`
   prints to stdout (redirect it to `profilo.json`) and that an over-long
   `--fw` is refused rather than silently truncated; the bench-suite help says
   four kit rows, not five.
8. **Gain is never guessed.** `g1_measure.py gain` refuses to run without
   `--configured-gain` or a band `--serial` with a calibration record, because
   `gain_measured = ratio × configured_gain` would otherwise write a wrong
   value into the band's NVS. The `noise` subcommand keeps its warning, as it
   does not use the gain in its formula.

## Files touched

- `AGENTS.md`
- `scripts/bench_suite.py`, `scripts/g1_measure.py`
- `docs/testing/G1_TEST_MATRIX.md`, `docs/onboarding/TESTER_PLAYBOOK.md`,
  `docs/hardware/PROCUREMENT.md`, `docs/hardware/BRINGUP_SOP.md`
- `tests/test_acceptance_docs.py`, `tests/test_docs_status_pointers.py`,
  `tests/test_bench_suite_truthfulness.py`, `tests/test_g1_measure.py`
- `Roadmap.md`, `docs/hardware/STATUS.md`

## Verification

See the pull request and the gate evidence recorded there. The gate is
`.woodpecker/ci.yml` (`ci-local` locally, `ci/woodpecker/push/ci` on the server);
GitHub Actions is notice-only. No physical sensor, board, BLE link, phone or
human session was exercised in this increment.
