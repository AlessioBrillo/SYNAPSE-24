"""MVP-2.14: harden the first real band's identity, image and gate truth.

A zeroed eFuse MAC used to format as a valid SYN- serial; a stale build image
could be flashed without proof; and a failing PPG RMSSD could make a human gate
look blocked forever. These tests pin the fail-closed behaviour instead.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import check_contract as cc  # noqa: E402

import scripts.build_and_flash_firmware as flasher  # noqa: E402
from scripts.calibration_record import (  # noqa: E402
    canonical_record,
    record_digest,
    serial_is_valid,
    transport_bundle,
    verify_transport,
)
from scripts.validate_phase1_entry import (  # noqa: E402
    VARIANT_IMU_ADDR,
    Phase1ValidationReport,
    Phase1Validator,
    _overall_pass,
)
from tests.test_device_onboarding_truth import CONFIG, _logger  # noqa: E402


class _SerialClient:
    """Minimal DIS characteristic reader."""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    async def read_gatt_char(self, _uuid: str) -> bytes:
        return self.raw


def _live_validator(raw: bytes) -> Phase1Validator:
    validator = Phase1Validator(CONFIG, _logger())
    validator.live_hardware = True
    # An explicit BLE address skips serial matching during discovery: the DIS
    # read is then the only proof of which band produced the recording.
    validator.config["bringup"]["ble"]["serial"] = ""
    validator.client = _SerialClient(raw)  # type: ignore[assignment]
    return validator


def test_zero_and_malformed_serials_are_not_device_identities() -> None:
    assert serial_is_valid("SYN-A1B2C3D4E5F6")
    for bad in ("", "SYN-000000000000", "SYN-ABCDEF", "000000000000", "SYN-A1B2C3D4E5G6"):
        assert not serial_is_valid(bad)

    record = canonical_record({"serial": "SYN-000000000000", "ecg_gain_x100": 110000})
    with pytest.raises(ValueError, match="not a device serial"):
        transport_bundle("SYN-000000000000", record)

    # A hand-crafted hash-correct bundle must be refused too: hashing a
    # placeholder does not turn it into a band identity.
    zero_bundle = {
        "serial": "SYN-000000000000",
        "sha256": record_digest(record),
        "record": record,
    }
    with pytest.raises(ValueError, match="no valid device serial"):
        verify_transport(zero_bundle)


@pytest.mark.parametrize("raw", [b"", b"\x00\x00", b"SYN-000000000000", b"garbage"])
def test_an_empty_or_zero_dis_serial_fails_closed(raw: bytes) -> None:
    validator = _live_validator(raw)
    with pytest.raises(RuntimeError, match="DIS serial"):
        asyncio.run(validator._read_device_serial())
    assert validator.device_serial is None


def test_the_read_dis_serial_becomes_the_source_id_with_an_explicit_address() -> None:
    # No manifest serial hint: discovery could not match a serial, so the DIS
    # read is the only value allowed to reach LSL source_id.
    validator = _live_validator(b"SYN-A1B2C3D4E5F6")
    asyncio.run(validator._read_device_serial())
    assert validator.device_serial == "SYN-A1B2C3D4E5F6"
    assert validator._lsl_serial() == "SYN-A1B2C3D4E5F6"


def test_a_conflicting_manifest_serial_cannot_override_the_read_dis() -> None:
    validator = _live_validator(b"SYN-A1B2C3D4E5F6")
    validator.config["bringup"]["ble"]["serial"] = "SYN-111111111111"
    with pytest.raises(RuntimeError, match="refusing to bind consent"):
        asyncio.run(validator._read_device_serial())
    assert validator.device_serial is None


def test_a_malformed_manifest_serial_is_not_a_source_id_fallback() -> None:
    validator = _live_validator(b"")
    validator.config["bringup"]["ble"]["serial"] = "SYN-000000000000"
    with pytest.raises(RuntimeError, match="not a device serial"):
        validator._lsl_serial()


def test_rmssd_failure_is_visible_but_investigational() -> None:
    validator = Phase1Validator(CONFIG, _logger())
    validator.live_hardware = True
    assert "rmssd_accuracy" in validator._investigational_gates()
    assert "rmssd_accuracy" not in validator._required_gates()
    assert "hr_accuracy" in validator._required_gates()

    rmssd = validator._gate(
        "rmssd_accuracy", False, 27.0, "MAE < 5 ms", "BIDMC 02 PPG RMSSD is ~5x ECG"
    )
    assert rmssd.investigational is True
    assert rmssd.required is False
    assert rmssd.status == "FAIL"  # never promoted to PASS
    assert rmssd.passed is False

    hr = validator._gate("hr_accuracy", True, 0.5, "MAE <= 2 bpm", "manual pulse count")
    assert _overall_pass([hr, rmssd]) is True  # a known limit does not block G1
    assert [g for g in (hr, rmssd) if g.name == "rmssd_accuracy"][0].status == "FAIL"

    # A required gate still blocks: investigational does not mean "always green".
    hr_fail = validator._gate("hr_accuracy", False, 9.0, "MAE <= 2 bpm", "manual pulse count")
    rmssd_pass = validator._gate("rmssd_accuracy", True, 1.0, "MAE < 5 ms", "reference")
    assert _overall_pass([hr_fail, rmssd_pass]) is False

    report = Phase1ValidationReport(
        run_id="rmssd-probe",
        timestamp="2026-01-01T00:00:00Z",
        config_path="config/hardware_bringup.yaml",
        duration_s=60.0,
        gates=[hr, rmssd],
        overall_pass=_overall_pass([hr, rmssd]),
        sample_counts={},
        transitions=[],
        xdf_proof={},
        tier0_sync_status={},
        tier1_sync_status={},
        power_budget={},
    )
    gate_report = validator._build_gate_report(report)
    row = next(g for g in gate_report["gates"] if g["name"] == "rmssd_accuracy")
    assert row["investigational"] is True
    assert row["status"] == "FAIL"
    assert row["value"] == 27.0  # measured MAE stays visible
    assert gate_report["investigational_gates"] == ["rmssd_accuracy"]


def test_the_hardware_manifest_does_not_duplicate_the_flashed_image() -> None:
    hw = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text(encoding="utf-8"))
    bring = yaml.safe_load((ROOT / "config" / "hardware_bringup.yaml").read_text(encoding="utf-8"))
    assert all("build_variant" not in pod for pod in hw["pods"])
    # One selector, defaulting to the Kit 2.0 image; SYNAPSE_BUILD_VARIANT picks the old kit (MVP-3.1).
    assert bring["bringup"]["firmware"]["build_variant"] == "${SYNAPSE_BUILD_VARIANT:-band-kit2}"


def test_ad0_variant_logic_is_still_wired_to_the_bringup_config() -> None:
    assert VARIANT_IMU_ADDR["band-bench"] == 0x68
    assert VARIANT_IMU_ADDR["band-bench-ad0"] == 0x69
    assert VARIANT_IMU_ADDR["band-full+RR"] == 0x68


def test_every_ci_built_variant_is_flashable() -> None:
    report = cc.Report()
    cc.check_ci_variants_are_flashable(report)
    assert not report.failures, "; ".join(report.failures)
    assert flasher.FirmwareBuilder.VARIANT_DEFAULTS["band-full+RR"] == [
        "sdkconfig.defaults",
        "sdkconfig.rr",
    ]


def test_a_ci_variant_without_a_flashable_profile_fails() -> None:
    commands = (
        "idf.py build",
        'SDKCONFIG_DEFAULTS="sdkconfig.mystery;sdkconfig.defaults" idf.py build',
    )
    report = cc.Report()
    cc.check_ci_variants_are_flashable(report, commands)
    assert any("no flashable --variant" in failure for failure in report.failures)


def test_contract_checker_rejects_a_duplicate_build_variant() -> None:
    hw = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text(encoding="utf-8"))
    bring = yaml.safe_load((ROOT / "config" / "hardware_bringup.yaml").read_text(encoding="utf-8"))
    hw["pods"][0]["build_variant"] = "band-core"
    report = cc.Report()
    cc.check_bringup_truth(hw, bring, report)
    assert any("must not restate build_variant" in f for f in report.failures)


def _builder_with_image(
    tmp_path: Path, *, variant: str | None = "band-bench", image: bytes = b"firmware image"
) -> flasher.FirmwareBuilder:
    firmware_dir = tmp_path / "firmware"
    build_dir = firmware_dir / "build"
    build_dir.mkdir(parents=True)
    (build_dir / "synapse-band.bin").write_bytes(image)
    if variant is not None:
        metadata = {
            "variant": variant,
            "sha256": hashlib.sha256(image).hexdigest(),
        }
        (build_dir / "firmware_metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    return flasher.FirmwareBuilder(firmware_dir, build_dir=build_dir, build_variant="band-bench")


def _record_flash_calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> SimpleNamespace:
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(flasher.subprocess, "run", fake_run)
    return calls


def test_flash_accepts_an_image_whose_metadata_proves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_flash_calls(monkeypatch)
    builder = _builder_with_image(tmp_path)
    assert builder.flash("COM3", verify=False) is True
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("variant", "corrupt"),
    [("band-full", False), ("band-bench", True), (None, False)],
)
def test_flash_refuses_a_wrong_stale_or_unproven_image(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str | None,
    corrupt: bool,
) -> None:
    calls = _record_flash_calls(monkeypatch)
    builder = _builder_with_image(tmp_path, variant=variant)
    if corrupt:
        metadata_path = builder.metadata_path
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["sha256"] = "0" * 64
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    assert builder.flash("COM3", verify=False) is False
    assert calls == []  # no idf.py flash was ever invoked
