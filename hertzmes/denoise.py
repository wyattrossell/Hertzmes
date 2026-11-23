"""Noise suppression for what a person listens to: static, hiss and band noise are taken out of
the receiver's audio before it reaches the speaker, while voices and tones stay.

It is ONLY for the speaker. Decoders, the waterfall, recordings and everything else the
computer works on are given the audio untouched: suppression changes a signal in ways that
can cost a decoder the weak signals it would otherwise copy.

How: the audio is cut into short overlapping pieces (about 21 ms), and in each piece every
frequency is turned down by how much of it is noise. The noise is what stays at the bottom
of each frequency over the last second and a half (speech and tones come and go; the noise
floor does not), and how far each frequency is turned down is smoothed over time so that
what is left does not warble. A floor stops anything being turned down more than about
24 dB, which keeps the result natural rather than hollow."""

from __future__ import annotations

import numpy as np

FLOOR = 0.06            # the most a frequency is turned down: 0.06 in amplitude, about 24 dB
OVER = 3.0              # the lowest point of noise is well under its average: this makes up for it
SMOOTH = 0.92           # how much of the previous piece's estimate of the clean signal is kept
MEMORY_S = 1.5          # the noise floor is the lowest each frequency has been in this long


class Denoiser:
    """Streaming: `process(block)` takes any number of samples and returns the same number,
    delayed by one piece and a half (about 32 ms). Output does not depend on how the input is split."""

    def __init__(self, rate: int):
        self.rate = rate
        n = 1 << int(round(np.log2(rate * 0.0213)))       # 1024 at 48 kHz, 256 at 12 kHz
        self.n, self.hop = n, n // 2
        self._win = np.sqrt(np.hanning(n + 1)[:n]).astype(np.float32)   # in and out: sums to one at 50 %
        self._pieces = max(4, int(MEMORY_S * rate / self.hop / 8))     # the minimum is kept over 8 runs
        self.reset()

    def reset(self) -> None:
        bins = self.n // 2 + 1
        self._in = np.zeros(self.n - self.hop, dtype=np.float32)       # what has come in, not yet a full piece
        self._out = np.zeros(self.hop, dtype=np.float32)               # second half of the last piece, to add
        # finished output not yet handed back; it starts with one hop of silence so that there is always
        # as much to hand back as came in, whatever the block sizes (the delay is fixed: one whole piece)
        self._ready = np.zeros(self.hop, dtype=np.float32)
        self._power = np.zeros(bins)                                   # smoothed power of each frequency
        self._mins = [np.full(bins, np.inf) for _ in range(8)]         # lowest power in each of the last 8 runs
        self._run_min = np.full(bins, np.inf)
        self._count = 0
        self._clean = np.zeros(bins)                                   # previous piece's clean power estimate
        self._started = 0

    def _noise(self) -> np.ndarray:
        return np.minimum(self._run_min, np.min(self._mins, axis=0))

    def _piece(self, x: np.ndarray) -> np.ndarray:
        spec = np.fft.rfft(x * self._win)
        p = (spec.real ** 2 + spec.imag ** 2).astype(np.float64)
        self._power = p if self._started == 0 else 0.8 * self._power + 0.2 * p
        self._started += 1
        self._run_min = np.minimum(self._run_min, self._power)
        self._count += 1
        if self._count >= self._pieces:                               # a run ends: keep its minimum, start another
            self._mins = self._mins[1:] + [self._run_min]
            self._run_min = np.full_like(self._power, np.inf)
            self._count = 0
        noise = OVER * self._noise()
        noise = np.where(np.isfinite(noise), noise, p)
        # how much of each frequency is signal: the "decision-directed" estimate, which follows
        # speech quickly but does not let single noisy pieces through
        post = p / (noise + 1e-20)
        prior = SMOOTH * self._clean / (noise + 1e-20) + (1 - SMOOTH) * np.maximum(post - 1.0, 0.0)
        gain = np.maximum(prior / (1.0 + prior), FLOOR)
        if self._started < 8:                                         # nothing is known about the noise yet
            gain = np.ones_like(gain)
        self._clean = (gain ** 2) * p
        return (np.fft.irfft(spec * gain, self.n) * self._win).astype(np.float32)

    def process(self, block: np.ndarray) -> np.ndarray:
        block = np.asarray(block, dtype=np.float32)
        buf = np.concatenate([self._in, block])
        done = []
        i = 0
        while i + self.n <= len(buf):
            y = self._piece(buf[i:i + self.n])
            done.append(self._out + y[:self.hop])
            self._out = y[self.hop:]
            i += self.hop
        self._in = buf[i:]
        ready = np.concatenate([self._ready] + done) if done else self._ready
        out, self._ready = ready[:len(block)], ready[len(block):]
        return out
