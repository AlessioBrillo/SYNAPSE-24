"""Utilities for XDF (Extensible Data Format) writing and LSL stream configuration.

Implements full XDF 1.0 writing capability without LabRecorder dependency,
and provides multi-stream LSL synchronization for SYNAPSE-24 tiered acquisition.
"""

from __future__ import annotations

import json
import struct
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from types import TracebackType

import numpy as np
import numpy.typing as npt
import pyxdf
from pylsl import StreamInfo, StreamOutlet, local_clock

# The XDF chunk encoder is the SDK's (Apache-2.0 device layer): one
# implementation of the format, shared by the host pipeline and the SDK CLI.
from synapse_device.xdf_writer import write_varlen_int
from synapse_device.xdf_writer import write_xdf as _write_xdf_chunks

# XDF 1.0 format constants
XDF_MAGIC = b"XDF:"
XDF_VERSION = 1
XDF_CHUNK_TAGS = {
    "FILEHEADER": 1,
    "STREAMHEADER": 2,
    "SAMPLES": 3,
    "CLOCK": 4,
    "BOUNDARY": 5,
}


@dataclass(frozen=True)
class StreamCapability:
    """Machine-readable stream capability descriptor."""

    stream_type: str
    units: str
    sampling_rate: float
    quality_metrics: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        """Serialize capability to JSON."""
        return json.dumps(self.__dict__)


@dataclass(frozen=True)
class StreamConfig:
    """Immutable stream configuration for XDF export."""

    name: str
    stream_type: str
    channel_count: int
    sampling_rate: float
    channel_format: str = "float32"
    channel_names: list[str] = field(default_factory=list)
    channel_units: list[str] = field(default_factory=list)
    source_id: str = ""
    tier: int = 0
    device: str = "SYNAPSE-24"
    model: str = "Phase0"
    software: str = "synapse24"
    version: str = "0.1.0"
    metadata: dict[str, Any] = field(default_factory=dict)
    capability: StreamCapability | None = None

    def __post_init__(self) -> None:
        """Set default values for optional fields."""
        if not self.channel_names:
            object.__setattr__(
                self, "channel_names", [f"CH{i + 1}" for i in range(self.channel_count)]
            )
        if not self.channel_units:
            object.__setattr__(self, "channel_units", [""] * self.channel_count)
        if not self.source_id:
            object.__setattr__(self, "source_id", f"synapse24_{self.name}_{uuid.uuid4().hex[:8]}")


def create_stream_info(config: StreamConfig) -> StreamInfo:
    """Create an LSL StreamInfo from StreamConfig."""
    info = StreamInfo(
        name=config.name,
        type=config.stream_type,
        channel_count=config.channel_count,
        nominal_srate=config.sampling_rate,
        channel_format=config.channel_format,
        source_id=config.source_id,
    )

    # Channel metadata
    chns = info.desc().append_child("channels")
    for ch_name, ch_unit in zip(config.channel_names, config.channel_units):
        ch = chns.append_child("channel")
        ch.append_child_value("label", ch_name)
        ch.append_child_value("unit", ch_unit)
        ch.append_child_value("type", config.stream_type)

    # Device metadata
    device = info.desc().append_child("device")
    device.append_child_value("manufacturer", config.device)
    device.append_child_value("model", config.model)

    # Acquisition metadata
    acq = info.desc().append_child("acquisition")
    acq.append_child_value("software", config.software)
    acq.append_child_value("version", config.version)
    acq.append_child_value("tier", str(config.tier))

    # Custom metadata
    if config.metadata:
        meta = info.desc().append_child("metadata")
        for key, value in config.metadata.items():
            meta.append_child_value(key, str(value))

    # Capability descriptor
    if config.capability:
        cap = info.desc().append_child("capability")
        cap.append_child_value("descriptor", config.capability.to_json())

    return info


def create_stream_info_from_dict(d: dict[str, Any]) -> StreamInfo:
    """Create StreamInfo from dictionary (backward compatibility)."""
    stream_type = d.get("type", "Other")
    # Markers/Metadata carry varlen strings on the wire — default their format
    # to "string" unless the caller overrides explicitly (a float32 header on
    # string payload misaligns every third-party XDF reader).
    default_format = "string" if stream_type in ("Markers", "Metadata") else "float32"
    config = StreamConfig(
        name=d.get("name", "SYNAPSE_STREAM"),
        stream_type=stream_type,
        channel_count=d.get("channel_count", 1),
        sampling_rate=d.get("sampling_rate", 0),
        channel_format=d.get("channel_format", default_format),
        channel_names=d.get("channel_names", []),
        channel_units=d.get("channel_units", []),
        source_id=d.get("source_id", ""),
        tier=d.get("tier", 0),
        device=d.get("device", "SYNAPSE-24"),
        model=d.get("model", "Phase0"),
        metadata=d.get("metadata", {}),
    )
    return create_stream_info(config)


class LSLStreamManager:
    """Manages multiple synchronized LSL outlets for real-time streaming."""

    def __init__(self) -> None:
        """Initialize empty stream manager."""
        self._outlets: dict[str, StreamOutlet] = {}
        self._configs: dict[str, StreamConfig] = {}

    def add_stream(self, stream_id: str, config: StreamConfig) -> StreamOutlet:
        """Register a stream and create its LSL outlet."""
        if stream_id in self._outlets:
            raise ValueError(f"Stream {stream_id} already registered")

        info = create_stream_info(config)
        outlet = StreamOutlet(info, chunk_size=32, max_buffered=360)
        self._outlets[stream_id] = outlet
        self._configs[stream_id] = config
        return outlet

    def push_sample(
        self, stream_id: str, sample: npt.NDArray[np.float64], timestamp: float | None = None
    ) -> None:
        """Push a single sample to the outlet with LSL clock timestamp."""
        if stream_id not in self._outlets:
            raise KeyError(f"Stream {stream_id} not registered")

        if timestamp is None:
            timestamp = local_clock()

        self._outlets[stream_id].push_sample(sample.astype(np.float32), timestamp)

    def push_chunk(
        self,
        stream_id: str,
        data: npt.NDArray[np.float64],
        timestamps: npt.NDArray[np.float64] | None = None,
    ) -> None:
        """Push a chunk of samples with timestamps."""
        if stream_id not in self._outlets:
            raise KeyError(f"Stream {stream_id} not registered")

        if timestamps is None:
            n_samples = data.shape[0]
            timestamps = (
                local_clock() + np.arange(n_samples) / self._configs[stream_id].sampling_rate
            )

        self._outlets[stream_id].push_chunk(data.astype(np.float32), timestamps.astype(np.float64))

    def stream_all(
        self, streams_data: dict[str, tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]]
    ) -> None:
        """Stream all registered streams synchronously from pre-loaded data.

        Args:
            streams_data: Dict of stream_id -> (data, timestamps)
                data: (n_samples, n_channels) float32
                timestamps: (n_samples,) float64 in LSL clock domain
        """
        # Verify all streams have same number of samples (for synchronous streaming)
        n_samples: int = 0
        for stream_id, (data, timestamps) in streams_data.items():
            if stream_id not in self._outlets:
                raise KeyError(f"Stream {stream_id} not registered")
            if n_samples == 0:
                n_samples = data.shape[0]
            elif data.shape[0] != n_samples:
                raise ValueError(
                    f"Stream {stream_id} has {data.shape[0]} samples, expected {n_samples}"
                )

        # Push in chunks for efficiency
        chunk_size = 256
        for i in range(0, n_samples, chunk_size):
            end = min(i + chunk_size, n_samples)
            for stream_id, (data, timestamps) in streams_data.items():
                self.push_chunk(stream_id, data[i:end], timestamps[i:end])

    def get_outlet(self, stream_id: str) -> StreamOutlet:
        return self._outlets[stream_id]

    def __enter__(self) -> Self:
        """Enter context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Exit context manager - outlets auto-cleanup on garbage collection."""


# XDF 1.0 boundary-chunk signature (enables forward-scan recovery on corruption).
XDF_BOUNDARY_SIGNATURE = bytes(
    [
        0x43,
        0xA5,
        0x46,
        0xDC,
        0xCB,
        0xF5,
        0x41,
        0x0F,
        0xB3,
        0x0E,
        0xD5,
        0x46,
        0x73,
        0x83,
        0xCB,
        0xE4,
    ]
)

XDF_FILEHEADER_XML = b"<info><version>1.0</version></info>"


def _channel_format_from_xml(xml: str) -> str:
    """Extract <channel_format> from an LSL StreamInfo XML document."""
    import re

    match = re.search(r"<channel_format>(.*?)</channel_format>", xml)
    if match:
        return match.group(1).strip() or "float32"
    return "float32"


def _write_string(f: IO[bytes], s: str) -> None:
    """Write UTF-8 string with varlen length prefix."""
    encoded = s.encode("utf-8")
    write_varlen_int(f, len(encoded))
    f.write(encoded)


def write_xdf(  # noqa: PLR0915
    output_path: Path,
    streams: list[dict[str, Any]],
    file_metadata: dict[str, Any] | None = None,
) -> None:
    """Write multiple streams to XDF 1.0 file.

    The format encoder lives in the SDK (``synapse_device.xdf_writer``), which
    is the single implementation of the XDF chunk layout: the host pipeline
    and the SDK CLI write files that ``pyxdf`` reads back identically.

    Args:
        output_path: Path to output .xdf file
        streams: List of stream dictionaries with keys:
            - 'data': np.ndarray of shape (n_samples, n_channels) or (n_samples,)
            - 'timestamps': np.ndarray of shape (n_samples,) in seconds (LSL clock domain)
            - 'info': StreamInfo object, StreamConfig, or dict with stream metadata
        file_metadata: Optional file-level metadata
    """
    payload: list[dict[str, Any]] = []
    for stream_dict in streams:
        data = stream_dict["data"]
        timestamps = stream_dict["timestamps"]
        info = stream_dict["info"]

        if data.ndim == 1:
            data = data.reshape(-1, 1)
        n_samples, n_channels = data.shape

        if len(timestamps) != n_samples:
            raise ValueError(f"Timestamp count ({len(timestamps)}) != sample count ({n_samples})")

        # Extract StreamConfig. A StreamInfo carries its full header
        # (channel_format, labels, units, tier/device metadata) only in
        # its XML: re-deriving a bare config from scalar accessors drops
        # channel_format, so string streams (Markers/Metadata) were
        # re-emitted as float32 headers while the payload stayed strings.
        # pyxdf then consumed the wrong byte count per sample and silently
        # dropped every stream after the corrupted one.
        header_xml: bytes | None = None
        if isinstance(info, StreamConfig):
            config = info
        elif isinstance(info, StreamInfo):
            original_xml = info.as_xml()
            config = StreamConfig(
                name=info.name(),
                stream_type=info.type(),
                channel_count=info.channel_count(),
                sampling_rate=info.nominal_srate(),
                channel_format=_channel_format_from_xml(original_xml),
                source_id=info.source_id(),
            )
            header_xml = original_xml.encode("utf-8")
        elif isinstance(info, dict):
            dict_type = info.get("type", "Other")
            dict_format = info.get(
                "channel_format",
                "string" if dict_type in ("Markers", "Metadata") else "float32",
            )
            config = StreamConfig(
                name=info.get("name", "STREAM"),
                stream_type=dict_type,
                channel_count=info.get("channel_count", n_channels),
                sampling_rate=info.get("sampling_rate", 0),
                channel_format=dict_format,
                channel_names=info.get("channel_names", []),
                channel_units=info.get("channel_units", []),
                source_id=info.get("source_id", ""),
                tier=info.get("tier", 0),
                metadata=info.get("metadata", {}),
            )
        else:
            raise TypeError(f"Unsupported info type: {type(info)}")

        if config.channel_count != n_channels:
            raise ValueError(
                f"Channel count mismatch: config={config.channel_count}, data={n_channels}"
            )

        entry: dict[str, Any] = {
            "name": config.name,
            "type": config.stream_type,
            "channel_count": config.channel_count,
            "sampling_rate": config.sampling_rate,
            "channel_format": config.channel_format,
            "channel_names": config.channel_names,
            "channel_units": config.channel_units,
            "source_id": config.source_id,
            # The device, the acquisition (with the tier) and the metadata
            # travel with the stream: a recording that does not say which pod
            # and which tier produced it is much harder to interpret.
            "device": {
                "manufacturer": config.device,
                "model": config.model,
            },
            "acquisition": {
                "software": config.software,
                "version": config.version,
                "tier": str(config.tier),
            },
            "metadata": config.metadata,
            "data": data,
            "timestamps": timestamps,
        }
        if header_xml is not None:
            entry["header_xml"] = header_xml
        payload.append(entry)

    _write_xdf_chunks(Path(output_path), payload, file_metadata)


def generate_synthetic_timestamps(
    n_samples: int,
    sampling_rate: float,
    start_time: float | None = None,
) -> npt.NDArray[np.float64]:
    """Generate regularly spaced timestamps in LSL clock domain."""
    if start_time is None:
        start_time = local_clock()
    return start_time + np.arange(n_samples, dtype=np.float64) / sampling_rate


def verify_xdf_roundtrip(
    streams: list[dict[str, Any]],
    output_path: Path,
) -> dict[str, Any]:
    """Write streams to XDF and verify every sample survives the round-trip.

    Two-node LSL/XDF proof for the Phase 0 exit gate (Roadmap.md §4, LSL/XDF
    from day one): any dropped packet fails loudly instead of biasing
    downstream fusion windows.

    Args:
        streams: List of dicts with keys ``name``, ``type``, ``data``
            ``(n_samples, n_channels)``, ``timestamps`` ``(n_samples,)``,
            ``sampling_rate``. Optional ``drop_last_n`` fault-injects a
            truncated write while still expecting the full sample count.
        output_path: Destination ``.xdf`` file.

    Returns:
        Dict with ``n_streams``, ``all_streams_valid``, ``total_expected``,
        ``total_recovered``, ``total_dropped`` and per-stream details.
    """
    output_path = Path(output_path)
    expected_counts: dict[str, int] = {}
    write_payload: list[dict[str, Any]] = []

    for spec in streams:
        data = np.asarray(spec["data"])
        timestamps = np.asarray(spec["timestamps"], dtype=np.float64)
        expected_counts[spec["name"]] = int(data.shape[0])

        drop_n = int(spec.get("drop_last_n", 0))
        if drop_n:
            data = data[: data.shape[0] - drop_n]
            timestamps = timestamps[: timestamps.shape[0] - drop_n]

        n_channels = data.shape[1] if data.ndim == 2 else 1
        is_string = data.dtype.kind in ("U", "S", "O")
        write_payload.append(
            {
                "data": data,
                "timestamps": timestamps,
                "info": StreamConfig(
                    name=spec["name"],
                    stream_type=spec.get("type", "Other"),
                    channel_count=n_channels,
                    sampling_rate=float(spec.get("sampling_rate", 0)),
                    channel_format=spec.get("channel_format", "string" if is_string else "float32"),
                    channel_names=list(spec.get("channel_names") or []),
                    channel_units=list(spec.get("channel_units") or []),
                    source_id=spec.get("source_id", ""),
                    tier=int(spec.get("tier", 0)),
                    device=str(spec.get("device", "SYNAPSE-24")),
                    model=str(spec.get("model", "Phase0")),
                    metadata=dict(spec.get("metadata") or {}),
                ),
            }
        )

    write_xdf(output_path, write_payload)
    summary = validate_xdf(output_path)

    recovered_by_name = {s["name"]: int(s["n_samples"]) for s in summary["streams"]}
    per_stream = []
    total_expected = 0
    total_recovered = 0
    for name, expected in expected_counts.items():
        recovered = recovered_by_name.get(name, 0)
        dropped = max(expected - recovered, 0)
        total_expected += expected
        total_recovered += recovered
        per_stream.append(
            {
                "name": name,
                "expected": expected,
                "recovered": recovered,
                "dropped": dropped,
                "valid": dropped == 0 and name in recovered_by_name,
            }
        )

    all_valid = bool(
        summary["validation"]["all_streams_valid"]
        and len(summary["streams"]) == len(expected_counts)
        and all(s["valid"] for s in per_stream)
    )
    return {
        "file": str(output_path),
        "n_streams": len(per_stream),
        "all_streams_valid": all_valid,
        "total_expected": total_expected,
        "total_recovered": total_recovered,
        "total_dropped": total_expected - total_recovered,
        "per_stream": per_stream,
    }


def channel_units_from_info(info: dict[str, Any]) -> list[str]:
    """The unit each channel DECLARES in the XDF header, in channel order.

    pyxdf parses the XML header into nested lists: ``desc[0]["channels"][0]["channel"]`` is a list
    of ``{"label": [...], "unit": [...]}``. A stream that declares nothing (the older outlets did
    not) gives ``[]``: the caller must not invent a unit for it, a wrong one is worse than none.
    """
    try:
        channels = info["desc"][0]["channels"][0]["channel"]
        return [str((c.get("unit") or [""])[0] or "") for c in channels]
    except (KeyError, IndexError, TypeError, AttributeError):
        return []


# Numeric LSL/XDF channel formats -> bytes per channel value. This mirrors
# ``xdf_correction._CHANNEL_FORMAT_BYTES``; it is local to avoid a circular
# import (xdf_correction imports this module). ``double64`` is LSL's name for
# float64 and is included because the SDK writer declares it in some fixtures.
_NUMERIC_FORMAT_BYTES: dict[str, int] = {
    "int8": 1,
    "int16": 2,
    "int32": 4,
    "int64": 8,
    "float32": 4,
    "float64": 8,
    "double64": 8,
}
_STRING_FORMATS = frozenset({"string", "string_utf8"})
# Above this size the raw-chunk scan is skipped (see validate_xdf).
MAX_RAW_SCAN_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class _RawXdfScan:
    """Facts read straight from the XDF chunks, before pyxdf re-times anything."""

    formats: dict[int, tuple[str, int]]
    widths: dict[int, list[int | None]]
    timestamps: dict[int, list[float]]


def _read_varlen_at(data: bytes, offset: int) -> tuple[int, int]:
    """Return ``(value, bytes consumed)`` of the XDF varlen int at ``offset``."""
    sizes = {1: 1, 4: 4, 8: 8}
    if offset >= len(data) or data[offset] not in sizes:
        raise ValueError(f"invalid varlen prefix at byte {offset}")
    size = sizes[data[offset]]
    end = offset + 1 + size
    if end > len(data):
        raise ValueError(f"truncated varlen int at byte {offset}")
    return int.from_bytes(data[offset + 1 : end], "little"), 1 + size


def _scan_numeric_chunk(payload: bytes, n_channels: int) -> tuple[int | None, list[float]]:
    """Infer the bytes per channel value from a SAMPLES chunk's exact byte count.

    Every sample is ``[u8 timestamp flag][f64 timestamp if flag][values...]``.
    Trying each plausible width and requiring the parse to end exactly at the
    chunk end makes the inference independent of the *declared* format, which
    is the point: the SDK writer encodes numeric values as float32 whatever
    the header says, while the correction pass slices them by the declared
    width.
    """
    try:
        n_samples, cursor = _read_varlen_at(payload, 0)
    except ValueError:
        return None, []
    # What LabRecorder writes: every sample stamped, so the records have one size. Read them at once;
    # sample by sample a six-hour recording takes minutes.
    for width in (1, 2, 4, 8):
        size = 9 + width * n_channels
        if n_samples and cursor + n_samples * size == len(payload):
            records = np.frombuffer(payload, np.uint8, offset=cursor).reshape(n_samples, size)
            if np.all(records[:, 0] == 8):
                return width, records[:, 1:9].copy().view("<f8").ravel().tolist()
    for width in (1, 2, 4, 8):
        pos = cursor
        stamps: list[float] = []
        ok = True
        for _ in range(n_samples):
            if pos >= len(payload):
                ok = False
                break
            flag = payload[pos]
            pos += 1
            if flag:
                if pos + 8 > len(payload):
                    ok = False
                    break
                stamps.append(struct.unpack_from("<d", payload, pos)[0])
                pos += 8
            if pos + width * n_channels > len(payload):
                ok = False
                break
            pos += width * n_channels
        if ok and pos == len(payload):
            return width, stamps
    return None, []


def _scan_string_chunk(payload: bytes, n_channels: int) -> list[float]:
    """Extract sample timestamps from a string SAMPLES chunk (no width check)."""
    try:
        n_samples, cursor = _read_varlen_at(payload, 0)
    except ValueError:
        return []
    pos = cursor
    stamps: list[float] = []
    for _ in range(n_samples):
        if pos >= len(payload):
            return []
        flag = payload[pos]
        pos += 1
        if flag:
            if pos + 8 > len(payload):
                return []
            stamps.append(struct.unpack_from("<d", payload, pos)[0])
            pos += 8
        for _channel in range(n_channels):
            try:
                length, size = _read_varlen_at(payload, pos)
            except ValueError:
                return []
            pos += size + length
            if pos > len(payload):
                return []
    return stamps if pos == len(payload) else []


def _raw_scan_xdf(file_path: Path) -> _RawXdfScan:
    """Read stream headers, encoded sample widths and raw sample timestamps."""
    import xml.etree.ElementTree as ET

    blob = file_path.read_bytes()
    pos = len(XDF_MAGIC) if blob.startswith(XDF_MAGIC) else 0
    formats: dict[int, tuple[str, int]] = {}
    widths: dict[int, list[int | None]] = {}
    timestamps: dict[int, list[float]] = {}

    while pos + 2 <= len(blob):
        try:
            chunk_len, consumed = _read_varlen_at(blob, pos)
        except ValueError:
            break
        pos += consumed
        if pos + 2 > len(blob):
            break
        tag = struct.unpack_from("<H", blob, pos)[0]
        pos += 2
        stream_id: int | None = None
        if tag in (
            XDF_CHUNK_TAGS["STREAMHEADER"],
            XDF_CHUNK_TAGS["SAMPLES"],
            XDF_CHUNK_TAGS["CLOCK"],
        ):
            if pos + 4 > len(blob):
                break
            stream_id = struct.unpack_from("<I", blob, pos)[0]
            pos += 4
        data_len = chunk_len - 2 - (4 if stream_id is not None else 0)
        if data_len < 0 or pos + data_len > len(blob):
            break
        data = blob[pos : pos + data_len]
        pos += data_len
        if stream_id is None:
            continue

        if tag == XDF_CHUNK_TAGS["STREAMHEADER"]:
            try:
                root = ET.fromstring(data)
            except ET.ParseError:
                continue
            channel_format = (root.findtext("channel_format") or "float32").strip()
            channel_count = int(root.findtext("channel_count") or "1")
            formats[stream_id] = (channel_format, channel_count)
        elif tag == XDF_CHUNK_TAGS["SAMPLES"]:
            channel_format, channel_count = formats.get(stream_id, ("float32", 1))
            if channel_format in _STRING_FORMATS:
                stamps = _scan_string_chunk(data, channel_count)
                if stamps:
                    timestamps.setdefault(stream_id, []).extend(stamps)
            else:
                width, stamps = _scan_numeric_chunk(data, channel_count)
                widths.setdefault(stream_id, []).append(width)
                if stamps:
                    timestamps.setdefault(stream_id, []).extend(stamps)

    return _RawXdfScan(formats=formats, widths=widths, timestamps=timestamps)


def _gap_stats(timestamps: npt.NDArray[np.float64], nominal_srate: float) -> dict[str, Any]:
    """Count sample-time holes larger than the stream's own sample interval."""
    ts = np.asarray(timestamps, dtype=np.float64)
    ts = ts[np.isfinite(ts)]
    if ts.size < 2:
        return {"gap_count": 0, "max_gap_s": 0.0, "total_gap_s": 0.0}
    diffs = np.diff(ts)
    if nominal_srate > 0:
        expected = 1.0 / nominal_srate
        threshold = 1.5 * expected  # tolerate jitter, not a missing frame
    else:
        positive = diffs[diffs > 0]
        expected = float(np.median(positive)) if positive.size else 0.0
        threshold = 2.0 * expected if expected > 0 else float("inf")
    gaps = diffs[diffs > threshold]
    excess = np.maximum(gaps - expected, 0.0) if expected > 0 else gaps
    return {
        "gap_count": int(gaps.size),
        "max_gap_s": float(np.max(gaps)) if gaps.size else 0.0,
        "total_gap_s": float(np.sum(excess)),
    }


def _overlap_stats(stream_summaries: list[dict[str, Any]]) -> dict[str, Any]:
    """Pairwise time-range overlap between streams (irregular streams included)."""
    ranges = [
        (str(s["name"]), float(s["first_timestamp"]), float(s["last_timestamp"]))
        for s in stream_summaries
        if s.get("first_timestamp") is not None and s.get("last_timestamp") is not None
    ]
    pairwise: dict[str, float] = {}
    for i, (name_a, start_a, end_a) in enumerate(ranges):
        for name_b, start_b, end_b in ranges[i + 1 :]:
            key = f"{name_a} | {name_b}"
            pairwise[key] = max(0.0, min(end_a, end_b) - max(start_a, start_b))
    overlaps = list(pairwise.values())
    return {
        "pairwise_s": pairwise,
        "min_pairwise_s": min(overlaps) if overlaps else None,
        "all_overlap": bool(overlaps) and all(value > 0 for value in overlaps),
    }


def validate_xdf(file_path: Path) -> dict[str, Any]:
    """Validate an XDF file and return a machine-readable stream summary.

    Besides timestamp monotonicity and sample/timestamp counts, the summary
    reports per-stream gap statistics (holes larger than the stream's own
    sample interval), pairwise cross-stream time overlap, and a consistency
    check between each stream's declared ``channel_format`` and the byte width
    actually encoded in its SAMPLES chunks. The SDK writer encodes numeric
    values as float32; a header that declares a different width makes the
    correction pass slice samples at the wrong offsets, so that file is
    marked invalid. Gaps and missing overlap are reported as *statistics*
    (they can be legitimate for irregular streams) and do not by themselves
    fail validation.
    """
    file_path = Path(file_path)
    if not file_path.exists():
        raise FileNotFoundError(f"XDF file not found: {file_path}")

    streams, header = pyxdf.load_xdf(str(file_path))
    # The raw scan reads the whole file to infer encoded widths. A 6 h soak is
    # ~50 MB, but a 24/7 recording would be far larger: do not turn validation
    # into an out-of-memory failure on the very files it is meant to check.
    file_size = file_path.stat().st_size
    raw_scan_skipped = file_size > MAX_RAW_SCAN_BYTES
    raw = (
        _RawXdfScan(formats={}, widths={}, timestamps={})
        if raw_scan_skipped
        else _raw_scan_xdf(file_path)
    )

    summary: dict[str, Any] = {
        "file": str(file_path),
        "header": header,
        "n_streams": len(streams),
        "streams": [],
        "raw_scan_skipped": raw_scan_skipped,
        "validation": {
            "timestamp_monotonic": True,
            "sample_count_match": True,
            # None = not checked (oversized file), False = a real mismatch.
            "format_width_match": None if raw_scan_skipped else True,
            "validation_scope": "partial" if raw_scan_skipped else "full",
            "all_streams_valid": True,
        },
    }
    if raw_scan_skipped:
        summary.setdefault("warnings", []).append(
            f"file is {file_size} bytes; format-width check skipped above "
            f"{MAX_RAW_SCAN_BYTES} bytes (validation_scope=partial)"
        )

    for stream in streams:
        info = stream["info"]
        time_series = stream["time_series"]
        time_stamps = stream["time_stamps"]
        if np.size(time_series) == 0:
            time_series = time_series[:0]  # pyxdf gives a silent stream one row with no values

        def _first(key: str, default: Any) -> Any:
            value = info.get(key, default)
            if isinstance(value, list):
                return value[0] if value else default
            return value if value is not None else default

        # Check timestamp monotonicity
        is_monotonic = np.all(np.diff(time_stamps) >= -1e-9)  # Allow tiny numerical noise

        duration_s = float(time_stamps[-1] - time_stamps[0]) if len(time_stamps) > 1 else 0.0
        nominal_srate = float(_first("nominal_srate", 0.0) or 0.0)
        channel_format = str(_first("channel_format", "float32"))
        raw_id = info.get("stream_id")
        if isinstance(raw_id, list | tuple | np.ndarray) and len(raw_id):
            raw_id = raw_id[0]
        # pyxdf returns a plain int for stream_id (other keys are 1-element lists).
        stream_id = int(raw_id) if isinstance(raw_id, int | np.integer) else None

        declared_width = _NUMERIC_FORMAT_BYTES.get(channel_format)
        encoded_widths = raw.widths.get(stream_id, []) if stream_id is not None else []
        encoded_width = encoded_widths[0] if encoded_widths else None
        if channel_format in _STRING_FORMATS or declared_width is None or not encoded_widths:
            width_match: bool | None = None  # not checkable
        else:
            width_match = all(width == declared_width for width in encoded_widths)
            if not width_match:
                summary["validation"]["format_width_match"] = False

        # Raw (un-dejittered) sample timestamps reveal holes that pyxdf's
        # default dejitter pass would otherwise smooth away.
        raw_timestamps = raw.timestamps.get(stream_id, []) if stream_id is not None else []
        gap_source = (
            np.asarray(raw_timestamps, dtype=np.float64)
            if len(raw_timestamps) >= 2
            else np.asarray(time_stamps, dtype=np.float64)
        )
        gaps = _gap_stats(gap_source, nominal_srate)

        stream_summary: dict[str, Any] = {
            "name": str(_first("name", "")),
            "type": str(_first("type", "")),
            "channel_count": int(_first("channel_count", 0)),
            "nominal_srate": nominal_srate,
            "source_id": str(_first("source_id", "")),
            "channel_format": channel_format,
            "declared_bytes_per_value": declared_width,
            "encoded_bytes_per_value": encoded_width,
            "format_width_match": width_match,
            "channel_units": channel_units_from_info(info),
            "n_samples": len(time_series),
            "duration_s": duration_s,
            # min/max, not first/last: a stream flagged non-monotonic below must not give an
            # end before its start
            "first_timestamp": float(np.min(time_stamps)) if len(time_stamps) else None,
            "last_timestamp": float(np.max(time_stamps)) if len(time_stamps) else None,
            "actual_srate": len(time_series) / duration_s if duration_s > 0 else 0.0,
            "timestamp_monotonic": bool(is_monotonic),
            **gaps,
        }

        if not is_monotonic:
            summary["validation"]["timestamp_monotonic"] = False

        if len(time_series) != len(time_stamps):
            summary["validation"]["sample_count_match"] = False

        summary["streams"].append(stream_summary)

    summary["overlap"] = _overlap_stats(summary["streams"])
    summary["validation"]["cross_stream_overlap"] = bool(summary["overlap"]["all_overlap"])
    summary["validation"]["all_streams_valid"] = (
        summary["validation"]["timestamp_monotonic"]
        and summary["validation"]["sample_count_match"]
        and summary["validation"]["format_width_match"] is not False
    )

    return summary


def create_quality_metadata_stream(
    quality_metrics: dict[str, Any],
    stream_name: str = "SYNAPSE_Metadata",
    source_id: str | None = None,
) -> dict[str, Any]:
    """Create a metadata stream containing signal quality metrics as JSON."""
    if source_id is None:
        source_id = f"synapse24_{stream_name}_{uuid.uuid4().hex[:8]}"

    config = StreamConfig(
        name=stream_name,
        stream_type="Metadata",
        channel_count=1,
        sampling_rate=0,  # Irregular
        channel_format="string",
        channel_names=["quality_json"],
        channel_units=[""],
        source_id=source_id,
        tier=quality_metrics.get("tier", 0),
        metadata={"content": "signal_quality_metrics"},
    )

    return {
        "info": create_stream_info(config),
        "data": np.array([[json.dumps(quality_metrics, default=str)]], dtype=object),
        "timestamps": np.array([0.0], dtype=np.float64),
    }


def create_marker_stream(
    markers: list[tuple[float, str]],
    stream_name: str = "SYNAPSE_Markers",
    source_id: str | None = None,
) -> dict[str, Any]:
    """Create a marker stream from (timestamp, label) tuples."""
    if source_id is None:
        source_id = f"synapse24_{stream_name}_{uuid.uuid4().hex[:8]}"

    config = StreamConfig(
        name=stream_name,
        stream_type="Markers",
        channel_count=1,
        sampling_rate=0,  # Irregular
        channel_format="string",
        channel_names=["marker"],
        channel_units=[""],
        source_id=source_id,
    )

    if markers:
        timestamps = np.array([m[0] for m in markers], dtype=np.float64)
        data = np.array([[m[1]] for m in markers], dtype=object)
    else:
        timestamps = np.array([0.0], dtype=np.float64)
        data = np.array([[""]], dtype=object)

    return {
        "info": create_stream_info(config),
        "data": data,
        "timestamps": timestamps,
    }
