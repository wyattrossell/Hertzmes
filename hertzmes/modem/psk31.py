"""BPSK31 (PSK31) modulator and demodulator.

31.25 baud, differential BPSK: a 0 bit reverses the carrier phase, a 1 bit leaves
it alone. Characters use Varicode and are separated by two 0 bits.
"""

from __future__ import annotations

import numpy as np

from ..dsp import FS, FirDecimator, lowpass_taps

BAUD = 31.25
SPS = int(FS / BAUD)          # 384 audio samples per symbol
BANDWIDTH = 62.5              # Hz, main lobe - drawn on the waterfall

# Varicode for ASCII 0..127 (G3PLX).
VARICODE = (
    "1010101011 1011011011 1011101101 1101110111 1011101011 1101011111 1011101111 1011111101 "
    "1011111111 11101111 11101 1101101111 1011011101 11111 1101110101 1110101011 "
    "1011110111 1011110101 1110101101 1110101111 1101011011 1101101011 1101101101 1101010111 "
    "1101111011 1101111101 1110110111 1101010101 1101011101 1110111011 1011111011 1101111111 "
    "1 111111111 101011111 111110101 111011011 1011010101 1010111011 101111111 "
    "11111011 11110111 101101111 111011111 1110101 110101 1010111 110101111 "
    "10110111 10111101 11101101 11111111 101110111 101011011 101101011 110101101 "
    "110101011 110110111 11110101 110111101 111101101 1010101 111010111 1010101111 "
    "1010111101 1111101 11101011 10101101 10110101 1110111 11011011 11111101 "
    "101010101 1111111 111111101 101111101 11010111 10111011 11011101 10101011 "
    "11010101 111011101 10101111 1101111 1101101 101010111 110110101 101011101 "
    "101110101 101111011 1010101101 111110111 111101111 111111011 1010111111 101101101 "
    "1011011111 1011 1011111 101111 101101 11 111101 1011011 "
    "101011 1101 111101011 10111111 11011 111011 1111 111 "
    "111111 110111111 10101 10111 101 110111 1111011 1101011 "
    "11011111 1011101 111010101 1010110111 110111011 1010110101 1011010111 1110110101"
).split()
_DECODE = {int(code, 2): chr(i) for i, code in enumerate(VARICODE)}


def text_to_bits(text: str, preamble: int = 40, postamble: int = 40) -> np.ndarray:
    bits = [0] * preamble                       # reversals let the receiver find bit timing
    for ch in text:
        o = ord(ch)
        if o < 128:
            bits.extend(int(b) for b in VARICODE[o])
            bits.extend((0, 0))
    bits.extend([1] * postamble)                # steady carrier marks end of transmission
    return np.array(bits, dtype=np.int8)


def modulate(text: str, freq: float, amplitude: float = 0.5, preamble: int = 40,
             postamble: int = 40) -> np.ndarray:
    """Audio samples at FS for text on an audio carrier of freq Hz."""
    bits = text_to_bits(text, preamble, postamble)
    syms = np.concatenate([[1.0], np.cumprod(np.where(bits == 1, 1.0, -1.0))])
    prev, nxt = syms[:-1, None], syms[1:, None]
    # cosine-shaped envelope through zero on each reversal keeps the signal narrow
    shape = np.cos(np.pi * np.arange(SPS) / SPS)[None, :]
    bb = (prev * np.where(prev == nxt, 1.0, shape)).ravel()
    ramp = 0.5 * (1 - np.cos(np.pi * np.arange(SPS) / SPS))
    bb[:SPS] *= ramp
    bb[-SPS:] *= ramp[::-1]
    n = np.arange(len(bb))
    return (amplitude * bb * np.cos(2 * np.pi * freq * n / FS)).astype(np.float32)


def tone(freq: float, seconds: float, amplitude: float = 0.5) -> np.ndarray:
    """Plain carrier for tuning."""
    n = np.arange(int(seconds * FS))
    out = amplitude * np.cos(2 * np.pi * freq * n / FS)
    k = min(len(n) // 2, 240)
    ramp = 0.5 * (1 - np.cos(np.pi * np.arange(k) / k))
    out[:k] *= ramp
    out[-k:] *= ramp[::-1]
    return out.astype(np.float32)


class Psk31Rx:
    """Streaming demodulator. feed() audio blocks at FS, get decoded text back."""

    DECIM = 24                    # 12000 -> 500 Hz = 16 samples per symbol
    SPSYM = 16
    AFC_RANGE = 12.0              # Hz either side of the selected frequency

    def __init__(self, freq: float = 1000.0, taps: np.ndarray | None = None):
        self.freq = float(freq)
        self.afc = True
        self.squelch = True
        if taps is None:
            taps = lowpass_taps(769, 25.0, FS)     # best copy in noise of those tried
        self._lpf = FirDecimator(taps, self.DECIM, np.complex128)
        self.reset()

    def reset(self) -> None:
        self._lpf.reset()
        self._phase = 0.0
        self.offset = 0.0                       # AFC correction, Hz
        self._sync = np.zeros(self.SPSYM)
        self._i = 0
        self._at = self.SPSYM // 2
        self._prev = 0j
        self._sr = 0
        self._m2 = 0j
        self.quality = 0.0                      # 0 (noise) .. 1 (clean BPSK)
        self.dcd = False

    def set_freq(self, freq: float) -> None:
        if freq != self.freq:
            self.freq = float(freq)
            self.reset()

    def feed(self, x: np.ndarray) -> str:
        n = len(x)
        if not n:
            return ""
        w = 2 * np.pi * (self.freq + self.offset) / FS
        bb = x * np.exp(-1j * (self._phase + w * np.arange(n)))
        self._phase = (self._phase + w * n) % (2 * np.pi)
        out = []
        for z in self._lpf.process(bb):
            i = self._i
            self._sync[i] += 0.05 * (abs(z) - self._sync[i])
            if i == self._at:
                ch = self._symbol(z)
                if ch:
                    out.append(ch)
            self._i = (i + 1) % self.SPSYM
            if self._i == 0:
                # walk the sampling instant one step at a time toward the envelope peak
                d = (int(np.argmax(self._sync)) - self._at + 8) % self.SPSYM - 8
                if d:
                    self._at = (self._at + (1 if d > 0 else -1)) % self.SPSYM
        return "".join(out)

    def _symbol(self, z: complex) -> str:
        d = z * self._prev.conjugate()
        self._prev = z
        p = abs(d)
        if p <= 1e-18:
            return ""
        # Squaring removes the 0/180 degree data, leaving twice the phase drift per
        # symbol. A steady BPSK signal gives a long averaged vector; noise gives ~0.
        self._m2 += 0.05 * (d * d / (p * p) - self._m2)
        self.quality = abs(self._m2)
        self.dcd = self.quality > (0.3 if self.dcd else 0.5)
        if self.afc and self.quality > 0.3:
            err = np.angle(self._m2) / 2                 # residual phase advance per symbol
            self.offset += 0.04 * err * BAUD / (2 * np.pi)
            self.offset = max(-self.AFC_RANGE, min(self.AFC_RANGE, self.offset))
        if self.squelch and not self.dcd:
            self._sr = 0
            return ""
        self._sr = ((self._sr << 1) | (1 if d.real > 0 else 0)) & 0x3FFF
        if self._sr & 3:
            return ""
        code, self._sr = self._sr >> 2, 0
        ch = _DECODE.get(code, "")
        if ch == "\r":
            return "\n"
        return ch if ch == "\n" or ch >= " " and ch != "\x7f" else ""
