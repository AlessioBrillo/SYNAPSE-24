#!/usr/bin/env python3
"""Unified dataset downloader with SHA-256 integrity verification and poison-cache cleanup.

Implements robust download for Phase 0 public datasets:
- WESAD (UCI mirrors, ~2GB zip)
- MIT-BIH Arrhythmia Database (PhysioNet via wfdb, ~500MB)
- Sleep-EDF (PhysioNet, ~1GB)

Architecture Decision (Principal Architect):
- SHA-256 verification MANDATORY before extraction — prevents poison-cache (HTML error pages as .zip)
- Retry with exponential backoff (3 attempts, 10s/30s/60s)
- Fail fast on integrity failure — never leave corrupt partial downloads as false cache
- Structured logging for CI observability
"""

from __future__ import annotations

import hashlib
import logging
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests
import wfdb
from tqdm import tqdm

logger = logging.getLogger(__name__)

# ============================================================================
# DATASET DEFINITIONS AND INTEGRITY POLICY
# ============================================================================

# WESAD: UCI does NOT publish a SHA-256 for this archive, and its mirrors often
# answer HTTP 200 with an HTML error page. A placeholder is NOT a checksum:
# `None` means "hash not pinned", and the downloader refuses to accept such an
# archive while verification is enabled (the default). To pin it, download the
# real archive manually, compute
#   python -c "import hashlib; print(hashlib.sha256(open('data/wesad/WESAD.zip','rb').read()).hexdigest())"
# and replace the `None` for the mirror you used. Only an explicit
# `--no-verify` may accept an unpinned archive, and that artifact is labelled
# UNVERIFIED in the summary — verification is never silently skipped.
WESAD_CHECKSUMS: dict[str, str | None] = {
    "https://archive.ics.uci.edu/static/public/465/wesad.zip": None,
    "https://archive.ics.uci.edu/dataset/465/wesad.zip": None,
}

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
# CONFIGURATION
# ============================================================================


@dataclass(frozen=True)
class DownloadConfig:
    """Configuration for dataset download behavior."""

    max_retries: int = 3
    base_delay_s: float = 10.0  # 10s, 30s, 60s
    max_delay_s: float = 60.0
    timeout_s: int = 300  # 5 minutes per download
    chunk_size: int = 8192
    verify_sha256: bool = True
    verify_zip_integrity: bool = True
    cleanup_on_failure: bool = True


# ============================================================================
# CORE UTILITIES
# ============================================================================


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hash of a file."""
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def verify_sha256(file_path: Path, expected: str) -> bool:
    """Verify file SHA-256 against expected value."""
    if not file_path.exists():
        return False
    actual = compute_sha256(file_path)
    return actual.lower() == expected.lower()


def is_poison_zip(file_path: Path) -> bool:
    """Detect if a file is an HTML error page masquerading as a zip.

    Checks:
    1. Not a valid zip file
    2. Starts with HTML doctype or common error page markers
    """
    if zipfile.is_zipfile(file_path):
        return False

    try:
        with open(file_path, "rb") as f:
            header = f.read(512).lower()
        # Common HTML error page signatures
        poison_signatures = [
            b"<!doctype html",
            b"<html",
            b"<?xml",
            b"<html>",
            b"access denied",
            b"403 forbidden",
            b"404 not found",
            b"rate limit",
            b"too many requests",
            b"cloudflare",
            b"captcha",
        ]
        return any(sig in header for sig in poison_signatures)
    except Exception:
        return True  # If we can't read it, treat as poison


def _raise_integrity_error(
    message: str,
    temp_path: Path,
    url: str,
    logger: logging.Logger,
) -> None:
    """Log error and raise ValueError after cleanup."""
    temp_path.unlink(missing_ok=True)
    raise ValueError(message)


def download_with_retry(
    url: str,
    dest_path: Path,
    config: DownloadConfig,
    expected_sha256: str | None = None,
) -> bool:
    """Download a file with retry, backoff, and integrity verification.

    No expected hash means UNVERIFIED, never "verified by accident": with
    verification enabled (the default) the download is refused outright.
    """
    if config.verify_sha256 and not expected_sha256:
        raise ValueError(
            f"SHA-256 is not pinned for {url}; refusing to accept an UNVERIFIED "
            "archive. Pin the real hash in the checksum table after a manual "
            "download, or use --no-verify to explicitly opt out of hashing."
        )
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    for attempt in range(1, config.max_retries + 1):
        delay = min(config.base_delay_s * (3 ** (attempt - 1)), config.max_delay_s)
        try:
            logger.info("Downloading %s (attempt %d/%d)", url, attempt, config.max_retries)
            response = requests.get(url, stream=True, timeout=config.timeout_s)
            response.raise_for_status()

            total_size = int(response.headers.get("content-length", 0))

            # Write to temp file first, then atomic rename
            temp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")
            with (
                open(temp_path, "wb") as f,
                tqdm(total=total_size, unit="B", unit_scale=True, desc=dest_path.name) as pbar,
            ):
                for chunk in response.iter_content(chunk_size=config.chunk_size):
                    if chunk:
                        f.write(chunk)
                        pbar.update(len(chunk))

            # Integrity checks
            if config.verify_zip_integrity and not zipfile.is_zipfile(temp_path):
                if is_poison_zip(temp_path):
                    logger.warning("Poison zip detected (HTML error page): %s", url)
                    _raise_integrity_error(
                        f"Downloaded file is not a valid zip (poison HTML): {url}",
                        temp_path,
                        url,
                        logger,
                    )
                logger.warning("Downloaded file is not a valid zip: %s", url)
                _raise_integrity_error(
                    f"Downloaded file is not a valid zip: {url}",
                    temp_path,
                    url,
                    logger,
                )

            if config.verify_sha256 and expected_sha256:
                if not verify_sha256(temp_path, expected_sha256):
                    logger.exception("SHA-256 mismatch for %s", url)
                    logger.error("  Expected: %s", expected_sha256)
                    logger.error("  Actual:   %s", compute_sha256(temp_path))
                    _raise_integrity_error(
                        f"SHA-256 verification failed for {url}",
                        temp_path,
                        url,
                        logger,
                    )

            # Atomic rename
            temp_path.replace(dest_path)
            level = (
                "SHA-256 verified"
                if config.verify_sha256 and expected_sha256
                else "UNVERIFIED (hash skipped)"
            )
            logger.info("Downloaded %s [%s]", dest_path, level)
            return True

        except requests.RequestException as e:
            logger.warning("Download attempt %d failed: %s", attempt, e)
            if attempt < config.max_retries:
                logger.info("Retrying in %.0fs...", delay)
                time.sleep(delay)
            else:
                logger.exception("All download attempts exhausted for %s", url)
                if config.cleanup_on_failure:
                    dest_path.unlink(missing_ok=True)
                    dest_path.with_suffix(dest_path.suffix + ".tmp").unlink(missing_ok=True)
                return False
        except Exception:
            logger.exception("Unexpected error downloading %s", url)
            if config.cleanup_on_failure:
                dest_path.unlink(missing_ok=True)
                dest_path.with_suffix(dest_path.suffix + ".tmp").unlink(missing_ok=True)
            return False

    return False


def extract_zip(zip_path: Path, extract_dir: Path) -> bool:
    """Extract a verified zip file."""
    try:
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)
        logger.info("Extracted to %s", extract_dir)
        return True
    except Exception:
        logger.exception("Extraction failed")
        return False


# ============================================================================
# WESAD DOWNLOAD
# ============================================================================


def download_wesad(data_dir: Path, config: DownloadConfig | None = None) -> Path | None:
    """Download and extract WESAD dataset with integrity verification.

    Returns Path to extracted WESAD directory, or None on failure.
    """
    config = config or DownloadConfig()
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    extract_dir = data_dir / "WESAD"
    if extract_dir.exists() and any(extract_dir.iterdir()):
        # Verify existing extraction has expected structure
        if (extract_dir / "S2").exists():
            logger.info("WESAD already cached and verified at %s", extract_dir)
            return extract_dir
        logger.warning("Existing WESAD cache incomplete, re-downloading...")
        import shutil

        shutil.rmtree(extract_dir)

    zip_path = data_dir / "WESAD.zip"

    # Try each mirror with its checksum. An unpinned hash is an explicit
    # "UNVERIFIED" state, not a fake value to be compared against.
    for url, expected_sha256 in WESAD_CHECKSUMS.items():
        if config.verify_sha256 and not expected_sha256:
            logger.error("No SHA-256 pinned for %s: refusing an UNVERIFIED archive.", url)
            continue
        if not expected_sha256:
            logger.warning("Downloading %s WITHOUT SHA-256 verification (UNVERIFIED).", url)
        if download_with_retry(url, zip_path, config, expected_sha256):
            if extract_zip(zip_path, extract_dir):
                zip_path.unlink(missing_ok=True)
                return extract_dir
            logger.error("Extraction failed for %s", url)
            zip_path.unlink(missing_ok=True)
        else:
            logger.warning("Mirror failed, trying next: %s", url)

    logger.error("All WESAD mirrors failed (no pinned SHA-256 is available by default).")
    logger.error("Manual download required: https://archive.ics.uci.edu/dataset/465/wesad.zip")
    logger.error("Place the archive in %s and pin its hash to verify it.", data_dir)
    return None


# ============================================================================
# MIT-BIH DOWNLOAD
# ============================================================================


def download_mitbih(data_dir: Path, config: DownloadConfig | None = None) -> Path:
    """Download MIT-BIH Arrhythmia Database using wfdb.

    Relies on wfdb's built-in download + validation.
    Flatline/corrupt records are caught by mitbih.py::_reject_corrupt_record().
    """
    config = config or DownloadConfig()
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


def download_sleep_edf(data_dir: Path, config: DownloadConfig | None = None) -> Path:
    """Download Sleep-EDF Expanded via the proven direct-HTTP path.

    ``synapse24.ingestion.sleep_edf.download_sleep_edf`` streams PSG and
    hypnogram EDF pairs from PhysioNet, checks EDF magic and minimum size and
    quarantines poison downloads. ``wfdb.dl_database`` cannot fetch .edf files,
    so the old fallback in this script never produced a usable record. The
    ``config`` argument is kept for call-site compatibility; integrity policy
    is owned by the ingestion module.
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
    config: DownloadConfig | None = None,
) -> dict[str, Path | None]:
    """Download all specified datasets.

    Args:
        data_root: Root data directory (e.g., "data/")
        datasets: List of dataset keys ["wesad", "mitbih", "sleep_edf"]
        config: Download configuration

    Returns:
        Dict mapping dataset key to extracted path (or None on failure)
    """
    config = config or DownloadConfig()
    data_root = Path(data_root)
    datasets = datasets or ["wesad", "mitbih", "sleep_edf"]

    results = {}

    if "wesad" in datasets:
        results["wesad"] = download_wesad(data_root / "wesad", config)

    if "mitbih" in datasets:
        results["mitbih"] = download_mitbih(data_root / "mitbih", config)

    if "sleep_edf" in datasets:
        results["sleep_edf"] = download_sleep_edf(data_root / "sleep_edf", config)

    return results


def verify_all_datasets(data_root: Path) -> dict[str, bool]:
    """Verify integrity of all cached datasets.

    Returns dict mapping dataset to verification status.
    """
    data_root = Path(data_root)
    results = {}

    # WESAD: check S2 directory exists and has pickle
    wesad_dir = data_root / "wesad" / "WESAD"
    results["wesad"] = wesad_dir.exists() and (wesad_dir / "S2" / "S2.pkl").exists()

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
    parser.add_argument(
        "--no-verify", action="store_true", help="Skip SHA-256 verification (NOT RECOMMENDED)"
    )
    parser.add_argument("--max-retries", type=int, default=3, help="Max download retries")
    parser.add_argument("--timeout", type=int, default=300, help="Download timeout (seconds)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    datasets = args.datasets if "all" not in args.datasets else ["wesad", "mitbih", "sleep_edf"]

    config = DownloadConfig(
        max_retries=args.max_retries,
        timeout_s=args.timeout,
        verify_sha256=not args.no_verify,
    )

    logger.info("Starting dataset download for: %s", datasets)
    results = download_all_datasets(args.data_root, datasets, config)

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
        if ds == "wesad" and any(h is None for h in WESAD_CHECKSUMS.values()):
            verified = "HASH NOT PINNED" if not args.no_verify else "UNVERIFIED (hash skipped)"
        print(f"  {ds:12s}: {status:7s}  [{verified}]")
        if not path:
            all_ok = False

    if all_ok:
        print("\nAll datasets downloaded and verified successfully.")
        return 0

    print("\nSome datasets failed. Check logs above.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
