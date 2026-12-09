"""ALE: automatic link establishment ("2G ALE", MIL-STD-188-141B Appendix A).

Two stations share a list of channels on different bands. Each steps round the list listening.
One calls the other on a channel; the other is caught as it comes past, answers, the caller
acknowledges, and both stay on that channel: the link. Every transmission also tells whoever
hears it how well that channel works from that station right now, and that is remembered
(LQA, link quality analysis), so the next call starts on the channel most likely to work.

What is here, and where each part comes from:

* The waveform (`modulate`, `Demodulator`): eight tones 750 to 2500 Hz, 125 a second, three
  bits a tone; a 24-bit word (three preamble bits, three 7-bit characters) as two Golay (24,12)
  code words, the second one's check bits inverted, interleaved A1 B1 ... A24 B24 plus a stuff
  bit 0, and those 49 bits sent three times over (49 tones, 392 ms a word).
  CHECKED against the text of MIL-STD-188-141B Appendix A (A.5.1.2, A.5.2.2, A.5.2.3; pulled
  out of the PDF at hflink.com/standards on 2026-12-08) and against the decoder gr-ale
  (github.com/gat3way/gr-ale, itself from G4GUO's LinuxALE): the tone table, the preamble
  codes, the generator polynomial, the bit orders, the de-interleaving and the `^ 0xFFF`. The
  Golay check bits made here are the same 4,096 values as that decoder's table.
* The frames (`call_frame`, `response_frame`, `sound_frame`, `end_frame`, `amd_words`): scanning
  call (the first word of the called address, TO, over and over), leading call (the whole
  address twice), message, conclusion (TIS or TWAS and the sender's whole address); `@` to fill
  an address; AMD text as CMD then DATA / REP alternating, filled with spaces, 90 characters at
  most. CHECKED against the same text (A.5.2.4.3, A.5.3, A.5.5.3, A.5.7.2).
* The receiver's rules (`Demodulator`'s thresholds, `Reader`, `Station`'s timers) and the 0 to
  100 score (`score`) are THIS PROGRAM'S OWN. The standard's timers are those of a hardware
  radio that changes over in a quarter of a second; a sound-card station is slower, so the
  waits here are longer (`Timing`). The standard scans two or five channels a second and makes
  the scanning call two word times (784 ms) a channel; here the scanning call follows from the
  list and the time spent on each channel (`scanning_words`).
* Not here: group, net, all and any calls, wildcards, the LQA exchange (CMD LQA), DTM / DBM
  data, AQC-ALE, link protection. A call to anything but this station's own address is not
  answered. Words of those kinds are read and passed over.
* `DEFAULT_CHANNELS`: HFLINK's amateur channels for the United States, net HFN ("ALE texting or
  sounding"), all upper sideband, from hflink.com/channels as read on 2026-12-08 (their matrix
  V2019MAY09D, in force since 15 July 2019). `HFL_CHANNELS` is their voice-calling net from the
  same page.

NOTHING HERE HAS MET A REAL ALE RADIO OR ANOTHER ALE PROGRAM. No Qt here, no clock and no
threads of its own: sound in, words out; words in, transmissions (lists of words) out."""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import config
from .dsp import FS

# ---- the waveform's numbers (A.5.1.2, A.5.1.3) -----------------------------------------------------
TONES = (750, 1000, 1250, 1500, 1750, 2000, 2250, 2500)         # Hz
TONE_BITS = (0b000, 0b001, 0b011, 0b010, 0b110, 0b111, 0b101, 0b100)    # what each tone means, MSB first
BAUD = 125
SYMBOL = FS // BAUD                  # 96 samples a tone at 12 kHz
WORD_BITS = 49                       # 48 interleaved bits and the stuff bit
WORD_SYMBOLS = 49                    # 3 x 49 bits = 49 tones of three bits
TRW = WORD_SYMBOLS / BAUD            # 0.392 s: one word as it is sent (three times over)
_TONE_OF = [TONE_BITS.index(v) for v in range(8)]

# ---- words (A.5.2.3) -------------------------------------------------------------------------------
DATA, THRU, TO, TWAS, FROM, TIS, CMD, REP = range(8)
PREAMBLES = ("DATA", "THRU", "TO", "TWAS", "FROM", "TIS", "CMD", "REP")
BASIC38 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789@?"              # addresses (A.5.2.4.2)
AMD64 = "".join(chr(c) for c in range(0x20, 0x60))               # text messages (A.5.7.2.1)
STUFF = "@"
AMD_MOST = 90                        # characters in one text message (A.5.7.2.3)
ADDRESS_MOST = 15

GOLAY_POLY = 0xAE3                   # x^11 + x^9 + x^7 + x^6 + x^5 + x + 1 (A.5.2.2.2)


def _golay_check(data: int) -> int:
    """The 12 check bits of 12 data bits: the remainder of data * x^11 by the polynomial, then a
    bit that makes the weight of all 24 even. (This gives the standard's generator matrix.)"""
    reg = data << 11
    for i in range(22, 10, -1):
        if reg >> i & 1:
            reg ^= GOLAY_POLY << (i - 11)
    return (reg << 1) | ((bin(data).count("1") + bin(reg).count("1")) & 1)


GOLAY_CHECK = np.array([_golay_check(d) for d in range(4096)], dtype=np.int64)


def _golay_tables():
    """For each of the 4,096 syndromes: which data bits to turn over, and how many bits were
    wrong in the 24 (4 = more than three: cannot be put right)."""
    fix = np.zeros(4096, dtype=np.int64)
    count = np.full(4096, 4, dtype=np.int64)
    fix[0], count[0] = 0, 0
    bits = [1 << i for i in range(24)]
    patterns = [(b, 1) for b in bits]
    patterns += [(bits[i] | bits[j], 2) for i in range(24) for j in range(i + 1, 24)]
    patterns += [(bits[i] | bits[j] | bits[k], 3) for i in range(24) for j in range(i + 1, 24)
                 for k in range(j + 1, 24)]
    for e, n in patterns:
        syndrome = (e & 0xFFF) ^ int(GOLAY_CHECK[e >> 12])
        fix[syndrome], count[syndrome] = e >> 12, n
    return fix, count


_GOLAY_FIX, _GOLAY_COUNT = _golay_tables()


def golay_encode(data: int) -> int:
    """12 data bits -> the 24-bit code word (data first)."""
    return (data << 12) | int(GOLAY_CHECK[data & 0xFFF])


def golay_decode(code: int) -> tuple[int | None, int]:
    """A 24-bit code word with up to three bits wrong -> (the 12 data bits, how many were wrong).
    More than three wrong: (None, 4)."""
    data = (code >> 12) & 0xFFF
    syndrome = (code & 0xFFF) ^ int(GOLAY_CHECK[data])
    n = int(_GOLAY_COUNT[syndrome])
    return (None, 4) if n > 3 else (data ^ int(_GOLAY_FIX[syndrome]), n)


@dataclass(frozen=True)
class Word:
    """One ALE word: what kind it is (TO, TIS, DATA ...) and its three characters."""
    preamble: int
    chars: str

    def __post_init__(self):
        if not 0 <= self.preamble <= 7 or len(self.chars) != 3 or any(ord(c) > 127 for c in self.chars):
            raise ValueError(f"not an ALE word: {self.preamble!r} {self.chars!r}")

    @property
    def value(self) -> int:
        """The 24 bits: preamble, then the characters, most significant first."""
        a, b, c = (ord(ch) for ch in self.chars)
        return (self.preamble << 21) | (a << 14) | (b << 7) | c

    @staticmethod
    def of(value: int) -> "Word":
        return Word((value >> 21) & 7, "".join(chr((value >> s) & 127) for s in (14, 7, 0)))

    def __str__(self) -> str:
        return f"{PREAMBLES[self.preamble]} {self.chars}"


def word_bits(word: Word) -> list[int]:
    """The 49 bits of a word in the order they are sent: A1 B1 A2 B2 ... A24 B24, stuff bit."""
    value = word.value
    a = golay_encode(value >> 12)
    b = golay_encode(value & 0xFFF) ^ 0xFFF          # the second half's check bits go out inverted
    out = []
    for i in range(23, -1, -1):
        out += [(a >> i) & 1, (b >> i) & 1]
    return out + [0]


def bits_word(bits) -> tuple[Word | None, int]:
    """The other way: 48 (or 49) bits -> (the word, bits put right), or (None, ...) when either
    half had more than three wrong."""
    a = b = 0
    for i in range(24):
        a = (a << 1) | (1 if bits[2 * i] else 0)
        b = (b << 1) | (1 if bits[2 * i + 1] else 0)
    da, ea = golay_decode(a)
    db, eb = golay_decode(b ^ 0xFFF)
    if da is None or db is None:
        return None, ea + eb
    return Word.of((da << 12) | db), ea + eb


def word_symbols(word: Word) -> list[int]:
    """The 49 tones (0 = 750 Hz ... 7 = 2500 Hz) of a word: its 49 bits three times over."""
    bits = word_bits(word) * 3
    return [_TONE_OF[(bits[i] << 2) | (bits[i + 1] << 1) | bits[i + 2]] for i in range(0, 147, 3)]


def modulate(words, amplitude: float = 0.5) -> np.ndarray:
    """The sound of a transmission, 12 kHz samples. Every tone has a whole number of cycles in
    its 8 ms and starts at a peak, so the changes of tone are smooth and at the peaks, as the
    standard asks (A.5.1.2)."""
    t = np.arange(SYMBOL) / FS
    shapes = [np.cos(2 * np.pi * f * t).astype(np.float32) for f in TONES]
    tones = [s for w in words for s in word_symbols(w)]
    if not tones:
        return np.zeros(0, np.float32)
    out = np.concatenate([shapes[s] for s in tones]) * np.float32(amplitude)
    ramp = np.linspace(0.0, 1.0, 12, dtype=np.float32)          # a millisecond, so it does not click
    out[:12] *= ramp
    out[-12:] *= ramp[::-1]
    return out.astype(np.float32)


# ---- hearing it -------------------------------------------------------------------------------------
PHASES = 8                           # timings tried for every tone
HOP = SYMBOL // PHASES               # samples from one step to the next (12: a step is a millisecond)
WORD_FRAMES = WORD_SYMBOLS * PHASES  # one word, in steps (392)
OFFSETS = np.arange(-100.0, 100.1, 25.0)        # how far off tune a signal may be, Hz
_K = len(OFFSETS)
_BIT_TONES = [([t for t in range(8) if TONE_BITS[t] >> b & 1], [t for t in range(8) if not TONE_BITS[t] >> b & 1])
              for b in (2, 1, 0)]
_W24 = (1 << np.arange(23, -1, -1)).astype(np.int64)
_IS38 = np.array([chr(c) in BASIC38 for c in range(128)])
_IS64 = np.array([0x20 <= c < 0x60 for c in range(128)])
_ADDRESS_KINDS = (TO, TIS, TWAS, FROM, THRU)

LOOK = 0.40                          # tone quality below this is not worth trying to read
ACQUIRE = 0.45                       # ... and at least this to take a first word (noise alone is 0.34)
ACQUIRE_ERRORS = 2                   # a first word may have had this many bits put right, no more
FOLLOW_ERRORS = 4                    # ... and a following word this many (more is likelier a wrong word than a right one)
PRESENT = 0.42                       # tones still there although a word could not be read
MISSES = 3                           # unreadable words in a row before a transmission is given up (A.5.5.3.2)
STRONG = 0.60                        # a word this clear: the end of the tones can be seen at once
END_SYMBOLS = 8
BUSY = 0.50                          # `level` above this: something like ALE is on the channel


@dataclass
class Heard:
    """A word read from the sound, and how hard it was to read. `word` None: the transmission
    has ended (its tones stopped, or its words stopped making sense)."""
    word: Word | None
    errors: int = 0                  # bits the Golay code put right (0 to 6)
    votes: int = 0                   # of the 48 bits, how many where the three copies did not agree
    snr: float = 0.0                 # the tones against the noise, dB in 3 kHz
    offset: float = 0.0              # how far off tune it was, Hz (to the nearest 25)


@dataclass
class _Lock:
    at: int                          # the step at which the last word ended
    k: int                           # which tuning offset it was read with
    gate: float                      # its tone quality
    misses: int = 0
    check_end: bool = False


class Demodulator:
    """Sound in (12 kHz, blocks of any size), ALE words out.

    For every millisecond the strength of each of the eight tones over the last 8 ms is worked
    out, at nine tunings from 100 Hz low to 100 Hz high. A word is 49 tones: at each step the
    49 that would end there are looked at, the three copies of each bit added up, and the two
    Golay words checked. A first word is only taken when it is clean (the tones well above the
    noise, at most two bits put right, the stuff bit 0, characters that belong in such a word);
    after that the next word is expected exactly 392 ms later and is taken with up to four
    bits put right, and the timing may drift a step a word."""

    def __init__(self):
        t = np.arange(SYMBOL) / FS
        f = (OFFSETS[:, None] + np.array(TONES, float)[None, :]).reshape(-1)
        self._basis = np.exp(-2j * np.pi * np.outer(t, f)).astype(np.complex64)
        self.reset()

    def reset(self) -> None:
        """Forget everything heard so far (the radio went to another channel, or transmitted)."""
        self._tail = np.zeros(0, np.float32)
        self._e = np.zeros((0, _K, 8), np.float32)      # tone energies, one row a step
        self._q = np.zeros((0, _K), np.float32)         # strongest tone's share, 0 to 1
        self._first = 0              # which step row 0 is
        self._count = 0              # steps made so far
        self._done = 0               # steps before this one are dealt with
        self._lock: _Lock | None = None
        self.level = 0.0             # tone quality over the last 128 ms, 0 to 1 (noise: about 0.34)

    @property
    def busy(self) -> bool:
        """Something that sounds like ALE tones is on the channel now."""
        return self.level >= BUSY

    @property
    def reading(self) -> bool:
        """In the middle of a transmission: words are being read."""
        return self._lock is not None

    def feed(self, samples) -> list[Heard]:
        x = np.asarray(samples, dtype=np.float32).reshape(-1)
        out: list[Heard] = []
        for i in range(0, len(x), 4096):                 # a long stretch is taken a third of a second at a time
            out += self._feed(x[i:i + 4096])
        return out

    def _feed(self, x: np.ndarray) -> list[Heard]:
        x = np.concatenate([self._tail, x]) if len(self._tail) else x
        n = (len(x) - SYMBOL) // HOP + 1 if len(x) >= SYMBOL else 0
        if n <= 0:
            self._tail = x.copy()
            return []
        frames = np.lib.stride_tricks.sliding_window_view(x, SYMBOL)[::HOP][:n]
        c = frames.astype(np.complex64) @ self._basis
        e = (c.real ** 2 + c.imag ** 2).reshape(n, _K, 8).astype(np.float32)
        q = e.max(axis=2) / (e.sum(axis=2) + 1e-20)
        self._e = np.concatenate([self._e, e])
        self._q = np.concatenate([self._q, q])
        self._count += n
        self._tail = x[n * HOP:].copy()
        out = self._work()
        last = self._count - 1
        if last - self._first >= 16 * PHASES:
            idx = (last - np.arange(PHASES))[:, None] - PHASES * np.arange(16)[None, :] - self._first
            self.level = float(self._q[idx].mean(axis=1).max())
        keep = (self._lock.at - 16 if self._lock else min(self._done, self._count)) - WORD_FRAMES - 16
        if keep > self._first:
            self._e, self._q, self._first = self._e[keep - self._first:], self._q[keep - self._first:], keep
        return out

    # the words that would end at each of these steps
    def _decode(self, steps: np.ndarray) -> dict:
        idx = (steps[:, None] - self._first) - PHASES * np.arange(WORD_SYMBOLS - 1, -1, -1)[None, :]
        per_k = self._q[idx].mean(axis=1)                # (steps, tunings)
        k = per_k.argmax(axis=1)
        gate = per_k.max(axis=1)
        n = len(steps)
        r = {"k": k, "gate": gate, "strict": np.zeros(n, bool), "loose": np.zeros(n, bool),
             "value": np.zeros(n, np.int64), "errors": np.full(n, 8, np.int64), "votes": np.zeros(n, np.int64),
             "snr": np.zeros(n)}
        rows = np.flatnonzero(gate >= LOOK)
        if not len(rows):
            return r
        e = self._e[idx[rows], k[rows][:, None], :]      # (rows, 49 tones, 8)
        a = np.sqrt(e)
        soft = np.empty((len(rows), WORD_SYMBOLS, 3), np.float32)
        for b, (ones, zeros) in enumerate(_BIT_TONES):
            soft[:, :, b] = a[:, :, ones].max(axis=2) - a[:, :, zeros].max(axis=2)
        three = soft.reshape(len(rows), 3, WORD_BITS)    # the three copies of the 49 bits
        bits = three.sum(axis=1) > 0
        agree = (three > 0).sum(axis=1)[:, :48]
        votes = ((agree == 1) | (agree == 2)).sum(axis=1)
        wa = bits[:, 0:48:2].astype(np.int64) @ _W24
        wb = (bits[:, 1:48:2].astype(np.int64) @ _W24) ^ 0xFFF
        sa = (wa & 0xFFF) ^ GOLAY_CHECK[wa >> 12]
        sb = (wb & 0xFFF) ^ GOLAY_CHECK[wb >> 12]
        ea, eb = _GOLAY_COUNT[sa], _GOLAY_COUNT[sb]
        value = (((wa >> 12) ^ _GOLAY_FIX[sa]) << 12) | ((wb >> 12) ^ _GOLAY_FIX[sb])
        readable = (ea <= 3) & (eb <= 3)
        kind = value >> 21
        c1, c2, c3 = (value >> 14) & 127, (value >> 7) & 127, value & 127
        in38 = _IS38[c1] & _IS38[c2] & _IS38[c3]
        in64 = _IS64[c1] & _IS64[c2] & _IS64[c3]
        address = np.isin(kind, _ADDRESS_KINDS) & in38
        more = ((kind == DATA) | (kind == REP)) & in64
        loose = readable & (ea + eb <= FOLLOW_ERRORS) & (address | more | (kind == CMD))
        strict = readable & (ea + eb <= ACQUIRE_ERRORS) & ~bits[:, 48] & (gate[rows] >= ACQUIRE) & (address | more)
        top = e.max(axis=2)
        signal = top.mean(axis=1)
        noise = ((e.sum(axis=2) - top) / 7).mean(axis=1) + 1e-20
        ratio = np.maximum(signal / noise - 1.0, 1e-3) / 24.0          # per tone filter -> in 3 kHz
        r["strict"][rows], r["loose"][rows] = strict, loose
        r["value"][rows], r["errors"][rows], r["votes"][rows] = value, ea + eb, votes
        r["snr"][rows] = np.clip(10 * np.log10(ratio), -20.0, 30.0)
        return r

    @staticmethod
    def _heard(r: dict, i: int) -> Heard:
        return Heard(Word.of(int(r["value"][i])), int(r["errors"][i]), int(r["votes"][i]),
                     round(float(r["snr"][i]), 1), float(OFFSETS[int(r["k"][i])]))

    def _work(self) -> list[Heard]:
        out: list[Heard] = []
        while True:
            have = self._count
            lk = self._lock
            if lk is None:
                start = max(self._done, self._first + WORD_FRAMES - PHASES)
                if start >= have:
                    break
                steps = np.arange(start, have)
                r = self._decode(steps)
                good = np.flatnonzero(r["strict"])
                if not len(good):
                    self._done = have
                    break
                first = int(steps[good[0]])
                if first + PHASES > have:               # the timings just after it are not all here yet
                    self._done = first
                    break
                near = [int(i) for i in good if steps[i] < first + PHASES]
                best = min(near, key=lambda i: (r["errors"][i], -r["gate"][i]))
                out.append(self._heard(r, best))
                self._lock = _Lock(int(steps[best]), int(r["k"][best]), float(r["gate"][best]),
                                   check_end=float(r["gate"][best]) >= STRONG)
                self._done = int(steps[best]) + 1
                continue
            if lk.check_end:                         # a clear word: have the tones stopped behind it?
                last = lk.at + END_SYMBOLS * PHASES
                if last >= have:
                    break
                idx = lk.at + PHASES * np.arange(1, END_SYMBOLS + 1) - self._first
                lk.check_end = False
                if float(self._q[idx, lk.k].mean()) < (lk.gate + 0.34) / 2:
                    self._drop(out)
                    continue
            nxt = lk.at + WORD_FRAMES
            if nxt + 1 >= have:
                break
            steps = np.array([nxt - 1, nxt, nxt + 1])
            r = self._decode(steps)
            good = [int(i) for i in np.flatnonzero(r["loose"])]
            if good:
                best = min(good, key=lambda i: (r["errors"][i], abs(i - 1), -r["gate"][i]))
                out.append(self._heard(r, best))
                lk.at, lk.k, lk.gate, lk.misses = int(steps[best]), int(r["k"][best]), float(r["gate"][best]), 0
                lk.check_end = lk.gate >= STRONG
                continue
            idx = nxt - PHASES * np.arange(16) - self._first
            if float(self._q[idx, lk.k].mean()) >= PRESENT and lk.misses < MISSES:
                lk.at, lk.misses = nxt, lk.misses + 1        # still tones, a word spoiled: wait for the next
                continue
            self._drop(out)
        return out

    def _drop(self, out: list) -> None:
        self._done = max(self._done, self._lock.at + 2 * PHASES)
        self._lock = None
        out.append(Heard(None))


def demodulate(samples) -> list[Heard]:
    """Everything in one stretch of sound (for tests and recordings)."""
    d = Demodulator()
    return d.feed(np.concatenate([np.asarray(samples, np.float32), np.zeros(FS, np.float32)]))


# ---- addresses and frames (A.5.2.4, A.5.2.5, A.5.5.3) ----------------------------------------------
_ADDRESS = re.compile(r"[A-Z0-9]{1,15}\Z")


def address(call: str) -> str:
    """A callsign as an ALE address: capitals and digits only, 15 at most. "KN4VFF/P" and
    "KN4VFF-7" are KN4VFF (an address has no stroke or dash)."""
    text = (call or "").strip().upper()
    text = max(text.split("/"), key=len) if "/" in text else text
    text = text.split("-")[0]
    if not _ADDRESS.match(text):
        raise ValueError("an ALE address is a callsign: letters and digits only, 15 at most")
    return text


def address_words(addr: str, first: int) -> list[Word]:
    """An address as words: three characters each, the last filled with @; the first word has
    the preamble given (TO, TIS, TWAS), the rest DATA and REP in turn."""
    addr = address(addr)
    addr += STUFF * (-len(addr) % 3)
    kinds = [first] + [DATA, REP] * 2
    return [Word(kinds[i], addr[3 * i:3 * i + 3]) for i in range(len(addr) // 3)]


SCAN_CALL_MOST_S = 50.0              # the longest scanning call (the standard's longest scan period)


def scanning_words(channels: int, dwell_s: float) -> int:
    """How many words a scanning call needs so that a station stepping through `channels`
    channels, `dwell_s` on each, comes past while it lasts. One channel: it is not scanning,
    none are needed. (The standard: two word times a channel, for radios that scan that fast.)"""
    if channels <= 1:
        return 0
    seconds = min(channels * max(float(dwell_s), 2 * TRW), SCAN_CALL_MOST_S)
    return int(math.ceil(seconds / TRW)) + 1


def amd_problem(text: str) -> str:
    """Why this text cannot go as an AMD message, in words for the operator; "" when it can."""
    if not text:
        return "there is nothing to send"
    bad = sorted({c for c in text if c not in AMD64})
    if bad:
        shown = " ".join(repr(c)[1:-1] if c.isprintable() and c != " " else f"(code {ord(c)})" for c in bad[:8])
        return ("an ALE text message can only carry capital letters, digits, spaces and common punctuation; "
                f"it cannot carry: {shown}")
    if len(text) > AMD_MOST:
        return f"an ALE text message holds {AMD_MOST} characters at most; this is {len(text)}"
    return ""


def amd_words(text: str) -> list[Word]:
    """A text message as words: CMD with the first three characters, then DATA and REP in turn,
    the last word filled with spaces (A.5.7.2.2)."""
    problem = amd_problem(text)
    if problem:
        raise ValueError(problem)
    text += " " * (-len(text) % 3)
    kinds = [CMD] + [DATA, REP] * (len(text) // 6 + 1)
    return [Word(kinds[i], text[3 * i:3 * i + 3]) for i in range(len(text) // 3)]


def call_frame(to: str, me: str, scan_words: int = 0, text: str = "") -> list[Word]:
    """An individual call: scanning call, leading call, perhaps a text, TIS and who is calling."""
    called = address_words(to, TO)
    return [called[0]] * scan_words + called * 2 + (amd_words(text) if text else []) + address_words(me, TIS)


def response_frame(to: str, me: str, text: str = "") -> list[Word]:
    """The answer to a call, the acknowledgment of an answer, and a text on a link: all three
    are the other station's address twice, perhaps a text, and TIS with this station's."""
    return call_frame(to, me, 0, text)


def end_frame(to: str, me: str) -> list[Word]:
    """Ending a link: as above, but concluded with TWAS ("this was")."""
    return address_words(to, TO) * 2 + address_words(me, TWAS)


def sound_frame(me: str, scan_words: int = 0, twas: bool = True) -> list[Word]:
    """A sounding: this station's whole address over and over for as long as a scanning call
    would last, and twice more. TWAS: "do not call me on this"; TIS: "calls are welcome"."""
    mine = address_words(me, TWAS if twas else TIS)
    return mine * (int(math.ceil(scan_words / len(mine))) + 2)


def seconds_of(words) -> float:
    return len(words) * TRW


# ---- reading a transmission -------------------------------------------------------------------------
@dataclass
class Frame:
    """What one transmission said."""
    to: list[str]                    # the addresses called, in the order they were read
    sender: str                      # from its conclusion ("" if that was not read)
    twas: bool                       # concluded with TWAS: no answer wanted
    texts: list[str]
    words: int
    errors: float                    # a word, on average
    votes: float
    snr: float

    @property
    def score(self) -> int:
        return score(self.errors, self.votes, self.snr)

    def called(self, me: str) -> bool:
        """Is this transmission addressed to `me`? The scanning call holds only first words, so
        it is the last whole address before the conclusion that counts (or the one before it,
        when the last lost its tail)."""
        if not self.to or not me:
            return False
        if self.to[-1] == me:
            return True
        return len(self.to) >= 2 and self.to[-2] == me and me.startswith(self.to[-1]) and self.to[-1] != ""


def score(errors: float, votes: float, snr: float) -> int:
    """How well a channel carried a transmission, 0 to 100 (this program's own scale): from the
    bits the Golay code had to put right in a word (0 to 6), the bits on which the three copies
    disagreed (0 to 48), and the tones against the noise (dB in 3 kHz; 18 dB and more is full
    marks, -6 dB none)."""
    clean = 1.0 - 0.6 * min(1.0, votes / 24.0) - 0.4 * min(1.0, errors / 6.0)
    loud = min(1.0, max(0.0, (snr + 6.0) / 24.0))
    return int(round(100 * (0.6 * clean + 0.4 * loud)))


class Reader:
    """Puts the words of one transmission together: who is called, who it is from, what it says."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.to: list[str] = []
        self.senders: dict[str, int] = {}
        self.twas = False
        self.texts: list[str] = []
        self.words = 0
        self._errors = self._votes = 0
        self._snr = 0.0
        self._part: tuple[str, list[str]] | None = None      # (what is being read, its characters so far)

    def _close(self) -> None:
        part, self._part = self._part, None
        if part is None:
            return
        kind, chars = part
        text = "".join(chars)
        if kind == "to":
            self.to.append(text.rstrip(STUFF))
        elif kind == "end":
            who = text.rstrip(STUFF)
            if _ADDRESS.match(who):
                self.senders[who] = self.senders.get(who, 0) + 1
        elif kind == "amd":
            self.texts.append(text)

    def add(self, word: Word, errors: int = 0, votes: int = 0, snr: float = 20.0) -> None:
        self.words += 1
        self._errors += errors
        self._votes += votes
        self._snr += snr
        p = word.preamble
        if p in (DATA, REP):
            if self._part is not None:
                kind, chars = self._part
                if kind in ("to", "end", "from") and len(chars) < ADDRESS_MOST and all(c in BASIC38 for c in word.chars):
                    chars += list(word.chars)
                elif kind == "amd" and len(chars) < AMD_MOST and all(c in AMD64 for c in word.chars):
                    chars += list(word.chars)
            return
        self._close()
        if p == TO:
            self._part = ("to", list(word.chars))
        elif p in (TIS, TWAS):
            self.twas = p == TWAS
            self._part = ("end", list(word.chars))
        elif p == FROM:
            self._part = ("from", list(word.chars))
        elif p == CMD and all(c in AMD64 for c in word.chars):
            self._part = ("amd", list(word.chars))
        else:
            self._part = ("skip", [])        # THRU, and commands this program does not speak

    def end(self) -> Frame | None:
        """The transmission is over: what it said (None if nothing was read)."""
        self._close()
        if not self.words:
            return None
        n = self.words
        sender = max(self.senders, key=lambda s: (self.senders[s], len(s))) if self.senders else ""
        frame = Frame(self.to, sender, self.twas, [t.rstrip(" ") for t in self.texts if t.strip()], n,
                      self._errors / n, self._votes / n, self._snr / n)
        self.reset()
        return frame


# ---- the station ------------------------------------------------------------------------------------
IDLE, CALLING, ANSWERING, LINKED = "idle", "calling", "answering", "linked"


@dataclass
class Timing:
    """This station's waits, in seconds. Longer than a hardware ALE radio's (which expects an
    answer to start within a second): a sound-card station takes longer to change over."""
    reply_s: float = 6.0             # after a call or an answer has gone out: for the other station's turn to start
    word_s: float = 2.0              # ... and, once its words are arriving, between one and the next
    link_idle_s: float = 600.0       # a link with nothing on it is let go after this (0 = never)
    stuck_s: float = 20.0            # a transmission not reported finished this long after it should have been


class Station:
    """The rules of an ALE station, with no radio, clock or thread of its own.

    `send(words, what)` is called with each transmission wanted (a list of `Word`; `what` is
    "call", "response", "ack", "text", "end" or "sound") and returns False when it cannot go
    out; when it has gone out, call `transmitted()`. Feed `heard()` every word read from the
    radio and `frame_end()` when a transmission stops; call `tick()` a few times a second.
    `on_event(kind, info)` says what happened: "heard", "call", "calling", "answered",
    "sounding", "linked", "no-answer", "rejected", "message", "sent", "ended", "failed"."""

    def __init__(self, me: str, send, clock=time.monotonic, on_event=None, answer: bool = False,
                 timing: Timing | None = None):
        self.me = address(me) if me else ""     # "": no callsign yet. It listens; it cannot be called or call
        self._send_fn, self._clock = send, clock
        self.on_event = on_event or (lambda kind, info: None)
        self.answer = answer                 # answer calls by itself (a transmission: off unless asked for)
        self.timing = timing or Timing()
        self.scan = (1, 1.0)                 # the other stations: channels scanned, seconds on each
        self.state = IDLE
        self.peer = ""
        self.sending = ""                    # what of ours is on the air now
        self._reader = Reader()
        self._deadline: float | None = None
        self._idle_at: float | None = None
        self._sent_at = 0.0
        self._air_s = 0.0

    # ---- helpers
    def _emit(self, kind: str, **info) -> None:
        self.on_event(kind, info)

    def _send(self, words, what: str) -> bool:
        if self.sending:
            return False
        self._reader.reset()
        if not self._send_fn(list(words), what):
            self._emit("failed", what=what)
            return False
        self.sending, self._sent_at, self._air_s = what, self._clock(), seconds_of(words)
        self._deadline = None
        return True

    def _go_idle(self) -> None:
        self.state, self.peer, self._deadline, self._idle_at = IDLE, "", None, None

    def _touch(self) -> None:
        idle = self.timing.link_idle_s
        self._idle_at = self._clock() + idle if idle > 0 else None

    def activity(self) -> None:
        """Something was said on the link (the operator's own voice, say): it is still in use."""
        if self.state == LINKED:
            self._touch()

    # ---- what the operator asks for: each returns "" or why not
    def call(self, to: str, text: str = "") -> str:
        if not self.me:
            return "this station has no callsign yet"
        if self.sending:
            return "a transmission of this station's is still going out"
        if self.state != IDLE:
            return f"this station is already {self.state} {self.peer}".strip()
        try:
            to = address(to)
            if to == self.me:
                return "that is this station's own address"
            words = call_frame(to, self.me, scanning_words(*self.scan), text)
        except ValueError as e:
            return str(e)
        if not self._send(words, "call"):
            return "the call could not be sent"
        self.state, self.peer = CALLING, to
        self._emit("calling", station=to, seconds=seconds_of(words))
        return ""

    def sound(self, twas: bool = True) -> str:
        if not self.me:
            return "this station has no callsign yet"
        if self.sending:
            return "a transmission of this station's is still going out"
        if self.state != IDLE:
            return f"not while {self.state} {self.peer}".strip()
        words = sound_frame(self.me, scanning_words(*self.scan), twas)
        if not self._send(words, "sound"):
            return "the sounding could not be sent"
        self._emit("sounding", seconds=seconds_of(words))
        return ""

    def message(self, text: str) -> str:
        if self.state != LINKED:
            return "a text goes to the station this one is linked with: there is no link"
        if self.sending:
            return "a transmission of this station's is still going out"
        try:
            words = response_frame(self.peer, self.me, text)
        except ValueError as e:
            return str(e)
        if not self._send(words, "text"):
            return "the text could not be sent"
        self._touch()
        return ""

    def end_link(self) -> str:
        """End the link (telling the other station), or give up a call in progress."""
        who, was = self.peer, self.state
        if was == IDLE:
            return "there is no link"
        if was == LINKED and self.sending:
            return "a transmission of this station's is still going out"
        self._go_idle()
        if was == LINKED:
            self._send(end_frame(who, self.me), "end")
        self._emit("ended", station=who, why="you")
        return ""

    # ---- what the radio hears
    def heard(self, word: Word, errors: int = 0, votes: int = 0, snr: float = 20.0) -> None:
        if self.sending:
            return
        self._reader.add(word, errors, votes, snr)
        if self._deadline is not None:
            self._deadline = max(self._deadline, self._clock() + self.timing.word_s)

    def frame_end(self) -> None:
        frame = self._reader.end()
        if frame is not None and not self.sending:
            self._frame(frame)

    def _frame(self, f: Frame) -> None:
        if f.sender:
            self._emit("heard", station=f.sender, score=f.score, errors=f.errors, votes=f.votes, snr=f.snr,
                       words=f.words, sound=not f.to, twas=f.twas, to=f.to[-1] if f.to else "")
        if not f.sender or not f.called(self.me):
            return
        who = f.sender
        for text in f.texts:
            self._emit("message", station=who, text=text)
        if who == self.peer and self.state == CALLING:
            if f.twas:
                self._go_idle()
                self._emit("rejected", station=who)
                return
            self._emit("answered", station=who)
            if self._send(response_frame(who, self.me), "ack"):
                self.state = LINKED
                self._touch()
                self._emit("linked", station=who, caller=True)
            else:
                self._go_idle()
            return
        if who == self.peer and self.state == ANSWERING:
            if f.twas:
                self._go_idle()
                self._emit("ended", station=who, why="declined")
            else:
                self.state = LINKED
                self._deadline = None
                self._touch()
                self._emit("linked", station=who, caller=False)
            return
        if who == self.peer and self.state == LINKED:
            self._touch()
            if f.twas:
                self._go_idle()
                self._emit("ended", station=who, why="they")
                return
            if f.texts:
                return                       # a text on the link: nothing is sent back
            # otherwise the other station is calling afresh: it does not know of the link
        elif self.state != IDLE:
            if not f.twas:
                self._emit("call", station=who, answering=False, busy=True)
            return
        if f.twas:
            return                           # "this was": no answer is wanted
        answering = bool(self.answer)
        self._emit("call", station=who, answering=answering, busy=False)
        if answering and self._send(response_frame(who, self.me), "response"):
            self.state, self.peer, self._idle_at = ANSWERING, who, None

    def transmitted(self) -> None:
        """The transmission asked for with `send` is over and the radio is listening again."""
        what, self.sending = self.sending, ""
        if not what:
            return
        self._reader.reset()
        now = self._clock()
        if what == "call" and self.state == CALLING or what == "response" and self.state == ANSWERING:
            words = 2 * len(address_words(self.me, TO)) + len(address_words(self.peer, TIS))
            self._deadline = now + self.timing.reply_s + (words * TRW if what == "call" else 0.0)
        elif self.state == LINKED:
            self._touch()
        self._emit("sent", what=what)

    def tick(self) -> None:
        now = self._clock()
        if self.sending and now - self._sent_at > self._air_s + self.timing.stuck_s:
            what, self.sending = self.sending, ""
            if self.state in (CALLING, ANSWERING):
                self._go_idle()
            self._emit("failed", what=what)
        if self._deadline is not None and now >= self._deadline and not self.sending:
            who, was = self.peer, self.state
            self._deadline = None
            if was == CALLING:
                self._go_idle()
                self._emit("no-answer", station=who)
            elif was == ANSWERING:
                self._go_idle()
                self._emit("ended", station=who, why="no-ack")
        if self.state == LINKED and self._idle_at is not None and now >= self._idle_at and not self.sending:
            who = self.peer
            self._go_idle()
            self._emit("ended", station=who, why="idle")


# ---- channels, and what was heard on them (LQA) -----------------------------------------------------
# HFLINK's amateur ALE channels for the United States, upper sideband, dial frequency in Hz.
# hflink.com/channels, read 2026-12-08 (matrix V2019MAY09D, in force since 15 July 2019).
DEFAULT_CHANNELS = (                 # net HFN: "ALE texting or sounding"
    ("HFN 160M", 1_843_000), ("HFN 80M", 3_596_000), ("HFN 40M", 7_102_000), ("HFN 30M", 10_145_500),
    ("HFN 20M", 14_109_000), ("HFN 17M", 18_106_000), ("HFN 15M", 21_096_000), ("HFN 12M", 24_926_000),
    ("HFN 10M", 28_146_000))
HFL_CHANNELS = (                     # net HFL: "ALE calling, SSB voice"; their rule: no sounding on these
    ("HFL 160M", 1_996_000), ("HFL 80M", 3_996_000), ("HFL 60M A", 5_357_000), ("HFL 60M B", 5_371_500),
    ("HFL 40M", 7_296_000), ("HFL 30M", 10_131_000), ("HFL 20M", 14_346_000), ("HFL 17M", 18_117_500),
    ("HFL 15M", 21_432_500), ("HFL 12M", 24_932_000), ("HFL 10M", 28_312_500))

HALF_LIFE_S = 2 * 3600.0             # a report counts half as much after two hours: the bands change
STATIONS_MOST = 300
ON_CHANNEL_HZ = 20                   # a radio this close to a channel's frequency is on it


@dataclass
class Channel:
    name: str
    freq: int                        # Hz, the upper-sideband dial frequency


@dataclass
class Report:
    """How a station was last heard on one channel."""
    when: float                      # station clock, seconds
    score: int                       # 0 to 100
    snr: float = 0.0
    count: int = 1                   # times heard there


class Store:
    """The channel list, and for each station heard and each channel when it was last heard and
    how well. Kept in `ale.json` in the data folder."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else config.data_dir() / "ale.json"
        raw = config.load_json(self.path, {})
        raw = raw if isinstance(raw, dict) else {}
        self.channels: list[Channel] = []
        for c in raw.get("channels") if isinstance(raw.get("channels"), list) else _default_list():
            try:
                self.channels.append(Channel(str(c["name"])[:24], int(c["freq"])))
            except (KeyError, TypeError, ValueError):
                continue
        self.heard: dict[str, dict[int, Report]] = {}
        for station, by_freq in (raw.get("heard") or {}).items():
            try:
                self.heard[str(station)] = {int(f): Report(float(r["when"]), int(r["score"]), float(r.get("snr", 0.0)),
                                                           int(r.get("count", 1))) for f, r in by_freq.items()}
            except (AttributeError, KeyError, TypeError, ValueError):
                continue

    def save(self) -> None:
        config.save_json(self.path, {
            "channels": [{"name": c.name, "freq": c.freq} for c in self.channels],
            "heard": {s: {str(f): {"when": r.when, "score": r.score, "snr": r.snr, "count": r.count}
                          for f, r in by.items()} for s, by in self.heard.items()}})

    # ---- the list
    def channel_at(self, hz: float, within: int = ON_CHANNEL_HZ) -> Channel | None:
        near = [c for c in self.channels if abs(c.freq - hz) <= within]
        return min(near, key=lambda c: abs(c.freq - hz)) if near else None

    def _check(self, name: str, hz: int, but: Channel | None = None) -> tuple[str, int]:
        name, hz = " ".join(str(name).upper().split())[:24], int(hz)
        if not 100_000 <= hz <= 470_000_000:
            raise ValueError("that is not a frequency a radio here could be on")
        if any(c is not but and abs(c.freq - hz) <= ON_CHANNEL_HZ for c in self.channels):
            raise ValueError(f"{hz / 1e3:.1f} kHz is on the list already")
        return name or f"{hz / 1e3:.1f}", hz

    def add_channel(self, name: str, hz: int) -> Channel:
        name, hz = self._check(name, hz)
        ch = Channel(name, hz)
        self.channels.append(ch)
        self.channels.sort(key=lambda c: c.freq)
        self.save()
        return ch

    def change_channel(self, ch: Channel, name: str, hz: int) -> Channel:
        ch.name, ch.freq = self._check(name, hz, but=ch)
        self.channels.sort(key=lambda c: c.freq)
        self.save()
        return ch

    def delete_channel(self, ch: Channel) -> None:
        self.channels = [c for c in self.channels if c is not ch]
        self.save()

    # ---- what was heard
    def note(self, station: str, hz: float, score_: int, when: float, snr: float = 0.0) -> Report:
        """A station was heard on a frequency (a channel's, when the radio was on one)."""
        ch = self.channel_at(hz)
        freq = ch.freq if ch else int(round(hz))
        by = self.heard.pop(station, {})
        self.heard[station] = by                         # the newest station last
        old = by.get(freq)
        by[freq] = Report(float(when), int(score_), float(snr), (old.count if old else 0) + 1)
        while len(self.heard) > STATIONS_MOST:
            del self.heard[next(iter(self.heard))]
        self.save()
        return by[freq]

    @staticmethod
    def worth(report: Report, now: float) -> float:
        """A report's score, counted for less the older it is."""
        return report.score * 0.5 ** (max(0.0, now - report.when) / HALF_LIFE_S)

    def best_channel(self, station: str, now: float | None = None) -> Channel | None:
        """The channel of the list most likely to reach this station now: the best score it
        was heard with, newer reports counting for more. None if it was never heard on one."""
        now = time.time() if now is None else now
        by = self.heard.get(station) or {}
        known = [(self.worth(r, now), r.when, c) for c in self.channels for f, r in by.items() if f == c.freq]
        return max(known, key=lambda x: (x[0], x[1]))[2] if known else None

    def on_channel(self, hz: int, now: float | None = None):
        """For the channel list: (when anything was last heard there, the station with the best
        score there now, that score as last measured), or None."""
        now = time.time() if now is None else now
        there = [(s, by[hz]) for s, by in self.heard.items() if hz in by]
        if not there:
            return None
        station, report = max(there, key=lambda x: (self.worth(x[1], now), x[1].when))
        return max(r.when for _s, r in there), station, report.score

    def heard_list(self) -> list[tuple[str, int, Report]]:
        """(station, frequency, report), the newest first."""
        rows = [(s, f, r) for s, by in self.heard.items() for f, r in by.items()]
        return sorted(rows, key=lambda x: -x[2].when)

    def forget(self) -> None:
        self.heard = {}
        self.save()


def _default_list() -> list[dict]:
    return [{"name": name, "freq": hz} for name, hz in DEFAULT_CHANNELS]
