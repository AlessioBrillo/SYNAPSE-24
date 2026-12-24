"""G1 acceptance must be assembled from evidence, not cherry-picked.

Every fixture here is pure JSON on disk: the CLI reads files and produces one
verdict. A green set needs all required rows; the interesting cases are the
rows that must not turn green (stale, unsigned, rehearsal, serial mismatch, a
short soak) and the rows that must not block (T08, T14, T15).
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import g1_acceptance as ga  # noqa: E402

GATE_NAMES = (
    "flashed_config_matches_contract",
    "ppg_sqi",
    "ppg_map",
    "hr_accuracy",
    "rmssd_accuracy",
    "xdf_zero_drop",
    "research_stream_zero_loss",
)
SERIAL = "SYN-ABC123DEF456"


def _evidence(
    test_id: str,
    *,
    status: str = "PASS",
    verified: bool = False,
    serial: str | None = SERIAL,
    timestamp: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "test_id": test_id,
        "timestamp": timestamp or datetime.now(UTC).isoformat(),
        "status": status,
        "passed": status == "PASS",
        "details": {},
    }
    if serial is not None:
        payload["device_serial"] = serial
    if verified:
        payload["verified_by"] = "bench-operator"
    payload.update(extra)
    return payload


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _gate_report(
    *,
    gates: list[dict[str, Any]] | None = None,
    rehearsal: bool = False,
    overall_pass: bool = True,
    duration_s: float = 60.0,
    elapsed_s: float = ga.SOAK_MIN_S,
    artifact_source: str = "LabRecorderCLI 1.15.1",
) -> dict[str, Any]:
    if gates is None:
        gates = [
            {"name": name, "status": "PASS", "passed": True, "required": True}
            for name in GATE_NAMES
        ]
    return {
        "run_id": "live-run-1",
        "timestamp": datetime.now(UTC).isoformat(),
        "rehearsal": rehearsal,
        "overall_pass": overall_pass,
        "duration_s": duration_s,
        "elapsed_s": elapsed_s,
        "artifact": {"source": artifact_source},
        "device_serial": SERIAL,
        "gates": gates,
    }


def _green(
    tmp_path: Path,
    *,
    gate_backed: tuple[str, ...] = (),
    report_kwargs: dict[str, Any] | None = None,
) -> tuple[Path, Path, Path]:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    for test_id in ga.REQUIRED_IDS:
        if test_id == "T04" or test_id in gate_backed:
            continue
        _write(
            evidence / f"{test_id}_20261201T000000Z.json",
            _evidence(test_id, verified=test_id in ga.NEEDS_VERIFIER),
        )
    gate_path = tmp_path / "gate_report.json"
    _write(gate_path, _gate_report(**(report_kwargs or {})))
    config_path = tmp_path / "bringup.yaml"
    config_path.write_text(
        "bringup:\n  validation:\n    investigational_gates: [rmssd_accuracy]\n",
        encoding="utf-8",
    )
    return evidence, gate_path, config_path


def _run(
    capsys: pytest.CaptureFixture[str],
    evidence: Path,
    gate_path: Path,
    config_path: Path,
    *extra: str,
) -> tuple[int, str]:
    args = [
        "--evidence-dir",
        str(evidence),
        "--gate-report",
        str(gate_path),
        "--config",
        str(config_path),
        *extra,
    ]
    code = ga.main(args)
    return code, capsys.readouterr().out


def _row(result: dict[str, Any], test_id: str) -> dict[str, Any]:
    return next(row for row in result["rows"] if row["id"] == test_id)


def test_complete_green_set_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    code, out = _run(capsys, evidence, gate_path, config_path)
    assert code == 0
    assert "G1: PASS" in out
    assert "ID" in out
    assert "STATUS" in out
    result = ga.evaluate(evidence, gate_path, config_path)
    assert result["g1_pass"] is True
    assert result["failures"] == []
    assert len(result["rows"]) == len(ga.REQUIRED_IDS) + 1 + len(ga.OPTIONAL_IDS)
    assert _row(result, "T04")["source"] == "gate_report"


def test_gate_backed_rows_read_the_gate_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    evidence, gate_path, config_path = _green(tmp_path, gate_backed=("T06", "T07", "T08"))
    code, _ = _run(capsys, evidence, gate_path, config_path)
    assert code == 0
    result = ga.evaluate(evidence, gate_path, config_path)
    for test_id in ("T04", "T06", "T07", "T08"):
        row = _row(result, test_id)
        assert row["status"] == "PASS"
        assert row["source"] == "gate_report"


def test_a_missing_required_row_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    (evidence / "T05_20261201T000000Z.json").unlink()
    code, out = _run(capsys, evidence, gate_path, config_path)
    assert code == 1
    assert "G1: FAIL" in out
    result = ga.evaluate(evidence, gate_path, config_path)
    assert _row(result, "T05")["status"] == "MISSING"
    assert any(failure["id"] == "T05" for failure in result["failures"])


def test_a_fail_evidence_row_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    _write(evidence / "T05_20261201T000000Z.json", _evidence("T05", status="FAIL"))
    code, _ = _run(capsys, evidence, gate_path, config_path)
    assert code == 1
    result = ga.evaluate(evidence, gate_path, config_path)
    assert _row(result, "T05")["status"] == "FAIL"
    assert result["g1_pass"] is False


@pytest.mark.parametrize("field", ["device_serial", "serial"])
def test_a_serial_mismatch_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str
) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    payload = _evidence("T02")
    payload[field] = "SYN-DIFFERENT000"
    _write(evidence / "T02_20261201T000000Z.json", payload)
    code, out = _run(capsys, evidence, gate_path, config_path)
    assert code == 1
    assert "conflicting device serials" in out
    result = ga.evaluate(evidence, gate_path, config_path)
    assert _row(result, "SERIAL")["status"] == "FAIL"


@pytest.mark.parametrize("test_id", ["T01", "T09"])
def test_an_unverified_hand_measurement_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], test_id: str
) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    _write(evidence / f"{test_id}_20261201T000000Z.json", _evidence(test_id, verified=False))
    code, _ = _run(capsys, evidence, gate_path, config_path)
    assert code == 1
    result = ga.evaluate(evidence, gate_path, config_path)
    assert "verified_by" in _row(result, test_id)["reason"]


def test_t08_fail_is_reported_but_does_not_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gates = [
        {"name": name, "status": "PASS", "passed": True}
        for name in GATE_NAMES
        if name != "rmssd_accuracy"
    ]
    gates.append({"name": "rmssd_accuracy", "status": "FAIL", "passed": False})
    evidence, gate_path, config_path = _green(
        tmp_path, gate_backed=("T08",), report_kwargs={"gates": gates}
    )
    code, out = _run(capsys, evidence, gate_path, config_path)
    assert code == 0
    assert "G1: PASS" in out
    result = ga.evaluate(evidence, gate_path, config_path)
    row = _row(result, "T08")
    assert row["status"] == "FAIL"
    assert row["blocking"] is False
    assert row["id"] not in [failure["id"] for failure in result["failures"]]


def test_a_stale_evidence_file_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    stale = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    _write(evidence / "T05_20261201T000000Z.json", _evidence("T05", timestamp=stale))
    code, _ = _run(capsys, evidence, gate_path, config_path)
    assert code == 1
    result = ga.evaluate(evidence, gate_path, config_path)
    assert "older than 7 days" in _row(result, "T05")["reason"]


def test_a_future_timestamp_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    _write(evidence / "T05_20261201T000000Z.json", _evidence("T05", timestamp=future))
    assert ga.evaluate(evidence, gate_path, config_path)["g1_pass"] is False
    assert _row(ga.evaluate(evidence, gate_path, config_path), "T05")["status"] == "FAIL"


def test_a_t12_claim_without_a_labrecorder_artifact_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    evidence, gate_path, config_path = _green(
        tmp_path, report_kwargs={"artifact_source": "in-memory spool"}
    )
    code, out = _run(capsys, evidence, gate_path, config_path)
    assert code == 1
    assert "LabRecorderCLI" in out
    result = ga.evaluate(evidence, gate_path, config_path)
    assert _row(result, "T12")["status"] == "FAIL"


def test_a_short_soak_cannot_close_t12(tmp_path: Path) -> None:
    evidence, gate_path, config_path = _green(tmp_path, report_kwargs={"elapsed_s": 60.0})
    result = ga.evaluate(evidence, gate_path, config_path)
    assert result["g1_pass"] is False
    assert "elapsed_s" in _row(result, "T12")["reason"]


def test_a_rehearsal_or_red_gate_report_fails(tmp_path: Path) -> None:
    evidence, gate_path, config_path = _green(
        tmp_path, report_kwargs={"rehearsal": True, "overall_pass": False, "duration_s": None}
    )
    result = ga.evaluate(evidence, gate_path, config_path)
    assert result["g1_pass"] is False
    reason = _row(result, "GATE")["reason"]
    assert "rehearsal" in reason
    assert "overall_pass" in reason
    assert "duration_s" in reason


def test_the_heart_rate_row_must_be_signed(tmp_path: Path) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    _write(evidence / "T07_20261201T000000Z.json", _evidence("T07"))
    result = ga.evaluate(evidence, gate_path, config_path)
    assert result["g1_pass"] is False
    assert "verified_by" in _row(result, "T07")["reason"]


def test_a_missing_hr_accuracy_gate_fails(tmp_path: Path) -> None:
    gates = [gate for gate in GATE_NAMES if gate != "hr_accuracy"]
    evidence, gate_path, config_path = _green(
        tmp_path,
        gate_backed=("T07",),
        report_kwargs={
            "gates": [{"name": name, "status": "PASS", "passed": True} for name in gates]
        },
    )
    result = ga.evaluate(evidence, gate_path, config_path)
    assert result["g1_pass"] is False
    assert any(failure["id"] == "T07" for failure in result["failures"])
    assert _row(result, "T07")["status"] in {"FAIL", "MISSING"}


def test_optional_rows_are_reported_but_never_block(tmp_path: Path) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    result = ga.evaluate(evidence, gate_path, config_path)
    assert _row(result, "T14")["status"] == "MISSING"
    assert _row(result, "T14")["blocking"] is False
    _write(evidence / "T14_20261201T000000Z.json", _evidence("T14", status="FAIL"))
    result = ga.evaluate(evidence, gate_path, config_path)
    assert _row(result, "T14")["status"] == "FAIL"
    assert result["g1_pass"] is True


def test_newest_evidence_file_by_filename_wins(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    evidence, gate_path, config_path = _green(tmp_path, gate_backed=("T05",))
    _write(evidence / "T05_20260101T000000Z.json", _evidence("T05", status="FAIL"))
    _write(evidence / "T05_20261202T000000Z.json", _evidence("T05", status="PASS"))
    code, _ = _run(capsys, evidence, gate_path, config_path)
    assert code == 0
    assert (
        "T05_20261202T000000Z.json"
        in _row(ga.evaluate(evidence, gate_path, config_path), "T05")["reason"]
    )


def test_rehearsal_or_broken_evidence_is_not_a_pass(tmp_path: Path) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    _write(
        evidence / "T05_20261201T000000Z.json",
        _evidence("T05", rehearsal=True, timestamp="not-a-date"),
    )
    (evidence / "T10_20261201T000000Z.json").write_text("{broken", encoding="utf-8")
    result = ga.evaluate(evidence, gate_path, config_path)
    assert _row(result, "T05")["status"] == "FAIL"
    assert "rehearsal" in _row(result, "T05")["reason"]
    assert "timestamp" in _row(result, "T05")["reason"]
    assert "unreadable JSON" in _row(result, "T10")["reason"]


def test_a_wrong_test_id_or_missing_gate_report_fails(tmp_path: Path) -> None:
    evidence, gate_path, config_path = _green(tmp_path)
    _write(evidence / "T05_20261201T000000Z.json", _evidence("T11"))
    result = ga.evaluate(evidence, gate_path, config_path)
    assert "test_id" in _row(result, "T05")["reason"]
    missing_report = tmp_path / "no_report.json"
    result = ga.evaluate(evidence, missing_report, config_path)
    assert result["g1_pass"] is False
    assert _row(result, "GATE")["status"] == "FAIL"
    assert _row(result, "T04")["status"] == "MISSING"


def test_json_output_and_missing_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evidence, gate_path, _ = _green(tmp_path)
    out_path = tmp_path / "nested" / "verdict.json"
    code, out = _run(
        capsys, evidence, gate_path, tmp_path / "missing.yaml", "--json", str(out_path)
    )
    assert code == 0
    assert "G1: PASS" in out
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["verdict"] == "PASS"
    assert saved["investigational_gates"] == ["rmssd_accuracy"]


def test_kit2_has_no_second_pod_and_no_gain_to_measure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SYNAPSE_BUILD_VARIANT", raising=False)
    evidence, gate_path, _ = _green(tmp_path)
    (evidence / "T10_20261201T000000Z.json").unlink()
    result = ga.evaluate(evidence, gate_path, ga.DEFAULT_CONFIG)
    assert result["build_variant"] == "band-kit2"
    assert result["g1_pass"] is True
    assert [_row(result, i)["status"] for i in ("T10", "T15")] == ["N/A", "N/A"]
    # The old kit still needs its two pods, and an unreadable config exempts nothing.
    monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", "band-bench")
    assert ga.evaluate(evidence, gate_path, ga.DEFAULT_CONFIG)["g1_pass"] is False
    assert ga.evaluate(evidence, gate_path, tmp_path / "absent.yaml")["g1_pass"] is False
