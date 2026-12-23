#!/usr/bin/env python3
"""HRV report from an Averyn account export: the manual bridge until Averyn calls the worker (L3).

Averyn stores the raw band frames and analyses none of them. This reads them out of the zip that
"export my data" gives (``synapse/<activity id>.raw.bin``), runs the worker's own analysis on this
machine and writes, per activity, ``<activity id>.json`` and a readable ``<activity id>.md``.
Nothing is sent anywhere. Use it on your own recordings; the output is health data, so an output
folder that Git would track is refused.

    uv run python scripts/averyn_report.py export.zip --out data/sessions/averyn
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from worker.hrv_worker import HRV_ALGORITHM_VERSION, decode_sidecar, sidecar_hrv  # noqa: E402

# The name becomes an output file name: only what an activity id can contain gets through.
ENTRY = re.compile(r"synapse/([0-9A-Za-z-]{1,64})\.raw\.bin")
MAX_SIDECAR_BYTES = 64 * 1024 * 1024  # Averyn accepts 48 MiB per raw recording


def analyse(blob: bytes) -> dict[str, Any]:
    """One recording: the worker's HRV payload and what arrived of every stream."""
    decoder, _ = decode_sidecar(blob)
    lost, dropped = decoder.drop_summary(), decoder.dropped_sample_summary()
    report: dict[str, Any] = {
        "algorithm_version": HRV_ALGORITHM_VERSION,
        "streams": {
            stream.name.lower(): {
                "frames": len(frames),
                "lost_frames": lost.get(stream.name, 0),
                "dropped_samples": dropped.get(stream.name, 0),
            }
            for stream, frames in decoder.samples.items()
        },
        "rejected_frames": decoder.frames_rejected,
    }
    try:
        report["hrv"] = sidecar_hrv(blob)
    except ValueError as exc:
        report["error"] = str(exc)
    return report


def to_markdown(activity: str, report: dict[str, Any]) -> str:
    """The same report for a person: a dash is "not measurable", never zero."""

    def cell(value: float | None, digits: int = 0) -> str:
        return "-" if value is None else f"{value:.{digits}f}"

    lines = [f"# {activity}", "", "Research data, not a medical result.", ""]
    lines += [
        "| Stream | Frames | Lost frames | Samples dropped by the band |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {name} | {s['frames']} | {s['lost_frames']} | {s['dropped_samples']} |"
        for name, s in report["streams"].items()
    ]
    if "error" in report:
        return "\n".join([*lines, "", f"No HRV: {report['error']}.", ""])
    hrv = report["hrv"]
    lines += ["", f"Band restarts: {hrv['restarts']}.", ""]
    lines += ["| From (s) | To (s) | HR (bpm) | RMSSD (ms) | Recorded |", "|---|---|---|---|---|"]
    lines += [
        f"| {w['window_start']:.0f} | {w['window_end']:.0f} | {cell(w['hr_mean_bpm'], 1)} "
        f"| {cell(w['rmssd_ms'], 1)} | {w['coverage']:.0%} |"
        for w in hrv["windows"]
    ]
    return "\n".join([*lines, ""])


def is_tracked_by_git(path: Path) -> bool:
    """True for a folder inside this repository that ``.gitignore`` does not cover."""
    path = path.resolve()
    if not path.is_relative_to(ROOT):
        return False
    probe = str(path / "x.json")
    command = ["git", "-C", str(ROOT), "check-ignore", "-q", probe]
    return subprocess.run(command, check=False).returncode != 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("export", type=Path, help="the zip of an Averyn account export")
    parser.add_argument("--out", type=Path, required=True, help="folder for the reports")
    args = parser.parse_args(argv)
    if is_tracked_by_git(args.out):
        parser.error(f"{args.out} is tracked by Git: health data goes under data/sessions/")

    analysed = failed = 0
    try:
        archive = zipfile.ZipFile(args.export)
    except (OSError, zipfile.BadZipFile) as exc:
        print(f"cannot open the export: {exc}", file=sys.stderr)
        return 1
    with archive:
        for info in archive.infolist():
            match = ENTRY.fullmatch(info.filename)
            if match is None:
                continue
            activity = match.group(1)
            if info.file_size > MAX_SIDECAR_BYTES:
                print(f"{activity}: larger than Averyn accepts, skipped", file=sys.stderr)
                failed += 1
                continue
            report = analyse(archive.read(info))
            markdown = to_markdown(activity, report)
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / f"{activity}.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
            (args.out / f"{activity}.md").write_text(markdown, encoding="utf-8")
            print(markdown)
            analysed += 1
            failed += "error" in report
    if not analysed and not failed:
        print("no raw band recording in this export (was `raw_signals` granted?)", file=sys.stderr)
    return 0 if analysed and not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
