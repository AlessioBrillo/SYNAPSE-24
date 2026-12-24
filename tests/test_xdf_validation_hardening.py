"""M9a: validate_xdf reports time holes, cross-stream overlap and format-width lies."""

from __future__ import annotations

import numpy as np
from synapse_device.xdf_writer import write_xdf

from synapse24.utils import validate_xdf

FS = 100.0


def _stream(name: str, kind: str, stamps: np.ndarray, *, fmt: str = "float32") -> dict:
    return {
        "name": name,
        "type": kind,
        "channel_count": 1,
        "sampling_rate": FS,
        "channel_format": fmt,
        "channel_names": ["v"],
        "channel_units": ["uV"],
        "source_id": f"synapse-test-{name.lower()}",
        "data": np.ones((len(stamps), 1), dtype=np.float32),
        "timestamps": stamps,
    }


def test_gaps_and_cross_stream_overlap_are_reported(tmp_path) -> None:
    """A hole in one stream is visible; two streams still overlap in time."""
    # ECG loses one second between 5 s and 6 s; PPG covers the whole session.
    ecg_t = np.concatenate([np.arange(0, 5, 1 / FS), np.arange(6, 8, 1 / FS)])
    ppg_t = np.arange(0, 8, 1 / FS)
    path = tmp_path / "gapped.xdf"
    write_xdf(path, [_stream("ECG", "ECG", ecg_t), _stream("PPG", "PPG", ppg_t)])

    summary = validate_xdf(path)
    ecg = next(s for s in summary["streams"] if s["name"] == "ECG")
    ppg = next(s for s in summary["streams"] if s["name"] == "PPG")

    assert ecg["gap_count"] == 1
    assert ecg["max_gap_s"] > 1.0
    assert ecg["total_gap_s"] > 0.0
    assert ppg["gap_count"] == 0
    # A valid but gapped XDF is not rejected: gaps can be legitimate.
    assert summary["validation"]["all_streams_valid"] is True
    overlap = summary["overlap"]["pairwise_s"]["ECG | PPG"]
    assert overlap > 0.0
    assert summary["validation"]["cross_stream_overlap"] is True


def test_declared_format_width_mismatch_invalidates_the_file(tmp_path) -> None:
    """A header declaring int16 over float32-encoded samples must fail validation."""
    path = tmp_path / "wrong_width.xdf"
    write_xdf(
        path,
        [_stream("ECG", "ECG", np.arange(200, dtype=np.float64) / FS, fmt="int16")],
    )

    summary = validate_xdf(path)
    stream = summary["streams"][0]
    assert stream["declared_bytes_per_value"] == 2
    assert stream["encoded_bytes_per_value"] == 4
    assert stream["format_width_match"] is False
    assert summary["validation"]["format_width_match"] is False
    assert summary["validation"]["all_streams_valid"] is False


def test_string_streams_are_not_width_checked(tmp_path) -> None:
    """Markers carry varlen strings, not fixed-width numbers; they stay valid."""
    path = tmp_path / "markers.xdf"
    stamps = np.arange(20, dtype=np.float64) / FS
    write_xdf(
        path,
        [
            _stream("ECG", "ECG", stamps),
            {
                "name": "Markers",
                "type": "Markers",
                "channel_count": 1,
                "sampling_rate": 0.0,
                "channel_format": "string",
                "data": np.array([["a"], ["b"]], dtype=object),
                "timestamps": np.array([0.0, 0.1]),
            },
        ],
    )

    summary = validate_xdf(path)
    markers = next(s for s in summary["streams"] if s["name"] == "Markers")
    assert markers["format_width_match"] is None
    assert summary["validation"]["all_streams_valid"] is True


def test_a_silent_stream_does_not_invalidate_the_recording(tmp_path) -> None:
    """A stream declared but never sent (green PPG not subscribed): no sample, not a wrong count."""
    stamps = np.arange(0, 2, 1 / FS)
    path = tmp_path / "silent.xdf"
    write_xdf(path, [_stream("ECG", "ECG", stamps), _stream("GREEN", "PPG", stamps[:0])])

    summary = validate_xdf(path)
    assert [s["n_samples"] for s in summary["streams"] if s["name"] == "GREEN"] == [0]
    assert summary["validation"]["all_streams_valid"] is True
