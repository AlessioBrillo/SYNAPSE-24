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
"""

from __future__ import annotations

import argparse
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
EVIDENCE = ROOT / "evidence"
# The addresses the bringup rig must answer on the shared I²C bus.
REQUIRED_I2C = {"0x57": "MAX30102 PPG", "0x68": "ICM-20948 IMU", "0x40": "INA219"}
# The ICM-20948 answers at 0x68 with AD0 low and 0x69 with AD0 high. The kit
# may be wired either way; only PPG and INA219 have fixed addresses.
I2C_LINE = re.compile(r"(0x5[47]|0x6[89]|0x40)", re.IGNORECASE)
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
    duration_ok = duration is None or (
        isinstance(reported_duration, (int, float)) and float(reported_duration) == float(duration)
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


def sensors(port: str, log: Path | None, runner: Runner) -> dict[str, Any]:
    """T03 must prove the addresses, not merely that a dump command exited 0."""
    if log is None:
        evidence = {
            "test_id": "T03",
            "timestamp": datetime.now(UTC).isoformat(),
            **verdict(
                False,
                "0x57 PPG, 0x68/0x69 IMU and 0x40 INA219 answer on the bus",
                {
                    "reason": "--log <boot or factory log> is required; a --dump alone proves nothing"
                },
            ),
        }
        write_evidence("T03", evidence)
        return evidence
    command = [sys.executable, "scripts/factory_calibrate.py", "--port", port, "--dump"]
    started = datetime.now(UTC).timestamp()
    evidence = _execute(
        "T03", command, runner, claim="0x57 PPG, 0x68/0x69 IMU and 0x40 INA219 answer on the bus"
    )
    text = log.read_text(encoding="utf-8", errors="replace")
    # A 0x57 in an old boot log or in a source comment is not an answer.
    seen = set(I2C_ANSWERS.findall(text))
    required = set(REQUIRED_I2C)
    if "0x69" in seen:  # AD0 high: the IMU is present at its alternate address
        required.discard("0x68")
    missing = sorted(required - seen)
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
            evidence["passed"] and not missing and fresh,
            "0x57 PPG, 0x68/0x69 IMU and 0x40 INA219 answer on the bus (fresh log)",
            {"missing": missing, "fresh": fresh},
        )
    )
    write_evidence("T03", evidence)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    incoming_parser = sub.add_parser("incoming", help="toolchain and contract preflight (T01)")
    incoming_parser.add_argument("--verified-by", help="maintainer who checked the five kit rows")
    factory_parser = sub.add_parser("factory", help="identity + calibration record (T02)")
    factory_parser.add_argument("--port", default="COM3")
    factory_parser.add_argument("--address", help="BLE address to read DIS 2A25 from")
    sensor_parser = sub.add_parser("sensors", help="I²C presence from the boot log (T03)")
    sensor_parser.add_argument("--port", default="COM3")
    sensor_parser.add_argument("--log", type=Path, help="boot/factory log to parse")
    _run_args(sub.add_parser("stream", help="60 s streaming gate (T05)"))
    _run_args(sub.add_parser("g1-report", help="SOP gate report (T11)"))
    _run_args(sub.add_parser("soak", help="six-hour soak (T12)"))
    sync_parser = sub.add_parser("sync", help="two-pod residual (T10)")
    sync_parser.add_argument("--pods", nargs=2, required=True, metavar=("XDF_A", "XDF_B"))
    # The sync thresholds live in the main contract; hardware_bringup.yaml
    # only selects the sync *mode* and carries no correlation threshold.
    sync_parser.add_argument("--config", type=Path, default=ROOT / "config" / "hardware.yaml")
    sync_parser.add_argument(
        "--out", type=Path, default=ROOT / "data" / "live_validation" / "pod_pair_sync.json"
    )
    args = parser.parse_args(argv)

    if getattr(args, "bench_values", None) and not getattr(args, "verified_by", None):
        print(
            "bench values require --verified-by: refusing an unverified hand measurement",
            file=sys.stderr,
        )
        return 1

    runner: Runner = _subprocess_runner

    def stream_evidence(test_id: str, claim: str) -> dict[str, Any]:
        # A missing manifest (or any other invalid command line) is a FAIL
        # evidence file, not a traceback in the operator's face.
        try:
            return _stream_evidence(test_id, claim, args, runner)
        except ValueError as exc:
            evidence = {
                "test_id": test_id,
                "timestamp": datetime.now(UTC).isoformat(),
                "command": None,
                "exit_code": None,
                **verdict(False, str(exc), {"reason": str(exc)}),
            }
            write_evidence(test_id, evidence)
            return evidence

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
    else:
        result = stream_evidence("T11", "the SOP gate report of THIS run is live and PASS")
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
