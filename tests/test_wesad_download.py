"""The one WESAD downloader: right source, pinned hash, complete extraction (issue #45)."""

from __future__ import annotations

import hashlib
import io
import zipfile

import numpy as np
import pytest
import requests

from scripts.download_datasets import verify_all_datasets
from synapse24.ingestion import wesad


def _archive(subjects=wesad.WESAD_SUBJECTS) -> bytes:
    """Same layout as the authors' zip: a top-level WESAD/ folder and files we do not need."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for sid in subjects:
            zf.writestr(f"WESAD/{sid}/{sid}.pkl", sid.encode())
            zf.writestr(f"WESAD/{sid}/{sid}_respiban.txt", b"raw")
    return buf.getvalue()


@pytest.fixture
def serve(monkeypatch):
    """Serve a body in place of the network; returns the list of requested URLs."""
    calls: list[str] = []

    def install(body: bytes, *, pinned: bytes | None = None, fail_after: bool = False):
        class Response:
            headers = {"content-length": str(len(body))}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                yield body
                if fail_after:
                    raise requests.ConnectionError("link lost")

        monkeypatch.setattr(wesad.requests, "get", lambda url, **_: calls.append(url) or Response())
        monkeypatch.setattr(
            wesad, "WESAD_SHA256", hashlib.sha256(body if pinned is None else pinned).hexdigest()
        )
        return calls

    return install


def test_archive_lands_where_the_verifier_looks(tmp_path, serve):
    calls = serve(_archive())
    out = wesad.download_wesad(tmp_path / "wesad")
    assert out == tmp_path / "wesad" / "WESAD"
    assert verify_all_datasets(tmp_path)["wesad"] is True
    assert not list(out.rglob("*_respiban.txt"))
    assert not (tmp_path / "wesad" / "WESAD.zip").exists()
    assert wesad.download_wesad(tmp_path / "wesad") == out
    assert len(calls) == 1
    assert "uni-siegen" in calls[0]


@pytest.mark.parametrize("body", [b"<!DOCTYPE html><html>Access Denied</html>", _archive()])
def test_unknown_archive_is_never_opened(tmp_path, serve, body):
    serve(body, pinned=b"something else")
    assert wesad.download_wesad(tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_local_archive_is_used_without_network(tmp_path, serve):
    calls = serve(_archive())
    (tmp_path / "WESAD.zip").write_bytes(_archive())
    assert wesad.is_wesad_complete(wesad.download_wesad(tmp_path))
    assert calls == []


def test_interrupted_download_leaves_no_false_cache(tmp_path, serve):
    serve(_archive(), fail_after=True)
    assert wesad.download_wesad(tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_missing_subjects_are_not_a_verified_dataset(tmp_path, serve):
    serve(_archive(["S2", "S3"]))
    assert wesad.download_wesad(tmp_path / "wesad") is None
    assert verify_all_datasets(tmp_path)["wesad"] is False


def test_wrist_temperature_uses_the_key_of_the_real_files():
    wrist = {k: np.zeros((4, 1)) for k in ("BVP", "EDA", "TEMP")} | {"ACC": np.zeros((4, 3))}
    assert len(wesad.extract_wrist_signals({"signal": {"wrist": wrist}})["temp"]) == 4


def test_segments_cope_with_the_different_rates_of_the_wrist():
    """700/64/32/4 Hz as in the real files: every subject crashed here before issue #45."""
    seconds, rng = 40, np.random.default_rng(0)
    raw = {
        "signal": {
            "chest": {k: rng.normal(size=(700 * seconds, 1)) for k in ("ECG", "EDA", "EMG")}
            | {k: rng.normal(size=(700 * seconds, 1)) for k in ("Resp", "Temp")}
            | {"ACC": rng.normal(size=(700 * seconds, 3))},
            "wrist": {
                "BVP": rng.normal(size=(64 * seconds, 1)),
                "ACC": rng.normal(size=(32 * seconds, 3)),
                "EDA": rng.normal(size=(4 * seconds, 1)),
                "TEMP": rng.normal(size=(4 * seconds, 1)),
            },
        },
        "label": np.repeat([1, 2], 700 * seconds // 2),
    }
    acc_at_bvp_rate = rng.normal(size=64 * seconds)
    segments = wesad._compute_segment_qualities(
        wesad.extract_chest_signals(raw),
        wesad.extract_wrist_signals(raw),
        acc_at_bvp_rate,
        700,
        64,
        wesad.QualityThresholds.for_tier(wesad.Tier.T1),
    )
    assert set(segments) == {"baseline", "stress"}
