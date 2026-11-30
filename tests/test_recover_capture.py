"""M8: recovering an XDF session from a phone capture sidecar."""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sdk" / "python"))

from synapse_device import codec, consumer  # noqa: E402

from scripts import recover_capture as rc  # noqa: E402


def _sidecar(frames: list[bytes], *, start_ns: int = 1_735_689_600_000_000_000) -> bytes:
    """The phone's append-only record format: u16 length | i64 t_rx_ns | frame."""
    out = bytearray()
    for index, frame in enumerate(frames):
        out += struct.pack("<Hq", len(frame), start_ns + index * 20_000_000) + frame
    return bytes(out)


def _raw_frames(count: int = 3) -> list[bytes]:
    return [
        codec.encode_frame(
            codec.RawStream.ECG,
            index,
            1_000 + index * 20_000,
            0,
            codec.RawFormat.S16,
            np.arange(10, dtype=np.int16),
        )
        for index in range(count)
    ]


def _manifest(blob: bytes, frames: list[bytes], **overrides: object) -> dict:
    manifest: dict = {
        "kind": "bench",
        "sha256": {"s.synapse-raw.bin": hashlib.sha256(blob).hexdigest()},
        "frame_sha256": {
            "s.synapse-raw.bin": [hashlib.sha256(frame).hexdigest() for frame in frames]
        },
    }
    manifest.update(overrides)
    return manifest


def test_recover_raw_sidecar_with_hashes(tmp_path: Path) -> None:
    """A hashed bench sidecar becomes an XDF with every captured sample."""
    frames = _raw_frames()
    blob = _sidecar(frames)
    raw = tmp_path / "s.synapse-raw.bin"
    raw.write_bytes(blob)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(_manifest(blob, frames)), encoding="utf-8")

    summary = rc.recover_capture(raw=raw, out=tmp_path / "out", manifest=manifest)

    assert summary.fit_path is None
    assert summary.xdf_path.is_file()
    assert summary.samples["ECG"] == 30
    assert summary.frames["ECG"] == 3
    assert summary.sha256 == hashlib.sha256(summary.xdf_path.read_bytes()).hexdigest()
    assert any("capture-relative" in warning for warning in summary.warnings)

    import pyxdf

    streams, _ = pyxdf.load_xdf(str(summary.xdf_path))
    assert len(streams) == 1
    assert len(streams[0]["time_stamps"]) == 30


def test_hash_mismatch_refuses_to_write(tmp_path: Path) -> None:
    """Altered bytes are not silently recovered."""
    frames = _raw_frames()
    blob = _sidecar(frames)
    raw = tmp_path / "s.synapse-raw.bin"
    raw.write_bytes(blob)
    manifest = tmp_path / "manifest.json"
    data = _manifest(blob, frames)
    data["sha256"]["s.synapse-raw.bin"] = "0" * 64
    manifest.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(rc.RecoveryError, match="sha256 mismatch"):
        rc.recover_capture(raw=raw, out=tmp_path / "out", manifest=manifest)
    assert not (tmp_path / "out" / "s_recovered.xdf").exists()


def test_frame_hash_mismatch_refuses_to_write(tmp_path: Path) -> None:
    """Per-frame hashes catch a single swapped/corrupted notification."""
    frames = _raw_frames()
    blob = _sidecar(frames)
    raw = tmp_path / "s.synapse-raw.bin"
    raw.write_bytes(blob)
    manifest = tmp_path / "manifest.json"
    data = _manifest(blob, frames)
    data["frame_sha256"]["s.synapse-raw.bin"][1] = "0" * 64
    manifest.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(rc.RecoveryError, match="frame 1 .* sha256"):
        rc.recover_capture(raw=raw, out=tmp_path / "out", manifest=manifest)


def test_truncated_record_is_refused(tmp_path: Path) -> None:
    """A record header claiming more bytes than the file holds fails closed."""
    blob = _sidecar(_raw_frames()) + struct.pack("<Hq", 100, 1_735_689_600_000_000_000)
    raw = tmp_path / "s.synapse-raw.bin"
    raw.write_bytes(blob)
    with pytest.raises(rc.RecoveryError, match="truncated record"):
        rc.recover_capture(raw=raw, out=tmp_path / "out", bench=True)


def test_human_data_requires_manifest_and_consent(tmp_path: Path) -> None:
    """No manifest, or no consent/pseudonym, means no recovery of human data."""
    raw = tmp_path / "s.synapse-raw.bin"
    raw.write_bytes(_sidecar(_raw_frames()))
    with pytest.raises(rc.RecoveryError, match="--manifest"):
        rc.recover_capture(raw=raw, out=tmp_path / "out")

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"kind": "human", "consent": False, "subject_id": "S001"}),
        encoding="utf-8",
    )
    with pytest.raises(rc.RecoveryError, match="consent"):
        rc.recover_capture(raw=raw, out=tmp_path / "out", manifest=manifest)

    manifest.write_text(
        json.dumps({"kind": "human", "consent": True, "subject_id": "not-a-pseudonym"}),
        encoding="utf-8",
    )
    with pytest.raises(rc.RecoveryError, match="subject_id"):
        rc.recover_capture(raw=raw, out=tmp_path / "out", manifest=manifest)


def test_recover_can_export_fit_with_a_dated_serial_session(tmp_path: Path) -> None:
    """--fit uses the recovered XDF, the manifest anchor and the bonded serial."""
    fs = 100
    t = np.arange(fs * 90, dtype=np.float64) / fs
    beat = np.zeros(len(t))
    for k in range(int(90 / 0.8) + 1):
        beat += 1000 * np.exp(-0.5 * ((t - 0.4 - k * 0.8) / 0.02) ** 2)
    frames = []
    for index in range(0, len(t), 10):
        frames.append(
            codec.encode_frame(
                codec.RawStream.ECG,
                index // 10,
                index * 10_000,
                0,
                codec.RawFormat.S16,
                np.rint(beat[index : index + 10]).astype(np.int16),
            )
        )
    blob = _sidecar(frames)
    raw = tmp_path / "s.synapse-raw.bin"
    raw.write_bytes(blob)
    manifest = tmp_path / "manifest.json"
    manifest_data = _manifest(blob, frames)
    manifest_data["utc0_s"] = 1_735_689_600.0
    manifest_data["device_serial"] = "SYN-000000000001"
    manifest.write_text(json.dumps(manifest_data), encoding="utf-8")

    summary = rc.recover_capture(raw=raw, out=tmp_path / "out", manifest=manifest, fit=True)

    assert summary.fit_path is not None
    assert summary.fit_path.is_file()
    assert summary.sha256 == hashlib.sha256(summary.xdf_path.read_bytes()).hexdigest()


def test_feature_sidecar_recovers_measurements(tmp_path: Path) -> None:
    """A .synapse.bin sidecar decodes into a Features stream; NaNs stay unavailable."""
    feature = consumer.encode_feature(
        {
            "heart_rate_bpm": 72,
            "stress_level": 3,
            "ppg_sqi": None,  # not available on this consent set
            "rmssd_ms": 40,
        }
    )
    features = tmp_path / "s.synapse.bin"
    features.write_bytes(_sidecar([feature]))

    summary = rc.recover_capture(features=features, out=tmp_path / "out", bench=True)

    assert summary.samples["FEATURES"] == 1
    assert summary.frames["features"] == 1
    import pyxdf

    streams, _ = pyxdf.load_xdf(str(summary.xdf_path))
    assert len(streams) == 1
    channels = streams[0]["info"]["desc"][0]["channels"][0]["channel"]
    names = [channel["label"][0] for channel in channels]
    assert "heart_rate_bpm" in names
    assert "stress_level" in names
    row = np.asarray(streams[0]["time_series"])[0]
    assert row[names.index("heart_rate_bpm")] == 72
    assert np.isnan(row[names.index("ppg_sqi")])


def test_a_later_feature_sidecar_keeps_its_capture_offset(tmp_path: Path) -> None:
    """Features starting 5 s after raw must stay 5 s later in the XDF.

    Using the feature sidecar's own first record as the origin silently glued
    every feature sample onto the raw session start.
    """
    start_ns = 1_735_689_600_000_000_000
    raw_frames = _raw_frames()
    raw_blob = _sidecar(raw_frames, start_ns=start_ns)
    raw = tmp_path / "s.synapse-raw.bin"
    raw.write_bytes(raw_blob)
    feature = consumer.encode_feature({"heart_rate_bpm": 72})
    feature_frames = [feature]
    feature_blob = _sidecar(feature_frames, start_ns=start_ns + 5_000_000_000)
    features = tmp_path / "s.synapse.bin"
    features.write_bytes(feature_blob)
    manifest = tmp_path / "manifest.json"
    data = {
        "kind": "bench",
        "sha256": {
            raw.name: hashlib.sha256(raw_blob).hexdigest(),
            features.name: hashlib.sha256(feature_blob).hexdigest(),
        },
        "frame_sha256": {
            raw.name: [hashlib.sha256(frame).hexdigest() for frame in raw_frames],
            features.name: [hashlib.sha256(frame).hexdigest() for frame in feature_frames],
        },
    }
    manifest.write_text(json.dumps(data), encoding="utf-8")

    summary = rc.recover_capture(
        raw=raw, features=features, out=tmp_path / "out", manifest=manifest, utc0_s=1000.0
    )
    import pyxdf

    streams, _ = pyxdf.load_xdf(str(summary.xdf_path))
    by_type = {str(s["info"]["type"][0]): s for s in streams}
    raw_start = float(np.min(by_type["ECG"]["time_stamps"]))
    feature_start = float(np.min(by_type["Features"]["time_stamps"]))
    assert feature_start - raw_start == pytest.approx(5.0, abs=0.02)
