"""Canonical host keys for the per-unit calibration record.

The band's USB dump uses descriptive names (``battery_capacity_mah``,
``instrument``, ...); the host manufacturing record and the BLE readback use
short, stable names. This module is the ONE place that knows the difference,
so a factory write, a BLE write and the validator cannot disagree about what
``data/calibration/<serial>.json`` means.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

PROFILE_KEYS = (
    "ecg_gain_x100",
    "ppg_led_red",
    "ppg_led_ir",
    "accel_bias_mg",
    "gyro_bias_mdps",
    "battery_mah",
)
PROVENANCE_KEYS = (
    "cal_instrument",
    "cal_fw_version",
    "cal_uncertainty_pct_x100",
    "cal_noise_std_uv_x10",
)
# band dump key -> canonical host key
HOST_KEY_MAP = {
    "battery_capacity_mah": "battery_mah",
    "instrument": "cal_instrument",
    "fw_version": "cal_fw_version",
    "gain_uncertainty_pct_x100": "cal_uncertainty_pct_x100",
    "noise_std_uv_x10": "cal_noise_std_uv_x10",
}


def canonical_record(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a host record with canonical keys, keeping already-canonical values."""
    out: dict[str, Any] = {}
    for key, value in raw.items():
        target = HOST_KEY_MAP.get(key, key)
        if target not in out or out[target] in (None, "", 0, [], ()):
            out[target] = value
    return out


def canonical_bytes(record: dict[str, Any]) -> bytes:
    """One byte representation for hashing a record across machines."""
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")


def record_digest(record: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_bytes(record)).hexdigest()


def transport_bundle(serial: str, record: dict[str, Any]) -> dict[str, Any]:
    """A portable, hash-bound copy of a manufacturing record for a device hand-over."""
    canonical = canonical_record(record)
    return {"serial": serial, "sha256": record_digest(canonical), "record": canonical}


def verify_transport(bundle: Any, expected_serial: str | None = None) -> dict[str, Any]:
    """Fail closed on a corrupt record or one that describes another band."""
    if not isinstance(bundle, dict):
        raise ValueError("calibration transport must be a JSON object")  # noqa: TRY004
    record = bundle.get("record")
    if not isinstance(record, dict):
        raise ValueError("calibration transport has no 'record' object")  # noqa: TRY004
    serial = str(bundle.get("serial") or "")
    record_serial = str(record.get("serial") or "")
    if not serial or serial != record_serial:
        raise ValueError(
            f"calibration transport serial {serial!r} does not match record serial {record_serial!r}"
        )
    if expected_serial and serial != expected_serial:
        raise ValueError(f"calibration transport is for {serial}, expected {expected_serial}")
    digest = str(bundle.get("sha256") or "")
    actual = record_digest(canonical_record(record))
    if len(digest) != 64 or digest != actual:
        raise ValueError(f"calibration transport hash mismatch: got {digest!r}, expected {actual}")
    return canonical_record(record)
