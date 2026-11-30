---
name: synapse-dataset-ingestion
description: Ingest the implemented public datasets (MIT-BIH, Sleep-EDF, DEAP, WESAD) into XDF with quality metrics; WESAD needs a manual download.
when_to_use: Adding or running a public-dataset ingestion pipeline, processing PhysioNet archives, checking XDF output and baseline claims.
user-invocable: true
---

# SYNAPSE Dataset Ingestion Skill

This skill covers **only the datasets and APIs that exist in this repository**.
The pipeline is **download/extract → load → process (quality metrics) → XDF
export**. Ingestion writes XDF files; it does not start LSL streams. Live LSL
sources belong to `synapse24.acquisition` (`lsl_gateway.py`, `live_lsl_sync.py`).

## What is implemented

| Dataset | Module | Modalities | Notes |
|---|---|---|---|
| **MIT-BIH Arrhythmia** | `synapse24.ingestion.mitbih` | ECG (MLII), gold R-peak annotations | 48 records, 360 Hz; downloaded with `wfdb` |
| **Sleep-EDF Expanded** | `synapse24.ingestion.sleep_edf` | EEG (Fpz-Cz, Pz-Oz), EOG, EMG + hypnogram | Direct HTTP download of PSG/hypnogram EDF pairs; closure subjects `SC4001`, `SC4101` by default |
| **DEAP** | `synapse24.ingestion.deap` | 32-channel EEG + peripheral (PPG, EDA, Resp, Temp) | 128 Hz; `download_deap()` exists; check availability before a full run |
| **WESAD** | `synapse24.ingestion.wesad` | Chest ECG/EDA/EMG/Resp/Temp/ACC (700 Hz), wrist BVP/EDA/Temp/ACC | UCI mirrors are frequently unavailable: **manual download required** — fetch `wesad.zip` for dataset 465 from <https://archive.ics.uci.edu/dataset/465/wesad>, place/extract it under `data/wesad/WESAD/` (subjects `S2`–`S17` except `S12`), then ingest offline. `download_wesad()` is a best-effort helper, not a guarantee. |
| **Cerelog EEG** | `synapse24.ingestion.cerelog_eeg` | Bench EEG from the Cerelog device | Hardware-gated (G2); not a public dataset |

**Not implemented — do not claim these work:** PTB-XL ingestion, fNIRS motion
artifact ingestion, `DatasetIngestionPipeline`, `QualityThresholds` as a public
ingestion facade, and any `LSLReplayServer`/replay server. There is no unified
`pipeline.ingest(dataset=...)` entry point: call the `ingest_<dataset>()`
function for the dataset you actually need.

## Exported API (`src/synapse24/ingestion/__init__.py`)

```python
from synapse24.ingestion import (
    ingest_mitbih,  # (data_dir, output_dir, records=None, tier=Tier.T1)
    ingest_sleep_edf,  # (data_dir, output_dir, records=None, tier=Tier.T1)
    ingest_deap,  # (data_dir, output_dir, subjects=None, tier=Tier.T1)
    ingest_wesad,  # (data_dir, output_dir, subjects=None, tier=Tier.T1)
    download_mitbih,
    download_sleep_edf,
    download_deap,
    download_wesad,
    load_mitbih_record,
    process_mitbih_record,
    load_sleep_edf_record,
    process_sleep_edf_subject,
    load_deap_subject,
    process_deap_subject,
    load_wesad_subject,
    process_wesad_subject,
    extract_chest_signals,
    extract_wrist_signals,
    segment_by_label,
    resample_labels,
    compute_accel_magnitude,
    fusion_window_passes_quality_gate,
    fusion_window_quality_to_features,
    filter_fusion_windows_by_quality,
    extract_native_rate_fusion_windows,
    ingest_cerelog_eeg,
    create_cerelog_eeg_config,
    spectral_flatness,
    alpha_band_power_ratio,
    band_power,
    write_surrogate_xdf,
    surrogate_fusion_windows,
    generate_surrogate_subject_results,
)
from synapse24.signal_quality import Tier
```

`ingest_<dataset>()` returns a list of per-record/per-subject dictionaries with
the XDF path and the computed quality metrics. Exact parameter names and
defaults are in each module's docstring; do not invent extra keyword arguments.

Example:

```python
from pathlib import Path

from synapse24.ingestion import ingest_mitbih
from synapse24.signal_quality import Tier

results = ingest_mitbih(
    data_dir=Path("data/mitbih"),
    output_dir=Path("data/processed"),
    records=["100", "101", "102"],
    tier=Tier.T1,
)
```

For WESAD, after the manual download:

```python
from pathlib import Path

from synapse24.ingestion import ingest_wesad

results = ingest_wesad(
    data_dir=Path("data/wesad"),
    output_dir=Path("data/processed"),
    subjects=["S2", "S3"],
)
```

## Scripts (the supported entry points)

- `uv run python scripts/ingest_datasets.py --dataset wesad|mitbih|both --data-dir data --output-dir data/processed --subjects S2 S3 --records 100 101 --tier 1`
  — the batch driver; only WESAD and MIT-BIH are accepted by `--dataset`.
- `uv run python scripts/validate_baseline.py --dataset wesad|mitbih|sleep_edf|both|all`
  — baseline checks against `docs/baselines/phase0_results.json`.
- `uv run python scripts/download_datasets.py --datasets mitbih sleep_edf`
  — best-effort downloads with integrity checks; WESAD hashes are **not pinned**
  (the script fails closed with a clear message rather than accepting an
  unverified archive — use the manual download above).
- `uv run python -c "from synapse24.utils import validate_xdf; print(validate_xdf(Path('data/processed/S2_wesad.xdf')))"`
  — third-party-parser validation of the XDF that was written.

## XDF output

Each `ingest_<dataset>()` writes an XDF file per record/subject through
`synapse24.utils.io.write_xdf`. Stream names and rates are dataset-specific
(e.g. `SYNAPSE_ECG_MITBIH_100` at 360 Hz, `SYNAPSE_ECG_WESAD_S2` at 700 Hz);
there is no single nine-stream `SYNAPSE_*` layout shared by every dataset.
Quality metrics live in stream metadata / the returned dictionaries, not in a
guaranteed `SYNAPSE_Metadata` marker stream. Validate the produced file with
`synapse24.utils.validate_xdf` before treating a baseline as measured.

## Rules

1. Never claim a dataset was ingested when a download failed or the cache is a
   poison HTML page: check the returned paths and the XDF validation result.
2. WESAD is a **manual download**: no automatic mirror is reliable enough to
   promise an unattended run.
3. Do not add PTB-XL, fNIRS or a replay server to the documentation as if they
   existed; implement (and test) them first.
4. A new dataset follows the real module pattern: `download_<dataset>()`,
   `load_<dataset>_*()`, `process_<dataset>_*()`, `ingest_<dataset>()`, export
   from `synapse24.ingestion.__init__`, tests in `tests/test_<dataset>.py`, and
   a documented baseline. Update `scripts/ingest_datasets.py`/CI caches only
   for datasets the code actually supports.

## References

- `src/synapse24/ingestion/__init__.py` — the authoritative API list.
- `docs/baselines/phase0_results.json` and `scripts/validate_baseline.py` —
  baseline claim (currently `partial`).
- `README.md` and `Roadmap.md` — dataset inventory and sequencing.
- PhysioNet: <https://physionet.org/> · WESAD: UCI dataset 465 ·
  DEAP: <http://www.eecs.qmul.ac.uk/mmv/datasets/deap/> ·
  Sleep-EDF: <https://physionet.org/content/sleep-edfx/1.0.0/>
