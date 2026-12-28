"""MVP-3.5: the simulated sensors, through the real radio service, to the report of the phone's zip.

``sensor_sim.c`` is polled like the scheduler polls a driver and its samples go through the C research
service, the SDK decoder and the worker's analysis. Known answer: 75 bpm everywhere, nothing lost. It
proves the software of the chain on this host, not a radio.
"""

from __future__ import annotations

import ctypes
import os
import struct

import numpy as np
import pytest
from synapse_device.codec import RawStream, decode_frame

from scripts.averyn_report import analyse
from tests.firmware_host import COMMON, ROOT, build, try_load

SENSORS = COMMON / "sensors"
HOST = ROOT / "tests" / "firmware_host"
START_US = 5_000_000
SECONDS = 60
NEVER = (0, 0)


@pytest.fixture(scope="module")
def sim() -> ctypes.CDLL:
    lib = try_load(
        build(
            ROOT / "build" / f"firmware_host_sim_{os.getpid()}",
            [
                HOST / "host_glue_sim.c",
                SENSORS / "sensor_sim.c",
                SENSORS / "ppg_dsp.c",
                COMMON / "ble" / "synapse_raw_frame.c",
                ROOT / "firmware" / "esp32_band" / "ble" / "ble_research_service.c",
            ],
            cpp_sources=[SENSORS / "ppg_sqi.cpp", SENSORS / "ppg_processor.cpp"],
            extra_includes=[
                str(COMMON / "ble"),
                str(ROOT / "firmware" / "esp32_band" / "ble"),
            ],
            defines=["CONFIG_SYNAPSE_KIT2=1", "BENCH_MAX_FRAMES=2048"],
        )
    )
    if lib is None:
        pytest.skip("OS policy blocked loading the freshly built library; the compile succeeded")
    lib.sim_host_run.argtypes = [ctypes.c_int64] * 4
    lib.sim_host_run.restype = None
    lib.sim_host_band_hr.restype = ctypes.c_float
    return lib


def _record(sim: ctypes.CDLL, stall: tuple[int, int] = NEVER) -> list[bytes]:
    sim.sim_host_open()
    sim.sim_host_run(START_US, START_US + SECONDS * 1_000_000 - 1, *stall)
    buffer = (ctypes.c_uint8 * 244)()
    frames = []
    for i in range(sim.synapse_host_bench_frame_count()):
        n = sim.synapse_host_bench_copy_frame(i, buffer, 244)
        frames.append(bytes(buffer[:n]))
    return frames


@pytest.mark.parametrize("stall", [NEVER, (START_US + 20_000_000, START_US + 21_000_000)])
def test_every_sample_comes_once_on_its_own_grid(sim: ctypes.CDLL, stall: tuple[int, int]) -> None:
    """A second without polls neither loses nor repeats a sample: the ones that were due come late."""
    frames = _record(sim, stall)
    assert sim.sim_host_ecg_samples() == (SECONDS * 1000 - 20) // 2 + 1  # up to the last poll
    assert sim.sim_host_ppg_samples() == SECONDS * 50
    for stream, period_us in ((RawStream.ECG, 2000), (RawStream.PPG, 20_000)):
        due = START_US
        sequence = 0
        for header, values in map(decode_frame, frames):
            if header.stream != stream:
                continue
            assert (header.timestamp_us, header.sequence, header.dropped) == (due, sequence, 0)
            due += header.sample_count // (2 if stream is RawStream.PPG else 1) * period_us
            sequence += 1
        assert sequence > 100


def test_the_phone_reports_75_bpm_in_every_light_and_no_loss(sim: ctypes.CDLL) -> None:
    frames = _record(sim)
    sidecar = b"".join(
        struct.pack("<Hq", len(f), 2_000_000_000 + i * 60_000_000) + f for i, f in enumerate(frames)
    )
    report = analyse(sidecar)
    assert set(report["streams"]) >= {"ecg", "ppg", "ppg_green", "acc", "gyro"}
    assert "mag" not in report["streams"]
    assert "power" not in report["streams"]
    assert all(
        (s["lost_frames"], s["dropped_samples"]) == (0, 0) for s in report["streams"].values()
    )
    assert report["rejected_frames"] == 0
    assert report["heart_rate"]
    for window in report["heart_rate"]:
        for light in ("hr_ecg_bpm", "hr_infrared_bpm", "hr_green_bpm"):
            assert window[light] == pytest.approx(75.0, abs=1.0), (light, window)
        assert window["motion_mg"] == pytest.approx(0.0, abs=1.0)


def test_the_band_itself_says_75(sim: ctypes.CDLL) -> None:
    """The figure of the standard heart-rate service: the one Averyn shows while it records."""
    _record(sim)
    assert sim.sim_host_band_hr() == pytest.approx(75.0, abs=1.0)


def test_the_r_wave_is_one_millivolt(sim: ctypes.CDLL) -> None:
    ecg = np.concatenate(
        [v for h, v in map(decode_frame, _record(sim)) if h.stream == RawStream.ECG]
    )
    assert (ecg.min(), ecg.max()) == (0, 1000)  # microvolts on the wire
