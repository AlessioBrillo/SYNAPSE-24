"""MVP-3.5: a board with simulated sensors can be exercised, and can never close a row of G1.

The board is the one that later carries the real kit, so its serial is the same: the serial check
cannot tell a simulated run from a measured one.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import bench_suite, g1_acceptance
from scripts.validate_phase1_entry import (
    Phase1Validator,
    _overall_pass,
    streams_for_variant,
)
from tests import test_bench_suite_truthfulness as truthfulness
from tests import test_validator_clock_gate as clock_gate
from tests.test_acceptance_reachable_mvp3_3 import (
    CONFIG,
    REFERENCE,
    _healthy_kit,
    _run,
    bench,  # noqa: F401 - a fixture
)
from tests.test_kit2_variant import STREAMS
from tests.test_validator_clock_gate import _logger


def _validator(*, soak: bool = False, kind: str = "bench") -> Phase1Validator:
    validator = Phase1Validator(CONFIG, _logger())
    validator.live_hardware = True
    validator.session_kind = kind
    validator.soak = soak
    return validator


def test_the_simulated_band_has_the_streams_and_rates_of_kit2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert streams_for_variant("band-sim", STREAMS) == streams_for_variant("band-kit2", STREAMS)
    kit2 = _validator()._expected_flashed_config()
    monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", "band-sim")
    sim = _validator()._expected_flashed_config()
    assert sim == kit2 | {"build_variant": "band-sim"}


@pytest.mark.parametrize("selected", ["band-sim", "band-kit2"])
@pytest.mark.parametrize("soak", [True, False])
def test_a_simulated_band_fails_every_live_run(
    monkeypatch: pytest.MonkeyPatch, selected: str, soak: bool
) -> None:
    """Also when the PC was told that a real kit is there: the band says what it is."""
    monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", selected)
    validator = _validator(soak=soak)
    validator.device_config_readback = {"build_variant": "band-sim"}
    gates = validator._sensors_are_real_gate()
    assert [(g.name, g.status, g.required) for g in gates] == [("sensors_are_real", "FAIL", True)]
    assert not _overall_pass([validator._gate("xdf_zero_drop", True, 0, 0, ""), *gates])


def test_a_silent_band_is_judged_by_the_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", "band-sim")
    assert _validator()._sensors_are_real_gate()


def test_a_real_kit_has_no_such_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SYNAPSE_BUILD_VARIANT", raising=False)
    validator = _validator()
    validator.device_config_readback = {"build_variant": "band-kit2"}
    assert validator._sensors_are_real_gate() == []


def test_no_row_is_closed_by_a_simulated_run(
    bench: dict[str, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Everything else green, the strap's figure included: T06 and T07 judge their own gates."""

    def simulated(command: list[str]) -> tuple[int, str]:
        _healthy_kit(command)
        path = Path(command[command.index("--gate-report") + 1])
        report = json.loads(path.read_text())
        validator = _validator()
        validator.device_config_readback = {"build_variant": "band-sim"}
        report["gates"] += [vars(g) for g in validator._sensors_are_real_gate()]
        path.write_text(json.dumps(report))
        return 0, ""  # even if the verdict and the exit code were wrong

    monkeypatch.setattr(bench_suite, "_subprocess_runner", simulated)
    for command in ("stream", "g1-report", "drops-window"):
        assert _run(bench, command, "bench") == 1, command
    assert _run(bench, "heart-rate", "human", *REFERENCE) == 1
    assert _run(bench, "soak", "bench", "--duration", "21600") == 1
    written = [json.loads(p.read_text()) for p in bench["evidence"].glob("T*.json")]
    passed = {row["test_id"] for row in written if row["passed"]}
    assert passed == {"T01", "T02", "T03", "T04b", "T09"}  # the fixture's own rows


@pytest.mark.parametrize(("variant", "passes"), [("band-kit2", True), ("band-sim", False)])
@pytest.mark.parametrize("override", [True, False])
def test_the_readback_of_a_simulated_band_is_not_t04b(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, variant: str, passes: bool, override: bool
) -> None:
    monkeypatch.setattr(bench_suite, "EVIDENCE", tmp_path)
    monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", variant)
    harness = truthfulness.TestConfigReadbackHarness
    payload = harness._payload(build_variant=variant)
    evidence = bench_suite.config_readback(
        payload["cal_serial"],
        "AA:BB",
        lambda _command: (0, harness._output(payload)),
        expected_variant=variant if override else None,
    )
    assert evidence["details"]["variant_match"] is True
    assert evidence["passed"] is passes


def test_g1_names_the_simulation(
    bench: dict[str, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", "band-sim")
    result = g1_acceptance.evaluate(bench["evidence"], bench["soak"], CONFIG)
    assert result["verdict"] == "FAIL"
    assert any("simulated" in f["reason"] for f in result["failures"])


def test_a_healthy_board_alone_shows_only_the_reds_of_the_guide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FIRST_HARDWARE_DAY.md 2c lists them: any other red is a real defect."""
    monkeypatch.setenv("SYNAPSE_BUILD_VARIANT", "band-sim")
    clock_gate.LSL_NOW[0] = 1_000.0
    pod = clock_gate.SyntheticPodTransport(duration_s=2.0)  # no POWER stream: no INA219
    validator = Phase1Validator(CONFIG, _logger(), transport=pod)
    clock_gate._drive(validator, pod)
    validator.live_hardware, validator.session_kind = True, "bench"
    validator._duration_s = 2.0
    validator.device_config_readback = validator._expected_flashed_config()
    report = clock_gate._gates(validator)
    assert report.overall_pass is False
    assert {g.name for g in report.gates if g.required and not g.passed} == {
        "sensors_are_real",
        "power_telemetry_measured",
        "measured_power_in_kit_envelope",
    }
