"""RDS / RBDS: the station name and text a broadcast FM station sends with its programme.

Most FM stations carry a slow data channel above the stereo signal: the Radio Data System
(RBDS is the North American version of it, the same signal with a few tables changed). It
says which station this is (the PI code, which in North America spells the call letters),
what kind of programme it is (PTY), an eight-character name (PS, which many stations
scroll), up to 64 characters of free text (RadioText: "Now playing ..."), the time and
date, the traffic flags and the other frequencies the same programme can be heard on. This
module reads all of that out of an FM receiver's discriminator. It only listens.

What comes in is the discriminator output (radians a sample, `angle(y[n] * conj(y[n-1]))`)
at 240 000 samples a second with the station centred: the whole multiplex. In it, mono
audio sits below 15 kHz, the stereo pilot at 19 kHz, the stereo difference signal from 23
to 53 kHz, and RDS on a 57 kHz subcarrier (three times the pilot). The layers:

  * The subcarrier is suppressed-carrier BPSK at 1187.5 bits a second (57 kHz / 48). Its
    phase is found here by squaring (which takes away the data) rather than from the
    pilot, so a mono station with RDS works too and any phase relation to the pilot does.
  * Each bit is sent biphase: a one as a positive half bit and then a negative one, a zero
    the other way round, shaped so it fits in 2.4 kHz. And before that the bits are
    differentially coded (a one is a change), so it does not matter which way up the
    phase was found.
  * 26-bit blocks: 16 data bits and a 10-bit check (generator x^10+x^8+x^7+x^5+x^4+x^3+1)
    to which an "offset word" is added that says which block of the group this is: A, B,
    C (or C' in version B groups) and D. That is also how the block boundaries are found:
    the decoder looks for two blocks with the right offsets the right distance apart.
  * Four blocks make a group: A is always the PI code, B says the group type, the
    programme type and a few type-specific bits, C and D carry the rest.

Groups read here: 0A / 0B (PS name, TA / TP, alternative frequencies), 2A / 2B
(RadioText, with the A/B flag that tells a receiver to clear its screen) and 4A (clock).
Single-bit and two-adjacent-bit errors in a block are corrected once the decoder is in
step; the code could do bursts up to five bits but at a growing risk of "correcting"
noise into something wrong.

The call letters: under the RBDS standard (NRSC-4-B, annex D) a US station's PI code is
computed from its call letters, so the letters can be computed back. Four-letter calls
are base 26 (A = 0) above 4096 for K and above 21672 for W; a short table holds the old
three-letter calls; codes beginning with A are a compressed form with a zero nibble.
That arithmetic and the three-letter table follow the redsea decoder (github.com/windytan/
redsea, tables.cc), which cites NRSC-4-B page 18, D.7.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

RATE = 240_000                  # samples a second wanted from the receiver
SUBCARRIER = 57_000.0
BITRATE = 1187.5                # SUBCARRIER / 48

# The offset words, added to each block's check bits (EN 50067 / NRSC-4-B).
OFFSETS = {"A": 0x0FC, "B": 0x198, "C": 0x168, "C'": 0x350, "D": 0x1B4}
_POSITION = {"A": 0, "B": 1, "C": 2, "C'": 2, "D": 3}
_EXPECTED = (("A",), ("B",), ("C", "C'"), ("D",))
POLY = 0x5B9                    # x^10 + x^8 + x^7 + x^5 + x^4 + x^3 + 1

PTY_RBDS = (
    "None", "News", "Information", "Sports", "Talk", "Rock", "Classic Rock", "Adult Hits",
    "Soft Rock", "Top 40", "Country", "Oldies", "Soft", "Nostalgia", "Jazz", "Classical",
    "Rhythm and Blues", "Soft Rhythm and Blues", "Language", "Religious Music", "Religious Talk",
    "Personality", "Public", "College", "Spanish Talk", "Spanish Music", "Hip Hop", "Unassigned",
    "Unassigned", "Weather", "Emergency Test", "Emergency",
)
PTY_RDS = (
    "None", "News", "Current Affairs", "Information", "Sport", "Education", "Drama", "Culture",
    "Science", "Varied", "Pop Music", "Rock Music", "Easy Listening", "Light Classical",
    "Serious Classical", "Other Music", "Weather", "Finance", "Children's Programmes",
    "Social Affairs", "Religion", "Phone-In", "Travel", "Leisure", "Jazz Music", "Country Music",
    "National Music", "Oldies Music", "Folk Music", "Documentary", "Alarm Test", "Alarm",
)

# The three-letter calls of NRSC-4-B, by PI code (as listed in redsea's tables.cc).
THREE_LETTER = {
    0x99A5: "KBW", 0x99A6: "KCY", 0x9990: "KDB", 0x99A7: "KDF", 0x9950: "KEX", 0x9951: "KFH",
    0x9952: "KFI", 0x9953: "KGA", 0x9991: "KGB", 0x9954: "KGO", 0x9955: "KGU", 0x9956: "KGW",
    0x9957: "KGY", 0x99AA: "KHQ", 0x9958: "KID", 0x9959: "KIT", 0x995A: "KJR", 0x995B: "KLO",
    0x995C: "KLZ", 0x995D: "KMA", 0x995E: "KMJ", 0x995F: "KNX", 0x9960: "KOA", 0x99AB: "KOB",
    0x9992: "KOY", 0x9993: "KPQ", 0x9964: "KQV", 0x9994: "KSD", 0x9965: "KSL", 0x9966: "KUJ",
    0x9995: "KUT", 0x9967: "KVI", 0x9968: "KWG", 0x9996: "KXL", 0x9997: "KXO", 0x996B: "KYW",
    0x9999: "WBT", 0x996D: "WBZ", 0x996E: "WDZ", 0x996F: "WEW", 0x999A: "WGH", 0x9971: "WGL",
    0x9972: "WGN", 0x9973: "WGR", 0x999B: "WGY", 0x9975: "WHA", 0x9976: "WHB", 0x9977: "WHK",
    0x9978: "WHO", 0x999C: "WHP", 0x999D: "WIL", 0x997A: "WIP", 0x99B3: "WIS", 0x997B: "WJR",
    0x99B4: "WJW", 0x99B5: "WJZ", 0x997C: "WKY", 0x997D: "WLS", 0x997E: "WLW", 0x999E: "WMC",
    0x999F: "WMT", 0x9981: "WOC", 0x99A0: "WOI", 0x9983: "WOL", 0x9984: "WOR", 0x99A1: "WOW",
    0x99B9: "WRC", 0x99A2: "WRR", 0x99A3: "WSB", 0x99A4: "WSM", 0x9988: "WWJ", 0x9989: "WWL",
}
# Nationally linked networks (first nibble B, D or E, second nibble ignored).
NETWORKS = {
    0xB001: "NPR-1", 0xB002: "CBC Radio One", 0xB003: "CBC Radio Two", 0xB004: "CBC Premiere",
    0xB005: "CBC Espace Musique", 0xB006: "CBC", 0xB007: "CBC", 0xB008: "CBC", 0xB009: "CBC",
    0xB00A: "NPR-2", 0xB00B: "NPR-3", 0xB00C: "NPR-4", 0xB00D: "NPR-5", 0xB00E: "NPR-6",
}


def callsign(pi: int) -> str:
    """The North American call letters (or network) a PI code stands for, or ''."""
    if (pi & 0xFFF0) == 0xAFA0 and (pi & 0xF) < 0xA:
        pi = (pi << 12) & 0xFFFF
    elif (pi & 0xFF00) == 0xAF00:
        pi = (pi << 8) & 0xFFFF
    elif (pi & 0xF000) == 0xA000:
        pi = ((pi & 0x0F00) << 4) | (pi & 0x00FF)
    if 0x9950 <= pi <= 0x9EFF:
        return THREE_LETTER.get(pi, "")
    if pi >> 12 in (0xB, 0xD, 0xE):
        return NETWORKS.get((pi & 0xF0FF) | 0xB000, "")
    if 0x1000 <= pi <= 0x994F:
        first, n = ("K", pi - 0x1000) if pi <= 0x54A7 else ("W", pi - 0x54A8)
        return first + "".join(chr(65 + v) for v in (n // 676 % 26, n // 26 % 26, n % 26))
    return ""


def pi_for(call: str) -> int:
    """The PI code of a four-letter K or W call (the inverse of callsign(), for tests)."""
    call = call.upper()
    for pi, name in THREE_LETTER.items():
        if name == call:
            return pi
    if len(call) != 4 or call[0] not in "KW" or not call[1:].isalpha():
        raise ValueError(f"not a four-letter K/W call: {call!r}")
    n = (ord(call[1]) - 65) * 676 + (ord(call[2]) - 65) * 26 + ord(call[3]) - 65
    return (0x1000 if call[0] == "K" else 0x54A8) + n


# ---- the block code ----------------------------------------------------------------------
def _remainder(data: int) -> int:
    reg = data << 10
    for bit in range(25, 9, -1):
        if reg >> bit & 1:
            reg ^= POLY << (bit - 10)
    return reg & 0x3FF


_REM_HI = [_remainder(b << 8) for b in range(256)]
_REM_LO = [_remainder(b) for b in range(256)]


def checkword(data: int, offset: str) -> int:
    """The ten check bits sent after 16 data bits in a block at this position."""
    return _REM_HI[data >> 8] ^ _REM_LO[data & 0xFF] ^ OFFSETS[offset]


def _syndrome(word: int) -> int:
    data = word >> 10
    return _REM_HI[data >> 8] ^ _REM_LO[data & 0xFF] ^ (word & 0x3FF)


def _correction_table() -> dict[int, int]:
    table = {}
    for width in (1, 2):
        pattern = (1 << width) - 1
        for shift in range(27 - width):
            err = pattern << shift
            table.setdefault(_syndrome(err), err)
    return table


_CORRECT = _correction_table()
_BY_SYNDROME = {v: k for k, v in OFFSETS.items()}


def encode_group(a: int, b: int, c: int, d: int) -> list[int]:
    """A group as its 104 bits, in the order sent (for the tests)."""
    version_b = b >> 11 & 1
    bits = []
    for data, offset in ((a, "A"), (b, "B"), (c, "C'" if version_b else "C"), (d, "D")):
        word = data << 10 | checkword(data, offset)
        bits.extend(word >> i & 1 for i in range(25, -1, -1))
    return bits


# ---- results -----------------------------------------------------------------------------
@dataclass
class Event:
    kind: str                   # sync, lost, group, pi, pty, flags, ps, radiotext, clock, af
    value: object

    def __repr__(self) -> str:
        return f"Event({self.kind!r}, {self.value!r})"


def _char(code: int) -> str:
    # RDS has its own character table; its printable ASCII range is the same as ASCII's
    # apart from a few symbols, which is all a North American station uses.
    return chr(code) if 0x20 <= code < 0x7F else ("" if code in (0, 0x0D) else "?")


def mjd_date(mjd: int) -> _dt.date:
    return _dt.date(1858, 11, 17) + _dt.timedelta(days=mjd)


# ---- the signal --------------------------------------------------------------------------
def _lowpass(ntaps: int, cutoff: float, fs: float) -> np.ndarray:
    n = np.arange(ntaps) - (ntaps - 1) / 2
    h = np.sinc(2 * cutoff / fs * n) * np.blackman(ntaps)
    return h / h.sum()


class _Fir:
    """An FIR filter (optionally decimating) whose output does not depend on block sizes."""

    def __init__(self, taps: np.ndarray, decim: int = 1, dtype=np.complex128):
        self.taps = np.ascontiguousarray(taps[::-1])
        self.decim = decim
        self.buf = np.zeros(len(taps) - 1, dtype)     # from the next window's first sample

    def __call__(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate((self.buf, x))
        n = len(self.taps)
        if len(buf) < n:
            self.buf = buf
            return np.zeros(0, np.result_type(buf, self.taps))
        win = sliding_window_view(buf, n)[::self.decim]
        if np.iscomplexobj(win):
            out = win.real @ self.taps + 1j * (win.imag @ self.taps)
        else:
            out = win @ self.taps
        self.buf = buf[self.decim * len(out):]
        return out


class _Boxcar:
    """A running sum over the last n samples (a cheap long average)."""

    def __init__(self, n: int, dtype=np.complex128):
        self.n = n
        self.buf = np.zeros(n - 1, dtype)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate((self.buf, x))
        self.buf = buf[len(buf) - (self.n - 1):]
        c = np.cumsum(buf)
        return c[self.n - 1:] - np.r_[0, c[:len(c) - self.n]]


class _Delay:
    def __init__(self, n: int, dtype=np.complex128):
        self.buf = np.zeros(n, dtype)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate((self.buf, x))
        self.buf = buf[len(x):]
        return buf[:len(x)]


class _Demod:
    """Discriminator samples in, the differentially decoded data bits out."""

    BB_RATE = 12_000                # complex baseband after two decimations (20 in all)
    SPB_NUM, SPB_DEN = 192, 19      # samples a bit there: 12000 / 1187.5 = 192/19
    PHASE_WIN = 161                 # carrier phase averaged over 13 ms
    TIMING_WIN = 1536               # bit timing averaged over 152 bits

    def __init__(self, rate: int = RATE):
        if rate != RATE:
            raise ValueError("RDS wants 240 000 samples a second")
        self.n = 0
        # 57 kHz / 240 kHz = 19/80, so the mixer repeats every 80 samples exactly.
        self.mixer = np.exp(-2j * np.pi * 19 * np.arange(80) / 80)
        self.stage1 = _Fir(_lowpass(96, 6000.0, RATE), 10)
        self.stage2 = _Fir(_lowpass(121, 2900.0, 24_000), 2)
        self.phase_avg = _Boxcar(self.PHASE_WIN)
        self.last_angle = 0.0
        self.phase_delay = _Delay(self.PHASE_WIN // 2)
        half = 5
        self.match = _Fir(np.r_[np.ones(half), -np.ones(half)][::-1], dtype=np.float64)
        self.m = 0                  # baseband sample count after the matched filter
        self.clock = np.exp(-2j * np.pi * self.SPB_DEN * np.arange(self.SPB_NUM) / self.SPB_NUM)
        self.timing_avg = _Boxcar(self.TIMING_WIN)
        self.y_delay = _Delay(self.TIMING_WIN // 2, np.float64)
        self.last_v = 0.0
        self.last_y = 0.0
        self.last_e = 0

    def __call__(self, disc: np.ndarray) -> list[int]:
        x = np.asarray(disc, dtype=np.float64)
        z = x * self.mixer[(self.n + np.arange(len(x))) % 80]
        self.n = (self.n + len(x)) % 80
        z = self.stage2(self.stage1(z))
        if not len(z):
            return []
        # Carrier phase: squaring removes the data; the centred average follows any drift.
        sq = self.phase_avg(z * z)
        zd = self.phase_delay(z)
        # The angle is unwrapped before it is halved, so a drifting carrier (the receiver's
        # clock a little off) does not flip the data each time the doubled phase wraps. The
        # halving still leaves a 180 degree ambiguity, which the differential code makes
        # harmless.
        ang = np.unwrap(np.r_[self.last_angle, np.angle(sq)])[1:]
        self.last_angle = float(ang[-1] % (4 * np.pi))
        real = (zd * np.exp(-0.5j * ang)).real
        y = self.match(real)
        idx = (self.m + np.arange(len(y))) % self.SPB_NUM
        self.m = (self.m + len(y)) % self.SPB_NUM
        theta = np.angle(self.timing_avg(y * y * self.clock[idx]))
        yd = self.y_delay(y)
        # u is the bit clock's phase in bits: whole numbers fall on the middle of a bit.
        u = idx * (self.SPB_DEN / self.SPB_NUM) + theta / (2 * np.pi)
        v = u - np.floor(u)
        vv = np.r_[self.last_v, v]
        yy = np.r_[self.last_y, yd]
        self.last_v, self.last_y = float(v[-1]), float(yd[-1])
        cross = np.nonzero(vv[1:] < vv[:-1] - 0.5)[0]
        bits = []
        step = self.SPB_DEN / self.SPB_NUM
        for k in cross:
            # The crossing lies between yy[k] and yy[k+1]; frac is how far past yy[k].
            frac = 1.0 - min(1.0, vv[k + 1] / step)
            val = yy[k] + (yy[k + 1] - yy[k]) * frac
            e = 1 if val > 0 else 0
            bits.append(e ^ self.last_e)
            self.last_e = e
        return bits


# ---- the decoder -------------------------------------------------------------------------
class Decoder:
    """FM discriminator samples in, what the station's RDS says out."""

    LOSE_AFTER = 20             # blocks in a row that fail before the step is lost

    def __init__(self, rate: int = RATE, rbds: bool = True, freq_mhz: float | None = None):
        self.demod = _Demod(rate)
        self.rbds = rbds
        self.freq_mhz = freq_mhz
        self.reset()

    def reset(self) -> None:
        self.word = 0
        self.nbits = 0
        self.synced = False
        self.confirmed = 0          # clean blocks since sync (2 needed before trusting it)
        self.hits: list[tuple[int, int]] = []
        self.pos = 0
        self.count = 0
        self.bad_run = 0
        self.group: list = [None] * 4
        self.c_prime = False
        self.pi: int | None = None
        self.pty: int | None = None
        self.tp = False
        self.ta = False
        self.music = True
        self.af: list[float] = []
        self._ps = [" "] * 8
        self._ps_got = 0
        self.ps = ""
        self._rt = [" "] * 64
        self._rt_got = 0
        self._rt_flag: int | None = None
        self._rt_len = 64
        self.radiotext = ""
        self.clock: _dt.datetime | None = None
        self.groups = 0
        self.errors = 0

    # -- what it says
    @property
    def callsign(self) -> str:
        return callsign(self.pi) if (self.pi is not None and self.rbds) else ""

    @property
    def pty_name(self) -> str:
        if self.pty is None:
            return ""
        return (PTY_RBDS if self.rbds else PTY_RDS)[self.pty]

    @property
    def partial_radiotext(self) -> str:
        """The RadioText as far as it has come in, unfinished segments as spaces."""
        text = "".join(self._rt)
        return text.split("\r")[0].rstrip()

    def summary(self) -> str:
        if self.pi is None:
            return "No RDS"
        parts = [self.callsign or f"PI {self.pi:04X}"]
        if self.freq_mhz:
            parts.append(f"{self.freq_mhz:.1f}")
        line = " ".join(parts)
        if self.ps:
            line += f'  "{self.ps}"'
        if self.pty:
            line += f" - {self.pty_name}"
        if self.radiotext.strip():
            line += f" - {self.radiotext.strip()}"
        return line

    # -- input
    def feed(self, disc: np.ndarray) -> list[Event]:
        events: list[Event] = []
        for bit in self.demod(disc):
            self._bit(bit, events)
        return events

    def flush(self) -> list[Event]:
        """Push the last bits through the filters (about 0.2 s of zeros)."""
        return self.feed(np.zeros(RATE // 5))

    # -- blocks
    def _bit(self, bit: int, events: list[Event]) -> None:
        self.word = ((self.word << 1) | bit) & 0x3FFFFFF
        self.nbits += 1
        if not self.synced:
            if self.nbits < 26:
                return
            name = _BY_SYNDROME.get(_syndrome(self.word))
            if name is None:
                return
            here = _POSITION[name]
            for at, was in self.hits:
                gap = self.nbits - at
                if gap % 26 == 0 and 0 < gap // 26 <= 6 and (was + gap // 26) % 4 == here:
                    self.synced = True
                    self.confirmed = 0
                    self.pos = (here + 1) % 4
                    self.count = 0
                    self.bad_run = 0
                    self.group = [None] * 4
                    self.hits = []
                    return
            self.hits = [(a, w) for a, w in self.hits if self.nbits - a <= 156] + [(self.nbits, here)]
            return
        self.count += 1
        if self.count < 26:
            return
        self.count = 0
        pos = self.pos
        self.pos = (pos + 1) % 4
        data, name = self._block(self.word, pos)
        if data is None:
            self.errors += 1
            self.bad_run += 1
            if self.confirmed < 2 or self.bad_run >= self.LOSE_AFTER:
                was = self.confirmed >= 2
                self.synced = False
                self.hits = []
                if was:
                    events.append(Event("lost", None))
        else:
            self.bad_run = 0
            if self.confirmed < 2:
                self.confirmed += 1
                if self.confirmed == 2:
                    events.append(Event("sync", None))
            if pos == 2:
                self.c_prime = name == "C'"
            self.group[pos] = data
        if pos == 3:
            group, self.group = self.group, [None] * 4
            if self.confirmed >= 2 and any(g is not None for g in group):
                self._group(group, events)

    def _block(self, word: int, pos: int) -> tuple[int | None, str]:
        syn = _syndrome(word)
        for name in _EXPECTED[pos]:
            if syn == OFFSETS[name]:
                return word >> 10, name
        if self.confirmed >= 2:
            for name in _EXPECTED[pos]:
                err = _CORRECT.get(syn ^ OFFSETS[name])
                if err is not None:
                    return (word ^ err) >> 10, name
        return None, ""

    # -- groups
    def _group(self, g: list, events: list[Event]) -> None:
        a, b, c, d = g
        pi = a if a is not None else (c if (c is not None and self.c_prime) else None)
        if pi is not None and pi != self.pi:
            self.pi = pi
            events.append(Event("pi", pi))
        if b is None:
            return
        self.groups += 1
        events.append(Event("group", (a, b, c, d)))
        gtype, version = b >> 12, b >> 11 & 1
        tp = bool(b >> 10 & 1)
        pty = b >> 5 & 0x1F
        if pty != self.pty:
            self.pty = pty
            events.append(Event("pty", pty))
        if gtype == 0:
            ta = bool(b >> 4 & 1)
            if (ta, tp) != (self.ta, self.tp):
                self.ta, self.tp = ta, tp
                events.append(Event("flags", {"ta": ta, "tp": tp}))
            self.music = bool(b >> 3 & 1)
            if version == 0 and c is not None:
                self._af(c, events)
            if d is not None:
                seg = b & 3
                self._ps[2 * seg] = _char(d >> 8) or " "
                self._ps[2 * seg + 1] = _char(d & 0xFF) or " "
                self._ps_got |= 1 << seg
                if self._ps_got == 0xF:
                    self._ps_got = 0
                    ps = "".join(self._ps)
                    if ps != self.ps:
                        self.ps = ps
                        events.append(Event("ps", ps))
        elif gtype == 2:
            flag, seg = b >> 4 & 1, b & 0xF
            size = 4 if version == 0 else 2
            if flag != self._rt_flag or self._rt_len != 16 * size:
                # A changed A/B flag means a new text: clear what was there.
                self._rt = [" "] * (16 * size)
                self._rt_got = 0
                self._rt_flag = flag
                self._rt_len = 16 * size
            if version == 0 and c is not None and d is not None:
                codes = (c >> 8, c & 0xFF, d >> 8, d & 0xFF)
            elif version == 1 and d is not None:
                codes = (d >> 8, d & 0xFF)
            else:
                return
            for i, code in enumerate(codes):
                self._rt[seg * size + i] = "\r" if code == 0x0D else (_char(code) or " ")
            self._rt_got |= 1 << seg
            text = "".join(self._rt)
            end = text.find("\r")
            need = (end // size + 1) if end >= 0 else 16
            if self._rt_got & ((1 << need) - 1) == (1 << need) - 1:
                text = (text[:end] if end >= 0 else text).rstrip()
                if text != self.radiotext:
                    self.radiotext = text
                    events.append(Event("radiotext", text))
        elif gtype == 4 and version == 0 and c is not None and d is not None:
            mjd = (b & 3) << 15 | c >> 1
            hour = (c & 1) << 4 | d >> 12
            minute = d >> 6 & 0x3F
            sign = -1 if d >> 5 & 1 else 1
            halves = d & 0x1F
            if mjd < 15079 or hour > 23 or minute > 59 or halves > 24:
                return
            utc = _dt.datetime.combine(mjd_date(mjd), _dt.time(hour, minute), _dt.timezone.utc)
            zone = _dt.timezone(_dt.timedelta(minutes=30 * halves * sign))
            local = utc.astimezone(zone)
            self.clock = local
            events.append(Event("clock", local))

    def _af(self, c: int, events: list[Event]) -> None:
        changed = False
        for code in (c >> 8, c & 0xFF):
            if 1 <= code <= 204:
                mhz = round(87.5 + code / 10, 1)
                if mhz not in self.af:
                    self.af.append(mhz)
                    changed = True
        if changed:
            self.af.sort()
            events.append(Event("af", list(self.af)))
