#!/usr/bin/env python3
r"""One verdict for G1, assembled from the evidence on disk.

Acceptance must not be cherry-picked: every required row is read from the
newest ``evidence/<ID>_*.json`` or, for the rows that have no evidence file of
their own, from the live gate report. A row is only green when it is a fresh,
signed, non-rehearsal PASS; conflicting serials, a stale report or a missing
heart-rate comparison (T07) all turn the whole verdict red.

    uv run python scripts/g1_acceptance.py
    uv run python scripts/g1_acceptance.py --evidence-dir evidence \\
        --gate-report data/live_validation/gate_report.json --json verdict.json

This is pure filesystem + JSON: no network, BLE or hardware is touched.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.bench_suite import SIM_VARIANT, expected_build_variant  # noqa: E402

DEFAULT_EVIDENCE = ROOT / "evidence"
DEFAULT_GATE_REPORT = ROOT / "data" / "live_validation" / "gate_report.json"
DEFAULT_CONFIG = ROOT / "config" / "hardware_bringup.yaml"

# G1_TEST_MATRIX.md: T04 has no evidence file (the gate report *is* its
# evidence); T06/T07/T08 fall back to the gate when no dedicated file exists.
REQUIRED_IDS: tuple[str, ...] = (
    "T01",
    "T02",
    "T03",
    "T04",
    "T04b",
    "T05",
    "T06",
    "T07",
    "T08",
    "T09",
    "T10",
    "T11",
    "T12",
    "T13",
)
OPTIONAL_IDS: tuple[str, ...] = ("T14", "T15")
# Kit 2.0 is one pod (decision D4: no pod-to-pod sync) and its ECG gain is fixed in the chip.
NOT_APPLICABLE: dict[str, frozenset[str]] = {"band-kit2": frozenset({"T10", "T15"})}
GATE_ROWS: dict[str, tuple[str, ...]] = {
    "T04": ("flashed_config_matches_contract",),
    "T06": ("ppg_sqi", "ppg_map"),
    "T07": ("hr_accuracy",),
    "T08": ("rmssd_accuracy",),
}
# Present and reported, but a FAIL never blocks G1 (MVP-2.14).
INVESTIGATIONAL_IDS = frozenset({"T08"})
NEEDS_VERIFIER = frozenset({"T01", "T07", "T09"})
DEFAULT_INVESTIGATIONAL_GATES = frozenset({"rmssd_accuracy"})
FRESHNESS = timedelta(days=7)
FUTURE_SKEW_S = 300.0  # tolerate a small clock offset, not a backdated row
SOAK_MIN_S = 21_600


def _load_json(path: Path) -> dict[str, Any] | None:
    """Return a JSON object, or None for a missing/unreadable/non-object file."""
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse an ISO timestamp; naive values are read as UTC."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def _row(test_id: str, status: str, reason: str, source: str, blocking: bool) -> dict[str, Any]:
    return {
        "id": test_id,
        "status": status,
        "reason": reason,
        "source": source,
        "blocking": bool(blocking),
    }


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _passes(status: Any, passed: Any) -> bool:
    """A canonical PASS, with FAIL winning over any contradictory alias."""
    if status == "FAIL" or passed is False:
        return False
    return status == "PASS" or passed is True


def _named_gate(report: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
    if report is None:
        return None
    gates = report.get("gates")
    if isinstance(gates, list):
        for gate in gates:
            if isinstance(gate, dict) and gate.get("name") == name:
                return gate
    direct = report.get(name)
    return direct if isinstance(direct, dict) else None


def _serials(payload: dict[str, Any] | None) -> set[str]:
    """Collect device_serial/serial values from a row and its common sub-objects."""
    if payload is None:
        return set()
    found: set[str] = set()
    scopes: list[dict[str, Any]] = [payload]
    for key in ("observations", "details", "payload", "measurements"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            scopes.append(nested)
    for scope in scopes:
        for key in ("device_serial", "serial"):
            value = scope.get(key)
            if isinstance(value, str) and value.strip():
                found.add(value.strip().upper())
    return found


def _serial_conflict(serials: set[str]) -> str | None:
    if len(serials) > 1:
        return f"conflicting device serials across rows: {', '.join(sorted(serials))}"
    return None


def _newest_evidence(evidence_dir: Path, test_id: str) -> Path | None:
    files = sorted(evidence_dir.glob(f"{test_id}_*.json"), key=lambda path: path.name)
    return files[-1] if files else None


def _evidence_row(
    test_id: str, evidence_dir: Path, now: datetime, *, blocking: bool = True
) -> tuple[dict[str, Any], set[str]]:
    """Validate the newest evidence file for one ID."""
    path = _newest_evidence(evidence_dir, test_id)
    if path is None:
        return (
            _row(test_id, "MISSING", f"no evidence/{test_id}_*.json", "evidence", blocking),
            set(),
        )
    payload = _load_json(path)
    if payload is None:
        return (
            _row(test_id, "FAIL", f"{path.name}: unreadable JSON", "evidence", blocking),
            set(),
        )

    reasons: list[str] = []
    seen_id = str(payload.get("test_id") or "").strip()
    if not seen_id or seen_id.upper() != test_id.upper():
        reasons.append(f"test_id={seen_id or None!r} != {test_id}")
    if not _passes(payload.get("status"), payload.get("passed")):
        reasons.append(f"status={payload.get('status')!r}, passed={payload.get('passed')!r}")
    if payload.get("rehearsal") is True:
        reasons.append("rehearsal: true")

    stamp = _parse_timestamp(payload.get("timestamp"))
    if stamp is None:
        reasons.append("missing or invalid ISO timestamp")
    elif stamp > now + timedelta(seconds=FUTURE_SKEW_S):
        reasons.append("timestamp is in the future")
    elif now - stamp > FRESHNESS:
        reasons.append("timestamp older than 7 days")

    if test_id in NEEDS_VERIFIER:
        verifier = str(payload.get("verified_by") or "").strip()
        if not verifier:
            reasons.append("verified_by is required")

    status = "FAIL" if reasons else "PASS"
    reason = f"{path.name}: " + ("; ".join(reasons) if reasons else "fresh PASS")
    return _row(test_id, status, reason, "evidence", blocking), _serials(payload)


def _gate_row(test_id: str, report: dict[str, Any] | None) -> dict[str, Any]:
    """Read one ID from its gate-report gates instead of an evidence file."""
    names = GATE_ROWS[test_id]
    if report is None:
        return _row(test_id, "MISSING", "gate report missing or unreadable", "gate_report", False)
    missing: list[str] = []
    failed: list[str] = []
    for name in names:
        gate = _named_gate(report, name)
        if gate is None:
            missing.append(name)
        elif not _passes(gate.get("status"), gate.get("passed")):
            failed.append(f"{name}={gate.get('status') or gate.get('passed')!r}")
    if missing or failed:
        reasons = []
        if missing:
            reasons.append("missing gate(s): " + ", ".join(missing))
        if failed:
            reasons.append("gate(s) not PASS: " + ", ".join(failed))
        status = "FAIL" if failed else "MISSING"
        return _row(
            test_id,
            status,
            "; ".join(reasons),
            "gate_report",
            test_id not in INVESTIGATIONAL_IDS,
        )
    return _row(test_id, "PASS", "gates PASS: " + ", ".join(names), "gate_report", True)


def _report_row(report: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """Global gate-report checks that no single ID owns."""
    if report is None:
        return _row("GATE", "FAIL", "gate report missing or unreadable", "gate_report", True)
    reasons: list[str] = []

    stamp = _parse_timestamp(report.get("timestamp"))
    if stamp is None:
        reasons.append("missing or invalid report ISO timestamp")
    elif stamp > now + timedelta(seconds=FUTURE_SKEW_S):
        reasons.append("report timestamp is in the future")
    elif now - stamp > FRESHNESS:
        reasons.append("report timestamp older than 7 days")

    if report.get("rehearsal") is not False:
        reasons.append(f"rehearsal={report.get('rehearsal')!r} (must be False)")
    if report.get("overall_pass") is not True:
        reasons.append(f"overall_pass={report.get('overall_pass')!r} (must be True)")
    if not _is_number(report.get("duration_s")):
        reasons.append("duration_s is not numeric")
    # Heart rate is row T07's: the report judged here is the soak's, which does not measure it.
    return _row(
        "GATE",
        "FAIL" if reasons else "PASS",
        "; ".join(reasons) if reasons else "live, overall PASS",
        "gate_report",
        True,
    )


def _corroborate_soak(row: dict[str, Any], report: dict[str, Any] | None) -> dict[str, Any]:
    """A PASS on T12 needs a real LabRecorder artifact and a six-hour run."""
    if row["status"] != "PASS":
        return row
    reasons: list[str] = []
    artifact = report.get("artifact") if report is not None else None
    source = ""
    if isinstance(artifact, dict):
        source = str(artifact.get("source") or "")
    if "LabRecorderCLI" not in source:
        reasons.append("artifact.source lacks LabRecorderCLI")
    elapsed = report.get("elapsed_s") if report is not None else None
    if not _is_number(elapsed) or float(elapsed) < SOAK_MIN_S:
        reasons.append(f"elapsed_s={elapsed!r} < {SOAK_MIN_S}")
    if not reasons:
        return row
    return {
        **row,
        "status": "FAIL",
        "reason": f"{row['reason']}; soak: " + "; ".join(reasons),
    }


def _not_applicable(config: Path) -> tuple[str, frozenset[str]]:
    """(build variant, rows it does not have). An unreadable variant exempts nothing."""
    import yaml  # noqa: PLC0415 - only needed for the config lookup

    try:
        data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
        variant = expected_build_variant(data.get("bringup", {}))
    except (OSError, UnicodeError, ValueError, AttributeError, yaml.YAMLError):
        return "unknown", frozenset()
    return variant, NOT_APPLICABLE.get(variant, frozenset())


def _investigational_gates(config: Path) -> list[str]:
    """Read the investigational gate names for provenance; fail safe on error."""
    try:
        import yaml  # noqa: PLC0415 - only needed for the optional config lookup

        data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    except (ImportError, OSError, UnicodeError, ValueError):
        return sorted(DEFAULT_INVESTIGATIONAL_GATES)
    validation = data.get("bringup", {}).get("validation", {}) if isinstance(data, dict) else {}
    gates = validation.get("investigational_gates", []) if isinstance(validation, dict) else []
    if not isinstance(gates, list):
        gates = []
    names = [str(gate) for gate in gates if isinstance(gate, str)]
    return names or sorted(DEFAULT_INVESTIGATIONAL_GATES)


def evaluate(evidence_dir: Path, gate_report: Path, config: Path) -> dict[str, Any]:
    """Assemble every row and the single G1 verdict."""
    now = datetime.now(UTC)
    report = _load_json(gate_report)
    rows: list[dict[str, Any]] = [_report_row(report, now)]
    serials: set[str] = _serials(report)
    variant, skipped = _not_applicable(config)
    if variant == SIM_VARIANT:
        rows.append(_row("SENSORS", "FAIL", f"{variant}: simulated sensors", "config", True))
    for test_id in sorted(skipped):
        rows.append(_row(test_id, "N/A", f"does not apply to {variant}", "config", False))

    for test_id in REQUIRED_IDS:
        if test_id in skipped:
            continue
        is_blocking = test_id not in INVESTIGATIONAL_IDS
        if test_id in GATE_ROWS:
            file_path = None if test_id == "T04" else _newest_evidence(evidence_dir, test_id)
            if file_path is None:
                row = _gate_row(test_id, report)
            else:
                row, found = _evidence_row(test_id, evidence_dir, now, blocking=is_blocking)
                serials |= found
        else:
            row, found = _evidence_row(test_id, evidence_dir, now, blocking=is_blocking)
            serials |= found
        if test_id == "T12":
            row = _corroborate_soak(row, report)
        rows.append(row)

    conflict = _serial_conflict(serials)
    if conflict:
        rows.append(_row("SERIAL", "FAIL", conflict, "cross-evidence", True))

    for test_id in OPTIONAL_IDS:
        if test_id in skipped:
            continue
        row, found = _evidence_row(test_id, evidence_dir, now, blocking=False)
        rows.append(row)
        serials |= found
    # Optional rows are reported, never gating; a late conflict still blocks.
    conflict = _serial_conflict(serials)
    if conflict and not any(row["id"] == "SERIAL" for row in rows):
        rows.append(_row("SERIAL", "FAIL", conflict, "cross-evidence", True))

    failures = [
        {"id": row["id"], "reason": row["reason"]}
        for row in rows
        if row["blocking"] and row["status"] != "PASS"
    ]
    passed = not failures
    return {
        "verdict": "PASS" if passed else "FAIL",
        "g1_pass": passed,
        "rows": rows,
        "failures": failures,
        "evidence_dir": str(evidence_dir),
        "gate_report": str(gate_report),
        "config": str(config),
        "build_variant": variant,
        "investigational_gates": _investigational_gates(config),
        "checked_at": now.isoformat(),
    }


def _print_table(result: dict[str, Any]) -> None:
    rows: list[dict[str, Any]] = result["rows"]
    width_id = max([len("ID"), *(len(str(row["id"])) for row in rows)])
    width_status = max([len("STATUS"), *(len(str(row["status"])) for row in rows)])
    print(f"{'ID':<{width_id}}  {'STATUS':<{width_status}}  REASON")
    for row in rows:
        print(f"{row['id']:<{width_id}}  {row['status']:<{width_status}}  {row['reason']}")
    print(f"G1: {result['verdict']}")
    if result["failures"]:
        print("Missing / failing rows:")
        for failure in result["failures"]:
            print(f"  - {failure['id']}: {failure['reason']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--gate-report", type=Path, default=DEFAULT_GATE_REPORT)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument(
        "--json", dest="json_path", type=Path, help="write the structured result here"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = evaluate(args.evidence_dir, args.gate_report, args.config)
    _print_table(result)
    if args.json_path is not None:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(
            json.dumps(result, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8"
        )
    return 0 if result["g1_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
