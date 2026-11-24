"""Radiosondes: the Vaisala RS41 weather balloon.

Weather services let these go twice a day from hundreds of places. On the way up (and on
the way down, under a small parachute) the sonde sends a frame a second somewhere between
400 and 406 MHz: its serial number, a frame counter, its measurements and where its GPS
receiver says it is. This module turns what an FM receiver hears there into those frames
and the frames into plain fields. It only listens. It also makes the signal, for the tests
and for a simulator.

What comes in is the FM discriminator's output (the frequency the receiver sees, sample by
sample, in any unit) at 48 000 samples a second. The RS41 sends GFSK at 4800 bits a second,
so a bit is ten samples of that. On top of that the layers go like this:

  * A frame is 320 bytes, or 518 when an extra instrument (an ozone sensor, say) is on
    board. Each byte goes out LEAST-significant bit first. Nothing is stuffed in and there
    is no NRZI: a bit is one of the two frequencies, so which way up the discriminator is
    matters, and is found from the header.
  * Whitening: every byte is XORed with a fixed 64-byte mask (MASK), over and over from the
    first byte of the frame. With the mask taken off, the frame begins 86 35 F4 40 93 DF 1A
    60 (on the air: 10 B6 CA 11 22 96 12 F8). All positions below are in the frame with the
    mask taken off, which is also how rs1729's decoder prints a frame.
  * Bytes 8 to 55 are the parity of two Reed-Solomon (255,231) codewords, 24 bytes each.
    The code is over GF(256) with x^8 + x^4 + x^3 + x^2 + 1 (0x11D), generator element 2,
    and its generator polynomial has the roots 2^0 to 2^23. Byte 56 + 2i of the frame is
    symbol 24 + i of the first codeword and byte 57 + 2i the same of the second; symbols
    0 to 23 are the parity; a frame shorter than 518 bytes counts as filled up with
    zeros. Symbol n is the coefficient of x^n. Twelve wrong bytes in each codeword can be put right.
  * Byte 56 says how long the frame is: 0F for 320 bytes, F0 for 518.
  * From byte 57 on come blocks: one byte saying what it is, one byte length, that many
    bytes, and a CRC-16 of those bytes alone (polynomial 0x1021, preset FFFF, nothing
    reflected or inverted, low byte first). In the usual frame:
        57   79 28  status: frame counter (2 bytes), serial number (8 letters), battery, ...
        101  7A 2A  the measurements (not read here: they need the sonde's calibration)
        147  7C 1E  GPS week (2 bytes) and milliseconds of the week (4), satellites
        181  7D 59  GPS raw measurements
        274  7B 15  where it is: X, Y, Z from the Earth's centre in centimetres (3 x 4 bytes,
                    signed), the three speeds in cm/s (3 x 2 bytes, signed), satellites used
        299  76 11  zeros (or 7E .. : the extra instrument's data, then 76 .. zeros)
    Sondes with newer firmware (rs1729 names 0x50dd) send 82 26 instead of the GPS blocks:
    X, Y, Z and speeds laid out the same, then year (2 bytes), month, day, hour, minute,
    second, hundredths, already in UTC. Every number is low byte first.

Where this came from. Read on 2026-11-23, from github.com/rs1729/RS (GPL), branch master:
  * demod/mod/rs41mod.c: the header, the mask, the bit order, both frame lengths and the
    length byte, the block list and positions, the CRC, where the counter and the serial
    number are, the GPS week / time and position blocks, the 82 26 block, how the frame is
    dealt onto the two codewords, the altitude limits a position is believed within.
  * demod/mod/bch_ecc_mod.c: the Reed-Solomon code (field, roots, which symbol is which).
  * rs41/rs41ptu.c (the older decoder): the same header and mask.
  * rs41/rs41.txt: the notes the above are summed up in, and four real frames printed in
    hex: one as received with the position rs1729's decoder gave for it, one clean, and two
    with wrong bytes beside the frames his decoder made of them. The tests use all four.
    Also "+ 18 leap seconds from 1.1.2017".
  * rs41/wav/20140717_402MHz.wav and rs41/wav/rs41pre_20150802.wav: two recordings of real
    sondes (a receiver's FM audio at 48 kHz). This module read 120 of 120 and 60 of 60
    frames from them with nothing for Reed-Solomon to do. They are too big to keep with
    the tests. What they showed: the transmitter is off between frames, and the receiver's
    noise fills the gap about twice as loud as the signal; a frame a second, give or take
    a few milliseconds; the 2015 sonde sends 40 bytes of alternating bits before each
    header, the 2014 one nothing; and in both recordings a 1 is the LOWER level.
The C programs themselves were not run here (no compiler on this computer).

NOT CONFIRMED from those sources, so do not lean on them:
  * The deviation. rs41mod.c says only "rs41: BT=0.5, h=0.8,1.0 ?", which is 1.9 to 2.4 kHz
    either side. DEVIATION here is what modulate() uses; the receiver measures the real one.
  * Which frequency is a 1. rs1729 takes a positive discriminator for a 1 unless told the
    signal is inverted, and says that depends on the receiver (the two recordings are the
    other way up, which may be the recorder's doing). modulate() sends a 1 as the higher
    frequency; the receiver reads either.
  * The preamble on today's sondes. rs41.txt says only "with / without preamble". The
    receiver needs none; modulate() can put alternating bits in front (`preamble`).
  * The contents of the filler in encode(): the status block's bytes after the battery,
    the measurement block and the GPS raw blocks are zeros here. A real sonde's are not.
  * The newer frame (encode(new_gnss=True)): the positions 161, 203 and 248 are from a
    comment in rs41mod.c; that 96 0A sits in the gap before them is my arithmetic; the
    contents of 96 0A and 83 29 are zeros here because rs1729 does not know them either.
  * Leap seconds before 2017 (16 from July 2012, 17 from July 2015) are from memory. They
    matter only for old recordings.
  * Altitude is height above the WGS-84 ellipsoid (rs1729: "ref_position: GPS"), not above
    sea level; the two differ by up to about 100 m depending on the place.
"""

from __future__ import annotations

import calendar
import math
import time
from dataclasses import dataclass

import numpy as np

RATE = 48_000                   # samples a second wanted from the receiver
BAUD = 4800
DEVIATION = 2400.0              # Hz either side of the carrier (see NOT CONFIRMED above)
BT = 0.5                        # the transmitter's Gaussian filter, as rs1729 assumes it

STD_LEN = 320                   # bytes in the usual frame
EXT_LEN = 518                   # with an extra instrument's data
HEADER = bytes.fromhex("8635f44093df1a60")
MASK = bytes.fromhex(
    "96833e51b1490898" "3205590ef944c626" "2160c2ea795d6da1" "5469470cdce85cf1"
    "f776827f0799a22c" "937c3063f5102e61" "d0bcb4b606aaf423" "786e3baebf7b4cc1")

RS_N, RS_R = 255, 24            # Reed-Solomon: symbols in a codeword, of which parity
RS_K = RS_N - RS_R              # 231
PARITY_AT = 8                   # 2 x 24 parity bytes
DATA_AT = 56                    # the bytes the codewords protect, dealt out in turn
TYPE_AT = 56                    # 0F: 320 bytes, F0: 518
STATUS_AT = 57                  # the first block: 79 28

B_STATUS, B_PTU, B_GPS1, B_GPS2, B_GPS3 = (0x79, 0x28), (0x7A, 0x2A), (0x7C, 0x1E), (0x7D, 0x59), (0x7B, 0x15)
B_PTU_SGM = (0x7F, 0x1B)        # RS41-SGM: a shorter measurement block, so what follows sits 15 bytes earlier
B_CRYPT = (0x80, 0xA7)          # RS41-SGM (military): everything after the status block is encrypted
B_POSTIME = (0x82, 0x26)        # newer firmware: position, speeds, date and time in one block
B_XDATA, B_ZERO = 0x7E, 0x76    # any length

ALT_MIN, ALT_MAX = -1000.0, 80000.0     # a position outside these is no position (no fix sends zeros)


# ---- the frame: whitening, CRC, Reed-Solomon ---------------------------------------------
def whiten(frame: bytes) -> bytes:
    """A frame with the mask put on, or with it taken off: the same XOR either way."""
    data = np.frombuffer(bytes(frame), dtype=np.uint8)
    mask = np.resize(np.frombuffer(MASK, dtype=np.uint8), len(data))
    return (data ^ mask).tobytes()


def _crc_table() -> list[int]:
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = (crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1
        table.append(crc & 0xFFFF)
    return table


_CRC = _crc_table()


def crc16(data: bytes) -> int:
    """The check at the end of every block. Its low byte is sent first."""
    crc = 0xFFFF
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC[(crc >> 8) ^ byte]
    return crc


def _block(kind: int, data: bytes) -> bytes:
    check = crc16(data)
    return bytes([kind, len(data)]) + bytes(data) + bytes([check & 0xFF, check >> 8])


def _block_ok(frame, at: int) -> bool:
    """Is there a whole block at `at` whose check is right?"""
    if at + 4 > len(frame):
        return False
    end = at + 2 + frame[at + 1]
    return end + 2 <= len(frame) and crc16(frame[at + 2:end]) == frame[end] | frame[end + 1] << 8


def _field() -> tuple[list[int], list[int]]:
    """Powers of 2 in GF(256) (twice over, so that two logarithms can be added without a
    modulo) and the logarithms."""
    exp, log = [0] * 510, [0] * 256
    x = 1
    for i in range(255):
        exp[i] = exp[i + 255] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    return exp, log


_EXP, _LOG = _field()
_EXP_NP, _LOG_NP = np.array(_EXP[:255], dtype=np.int64), np.array(_LOG, dtype=np.int64)


def _mul(a: int, b: int) -> int:
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0


def _div(a: int, b: int) -> int:
    return _EXP[_LOG[a] + 255 - _LOG[b]] if a else 0


def _generator() -> list[int]:
    """(x - 2^0)(x - 2^1) ... (x - 2^23); entry n is the coefficient of x^n."""
    g = [1]
    for i in range(RS_R):
        root = _EXP[i]
        g = [(g[n - 1] if n else 0) ^ (_mul(g[n], root) if n < len(g) else 0) for n in range(len(g) + 1)]
    return g


_GEN = _generator()


def rs_parity(message: bytes) -> bytes:
    """The 24 parity symbols for up to 231 message symbols (symbols 24 upwards of the
    codeword; ones not given are zeros): the remainder of the message, as a polynomial,
    divided by the generator."""
    rem = [0] * RS_R
    for symbol in reversed(bytes(message)):
        carry = symbol ^ rem[-1]
        rem = [0] + rem[:-1]
        if carry:
            rem = [r ^ _mul(carry, g) for r, g in zip(rem, _GEN)]
    return bytes(rem)


def _syndromes(word: np.ndarray) -> list[int]:
    """The codeword, as a polynomial, at each of the generator's roots. All zero: nothing wrong."""
    at = np.flatnonzero(word)
    if len(at) == 0:
        return [0] * RS_R
    powers = (_LOG_NP[word[at]][None, :] + np.arange(RS_R)[:, None] * at[None, :]) % 255
    return np.bitwise_xor.reduce(_EXP_NP[powers], axis=1).tolist()


def _poly_at(poly: list[int], log_x: int) -> int:
    """A polynomial (entry n is the coefficient of x^n) at 2^log_x."""
    value = 0
    for n, c in enumerate(poly):
        if c:
            value ^= _EXP[(_LOG[c] + n * log_x) % 255]
    return value


def rs_correct(word: bytearray, used: int = RS_N) -> int:
    """Put right up to 12 wrong symbols of a 255-symbol codeword, in place. Returns how many
    were wrong, or -1 if there are more than can be found (the word is then left as it was).
    `used` is how many symbols were really sent: an error "found" beyond that, among the
    zeros the frame is filled up with, means the word is beyond repair."""
    syn = _syndromes(np.frombuffer(bytes(word), dtype=np.uint8))
    if not any(syn):
        return 0
    # Berlekamp-Massey: the shortest recurrence the syndromes obey. Its polynomial has a
    # root at 2^-n for every wrong symbol n.
    loc, old, length, gap, last = [1], [1], 0, 1, 1
    for n in range(RS_R):
        d = syn[n]
        for i in range(1, length + 1):
            if i < len(loc):
                d ^= _mul(loc[i], syn[n - i])
        if d == 0:
            gap += 1
            continue
        scale = _div(d, last)
        new = loc + [0] * (len(old) + gap - len(loc))
        for i, c in enumerate(old):
            new[i + gap] ^= _mul(scale, c)
        if 2 * length <= n:
            old, last, length, gap = loc, d, n + 1 - length, 1
        else:
            gap += 1
        loc = new
    while loc and loc[-1] == 0:
        loc.pop()
    if length > RS_R // 2 or len(loc) - 1 != length:
        return -1
    places = [n for n in range(RS_N) if _poly_at(loc, (255 - n) % 255) == 0]
    if len(places) != length or places[-1] >= used:
        return -1
    # Forney: how wrong each one is. With the first root 2^0 the value at place n is
    # 2^n * omega(2^-n) / loc'(2^-n), where omega is syndromes * loc, cut off at x^24.
    omega = [0] * RS_R
    for i, s in enumerate(syn):
        if s:
            for j, c in enumerate(loc[:RS_R - i]):
                omega[i + j] ^= _mul(s, c)
    slope = [c if n % 2 == 0 else 0 for n, c in enumerate(loc[1:])]     # the derivative: odd powers survive
    fixed = bytearray(word)
    for n in places:
        inv = (255 - n) % 255
        below = _poly_at(slope, inv)
        if below == 0:
            return -1
        fixed[n] ^= _mul(_EXP[n], _div(_poly_at(omega, inv), below))
    if any(_syndromes(np.frombuffer(bytes(fixed), dtype=np.uint8))):
        return -1
    word[:] = fixed
    return length


def _codewords(frame) -> tuple[bytearray, bytearray]:
    """The frame's two codewords: 24 parity symbols, then every other byte from DATA_AT."""
    words = []
    for k in (0, 1):
        data = bytes(frame[DATA_AT + k::2])
        words.append(bytearray(frame[PARITY_AT + RS_R * k:PARITY_AT + RS_R * (k + 1)]) + data
                     + bytes(RS_K - len(data)))
    return words[0], words[1]


def repair(frame: bytearray) -> int:
    """Reed-Solomon over a whole frame (mask off, 320 or 518 bytes), in place. Returns the
    number of bytes put right, or -1 if either codeword was beyond repair (the other one is
    still put right)."""
    total, failed = 0, False
    for k, word in enumerate(_codewords(frame)):
        sent = len(range(DATA_AT + k, len(frame), 2))
        n = rs_correct(word, RS_R + sent)
        if n < 0:
            failed = True
            continue
        total += n
        if n:
            frame[PARITY_AT + RS_R * k:PARITY_AT + RS_R * (k + 1)] = word[:RS_R]
            frame[DATA_AT + k::2] = word[RS_R:RS_R + sent]
    return -1 if failed else total


def is_extended(type_byte: int) -> bool:
    """0F: a 320-byte frame, F0: 518. Taken by vote, as rs1729 does, because this byte is
    read before anything can be corrected."""
    return sum((type_byte >> i & 1) - (type_byte >> i + 4 & 1) for i in range(4)) < 0


# ---- places and times ---------------------------------------------------------------------
_WGS_A = 6378137.0                          # WGS-84: the equator's radius, metres
_WGS_F = 1 / 298.257223563                  # and the flattening
_WGS_E2 = _WGS_F * (2 - _WGS_F)

GPS_EPOCH = calendar.timegm((1980, 1, 6, 0, 0, 0))      # GPS weeks count from here
WEEK_S = 7 * 86400
_LEAPS = ((calendar.timegm((2017, 1, 1, 0, 0, 0)), 18),  # GPS time is ahead of UTC by this many seconds ...
          (calendar.timegm((2015, 7, 1, 0, 0, 0)), 17),  # ... from that moment (older ones only matter
          (calendar.timegm((2012, 7, 1, 0, 0, 0)), 16))  # for old recordings)


def _gps_ahead(unix: float) -> int:
    return next((n for since, n in _LEAPS if unix >= since), 15)


def to_ecef(lat: float, lon: float, alt_m: float) -> tuple[float, float, float]:
    """Latitude, longitude (degrees) and height above the WGS-84 ellipsoid (metres) as
    metres from the Earth's centre: X through 0 N 0 E, Y through 0 N 90 E, Z through the north pole."""
    phi, lam = math.radians(lat), math.radians(lon)
    n = _WGS_A / math.sqrt(1 - _WGS_E2 * math.sin(phi) ** 2)
    return ((n + alt_m) * math.cos(phi) * math.cos(lam), (n + alt_m) * math.cos(phi) * math.sin(lam),
            (n * (1 - _WGS_E2) + alt_m) * math.sin(phi))


def from_ecef(x: float, y: float, z: float) -> tuple[float, float, float]:
    """The other way. The latitude is found by going round a few times: each round the error
    shrinks by a factor of about 150 or more, so six leave nothing to speak of at any height a
    balloon reaches."""
    lam, p = math.atan2(y, x), math.hypot(x, y)
    phi = math.atan2(z, p * (1 - _WGS_E2))
    for _ in range(6):
        n = _WGS_A / math.sqrt(1 - _WGS_E2 * math.sin(phi) ** 2)
        phi = math.atan2(z + _WGS_E2 * n * math.sin(phi), p)
    alt = p * math.cos(phi) + z * math.sin(phi) - _WGS_A * math.sqrt(1 - _WGS_E2 * math.sin(phi) ** 2)
    return math.degrees(phi), math.degrees(lam), alt


def _axes(lat: float, lon: float) -> tuple[tuple, tuple, tuple]:
    """Which way east, north and up point at a place, in the Earth-centred frame."""
    phi, lam = math.radians(lat), math.radians(lon)
    return ((-math.sin(lam), math.cos(lam), 0.0),
            (-math.sin(phi) * math.cos(lam), -math.sin(phi) * math.sin(lam), math.cos(phi)),
            (math.cos(phi) * math.cos(lam), math.cos(phi) * math.sin(lam), math.sin(phi)))


# ---- what a frame says --------------------------------------------------------------------
@dataclass
class Report:
    serial: str                         # the sonde's serial number, "S1234567"
    frame: int                          # its frame counter: one a second since it was switched on
    lat: float | None                   # degrees, north positive; None if this frame gave no believable position
    lon: float | None                   # degrees, east positive
    alt_m: float | None                 # metres above the WGS-84 ellipsoid (not sea level)
    speed_ms: float | None              # over the ground, metres a second
    heading: float | None               # degrees true: where it is going, not where the wind is from
    climb_ms: float | None              # metres a second, positive up
    time_utc: float | None              # Unix time of the frame by the sonde's GPS clock
    corrected: int = 0                  # bytes Reed-Solomon put right (0 = clean), -1 = it could not be applied
    sats: int | None = None             # satellites its position used (the older GPS block only)
    extended: bool = False              # a 518-byte frame: an extra instrument is on board
    encrypted: bool = False             # an RS41-SGM that keeps its position to itself

    def summary(self) -> str:
        """One plain line."""
        who = f"{self.serial} frame {self.frame}"
        if self.lat is None or self.lon is None or self.alt_m is None:
            return f"{who}: " + ("position encrypted." if self.encrypted else "no position yet.")
        said = [f"{abs(self.lat):.4f}{'N' if self.lat >= 0 else 'S'} {abs(self.lon):.4f}{'E' if self.lon >= 0 else 'W'}"
                f" {self.alt_m:,.0f} m"]
        if self.climb_ms is not None:
            said.append(f"{'climbing' if self.climb_ms >= 0 else 'falling'} {abs(self.climb_ms):.1f} m/s")
        if self.speed_ms is not None and self.heading is not None:
            said.append(f"moving {self.speed_ms:.0f} m/s toward {int(round(self.heading)) % 360:03d}")
        return f"{who}: " + ", ".join(said)


def _i(data, at: int, size: int) -> int:
    return int.from_bytes(data[at:at + size], "little", signed=True)


def _u(data, at: int, size: int) -> int:
    return int.from_bytes(data[at:at + size], "little")


def _place(frame, at: int, rep: Report) -> None:
    """X, Y, Z in centimetres and the three speeds in cm/s, from `at`."""
    x, y, z = (_i(frame, at + 4 * k, 4) / 100.0 for k in range(3))
    v = [_i(frame, at + 12 + 2 * k, 2) / 100.0 for k in range(3)]
    lat, lon, alt = from_ecef(x, y, z)
    if not ALT_MIN <= alt <= ALT_MAX:       # no fix yet: zeros, which is the middle of the Earth
        return
    east, north, up = (sum(a * b for a, b in zip(axis, v)) for axis in _axes(lat, lon))
    rep.lat, rep.lon, rep.alt_m = lat, lon, alt
    rep.speed_ms, rep.heading, rep.climb_ms = math.hypot(east, north), math.degrees(math.atan2(east, north)) % 360.0, up


def decode(frame: bytes) -> Report | None:
    """What one frame says. `frame` is 320 or 518 bytes with the mask taken off (it begins
    86 35 F4 40: the way rs1729's decoder prints one). Reed-Solomon is applied first; then
    every block is believed only if its own check is right. None if the status block (serial
    number, frame counter) is not there or fails its check."""
    if len(frame) < STD_LEN:
        return None
    extended = is_extended(frame[TYPE_AT]) and len(frame) >= EXT_LEN
    f = bytearray(frame[:EXT_LEN if extended else STD_LEN])
    corrected = repair(f)
    if (f[STATUS_AT], f[STATUS_AT + 1]) != B_STATUS or not _block_ok(f, STATUS_AT):
        return None
    rep = Report(serial=bytes(f[STATUS_AT + 4:STATUS_AT + 12]).decode("ascii", "replace"),
                 frame=_u(f, STATUS_AT + 2, 2), lat=None, lon=None, alt_m=None, speed_ms=None,
                 heading=None, climb_ms=None, time_utc=None, corrected=corrected, extended=extended)
    # The blocks, one after another for as long as their checks hold. After Reed-Solomon
    # has done its work that is all of them. If it could not, a damaged block's length
    # cannot be trusted, so the blocks wanted are then looked for where they usually are.
    found: dict[tuple[int, int], int] = {}
    at = STATUS_AT
    while _block_ok(f, at):
        found.setdefault((f[at], f[at + 1]), at)
        at += f[at + 1] + 4
    for kind, usual in ((B_GPS1, 147), (B_GPS3, 274), (B_GPS1, 132), (B_GPS3, 259), (B_POSTIME, 161)):
        if kind not in found and usual + 1 < len(f) and (f[usual], f[usual + 1]) == kind and _block_ok(f, usual):
            found[kind] = usual
    rep.encrypted = B_CRYPT in found
    if B_GPS3 in found:
        at = found[B_GPS3] + 2
        _place(f, at, rep)
        rep.sats = f[at + 18]
    if B_GPS1 in found:
        at = found[B_GPS1] + 2
        week, ms = _u(f, at, 2), _u(f, at + 2, 4)
        if week and ms < WEEK_S * 1000:     # week 0 is 1980: the receiver does not know the date yet
            gps = GPS_EPOCH + week * WEEK_S + ms / 1000.0
            rep.time_utc = gps - _gps_ahead(gps - 18)
    if B_POSTIME in found:
        at = found[B_POSTIME] + 2
        _place(f, at, rep)
        year, month, day, hour, minute, second, hundredths = _u(f, at + 18, 2), *f[at + 20:at + 26]
        if 2000 <= year < 2100 and 1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60 and second < 61:
            rep.time_utc = (calendar.timegm((year, month, day, hour, minute, second))
                            + (hundredths / 100.0 if hundredths < 100 else 0.0))
    return rep


# ---- making one -----------------------------------------------------------------------------
def _clip(value: float, bits: int) -> int:
    top = (1 << bits - 1) - 1
    return int(max(-top - 1, min(top, round(value))))


def encode(serial: str, frame: int, lat: float | None = None, lon: float | None = None,
           alt_m: float | None = None, speed_ms: float = 0.0, heading: float = 0.0, climb_ms: float = 0.0,
           time_utc: float | None = None, *, sats: int = 9, xdata: bytes | None = None,
           new_gnss: bool = False) -> bytes:
    """A whole RS41 frame saying those things, with the mask off (the way decode() takes it
    and rs1729 prints it): 320 bytes, or 518 if `xdata` (an extra instrument's bytes, 211 at
    most) is given. No position (lat None) is sent as a real sonde sends it before its first
    fix: zeros. No time is sent as week 0. `new_gnss` lays the frame out as the newer firmware
    does (one 82 26 block for position and time). What a real sonde puts in the other
    blocks (measurements, calibration, GPS raw data) is zeros here."""
    name = serial.encode("ascii")
    if len(name) != 8:
        raise ValueError("an RS41 serial number is eight characters")
    if xdata is not None and (new_gnss or len(xdata) > 211):
        raise ValueError("at most 211 bytes of extra data, and only in the older layout")
    where = bytearray(18)
    if lat is not None and lon is not None and alt_m is not None:
        east, north = speed_ms * math.sin(math.radians(heading)), speed_ms * math.cos(math.radians(heading))
        e, n, u = _axes(lat, lon)
        for k, metres in enumerate(to_ecef(lat, lon, alt_m)):
            where[4 * k:4 * k + 4] = _clip(metres * 100, 32).to_bytes(4, "little", signed=True)
            speed = east * e[k] + north * n[k] + climb_ms * u[k]
            where[12 + 2 * k:14 + 2 * k] = _clip(speed * 100, 16).to_bytes(2, "little", signed=True)
    else:
        sats = 0
    status = (frame & 0xFFFF).to_bytes(2, "little") + name + bytes([26]) + bytes(12)    # 2.6 V battery
    status += bytes([frame % 51]) + bytes(16)       # which of the 51 calibration pieces, and the piece
    blocks = _block(B_STATUS[0], status) + _block(B_PTU[0], bytes(B_PTU[1]))
    if new_gnss:
        when = bytearray(8)
        if time_utc is not None:
            hundredths = int(round(time_utc * 100))
            parts = time.gmtime(hundredths // 100)
            when[0:2] = parts.tm_year.to_bytes(2, "little")
            when[2:8] = bytes([parts.tm_mon, parts.tm_mday, parts.tm_hour, parts.tm_min, parts.tm_sec,
                               hundredths % 100])
        blocks += (_block(0x96, bytes(10)) + _block(B_POSTIME[0], bytes(where) + bytes(when) + bytes(12))
                   + _block(0x83, bytes(0x29)))
    else:
        week = ms = 0
        if time_utc is not None:
            gps = time_utc + _gps_ahead(time_utc) - GPS_EPOCH
            week, ms = int(gps // WEEK_S), int(round((gps % WEEK_S) * 1000))
            if ms >= WEEK_S * 1000:
                week, ms = week + 1, 0
        blocks += (_block(B_GPS1[0], week.to_bytes(2, "little") + ms.to_bytes(4, "little") + bytes(24))
                   + _block(B_GPS2[0], bytes(B_GPS2[1]))
                   + _block(B_GPS3[0], bytes(where) + bytes([sats & 0xFF, 0, 0])))
        if xdata is not None:
            blocks += _block(B_XDATA, xdata)
    length = EXT_LEN if xdata is not None else STD_LEN
    room = length - (STATUS_AT + len(blocks)) - 4
    out = bytearray(HEADER + bytes(2 * RS_R) + bytes([0xF0 if xdata is not None else 0x0F])
                    + blocks + _block(B_ZERO, bytes(room)))
    for k, word in enumerate(_codewords(out)):
        out[PARITY_AT + RS_R * k:PARITY_AT + RS_R * (k + 1)] = rs_parity(word[RS_R:])
    return bytes(out)


def frame_bits(frame: bytes) -> np.ndarray:
    """The bits of a frame in the order they are sent: the mask put on, each byte low bit first."""
    return np.unpackbits(np.frombuffer(whiten(frame), dtype=np.uint8), bitorder="little")


def _gauss(bt: float, spb: float) -> np.ndarray:
    """A Gaussian low-pass whose 3 dB bandwidth is `bt` times the bit rate, two bits either
    side of its middle, unity gain at DC."""
    sigma = math.sqrt(math.log(2)) / (2 * math.pi * bt) * spb
    reach = int(2 * spb)
    h = np.exp(-0.5 * (np.arange(-reach, reach + 1) / sigma) ** 2)
    return h / h.sum()


def modulate(frame: bytes, rate: int = RATE, deviation_hz: float = DEVIATION, offset_hz: float = 0.0,
             preamble: int = 0) -> np.ndarray:
    """What a receiver's discriminator gives while one frame (as encode() makes it) is sent:
    radians a sample, a 1 above the middle and a 0 below it by `deviation_hz`, the whole of
    it `offset_hz` away from where the receiver is tuned. `preamble` bytes of alternating
    bits go in front. What the receiver gives between frames (noise, if the sonde's
    transmitter pauses) is the caller's to add."""
    spb = rate / BAUD
    bits = np.concatenate([np.tile([0, 1], 4 * preamble), frame_bits(frame)])
    level = 2.0 * bits[np.minimum((np.arange(int(round(len(bits) * spb))) / spb).astype(np.int64), len(bits) - 1)] - 1.0
    reach = int(2 * spb)
    level = np.concatenate([np.full(reach, level[0]), level, np.full(reach, level[-1])])
    hz = offset_hz + deviation_hz * np.convolve(level, _gauss(BT, spb), "valid")
    return (2 * np.pi / rate * hz).astype(np.float32)


# ---- hearing it -----------------------------------------------------------------------------
LIKE = 0.7                      # how like the header the signal must be (1 = exactly) to be tried as a frame
HEADER_WRONG = 6                # of the header's 64 bits, how many may read wrong for it still to be one
SEGMENT = 128                   # bits read between one look at the clock and the next
LOOP = 0.4                      # how much of a measured timing error is taken out each time
_HEAD_BITS = 8 * len(HEADER)


class _Lock:
    """The frame being read."""

    def __init__(self, start: int, fine: float):
        self.start = start          # the sample the header's first bit begins at ...
        self.fine = fine            # ... and the fraction of a sample to add to that
        self.length = STD_LEN       # bytes to read: longer once the frame says so


class Demodulator:
    """Finds RS41 frames in a stream of discriminator samples. feed() takes blocks of any
    size and returns a Report for every frame whose status block checks out. The scale of
    the samples, a steady offset (a receiver a few kHz off the sonde) and which way up they
    are do not matter: all three are measured on each frame's header. The bit clock is
    followed through the frame, so the sonde's clock and the receiver's may differ.

    What is kept between calls: up to one frame of samples (0.53 s; 0.86 s for the long
    frame). A frame is reported about a twentieth of a second after its last bit arrives.
    A frame takes 320 * 8 * rate / 4800 samples: 25 600 at 48 kHz (41 440 for the long one)."""

    def __init__(self, rate: int = RATE):
        if rate < 4 * BAUD:
            raise ValueError("at least four samples a bit are needed (19 200 samples a second)")
        self.rate = rate
        self._spb = rate / BAUD
        self._w = max(1, int(round(self._spb)))             # samples averaged: one bit's worth
        self._chunk = max(rate // 20, 16 * self._w)         # samples are worked through in pieces of this size,
        sign = 2.0 * frame_bits(HEADER) - 1.0               # counted from the first, whatever the caller's blocks
        self._sign = sign
        self._shape = sign - sign.mean()                    # the header with its mean off: blind to an offset
        self._norm = float(np.sqrt((self._shape ** 2).sum()))
        self._offs = np.rint(np.arange(_HEAD_BITS) * self._spb).astype(np.int64)
        self._span = int(self._offs[-1]) + 1                # averaged samples one comparison takes
        self._near = int(2 * self._spb)                     # the best match within this many samples is the one taken
        self.reset()

    def reset(self) -> None:
        self._pend: list[np.ndarray] = []       # samples that are not a whole piece yet
        self._npend = 0
        self._hist = np.zeros(0)                # the last few raw samples, for the average to run on from
        self._y = np.zeros(0)                   # the average of each sample and the w - 1 after it
        self._base = 0                          # which sample of the stream _y begins at
        self._pos = 1                           # no frame begins before this
        self._lock: _Lock | None = None

    def feed(self, disc: np.ndarray) -> list[Report]:
        out: list[Report] = []
        block = np.asarray(disc, dtype=np.float64).ravel()
        if len(block):
            self._pend.append(block)
            self._npend += len(block)
        if self._npend >= self._chunk:
            buf = np.concatenate(self._pend)
            whole = len(buf) - len(buf) % self._chunk
            for i in range(0, whole, self._chunk):
                self._piece(buf[i:i + self._chunk], out)
            self._pend, self._npend = [buf[whole:]], len(buf) - whole
        return out

    def flush(self) -> list[Report]:
        """The samples have ended (a recording, say): finish with what is still held back."""
        return self.feed(np.zeros(2 * self._chunk + self._span + 4 * self._near - self._npend % self._chunk))

    def _piece(self, x: np.ndarray, out: list[Report]) -> None:
        x = np.concatenate([self._hist, x])
        if len(x) >= self._w:
            y = np.convolve(x, np.full(self._w, 1.0 / self._w), "valid")
            self._y = np.concatenate([self._y, y])
            x = x[len(y):]
        self._hist = x
        while self._read(out) if self._lock is not None else self._hunt():
            pass
        keep = (self._pos if self._lock is None else self._lock.start) - 2
        drop = min(keep - self._base, len(self._y))
        if drop > 0:
            self._y = self._y[drop:]
            self._base += drop

    def _like(self, lo: int, hi: int) -> np.ndarray:
        """For each sample from lo up to hi: how like the header the 64 bits beginning there
        are, from -1 (the header upside down) to 1. Each bit's ten samples have already been
        averaged, so it is 64 numbers against 64; the mean is taken off both, and the result
        is divided by the size of both, so neither an offset nor the level counts."""
        n = hi - lo
        y = self._y[lo - self._base:hi - self._base + self._span]
        y2 = y * y
        match, total, squares = np.zeros(n), np.zeros(n), np.zeros(n)
        for weight, off in zip(self._shape.tolist(), self._offs.tolist()):     # bit by bit: 64 short sums
            bit = y[off:off + n]
            match += weight * bit
            total += bit
            squares += y2[off:off + n]
        spread = squares - total * total / _HEAD_BITS
        there = spread > 1e-9 * squares + 1e-30     # under that it is a steady level, and rounding error
        return np.where(there, match / (self._norm * np.sqrt(np.where(there, spread, 1.0))), 0.0)

    def _hunt(self) -> bool:
        """True once a header is found (a frame is then being read); False when more samples
        are needed. A place counts when it is like enough and no place a bit or two further
        on is more like."""
        end = self._base + len(self._y) - self._span - self._near - 1
        self._pos = max(self._pos, self._base + 1)
        while self._pos < end:
            hi = min(end, self._pos + 4096)
            like = np.abs(self._like(self._pos - 1, hi + self._near + 1))
            hits = np.flatnonzero(like[1:hi - self._pos + 1] > LIKE)
            if len(hits) == 0:
                self._pos = hi
                continue
            i = 1 + int(hits[0])
            better = int(np.argmax(like[i:i + self._near + 1]))
            if better:
                self._pos += i - 1 + better
                continue
            before, here, after = like[i - 1:i + 2]
            bend = before - 2 * here + after
            fine = min(max(0.5 * (before - after) / bend, -0.5), 0.5) if bend < 0 else 0.0
            self._pos += i - 1
            self._lock = _Lock(self._pos, fine)
            return True
        return False

    def _at(self, where: np.ndarray) -> np.ndarray:
        """The averaged signal at places between samples (counted from the start of _y)."""
        whole = np.floor(where).astype(np.int64)
        return self._y[whole] + (where - whole) * (self._y[whole + 1] - self._y[whole])

    def _bits(self, lock: _Lock, count: int) -> np.ndarray | None:
        """The frame's first `count` bits, or None if its header does not read as one.

        The header gives the two levels: the 64 averages are fitted with the pattern (how
        big, which way up) and the level it swings about. Then the bits are read a SEGMENT at
        a time. A bit is the average over its own ten samples. Wherever the bit changes, the
        average taken half a bit later should sit exactly between the two levels; how far
        off it is, and to which side, says how early or late the clock is, and the mean of
        that over the segment moves the clock for the next."""
        spb, start = self._spb, lock.start - self._base + lock.fine
        v = self._at(start + spb * np.arange(_HEAD_BITS))
        size = float(v @ self._shape) / self._norm ** 2
        if size == 0.0:
            return None
        middle = float(v.mean()) - size * float(self._sign.mean())
        bits = np.empty(count, dtype=np.uint8)
        slip = 0.0
        for a in range(0, count, SEGMENT):
            n = min(SEGMENT, count - a)
            at = start + slip + spb * np.arange(a, a + n + 1)       # one bit more, for the last change
            level = (self._at(at) - middle) / size
            one = level > 0
            bits[a:a + n] = one[:n]
            change = one[1:].astype(np.int8) - one[:-1].astype(np.int8)
            if a == 0 and int(np.count_nonzero(bits[:_HEAD_BITS] != (self._sign > 0))) > HEADER_WRONG:
                return None
            if change.any():
                between = (self._at(at[:-1] + spb / 2) - middle) / size
                late = float((between * change)[change != 0].mean()) / 2.0      # in bits
                slip -= LOOP * min(max(late, -0.2), 0.2) * spb
                slip = min(max(slip, -2 * spb), 2 * spb)        # _read() has made sure that much is there
        return bits

    def _read(self, out: list[Report]) -> bool:
        """Read the frame the lock is on. True when it is dealt with one way or the other (or
        has turned out to be the long kind, to be looked at again); False when it has not all
        arrived."""
        lock = self._lock
        count = lock.length * 8
        if lock.start + (count + 3) * self._spb + 2 >= self._base + len(self._y):
            return False
        bits = self._bits(lock, count)
        rep = None
        if bits is not None:
            frame = whiten(np.packbits(bits, bitorder="little").tobytes())
            if lock.length == STD_LEN and is_extended(frame[TYPE_AT]):
                lock.length = EXT_LEN
                return True
            rep = decode(frame)
            if rep is None and lock.length == EXT_LEN:      # the length byte may have been the damaged one
                rep = decode(frame[:STD_LEN])
        self._lock = None
        if rep is None:
            self._pos = lock.start + self._near + 1         # not a frame, or a ruined one: look again from there
        else:
            out.append(rep)
            self._pos = lock.start + int((count - 2) * self._spb)
        return True
