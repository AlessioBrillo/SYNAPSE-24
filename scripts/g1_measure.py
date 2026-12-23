"""The two ECG bench numbers of BRINGUP_SOP §4a, computed from the ECG stream the host receives.

The band does not send ADC counts: it sends electrode-referred microvolts, computed as
``(adc_mV - midrail) / SYNAPSE_ECG_GAIN`` (``firmware/common/sensors/ecg_ad8232.cpp``). So a wrong
``SYNAPSE_ECG_GAIN`` scales the whole ECG, and the stream itself is what measures it:

1. noise floor: electrodes shorted (RA/LA/RL together), at least 30 s, standard deviation in µV;
2. gain: a known sine into the electrodes (e.g. 1 mVpp at 10 Hz), measured three times. The stream
   shows ``r`` times the applied amplitude, with ``r = true_gain / configured_gain``, hence
   ``gain_measured = r * configured_gain`` and ``CONFIG_SYNAPSE_ECG_GAIN = round(gain_measured * 100)``.

The verdict numbers are contract values in ``config/hardware_bringup.yaml``
(``bringup.validation``), pinned by ``tools/check_contract.py``; there is no second literal here.
Noise (T14) and gain (T15) are fail-closed, signed evidence: each run writes a JSON file on PASS
and on FAIL and exits 0/1. The nominal gain and the ECG stream name come from config/hardware.yaml.

    uv run python scripts/g1_measure.py noise capture.xdf --verified-by <operator>
    uv run python scripts/g1_measure.py ecg capture.xdf
    uv run python scripts/g1_measure.py gain c1.xdf c2.xdf c3.xdf --freq 10 --applied-mvpp 1 \
        --configured-gain 1100 --verified-by <operator>
    uv run python scripts/g1_measure.py ina219 --voltage-v 3.3 --resistance-ohm 10 \
        --current-with-load-ma 330 --current-without-load-ma 5 --verified-by <operator>

``capture`` is either a ``.npy`` (1-D array of the ECG stream values, µV, at ``--fs``, default 500 Hz) or
the ``.xdf`` the live validator / LabRecorder wrote: the ``SYNAPSE_ECG_T0`` stream, first channel, at its
nominal rate. It is required for ``noise`` (one capture) and ``gain`` (one or three); ``ina219`` (T09,
the known-load check) needs no capture — it compares the INA219's current delta against Ohm's law.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import yaml

MIN_SNR_DB = 10.0  # below this the "sine" is not in the data and a gain would be a fiction
S16_LIMIT = 32767  # the wire value saturates here: a clipped sine measures a gain that is too low
FLAT_TOP_RUN = 4  # consecutive identical samples at an extreme: an ADC rail, not a sine
FLAT_TOP_FRACTION = 0.5  # the repeating level must sit at least this far from the signal centre
ROOT = Path(__file__).resolve().parents[1]
BRINGUP_YAML = ROOT / "config" / "hardware_bringup.yaml"


def _contract_ecg() -> dict[str, object]:
    manifest = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text(encoding="utf-8"))
    return next(
        pod["metadata"]["ecg_config"]
        for pod in manifest["pods"]
        if "ecg_config" in pod.get("metadata", {})
    )


_ECG = _contract_ecg()
NOMINAL_GAIN = float(_ECG["gain"])  # the Kconfig default, from the manifest
ECG_STREAM = str(_ECG["lsl_stream"])


def _contract_validation() -> dict[str, object]:
    manifest = yaml.safe_load(BRINGUP_YAML.read_text(encoding="utf-8"))
    validation = manifest["bringup"]["validation"]
    return validation


_VALIDATION = _contract_validation()


def load_thresholds() -> dict[str, float]:
    """The §4a pass/fail numbers: one executable set, owned by the bringup contract."""
    keys = (
        "ecg_noise_max_uv",
        "ecg_gain_repeatability_pct",
        "ecg_gain_nominal_dev_pct",
        "min_capture_s",
    )
    try:
        return {key: float(_VALIDATION[key]) for key in keys}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid §4a thresholds in config/hardware_bringup.yaml: {exc}") from exc


def load_capture(path: Path, fs: float) -> tuple[npt.NDArray[np.float64], float]:
    """(ECG values in µV, sampling rate) from a ``.npy`` or an ``.xdf``.

    Refuses what the fits below cannot handle: more than one channel, or an XDF with dropped samples
    (they assume uniform sampling, and a hole would give a wrong frequency or amplitude).
    """
    if path.suffix.lower() != ".xdf":
        x = np.load(path).astype(np.float64)
        if x.ndim == 2 and x.shape[1] == 1:
            x = x[:, 0]
        if x.ndim != 1:
            raise ValueError(f"{path}: expected one channel of ECG values, got shape {x.shape}")
        return x, fs
    from synapse24.export import load_xdf_streams  # noqa: PLC0415 - needs pyxdf, only for XDF

    for stream in load_xdf_streams(path):
        if stream.name != ECG_STREAM:
            continue
        rate = float(stream.nominal_srate or stream.sample_rate_hz or fs)
        dt = np.diff(stream.timestamps)
        if dt.size and dt.max() > 2.5 * np.median(dt):
            raise ValueError(
                f"{ECG_STREAM} has gaps (longest {dt.max() * 1000:.0f} ms, typical "
                f"{np.median(dt) * 1000:.1f} ms): the capture is not usable for a gain or a noise figure"
            )
        return stream.data[:, 0].astype(np.float64), rate
    raise ValueError(f"no {ECG_STREAM} stream in {path}")


def configured_gain_for(serial: str | None) -> float | None:
    """The gain the band is actually using, from its manufacturing record."""
    if not serial:
        return None
    path = ROOT / "data" / "calibration" / f"{serial}.json"
    if not path.exists():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    value = record.get("ecg_gain_x100")
    return int(value) / 100.0 if value else None


def noise_floor_uv(
    wire_uv: npt.ArrayLike, configured_gain: float | None = None
) -> dict[str, float]:
    """Std of a shorted-input recording, in µV at the configured gain (SOP §4a.1).

    ``std_uv`` is the number on the wire. The firmware already divides the
    ADC reading by the configured (calibrated) gain and the raw encoder scales
    mV to uV, so the wire number is electrode-referred uV when a gain was
    applied: ``true_noise_uv`` is the same figure, not a second correction.
    Scaling by nominal/actual here would double-correct a calibrated band.
    """
    x = np.asarray(wire_uv, dtype=np.float64)
    if x.size < 2:
        raise ValueError("need at least two samples")
    std = float(np.std(x, ddof=1))
    result = {"std_uv": std, "mean_uv": float(np.mean(x)), "true_noise_uv": std}
    if configured_gain is not None:
        result["configured_gain"] = float(configured_gain)
    return result


def ecg_on_body(wire_uv: npt.ArrayLike, fs: float) -> dict[str, float | int | None]:
    """How large the heartbeat is where the electrodes are: a measurement, not a gate (SOP §3).

    ``r_wave_uv`` is the median height of the R wave over the quiet stretch 350 to 250 ms before it,
    ``noise_uv`` the median standard deviation of those stretches. With no beat found both are None.
    """
    from synapse24.signal_quality.ecg import detect_r_peaks_neurokit  # noqa: PLC0415 - heavy import

    x = np.asarray(wire_uv, dtype=np.float64)
    first, last = int(0.35 * fs), int(0.25 * fs)
    peaks = [int(p) for p in detect_r_peaks_neurokit(x, round(fs)) if p >= first]
    result: dict[str, float | int | None] = {
        "duration_s": x.size / fs,
        "beats": len(peaks),
        "hr_bpm": None,
        "r_wave_uv": None,
        "noise_uv": None,
    }
    if len(peaks) >= 2:
        quiet = [x[p - first : p - last] for p in peaks]
        heights = [abs(x[p] - q.mean()) for p, q in zip(peaks, quiet, strict=True)]
        result["hr_bpm"] = 60.0 * fs / float(np.median(np.diff(peaks)))
        result["r_wave_uv"] = float(np.median(heights))
        result["noise_uv"] = float(np.median([q.std() for q in quiet]))
    return result


def _longest_run(mask: npt.NDArray[np.bool_]) -> int:
    """Longest stretch of consecutive True values in a 1-D boolean mask."""
    if mask.size == 0:
        return 0
    edges = np.flatnonzero(mask[1:] != mask[:-1]) + 1
    starts = np.r_[0, edges]
    ends = np.r_[edges, mask.size]
    true_starts = mask[starts]
    if not np.any(true_starts):
        return 0
    return int(np.max(ends[true_starts] - starts[true_starts]))


def _is_clipped(x: npt.NDArray[np.float64]) -> bool:
    """The s16 limit or a flat top at an extreme invalidates a gain fit.

    The validator now writes the ECG in microvolts (the contract's display
    unit), so a real capture never reaches +/-32767 uV: the ADC rails clip the
    front end well below that. A clipped sine therefore shows up as repeated
    identical values at the top or bottom of the trace, and fitting it would
    report a gain that is too low. Both shapes are refused.
    """
    if np.any(np.abs(x) >= S16_LIMIT):
        return True
    hi, lo = float(np.max(x)), float(np.min(x))
    span = hi - lo
    if span <= 0:
        return False  # a constant trace has no sine to fit
    centre = float(np.median(x))
    for level in (hi, lo):
        if abs(level - centre) < FLAT_TOP_FRACTION * span:
            continue
        if _longest_run(x == level) >= FLAT_TOP_RUN:
            return True
    return False


def gain_from_sine(
    wire_uv: npt.ArrayLike,
    fs: float,
    freq_hz: float,
    applied_mvpp: float,
    *,
    configured_gain: float = NOMINAL_GAIN,
) -> dict[str, Any]:
    """Real front-end gain from a known sine (SOP §4a.2).

    Least-squares fit of ``a*sin + b*cos + c`` at the known frequency: it ignores the DC offset and
    the noise, and does not need a whole number of periods.
    """
    x = np.asarray(wire_uv, dtype=np.float64)
    if _is_clipped(x):
        raise ValueError(
            "the stream is clipped (s16 limit or a flat top at the extreme): "
            "reduce the applied amplitude (or the gain)"
        )
    t = np.arange(x.size) / fs
    basis = np.column_stack(
        [np.sin(2 * np.pi * freq_hz * t), np.cos(2 * np.pi * freq_hz * t), np.ones_like(t)]
    )
    coef, *_ = np.linalg.lstsq(basis, x, rcond=None)
    amplitude = float(np.hypot(coef[0], coef[1]))
    residual = x - basis @ coef
    resid_rms = float(np.sqrt(np.mean(residual**2)))
    snr_db = float(20 * np.log10(amplitude / resid_rms)) if resid_rms > 0 else float("inf")
    if snr_db < MIN_SNR_DB:
        raise ValueError(
            f"no {freq_hz} Hz sine in the capture (SNR {snr_db:.1f} dB < {MIN_SNR_DB} dB): "
            "wrong frequency, input not connected, or the ADC is saturated"
        )
    ratio = 2 * amplitude / (applied_mvpp * 1000.0)  # stream pp (µV) / applied pp (µV)
    gain_measured = ratio * configured_gain
    return {
        "gain_measured": gain_measured,
        "sdkconfig_ecg_gain": round(gain_measured * 100),
        "stream_over_applied": ratio,
        "amplitude_uv": amplitude,
        "snr_db": snr_db,
        "offset_uv": float(coef[2]),
    }


INA219_TOLERANCE = 0.05  # T09: the measured current delta must be within ±5 % of Ohm's law


def ina219_known_load(
    voltage_v: float,
    resistance_ohm: float,
    with_load_ma: float,
    without_load_ma: float,
    verified_by: str,
    *,
    serial: str | None = None,
    session: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """T09: check the INA219's current delta against a known resistive load.

    The multimeter voltage and the load resistance give Ohm's law ``V / R`` in
    amps, i.e. ``1000 * V / R`` in mA — the unit of both current inputs and of
    the monitor's own reading ``with_load - without_load`` (the baseline
    subtracts what the board draws anyway). A ratio within ±5 % passes. Bad
    inputs are refused, never scored: a non-positive resistance or voltage, a
    non-finite number or a negative delta cannot describe a valid measurement.
    The identity fields (timestamp, serial, session) let a signed row be tied
    to one band and one session without changing the ±5 % rule.
    """
    if not verified_by or not str(verified_by).strip():
        raise ValueError("--verified-by is required: a T09 result needs a verifier")
    values = {
        "voltage_v": voltage_v,
        "resistance_ohm": resistance_ohm,
        "current_with_load_ma": with_load_ma,
        "current_without_load_ma": without_load_ma,
    }
    numbers: dict[str, float] = {}
    for name, raw in values.items():
        try:
            number = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be a finite number, got {raw!r}") from exc
        if not math.isfinite(number):
            raise ValueError(f"{name} must be a finite number, got {raw!r}")
        numbers[name] = number
    if numbers["resistance_ohm"] <= 0:
        raise ValueError("resistance_ohm must be > 0")
    if numbers["voltage_v"] <= 0:
        raise ValueError("voltage_v must be > 0")
    delta = numbers["current_with_load_ma"] - numbers["current_without_load_ma"]
    if delta < 0:
        raise ValueError("the current with the load must be >= the current without it")
    expected = 1000.0 * numbers["voltage_v"] / numbers["resistance_ohm"]  # A -> mA
    ratio = delta / expected
    passed = abs(ratio - 1.0) <= INA219_TOLERANCE
    result: dict[str, Any] = {
        "test_id": "T09",
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "threshold": "±5%",
        "voltage_v": numbers["voltage_v"],
        "resistance_ohm": numbers["resistance_ohm"],
        "current_with_load_ma": numbers["current_with_load_ma"],
        "current_without_load_ma": numbers["current_without_load_ma"],
        "expected_ma": expected,
        "measured_delta_ma": delta,
        "ratio": ratio,
        "verified_by": str(verified_by).strip(),
        "timestamp": timestamp or datetime.now(UTC).isoformat(),
    }
    if serial:
        result["serial"] = serial
    if session:
        result["session"] = session
    return result


def _signed_identity(args: argparse.Namespace) -> dict[str, Any]:
    """The signature and identity every evidence row carries, T09/T14/T15 alike."""
    identity: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "verified_by": str(args.verified_by).strip(),
    }
    if args.serial:
        identity["serial"] = args.serial
    if args.session:
        identity["session"] = args.session
    return identity


def _sha256(path: Path) -> str:
    """Hash the capture itself: an evidence row must name the bytes it measured."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_evidence(test_id: str, result: dict[str, Any], evidence_dir: Path) -> None:
    """Print and persist a signed row — on FAIL as well as on PASS."""
    payload = json.dumps(result, indent=2)
    print(payload)
    evidence_dir = Path(evidence_dir)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (evidence_dir / f"{test_id}_{stamp}.json").write_text(payload + "\n", encoding="utf-8")


def _finish(result: dict[str, Any], test_id: str, evidence_dir: Path) -> int:
    _write_evidence(test_id, result, evidence_dir)
    return 0 if result["passed"] else 1


def _run_noise(args: argparse.Namespace, captures: list[Path], configured: float) -> int:
    """T14: the shorted-input noise floor against the contract's µV bound."""
    capture = captures[0]
    result: dict[str, Any] = {
        "test_id": "T14",
        **_signed_identity(args),
        "status": "FAIL",
        "passed": False,
        "threshold": None,
        "capture": str(capture),
        "capture_path": str(capture),
        "capture_sha256": None,
        "captures": [],
        "configured_gain": configured,
        "duration_s": None,
        "min_capture_s": None,
        "std_uv": None,
        "mean_uv": None,
        "true_noise_uv": None,
    }
    try:
        thresholds = load_thresholds()
        result["threshold"] = (
            f"true_noise_uv <= {thresholds['ecg_noise_max_uv']:g} uV over "
            f">= {thresholds['min_capture_s']:g} s"
        )
        result["min_capture_s"] = thresholds["min_capture_s"]
        sha = _sha256(capture)
        result["capture_sha256"] = sha
        result["captures"] = [{"path": str(capture), "sha256": sha}]
        wire, fs = load_capture(capture, args.fs)
        if fs <= 0:
            raise ValueError(f"fs must be > 0, got {fs}")  # noqa: TRY301 - refusal is the evidence
        duration_s = wire.size / fs
        result["duration_s"] = duration_s
        if duration_s < thresholds["min_capture_s"]:
            raise ValueError(  # noqa: TRY301 - refusal is the evidence
                f"capture is {duration_s:.1f} s: T14 needs >= {thresholds['min_capture_s']:g} s"
            )
        measurements = noise_floor_uv(wire, configured_gain=configured)
    except (ValueError, OSError) as exc:
        result["reason"] = str(exc)
        return _finish(result, "T14", args.evidence_dir)

    result.update(measurements)
    result["measurements"] = dict(measurements)
    passed = measurements["true_noise_uv"] <= thresholds["ecg_noise_max_uv"]
    result["passed"] = passed
    result["status"] = "PASS" if passed else "FAIL"
    if not passed:
        result["reason"] = (
            f"true noise {measurements['true_noise_uv']:.1f} uV exceeds "
            f"{thresholds['ecg_noise_max_uv']:g} uV"
        )
    return _finish(result, "T14", args.evidence_dir)


def _run_gain(args: argparse.Namespace, captures: list[Path], configured: float) -> int:
    """T15: gain from a known sine, repeatable over three captures and near nominal."""
    result: dict[str, Any] = {
        "test_id": "T15",
        **_signed_identity(args),
        "status": "FAIL",
        "passed": False,
        "threshold": None,
        "capture": str(captures[0]),
        "capture_path": str(captures[0]),
        "capture_sha256": None,
        "captures": [],
        "capture_count": len(captures),
        "configured_gain": configured,
        "nominal_gain": NOMINAL_GAIN,
        "gain_measured": None,
        "gain_measured_values": [],
        "mean_gain": None,
        "spread_pct": None,
        "nominal_deviation_pct": None,
        "measurements": [],
    }
    values: list[float] = []
    measurements: list[dict[str, Any]] = []
    try:
        thresholds = load_thresholds()
        repeatability = thresholds["ecg_gain_repeatability_pct"]
        nominal_dev = thresholds["ecg_gain_nominal_dev_pct"]
        result["threshold"] = (
            f"±{repeatability:g} % spread over three captures, "
            f"±{nominal_dev:g} % vs nominal {NOMINAL_GAIN:g}x (within 2x)"
        )
        for capture in captures:
            sha = _sha256(capture)
            result["captures"].append({"path": str(capture), "sha256": sha})
            if result["capture_sha256"] is None:
                result["capture_sha256"] = sha
            wire, fs = load_capture(capture, args.fs)
            if fs <= 0:
                raise ValueError(f"fs must be > 0, got {fs}")  # noqa: TRY301 - refusal is evidence
            fit = gain_from_sine(wire, fs, args.freq, args.applied_mvpp, configured_gain=configured)
            values.append(float(fit["gain_measured"]))
            measurements.append({"capture": str(capture), "capture_sha256": sha, **fit})
        mean = sum(values) / len(values)
        spread_pct = (max(values) - min(values)) / mean * 100.0 if mean > 0 else None
        nominal_deviation_pct = max(
            abs(value - NOMINAL_GAIN) / NOMINAL_GAIN * 100.0 for value in values
        )
        result.update(
            gain_measured=mean,
            gain_measured_values=values,
            mean_gain=mean,
            spread_pct=spread_pct,
            nominal_deviation_pct=nominal_deviation_pct,
            sdkconfig_ecg_gain=round(mean * 100),
            measurements=measurements,
        )
        reasons: list[str] = []
        if len(captures) < 3:
            reasons.append(f"three captures required for ±{repeatability:g} % repeatability")
        else:
            if spread_pct is None or spread_pct > repeatability:
                reasons.append(f"spread {spread_pct} % > {repeatability:g} %")
            if nominal_deviation_pct > nominal_dev:
                reasons.append(
                    f"nominal deviation {nominal_deviation_pct:.1f} % > {nominal_dev:g} %"
                )
            if not all(NOMINAL_GAIN / 2 <= value <= NOMINAL_GAIN * 2 for value in values):
                reasons.append("a measured gain is outside a factor of 2 of nominal")
        result["reason"] = "; ".join(reasons) if reasons else None
    except (ValueError, OSError) as exc:
        result.update(
            gain_measured_values=values,
            measurements=measurements,
            reason=str(exc),
        )
        return _finish(result, "T15", args.evidence_dir)

    passed = result["reason"] is None
    result["passed"] = passed
    result["status"] = "PASS" if passed else "FAIL"
    return _finish(result, "T15", args.evidence_dir)


def main() -> int:  # noqa: PLR0915 - one flat list of flags per measurement
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--fs", type=float, default=500.0)
    common.add_argument("--freq", type=float, default=10.0)
    common.add_argument("--applied-mvpp", type=float, default=1.0)
    common.add_argument("--configured-gain", type=float, help="gain the band is currently using")
    common.add_argument("--serial", help="band serial, to read its calibration record")
    common.add_argument("--session", help="session id recorded in the evidence row")
    common.add_argument("--voltage-v", type=float, help="T09: rail voltage from the multimeter")
    common.add_argument("--resistance-ohm", type=float, help="T09: known load")
    common.add_argument(
        "--current-with-load-ma", type=float, help="T09: INA219 current with the load"
    )
    common.add_argument(
        "--current-without-load-ma", type=float, help="T09: INA219 baseline current"
    )
    common.add_argument("--verified-by", help="who checked the measurement (T09/T14/T15)")
    common.add_argument(
        "--evidence-dir",
        type=Path,
        default=ROOT / "evidence",
        help="where to write the signed JSON evidence file",
    )
    commands = ap.add_subparsers(dest="what", required=True)
    noise_cmd = commands.add_parser("noise", parents=[common], help="T14: shorted-input noise")
    noise_cmd.add_argument("capture", type=Path, nargs=1)
    gain_cmd = commands.add_parser("gain", parents=[common], help="T15: known-sine gain")
    gain_cmd.add_argument("capture", type=Path, nargs="+")
    ecg_cmd = commands.add_parser(
        "ecg", help="beats, R-wave height and noise of an ECG on the body"
    )
    ecg_cmd.add_argument("capture", type=Path)
    ecg_cmd.add_argument("--fs", type=float, default=500.0)
    commands.add_parser("ina219", parents=[common], help="T09: known-load current check")
    args = ap.parse_args()

    if args.what == "ecg":
        try:
            print(json.dumps(ecg_on_body(*load_capture(args.capture, args.fs)), indent=2))
        except (ValueError, OSError) as exc:
            print(f"cannot measure {args.capture}: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.what == "ina219":
        flags = {
            "--voltage-v": args.voltage_v,
            "--resistance-ohm": args.resistance_ohm,
            "--current-with-load-ma": args.current_with_load_ma,
            "--current-without-load-ma": args.current_without_load_ma,
            "--verified-by": args.verified_by,
        }
        for flag, value in flags.items():
            if value is None:
                ap.error(f"{flag} is required for ina219")
        identity = _signed_identity(args)
        try:
            result = ina219_known_load(
                cast("float", args.voltage_v),
                cast("float", args.resistance_ohm),
                cast("float", args.current_with_load_ma),
                cast("float", args.current_without_load_ma),
                cast("str", args.verified_by),
                serial=args.serial,
                session=args.session,
                timestamp=identity["timestamp"],
            )
        except ValueError as exc:
            ap.error(str(exc))
        _write_evidence("T09", result, args.evidence_dir)
        # The evidence survives a FAIL; the exit code must say so as well.
        return 0 if result["passed"] else 1

    if not args.verified_by or not str(args.verified_by).strip():
        ap.error("--verified-by is required for noise/gain: evidence must be signed")
    captures: list[Path] = list(args.capture)
    configured = args.configured_gain
    if configured is None:
        configured = configured_gain_for(args.serial)
    if configured is None and args.what == "gain":
        # gain_measured = ratio * configured_gain: guessing the nominal value
        # on an already-calibrated band writes a wrong record into its NVS.
        ap.error(
            "gain needs --configured-gain (or --serial with a calibration record); "
            f"refusing to assume the nominal {NOMINAL_GAIN:g}x"
        )
    if configured is None:
        # Noise does not use the gain in its formula: it only records the
        # value for context, so a warning is enough for this subcommand.
        configured = NOMINAL_GAIN
        origin = (
            f"no calibration record for {args.serial}" if args.serial else "no --configured-gain"
        )
        print(
            f"warning: {origin}: assuming the nominal {NOMINAL_GAIN:g}x",
            file=sys.stderr,
        )
    if args.what == "noise":
        return _run_noise(args, captures, configured)
    return _run_gain(args, captures, configured)


if __name__ == "__main__":
    sys.exit(main())
