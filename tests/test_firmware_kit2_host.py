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


PPG_PERIOD_US = 20_000


def _ppg_poll(fw: ctypes.CDLL, now_us: float, waiting: int) -> list[int]:
    """One poll that finds ``waiting`` samples (more than 32: the FIFO rolled over)."""
    in_fifo = min(waiting, 32)
    fw.ppg_sim_fifo(bytes(9 * in_fifo), 9 * in_fifo)
    fw.i2c_sim_set(0x57, 0x04, waiting & 0x1F)
    ts = (ctypes.c_int64 * 32)()
    n = fw.ppg_poll(ctypes.c_int64(int(now_us)), ts)
    return list(ts[:n]) if n >= 0 else []


def _ppg_start(fw: ctypes.CDLL, polls: int = 100) -> tuple[int, int]:
    """A running stream, one sample per poll. Returns (time of the last poll, its stamp)."""
    fw.i2c_sim_reset()
    assert fw.ppg_init(0x20) == OK
    stamps = [_ppg_poll(fw, k * PPG_PERIOD_US, 1) for k in range(1, polls + 1)]
    assert fw.ppg_lost() == 0
    return polls * PPG_PERIOD_US, stamps[-1][0]


@pytest.mark.parametrize("clock_error", [-0.01, -0.005, 0.0, 0.005, 0.01])
def test_the_ppg_pulse_intervals_do_not_carry_the_beat_of_the_two_clocks(
    fw: ctypes.CDLL, clock_error: float
) -> None:
    """Constant pulses on a sensor whose oscillator is off, polled late.

    Stamped with the poll time the same run gives a false RMSSD of 13 to 18 ms at 0.5 to 1 %. The
    counted timeline leaves 6 to 8 ms: known debt, to be measured on a real chip.
    """
    fw.i2c_sim_reset()
    assert fw.ppg_init(0x20) == OK
    rng = np.random.default_rng(3)
    taken = np.arange(1, 6000) * PPG_PERIOD_US * (1 + clock_error) + 3000
    stamps: list[int] = []
    for k in range(1, 5800):
        now = k * PPG_PERIOD_US + rng.uniform(0, 1500)
        waiting = int(np.searchsorted(taken, now)) - len(stamps)
        if waiting:
            stamps += _ppg_poll(fw, now, waiting)
    assert fw.ppg_lost() == 0
    assert np.all(np.diff(stamps) > 0)
    pulses = np.interp(np.arange(20e6, 110e6, 850_000), taken[: len(stamps)], stamps)
    rmssd_ms = np.sqrt(np.mean(np.diff(pulses, 2) ** 2)) / 1000
    assert rmssd_ms < 9.0


def test_a_late_ppg_poll_does_not_move_the_timeline(fw: ctypes.CDLL) -> None:
    now, last = _ppg_start(fw)
    burst = _ppg_poll(fw, now + 5 * PPG_PERIOD_US + 15_000, 5)
    assert np.diff([last, *burst]).tolist() == pytest.approx([PPG_PERIOD_US] * 5, abs=500)
    assert fw.ppg_lost() == 0


def test_a_poll_later_than_the_whole_ppg_fifo_is_a_counted_hole(fw: ctypes.CDLL) -> None:
    """35 samples waiting: 32 were overwritten and the pointers show 3."""
    now, last = _ppg_start(fw)
    burst = _ppg_poll(fw, now + 35 * PPG_PERIOD_US, 35)
    assert len(burst) == 3
    assert burst[-1] - last == pytest.approx(35 * PPG_PERIOD_US, abs=PPG_PERIOD_US)
    assert fw.ppg_lost() == 32


def test_a_full_ppg_fifo_counts_the_overflow_once(fw: ctypes.CDLL) -> None:
    now, last = _ppg_start(fw)
    fw.i2c_sim_set(0x57, 0x05, 7)  # OVF_COUNTER
    now += 39 * PPG_PERIOD_US
    burst = _ppg_poll(fw, now, 32)
    assert (len(burst), burst[-1]) == (32, now)
    assert burst[0] > last
    assert fw.ppg_lost() == 7


def test_after_a_failed_ppg_burst_the_stream_is_on_time_again(fw: ctypes.CDLL) -> None:
    now, last = _ppg_start(fw)
    fw.ppg_sim_fail_at(9)  # the second of three samples
    assert _ppg_poll(fw, now + 3 * PPG_PERIOD_US, 3) == []
    fw.ppg_sim_fail_at(-1)
    now += 4 * PPG_PERIOD_US
    assert _ppg_poll(fw, now, 1) == [now]
    assert now > last
    assert fw.ppg_lost() == 3
