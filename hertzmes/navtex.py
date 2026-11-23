"""NAVTEX: the marine safety broadcasts on 518, 490 and 4209.5 kHz.

Coast stations take turns, ten minutes each in a four-hour cycle, sending navigational and
weather warnings, forecasts, ice reports and search-and-rescue notices as plain text.
This module reads them out of the audio of a receiver in USB (tuned so the two tones fall
somewhere between 500 and 2500 Hz: the decoder finds them itself) at 12 kHz, and also
makes the signal, for the tests.

The signal, SITOR-B (also called collective FEC, ITU-R M.476 / M.625):

  * FSK at 100 bits a second with the two tones 170 Hz apart. The mark (a 1 below) is the
    lower frequency (517.915 kHz on 518 kHz), so in USB it is the lower audio tone. The
    decoder does not rely on that: an upside-down signal makes every character invalid,
    so it simply tries both ways.
  * Characters are seven bits of the CCIR 476 code, sent most-significant bit first as
    the code table writes them. Every valid one has exactly four marks, which is the only
    error check there is: a character that does not is known to be wrong.
  * Each character is sent twice, the second copy (RX) five character places after the
    first (DX), the places in between taken by other characters' copies: A.B.CADBEC.D.E.
    If one copy is bad the other is used; if both are, the character is lost (an `*`
    here, the way receivers print it).
  * Before a message the station sends phasing signals for at least ten seconds, idle
    (idle alpha and RQ in turn) for at least ten seconds, so a receiver can find where the
    characters begin. This decoder finds the character boundaries by counting valid
    characters at each of the seven possible offsets, and the DX / RX places by noticing
    which characters come back five places later, or which places leave the phasing first
    (the DX ones, since the RX copies lag), holding the first characters until it knows.
    So it does not depend on which phasing signal goes in which place, and it can join a
    broadcast after the phasing.
  * The text is in the teleprinter's two shifts: letters, and figures (digits and
    punctuation), with a shift character between.

A message is framed "ZCZC B1B2B3B4", the text, "NNNN". B1 is the station's letter in its
area, B2 the subject (A navigational warning, B weather warning, D search and rescue, E
forecast and so on: SUBJECTS below), B3B4 a serial number; serial 00 means the receiver
must print it whatever its settings say.

Where the facts came from: the CCIR 476 table and the NAVTEX framing and subject list from
Wikipedia's "CCIR 476" and "NAVTEX" articles. Which of the two phasing signals goes in
which place (encode() puts alpha in DX, RQ in RX) is from memory of M.476 and has not been
checked against the standard; the decoder does not use it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from .dsp import FS

BAUD = 100.0
SHIFT = 170.0
SPB = int(FS / BAUD)            # 120 samples a bit
LOW, HIGH = 500.0, 2500.0       # where the tones may be

# CCIR 476, as on Wikipedia: hex with the first bit sent as the most significant, 1 = mark.
LETTERS = {
    0x47: "A", 0x72: "B", 0x1D: "C", 0x53: "D", 0x56: "E", 0x1B: "F", 0x35: "G", 0x69: "H",
    0x4D: "I", 0x17: "J", 0x1E: "K", 0x65: "L", 0x39: "M", 0x59: "N", 0x71: "O", 0x2D: "P",
    0x2E: "Q", 0x55: "R", 0x4B: "S", 0x74: "T", 0x4E: "U", 0x3C: "V", 0x27: "W", 0x3A: "X",
    0x2B: "Y", 0x63: "Z",
}
FIGURES = {
    0x47: "-", 0x72: "?", 0x1D: ":", 0x53: "$", 0x56: "3", 0x1B: "!", 0x35: "&", 0x69: "#",
    0x4D: "8", 0x17: "'", 0x1E: "(", 0x65: ")", 0x39: ".", 0x59: ",", 0x71: "9", 0x2D: "0",
    0x2E: "1", 0x55: "4", 0x4B: "'", 0x74: "5", 0x4E: "7", 0x3C: "=", 0x27: "2", 0x3A: "/",
    0x2B: "6", 0x63: "+",
}
# The figures shift of D (WHO ARE YOU), J (bell) and H are not printable; they are given
# the US teleprinter's $ ' # here, and S the apostrophe as in ITA2.
CR, LF, LTRS, FIGS, SPACE = 0x78, 0x6C, 0x5A, 0x36, 0x5C
ALPHA, BETA, RQ, BLANK = 0x0F, 0x33, 0x66, 0x6A
VALID = frozenset(LETTERS) | {CR, LF, LTRS, FIGS, SPACE, ALPHA, BETA, RQ, BLANK}
_PHASING = frozenset((ALPHA, BETA, RQ))
_ENCODE_LTRS = {v: k for k, v in LETTERS.items()}
_ENCODE_FIGS = {}
for _code, _ch in FIGURES.items():
    _ENCODE_FIGS.setdefault(_ch, _code)

SUBJECTS = {
    "A": "Navigational warning", "B": "Meteorological warning", "C": "Ice report",
    "D": "Search and rescue information", "E": "Meteorological forecast",
    "F": "Pilot service message", "G": "AIS message", "H": "LORAN message",
    "I": "Not used", "J": "Satellite navigation message",
    "K": "Other electronic navigation aid message", "L": "Navigational warning (additional)",
    "T": "Test transmission", "V": "Notice to fishermen", "W": "Environmental",
    "X": "Special service", "Y": "Special service", "Z": "No message on hand",
}
MUST_PRINT = frozenset("ABDL")  # subjects a receiver may not be set to reject

_HEADER = re.compile(r"ZCZC ([A-Z])([A-Z])(\d\d)")


def subject_name(letter: str) -> str:
    return SUBJECTS.get(letter, "Reserved subject")


@dataclass
class Message:
    station: str                # B1, the station's letter
    subject: str                # B2
    serial: int                 # B3B4
    text: str
    errors: int = 0             # characters lost (both copies bad) in the message
    complete: bool = True       # False if the signal went before NNNN

    @property
    def subject_name(self) -> str:
        return subject_name(self.subject)

    @property
    def ident(self) -> str:
        return f"{self.station}{self.subject}{self.serial:02d}"

    def summary(self) -> str:
        first = next((ln.strip() for ln in self.text.splitlines() if ln.strip()), "")
        state = "" if self.complete else ", incomplete"
        errs = f", {self.errors} lost characters" if self.errors else ""
        return f"NAVTEX {self.ident} station {self.station}: {self.subject_name}{state}{errs}. {first}"


# ---- making the signal ---------------------------------------------------------------------
def characters(text: str) -> list[int]:
    """Plain text as CCIR 476 codes, with the shifts it needs; a new line is CR LF."""
    out = [LTRS]
    figs = False
    for ch in text.upper().replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\n":
            out += [CR, LF]
        elif ch == " ":
            out.append(SPACE)
        elif ch in _ENCODE_LTRS:
            if figs:
                out.append(LTRS)
                figs = False
            out.append(_ENCODE_LTRS[ch])
        elif ch in _ENCODE_FIGS:
            if not figs:
                out.append(FIGS)
                figs = True
            out.append(_ENCODE_FIGS[ch])
    return out


def frame(text: str, station: str = "A", subject: str = "E", serial: int = 1) -> str:
    """A message as a station sends it: ZCZC header, the text, NNNN."""
    return f"ZCZC {station}{subject}{serial:02d}\n{text.rstrip()}\nNNNN\n\n"


def slots(codes: list[int], phasing: int = 143, end: int = 29) -> list[int]:
    """The characters in the order sent: DX and RX places in turn, the RX copy five places on.

    `phasing` and `end` count DX places (each 0.14 s with its RX place): 143 is the ten
    seconds the standard asks for, 29 the two seconds of idle alpha at the end."""
    dx = [ALPHA] * phasing + list(codes) + [ALPHA] * end
    rx_of = [RQ] * phasing + list(codes) + [ALPHA] * end
    out = []
    for j, ch in enumerate(dx):
        out.append(ch)
        out.append(rx_of[j - 2] if j >= 2 else RQ)
    return out


def modulate(codes: list[int], center: float = 1000.0, shift: float = SHIFT, rate: int = FS,
             reverse: bool = False, ppm: float = 0.0, lead_s: float = 0.5,
             amplitude: float = 0.5) -> np.ndarray:
    """Seven-bit codes, in the order sent, as continuous-phase FSK audio."""
    bits = np.array([c >> (6 - i) & 1 for c in codes for i in range(7)], dtype=np.int8)
    baud = BAUD * (1 + ppm * 1e-6)
    lead = int(lead_s * rate)
    n = int(len(bits) / baud * rate)
    k = np.minimum((np.arange(n) * baud / rate).astype(np.int64), len(bits) - 1)
    mark = -1.0 if not reverse else 1.0
    freq = center + np.where(bits[k] == 1, mark, -mark) * shift / 2
    phase = 2 * np.pi * np.cumsum(freq) / rate
    tone = amplitude * np.sin(phase)
    return np.concatenate((np.zeros(lead), tone, np.zeros(lead))).astype(np.float32)


def encode(text: str, station: str | None = "A", subject: str = "E", serial: int = 1,
           phasing_s: float = 10.0, end_s: float = 2.0, **kw) -> np.ndarray:
    """A whole NAVTEX transmission as audio: phasing, the framed message, the idle end.

    With `station` None the text is sent as it is, without the ZCZC / NNNN framing. The
    other keywords go to modulate() (center, shift, reverse, ppm, lead_s, amplitude)."""
    body = frame(text, station, subject, serial) if station else text
    seq = slots(characters(body), phasing=round(phasing_s / 0.14), end=round(end_s / 0.14))
    return modulate(seq, **kw)


# ---- the receiver ----------------------------------------------------------------------------
def _popcount7(v: int) -> int:
    return bin(v).count("1")


class _Tones:
    """Finds the two tones: the pair 170 Hz apart with the most power, averaged over time."""

    NFFT = 8192

    def __init__(self):
        self.spec: np.ndarray | None = None
        self.freqs = np.fft.rfftfreq(self.NFFT, 1 / FS)
        self.lag = int(round(SHIFT / (FS / self.NFFT)))
        lo = np.searchsorted(self.freqs, LOW)
        hi = np.searchsorted(self.freqs, HIGH - SHIFT)
        self.range = slice(lo, hi)

    def update(self, chunk: np.ndarray) -> tuple[float, float] | None:
        """Takes a chunk of audio; says (centre Hz, strength) of the best pair so far."""
        win = np.hanning(len(chunk))
        p = np.abs(np.fft.rfft(chunk * win, self.NFFT)) ** 2
        self.spec = p if self.spec is None else 0.6 * self.spec + 0.4 * p
        s = self.spec
        score = s[:-self.lag] + s[self.lag:]
        part = score[self.range]
        i = int(np.argmax(part))
        floor = float(np.median(part)) + 1e-20
        lo = self.range.start + i
        return float(self.freqs[lo]) + SHIFT / 2, float(part[i] / floor)


class Decoder:
    """Receiver audio at 12 kHz in, NAVTEX messages out."""

    CHUNK = 6000                # half a second: the step of the tone search
    SUM = 12                    # samples summed before the bit filter (10 a bit remain)
    TIMING_WIN = 401            # bit timing averaged over 40 bits
    LOCK = 15.0                 # character score (of 20) needed to start
    UNLOCK = 8.0                # and below which it is given up

    def __init__(self):
        self.tones = _Tones()
        self.pending = np.zeros(0, np.float32)
        self.n = 0                  # samples taken so far (whole chunks)
        self.center: float | None = None
        self.text_out: list[str] = []
        self._new_tones(None)
        self._reset_chars()
        self.messages: list[Message] = []
        self._msg: dict | None = None
        self.stream = ""            # text since the last message began or ended, for framing

    # -- the tones and the bits
    def _new_tones(self, center: float | None) -> None:
        self.center = center
        self.hist = np.zeros((2, 9), np.complex128)
        self.k = 0                  # count of bit-filter outputs (10 to a bit)
        self.t_hist = np.zeros(self.TIMING_WIN - 1, np.complex128)
        self.d_hist = np.zeros(self.TIMING_WIN // 2)
        self.last_v = 0.0
        self.last_d = 0.0

    def _bits(self, chunk: np.ndarray) -> list[int]:
        t = (self.n + np.arange(len(chunk))) / FS
        out = []
        for row, f in enumerate((self.center - SHIFT / 2, self.center + SHIFT / 2)):
            z = chunk * np.exp(-2j * np.pi * f * t)
            parts = z.reshape(-1, self.SUM).sum(axis=1)
            buf = np.concatenate((self.hist[row], parts))
            self.hist[row] = buf[-9:]
            c = np.cumsum(buf)
            out.append(np.abs(c[9:] - np.r_[0, c[:-10]]) ** 2)
        em, es = out
        d = (em - es) / (em + es + 1e-30)           # +1 all mark (low tone), -1 all space
        # Bit timing: the square of d is largest in the middle of each bit (the window then
        # holds one bit only), so its component at the bit rate says where the middles are.
        idx = (self.k + np.arange(len(d))) % 10
        self.k = (self.k + len(d)) % 10
        rot = np.exp(-2j * np.pi * idx / 10)
        buf = np.concatenate((self.t_hist, d * d * rot))
        self.t_hist = buf[len(buf) - (self.TIMING_WIN - 1):]
        c = np.cumsum(buf)
        theta = np.angle(c[self.TIMING_WIN - 1:] - np.r_[0, c[:len(c) - self.TIMING_WIN]])
        dbuf = np.concatenate((self.d_hist, d))
        self.d_hist = dbuf[len(d):]
        dd = dbuf[:len(d)]
        v = idx / 10 + theta / (2 * np.pi)
        v -= np.floor(v)
        vv = np.r_[self.last_v, v]
        yy = np.r_[self.last_d, dd]
        self.last_v, self.last_d = float(v[-1]), float(dd[-1])
        cross = np.nonzero(vv[1:] < vv[:-1] - 0.5)[0]
        bits = []
        for j in cross:
            frac = 1.0 - min(1.0, vv[j + 1] / 0.1)
            bits.append(1 if yy[j] + (yy[j + 1] - yy[j]) * frac > 0 else 0)
        return bits

    # -- input
    def feed(self, audio: np.ndarray) -> list[Message]:
        self.pending = np.concatenate((self.pending, np.asarray(audio, np.float32)))
        found: list[Message] = []
        while len(self.pending) >= self.CHUNK:
            chunk = self.pending[:self.CHUNK].astype(np.float64)
            self.pending = self.pending[self.CHUNK:]
            center, strength = self.tones.update(chunk)
            if not self.locked and strength > 8.0 and (
                    self.center is None or abs(center - self.center) > 4.0):
                self._new_tones(center)
            if self.center is not None:
                for bit in self._bits(chunk):
                    self._bit(bit, found)
            self.n += self.CHUNK
        return found

    def flush(self) -> list[Message]:
        """Push what is still in the filters through, and close a message cut short."""
        found = self.feed(np.zeros(self.CHUNK * 2 - len(self.pending) % self.CHUNK, np.float32))
        self._finish(found, complete=False)
        return found

    # -- characters
    def _reset_chars(self) -> None:
        self.w7 = 0
        self.nbits = 0
        self.score = np.zeros((2, 7))   # valid characters (decayed) by polarity and offset
        self.locked = False
        self.align = 0
        self.invert = 0
        self.chars: list[int] = []
        self.par = [0.0, 0.0]           # evidence that RX places are the even or odd ones
        self.rx: int | None = None      # which they are taken to be
        self.figs = False

    def _bit(self, bit: int, found: list[Message]) -> None:
        self.w7 = ((self.w7 << 1) | bit) & 0x7F
        self.nbits += 1
        a = self.nbits % 7
        pc = _popcount7(self.w7)
        self.score[:, a] *= 0.95
        if self.nbits >= 7:
            self.score[0, a] += pc == 4
            self.score[1, a] += pc == 3
        if not self.locked:
            p, best = divmod(int(np.argmax(self.score)), 7)
            if self.score[p, best] >= self.LOCK and best == a:
                self.locked, self.invert, self.align = True, p, best
                self.chars = []
                self.par = [0.0, 0.0]
                self.rx = None
            else:
                return
        if a != self.align:
            return
        if self.score[self.invert, a] < self.UNLOCK:
            self._finish(found, complete=False)
            self.locked = False
            return
        code = self.w7 ^ (0x7F if self.invert else 0)
        self._place(code if code in VALID else None, found)

    def _place(self, code: int | None, found: list[Message]) -> None:
        s = len(self.chars)
        self.chars.append(code)
        if len(self.chars) > 64:
            del self.chars[:32]
            s -= 32
        if s < 5:
            return
        before = self.chars[s - 5]
        p = s % 2
        self.par[0] *= 0.995
        self.par[1] *= 0.995
        if code is not None and code == before and code not in _PHASING:
            self.par[p] += 1.0                  # a repeat: this is an RX place
        if s >= 8 and self.chars[s - 4] in VALID and self.chars[s - 4] not in _PHASING and all(
                self.chars[i] in _PHASING for i in (s - 8, s - 6, s - 3, s - 1)):
            # The end of the phasing: the text starts in the DX places while the RX places
            # are still a few places behind with their phasing signal.
            self.par[1 - p] += 2.0
        if self.rx is None:
            # Nothing is printed until two repeats have shown which places are which; then
            # what is still held (up to 64 places, the header with room to spare) is.
            if max(self.par) < 2.0:
                return
            self.rx = 0 if self.par[0] >= self.par[1] else 1
            for r in range(5 + (self.rx - 5) % 2, s + 1, 2):
                self._pair(self.chars[r - 5], self.chars[r], found)
            return
        # Text repeats itself five places on now and then by chance, so the choice, once
        # made, changes only on much stronger evidence (a slipped character, say).
        if self.par[1 - self.rx] > 2 * self.par[self.rx] + 2:
            self.rx = 1 - self.rx
        if p == self.rx:
            self._pair(before, code, found)

    def _pair(self, dx: int | None, rx: int | None, found: list[Message]) -> None:
        """A character from its two copies: the first if it is valid, else the second."""
        self._char(dx if dx is not None else rx, found)

    def _char(self, code: int | None, found: list[Message]) -> None:
        if code is None:
            self._print("*", found, error=True)
        elif code == LTRS:
            self.figs = False
        elif code == FIGS:
            self.figs = True
        elif code == SPACE:
            self._print(" ", found)
        elif code == LF:
            self._print("\n", found)
        elif code in (CR, ALPHA, BETA, RQ, BLANK):
            return
        else:
            self._print((FIGURES if self.figs else LETTERS)[code], found)

    # -- text and messages
    def _print(self, ch: str, found: list[Message], error: bool = False) -> None:
        self.text_out.append(ch)
        if len(self.text_out) > 20_000:
            del self.text_out[:10_000]
        self.stream += ch
        if self._msg is not None:
            self._msg["errors"] += error
            if self.stream.endswith("NNNN"):
                self._finish(found, complete=True)
            elif len(self.stream) > 20_000:
                self._finish(found, complete=False)
            return
        m = _HEADER.search(self.stream[-12:])
        if m:
            self._msg = {"station": m.group(1), "subject": m.group(2),
                         "serial": int(m.group(3)), "errors": 0}
            self.stream = ""
        elif len(self.stream) > 200:
            self.stream = self.stream[-20:]

    def _finish(self, found: list[Message], complete: bool) -> None:
        if self._msg is None:
            return
        text = self.stream[:-4] if complete else self.stream
        msg = Message(self._msg["station"], self._msg["subject"], self._msg["serial"],
                      text.strip("\r\n "), self._msg["errors"], complete)
        self._msg = None
        self.stream = ""
        self.messages.append(msg)
        found.append(msg)

    @property
    def text(self) -> str:
        """Everything printed so far (the last 10 000 to 20 000 characters)."""
        return "".join(self.text_out)

    def partial(self) -> str:
        """The message being received now, as far as it has come; '' between messages."""
        return self.stream.strip("\r\n ") if self._msg is not None else ""
