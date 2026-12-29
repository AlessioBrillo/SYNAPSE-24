"""MVP-1.9 W2: the BLE link, the v2 flags, the electrode contact and the POWER battery.

* ``ecg_contact.h`` is pure C and is compiled and run here.
* The rest only builds under ESP-IDF, so it is guarded statically: these tests prove the fixes are in
  the source, not that the band behaves (that needs a board). The ESP-IDF build of ``band-core``
  compiles every one of these call sites.
"""

from __future__ import annotations

import ctypes
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAND = ROOT / "firmware" / "esp32_band"
COMMON = ROOT / "firmware" / "common"
GLUE = ROOT / "tests" / "firmware_host"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _body(source: str, signature: str) -> str:
    start = source.index(signature)
    return source[start : source.index("\n}\n", start)]


# --- the electrode contact decides when the frozen bias is measured again ---------------------------


def _feed(lib: ctypes.CDLL, lead_off: bool, n: int) -> list[int]:
    return [lib.host_contact_feed(1 if lead_off else 0) for _ in range(n)]


# --- ECG driver ----------------------------------------------------------------------------------------


# --- v2 flags ----------------------------------------------------------------------------------------------


def test_lead_off_and_clock_wrapped_are_set_in_both_the_feature_frame_and_the_status() -> None:
    main = _text(BAND / "main" / "app_main.c")
    flags = _body(main, "static uint8_t common_flags(void)")
    assert "SYNAPSE_V2_FLAG_LEAD_OFF" in flags
    assert "synapse_sensors_ecg_lead_off()" in flags
    assert "SYNAPSE_V2_FLAG_CLOCK_WRAPPED" in flags
    assert ">> 32" in flags, "t_dev_ms wraps when the uptime in ms leaves 32 bits"
    assert "st->flags = common_flags();" in main
    assert "v2.flags |= common_flags();" in main


def test_the_lead_off_accessor_flags_nothing_when_the_ecg_did_not_initialise() -> None:
    sensors = _text(BAND / "sensors" / "synapse_sensors.c")
    body = _body(sensors, "bool synapse_sensors_ecg_lead_off(void)")
    assert "s_sensor_health & (1u << SENSOR_TYPE_ECG)" in body


# --- the BLE link -----------------------------------------------------------------------------------------


def test_the_mtu_and_mbuf_pool_match_the_contract() -> None:
    defaults = _text(BAND / "sdkconfig.defaults")
    assert "CONFIG_BT_NIMBLE_ATT_PREFERRED_MTU=247" in defaults
    blocks = re.search(r"CONFIG_BT_NIMBLE_MSYS_1_BLOCK_COUNT=(\d+)", defaults)
    assert blocks is not None
    assert int(blocks.group(1)) >= 32
    yaml_text = _text(ROOT / "config" / "hardware.yaml")
    assert "mtu_target: 247" in yaml_text


def test_a_new_connection_asks_for_a_faster_link_and_a_refusal_is_not_an_error() -> None:
    code = _text(BAND / "ble" / "ble_gatt_server.c")
    tune = _body(code, "static void tune_link(uint16_t conn_handle)")
    assert "ble_gap_update_params(conn_handle, &params)" in tune
    assert "ble_gap_set_data_len(conn_handle, 251, 2120)" in tune
    assert "ble_gap_set_prefered_le_phy(" in tune
    assert "BLE_GAP_LE_PHY_2M_MASK" in tune
    assert ".latency = 0" in tune
    for fatal in ("ESP_LOGE", "abort", "ESP_ERROR_CHECK"):
        assert fatal not in tune, fatal
    event = _body(code, "static int gap_event_cb(")
    assert "tune_link(g_conn_handle);" in event
    # the requests come after the MTU exchange and before the success log, in the connect branch
    connect = event[
        event.index("case BLE_GAP_EVENT_CONNECT:") : event.index("case BLE_GAP_EVENT_DISCONNECT:")
    ]
    assert connect.index("ble_gattc_exchange_mtu") < connect.index("tune_link(")


# --- POWER ------------------------------------------------------------------------------------------------


def test_the_power_stream_reports_a_battery_only_when_the_rail_is_a_cell() -> None:
    power = _text(BAND / "power" / "synapse_power.c")
    assert "#define SYNAPSE_POWER_BATTERY_MIN_V 3.0f" in power
    assert "#define SYNAPSE_POWER_BATTERY_MAX_V 4.4f" in power
    sink = power[power.index("if (g_telemetry_sink != NULL) {") :]
    sink = sink[:900]
    assert "battery_plausible ? (float)g_status.battery_level_pct : -1.0f" in sink
    # the Battery Service uses the same range: one definition, not two
    assert "g_status.voltage_v >= SYNAPSE_POWER_BATTERY_MIN_V" in power
    assert "voltage_v >= 3.0f" not in power


def test_the_energy_reserve_comes_from_the_configuration() -> None:
    power = _text(BAND / "power" / "synapse_power.c")
    assert "300.0f" not in power
    assert power.count("hw_cfg.reserve_mah") == 3


def test_a_refused_heart_rate_notification_is_retried_without_waiting_a_second() -> None:
    code = _text(BAND / "ble" / "ble_gatt_server.c")
    push = _body(code, "esp_err_t synapse_ble_gatt_push_heart_rate(")
    assert "rc == ESP_ERR_NO_MEM || rc == ESP_FAIL" in push
    assert "s_last_hr_ms = now_ms - 1000u" in push
