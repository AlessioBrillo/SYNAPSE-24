"""MVP-1.4 S4: what a stranger within BLE range can and cannot do to the band.

``ble_gatt_server.c`` only builds under ESP-IDF and links NimBLE, so these are static guards: they
prove the fixes are in place, not that the radio behaves. The audit found:

* the provisioning handler trusted the ``data_len`` of the header without comparing it with the bytes
  the packet carried, so a short packet made it read (and act on) uninitialised stack bytes, and the
  result of the command was dropped;
* anybody could write the provisioning (COMMIT, FACTORY_RESET) and configuration characteristics
  without even an encrypted link;
* the configuration write was accepted and ignored (and echoed back on a read).

MVP-3.6 (contract 2.6) extends the encrypted link to everything in the two Synapse services.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATT = ROOT / "firmware" / "esp32_band" / "ble" / "ble_gatt_server.c"


def _code() -> str:
    return GATT.read_text(encoding="utf-8").replace("\r\n", "\n")


def _function(name: str) -> str:
    code = _code()
    start = code.index(name)
    return code[start : code.index("\n}\n", start)]


def _flags(uuid_symbol: str) -> str:
    code = _code()
    block = code[code.index(f".uuid = &{uuid_symbol}.u") :]
    return block[: block.index("},")]


def test_the_provisioning_length_is_checked_against_the_packet() -> None:
    body = _function("static int prov_access(")
    assert "(uint32_t)data_len + 4u != len" in body, "the header's length must equal the real one"
    assert "uint8_t payload[240] = {0};" in body  # nothing uninitialised is ever passed on
    assert re.search(r"os_mbuf_copydata\(ctxt->om, 4, data_len, payload\) != 0", body)
    assert re.search(r"os_mbuf_copydata\(ctxt->om, 0, 4, hdr\) != 0", body)


def test_the_result_of_a_provisioning_command_reaches_the_client() -> None:
    body = _function("static int prov_access(")
    assert "const esp_err_t pr = synapse_provisioning_process_cmd(" in body
    assert "if (pr != ESP_OK)" in body
    assert "return BLE_ATT_ERR_UNLIKELY;  // the client must know it did not work" in body


def test_provisioning_and_config_writes_need_an_encrypted_link() -> None:
    assert "BLE_GATT_CHR_F_WRITE_ENC" in _flags("PROV_UUID")
    assert "BLE_GATT_CHR_F_WRITE_ENC" in _flags("CFG_UUID")


def test_every_access_of_the_consumer_service_needs_an_encrypted_link() -> None:
    """Contract 2.6: whatever a characteristic allows, it allows it only over an encrypted link."""
    code = _code()
    service = code[code.index(".uuid = &SYN_SVC_UUID.u") : code.index("// --- pairing ---")]
    flags = re.findall(r"\.flags = ([^,]+),", service)
    assert len(flags) == 6
    for value in flags:
        names = {name.strip() for name in value.split("|")}
        if "BLE_GATT_CHR_F_READ" in names:
            assert "SYNAPSE_READ_ENC" in names, value
        if "BLE_GATT_CHR_F_NOTIFY" in names:
            assert "SYNAPSE_NOTIFY_ENC" in names, value
        if "BLE_GATT_CHR_F_WRITE" in names:
            assert names & {"SYNAPSE_WRITE_ENC", "BLE_GATT_CHR_F_WRITE_ENC"}, value


def test_the_standard_services_stay_open() -> None:
    """The band works as a plain heart-rate strap with any app, with no pairing."""
    code = _code()
    standard = code[
        code.index("BLE_UUID16_DECLARE(0x180D)") : code.index(".uuid = &SYN_SVC_UUID.u")
    ]
    assert "_ENC" not in standard


def test_nothing_that_notifies_can_be_written() -> None:
    for symbol in ("FEAT2_UUID", "STATUS_UUID"):
        assert "BLE_GATT_CHR_F_WRITE" not in _flags(symbol), symbol


def test_a_config_write_is_refused_not_swallowed() -> None:
    body = _function("static int cfg_access(")
    assert "BLE_ATT_ERR_WRITE_NOT_PERMITTED" in body
    assert "synapse_config_update_from_ble" not in body
    assert "s_cfg_len = len" not in body, "a write must not be echoed back on a read"


def test_the_pairing_is_secure_connections_with_stored_keys() -> None:
    code = _code()
    assert "ble_hs_cfg.sm_sc = 1;" in code
    assert "ble_hs_cfg.sm_mitm = 0;" in code  # no display: Just Works (PDR-02)
    assert "ble_hs_cfg.sm_bonding = 1;" in code
    # NimBLE's "SC only" switch would refuse every access of a Just Works link
    assert "sm_sc_only" not in code
    init = code.index("    ble_store_config_init();")
    assert init < code.index("ble_hs_cfg.store_write_cb = store_write;"), (
        "init resets the callbacks"
    )
    defaults = (ROOT / "firmware/esp32_band/sdkconfig.defaults").read_text(encoding="utf-8")
    assert "CONFIG_BT_NIMBLE_NVS_PERSIST=y" in defaults
    assert "CONFIG_BT_NIMBLE_SM_LEGACY=n" in defaults


def test_a_full_store_refuses_a_new_phone_and_a_product_band_has_one_owner() -> None:
    code = _code()
    assert "ble_hs_cfg.store_status_cb = store_status;" in code
    assert "return BLE_HS_ESTORE_CAP;" in _function("static int store_status(")
    assert "ble_store_util_status_rr" not in code, "it forgets the oldest phone to admit a new one"
    product = (ROOT / "firmware/esp32_band/sdkconfig.defaults.product").read_text(encoding="utf-8")
    assert "CONFIG_BT_NIMBLE_MAX_BONDS=1" in product
    # sdkconfig.defaults is applied last: a value there would win over the product's
    common = (ROOT / "firmware/esp32_band/sdkconfig.defaults").read_text(encoding="utf-8")
    assert "CONFIG_BT_NIMBLE_MAX_BONDS=" not in common


def test_a_product_image_cannot_turn_the_encryption_off() -> None:
    kconfig = (ROOT / "firmware/esp32_band/config/Kconfig").read_text(encoding="utf-8")
    block = kconfig[kconfig.index("config SYNAPSE_BLE_ENCRYPTION") :][:200]
    assert "if !SYNAPSE_PRODUCT_MODE" in block
    assert "default y" in block


def test_subscriptions_are_not_kept_with_the_bond() -> None:
    assert "type == BLE_STORE_OBJ_TYPE_CCCD ? 0" in _function("static int store_write(")
    # the wildcard must reach NimBLE: ble_store_clear() deletes until it hears "no entry"
    assert "chr_val_handle != 0" in _function("static int store_delete(")


def test_the_contract_says_what_the_firmware_does() -> None:
    contract = json.loads((ROOT / "contracts" / "gatt_v2.json").read_text(encoding="utf-8"))
    security = contract["link_security"]
    assert security["encryption"] == "required"
    assert security["bonding"] is True
    assert security["subscriptions_persist"] is False
    assert security["open_services"] == ["180d", "180f", "180a"]
