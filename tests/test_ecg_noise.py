"""Beats in a noisy ECG (MVP-3.1). Real MIT-BIH signal, added noise band-limited like the front end's."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from scipy.signal import butter, sosfiltfilt

from synapse24.signal_quality.ecg import (
    _ecg_peaks,
    detect_r_peaks_neurokit,
    r_peak_detection_quality,
)

FIXTURE = Path(__file__).parent / "fixtures" / "mitbih_ecg_30s.npz"


def _record(record: str) -> tuple[np.ndarray, np.ndarray, int]:
    data = np.load(FIXTURE)
    signal = data[f"mv_{record}"].astype(np.float64)
    return signal - np.median(signal), data[f"ref_{record}"], int(data["fs"])


@pytest.mark.parametrize("record", ["100", "105"])
@pytest.mark.parametrize("r_over_noise", [20, 10, 5])
def test_noise_does_not_hide_the_beats(record: str, r_over_noise: int) -> None:
    signal, reference, fs = _record(record)
    noise = np.random.default_rng(1).normal(size=signal.size)
    noise = sosfiltfilt(butter(4, 100, fs=fs, output="sos"), noise)
    r_wave = np.median(np.abs(signal[reference[1:-1]]))
    noisy = signal + noise / noise.std() * r_wave / r_over_noise
    sensitivity, ppv = r_peak_detection_quality(detect_r_peaks_neurokit(noisy, fs), reference, fs)
    assert sensitivity >= 0.95
    assert ppv >= 0.95


@pytest.mark.parametrize("record", ["100", "105"])
def test_a_clean_recording_is_not_touched(record: str) -> None:
    signal, _, fs = _record(record)
    np.testing.assert_array_equal(detect_r_peaks_neurokit(signal, fs), _ecg_peaks(signal, fs))
