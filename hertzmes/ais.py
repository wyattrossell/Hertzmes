"""AIS: the position reports ships send to each other on VHF.

Every ship of any size, many small craft, shore stations and a good many buoys send short
data bursts on 161.975 and 162.025 MHz saying who they are, where they are and where they
are going. This module turns what an FM receiver hears on one of those channels into the
reports, and the reports into plain fields. It only listens. It also makes the signal, for
the tests.

What comes in is the FM discriminator's output (the frequency the receiver sees, sample by
sample) at 48 000 samples a second. AIS is GMSK at 9600 bits a second, so a bit is five
samples of that: high for one frequency, low for the other, rounded off by a Gaussian
filter. On top of that the layers go like this:

  * NRZI: a 0 is sent as a change of level, a 1 as no change. Only changes matter, so it
    reads the same whichever way up the discriminator is.
  * HDLC framing: 24 training bits (0101...; after NRZI that is two bits high, two low), the
    flag 01111110, the message, a 16-bit check, the flag again. Between the flags a 0 is
    stuffed in after every five 1s, so that only a flag ever has six.
  * Bit order. The standard numbers a message's bits from the first bit of its first field,
    every field most-significant bit first, and that string cut into bytes is the `payload`
    here (it is also what the six-bit letters of an !AIVDM sentence spell out). On the air
    each of those bytes goes out LEAST-significant bit first. So the receiver fills each
    byte from its low bit upwards as the bits arrive, and has the payload back.
  * The check is the HDLC / X.25 frame check: CRC-16, polynomial x^16 + x^12 + x^5 + 1,
    register preset to ones, result inverted. It is worked over the bits in the order they
    are sent, which with bytes going low bit first is the usual "reflected" form (0x8408)
    over the payload bytes; its low byte is sent first, each byte low bit first like the rest.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

RATE = 48_000                   # samples a second wanted from the receiver
BAUD = 9600
SPB = RATE // BAUD              # five samples to a bit
DEVIATION = 2400.0              # Hz: what +1 and -1 from modulate() stand for
TRAINING = 24                   # bits of 0101... before the flag
FLAG = (0, 1, 1, 1, 1, 1, 1, 0)
MIN_BYTES = 9                   # the shortest message there is (72 bits)
MAX_BITS = 1008 + 16            # the longest: five slots, and the check


# ---- the frame ---------------------------------------------------------------------------
def _fcs_table() -> list[int]:
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
        table.append(crc)
    return table


_FCS = _fcs_table()


def fcs(data: bytes) -> int:
    """The 16-bit frame check of a payload. Its low byte is sent first."""
    crc = 0xFFFF
    for byte in data:
        crc = (crc >> 8) ^ _FCS[(crc ^ byte) & 0xFF]
    return crc ^ 0xFFFF


def frame_bits(payload: bytes) -> np.ndarray:
    """The bits of one transmission before NRZI: training, flag, the payload and its check
    (each byte low bit first, a 0 stuffed after five 1s), flag."""
    check = fcs(payload)
    body = np.unpackbits(np.frombuffer(bytes(payload) + bytes([check & 0xFF, check >> 8]), dtype=np.uint8),
                         bitorder="little")
    bits = [i % 2 for i in range(TRAINING)] + list(FLAG)
    ones = 0
    for bit in body.tolist():
        bits.append(bit)
        ones = ones + 1 if bit else 0
        if ones == 5:
            bits.append(0)
            ones = 0
    return np.array(bits + list(FLAG), dtype=np.uint8)


def _nrzi(bits: np.ndarray) -> np.ndarray:
    """+1 / -1 for each bit: the level changes at every 0."""
    return np.where(np.cumsum(np.asarray(bits) == 0) % 2 == 1, -1.0, 1.0)


def _gauss(bt: float, reach: int) -> np.ndarray:
    """A Gaussian low-pass whose 3 dB bandwidth is `bt` times the bit rate, `reach` samples
    either side of its middle, unity gain at DC."""
    sigma = np.sqrt(np.log(2)) / (2 * np.pi * bt) * SPB
    h = np.exp(-0.5 * (np.arange(-reach, reach + 1) / sigma) ** 2)
    return h / h.sum()


_TX = _gauss(0.4, 2 * SPB)      # the transmitter's filter (the standard's BT of 0.4)
_RX = _gauss(0.5, 4)            # ours, to keep noise down


def modulate(payload: bytes, lead: int = 8, tail: int = 24) -> np.ndarray:
    """What a receiver's discriminator gives for one transmission of `payload`: +1 and -1 for
    the two frequencies (DEVIATION either side of the channel), 0 for the bare carrier during
    `lead` bits before and `tail` bits after. With the defaults it is about one slot long."""
    levels = np.repeat(_nrzi(frame_bits(payload)), SPB)
    x = np.concatenate([np.zeros(lead * SPB), levels, np.zeros(tail * SPB)])
    return np.convolve(x, _TX, "same").astype(np.float32)


# ---- hearing it --------------------------------------------------------------------------
CHUNK = 2400                    # samples are worked through in pieces of this size (50 ms), counted
                                # from the first sample, so the result cannot depend on the caller's
TBITS = 24                      # a transmission is found by the end of its training and its flag
TLEN = TBITS * SPB
NEAR = 5 * SPB                  # the best match within this many samples is the one taken
LIKE = 0.7                      # how like that pattern the signal must be (1 = exactly)
LOOP = 0.15                     # how much of a measured timing error is taken out at each change


def _templates() -> list[tuple[np.ndarray, float, float]]:
    """The last 16 training bits and the flag as they arrive, for a training sequence that
    begins with a 0 and for one that begins with a 1 (the standard's wording allows either,
    and the two are a bit apart, which no single pattern would match). For each: the shape
    with its mean taken off and scaled to unit energy, that scale, and the mean."""
    out = []
    for first in (0, 1):
        level = _nrzi([(first + i) % 2 for i in range(TRAINING)] + list(FLAG))
        x = np.concatenate([np.repeat(level, SPB), np.zeros(2 * SPB)])      # what comes next is not known
        y = np.convolve(np.convolve(x, _TX, "same"), _RX, "same")[(TRAINING + 8 - TBITS) * SPB:][:TLEN]
        mean = float(y.mean())
        norm = float(np.sqrt(((y - mean) ** 2).sum()))
        out.append(((y - mean) / norm, norm, mean))
    return out


_TEMPLATES = _templates()


class _Frame:
    """The transmission being read."""

    def __init__(self, start: int, c: float, dc: float, scale: float, high: bool):
        self.start = start          # where its pattern was found
        self.c = c                  # the middle of the next bit
        self.dc = dc                # the level halfway between the two frequencies
        self.scale = scale          # 1 / the distance from there to either
        self.high = high            # the level of the bit before
        self.ones = 0               # 1s in a row so far
        self.bits: list[int] = []


class Demodulator:
    """Finds the transmissions in a stream of discriminator samples. feed() takes blocks of
    any size and returns the payload of every frame whose check is right. The scale of the
    samples, a steady offset (a receiver a little off the channel) and which way up they are
    do not matter; the bit clock is followed through each frame."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self._pend = np.zeros(0)                # samples that are not a whole chunk yet
        self._hist = np.zeros(len(_RX) - 1)
        self._y = np.zeros(0)                   # filtered samples ...
        self._nc = np.zeros(0)                  # ... and how like the pattern the TLEN after each are
        self._base = 0                          # which sample of the stream those arrays begin at
        self._pos = 0                           # no transmission begins before this
        self._frame: _Frame | None = None

    def feed(self, disc: np.ndarray) -> list[bytes]:
        out: list[bytes] = []
        buf = np.concatenate([self._pend, np.asarray(disc, dtype=np.float64).ravel()])
        whole = len(buf) - len(buf) % CHUNK
        for i in range(0, whole, CHUNK):
            self._chunk(buf[i:i + CHUNK], out)
        self._pend = buf[whole:]
        return out

    def flush(self) -> list[bytes]:
        """The samples have ended (a recording, say): finish with what is still held back."""
        return self.feed(np.zeros(3 * CHUNK - len(self._pend)))

    def _chunk(self, x: np.ndarray, out: list[bytes]) -> None:
        x = np.concatenate([self._hist, x])
        self._hist = x[-(len(_RX) - 1):]
        self._y = np.concatenate([self._y, np.convolve(x, _RX, "valid")])
        seg = self._y[len(self._nc):]
        if len(seg) >= TLEN:
            seg = seg - seg.mean()              # a large offset would cost the sums their precision
            s1 = np.cumsum(np.concatenate([[0.0], seg]))
            s2 = np.cumsum(np.concatenate([[0.0], seg * seg]))
            spread = (s2[TLEN:] - s2[:-TLEN]) - (s1[TLEN:] - s1[:-TLEN]) ** 2 / TLEN
            there = spread > 1e-10 * s2[-1]     # under that it is a steady level, and rounding error
            like = np.maximum(*(np.abs(np.correlate(seg, t[0], "valid")) for t in _TEMPLATES))
            like = like / np.sqrt(np.where(there, spread, 1.0))
            self._nc = np.concatenate([self._nc, np.where(there, like, 0.0)])
        while self._read(out) if self._frame is not None else self._hunt():
            pass
        keep = self._pos - 1 if self._frame is None else self._frame.start - 1
        drop = min(keep - self._base, len(self._nc))
        if drop > 0:
            self._y, self._nc = self._y[drop:], self._nc[drop:]
            self._base += drop

    def _hunt(self) -> bool:
        """True once the pattern is found (a frame is then being read); False when more
        samples are needed. A place counts when it is like enough and no place a few bits
        further on is more like."""
        end = self._base + len(self._nc) - NEAR
        while self._pos < end:
            hits = np.flatnonzero(self._nc[self._pos - self._base:end - self._base] > LIKE)
            if len(hits) == 0:
                self._pos = end
                break
            p = self._pos + int(hits[0])
            better = int(np.argmax(self._nc[p - self._base:p - self._base + NEAR + 1]))
            if better:
                self._pos = p + better
                continue
            if self._lock(p):
                return True
            self._pos = p + NEAR + 1
        return False

    def _lock(self, p: int) -> bool:
        """Fit the pattern to the samples at p: how big it is, which way up, and the level it
        swings about. Three neighbouring matches place it to a fraction of a sample. Then the
        flag has to be there bit for bit, or it is not a frame (a steady 2400 Hz tone is two
        thirds of the pattern, and would otherwise be read as one frame after another)."""
        i = p - self._base
        w = self._y[i:i + TLEN]
        fit, norm, mean = max(((float(w @ t[0]),) + t[1:] for t in _TEMPLATES), key=lambda f: abs(f[0]))
        size = fit / norm
        dc = float(w.mean()) - size * mean
        fine = 0.0
        if i >= 1:
            before, here, after = self._nc[i - 1:i + 2]
            bend = before - 2 * here + after
            fine = min(max(0.5 * (before - after) / bend, -0.5), 0.5) if bend < 0 else 0.0
        at = i + fine + (SPB - 1) / 2 + SPB * np.arange(TBITS - 9, TBITS)
        whole = at.astype(np.int64)
        high = self._y[whole] + (at - whole) * (self._y[whole + 1] - self._y[whole]) > dc
        if tuple((high[1:] == high[:-1]).astype(int)) != FLAG:
            return False
        self._frame = _Frame(p, p + fine + TLEN + (SPB - 1) / 2, dc, 1 / abs(size), bool(high[-1]))
        return True

    def _read(self, out: list[bytes]) -> bool:
        """Read bits until the frame ends (True) or the samples run out (False). Each bit is
        taken at its middle, between two samples if need be; at every change of level the
        signal should be crossing the middle level half a bit earlier, and how far off it is
        there moves the clock."""
        f = self._frame
        y, base, last = self._y, self._base, len(self._y) - 1
        c, high, ones, bits, dc = f.c, f.high, f.ones, f.bits, f.dc
        good = None
        while good is None:
            i = int(c)
            if i - base >= last:
                f.c, f.high, f.ones = c, high, ones
                return False
            now = y[i - base] + (c - i) * (y[i + 1 - base] - y[i - base]) > dc
            if now != high:
                e = c - SPB / 2
                j = int(e)
                edge = (y[j - base] + (e - j) * (y[j + 1 - base] - y[j - base]) - dc) * f.scale
                late = edge if high else -edge  # above zero: the old level is still there, we are early
                c += LOOP * min(max(late, -1.0), 1.0) * SPB / 2
                high = now
                if ones == 6:                   # 0, six 1s, 0: the closing flag
                    good = True
                elif ones != 5:                 # after five 1s the 0 was stuffed in: not data
                    bits.append(0)
                ones = 0
            else:
                ones += 1
                bits.append(1)
                if ones > 6 or len(bits) > MAX_BITS + 7:
                    good = False                # seven 1s is nothing HDLC sends
            c += SPB
        self._frame = None
        body = bytes(np.packbits(np.array(bits[:-7], dtype=np.uint8), bitorder="little")) if good else b""
        if len(bits) % 8 == 7 and len(body) >= MIN_BYTES + 2 and fcs(body[:-2]) == body[-2] | body[-1] << 8:
            out.append(body[:-2])
            self._pos = max(self._pos, int(c))
        else:
            self._pos = f.start + NEAR + 1      # not a frame, or a damaged one: look again from there
        return True


# ---- what the messages say ---------------------------------------------------------------
STATUS = {
    0: "under way using engine", 1: "at anchor", 2: "not under command", 3: "restricted manoeuvrability",
    4: "constrained by her draught", 5: "moored", 6: "aground", 7: "engaged in fishing",
    8: "under way sailing", 11: "towing astern", 12: "pushing ahead or towing alongside",
    14: "AIS-SART (search and rescue transmitter)",
}
_SHIP_TENS = {2: "wing-in-ground craft", 4: "high-speed craft", 6: "passenger ship", 7: "cargo ship",
              8: "tanker", 9: "other type of ship"}
_SHIP_ONES = {
    30: "fishing vessel", 31: "towing vessel", 32: "towing vessel with a long tow", 33: "dredger",
    34: "diving vessel", 35: "military vessel", 36: "sailing vessel", 37: "pleasure craft",
    50: "pilot vessel", 51: "search and rescue vessel", 52: "tug", 53: "port tender",
    54: "anti-pollution vessel", 55: "law enforcement vessel", 58: "medical transport",
    59: "noncombatant ship",
}
AID_TYPES = [
    "", "reference point", "RACON", "fixed structure off shore", "emergency wreck marking buoy",
    "light without sectors", "light with sectors", "leading light front", "leading light rear",
    "beacon, cardinal north", "beacon, cardinal east", "beacon, cardinal south", "beacon, cardinal west",
    "beacon, port hand", "beacon, starboard hand", "beacon, preferred channel port hand",
    "beacon, preferred channel starboard hand", "beacon, isolated danger", "beacon, safe water",
    "beacon, special mark", "cardinal mark north", "cardinal mark east", "cardinal mark south",
    "cardinal mark west", "port hand mark", "starboard hand mark", "preferred channel port hand",
    "preferred channel starboard hand", "isolated danger", "safe water", "special mark",
    "light vessel or rig",
]
KINDS = {1: "position", 2: "position", 3: "position", 18: "position_b", 5: "static", 24: "static_b",
         4: "base", 21: "aton"}


def ship_type_name(code: int | None) -> str:
    """The plain name of a ship type number; '' when it says nothing."""
    if code is None:
        return ""
    return _SHIP_ONES.get(code) or _SHIP_TENS.get(code // 10, "")


@dataclass
class Report:
    mmsi: int                           # the nine-digit number of the station
    kind: str                           # position (class A), position_b, static, static_b, base, aton
    type: int = 0                       # the message number: 1, 2, 3, 4, 5, 18, 21 or 24
    status: int | None = None           # navigation status, 0 to 15 (STATUS)
    speed: float | None = None          # over the ground, knots
    lon: float | None = None            # degrees, east positive
    lat: float | None = None            # degrees, north positive
    course: float | None = None         # over the ground, degrees
    heading: int | None = None          # where the bow points, degrees
    name: str = ""
    callsign: str = ""
    destination: str = ""
    ship_type: int | None = None
    imo: int | None = None
    length: int | None = None           # metres
    beam: int | None = None
    draught: float | None = None        # metres
    eta: str = ""                       # "MM-DD HH:MM" UTC, as the crew entered it
    part: str = ""                      # "A" or "B": which half of a class B static report
    time: str = ""                      # a base station's clock, "2026-11-22 14:32:05" UTC
    aid_type: int | None = None         # what kind of aid to navigation (AID_TYPES)

    @property
    def status_name(self) -> str:
        return STATUS.get(self.status, "") if self.status is not None else ""

    @property
    def ship_type_name(self) -> str:
        return ship_type_name(self.ship_type)

    @property
    def aid_type_name(self) -> str:
        known = self.aid_type is not None and self.aid_type < len(AID_TYPES)
        return AID_TYPES[self.aid_type] if known else ""

    def _where(self) -> str:
        if self.lat is None or self.lon is None:
            return "position not given"
        return (f"at {abs(self.lat):.4f} {'N' if self.lat >= 0 else 'S'} "
                f"{abs(self.lon):.4f} {'E' if self.lon >= 0 else 'W'}")

    def summary(self) -> str:
        """One plain line."""
        who = f"{self.mmsi:09d}"
        ship = f"Ship {who}" if self.kind in ("position", "static") else f"Small craft {who} (class B)"
        if self.kind in ("position", "position_b"):
            said = [self.status_name,
                    f"{self.speed:.1f} knots" if self.speed is not None else "",
                    f"course {self.course:.1f}" if self.course is not None else "",
                    f"heading {self.heading}" if self.heading is not None else "", self._where()]
            return f"{ship}: " + ", ".join(s for s in said if s) + "."
        if self.kind in ("static", "static_b"):
            said = [f"callsign {self.callsign}" if self.callsign else "", self.ship_type_name,
                    f"{self.length} m long" if self.length else "",
                    f"bound for {self.destination}" if self.destination else ""]
            said = ", ".join(s for s in said if s)
            if self.name:
                return f"{ship} is {self.name}" + (f": {said}." if said else ".")
            return f"{ship}: {said or 'no details given'}."
        if self.kind == "base":
            return f"Base station {who} {self._where()}" + (f", clock {self.time} UTC." if self.time else ".")
        name = f", {self.name}" if self.name else ""
        what = f" ({self.aid_type_name})" if self.aid_type_name else ""
        return f"Aid to navigation {who}{name}{what}, {self._where()}."


class _Fields:
    """A payload as the standard numbers it: bit 0 is the top bit of the first byte. Bits
    past the end read as zeros."""

    def __init__(self, payload: bytes):
        self.n = len(payload) * 8
        self.value = int.from_bytes(payload, "big")

    def u(self, start: int, width: int) -> int:
        shift = self.n - start - width
        v = self.value >> shift if shift >= 0 else self.value << -shift
        return v & ((1 << width) - 1)

    def i(self, start: int, width: int) -> int:
        v = self.u(start, width)
        return v - (1 << width) if v >> (width - 1) else v

    def text(self, start: int, chars: int) -> str:
        """Six-bit letters: 0 to 31 are @ A-Z [ \\ ] ^ _, 32 to 63 are ASCII's own. An @ ends it."""
        codes = (self.u(start + 6 * k, 6) for k in range(chars))
        return "".join(chr(c + 64) if c < 32 else chr(c) for c in codes).split("@")[0].rstrip()

    def place(self, start: int) -> tuple[float | None, float | None]:
        """Longitude (28 bits) then latitude (27), in 1/10000 of a minute; 181 and 91 degrees
        mean it is not known."""
        lon, lat = self.i(start, 28) / 600000.0, self.i(start + 28, 27) / 600000.0
        return (lon if abs(lon) <= 180 else None), (lat if abs(lat) <= 90 else None)

    def size(self, start: int) -> tuple[int | None, int | None]:
        """Length and beam from the four distances to the position antenna."""
        length, beam = self.u(start, 9) + self.u(start + 9, 9), self.u(start + 18, 6) + self.u(start + 24, 6)
        return length or None, beam or None


def _moving(f: _Fields, at: int) -> tuple:
    """Speed, longitude, latitude, course and heading: laid out the same in class A and class B
    reports, from different places. 102.3 knots, 360.0 and 511 degrees mean it is not known."""
    speed, course, heading = f.u(at, 10), f.u(at + 66, 12), f.u(at + 78, 9)
    return (speed / 10 if speed < 1023 else None, *f.place(at + 11),
            course / 10 if course < 3600 else None, heading if heading < 360 else None)


def decode(payload: bytes) -> Report | None:
    """A message's payload as a Report, or None if it is not one of the kinds read here (or is
    too short to be). A two-slot type 5 has to be given whole."""
    f = _Fields(payload)
    if f.n < 40:
        return None
    kind, mmsi = f.u(0, 6), f.u(8, 30)
    r = Report(mmsi=mmsi, kind=KINDS.get(kind, ""), type=kind)
    if kind in (1, 2, 3) and f.n >= 168:
        r.status = f.u(38, 4)
        r.speed, r.lon, r.lat, r.course, r.heading = _moving(f, 50)
    elif kind == 18 and f.n >= 168:
        r.speed, r.lon, r.lat, r.course, r.heading = _moving(f, 46)
    elif kind == 5 and f.n >= 416:
        r.imo = f.u(40, 30) or None
        r.callsign, r.name, r.destination = f.text(70, 7), f.text(112, 20), f.text(302, 20)
        r.ship_type = f.u(232, 8)
        r.length, r.beam = f.size(240)
        month, day, hour, minute = f.u(274, 4), f.u(278, 5), f.u(283, 5), f.u(288, 6)
        if 1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60:
            r.eta = f"{month:02d}-{day:02d} {hour:02d}:{minute:02d}"
        r.draught = f.u(294, 8) / 10 or None
    elif kind == 24 and f.n >= 160:
        r.part = "AB"[f.u(38, 2)] if f.u(38, 2) < 2 else ""
        if r.part == "A":
            r.name = f.text(40, 20)
        elif r.part == "B":
            r.ship_type, r.callsign = f.u(40, 8), f.text(90, 7)
            if mmsi // 10_000_000 != 98:        # a tender gives its mother ship's number there instead
                r.length, r.beam = f.size(132)
        else:
            return None
    elif kind == 4 and f.n >= 168:
        year, month, day, hour, minute, second = (f.u(38, 14), f.u(52, 4), f.u(56, 5), f.u(61, 5),
                                                  f.u(66, 6), f.u(72, 6))
        if year and 1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60 and second < 60:
            r.time = f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"
        r.lon, r.lat = f.place(79)
    elif kind == 21 and f.n >= 272:
        r.aid_type = f.u(38, 5)
        r.name = f.text(43, 20)
        if len(r.name) == 20 and f.n > 272:     # a long name runs on at the end
            r.name += f.text(272, (f.n - 272) // 6)
        r.lon, r.lat = f.place(164)
    else:
        return None
    return r


# ---- the six-bit letters of !AIVDM sentences ---------------------------------------------
def unarmor(text: str, fill: int = 0) -> bytes:
    """The payload spelled by the letters of an !AIVDM sentence: each letter is six bits
    (0 to W are 0 to 39, ` to w are 40 to 63), `fill` bits at the end are padding. Bits
    beyond the last whole byte are dropped: every message on the air is whole bytes."""
    value = 0
    for ch in text:
        code = ord(ch)
        if not (48 <= code <= 87 or 96 <= code <= 119):
            raise ValueError(f"{ch!r} is not an AIS payload letter")
        value = value << 6 | (code - 48 if code < 88 else code - 56)
    bits = 6 * len(text) - fill
    return (value >> fill + bits % 8).to_bytes(bits // 8, "big")


def armor(payload: bytes) -> str:
    """The payload as the letters of an !AIVDM sentence, padded with zero bits to whole letters."""
    bits = len(payload) * 8
    chars = -(-bits // 6)
    value = int.from_bytes(payload, "big") << chars * 6 - bits
    codes = (value >> 6 * (chars - 1 - k) & 63 for k in range(chars))
    return "".join(chr(c + 48 if c < 40 else c + 56) for c in codes)


def decode_armored(text: str) -> Report | None:
    """decode() for the letters of an !AIVDM sentence, or for a whole one-part sentence
    (`!AIVDM,1,1,,A,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C`). None for one part of several, and
    for letters that are not a payload."""
    fill = 0
    if "," in text:
        parts = text.strip().split(",")
        if len(parts) < 7 or parts[1] != "1":
            return None
        text, fill = parts[5], int(parts[6][:1]) if parts[6][:1].isdigit() else 0
    try:
        return decode(unarmor(text.strip(), fill))
    except ValueError:
        return None
