"""The worker computes HRV from the raw sidecar Averyn stores (MVP-3.0 P6, ADR-0030 level L1R)."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk" / "python"))
sys.path.insert(0, str(ROOT / "src"))

from synapse_device import codec  # noqa: E402

from tests.test_worker_jobs import _make_job  # noqa: E402
from worker.hrv_worker import _validate_payload, run_hrv_trends  # noqa: E402
from worker.job_contract import JobType  # noqa: E402

FS = 500
PER_FRAME = 50  # 100 ms of ECG per frame
RECORD = struct.Struct("<Hq")


def _ecg_uv(seconds: float, rr_s: float = 0.8, jitter_s: float = 0.01) -> np.ndarray:
    """A spike per beat; beats alternate +/- jitter, so every successive difference is 4 * jitter."""
    t = np.arange(int(seconds * FS)) / FS
    beats = np.arange(0.5, seconds - 0.5, rr_s) + jitter_s * (-1.0) ** np.arange(
        len(np.arange(0.5, seconds - 0.5, rr_s))
    )
    sig = np.zeros_like(t)
    for b in beats:
        sig += 1000.0 * np.exp(-0.5 * ((t - b) / 0.012) ** 2)  # ~1 mV R wave, in uV on the wire
    return sig


def _frames(sig: np.ndarray, *, seq0: int = 0, t0_us: int = 0, link_start: bool = True):
    out = []
    for k in range(len(sig) // PER_FRAME):
        flags = codec.FLAG_LINK_START if (k == 0 and link_start) else 0
        out.append(
            codec.encode_frame(
                codec.RawStream.ECG,
                (seq0 + k) & 0xFFFF,
                t0_us + k * PER_FRAME * 1_000_000 // FS,
                flags,
                codec.RawFormat.S16,
                np.round(sig[k * PER_FRAME : (k + 1) * PER_FRAME]).astype(int).tolist(),
            )
        )
    return out


def _sidecar(path: Path, frames: list[bytes], *, drop: set[int] = frozenset()) -> Path:
    blob = b"".join(
        RECORD.pack(len(f), 2_000_000_000 + (i + 1) * 100_000_000) + f
        for i, f in enumerate(frames)
        if i not in drop
    )
    path.write_bytes(blob)
    return path


def _run(path: Path):
    return run_hrv_trends(_make_job(JobType.HRV_TRENDS, str(path)), path)


def test_a_sidecar_gives_the_heart_rate_and_rmssd_of_its_ecg(tmp_path: Path) -> None:
    side = _sidecar(tmp_path / "s.synapse-raw.bin", _frames(_ecg_uv(70.0)))
    result = _run(side)
    assert result.ok, result.error
    assert result.payload["source"] == "synapse-raw-sidecar"
    assert _validate_payload(JobType.HRV_TRENDS, result.payload) == []
    assert result.payload["time_base"] == "recording_s"
    first = result.payload["windows"][0]
    # The band's clock starts at 0 here; the phone received the first 100 ms frame at 2.1 s.
    assert first["window_start"] == pytest.approx(2.0, abs=1e-6)
    assert first["hr_mean_bpm"] == pytest.approx(75.0, abs=2.0)
    assert first["rmssd_ms"] == pytest.approx(40.0, abs=6.0)  # successive differences are 40 ms


def test_lost_frames_are_a_hole_in_the_timeline_not_a_shorter_recording(tmp_path: Path) -> None:
    """15 s lost out of 70: closing the hole would leave 55 s, one window instead of two."""
    frames = _frames(_ecg_uv(70.0))
    whole = _run(_sidecar(tmp_path / "a.synapse-raw.bin", frames)).payload["windows"]
    lost = set(range(100, 250))
    holed = _run(_sidecar(tmp_path / "b.synapse-raw.bin", frames, drop=lost)).payload["windows"]
    assert len(whole) >= 2
    assert [w["window_start"] for w in holed] == [w["window_start"] for w in whole]
    assert holed[1]["rmssd_ms"] == pytest.approx(whole[1]["rmssd_ms"], abs=2.0)


def test_a_reconnect_continues_the_timeline(tmp_path: Path) -> None:
    """The sequence restarts with ``link_start`` but the band's clock does not (contract 2.4)."""
    sig = _ecg_uv(70.0)
    half = 35 * FS
    frames = _frames(sig[:half]) + _frames(sig[half:], t0_us=35_000_000)
    result = _run(_sidecar(tmp_path / "c.synapse-raw.bin", frames))
    assert result.ok, result.error
    assert result.payload["windows"][1]["hr_mean_bpm"] == pytest.approx(75.0, abs=2.0)


def test_a_truncated_last_record_is_ignored(tmp_path: Path) -> None:
    side = _sidecar(tmp_path / "t.synapse-raw.bin", _frames(_ecg_uv(40.0)))
    side.write_bytes(side.read_bytes() + RECORD.pack(112, 0) + b"\x01\x02")
    assert _run(side).ok


def test_a_band_restart_splits_the_recording(tmp_path: Path) -> None:
    """Both stretches are analysed on the phone's clock and no window spans the break."""
    sig = _ecg_uv(40.0)
    frames = _frames(sig) + _frames(sig, link_start=False)  # sequence and clock from zero again
    result = _run(_sidecar(tmp_path / "r.synapse-raw.bin", frames))
    assert result.ok, result.error
    assert _validate_payload(JobType.HRV_TRENDS, result.payload) == []
    assert result.payload["restarts"] == 1
    edges = [w[k] for w in result.payload["windows"] for k in ("window_start", "window_end")]
    assert edges == pytest.approx([2, 32, 32, 42, 42, 72, 72, 82], abs=0.01)
    assert result.payload["windows"][2]["hr_mean_bpm"] == pytest.approx(75.0, abs=2.0)


def test_the_file_name_of_an_averyn_export_is_a_sidecar_too(tmp_path: Path) -> None:
    """The phone writes ``<id>.synapse-raw.bin``, the account export ``synapse/<id>.raw.bin``."""
    blob = (ROOT / "contracts" / "fixtures" / "session_60s.synapse-raw.bin").read_bytes()
    results = []
    for name in ("x.synapse-raw.bin", "x.raw.bin"):
        (tmp_path / name).write_bytes(blob)
        results.append(_run(tmp_path / name))
    assert all(r.ok for r in results), [r.error for r in results]
    assert results[0].payload == results[1].payload
    assert results[0].payload["restarts"] == 1  # the answer key of the fixture
    assert results[0].payload["lost_frames"] == 4


def test_a_hole_lowers_the_coverage_of_its_window(tmp_path: Path) -> None:
    frames = _frames(_ecg_uv(60.0))
    side = _sidecar(tmp_path / "h.synapse-raw.bin", frames, drop=set(range(100, 250)))
    first, second = _run(side).payload["windows"][:2]
    assert first["coverage"] == pytest.approx(0.5, abs=0.01)
    assert second["coverage"] == pytest.approx(1.0, abs=0.01)


def test_an_unreadable_file_is_an_error_without_the_server_path(tmp_path: Path) -> None:
    bad = tmp_path / "not-a-recording.xdf"
    bad.write_bytes(b"nonsense")
    result = _run(bad)
    assert result.ok is False
    assert str(tmp_path) not in result.error


def test_a_sidecar_without_ecg_is_an_error_not_an_empty_success(tmp_path: Path) -> None:
    side = tmp_path / "e.synapse-raw.bin"
    side.write_bytes(b"")
    result = _run(side)
    assert result.ok is False
    assert "no ECG" in (result.error or "")
