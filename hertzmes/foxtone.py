"""A tone whose pitch rises with the strength of a signal, for hunting with a hand-held antenna.

The hunter swings the antenna and cannot watch a screen at the same time: the ear finds the
peak. The tone is played on the computer's own speaker, by name (never a radio's interface).
No Qt here."""

from __future__ import annotations

import math

import numpy as np

RATE = 12_000
LOW_HZ, HIGH_HZ = 300.0, 1800.0     # the pitch of the weakest and of the strongest signal
LEVEL = 0.25


def pitch(frac: float) -> float:
    """The pitch for a strength from 0 (weakest seen) to 1 (strongest): even steps to the ear."""
    frac = min(1.0, max(0.0, float(frac)))
    return LOW_HZ * (HIGH_HZ / LOW_HZ) ** frac


class Scale:
    """Turns readings (dB) into 0..1 between the weakest and the strongest seen so far, with at
    least `least_db` between the two so that noise alone does not sweep the whole range."""

    def __init__(self, least_db: float = 12.0):
        self.least = least_db
        self.lo: float | None = None
        self.hi: float | None = None

    def reset(self) -> None:
        self.lo = self.hi = None

    def frac(self, db: float) -> float:
        self.lo = db if self.lo is None else min(self.lo, db)
        self.hi = db if self.hi is None else max(self.hi, db)
        span = max(self.least, self.hi - self.lo)
        return min(1.0, max(0.0, (db - self.lo) / span))


def _open_real(speaker: str, fill):
    """Start playing what `fill(n)` returns, on the speaker named ("" = Windows' default)."""
    import sounddevice as sd

    from . import audio

    try:
        device = audio._find_device(sd, speaker, False)
    except RuntimeError:
        device = audio._find_device(sd, "", False)

    def callback(outdata, frames, _time, _status):
        outdata[:, 0] = fill(frames)

    stream = sd.OutputStream(samplerate=RATE, channels=1, dtype="float32", device=device, blocksize=512,
                             callback=callback, extra_settings=audio._extra(sd, device))
    stream.start()
    return stream


opener = _open_real             # fn(speaker name, fill) -> something with stop() and close(); tests put a stand-in here


class Tone:
    def __init__(self):
        self._stream = None
        self._phase = 0.0
        self._hz = LOW_HZ
        self.want_hz = LOW_HZ

    @property
    def running(self) -> bool:
        return self._stream is not None

    def set(self, frac: float) -> None:
        self.want_hz = pitch(frac)

    def fill(self, n: int) -> np.ndarray:
        """The next `n` samples: the pitch glides to where it should be, so it never clicks."""
        hz = self._hz + (self.want_hz - self._hz) * np.linspace(1.0 / n, 1.0, n) * 0.6
        self._hz = float(hz[-1])
        phase = self._phase + np.cumsum(2 * math.pi * hz / RATE)
        self._phase = float(phase[-1] % (2 * math.pi))
        return (LEVEL * np.sin(phase)).astype(np.float32)

    def start(self, speaker: str = "") -> bool:
        if self._stream is None:
            try:
                self._stream = opener(speaker, self.fill)
            except Exception:
                self._stream = None
                return False
        return True

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
