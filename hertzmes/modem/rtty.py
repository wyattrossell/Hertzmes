"""RTTY: 45.45 baud, 170 Hz shift, 5-bit Baudot (ITA2, US-TTY figures).

Audio tones are centred on the selected frequency: mark is the higher tone
(freq + 85 Hz), space the lower, which is the normal sense on USB. REVERSE swaps
them. Each character is a start bit (space), five data bits least-significant
first, and 1.5 stop bits (mark).
"""

from __future__ import annotations

import numpy as np

from ..dsp import FS, FirDecimator, lowpass_taps

BAUD = 45.45
SHIFT = 170.0
BANDWIDTH = SHIFT + 2 * BAUD          # drawn on the waterfall

LTRS, FIGS = 0x1F, 0x1B
_LETTERS = "\0E\nA SIU\rDRJNFCKTZLWHYPQOBG\x0eMXV\x0f"
_FIGURES = "\x003\n- \a87\r$4',!:(5\")2#6019?&\x0e./;\x0f"
_L_CODE = {ch: i for i, ch in enumerate(_LETTERS) if i not in (LTRS, FIGS)}
_F_CODE = {ch: i for i, ch in enumerate(_FIGURES) if i not in (LTRS, FIGS)}


def text_to_codes(text: str) -> list[int]:
    """Baudot codes with shift characters inserted. Unknown characters are dropped."""
    codes = [LTRS, LTRS, _L_CODE["\r"], _L_CODE["\n"]]
    figs = False
    for ch in text.upper():
        if ch == "\n":
            codes += [_L_CODE["\r"], _L_CODE["\n"]]
            continue
        if ch == " ":
            codes.append(_L_CODE[" "])
            figs = False                       # receivers unshift on space
            continue
        if ch in _L_CODE and ch not in "\0\r":
            if figs:
                codes.append(LTRS)
                figs = False
            codes.append(_L_CODE[ch])
        elif ch in _F_CODE:
            if not figs:
                codes.append(FIGS)
                figs = True
            codes.append(_F_CODE[ch])
    codes += [_L_CODE["\r"], _L_CODE["\n"], LTRS]
    return codes


def modulate(text: str, freq: float, amplitude: float = 0.5, reverse: bool = False) -> np.ndarray:
    mark, space = freq + SHIFT / 2, freq - SHIFT / 2
    if reverse:
        mark, space = space, mark
    bits: list[tuple[int, float]] = [(1, 12.0)]                 # idle mark lets the receiver settle
    for code in text_to_codes(text):
        bits.append((0, 1.0))
        bits.extend(((code >> i) & 1, 1.0) for i in range(5))
        bits.append((1, 1.5))
    bits.append((1, 6.0))
    spb = FS / BAUD
    edges = np.round(np.cumsum([0.0] + [d for _, d in bits]) * spb).astype(int)
    f = np.empty(edges[-1])
    for (b, _), a, e in zip(bits, edges[:-1], edges[1:]):
        f[a:e] = mark if b else space
    sig = np.sin(np.cumsum(2 * np.pi * f / FS))                 # continuous phase
    k = 120
    ramp = 0.5 * (1 - np.cos(np.pi * np.arange(k) / k))
    sig[:k] *= ramp
    sig[-k:] *= ramp[::-1]
    return (amplitude * sig).astype(np.float32)


class RttyRx:
    """Streaming demodulator. feed() audio blocks at FS, get decoded text back."""

    DECIM = 24                    # 500 Hz: 11 samples per bit
    SPB = FS / 24 / BAUD

    def __init__(self, freq: float = 1500.0):
        self.freq = float(freq)
        self.reverse = False
        self.squelch = True
        self.afc = False          # accepted for interface parity with PSK31; unused
        self.offset = 0.0
        taps = lowpass_taps(385, 40.0, FS)
        self._mark = FirDecimator(taps, self.DECIM, np.complex128)
        self._space = FirDecimator(taps, self.DECIM, np.complex128)
        self.reset()

    def reset(self) -> None:
        self._mark.reset()
        self._space.reset()
        self._n = 0                       # absolute sample counter for the mixers
        self._menv = self._senv = 0.0
        self.quality = 0.0
        self.dcd = False
        self._prev = True                 # previous decision (True = mark)
        self._state = 0                   # 0 idle, 1 in character
        self._t = 0.0                     # samples since the start-bit edge
        self._bit = 0
        self._code = 0
        self._figs = False

    def set_freq(self, freq: float) -> None:
        if freq != self.freq:
            self.freq = float(freq)
            self.reset()

    def feed(self, x: np.ndarray) -> str:
        n = len(x)
        if not n:
            return ""
        t = (self._n + np.arange(n)) / FS
        self._n += n
        hi, lo = self.freq + SHIFT / 2, self.freq - SHIFT / 2
        fm, fs = (lo, hi) if self.reverse else (hi, lo)
        m = np.abs(self._mark.process(x * np.exp(-2j * np.pi * fm * t)))
        s = np.abs(self._space.process(x * np.exp(-2j * np.pi * fs * t)))
        out = []
        for a, b in zip(m, s):
            # envelope trackers centre the slicer when one tone fades (selective fading)
            self._menv += (a - self._menv) * (0.25 if a > self._menv else 0.004)
            self._senv += (b - self._senv) * (0.25 if b > self._senv else 0.004)
            v = (a - 0.5 * self._menv) - (b - 0.5 * self._senv)
            self.quality += 0.01 * (abs(a - b) / (a + b + 1e-12) - self.quality)
            self.dcd = self.quality > (0.44 if self.dcd else 0.50)   # noise alone peaks near 0.40
            ch = self._uart(v > 0)
            if ch and (self.dcd or not self.squelch):
                out.append(ch)
        return "".join(out)

    def _uart(self, mark: bool) -> str:
        result = ""
        if self._state == 0:
            if self._prev and not mark:                # falling edge: possible start bit
                self._state, self._t, self._bit, self._code = 1, 0.0, -1, 0
        else:
            self._t += 1.0
            centre = (self._bit + 1.5) * self.SPB      # middle of the current bit
            if self._t >= centre:
                if self._bit == -1:                    # start bit must still be space
                    if mark:
                        self._state = 0
                    else:
                        self._bit = 0
                elif self._bit < 5:
                    if mark:
                        self._code |= 1 << self._bit
                    self._bit += 1
                else:                                  # stop bit must be mark
                    if mark:
                        result = self._decode(self._code)
                    self._state = 0
        self._prev = mark
        return result

    def _decode(self, code: int) -> str:
        if code == LTRS:
            self._figs = False
            return ""
        if code == FIGS:
            self._figs = True
            return ""
        ch = (_FIGURES if self._figs else _LETTERS)[code]
        if ch == " ":
            self._figs = False                         # unshift on space
        if ch == "\r":
            return ""
        return ch if ch == "\n" or ch >= " " else ""
