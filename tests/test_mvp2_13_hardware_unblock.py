"""MVP-2.13: the first real band must not be rejected by its own gate chain.

These tests pin the hardware-unblock decisions taken after the MVP-2.12 audit:
the bringup config (not a guessed manifest value) selects the IMU address,
consent is bound to the connected band, the manufacturing record travels with
the unit, and data recovery never treats a partial sidecar as evidence.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.calibration_record import (  # noqa: E402
    canonical_record,
    record_digest,
    transport_bundle,
    verify_transport,
)
from scripts.validate_phase1_entry import (  # noqa: E402
    Phase1Validator,
    expected_build_variant,
    expected_imu_address,
)
from tests.test_device_onboarding_truth import CONFIG, _logger  # noqa: E402


def _bringup() -> dict:
    return yaml.safe_load((ROOT / "config" / "hardware_bringup.yaml").read_text(encoding="utf-8"))


def _hardware_imu() -> dict:
    hardware = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text(encoding="utf-8"))
    pod = next(p for p in hardware["pods"] if p.get("status") == "active" and p.get("is_hub"))
    return pod["metadata"]["imu_config"]


def test_imu_address_follows_the_configured_build_variant() -> None:
    bring = _bringup()["bringup"]
    imu = _hardware_imu()
    assert expected_build_variant(bring) == "band-bench"
    assert expected_imu_address(bring, imu) == 0x68
    bring["firmware"]["build_variant"] = "band-bench-ad0"
    assert expected_imu_address(bring, imu) == 0x69


def test_unknown_bringup_variant_is_refused() -> None:
    bring = _bringup()["bringup"]
    bring["firmware"]["build_variant"] = "band-experimental"
    with pytest.raises(ValueError, match="unsupported build variant"):
        expected_imu_address(bring, _hardware_imu())


def test_t04_expects_the_variant_address_and_name() -> None:
    validator = Phase1Validator(CONFIG, _logger())
    validator.config["bringup"]["firmware"]["build_variant"] = "band-bench-ad0"
    expected = validator._expected_flashed_config()
    assert expected["build_variant"] == "band-bench-ad0"
    assert expected["imu_addr"] == 0x69


def test_manifest_serial_is_bound_before_any_recording() -> None:
    class _Client:
        def __init__(self, serial: str) -> None:
            self.serial = serial

        async def read_gatt_char(self, _uuid: str) -> bytes:
            return self.serial.encode("ascii")

    validator = Phase1Validator(CONFIG, _logger())
    validator.client = _Client("SYN-AAAABBBBCCCC")  # type: ignore[assignment]
    validator.session_device_serial = "SYN-DDDDEEEEFFFF"
    with pytest.raises(RuntimeError, match="refusing to bind consent"):
        asyncio.run(validator._read_device_serial())

    validator.session_device_serial = "SYN-AAAABBBBCCCC"
    asyncio.run(validator._read_device_serial())
    assert validator.device_serial == "SYN-AAAABBBBCCCC"


def test_calibration_transport_is_hash_bound_and_serial_bound() -> None:
    record = canonical_record(
        {"serial": "SYN-A1B2C3D4E5F6", "ecg_gain_x100": 110000, "battery_mah": 1000}
    )
    bundle = transport_bundle("SYN-A1B2C3D4E5F6", record)
    assert bundle["sha256"] == record_digest(record)
    assert verify_transport(bundle, "SYN-A1B2C3D4E5F6") == record
    with pytest.raises(ValueError, match="hash mismatch"):
        verify_transport({**bundle, "record": {**record, "battery_mah": 2000}})
    with pytest.raises(ValueError, match="expected SYN"):
        verify_transport(bundle, "SYN-000000000000")


def test_phone_pull_recovers_a_raw_only_consent_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import check_phone_capture as capture

    activity = "session-raw-only"
    listing = f"{activity}.synapse-raw.bin\n"

    def fake_adb(*args: str) -> bytes:
        if args[0] == "shell":
            return listing.encode()
        suffix = args[1].rsplit("/", 1)[-1]
        if suffix.endswith(".synapse.bin"):
            raise subprocess.CalledProcessError(1, args)
        return b"raw-sidecar"

    monkeypatch.setattr(capture, "_adb", fake_adb)
    assert capture.newest_activity(listing) == activity
    written = capture.pull(tmp_path)
    assert [p.name for p in written] == [f"{activity}.synapse-raw.bin"]


def test_worker_refuses_a_job_without_a_real_digest(tmp_path: Path) -> None:
    from tests.test_worker_jobs import write_dev_data_fit
    from worker.hrv_worker import dispatch
    from worker.job_contract import Job, JobType

    fit = tmp_path / "stress.fit"
    write_dev_data_fit(fit, [{"timestamp": i, "dev": {0: 0}} for i in range(4)])
    no_hash = Job(
        job_id="j-no-hash",
        computation_type=JobType.STRESS_DAILY,
        algorithm_version="v",
        file_ref=str(fit),
        file_sha256="",
    )
    refused = json.loads(dispatch(no_hash.to_json(), fit))
    assert refused["ok"] is False
    assert "file_sha256 is required" in refused["error"]

    bypass = Job(
        job_id="j-test",
        computation_type=JobType.STRESS_DAILY,
        algorithm_version="v",
        file_ref=str(fit),
        file_sha256="x",
    )
    with_bypass = json.loads(dispatch(bypass.to_json(), fit, allow_unverified_hash=True))
    assert with_bypass["ok"] is True  # the explicit test-only bypass is honoured
    # The same bypass in the job JSON is ignored: it must be a dispatch argument.
    forged = bypass.to_json()[:-1] + ',"allow_unverified_hash":true}'
    refused_by_json = json.loads(dispatch(forged, fit))
    assert "file_sha256 is required" in refused_by_json["error"]


def test_preflight_does_not_skip_a_test_failure_that_mentions_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import preflight

    monkeypatch.setattr(
        preflight, "run_cmd", lambda *_args, **_kwargs: (1, "fixture not found", "")
    )
    result = preflight.check_integration_tests(ROOT)
    assert result.status is preflight.CheckStatus.FAIL


def test_a_corrupt_calibration_bundle_aborts_instead_of_using_nominals(
    tmp_path: Path,
) -> None:
    from scripts.calibration_record import canonical_record, transport_bundle

    serial = "SYN-A1B2C3D4E5F6"
    record = canonical_record({"serial": serial, "ecg_gain_x100": 110000})
    bundle = transport_bundle(serial, record)
    bundle["record"] = {**record, "ecg_gain_x100": 60000}  # tampered after export
    path = tmp_path / "tampered.transport.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    validator = Phase1Validator(CONFIG, _logger())
    validator.device_serial = serial
    validator.calibration_transport = path
    with pytest.raises(ValueError, match="hash mismatch"):
        validator._expected_flashed_config()


def test_a_missing_build_variant_is_a_configuration_error() -> None:
    bring = _bringup()["bringup"]
    del bring["firmware"]["build_variant"]
    with pytest.raises(ValueError, match="build_variant is required"):
        expected_imu_address(bring, _hardware_imu())


def test_export_refuses_placeholder_serial_without_a_bonded_band(tmp_path: Path) -> None:
    from synapse24.export import ExportError, export_session_fit
    from tests.test_export import LSL_T0, _write_ecg_xdf

    xdf = tmp_path / "unbound.xdf"
    _write_ecg_xdf(xdf, LSL_T0, source_id="synapse24_ecg_t0_synthetic")
    with pytest.raises(ExportError, match="no device serial"):
        export_session_fit(xdf, tmp_path / "unbound.fit")

    zero = tmp_path / "zero.xdf"
    _write_ecg_xdf(zero, LSL_T0, source_id="synapse_ecg_t0_SYN-000000000000")
    with pytest.raises(ExportError, match="no device serial"):
        export_session_fit(zero, tmp_path / "zero.fit")
