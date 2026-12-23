"""The §4a bench numbers must recover a gain and a noise level that we put in ourselves.

The "bench" here is ``ecg_to_wire_uv``: the same model of the front end, the ADC and the firmware's
``(adc - midrail) / gain`` that the replay uses, so what is measured is what the band would send.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "sdk" / "python"))

import g1_measure as g1  # noqa: E402
import real_signal_replay as rsr  # noqa: E402

FS = 500.0


def _bench_sine(
    true_gain: float,
    configured_gain: float = 1100.0,
    *,
    applied_mvpp: float = 1.0,
    seconds: float = 20.0,
    noise_mv: float = 0.002,
) -> np.ndarray:
    """A 10 Hz sine of ``applied_mvpp`` plus electrode noise, as the host receives it."""
    t = np.arange(int(seconds * FS)) / FS
    rng = np.random.RandomState(3)
    mv = 0.5 * applied_mvpp * np.sin(2 * np.pi * 10.0 * t) + rng.normal(0, noise_mv, t.size)
    wire, saturated = rsr.ecg_to_wire_uv(
        mv, int(FS), true_gain=true_gain, configured_gain=configured_gain
    )
    assert saturated == 0.0
    return wire.astype(np.float64)


@pytest.mark.parametrize("true_gain", [400.0, 1100.0, 1500.0])
def test_the_gain_we_inject_is_the_gain_we_measure(true_gain: float) -> None:
    got = g1.gain_from_sine(_bench_sine(true_gain), FS, 10.0, 1.0)
    assert got["gain_measured"] == pytest.approx(true_gain, rel=0.02)
    assert got["sdkconfig_ecg_gain"] == pytest.approx(true_gain * 100, rel=0.02)


def test_a_clone_with_the_wrong_configured_gain_is_still_measured_right() -> None:
    """The firmware divides by 1100 but the clone really has 600: the stream is ~0.55x, the answer 600."""
    wire = _bench_sine(true_gain=600.0, configured_gain=1100.0)
    got = g1.gain_from_sine(wire, FS, 10.0, 1.0, configured_gain=1100.0)
    assert got["stream_over_applied"] == pytest.approx(600.0 / 1100.0, rel=0.02)
    assert got["gain_measured"] == pytest.approx(600.0, rel=0.02)


def test_a_saturated_stream_is_refused_not_scored() -> None:
    wire = np.full(5000, 32767.0) * np.sign(np.sin(np.arange(5000) / 8.0))
    with pytest.raises(ValueError, match="s16 limit"):
        g1.gain_from_sine(wire, FS, 10.0, 1.0)


def test_a_flat_topped_sine_is_refused_below_the_s16_limit() -> None:
    """The validator writes uV: an ADC rail clips well below +/-32767."""
    t = np.arange(10_000) / FS
    clipped = np.clip(5000.0 * np.sin(2 * np.pi * 10.0 * t), -800.0, 800.0)
    assert np.max(np.abs(clipped)) < g1.S16_LIMIT
    with pytest.raises(ValueError, match="flat top"):
        g1.gain_from_sine(clipped, FS, 10.0, 1.0)


def test_a_capture_without_the_sine_is_refused_not_scored() -> None:
    rng = np.random.RandomState(0)
    shorted = np.rint(rng.normal(0, 3, 10_000))
    with pytest.raises(ValueError, match="no 10.0 Hz sine"):
        g1.gain_from_sine(shorted, FS, 10.0, 1.0)


def test_the_noise_floor_is_the_std_in_uv() -> None:
    rng = np.random.RandomState(1)
    shorted = rng.normal(0, 3.0, 30_000)
    assert g1.noise_floor_uv(shorted)["std_uv"] == pytest.approx(3.0, rel=0.03)


def test_the_noise_floor_is_restated_at_the_electrodes_when_gain_is_known() -> None:
    rng = np.random.RandomState(1)
    shorted = rng.normal(0, 3.0, 30_000)
    result = g1.noise_floor_uv(shorted, configured_gain=550.0)
    assert result["std_uv"] == pytest.approx(3.0, rel=0.03)
    # The firmware already divides the ADC reading by the configured gain and
    # the raw frame carries uV, so the wire std IS the electrode-referred
    # figure. Scaling by nominal/actual here would double-correct a calibrated
    # band (SOP §4a.1).
    assert result["true_noise_uv"] == pytest.approx(3.0, rel=0.03)
    assert result["configured_gain"] == 550.0


def test_a_noise_run_without_a_record_warns_and_still_reports_true_noise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("pyxdf", reason="pyxdf is a project dependency")
    from synapse_device.xdf_writer import write_xdf

    rng = np.random.RandomState(7)
    capture = tmp_path / "noise.xdf"
    evidence = tmp_path / "evidence"
    samples = int(30 * FS)  # the §4a minimum capture, from the bringup contract
    write_xdf(
        capture,
        [
            {
                "name": "SYNAPSE_ECG_T0",
                "type": "ECG",
                "data": rng.normal(0, 3.0, (samples, 1)),
                "timestamps": np.arange(samples) / FS,
                "sampling_rate": FS,
            }
        ],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "g1_measure.py",
            "noise",
            str(capture),
            "--serial",
            "SYN-FFFFFFFFFFFF",
            "--verified-by",
            "bench-operator",
            "--evidence-dir",
            str(evidence),
        ],
    )
    assert g1.main() == 0
    out = capsys.readouterr()
    assert "assuming the nominal" in out.err
    result = json.loads(out.out)
    assert "true_noise_uv" in result
    assert result["true_noise_uv"] == pytest.approx(result["std_uv"])
    assert result["status"] == "PASS"
    assert result["passed"] is True
    assert result["serial"] == "SYN-FFFFFFFFFFFF"
    files = sorted(evidence.glob("T14_*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8")) == result


def test_the_capture_can_be_the_xdf_the_validator_writes(tmp_path: Path) -> None:
    pytest.importorskip("pyxdf", reason="pyxdf is a project dependency")
    from synapse_device.xdf_writer import write_xdf

    wire = _bench_sine(true_gain=600.0)
    path = tmp_path / "bench.xdf"
    write_xdf(
        path,
        [
            {
                "name": g1.ECG_STREAM,
                "type": "ECG",
                "channel_count": 1,
                "sampling_rate": FS,
                "channel_format": "float32",
                "channel_names": ["ecg_uv"],
                "channel_units": ["uV"],
                "source_id": "bench",
                "data": wire.reshape(-1, 1),
                "timestamps": np.arange(wire.size) / FS,
            }
        ],
    )
    values, fs = g1.load_capture(path, 123.0)
    assert fs == FS
    got = g1.gain_from_sine(values, fs, 10.0, 1.0)
    assert got["gain_measured"] == pytest.approx(600.0, rel=0.02)
    write_xdf(
        tmp_path / "other.xdf",
        [
            {
                "name": "SYNAPSE_PPG_T0",
                "type": "PPG",
                "channel_count": 1,
                "sampling_rate": 50.0,
                "channel_format": "float32",
                "channel_names": ["ir"],
                "channel_units": ["counts"],
                "source_id": "bench",
                "data": np.zeros((100, 1)),
                "timestamps": np.arange(100) / 50.0,
            }
        ],
    )
    with pytest.raises(ValueError, match="no SYNAPSE_ECG_T0"):
        g1.load_capture(tmp_path / "other.xdf", FS)


def test_the_nominal_gain_is_one_number_everywhere() -> None:
    """The scripts repeat the manifest's gain: they must not drift from it (nor from each other)."""
    manifest = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text(encoding="utf-8"))
    ecg = next(
        p["metadata"]["ecg_config"]
        for p in manifest["pods"]
        if "ecg_config" in p.get("metadata", {})
    )
    assert g1.NOMINAL_GAIN == rsr.NOMINAL_GAIN == ecg["gain"]


def test_a_calibration_record_supplies_the_configured_gain(tmp_path: Path, monkeypatch) -> None:
    cal_dir = tmp_path / "data" / "calibration"
    cal_dir.mkdir(parents=True)
    (cal_dir / "SYN-TESTGAIN.json").write_text(json.dumps({"ecg_gain_x100": 90000}))
    monkeypatch.setattr(g1, "ROOT", tmp_path)
    assert g1.configured_gain_for("SYN-TESTGAIN") == 900.0
    assert g1.configured_gain_for("SYN-MISSING") is None
    assert g1.configured_gain_for(None) is None


def test_a_capture_that_is_not_one_channel_is_refused(tmp_path: Path) -> None:
    two = tmp_path / "two.npy"
    np.save(two, np.zeros((1000, 2)))
    with pytest.raises(ValueError, match="one channel"):
        g1.load_capture(two, FS)
    one = tmp_path / "one.npy"
    np.save(one, np.arange(10.0).reshape(-1, 1))
    values, _ = g1.load_capture(one, FS)
    assert values.shape == (10,)


def test_an_xdf_with_dropped_samples_is_refused_not_fitted(tmp_path: Path) -> None:
    pytest.importorskip("pyxdf", reason="pyxdf is a project dependency")
    from synapse_device.xdf_writer import write_xdf

    wire = _bench_sine(true_gain=600.0)
    t = np.arange(wire.size) / FS
    keep = np.r_[0:2000, 2500 : wire.size]  # a 1 s hole
    write_xdf(
        tmp_path / "hole.xdf",
        [
            {
                "name": g1.ECG_STREAM,
                "type": "ECG",
                "channel_count": 1,
                "sampling_rate": FS,
                "channel_format": "float32",
                "channel_names": ["ecg_uv"],
                "channel_units": ["uV"],
                "source_id": "bench",
                "data": wire[keep].reshape(-1, 1),
                "timestamps": t[keep],
            }
        ],
    )
    with pytest.raises(ValueError, match="gaps"):
        g1.load_capture(tmp_path / "hole.xdf", FS)


def _ina219_argv(
    tmp_path: Path,
    *,
    with_load_ma: float = 330.0,
    serial: str | None = None,
    session: str | None = None,
) -> list[str]:
    argv = [
        "g1_measure.py",
        "ina219",
        "--voltage-v",
        "3.3",
        "--resistance-ohm",
        "10",
        "--current-with-load-ma",
        str(with_load_ma),
        "--current-without-load-ma",
        "5",
        "--verified-by",
        "bench-operator",
        "--evidence-dir",
        str(tmp_path),
    ]
    if serial:
        argv += ["--serial", serial]
    if session:
        argv += ["--session", session]
    return argv


def test_ina219_known_load_passes_within_five_percent() -> None:
    # 3.3 V / 10 ohm = 330 mA; the monitor sees 330 - 5 = 325 mA (1.5 % low).
    got = g1.ina219_known_load(3.3, 10.0, 330.0, 5.0, "bench-operator")
    assert got["test_id"] == "T09"
    assert got["status"] == "PASS"
    assert got["passed"] is True
    assert got["threshold"] == "±5%"
    assert got["expected_ma"] == pytest.approx(330.0)
    assert got["measured_delta_ma"] == pytest.approx(325.0)
    assert got["ratio"] == pytest.approx(325.0 / 330.0)
    assert got["verified_by"] == "bench-operator"
    assert "timestamp" in got  # ISO UTC, so a signed row can be checked for freshness


def test_ina219_known_load_fails_just_outside_five_percent() -> None:
    # 330 mA expected: 346.5 mA is the +5 % edge. 344.35 passes, 347 fails.
    assert g1.ina219_known_load(3.3, 10.0, 349.35, 5.0, "op")["passed"] is True
    got = g1.ina219_known_load(3.3, 10.0, 352.0, 5.0, "op")
    assert got["passed"] is False
    assert got["status"] == "FAIL"
    assert got["ratio"] == pytest.approx(347.0 / 330.0)


def test_ina219_known_load_refuses_bad_inputs() -> None:
    with pytest.raises(ValueError, match="resistance_ohm"):
        g1.ina219_known_load(3.3, 0.0, 330.0, 5.0, "op")
    with pytest.raises(ValueError, match="resistance_ohm"):
        g1.ina219_known_load(3.3, -10.0, 330.0, 5.0, "op")
    with pytest.raises(ValueError, match="finite"):
        g1.ina219_known_load(float("nan"), 10.0, 330.0, 5.0, "op")
    with pytest.raises(ValueError, match="current with the load"):
        g1.ina219_known_load(3.3, 10.0, 1.0, 5.0, "op")
    with pytest.raises(ValueError, match="verified-by"):
        g1.ina219_known_load(3.3, 10.0, 330.0, 5.0, "  ")


def test_ina219_cli_requires_a_verifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    argv = _ina219_argv(tmp_path)
    argv[argv.index("--verified-by") + 1] = ""
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        g1.main()
    assert exc.value.code == 2


def test_ina219_cli_writes_evidence_to_the_requested_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        _ina219_argv(tmp_path, serial="SYN-123456789ABC", session="2026-12-02-bench"),
    )
    assert g1.main() == 0
    printed = json.loads(capsys.readouterr().out)
    files = sorted((tmp_path).glob("T09_*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8")) == printed
    assert printed["test_id"] == "T09"
    assert printed["passed"] is True
    # T09 identity: the row must say when, for which band and which session.
    assert printed["timestamp"].endswith("+00:00")
    assert printed["serial"] == "SYN-123456789ABC"
    assert printed["session"] == "2026-12-02-bench"


def test_ina219_cli_exits_one_on_a_failed_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", _ina219_argv(tmp_path, with_load_ma=400.0))
    assert g1.main() == 1
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "FAIL"
    files = sorted(tmp_path.glob("T09_*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8"))["status"] == "FAIL"


def test_gain_cli_refuses_to_assume_the_nominal_gain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    capture = tmp_path / "wire.npy"
    np.save(capture, _bench_sine(true_gain=900.0))
    monkeypatch.setattr(g1, "ROOT", tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        ["g1_measure.py", "gain", str(capture), "--verified-by", "bench-operator"],
    )
    with pytest.raises(SystemExit) as exc:
        g1.main()
    assert exc.value.code == 2
    assert "refusing to assume" in capsys.readouterr().err


def test_gain_cli_accepts_an_explicit_configured_gain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    capture = tmp_path / "wire.npy"
    evidence = tmp_path / "evidence"
    np.save(capture, _bench_sine(true_gain=900.0))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "g1_measure.py",
            "gain",
            str(capture),
            "--configured-gain",
            "1100",
            "--verified-by",
            "bench-operator",
            "--evidence-dir",
            str(evidence),
        ],
    )
    # One capture still fits the sine, but cannot prove ±5 % repeatability.
    assert g1.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["gain_measured"] == pytest.approx(900.0, rel=0.02)
    assert result["status"] == "FAIL"
    assert result["passed"] is False
    assert "three captures required for ±5 % repeatability" in result["reason"]
    assert len(list(evidence.glob("T15_*.json"))) == 1


@pytest.mark.parametrize("command", ["noise", "gain"])
def test_noise_and_gain_still_require_a_capture(
    command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["g1_measure.py", command])
    with pytest.raises(SystemExit) as exc:
        g1.main()
    assert exc.value.code == 2
    assert "capture" in capsys.readouterr().err


def _bench_argv(
    command: str,
    captures: list[Path],
    evidence: Path,
    *,
    extra: tuple[str, ...] = (),
    verified_by: str = "bench-operator",
) -> list[str]:
    argv = ["g1_measure.py", command, *(str(path) for path in captures)]
    if verified_by:
        argv += ["--verified-by", verified_by]
    argv += ["--evidence-dir", str(evidence), *extra]
    return argv


def _one_evidence(evidence: Path, test_id: str) -> dict:
    files = sorted(evidence.glob(f"{test_id}_*.json"))
    assert len(files) == 1
    result = json.loads(files[0].read_text(encoding="utf-8"))
    return result


def test_thresholds_are_read_from_the_bringup_contract() -> None:
    manifest = yaml.safe_load((ROOT / "config" / "hardware_bringup.yaml").read_text("utf-8"))
    validation = manifest["bringup"]["validation"]
    assert g1.load_thresholds() == {
        key: float(validation[key])
        for key in (
            "ecg_noise_max_uv",
            "ecg_gain_repeatability_pct",
            "ecg_gain_nominal_dev_pct",
            "min_capture_s",
        )
    }


def test_noise_over_the_contract_bound_is_a_failed_signed_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    capture = tmp_path / "loud.npy"
    evidence = tmp_path / "evidence"
    np.save(capture, np.random.RandomState(11).normal(0, 40.0, int(30 * FS)))
    monkeypatch.setattr(sys, "argv", _bench_argv("noise", [capture], evidence))
    assert g1.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["test_id"] == "T14"
    assert result["status"] == "FAIL"
    assert result["passed"] is False
    assert result["true_noise_uv"] == pytest.approx(40.0, rel=0.03)
    assert result["true_noise_uv"] == pytest.approx(result["std_uv"])
    assert "30 uV" in result["reason"]
    assert result["capture"] == str(capture)
    assert result["capture_sha256"] == hashlib.sha256(capture.read_bytes()).hexdigest()
    assert result["verified_by"] == "bench-operator"
    assert result["timestamp"].endswith("+00:00")
    assert _one_evidence(evidence, "T14") == result


def test_a_short_noise_capture_is_refused_with_fail_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    capture = tmp_path / "short.npy"
    evidence = tmp_path / "evidence"
    np.save(capture, np.random.RandomState(12).normal(0, 3.0, int(10 * FS)))
    monkeypatch.setattr(sys, "argv", _bench_argv("noise", [capture], evidence))
    assert g1.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "FAIL"
    assert result["passed"] is False
    assert result["duration_s"] == pytest.approx(10.0)
    assert "30 s" in result["reason"]
    assert _one_evidence(evidence, "T14")["status"] == "FAIL"


def test_three_agreeing_gains_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    captures = [tmp_path / f"gain{i}.npy" for i in range(3)]
    for capture in captures:
        np.save(capture, _bench_sine(true_gain=1100.0))
    evidence = tmp_path / "evidence"
    monkeypatch.setattr(
        sys,
        "argv",
        _bench_argv(
            "gain",
            captures,
            evidence,
            extra=(
                "--configured-gain",
                "1100",
                "--serial",
                "SYN-123456789ABC",
                "--session",
                "2026-12-02-bench",
            ),
        ),
    )
    assert g1.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["test_id"] == "T15"
    assert result["status"] == "PASS"
    assert result["passed"] is True
    assert len(result["gain_measured_values"]) == 3
    assert all(value == pytest.approx(1100.0, rel=0.02) for value in result["gain_measured_values"])
    assert result["gain_measured"] == pytest.approx(result["mean_gain"])
    assert result["spread_pct"] <= 5.0
    assert result["nominal_deviation_pct"] <= 15.0
    assert len(result["captures"]) == 3
    assert [row["sha256"] for row in result["captures"]] == [
        hashlib.sha256(capture.read_bytes()).hexdigest() for capture in captures
    ]
    assert result["serial"] == "SYN-123456789ABC"
    assert result["session"] == "2026-12-02-bench"
    assert result["verified_by"] == "bench-operator"
    assert result["timestamp"].endswith("+00:00")
    assert _one_evidence(evidence, "T15") == result


def test_three_disagreeing_gains_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    captures = [tmp_path / f"gain{i}.npy" for i in range(3)]
    for capture, gain in zip(captures, (900.0, 1100.0, 1300.0)):
        np.save(capture, _bench_sine(true_gain=gain))
    evidence = tmp_path / "evidence"
    monkeypatch.setattr(
        sys,
        "argv",
        _bench_argv("gain", captures, evidence, extra=("--configured-gain", "1100")),
    )
    assert g1.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "FAIL"
    assert result["passed"] is False
    assert result["gain_measured_values"] == pytest.approx([900.0, 1100.0, 1300.0], rel=0.02)
    assert result["spread_pct"] > 5.0
    assert "spread" in result["reason"]
    assert _one_evidence(evidence, "T15")["status"] == "FAIL"


@pytest.mark.parametrize("command", ["noise", "gain"])
def test_noise_and_gain_require_a_verifier(
    command: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    capture = tmp_path / "capture.npy"
    np.save(capture, np.random.RandomState(13).normal(0, 3.0, int(30 * FS)))
    monkeypatch.setattr(
        sys,
        "argv",
        _bench_argv(
            command,
            [capture],
            tmp_path / "evidence",
            verified_by="",
            extra=("--configured-gain", "1100"),
        ),
    )
    with pytest.raises(SystemExit) as exc:
        g1.main()
    assert exc.value.code == 2
    assert "verified-by" in capsys.readouterr().err


def _clipped_capture(path: Path) -> None:
    t = np.arange(10_000) / FS
    np.save(path, np.clip(5_000.0 * np.sin(2 * np.pi * 10.0 * t), -800.0, 800.0))


def _no_sine_capture(path: Path) -> None:
    np.save(path, np.rint(np.random.RandomState(0).normal(0, 3, 10_000)))


def _bad_xdf_capture(path: Path) -> None:
    pytest.importorskip("pyxdf", reason="pyxdf is a project dependency")
    from synapse_device.xdf_writer import write_xdf

    write_xdf(
        path,
        [
            {
                "name": "SYNAPSE_PPG_T0",
                "type": "PPG",
                "data": np.zeros((100, 1)),
                "timestamps": np.arange(100) / 50.0,
                "sampling_rate": 50.0,
            }
        ],
    )


@pytest.mark.parametrize(
    ("write_capture", "suffix"),
    [
        (_clipped_capture, ".npy"),
        (_no_sine_capture, ".npy"),
        (_bad_xdf_capture, ".xdf"),
    ],
    ids=["clipped", "no-sine", "bad-xdf"],
)
def test_gain_refusals_write_fail_evidence_instead_of_crashing(
    write_capture,
    suffix: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    capture = tmp_path / f"capture{suffix}"
    write_capture(capture)
    evidence = tmp_path / "evidence"
    monkeypatch.setattr(
        sys,
        "argv",
        _bench_argv("gain", [capture], evidence, extra=("--configured-gain", "1100")),
    )
    assert g1.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["test_id"] == "T15"
    assert result["status"] == "FAIL"
    assert result["passed"] is False
    assert result["reason"]
    assert result["capture_sha256"] == hashlib.sha256(capture.read_bytes()).hexdigest()
    assert _one_evidence(evidence, "T15") == result


def test_the_heartbeat_on_the_body_is_measured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fs = 500
    t = np.arange(60 * fs) / fs
    beats = np.arange(0.8, 59.5, 0.8)
    x = sum(200.0 * np.exp(-0.5 * ((t - b) / 0.012) ** 2) for b in beats)
    x = x + np.random.default_rng(0).normal(0, 10, t.size)
    np.save(tmp_path / "c.npy", x)
    monkeypatch.setattr(sys, "argv", ["g1_measure.py", "ecg", str(tmp_path / "c.npy")])
    assert g1.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert abs(result["beats"] - len(beats)) <= 1
    assert result["hr_bpm"] == pytest.approx(75.0, abs=1.0)
    assert result["r_wave_uv"] == pytest.approx(200.0, rel=0.1)
    assert result["noise_uv"] == pytest.approx(10.0, rel=0.1)


def test_no_heartbeat_is_not_a_size_of_zero() -> None:
    result = g1.ecg_on_body(np.zeros(30 * 500), 500)
    assert (result["beats"], result["r_wave_uv"], result["noise_uv"]) == (0, None, None)
