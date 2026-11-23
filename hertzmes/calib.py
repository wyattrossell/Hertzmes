"""Measuring an SDR receiver's frequency error off the air, with no internet: the time stations'
carriers (WWV, WWVH, CHU) are as exact as an atomic clock makes them, so where the receiver
hears one says how far off its own crystal is.

`carrier_offset` finds the carrier in samples the receiver delivered; `Calibration` collects
a few seconds of them and works out the correction in parts per million."""

from __future__ import annotations

import numpy as np

from . import sdr

STANDARDS = [(10_000_000, "WWV / WWVH 10 MHz"), (5_000_000, "WWV / WWVH 5 MHz"), (15_000_000, "WWV / WWVH 15 MHz"),
             (2_500_000, "WWV / WWVH 2.5 MHz"), (20_000_000, "WWV 20 MHz"), (3_330_000, "CHU 3.33 MHz"),
             (7_850_000, "CHU 7.85 MHz"), (14_670_000, "CHU 14.67 MHz")]
SEARCH_HZ = 3000.0          # how far off the carrier may be found (a dongle can be 100 ppm out: 1.5 kHz at 15 MHz)
MIN_SNR_DB = 15.0           # the carrier has to stand this far out of the noise to be trusted


def carrier_offset(iq: np.ndarray, expect_hz: float, rate: float = sdr.RATE) -> tuple[float, float]:
    """(how far the strongest carrier near `expect_hz` is from it, Hz; how far it stands out of the
    noise, dB). `expect_hz` is where the carrier would be in these samples if the receiver were exact."""
    n = 1 << int(np.floor(np.log2(len(iq))))
    x = np.asarray(iq[:n], dtype=np.complex64)
    t = np.arange(n) / rate
    x = x * np.exp(-2j * np.pi * expect_hz * t).astype(np.complex64)      # the expected place to 0 Hz
    spec = np.abs(np.fft.fftshift(np.fft.fft(x * np.hanning(n)))) ** 2
    f = np.fft.fftshift(np.fft.fftfreq(n, 1.0 / rate))
    near = np.abs(f) <= SEARCH_HZ
    idx = np.nonzero(near)[0]
    k = idx[int(np.argmax(spec[idx]))]
    # the peak's own shape gives the frequency to a small part of one bin (a parabola through three bins in dB)
    a, b, c = (10 * np.log10(spec[k + d] + 1e-30) for d in (-1, 0, 1))
    shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) < 0 else 0.0
    floor = np.median(spec[near])
    return float(f[k] + shift * rate / n), float(10 * np.log10(spec[k] / (floor + 1e-30)))


def ppm_error(offset_hz: float, freq_hz: float) -> float:
    """The receiver's crystal error. A carrier heard `offset_hz` above where it should be means the
    receiver is tuned that much low: its crystal runs slow by offset / frequency."""
    return -offset_hz / freq_hz * 1e6


class Calibration:
    """Collects samples from a receiver tuned to a standard and says how far off it is. Fed from
    the receiver's thread (`feed`); read from the GUI thread."""

    def __init__(self, freq_hz: int, seconds: float = 8.0, rate: float = sdr.RATE):
        self.freq, self.rate = int(freq_hz), rate
        self.need = int(seconds * rate)
        self._parts: list[np.ndarray] = []
        self._have = 0
        self.skip = int(0.5 * rate)           # the first moments after a retune are not trusted

    @property
    def done(self) -> bool:
        return self._have >= self.need

    @property
    def progress(self) -> float:
        return min(1.0, self._have / self.need)

    def feed(self, iq: np.ndarray) -> None:
        if self.skip > 0:
            self.skip -= len(iq)
            return
        if self._have < self.need:
            self._parts.append(np.asarray(iq, dtype=np.complex64).copy())
            self._have += len(iq)

    def result(self, expect_hz: float = float(sdr.OFFSET)) -> tuple[float, float, float]:
        """(offset Hz, signal over noise dB, crystal error ppm). The carrier is expected at
        `expect_hz` in the samples (the receiver is tuned that far below the wanted frequency)."""
        iq = np.concatenate(self._parts) if self._parts else np.zeros(1, np.complex64)
        offset, snr = carrier_offset(iq, expect_hz, self.rate)
        return offset, snr, ppm_error(offset, self.freq)
