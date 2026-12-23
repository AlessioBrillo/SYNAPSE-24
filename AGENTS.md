# AGENTS.md — read this first

SYNAPSE-24 is a research wristband: ESP32-S3 firmware (ECG, PPG, IMU, power) that streams raw,
loss-accounted samples over BLE, and the host side (Python) that records, validates and analyses
them. The phone/web consumer is a separate repository, **Averyn**, bound to this one by the
contract in `contracts/`. Research platform, not a medical device.

## Map

| Path | What it is |
|---|---|
| `config/hardware.yaml` | **The single source of truth** for pins, rates, the BLE contract. `tools/generate_contracts.py` writes `contracts/`, the C header and the Python constants from it; never edit generated files |
| `contracts/` | Machine-readable contract (GATT v2, raw frame), golden vectors, fixtures. Averyn vendors these by sha256 |
| `firmware/esp32_band/`, `firmware/common/` | ESP-IDF v5.5.5 firmware; seven build variants (see the CI gate below) |
| `src/synapse24/`, `sdk/python/` | Host pipeline and the device SDK (codec, consumer, transport) |
| `scripts/` | Bench and acceptance tooling (`validate_phase1_entry.py`, `bench_suite.py`, `g1_*.py`, `virtual_band*.py`) |
| `tests/` | One suite; `tests/firmware_host/` compiles firmware C on the host with stubs |
| `docs/hardware/STATUS.md` | **What is proven and what is not.** Read it before claiming anything works |
| `docs/increments/` | One document per increment: why, what changed, proven/not proven, debt |

## Rules that bite

- Nothing has run on a board. Never write "works" for firmware behaviour: write "compiled" or
  "host-tested", and say what was not run.
- A change to the contract sections of `config/hardware.yaml` means: regenerate, bump the contract
  version, update the hashes in `docs/contracts/AVERYN_INTERFACE.md`, and note the Averyn re-pin
  (`python scripts/check_averyn_pin.py ../Averyn`).
- A skipped host-C test is not a pass. A lost sample is counted, never dropped silently.
- No live recording without a manifest (pseudonym and consent); nothing under `data/`,
  `evidence/` or `data/calibration/` is committed.
- Every increment updates `STATUS.md`, the increment doc, `README.md` and the pointer below;
  `tests/test_docs_status_pointers.py` checks them.

## CI gate

GitHub Actions is not the gate. The single source of truth is `.woodpecker/ci.yml`.

- **Local, no server:** `ci-local` from the repo root (Docker running). Exit 0 = green.
  Never run `woodpecker-cli exec` directly on the checkout: it bind-mounts the repo and
  install steps would overwrite host dependencies.
  On a Windows host the containerized run is not viable (the workspace is a bind mount
  that cannot serve the ~10k files of TensorFlow, and the machine may be running other
  pipelines): `bash scripts/run_gate_locally.sh` runs the **same command sequence** of
  `.woodpecker/ci.yml` directly on the host, step by step, and prints
  `GATE SEQUENCE: ALL GREEN` only if every step passed. It is the local equivalent of the
  gate, not a replacement for the server run.
- **Server:** push the branch; the check is `ci/woodpecker/push/ci` (`gh pr checks <n> --watch`).
- **Real-signal chain (MVP-1.8):** `tests/test_real_signal_chain.py` (ECG MIT-BIH through the C raw-frame encoder, fixture `tests/fixtures/mitbih_ecg_30s.npz`) runs in the suite; it needs the host C codec like the other C host tests, so a "policy blocked" skip there is not a pass. `tests/test_real_ppg_chain.py` does the same for a real finger PPG (BIDMC fixture) through `synapse_rr.c`; the PPG RMSSD is ~5x the ECG's on record 02 with every detector tried (not a filter bug) and is pinned as a known limit, so `CONFIG_SYNAPSE_RR_ENABLE` stays off. `g1_measure.py` computes the SOP 4a bench numbers from the ECG stream (uV on the wire, not ADC counts); first day without hardware: `docs/hardware/FIRST_HARDWARE_DAY.md`. WESAD (wrist, in motion) was not run: `docs/increments/MVP1_8_REAL_SIGNAL.md`.
- **TensorFlow is the `train` extra** (`uv sync --extra train`): a plain `uv sync --dev --frozen`, the gate and the Docker images do not install it (it was a core dependency, ~10k files and 2+ GB, used only by the triage training and quantisation). Every TensorFlow import is guarded, so the tests that need it skip without it; training and `quantize_and_deploy.py` need the extra.
- **GitHub Actions** is not used: there is no workflow (the notice-only one was removed in MVP-2.21), so a PR shows no Actions check, by design.
- **Not in the gate:** baseline-validation (downloads datasets), triage-model training, PyPI release, firmware builds outside the `firmware-band` step, and the radio side of the virtual band (`scripts/virtual_band.py`, `check_phone_capture.py pull`: manual, see `docs/hardware/VIRTUAL_BAND_RUNBOOK.md`; their pure cores `virtual_band_core.py` and `check_phone_capture.py` are tested in the suite).
- **Increment status:** the authoritative state is `docs/hardware/STATUS.md` (latest: MVP-3.0, `docs/increments/MVP3_0_KIT2.md`; MVP-2.21: `docs/increments/MVP2_21_DAY_ONE_TRUTH.md`; MVP-2.20: `docs/increments/MVP2_20_ARRIVAL_TRUTH.md`; MVP-2.19: `docs/increments/MVP2_19_FIRST_POWER_ON.md`; MVP-2.18: `docs/increments/MVP2_18_ACCEPTANCE_TRUTH_FIXES.md`; MVP-2.17: `docs/increments/MVP2_17_ACCEPTANCE_TRUTH.md`; MVP-2.16: `docs/increments/MVP2_16_ACCEPTANCE_CLOSURE.md`; MVP-2.15: `docs/increments/MVP2_15_ACCEPTANCE_EXECUTABLE.md`; MVP-2.14: `docs/increments/MVP2_14_FIRST_DEVICE_TRUTH.md`). Previous: MVP-2.13 (`docs/increments/MVP2_13_REAL_DEVICE_UNBLOCK.md`), MVP-2.12 (`docs/increments/MVP2_12_IMU_ADDRESS_VARIANT.md`).
- **Gate steps (2026-12-02):** ruff check/format (unused imports included), mypy (`synapse24`, the SDK, `worker` and `backend`), `check_contract`, `generate_contracts --check`, `check_interfaces`, `check_baseline_claim`, phase1 dry-run, format conformance (`fitdecode`/`pyxdf`), the signed OTA chain (`tests/test_ota_sign.py`), the full test suite with coverage over `src`, `worker`, `backend` (>= 80 %), a **second coverage gate over the device-onboarding scripts** (`tests/test_device_profile.py`, `test_bench_suite_truthfulness.py`, `test_g1_measure.py`, `test_factory_calibrate.py`, `test_device_config_write.py`, `test_bench_suite.py`, `test_g1_acceptance.py`, `test_validator_acceptance_fixes.py`; `--cov=scripts --cov-fail-under=80`), the SDK suite with its own >= 80 %, the firmware host C gate (raw-frame parity, research service, PPG SQI, BLE contract, INA219 host gate), and the `firmware-band` ESP-IDF step (band-full, band-core, band-bench, band-bench-ad0, band-kit2, band-full+RR, band-product). Fixture drift checks run inside the suite. `scripts/g1_acceptance.py` is the host-side assembly of the G1 evidence verdict; it needs no hardware.
  - **"14 modules" means the 14 host-C modules** run by `scripts/host_c_gate.py` (default group); the compiled per-unit JSON parser is a **separate gate** (`host_c_gate.py --group parser`, 2 tests), not part of those 14. `scripts/gcc_probe.py` is a **local-only** compiler probe, not a gate step.
- **Firmware step:** `firmware-band` builds the seven configurations above; `run_gate_locally.sh` never runs it (needs the ESP-IDF image and more memory than this host has). There is no second firmware job anywhere to keep aligned.
- **Status:** see `docs/hardware/STATUS.md` and the increment docs. Windows Application Control can block freshly built C DLLs and the ESP-IDF step cannot run on this host: replay the C host gate in the Linux container and read the server `firmware-band` result before calling the gate green.
- **Running the gate on this Windows host (MVP-1.3):** one `run_gate_locally.sh` run is killed when memory is low, so
  run it in pieces (each light step, the suite in chunks of 10 test files with `--cov-append`, then
  `coverage report --fail-under=80`, the SDK suite, `scripts/gcc_probe.py`). Windows Application Control intermittently
  blocks the DLLs the C host tests compile: those tests then **skip**, and a skip is not a pass. The script does not
  fail on them (a skip is not a failure), so the host C gate step runs with `-rs` and prints the reason of every skip:
  **zero skips are expected there**, and any "OS policy blocked" / "host policy blocked" line means rerun those tests in
  the gate's Linux container before calling the gate green. Details: `docs/increments/MVP1_3_FIRST_LIGHT.md`.
- Done / merge-ready means this gate is green on the final tree. See `~/.agents/CI.md`.
