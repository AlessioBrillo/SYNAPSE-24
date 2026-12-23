"""The manual bridge: an Averyn account export in, an HRV report out (MVP-3.1)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from scripts.averyn_report import main
from tests.test_worker_sidecar import _ecg_uv, _frames, _sidecar

ROOT = Path(__file__).resolve().parents[1]
ACTIVITY = "3f0c6a52-0000-4000-8000-000000000001"


def _export(tmp_path: Path, entries: dict[str, bytes]) -> Path:
    path = tmp_path / "export.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("profile.json", "{}")
        for name, blob in entries.items():
            archive.writestr(name, blob)
    return path


def test_an_export_becomes_a_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    frames = _frames(_ecg_uv(70.0))
    side = _sidecar(tmp_path / "s.bin", frames, drop={100, 101})
    export = _export(tmp_path, {f"synapse/{ACTIVITY}.raw.bin": side.read_bytes()})
    out = tmp_path / "out"
    assert main([str(export), "--out", str(out)]) == 0
    report = json.loads((out / f"{ACTIVITY}.json").read_text(encoding="utf-8"))
    assert report["hrv"]["windows"][0]["hr_mean_bpm"] == pytest.approx(75.0, abs=2.0)
    assert report["streams"]["ecg"]["lost_frames"] == 2
    assert "| 75.0 |" in capsys.readouterr().out


def test_the_contract_fixture_goes_through(tmp_path: Path) -> None:
    blob = (ROOT / "contracts" / "fixtures" / "session_60s.synapse-raw.bin").read_bytes()
    export = _export(tmp_path, {f"synapse/{ACTIVITY}.raw.bin": blob})
    assert main([str(export), "--out", str(tmp_path / "out")]) == 0
    report = json.loads((tmp_path / "out" / f"{ACTIVITY}.json").read_text(encoding="utf-8"))
    assert report["hrv"]["restarts"] == 1
    assert report["streams"]["ppg"]["frames"] > 0


def test_a_hostile_entry_name_writes_nothing(tmp_path: Path) -> None:
    export = _export(tmp_path, {"synapse/../../evil.raw.bin": b"x", "synapse/a/b.raw.bin": b"x"})
    out = tmp_path / "out"
    assert main([str(export), "--out", str(out)]) == 1
    assert not out.exists()


def test_a_recording_without_ecg_says_so(tmp_path: Path) -> None:
    export = _export(tmp_path, {f"synapse/{ACTIVITY}.raw.bin": b""})
    assert main([str(export), "--out", str(tmp_path / "out")]) == 1
    assert "No HRV" in (tmp_path / "out" / f"{ACTIVITY}.md").read_text(encoding="utf-8")


def test_a_file_that_is_not_a_zip_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "x.zip").write_bytes(b"nonsense")
    assert main([str(tmp_path / "x.zip"), "--out", str(tmp_path / "out")]) == 1


def test_reports_never_land_in_a_tracked_folder(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main([str(_export(tmp_path, {})), "--out", str(ROOT / "docs")])
