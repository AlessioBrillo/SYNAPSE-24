"""Host compile + behaviour gate for the INA219 power monitor.

The power stream is what turns the energy budget from a bench calibration into
a per-session measurement (Architecture.md §55-62), and its arithmetic
(register → volts/amps/watts, calibration register, overflow) is pure logic
that must not wait for hardware. This compiles
``firmware/esp32_band/sensors/ina219.c`` against a simulated I²C bus with
``-Wall -Wextra -Werror`` and drives it through a LiPo operating point.

A missing compiler fails the build (see ``tests/firmware_host``); the only
skip is an OS policy that refuses to load the freshly built DLL (Windows
Application Control). Such a skip is not a pass: replay this module in the
gate's Linux container, where zero skips are expected.
"""

from __future__ import annotations

import ctypes
import os

import pytest

from tests.firmware_host import ROOT, build, try_load

BAND_SENSORS = ROOT / "firmware" / "esp32_band" / "sensors"
BAND_BLE = ROOT / "firmware" / "esp32_band" / "ble"
GLUE = ROOT / "tests" / "firmware_host" / "host_glue_ina219.c"

SOURCES = [
    BAND_SENSORS / "ina219.c",
    GLUE,
]

# The glue's wiring check includes ble_research_service.h (which pulls in
# synapse_raw_frame.h and the NimBLE stubs), so both band and common BLE
# directories must be on the include path — exactly as the firmware build
# graph connects them. Paths are bare: build() adds the -I prefix.
INCLUDES = [
    str(BAND_SENSORS),
    str(BAND_BLE),
    str(ROOT / "firmware" / "common" / "ble"),
    str(ROOT / "firmware" / "esp32_band" / "power"),
    str(ROOT / "firmware" / "esp32_band" / "config"),
]


@pytest.fixture(scope="module")
def lib(tmp_path_factory: pytest.TempPathFactory) -> ctypes.CDLL | None:
    """Compiled shared library, or None when the host blocks loading it.

    A missing compiler fails the build (never skips); only an OS that refuses
    to load a freshly built library yields None, and those tests skip.

    The build directory is unique per process and lives inside the repository
    (the host policy refuses to load a freshly built DLL from the temporary
    directory): a fixed name made the gate flaky, because the DLL of the
    previous session was still locked.
    """
    out = build(
        ROOT / "build" / f"firmware_host_ina219_{os.getpid()}",
        SOURCES,
        extra_includes=INCLUDES,
    )
    return try_load(out)


@pytest.fixture(autouse=True)
def _fresh_device(lib) -> None:
    if lib is not None:
        lib.ina_host_reset()


class TestIna219HostGate:
    """Register arithmetic against a simulated bus."""

    def test_smoke_main_passes(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        rc = lib.ina_host_smoke_main()
        assert rc == 0, f"INA219 host smoke returned {rc}"

    def test_lipo_operating_point_is_exact(self, lib) -> None:
        """3.7 V, 100 mA, 0.1 Ω shunt -> 0.37 W within the LSB resolution."""
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_register(0x02, 925 << 3)  # bus voltage, 4 mV/LSB
        lib.ina_host_set_register(0x01, 1000)  # shunt, 10 uV/LSB -> 10 mV

        data = _read(lib)
        assert data["bus_voltage_v"] == pytest.approx(3.7, abs=0.02)
        assert data["current_a"] == pytest.approx(0.1, abs=0.005)
        assert data["power_w"] == pytest.approx(0.37, abs=0.02)

    def test_discharging_is_negative(self, lib) -> None:
        """A shunt voltage of the other sign must read as negative current."""
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_register(0x02, 1050 << 3)  # 4.2 V, charging
        lib.ina_host_set_register(0x01, ctypes.c_int16(-500).value & 0xFFFF)  # -5 mV
        data = _read(lib)
        assert data["current_a"] == pytest.approx(-0.05, abs=0.005)
        assert data["power_w"] < 0.0

    def test_i2c_failure_is_reported_not_swallowed(self, lib) -> None:
        """A bus error must surface as an error, never as a plausible value."""
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_read_error(0x107)  # ESP_ERR_TIMEOUT
        rc = _read_once(lib)
        assert rc != 0, "a failed I2C read must not return ESP_OK"

    def test_wiring_check_passes(self, lib) -> None:
        """The power→research-service wiring must compile and behave."""
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_wiring_smoke.restype = ctypes.c_int
        rc = lib.ina_host_wiring_smoke()
        assert rc == 0, f"ina_host_wiring_smoke returned {rc}"

    def test_stats_track_reads_and_errors(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_register(0x02, 925 << 3)
        lib.ina_host_set_register(0x01, 1000)
        _read_once(lib)
        _read_once(lib)
        lib.ina_host_set_read_error(0x107)
        _read_once(lib)

        reads = ctypes.c_uint32(0)
        errors = ctypes.c_uint32(0)
        lib.ina219_get_stats(ctypes.byref(reads), ctypes.byref(errors))
        assert reads.value == 2
        assert errors.value == 1
        assert lib.ina219_is_healthy() in (0, 1)


class TestIna219BusOwnership:
    """Bus ownership of the monitor.

    The shared I2C bus belongs to synapse_i2c: the monitor holds one reference on it while it is
    initialised and none after a deinit or a failed init (it used to depend on the PPG or the IMU
    having installed the bus first, and to be cut off when either was stopped).
    """

    ESP_ERR_INVALID_STATE = 0x103
    ESP_ERR_TIMEOUT = 0x107

    def test_an_initialised_monitor_holds_exactly_one_reference(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        assert lib.ina_host_bus_refs() == 1

    def test_deinit_gives_the_reference_back(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_deinit()
        assert lib.ina_host_bus_refs() == 0

    def test_a_bus_that_is_not_available_fails_the_init_and_holds_nothing(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_bus_failure(self.ESP_ERR_INVALID_STATE)
        assert lib.ina_host_try_init() == self.ESP_ERR_INVALID_STATE
        assert lib.ina_host_bus_refs() == 0
        assert lib.ina219_is_healthy() == 0

    def test_a_monitor_that_does_not_answer_gives_the_bus_back(self, lib) -> None:
        """The init took a reference, then the first register read failed: it must be released."""
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_read_error(self.ESP_ERR_TIMEOUT)
        assert lib.ina_host_try_init() == self.ESP_ERR_TIMEOUT
        assert lib.ina_host_bus_refs() == 0
        assert lib.ina219_is_healthy() == 0

    def test_a_working_monitor_initialises_again_after_a_failure(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_bus_failure(self.ESP_ERR_INVALID_STATE)
        assert lib.ina_host_try_init() != 0
        lib.ina_host_set_bus_failure(0)
        assert lib.ina_host_try_init() == 0
        assert lib.ina_host_bus_refs() == 1


class TestIna219SelfTest:
    """The self-test reads back what init programmed and checks the rail voltage."""

    ESP_FAIL = -1
    ESP_ERR_INVALID_STATE = 0x103
    ESP_ERR_TIMEOUT = 0x107
    CONFIG, CAL, BUS_V = 0x00, 0x05, 0x02

    @staticmethod
    def _run(lib) -> tuple[int, str]:
        buf = ctypes.create_string_buffer(96)
        rc = lib.ina_host_self_test(buf, 96)
        return rc, buf.value.decode()

    def test_a_freshly_initialised_monitor_passes(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        rc, detail = self._run(lib)
        assert rc == 0, detail
        assert "bus 3.70 V" in detail

    def test_a_config_register_that_lost_its_value_fails(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_register(self.CONFIG, 0x399F)  # the power-on default, not what init wrote
        rc, detail = self._run(lib)
        assert rc == self.ESP_FAIL
        assert "CONFIG reads" in detail

    def test_a_calibration_register_that_lost_its_value_fails(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_register(self.CAL, 0)
        rc, detail = self._run(lib)
        assert rc == self.ESP_FAIL
        assert "CALIBRATION reads" in detail

    def test_the_bits_that_do_not_hold_a_value_are_ignored(self, lib) -> None:
        """CONFIG bit 15 is the reset command, bit 14 is unused, CALIBRATION bit 0 reads 0."""
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_get_register.restype = ctypes.c_uint16
        lib.ina_host_set_register(self.CONFIG, lib.ina_host_get_register(self.CONFIG) ^ 0xC000)
        lib.ina_host_set_register(self.CAL, lib.ina_host_get_register(self.CAL) ^ 0x0001)
        rc, detail = self._run(lib)
        assert rc == 0, detail

    def test_a_factory_test_on_usb_does_not_fail_for_the_missing_battery(self, lib) -> None:
        """The first day flashes and tests on USB with the battery unplugged: the rail reads 0 V."""
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_register(self.BUS_V, 0)
        rc, detail = self._run(lib)
        assert rc == 0, detail
        assert detail.endswith("battery not connected")
        assert len(detail) < 72  # ST_DETAIL_LEN: the reason must not be cut
        lib.ina_host_set_register(self.CAL, 0)  # without a battery the registers still decide
        assert self._run(lib)[0] == self.ESP_FAIL

    def test_the_shunt_is_averaged_over_68_ms(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_get_register.restype = ctypes.c_uint16
        assert (lib.ina_host_get_register(self.CONFIG) >> 3) & 0xF == 0xF

    def test_a_bus_error_is_the_verdict_not_a_pass(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_set_read_error(self.ESP_ERR_TIMEOUT)
        rc, detail = self._run(lib)
        assert rc == self.ESP_ERR_TIMEOUT
        assert "register read" in detail

    def test_an_uninitialised_monitor_is_not_tested(self, lib) -> None:
        if lib is None:
            pytest.skip(
                "host refused to load the freshly built DLL (usually Application Control); the C compile succeeded"
            )
        lib.ina_host_deinit()
        rc, detail = self._run(lib)
        assert rc == self.ESP_ERR_INVALID_STATE
        assert detail == "not initialised"


def _read_once(lib) -> int:
    """One driver read through the glue shim; 0 on success."""
    lib.ina_host_read_once.restype = ctypes.c_int
    return lib.ina_host_read_once()


class _Read:
    """ctypes wrapper for the glue's data getters."""

    def __init__(self, lib) -> None:
        self.lib = lib
        self.lib.ina_host_read_once.restype = ctypes.c_int
        self.lib.ina_host_bus_v.restype = ctypes.c_float
        self.lib.ina_host_current_a.restype = ctypes.c_float
        self.lib.ina_host_power_w.restype = ctypes.c_float

    def __call__(self) -> dict[str, float]:
        assert _read_once(self.lib) == 0, "the glue read must succeed on a clean bus"
        return {
            "bus_voltage_v": float(self.lib.ina_host_bus_v()),
            "current_a": float(self.lib.ina_host_current_a()),
            "power_w": float(self.lib.ina_host_power_w()),
        }


def _read(lib) -> dict[str, float]:
    return _Read(lib)()
