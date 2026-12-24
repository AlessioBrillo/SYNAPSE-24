"""MVP-3.2: a healthy kit must not fail the bench for reasons of the PC."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from scripts import bench_suite, g1_acceptance
from scripts.validate_phase1_entry import Phase1Validator, append_failed_attempt
from synapse24.acquisition.pod_clock_model import ClockExchange, PodClockModel
from synapse24.hardware.raw_codec import RawFormat, RawStream, encode_frame
from synapse24.hardware.raw_ingest import RawFrameIngestor
from tests.test_validator_clock_gate import CONFIG, LSL_NOW, SyntheticPodTransport, _gates, _logger


def _validator(duration_s: float) -> Phase1Validator:
    LSL_NOW[0] = 1_000.0
    return Phase1Validator(
        CONFIG, _logger(), transport=SyntheticPodTransport(duration_s=duration_s)
    )


def _run(validator: Phase1Validator, duration_s: float):  # noqa: ANN202
    return asyncio.run(validator.run(duration_s=duration_s, lsl_clock_fn=lambda: float(LSL_NOW[0])))


def test_a_report_written_now_is_fresh_in_every_time_zone(tmp_path: Path) -> None:
    """Local time without a zone, read as UTC, was "in the future" anywhere east of Greenwich."""
    validator = _validator(1.0)
    stamp = datetime.fromisoformat(_run(validator, 1.0).timestamp)
    assert stamp.utcoffset() == timedelta(0)
    assert abs(datetime.now(UTC) - stamp) < timedelta(minutes=1)

    report = tmp_path / "gate_report.json"
    report.write_text(json.dumps({"run_id": "new", "timestamp": stamp.isoformat()}))
    details = bench_suite._report_verdict(report, {"run_id": "old"}, ["--live-hardware"])["details"]
    assert details["timestamp_ok"] is True
    assert g1_acceptance._parse_timestamp(stamp.isoformat()) == stamp

    failed = json.loads(append_failed_attempt(report, "x", live=True).read_text(encoding="utf-8"))
    assert datetime.fromisoformat(failed["timestamp"]).utcoffset() == timedelta(0)


def test_a_dropped_link_ends_the_run_and_fails_it() -> None:
    validator = _validator(2.0)
    calibrate = validator._calibrate_clock_model

    async def drop_after_connect(*args: object, **kwargs: object) -> None:
        await calibrate(*args, **kwargs)
        validator._on_link_lost(None)

    validator._calibrate_clock_model = drop_after_connect  # type: ignore[method-assign]
    started = datetime.now(UTC)
    report = _run(validator, 60.0)
    assert datetime.now(UTC) - started < timedelta(seconds=30), "the run went on without a link"
    gate = next(g for g in report.gates if g.name == "ble_link_held")
    assert gate.required
    assert not gate.passed
    assert report.overall_pass is False


def test_closing_the_link_ourselves_is_not_a_drop() -> None:
    validator = _validator(1.0)
    report = _run(validator, 1.0)
    validator._on_link_lost(None)  # bleak calls it for our own disconnect too
    assert validator.link_lost_at is None
    assert all(g.name != "ble_link_held" for g in report.gates)


def _rate_gate(ecg_s: float, *, lose_every: int = 0):  # noqa: ANN202
    """A 60 s run whose ECG spans ``ecg_s``; every other stream is healthy and starts 1 s early."""
    validator = Phase1Validator(CONFIG, _logger())
    validator._create_lsl_outlets()
    validator._setup_clock_sync()
    validator._setup_acquisition_controller()
    validator._duration_s = 60.0
    for name, rate, seconds in (
        ("SYNAPSE_ECG_T0", 500.0, ecg_s),
        ("SYNAPSE_ACC_T0", 50.0, 61.0),
    ):
        spool = validator.lsl_manager.spool
        width = 1 if name.endswith("ECG_T0") else 3
        for i in range(int(rate * seconds)):
            if name == "SYNAPSE_ECG_T0" and lose_every and i % lose_every == 0:
                continue
            spool.append(name, np.zeros(width), 1_000.0 + i / rate)
            counts = validator.lsl_manager._sample_counts
            counts[name] = counts.get(name, 0) + 1
    return next(g for g in _gates(validator).gates if g.name == "sample_rate_accuracy")


def test_samples_that_arrive_while_subscribing_do_not_change_the_rate() -> None:
    gate = _rate_gate(61.0)
    assert gate.passed, gate.value


@pytest.mark.parametrize(("ecg_s", "lose_every"), [(61.0, 50), (40.0, 0)])
def test_lost_samples_and_a_stream_that_stops_still_fail(ecg_s: float, lose_every: int) -> None:
    assert not _rate_gate(ecg_s, lose_every=lose_every).passed


def test_one_pod_reports_the_sync_figure_without_being_judged_by_it() -> None:
    validator = Phase1Validator(CONFIG, _logger())
    validator.live_hardware = True
    for kind in ("human", "bench"):
        validator.session_kind = kind
        assert "tier0_sync_10ms" not in validator._required_gates()


def test_the_burst_at_connect_does_not_invent_a_drift() -> None:
    """Six exchanges in half a second, with the jitter of a 30 ms connection interval."""
    model = PodClockModel(pod_id="band")
    jitter_us = (0, 14_000, 3_000, 9_000, 1_000, 12_000)
    for i, late in enumerate(jitter_us):
        sent = i * 90_000
        arrived = sent + 5_000 + late
        model.record_exchange(ClockExchange(i, arrived, arrived + 30_000, sent, arrived + 45_000))
    after_a_minute = model.to_lsl_seconds(60e6)
    assert after_a_minute is not None
    assert abs(after_a_minute - 60.0) < 0.02, "the fit used to be hundreds of ms off here"


def test_a_map_that_moves_back_never_puts_a_frame_before_the_last_one() -> None:
    class _Map:
        offset_s = 0.0

        def to_lsl_seconds(self, pod_us: float) -> float:
            return pod_us / 1e6 + self.offset_s

    stamps: list[float] = []
    clock = _Map()
    ingestor = RawFrameIngestor(
        clock_model=clock, push_callback=lambda _outlet, _row, stamp: stamps.append(stamp)
    )
    for i in range(20):
        if i == 5:
            clock.offset_s = -0.008
        frame = encode_frame(RawStream.ECG, i, 1_000_000 + i * 20_000, 0, RawFormat.S16, [1] * 10)
        assert ingestor.handle_notification("ecg", frame)
    assert np.diff(stamps).min() > 0
    assert stamps[-1] == pytest.approx(1.0 + 19 * 0.02 + 9 * 0.002 - 0.008), "it caught up"
