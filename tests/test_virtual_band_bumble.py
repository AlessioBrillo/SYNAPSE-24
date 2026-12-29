"""The virtual band on Bumble, talked to by a real GATT client over an in-memory radio link."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "sdk" / "python"))

import check_phone_capture as cap  # noqa: E402
import virtual_band  # noqa: E402
import virtual_band_bumble as radio  # noqa: E402
import virtual_band_core as vb  # noqa: E402
from bumble.att import ATT_Error  # noqa: E402
from bumble.controller import Controller  # noqa: E402
from bumble.core import ProtocolError  # noqa: E402
from bumble.device import Device, Peer  # noqa: E402
from bumble.hci import Address  # noqa: E402
from bumble.keys import MemoryKeyStore  # noqa: E402
from bumble.link import LocalLink  # noqa: E402
from bumble.pairing import PairingConfig  # noqa: E402
from bumble.transport.common import AsyncPipeSink, Transport  # noqa: E402

SET_TIME = bytes([4]) + (1_800_000_000_000).to_bytes(8, "little")


def _hci(link: LocalLink, name: str) -> Transport:
    controller = Controller(name, link=link)
    return Transport(controller, AsyncPipeSink(controller))


def _pairs_like_a_phone(phone: Device) -> None:
    phone.keystore = MemoryKeyStore()
    phone.pairing_config_factory = lambda _: PairingConfig(sc=True, mitm=False, bonding=True)


async def _band_and_phone(
    scenario: str, seconds: float, *, talk: bool = True
) -> tuple[list[dict[str, Any]], dict[str, list[bytes]], list[int]]:
    """The first ``seconds`` of ``scenario``, played to a client that subscribes to everything.

    With ``talk`` off the client only connects.
    """
    link, log = LocalLink(), []
    got: dict[str, list[bytes]] = {}
    errors: list[int] = []
    session = vb.BandSession(scenario, log=log.append)
    band = radio.BumblePeripheral(vb.build_table(), log.append, session, _hci(link, "band"))
    player = asyncio.create_task(virtual_band.play(band, session, log.append))
    hci = _hci(link, "phone")
    phone = Device.with_hci("phone", Address("F5:F4:F3:F2:F1:F0"), hci.source, hci.sink)
    _pairs_like_a_phone(phone)
    await phone.power_on()
    while not any(r["event"] == "advertising" for r in log):
        await asyncio.sleep(0.01)
    peer = Peer(await phone.connect(Address(radio.ADDRESS)))
    if talk:
        await peer.connection.pair()
        await peer.request_mtu(247)
        await peer.discover_all()
    for c in vb.build_table() if talk else ():
        char = peer.get_characteristics_by_uuid(radio.UUID(c.uuid))[0]
        if vb.NOTIFY in c.props:
            frames = got.setdefault(c.name, [])
            await char.subscribe(lambda v, frames=frames: frames.append(bytes(v)))
        if c.name == "control_point":
            for _ in range(2):
                try:
                    await char.write_value(SET_TIME, with_response=True)
                    errors.append(0)
                except (ProtocolError, ATT_Error) as exc:
                    errors.append(exc.error_code)
    await asyncio.sleep(seconds)
    player.cancel()
    await asyncio.gather(player, return_exceptions=True)
    return log, got, errors


def test_a_client_receives_byte_for_byte_what_the_band_logs() -> None:
    log, got, errors = asyncio.run(_band_and_phone("clean", 2.5))
    assert errors == [0, 0]
    sent, raw = cap.delivered_frames(log)
    assert got["ecg"]
    assert got["ecg"] == raw["ecg"][: len(got["ecg"])]
    assert len(raw["ecg"]) - len(got["ecg"]) <= 1  # the player is stopped in the middle of a turn
    assert got["feature"]
    assert set(got["feature"]) <= set(sent)
    assert not [f for f in cap.check_conversation(log) if f.level == "error"]


def test_a_refused_control_write_reaches_the_client_as_an_att_error() -> None:
    _, _, errors = asyncio.run(_band_and_phone("cp_error", 0.1))
    assert errors == [0x80 + vb.consumer.CONTROL_ERRORS["bad_argument"], 0]


def test_a_dropped_link_ends_the_connection_and_the_band_comes_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(vb, "DISCONNECT_AT_MS", 600)
    monkeypatch.setattr(vb, "READVERTISE_AFTER_MS", 500)
    log, _, _ = asyncio.run(_band_and_phone("disconnect", 2.0, talk=False))
    events = [r["event"] for r in log]
    assert events.index("disconnect") > events.index("drop_link")
    assert events.count("advertising") == 2
    assert events.index("readvertise") < len(events) - events[::-1].index("advertising") - 1


def test_the_advertising_data_fits_a_legacy_packet_and_names_the_consumer_service() -> None:
    table = vb.build_table()
    packet, response = radio.advertising(table)
    assert max(len(packet), len(response)) <= 31
    assert radio.UUID(table[0].service).to_bytes() in packet


async def _refusals(peer: Peer) -> set[str]:
    """The characteristics that refuse a subscription or a read, by name."""
    refused = set()
    for c in vb.build_table():
        char = peer.get_characteristics_by_uuid(radio.UUID(c.uuid))[0]
        try:
            if vb.NOTIFY in c.props:
                await char.subscribe(lambda _: None)
            elif vb.READ in c.props:
                await char.read_value()
            else:
                await char.write_value(SET_TIME, with_response=True)
        except (ProtocolError, ATT_Error):
            refused.add(c.name)
    return refused


async def _strangers_and_friends(keys: Path) -> list[set[str]]:
    """What the band refuses to: a new phone, the same one paired, and it again after both restart the link."""
    link, seen = LocalLink(), []
    hci = _hci(link, "phone")
    phone = Device.with_hci("phone", Address("F5:F4:F3:F2:F1:F0"), hci.source, hci.sink)
    _pairs_like_a_phone(phone)
    await phone.power_on()
    for run in range(2):
        band = radio.BumblePeripheral(
            vb.build_table(),
            lambda _: None,
            vb.BandSession("clean"),
            _hci(link, f"band{run}"),
            keys,
        )
        await band.start()
        connection = await phone.connect(Address(radio.ADDRESS))
        peer = Peer(connection)
        await peer.discover_all()
        if run == 0:
            seen.append(await _refusals(peer))
            await connection.pair()
        else:
            await connection.encrypt()  # with the stored keys: nobody pairs again
        seen.append(await _refusals(peer))
        band.drop_link()
        await asyncio.sleep(0.1)
    return seen


def test_only_an_encrypted_link_gets_the_synapse_services_and_the_keys_survive(
    tmp_path: Path,
) -> None:
    stranger, paired, again = asyncio.run(_strangers_and_friends(tmp_path / "keys.json"))
    assert stranger == {c.name for c in vb.build_table() if not radio.is_open(c.service)}
    assert "heart_rate_measurement" not in stranger
    assert {"feature", "ecg", "control_point"} <= stranger
    assert paired == again == set()
