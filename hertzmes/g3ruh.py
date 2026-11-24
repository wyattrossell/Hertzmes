"""9600 baud packet radio (G3RUH): AX.25 frames over direct FSK, both ways.

At 9600 bits a second there are no audio tones: the bits themselves, rounded off, move the
transmitter's frequency up and down, which is why this needs a radio's flat "9600" DATA
socket (or an SDR's discriminator) and not its microphone and speaker. On the way out:

    frame bytes -> HDLC (flags, stuffed zeros, checksum: all as in ax25.py)
                -> NRZI (a zero is a change of level, a one is no change)
                -> scrambler (each bit is added to the bits sent 12 and 17 places before it)
                -> two levels, with rounded changes

and the reverse on the way in. The scrambler is there because the radio passes no steady
level: it keeps long runs of one level from happening, whatever the data. Its reverse
needs no starting point: 17 bits after the receiver starts listening it is in step.

Checked against G3RUH's own paper "9600 Baud Packet Radio Modem Design"
(amsat.org/amsat/articles/g3ruh/109.html: "the scrambling polynomial is 1 + X^12 + X^17 ...
the currently transmitted bit is the EXOR of the current data bit, plus the bits that were
transmitted 12 and 17 bits earlier"; 3 kHz deviation) and against Dire Wolf
(github.com/wb2osz/direwolf, branch master), both read 2026-11-23:
- `src/hdlc_send.c`: bits leave low bit first, a zero is stuffed in after five ones, flags
  are not stuffed, and NRZI (`send_bit_nrzi`) is done BEFORE the bit is handed on.
- `src/gen_tone.c` (`tone_gen_put_bit`): the scrambler comes AFTER NRZI and is
  `x = (dat ^ (lfsr >> 16) ^ (lfsr >> 11)) & 1; lfsr = (lfsr << 1) | x`, that is
  1 + x^12 + x^17 with the register starting at zero. The waveform is made directly: a
  change of level is half a cycle of a sine at half the bit rate, lasting the whole bit.
- `src/demod_9600.h` (`descramble`) and `src/hdlc_rec.c` (`hdlc_rec_bit_new`): the reverse,
  descramble first and then NRZI.
- `src/demod_9600.c`: the shape of its receiver (low-pass, follow the peaks to find the
  middle, pull a bit clock towards each zero crossing, work at several times the sound
  card's rate). The receiver here is that idea written for whole blocks, not its code.

Not confirmed: nothing here has met a real radio, a real G3RUH modem or Dire Wolf itself;
the agreement with Dire Wolf is from reading it, and the tests are this module's own
transmitter into its own receiver. G3RUH's modem shaped its transmit waveform with a filter
matched to one radio; like Dire Wolf this sends the plain rounded shape, and the receive
filter is made for that shape. Which level means "frequency up" is not fixed anywhere (NRZI
makes it not matter). The transmitter's deviation (3 kHz is usual) is set at the radio.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from . import ax25
from .ax25 import Frame, fcs

RATE = 48000                    # samples a second, both ways, unless told otherwise
BAUD = 9600
AMPLITUDE = 0.5                 # peak of the transmit audio: set the deviation at the radio or the sound card

_FLAG = (0, 1, 1, 1, 1, 1, 1, 0)
_REGISTER = (1 << 17) - 1       # the scrambler remembers 17 bits
_INNER = 192000                 # the receiver works at about this rate: 20 samples a bit
_SPAN = 6.0                     # length of the receive filter, bits
_ROLLOFF = 0.5                  # of the pulse the receive filter makes of each bit: it ends at 7200 Hz
_WINDOW = 32                    # bits over which the two levels are measured to find the middle
_AVERAGE = 64                   # bits over which the levels are then averaged
_SHIFT = 10                     # the receive clock counts in 1/1024 of an inner sample, in whole numbers
_UNIT = 1 << _SHIFT
_SEEK, _HOLD = 80, 26           # of 256: how far a level change moves the clock, outside and inside a frame


# ----------------------------------------------------------------------------- scrambler

def scramble(bits, state: int = 0) -> np.ndarray:
    """What goes on the air for these bits: each one added (without carry) to the bits SENT
    12 and 17 places before it. `state` is the last 17 bits sent, the newest lowest."""
    out = np.empty(len(bits), dtype=np.uint8)
    for n, bit in enumerate(np.asarray(bits, dtype=np.uint8).tolist()):
        bit ^= (state >> 16 ^ state >> 11) & 1
        state = (state << 1 | bit) & _REGISTER
        out[n] = bit
    return out


def descramble(bits, state: int = 0) -> np.ndarray:
    """The reverse: each bit added to the bits RECEIVED 12 and 17 places before it. Because
    only received bits are used, a wrong start (or a wrong bit) is forgotten 17 bits later."""
    past = np.array([state >> k & 1 for k in range(16, -1, -1)], dtype=np.uint8)
    seen = np.concatenate([past, np.asarray(bits, dtype=np.uint8)])
    return seen[17:] ^ seen[5:-12] ^ seen[:-17]


# ----------------------------------------------------------------------------- transmit

def _line_bits(frames: list[Frame], tx_delay_ms: float, tail_flags: int) -> np.ndarray:
    """Every bit of one transmission before NRZI. The frame itself, between one flag and
    the next, is ax25.py's: only the number of flags around it is decided here."""
    flag = np.array(_FLAG, dtype=np.uint8)
    lead = max(1, math.ceil(tx_delay_ms * BAUD / 8000))
    parts = [np.tile(flag, lead - 1)]
    for frame in frames:
        bits = ax25._line_bits(frame, 0)                    # one flag, the frame, TAIL_FLAGS flags
        parts.append(bits[:len(bits) - 8 * (ax25.TAIL_FLAGS - 1)])
    parts.append(np.tile(flag, max(0, tail_flags - 1)))
    return np.concatenate(parts)


def modulate(frame, rate: int = RATE, tx_delay_ms: float = 100, amplitude: float = AMPLITUDE,
             tail_flags: int = 2) -> np.ndarray:
    """Transmit audio for one frame (or a list of frames sent in one go): float32 for a sound
    card wired to a radio's 9600 baud DATA input. Flags are sent for tx_delay_ms first, the
    time the transmitter and the far receiver need to settle (the receiver here wants 15 ms
    of them), and `tail_flags` after, the one that closes the frame counting as the first.

    A change of level is half a cycle of a 4800 Hz sine and takes the whole bit, so the audio
    never goes past `amplitude`, has no sharp edges, and is exactly at one level or the other
    where one bit meets the next. It starts and ends at zero."""
    frames = [frame] if isinstance(frame, Frame) else list(frame)
    bits = _line_bits(frames, tx_delay_ms, tail_flags)
    level = np.cumsum(1 - bits) & 1                         # NRZI: a zero changes the level
    volts = np.concatenate(([0.0], 2.0 * scramble(level) - 1.0, [0.0]))
    n = int(round((len(volts) - 1) * rate / BAUD)) + 1
    place = np.arange(n) * (BAUD / rate)                    # where each sample is, in bits
    k = np.minimum(place.astype(np.int64), len(volts) - 2)
    part = 0.5 - 0.5 * np.cos(np.pi * (place - k))          # how far the change from k to k + 1 has got
    return (amplitude * (volts[k] + (volts[k + 1] - volts[k]) * part)).astype(np.float32)


# ----------------------------------------------------------------------------- receive

def _receive_taps(ntaps: int, inner: float) -> np.ndarray:
    """The receive filter. A bit as modulate() sends it (a square bit, rounded by half a
    sine) is turned into a raised-cosine pulse: one that is zero in the middle of every
    other bit, so the bits do not disturb each other, and that has nothing above 7200 Hz,
    where an FM receiver's noise is strongest."""
    x = (np.arange(400) + 0.5) * ((1 + _ROLLOFF) / 800)                 # frequency, in bit rates
    edge = 1 - 4 * x * x
    near = np.abs(edge) < 1e-9
    sent = np.sinc(x) * np.where(near, np.pi / 4, np.cos(np.pi * x) / np.where(near, 1.0, edge))
    wanted = np.where(x <= (1 - _ROLLOFF) / 2, 1.0,
                      0.5 + 0.5 * np.cos(np.pi / _ROLLOFF * (x - (1 - _ROLLOFF) / 2)))
    t = (np.arange(ntaps) - (ntaps - 1) / 2) * (BAUD / inner)           # time, in bits
    h = (np.cos(2 * np.pi * np.outer(t, x)) * (wanted / sent)).sum(axis=1) * np.hamming(ntaps)
    return h / h.sum()


class _Slicer:
    """Everything after the decision between the two levels: the bit clock, the descrambler,
    NRZI, flags, stuffed bits and the checksum. The clock counts in whole 1/1024 samples
    from the first sample ever fed, so nothing depends on where the blocks were cut."""

    def __init__(self, bit: int):
        self.bit = bit              # one bit on the clock
        self.reset()

    def reset(self) -> None:
        self.last_d = 0.0           # the last sample of the block before
        self.last_x = -1            # when the level last crossed the middle
        self.t = 0                  # when the next bit is looked at
        self.level = 0              # the level at the last look
        self.register = 0           # the last 17 levels, for the descrambler
        self.prev = 0               # the last descrambled bit, for NRZI
        self.ones = 0
        self.acc = 0
        self.nbits = 0
        self.frame: bytearray | None = None

    def run(self, d: np.ndarray, base: int) -> list[tuple[int, bytes]]:
        """d is the signal less the middle between its two levels, its first sample being
        number `base`. Returns (sample number where it ended, frame bytes without checksum)
        for good frames."""
        n = len(d)
        before = np.concatenate(([self.last_d], d[:-1]))
        high = d > 0
        at = np.nonzero(high != (before > 0))[0]
        changed = np.full(n, -1, dtype=np.int64)
        if len(at):
            a = before[at]
            changed[at] = (base + at - 1) * _UNIT + (a / (a - d[at]) * _UNIT).astype(np.int64)
        changed[0] = max(int(changed[0]), self.last_x)
        np.maximum.accumulate(changed, out=changed)     # for every sample: the last crossing up to it
        self.last_d, self.last_x = float(d[-1]), int(changed[-1])
        signs, xs = high.tobytes(), changed.tolist()

        out: list[tuple[int, bytes]] = []
        t, level, register, prev = self.t, self.level, self.register, self.prev
        ones, acc, nbits, frame = self.ones, self.acc, self.nbits, self.frame
        bit, half, half_bit = self.bit, _UNIT // 2, self.bit // 2
        min_frame, max_frame = ax25._MIN_FRAME, ax25._MAX_FRAME
        i = ((t + half) >> _SHIFT) - base
        while i < n:
            s = signs[i]
            if s != level:                              # a crossing belongs midway between two looks
                level = s
                t += ((xs[i] - t + half_bit) * (_SEEK if frame is None else _HOLD)) >> 8
            clear = (s ^ register >> 16 ^ register >> 11) & 1
            register = (register << 1 | s) & _REGISTER
            if clear == prev:                           # no change under the scrambling: a one
                ones += 1
                if frame is not None:
                    if ones > 6:                        # seven ones in a row: not a frame after all
                        frame = None
                    else:
                        acc = (acc >> 1) | 0x80
                        nbits += 1
                        if nbits == 8:
                            frame.append(acc)
                            nbits = 0
                            if len(frame) > max_frame:
                                frame = None
            else:                                       # a change: a zero
                prev = clear
                if ones == 6:                           # a flag: the end of one frame, the start of the next
                    if frame is not None and nbits == 7 and len(frame) >= min_frame:
                        if fcs(frame[:-2]) == frame[-2] | frame[-1] << 8:
                            out.append((base + i, bytes(frame[:-2])))
                    frame = bytearray()
                    nbits = 0
                elif ones != 5 and frame is not None:   # after five ones the zero was stuffed in: dropped
                    acc >>= 1
                    nbits += 1
                    if nbits == 8:
                        frame.append(acc)
                        nbits = 0
                        if len(frame) > max_frame:
                            frame = None
                ones = 0
            t += bit
            i = ((t + half) >> _SHIFT) - base
        self.t, self.level, self.register, self.prev = t, level, register, prev
        self.ones, self.acc, self.nbits, self.frame = ones, acc, nbits, frame
        return out


class Demodulator:
    """Receive audio in, frames out. feed() takes blocks of any size, from a sound card on a
    radio's flat DATA output or from an FM discriminator.

    The audio is filtered and at the same time worked out at 192 kHz (at 48 kHz a bit is only
    five samples, too coarse to place the clock by). How strong the signal is, which way up
    it is and what steady offset it sits on are all unknown, so only one thing is asked of
    it: is it above or below the middle of its own two levels. The highest and lowest of the
    last 32 bits give a rough middle; what lay above it and what lay below it over the last
    64 bits are then each averaged, which noise disturbs far less than it does a peak. So a
    new station is read about 100 bits (10 ms) after it appears, however loud the one before
    or the noise before was. Only frames with a correct checksum come out, each as its
    closing flag goes by (about four bits later)."""

    def __init__(self, rate: int = RATE):
        if rate < 2 * BAUD:
            raise ValueError("9600 baud needs at least 19200 samples a second")
        self.rate = rate
        self._up = max(1, round(_INNER / rate))
        inner = rate * self._up
        per_phase = math.ceil(_SPAN * inner / BAUD / self._up)
        taps = _receive_taps(per_phase * self._up, inner)
        self._phases = [taps[p::self._up] for p in range(self._up)]
        self._block = round(inner / BAUD)               # the levels are measured a bit at a time
        self._slicer = _Slicer(round(inner * _UNIT / BAUD))
        self.reset()

    def reset(self) -> None:
        self._tail = np.zeros(0)                        # input not yet through the filter
        self._held = np.zeros(0)                        # filtered samples short of a whole block
        self._top = np.full(_WINDOW, -np.inf)           # the highest and lowest of the blocks before
        self._bottom = np.full(_WINDOW, np.inf)
        self._sides = np.zeros((_AVERAGE, 4))           # sums and counts above and below, a row a block
        self._count = 0                                 # filtered samples handed to the slicer so far
        self._slicer.reset()

    def feed(self, samples: np.ndarray) -> list[Frame]:
        new = np.nan_to_num(np.asarray(samples, dtype=np.float64).ravel(), posinf=0.0, neginf=0.0)
        x = np.concatenate([self._tail, new])
        taps = len(self._phases[0])
        if len(x) < taps:
            self._tail = x
            return []
        self._tail = x[-(taps - 1):].copy()
        y = np.empty((len(x) - taps + 1, self._up))
        for p, phase in enumerate(self._phases):        # one filter gives the samples in between as well
            y[:, p] = np.convolve(x, phase, "valid")
        y = np.concatenate([self._held, y.ravel()])
        whole = len(y) // self._block * self._block
        self._held = y[whole:].copy()
        if not whole:
            return []
        blocks = y[:whole].reshape(-1, self._block)
        top = np.concatenate([self._top, blocks.max(axis=1)])
        bottom = np.concatenate([self._bottom, blocks.min(axis=1)])
        self._top, self._bottom = top[-_WINDOW:].copy(), bottom[-_WINDOW:].copy()
        rough = (sliding_window_view(top, _WINDOW + 1).max(axis=1)
                 + sliding_window_view(bottom, _WINDOW + 1).min(axis=1)) / 2
        above = blocks > rough[:, None]
        n_hi = above.sum(axis=1)
        s_hi = (blocks * above).sum(axis=1)
        sides = np.concatenate([self._sides, np.stack([s_hi, n_hi, blocks.sum(axis=1) - s_hi,
                                                       self._block - n_hi], axis=1)])
        self._sides = sides[-_AVERAGE:].copy()
        s_hi, n_hi, s_lo, n_lo = sliding_window_view(sides, _AVERAGE + 1, axis=0).sum(axis=-1).T
        both = (n_hi > 0) & (n_lo > 0)
        middle = np.where(both, (s_hi / np.maximum(n_hi, 1) + s_lo / np.maximum(n_lo, 1)) / 2, rough)
        base = self._count
        self._count += whole
        found: list[Frame] = []
        for _, raw in self._slicer.run((blocks - middle[:, None]).ravel(), base):
            try:
                found.append(Frame.decode(raw))
            except ValueError:
                pass                                    # a good checksum on something that is not AX.25
        return found
