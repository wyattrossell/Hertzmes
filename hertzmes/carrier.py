"""Is somebody sending 1200-baud packet on the channel right now?

A packet link must not transmit while the other station is still sending: with several frames
in one transmission, the first is decoded long before the last has ended. A handheld's squelch
cannot be asked, and with the squelch open there is always noise, so the level alone says
nothing. What marks a packet signal is where its power is: nearly all of it lies between the
two tones (1200 and 2200 Hz), where receiver hiss and speech have little of theirs.

`Carrier` is fed the receive sound as it arrives and answers `busy()`. No Qt here."""

from __future__ import annotations

import time

import numpy as np

from .dsp import FS

BAND = (1000.0, 2500.0)              # where a packet signal's power is
WHOLE = (200.0, 5200.0)              # what it is compared with
SHARE = 0.55                         # this much of the power in the band: a packet signal
FLOOR_DB = -60.0                     # quieter than this is nothing at all (squelch shut, radio off)
HANG_S = 0.15                        # how long the channel stays "in use" after the last sign of one
_N = 256                             # samples looked at together: 21 ms


class Carrier:
    def __init__(self, share: float = SHARE, hang_s: float = HANG_S, clock=time.monotonic):
        self.share, self.hang_s, self.clock = share, hang_s, clock
        self._rest = np.zeros(0, np.float32)
        self._until = 0.0
        self.last_share = 0.0        # for a check to look at
        freqs = np.fft.rfftfreq(_N, 1.0 / FS)
        self._band = (freqs >= BAND[0]) & (freqs <= BAND[1])
        self._whole = (freqs >= WHOLE[0]) & (freqs <= WHOLE[1])
        self._win = np.hanning(_N).astype(np.float32)

    def feed(self, block) -> None:
        """Receive sound at 12 kHz, any amount at a time."""
        x = np.concatenate([self._rest, np.asarray(block, np.float32).ravel()])
        n = len(x) // _N
        self._rest = x[n * _N:]
        for i in range(n):
            piece = x[i * _N:(i + 1) * _N]
            power = np.abs(np.fft.rfft(piece * self._win)) ** 2
            whole = float(power[self._whole].sum())
            level = 10 * np.log10(max(float(np.mean(piece * piece)), 1e-12))
            self.last_share = float(power[self._band].sum()) / whole if whole > 0 else 0.0
            if level > FLOOR_DB and self.last_share >= self.share:
                self._until = self.clock() + self.hang_s

    def busy(self) -> bool:
        return self.clock() < self._until

    def reset(self) -> None:
        self._rest = np.zeros(0, np.float32)
        self._until = 0.0
