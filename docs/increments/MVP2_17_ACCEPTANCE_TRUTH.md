# MVP-2.17 — Verità di accettazione al primo banco

**Status:** implementation complete on this branch; hardware verification (G1) still
open. No board, sensor, radio, phone or person was used in this increment. This
increment removes the software paths that could turn the first bench day into a
false green: a valid AD0-high band could not close T04b, a soak report could be
overwritten by a non-soak run, a gate report could be attributed to another band
or a fabricated artifact, hand measurements had no verdict or signature, and no
single command assembled the G1 evidence set into a verdict.

`docs/hardware/STATUS.md` remains the single source of truth.

## What changed

1. **T04b accepts the variant that is actually flashed.** `bench_suite.py
   config-readback` resolves `build_variant` from a fresh boot log (`--log`) or
   from an explicit operator selection (`--expected-variant`); the default is
   still `bringup.firmware.build_variant`. The chosen source is recorded in the
   evidence. An AD0-high band flashed with `band-bench-ad0` no longer fails a
   row it legitimately passes, and a mismatch remains a FAIL.
2. **The soak evidence is protected.** `g1-report` refuses to produce a
   six-hour row without `--soak`, and no live validator run overwrites an
   existing LabRecorderCLI, non-rehearsal gate report. T12 is produced only by
   the `soak` subcommand.
3. **A gate report must belong to this run and this band.** The bench suite
   compares `device_serial` with the manifest, requires an existing artifact
   file and a 64-hex SHA-256 when the report claims one, rejects future-dated
   boot logs, requires a freshly rewritten T10 output and a non-negative
   residual, and validates the hand-measured T01 rows and the INA219 row.
4. **Gain and noise are executable, signed evidence.** `g1_measure.py noise`
   writes `T14_*.json` and `g1_measure.py gain` writes `T15_*.json` with a
   verifier, capture hash, thresholds and exit 0/1. The noise bound, the
   ±5 % three-capture repeatability, the ±15 % nominal deviation and the
   minimum capture duration are contract values in
   `config/hardware_bringup.yaml`, pinned by `check_contract.py`. T09 carries
   a timestamp, serial and optional session id.
5. **The validator stops accepting impossible modes and single samples.**
   `--dry-run --live-hardware` is refused; the measured-power gates require
   at least 30 POWER frames; T0/T1 sync limits are read from
   `sync.tier_budgets` in `config/hardware.yaml`; hand-measured rows must be
   finite numbers in range; a NeuroKit2 reference no longer forces an
   investigational RMSSD run red.
6. **The calibration bundle reaches the live run.** All live bench-suite
   commands accept and require `--calibration-record`; a missing hash-bound
   record is a FAIL, never a silent fallback to nominal values.
7. **One command gives the G1 verdict.** `scripts/g1_acceptance.py` reads the
   append-only evidence set and the gate report, maps T04/T06/T07/T08 to their
   gate names, requires signed and fresh rows, keeps T08 investigational, and
   prints `G1: PASS`/`G1: FAIL` with the failing IDs. A missing or foreign row
   cannot be omitted from the verdict.
8. **Runbooks match the code.** T11 no longer tells the tester to re-run a
   six-hour validation after the soak; T04b documents the AD0 flags; the SOP
   no longer tells the tester to hand-edit `gate_report.json` or to treat a
   missing RMSSD reference as blocking; the playbook lists both hand-measured
   rows; status pointers, budget and privacy/licensing claims are current.

## Files touched

- `scripts/bench_suite.py`, `scripts/g1_measure.py`, `scripts/validate_phase1_entry.py`,
  `scripts/device_profile.py`, `scripts/device_config_write.py`,
  `scripts/g1_acceptance.py` (new)
- `config/hardware_bringup.yaml`, `tools/check_contract.py`
- `tests/test_bench_suite_truthfulness.py`, `tests/test_g1_measure.py`,
  `tests/test_phase1_dry_run.py`, `tests/test_validator_acceptance_fixes.py` (new),
  `tests/test_g1_acceptance.py` (new), `tests/test_acceptance_docs.py`,
  `tests/test_docs_status_pointers.py`
- `docs/testing/G1_TEST_MATRIX.md`, `docs/onboarding/TESTER_PLAYBOOK.md`,
  `docs/hardware/BRINGUP_SOP.md`, `docs/hardware/PROCUREMENT.md`,
  `docs/hardware/FIRST_HARDWARE_DAY.md`, `docs/hardware/STATUS.md`,
  `Roadmap.md`, `AGENTS.md`, `README.md`, `compliance/PRIVACY.md`,
  `compliance/THIRD-PARTY-LICENSES.md`

## Verification

See the pull request for the exact gate transcript. The gate is
`.woodpecker/ci.yml` (`ci-local` locally, `ci/woodpecker/push/ci` on the
server); GitHub Actions is notice-only. No physical sensor, board, BLE link,
phone or human session was exercised in this increment.

## Not proven / deferred

- G1 remains open: no board, sensor, BLE link, phone, long-read on real NimBLE,
  INA219 known-load measurement, IMU bias at rest, PPG LED sweep, human session
  or six-hour soak. The new commands and the aggregator are the harness for
  those measurements, not the measurements themselves.
- G3 (5 mW system target), remote OTA transfer and its independent crypto
  review, PDR-02 bonding, PDR-03/04/06, and PDR-07/08 (G2) are unchanged.
- WESAD stays `partial` until the manually downloaded dataset is verified
  (issue #45).
- Archived increment documents remain immutable.
