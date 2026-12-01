#!/usr/bin/env python3
"""One entry point for the bench acceptance tests.

Each subcommand writes a machine-readable evidence file under ``evidence/``:
the test ID, the exact command, its exit code, the *claim* being made and the
verdict derived from the observations. A subprocess exit code alone is never a
verdict: a gate report that says FAIL, a missing I²C address or a stale report
from a previous run all produce a red evidence file.

    uv run python scripts/bench_suite.py incoming
    uv run python scripts/bench_suite.py sensors --port COM3 --log boot.log
    uv run python scripts/bench_suite.py stream --live --duration 60
    uv run python scripts/bench_suite.py g1-report --live \
        --manifest data/live_validation/bench.json
    uv run python scripts/bench_suite.py drops-window --live \
        --manifest data/live_validation/bench.json
    uv run python scripts/bench_suite.py config-readback \
        --serial SYN-A1B2C3D4E5F6 --address AA:BB:CC:DD:EE:FF
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.calibration_record import serial_is_valid  # noqa: E402

# G1_TEST_MATRIX.md T12: a soak is six hours, not whatever duration was asked
# for by a shorter streaming gate. A 60 s report must not close the soak row.
SOAK_MIN_S = 21_600
# G1_TEST_MATRIX.md T13: a 30-minute zero-drop window is not closed by a 60 s
# streaming gate, however green its report is.
DROP_WINDOW_MIN_S = 1_800
# A complete readback carries tens of contract keys. A payload shorter than
# this cannot be the full long-read, even if it happens to parse as JSON.
MIN_READBACK_BYTES = 256
EVIDENCE = ROOT / "evidence"
# The ICM-20948 answers at 0x68 with AD0 low and 0x69 with AD0 high. The kit
# may be wired either way, but the flashed image must match the wiring: the
# boot log prints the compiled variant, and the bringup config selects it.
# The variant -> address map is the validator's canonical one (MVP-2.12).
VARIANT_LINE = re.compile(r"\[(band-[A-Za-z0-9+-]+)\]")
# An address printed anywhere in a dump proves nothing: the log must say the
# device *answered* during a scan.
I2C_ANSWERS = re.compile(
    r"(?:I2C scan:|i2c_\w+:)\s*(0x5[47]|0x6[89]|0x40)\s+answers", re.IGNORECASE
)
DIS_SERIAL_UUID = "00002a25-0000-1000-8000-00805f9b34fb"

Runner = Callable[[list[str]], tuple[int, str]]
DisReader = Callable[[str], str]


def _subprocess_runner(command: list[str]) -> tuple[int, str]:
    proc = subprocess.run(  # noqa: S603
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _read_dis_serial(address: str) -> str:
    """Read the DIS serial number (2A25) from the connected band over BLE."""
    import asyncio  # noqa: PLC0415 - only needed for a real BLE read

    async def read() -> str:
        from bleak import BleakClient  # noqa: PLC0415 - optional until a real read

        async with BleakClient(address) as client:
            raw = await client.read_gatt_char(DIS_SERIAL_UUID)
            return bytes(raw).decode("ascii", errors="replace").strip("\x00 ")

    return asyncio.run(read())


def write_evidence(test_id: str, payload: dict[str, Any]) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE / f"{test_id}_{stamp}.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n")
    return path


def verdict(passed: bool, claim: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    """One canonical status field for every evidence file."""
    return {
        "claim": claim,
        # `pass` is kept as an alias for the existing tooling; `passed` and
        # `status` are the fields new evidence consumers should read.
        "pass": bool(passed),
        "passed": bool(passed),
        "status": "PASS" if passed else "FAIL",
        "details": details or {},
    }


def _execute(
    test_id: str,
    command: list[str],
    runner: Runner,
    *,
    claim: str,
    observations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    code, output = runner(command)
    evidence = {
        "test_id": test_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "command": command,
        "exit_code": code,
        "output_tail": output[-4000:],
        **verdict(code == 0, claim),
        "observations": observations or {},
    }
    write_evidence(test_id, evidence)
    return evidence


def _read_report(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _report_verdict(
    path: Path,
    previous: dict[str, Any],
    command: list[str],
    *,
    duration: int | None = None,
    duration_min: int | None = None,
    soak: bool = False,
) -> dict[str, Any]:
    """A gate report is evidence only when it is fresh, live and green.

    ``run_id`` must differ from the report that was on disk before the command
    ran: otherwise a failed command could inherit a PASS from an earlier run.
    A synthetic run writes a green report too (the normal spool path carries
    no ``rehearsal`` marker), so the command itself must ask for live hardware.
    The report must also describe the run that was requested (duration) and,
    for a soak, name the recorder that actually wrote the artifact and prove
    the run lasted at least six hours.
    """
    report = _read_report(path)
    run_id = str(report.get("run_id") or "")
    live = "--live-hardware" in command
    artifact = report.get("artifact") or {}
    source = str(artifact.get("source") or "") if isinstance(artifact, dict) else ""
    reported_duration = report.get("duration_s")
    elapsed = report.get("elapsed_s")
    if duration_min is not None:
        # A window gate asks for "at least N seconds": a longer live run is a
        # superset of the evidence, not a mismatch. T05/T11/T12 keep the exact
        # match below, because those rows describe one specific requested run.
        duration_ok = isinstance(reported_duration, (int, float)) and float(
            reported_duration
        ) >= float(duration_min)
    else:
        duration_ok = duration is None or (
            isinstance(reported_duration, (int, float))
            and float(reported_duration) == float(duration)
        )
    soak_ok = not soak or "LabRecorderCLI" in source
    # `duration_s` is what the operator asked for; `elapsed_s` is measured by
    # the validator when it builds the report. A run that ended early must not
    # close the six-hour row by repeating the requested number.
    soak_duration_ok = not soak or (
        isinstance(elapsed, (int, float)) and float(elapsed) >= SOAK_MIN_S
    )
    details = {
        "run_id": run_id or None,
        "overall_pass": report.get("overall_pass"),
        "rehearsal": report.get("rehearsal"),
        "live_hardware": live,
        "fresh": bool(run_id) and run_id != str(previous.get("run_id") or ""),
        "duration_s": reported_duration,
        "elapsed_s": elapsed,
        "duration_min": duration_min,
        "duration_ok": duration_ok,
        "artifact_source": source or None,
        "soak_ok": soak_ok,
        "soak_duration_ok": soak_duration_ok,
    }
    passed = (
        details["fresh"]
        and live
        and report.get("overall_pass") is True
        and report.get("rehearsal") is False
        and duration_ok
        and soak_ok
        and soak_duration_ok
    )
    return verdict(passed, "the SOP gate report of THIS run is live and PASS", details)


def incoming(
    runner: Runner,
    verified_by: str | None = None,
    *,
    observations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """T01: toolchain, contract and *auditable* hand measurements.

    ``--verified-by`` is the signature, not the measurement. The old five
    boolean rows could be "verified" by a name alone; now each row records the
    observed value (marking + photo, ohms + meter id, cell voltages, I²C 0x40
    source) and fails when the value is absent or out of range. The pin map is
    deliberately not hand-attested: T03 proves it from the boot log.
    """
    checks: dict[str, Any] = {}
    for test_id, command in (
        ("T01-toolchain", [sys.executable, "tools/check_toolchain.py"]),
        ("T01-contract", [sys.executable, "tools/check_contract.py"]),
    ):
        checks[test_id] = _execute(
            test_id, command, runner, claim="toolchain and contract are green"
        )

    if observations is None:
        import os  # noqa: PLC0415 - only needed to locate the operator's file

        path = Path(
            os.environ.get(
                "SYNAPSE_INCOMING_OBSERVATIONS",
                str(ROOT / "data" / "live_validation" / "incoming_observations.json"),
            )
        )
        try:
            observations = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (json.JSONDecodeError, OSError):
            observations = {}
        source = str(path)
    else:
        source = "caller"
    if not isinstance(observations, dict):
        observations = {}

    signed = bool(verified_by)
    marking = str(observations.get("n8r8_marking") or "").strip()
    photo = str(observations.get("n8r8_photo") or "").strip()
    ohms = observations.get("v3v3_gnd_ohms")
    meter = str(observations.get("meter_id") or "").strip()
    voltages = observations.get("battery_voltages_v")
    ina_source = str(observations.get("ina219_0x40_source") or "").strip()

    def is_number(value: object) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    ohms_ok = is_number(ohms) and float(ohms) > 100.0  # a short is a failure
    volts_ok = (
        isinstance(voltages, (list, tuple))
        and len(voltages) >= 2
        and all(is_number(v) and 3.6 <= float(v) <= 4.2 for v in voltages)
    )
    marking_ok = "N8R8" in marking.upper() and bool(photo)
    ina_ok = bool(ina_source)  # e.g. "T03: 0x40 answers", or a signed manual check

    def status(observed: bool) -> str:
        return "attested" if observed and signed else ("unsigned" if observed else "missing")

    manual_rows = [
        {
            "item": "ESP32-S3 N8R8 marking",
            "observed_marking": marking or None,
            "photo": photo or None,
            "status": status(marking_ok),
        },
        {
            "item": "3V3/GND not shorted",
            "measured_ohms": ohms if ohms_ok else None,
            "meter_id": meter or None,
            "status": status(ohms_ok and bool(meter)),
        },
        {
            "item": "LiPo cells 3.6-4.2 V",
            "measured_v": list(voltages) if volts_ok else None,
            "status": status(volts_ok),
        },
        {
            "item": "INA219 0x40 on I2C (T03 path)",
            "source": ina_source or None,
            "status": status(ina_ok),
        },
    ]
    claim = "kit and toolchain are usable, including the audited hand measurements"
    details = {
        "verified_by": verified_by if signed else None,
        "observations_source": source,
        "pin_map": "proved by T03 (bench_suite.py sensors), not a hand-attested row",
        "not_attested": [row["item"] for row in manual_rows if row["status"] != "attested"],
    }
    evidence = {
        "test_id": "T01",
        "timestamp": datetime.now(UTC).isoformat(),
        "manual_rows": manual_rows,
        "verified_by": verified_by if signed else None,
        "checks": checks,
        **verdict(
            all(item["passed"] for item in checks.values())
            and signed
            and all(row["status"] == "attested" for row in manual_rows),
            claim,
            details,
        ),
    }
    write_evidence("T01", evidence)
    return evidence


def factory(
    port: str,
    runner: Runner,
    *,
    address: str | None = None,
    dis_reader: DisReader = _read_dis_serial,
) -> dict[str, Any]:
    """T02: the NVS serial must match the serial the band itself advertises.

    ``dis_reader`` is injected by tests; production reads DIS 2A25 over BLE.
    A missing or unreadable DIS is a FAIL, never a free pass.
    """
    command = [sys.executable, "scripts/factory_calibrate.py", "--port", port, "--dump"]
    evidence = _execute(
        "T02",
        command,
        runner,
        claim="DIS and calibration carry the same SYN- + 12 hex serial",
    )
    reply = evidence["output_tail"]
    record: dict[str, Any] = {}
    for line in reversed(reply.splitlines()):
        if line.strip().startswith("{"):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                pass
            break
    serial = str(record.get("serial", ""))
    try:
        dis_serial = str(dis_reader(address or port)).strip()
    except Exception as exc:  # noqa: BLE001 - a failed BLE read is the evidence
        dis_serial = ""
        evidence["observations"]["dis_error"] = str(exc)
    evidence["observations"].update({"serial": serial, "dis_serial": dis_serial})
    # A zeroed eFuse MAC formats as SYN-000000000000 and is structurally valid.
    # T02 must prove an identity, not just a shape.
    valid = serial_is_valid(serial) and serial_is_valid(dis_serial)
    evidence.update(
        verdict(
            evidence["passed"] and valid and dis_serial == serial,
            "DIS and calibration carry the same SYN- + 12 hex serial",
            {"serial": serial, "dis_serial": dis_serial, "match": dis_serial == serial},
        )
    )
    write_evidence("T02", evidence)
    return evidence


def _expected_variant_and_address(config: Path | None = None) -> tuple[str, str | None]:
    """The single image selector and its IMU address, from the validator's map."""
    import yaml  # noqa: PLC0415 - only when a real T03 check runs

    from scripts.validate_phase1_entry import (  # noqa: PLC0415 - lazy: --help stays light
        VARIANT_IMU_ADDR,
        expected_build_variant,
    )

    path = config or ROOT / "config" / "hardware_bringup.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        variant = expected_build_variant(data.get("bringup", {}))
    except ValueError:
        return "", None
    address = VARIANT_IMU_ADDR.get(variant)
    return variant, f"0x{address:02x}" if address is not None else None


def sensors(
    port: str, log: Path | None, runner: Runner, *, config: Path | None = None
) -> dict[str, Any]:
    """T03: the addresses answer AND the flashed variant matches the wiring."""
    claim = "0x57 PPG, the expected IMU address and 0x40 INA219 answer on the bus; flashed variant matches"
    if log is None:
        evidence = {
            "test_id": "T03",
            "timestamp": datetime.now(UTC).isoformat(),
            **verdict(
                False,
                claim,
                {
                    "reason": "--log <boot or factory log> is required; a --dump alone proves nothing"
                },
            ),
        }
        write_evidence("T03", evidence)
        return evidence
    command = [sys.executable, "scripts/factory_calibrate.py", "--port", port, "--dump"]
    started = datetime.now(UTC).timestamp()
    evidence = _execute("T03", command, runner, claim=claim)
    text = log.read_text(encoding="utf-8", errors="replace")
    # A 0x57 in an old boot log or in a source comment is not an answer.
    seen = set(I2C_ANSWERS.findall(text))
    expected_variant, expected_addr = _expected_variant_and_address(config)
    observed_match = VARIANT_LINE.search(text)
    observed_variant = observed_match.group(1) if observed_match else ""
    # The image is selected by the bringup config, not by whichever address
    # happens to answer: an AD0-high breakout flashed with band-bench is wrong.
    required = {"0x57", expected_addr or "0x68", "0x40"}
    missing = sorted(required - seen)
    variant_ok = bool(expected_addr) and observed_variant.lower() == expected_variant.lower()
    modified = log.stat().st_mtime
    # The operator captures the boot log during bringup and then runs this
    # check, so the log necessarily predates the command. A five-minute window
    # accepts that session but refuses a log left over from an earlier bench.
    fresh = modified >= started - 300.0
    evidence["observations"].update(
        {
            "log": str(log),
            "addresses_seen": sorted(seen),
            "missing": missing,
            "log_mtime": modified,
            "command_start": started,
            "fresh": fresh,
        }
    )
    evidence.update(
        verdict(
            evidence["passed"] and not missing and fresh and variant_ok,
            claim,
            {
                "missing": missing,
                "fresh": fresh,
                "expected_variant": expected_variant or None,
                "observed_variant": observed_variant or None,
                "expected_imu_addr": expected_addr,
                "variant_ok": variant_ok,
            },
        )
    )
    write_evidence("T03", evidence)
    return evidence


def _config_readback_keys() -> tuple[str, ...]:
    """Read the authoritative key set from check_contract, never a stale copy."""
    source = (ROOT / "tools" / "check_contract.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != "check_config_readback":
            continue
        for statement in ast.walk(node):
            if not isinstance(statement, ast.Assign):
                continue
            if not any(
                isinstance(target, ast.Name) and target.id == "keys" for target in statement.targets
            ):
                continue
            value = ast.literal_eval(statement.value)
            if isinstance(value, (tuple, list)):
                return tuple(str(item) for item in value)
    raise RuntimeError("the config readback key set is missing from tools/check_contract.py")


def _last_json_object(output: str) -> tuple[dict[str, Any] | None, str]:
    """Return the last JSON *object* printed by a command, with its raw text.

    ``device_profile.py verify`` pretty-prints the readback and may print a
    status line after it. Scanning for a line starting with ``{`` finds the
    top-level object; nested keys are indented and cannot masquerade as one.
    """
    decoder = json.JSONDecoder()
    found: dict[str, Any] | None = None
    raw = ""
    offset = 0
    for line in output.splitlines(keepends=True):
        if line.startswith("{"):
            try:
                payload, end = decoder.raw_decode(output, offset)
            except json.JSONDecodeError:
                pass
            else:
                if isinstance(payload, dict):
                    found, raw = payload, output[offset:end]
        offset += len(line)
    return found, raw


def config_readback(
    serial: str,
    address: str,
    runner: Runner,
    *,
    attempts: int = 3,
) -> dict[str, Any]:
    """T04b: harness for the full device-config readback over the long read.

    This proves what the host parsed, NOT that a real NimBLE read happened:
    only an HIL run with a board can close that part of T04. Fail closed on a
    missing/invalid JSON object, a missing contract key, a zero serial, a short
    payload or every attempt failing. Every attempt is logged with its reason.
    """
    claim = (
        "full device-config readback of THIS band: contract keys, matching serial and variant, "
        "intact payload"
    )
    required = set(_config_readback_keys())
    command = [
        sys.executable,
        "scripts/device_profile.py",
        "verify",
        serial,
        "--address",
        address,
    ]
    log: list[dict[str, Any]] = []
    payload: dict[str, Any] | None = None
    raw = ""
    succeeded = False
    for attempt in range(1, attempts + 1):
        code, output = runner(command)
        parsed, text = _last_json_object(output)
        reasons: list[str] = []
        if code != 0:
            reasons.append(f"exit code {code}")
        if parsed is None:
            reasons.append("no complete JSON object in output")
        entry: dict[str, Any] = {
            "attempt": attempt,
            "exit_code": code,
            "reason": "; ".join(reasons) or "ok",
            "output_tail": output[-2000:],
        }
        if parsed is not None:
            entry["payload_length"] = len(text)
            entry["payload_keys"] = sorted(parsed)
        log.append(entry)
        if code == 0 and parsed is not None:
            payload, raw, succeeded = parsed, text, True
            break

    parsed_keys = set(payload) if payload is not None else set()
    missing = sorted(required - parsed_keys)
    serial_ok = bool(
        payload is not None
        and serial_is_valid(serial)
        and serial_is_valid(payload.get("cal_serial"))
    )
    # A structurally valid serial from a different band is not evidence for
    # this one: the readback must be the unit the operator selected.
    readback_serial = str(payload.get("cal_serial") or "").strip() if payload else ""
    serial_match = bool(payload is not None and readback_serial.upper() == serial.strip().upper())
    expected_variant, _ = _expected_variant_and_address()
    observed_variant = str(payload.get("build_variant") or "").strip() if payload else ""
    variant_match = bool(payload is not None and observed_variant == expected_variant)
    payload_length = len(raw)
    sha256 = hashlib.sha256(raw.encode("utf-8")).hexdigest() if payload is not None else None
    long_enough = payload_length >= MIN_READBACK_BYTES
    passed = (
        succeeded and not missing and serial_ok and serial_match and variant_match and long_enough
    )
    details: dict[str, Any] = {
        "serial": serial,
        "address": address,
        "command": command,
        "attempts": log,
        "attempt_count": len(log),
        "succeeded_on_attempt": next(
            (item["attempt"] for item in log if item["reason"] == "ok"), None
        ),
        "required_keys": sorted(required),
        "parsed_keys": sorted(parsed_keys),
        "missing_keys": missing,
        "payload_length": payload_length,
        "payload_sha256": sha256,
        "min_payload_bytes": MIN_READBACK_BYTES,
        "serial_valid": serial_ok,
        "serial_match": serial_match,
        "expected_variant": expected_variant or None,
        "observed_variant": observed_variant or None,
        "variant_match": variant_match,
        "payload_long_enough": long_enough,
        "scope": "harness only: proves the host-side parse, not a real NimBLE long-read",
    }
    if not succeeded:
        details["failure"] = f"all {len(log)} attempts failed"
    evidence = {
        "test_id": "T04b",
        "timestamp": datetime.now(UTC).isoformat(),
        "command": command,
        "exit_code": log[-1]["exit_code"] if log else None,
        "observations": {"serial": serial, "address": address, "parsed_keys": sorted(parsed_keys)},
        **verdict(passed, claim, details),
    }
    write_evidence("T04b", evidence)
    return evidence


def _run_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--live", action="store_true", help="use --live-hardware")
    p.add_argument("--manifest", type=Path, help="session manifest (human or bench)")
    p.add_argument("--verified-by", help="maintainer who verified the hand-filled rows")
    p.add_argument(
        "--bench-values",
        type=Path,
        help="hand-measured bench rows (requires --verified-by)",
    )
    p.add_argument("--duration", type=int, default=60)
    p.add_argument("--config", type=Path, default=ROOT / "config" / "hardware_bringup.yaml")
    p.add_argument(
        "--gate-report",
        type=Path,
        default=ROOT / "data" / "live_validation" / "gate_report.json",
    )
    p.add_argument("--soak", action="store_true", help="record the soak via LabRecorderCLI")


def _validator_command(args: argparse.Namespace) -> list[str]:
    command = [
        sys.executable,
        "scripts/validate_phase1_entry.py",
        "--config",
        str(args.config),
        "--duration",
        str(args.duration),
        "--gate-report",
        str(args.gate_report),
    ]
    if args.live:
        if not getattr(args, "manifest", None):
            raise ValueError("--live requires --manifest (human consent or bench identity)")
        command += ["--live-hardware", "--manifest", str(args.manifest)]
    if getattr(args, "verified_by", None):
        command += ["--verified-by", str(args.verified_by)]
    if getattr(args, "bench_values", None):
        command += ["--bench-values", str(args.bench_values)]
    if getattr(args, "soak", False):
        command += ["--soak"]
    return command


def _stream_evidence(
    test_id: str, claim: str, args: argparse.Namespace, runner: Runner
) -> dict[str, Any]:
    command = _validator_command(args)
    previous = _read_report(args.gate_report)
    code, output = runner(command)
    result = _report_verdict(
        args.gate_report,
        previous,
        command,
        duration=getattr(args, "duration", None),
        soak=getattr(args, "soak", False),
    )
    evidence = {
        "test_id": test_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "command": command,
        "exit_code": code,
        "output_tail": output[-4000:],
        "observations": {"gate_report": str(args.gate_report)},
        "claim": claim,
        "status": "PASS" if result["passed"] and code == 0 else "FAIL",
        "pass": result["passed"] and code == 0,
        "passed": result["passed"] and code == 0,
        "details": result["details"],
    }
    write_evidence(test_id, evidence)
    return evidence


def _named_gate(report: dict[str, Any], name: str) -> dict[str, Any] | None:
    gates = report.get("gates")
    if isinstance(gates, list):
        for row in gates:
            if isinstance(row, dict) and row.get("name") == name:
                return row
    direct = report.get(name)
    return direct if isinstance(direct, dict) else None


def _drop_window_checks(report: dict[str, Any]) -> dict[str, Any]:
    """Independently re-read the drop counters of THIS report.

    A green overall verdict is not enough: a 60 s run or a run with a silent
    hole in the research stream must not close T13. On a live run a missing
    counter is a failure, not a blank row.
    """

    def number(*values: object) -> float | None:
        for value in values:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
        return None

    measurements = report.get("measurements")
    measurements = measurements if isinstance(measurements, dict) else {}
    frames_row = measurements.get("dropped_frames")
    frames_row = frames_row if isinstance(frames_row, dict) else {}
    xdf_row = measurements.get("xdf_integrity")
    xdf_row = xdf_row if isinstance(xdf_row, dict) else {}
    research_gate = _named_gate(report, "research_stream_zero_loss")
    xdf_gate = _named_gate(report, "xdf_zero_drop")

    dropped_frames = number(frames_row.get("value"), frames_row.get("total"))
    dropped_bytes = number(
        frames_row.get("samples_lost"),
        frames_row.get("dropped_bytes"),
        frames_row.get("bytes_dropped"),
        frames_row.get("dropped"),
    )
    xdf_dropped = number(xdf_row.get("total_dropped"), xdf_row.get("value"))

    def gate_zero(row: dict[str, Any] | None) -> bool:
        return bool(
            row is not None and row.get("passed") is True and number(row.get("value")) == 0.0
        )

    reported_duration = report.get("duration_s")
    elapsed = report.get("elapsed_s")
    duration_value = number(reported_duration)
    elapsed_value = number(elapsed)
    duration_ok = duration_value is not None and duration_value >= DROP_WINDOW_MIN_S
    # On a live 30-minute gate the elapsed time is the measurement. A report
    # that only repeats the requested duration cannot close the row.
    elapsed_ok = elapsed_value is not None and elapsed_value >= DROP_WINDOW_MIN_S
    return {
        "duration_s": reported_duration,
        "elapsed_s": elapsed,
        "dropped_frames": dropped_frames,
        "dropped_bytes": dropped_bytes,
        "xdf_total_dropped": xdf_dropped,
        "duration_long_enough": duration_ok,
        "elapsed_long_enough": elapsed_ok,
        "zero_dropped_frames": dropped_frames == 0.0,
        "zero_dropped_bytes": dropped_bytes == 0.0,
        "research_stream_zero_loss_ok": gate_zero(research_gate),
        "xdf_zero_drop_ok": gate_zero(xdf_gate) and (xdf_dropped is None or xdf_dropped == 0.0),
    }


def _drop_window_evidence(args: argparse.Namespace, runner: Runner) -> dict[str, Any]:
    claim = "a 30-minute live run with zero dropped frames and zero dropped bytes"
    command = _validator_command(args)
    previous = _read_report(args.gate_report)
    code, output = runner(command)
    result = _report_verdict(
        args.gate_report,
        previous,
        command,
        duration=getattr(args, "duration", None),
        duration_min=DROP_WINDOW_MIN_S,
    )
    checks = _drop_window_checks(_read_report(args.gate_report))
    details = {**result["details"], **checks}
    passed = (
        code == 0
        and result["passed"]
        and all(
            details[key]
            for key in (
                "duration_long_enough",
                "elapsed_long_enough",
                "zero_dropped_frames",
                "zero_dropped_bytes",
                "research_stream_zero_loss_ok",
                "xdf_zero_drop_ok",
            )
        )
    )
    evidence = {
        "test_id": "T13",
        "timestamp": datetime.now(UTC).isoformat(),
        "command": command,
        "exit_code": code,
        "output_tail": output[-4000:],
        "observations": {"gate_report": str(args.gate_report)},
        "claim": claim,
        "status": "PASS" if passed else "FAIL",
        "pass": passed,
        "passed": passed,
        "details": details,
    }
    write_evidence("T13", evidence)
    return evidence


def sync(pods: list[str], config: Path, out: Path, runner: Runner) -> dict[str, Any]:
    """T10: the pod↔pod residual that gates the Cerelog order."""
    import yaml  # noqa: PLC0415 - only for the sync budget lookup

    manifest = yaml.safe_load(config.read_text(encoding="utf-8"))
    threshold = float(manifest["sync"]["tier_budgets"]["T0"]["max_residual_drift_ms"])
    claim = f"pod-to-pod residual <= {threshold:g} ms over 30 min"
    command = [
        sys.executable,
        "scripts/measure_two_pod_sync.py",
        "--pods",
        *pods,
        "--config",
        str(config),
        "--threshold-ms",
        str(threshold),
        "--out",
        str(out),
    ]
    evidence = _execute("T10", command, runner, claim=claim)
    if out.exists():
        try:
            measurement = json.loads(out.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            measurement = {}
        evidence["observations"]["measurement"] = measurement
        residual = measurement.get("residual_ms")
        correlated = bool(measurement.get("correlated"))
        overlap = measurement.get("overlap_s")
        long_enough = isinstance(overlap, (int, float)) and float(overlap) >= 1800.0
        evidence.update(
            verdict(
                evidence["passed"]
                and correlated
                and long_enough
                and isinstance(residual, (int, float))
                and float(residual) <= threshold,
                claim,
                {
                    "residual_ms": residual,
                    "correlated": correlated,
                    "overlap_s": overlap,
                    "long_enough": long_enough,
                    "threshold_ms": threshold,
                },
            )
        )
    write_evidence("T10", evidence)
    return evidence


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    incoming_parser = sub.add_parser("incoming", help="toolchain and contract preflight (T01)")
    incoming_parser.add_argument("--verified-by", help="maintainer who checked the four kit rows")
    factory_parser = sub.add_parser("factory", help="identity + calibration record (T02)")
    factory_parser.add_argument("--port", default="COM3")
    factory_parser.add_argument("--address", help="BLE address to read DIS 2A25 from")
    sensor_parser = sub.add_parser("sensors", help="I²C presence from the boot log (T03)")
    sensor_parser.add_argument("--port", default="COM3")
    sensor_parser.add_argument("--log", type=Path, help="boot/factory log to parse")
    _run_args(sub.add_parser("stream", help="60 s streaming gate (T05)"))
    _run_args(sub.add_parser("g1-report", help="SOP gate report (T11)"))
    _run_args(sub.add_parser("soak", help="six-hour soak (T12)"))
    drops_parser = sub.add_parser("drops-window", help="30-minute zero-drop window (T13)")
    _run_args(drops_parser)
    drops_parser.set_defaults(duration=DROP_WINDOW_MIN_S)
    config_readback_parser = sub.add_parser(
        "config-readback", help="full device-config readback harness (T04b)"
    )
    config_readback_parser.add_argument("--serial", required=True)
    config_readback_parser.add_argument("--address", required=True)
    sync_parser = sub.add_parser("sync", help="two-pod residual (T10)")
    sync_parser.add_argument("--pods", nargs=2, required=True, metavar=("XDF_A", "XDF_B"))
    # The sync thresholds live in the main contract; hardware_bringup.yaml
    # only selects the sync *mode* and carries no correlation threshold.
    sync_parser.add_argument("--config", type=Path, default=ROOT / "config" / "hardware.yaml")
    sync_parser.add_argument(
        "--out", type=Path, default=ROOT / "data" / "live_validation" / "pod_pair_sync.json"
    )
    return parser


def _command_error_evidence(test_id: str, exc: ValueError) -> dict[str, Any]:
    """An invalid command line is a FAIL evidence file, not a traceback."""
    evidence = {
        "test_id": test_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "command": None,
        "exit_code": None,
        **verdict(False, str(exc), {"reason": str(exc)}),
    }
    write_evidence(test_id, evidence)
    return evidence


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if getattr(args, "bench_values", None) and not getattr(args, "verified_by", None):
        print(
            "bench values require --verified-by: refusing an unverified hand measurement",
            file=sys.stderr,
        )
        return 1

    runner: Runner = _subprocess_runner

    def stream_evidence(test_id: str, claim: str) -> dict[str, Any]:
        try:
            return _stream_evidence(test_id, claim, args, runner)
        except ValueError as exc:
            return _command_error_evidence(test_id, exc)

    def drop_window_evidence(test_id: str) -> dict[str, Any]:
        try:
            return _drop_window_evidence(args, runner)
        except ValueError as exc:
            return _command_error_evidence(test_id, exc)

    if args.command == "incoming":
        result = incoming(runner, getattr(args, "verified_by", None))
    elif args.command == "factory":
        result = factory(args.port, runner, address=getattr(args, "address", None))
    elif args.command == "sensors":
        result = sensors(args.port, args.log, runner)
    elif args.command == "sync":
        result = sync(args.pods, args.config, args.out, runner)
    elif args.command == "stream":
        result = stream_evidence("T05", "60 s of raw streaming without loss")
    elif args.command == "soak":
        args.soak = True
        result = stream_evidence("T12", "six-hour soak: zero drops, monotonic XDF, real recording")
    elif args.command == "drops-window":
        result = drop_window_evidence("T13")
    elif args.command == "config-readback":
        result = config_readback(args.serial, args.address, runner)
    else:
        result = stream_evidence("T11", "the SOP gate report of THIS run is live and PASS")
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
