"""NOAA Weather Radio's alert bursts (SAME, Specific Area Message Encoding).

Before the voice of an alert, a weather radio transmitter (and every broadcast station that
relays the Emergency Alert System) sends a short data burst three times: a header that says
who issued the alert, what it is, which counties it is for, for how long, when it was
issued and by which station. After the voice it sends `NNNN`, three times as well. This
module reads those bursts out of receive audio at 12 kHz and says in plain words what they
mean. It also makes them, for the tests.

The signal is audio FSK at 520.83 bits a second: a one is 2083.3 Hz (four cycles to a bit),
a zero 1562.5 Hz (three cycles). Bytes go least-significant bit first with no start or stop
bits. Each burst is sixteen bytes of 0xAB and then plain ASCII:

    ZCZC-ORG-EEE-PSSCCC-PSSCCC+TTTT-JJJHHMM-LLLLLLLL-

There is no checksum: sending it three times is the only protection, so the three are put
together byte by byte, two out of three, before anything is reported.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .dsp import FS

BAUD = 3125.0 / 6.0             # 520.83 bits a second
MARK = 6250.0 / 3.0             # Hz, a one
SPACE = 1562.5                  # Hz, a zero
SPB = FS / BAUD                 # 23.04 samples to a bit
PREAMBLE = bytes([0xAB]) * 16
GAP_S = 1.0                     # silence after each burst
MAX_TEXT = 252                  # the longest header: 31 areas (268 bytes with the preamble)

ORIGINATORS = {
    "EAS": "Broadcast station or cable system",
    "CIV": "Civil authorities",
    "WXR": "National Weather Service",
    "PEP": "Primary Entry Point system",
}
_FROM = {                       # how summary() names them
    "EAS": "a broadcast station or cable system",
    "CIV": "civil authorities",
    "WXR": "the National Weather Service",
    "PEP": "the national Primary Entry Point system",
}

# The event codes of 47 CFR 11.31, then the ones weather radio uses besides (the last two
# groups: they are in the Weather Service's own list, not the FCC's).
EVENTS = {
    "EAN": "Emergency Action Notification", "EAT": "Emergency Action Termination",
    "NIC": "National Information Center", "NPT": "National Periodic Test",
    "RMT": "Required Monthly Test", "RWT": "Required Weekly Test",
    "ADR": "Administrative Message", "AVA": "Avalanche Watch", "AVW": "Avalanche Warning",
    "BLU": "Blue Alert", "BZW": "Blizzard Warning", "CAE": "Child Abduction Emergency",
    "CDW": "Civil Danger Warning", "CEM": "Civil Emergency Message", "CFA": "Coastal Flood Watch",
    "CFW": "Coastal Flood Warning", "DMO": "Practice/Demo Warning", "DSW": "Dust Storm Warning",
    "EQW": "Earthquake Warning", "EVI": "Evacuation Immediate", "EWW": "Extreme Wind Warning",
    "FFA": "Flash Flood Watch", "FFS": "Flash Flood Statement", "FFW": "Flash Flood Warning",
    "FLA": "Flood Watch", "FLS": "Flood Statement", "FLW": "Flood Warning", "FRW": "Fire Warning",
    "HLS": "Hurricane Statement", "HMW": "Hazardous Materials Warning", "HUA": "Hurricane Watch",
    "HUW": "Hurricane Warning", "HWA": "High Wind Watch", "HWW": "High Wind Warning",
    "LAE": "Local Area Emergency", "LEW": "Law Enforcement Warning",
    "MEP": "Missing and Endangered Persons", "NMN": "Network Message Notification",
    "NUW": "Nuclear Power Plant Warning", "RHW": "Radiological Hazard Warning",
    "SMW": "Special Marine Warning", "SPS": "Special Weather Statement",
    "SPW": "Shelter in Place Warning", "SQW": "Snow Squall Warning", "SSA": "Storm Surge Watch",
    "SSW": "Storm Surge Warning", "SVA": "Severe Thunderstorm Watch",
    "SVR": "Severe Thunderstorm Warning", "SVS": "Severe Weather Statement", "TOA": "Tornado Watch",
    "TOE": "911 Telephone Outage Emergency", "TOR": "Tornado Warning", "TRA": "Tropical Storm Watch",
    "TRW": "Tropical Storm Warning", "TSA": "Tsunami Watch", "TSW": "Tsunami Warning",
    "VOW": "Volcano Warning", "WSA": "Winter Storm Watch", "WSW": "Winter Storm Warning",

    "BHW": "Biological Hazard Warning", "BWW": "Boil Water Warning", "CHW": "Chemical Hazard Warning",
    "CWW": "Contaminated Water Warning", "DBA": "Dam Watch", "DBW": "Dam Break Warning",
    "DEW": "Contagious Disease Warning", "EVA": "Evacuation Watch", "FCW": "Food Contamination Warning",
    "FSW": "Flash Freeze Warning", "FZW": "Freeze Warning", "IBW": "Iceberg Warning",
    "IFW": "Industrial Fire Warning", "LSW": "Land Slide Warning", "POS": "Power Outage Statement",
    "WFA": "Wild Fire Watch", "WFW": "Wild Fire Warning",

    "NAT": "National Audible Test", "NST": "National Silent Test", "TXB": "Transmitter Backup On",
    "TXF": "Transmitter Carrier Off", "TXO": "Transmitter Carrier On", "TXP": "Transmitter Primary On",
}
_LAST_LETTER = {"W": "warning", "A": "watch", "E": "emergency", "S": "statement"}

# The SS of a location code: the state's FIPS number, and the sea areas of 47 CFR 11.31(f).
STATES = {
    "01": "Alabama", "02": "Alaska", "04": "Arizona", "05": "Arkansas", "06": "California",
    "08": "Colorado", "09": "Connecticut", "10": "Delaware", "11": "District of Columbia",
    "12": "Florida", "13": "Georgia", "15": "Hawaii", "16": "Idaho", "17": "Illinois",
    "18": "Indiana", "19": "Iowa", "20": "Kansas", "21": "Kentucky", "22": "Louisiana",
    "23": "Maine", "24": "Maryland", "25": "Massachusetts", "26": "Michigan", "27": "Minnesota",
    "28": "Mississippi", "29": "Missouri", "30": "Montana", "31": "Nebraska", "32": "Nevada",
    "33": "New Hampshire", "34": "New Jersey", "35": "New Mexico", "36": "New York",
    "37": "North Carolina", "38": "North Dakota", "39": "Ohio", "40": "Oklahoma", "41": "Oregon",
    "42": "Pennsylvania", "44": "Rhode Island", "45": "South Carolina", "46": "South Dakota",
    "47": "Tennessee", "48": "Texas", "49": "Utah", "50": "Vermont", "51": "Virginia",
    "53": "Washington", "54": "West Virginia", "55": "Wisconsin", "56": "Wyoming",
    "60": "American Samoa", "64": "Micronesia", "66": "Guam", "68": "Marshall Islands",
    "69": "Northern Mariana Islands", "70": "Palau", "72": "Puerto Rico",
    "74": "U.S. Minor Outlying Islands", "78": "U.S. Virgin Islands",
    "57": "Pacific coastal waters", "58": "Alaskan waters", "59": "Hawaiian waters",
    "61": "American Samoa waters", "65": "Mariana Islands waters",
    "73": "Atlantic waters north of Currituck Beach Light",
    "75": "Atlantic and Caribbean waters south of Currituck Beach Light", "77": "Gulf of Mexico",
    "91": "Lake Superior", "92": "Lake Michigan", "93": "Lake Huron", "94": "Lake St. Clair",
    "96": "Lake Erie", "97": "Lake Ontario", "98": "St. Lawrence River",
}
PARTS = {0: "", 1: "northwest", 2: "north", 3: "northeast", 4: "west", 5: "central", 6: "east",
         7: "southwest", 8: "south", 9: "southeast"}

_HEADER = re.compile(rb"ZCZC-([A-Z]{3})-([A-Z]{3})((?:-\d{6}){1,31})\+(\d{2})(\d{2})-(\d{3})(\d{2})(\d{2})"
                     rb"-([ -,.-~]{8})-")
_START = {b"ZCZC": "alert", b"NNNN": "end"}


def event_name(code: str) -> str:
    """The plain name of an event code. One that is not in the table is still named after its
    last letter, as the rules intend: W a warning, A a watch, E an emergency, S a statement."""
    if code in EVENTS:
        return EVENTS[code]
    return f"Unknown {_LAST_LETTER.get(code[-1:], 'event')} ({code})"


@dataclass(frozen=True)
class Area:
    """One PSSCCC location code."""
    code: str                   # the six digits as sent
    part: int                   # 0 = all of the county, 1 to 9 = a ninth of it (PARTS)
    state: str                  # two digits: the state's FIPS number
    county: str                 # three digits; 000 = the whole state
    state_name: str             # '' if the number is not in STATES

    @property
    def part_name(self) -> str:
        return PARTS.get(self.part, "")


@dataclass
class Alert:
    raw: str                                    # the header as sent, or NNNN
    kind: str = "alert"                         # "alert", or "end" for the end of the message
    originator: str = ""                        # EAS, CIV, WXR or PEP
    originator_name: str = ""
    event: str = ""                             # TOR, SVR, RWT ...
    event_name: str = ""
    areas: list[Area] = field(default_factory=list)
    duration_min: int = 0                       # how long it is in force, from TTTT (hours, minutes)
    day: int = 0                                # issued: day of the year, 1 to 366 ...
    hour: int = 0                               # ... and the time, UTC
    minute: int = 0
    station: str = ""                           # who sent it, such as KJKL/NWS

    def summary(self) -> str:
        """One or two plain sentences."""
        if self.kind == "end":
            return "End of the alert message."
        who = _FROM.get(self.originator, f"originator {self.originator}")
        return (f"{self.event_name} from {who} (station {self.station}), for {self._where()}, "
                f"for {self._how_long()} from {self.hour:02d}:{self.minute:02d} UTC on day {self.day}.")

    def _where(self) -> str:
        if any(a.code[1:] == "00000" for a in self.areas):
            return "the whole United States"
        names: list[str] = []
        for a in self.areas:
            name = a.state_name or f"state number {a.state}"
            if name not in names:
                names.append(name)
        states = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        if len(self.areas) == 1:
            return f"all of {states}" if self.areas[0].county == "000" else f"1 area in {states}"
        return f"{len(self.areas)} areas in {states}"

    def _how_long(self) -> str:
        h, m = divmod(self.duration_min, 60)
        parts = ([f"{h} hour" + ("s" if h != 1 else "")] if h else []) + \
                ([f"{m} minute" + ("s" if m != 1 else "")] if m or not h else [])
        return " ".join(parts)


def parse(header: str | bytes) -> Alert | None:
    """The header (or NNNN) as an Alert, or None unless every part of it is in order."""
    raw = header.encode("latin-1", "replace") if isinstance(header, str) else bytes(header)
    if raw == b"NNNN":
        return Alert(raw="NNNN", kind="end")
    m = _HEADER.fullmatch(raw)
    if m is None:
        return None
    org, eee = m.group(1).decode(), m.group(2).decode()
    dur_h, dur_m, day, hour, minute = (int(m.group(i)) for i in (4, 5, 6, 7, 8))
    if dur_m > 59 or not 1 <= day <= 366 or hour > 23 or minute > 59:
        return None
    areas = [Area(code=c, part=int(c[0]), state=c[1:3], county=c[3:], state_name=STATES.get(c[1:3], ""))
             for c in m.group(3).decode()[1:].split("-")]
    return Alert(raw=raw.decode("latin-1"), originator=org, originator_name=ORIGINATORS.get(org, ""),
                 event=eee, event_name=event_name(eee), areas=areas, duration_min=dur_h * 60 + dur_m,
                 day=day, hour=hour, minute=minute, station=m.group(9).decode("latin-1").strip())


# ---- making the bursts -------------------------------------------------------------------
def burst(text: str | bytes, level: float = 0.5) -> np.ndarray:
    """One burst as audio: the preamble, then the text."""
    data = PREAMBLE + (text.encode("latin-1") if isinstance(text, str) else bytes(text))
    bits = np.unpackbits(np.frombuffer(data, dtype=np.uint8), bitorder="little")
    n = int(np.ceil(len(bits) * SPB))
    hz = np.where(bits[(np.arange(n) / SPB).astype(np.int64)], MARK, SPACE)
    return (level * np.sin(2 * np.pi * np.cumsum(hz) / FS)).astype(np.float32)


def _three(text: str | bytes, level: float) -> np.ndarray:
    one = np.concatenate([burst(text, level), np.zeros(int(GAP_S * FS), dtype=np.float32)])
    return np.concatenate([one, one, one])


def encode(header: str, level: float = 0.5) -> np.ndarray:
    """The header as it is sent: three bursts, each followed by a second of silence."""
    return _three(header, level)


def encode_eom(level: float = 0.5) -> np.ndarray:
    """The end of the message: NNNN three times, the same way."""
    return _three(b"NNNN", level)


# ---- reading them ------------------------------------------------------------------------
NWIN = 23                       # samples the tone detectors look at: one bit
CHUNK = 600                     # audio is worked through in pieces of this size (50 ms), counted
                                # from the first sample, so the result cannot depend on the caller's
TLEN = int(round(32 * SPB))     # the preamble is looked for as four of its bytes
BYTE = int(round(8 * SPB)) + 6  # samples in which the next byte of a preamble must begin
LIKE = 0.62                     # how like four preamble bytes the tones must be (1 = exactly)
QUIET = 0.35                    # a byte this weak beside the preamble's tones is the end of the burst
LOOP = 0.25                     # how much of a measured timing error is taken out at each bit edge
LOST = 24                       # bytes after which a preamble with no ZCZC or NNNN is given up
WAIT_S = 2.75                   # a burst may be this late (plus a burst's length, for a lost one)

_n = np.arange(NWIN)
_KERNEL = np.stack([np.cos(2 * np.pi * MARK * _n / FS), np.sin(2 * np.pi * MARK * _n / FS),
                    np.cos(2 * np.pi * SPACE * _n / FS), np.sin(2 * np.pi * SPACE * _n / FS)], axis=1)
_PRE_BITS = np.unpackbits(np.frombuffer(PREAMBLE[:4], dtype=np.uint8), bitorder="little").astype(bool)


def _tones(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How strong each tone is over the NWIN samples ending at each sample of x (which begins
    with NWIN - 1 samples of history). Neither depends on the tone's phase."""
    v = sliding_window_view(x, NWIN) @ _KERNEL
    return np.hypot(v[:, 0], v[:, 1]), np.hypot(v[:, 2], v[:, 3])


def _template() -> tuple[np.ndarray, float]:
    """What four preamble bytes look like as mark strength minus space strength, and how far
    the first bit's start is from the template's first sample (a fraction of a sample)."""
    m, s = _tones(np.concatenate([np.zeros(NWIN - 1), burst(PREAMBLE[:6], 1.0).astype(np.float64)]))
    start = 8 * SPB + (NWIN - 2) / 2            # where a byte begins, as the detectors see it
    first = int(round(start))
    t = (m - s)[first:first + TLEN]
    return t / np.sqrt((t * t).sum()), start - first


_TEMPLATE, _T_OFF = _template()


class _Burst:
    """The burst being read."""

    def __init__(self, start: int, c: float, mark: float, space: float):
        self.start = start          # where its preamble was found
        self.c = c                  # the middle of the next bit
        self.mark, self.space = mark, space     # the level of each tone in the preamble
        self.prev = True            # the bit before: the preamble byte ends on a one
        self.seen = bytearray()     # bytes since the preamble was found, until the text begins
        self.text: bytearray | None = None
        self.kind = ""


def _vote(texts: list[bytes]) -> bytes | None:
    """Three bursts put together: each bit is what two of the three say. Past the end of the
    shortest, the other two must agree."""
    out = bytearray()
    for i in range(sorted(len(t) for t in texts)[1]):
        col = [t[i] for t in texts if len(t) > i]
        if len(col) == 3:
            a, b, c = col
            out.append((a & b) | (a & c) | (b & c))
        elif col[0] == col[1]:
            out.append(col[0])
        else:
            return None
    return bytes(out)


class Decoder:
    """Finds the bursts in a stream of 12 kHz audio. feed() takes blocks of any size and
    returns the alerts completed by that block: a header once its three bursts are in (or
    once it is clear no more are coming), and the end of the message the same way."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self._pend = np.zeros(0)                # audio that is not a whole chunk yet
        self._hist = np.zeros(NWIN - 1)
        self._m = np.zeros(0)                   # mark and space strength, sample by sample ...
        self._s = np.zeros(0)
        self._nc = np.zeros(0)                  # ... and how like a preamble the TLEN after each is
        self._base = 0                          # which sample of the stream those arrays begin at
        self._pos = 0                           # no preamble begins before this
        self._burst: _Burst | None = None
        self._group: list[bytes] = []           # the bursts of the alert being collected
        self._kind = ""
        self._deadline = 0                      # a burst found after this belongs to another alert

    def feed(self, audio: np.ndarray) -> list[Alert]:
        out: list[Alert] = []
        buf = np.concatenate([self._pend, np.asarray(audio, dtype=np.float64).ravel()])
        whole = len(buf) - len(buf) % CHUNK
        for i in range(0, whole, CHUNK):
            self._chunk(buf[i:i + CHUNK], out)
        self._pend = buf[whole:]
        return out

    def flush(self) -> list[Alert]:
        """The audio has ended (a recording, say): report what is still being waited for."""
        out = self.feed(np.zeros(CHUNK - len(self._pend) + 4 * CHUNK))
        if self._burst is not None and self._burst.text is not None:
            self._finish(out)
        self._burst = None
        self._resolve(out)
        return out

    # ---- the tones ----
    def _chunk(self, x: np.ndarray, out: list[Alert]) -> None:
        x = np.concatenate([self._hist, x])
        self._hist = x[-(NWIN - 1):]
        m, s = _tones(x)
        self._m = np.concatenate([self._m, m])
        self._s = np.concatenate([self._s, s])
        seg = self._m[len(self._nc):] - self._s[len(self._nc):]
        if len(seg) >= TLEN:
            total = np.cumsum(np.concatenate([[0.0], seg * seg]))
            energy = total[TLEN:] - total[:-TLEN]
            there = energy > 1e-10 * total[-1]      # under that it is silence, and rounding error
            like = np.correlate(seg, _TEMPLATE, "valid") / np.sqrt(np.where(there, energy, 1.0))
            self._nc = np.concatenate([self._nc, np.where(there, like, 0.0)])
        while True:
            if self._burst is not None:
                got = self._read_byte()
                if got is None:
                    break
                self._on_byte(got[0], got[1], out)
            elif not self._hunt(out):
                break
        keep = self._pos - 1 if self._burst is None else self._burst.start - 1
        drop = min(keep - self._base, len(self._nc))
        if drop > 0:
            self._m, self._s, self._nc = self._m[drop:], self._s[drop:], self._nc[drop:]
            self._base += drop

    # ---- looking for a preamble ----
    def _hunt(self, out: list[Alert]) -> bool:
        """True once a preamble is found (a burst is then being read); False when more audio
        is needed. A place counts when it is like enough and no place within the next byte
        is more like: the preamble repeats, so that settles which byte it is too."""
        end = self._base + len(self._nc) - BYTE
        while self._pos < end:
            hits = np.flatnonzero(self._nc[self._pos - self._base:end - self._base] > LIKE)
            if len(hits) == 0:
                self._pos = end
                break
            p = self._pos + int(hits[0])
            better = int(np.argmax(self._nc[p - self._base:p - self._base + BYTE + 1]))
            if better:
                self._pos = p + better
                continue
            self._late(p, out)
            self._lock(p)
            return True
        self._late(self._pos, out)
        return False

    def _lock(self, p: int) -> None:
        """Begin reading at the preamble found at p. Its ones and zeros give the level of
        each tone, so that a receiver which passes one better than the other does no harm."""
        centres =np.rint(p - self._base + _T_OFF + (np.arange(32) + 0.5) * SPB).astype(np.int64)
        mark = float(self._m[centres[_PRE_BITS]].mean())
        space = float(self._s[centres[~_PRE_BITS]].mean())
        floor = 0.1 * max(mark, space) + 1e-12  # one tone may be far weaker, but not nothing
        self._burst = _Burst(p, p + _T_OFF + 32.5 * SPB, max(mark, floor), max(space, floor))

    # ---- reading a burst ----
    def _read_byte(self) -> tuple[int, float] | None:
        """The next byte and how strong it was beside the preamble (about 1 for a good one),
        or None if its audio is not all in yet. The bit clock is nudged at every change of
        bit: half a bit back from the middle of the new one the two tones should be level."""
        b = self._burst
        if int(b.c + 8 * SPB) + 2 - self._base >= len(self._m):
            return None
        m, s, base = self._m, self._s, self._base
        value, strength = 0, 0.0
        for k in range(8):
            i = int(round(b.c)) - base
            v = m[i] / b.mark - s[i] / b.space
            bit = v > 0
            if bit != b.prev:
                j = int(round(b.c - SPB / 2)) - base
                edge = (m[j] / b.mark - s[j] / b.space) * (1.0 if b.prev else -1.0)
                b.c += LOOP * min(max(edge, -0.5), 0.5) * SPB / 2      # still the old bit: we are early
            b.prev = bit
            value |= int(bit) << k
            strength += abs(v)
            b.c += SPB
        return value, strength / 8

    def _on_byte(self, value: int, strength: float, out: list[Alert]) -> None:
        b = self._burst
        if strength < QUIET:
            if b.text is None:
                self._give_up()
            else:
                b.c -= 8 * SPB
                self._finish(out)
        elif b.text is None:
            b.seen.append(value)
            last = bytes(b.seen[-4:])
            if len(last) == 4 and last[0] != PREAMBLE[0]:      # preamble, N, N, N is NNNN a byte early
                for word, kind in _START.items():
                    if sum(x == y for x, y in zip(last, word)) >= 3:
                        b.text, b.kind = bytearray(last), kind  # one wrong letter is left to the vote
            if b.text is None and len(b.seen) >= LOST:
                self._give_up()
            elif b.kind == "end":
                self._finish(out)
        else:
            b.text.append(value)
            if len(b.text) >= MAX_TEXT or _HEADER.fullmatch(b.text):
                self._finish(out)

    def _give_up(self) -> None:
        """It was not a burst: look again from just after where it seemed to begin."""
        self._pos = self._burst.start + BYTE + 1
        self._burst = None

    def _finish(self, out: list[Alert]) -> None:
        b, self._burst = self._burst, None
        end = int(b.c)
        self._pos = max(self._pos, end)
        if self._group and self._kind != b.kind:
            self._resolve(out)
        self._group.append(bytes(b.text))
        self._kind = b.kind
        self._deadline = end + (end - b.start) + int(WAIT_S * FS)
        if len(self._group) == 3:
            self._resolve(out)

    # ---- putting the bursts together ----
    def _late(self, at: int, out: list[Alert]) -> None:
        if self._group and at > self._deadline:
            self._resolve(out)

    def _resolve(self, out: list[Alert]) -> None:
        texts, self._group = self._group, []
        tries = ([_vote(texts)] if len(texts) == 3 else []) + texts
        for text in tries:
            alert = parse(text) if text else None
            if alert is not None:
                out.append(alert)
                return
