"""The bench suite must not publish a green claim over a red gate.

Regression pins for the three fail-open paths found in review: a subprocess
exit code used as a verdict, a sensor row that passed without proving the I²C
addresses, and a gate report inherited from an earlier run.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import bench_suite  # noqa: E402


@pytest.fixture(autouse=True)
def evidence_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bench_suite, "EVIDENCE", tmp_path)


def _latest(tmp_path: Path, test_id: str) -> dict:
    files = sorted(tmp_path.glob(f"{test_id}_*.json"))
    assert files, f"no {test_id} evidence written"
    return json.loads(files[-1].read_text(encoding="utf-8"))


def _runner(code: int = 0, output: str = "") -> bench_suite.Runner:
    return lambda _command: (code, output)


def _args(tmp_path: Path, **overrides: object) -> object:
    values: dict[str, object] = {
        "config": ROOT / "config" / "hardware_bringup.yaml",
        "duration": 60,
        "gate_report": tmp_path / "gate_report.json",
        "live": True,
        "manifest": tmp_path / "bench.json",
        "calibration_record": tmp_path / "transport.json",
        "verified_by": None,
        "bench_values": None,
        "soak": False,
    }
    values.update(overrides)
    return type("Args", (), values)()


def _gate_report(
    tmp_path: Path,
    run_id: str,
    *,
    passed: bool,
    rehearsal: bool = False,
    duration: float = 60.0,
    elapsed: float | None = None,
    artifact_source: str | None = None,
    artifact_path: Path | None = None,
    artifact_sha256: str | None = None,
    measurements: dict | None = None,
    gates: list | None = None,
) -> Path:
    payload: dict[str, object] = {
        "run_id": run_id,
        "overall_pass": passed,
        "rehearsal": rehearsal,
        "duration_s": duration,
        "elapsed_s": elapsed,
    }
    if artifact_source is not None:
        artifact: dict[str, object] = {"source": artifact_source}
        if artifact_path is not None:
            artifact["path"] = str(artifact_path)
        if artifact_sha256 is not None:
            artifact["sha256"] = artifact_sha256
        payload["artifact"] = artifact
    if measurements is not None:
        payload["measurements"] = measurements
    if gates is not None:
        payload["gates"] = gates
    path = tmp_path / "gate_report.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _clean_measurements(*, frames: int = 0, lost_bytes: int = 0, xdf: int = 0) -> dict:
    return {
        "dropped_frames": {
            "value": frames,
            "total": frames,
            "samples_lost": lost_bytes,
            "rejected": 0,
        },
        "xdf_integrity": {"total_dropped": xdf},
    }


def _clean_gates(*, frames: int = 0, xdf: int = 0) -> list:
    return [
        {
            "name": "research_stream_zero_loss",
            "passed": frames == 0,
            "status": "PASS" if frames == 0 else "FAIL",
            "value": frames,
            "required": True,
        },
        {
            "name": "xdf_zero_drop",
            "passed": xdf == 0,
            "status": "PASS" if xdf == 0 else "FAIL",
            "value": xdf,
            "required": True,
        },
    ]


def _manifest(tmp_path: Path) -> Path:
    path = tmp_path / "bench.json"
    path.write_text("{}", encoding="utf-8")
    return path


class TestVerdictComesFromEvidence:
    def test_a_green_exit_code_with_a_red_gate_report_is_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "run-1", passed=False)
        evidence = bench_suite._stream_evidence(
            "T05",
            "60 s without loss",
            type(
                "Args",
                (),
                {
                    "config": ROOT / "config" / "hardware_bringup.yaml",
                    "duration": 60,
                    "gate_report": report,
                    "live": False,
                    "manifest": None,
                    "verified_by": None,
                    "soak": False,
                },
            )(),
            _runner(0, "PHASE 1 ENTRY GATE: FAIL"),
        )
        assert evidence["exit_code"] == 0
        assert evidence["status"] == "FAIL"
        assert evidence["passed"] is False
        assert _latest(tmp_path, "T05")["status"] == "FAIL"

    def test_a_stale_pass_report_cannot_cover_a_failed_command(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old-run", passed=True)
        args = type(
            "Args",
            (),
            {
                "config": ROOT / "config" / "hardware_bringup.yaml",
                "duration": 60,
                "gate_report": report,
                "live": False,
                "manifest": None,
                "verified_by": None,
                "soak": False,
            },
        )()
        bench_suite._stream_evidence("T11", "gate report PASS", args, _runner(2, "crashed"))
        evidence = _latest(tmp_path, "T11")
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["fresh"] is False

    def test_a_rehearsal_report_is_never_live_evidence(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "run-2", passed=True, rehearsal=True)
        args = type(
            "Args",
            (),
            {
                "config": ROOT / "config" / "hardware_bringup.yaml",
                "duration": 60,
                "gate_report": report,
                "live": False,
                "manifest": None,
                "verified_by": None,
                "soak": False,
            },
        )()
        bench_suite._stream_evidence("T12", "six-hour soak", args, _runner(0))
        assert _latest(tmp_path, "T12")["status"] == "FAIL"

    def test_a_live_green_report_is_pass(self, tmp_path: Path) -> None:
        # The report on disk before the command is the previous run; the
        # runner writes a new one with a different run_id.
        report = _gate_report(tmp_path, "previous-run", passed=True)
        manifest = tmp_path / "bench.json"
        manifest.write_text("{}", encoding="utf-8")
        args = type(
            "Args",
            (),
            {
                "config": ROOT / "config" / "hardware_bringup.yaml",
                "duration": 60,
                "gate_report": report,
                "live": True,
                "manifest": manifest,
                "calibration_record": tmp_path / "transport.json",
                "verified_by": None,
                "soak": False,
            },
        )()

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(tmp_path, "new-run", passed=True)
            return 0, ""

        evidence = bench_suite._stream_evidence("T05", "60 s without loss", args, runner)
        assert evidence["status"] == "PASS"
        assert evidence["details"]["live_hardware"] is True

    def test_a_synthetic_green_report_is_not_live_evidence(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "run-synth", passed=True)
        args = type(
            "Args",
            (),
            {
                "config": ROOT / "config" / "hardware_bringup.yaml",
                "duration": 60,
                "gate_report": report,
                "live": False,
                "manifest": None,
                "verified_by": None,
                "soak": False,
            },
        )()
        evidence = bench_suite._stream_evidence("T05", "60 s without loss", args, _runner(0))
        assert evidence["status"] == "FAIL"
        assert "--live-hardware" not in evidence["command"]


class TestTwoPodSyncCommand:
    def test_the_default_config_carries_the_sync_thresholds(self) -> None:
        import yaml

        source = (ROOT / "scripts" / "bench_suite.py").read_text(encoding="utf-8")
        assert 'default=ROOT / "config" / "hardware.yaml"' in source
        sync = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text(encoding="utf-8"))[
            "sync"
        ]
        assert sync["min_acc_correlation"] == 0.7
        assert "acc_correlation_window_s" in sync


class TestSensorPresence:
    def test_without_a_log_the_row_is_fail_even_if_the_dump_succeeds(self, tmp_path: Path) -> None:
        evidence = bench_suite.sensors("COM3", None, _runner(0))
        assert evidence["status"] == "FAIL"
        assert "--log" in evidence["details"]["reason"]

    def test_a_log_missing_an_address_fails(self, tmp_path: Path) -> None:
        log = tmp_path / "boot.log"
        log.write_text(
            "[band-bench] I2C scan: 0x57 answers (MAX30102)\nI2C scan: 0x68 answers (ICM)\n",
            encoding="utf-8",
        )
        evidence = bench_suite.sensors("COM3", log, _runner(0))
        assert evidence["status"] == "FAIL"
        assert "0x40" in evidence["observations"]["missing"]

    def test_all_three_addresses_pass(self, tmp_path: Path) -> None:
        log = tmp_path / "boot.log"
        log.write_text(
            "Sensors initialized (ECG:500Hz, PPG:50Hz, IMU:50Hz) [band-bench]\n"
            "I2C scan: 0x57 answers (MAX30102)\n"
            "i2c_probe: 0x68 answers (ICM-20948)\n"
            "I2C scan: 0x40 answers (INA219)\n",
            encoding="utf-8",
        )
        evidence = bench_suite.sensors("COM3", log, _runner(0))
        assert evidence["status"] == "PASS"
        assert evidence["details"]["expected_imu_addr"] == "0x68"

    def test_the_imu_alternate_address_0x69_passes_with_the_ad0_variant(
        self, tmp_path: Path
    ) -> None:
        log = tmp_path / "boot.log"
        log.write_text(
            "Sensors initialized (ECG:500Hz, PPG:50Hz, IMU:50Hz) [band-bench-ad0]\n"
            "I2C scan: 0x57 answers (MAX30102)\n"
            "i2c_probe: 0x69 answers (ICM-20948, AD0 high)\n"
            "I2C scan: 0x40 answers (INA219)\n",
            encoding="utf-8",
        )
        config = tmp_path / "bringup.yaml"
        config.write_text(
            "bringup:\n  firmware:\n    build_variant: band-bench-ad0\n", encoding="utf-8"
        )
        evidence = bench_suite.sensors("COM3", log, _runner(0), config=config)
        assert evidence["status"] == "PASS"
        assert evidence["details"]["expected_imu_addr"] == "0x69"

    def test_an_ad0_high_band_flashed_with_band_bench_fails(self, tmp_path: Path) -> None:
        log = tmp_path / "boot.log"
        log.write_text(
            "[band-bench] I2C scan: 0x57 answers\n"
            "i2c_probe: 0x69 answers (ICM-20948)\n"
            "I2C scan: 0x40 answers (INA219)\n",
            encoding="utf-8",
        )
        evidence = bench_suite.sensors("COM3", log, _runner(0))
        assert evidence["status"] == "FAIL"
        # The variant matches the config; the *wiring* does not: 0x69 answered
        # while band-bench implies 0x68, so the row must still fail.
        assert evidence["details"]["variant_ok"] is True
        assert evidence["details"]["expected_imu_addr"] == "0x68"
        assert "0x68" in evidence["observations"]["missing"]

    def test_a_log_without_the_flashed_variant_fails(self, tmp_path: Path) -> None:
        log = tmp_path / "boot.log"
        log.write_text(
            "I2C scan: 0x57 answers\nI2C scan: 0x68 answers\nI2C scan: 0x40 answers\n",
            encoding="utf-8",
        )
        evidence = bench_suite.sensors("COM3", log, _runner(0))
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["observed_variant"] is None
        assert evidence["details"]["variant_ok"] is False

    def test_an_address_without_an_answer_does_not_count(self, tmp_path: Path) -> None:
        log = tmp_path / "boot.log"
        log.write_text(
            "[band-bench] 0x57 MAX30102\n0x68 ICM-20948\n0x40 INA219\n", encoding="utf-8"
        )
        evidence = bench_suite.sensors("COM3", log, _runner(0))
        assert evidence["status"] == "FAIL"
        assert set(evidence["observations"]["missing"]) == {"0x57", "0x68", "0x40"}

    def test_a_stale_log_is_not_evidence(self, tmp_path: Path) -> None:
        import os
        import time

        log = tmp_path / "boot.log"
        log.write_text(
            "[band-bench] I2C scan: 0x57 answers\nI2C scan: 0x68 answers\n"
            "I2C scan: 0x40 answers\n",
            encoding="utf-8",
        )
        old = time.time() - 3600
        os.utime(log, (old, old))
        evidence = bench_suite.sensors("COM3", log, _runner(0))
        assert evidence["status"] == "FAIL"
        assert evidence["observations"]["fresh"] is False


class TestManualRowsNeedAuditableEvidence:
    @staticmethod
    def _observations() -> dict[str, object]:
        return {
            "n8r8_marking": "ESP32-S3-WROOM-1 N8R8",
            "n8r8_photo": "evidence/kit/n8r8_marking.jpg",
            "v3v3_gnd_ohms": 120_000.0,
            "meter_id": "DMM-17",
            "battery_voltages_v": [3.9, 4.05],
            "ina219_0x40_source": "T03: 0x40 answers",
        }

    def test_incoming_without_a_verifier_is_fail(self, tmp_path: Path) -> None:
        evidence = bench_suite.incoming(_runner(0), observations=self._observations())
        assert evidence["status"] == "FAIL"
        assert all(row["status"] == "unsigned" for row in evidence["manual_rows"])
        assert "audited" in evidence["claim"]

    def test_incoming_records_the_verifier_and_the_values(self, tmp_path: Path) -> None:
        evidence = bench_suite.incoming(_runner(0), "maintainer", observations=self._observations())
        assert evidence["status"] == "PASS"
        assert evidence["verified_by"] == "maintainer"
        assert all(row["status"] == "attested" for row in evidence["manual_rows"])
        rows = {row["item"]: row for row in evidence["manual_rows"]}
        assert rows["ESP32-S3 N8R8 marking"]["photo"] == "evidence/kit/n8r8_marking.jpg"
        assert rows["3V3/GND not shorted"]["meter_id"] == "DMM-17"
        assert rows["LiPo cells 3.6-4.2 V"]["measured_v"] == [3.9, 4.05]
        assert rows["INA219 0x40 on I2C (T03 path)"]["source"] == "T03: 0x40 answers"

    def test_incoming_without_measurements_is_fail(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SYNAPSE_INCOMING_OBSERVATIONS", str(tmp_path / "absent.json"))
        evidence = bench_suite.incoming(_runner(0), "maintainer")
        assert evidence["status"] == "FAIL"
        assert all(row["status"] == "missing" for row in evidence["manual_rows"])
        assert len(evidence["details"]["not_attested"]) == 4

    def test_incoming_rejects_a_short_and_out_of_range_cells(self, tmp_path: Path) -> None:
        observations = self._observations()
        observations.update({"v3v3_gnd_ohms": 0.4, "battery_voltages_v": [3.3, 4.05]})
        evidence = bench_suite.incoming(_runner(0), "maintainer", observations=observations)
        assert evidence["status"] == "FAIL"
        rows = {row["item"]: row for row in evidence["manual_rows"]}
        assert rows["3V3/GND not shorted"]["measured_ohms"] is None
        assert rows["LiPo cells 3.6-4.2 V"]["measured_v"] is None

    def test_pin_map_is_proved_by_t03_not_hand_attested(self, tmp_path: Path) -> None:
        evidence = bench_suite.incoming(_runner(0), "maintainer", observations=self._observations())
        assert len(evidence["manual_rows"]) == 4
        assert not any("SDA" in row["item"] for row in evidence["manual_rows"])
        assert "T03" in evidence["details"]["pin_map"]

    def test_incoming_reads_the_operator_observations_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "incoming_observations.json"
        path.write_text(json.dumps(self._observations()), encoding="utf-8")
        monkeypatch.setenv("SYNAPSE_INCOMING_OBSERVATIONS", str(path))
        evidence = bench_suite.incoming(_runner(0), "maintainer")
        assert evidence["status"] == "PASS"
        assert evidence["details"]["observations_source"] == str(path)


class TestDisMatchesNvs:
    def test_the_dis_serial_must_match_the_record(self, tmp_path: Path) -> None:
        dump = json.dumps({"serial": "SYN-A1B2C3D4E5F6"})
        evidence = bench_suite.factory(
            "COM3", _runner(0, dump), dis_reader=lambda _address: "SYN-A1B2C3D4E5F6"
        )
        assert evidence["status"] == "PASS"

    def test_a_mismatched_dis_serial_fails(self, tmp_path: Path) -> None:
        dump = json.dumps({"serial": "SYN-A1B2C3D4E5F6"})
        evidence = bench_suite.factory(
            "COM3", _runner(0, dump), dis_reader=lambda _address: "SYN-000000000000"
        )
        assert evidence["status"] == "FAIL"
        assert evidence["observations"]["dis_serial"] == "SYN-000000000000"

    def test_a_zero_serial_in_both_records_fails(self, tmp_path: Path) -> None:
        # A failed eFuse read formats as SYN-000000000000: matching zero
        # strings are NOT an identity and must not pass T02.
        zero = "SYN-000000000000"
        evidence = bench_suite.factory(
            "COM3", _runner(0, json.dumps({"serial": zero})), dis_reader=lambda _address: zero
        )
        assert evidence["status"] == "FAIL"
        assert evidence["observations"]["serial"] == zero

    def test_an_unreadable_dis_fails(self, tmp_path: Path) -> None:
        def broken(_address: str) -> str:
            raise RuntimeError("no adapter")

        dump = json.dumps({"serial": "SYN-A1B2C3D4E5F6"})
        evidence = bench_suite.factory("COM3", _runner(0, dump), dis_reader=broken)
        assert evidence["status"] == "FAIL"
        assert "no adapter" in str(evidence["observations"].get("dis_error"))


class TestReportMustDescribeTheRequestedRun:
    def test_a_report_of_a_different_duration_is_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "run-1", passed=True, duration=30.0)
        evidence = bench_suite._stream_evidence(
            "T05",
            "60 s",
            _args(tmp_path, gate_report=report, manifest=None, live=False),
            _runner(0),
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["duration_ok"] is False

    def test_a_soak_without_labrecorder_is_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "run-1", passed=True, artifact_source="in-memory spool")
        evidence = bench_suite._stream_evidence(
            "T12",
            "six-hour soak",
            _args(tmp_path, gate_report=report, soak=True),
            _runner(0),
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["soak_ok"] is False

    def test_a_soak_recorded_by_labrecorder_is_pass(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, artifact_source="spool")
        manifest = tmp_path / "bench.json"
        manifest.write_text("{}", encoding="utf-8")
        # A real LabRecorder artifact: the file must exist and the report must
        # carry a genuine 64-hex SHA-256 of its bytes.
        artifact = tmp_path / "soak.xdf"
        artifact.write_bytes(b"six hours of XDF")
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=21_600.0,
                elapsed=21_600.0,
                artifact_source="LabRecorderCLI (0.9)",
                artifact_path=artifact,
                artifact_sha256=digest,
            )
            return 0, ""

        evidence = bench_suite._stream_evidence(
            "T12",
            "six-hour soak",
            _args(tmp_path, gate_report=report, soak=True, duration=21_600),
            runner,
        )
        assert evidence["status"] == "PASS"

    def test_a_short_soak_is_fail_even_with_a_labrecorder(self, tmp_path: Path) -> None:
        """A 60 s streaming report must not close the six-hour soak row."""
        report = _gate_report(tmp_path, "old", passed=True)

        def runner(_command: list[str]) -> tuple[int, str]:
            # The requested duration says six hours, but the run ended after a
            # minute: a self-reported `duration_s` alone is not evidence.
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=21_600.0,
                elapsed=60.0,
                artifact_source="LabRecorderCLI (0.9)",
            )
            return 0, ""

        evidence = bench_suite._stream_evidence(
            "T12",
            "six-hour soak",
            _args(tmp_path, gate_report=report, soak=True, duration=21_600),
            runner,
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["soak_duration_ok"] is False


class TestCommandLineFailClosed:
    def test_a_live_report_without_a_manifest_writes_fail_evidence(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert (
            bench_suite.main(["g1-report", "--live", "--calibration-record", "transport.json"])
            == 1
        )
        assert "manifest" in capsys.readouterr().out
        assert "FAIL" in _latest(tmp_path, "T11")["status"]

    def test_bench_values_require_a_verifier(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert (
            bench_suite.main(
                ["g1-report", "--live", "--manifest", "m.json", "--bench-values", "v.json"]
            )
            == 1
        )
        assert "verified-by" in capsys.readouterr().err

    def test_bench_values_are_forwarded_to_the_validator(self, tmp_path: Path) -> None:
        command = bench_suite._validator_command(
            _args(tmp_path, bench_values=tmp_path / "values.json", verified_by="maintainer")
        )
        assert "--bench-values" in command
        assert "--verified-by" in command
        assert "--serial" not in command

    def test_drops_window_defaults_to_a_1800s_live_report(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def capture(args: object, _runner: bench_suite.Runner) -> dict:
            seen["args"] = args
            return {"test_id": "T13", "passed": True, "status": "PASS"}

        monkeypatch.setattr(bench_suite, "_drop_window_evidence", capture)
        assert bench_suite.main(["drops-window", "--live", "--manifest", "m.json"]) == 0
        args = seen["args"]
        assert getattr(args, "duration") == 1800
        assert getattr(args, "live") is True
        assert hasattr(args, "config")
        assert hasattr(args, "gate_report")

    def test_sync_requires_a_long_overlap(self, tmp_path: Path) -> None:
        out = tmp_path / "sync.json"
        config = ROOT / "config" / "hardware.yaml"
        short = {
            "correlated": True,
            "residual_ms": 2.0,
            "overlap_s": 40.0,
        }

        def runner(command: list[str]) -> tuple[int, str]:
            assert "--threshold-ms" in command
            out.write_text(json.dumps(short), encoding="utf-8")
            return 0, ""

        evidence = bench_suite.sync(
            ["a.xdf", "b.xdf"],
            config,
            out,
            runner,  # type: ignore[arg-type]
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["long_enough"] is False
        short["overlap_s"] = 1900.0
        again = bench_suite.sync(
            ["a.xdf", "b.xdf"],
            config,
            out,
            runner,  # type: ignore[arg-type]
        )
        assert again["status"] == "PASS"


class TestThirtyMinuteZeroDropWindow:
    """T13 (M4): a green short report is not a 30-minute zero-drop window."""

    @staticmethod
    def _args(tmp_path: Path, report: Path, duration: int) -> object:
        return _args(
            tmp_path,
            gate_report=report,
            duration=duration,
            live=True,
            manifest=_manifest(tmp_path),
        )

    def test_a_short_green_report_is_fail(self, tmp_path: Path) -> None:
        report = _gate_report(
            tmp_path,
            "old",
            passed=True,
            duration=60,
            elapsed=60,
            measurements=_clean_measurements(),
            gates=_clean_gates(),
        )

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=60,
                elapsed=60,
                measurements=_clean_measurements(),
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 60), runner)
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["duration_long_enough"] is False
        assert _latest(tmp_path, "T13")["status"] == "FAIL"

    def test_dropped_frames_in_a_green_report_are_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, duration=1800, elapsed=1800)

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=1800,
                elapsed=1800,
                measurements=_clean_measurements(frames=2),
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 1800), runner)
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["zero_dropped_frames"] is False

    def test_dropped_bytes_in_a_green_report_are_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, duration=1800, elapsed=1800)

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=1800,
                elapsed=1800,
                measurements=_clean_measurements(lost_bytes=7),
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 1800), runner)
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["zero_dropped_bytes"] is False

    def test_a_rehearsal_report_is_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, duration=1800, elapsed=1800)

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                rehearsal=True,
                duration=1800,
                elapsed=1800,
                measurements=_clean_measurements(),
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 1800), runner)
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["rehearsal"] is True

    def test_a_missing_drop_measurement_on_a_live_run_is_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, duration=1800, elapsed=1800)

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=1800,
                elapsed=1800,
                # No dropped_frames row: green overall verdict, no evidence.
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 1800), runner)
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["zero_dropped_frames"] is False

    def test_a_clean_live_1800s_report_passes(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, duration=1800, elapsed=1800)

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=1800,
                elapsed=1860,
                measurements=_clean_measurements(),
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 1800), runner)
        assert evidence["status"] == "PASS"
        assert evidence["details"]["elapsed_long_enough"] is True
        assert "--live-hardware" in evidence["command"]
        assert _latest(tmp_path, "T13")["status"] == "PASS"

    def test_a_longer_live_window_closes_the_row(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, duration=1800, elapsed=1800)

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=3600,
                elapsed=3660,
                measurements=_clean_measurements(),
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 1800), runner)
        assert evidence["status"] == "PASS"
        assert evidence["details"]["duration_min"] == 1800
        assert evidence["details"]["duration_ok"] is True

    def test_a_report_without_measured_elapsed_is_fail(self, tmp_path: Path) -> None:
        report = _gate_report(tmp_path, "old", passed=True, duration=1800, elapsed=1800)

        def runner(_command: list[str]) -> tuple[int, str]:
            _gate_report(
                tmp_path,
                "fresh",
                passed=True,
                duration=1800,
                elapsed=None,
                measurements=_clean_measurements(),
                gates=_clean_gates(),
            )
            return 0, ""

        evidence = bench_suite._drop_window_evidence(self._args(tmp_path, report, 1800), runner)
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["elapsed_long_enough"] is False


class TestConfigReadbackHarness:
    """T04b (M5): the long-read harness fails closed on every red path."""

    @staticmethod
    def _payload(serial: str = "SYN-A1B2C3D4E5F6", **overrides: object) -> dict:
        payload: dict[str, object] = dict.fromkeys(bench_suite._config_readback_keys(), 1)
        payload["cal_serial"] = serial
        payload["build_variant"] = bench_suite._expected_variant_and_address()[0]
        payload.update(overrides)
        return payload

    @staticmethod
    def _output(payload: dict) -> str:
        body = json.dumps(payload, indent=2, sort_keys=True)
        return f"profile verify: PASS\n{body}\nhost record committed to data/calibration/x.json\n"

    @staticmethod
    def _series(*results: tuple[int, str]) -> bench_suite.Runner:
        pending = iter(results)

        def runner(_command: list[str]) -> tuple[int, str]:
            return next(pending)

        return runner

    def test_the_first_failed_attempt_is_logged_and_the_second_passes(self, tmp_path: Path) -> None:
        payload = self._payload()
        runner = self._series((1, "device profile failed: timeout"), (0, self._output(payload)))
        evidence = bench_suite.config_readback("SYN-A1B2C3D4E5F6", "AA:BB:CC:DD:EE:FF", runner)
        assert evidence["status"] == "PASS"
        log = evidence["details"]["attempts"]
        assert len(log) == 2
        assert "exit code 1" in log[0]["reason"]
        assert log[1]["reason"] == "ok"
        assert evidence["details"]["succeeded_on_attempt"] == 2
        assert _latest(tmp_path, "T04b")["status"] == "PASS"

    def test_truncated_json_fails_after_all_three_attempts(self) -> None:
        truncated = 'profile verify: PASS\n{"cal_serial": "SYN-A1B2C3D4E5F6", "ecg_hz": 250\n'
        evidence = bench_suite.config_readback(
            "SYN-A1B2C3D4E5F6", "AA:BB", lambda _command: (0, truncated)
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["payload_sha256"] is None
        assert all("no complete JSON" in item["reason"] for item in evidence["details"]["attempts"])
        assert "3 attempts failed" in evidence["details"]["failure"]

    def test_a_missing_required_key_fails(self) -> None:
        payload = self._payload()
        payload.pop("ecg_hz")
        evidence = bench_suite.config_readback(
            "SYN-A1B2C3D4E5F6", "AA:BB", _runner(0, self._output(payload))
        )
        assert evidence["status"] == "FAIL"
        assert "ecg_hz" in evidence["details"]["missing_keys"]

    def test_a_zero_serial_fails(self) -> None:
        zero = "SYN-000000000000"
        evidence = bench_suite.config_readback(
            zero, "AA:BB", _runner(0, self._output(self._payload(zero)))
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["serial_valid"] is False

    def test_a_foreign_but_valid_serial_fails(self) -> None:
        requested = "SYN-A1B2C3D4E5F6"
        foreign = "SYN-999999999999"
        evidence = bench_suite.config_readback(
            requested, "AA:BB", _runner(0, self._output(self._payload(foreign)))
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["serial_valid"] is True
        assert evidence["details"]["serial_match"] is False

    def test_a_variant_other_than_the_bringup_selection_fails(self) -> None:
        evidence = bench_suite.config_readback(
            "SYN-A1B2C3D4E5F6",
            "AA:BB",
            _runner(0, self._output(self._payload(build_variant="band-bench-ad0"))),
        )
        assert evidence["status"] == "FAIL"
        assert evidence["details"]["variant_match"] is False
        assert evidence["details"]["expected_variant"] == "band-bench"

    def test_success_records_the_payload_hash_and_three_attempts(self) -> None:
        payload = self._payload()
        raw = json.dumps(payload, indent=2, sort_keys=True)
        runner = self._series(
            (1, "device profile failed: timeout"),
            (1, "device profile failed: timeout"),
            (0, self._output(payload)),
        )
        evidence = bench_suite.config_readback("SYN-A1B2C3D4E5F6", "AA:BB", runner)
        assert evidence["status"] == "PASS"
        details = evidence["details"]
        assert len(details["attempts"]) == 3
        assert details["payload_length"] == len(raw)
        assert details["payload_sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()
        assert set(details["required_keys"]) <= set(details["parsed_keys"])
        assert details["scope"].startswith("harness only")
