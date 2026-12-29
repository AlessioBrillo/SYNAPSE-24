#!/usr/bin/env python3
"""HRV report from an Averyn export (account or phone): the manual bridge until Averyn calls the worker (L3).

Averyn stores the raw band frames and analyses none of them. This reads them out of the zip that
"export my data" gives (``synapse/<activity id>.raw.bin``) or the one the phone writes
(``synapse/<activity id>.synapse-raw.bin``), runs the worker's own analysis on this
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

import numpy as np  # noqa: E402
from synapse_device.codec import RawStream  # noqa: E402

from synapse24.utils.windows import window_bounds  # noqa: E402
from worker.hrv_worker import (  # noqa: E402
    HRV_ALGORITHM_VERSION,
    _hrv_windows,
    decode_sidecar,
    sidecar_hrv,
    stretch_series,
)

# The name becomes an output file name: only what an activity id can contain gets through.
# The export of the server says ".raw.bin", the zip made on the phone ".synapse-raw.bin".
ENTRY = re.compile(r"synapse/([0-9A-Za-z-]{1,64})\.(?:synapse-)?raw\.bin")
MAX_SIDECAR_BYTES = 64 * 1024 * 1024  # Averyn accepts 48 MiB per raw recording
WINDOW_S = 30.0


def heart_rate_windows(
    decoder: Any, stretches: dict[RawStream, list[tuple[int, float]]]
) -> list[dict[str, Any]]:
    """Heart rate from the ECG, the infrared and the green light over the same windows, and motion.

    The windows are the ECG's, or the PPG's when the front end is not fitted. No RMSSD from the PPG:
    its clock alone adds 6-8 ms (MVP-3.1).
    """
    series = {
        stream: list(stretch_series(decoder, stream, stretches.get(stream, [])))
        for stream in (RawStream.ECG, RawStream.PPG, RawStream.PPG_GREEN, RawStream.ACC)
    }
    reference = next(
        (s for s in (RawStream.ECG, RawStream.PPG, RawStream.PPG_GREEN) if series[s]), None
    )
    if reference is None:
        return []
    bounds = [
        edges for ts, _ in series[reference] for edges in window_bounds(ts[0], ts[-1], WINDOW_S)
    ]

    def beats(stream: RawStream) -> list[dict[str, Any]]:
        """Per window, the row of the stretch that covers it best."""
        kind = "ECG" if stream is RawStream.ECG else "PPG"
        runs = [_hrv_windows(kind, ts, x, WINDOW_S, bounds) for ts, x in series[stream]]
        rows = [run for run in runs if run]
        return [max(per, key=lambda row: row["coverage"]) for per in zip(*rows, strict=True)] or [
            {} for _ in bounds
        ]

    def motion_mg(start: float, end: float) -> float | None:
        norms = [
            np.linalg.norm(x[(ts >= start) & (ts < end)], axis=1) for ts, x in series[RawStream.ACC]
        ]
        norm = np.concatenate(norms) if norms else np.zeros(0)
        return float(np.std(norm) * 1000.0) if norm.size > 1 else None

    ecg, infrared, green = (beats(s) for s in (RawStream.ECG, RawStream.PPG, RawStream.PPG_GREEN))
    covered = beats(reference)
    return [
        {
            "window_start": start,
            "window_end": end,
            "hr_ecg_bpm": ecg[i].get("hr_mean_bpm"),
            "rmssd_ecg_ms": ecg[i].get("rmssd_ms"),
            "hr_infrared_bpm": infrared[i].get("hr_mean_bpm"),
            "hr_green_bpm": green[i].get("hr_mean_bpm"),
            "motion_mg": motion_mg(start, end),
            "coverage": covered[i].get("coverage", 0.0),
        }
        for i, (start, end) in enumerate(bounds)
    ]


def analyse(blob: bytes) -> dict[str, Any]:
    """One recording: the worker's HRV payload and what arrived of every stream."""
    decoder, stretches = decode_sidecar(blob)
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
        "heart_rate": heart_rate_windows(decoder, stretches),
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
    if report.get("simulated"):
        lines += ["**Simulated data from a `band-sim` test board: not a measurement.**", ""]
    lines += [
        "| Stream | Frames | Lost frames | Samples dropped by the band |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {name} | {s['frames']} | {s['lost_frames']} | {s['dropped_samples']} |"
        for name, s in report["streams"].items()
    ]
    if "error" in report:
        lines += ["", f"No HRV: {report['error']}."]
    else:
        lines += ["", f"Band restarts: {report['hrv']['restarts']}."]
    if not report["heart_rate"]:
        return "\n".join([*lines, ""])
    lines += [
        "",
        (
            "Infrared and green are measurements only where they agree with the ECG or the strap: "
            "the detector finds beats in noise too."
        ),
        "",
        "| From (s) | To (s) | HR ECG | RMSSD ECG (ms) | HR infrared | HR green | Motion (mg) | Recorded |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {w['window_start']:.0f} | {w['window_end']:.0f} | {cell(w['hr_ecg_bpm'], 1)} "
        f"| {cell(w['rmssd_ecg_ms'], 1)} | {cell(w['hr_infrared_bpm'], 1)} "
        f"| {cell(w['hr_green_bpm'], 1)} | {cell(w['motion_mg'], 0)} | {w['coverage']:.0%} |"
        for w in report["heart_rate"]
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
    parser.add_argument(
        "export",
        type=Path,
        help="the zip of an Averyn export: the account's, or the one made on the phone",
    )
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
            # Averyn's mark for a band that says it makes its signals up (hardware revision band-sim).
            report["simulated"] = f"synapse/{activity}.simulated" in archive.namelist()
            markdown = to_markdown(activity, report)
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / f"{activity}.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
            (args.out / f"{activity}.md").write_text(markdown, encoding="utf-8")
            print(markdown)
            analysed += 1
            failed += not report[
                "heart_rate"
            ]  # no ECG board yet: the light alone is still a report
    if not analysed and not failed:
        print("no raw band recording in this export (was `raw_signals` granted?)", file=sys.stderr)
    return 0 if analysed and not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
