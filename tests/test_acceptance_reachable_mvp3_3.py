"""MVP-3.3: a healthy kit can reach ``G1: PASS`` with the documented commands."""

from __future__ import annotations

import json
import struct
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import bench_suite, build_and_flash_firmware, g1_acceptance
from scripts.validate_phase1_entry import Phase1Validator, _overall_pass
from synapse24.hardware.raw_codec import RawFormat, RawStream, encode_frame
from synapse24.utils import xdf
from tests.test_g1_acceptance import _evidence
from tests.test_validator_clock_gate import CONFIG, _logger

ROOT = Path(__file__).resolve().parents[1]
SERIAL = "SYN-ABC123DEF456"
#: What a run off the body cannot measure, on a perfectly healthy kit.
NEEDS_A_PERSON = {"hr_accuracy", "ppg_sqi", "ppg_map", "rmssd_accuracy"}


def _healthy_kit(command: list[str]) -> tuple[int, str]:
    """The validator's stand-in: its real gate profiles over a kit where only a pulse can be missing.

    Heart rate needs a person sitting still AND the reference on the command line. The six-hour run
    is worn too, and moves: its pulse gates fail, as they would.
    """

    def option(name: str) -> str | None:
        return command[command.index(name) + 1] if name in command else None

    manifest = json.loads(Path(str(option("--manifest"))).read_text(encoding="utf-8"))
    validator = Phase1Validator(CONFIG, _logger())
    validator.live_hardware = "--live-hardware" in command
    validator.session_kind = manifest["kind"]
    validator.soak = "--soak" in command
    pulse = manifest["kind"] == "human" and not validator.soak
    names = set().union(*validator.config["bringup"]["validation"]["required_gates"].values())
    gates = []
    for name in sorted(names | {"rmssd_accuracy"}):
        passed = name not in NEEDS_A_PERSON or (
            pulse and (name != "hr_accuracy" or option("--session-overrides") is not None)
        )
        gates.append(validator._gate(name, passed, 0, 0, ""))
    duration = int(str(option("--duration")))
    report_path = Path(str(option("--gate-report")))
    artifact = report_path.with_suffix(".xdf")
    artifact.write_bytes(b"XDF:")
    report = {
        "run_id": f"{datetime.now(UTC).timestamp()}",
        "timestamp": datetime.now(UTC).isoformat(),
        "rehearsal": False,
        "overall_pass": _overall_pass(gates),
        "duration_s": duration,
        "elapsed_s": duration + 1,
        "device_serial": SERIAL,
        "artifact": {
            "source": "LabRecorderCLI" if validator.soak else "spool",
            "path": str(artifact),
            "sha256": "a" * 64,
        },
        "measurements": {"dropped_frames": {"value": 0, "samples_lost": 0}},
        "gates": [vars(gate) for gate in gates],
    }
    report_path.write_text(json.dumps(report, default=str), encoding="utf-8")
    return (0 if report["overall_pass"] else 1), ""


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A bench folder, and the rows this file is not about already green."""
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    monkeypatch.setattr(bench_suite, "EVIDENCE", evidence)
    monkeypatch.setattr(bench_suite, "_subprocess_runner", _healthy_kit)
    monkeypatch.delenv("SYNAPSE_BUILD_VARIANT", raising=False)
    for test_id in ("T01", "T02", "T03", "T04b", "T09"):
        row = _evidence(test_id, verified=True, serial=SERIAL)
        (evidence / f"{test_id}_20261201T000000Z.json").write_text(json.dumps(row))
    paths = {"evidence": evidence, "soak": tmp_path / "gate_report.json"}
    for kind in ("human", "bench"):
        paths[kind] = tmp_path / f"{kind}.json"
        paths[kind].write_text(json.dumps({"kind": kind, "device_serial": SERIAL}))
    return paths


def _run(bench: dict[str, Path], command: str, kind: str, *extra: str) -> int:
    report = bench["soak"].with_name(f"{command}.json") if command != "soak" else bench["soak"]
    return bench_suite.main(
        [command, "--live", "--manifest", str(bench[kind]), "--gate-report", str(report)]
        + ["--calibration-record", "band.transport.json", *extra]
    )


REFERENCE = ("--session-overrides", "session_overrides.yaml", "--verified-by", "maintainer")


@pytest.mark.parametrize("soak_kind", ["human", "bench"])
def test_the_documented_commands_reach_a_g1_pass(bench: dict[str, Path], soak_kind: str) -> None:
    for command in ("stream", "g1-report", "drops-window"):  # on the table: no pulse
        assert _run(bench, command, "bench") == 0, command
    assert _run(bench, "heart-rate", "human", *REFERENCE) == 0
    assert _run(bench, "soak", soak_kind, "--duration", "21600") == 0
    result = g1_acceptance.evaluate(bench["evidence"], bench["soak"], CONFIG)
    assert result["failures"] == []
    assert result["verdict"] == "PASS"


def test_without_the_heart_rate_run_g1_stays_red(bench: dict[str, Path]) -> None:
    for command in ("stream", "g1-report", "drops-window"):
        _run(bench, command, "bench")
    _run(bench, "soak", "bench", "--duration", "21600")
    result = g1_acceptance.evaluate(bench["evidence"], bench["soak"], CONFIG)
    assert {row["id"] for row in result["failures"]} == {"T06", "T07"}


def test_heart_rate_refuses_a_run_it_cannot_judge(bench: dict[str, Path]) -> None:
    assert _run(bench, "heart-rate", "human") == 1  # no reference, no signature
    assert _run(bench, "heart-rate", "bench", *REFERENCE) == 1  # nobody was measured
    assert _run(bench, "heart-rate", "human", *REFERENCE, "--duration", "60") == 1  # too short
    rows = [json.loads(p.read_text()) for p in bench["evidence"].glob("T07_*.json")]
    assert rows
    assert not any(row["passed"] for row in rows)


def test_a_wrong_heart_rate_fails_t07_alone(
    bench: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def wrong(command: list[str]) -> tuple[int, str]:
        _healthy_kit(command)
        path = Path(command[command.index("--gate-report") + 1])
        report = json.loads(path.read_text())
        next(g for g in report["gates"] if g["name"] == "hr_accuracy")["passed"] = False
        report["overall_pass"] = False
        path.write_text(json.dumps(report))
        return 1, ""

    monkeypatch.setattr(bench_suite, "_subprocess_runner", wrong)
    assert _run(bench, "heart-rate", "human", *REFERENCE) == 1
    status = {
        p.name[:3]: json.loads(p.read_text())["status"]
        for p in bench["evidence"].glob("T0[67]_*.json")
    }
    assert status == {"T06": "PASS", "T07": "FAIL"}


def test_the_mean_power_covers_the_whole_session() -> None:
    """The decoder keeps a bounded tail: the mean of a soak was the mean of its last hour."""
    validator = Phase1Validator(CONFIG, _logger())
    validator._create_lsl_outlets()
    validator.raw_ingestor.decoder.history_limit = 400  # 100 POWER frames, to keep the test short
    uuid = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c79"
    for i in range(1000):
        mw = 600 if i < 800 else 200
        frame = encode_frame(
            RawStream.POWER, i, i * 1_000_000, 0, RawFormat.S32, [3700, mw, mw, 50]
        )
        assert validator.raw_ingestor.handle_notification(uuid, frame)
    stats = validator._power_stream_stats()
    validator.lsl_manager.close()
    validator.lsl_manager.spool.cleanup()
    assert stats["n_samples"] == 1000
    assert stats["power_mw"]["mean"] == pytest.approx(520.0)


def test_the_monitor_reads_at_the_speed_of_the_firmware(monkeypatch: pytest.MonkeyPatch) -> None:
    """``idf.py -b 921600 monitor`` also reads at 921600; the console of the firmware is 115200."""
    seen: list[list[str]] = []
    monkeypatch.setattr(build_and_flash_firmware, "_idf_cmd", lambda: ["idf.py"])
    monkeypatch.setattr(
        build_and_flash_firmware.subprocess, "run", lambda cmd, **_kw: seen.append(cmd)
    )
    builder = build_and_flash_firmware.FirmwareBuilder(
        ROOT / "firmware" / "esp32_band", build_variant="band-kit2"
    )
    assert builder.monitor(port="COM3")
    assert seen == [["idf.py", "-p", "COM3", "monitor"]]


def _chunk(width: int, channels: int, stamps: list[float | None]) -> bytes:
    body = b"".join(
        (b"\0" if t is None else b"\x08" + struct.pack("<d", t)) + bytes(width * channels)
        for t in stamps
    )
    return b"\x04" + struct.pack("<I", len(stamps)) + body


@pytest.mark.parametrize("width", [2, 4, 8])
@pytest.mark.parametrize("channels", [1, 3])
def test_the_chunk_scan_reads_stamped_and_mixed_samples(width: int, channels: int) -> None:
    stamps: list[float | None] = [100.0 + i / 500 for i in range(40)]
    assert xdf._scan_numeric_chunk(_chunk(width, channels, stamps), channels) == (width, stamps)
    cut = _chunk(width, channels, stamps)[:-1]
    assert xdf._scan_numeric_chunk(cut, channels) == (None, [])


def test_the_chunk_scan_still_reads_samples_without_a_stamp() -> None:
    stamps: list[float | None] = [100.0, None, None, 100.5]
    width, seen = xdf._scan_numeric_chunk(_chunk(4, 1, stamps), 1)
    assert (width, seen) == (4, [100.0, 100.5])


def test_the_band_does_not_start_an_advertising_that_is_already_running() -> None:
    source = (ROOT / "firmware/esp32_band/ble/ble_gatt_server.c").read_text(encoding="utf-8")
    body = source[source.index("static void start_advertising_impl(") :]
    guard = body.index("if (g_connected || ble_gap_adv_active()) return;")
    assert guard < body.index("ble_gap_adv_set_fields(")


def test_the_factory_test_does_not_ask_for_a_battery() -> None:
    source = (ROOT / "firmware/esp32_band/sensors/synapse_factory.c").read_text(encoding="utf-8")
    code = "\n".join(
        line for line in source.splitlines() if not line.strip().startswith(("/*", "*"))
    )
    assert "if (ina219_is_healthy())" not in code
    assert "ina219_self_test(" in code
