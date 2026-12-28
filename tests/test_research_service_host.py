"""Host-side syntax and logic gate for the Synapse Research Service.

firmware/esp32_band/ble/ble_research_service.c can only be fully built by
ESP-IDF, but leaving it unverified until the first `idf.py build` means the
toolchain installation and the first syntax check happen at the same moment,
with no way to tell a driver bug from a typo.

This test compiles the file against the NimBLE/ESP-IDF stubs in
tests/firmware_host/stubs with `-Wall -Wextra -Werror`, and links it with the
raw-frame codec. It has already earned its keep: it caught an implicit
int -> uint8_t truncation of the unit-scale constants (1000 -> 232) that would
have silently corrupted every quantised sample, and a missing <stdbool.h>.

A missing C compiler is a hard failure (``tests.firmware_host.build``
asserts), never a skip: a compile gate that skips cannot fail. The only
permitted skip is an OS policy that refuses to load the freshly built library
(Windows Application Control); such a skip is not a pass — scripts/host_c_gate.py
turns it into a red CI step, and the module must be replayed in the gate's
Linux container, where zero skips are expected.
"""

from __future__ import annotations

import ctypes
import os
import re

import numpy as np
import pytest

from synapse24.hardware.raw_codec import (  # noqa: E402
    RawFormat,
    RawHeader,
    RawStream,
)
from tests.firmware_host import COMMON, ROOT, run_compiler, try_load  # noqa: E402

BAND_BLE = ROOT / "firmware" / "esp32_band" / "ble"
GLUE = ROOT / "tests" / "firmware_host" / "host_glue_research.c"
STUBS = ROOT / "tests" / "firmware_host" / "stubs"

# Compiled with -Wall -Wextra -Werror, so a warning in this translation unit
# is a test failure.
SOURCES = [
    BAND_BLE / "ble_research_service.c",
    COMMON / "ble" / "synapse_raw_frame.c",
    GLUE,
]

INCLUDES = [
    "-Itests/firmware_host/stubs",
    "-Ifirmware/esp32_band/ble",
    "-Ifirmware/common/ble",
]

REQUIRED_STUB_HEADERS = [
    "esp_err.h",
    "esp_log.h",
    "esp_timer.h",
    "sensor_scheduler.h",
    "host/ble_hs.h",
    "host/ble_gatt.h",
    "host/ble_uuid.h",
    "host/ble_hs_mbuf.h",
    "services/gap/ble_svc_gap.h",
    "services/gatt/ble_svc_gatt.h",
    "synapse_power.h",
]

# Header set the research service includes directly. A stub that is not in this
# list is dead weight, and an include without a stub is a silently skipped gate.
SERVICE_INCLUDES = {
    "esp_err.h",
    "esp_log.h",
    "esp_timer.h",
    "sensor_scheduler.h",
    "host/ble_hs.h",
    "host/ble_gatt.h",
    "host/ble_uuid.h",
    "host/ble_hs_mbuf.h",
    "services/gap/ble_svc_gap.h",
    "services/gatt/ble_svc_gatt.h",
    "ble_research_service.h",
    "synapse_raw_frame.h",
    "synapse_power.h",
}


def _compiler() -> list[str]:
    """Locate a C compiler as a command list, or fail the gate.

    The gate must not silently disappear, so this never returns None: the
    fallback is `python -m ziglang cc` for an interpreter that has ziglang
    installed (`uv sync --group dev`). A compile gate that skips is not a gate.
    """
    from tests.firmware_host import _find

    found = _find("gcc", "cc", "clang")
    if found is None:
        pytest.fail("no C compiler available (install gcc/clang, or `uv sync --group dev`)")
        return []
    return found


@pytest.fixture(scope="module")
def service(tmp_path_factory: pytest.TempPathFactory):
    return _build_service(tmp_path_factory.mktemp("research_svc"))


@pytest.fixture(scope="module")
def kit2_service(tmp_path_factory: pytest.TempPathFactory):
    """The same service as the band-kit2 image compiles it."""
    return _build_service(tmp_path_factory.mktemp("research_svc_kit2"), "-DCONFIG_SYNAPSE_KIT2=1")


def _build_service(out, *defines: str):
    cc = _compiler()
    assert cc, "no C compiler available"

    objs = []
    for idx, src in enumerate(SOURCES):
        obj = out / f"{idx}_{src.stem}.o"
        run_compiler(
            [
                *cc,
                "-std=c99",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fPIC",
                *defines,
                *INCLUDES,
                "-c",
                str(src),
                "-o",
                str(obj),
            ]
        )
        objs.append(str(obj))

    lib = out / ("research.dll" if os.name == "nt" else "research.so")
    run_compiler([*cc, "-shared", "-o", str(lib), *objs])
    assert lib.is_file(), f"linker produced no library at {lib}"
    lib_handle = try_load(lib)
    if lib_handle is None:
        pytest.skip(
            "OS policy blocked loading the freshly built library; the compile "
            "succeeded, which is what this gate proves here"
        )
    return lib_handle


def test_research_service_compiles_against_stubs(service: ctypes.CDLL) -> None:
    service.synapse_host_smoke_main.restype = ctypes.c_int
    service.synapse_host_smoke_main.argtypes = []
    assert service.synapse_host_smoke_main() == 0


def test_research_service_uses_the_shared_codec(service: ctypes.CDLL) -> None:
    """The service must not carry a second, diverging frame implementation."""
    service.synapse_raw_max_samples.restype = ctypes.c_uint16
    service.synapse_raw_max_samples.argtypes = [ctypes.c_uint8]
    assert int(service.synapse_raw_max_samples(0x02)) == (244 - 12) // 2


def test_submit_before_init_is_safe(service: ctypes.CDLL) -> None:
    """The API is called from a FreeRTOS task; NULL must be a no-op."""
    service.synapse_research_service_submit.restype = None
    service.synapse_research_service_submit.argtypes = [ctypes.c_void_p]
    service.synapse_research_service_submit(None)


def test_stubs_cover_the_includes_the_service_uses() -> None:
    """Every include must have a stub, and every stub must still be needed."""
    source = (BAND_BLE / "ble_research_service.c").read_text(encoding="utf-8")
    header = (BAND_BLE / "ble_research_service.h").read_text(encoding="utf-8")

    for include in SERVICE_INCLUDES:
        if include in ("ble_research_service.h", "synapse_raw_frame.h"):
            continue
        included = f'"{include}"' in source or f'"{include}"' in header
        assert included, f"the research service no longer includes {include}"

    for stub in REQUIRED_STUB_HEADERS:
        assert (STUBS / stub).is_file(), f"stub missing: {stub}"

    # Guards against editing the header and forgetting the stub it needs.
    assert "sensor_sample_t" in header, "the header must forward the sample type"


def test_unit_scale_constants_fit_their_field() -> None:
    """unit_scale is uint16_t because the scale reaches 1000.

    Regression guard: this was uint8_t, which truncated 1000 to 232 and
    silently corrupted every quantised ECG/IMU sample.
    """
    header = (BAND_BLE / "ble_research_service.h").read_text(encoding="utf-8")
    assert "uint16_t unit_scale" in header
    source = (BAND_BLE / "ble_research_service.c").read_text(encoding="utf-8")
    assert "synapse_research_unit_t" in header  # enum must exist on both sides
    for constant in (
        "SYNAPSE_RESEARCH_UNIT_UV",
        "SYNAPSE_RESEARCH_UNIT_MG",
        "SYNAPSE_RESEARCH_UNIT_MRAD_S",
        "SYNAPSE_RESEARCH_UNIT_CUT",
    ):
        assert constant in header, f"{constant} must be declared"
        assert constant in source, f"{constant} must be used by the stream table"


# ---------------------------------------------------------------------------
# Behavioural bench: the service must TRANSMIT, and only under all three
# preconditions (transmitting, connected, subscribed).
#
# Before the pre-hardware closure increment all three were permanently false
# on the real firmware: the research service registered its characteristics
# and emitted nothing, and no test noticed because every existing gate proved
# compilation, idempotence and NULL-safety — never transmission. These tests
# drive the public API through the glue and decode the captured notifications
# with the host codec, so a regression to "compiles but silent" now fails CI.
# ---------------------------------------------------------------------------

_MODE_TRANSMITTING = 0x01
_MODE_CONNECTED = 0x02
_MODE_BIO_ENABLED = 0x04
_MODE_POWER_ENABLED = 0x08
_MODE_SUBSCRIBE_PATH = 0x10


def _bind_bench(service: ctypes.CDLL) -> None:
    service.synapse_host_bench_reset.restype = ctypes.c_int
    service.synapse_host_bench_reset.argtypes = []
    service.synapse_host_bench_run.restype = ctypes.c_int
    service.synapse_host_bench_run.argtypes = [ctypes.c_int, ctypes.c_int]
    service.synapse_host_bench_run_subscribe_ecg.restype = ctypes.c_int
    service.synapse_host_bench_run_subscribe_ecg.argtypes = []
    service.synapse_host_bench_frame_count.restype = ctypes.c_int
    service.synapse_host_bench_frame_count.argtypes = []
    service.synapse_host_bench_frame_len.restype = ctypes.c_int
    service.synapse_host_bench_frame_len.argtypes = [ctypes.c_int]
    service.synapse_host_bench_copy_frame.restype = ctypes.c_int
    service.synapse_host_bench_copy_frame.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    service.synapse_host_bench_dropped_frames.restype = ctypes.c_uint32
    service.synapse_host_bench_dropped_frames.argtypes = []
    service.synapse_host_bench_ring_overflow.restype = ctypes.c_uint32
    service.synapse_host_bench_ring_overflow.argtypes = []
    service.synapse_host_bench_power_dropped.restype = ctypes.c_uint32
    service.synapse_host_bench_power_dropped.argtypes = []
    service.synapse_host_bench_set_mtu.restype = None
    service.synapse_host_bench_set_mtu.argtypes = [ctypes.c_uint16]
    service.synapse_host_bench_set_stack_mtu.restype = None
    service.synapse_host_bench_set_stack_mtu.argtypes = [ctypes.c_uint16]
    service.synapse_host_bench_set_notify_fail_every.restype = None
    service.synapse_host_bench_set_notify_fail_every.argtypes = [ctypes.c_int]
    service.synapse_host_bench_set_exhaust_mbuf.restype = None
    service.synapse_host_bench_set_exhaust_mbuf.argtypes = [ctypes.c_int]
    service.synapse_host_bench_double_free.restype = ctypes.c_uint32
    service.synapse_host_bench_double_free.argtypes = []
    service.synapse_host_bench_notify_rejected.restype = ctypes.c_uint32
    service.synapse_host_bench_notify_rejected.argtypes = []
    service.synapse_host_bench_submit_at.restype = None
    service.synapse_host_bench_submit_at.argtypes = [ctypes.c_int, ctypes.c_int64]
    service.synapse_host_bench_stale_samples.restype = ctypes.c_uint32
    service.synapse_host_bench_stale_samples.argtypes = []
    service.synapse_host_bench_submit_after_loss.restype = None
    service.synapse_host_bench_submit_after_loss.argtypes = [
        ctypes.c_int,
        ctypes.c_int64,
        ctypes.c_uint16,
    ]
    service.synapse_host_bench_submit_seq.restype = None
    service.synapse_host_bench_submit_seq.argtypes = [
        ctypes.c_int,
        ctypes.c_int64,
        ctypes.c_uint16,
    ]
    service.synapse_host_bench_upstream_lost.restype = ctypes.c_uint32
    service.synapse_host_bench_upstream_lost.argtypes = []
    service.synapse_host_bench_open.restype = None
    service.synapse_host_bench_open.argtypes = []
    service.synapse_host_bench_epoch_wraps.restype = ctypes.c_uint32
    service.synapse_host_bench_epoch_wraps.argtypes = []
    service.synapse_host_bench_run_imu_subset.restype = ctypes.c_int
    service.synapse_host_bench_run_imu_subset.argtypes = [ctypes.c_int, ctypes.c_int]


def _stream_values(frames: list[tuple[RawHeader, np.ndarray]]) -> dict[int, int]:
    """Delivered sample VALUES (channel-minor) per stream id."""
    values: dict[int, int] = {}
    for header, samples in frames:
        values[header.stream] = values.get(header.stream, 0) + samples.size
    return values


def _decoded_frames(service: ctypes.CDLL) -> list[tuple[RawHeader, np.ndarray]]:
    """Capture every notification and decode it with the host codec."""
    from synapse24.hardware.raw_codec import decode_frame

    count = service.synapse_host_bench_frame_count()
    frames = []
    for i in range(count):
        length = service.synapse_host_bench_frame_len(i)
        assert length > 0, f"frame {i} has no bytes"
        buf = ctypes.create_string_buffer(length)
        copied = service.synapse_host_bench_copy_frame(i, buf, length)
        assert copied == length
        frames.append(decode_frame(bytes(buf.raw[:length])))
    return frames


def _sent_with_green(lib: ctypes.CDLL) -> dict[int, list[tuple[RawHeader, np.ndarray]]]:
    _bind_bench(lib)
    lib.synapse_host_bench_reset()
    lib.synapse_research_service_set_stream_enabled(int(RawStream.PPG_GREEN), True)
    lib.synapse_host_bench_run(_MODE_TRANSMITTING | _MODE_CONNECTED | _MODE_BIO_ENABLED, 70)
    by_stream: dict[int, list[tuple[RawHeader, np.ndarray]]] = {}
    for header, samples in _decoded_frames(lib):
        by_stream.setdefault(header.stream, []).append((header, samples))
    return by_stream


def test_kit2_sends_the_green_led_and_no_magnetometer(kit2_service: ctypes.CDLL) -> None:
    sent = _sent_with_green(kit2_service)
    assert set(sent) == {
        RawStream.ECG,
        RawStream.PPG,
        RawStream.ACC,
        RawStream.GYRO,
        RawStream.PPG_GREEN,
    }
    ((header, samples),) = sent[RawStream.PPG_GREEN]  # 40 samples: one frame of 32
    assert header.sample_format == RawFormat.S32
    assert np.asarray(samples).ravel().tolist() == [7000 + i for i in range(32)]
    # red and IR keep their two-channel frames
    assert np.asarray(sent[RawStream.PPG][0][1]).ravel()[:2].tolist() == [90000, 105000]


def test_the_smoke_kit_never_sends_a_green_frame(service: ctypes.CDLL) -> None:
    sent = _sent_with_green(service)
    assert RawStream.PPG_GREEN not in sent
    assert RawStream.MAG in sent


def test_service_transmits_when_fully_open(service: ctypes.CDLL) -> None:
    """All preconditions met: the pod must emit decodable raw frames."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    sent = service.synapse_host_bench_run(
        _MODE_TRANSMITTING | _MODE_CONNECTED | _MODE_BIO_ENABLED | _MODE_POWER_ENABLED, 70
    )
    assert sent > 0, "no notifications captured: the research service is silent"

    frames = _decoded_frames(service)
    assert len(frames) == sent

    # Per-stream expectations from init_stream_table(): flush thresholds
    # ECG 64, PPG 16, ACC/GYRO/MAG 32, POWER 1; the bench submits 70/40/80.
    # sample_count counts VALUES (channel-minor): PPG red+IR doubles the
    # count, the IMU sub-streams triple it, POWER quadruples it.
    by_stream: dict[int, list[int]] = {}
    for header, _samples in frames:
        by_stream.setdefault(header.stream, []).append(header.sample_count)

    assert set(by_stream) == {
        RawStream.ECG,
        RawStream.PPG,
        RawStream.ACC,
        RawStream.GYRO,
        RawStream.MAG,
        RawStream.POWER,
    }
    # One frame per threshold hit: ECG 1x64, PPG 2x(16x2), ACC/GYRO/MAG 2x(32x3),
    # POWER 2x(1x4).
    values_per_stream = {stream: sum(v) for stream, v in by_stream.items()}
    assert values_per_stream == {
        RawStream.ECG: 64,
        RawStream.PPG: 64,
        RawStream.ACC: 192,
        RawStream.GYRO: 192,
        RawStream.MAG: 192,
        RawStream.POWER: 8,
    }

    # Wire format per stream must match the contract.
    formats = {int(header.sample_format) for header, _ in frames if header.stream == RawStream.ECG}
    assert formats == {int(RawFormat.S16)}
    formats = {int(header.sample_format) for header, _ in frames if header.stream == RawStream.PPG}
    assert formats == {int(RawFormat.S32)}
    formats = {
        int(header.sample_format) for header, _ in frames if header.stream == RawStream.POWER
    }
    assert formats == {int(RawFormat.S32)}

    # The power frame's first value is the voltage in mV (the glue submits
    # 3700.0f mV; the codec must reproduce exactly what was submitted).
    power_samples = [s for header, s in frames if header.stream == RawStream.POWER]
    assert power_samples[0][0] == 3700
    assert power_samples[0][1] == 120

    # Nothing was lost or silently dropped while streaming.
    assert service.synapse_host_bench_dropped_frames() == 0
    assert service.synapse_host_bench_ring_overflow() == 0


def test_no_transmitting_no_frames(service: ctypes.CDLL) -> None:
    """transmitting=false must silence the service completely."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    sent = service.synapse_host_bench_run(_MODE_CONNECTED | _MODE_BIO_ENABLED, 70)
    assert sent == 0, f"transmitted {sent} frames while transmitting was off"


def test_not_connected_no_frames(service: ctypes.CDLL) -> None:
    """Without a GAP link nothing may leave the pod."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    sent = service.synapse_host_bench_run(_MODE_TRANSMITTING | _MODE_BIO_ENABLED, 70)
    assert sent == 0, f"transmitted {sent} frames without a connection"


def test_not_subscribed_no_frames(service: ctypes.CDLL) -> None:
    """A stream nobody subscribed to is not streamed."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    sent = service.synapse_host_bench_run(_MODE_TRANSMITTING | _MODE_CONNECTED, 70)
    assert sent == 0, f"transmitted {sent} frames with no stream subscribed"


def test_power_stream_transmits_when_subscribed(service: ctypes.CDLL) -> None:
    """The INA219 telemetry path streams only after subscription."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    sent = service.synapse_host_bench_run(
        _MODE_TRANSMITTING | _MODE_CONNECTED | _MODE_POWER_ENABLED, 70
    )
    assert sent == 2, f"expected two 1 Hz power frames, got {sent}"
    frames = _decoded_frames(service)
    streams_seen = {header.stream for header, _ in frames}
    assert streams_seen == {RawStream.POWER}, f"unexpected streams transmitted: {streams_seen}"
    assert all(samples.size == 4 for _, samples in frames)


def test_subscribe_handler_enables_the_stream(service: ctypes.CDLL) -> None:
    """The CCCD route (handle_subscribe) is what the real stack calls."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    sent = service.synapse_host_bench_run_subscribe_ecg()
    assert sent == 1, f"subscription path produced {sent} frames, expected the ECG frame only"
    frames = _decoded_frames(service)
    assert frames[0][0].stream == RawStream.ECG
    assert frames[0][0].sample_count == 64


def test_ring_overflow_is_counted_when_the_link_stalls(service: ctypes.CDLL) -> None:
    """Samples lost to a full ring must be visible, not silently discarded."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    # transmitting + subscribed, but no connection: flush_stream cannot emit,
    # the five-second ring fills, and the extra ECG samples must be counted.
    # The host's sequence-gap check cannot see this loss, so the counter is
    # the only witness.
    service.synapse_host_bench_run(_MODE_TRANSMITTING | _MODE_BIO_ENABLED, _held(500) + 7)
    assert service.synapse_host_bench_ring_overflow() == 7


def _held(rate_hz: int) -> int:
    """Samples a stream keeps while the link refuses everything."""
    header = (BAND_BLE / "ble_research_service.h").read_text(encoding="utf-8")
    seconds = re.search(r"SYNAPSE_RESEARCH_HOLD_S (\d+)u", header)
    assert seconds is not None
    return int(seconds.group(1)) * rate_hz


#: (SENSOR_TYPE_*, stream, rate, channels) of what the bench can submit at a chosen time.
_STALLED = [(0, RawStream.ECG, 500, 1), (1, RawStream.PPG, 50, 2)]


def _stall(service: ctypes.CDLL, kind: int, rate: int, stalled_s: float) -> None:
    """One second of link, a radio that takes nothing for ``stalled_s``, one more second of link."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    edges = (rate, rate + int(stalled_s * rate), 2 * rate + int(stalled_s * rate))
    for i in range(edges[2]):
        if i in edges[:2]:
            service.synapse_host_bench_set_notify_fail_every(1 if i == edges[0] else 0)
        service.synapse_host_bench_submit_at(kind, 1_000_000 + i * 1_000_000 // rate)


def _instants(service: ctypes.CDLL, stream: RawStream, rate: int, channels: int) -> list[int]:
    """The time the host gives to every sample: the stamp of the frame, then one period each."""
    out: list[int] = []
    for n, (header, samples) in enumerate(_decoded_frames(service)):
        assert header.stream == stream
        assert header.sequence == n  # refused frames are retried, never numbered twice
        out += [
            header.timestamp_us + i * 1_000_000 // rate for i in range(samples.size // channels)
        ]
    return out


@pytest.mark.parametrize(("kind", "stream", "rate", "channels"), _STALLED)
def test_a_stall_shorter_than_the_link_timeout_loses_nothing(
    service: ctypes.CDLL, kind: int, stream: RawStream, rate: int, channels: int
) -> None:
    """The link is declared lost after 4 s: until then a radio that stands still must cost no data."""
    _stall(service, kind, rate, 4.5)
    got = _instants(service, stream, rate, channels)
    assert got == [1_000_000 + i * 1_000_000 // rate for i in range(len(got))]
    assert len(got) > 6.5 * rate - 64  # all but the frame still being filled
    assert service.synapse_host_bench_ring_overflow() == 0
    assert all(header.dropped == 0 for header, _ in _decoded_frames(service))


@pytest.mark.parametrize(("kind", "stream", "rate", "channels"), _STALLED)
def test_a_longer_stall_is_a_counted_hole_in_its_own_place(
    service: ctypes.CDLL, kind: int, stream: RawStream, rate: int, channels: int
) -> None:
    """The samples after the hole keep their own time, and open the frame that counts it."""
    _stall(service, kind, rate, 6.0)
    got = _instants(service, stream, rate, channels)
    period = 1_000_000 // rate
    assert all((t - 1_000_000) % period == 0 for t in got)
    steps = np.diff(got) // period
    (hole,) = np.flatnonzero(steps != 1)
    missing = int(steps[hole]) - 1
    assert missing == service.synapse_host_bench_ring_overflow() > 0
    marked = [h for h, _ in _decoded_frames(service) if h.dropped]
    assert [(h.timestamp_us, h.dropped) for h in marked] == [(got[hole + 1], min(missing, 255))]


@pytest.mark.parametrize(
    ("mask", "streams"),
    [
        (0b001, {RawStream.ACC}),
        (0b010, {RawStream.GYRO}),
        (0b100, {RawStream.MAG}),
        (0b101, {RawStream.ACC, RawStream.MAG}),
    ],
)
def test_imu_streams_are_bounded_one_by_one(
    service: ctypes.CDLL, mask: int, streams: set[RawStream]
) -> None:
    """A host may take any subset of acc/gyro/mag; each ring has its own bound.

    600 samples is more than twice what a ring holds: the old code checked only
    the accelerometer ring, so with acc alone the gyro and mag rings were written
    past their end, and with gyro alone the idle acc ring filled and took the
    subscribed stream down with it (counted as link loss).
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_run_imu_subset(mask, 600)

    values = _stream_values(_decoded_frames(service))
    # Flush threshold 32 samples x 3 axes: 18 flushes in 600 samples.
    assert values == {int(s): 18 * 32 * 3 for s in streams}
    # Nothing was subscribed that could not drain, so nothing is a loss.
    assert service.synapse_host_bench_ring_overflow() == 0


def test_a_stalled_imu_counts_one_loss_per_sample_not_per_stream(service: ctypes.CDLL) -> None:
    """All three IMU streams subscribed, link down: the rings fill.

    Each of the samples past the ring is ONE lost IMU sample for the shared
    counter, even though three streams dropped it; the per-stream `dropped` byte
    carries the per-stream count.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    sent = service.synapse_host_bench_run_imu_subset(0b1111, _held(50) + 50)
    assert sent == 0
    assert service.synapse_host_bench_ring_overflow() == 50


# ---------------------------------------------------------------------------
# MTU negotiation: the frame size belongs to the link, not to the 244-byte
# assumption, and every failure path must leave the data queued (or counted),
# never silently gone and never double-freed.
# ---------------------------------------------------------------------------

_MODE_OPEN = _MODE_TRANSMITTING | _MODE_CONNECTED | _MODE_BIO_ENABLED | _MODE_POWER_ENABLED


def test_frames_adapt_to_the_negotiated_mtu(service: ctypes.CDLL) -> None:
    """The negotiated MTU sizes every notification.

    At MTU 23 an ECG frame carries 4 S16 values, at MTU 115 it carries 50, and
    at MTU 247 it caps at the wire limit (116). Whatever the MTU: no
    notification may exceed MTU-3 bytes, no data may be lost, and the total
    delivered payload must not depend on the negotiated value.
    """
    _bind_bench(service)
    totals: dict[int, dict[int, int]] = {}
    for mtu in (23, 115, 247):
        service.synapse_host_bench_reset()
        service.synapse_host_bench_set_mtu(mtu)
        sent = service.synapse_host_bench_run(_MODE_OPEN, 70)
        frames = _decoded_frames(service)
        assert len(frames) == sent
        lengths = [service.synapse_host_bench_frame_len(i) for i in range(sent)]
        assert max(lengths) <= mtu - 3, f"MTU {mtu}: a frame exceeded MTU-3 ({max(lengths)} B)"
        assert service.synapse_host_bench_dropped_frames() == 0, f"MTU {mtu}: frames dropped"
        assert service.synapse_host_bench_ring_overflow() == 0, f"MTU {mtu}: ring overflow"
        assert service.synapse_host_bench_double_free() == 0, f"MTU {mtu}: double free"
        assert service.synapse_host_bench_notify_rejected() == 0, f"MTU {mtu}: stack refused"
        totals[mtu] = _stream_values(frames)

    # Same payload flow at every MTU. POWER is the floor exception: its
    # 4-channel int32 sample cannot fit below MTU 31, so at MTU 23 the samples
    # are countered instead of framed
    # (test_power_stream_is_refused_below_its_mtu_floor).
    assert (
        totals[115]
        == totals[247]
        == {
            RawStream.ECG: 64,
            RawStream.PPG: 64,
            RawStream.ACC: 192,
            RawStream.GYRO: 192,
            RawStream.MAG: 192,
            RawStream.POWER: 8,
        }
    )
    assert {s: v for s, v in totals[23].items() if s != RawStream.POWER} == {
        RawStream.ECG: 64,
        RawStream.PPG: 64,
        RawStream.ACC: 192,
        RawStream.GYRO: 192,
        RawStream.MAG: 192,
    }
    assert RawStream.POWER not in totals[23]

    # A refused notification would leave a sequence hole; this happy path
    # must stream every stream without holes.
    sequences: dict[int, list[int]] = {}
    for header, _ in _decoded_frames(service):
        sequences.setdefault(header.stream, []).append(header.sequence)
    for stream, numbers in sequences.items():
        assert all(b == (a + 1) % 65536 for a, b in zip(numbers, numbers[1:])), (
            f"stream {stream}: sequence hole on the happy path: {numbers}"
        )


def test_power_stream_is_refused_below_its_mtu_floor(service: ctypes.CDLL) -> None:
    """POWER needs MTU 31 (12 header + 3 ATT + 16 for one 4-channel S32 sample).

    Below the floor the stream cannot emit a frame: it must stay queued/countered
    (visible in power_dropped), not crash, and not emit a frame sized for a
    larger link.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_set_mtu(23)
    sent = service.synapse_host_bench_run(
        _MODE_TRANSMITTING | _MODE_CONNECTED | _MODE_POWER_ENABLED, 70
    )
    assert sent == 0, f"MTU 23 emitted {sent} frames that cannot physically fit"
    assert service.synapse_host_bench_power_dropped() > 0, "blocked POWER samples not counted"
    assert service.synapse_host_bench_double_free() == 0


def test_frame_timestamps_travel_with_the_samples(service: ctypes.CDLL) -> None:
    """Stamp the next frame with its own oldest sample, never a reconstruction.

    A partial flush must carry the timestamp of its first sample from the
    ts ring. Never multiply the sample period back: the pod clock is the only
    source of truth for spacing across queueing jitter.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_set_mtu(23)  # 4 ECG values per frame: 16 frames
    service.synapse_host_bench_run(_MODE_TRANSMITTING | _MODE_CONNECTED | _MODE_BIO_ENABLED, 70)
    ecg = [h for h, _s in _decoded_frames(service) if h.stream == RawStream.ECG]
    assert len(ecg) == 16, "expected 64 samples split over 4-value frames (16x4)"
    prev = ecg[0]
    assert prev.timestamp_us > 0
    for header in ecg[1:]:
        # The glue advances the mock clock 2000 us per submitted sample and
        # ECG carries 1 sample value per channel, so the stamp moves by
        # exactly frame_sample_count * 2000 µs.
        expected = prev.timestamp_us + 2000 * prev.sample_count
        assert header.timestamp_us == expected, (
            f"frame stamp {header.timestamp_us} != previous stamp "
            f"{prev.timestamp_us} + {prev.sample_count} samples x 2000 us"
        )
        prev = header


def test_refused_notifications_stay_queued_and_never_double_free(
    service: ctypes.CDLL,
) -> None:
    """The stack refuses every notification (saturated peer queue).

    The service must score a dropped frame, keep the samples queued for the
    next tick (nothing is truly lost), and above all never free the mbuf the
    stack already consumed: that was a heap corruption on hardware.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_set_notify_fail_every(1)
    sent = service.synapse_host_bench_run(_MODE_OPEN, 70)
    assert sent == 0, f"captured {sent} frames while the stack refused everything"
    assert service.synapse_host_bench_dropped_frames() > 0, "refusals not counted"
    assert service.synapse_host_bench_ring_overflow() == 0, (
        "samples should be queued in the ring, not overflowed"
    )
    assert service.synapse_host_bench_double_free() == 0, "the service freed a stack mbuf"


@pytest.mark.parametrize("fail_every", [2, 3])
def test_a_refused_notification_does_not_burn_a_sequence_number(
    service: ctypes.CDLL, fail_every: int
) -> None:
    """A refusal is retried with the same number: no hole, nothing lost.

    Burning the number when the frame was built made a refusal that the next
    tick repairs look like a lost frame to the host. MTU 23 gives many small
    frames, so several attempts fail along the way.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_set_mtu(23)
    service.synapse_host_bench_set_notify_fail_every(fail_every)
    service.synapse_host_bench_run(_MODE_OPEN, 200)
    assert service.synapse_host_bench_dropped_frames() > 0, "the knob refused nothing"

    sequences: dict[int, list[int]] = {}
    ecg: list[int] = []
    for header, samples in _decoded_frames(service):
        sequences.setdefault(header.stream, []).append(header.sequence)
        # a refusal loses nothing, so no frame may claim a loss
        assert header.dropped == 0, f"stream {header.stream}: dropped={header.dropped}"
        if header.stream == RawStream.ECG:
            ecg.extend(int(v) for v in samples)
    assert sequences, "nothing was transmitted"
    for stream, numbers in sequences.items():
        assert numbers == list(range(len(numbers))), f"stream {stream}: {numbers}"
    # the retried frames carry the same samples once, in order (the bench feeds a rising ramp)
    assert ecg, "no ECG delivered"
    assert all(b > a for a, b in zip(ecg, ecg[1:], strict=False)), "ECG repeated or reordered"
    assert service.synapse_host_bench_ring_overflow() == 0


def test_mbuf_exhaustion_counts_drops_and_never_double_frees(service: ctypes.CDLL) -> None:
    """No mbuf available for a notification is the ENOMEM path.

    Nothing may be transmitted, the attempt must be counted, the samples stay
    queued, and the mbuf pool must not be freed twice.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_set_exhaust_mbuf(1)
    service.synapse_host_bench_run(_MODE_OPEN, 70)
    assert service.synapse_host_bench_frame_count() == 0, "frames left without an mbuf"
    assert service.synapse_host_bench_dropped_frames() > 0, "ENOMEM not counted"
    assert service.synapse_host_bench_ring_overflow() == 0
    assert service.synapse_host_bench_double_free() == 0


def test_the_stack_rejects_oversized_notifications(service: ctypes.CDLL) -> None:
    """Belt and suspenders: an honest stack refuses oversized notifications.

    If the service is told an MTU larger than the link's, every notification
    that exceeds MTU-3 is refused; visibility stays truthful (rejected
    counter, no crash, no double free).
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_set_mtu(247)  # what the service believes
    service.synapse_host_bench_set_stack_mtu(50)  # what the link carries
    sent = service.synapse_host_bench_run(_MODE_OPEN, 70)
    assert sent > 0, "not even a within-budget frame got through"
    for i in range(sent):
        length = service.synapse_host_bench_frame_len(i)
        assert length <= 50 - 3, f"the link carried a {length} B frame past MTU 50"
    assert service.synapse_host_bench_notify_rejected() > 0, "oversized frames not counted"
    assert service.synapse_host_bench_dropped_frames() > 0
    assert service.synapse_host_bench_double_free() == 0


# ---------------------------------------------------------------------------
# MVP-1.3 PR-C: timestamp bookkeeping.
# ---------------------------------------------------------------------------

_SENSOR_ECG = 0
_SENSOR_PPG = 1


def test_a_sample_older_than_another_streams_last_is_not_dropped(service: ctypes.CDLL) -> None:
    """A PPG sample stamped before the newest ECG sample is not stale.

    The coordinator drains ECG before PPG/IMU, so this is routine. The old check
    compared against the last sample of ANY stream and dropped it silently.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    service.synapse_host_bench_submit_at(_SENSOR_ECG, 10_000_000)
    for i in range(16):  # the PPG flush threshold
        service.synapse_host_bench_submit_at(_SENSOR_PPG, 1_000_000 + i * 20_000)

    streams = {header.stream for header, _ in _decoded_frames(service)}
    assert RawStream.PPG in streams, "PPG samples older than the last ECG sample were dropped"
    assert service.synapse_host_bench_stale_samples() == 0


def test_a_sensor_going_backwards_is_counted_not_silently_dropped(service: ctypes.CDLL) -> None:
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    service.synapse_host_bench_submit_at(_SENSOR_PPG, 2_000_000)
    service.synapse_host_bench_submit_at(_SENSOR_PPG, 1_000_000)
    assert service.synapse_host_bench_stale_samples() == 1


def test_the_wrap_witness_does_not_survive_a_reconnect(service: ctypes.CDLL) -> None:
    """A frame sent before a reconnect must not flag a timestamp wrap after it.

    The first frame after the reconnect would otherwise look like a 32-bit wrap.
    """
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    for i in range(64):  # the ECG flush threshold, stamped just below 2**32
        service.synapse_host_bench_submit_at(_SENSOR_ECG, 0xFFFE0000 + i * 2000)
    before = _decoded_frames(service)
    assert before, "no frame before the reconnect"
    assert not before[0][0].ts_epoch_wrapped

    service.synapse_host_bench_open()  # reconnect: same device clock, now past 2**32
    for i in range(64):
        service.synapse_host_bench_submit_at(_SENSOR_ECG, (1 << 32) + 100 + i * 2000)
    after = _decoded_frames(service)
    assert after, "no frame after the reconnect"
    assert not after[0][0].ts_epoch_wrapped, "stale wrap witness survived the reconnect"


def test_one_counter_wrap_is_counted_once_however_many_streams_cross_it(
    service: ctypes.CDLL,
) -> None:
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    below, above = 0xFFFFF000, (1 << 32) + 10
    for sensor in (_SENSOR_ECG, _SENSOR_PPG):
        service.synapse_host_bench_submit_at(sensor, below)
    assert service.synapse_host_bench_epoch_wraps() == 0
    for sensor in (_SENSOR_ECG, _SENSOR_PPG):  # both streams cross the same 2**32 boundary
        service.synapse_host_bench_submit_at(sensor, above)
    assert service.synapse_host_bench_epoch_wraps() == 1


# ---------------------------------------------------------------------------
# MVP-1.9 W1: samples lost BEFORE the service (scheduler ring/queue, PPG FIFO) reach `dropped`.
# ---------------------------------------------------------------------------


def _ecg_run(service: ctypes.CDLL, n: int, t0: int) -> None:
    for i in range(n):
        service.synapse_host_bench_submit_at(_SENSOR_ECG, t0 + i * 2000)


def _ecg_frames(service: ctypes.CDLL) -> list[tuple[RawHeader, np.ndarray]]:
    return [f for f in _decoded_frames(service) if f[0].stream == RawStream.ECG]


def test_a_hole_in_the_sensor_sequence_is_reported_in_the_next_frame(service: ctypes.CDLL) -> None:
    """The scheduler numbers samples before it can lose them: a hole is data the host never gets."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    _ecg_run(service, 10, 1_000_000)
    service.synapse_host_bench_submit_after_loss(_SENSOR_ECG, 1_000_000 + 25 * 2000, 15)
    _ecg_run(service, 63, 1_000_000 + 26 * 2000)  # enough to flush the frame after the hole

    frames = _ecg_frames(service)
    assert [h.dropped for h, _ in frames] == [0, 15], "the 15 lost samples never reached `dropped`"
    # The hole sits on a frame boundary: the pre-hole samples left alone, and the next
    # frame starts at the first surviving sample's own stamp.
    assert frames[0][1].size == 10
    assert frames[1][0].timestamp_us == (1_000_000 + 25 * 2000) & 0xFFFFFFFF
    assert service.synapse_host_bench_upstream_lost() == 15


def test_a_contiguous_sequence_reports_no_loss(service: ctypes.CDLL) -> None:
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    _ecg_run(service, 128, 1_000_000)
    assert all(h.dropped == 0 for h, _ in _ecg_frames(service))
    assert service.synapse_host_bench_upstream_lost() == 0


def test_a_sequence_that_wraps_or_restarts_is_not_a_loss(service: ctypes.CDLL) -> None:
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()
    service.synapse_host_bench_submit_seq(_SENSOR_ECG, 1_000_000, 0xFFFE)
    service.synapse_host_bench_submit_seq(_SENSOR_ECG, 1_002_000, 0xFFFF)
    service.synapse_host_bench_submit_seq(_SENSOR_ECG, 1_004_000, 0)  # u16 wrap
    service.synapse_host_bench_submit_seq(_SENSOR_ECG, 1_006_000, 0)  # repeated
    service.synapse_host_bench_submit_seq(_SENSOR_ECG, 1_008_000, 0x9000)  # restart far ahead
    assert service.synapse_host_bench_upstream_lost() == 0


def test_a_loss_on_a_stream_nobody_subscribed_is_not_reported(service: ctypes.CDLL) -> None:
    """No subscriber, no data to lose: the hole must not be charged to a later subscription."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    service.synapse_host_bench_open()  # ECG and PPG only
    service.synapse_host_bench_submit_at(_SENSOR_PPG, 1_000_000)
    service.synapse_host_bench_submit_after_loss(_SENSOR_PPG, 1_050_000, 7)
    assert service.synapse_host_bench_upstream_lost() == 7  # counted for the diagnostics
    # ...but a stream that is not subscribed takes no `dropped`: the IMU streams here.
    service.synapse_host_bench_submit_after_loss(2, 1_100_000, 3)
    service.synapse_host_bench_submit_after_loss(2, 1_110_000, 3)
    imu = [h for h, _ in _decoded_frames(service) if h.stream in (RawStream.ACC, RawStream.GYRO)]
    assert imu == []


def test_the_first_frame_of_each_link_carries_link_start(service: ctypes.CDLL) -> None:
    """Contract 2.4: the sequence restarts at every connection and the band says so."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    for _link in range(2):
        service.synapse_host_bench_open()
        for i in range(192):  # three ECG flushes
            service.synapse_host_bench_submit_at(_SENSOR_ECG, 1_000_000 + _link * 10**7 + i * 2000)
        frames = [h for h, _ in _decoded_frames(service) if h.stream is RawStream.ECG]
        assert len(frames) >= 2
        assert frames[0].link_start
        assert frames[0].sequence == 0
        assert not any(h.link_start for h in frames[1:])


def test_every_raw_characteristic_needs_an_encrypted_link(service: ctypes.CDLL) -> None:
    """Contract 2.6, read from the compiled table: subscriptions, and SYNC's read and write."""
    _bind_bench(service)
    service.synapse_host_bench_reset()
    assert service.synapse_research_service_init() == 0
    assert service.bench_open_access() == 0


def test_boot_held_for_five_seconds_forgets_the_phones_once(service: ctypes.CDLL) -> None:
    service.bench_forget_poll.argtypes = [ctypes.c_int, ctypes.c_int64]

    def poll(down: int, seconds: float) -> int:
        return int(service.bench_forget_poll(down, int(seconds * 1e6)))

    assert [poll(1, t) for t in (1.0, 3.0, 5.9)] == [0, 0, 0]
    assert poll(0, 5.95) == 0  # released too early: the count starts again
    assert [poll(1, t) for t in (6.0, 10.9, 11.0)] == [0, 0, 1]
    assert [poll(1, t) for t in (11.1, 30.0)] == [0, 0], "one press, one reset"
    assert poll(0, 31.0) == 0
    assert [poll(1, t) for t in (32.0, 37.0)] == [0, 1]
