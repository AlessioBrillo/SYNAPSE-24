"""Pod→hub clock model: offset and drift from BLE sync exchanges.

Guardian Principle 3 (LSL as the synchronization backbone) requires every
timestamp to live in the ``pylsl.local_clock()`` domain. A pod's samples,
however, are stamped by the pod's own microsecond counter, which (a) starts
at zero at boot, (b) is 32-bit and wraps every ~71 minutes, and (c) runs at
its own frequency error. Pushing raw pod stamps into LSL — as the validator
used to do — puts two clock domains in one file: markers say one thing,
samples say another, and any drift analysis is fiction.

This module bridges the two domains honestly:

* each NTP-style SYNC exchange yields one (pod_time, host_time) point pair
  and a round-trip-time sanity measurement;
* a linear fit ``lsl_seconds = a * pod_seconds + b`` recovers the constant
  offset *and* the frequency error (drift in ppm);
* sample timestamps are mapped through that fit, so the dataset keeps the
  device's true inter-sample spacing instead of the BLE stack's arrival
  jitter, while living in the LSL clock domain.

The fit refuses to guess: with fewer than two usable exchanges nothing is
``is_calibrated`` and callers must not claim a synchronized recording.
Outliers (RTT spikes, stale replies) are rejected before fitting, so one
bad radio second cannot move the model.

All functions are pure and synchronous; the transport (BLE) and the LSL
clock are injected, so the estimator is provable in CI with no hardware.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

__all__ = [
    "ClockExchange",
    "PodClockFit",
    "PodClockModel",
]

# An exchange whose round-trip time exceeds this is radio noise, not a
# measurement: BLE connection intervals and Windows Bluetooth stack latency
# routinely add tens of milliseconds; 200 ms is already generous and still
# bounds the offset error to ~±100 ms before rejection.
DEFAULT_RTT_BUDGET_US = 200_000.0

# Samples further than this from the fit are dropped and the fit is recomputed
# once, so a single wild exchange cannot drag the line.
DEFAULT_RESIDUAL_OUTLIER_US = 20_000.0

# One exchange knows the offset to about half a connection interval (tens of ms). Over the burst made
# at connect (under a second) that is a slope error of percents, and it put the samples half a second
# off after a minute. Two crystals differ by tens of ppm: until the exchanges span this much, equal
# rates are the better estimate (50 ppm over 300 s is 15 ms).
MIN_DRIFT_SPAN_S = 300.0

# The LSL clock, in seconds. Injected so tests need no liblsl.
default_lsl_clock: Callable[[], float] | None = None


def _lsl_clock() -> float:
    """pylsl.local_clock(), importing lazily so the module stays importable."""
    global default_lsl_clock  # noqa: PLW0603 - module-level injection point
    if default_lsl_clock is None:
        from pylsl import local_clock

        default_lsl_clock = local_clock
    return float(default_lsl_clock())


@dataclass(frozen=True)
class ClockExchange:
    """One NTP-style sync exchange, all fields in microseconds.

    Both directions are kept (``pod_recv``/``pod_send`` and
    ``host_send``/``host_recv``) so the round-trip delay can be subtracted
    from the offset estimate instead of merely assumed small.
    """

    sequence: int
    pod_recv_us: int
    pod_send_us: int
    host_send_us: int
    host_recv_us: int

    @property
    def rtt_us(self) -> float:
        """Round-trip delay: host-observed minus pod turnaround."""
        return (self.host_recv_us - self.host_send_us) - (self.pod_send_us - self.pod_recv_us)

    @property
    def offset_us(self) -> float:
        """Estimated (pod clock âˆ’ host clock) offset in microseconds."""
        return (
            (self.pod_recv_us - self.host_send_us) + (self.pod_send_us - self.host_recv_us)
        ) / 2.0

    @property
    def pod_mid_us(self) -> float:
        return (self.pod_recv_us + self.pod_send_us) / 2.0

    @property
    def host_mid_us(self) -> float:
        return (self.host_send_us + self.host_recv_us) / 2.0

    def is_usable(self, rtt_budget_us: float = DEFAULT_RTT_BUDGET_US) -> bool:
        """Reject negative or absurd RTTs rather than corrupting the model."""
        return 0.0 <= self.rtt_us < rtt_budget_us


@dataclass(frozen=True)
class PodClockFit:
    """Result of fitting pod time to host (LSL) time."""

    slope: float  # host seconds per pod second; 1.0 + drift
    intercept_s: float  # host seconds at pod time 0
    offset_ms: float  # (pod âˆ’ host) at the first sample of the fit window, ms
    drift_ppm: float  # pod frequency error, parts per million (pod âˆ’ host rate)
    residual_us: float  # worst |fit âˆ’ observed| across the samples used
    n_samples: int
    median_rtt_us: float
    span_s: float  # host time covered by the fit; 0 means drift is unidentified

    def to_lsl_seconds(self, pod_us: float) -> float:
        """Map a device microsecond stamp into the LSL clock domain."""
        return self.slope * (pod_us / 1_000_000.0) + self.intercept_s


@dataclass
class PodClockModel:
    """Linear pod→hub clock model estimated from sync exchanges.

    Args:
        pod_id: Pod identifier, for logging and gate reporting.
        max_samples: Number of recent exchanges kept for the fit.
        rtt_budget_us: Reject exchanges slower than this.
        residual_outlier_us: Drop samples further than this from the first fit
            and refit once, so a wild exchange cannot drag the line.
    """

    pod_id: str
    # A 6-hour soak at the 60 s Tier-0 interval is 360 exchanges; the default
    # history must span the whole session, not the last hour, or the drift
    # estimate silently describes a window the recording outgrew.
    max_samples: int = 4096
    rtt_budget_us: float = DEFAULT_RTT_BUDGET_US
    residual_outlier_us: float = DEFAULT_RESIDUAL_OUTLIER_US
    exchanges: deque[ClockExchange] = field(default_factory=deque)
    # The fit is a pure-Python regression over up to max_samples exchanges; the live path asks for
    # it once per sample (hundreds of times a second) while the exchanges change once a minute.
    # The cache is keyed by a generation counter bumped by every recorded exchange.
    _generation: int = field(default=0, init=False, repr=False, compare=False)
    _fit_cache: tuple[tuple[int, int], PodClockFit | None] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    @property
    def n_exchanges(self) -> int:
        return len(self.exchanges)

    @property
    def is_calibrated(self) -> bool:
        """True once at least two usable exchanges pin offset and drift."""
        return len(self._usable()) >= 2

    def _usable(self) -> list[ClockExchange]:
        return [ex for ex in self.exchanges if ex.is_usable(self.rtt_budget_us)]

    def record_exchange(self, exchange: ClockExchange) -> bool:
        """Record one sync exchange.

        Returns:
            True when the exchange was usable and kept. An unusable exchange
            is counted out (logged) but never allowed to influence the fit.
        """
        if not exchange.is_usable(self.rtt_budget_us):
            logger.debug(
                "pod %s: rejected sync exchange seq=%s rtt=%.1fms",
                self.pod_id,
                exchange.sequence,
                exchange.rtt_us / 1000.0,
            )
            return False
        self.exchanges.append(exchange)
        while len(self.exchanges) > self.max_samples:
            self.exchanges.popleft()
        self._generation += 1
        return True

    def fit(self) -> PodClockFit | None:
        """The fit of the recorded exchanges, recomputed only when an exchange was recorded."""
        key = (self._generation, len(self.exchanges))
        if self._fit_cache is not None and self._fit_cache[0] == key:
            return self._fit_cache[1]
        result = self._compute_fit()
        self._fit_cache = (key, result)
        return result

    def _compute_fit(self) -> PodClockFit | None:
        """Fit host(LSL) time as a linear function of pod time.

        Returns:
            The fit, or ``None`` when fewer than two usable exchanges exist.
            With exactly one exchange the fit degenerates to a pure offset
            (slope 1), which is the honest statement given one measurement.
        """
        usable = self._usable()
        if len(usable) < 2:
            return None

        pod_s, host_s, used = self._reject_offset_outliers(usable)
        span_s = (host_s[-1] - host_s[0]) if len(host_s) > 1 else 0.0
        if span_s >= MIN_DRIFT_SPAN_S:
            slope, intercept_s, residual_us = _linear_fit(pod_s, host_s)
        else:
            offsets = [h - p for p, h in zip(pod_s, host_s, strict=True)]
            slope, intercept_s = 1.0, _mean(offsets)
            residual_us = max(abs(offset - intercept_s) for offset in offsets) * 1_000_000.0

        median_rtt = _median([ex.rtt_us for ex in usable])
        # Offset reported at the FIRST sample of the fit window, not at its
        # mean: at the mean the number silently accumulates the drift, which
        # is a separate, explicitly reported quantity. Sign convention
        # matches ClockExchange.offset_us and DriftEstimate: pod - host.
        pod_first_s = pod_s[0] if pod_s else 0.0
        offset_s = pod_first_s - (slope * pod_first_s + intercept_s)

        return PodClockFit(
            slope=slope,
            intercept_s=intercept_s,
            offset_ms=offset_s * 1000.0,
            # drift is the POD's frequency error: how many ppm the pod clock
            # gains per unit time. slope is host-per-pod, so the pod's own
            # rate is its inverse (a pod running fast has slope < 1).
            drift_ppm=(1.0 / slope - 1.0) * 1_000_000.0 if slope else 0.0,
            residual_us=residual_us,
            n_samples=used,
            median_rtt_us=median_rtt,
            span_s=span_s,
        )

    def to_lsl_seconds(self, pod_us: float) -> float | None:
        """Map one device timestamp into the LSL domain, or None if uncalibrated."""
        fit = self.fit()
        return None if fit is None else fit.to_lsl_seconds(pod_us)

    def status(self) -> dict[str, float | int | bool | str]:
        """Observation for gate reports: residual, drift and sample count."""
        fit = self.fit()
        if fit is None:
            return {
                "pod_id": self.pod_id,
                "calibrated": False,
                "n_exchanges": self.n_exchanges,
                "detail": "fewer than two usable sync exchanges",
            }
        return {
            "pod_id": self.pod_id,
            "calibrated": True,
            "n_exchanges": self.n_exchanges,
            "n_samples": fit.n_samples,
            "offset_ms": round(fit.offset_ms, 4),
            "drift_ppm": round(fit.drift_ppm, 3),
            # How much host time the fit spans. A near-zero span means the
            # drift estimate is unidentified (reported as 0 ppm), which is
            # honest for a short window and refines as exchanges accrue.
            "span_s": round(fit.span_s, 3),
            "residual_us": round(fit.residual_us, 3),
            "residual_ms": round(fit.residual_us / 1000.0, 4),
            "median_rtt_ms": round(fit.median_rtt_us / 1000.0, 3),
        }

    # ------------------------------------------------------------------

    def _reject_offset_outliers(
        self, exchanges: list[ClockExchange]
    ) -> tuple[list[float], list[float], int]:
        """Drop exchanges that deviate from a robust line, then refit.

        Two earlier attempts here were both wrong, in opposite directions:

        1. Residuals against a *first-pass least-squares* fit — a single
           grossly wrong sample drags the fit so far that the good samples
           become the outliers and the contaminated fit is returned.
        2. Anchoring on the *median offset* — correct for isolated faults,
           but over a long soak the drift legitimately spreads the offsets
           (35 ppm across eight hours is about one second), and the median
           then discards half the healthy samples.

        The robust line fixes both: the **median of slopes over half the
        history** survives isolated wild exchanges and has the longest baseline
        available (consecutive exchanges of the burst at connect are
        milliseconds apart: their slopes are noise, and they outvoted the good
        ones), the line passes through the median offset, and the residuals
        filtered are residuals from *that* line. Returns
        (pod_seconds, host_seconds, n_used).
        """
        pod_s = [ex.pod_mid_us / 1_000_000.0 for ex in exchanges]
        host_s = [ex.host_mid_us / 1_000_000.0 for ex in exchanges]

        slope = 1.0
        if host_s[-1] - host_s[0] >= MIN_DRIFT_SPAN_S:
            lag = len(exchanges) // 2
            slopes = [
                (host_s[i + lag] - host_s[i]) / (pod_s[i + lag] - pod_s[i])
                for i in range(len(exchanges) - lag)
                if pod_s[i + lag] > pod_s[i]
            ]
            slope = _median(slopes) if slopes else 1.0
        intercept_s = _median([h - slope * p for p, h in zip(pod_s, host_s, strict=True)])

        keep_idx = [
            i
            for i, (p, h) in enumerate(zip(pod_s, host_s))
            if abs(slope * p + intercept_s - h) * 1_000_000.0 <= self.residual_outlier_us
        ]
        if len(keep_idx) < 2:
            # Degenerate case: keep the two samples closest to the robust
            # line so the fit is still an honest two-point estimate.
            ordered = sorted(
                range(len(exchanges)),
                key=lambda i: abs(slope * pod_s[i] + intercept_s - host_s[i]),
            )
            keep_idx = ordered[:2]

        return [pod_s[i] for i in keep_idx], [host_s[i] for i in keep_idx], len(keep_idx)


def _linear_fit(x: list[float], y: list[float]) -> tuple[float, float, float]:
    """Plain least squares y = a*x + b; returns (a, b, worst |residual| in µs)."""
    n = len(x)
    if n == 0:
        return 1.0, 0.0, 0.0
    if n == 1:
        return 1.0, y[0] - x[0], 0.0

    mean_x = _mean(x)
    mean_y = _mean(y)
    var_x = sum((xi - mean_x) ** 2 for xi in x)
    if var_x == 0.0:
        # All samples at the same pod time: no slope information.
        return 1.0, mean_y - mean_x, 0.0

    cov_xy = sum((xi - mean_x) * (yi - mean_y) for xi, yi in zip(x, y))
    slope = cov_xy / var_x
    intercept = mean_y - slope * mean_x
    worst = max(abs(slope * xi + intercept - yi) for xi, yi in zip(x, y))
    return slope, intercept, worst * 1_000_000.0


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0
