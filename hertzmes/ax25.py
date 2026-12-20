"""1200 baud packet radio and APRS: AX.25 frames over Bell 202 AFSK, both ways.

Packet on VHF FM is two audio tones, 1200 Hz ("mark") and 2200 Hz ("space"), switched 1200
times a second. A zero is sent as a change of tone and a one as no change (NRZI), the bytes
travel inside HDLC framing (a 0x7E flag before and after, a zero stuffed in after five ones so
that the data never looks like a flag) and each frame ends with a 16-bit checksum.

Three layers live here and none of them knows about sound cards or radios:
- `Frame`: one AX.25 frame as its fields, to and from the bytes that go on the air.
- `modulate` and `Demodulator`: those bytes to and from 12 kHz audio.
- `parse_aprs` and the `..._info` builders: what APRS puts in the information field.

Written from the AX.25 2.2 link specification and the APRS Protocol Reference 1.0.1. The
Mic-E examples in the tests are the ones Ham::APRS::FAP is tested with.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from .dsp import FS

BAUD = 1200
MARK, SPACE = 1200.0, 2200.0    # Hz: the Bell 202 tones
FLAG = 0x7E
UI = 0x03                       # control field of an unnumbered information frame
NO_LAYER_3 = 0xF0               # protocol identifier: no layer 3, which is what APRS uses
MAX_DIGIS = 8
MAX_INFO = 256                  # bytes of information a frame may carry
TAIL_FLAGS = 2                  # flags sent after the frame
BALANCE = (0.5, 1.0, 2.0)       # how much the high tone is lifted in each of the parallel decoders
COMMENT_MAX = 43                # bytes of comment after a position without a timestamp
MESSAGE_MAX = 67                # bytes of text in one APRS message
TOCALL = "APZHMZ"               # APRS destination: "APZ" marks experimental software

_MIN_FRAME = 17                 # two addresses, control and checksum
_MAX_FRAME = 14 + 7 * MAX_DIGIS + 2 + MAX_INFO + 2 + 64    # a little more than the rules allow
_TAPS = 20                      # length of the tone filters, samples
_SHIFT = 10                     # the receive clock counts in 1/1024 of a sample, in whole numbers
_UNIT = 1 << _SHIFT
_BIT = FS * _UNIT // BAUD       # one bit on that clock
_PULL = 96                      # of 256: how far one tone change moves the clock towards itself
_SAME = FS // 20                # samples within which the same bytes from two decoders are one frame


# ----------------------------------------------------------------------------- frames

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
    """The frame check sequence, CRC-16/X.25. It goes on the air low byte first."""
    crc = 0xFFFF
    for byte in data:
        crc = (crc >> 8) ^ _FCS[(crc ^ byte) & 0xFF]
    return crc ^ 0xFFFF


_ADDRESS = re.compile(r"([A-Z0-9]{1,6})(?:-(\d{1,2}))?(\*?)$")


def _pack_address(text: str, flags: int, star: bool = False) -> bytes:
    """Seven bytes: six characters shifted left one bit, then the SSID byte."""
    m = _ADDRESS.match(text.strip().upper())
    if not m or int(m.group(2) or 0) > 15 or (m.group(3) and not star):
        raise ValueError(f"{text!r} is not an AX.25 address")
    if m.group(3):
        flags |= 0x80                       # this digipeater has repeated the frame
    return bytes(ord(c) << 1 for c in m.group(1).ljust(6)) + bytes([flags | int(m.group(2) or 0) << 1])


def _unpack_address(chunk: bytes, star: bool) -> str:
    if any(b & 1 for b in chunk[:6]):
        raise ValueError("an address ends in the middle of a callsign")
    call = bytes(b >> 1 for b in chunk[:6]).decode("latin-1").rstrip(" ")
    if not re.fullmatch(r"[A-Z0-9]{1,6}", call):
        raise ValueError(f"{call!r} is not a callsign")
    ssid = (chunk[6] >> 1) & 15
    return call + (f"-{ssid}" if ssid else "") + ("*" if star and chunk[6] & 0x80 else "")


def _has_pid(control: int) -> bool:
    """Only information frames, numbered or not, carry a protocol identifier."""
    return control & 1 == 0 or control & 0xEF == UI


@dataclass
class Frame:
    """One AX.25 frame. A digipeater that has repeated it has a `*` after its name.

    `command` is the AX.25 2.0 command / response mark, which only connected-mode links care
    about: a command has the top bit of the destination's SSID byte set and the source's clear,
    a response the other way round. Anything that is not clearly a response reads as a command."""
    dest: str
    source: str
    path: list[str] = field(default_factory=list)
    info: bytes = b""
    control: int = UI
    pid: int = NO_LAYER_3
    command: bool = True

    def encode(self) -> bytes:
        """The bytes between the flags, without the checksum."""
        if len(self.path) > MAX_DIGIS:
            raise ValueError(f"more than {MAX_DIGIS} digipeaters")
        if len(self.info) > MAX_INFO:
            raise ValueError(f"more than {MAX_INFO} bytes of information")
        to, by = (0xE0, 0x60) if self.command else (0x60, 0xE0)
        out = bytearray(_pack_address(self.dest, to) + _pack_address(self.source, by))
        for hop in self.path:
            out += _pack_address(hop, 0x60, star=True)
        out[-1] |= 1                        # the last address is marked as the last
        out.append(self.control & 0xFF)
        if _has_pid(self.control):
            out.append(self.pid & 0xFF)
        return bytes(out) + bytes(self.info)

    @classmethod
    def decode(cls, data: bytes) -> Frame:
        """The reverse of encode. ValueError if the bytes are not a frame."""
        calls: list[str] = []
        pos = 0
        while True:
            chunk = data[pos:pos + 7]
            if len(chunk) < 7 or len(calls) == 2 + MAX_DIGIS:
                raise ValueError("the address field does not end")
            calls.append(_unpack_address(chunk, star=len(calls) >= 2))
            pos += 7
            if chunk[6] & 1:
                break
        if len(calls) < 2:
            raise ValueError("fewer than two addresses")
        if pos >= len(data):
            raise ValueError("no control field")
        control, pid = data[pos], NO_LAYER_3
        pos += 1
        if _has_pid(control):
            if pos >= len(data):
                raise ValueError("no protocol identifier")
            pid = data[pos]
            pos += 1
        command = not (data[13] & 0x80 and not data[6] & 0x80)
        return cls(calls[0], calls[1], calls[2:], bytes(data[pos:]), control, pid, command)

    def __str__(self) -> str:
        return f"{self.source}>{','.join([self.dest] + list(self.path))}:{self.info.decode('latin-1')}"


# ----------------------------------------------------------------------------- transmit

def _line_bits(frame: Frame, tx_delay_ms: float) -> np.ndarray:
    """Every bit that goes on the air, flags and stuffed zeros included, before NRZI."""
    body = frame.encode()
    crc = fcs(body)
    data = np.frombuffer(body + bytes([crc & 0xFF, crc >> 8]), dtype=np.uint8)
    stuffed: list[int] = []
    ones = 0
    for bit in np.unpackbits(data, bitorder="little").tolist():
        stuffed.append(bit)
        ones = ones + 1 if bit else 0
        if ones == 5:
            stuffed.append(0)
            ones = 0
    flag = [0, 1, 1, 1, 1, 1, 1, 0]
    lead = max(1, math.ceil(tx_delay_ms * BAUD / 8000))
    return np.array(flag * lead + stuffed + flag * TAIL_FLAGS, dtype=np.uint8)


def modulate(frame: Frame, tx_delay_ms: float = 300, amplitude: float = 0.5,
             baud: float = BAUD) -> np.ndarray:
    """Transmit audio for one frame: float32 at 12 kHz. Flags are sent for tx_delay_ms first,
    which is the time the transmitter and the far receiver need to settle. `baud` is there
    for tests: a real transmitter is 1200."""
    bits = _line_bits(frame, tx_delay_ms)
    tone = np.cumsum(1 - bits) & 1          # a zero changes the tone, a one keeps it
    n = int(round(len(bits) * FS / baud))
    which = np.minimum((np.arange(n) * (baud / FS)).astype(np.int64), len(bits) - 1)
    freq = np.where(tone[which] == 1, SPACE, MARK)
    phase = (np.cumsum(freq) - freq[0]) * (2 * np.pi / FS)      # one running phase: no clicks between tones
    return (amplitude * np.sin(phase)).astype(np.float32)


# ----------------------------------------------------------------------------- receive

def _kernels(freq: float) -> tuple[np.ndarray, np.ndarray]:
    """A windowed cosine and sine at one tone. Filtering with both and taking the length of
    the pair gives the level of that tone whatever its phase."""
    n = np.arange(_TAPS) - (_TAPS - 1) / 2
    w = np.hanning(_TAPS + 2)[1:-1]
    w = w / (w.sum() / 2)
    c = w * np.cos(2 * np.pi * freq / FS * n)
    c -= w * (c.sum() / w.sum())            # no answer to a steady offset in the audio
    return c, w * np.sin(2 * np.pi * freq / FS * n)


class _Slicer:
    """One decision between the two tone levels, and everything after it: the bit clock,
    NRZI, flags, stuffed bits and the checksum. The clock counts in whole 1/1024 samples
    from the first sample ever fed, so nothing depends on where the blocks were cut."""

    def __init__(self, gain: float):
        self.gain = gain
        self.reset()

    def reset(self) -> None:
        self.last_d = 0.0           # the last difference of the block before
        self.last_x = -1            # when the tone last changed
        self.t = 0                  # when the next bit is looked at
        self.prev = 0
        self.ones = 0
        self.acc = 0
        self.nbits = 0
        self.frame: bytearray | None = None

    def run(self, d: np.ndarray, base: int) -> list[tuple[int, bytes]]:
        """d is mark level minus weighted space level, its first sample being number `base`.
        Returns (sample number where it ended, frame bytes without checksum) for good frames."""
        n = len(d)
        before = np.concatenate(([self.last_d], d[:-1]))
        high = d > 0
        at = np.nonzero(high != (before > 0))[0]
        changed = np.full(n, -1, dtype=np.int64)
        if len(at):
            a = before[at]
            changed[at] = (base + at - 1) * _UNIT + (a / (a - d[at]) * _UNIT).astype(np.int64)
        changed[0] = max(int(changed[0]), self.last_x)
        np.maximum.accumulate(changed, out=changed)     # for every sample: the last change up to it
        self.last_d, self.last_x = float(d[-1]), int(changed[-1])
        signs, xs = high.tobytes(), changed.tolist()

        out: list[tuple[int, bytes]] = []
        t, prev, ones, acc, nbits, frame = self.t, self.prev, self.ones, self.acc, self.nbits, self.frame
        half, half_bit = _UNIT // 2, _BIT // 2
        i = ((t + half) >> _SHIFT) - base
        while i < n:
            s = signs[i]
            if s == prev:                               # same tone as a bit ago: a one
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
                            if len(frame) > _MAX_FRAME:
                                frame = None
            else:                                       # the tone changed: a zero
                prev = s
                t += ((xs[i] - t + half_bit) * _PULL) >> 8      # the change belongs midway between two looks
                if ones == 6:                           # a flag: the end of one frame, the start of the next
                    if frame is not None and nbits == 7 and len(frame) >= _MIN_FRAME:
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
                        if len(frame) > _MAX_FRAME:
                            frame = None
                ones = 0
            t += _BIT
            i = ((t + half) >> _SHIFT) - base
        self.t, self.prev, self.ones, self.acc, self.nbits, self.frame = t, prev, ones, acc, nbits, frame
        return out


class Demodulator:
    """Receive audio in, frames out. feed() takes blocks of any size.

    The level of each tone is measured once. A receiver's de-emphasis, or a transmitter
    without pre-emphasis, leaves one tone up to twice as strong as the other, which shifts
    every tone change if the two levels are simply compared. So several decoders run side by
    side, each weighting the high tone differently (BALANCE), and a frame that more than one
    of them gets is given once. Only frames with a correct checksum come out."""

    def __init__(self, balance: tuple[float, ...] = BALANCE):
        self._mark, self._space = _kernels(MARK), _kernels(SPACE)
        self._slicers = [_Slicer(g) for g in balance]
        self.reset()

    def reset(self) -> None:
        self._tail = np.zeros(0)
        self._count = 0                                 # samples of tone level worked out so far
        self._recent: list[tuple[int, bytes]] = []      # frames just given, to tell a repeat by
        for slicer in self._slicers:
            slicer.reset()

    def feed(self, audio: np.ndarray) -> list[Frame]:
        x = np.concatenate([self._tail, np.nan_to_num(np.asarray(audio, dtype=np.float64).ravel())])
        if len(x) < _TAPS:
            self._tail = x
            return []
        self._tail = x[-(_TAPS - 1):].copy()
        mark = np.hypot(np.convolve(x, self._mark[0], "valid"), np.convolve(x, self._mark[1], "valid"))
        space = np.hypot(np.convolve(x, self._space[0], "valid"), np.convolve(x, self._space[1], "valid"))
        base = self._count
        self._count += len(mark)
        self._recent = [r for r in self._recent if r[0] > base - _SAME]
        found: list[tuple[int, Frame]] = []
        for slicer in self._slicers:
            for end, raw in slicer.run(mark - slicer.gain * space, base):
                if any(raw == seen and abs(end - at) < _SAME for at, seen in self._recent):
                    continue
                self._recent.append((end, raw))
                try:
                    found.append((end, Frame.decode(raw)))
                except ValueError:
                    pass                                # a good checksum on something that is not AX.25
        found.sort(key=lambda item: item[0])
        return [frame for _, frame in found]


# ----------------------------------------------------------------------------- APRS, reading

KNOT = 1.852                    # km/h
FOOT = 0.3048                   # m
MPH = 1.609344                  # km/h
MIC_E = ("Emergency", "Priority", "Special", "Committed", "Returning", "In Service", "En Route", "Off Duty")


@dataclass
class Report:
    """What one APRS packet says. `kind` is position, message, bulletin, ack, rej, status,
    object, item, weather or other; only the fields that kind uses are filled in."""
    source: str = ""
    kind: str = "other"
    text: str = ""                  # comment, message text, status text, or the whole packet for "other"
    lat: float | None = None        # degrees, north positive
    lon: float | None = None        # degrees, east positive
    symbol: str = ""                # symbol table and code, "/>" being a car
    course: int | None = None       # degrees
    speed: float | None = None      # km/h
    altitude: float | None = None   # metres
    timestamp: str = ""             # as sent: "092345z", "092345/" (local) or "234517h"
    ambiguity: int = 0              # digits of the position the sender left out on purpose
    messaging: bool = False         # the station says it can take messages
    addressee: str = ""
    msgid: str = ""
    echo: str = ""                  # a message's whole number field ("12", "AB}" or "AB}07"): what its ack repeats
    reply_ack: str = ""             # the "07" of "{AB}07": the sender has this station's message 07
    gate: str = ""                  # the station that put it on the air from the internet (a third-party packet)
    name: str = ""                  # of an object or item
    alive: bool = True              # False when the object or item is being removed
    mice: str = ""                  # the Mic-E status ("En Route", "Emergency", ...)
    weather: dict = field(default_factory=dict)     # wind_dir, wind_kmh, gust_kmh, temp_c, rain_1h_mm,
                                                    # rain_24h_mm, rain_today_mm, humidity, pressure_hpa

    def where(self) -> str:
        if self.lat is None or self.lon is None:
            return ""
        return (f"{abs(self.lat):.3f}{'N' if self.lat >= 0 else 'S'} "
                f"{abs(self.lon):.3f}{'E' if self.lon >= 0 else 'W'}")

    def summary(self) -> str:
        """One line for a list of what was heard."""
        text = "".join(c if c.isprintable() else "." for c in self.text).strip()
        if self.kind in ("message", "bulletin"):
            head = f"message to {self.addressee}" if self.kind == "message" else f"bulletin {self.addressee}"
            return f"{self.source}: {head}: {text}" + (f" (id {self.msgid})" if self.msgid else "")
        if self.kind in ("ack", "rej"):
            return f"{self.source}: {self.kind} {self.msgid} to {self.addressee}"
        if self.kind == "status":
            return f"{self.source}: status {text}"
        if self.kind == "other":
            return f"{self.source}: {text}"
        if self.kind in ("object", "item"):
            parts = [f"{self.kind} {self.name}" + (f" at {self.where()}" if self.where() else "")
                     + ("" if self.alive else " (removed)")]
        else:
            parts = [" ".join(p for p in (self.kind, self.where()) if p)]
        if self.speed is not None and self.speed >= 0.5:
            heading = f" heading {self.course}" if self.course is not None else ""
            parts.append(f"{self.speed:.0f} km/h{heading}")
        if self.altitude is not None:
            parts.append(f"alt {self.altitude:.0f} m")
        w = self.weather
        if "wind_kmh" in w:
            origin = f" from {w['wind_dir']}" if "wind_dir" in w else ""
            parts.append(f"wind {w['wind_kmh']:.0f} km/h{origin}")
        if "temp_c" in w:
            parts.append(f"{w['temp_c']:.0f} C")
        if "humidity" in w:
            parts.append(f"{w['humidity']}%")
        if "pressure_hpa" in w:
            parts.append(f"{w['pressure_hpa']:.1f} hPa")
        if self.mice:
            parts.append(self.mice)
        if text:
            parts.append(f'"{text}"')
        return f"{self.source}: " + ", ".join(parts)


def _text(info: bytes) -> str:
    """Most stations send UTF-8 nowadays; anything that is not is read byte for byte."""
    try:
        return info.decode("utf-8")
    except UnicodeDecodeError:
        return info.decode("latin-1")


def _blur(minutes: float, ambiguity: int) -> float:
    """The middle of the area a position with digits left out stands for."""
    if not ambiguity:
        return minutes
    cell = (0.1, 1.0, 10.0, 60.0)[ambiguity - 1]
    return math.floor(minutes / cell) * cell + cell / 2


def _base91(text: str) -> int:
    value = 0
    for ch in text:
        if not "!" <= ch <= "{":
            raise ValueError("not base 91")
        value = value * 91 + ord(ch) - 33
    return value


_PLAIN = re.compile(r"(\d\d)([\d ]{2}\.[\d ]{2})([NSns])(.)(\d{3})([\d ]{2}\.[\d ]{2})([EWew])(.)", re.S)
_ALTITUDE = re.compile(r"/A=(-\d{5}|\d{6})")
_TIME = re.compile(r"\d{6}[zh/]")


def _place(rep: Report, body: str) -> str:
    """Read a position, plain or compressed, from the start of body into rep. What follows
    the position (and its course and speed, if any) is returned."""
    if body[:1].isdigit():
        m = _PLAIN.match(body)
        if not m:
            raise ValueError("not a position")
        blank = m.group(2).replace(".", "")
        rep.ambiguity = len(blank) - len(blank.rstrip(" "))
        if " " in blank.rstrip(" "):
            raise ValueError("a gap in the middle of the latitude")
        lat_min = float(m.group(2).replace(" ", "0"))
        lon_min = float(m.group(6).replace(" ", "0"))
        if lat_min >= 60 or lon_min >= 60:
            raise ValueError("more than 59 minutes")
        lat = int(m.group(1)) + _blur(lat_min, rep.ambiguity) / 60
        lon = int(m.group(5)) + _blur(lon_min, rep.ambiguity) / 60
        if lat > 90 or lon > 180:
            raise ValueError("not on the globe")
        rep.lat = -lat if m.group(3) in "Ss" else lat
        rep.lon = -lon if m.group(7) in "Ww" else lon
        rep.symbol = m.group(4) + m.group(8)
        rest = body[m.end():]
        ext = re.match(r"(\d{3})/(\d{3})", rest)
        if ext and m.group(8) != "_":                   # behind a weather symbol these are the wind
            rep.course, rep.speed = int(ext.group(1)) % 360, int(ext.group(2)) * KNOT
            rest = rest[7:]
    else:
        if len(body) < 13 or not re.match(r"[/\\A-Za-j]", body):
            raise ValueError("not a position")
        rep.lat = 90 - _base91(body[1:5]) / 380926
        rep.lon = -180 + _base91(body[5:9]) / 190463
        rep.symbol = body[0] + body[9]
        c, s, kind = body[10], body[11], ord(body[12]) - 33
        if c != " " and "!" <= s <= "{":
            if kind & 0x18 == 0x10 and "!" <= c <= "{":         # the fix came from a GGA sentence: altitude
                rep.altitude = 1.002 ** _base91(c + s) * FOOT
            elif "!" <= c <= "z":
                rep.course, rep.speed = (ord(c) - 33) * 4 % 360, (1.08 ** (ord(s) - 33) - 1) * KNOT
        rest = body[13:]
    alt = _ALTITUDE.search(rest)
    if alt:
        rep.altitude = int(alt.group(1)) * FOOT
        rest = rest[:alt.start()] + rest[alt.end():]
    return rest


_WX = {"c": (3, "wind_dir"), "s": (3, "wind_kmh"), "g": (3, "gust_kmh"), "t": (3, "temp_c"),
       "r": (3, "rain_1h_mm"), "p": (3, "rain_24h_mm"), "P": (3, "rain_today_mm"), "h": (2, "humidity"),
       "b": (5, "pressure_hpa"), "L": (3, ""), "l": (3, ""), "#": (3, "")}


def _weather(rep: Report, body: str) -> str:
    """Weather fields from the start of body into rep.weather; the rest is returned."""
    w = rep.weather
    wind = re.match(r"(\d{3}|\.{3}| {3})/(\d{3}|\.{3}| {3})", body)
    if wind:
        if wind.group(1).isdigit():
            w["wind_dir"] = int(wind.group(1)) % 360
        if wind.group(2).isdigit():
            w["wind_kmh"] = int(wind.group(2)) * MPH
        body = body[7:]
    pos = 0
    while pos < len(body) and body[pos] in _WX:
        width, key = _WX[body[pos]]
        raw = body[pos + 1:pos + 1 + width]
        if len(raw) < width or not (re.fullmatch(r"-?\d+", raw) or set(raw) <= set(". ")):
            break
        pos += 1 + width
        if key in w:
            key = ""                                    # a second "s" is snowfall: not kept
        if not key or not raw[-1].isdigit():
            continue
        value = int(raw)
        if key == "wind_dir":
            w[key] = value % 360
        elif key in ("wind_kmh", "gust_kmh"):
            w[key] = value * MPH
        elif key == "temp_c":
            w[key] = (value - 32) / 1.8
        elif key == "humidity":
            w[key] = value or 100                       # "00" is how 100% is sent
        elif key == "pressure_hpa":
            w[key] = value / 10
        else:
            w[key] = value * 0.254                      # hundredths of an inch
    return body[pos:]


def _position(rep: Report, body: str) -> Report:
    rest = _place(rep, body)
    rep.kind = "position"
    if rep.symbol[1:] == "_":
        rest = _weather(rep, rest)
        if rep.weather:
            rep.kind = "weather"
    rep.text = rest.strip()
    return rep


def _mic_e(rep: Report, dest: str, text: str) -> Report:
    """Mic-E: the latitude and three status bits are in the destination address, the rest
    is in seven bytes that each stand for a number 28 less than their code."""
    dest = dest.split("-")[0]
    if len(dest) != 6 or len(text) < 9:
        raise ValueError("too short for Mic-E")
    digits, bits, custom = "", 0, False
    for n, ch in enumerate(dest):
        if "0" <= ch <= "9" or ch == "L":
            digits, bit = digits + (" " if ch == "L" else ch), 0
        elif "P" <= ch <= "Z":
            digits, bit = digits + (" " if ch == "Z" else chr(ord(ch) - 32)), 1
        elif "A" <= ch <= "K" and n < 3:
            digits, bit, custom = digits + (" " if ch == "K" else chr(ord(ch) - 17)), 1, True
        else:
            raise ValueError("not a Mic-E destination")
        if n < 3:
            bits = bits << 1 | bit
    rep.ambiguity = 6 - len(digits.rstrip(" "))
    if " " in digits.rstrip(" ") or rep.ambiguity > 4:
        raise ValueError("a gap in the middle of the latitude")
    filled = digits.replace(" ", "0")
    lat = int(filled[:2]) + _blur(int(filled[2:]) / 100, rep.ambiguity) / 60
    d, m, h, sp, dc, se = (ord(c) - 28 for c in text[1:7])
    if min(d, m, h, sp, dc, se) < 0 or max(d, m, h, sp, dc, se) > 99:
        raise ValueError("not Mic-E numbers")
    if dest[4] >= "P":
        d += 100
    if 180 <= d <= 189:
        d -= 80
    elif d >= 190:
        d -= 190
    if m >= 60:
        m -= 60
    lon = d + _blur(m + h / 100, rep.ambiguity) / 60
    speed, course = sp * 10 + dc // 10, dc % 10 * 100 + se
    if speed >= 800:
        speed -= 800
    if course >= 400:
        course -= 400
    rep.kind = "position"
    rep.lat = lat if dest[3] >= "P" else -lat
    rep.lon = -lon if dest[5] >= "P" else lon
    rep.speed, rep.course = speed * KNOT, course % 360
    rep.symbol = text[8] + text[7]
    rep.mice = f"Custom-{7 - bits}" if custom and bits else MIC_E[bits]
    rest = text[9:]
    maker = rest[:1] if rest[:1] in ("]", ">", "`", "'") else ""       # which make of radio: not shown
    rest = rest[len(maker):]
    alt = re.match(r"([!-{]{3})\}", rest)
    if alt:
        rep.altitude = float(_base91(alt.group(1)) - 10000)
        rest = rest[4:]
    if maker in ("]", ">") and rest[-1:] in ("=", "^"):
        rest = rest[:-1]
    elif maker in ("`", "'") and rest[-2:-1] in ("_", "|", ":", "^", "*", "("):
        rest = rest[:-2]
    rep.text = rest.strip()
    return rep


def _message(rep: Report, text: str) -> Report:
    m = re.match(r":(.{9}):(.*)$", text, re.S)
    if not m:
        raise ValueError("not a message")
    rep.addressee, body = m.group(1).strip(), m.group(2)
    # Reply-acks (aprs.org/aprs11/replyacks.txt): a number field "{MM}AA" is message MM and also says
    # "I have your AA"; "{MM}" alone says the sender understands these. The ack repeats the whole
    # field ("ackMM}AA"), and an ack is matched by its MM whatever follows.
    reply = re.fullmatch(r"(ack|rej)([A-Za-z0-9]{1,5})(\}[A-Za-z0-9]{0,2})?\s*", body)
    if reply:
        rep.kind, rep.msgid, rep.text = reply.group(1), reply.group(2), ""
        return rep
    numbered = re.fullmatch(r"(.*)\{([A-Za-z0-9]{1,5})(?:(\})([A-Za-z0-9]{0,2}))?\s*", body, re.S)
    if numbered:
        body, rep.msgid = numbered.group(1), numbered.group(2)
        rep.reply_ack = numbered.group(4) or ""
        rep.echo = rep.msgid + (numbered.group(3) or "") + rep.reply_ack
    rep.kind = "bulletin" if rep.addressee.startswith("BLN") else "message"
    rep.text = body
    return rep


def _parse(rep: Report, dest: str, text: str) -> Report:
    kind, body = text[:1], text[1:]
    if kind in ("!", "="):
        rep.messaging = kind == "="
        return _position(rep, body)
    if kind in ("/", "@"):
        if not _TIME.match(body):
            raise ValueError("no time")
        rep.messaging, rep.timestamp = kind == "@", body[:7]
        return _position(rep, body[7:])
    if kind in ("`", "'", "\x1c", "\x1d"):
        return _mic_e(rep, dest, text)
    if kind == ":":
        return _message(rep, text)
    if kind == ">":
        if re.match(r"\d{6}z", body):
            rep.timestamp, body = body[:7], body[7:]
        rep.kind, rep.text = "status", body
        return rep
    if kind == ";":
        if len(text) < 18 or text[10] not in "*_" or not _TIME.match(text[11:18]):
            raise ValueError("not an object")
        rep.name, rep.alive, rep.timestamp = text[1:10].strip(), text[10] == "*", text[11:18]
        _position(rep, text[18:])
        rep.kind = "object"
        return rep
    if kind == ")":
        m = re.match(r"\)([^!_]{3,9})([!_])", text)
        if not m:
            raise ValueError("not an item")
        rep.name, rep.alive = m.group(1).strip(), m.group(2) == "!"
        _position(rep, text[m.end():])
        rep.kind = "item"
        return rep
    if kind == "_":
        if not re.match(r"\d{8}", body):
            raise ValueError("no time")
        rep.timestamp = body[:8]                        # month, day, hour, minute
        rep.text = _weather(rep, body[8:]).strip()
        rep.kind = "weather"
        return rep
    raise ValueError("not a format read here")


def parse_aprs(frame: Frame) -> Report:
    """What an APRS frame says. Anything not understood comes back as kind "other" with the
    information field as its text: this never raises."""
    text = _text(frame.info).rstrip("\r\n")
    try:
        if frame.control & 0xEF != UI or frame.pid != NO_LAYER_3:
            raise ValueError("not an APRS frame")       # a connection between two stations, say
        if text.startswith("}"):                        # a packet from the internet, put on the air by a gateway:
            inner = parse_tnc2(text[1:])                # }FROM>TO,TCPIP,GATEWAY*:the packet as it was written
            rep = parse_aprs(inner)
            if rep.kind == "other" and not rep.gate:
                raise ValueError("nothing known inside")
            rep.gate = rep.gate or frame.source
            return rep
        return _parse(Report(source=frame.source), frame.dest, text)
    except (ValueError, IndexError):
        return Report(source=frame.source, text=text)


# ----------------------------------------------------------------------------- APRS, writing

def position_info(lat: float, lon: float, symbol: str = "/-", comment: str = "",
                  messaging: bool = True) -> bytes:
    """A position without a timestamp, to a hundredth of a minute. `symbol` is the symbol
    table and code ("/-" a house, "/>" a car, "/[" a person). `messaging` says whether this
    station takes APRS messages ("=" instead of "!")."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("the position is not on the globe")
    if len(symbol) != 2 or not symbol.isascii() or not symbol.isprintable():
        raise ValueError("a symbol is two characters: table and code")
    text = comment.encode("utf-8")
    if len(text) > COMMENT_MAX or "\r" in comment or "\n" in comment:
        raise ValueError(f"the comment may be {COMMENT_MAX} bytes on one line")
    la, lo = round(abs(lat) * 6000), round(abs(lon) * 6000)     # hundredths of a minute
    where = (f"{la // 6000:02d}{la % 6000 // 100:02d}.{la % 100:02d}{'S' if lat < 0 else 'N'}{symbol[0]}"
             f"{lo // 6000:03d}{lo % 6000 // 100:02d}.{lo % 100:02d}{'W' if lon < 0 else 'E'}{symbol[1]}")
    return ("=" if messaging else "!").encode() + where.encode("ascii") + text


def _addressee(name: str) -> bytes:
    name = name.strip().upper()
    if not re.fullmatch(r"[A-Z0-9-]{1,9}", name):
        raise ValueError(f"{name!r} cannot be the addressee of a message")
    return f":{name:<9}:".encode("ascii")


def _msgid(msgid: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9]{1,5}(\}[A-Za-z0-9]{0,2})?", msgid):
        raise ValueError("a message number is one to five letters or digits")
    return msgid


def message_info(addressee: str, text: str, msgid: str = "") -> bytes:
    """A message to one station. With a msgid the other end is expected to acknowledge it."""
    body = text.encode("utf-8")
    if not body or len(body) > MESSAGE_MAX:
        raise ValueError(f"a message is 1 to {MESSAGE_MAX} bytes")
    if any(c in text for c in "{|~\r\n"):
        raise ValueError("a message may not contain { | ~ or a line break")
    return _addressee(addressee) + body + (("{" + _msgid(msgid)).encode("ascii") if msgid else b"")


def ack_info(addressee: str, msgid: str) -> bytes:
    """The acknowledgement of a message that came with a number."""
    return _addressee(addressee) + ("ack" + _msgid(msgid)).encode("ascii")


def object_info(name: str, lat: float, lon: float, symbol: str = "//", comment: str = "", alive: bool = True,
                when: float | None = None) -> bytes:
    """An object: something this station puts on everybody's map under a name of its own (a
    checkpoint, a net's meeting place, a hazard). `;NAME_____*DDHHMMz`, then the position as
    `position_info` writes it, then the comment. The name is 1 to 9 printable ASCII characters
    (capitals and small letters are different names; spaces at either end are dropped) and is
    padded to nine. `alive=False` writes `_` in place of `*`: the object is taken off the map.
    `when` is a Unix time, written as day, hour and minute UTC; left out, it is now.

    The symbol is "//" unless another is given: the primary table's plain red dot, a mark
    that claims to be nothing in particular. A comment that begins like "088/036" is read by
    every APRS program as the object's course and speed in knots."""
    import time                             # only this function needs the clock
    label = name.strip()
    if not 1 <= len(label) <= 9 or not label.isascii() or not label.isprintable():
        raise ValueError("an object's name is 1 to 9 printable ASCII characters")
    t = time.gmtime(time.time() if when is None else when)
    head = f";{label:<9}{'*' if alive else '_'}{t.tm_mday:02d}{t.tm_hour:02d}{t.tm_min:02d}z"
    return head.encode("ascii") + position_info(lat, lon, symbol, comment, messaging=False)[1:]


def aprs_frame(source: str, info: bytes, path: tuple[str, ...] | list[str] = ("WIDE1-1", "WIDE2-1"),
               dest: str = TOCALL) -> Frame:
    """The UI frame that carries one APRS packet."""
    return Frame(dest, source, list(path), bytes(info))


def parse_tnc2(line: str) -> Frame:
    """One line as an APRS-IS server (or a TNC's monitor) writes a packet,
    `SOURCE>DEST,PATH1,PATH2*,qAR,GATE:information`, as a UI frame that `parse_aprs` reads.
    ValueError for anything that is not a packet: an empty line, a comment (it begins with
    `#`), a line with no `>` before its first `:`, a source or destination that is not 1 to 9
    letters, digits and hyphens.

    What the internet adds to the path is DROPPED, because none of it is a digipeater and
    most of it cannot be written as an AX.25 address: the q construct (`qAR`, `qAC`, `qAo` and
    the like) with everything after it (the gateway or server that took the packet in), and
    the markers `TCPIP` and `TCPXX`. So are path entries that are not AX.25 addresses at all.
    What is left is the path the packet took by radio, at most MAX_DIGIS entries, in capitals,
    with `*` where a digipeater had repeated it; a packet that never was on the air has none.

    Source and destination are kept exactly as written (a Mic-E destination holds the
    latitude). The internet lets a station sign with a name no radio could send, such as
    `N0ABC-AB`: `parse_aprs` does not mind, but `Frame.encode()` refuses such a frame, as it
    refuses more than MAX_INFO bytes of information. The information is taken byte for byte
    when the line was read as Latin-1, and as UTF-8 when it holds characters Latin-1 lacks:
    either way `parse_aprs` shows the text the sender wrote. A third-party packet (`}` and
    another packet inside) is opened by `parse_aprs`, which reports the packet inside."""
    text = line.rstrip("\r\n")
    if not text.strip() or text.startswith("#"):
        raise ValueError("a comment or an empty line, not a packet")
    head, colon, info = text.partition(":")
    source, arrow, rest = head.partition(">")
    hops = rest.split(",")
    if not colon or not arrow:
        raise ValueError("not a packet: no SOURCE>DEST: at the start")
    for name in (source, hops[0]):
        if not re.fullmatch(r"[A-Za-z0-9-]{1,9}", name):
            raise ValueError(f"{name!r} is not a station's name")
    path: list[str] = []
    for hop in hops[1:]:
        if re.fullmatch(r"q[A-Z][A-Za-z]", hop):        # from here on it is the internet's own account
            break
        m = _ADDRESS.match(hop.upper())
        if m and int(m.group(2) or 0) <= 15 and m.group(1) not in ("TCPIP", "TCPXX"):
            path.append(hop.upper())
    try:
        data = info.encode("latin-1")
    except UnicodeEncodeError:
        data = info.encode("utf-8")
    return Frame(hops[0], source, path[:MAX_DIGIS], data)


# ----------------------------------------------------------------------------- digipeating
# A digipeater sends again what it hears, once, so that stations out of each other's reach
# can still hear one another: at an event, or where there is no permanent digipeater.
#   FILL-IN   repeats only packets that ask for it by WIDE1-1 as their first unused hop (what
#             a mobile's first hop asks for), putting this station's callsign in its place;
#   WIDE      also acts on WIDEn-N anywhere it is the next hop, counting N down.
# Either kind also repeats a packet that names this station's own callsign as the next hop.
DIGI_OFF, DIGI_FILL, DIGI_WIDE = "", "fill", "wide"
DIGI_AGAIN_S = 30.0             # the same packet heard again within this time is not repeated again
_WIDE = re.compile(r"WIDE([1-7])-([1-7])$")


def digipeat(frame: Frame, mycall: str, mode: str = DIGI_FILL) -> Frame | None:
    """The frame to send in answer to one heard, or None when this station should not
    repeat it: it has no unused hop left, the next hop is not ours to take, it is our own, or
    we have repeated it already (our callsign is in its path)."""
    me = mycall.upper().strip()
    if not me or mode not in (DIGI_FILL, DIGI_WIDE) or frame.control != UI:
        return None
    if frame.source.upper() == me or any(h.rstrip("*").upper() == me and h.endswith("*") for h in frame.path):
        return None
    path = list(frame.path)
    i = next((k for k, h in enumerate(path) if not h.endswith("*")), None)       # the first hop not yet used
    if i is None:
        return None
    hop = path[i].upper()
    m = _WIDE.match(hop)
    if hop == me:
        path[i] = me + "*"
    elif hop == "WIDE1-1":
        path[i] = me + "*"                      # a fill-in digipeater takes the place of WIDE1-1
    elif m and mode == DIGI_WIDE:
        left = int(m.group(2)) - 1
        rest = [f"WIDE{m.group(1)}-{left}"] if left else [f"WIDE{m.group(1)}*"]
        path[i:i + 1] = [me + "*"] + rest
    else:
        return None
    if len(path) > MAX_DIGIS:
        return None
    return Frame(frame.dest, frame.source, path, frame.info, frame.control, frame.pid, frame.command)


class Dupes:
    """Remembers what has been repeated lately, so that a packet coming round again by
    another digipeater is not sent a second time."""

    def __init__(self, again_s: float = DIGI_AGAIN_S):
        self.again_s = again_s
        self._seen: dict[tuple, float] = {}

    def fresh(self, frame: Frame, now: float) -> bool:
        """True the first time a packet (who from, who to, what it says) is seen in a while."""
        self._seen = {k: t for k, t in self._seen.items() if now - t < self.again_s}
        key = (frame.source.upper(), frame.dest.upper(), bytes(frame.info))
        if key in self._seen:
            return False
        self._seen[key] = now
        return True


def via_space_station(frame: Frame) -> bool:
    """True when a packet came down from the International Space Station's digipeater."""
    return any(h.endswith("*") and h.rstrip("*").upper().split("-")[0] in ("RS0ISS", "NA1SS", "ARISS")
               for h in frame.path)
