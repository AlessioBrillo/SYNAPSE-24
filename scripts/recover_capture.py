#!/usr/bin/env python3
"""Recover a session XDF (optionally FIT) from a phone capture.

``scripts/check_phone_capture.py`` verifies a phone's append-only sidecars
(``u16 length | i64 t_rx_ns | frame``) against what the band says it sent.
This tool is the *recovery* path when the recorder failed or the band log was
lost: it decodes the captured frames with the same SDK codecs the live path
uses, verifies their hashes against a manifest, refuses truncated or
undecodable frames, and writes a fresh XDF into an explicitly chosen output
directory.

    # a bench capture (no human data)
    uv run python scripts/recover_capture.py --bench \
        --raw capture/session.synapse-raw.bin \
        --out recovered/

    # a human session: consent and a pseudonym are mandatory, not optional
    uv run python scripts/recover_capture.py \
        --raw capture/session.synapse-raw.bin \
        --features capture/session.synapse.bin \
        --manifest capture/manifest.json --out recovered/

    # also export FIT (needs a UTC anchor and a bonded device serial)
    uv run python scripts/recover_capture.py --raw capture/synapse-raw.bin \
        --manifest capture/manifest.json --out recovered/ --fit

Manifest (JSON, all hashes optional but checked when present)::

    {
      "kind": "human", "subject_id": "S001", "consent": true,
      "device_serial": "SYN-000000000001",
      "utc0_s": 1735689600.0,
      "sha256": {"session.synapse-raw.bin": "<sha256 of the whole file>"},
      "frame_sha256": {"session.synapse-raw.bin": ["<sha256 of frame 0>", ...]}
    }

``kind: "bench"`` is an off-body capture: it needs no consent/pseudonym and
may be asserted with ``--bench`` when no manifest exists. Anything else is
treated as human data and refused without ``consent: true`` and a ``S###``
pseudonym. Hashes may be keyed by basename or by the path as written on the
command line; a digest may carry a ``sha256:`` prefix.

Timestamps in the recovered XDF are anchored at ``utc0_s`` (manifest or
``--utc0-s``) when given, otherwise they are capture-relative (phone time),
which is not a date: FIT export is then refused. The FIT wire format is
written by the canonical export module; its summary marks placeholder
quality fields as unavailable rather than measurements.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sdk" / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from synapse_device import codec, consumer  # noqa: E402
from synapse_device import record as sdk_record  # noqa: E402
from synapse_device.xdf_writer import write_xdf  # noqa: E402

from scripts import check_phone_capture as phone  # noqa: E402

SUBJECT_RE = re.compile(r"^S\d{3}$")
UTC_KEYS = ("utc0_s", "utc0", "utc_epoch_s")
FEATURE_COLUMNS = (
    "heart_rate_bpm",
    "rr_last",
    "rr_count",
    "ppg_sqi",
    "ecg_quality",
    "motion_level",
    "stress_level",
    "battery_pct",
    "temperature_c100",
    "rmssd_ms",
    "sdnn_ms",
    "sport_type",
    "sensor_health",
    "motion_artifact",
)


class RecoveryError(RuntimeError):
    """A capture cannot be recovered without inventing or losing evidence."""


@dataclass
class RecoverySummary:
    """What the recovery wrote."""

    out_dir: Path
    xdf_path: Path
    fit_path: Path | None
    frames: dict[str, int]
    samples: dict[str, int]
    sha256: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Machine-readable report of the recovery."""
        return {
            "out_dir": str(self.out_dir),
            "xdf_path": str(self.xdf_path),
            "fit_path": str(self.fit_path) if self.fit_path else None,
            "frames": dict(self.frames),
            "samples": dict(self.samples),
            "sha256": self.sha256,
            "warnings": list(self.warnings),
        }


def load_manifest(path: Path | None, *, bench: bool = False) -> dict[str, Any]:
    """Read the consent manifest, failing closed for human data."""
    if path is None:
        if bench:
            return {"kind": "bench"}
        raise RecoveryError(
            "a phone capture is human data until proven otherwise: pass --manifest "
            "(with consent and a pseudonym) or --bench for an off-body capture"
        )
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"cannot read manifest {path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise RecoveryError("session manifest must be a JSON object")

    kind = str(manifest.get("kind", "human"))
    if kind not in ("human", "bench"):
        raise RecoveryError(f"manifest kind must be 'human' or 'bench', got {kind!r}")
    if bench and kind != "bench":
        raise RecoveryError("--bench conflicts with a manifest that declares a human session")
    if kind == "human":
        if manifest.get("consent") is not True:
            raise RecoveryError("human capture needs consent: true in the manifest")
        if not SUBJECT_RE.match(str(manifest.get("subject_id", ""))):
            raise RecoveryError(
                "human capture needs a pseudonymous subject_id (S###) in the manifest"
            )
    return manifest


def _digest(value: str) -> str:
    """Normalise a manifest digest (optionally prefixed with ``sha256:``)."""
    text = str(value).strip().lower()
    return text[7:] if text.startswith("sha256:") else text


def _manifest_value(manifest: dict[str, Any], section: str, path: Path) -> Any:
    """Look up a per-file manifest value by basename or as-written path."""
    table = manifest.get(section) or {}
    if not isinstance(table, dict):
        raise RecoveryError(f"manifest {section!r} must be an object keyed by file name")
    for key in (path.name, str(path), str(path.resolve())):
        if key in table:
            return table[key]
    return None


def read_capture(path: Path, manifest: dict[str, Any]) -> list[tuple[int, bytes]]:
    """Read and hash-check one phone sidecar via the shared sidecar reader."""
    path = Path(path)
    if not path.is_file():
        raise RecoveryError(f"sidecar not found: {path}")
    blob = path.read_bytes()
    records, findings = phone.read_sidecar(blob)
    errors = [f.text for f in findings if f.level == "error"]
    if errors:
        raise RecoveryError(f"{path}: " + "; ".join(errors))

    expected_file = _manifest_value(manifest, "sha256", path)
    if expected_file is not None and _digest(hashlib.sha256(blob).hexdigest()) != _digest(
        str(expected_file)
    ):
        raise RecoveryError(f"sha256 mismatch for {path.name}: refusing to recover altered bytes")
    expected_frames = _manifest_value(manifest, "frame_sha256", path)
    if expected_frames is not None:
        if not isinstance(expected_frames, list) or len(expected_frames) != len(records):
            raise RecoveryError(
                f"{path.name}: frame_sha256 lists {len(expected_frames)} digests for "
                f"{len(records)} frames"
            )
        for index, ((_, frame), digest) in enumerate(zip(records, expected_frames, strict=True)):
            if _digest(hashlib.sha256(frame).hexdigest()) != _digest(str(digest)):
                raise RecoveryError(f"frame {index} of {path.name} fails its sha256 check")
    return records


def _raw_payload(
    records: list[tuple[int, bytes]],
    wall_origin_s: float,
    serial: str | None,
    warnings: list[str],
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, int]]:
    """Decode raw frames with the SDK codec and build XDF streams."""
    streams = list(sdk_record.STREAM_META)
    delivered: list[tuple[codec.RawHeader, np.ndarray, float]] = []
    for t_ns, frame in sorted(records, key=lambda item: item[0]):
        try:
            header, values = codec.decode_frame(frame)
        except codec.RawCodecError as exc:
            raise RecoveryError(f"undecodable raw frame in sidecar: {exc}") from exc
        delivered.append((header, values, t_ns / 1e9))
    if not delivered:
        raise RecoveryError("the raw sidecar holds no decodable frames")

    frames = sdk_record._extend_stamps(delivered)
    prefix = f"synapse-device-{serial}" if serial else "synapse-recovered"
    payload, _measured = sdk_record._xdf_payload(frames, streams, prefix, wall_origin_s)
    if not payload:
        raise RecoveryError("none of the raw frames belong to a session stream")

    skipped = sorted(
        {header.stream.name for header, _, _ in frames if header.stream not in streams}
    )
    if skipped:
        warnings.append(f"raw frames of non-session streams ignored: {', '.join(skipped)}")

    frame_counts: dict[str, int] = {}
    for header, _, _ in frames:
        name = (
            sdk_record.STREAM_META[header.stream][0]
            if header.stream in streams
            else header.stream.name
        )
        frame_counts[name] = frame_counts.get(name, 0) + 1
    sample_counts = {str(item["name"]): int(np.asarray(item["data"]).shape[0]) for item in payload}
    return payload, frame_counts, sample_counts


def _feature_payload(
    records: list[tuple[int, bytes]], wall_origin_s: float, capture_origin_ns: int
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Decode consumer-v2 feature records into one numeric XDF stream.

    A "not available" field becomes NaN: zero would be a false measurement.
    Status records are counted but not written as signals.
    """
    fields = {f.name: f for f in consumer.FEATURE_FIELDS}
    columns = tuple(name for name in FEATURE_COLUMNS if name in fields)

    def _numeric(decoded: dict[str, int | None], name: str) -> float:
        value = decoded[name]
        return float(value) if value is not None else float("nan")

    rows: list[list[float]] = []
    timestamps: list[float] = []
    statuses = 0
    # The origin is the FIRST record of the whole capture, not of this
    # sidecar: the feature app often starts after the raw subscription. Using
    # the sidecar's own first record would shift every feature sample onto the
    # raw session start and silently break raw<->feature alignment.
    t0_ns = capture_origin_ns
    for t_ns, frame in sorted(records, key=lambda item: item[0]):
        if len(frame) == consumer.FEATURE_BYTES:
            try:
                decoded = consumer.decode_feature(frame)
            except consumer.ConsumerCodecError as exc:
                raise RecoveryError(f"undecodable feature frame in sidecar: {exc}") from exc
            rows.append([_numeric(decoded, name) for name in columns])
            timestamps.append(wall_origin_s + (t_ns - t0_ns) / 1e9)
        elif len(frame) == consumer.STATUS_BYTES:
            statuses += 1
        else:
            raise RecoveryError(
                f"feature sidecar holds a frame of {len(frame)} bytes "
                f"(expected {consumer.FEATURE_BYTES} feature or {consumer.STATUS_BYTES} status)"
            )
    if not rows:
        raise RecoveryError("the features sidecar holds no feature frames")
    payload: dict[str, Any] = {
        "name": "FEATURES",
        "type": "Features",
        "channel_count": len(columns),
        "sampling_rate": 0.0,
        "channel_format": "float32",
        "channel_names": list(columns),
        "channel_units": [str(fields[name].unit or "") for name in columns],
        "source_id": "synapse-recovered-features",
        "data": np.asarray(rows, dtype=np.float32),
        "timestamps": np.asarray(timestamps, dtype=np.float64),
    }
    counts = {"features": len(rows), "status": statuses}
    return [payload], counts


def recover_capture(  # noqa: PLR0915 - decode, hash, write and verify in one place
    *,
    raw: Path | None = None,
    features: Path | None = None,
    out: Path,
    manifest: Path | None = None,
    bench: bool = False,
    utc0_s: float | None = None,
    device_id: str | None = None,
    fit: bool = False,
) -> RecoverySummary:
    """Rebuild an XDF (and optionally FIT) from captured phone frames.

    Args:
        raw: A ``.synapse-raw.bin`` phone sidecar, if the raw consent was given.
        features: A ``.synapse.bin`` feature sidecar, if the signal_quality
            consent was given.
        out: Output directory, chosen explicitly by the caller.
        manifest: Consent / hash manifest. Required for human data.
        bench: Assert the capture is an off-body bench session (no consent).
        utc0_s: Unix time of the first captured frame; overrides the manifest.
        device_id: Bonded band serial for the optional FIT export.
        fit: Also export a FIT file (requires a UTC anchor and a serial).

    Returns:
        A :class:`RecoverySummary` describing exactly what was written.

    Raises:
        RecoveryError: Missing consent, a hash mismatch, a truncated/undecodable
            frame, a failed XDF round-trip, or a missing FIT prerequisite.
    """
    if raw is None and features is None:
        raise RecoveryError("nothing to recover: pass --raw and/or --features")
    meta = load_manifest(manifest, bench=bench)
    if utc0_s is None:
        utc0_s = next((meta[key] for key in UTC_KEYS if key in meta), None)
    serial = device_id or meta.get("device_serial")

    raw_records = read_capture(raw, meta) if raw is not None else []
    feature_records = read_capture(features, meta) if features is not None else []
    first_ns = min((t for t, _ in (*raw_records, *feature_records)), default=0)
    warnings: list[str] = []
    if utc0_s is None:
        wall_origin_s = first_ns / 1e9
        warnings.append(
            "no utc0_s: XDF timestamps are capture-relative, not dates; FIT export needs "
            "--utc0-s or a manifest utc0_s"
        )
    else:
        wall_origin_s = float(utc0_s)

    payload: list[dict[str, Any]] = []
    frames: dict[str, int] = {}
    samples: dict[str, int] = {}
    if raw_records:
        raw_payload, raw_frames, raw_samples = _raw_payload(
            raw_records, wall_origin_s, str(serial) if serial else None, warnings
        )
        payload += raw_payload
        frames.update(raw_frames)
        samples.update(raw_samples)
    if feature_records:
        feature_payload, feature_counts = _feature_payload(feature_records, wall_origin_s, first_ns)
        payload += feature_payload
        frames.update(feature_counts)
        samples.update({"FEATURES": int(np.asarray(feature_payload[0]["data"]).shape[0])})

    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    source = raw if raw is not None else features
    assert source is not None  # guarded by the "nothing to recover" check above
    stem = source.stem.replace(".synapse-raw", "").replace(".synapse", "")
    xdf_path = out_dir / f"{stem}_recovered.xdf"
    write_xdf(xdf_path, payload)

    import pyxdf

    loaded, _header = pyxdf.load_xdf(str(xdf_path))
    recovered = sum(len(stream["time_stamps"]) for stream in loaded)
    expected = sum(int(np.asarray(item["data"]).shape[0]) for item in payload)
    if recovered != expected:
        raise RecoveryError(f"XDF round-trip mismatch: wrote {expected}, read back {recovered}")

    fit_path: Path | None = None
    if fit:
        if utc0_s is None:
            raise RecoveryError("--fit needs a UTC anchor: pass --utc0-s or manifest utc0_s")
        if not serial:
            raise RecoveryError("--fit needs a bonded band serial: pass --device-id")
        from synapse24.export import export_session_fit

        fit_path = out_dir / f"{stem}_recovered.fit"
        export_session_fit(
            xdf_path,
            fit_path,
            str(serial),
            utc0_s=float(utc0_s),
            lsl_t0_s=wall_origin_s,
        )

    return RecoverySummary(
        out_dir=out_dir,
        xdf_path=xdf_path,
        fit_path=fit_path,
        frames=frames,
        samples=samples,
        sha256=hashlib.sha256(xdf_path.read_bytes()).hexdigest(),
        warnings=warnings,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for phone-capture recovery."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--raw", type=Path, help="a .synapse-raw.bin phone sidecar")
    parser.add_argument("--features", type=Path, help="a .synapse.bin feature sidecar")
    parser.add_argument("--out", type=Path, required=True, help="output directory (no default)")
    parser.add_argument("--manifest", type=Path, help="consent / hash manifest JSON")
    parser.add_argument("--bench", action="store_true", help="off-body capture, no consent needed")
    parser.add_argument("--utc0-s", type=float, help="Unix time of the first captured frame")
    parser.add_argument("--device-id", help="bonded band serial for --fit")
    parser.add_argument("--fit", action="store_true", help="also export a FIT file")
    args = parser.parse_args(argv)
    try:
        summary = recover_capture(
            raw=args.raw,
            features=args.features,
            out=args.out,
            manifest=args.manifest,
            bench=args.bench,
            utc0_s=args.utc0_s,
            device_id=args.device_id,
            fit=args.fit,
        )
    except RecoveryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary.to_dict(), indent=2, sort_keys=True))
    for warning in summary.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
