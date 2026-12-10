"""Contract 2.4 `link_start`: a reconnect restarts the sequence, not the stream."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from synapse_device.codec import FLAG_LINK_START, RawFormat, RawStream, encode_frame

from synapse24.hardware.research_client import ResearchStreamDecoder

ROOT = Path(__file__).resolve().parents[1]


def _frame(sequence: int, timestamp_us: int, flags: int = 0) -> bytes:
    return encode_frame(RawStream.ECG, sequence, timestamp_us, flags, RawFormat.S16, [1, 2])


@pytest.mark.parametrize("last_sequence", [5, 500])
def test_reconnect_is_neither_a_loss_nor_a_late_frame(last_sequence: int) -> None:
    decoder = ResearchStreamDecoder()
    decoder.feed(_frame(last_sequence, 10_000_000))
    decoder.feed(_frame(0, 40_000_000, FLAG_LINK_START))
    decoder.feed(_frame(1, 40_100_000))

    assert decoder.is_clean()
    assert decoder.out_of_order == {}
    assert decoder.restarts == {}
    assert decoder.reconnects == {RawStream.ECG: 1}
    assert decoder.frames_seen == 3
    assert decoder.last_first_us == 40_100_000  # the device clock kept running


def test_link_start_with_a_clock_that_fell_is_a_reboot() -> None:
    decoder = ResearchStreamDecoder()
    decoder.feed(_frame(3, 40_000_000))
    decoder.feed(_frame(0, 1_000_000, FLAG_LINK_START))

    assert decoder.restarts == {RawStream.ECG: 1}
    assert decoder.reconnects == {}
    assert decoder.last_first_us == 1_000_000


@pytest.mark.parametrize("name", ["reconnect_early", "reconnect_late"])
def test_the_host_decoder_agrees_with_the_reconnect_fixtures(name: str) -> None:
    doc = json.loads((ROOT / "contracts/fixtures/band_scenarios_v1.json").read_text("utf-8"))
    scenario = next(s for s in doc["raw"] if s["name"] == name)
    expected = scenario["expected"]["streams"]["ecg"]
    decoder = ResearchStreamDecoder()
    for frame in scenario["frames"]:
        decoder.feed(bytes.fromhex(frame["hex"]))
    assert decoder.reconnects == {RawStream.ECG: expected["reconnects"]}
    assert decoder.restarts == {}
    assert decoder.out_of_order == {}
    assert decoder.drops == []
    assert decoder.frames_seen == expected["frames"]


def test_the_link_the_band_requests_is_the_one_in_the_manifest() -> None:
    """hardware.yaml said 7.5-15 ms / 2 s while the band asked for 15-30 ms / 4 s."""
    import re

    import yaml

    ble = yaml.safe_load((ROOT / "config/hardware.yaml").read_text("utf-8"))["ble"]
    source = (ROOT / "firmware/esp32_band/ble/ble_gatt_server.c").read_text("utf-8")
    body = source[source.index("static void tune_link(") :]

    def field(name: str) -> int:
        match = re.search(rf"\.{name} = (\d+),", body)
        assert match is not None, name
        return int(match.group(1))

    assert field("itvl_min") * 1.25 == ble["conn_interval_min_ms"]
    assert field("itvl_max") * 1.25 == ble["conn_interval_max_ms"]
    assert field("supervision_timeout") * 10 == ble["supervision_timeout_ms"]
