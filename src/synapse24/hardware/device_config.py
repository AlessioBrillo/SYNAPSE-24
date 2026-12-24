"""The band's device-config readback: the wire format of ``synapse_config_readback.h`` decoded.

An ATT attribute holds at most 512 bytes, so the band sends two-letter keys and the fixed hardware
values by position. Every reader gets the full names from here.
"""

from __future__ import annotations

import json
from typing import Any

#: The longest value an ATT attribute may have (Bluetooth Core, Vol 3 Part F 3.2.9).
MAX_READBACK_BYTES = 512
READBACK_VERSION = 2

KEYS = {
    "fw": "fw",
    "bv": "build_variant",
    "ga": "ecg_gain_x100",
    "lr": "ppg_led_red",
    "li": "ppg_led_ir",
    "ba": "battery_mah",
    "fr": "feature_rate_hz",
    "pr": "pending_reboot",
    "ab": "accel_bias_mg",
    "gb": "gyro_bias_mdps",
    "cs": "cal_serial",
    "ct": "cal_state",
    "cd": "cal_date",
    "co": "cal_operator",
    "ci": "cal_instrument",
    "cf": "cal_fw_version",
    "cu": "cal_uncertainty_pct_x100",
    "cn": "cal_noise_std_uv_x10",
}
#: Order of the ``hw`` array.
HW_FIELDS = (
    "ecg_hz",
    "ppg_hz",
    "imu_hz",
    "ecg_adc_ch",
    "ecg_lead_off",
    "ppg_addr",
    "ppg_sr",
    "ppg_pw",
    "ppg_adc",
    "imu_addr",
    "accel_g",
    "gyro_dps",
    "accel_hz",
    "gyro_hz",
    "i2c_port",
    "i2c_sda",
    "i2c_scl",
    "i2c_hz",
    "sync_gpio",
    "ina_addr",
    "ina_shunt",
    "power_profile",
)


def decode_readback(raw: bytes | bytearray) -> dict[str, Any]:
    """The readback under its full names; ``{"v", "error"}`` when the band reports an error.

    Raises:
        ValueError: truncated or malformed JSON, another version, a missing field.
    """
    wire = json.loads(bytes(raw).decode("ascii", errors="replace").strip("\x00 "))
    if not isinstance(wire, dict) or wire.get("v") != READBACK_VERSION:
        raise ValueError(
            f"not a version {READBACK_VERSION} device-config readback: flash the firmware of "
            "this repository"
        )
    if "error" in wire:
        return wire
    hw = wire.get("hw")
    missing = [key for key in KEYS if key not in wire]
    if missing or not isinstance(hw, list) or len(hw) != len(HW_FIELDS):
        raise ValueError(f"incomplete device-config readback (missing {missing}, hw={hw!r})")
    named = {name: wire[key] for key, name in KEYS.items()}
    return {"v": wire["v"], **named, **dict(zip(HW_FIELDS, hw, strict=True))}
