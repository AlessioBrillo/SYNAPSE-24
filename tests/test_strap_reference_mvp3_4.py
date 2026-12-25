"""MVP-3.4: the strap's mean belongs to the minutes that are judged, and the bench is not mute."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts import bench_suite, validate_phase1_entry
from scripts.validate_phase1_entry import ask_strap_mean, main_async
from tests.test_bench_truth_mvp3_2 import _run, _validator
from tests.test_validator_clock_gate import CONFIG

START = datetime(2026, 12, 25, 10, 0, 5, tzinfo=UTC)
END = START + timedelta(minutes=5)


def _typed(*lines: str):  # noqa: ANN202
    answers = iter(lines)

    def read() -> str:
        try:
            return next(answers)
        except StopIteration:
            raise EOFError from None

    return read


def test_the_question_names_the_minutes_that_were_recorded(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ask_strap_mean(START, END, _typed("67,5")) == 67.5
    shown = capsys.readouterr().out
    assert "10:00:05" in shown
    assert "10:05:05" in shown


def test_a_slip_of_the_keyboard_is_asked_again() -> None:
    assert ask_strap_mean(START, END, _typed("", "abc", "nan", "680", "68")) == 68.0


def test_no_answer_is_no_reference() -> None:
    assert ask_strap_mean(START, END, _typed()) is None


@pytest.mark.parametrize("answer", [68.0, None])
def test_the_answer_reaches_the_gate_of_the_same_run(
    monkeypatch: pytest.MonkeyPatch, answer: float | None
) -> None:
    asked: list[tuple[datetime, datetime]] = []

    def ask(start: datetime, end: datetime) -> float | None:
        asked.append((start, end))
        return answer

    monkeypatch.setattr(validate_phase1_entry, "ask_strap_mean", ask)
    validator = _validator(1.0)
    validator.ask_hr = True
    report = _run(validator, 1.0)
    ((start, end),) = asked
    assert start <= end
    assert validator.config["bringup"]["validation"].get("manual_hr_bpm") == answer
    assert any(g.name == "hr_accuracy" for g in report.gates)


def test_the_wait_for_the_answer_does_not_lengthen_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    validator = _validator(1.0)
    validator.ask_hr = True
    before: list[float] = []

    def slow(*_: object) -> float:
        before.append(validator._run_started_at)
        time.sleep(0.5)
        return 68.0

    monkeypatch.setattr(validate_phase1_entry, "ask_strap_mean", slow)
    _run(validator, 1.0)
    assert validator._run_started_at - before[0] >= 0.45


def test_a_lost_link_is_not_worth_a_question(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validate_phase1_entry, "ask_strap_mean", lambda *_: pytest.fail("asked"))
    validator = _validator(1.0)
    validator.ask_hr = True
    calibrate = validator._calibrate_clock_model

    async def drop_after_connect(*args: object, **kwargs: object) -> None:
        await calibrate(*args, **kwargs)
        validator._on_link_lost(None)

    monkeypatch.setattr(validator, "_calibrate_clock_model", drop_after_connect)
    assert _run(validator, 1.0).overall_pass is False


def _args(tmp_path: Path, **changes: object) -> argparse.Namespace:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "kind": "human",
                "subject_id": "S001",
                "consent": True,
                "device_serial": "SYN-ABC123DEF456",
                "condition": "seated",
                "operator": "x",
                "date": "2026-12-25",
            }
        )
    )
    values: dict[str, object] = {
        "verbose": False,
        "gate_report": tmp_path / "gate_report.json",
        "live_hardware": True,
        "config": str(CONFIG),
        "soak": False,
        "soak_rehearsal": False,
        "dry_run": False,
        "manifest": manifest,
        "session_overrides": None,
        "calibration_record": None,
        "verified_by": "maintainer",
        "ask_hr": True,
    }
    return argparse.Namespace(**{**values, **changes})


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"live_hardware": False}, "--ask-hr"),
        ({"soak": True}, "--ask-hr"),
        ({"verified_by": None}, "--verified-by"),
        ({"overlay": 68}, "another recording"),
        ({"kind": "bench"}, "human"),
    ],
)
def test_a_run_that_cannot_use_the_answer_is_refused_before_it_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changes: dict[str, object], reason: str
) -> None:
    async def never(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the run started")

    monkeypatch.setattr(validate_phase1_entry.Phase1Validator, "run", never)
    changes = dict(changes)
    if changes.pop("overlay", None):
        overlay = tmp_path / "overrides.yaml"
        overlay.write_text("validation:\n  manual_hr_bpm: 68\n")
        changes["session_overrides"] = overlay
    if kind := changes.pop("kind", None):
        bench = tmp_path / "bench.json"
        bench.write_text(
            json.dumps(
                {
                    "kind": kind,
                    "operator": "x",
                    "device_serial": "SYN-ABC123DEF456",
                    "condition": "table",
                    "date": "2026-12-25",
                }
            )
        )
        changes["manifest"] = bench
    assert asyncio.run(main_async(_args(tmp_path, **changes))) == 2
    (refused,) = tmp_path.glob("gate_report_failed-*.json")
    assert reason in refused.read_text(encoding="utf-8")


def test_the_output_of_a_run_is_shown_while_it_runs_and_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The child goes on only after its first line has been shown: a held-back output would hang it."""
    go = tmp_path / "go"
    shown: list[str] = []

    class _Screen:
        def write(self, text: str) -> int:
            shown.append(text)
            if "first" in text:
                go.touch()
            return len(text)

        def flush(self) -> None: ...

    child = (
        "import pathlib, sys, time\n"
        "print('first')\n"
        "end = time.monotonic() + 20\n"
        f"while not pathlib.Path({str(go)!r}).exists():\n"
        "    if time.monotonic() > end: sys.exit(9)\n"
        "    time.sleep(0.02)\n"
        "print('second', file=sys.stderr)\n"
        "sys.exit(3)\n"
    )
    monkeypatch.setattr(bench_suite.sys, "stderr", _Screen())
    code, output = bench_suite._subprocess_runner([sys.executable, "-c", child])
    assert code == 3
    assert output.split() == ["first", "second"] == "".join(shown).split()
