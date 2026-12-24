"""Compile the shared device-config whitelist parsers on the host and run them.

The parsers live in the production header
``firmware/esp32_band/config/synapse_config_json.h`` and are included by both
the firmware's ble_gatt_server.c and the host harness, so the rules exercised
here are the exact rules the band applies to a BLE config write. No NimBLE
headers are needed.

On the ESP32 ``unsigned long`` is 32-bit, which is why a negative value used to
wrap into a plausible uint32; the host is 64-bit, so the test covers both the
sign guard and the explicit uint32 overflow guard.
"""

from __future__ import annotations

import ctypes
from pathlib import Path

import pytest

from synapse24.hardware.device_config import MAX_READBACK_BYTES, decode_readback
from tests.firmware_host import build, try_load

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "tests" / "firmware_host"
GATT = (ROOT / "firmware" / "esp32_band" / "ble" / "ble_gatt_server.c").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def lib(tmp_path_factory: pytest.TempPathFactory) -> ctypes.CDLL:
    out = build(
        tmp_path_factory.mktemp("cfg_json_host"),
        [
            HOST / "cfg_json_helpers.c",
            HOST / "test_cfg_json_helpers.c",
            HOST / "config_readback_glue.c",
        ],
    )
    loaded = try_load(out)
    if loaded is None:  # pragma: no cover - Windows Application Control
        pytest.skip("OS policy blocked loading the freshly built library; the compile succeeded")
    loaded.cfg_json_host_run_all.restype = ctypes.c_int
    loaded.config_readback_host_write.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
    return loaded


def test_firmware_shares_the_host_parser_header() -> None:
    assert '#include "synapse_config_json.h"' in GATT
    assert "json_only_whitelisted(" in GATT
    assert "json_u32(" in GATT
    assert "json_i16_array(" in GATT
    helper = (ROOT / "firmware" / "esp32_band" / "config" / "synapse_config_json.h").read_text(
        encoding="utf-8"
    )
    assert "#include <stdio.h>" not in helper  # firmware may not gain a stdio dependency
    assert "errno == ERANGE" in helper
    assert "ULONG_MAX > 0xFFFFFFFFu" in helper  # the 64-bit-host / 32-bit-firmware case
    assert "*p == '-' || *p == '+'" in helper


def test_parsers_reject_the_known_attacks(lib: ctypes.CDLL) -> None:
    assert lib.cfg_json_host_run_all() == 0


def _readback(lib: ctypes.CDLL, *, longest: bool, cap: int = MAX_READBACK_BYTES + 1) -> bytes:
    buf = ctypes.create_string_buffer(cap)
    written = lib.config_readback_host_write(buf, cap, int(longest))
    assert bool(written) == (b"error" not in buf.value)
    return buf.value


def test_the_readback_decodes_to_the_value_of_every_field(lib: ctypes.CDLL) -> None:
    """The compiled writer against the host decoder: a swapped position shows as a wrong value."""
    assert decode_readback(_readback(lib, longest=False)) == {
        "v": 2,
        "fw": "1.0.0",
        "build_variant": "band-kit2",
        "ecg_gain_x100": 2000,
        "ppg_led_red": 31,
        "ppg_led_ir": 32,
        "battery_mah": 1000,
        "feature_rate_hz": 1,
        "pending_reboot": 0,
        "accel_bias_mg": [-1, 2, -3],
        "gyro_bias_mdps": [4, -5, 6],
        "cal_serial": "SYN-A1B2C3D4E5F6",
        "cal_state": "nvs",
        "cal_date": "2026-12-24",
        "cal_operator": "A. Brillo",
        "cal_instrument": "DMM-17",
        "cal_fw_version": "1.0.0",
        "cal_uncertainty_pct_x100": 100,
        "cal_noise_std_uv_x10": 7,
        "ecg_hz": 500,
        "ppg_hz": 50,
        "imu_hz": 51,
        "ecg_adc_ch": 8,
        "ecg_lead_off": -1,
        "ppg_addr": 87,
        "ppg_sr": 9,
        "ppg_pw": 3,
        "ppg_adc": 11,
        "imu_addr": 104,
        "accel_g": 12,
        "gyro_dps": 501,
        "accel_hz": 101,
        "gyro_hz": 102,
        "i2c_port": 13,
        "i2c_sda": 14,
        "i2c_scl": 15,
        "i2c_hz": 400000,
        "sync_gpio": 10,
        "ina_addr": 64,
        "ina_shunt": 103,
        "power_profile": 16,
    }


def test_the_longest_readback_fits_one_attribute(lib: ctypes.CDLL) -> None:
    """626 bytes of keys used to need more than the 512 an ATT attribute may hold."""
    raw = _readback(lib, longest=True)
    assert len(raw) <= MAX_READBACK_BYTES
    assert decode_readback(raw)["power_profile"] == 1


def test_a_readback_that_does_not_fit_is_an_error_not_half_an_object(lib: ctypes.CDLL) -> None:
    assert decode_readback(_readback(lib, longest=True, cap=300)) == {
        "v": 2,
        "error": "readback_too_long",
    }


@pytest.mark.parametrize("raw", [b"", b"{}", b'{"v":1,"fw":"1.0.0"}', b'{"v":2,"fw":"1.0.0"}'])
def test_the_decoder_refuses_what_is_not_a_whole_readback(raw: bytes) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - JSON and version errors are both ValueError
        decode_readback(raw)
