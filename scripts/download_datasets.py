#!/usr/bin/env python3
"""Download the public baseline datasets: WESAD, MIT-BIH and Sleep-EDF.

WESAD and Sleep-EDF are fetched and checked by ``synapse24.ingestion``; MIT-BIH by wfdb.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import wfdb
from tqdm import tqdm

from synapse24.ingestion.wesad import download_wesad, is_wesad_complete

logger = logging.getLogger(__name__)

# ============================================================================
# DATASET DEFINITIONS AND INTEGRITY POLICY
# ============================================================================

# MIT-BIH: PhysioNet records — individual record checksums not practical,
# rely on wfdb's built-in validation + flatline guard in mitbih.py
MITBIH_RECORDS = [
    "100",
    "101",
    "102",
    "103",
    "104",
    "105",
    "106",
    "107",
    "108",
    "109",
    "111",
    "112",
    "113",
    "114",
    "115",
    "116",
    "117",
    "118",
    "119",
    "121",
    "122",
    "123",
    "124",
    "200",
    "201",
    "202",
    "203",
    "205",
    "207",
    "208",
    "209",
    "210",
    "212",
    "213",
    "214",
    "215",
    "217",
    "219",
    "220",
    "221",
    "222",
    "223",
    "228",
    "230",
    "231",
    "232",
    "233",
    "234",
]

# Sleep-EDF: PhysioNet. The proven downloader lives in synapse24.ingestion and
# fetches .edf files over direct HTTP (wfdb.dl_database cannot fetch .edf).
# Its default is the two closure subjects; this list is the wider PhysioNet
# index for callers who deliberately want the full dataset.
SLEEP_EDF_URL = "https://physionet.org/files/sleep-edfx/1.0.0/"
SLEEP_EDF_SUBJECTS = [
    "SC4001E0",
    "SC4002E0",
    "SC4011E0",
    "SC4012E0",
    "SC4101E0",
    "SC4111E0",
    "SC4112E0",
    "SC4121E0",
    "SC4201E0",
    "SC4211E0",
    "SC4221E0",
    "SC4222E0",
    "SC4301E0",
    "SC4311E0",
    "SC4321E0",
    "SC4401E0",
    "SC4411E0",
    "SC4421E0",
    "SC4422E0",
]

# ============================================================================
# MIT-BIH DOWNLOAD
# ============================================================================


def download_mitbih(data_dir: Path) -> Path:
    """Download MIT-BIH Arrhythmia Database using wfdb.

    Relies on wfdb's built-in download + validation.
    Flatline/corrupt records are caught by mitbih.py::_reject_corrupt_record().
    """
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    # Check if already downloaded (at least some records)
    if any(data_dir.glob("*.dat")):
        logger.info("MIT-BIH already cached at %s", data_dir)
        return data_dir

    logger.info("Downloading MIT-BIH Arrhythmia Database via wfdb...")
    try:
        wfdb.dl_database("mitdb", str(data_dir))
        logger.info("MIT-BIH downloaded to %s", data_dir)
    except Exception as e:
        logger.warning("wfdb bulk download failed: %s", e)
        logger.info("Attempting per-record download...")
        for record in tqdm(MITBIH_RECORDS, desc="MIT-BIH records"):
            try:
                wfdb.dl_database("mitdb", str(data_dir), records=[record])
            except Exception as rec_e:
                logger.warning("Record %s failed: %s", record, rec_e)

    return data_dir


# ============================================================================
# SLEEP-EDF DOWNLOAD
# ============================================================================


def download_sleep_edf(data_dir: Path) -> Path:
    """Download Sleep-EDF Expanded via the proven direct-HTTP path.

    ``synapse24.ingestion.sleep_edf.download_sleep_edf`` streams PSG and
    hypnogram EDF pairs from PhysioNet, checks EDF magic and minimum size and
    quarantines poison downloads. ``wfdb.dl_database`` cannot fetch .edf files,
    so the old fallback in this script never produced a usable record. Integrity
    policy is owned by the ingestion module.
    """
    from synapse24.ingestion.sleep_edf import (  # noqa: PLC0415 - lazy: keep this script importable
        download_sleep_edf as download_edf_pairs,
    )

    data_dir = Path(data_dir)
    logger.info("Downloading Sleep-EDF Expanded via direct HTTP (closure subjects)...")
    result = download_edf_pairs(data_dir)
    if not any(result.glob("*.edf")):
        logger.warning("No EDF pair is cached at %s; the download may have failed.", result)
    return result


# ============================================================================
# UNIFIED ENTRY POINT
# ============================================================================


def download_all_datasets(
    data_root: Path,
    datasets: list[str] | None = None,
) -> dict[str, Path | None]:
    """Download all specified datasets.

    Args:
        data_root: Root data directory (e.g., "data/")
        datasets: List of dataset keys ["wesad", "mitbih", "sleep_edf"]

    Returns:
        Dict mapping dataset key to extracted path (or None on failure)
    """
    data_root = Path(data_root)
    datasets = datasets or ["wesad", "mitbih", "sleep_edf"]

    results = {}

    if "wesad" in datasets:
        results["wesad"] = download_wesad(data_root / "wesad")

    if "mitbih" in datasets:
        results["mitbih"] = download_mitbih(data_root / "mitbih")

    if "sleep_edf" in datasets:
        results["sleep_edf"] = download_sleep_edf(data_root / "sleep_edf")

    return results


def verify_all_datasets(data_root: Path) -> dict[str, bool]:
    """Verify integrity of all cached datasets.

    Returns dict mapping dataset to verification status.
    """
    data_root = Path(data_root)
    results = {}

    results["wesad"] = is_wesad_complete(data_root / "wesad" / "WESAD")

    # MIT-BIH: check at least closure records exist
    mitbih_dir = data_root / "mitbih"
    results["mitbih"] = all(
        (mitbih_dir / f"{rec}.dat").exists() and (mitbih_dir / f"{rec}.atr").exists()
        for rec in ["100", "119"]
    )

    # Sleep-EDF: check at least one subject
    sleep_edf_dir = data_root / "sleep_edf"
    results["sleep_edf"] = any(sleep_edf_dir.glob("*.edf"))

    return results


# ============================================================================
# CLI
# ============================================================================


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="SYNAPSE-24 Dataset Downloader with Integrity Verification"
    )
    parser.add_argument("--data-root", type=Path, default=Path("data"), help="Root data directory")
    parser.add_argument(
        "--datasets",
        nargs="+",
        choices=["wesad", "mitbih", "sleep_edf", "all"],
        default=["all"],
        help="Datasets to download",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    datasets = args.datasets if "all" not in args.datasets else ["wesad", "mitbih", "sleep_edf"]

    logger.info("Starting dataset download for: %s", datasets)
    results = download_all_datasets(args.data_root, datasets)

    # Verification
    logger.info("Verifying downloaded datasets...")
    verification = verify_all_datasets(args.data_root)

    print("\n" + "=" * 60)
    print("DOWNLOAD SUMMARY")
    print("=" * 60)
    all_ok = True
    for ds, path in results.items():
        status = "OK" if path else "FAILED"
        verified = "VERIFIED" if verification.get(ds, False) else "NOT VERIFIED"
        print(f"  {ds:12s}: {status:7s}  [{verified}]")
        if not path or not verification.get(ds, False):
            all_ok = False

    if all_ok:
        print("\nAll datasets downloaded and verified successfully.")
        return 0

    print("\nSome datasets failed. Check logs above.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
