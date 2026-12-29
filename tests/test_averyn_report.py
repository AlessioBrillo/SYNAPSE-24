"""The manual bridge: an Averyn account export in, an HRV report out (MVP-3.1)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
from synapse_device import codec
from synapse_device.codec import RawStream

from scripts.averyn_report import main
from tests.test_worker_sidecar import RECORD, _ecg_uv, _frames, _sidecar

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


def test_a_simulated_recording_says_so(tmp_path: Path) -> None:
    blob = (ROOT / "contracts" / "fixtures" / "session_60s.synapse-raw.bin").read_bytes()
    export = _export(
        tmp_path,
        {
            f"synapse/{ACTIVITY}.synapse-raw.bin": blob,
            f"synapse/{ACTIVITY}.simulated": b"band-sim",
        },
    )
    out = tmp_path / "out"
    assert main([str(export), "--out", str(out)]) == 0
    assert json.loads((out / f"{ACTIVITY}.json").read_text(encoding="utf-8"))["simulated"] is True
    assert "not a measurement" in (out / f"{ACTIVITY}.md").read_text(encoding="utf-8")


def test_the_contract_fixture_goes_through(tmp_path: Path) -> None:
    blob = (ROOT / "contracts" / "fixtures" / "session_60s.synapse-raw.bin").read_bytes()
    export = _export(tmp_path, {f"synapse/{ACTIVITY}.raw.bin": blob})
    assert main([str(export), "--out", str(tmp_path / "out")]) == 0
    report = json.loads((tmp_path / "out" / f"{ACTIVITY}.json").read_text(encoding="utf-8"))
    assert report["hrv"]["restarts"] == 1
    assert report["streams"]["ppg"]["frames"] > 0


def test_the_zip_made_on_the_phone_goes_through_too(tmp_path: Path) -> None:
    """Averyn #339 exports without the server, and keeps the phone's own file names."""
    fixtures = ROOT / "contracts" / "fixtures"
    export = _export(
        tmp_path,
        {
            f"synapse/{ACTIVITY}.synapse.bin": (fixtures / "session_60s.synapse.bin").read_bytes(),
            f"synapse/{ACTIVITY}.synapse-raw.bin": (
                fixtures / "session_60s.synapse-raw.bin"
            ).read_bytes(),
        },
    )
    out = tmp_path / "out"
    assert main([str(export), "--out", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == [f"{ACTIVITY}.json", f"{ACTIVITY}.md"]


def test_a_hostile_entry_name_writes_nothing(tmp_path: Path) -> None:
    export = _export(
        tmp_path, {"synapse/../../evil.raw.bin": b"x", "synapse/a/b.synapse-raw.bin": b"x"}
    )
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


def _light(stream: RawStream, seconds: float, bpm: float | None, *, t0_us: int = 0) -> list[bytes]:
    """PPG frames of 16 samples: a pulse that darkens the light, or only noise (``bpm`` None)."""
    rng = np.random.default_rng(3)
    t = np.arange(int(seconds * 50)) / 50
    ir = 100_000 + rng.normal(0, 20, len(t))
    if bpm is not None:
        phase = 2 * np.pi * bpm / 60 * t
        ir = ir - 1000 * (np.sin(phase) + 0.3 * np.sin(2 * phase))
    values = ir if stream is RawStream.PPG_GREEN else np.column_stack([np.full(len(t), 5e4), ir])
    return [
        codec.encode_frame(
            stream,
            k,
            t0_us + k * 320_000,
            codec.FLAG_LINK_START if k == 0 else 0,
            codec.RawFormat.S32,
            np.round(values[k * 16 : (k + 1) * 16]).astype(int).ravel().tolist(),
        )
        for k in range(len(t) // 16)
    ]


def _merged(*streams: tuple[list[bytes], float]) -> bytes:
    """One sidecar from several streams, each frame received when its last sample was taken."""
    records = [
        (int((k + 1) * every_s * 1e9), frame)
        for frames, every_s in streams
        for k, frame in enumerate(frames)
    ]
    return b"".join(RECORD.pack(len(f), t) + f for t, f in sorted(records, key=lambda r: r[0]))


def _report(tmp_path: Path, blob: bytes) -> tuple[int, dict, str]:
    export = _export(tmp_path, {f"synapse/{ACTIVITY}.raw.bin": blob})
    code = main([str(export), "--out", str(tmp_path / "out")])
    text = (tmp_path / "out" / f"{ACTIVITY}.md").read_text(encoding="utf-8")
    report = json.loads((tmp_path / "out" / f"{ACTIVITY}.json").read_text(encoding="utf-8"))
    return code, report, text


def test_the_light_is_compared_with_the_ecg_window_by_window(tmp_path: Path) -> None:
    ecg = (_frames(_ecg_uv(64.0)), 0.1)
    code, report, _ = _report(tmp_path, _merged(ecg, (_light(RawStream.PPG, 64.0, 75.0), 0.32)))
    assert code == 0
    first = report["heart_rate"][0]
    assert first["hr_ecg_bpm"] == pytest.approx(75.0, abs=1.0)
    assert first["hr_infrared_bpm"] == pytest.approx(75.0, abs=1.0)
    assert first["hr_green_bpm"] is None  # the old kit has no green light: a dash, never a zero
    assert first["motion_mg"] is None
    # The payload of the worker's job did not change.
    assert first["rmssd_ecg_ms"] == report["hrv"]["windows"][0]["rmssd_ms"]


def test_a_band_without_its_ecg_board_still_gives_a_report(tmp_path: Path) -> None:
    light = (_light(RawStream.PPG, 64.0, 66.0), 0.32)
    green = (_light(RawStream.PPG_GREEN, 64.0, 66.0), 0.32)
    code, report, text = _report(tmp_path, _merged(light, green))
    assert code == 0
    assert "No HRV" in text
    assert report["heart_rate"][0]["hr_ecg_bpm"] is None
    assert report["heart_rate"][0]["hr_infrared_bpm"] == pytest.approx(66.0, abs=1.0)
    assert report["heart_rate"][0]["hr_green_bpm"] == pytest.approx(66.0, abs=1.0)


def test_a_band_restart_keeps_the_light_next_to_the_ecg(tmp_path: Path) -> None:
    blob = (ROOT / "contracts" / "fixtures" / "session_60s.synapse-raw.bin").read_bytes()
    _, report, _ = _report(tmp_path, blob)
    assert report["hrv"]["restarts"] == 1
    assert [w["window_start"] for w in report["heart_rate"]] == [
        w["window_start"] for w in report["hrv"]["windows"]
    ]
    assert all(w["motion_mg"] is not None for w in report["heart_rate"])


def test_light_without_a_pulse_carries_the_warning(tmp_path: Path) -> None:
    ecg = (_frames(_ecg_uv(64.0)), 0.1)
    _, report, text = _report(tmp_path, _merged(ecg, (_light(RawStream.PPG, 64.0, None), 0.32)))
    noise = [w["hr_infrared_bpm"] for w in report["heart_rate"]]
    assert all(hr is None or abs(hr - 75.0) > 2.0 for hr in noise), noise
    assert "finds beats in noise too" in text.replace("\n", " ")
