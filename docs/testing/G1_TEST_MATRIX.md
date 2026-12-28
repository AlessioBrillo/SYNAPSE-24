# G1 test matrix — one ID per reproducible check

Every row is a test the tester can run without guessing. Each run writes
`evidence/<ID>_<timestamp>.json` through `scripts/bench_suite.py` or the
script named in the command column. A failed run writes evidence too: deleting
it is not allowed.

The IDs match `docs/onboarding/TESTER_PLAYBOOK.md`. The default kit is **Kit 2.0** (`band-kit2`): T10 and T15 do not apply to it and
`g1_acceptance.py` reports them as N/A. They stay for the old kit (`docs/hardware/SMOKE_KIT_V1.md`), selected with
`SYNAPSE_BUILD_VARIANT=band-bench`.

An image with simulated sensors (`band-sim`, `FIRST_HARDWARE_DAY.md` §2c) closes **no** row: the gate `sensors_are_real` fails every
live run, T04b refuses its readback, and `g1_acceptance.py` fails while it is selected.

| ID | What it proves | Command | Pass criterion | Evidence |
|---|---|---|---|---|
| T01 | Kit and toolchain are usable | `bench_suite.py incoming --verified-by "<name>"` | Toolchain READY and contract green; four hand-measured rows carry **values** (N8R8 marking + photo, 3V3/GND ohms + meter id, cell voltages 3.6–4.2 V, INA219 0x40 via T03) in `incoming_observations.json` and are signed by `--verified-by` (FAIL without values or signature). The pin map is proved by T03, not hand-attested | `evidence/T01_*.json` |
| T02 | The band has an identity and a factory record | `bench_suite.py factory --port COM3 --address <ble-addr>` | DIS/calibration serial `SYN-` + 12 hex, matching the boot log **and the DIS characteristic `2A25` read over BLE** | `evidence/T02_*.json` |
| T03 | Sensors answer on the I²C bus | `bench_suite.py sensors --port COM3 --log boot.log` | **Fresh** boot/factory log with `answers` lines for 0x57 PPG, 0x68 IMU (AD0 low; 0x69 exists only for the old kit), 0x40 INA219; the flashed variant must match the observed address (`band-kit2` and `band-bench` → 0x68, `band-bench-ad0` → 0x69) | `evidence/T03_*.json` |
| T04 | The flashed config is the contract | `validate_phase1_entry.py --live-hardware …` + gate report | Every readback field matches the **contract + bringup overrides** (`config/hardware.yaml` and `config/hardware_bringup.yaml`); a missing field is FAIL | `data/live_validation/gate_report.json` |
| T05 | 60 s of raw streaming without loss | `bench_suite.py stream --live --duration 60 --manifest <bench.json> --calibration-record <serial>.transport.json` | Fresh gate report bound to the manifest serial and the artifact hash, zero sequence gaps, zero `dropped` bytes, valid XDF; a missing calibration bundle is FAIL | `evidence/T05_*.json` |
| T06 | PPG quality is sustained | Same run as T07. Off the body it is reported, not judged: without a pulse the score is ambient noise | SQI ≥ 0.3 and MAP ≤ 0.5 for > 30 s | `evidence/T06_*.json` |
| T07 | Heart rate agrees with a reference | `bench_suite.py heart-rate --live --manifest <human.json> --verified-by "<name>" --calibration-record <serial>.transport.json`: a **human** manifest, electrodes on **both wrists**, 5 min; when the recording ends it asks for the chest strap's mean over the same minutes (a counted pulse as fallback) | MAE ≤ 2 bpm on a run of ≥ 300 s; `verified_by` required | `evidence/T07_*.json`, signed |
| T08 | RMSSD agrees with NeuroKit2 | Same run + reference `.npz`, path in the untracked `--session-overrides` | **INVESTIGATIONAL** (MVP-2.14): the measured value, the 5 ms threshold and the FAIL/PASS status stay in the gate report; a FAIL is investigational and does **NOT** block G1. `hr_accuracy` remains required | `evidence/T08_*.json` |
| T09 | INA219 reads a known load | `g1_measure.py ina219 --voltage-v <V> --resistance-ohm <R> --current-with-load-ma <I₁> --current-without-load-ma <I₀> --verified-by "<name>"` (multimeter V, 1 % load, both currents from the POWER stream) | The tool computes `1000 × V / R` mA (Ohm's law in mA) and checks `I₁ − I₀` within ±5 %; it writes a signed PASS/FAIL evidence file and exits 0 on PASS, 1 on FAIL. `--bench-values` is **not** used (it only accepts the two current rows) | `evidence/T09_*.json` |
| T10 | Two pods stay aligned (**old kit only**) | `bench_suite.py sync --pods a.xdf b.xdf` | **≥30 min overlap**, correlated ACC windows and `residual_ms` ≤ 10 ms from `sync.tier_budgets.T0.max_residual_drift_ms` in `config/hardware.yaml` | `evidence/T10_*.json` |
| T11 | The SOP gate report exists | `bench_suite.py g1-report --live --manifest <manifest.json> --calibration-record <serial>.transport.json` | Fresh report, `rehearsal: false`, overall PASS/FAIL recorded, and the requested `duration` matches the report; a six-hour row is produced **only** by `soak` (T12): `g1-report --duration 21600` without `--soak` is refused, and no live run overwrites an existing LabRecorderCLI non-rehearsal report; without `--manifest` a FAIL evidence is written, the command does not crash | `evidence/T11_*.json` |
| T12 | Six-hour soak: integrity, duration, power, configuration (worn or on the table; heart rate and PPG quality are T06/T07) | `bench_suite.py soak --live --manifest <manifest.json> --duration 21600 --calibration-record <serial>.transport.json` | Fresh report (`run_id` changed), `rehearsal: false`, `duration_s == 21600` **and measured `elapsed_s >= 21600`**, artifact **source = LabRecorderCLI** with an existing file and a 64-hex SHA-256 (not a rehearsal spool), zero drops, monotonic XDF | `evidence/T12_*.json`, `data/live_validation/gate_report.json` |
| T13 | 30-minute zero-drop window | `bench_suite.py drops-window --live --manifest <bench.json> --calibration-record <serial>.transport.json` (defaults to 1800 s; a longer live window also closes the row) | Fresh report, `rehearsal: false`, live hardware, **`duration_s >= 1800` and measured `elapsed_s >= 1800`**, zero dropped frames, zero `dropped` bytes and zero XDF drops, `research_stream_zero_loss` and `xdf_zero_drop` PASS. A 60 s green report never closes it | `evidence/T13_*.json`, `data/live_validation/gate_report.json` |
| T04b | Full device-config readback | `bench_suite.py config-readback --serial <serial> --address <ble-addr> [--log boot.log \| --expected-variant <variant>]` | Three attempts at most, all logged; last JSON object parses, all contract keys are present, payload ≥ 256 bytes and SHA-256 recorded, `cal_serial` equals the requested serial, no zero serial. `build_variant` equals the **flashed** variant: the bringup selection by default, a fresh boot log via `--log`, or an explicit operator choice via `--expected-variant` (the source is recorded in the evidence). An AD0-high band with `band-bench-ad0` passes; the same band with `band-bench` fails. **Harness only**: this proves the host-side parse; the real NimBLE long-read is still closed only with a board | `evidence/T04b_*.json` |
| T14 | ECG noise floor (benchmark, not a G1 blocker) | `g1_measure.py noise <capture.xdf> --verified-by "<verifier>"` | Signed `evidence/T14_*.json` with capture SHA-256, `true_noise_uv == std_uv` and `status` PASS iff std ≤ `bringup.validation.ecg_noise_max_uv` (30 µV provisional); exit 0 on PASS, 1 on FAIL | `evidence/T14_*.json` |
| T15 | ECG gain per rig (**old kit only**, benchmark, not a G1 blocker) | `g1_measure.py gain <capture1.xdf> <capture2.xdf> <capture3.xdf> --freq 10 --applied-mvpp 1 --configured-gain <gain> --verified-by "<verifier>"` | Signed `evidence/T15_*.json` with three hashes and `gain_measured` values; PASS iff the three agree within `ecg_gain_repeatability_pct` (5 %) and sit within `ecg_gain_nominal_dev_pct` (15 %) of 1100 and within 2×; one capture is reported as FAIL (repeatability unproven); exit 0/1 | `evidence/T15_*.json` |

## Measured, not judged

| What | Command | Why there is no threshold |
|---|---|---|
| ECG on a single forearm | `uv run python scripts/g1_measure.py ecg <capture.xdf>` | Nobody has measured how large the signal is there. Beats found, `r_wave_uv` and `noise_uv` go in the session notes and decide where a band's electrodes can be |
| The whole path through Averyn | `uv run python scripts/averyn_report.py export.zip --out data/sessions/averyn` | Expected: heart rate within 2 bpm of the strap and every loss explained (`BRINGUP_SOP.md` §3c). Not a G1 row: it exercises a second product |

## One verdict over the whole set

`uv run python scripts/g1_acceptance.py` reads the evidence above plus
`data/live_validation/gate_report.json` (the soak's) and prints `G1: PASS` or `G1: FAIL`
with every missing or failing ID. It requires fresh, signed rows for hand
measurements, a consistent band serial, a LabRecorderCLI artifact for T12, and
a signed PASS `hr_accuracy` (T07); T08 is reported but investigational. It is a host-only
assembly of the evidence — it never claims a measurement that was not taken.

## Rules

1. **No N/A on a live run for a required gate.** A missing reference, a silent
   POWER stream or an unreadable config is FAIL. Human-reference gates are N/A
   only in a `kind: bench` manifest, where no person was measured.
2. **Three attempts before a FAIL** for a BLE read that may be transient; all
   three are logged.
3. **A hand-filled row needs two names**: the tester who measured and the
   maintainer who verified (`--verified-by` for `--bench-values`). The row is
   recorded inside the run's history, not typed into a later report.
4. **A soak is not a rehearsal.** `--soak-rehearsal` output is marked
   `rehearsal: true` and is never evidence for T12.
5. **Retention is 24 months.** Keep manifests, XDF and reports together under
   `data/sessions/` (human) or `data/bench/` (technical). Both are gitignored.
