"""Fail-closed acceptance rules in scripts/validate_phase1_entry.py (MVP-2.17).

These pin the four validator changes that could otherwise turn the first bench
day into a false green: an impossible dry-run/live combination, a power row
resting on a single frame, hard-coded T0/T1 budgets, and hand-measured rows
that were not checked for being finite, in-range numbers. No hardware, no BLE
adapter and no liblsl stream is needed: the helpers and a constructed validator
are driven directly from the committed contract.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from argparse import Namespace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.validate_phase1_entry import (  # noqa: E402
    MIN_POWER_FRAMES,
    Phase1Validator,
    expected_build_variant,
    main_async,
    merge_bench_values,
)

CONFIG = ROOT / "config" / "hardware_bringup.yaml"


def _validator(name: str) -> Phase1Validator:
    return Phase1Validator(CONFIG, logging.getLogger(name))


def _report_with(measurements: dict[str, float], verified_by: str | None = "operator") -> dict:
    return {
        "measurements": {name: {"value": 0.0, "source": "decoder"} for name in measurements},
        "verified_by": verified_by,
    }


class TestHandMeasuredRows:
    """Only finite, in-range numbers may become G1 bench evidence."""

    def test_finite_in_range_values_are_accepted(self, tmp_path: Path) -> None:
        path = tmp_path / "bench.json"
        path.write_text(
            json.dumps({"idle_current_ma": 83.2, "tier0_avg_current_ma": 141.5}),
            encoding="utf-8",
        )
        report = _report_with({"idle_current_ma": 0.0, "tier0_avg_current_ma": 0.0})
        merged = merge_bench_values(report, path)
        assert merged["measurements"]["idle_current_ma"]["value"] == 83.2
        assert merged["measurements"]["tier0_avg_current_ma"]["value"] == 141.5
        assert merged["measurements"]["idle_current_ma"]["source"] == "bench"
        assert merged["measurements"]["idle_current_ma"]["verified_by"] == "operator"

    @pytest.mark.parametrize(
        "bad", ["83.2", True, float("nan"), float("inf"), float("-inf"), -5.0, 5000.0]
    )
    def test_bad_values_are_refused(self, tmp_path: Path, bad: object) -> None:
        path = tmp_path / "bench.json"
        path.write_text(json.dumps({"idle_current_ma": bad}), encoding="utf-8")
        with pytest.raises((ValueError, TypeError), match="bench value"):
            merge_bench_values(_report_with({"idle_current_ma": 0.0}), path)

    def test_unverified_hand_values_are_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "bench.json"
        path.write_text(json.dumps({"idle_current_ma": 83.2}), encoding="utf-8")
        with pytest.raises(ValueError, match="verified-by"):
            merge_bench_values(_report_with({"idle_current_ma": 0.0}, verified_by=None), path)


class TestContractBudgets:
    """Sync budgets and the build variant come from the contract, not literals."""

    def test_sync_thresholds_read_the_contract(self) -> None:
        t0_ms, t1_ms = _validator("test-sync-contract")._sync_thresholds()
        assert t0_ms == 10.0
        assert t1_ms == 1.0

    def test_an_absent_build_variant_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="build_variant"):
            expected_build_variant({"firmware": {}})

    def test_the_build_variant_is_read_from_the_bringup_config(self) -> None:
        import yaml

        bring = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["bringup"]
        assert bring["firmware"]["build_variant"] == "${SYNAPSE_BUILD_VARIANT:-band-bench}"
        assert expected_build_variant(bring) == "band-bench"

    def test_an_ad0_high_band_is_selected_by_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import yaml

        bring = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["bringup"]
        monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", "band-bench-ad0")
        assert expected_build_variant(bring) == "band-bench-ad0"


class TestPowerGates:
    """A mean needs a measured frame count, not a single POWER sample."""

    @staticmethod
    def _stats(*, n_samples: int, model_frames: int = 0, mean: float = 100.0) -> dict:
        return {
            "n_samples": n_samples,
            "model_frames": model_frames,
            "power_mw": {"mean": mean},
        }

    def test_a_single_frame_is_not_a_measurement(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator("test-power-single")
        monkeypatch.setattr(validator, "_power_stream_stats", lambda: self._stats(n_samples=1))
        validator.live_hardware = True
        assert validator._power_gate().passed is False

    def test_enough_measured_frames_pass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator("test-power-enough")
        monkeypatch.setattr(
            validator,
            "_power_stream_stats",
            lambda: self._stats(n_samples=MIN_POWER_FRAMES),
        )
        validator.live_hardware = True
        assert validator._power_gate().passed is True

    def test_tier_model_frames_never_pass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator("test-power-model")
        monkeypatch.setattr(
            validator,
            "_power_stream_stats",
            lambda: self._stats(n_samples=100, model_frames=100),
        )
        validator.live_hardware = True
        assert validator._power_gate().passed is False

    def test_the_envelope_needs_enough_frames(self, monkeypatch: pytest.MonkeyPatch) -> None:
        validator = _validator("test-power-envelope")
        monkeypatch.setattr(validator, "_power_stream_stats", lambda: self._stats(n_samples=2))
        validator.live_hardware = True
        assert validator._kit_power_envelope_gate().passed is False


class TestImpossibleModes:
    """A dry-run can never be presented as a live-hardware run."""

    def test_dry_run_plus_live_is_refused(self, tmp_path: Path) -> None:
        args = Namespace(
            verbose=False,
            gate_report=tmp_path / "gate_report.json",
            config=str(CONFIG),
            dry_run=True,
            live_hardware=True,
            soak=False,
            soak_rehearsal=False,
        )
        # `reject` records the failed attempt and returns 2 (an error), never 0.
        assert asyncio.run(main_async(args)) == 2
