"""The wiring documents follow the firmware's pin map (MVP-1.3 PR-F1).

The bring-up documents are what a person wires a board from. They had drifted from the code to
pins that do not exist or that wedge the module (GPIO 27/34/36 are flash/PSRAM on the N8R8; the
guide even gave I2C as 21/22 while the SOP and the firmware said 8/9). A wrong pin in a wiring
table is not a typo: it is a dead board. So the documents are checked against the same pin map the
firmware tests assert, and no document may mention a reserved pin except to forbid it.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from tests.test_firmware_first_light import _band_gpio_map

ROOT = Path(__file__).resolve().parents[1]
SOP = ROOT / "docs" / "hardware" / "BRINGUP_SOP.md"
SHEET = ROOT / "docs" / "hardware" / "WIRING_KIT2.md"
SMOKE_KIT = ROOT / "docs" / "hardware" / "SMOKE_KIT_V1.md"
PROCUREMENT = ROOT / "docs" / "hardware" / "PROCUREMENT.md"
IDF_SETUP = ROOT / "docs" / "hardware" / "ESP-IDF_SETUP.md"
FIRST_DAY = ROOT / "docs" / "hardware" / "FIRST_HARDWARE_DAY.md"
WIRING_DOCS = (SOP, SHEET, SMOKE_KIT, PROCUREMENT, IDF_SETUP, FIRST_DAY)

#: SPI flash (26-32) and octal PSRAM (33-37) on the DevKitC-1 N8R8.
RESERVED = set(range(26, 38))


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _table_rows(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("|")]


def test_a_reserved_pin_is_only_ever_mentioned_to_forbid_it() -> None:
    """GPIO 26-37 may appear only in a sentence that says why (flash / PSRAM), never as a signal."""
    for path in WIRING_DOCS:
        for number, line in enumerate(_text(path).splitlines(), start=1):
            for match in re.finditer(r"\bGPIO ?(\d+)\b", line):
                pin = int(match.group(1))
                if pin in RESERVED:
                    explained = "flash" in line.lower() or "psram" in line.lower()
                    assert explained, (
                        f"{path.name}:{number} uses GPIO {pin} with no warning: {line.strip()}"
                    )


def test_the_wiring_sheet_matches_the_kit2_contract() -> None:
    hw = yaml.safe_load(_text(ROOT / "config" / "hardware.yaml"))
    meta = next(p for p in hw["pods"] if p["pod_id"] == "forearm_hub")["metadata"]
    spi = meta["kit2"]["ecg_spi"]
    assert SHEET.name in _text(SOP), "the SOP must send the reader to the wiring sheet"
    rows = _table_rows(_text(SHEET))
    for signal, pin in (
        ("MAX30001 / MAX30003 SCLK", spi["sclk_gpio"]),
        ("MAX30001 / MAX30003 SDI (MOSI)", spi["mosi_gpio"]),
        ("MAX30001 / MAX30003 SDO (MISO)", spi["miso_gpio"]),
        ("MAX30001 / MAX30003 CS", spi["cs_gpio"]),
        ("MAX30101 + ICM-42688-P + INA219 SDA", meta["i2c"]["sda_gpio"]),
        ("MAX30101 + ICM-42688-P + INA219 SCL", meta["i2c"]["scl_gpio"]),
        ("MAX30101 INT", meta["ppg_config"]["gpio_int"]),
        ("ICM-42688-P INT", meta["imu_config"]["gpio_int"]),
    ):
        row = next((r for r in rows if r.startswith(f"| {signal} |")), None)
        assert row is not None, f"the wiring table lost its {signal} row"
        assert re.fullmatch(rf"\|[^|]*\| \**{pin}\** \|", row), f"{signal} is GPIO {pin}: {row}"


def test_the_old_kit_wiring_table_matches_the_firmware_pin_map() -> None:
    pins = _band_gpio_map()
    table = "\n".join(_table_rows(_text(SMOKE_KIT)))
    for signal, pin in (
        ("AD8232 OUTPUT", pins["ecg_adc"]),
        ("AD8232 LO+ (lead-off)", pins["ecg_leadoff"]),
        ("Battery divider", pins["bat_adc"]),
        ("MAX30102 INT", pins["ppg_int"]),
        ("ICM-20948 INT", pins["imu_int"]),
        ("Wired sync", pins["wired_sync"]),
    ):
        row = next((r for r in table.splitlines() if r.startswith(f"| {signal}")), None)
        assert row is not None, f"the old kit wiring table lost its {signal} row"
        assert re.search(rf"\b{pin}\b", row), (
            f"{signal}: the firmware uses GPIO {pin}, the SOP says: {row.strip()}"
        )
    sda = next(r for r in table.splitlines() if "SDA" in r)
    assert f"**{pins['i2c_sda']}**" in sda


def test_the_two_pod_bench_uses_the_real_sync_pin() -> None:
    pin = _band_gpio_map()["wired_sync"]
    for path in (PROCUREMENT, SHEET):
        assert re.search(rf"\bGPIO {pin}\b", _text(path)), f"{path.name} does not name GPIO {pin}"


def test_the_readiness_gate_does_not_claim_only_the_kit_is_missing() -> None:
    text = _text(ROOT / "docs" / "hardware" / "READINESS_GATE.md")
    assert "Only the physical kit and the bench measurements remain" not in text
    assert "has never run on a board" in text
