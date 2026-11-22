"""Small streaming DSP helpers shared by the audio engine and the modems."""

from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

FS = 12000            # internal audio sample rate for every modem, Hz


def lowpass_taps(ntaps: int, cutoff_hz: float, fs: float) -> np.ndarray:
    """Hamming-windowed sinc low-pass with unity DC gain."""
    n = np.arange(ntaps) - (ntaps - 1) / 2
    h = np.sinc(2 * cutoff_hz / fs * n) * np.hamming(ntaps)
    return (h / h.sum()).astype(np.float64)


class FirDecimator:
    """Streaming FIR filter + decimate. Output does not depend on how the input
    is split into blocks."""

    def __init__(self, taps: np.ndarray, factor: int, dtype=np.float32):
        self.taps = np.asarray(taps[::-1], dtype=np.float64)
        self.factor = factor
        self.dtype = dtype
        self._tail = np.zeros(0, dtype=dtype)

    def reset(self) -> None:
        self._tail = np.zeros(0, dtype=self.dtype)

    def process(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self._tail, x.astype(self.dtype, copy=False)])
        nt = len(self.taps)
        if len(buf) < nt:
            self._tail = buf
            return np.zeros(0, dtype=self.dtype)
        n_out = (len(buf) - nt) // self.factor + 1
        y = sliding_window_view(buf, nt)[::self.factor][:n_out] @ self.taps
        self._tail = buf[n_out * self.factor:]
        return y.astype(self.dtype, copy=False)


def upsample(x: np.ndarray, factor: int, taps: np.ndarray) -> np.ndarray:
    """Zero-stuff and interpolate a complete buffer (used for transmit audio)."""
    up = np.zeros(len(x) * factor, dtype=np.float64)
    up[::factor] = x
    return (np.convolve(up, taps * factor, mode="same")).astype(np.float32)
