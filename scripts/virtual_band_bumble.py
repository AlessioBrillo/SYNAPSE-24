"""The virtual band on a virtual radio: the GATT table served by Google's Bumble stack.

``virtual_band.py --transport android-netsim`` puts the band next to the phone of an Android
emulator, whose Bluetooth controller is virtual too. No adapter, no dongle, any OS. It proves the
phone's side of the conversation, never a real radio and never the band's firmware.

Like the firmware, the band asks for an MTU itself as soon as a phone connects
(``ble_gattc_exchange_mtu`` in ``ble_gatt_server.c``), accepts one phone at a time and advertises
the consumer service in the packet and the name with ``0x180D`` in the scan response.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from bumble.att import ATT_Error, Attribute
from bumble.core import UUID, AdvertisingData
from bumble.device import Connection, Device
from bumble.gatt import Characteristic, CharacteristicValue, Service
from bumble.hci import Address
from virtual_band_core import NOTIFY, READ, WRITE, BandSession, Char

NAME = "Synapse virtual"
ADDRESS = "F0:F1:F2:F3:F4:F5"  # a static random address: the phone finds the same band again
BAND_MTU = 247  # what the firmware prefers (CONFIG_BT_NIMBLE_ATT_PREFERRED_MTU)


def advertising(table: list[Char]) -> tuple[bytes, bytes]:
    """The advertising packet and the scan response, laid out as in ``start_advertising_impl``."""
    ad = AdvertisingData
    flags = bytes([ad.LE_GENERAL_DISCOVERABLE_MODE_FLAG | ad.BR_EDR_NOT_SUPPORTED_FLAG])
    consumer = UUID(table[0].service).to_bytes()
    packet = ad([(ad.FLAGS, flags), (ad.COMPLETE_LIST_OF_128_BIT_SERVICE_CLASS_UUIDS, consumer)])
    response = ad(
        [
            (ad.COMPLETE_LOCAL_NAME, NAME.encode()),
            (ad.COMPLETE_LIST_OF_16_BIT_SERVICE_CLASS_UUIDS, UUID.from_16_bits(0x180D).to_bytes()),
        ]
    )
    return bytes(packet), bytes(response)


class BumblePeripheral:
    """The same surface as ``WinRtPeripheral``: start, notify, drop_link, readvertise, stop."""

    def __init__(
        self,
        table: list[Char],
        log: Callable[[dict[str, Any]], None],
        session: BandSession,
        hci: Any,
    ) -> None:
        self._log, self.session, self.table = log, session, table
        self.by_uuid = {c.uuid: c for c in table}
        self._chars: dict[str, Characteristic[bytes]] = {}
        self._phone: Connection | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._may_advertise = True
        self.device = Device.with_hci(NAME, Address(ADDRESS), hci.source, hci.sink)
        for service in dict.fromkeys(c.service for c in table):
            chars = [self._make(c) for c in table if c.service == service]
            self.device.add_service(Service(UUID(service), chars))
        self.device.on("connection", self._connected)

    def _make(self, c: Char) -> Characteristic[bytes]:
        props = Characteristic.Properties(0)
        rights = Attribute.Permissions(0)
        if READ in c.props:
            props |= Characteristic.Properties.READ
            rights |= Attribute.Permissions.READABLE
        if WRITE in c.props:
            props |= Characteristic.Properties.WRITE
            rights |= Attribute.Permissions.WRITEABLE
        if NOTIFY in c.props:
            props |= Characteristic.Properties.NOTIFY
        value: Any = CharacteristicValue(read=lambda _: c.value, write=self._write)
        made: Characteristic[bytes] = Characteristic(UUID(c.uuid), props, rights, value)
        made.on(
            Characteristic.EVENT_SUBSCRIPTION,
            lambda phone, notify, _indicate: self._subscribed(c, phone, notify),
        )
        self._chars[c.uuid] = made
        return made

    def now_ms(self) -> int:
        return int(asyncio.get_running_loop().time() * 1000)

    def _spawn(self, work: Any) -> None:
        """Run ``work`` in the background; a failure is an event of the log, never lost."""

        async def go() -> None:
            try:
                await work
            except Exception as exc:  # the phone may go away in the middle of anything
                self._log({"event": "radio_error", "error": f"{type(exc).__name__}: {exc}"})

        task = asyncio.get_running_loop().create_task(go())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _connected(self, phone: Connection) -> None:
        self._phone = phone
        self.session.connect(self.now_ms())
        phone.on(phone.EVENT_DISCONNECTION, self._disconnected)
        self._spawn(phone.gatt_client.request_mtu(BAND_MTU))

    def _disconnected(self, _reason: int) -> None:
        self._phone = None
        self.session.disconnect(self.now_ms())
        if self._may_advertise:
            self._spawn(self._advertise())

    def _subscribed(self, c: Char, phone: Connection, notify: bool) -> None:
        self.session.subscribe(self.now_ms(), c.uuid, notify)
        if notify:
            self._log({"event": "mtu", "char": c.name, "mtu": [phone.att_mtu]})

    def _write(self, _phone: Connection, value: bytes) -> None:
        error = self.session.write_control(self.now_ms(), value)
        if error:
            raise ATT_Error(0x80 + error)  # as ctl_access in the firmware

    async def _advertise(self) -> None:
        packet, response = advertising(self.table)
        await self.device.start_advertising(advertising_data=packet, scan_response_data=response)
        self._log({"event": "advertising", "consumer_service": self.table[0].service})

    async def start(self) -> None:
        await self.device.power_on()
        await self._advertise()

    async def notify(self, uuid_s: str, data: bytes) -> bool:
        """Push a value to the phone; False when there is none."""
        if self._phone is None:
            return False
        await self.device.notify_subscriber(self._phone, self._chars[uuid_s], data)
        return True

    def drop_link(self) -> None:
        """The band leaves: the link ends and nothing is advertised until :meth:`readvertise`."""
        self._may_advertise = False
        if self._phone is not None:
            self._spawn(self._phone.disconnect())

    def readvertise(self) -> None:
        self._may_advertise = True
        self._spawn(self._advertise())

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
