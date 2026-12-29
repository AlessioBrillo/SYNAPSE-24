# SYNAPSE-24: an open research wristband for biosignals

[![License: AGPL-3.0-or-later / Commercial](https://img.shields.io/badge/license-AGPL--3.0--or--later%20%2F%20Commercial-blue.svg)](compliance/LICENSING.md)
[![CI gate: Woodpecker](https://img.shields.io/badge/CI-Woodpecker-blue)](.woodpecker/ci.yml)
[![Hardware: not yet verified](https://img.shields.io/badge/hardware-not%20yet%20verified-orange)](docs/hardware/STATUS.md)

> **Research platform — not a medical device.** SYNAPSE-24 has no regulatory clearance and must not be used for diagnosis or clinical decisions. See [COMPLIANCE.md](compliance/COMPLIANCE.md) and [PRIVACY.md](compliance/PRIVACY.md).

## In one minute

SYNAPSE-24 is a do-it-yourself **research wristband** and the software around it. A small
board (an ESP32-S3) reads the heart's electrical signal (**ECG**), the pulse through the skin
(**PPG**) and movement (**IMU**), timestamps every sample and sends it over **Bluetooth Low
Energy**. On the other side:

- a **PC** records the raw signals in a standard research format (LSL/XDF) for analysis;
- the companion app **[Averyn](https://github.com/AlessioBrillo/Averyn)** (phone and web) shows
  heart rate, signal quality and, with explicit consent, the raw signals.

```
 wrist                       radio (BLE)                 phone / PC
┌──────────────────────┐    ┌──────────────┐    ┌──────────────────────────────┐
│ ESP32-S3 band        │    │ contract 2.6 │    │ Averyn app: HR, quality,     │
│ ECG · PPG · IMU      │───▶│ (contracts/) │───▶│ raw signals with consent     │
│ timestamps, loss     │    │ one format,  │    │ PC: LSL → XDF recordings,    │
│ counters, power      │    │ two readers  │    │ validation and analysis      │
└──────────────────────┘    └──────────────┘    └──────────────────────────────┘
```

The point of the project is **honest data**: every lost sample is counted, every modelled
value is marked as such, and nothing is called "working" until it has been measured.

## Where it stands

| | Status |
|---|---|
| Signal processing, host pipeline, firmware | Built and tested on public datasets, recorded signals and a simulated band |
| Real hardware | **Never run on a board yet.** The parts are being bought; the first bench day is fully scripted |
| Authoritative status | [`docs/hardware/STATUS.md`](docs/hardware/STATUS.md) — "What is proven" / "What is not proven" (latest increment: MVP-3.7, `docs/increments/MVP3_7_ONE_KIT_REAL_DATA.md`; previous MVP-3.6, `docs/increments/MVP3_6_ENCRYPTED_LINK.md`; MVP-3.5, `docs/increments/MVP3_5_FIRST_RADIO.md`; MVP-3.4, `docs/increments/MVP3_4_RIGHT_KIT.md`; MVP-3.3, `docs/increments/MVP3_3_REACHABLE_VERDICT.md`; MVP-3.2, `docs/increments/MVP3_2_BENCH_TRUTH.md`; MVP-3.1, `docs/increments/MVP3_1_BENCH_AND_ANALYSIS.md`) |
| Phase 0 baseline claims | `partial` |

## Start here

| You are… | Read |
|---|---|
| Curious about the project | this page, then [Roadmap.md](Roadmap.md) |
| Building the hardware | [PROCUREMENT.md](docs/hardware/PROCUREMENT.md) (what to buy) → [FIRST_HARDWARE_DAY.md](docs/hardware/FIRST_HARDWARE_DAY.md) → [BRINGUP_SOP.md](docs/hardware/BRINGUP_SOP.md) |
| A maintainer or contributor | [CONTRIBUTING.md](CONTRIBUTING.md), [Architecture.md](Architecture.md), [STATUS.md](docs/hardware/STATUS.md), the increments in [docs/increments/](docs/increments/) |
| An AI coding agent | [AGENTS.md](AGENTS.md): the gate, the rules and the traps of this repository |
| Integrating an app | [AVERYN_INTERFACE.md](docs/contracts/AVERYN_INTERFACE.md) and the machine-readable [contracts/](contracts/) |

## Host pipeline (Phase 0)

The analysis side implements the **Phase 0** foundation per [Architecture.md](Architecture.md) and [Roadmap.md](Roadmap.md):

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        SYNAPSE-24 Phase 0 Pipeline                          │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Public Datasets          Signal Processing          Edge AI                │
│  ┌──────────────┐         ┌──────────────────┐    ┌──────────────────┐    │
│  │ WESAD        │────────▶│ NeuroKit2        │    │ Edge Impulse     │    │
│  │ (15 subjects,│         │ MNE-Python       │    │ TFLM Quantization│    │
│  │  ECG/EDA/ACC)│         │ BioSPPy          │    │ ESP32 Deploy     │    │
│  └──────────────┘         │ pyHRV            │    └──────────────────┘    │
│  ┌──────────────┐         │ YASA (sleep)     │                            │
│  │ MIT-BIH      │────────▶│                  │    Validation             │
│  │ (48 records, │         │ Quality Metrics: │    ┌──────────────────┐    │
│  │  gold R-peaks)│        │ • ECG: Se/PPV,   │    │ WESAD 3-class    │    │
│  └──────────────┘         │   RMSSD MAE      │    │ stress ≥80%      │    │
│  ┌──────────────┐         │ • PPG: SQI, PI,  │    │ MIT-BIH R-peak   │    │
│  │ Sleep-EDF,   │         │   MAP            │    │ Se≥99.6%, PPV≥99.6%│   │
│  │ DEAP, fNIRS  │         │ • EEG: SF, α/β   │    └──────────────────┘    │
│  └──────────────┘         └──────────────────┘                            │
│                                                                             │
│  Synchronization & Storage                                                 │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │ Lab Streaming Layer (LSL) → XDF (Extensible Data Format)           │   │
│  │ • Millisecond-precision multi-stream sync                          │   │
│  │ • Per-stream metadata (type, units, sampling rate, device info)    │   │
│  │ • Embedded signal quality metrics per segment                      │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Quick Start

### Prerequisites

- Python 3.11+
- [uv](https://github.com/astral-sh/uv) (recommended) or pip

### Installation

```bash
# Clone and enter
git clone https://github.com/AlessioBrillo/SYNAPSE-24.git
cd SYNAPSE-24

# Install with uv (fast, reproducible)
uv sync --dev

# Or with pip
pip install -e ".[dev]"
```

### Run Full Pipeline

```bash
# 1. Ingest and process WESAD + MIT-BIH (first run: 2.25 GB download, 14 GB on disk;
#    WESAD is for scientific, non-commercial use only)
uv run python scripts/ingest_datasets.py --dataset both

# 2. Validate against published baselines
uv run python scripts/validate_baseline.py --dataset both

# 3. Run test suite
uv run pytest --cov=src --cov=worker --cov=backend --cov-fail-under=80
```

### Expected Baseline Results — targets, not measured on this tree

These are acceptance **targets**, not measured results: the Phase 0 baseline
artifact is still `partial` (see "Phase 0 Exit Criteria" below).

| Metric | Target | Published Benchmark |
|--------|--------|---------------------|
| WESAD 3-class stress accuracy | ≥80% | 80% (Schmidt et al., ICMI 2018) |
| MIT-BIH R-peak Sensitivity | ≥99.6% | 99.6%+ (standard) |
| MIT-BIH R-peak PPV | ≥99.6% | 99.6%+ (standard) |
| RMSSD MAE | <5 ms | — |

## Command-Line Interfaces

The stack ships two CLIs, one per side of the loop:

| CLI | Package | Role | Commands |
|---|---|---|---|
| `synapse` | `sdk/python/synapse_device/` (Apache-2.0) | **device layer**: codec, transport, clock, XDF/FIT readers and writers | `discover`, `info`, `record`, `inspect` |
| `synapse-sessions`, `synapse-report`, `synapse-export` | `src/synapse24/` (host pipeline) | **analysis / representation**: session catalog, SessionReport v1, XDF → FIT export with HRV | catalog / report / export |

```bash
# Device layer (SDK)
synapse discover                                     # scan for pods (BLE adapter required)
synapse info                                         # device info / battery / sensors
synapse record --source synthetic --out session.xdf --duration 30
synapse inspect session.xdf                          # streams of an XDF, records of a FIT

# Host pipeline
synapse-sessions index data/sessions --out catalog.json
synapse-report catalog.json <session_id>
synapse-export session.xdf session.fit --window-s 30
```

The SDK CLI no longer offers `export`, `index`, `report` or `analyze`: those
commands were stubs that never worked, and the analysis/representation side now
lives in the host pipeline, so the same job is never implemented twice.
Invoking one of them prints where it moved and exits with code 2.
`python -m synapse24.sessions`, `python -m synapse24.report` and
`uv run python scripts/export_session_fit.py` remain available as equivalent
entry points. `synapse record` records from the synthetic source (`--source synthetic`, the
default) or from a pod (`--source <ble-address>`, wall-anchored pod stamps); the
BLE path has not been run against a band.

There is exactly one encoder per format: `synapse_device.fit` (FIT) and
`synapse_device.xdf_writer` (XDF). The host pipeline and the export script
write with them, the stateless worker reads FIT with `synapse_device.fit`, and
`tests/test_format_conformance.py` proves the files are standard — readable by
the third-party parsers `fitdecode` and `pyxdf`.

The same read-side services are exposed over HTTP by the Data Plane API
(`backend/`), local-only by default (`127.0.0.1:8000`), with an explicit CORS
origin allowlist and an optional bearer token (`SYNAPSE_API_TOKEN`); see
[docs/contracts/AVERYN_INTERFACE.md](docs/contracts/AVERYN_INTERFACE.md).

## Project Structure

```
SYNAPSE-24/
├── Architecture.md          # System architecture (governing document)
├── Roadmap.md              # Phase-based execution plan + increment status table
├── pyproject.toml          # Dependencies, tool config (ruff, mypy, pytest); TensorFlow is the `train` extra
├── firmware/               # ESP32-S3 band (ESP-IDF): common/ drivers + scheduler, esp32_band/ app
├── contracts/              # Machine-readable contracts (GATT v2, raw frame, FIT fields) + golden vectors
├── sdk/python/             # synapse-device: frame codecs, transport, XDF/FIT writers (Apache-2.0)
├── backend/, worker/       # Local Data Plane API and the stateless analysis worker
├── tools/                  # Contract and interface checkers, generators
├── docs/                   # hardware/ (SOP, procurement), contracts/, increments/, archive/
├── src/
│   └── synapse24/
│       ├── __init__.py
│       ├── acquisition/    # Tiered acquisition, state machine, clock sync
│       │   ├── __init__.py
│       │   ├── clock_sync.py       # Multi-pod clock synchronization
│       │   ├── coordinator.py      # Sensor pod coordination
│       │   ├── immobility.py       # IMU-based immobility detection
│       │   ├── live_lsl_sync.py    # Live LSL stream synchronization
│       │   ├── live_validator.py   # Live signal quality validation
│       │   ├── night_window.py     # Sleep window scheduler
│       │   ├── power_budget.py     # Energy budget management
│       │   ├── state_machine.py    # T0/T1/T2 tier state machine
│       │   ├── sync_marker_stream.py # Sync marker management
│       │   └── tier1_coordinator.py # Tier 1 EEG coordination
│       ├── config/         # Configuration loader
│       │   ├── __init__.py
│       │   └── loader.py   # Hardware config with env var expansion
│       ├── edge_ai/        # Edge AI / TinyML pipeline
│       │   ├── __init__.py
│       │   ├── deployment.py       # TFLM deployment artifacts
│       │   ├── model.py            # Model configuration
│       │   ├── quantization.py     # INT8/Float16 quantization
│       │   ├── training.py         # Model training
│       │   ├── wesad_int8_closure.py # WESAD INT8 closure gate
│       ├── hardware/       # Hardware abstraction layer
│       │   ├── __init__.py
│       │   ├── base.py           # Board adapter base classes
│       │   ├── cerelog.py        # Cerelog ESP-EEG adapter
│       │   ├── emotibit.py       # EmotiBit adapter
│       │   ├── esp32_tier0.py    # ESP32-S3 Tier 0 adapter
│       │   ├── inear_eeg.py      # In-ear EEG adapter
│       │   ├── raw_codec.py      # Raw research-sample frame codec (host)
│       │   ├── research_ble_client.py # BLE client (injected transport)
│       │   ├── research_client.py # Frame decoder + 64-bit clock + gap detection
│       │   ├── registry.py       # Device registry
│       │   └── synthetic.py      # Synthetic board for CI/testing
│       ├── ingestion/      # Public dataset pipelines
│       │   ├── __init__.py
│       │   ├── cerelog_eeg.py    # Cerelog EEG ingestion
│       │   ├── deap.py           # DEAP dataset ingestion
│       │   ├── mitbih.py         # MIT-BIH ingestion & R-peak validation
│       │   ├── sleep_edf.py      # Sleep-EDF ingestion & sleep staging
│       │   ├── wesad.py          # WESAD ingestion & processing
│       │   └── wesad_surrogate.py # WESAD surrogate windows for fusion
│       ├── signal_quality/ # SNR, SQI, HRV, artifact metrics
│       │   ├── __init__.py
│       │   ├── base.py           # QualityThresholds, SignalQualityMetrics
│       │   ├── ecg.py            # R-peaks, HRV, validation
│       │   ├── eeg.py            # Spectral flatness, alpha ratio
│       │   ├── fnirs.py          # fNIRS quality metrics
│       │   └── ppg.py            # SQI, perfusion index, MAP
│       └── utils/          # LSL/XDF utilities
│           ├── __init__.py
│           ├── xdf.py            # XDF I/O, validation, round-trip
│           └── xdf_correction.py # Timestamp drift correction
│       ├── sessions/       # Session catalog (XDF/FIT indexing)
│       │   ├── __init__.py
│       │   ├── __main__.py
│       │   └── catalog.py
│       └── report/         # SessionReport v1 representation
│           ├── __init__.py
│           ├── __main__.py
│           └── report.py
├── scripts/
│   ├── __init__.py
│   ├── download_datasets.py      # Dataset downloader with verification
│   ├── ingest_datasets.py        # Main ingestion entry point
│   ├── quantize_and_deploy.py    # Quantization & deployment
│   ├── reproduce_wesad_fusion.py # WESAD fusion reproduction
│   ├── train_triage.py           # Triage model training
│   ├── validate_baseline.py      # Baseline validation entry point
│   ├── validate_live_sync.py     # Live sync validation
│   ├── validate_live_tier0.py    # Live Tier 0 validation
│   ├── validate_phase0_exit.py   # Phase 0 exit gate
│   └── validate_phase1_entry.py  # Phase 1 entry gate (hardware bringup)
├── tests/
│   ├── fixtures/                 # Test fixtures & synthetic data
│   ├── test_acquisition_unit.py     # Unit tests for acquisition
│   ├── test_canonical_wesad_windows.py # WESAD window tests
│   ├── test_cerelog_eeg.py          # Cerelog EEG tests
│   ├── test_clock_sync.py           # Clock sync tests
│   ├── test_dataset_integrity.py    # Dataset integrity checks
│   ├── test_edge_ai.py              # Edge AI tests (requires TensorFlow)
│   ├── test_inear_eeg.py            # In-ear EEG tests
│   ├── test_ingestion.py            # Ingestion pipeline tests
│   ├── test_lsl_live_sync.py        # Live LSL sync tests
│   ├── test_mitbih_closure_gate.py  # MIT-BIH closure gate
│   ├── test_motion_gating_blocks_tier1.py # Motion gating tests
│   ├── test_per_tier_broadcast.py   # Per-tier sync broadcast tests
│   ├── test_phase0_exit_gate.py     # Phase 0 exit gate tests
│   ├── test_phase0_real_data_closure.py # Real data closure tests
│   ├── test_phase1_dry_run.py       # Phase 1 dry-run tests
│   ├── test_power_budget_physics.py # Power budget physics tests
│   ├── test_signal_quality.py       # Signal quality unit tests
│   ├── test_sleep_edf_real_data_closure.py # Sleep-EDF closure tests
│   ├── test_tier_promotion_cycle.py # Tier promotion cycle tests
│   ├── test_tier_durations.py       # Tier duration tracking tests
│   ├── test_tier1_xdf_drift_correction.py # Tier 1 XDF drift correction
│   ├── test_live_wrap_timecompression.py # Time-compressed 32-bit wrap / soak / reconnect
│   ├── test_sop_end_to_end.py       # The assembled SOP against a synthetic pod
│   ├── test_research_service_host.py # Behavioural gate: the pod must TRANSMIT
│   ├── test_wesad_fusion_closure.py # WESAD fusion closure tests
│   ├── test_wesad_int8_closure.py   # WESAD INT8 closure tests
│   └── test_xdf_correction.py       # XDF timestamp correction tests
├── config/
│   ├── hardware.yaml            # Canonical hardware configuration
│   └── hardware_bringup.yaml    # Bringup-specific overrides
├── .github/
│   └── workflows/
│       └── ci.yml               # A notice only: the gate is .woodpecker/ci.yml
└── data/
    ├── wesad/                   # Raw WESAD (gitignored)
    ├── mitbih/                  # Raw MIT-BIH (gitignored)
    └── processed/               # Output XDF + JSON (gitignored)
```

## Signal Quality Framework

### ECG Metrics
- **R-peak Sensitivity/PPV** vs. annotated beats (tolerance: 50ms)
- **RMSSD MAE** between detected and reference RR intervals
- **HRV**: time-domain (SDNN, RMSSD, pNN50) + frequency-domain (LF, HF, LF/HF — the ratio is reported only for windows ≥120 s; below that the `lf_hf_ratio` key is absent and `lf_hf_status` is `window_too_short`)

### PPG Metrics
- **SQI** (Signal Quality Index): weighted combination of perfusion index, spectral entropy, spectral SNR, peak/RR regularity
- **Perfusion Index**: (AC/DC) × 100%
- **MAP** (Motion Artifact Probability): spectral flatness + HF energy + accelerometer correlation (the accelerometer is resampled onto the PPG time base instead of being silently dropped)

### EEG Metrics
- **Spectral Flatness** (Wiener entropy): tonal vs. noisy spectrum
- **Alpha Band Ratio**: alpha power / total power (eyes-closed target >0.3)
- **Band Powers**: delta, theta, alpha, beta, gamma

### fNIRS Metrics
- **CV DC**: coefficient of variation of DC component
- **SNR**: signal-to-noise ratio in dB
- **Motion Correlation**: correlation with accelerometer
- **Short Channel Correlation**: superficial signal regression quality

## LSL / XDF Integration

The band's research service produces these **actual LSL/XDF streams** (rates
from `config/hardware.yaml`; none has been measured on hardware yet):

```
SYNAPSE_ECG_T0   500 Hz   ECG, µV on the wire (µV = ADC counts / configured gain)
SYNAPSE_PPG_T0    50 Hz   PPG, raw s32 counts (red + IR)
SYNAPSE_ACC_T0    50 Hz   3-axis acceleration, g
SYNAPSE_GYRO_T0   50 Hz   3-axis gyroscope, dps
SYNAPSE_MAG_T0    50 Hz   3-axis magnetometer, µT
SYNAPSE_Power      1 Hz   INA219 voltage/current/power/battery % (or a model bit)
```

Public-dataset ingestion writes its own dataset-specific XDF stream names and
rates (see the readers in `src/synapse24/ingestion/`); do not assume
the band's stream layout applies to WESAD or MIT-BIH files.

Validate an XDF:
```python
from synapse24.utils import validate_xdf

summary = validate_xdf(Path("data/processed/S2_wesad.xdf"))
```

## Tiered Acquisition (Architecture.md, principle 2)

| Tier | Modalities | When | Power | Purpose |
|------|------------|------|-------|---------|
| **T0** | PPG, IMU, Temp, 1-2ch EEG (in-ear) | Continuous H24 | ~5 mW avg | Always-on monitoring |
| **T1** | EEG 6-16ch, fNIRS, ECG rest | Immobility / Sleep | ~50 mW avg | High-density neuro |
| **T2** | Cognitive tasks, calibration | User-initiated | ~100 mW burst | Labeled data collection |

**Motion Gate (Architecture.md, principle 2: tiered acquisition)**: T0→T1 promotion requires measured-clean PPG (SQI ≥0.5, MAP ≤0.5) + immobility + power budget.

**Clock Sync (Architecture.md, "Limiti fisici che restano": multi-node sync)**: Multi-pod synchronization via LSL markers + accelerometer correlation. T0 budget: ≤10ms residual drift. T1 budget: ≤1ms.

## Development

### Code Quality

```bash
# Format
uv run ruff format .

# Lint
uv run ruff check .

# Type check
uv run mypy --package synapse24 --config-file pyproject.toml

# Test with coverage (the gate's three-package command)
uv run pytest --cov=src --cov=worker --cov=backend --cov-fail-under=80
```

### Configuration

All configuration via environment variables or YAML files in `config/`:

- `config/hardware.yaml` — Canonical hardware configuration (pods, sync, power, motion, immobility, night window)
- `config/hardware_bringup.yaml` — Bringup-specific overrides (firmware, BLE, validation, triage model, logging)

Environment variables for secrets (BLE MACs, serial ports):
```bash
export SYNAPSE_FOREARM_BLE="aa:bb:cc:dd:ee:ff"
export SYNAPSE_FOREARM_SERIAL="COM3"
export SYNAPSE_HEAD_BLE="aa:bb:cc:dd:ee:ff"
export SYNAPSE_HEAD_SERIAL="/dev/ttyUSB0"
```

## Phase 0 Exit Criteria (targets, not re-verified here)

These were written as acceptance targets. They are **not** a status report:
the committed baseline artifact (`docs/baselines/phase0_results.json`) is
still `partial`, so no row below counts as achieved on this tree. The
software layer stays re-provable at any time via the CI gate
(`bash scripts/run_gate_locally.sh`).

- [ ] WESAD 3-class stress classification ≥80% accuracy (GroupKFold CV)
- [ ] MIT-BIH R-peak Sensitivity ≥99.6%, PPV ≥99.6%
- [ ] RMSSD MAE <5 ms
- [ ] Sleep-EDF sleep staging Cohen's κ per-subject floor
- [ ] Multi-pod LSL/XDF zero-drop round-trip verification
- [ ] Tier 0 sync ≤10ms residual drift, Tier 1 sync ≤1ms
- [ ] Edge AI triage model INT8 quantization with measured accuracy drop
- [ ] Power budget physics validated for 24h T0 + 10h T1
- [ ] Full test suite: lint, typecheck, 80%+ coverage, all tests pass

> Measured on 2026-12-24 with real data: WESAD 0.655 against a 0.80 target (missed), MIT-BIH closure records Se 0.9993 / PPV 0.9998 / RMSSD MAE 1.97 ms, Sleep-EDF median kappa 0.684.
> The artifact stays `partial` because WESAD misses its target; details in
> docs/hardware/READINESS_GATE.md, checked by tools/check_baseline_claim.py.

## Hardware Readiness (pre-purchase)

The software side of Phase 1 is as far as it can go without a board: the firmware host C
gate, replays of recorded ECG/PPG through the firmware's own code, and a simulated pod
prove what can be proven off the bench. They do **not** prove the firmware on the real
hardware (it has never run on a board; see `docs/hardware/READINESS_GATE.md`). One
command answers "can I order the kit?":

```bash
uv run python tools/pre_acquisto_gate.py
# "PRE-ACQUISITION GATE: ORDER THE SMOKE KIT" (exit 0)
# or "DO NOT ORDER — the following gates failed"      (exit 1)
```

Its scope is `docs/hardware/READINESS_GATE.md`; what to buy and on what
evidence is `docs/hardware/PROCUREMENT.md`; the bench procedure is
`docs/hardware/BRINGUP_SOP.md`; the two energy budgets (kit measured vs
system target) are `docs/hardware/POWER_BUDGET.md`.

## Roadmap Alignment

| Phase | Timeline | Focus | Status |
|-------|----------|-------|--------|
| **Phase 0** | Weeks 1-4 | Software stack, public data, baselines | code complete; baseline claims `partial` |
| Phase 1 | Months 2-5 | ECG+PPG+IMU rig, LSL sync, measured power | 🔄 **Software ready for the first bench day; nothing verified on hardware** (smoke kit per `docs/hardware/PROCUREMENT.md`, budget ~€245; authoritative state: `docs/hardware/STATUS.md`) |
| Phase 2 | Months 5-12 | Real EEG (Cerelog/PiEEG), multimodal sync | ⏳ Planned |
| Phase 3 | Months 12-24+ | Edge AI fusion, fNIRS, 24/7 wearability | ⏳ Planned |

## References

- **Architecture**: [Architecture.md](Architecture.md) — Decoupled sensor/hub, tiered acquisition, edge triage
- **Roadmap**: [Roadmap.md](Roadmap.md) — Budget, milestones, dataset references
- **Hardware gates**: [docs/hardware/READINESS_GATE.md](docs/hardware/READINESS_GATE.md) — what must be true before spending money on sensors
- **Hardware bringup**: [docs/hardware/BRINGUP_SOP.md](docs/hardware/BRINGUP_SOP.md) — box-to-XDF procedure
- **Increments**: [docs/increments/](docs/increments/) — what each increment changed, with its acceptance evidence
- **Decisions**: [docs/decisions/ADR-001-canonical-paths.md](docs/decisions/ADR-001-canonical-paths.md) — one canonical path for the device layer and the formats
- **WESAD**: Schmidt et al., ICMI 2018, DOI 10.1145/3242969.3242985
- **MIT-BIH**: Moody & Mark, 2001, PhysioNet
- **LSL**: Kothe et al., Imaging Neuroscience 2025, DOI 10.1162/IMAG.a.136
- **NeuroKit2**: Makowski et al., Behav Res Methods 2021, DOI 10.3758/s13428-020-01516-y

## License

SYNAPSE-24 is dual-licensed: **GNU AGPL v3.0 or later** ([LICENSE](LICENSE)) for open-source use, or a **commercial licence** for use without the AGPL obligations. See [LICENSING.md](compliance/LICENSING.md) for what that means and how to ask for a commercial licence.

| Document | Purpose |
|----------|---------|
| [LICENSING.md](compliance/LICENSING.md) | Dual-licensing terms, commercial inquiries |
| [THIRD-PARTY-LICENSES.md](compliance/THIRD-PARTY-LICENSES.md) · [docs/sbom.spdx.json](docs/sbom.spdx.json) | Dependency licences and SBOM |
| [SECURITY.md](compliance/SECURITY.md) | Reporting vulnerabilities |
| [PRIVACY.md](compliance/PRIVACY.md) | Biosignal / GDPR status and deployer duties |
| [COMPLIANCE.md](compliance/COMPLIANCE.md) | Regulatory position (not a medical device) and gaps |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contribution rules, DCO sign-off and relicensing grant |

Versions published before this change were released under the MIT License; see [LICENSING.md](compliance/LICENSING.md#earlier-releases).

---

**SYNAPSE-24** — Maximizing physiological data quality, quantity, and diversity for pattern recognition.