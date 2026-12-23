"""Host tests of the Kit 2.0 drivers against simulated chips.

``ecg_max3000x.c``, ``imu_icm42688.c`` and the green-LED path of ``ppg_max30102.cpp`` are compiled as
they are and run against register files (``host_glue_kit2.c``). The register facts come from the
datasheets, so this proves the drivers do what the datasheets say, not that a real chip agrees.
"""

from __future__ import annotations

import ctypes
import os

import numpy as np
import pytest

from tests.firmware_host import COMMON, ROOT, build, try_load

SENSORS = COMMON / "sensors"
OK, NOT_FOUND, BAD_RESPONSE = 0, 0x105, 0x108
PERIOD_US = 2000
LATENCY_US = 32313
UV_PER_CODE = 1e6 / (131072 * 20)


@pytest.fixture(scope="module")
def fw() -> ctypes.CDLL:
    lib = try_load(
        build(
            ROOT / "build" / f"firmware_host_kit2_{os.getpid()}",
            [
                ROOT / "tests" / "firmware_host" / "host_glue_kit2.c",
                SENSORS / "ecg_max3000x.c",
                SENSORS / "imu_icm42688.c",
            ],
            cpp_sources=[SENSORS / "ppg_max30102.cpp"],
        )
    )
    if lib is None:
        pytest.skip("OS policy blocked loading the freshly built library; the compile succeeded")
    lib.ecg_sim_get.restype = ctypes.c_uint32
    lib.imu_lost.restype = ctypes.c_uint32
    return lib


class Ecg:
    """One simulated band: push samples, poll like the scheduler does."""

    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        lib.ecg_sim_reset()
        assert lib.ecg_init() == OK

    def poll(self, now_us: int, codes: list[int]) -> tuple[list[int], list[float], int, int]:
        for code in codes:
            self.lib.ecg_sim_push(code)
        ts, mv = (ctypes.c_int64 * 64)(), (ctypes.c_float * 64)()
        lost, err = ctypes.c_uint32(), ctypes.c_int()
        n = self.lib.ecg_poll(ctypes.c_int64(now_us), ts, mv, ctypes.byref(lost), ctypes.byref(err))
        return list(ts[:n]), list(mv[:n]), lost.value, err.value


@pytest.fixture
def ecg(fw: ctypes.CDLL) -> Ecg:
    return Ecg(fw)


# --- ECG ------------------------------------------------------------------------------------------


def test_the_ecg_is_configured_for_the_rate_of_the_contract(ecg: Ecg) -> None:
    gen, cfg = ecg.lib.ecg_sim_get(0x10), ecg.lib.ecg_sim_get(0x15)
    assert ((gen >> 20) & 3, (cfg >> 22) & 3) == (1, 0)  # FMSTR 01 + ECG_RATE 00 = 500 sps
    assert (gen >> 19) & 1 == 1  # channel on
    assert (gen >> 8) & 0x37 == 0x12  # DC lead-off on, 10 nA
    assert gen & 0x33 == 0x13  # both inputs biased: two electrodes, no RLD
    assert (cfg >> 16) & 3 == 0  # gain 20: the scale the driver divides by
    assert ecg.lib.ecg_sim_get(0x14) == 0  # input switches closed


def test_codes_become_millivolts_with_their_sign(ecg: Ecg) -> None:
    _ts, mv, lost, _err = ecg.poll(1_000_000, [0, 2621, -2621, 0x1FFFF, -0x20000])
    assert lost == 0
    expected = np.array([0, 2621, -2621, 0x1FFFF, -0x20000]) * UV_PER_CODE / 1000
    assert mv == pytest.approx(expected, rel=1e-5, abs=1e-6)
    assert mv[1] == pytest.approx(1.0, abs=1e-3)  # 1 mV at the electrodes


def test_the_fifo_is_never_read_past_its_last_sample(ecg: Ecg) -> None:
    ecg.poll(1_000_000, list(range(10)))
    assert ecg.lib.ecg_sim_reads_past_end() == 0
    _ts, _mv, _lost, err = ecg.poll(1_020_000, [])
    assert err == NOT_FOUND  # nothing new is not an error


def test_the_stamps_are_the_instant_at_the_electrodes(ecg: Ecg) -> None:
    ts, *_ = ecg.poll(1_000_000, [1, 2, 3])
    assert ts == [1_000_000 - LATENCY_US - k * PERIOD_US for k in (2, 1, 0)]


def test_the_poll_jitter_does_not_reach_the_sample_times(ecg: Ecg) -> None:
    """A crystal 50 ppm fast, polls up to 15 ms late: the spacing stays that of the crystal."""
    rng = np.random.default_rng(1)
    true_period = PERIOD_US * (1 - 50e-6)
    stamps: list[int] = []
    pushed = 0
    for k in range(1, 6000):  # 2 minutes
        now = int(1_000_000 + k * 20_000 + rng.uniform(0, 15_000))
        ready = int((now - 1_000_000) / true_period)
        ts, _mv, lost, _err = ecg.poll(now, [k] * (ready - pushed))
        assert lost == 0
        pushed = ready
        stamps += ts
    t = np.array(stamps, dtype=float)
    assert (np.diff(t) > 0).all()
    truth = np.arange(1, len(t) + 1) * true_period
    error = (t - truth)[2000:]
    assert np.ptp(error) < 500  # us: stamping from the poll time would give 2000
    # R-R intervals, what the ECG is for: 0.8 s apart
    rr = t[2400::400] - t[2000:-400:400]
    assert np.std(rr) < 150


def test_an_overflow_is_a_counted_hole_not_a_shift(ecg: Ecg) -> None:
    before, *_ = ecg.poll(1_000_000, [1] * 10)
    ecg.lib.ecg_sim_overflow()
    ts, _mv, _lost, err = ecg.poll(1_100_000, [])
    assert (ts, err) == ([], BAD_RESPONSE)
    assert ecg.lib.ecg_sim_fifo_resets() == 1
    after, _mv, lost, _err = ecg.poll(1_120_000, [2] * 10)
    # 120 ms passed, 60 periods: 10 samples arrived, 50 did not
    assert lost == 50
    assert after[0] - before[-1] == (lost + 1) * PERIOD_US


@pytest.mark.parametrize("line", [1, 2], ids=["stuck high", "stuck low"])
def test_a_dead_data_line_is_an_error_not_a_flat_ecg(ecg: Ecg, line: int) -> None:
    ecg.lib.ecg_sim_line(line)
    ts, _mv, _lost, err = ecg.poll(1_000_000, [5] * 10)
    assert (ts, err) == ([], BAD_RESPONSE)


def test_lead_off_and_a_frozen_input_are_reported(ecg: Ecg) -> None:
    ecg.poll(1_000_000, [1, 2])
    assert ecg.lib.ecg_lead_off() == 0
    ecg.lib.ecg_sim_set(0x01, 0x08)  # LDOFF_PH
    ecg.poll(1_020_000, [3, 4])
    assert ecg.lib.ecg_lead_off() == 1
    assert ecg.lib.ecg_stuck() == 0
    for k in range(110):
        ecg.poll(1_040_000 + k * 20_000, [7] * 10)
    assert ecg.lib.ecg_stuck() == 1
    ecg.poll(4_000_000, [8])
    assert ecg.lib.ecg_stuck() == 0


@pytest.mark.parametrize(
    ("reg", "value"), [(0x0F, 0x000000), (0x01, 1 << 8)], ids=["no chip", "PLL never locks"]
)
def test_the_ecg_refuses_to_start_without_a_chip_or_a_clock(
    fw: ctypes.CDLL, reg: int, value: int
) -> None:
    fw.ecg_sim_reset()
    fw.ecg_sim_set(reg, value)
    assert fw.ecg_init() != OK
    assert fw.ecg_sim_is_open() == 0  # the bus is given back


def test_the_ecg_self_test_sees_a_lost_configuration(ecg: Ecg) -> None:
    detail = ctypes.create_string_buffer(96)
    assert ecg.lib.ecg_self_test(detail, ctypes.c_size_t(96)) == OK, detail.value
    ecg.lib.ecg_sim_set(0x10, 0)  # a brown-out put the reset value back
    assert ecg.lib.ecg_self_test(detail, ctypes.c_size_t(96)) != OK


# --- IMU ------------------------------------------------------------------------------------------


def _set_axes(fw: ctypes.CDLL, counts: list[int]) -> None:
    for i, value in enumerate(np.array(counts, dtype=">i2").tobytes()):
        fw.i2c_sim_set(0x68, 0x1F + i, value)


def test_the_imu_scales_big_endian_counts_and_removes_the_bias(fw: ctypes.CDLL) -> None:
    fw.i2c_sim_reset()
    assert fw.imu_init(8, 500, 50) == OK
    assert fw.i2c_sim_get(0x68, 0x50) == 0x28  # 8 g, 100 Hz
    assert fw.i2c_sim_get(0x68, 0x4F) == 0x48  # 500 dps, 100 Hz
    assert fw.i2c_sim_get(0x68, 0x4E) == 0x0F  # both sensors on, low noise
    _set_axes(fw, [4096, -4096, 4506, 6554, 0, -6554])
    v = (ctypes.c_float * 9)()
    assert fw.imu_read(v) == OK
    assert list(v[:3]) == pytest.approx([1.0, -1.0, 1.0], abs=1e-3)  # 1.1 g minus the 0.1 g bias
    assert list(v[3:6]) == pytest.approx(np.deg2rad([100, 0, -100]), abs=1e-3)
    assert list(v[6:]) == [0.0, 0.0, 0.0]


def test_an_imu_poll_lost_on_the_bus_is_counted(fw: ctypes.CDLL) -> None:
    fw.i2c_sim_reset()
    assert fw.imu_init(8, 500, 50) == OK
    fw.i2c_sim_fail(1)
    assert fw.imu_read((ctypes.c_float * 9)()) != OK
    assert (fw.imu_lost(), fw.imu_lost()) == (1, 0)


def test_a_clone_or_a_wrong_range_is_refused_and_leaves_the_bus(fw: ctypes.CDLL) -> None:
    fw.i2c_sim_reset()
    fw.imu_deinit()
    refs = fw.i2c_sim_refs()
    fw.i2c_sim_set(0x68, 0x75, 0x05)  # a part sold as ICM-42688-P with another register map
    assert fw.imu_init(8, 500, 50) == NOT_FOUND
    fw.i2c_sim_reset()
    for bad in [(3, 500, 50), (8, 300, 50), (8, 500, 0), (8, 500, 200)]:
        assert fw.imu_init(*bad) != OK
    assert fw.i2c_sim_refs() == refs


def test_the_imu_self_test_wants_one_g_at_rest(fw: ctypes.CDLL) -> None:
    fw.i2c_sim_reset()
    assert fw.imu_init(8, 500, 50) == OK
    detail = ctypes.create_string_buffer(128)
    _set_axes(fw, [0, 0, 4096, 0, 0, 0])
    assert fw.imu_self_test(detail, ctypes.c_size_t(128)) == OK, detail.value
    _set_axes(fw, [0, 0, 0, 0, 0, 0])
    assert fw.imu_self_test(detail, ctypes.c_size_t(128)) != OK


# --- PPG ------------------------------------------------------------------------------------------


def _ppg_sample(fw: ctypes.CDLL, codes: list[int]) -> list[float]:
    raw = b"".join(c.to_bytes(3, "big") for c in codes)
    fw.ppg_sim_fifo(raw, len(raw))
    fw.i2c_sim_set(0x57, 0x04, 1)  # one sample waiting
    v = (ctypes.c_float * 3)()
    assert fw.ppg_read(ctypes.c_int64(1_000_000), v) == OK
    return list(v)


def test_the_green_led_is_the_third_slot(fw: ctypes.CDLL) -> None:
    fw.i2c_sim_reset()
    assert fw.ppg_init(0x20) == OK
    assert fw.i2c_sim_get(0x57, 0x09) == 0x07  # multi-LED mode
    assert (fw.i2c_sim_get(0x57, 0x11), fw.i2c_sim_get(0x57, 0x12)) == (0x21, 0x03)
    assert fw.i2c_sim_get(0x57, 0x0E) == fw.i2c_sim_get(0x57, 0x0F) == 0x20
    assert _ppg_sample(fw, [100_000, 120_000, 7_000]) == [100_000, 120_000, 7_000]


def test_without_green_the_ppg_is_the_old_two_channel_one(fw: ctypes.CDLL) -> None:
    fw.i2c_sim_reset()
    assert fw.ppg_init(0) == OK
    assert fw.i2c_sim_get(0x57, 0x09) == 0x03  # SpO2 mode
    assert _ppg_sample(fw, [100_000, 120_000]) == [100_000, 120_000, 0]
