"""ADS-B: where the aircraft are, from the Mode S extended squitters they send on 1090 MHz.

An aircraft says who it is, where it is and how fast it is going about twice a second, in
bursts 120 microseconds long: a preamble of four pulses, then 112 bits, each a pulse in the
first or the second half of its microsecond. Here a receiver's complex samples (2 million a
second, centred on 1090 MHz: a HackRF) go in at one end and a table of aircraft comes out
of the other:

    Demodulator.feed(samples)  ->  frames (14 bytes each, parity already checked)
    decode(frame)              ->  Message
    Tracker.update(message)    ->  Tracker.aircraft() -> Aircraft.summary()

Receive only: nothing here can transmit (modulate() makes test signals for the tests).
The decoding follows "The 1090 Megahertz Riddle" (Junzi Sun, mode-s.org) and is tested
against its reference messages. Nothing here has met a real receiver yet.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, replace

import numpy as np

RATE = 2_000_000                # samples a second the demodulator expects
FREQ = 1_090_000_000            # Hz: where the receiver has to be centred
POLY = 0xFFF409                 # the Mode S parity generator (its leading 1 left out)
LONG = 112                      # bits in an extended squitter; the short frames (56) are ignored
PAIR_S = 10.0                   # an even and an odd position frame this close together give a position
DROP_S = 300.0                  # an aircraft not heard for this long is forgotten
REF_S = 300.0                   # how long a known position may stand in as the reference for the next
MAX_KM = 700.0                  # further than this from the receiver is not believed (beyond the horizon)

BLOCK = 1 << 16                 # samples worked on at a time: small enough to stay in the processor's cache
DC_N = 1 << 14                  # samples (8 ms) whose mean is taken from the next as many: see dc_block
_SPS = 2                        # samples in a microsecond
_FRAME = (8 + LONG) * _SPS      # samples from the first preamble pulse to the end of the last bit
_PAIRS = 6                      # samples on each side that a sample halfway between two is worked out from
_BEFORE, _AFTER = _PAIRS - 1, _PAIRS    # so many more are needed before a frame, and after it
_PULSES = (0, 2, 7, 9)          # the preamble: pulses at 0, 1, 3.5 and 4.5 microseconds
_QUIET = (4, 5, 11, 12, 13, 14)  # samples of the preamble that touch no pulse
_QUIET_MAX = 0.2                # each of those must hold less than this share of the four pulses' power
_CONTRAST = 4.5                 # the stronger halves of the bits hold this many times the weaker ones' power
_HOLD = 2 * _FRAME - 4          # half-samples after a frame's start in which nothing else is accepted
_CHIPS = 16 + 2 * np.arange(LONG)    # sample offset of the first half of each bit

# The weights that make a sample halfway between two: a lightly windowed sinc, nearest pair
# first (it is symmetric). Even up to 0.75 MHz either side of the centre, which is where a
# pulse's power is.
_HALF = np.sinc(np.arange(_PAIRS) + 0.5) * np.kaiser(2 * _PAIRS, 3.0)[_PAIRS:]
_HALF = (_HALF / (2 * _HALF.sum())).astype(np.float32)


# ---- parity -------------------------------------------------------------------------------
def _crc_table() -> list[int]:
    table = []
    for byte in range(256):
        c = byte << 16
        for _ in range(8):
            c = ((c << 1) ^ POLY if c & 0x800000 else c << 1) & 0xFFFFFF
        table.append(c)
    return table


_CRC = _crc_table()


def crc(msg: bytes) -> int:
    """Mode S parity over a whole frame, its last 24 bits included: 0 for an extended
    squitter that arrived without error."""
    c = 0
    for byte in msg[:-3]:
        c = ((c << 8) ^ _CRC[(c >> 16) ^ byte]) & 0xFFFFFF
    return c ^ int.from_bytes(msg[-3:], "big")


def _flip(msg: bytes, bit: int) -> bytes:
    out = bytearray(msg)
    out[bit >> 3] ^= 0x80 >> (bit & 7)
    return bytes(out)


def _syndromes() -> dict[int, int]:
    """What crc() gives for a long frame with exactly one wrong bit -> which bit. The first
    five bits (the frame type) are left out: a frame is never turned into another type."""
    return {crc(_flip(bytes(LONG // 8), bit)): bit for bit in range(5, LONG)}


_SYNDROME = _syndromes()


def correct(msg: bytes) -> bytes | None:
    """The frame itself if its parity is right, the frame with one bit put right if that is
    all that is wrong with it, otherwise None. Long frames only."""
    if len(msg) != LONG // 8:
        return None
    syndrome = crc(msg)
    if not syndrome:
        return bytes(msg)
    bit = _SYNDROME.get(syndrome)
    return None if bit is None else _flip(msg, bit)


# ---- what a frame says --------------------------------------------------------------------
_CHARS = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"
CATEGORIES = {
    "A1": "light aircraft", "A2": "small aircraft", "A3": "large aircraft",
    "A4": "large aircraft (strong wake)", "A5": "heavy aircraft", "A6": "high-performance aircraft",
    "A7": "helicopter",
    "B1": "glider", "B2": "balloon or airship", "B3": "parachutist", "B4": "ultralight or paraglider",
    "B6": "unmanned aircraft", "B7": "spacecraft",
    "C1": "emergency vehicle", "C2": "service vehicle", "C3": "obstacle", "C4": "obstacle", "C5": "obstacle",
}


@dataclass
class Message:
    """One extended squitter. `kind` says which of the other fields can be filled in:
    "ident" (callsign, category), "position" (altitude, odd, cpr_lat, cpr_lon), "surface"
    (speed, track, odd, cpr_lat, cpr_lon), "velocity" (speed, track or heading,
    vertical_rate) or "other" (heard, not decoded). Anything not known stays None."""
    icao: str                           # the aircraft's 24-bit address, six hex digits
    kind: str
    df: int = 17                        # 17 from a transponder, 18 from other equipment or a ground relay
    tc: int = 0                         # the type code, 0 to 31
    callsign: str | None = None         # eight characters as sent, padded with spaces
    category: str | None = None         # "A3" and the like: see CATEGORIES
    altitude: int | None = None         # feet
    geometric: bool = False             # the altitude is a satellite height, not a pressure altitude
    on_ground: bool = False
    odd: bool | None = None             # which of the two position encodings this frame uses
    cpr_lat: int | None = None          # the 17-bit encoded latitude and longitude: see cpr_global
    cpr_lon: int | None = None
    speed: float | None = None          # knots
    airspeed: str = ""                  # "" = speed over the ground, else "IAS" or "TAS"
    track: float | None = None          # degrees, the way it is moving over the ground
    heading: float | None = None        # degrees, the way its nose points
    vertical_rate: int | None = None    # feet a minute, climbing positive


def _gillham(code: int) -> int | None:
    """Altitude in feet from the older 100-foot code (Q bit 0), used above 50,175 ft. The
    twelve bits are C1 A1 C2 A2 C4 A4 B1 Q B2 D2 B4 D4, as in a Mode C reply."""
    c1, a1, c2, a2, c4, a4, b1, _, b2, d2, b4, d4 = ((code >> k) & 1 for k in range(11, -1, -1))
    if not (c1 or c2 or c4):
        return None
    # C1 C2 C4 are a Gray code for the hundreds, 1 to 5.
    hundreds = (7 if c1 else 0) ^ (3 if c2 else 0) ^ (1 if c4 else 0)
    if hundreds & 5 == 5:
        hundreds ^= 2
    if hundreds > 5:
        return None
    # D2 D4 A1 A2 A4 B1 B2 B4 are a Gray code for the five-hundreds.
    five = 0
    for flag, mask in zip((d2, d4, a1, a2, a4, b1, b2, b4), (0xFF, 0x7F, 0x3F, 0x1F, 0x0F, 0x07, 0x03, 0x01)):
        if flag:
            five ^= mask
    if five & 1:
        hundreds = 6 - hundreds
    return (five * 5 + hundreds - 13) * 100


def _altitude(code: int) -> int | None:
    """Feet from the 12-bit altitude field; None when it says nothing."""
    if not code:
        return None
    if code & 0x10:                     # the Q bit: 25-foot steps from -1000 ft
        return (((code & 0xFE0) >> 1) | (code & 0xF)) * 25 - 1000
    return _gillham(code)


def _movement(code: int) -> float | None:
    """Speed over the ground in knots from a surface frame's 7-bit code (the lower edge of
    its step)."""
    if code == 1:
        return 0.0
    for first, base, step in ((109, 100.0, 5.0), (94, 70.0, 2.0), (39, 15.0, 1.0), (13, 2.0, 0.5),
                              (9, 1.0, 0.25), (2, 0.125, 0.125)):
        if first <= code <= 124:
            return base + (code - first) * step
    return None                         # 0 = not known, 125 to 127 are not used


def decode(msg: bytes) -> Message | None:
    """What an extended squitter says. None unless `msg` is a 112-bit frame of type 17 or
    18 with good parity."""
    if len(msg) != LONG // 8 or msg[0] >> 3 not in (17, 18) or crc(msg):
        return None
    me = int.from_bytes(msg[4:11], "big")

    def f(first: int, n: int) -> int:
        """n bits of the 56-bit message field, counting its first bit as 1."""
        return (me >> (57 - first - n)) & ((1 << n) - 1)

    tc = f(1, 5)
    out = Message(msg[1:4].hex().upper(), "other", msg[0] >> 3, tc)
    # Type 18 carries the same messages when it comes from equipment without a transponder
    # (0, 1) or is relayed by a ground station (2, 5, 6). The rest is laid out differently.
    if out.df == 18 and msg[0] & 7 not in (0, 1, 2, 5, 6):
        return out
    if 1 <= tc <= 4:
        out.kind = "ident"
        out.callsign = "".join(_CHARS[(me >> (42 - 6 * k)) & 63] for k in range(8))
        out.category = "DCBA"[tc - 1] + str(f(6, 3))
    elif 5 <= tc <= 8:
        out.kind = "surface"
        out.on_ground = True
        out.speed = _movement(f(6, 7))
        if f(13, 1):
            out.track = f(14, 7) * 360 / 128
        out.odd, out.cpr_lat, out.cpr_lon = bool(f(22, 1)), f(23, 17), f(40, 17)
    elif 9 <= tc <= 18 or 20 <= tc <= 22:
        out.kind = "position"
        out.altitude = _altitude(f(9, 12))
        out.geometric = tc >= 20
        out.odd, out.cpr_lat, out.cpr_lon = bool(f(22, 1)), f(23, 17), f(40, 17)
    elif tc == 19 and 1 <= f(6, 3) <= 4:
        out.kind = "velocity"
        unit = 4 if f(6, 3) in (2, 4) else 1        # the supersonic subtypes count in steps of 4 kt
        if f(6, 3) <= 2:                            # east-west and north-south speed over the ground
            west, ew, south, ns = f(14, 1), f(15, 10), f(25, 1), f(26, 10)
            if ew and ns:
                vx = (ew - 1) * unit * (-1 if west else 1)
                vy = (ns - 1) * unit * (-1 if south else 1)
                out.speed = math.hypot(vx, vy)
                out.track = math.degrees(math.atan2(vx, vy)) % 360
        else:                                       # heading and airspeed
            if f(14, 1):
                out.heading = f(15, 10) * 360 / 1024
            if f(26, 10):
                out.speed = float((f(26, 10) - 1) * unit)
                out.airspeed = "TAS" if f(25, 1) else "IAS"
        if f(38, 9):
            out.vertical_rate = (f(38, 9) - 1) * 64 * (-1 if f(37, 1) else 1)
    return out


# ---- compact position reporting -----------------------------------------------------------
_CPR = 131072.0                 # 2^17: an encoded latitude or longitude is a fraction of a zone


def nl(lat: float) -> int:
    """How many longitude zones there are at this latitude (59 at the equator, 1 at the poles)."""
    lat = abs(lat)
    if lat < 1e-9:
        return 59
    if lat >= 87:
        return 2 if lat == 87 else 1
    a = 1 - (1 - math.cos(math.pi / 30)) / math.cos(math.radians(lat)) ** 2
    return int(math.floor(2 * math.pi / math.acos(a)))


def cpr_global(even: tuple[int, int], odd: tuple[int, int], latest_is_odd: bool, surface: bool = False,
               ref: tuple[float, float] | None = None) -> tuple[float, float] | None:
    """Position from an even and an odd frame of the same aircraft, each (cpr_lat, cpr_lon),
    as it was when the later of the two was sent. None when the two do not fit together
    (the aircraft crossed a zone boundary between them). Surface frames repeat every 90
    degrees, so they also need `ref`, a (lat, lon) somewhere near: the receiver."""
    if surface and ref is None:
        return None
    span = 90.0 if surface else 360.0
    lat_e, lon_e = even[0] / _CPR, even[1] / _CPR
    lat_o, lon_o = odd[0] / _CPR, odd[1] / _CPR
    j = math.floor(59 * lat_e - 60 * lat_o + 0.5)
    lats = [span / 60 * (j % 60 + lat_e), span / 59 * (j % 59 + lat_o)]
    for k, lat in enumerate(lats):
        if surface:                     # this, or the same place in the southern hemisphere
            lats[k] = lat if abs(lat - ref[0]) <= abs(lat - 90 - ref[0]) else lat - 90
        elif lat >= 270:
            lats[k] = lat - 360
    if nl(lats[0]) != nl(lats[1]):
        return None
    lat = lats[1] if latest_is_odd else lats[0]
    if abs(lat) > 90:
        return None
    n = nl(lat)
    zones = max(n - 1 if latest_is_odd else n, 1)
    m = math.floor(lon_e * (n - 1) - lon_o * n + 0.5)
    lon = span / zones * (m % zones + (lon_o if latest_is_odd else lon_e))
    if surface:
        lon += 90 * round((ref[1] - lon) / 90)
    return lat, (lon + 180) % 360 - 180


def cpr_local(lat_cpr: int, lon_cpr: int, odd: bool, ref_lat: float, ref_lon: float,
              surface: bool = False) -> tuple[float, float]:
    """Position from one frame and a place the aircraft is known to be near: within 180
    nautical miles of it (45 for a surface frame), or the answer is a zone out."""
    span = 90.0 if surface else 360.0
    dlat = span / (59 if odd else 60)
    j = math.floor(ref_lat / dlat) + math.floor(0.5 + (ref_lat % dlat) / dlat - lat_cpr / _CPR)
    lat = dlat * (j + lat_cpr / _CPR)
    dlon = span / max(nl(lat) - (1 if odd else 0), 1)
    m = math.floor(ref_lon / dlon) + math.floor(0.5 + (ref_lon % dlon) / dlon - lon_cpr / _CPR)
    return lat, dlon * (m + lon_cpr / _CPR)


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    half = math.radians(lon2 - lon1) / 2
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(half) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


# ---- the table of aircraft ----------------------------------------------------------------
@dataclass
class Aircraft:
    icao: str
    callsign: str = ""
    category: str = ""
    altitude: int | None = None         # feet
    on_ground: bool = False
    lat: float | None = None
    lon: float | None = None
    pos_time: float = 0.0               # when the position was last heard
    speed: float | None = None          # knots
    track: float | None = None          # degrees: its track over the ground, or failing that its heading
    vertical_rate: int | None = None    # feet a minute
    first: float = 0.0
    seen: float = 0.0                   # when anything was last heard from it
    messages: int = 0

    def summary(self) -> str:
        """One plain line: KLM1023 (4840D6): 38,000 ft, 159 kt heading 183, 52.257N 3.919E"""
        parts = []
        if self.on_ground:
            parts.append("on the ground")
        elif self.altitude is not None:
            parts.append(f"{self.altitude:,} ft")
        if self.speed is not None and self.track is not None:
            parts.append(f"{self.speed:.0f} kt heading {round(self.track) % 360:03d}")
        elif self.speed is not None:
            parts.append(f"{self.speed:.0f} kt")
        if self.lat is not None and self.lon is not None:
            parts.append(f"{abs(self.lat):.3f}{'N' if self.lat >= 0 else 'S'} "
                         f"{abs(self.lon):.3f}{'E' if self.lon >= 0 else 'W'}")
        name = f"{self.callsign} ({self.icao})" if self.callsign else self.icao
        return f"{name}: {', '.join(parts) or 'no details yet'}"


class Tracker:
    """Every aircraft heard lately, by address. `receiver` is the station's own (lat, lon)
    if it is known: with it a position is shown from the first frame (right only within
    180 nautical miles), surface positions can be worked out at all, and positions beyond
    the horizon are thrown away. May be fed from one thread and read from another."""

    def __init__(self, receiver: tuple[float, float] | None = None):
        self.receiver = receiver
        self._table: dict[str, Aircraft] = {}
        self._cpr: dict[str, dict[bool, tuple[int, int, float, bool]]] = {}     # the last even and odd frame
        self._lock = threading.Lock()

    def update(self, msg: Message, now: float) -> None:
        with self._lock:
            self._forget(now)
            ac = self._table.get(msg.icao)
            if ac is None:
                ac = self._table[msg.icao] = Aircraft(msg.icao, first=now)
            ac.seen = now
            ac.messages += 1
            if msg.kind == "ident":
                ac.callsign = (msg.callsign or "").replace("#", "").strip()
                ac.category = msg.category or ""
            elif msg.kind == "velocity":
                ac.on_ground = False
                direction = msg.track if msg.track is not None else msg.heading
                if msg.speed is not None:
                    ac.speed = msg.speed
                if direction is not None:
                    ac.track = direction
                if msg.vertical_rate is not None:
                    ac.vertical_rate = msg.vertical_rate
            elif msg.kind in ("position", "surface"):
                ac.on_ground = msg.kind == "surface"
                if ac.on_ground:
                    ac.altitude, ac.vertical_rate = None, None
                    ac.speed = msg.speed if msg.speed is not None else ac.speed
                    ac.track = msg.track if msg.track is not None else ac.track
                elif msg.altitude is not None:
                    ac.altitude = msg.altitude
                self._place(ac, msg, now)

    def _place(self, ac: Aircraft, msg: Message, now: float) -> None:
        surface = msg.kind == "surface"
        frames = self._cpr.setdefault(ac.icao, {})
        frames[msg.odd] = (msg.cpr_lat, msg.cpr_lon, now, surface)
        other = frames.get(not msg.odd)
        ref = self.receiver
        if ac.lat is not None and now - ac.pos_time <= REF_S:
            ref = (ac.lat, ac.lon)
        pos = None
        # Two frames, one of each kind, say where it is with nothing else known.
        if other is not None and other[3] == surface and now - other[2] <= PAIR_S:
            even, odd = (other, frames[msg.odd]) if msg.odd else (frames[msg.odd], other)
            pos = cpr_global(even[:2], odd[:2], msg.odd, surface, ref)
        # One frame is enough beside a place it is known to be near: where it was last, or
        # failing that the receiver.
        if pos is None and ref is not None:
            pos = cpr_local(msg.cpr_lat, msg.cpr_lon, msg.odd, ref[0], ref[1], surface)
        if pos is None or abs(pos[0]) > 90:
            return
        if self.receiver is not None and distance_km(*self.receiver, *pos) > MAX_KM:
            return
        ac.lat, ac.lon, ac.pos_time = pos[0], pos[1], now

    def _forget(self, now: float) -> None:
        for icao in [k for k, ac in self._table.items() if now - ac.seen > DROP_S]:
            del self._table[icao]
            self._cpr.pop(icao, None)

    def aircraft(self, now: float, max_age: float = 60.0, min_messages: int = 2) -> list[Aircraft]:
        """The aircraft heard in the last `max_age` seconds, as copies, in address order.
        One heard only once is held back: a frame damaged in a way the parity cannot see
        would otherwise show up as an aircraft that is not there."""
        with self._lock:
            self._forget(now)
            return [replace(ac) for _, ac in sorted(self._table.items())
                    if now - ac.seen <= max_age and ac.messages >= min_messages]


# ---- samples to frames --------------------------------------------------------------------
class Demodulator:
    """Complex samples at 2 MS/s in, extended squitters out. The result does not depend on
    how the samples are split into blocks: a frame cut in two by the end of a block is
    found when the rest arrives.

    At two samples a microsecond a pulse is one sample long, and it only fills that sample
    if it happens to start with it. A frame that starts half a sample late puts every pulse
    into two samples and cannot be read from them as they are. So the search is made twice:
    on the samples as they come, and (`half_sample`) on samples worked out halfway between
    them, which takes about half as long again. The second look gets such a frame back when
    its carrier is some tens of kHz or more off the receiver's centre. One exactly between
    the samples and dead on the centre is lost at this sample rate whatever is done: a run
    of equal bits is then a 1 MHz tone sampled where it crosses zero.

    `fix_errors`: a type 17 frame with exactly one wrong bit is put right from its parity
    (the remainder says which bit). That gains weak frames, and costs a little certainty:
    a frame with several wrong bits is, about 6 times in a million, taken for one with a
    single wrong bit. Switch it off to accept only frames that arrive whole.
    `dc_block`: take away the steady offset a receiver leaves at its own centre frequency.
    """

    def __init__(self, fix_errors: bool = True, dc_block: bool = True, half_sample: bool = True):
        self.fix_errors = fix_errors
        self.dc_block = dc_block
        self.half_sample = half_sample
        self.frames = 0                 # frames given out so far
        self.fixed = 0                  # how many of them had a bit put right
        self.reset()

    def reset(self) -> None:
        self._tail = np.zeros(_BEFORE, dtype=np.complex64)      # samples not yet finished with
        self._done = 0                  # start positions finished with since the beginning
        self._busy = 0                  # half-samples: a frame found earlier lasts until here
        self._dc = np.complex64(0)      # the offset being taken away
        self._dc_sum, self._dc_n = 0j, 0    # the stretch being measured for the next one

    def feed(self, iq: np.ndarray) -> list[bytes]:
        """Hand over the next samples (any number); get back the frames now complete."""
        x = np.asarray(iq, dtype=np.complex64).ravel()
        out: list[bytes] = []
        for k in range(0, len(x), BLOCK):
            out += self._block(x[k:k + BLOCK])
        return out

    def _level(self, x: np.ndarray) -> np.ndarray:
        """x less the steady offset: the mean of each stretch of DC_N samples is taken from
        the stretch after it. Stretches are counted from the first sample ever fed, so the
        answer is the same however the samples arrive."""
        out = np.empty_like(x)
        at = 0
        while at < len(x):
            take = min(DC_N - self._dc_n, len(x) - at)
            part = x[at:at + take]
            np.subtract(part, self._dc, out=out[at:at + take])
            self._dc_sum += complex(part.sum(dtype=np.complex128))
            self._dc_n += take
            if self._dc_n == DC_N:
                self._dc = np.complex64(self._dc_sum / DC_N)
                self._dc_sum, self._dc_n = 0j, 0
            at += take
        return out

    def _block(self, x: np.ndarray) -> list[bytes]:
        if self.dc_block:
            x = self._level(x)
        buf = np.concatenate([self._tail, x])
        n = len(buf) - (_BEFORE + _FRAME + _AFTER) + 1      # start positions with a whole frame after them
        if n <= 0:
            self._tail = buf
            return []
        m = 2 * (n + _FRAME - 1)
        v = buf.view(np.float32)                            # real, imaginary, real, imaginary...
        # The samples as received, and the samples halfway to the next: each of those is
        # the weighted sum of the samples on either side of it.
        a = 2 * _BEFORE
        streams = [v[a:a + m]]
        pair = np.empty(m, dtype=np.float32)
        if self.half_sample:
            half = v[a:a + m] + v[a + 2:a + 2 + m]
            half *= _HALF[0]
            for k in range(1, _PAIRS):
                np.add(v[a - 2 * k:a - 2 * k + m], v[a + 2 + 2 * k:a + 2 + 2 * k + m], out=pair)
                pair *= _HALF[k]
                half += pair
            streams.append(half)
        found = []
        for late, s in enumerate(streams):
            np.multiply(s, s, out=pair)                     # power: real squared plus imaginary squared
            found += self._search(pair[0::2] + pair[1::2], n, late)
        self._tail = buf[n:].copy()
        self._done += n

        out = []
        for t, raw, syndrome in sorted(found):
            if t < self._busy:                              # the frame already found, seen again
                continue
            if syndrome:
                raw = _flip(raw, _SYNDROME[syndrome])
                self.fixed += 1
            self._busy = t + _HOLD
            self.frames += 1
            out.append(raw)
        return out

    def _search(self, p: np.ndarray, n: int, late: int) -> list[tuple[int, bytes, int]]:
        """Frames starting at the first n samples of the power `p`: (time in half-samples,
        the 14 bytes, the parity remainder: 0, or that of one wrong bit)."""
        # What is done on every sample is kept cheap: only the shape of the preamble, each
        # pulse standing above the samples beside it.
        down = p[1:n + 10] < p[:n + 9]                      # down[k]: sample k+1 is weaker than sample k
        up = ~down
        ok = down[0:n] & down[2:n + 2]
        for k in (7, 9):
            ok &= down[k:n + k]
        for k in (1, 6, 8):
            ok &= up[k:n + k]
        at = np.flatnonzero(ok)
        # Then, where that held: the gaps of the preamble are quiet beside its pulses.
        limit = (p[at] + p[at + 2] + p[at + 7] + p[at + 9]) * _QUIET_MAX
        keep = p[at + _QUIET[0]] < limit
        for k in _QUIET[1:]:
            keep &= p[at + k] < limit
        at = at[keep]
        # The first five bits are the frame type: 17 (10001) or 18 (10010). A bit is 1 when
        # the first half of its microsecond is the stronger.
        head = at[:, None] + _CHIPS[:5]
        b = p[head] > p[head + 1]
        at = at[b[:, 0] & ~b[:, 1] & ~b[:, 2] & (b[:, 3] ^ b[:, 4])]
        # A frame is pulses and gaps. Noise that would pass the parity by chance (once in
        # 17 million tries, and there are thousands of tries a second) has halves of much
        # the same strength, and is dropped here.
        chips = at[:, None] + _CHIPS
        first, second = p[chips], p[chips + 1]
        keep = np.maximum(first, second).sum(axis=1) >= _CONTRAST * np.minimum(first, second).sum(axis=1)
        out = []
        for where, row in zip(at[keep], np.packbits(first[keep] > second[keep], axis=1)):
            raw = row.tobytes()
            syndrome = crc(raw)
            if not syndrome or (self.fix_errors and raw[0] >> 3 == 17 and syndrome in _SYNDROME):
                out.append((2 * (self._done + int(where)) + late, raw, syndrome))
        return out


def modulate(msg: bytes, samples_per_us: int = 2, amplitude: float = 0.5) -> np.ndarray:
    """A frame as it would be received with nothing in the way: the preamble, then each bit
    as a pulse in the first (1) or second (0) half of its microsecond. For the tests."""
    if samples_per_us < 2 or samples_per_us % 2:
        raise ValueError("a pulse is half a microsecond: samples_per_us must be even")
    bits = np.unpackbits(np.frombuffer(bytes(msg), dtype=np.uint8))
    chips = np.zeros(16 + 2 * len(bits), dtype=np.float32)
    chips[list(_PULSES)] = 1.0
    chips[16::2] = bits
    chips[17::2] = 1 - bits
    return (amplitude * np.repeat(chips, samples_per_us // 2)).astype(np.complex64)
