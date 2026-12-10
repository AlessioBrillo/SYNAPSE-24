"""The CFG-VALSET the band sends the MAX-M10S, compiled from firmware/esp32_band/sensors/ubx_cfg.h.

M10 firmware ignores the legacy CFG-MSG / CFG-RATE the driver used to send, so NAV-PVT was never
enabled. This checks the frame against the u-blox framing rules, independently of the C.
"""

from __future__ import annotations

import ctypes
import struct
from pathlib import Path

import pytest

from tests.firmware_host import build, try_load

ROOT = Path(__file__).resolve().parents[1]
SENSORS = ROOT / "firmware" / "esp32_band" / "sensors"

GLUE_C = """
#include "ubx_cfg.h"
size_t host_valset(uint32_t baud, uint8_t *out) { return ubx_build_m10_valset(baud, out); }
"""


@pytest.fixture(scope="module")
def lib(tmp_path_factory: pytest.TempPathFactory) -> ctypes.CDLL:
    out = tmp_path_factory.mktemp("ubx_cfg_host")
    glue = out / "host_glue_ubx.c"
    glue.write_text(GLUE_C, encoding="utf-8")
    loaded = try_load(build(out, [glue], extra_includes=[str(SENSORS)]))
    if loaded is None:  # pragma: no cover - OS policy block (a skip is not a pass: AGENTS.md)
        pytest.skip("OS policy blocked loading the freshly built library; the compile succeeded")
    loaded.host_valset.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint8)]
    loaded.host_valset.restype = ctypes.c_size_t
    return loaded


def _fletcher(data: bytes) -> bytes:
    a = b = 0
    for byte in data:
        a = (a + byte) & 0xFF
        b = (b + a) & 0xFF
    return bytes((a, b))


def test_the_valset_frame_is_well_formed_and_sets_what_it_says(lib: ctypes.CDLL) -> None:
    buf = (ctypes.c_uint8 * 64)()
    n = lib.host_valset(115200, buf)
    frame = bytes(buf[:n])

    assert n == 36
    assert frame[:4] == b"\xb5\x62\x06\x8a"  # sync, CFG, VALSET
    length = struct.unpack_from("<H", frame, 4)[0]
    assert length == n - 8
    assert frame[-2:] == _fletcher(frame[2:-2])
    payload = frame[6:-2]
    assert payload[:4] == b"\x00\x01\x00\x00"  # version 0, RAM layer only
    items = payload[4:]
    expected = [
        (0x10740002, b"\x00"),  # CFG-UART1OUTPROT-NMEA off
        (0x20910007, b"\x01"),  # CFG-MSGOUT-UBX_NAV_PVT_UART1 every solution
        (0x30210001, struct.pack("<H", 1000)),  # CFG-RATE-MEAS 1000 ms
        (0x40520001, struct.pack("<I", 115200)),  # CFG-UART1-BAUDRATE, last
    ]
    i = 0
    for key, value in expected:
        assert struct.unpack_from("<I", items, i)[0] == key
        assert items[i + 4 : i + 4 + len(value)] == value
        i += 4 + len(value)
    assert i == len(items)
