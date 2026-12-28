"""The bench tools on a Kit 2.0 band: which outlets and which IMU rate they expect."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.validate_phase1_entry import (
    VARIANT_IMU_ADDR,
    channel_meta,
    streams_for_variant,
)
from tools import check_contract

ROOT = Path(__file__).resolve().parents[1]
STREAMS = yaml.safe_load((ROOT / "config" / "hardware_bringup.yaml").read_text("utf-8"))["bringup"][
    "lsl"
]["streams"]


def test_a_kit2_band_has_green_and_no_magnetometer() -> None:
    names = {s["name"] for s in streams_for_variant("band-kit2", STREAMS)}
    before = {s["name"] for s in STREAMS}
    assert before - names == {"SYNAPSE_MAG_T0"}
    assert names - before == {"SYNAPSE_PPG_GREEN_T0"}
    green = next(
        s for s in streams_for_variant("band-kit2", STREAMS) if s["name"].endswith("GREEN_T0")
    )
    assert (green["sampling_rate"], green["channel_count"]) == (50, 1)
    assert channel_meta(green["type"], 1) == (["PPG_Green"], ["a.u."])


@pytest.mark.parametrize("variant", sorted(set(VARIANT_IMU_ADDR) - {"band-kit2", "band-sim"}))
def test_the_other_variants_keep_their_outlets(variant: str) -> None:
    assert streams_for_variant(variant, STREAMS) == STREAMS


@pytest.mark.parametrize(
    "change",
    [{"cs_gpio": 10}, {"miso_gpio": 33}, {"sclk_gpio": 11}, {"mosi_gpio": 21}],
    ids=["sync marker", "PSRAM", "used twice", "not the Kconfig default"],
)
def test_the_contract_check_refuses_a_bad_spi_pin(change: dict[str, int]) -> None:
    hw = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text("utf-8"))
    good = check_contract.Report()
    check_contract.check_kit2(hw, good)
    assert not good.failures
    check_contract._pod(hw, "forearm_hub")["metadata"]["kit2"]["ecg_spi"].update(change)
    bad = check_contract.Report()
    check_contract.check_kit2(hw, bad)
    assert bad.failures
