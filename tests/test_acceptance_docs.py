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
