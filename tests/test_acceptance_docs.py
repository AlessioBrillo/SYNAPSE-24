"""Acceptance docs must not present the investigational T08 RMSSD gate as blocking."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

ACCEPTANCE_DOCS = (
    "docs/testing/G1_TEST_MATRIX.md",
    "docs/onboarding/TESTER_PLAYBOOK.md",
    "docs/hardware/PROCUREMENT.md",
    "docs/hardware/FIRST_HARDWARE_DAY.md",
    "docs/hardware/BRINGUP_SOP.md",
)

BLOCKING_T08 = re.compile(r"(?:MAE|Errore medio)\s*<\s*5\s*ms", re.IGNORECASE)
NON_BLOCKING = re.compile(r"(?:does \*\*NOT\*\* block|non blocca) G1", re.IGNORECASE)


def _read(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


@pytest.mark.parametrize("relative_path", ACCEPTANCE_DOCS)
def test_t08_is_investigational_not_blocking(relative_path: str) -> None:
    text = _read(relative_path)
    assert not BLOCKING_T08.search(text), f"{relative_path}: T08 is still a blocking threshold"
    assert "5 ms" in text, f"{relative_path}: the 5 ms threshold disappeared"
    assert "investigat" in text.lower(), f"{relative_path}: T08 is not marked investigational"
    assert NON_BLOCKING.search(text), f"{relative_path}: T08 FAIL is not marked non-blocking"
    assert "hr_accuracy" in text, f"{relative_path}: hr_accuracy is no longer required"


def test_bringup_sop_ble_and_noise_formula() -> None:
    text = _read("docs/hardware/BRINGUP_SOP.md")
    lowered = text.lower()
    assert "six notify" in lowered
    assert "enable notifications on the ones you want" not in lowered
    assert "SYNC is READ/WRITE" in text
    assert "std × nominal 1100 / configured gain" not in text
    assert "true_noise_uv == std_uv" in text


def test_pre_acquisto_budget_matches_procurement() -> None:
    source = _read("tools/pre_acquisto_gate.py")
    assert "~EUR 190" in source
    assert "~EUR 140" not in source


def test_t09_uses_the_executable_ina219_command() -> None:
    matrix = _read("docs/testing/G1_TEST_MATRIX.md")
    playbook = _read("docs/onboarding/TESTER_PLAYBOOK.md")
    sop = _read("docs/hardware/BRINGUP_SOP.md")
    assert "g1_measure.py ina219" in matrix
    assert "g1_measure.py ina219" in playbook
    assert "1000 × V / R" in sop
    assert "has **no INA219 subcommand**" not in matrix


def test_operational_notes_match_the_code() -> None:
    playbook = _read("docs/onboarding/TESTER_PLAYBOOK.md")
    matrix = _read("docs/testing/G1_TEST_MATRIX.md")
    suite = _read("scripts/bench_suite.py")
    assert "example > profilo.json" in playbook
    assert "does not create" not in playbook
    assert "five kit rows" not in suite
    assert "four kit rows" in suite
    # factory_calibrate.py refuses an over-long --fw instead of truncating it.
    assert "rifiuta un valore più lungo" in playbook
    assert "invece di troncarlo" in playbook
    assert "exits 0 on PASS, 1 on FAIL" in matrix


def test_every_executable_acceptance_id_is_documented() -> None:
    """T13 and T04b ship in the harness: the tester must be able to run them."""
    matrix = _read("docs/testing/G1_TEST_MATRIX.md")
    playbook = _read("docs/onboarding/TESTER_PLAYBOOK.md")
    ids = (*(f"T{index:02d}" for index in range(1, 14)), "T04b")
    for document, text in (("matrix", matrix), ("playbook", playbook)):
        for test_id in ids:
            assert test_id in text, f"{document}: {test_id} is missing"
        for command in ("drops-window", "config-readback"):
            assert command in text, f"{document}: {command} has no documented command"
    assert "1800" in matrix
    assert "1800" in playbook
    assert "SHA-256" in matrix
    assert "SHA-256" in playbook
