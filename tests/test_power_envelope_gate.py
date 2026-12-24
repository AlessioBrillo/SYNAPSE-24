"""The kit's 150-600 mW acceptance band must be an executable gate.

A measured POWER stream is not enough if nobody says what "acceptable" means.
The envelope lives in config/hardware.yaml, the gate names in both live and
bench required-gate profiles, and the validator judges the mean of this
recording's INA219 power against those bounds. A synthetic run is N/A, never a
free pass.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import check_contract as cc  # noqa: E402

from scripts.validate_phase1_entry import Phase1Validator  # noqa: E402
from tests.test_validator_clock_gate import (  # noqa: E402
    CONFIG,
    SyntheticPodTransport,
    _logger,
)


def _validator() -> Phase1Validator:
    return Phase1Validator(
        CONFIG,
        _logger(),
        transport=SyntheticPodTransport(duration_s=1.0),
    )


def _configs() -> tuple[dict, dict]:
    hw = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text(encoding="utf-8"))
    bring = yaml.safe_load((ROOT / "config" / "hardware_bringup.yaml").read_text(encoding="utf-8"))
    return hw, bring


class TestEnvelopeGate:
    """The gate judges a measured mean, and refuses to invent one."""

    @staticmethod
    def _power(validator: Phase1Validator, monkeypatch: pytest.MonkeyPatch, mean: float | None):
        stats = {} if mean is None else {"power_mw": {"mean": mean}}
        monkeypatch.setattr(validator, "_power_stream_stats", lambda: stats)

    def test_inside_bounds_passes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator()
        validator.live_hardware = True
        self._power(validator, monkeypatch, 425.0)
        gate = validator._kit_power_envelope_gate()
        assert gate.status == "PASS"
        assert gate.required is True
        assert gate.value == 425.0
        assert "150" in str(gate.threshold)
        assert "600" in str(gate.threshold)
        assert "425" in gate.details

    @pytest.mark.parametrize("mean", [149.9, 600.1])
    def test_outside_bounds_fails(self, monkeypatch: pytest.MonkeyPatch, mean: float) -> None:
        validator = _validator()
        validator.live_hardware = True
        self._power(validator, monkeypatch, mean)
        gate = validator._kit_power_envelope_gate()
        assert gate.status == "FAIL"
        assert gate.required is True

    def test_synthetic_run_is_na_not_a_pass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator()
        self._power(validator, monkeypatch, 425.0)
        gate = validator._kit_power_envelope_gate()
        assert gate.status == "N/A"
        assert gate.passed is False
        assert gate.required is False

    def test_live_run_without_a_measurement_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator()
        validator.live_hardware = True
        self._power(validator, monkeypatch, None)
        gate = validator._kit_power_envelope_gate()
        assert gate.status == "FAIL"
        assert gate.value == "missing"

    def test_gate_is_part_of_the_live_evaluation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator()
        validator.live_hardware = True
        self._power(validator, monkeypatch, None)
        gates = {g.name: g for g in validator._evaluate_gates({}, {}, {}, {})}
        assert gates["measured_power_in_kit_envelope"].status == "FAIL"

    def test_the_bounds_come_from_config_not_a_second_literal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        validator = _validator()
        validator.live_hardware = True
        validator.config["bringup"]["power_budget"]["kit_envelope_mw"] = {
            "min": 200,
            "max": 300,
        }
        self._power(validator, monkeypatch, 425.0)
        gate = validator._kit_power_envelope_gate()
        assert gate.status == "FAIL"
        assert "200" in str(gate.threshold)
        assert "300" in str(gate.threshold)


class TestConfigEnforcesTheNames:
    """The contract pins both the envelope and the gate names that use it."""

    def test_committed_configs_pass_the_contract(self) -> None:
        hw, bring = _configs()
        report = cc.Report()
        cc.check_bringup_truth(hw, bring, report)
        assert report.failures == [], report.failures

    def test_missing_or_inverted_envelope_fails(self) -> None:
        hw, bring = _configs()
        del hw["power_budget"]["kit_envelope_mw"]["min"]
        report = cc.Report()
        cc.check_bringup_truth(hw, bring, report)
        assert any("kit_envelope_mw" in failure for failure in report.failures)

        hw, bring = _configs()
        hw["power_budget"]["kit_envelope_mw"] = {"min": 600, "max": 150}
        report = cc.Report()
        cc.check_bringup_truth(hw, bring, report)
        assert any("kit_envelope_mw" in failure for failure in report.failures)

    @pytest.mark.parametrize("profile", ["live", "bench", "soak"])
    def test_every_live_profile_requires_the_gate(self, profile: str) -> None:
        hw, bring = _configs()
        gates = bring["bringup"]["validation"]["required_gates"][profile]
        gates.remove("measured_power_in_kit_envelope")
        report = cc.Report()
        cc.check_bringup_truth(hw, bring, report)
        assert any("measured_power_in_kit_envelope" in f for f in report.failures)
