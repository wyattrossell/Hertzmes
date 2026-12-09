"""DX spots: what other operators say they are hearing right now, and where.

Three places they come from.

THE DX CLUSTER is a network of volunteer-run nodes (DX Spider, AR-Cluster, CC Cluster) that
pass each other one-line reports, "spots": who heard whom on which frequency. A program
connects to one node over the internet as a telnet user would, gives a callsign when the node
asks for one, and is then sent every spot as a line of text:

    DX de K1ABC:     14025.0  DL1XYZ       CW 599 up 1                    1234Z

`Client` does that on a thread of its own. WHAT LEAVES THE COMPUTER: the station callsign,
once, in answer to the node's log-in prompt, and after that only empty lines (one every few
minutes, so that the node does not take the connection for dead). `Client._send` refuses
anything else, whoever asks: no spot, no command and no announcement can go out from here.
Nothing is sent to something that has not asked for a callsign the way a node does.

PARKS ON THE AIR publishes the activations going on as a public list (`POTA_URL`). `Poller`
reads it every two minutes while it is switched on. Nothing about the operator is sent.

SUMMITS ON THE AIR: its list is NOT read. The terms of its API (api-db2.sota.org.uk/docs, read
2026-12-08) say that software has to be approved by the SOTA management team before it may
connect, that a point of contact must be named to them, and that the address this program
was first meant to use is withdrawn. So there is no address for it here (`SOTA_URL` is empty)
and nothing connects; `summit_spots` reads the layout that address used to answer with, for the
day the approval is there. Until then a summit shows up when somebody names it in a cluster
spot (`reference`).

`Hub` joins the three to one `Store` (the newest spot of each station on each band, ageing
out) and marks each spot NEW COUNTRY or NEW BAND against the log (`tracker.Worked`).
No Qt here: what the threads deliver waits in the hub until `Hub.drain()` is called on the
thread the screens live on.

Where the facts came from.
- The log-in prompts: three public nodes (one of each kind of software) were connected to on
  2026-12-08 and what they said first was read; NOTHING was sent to them. All three end their
  greeting with `login: ` and no line ending; one also says `Please enter your call:` on a line
  of its own before that. No log-in was ever made: what a node says AFTER the callsign, the
  exact look of its spot lines, and that an empty line keeps a connection alive, are FROM
  MEMORY and have only met `tests/cluster_server.py`.
- The Parks on the Air list: fetched once that day; the field names in `park_spots` are the
  ones it had (activator, frequency in kHz as text, mode, reference, name, spotTime in UTC,
  spotter, comments, invalid).
- The Summits on the Air layout: the one record the withdrawn address still answers with
  (activatorCallsign, frequency, mode, associationCode, summitCode, summitDetails, timeStamp,
  callsign, comments). That the frequency is in MHz is FROM MEMORY.
"""

from __future__ import annotations

import calendar
import functools
import json
import queue
import re
import select
import socket
import threading
import time
import urllib.request
from dataclasses import dataclass, replace

from . import __version__, bandplan, timesync
from .geo import BANDS, band_for

CLUSTER, POTA, SOTA = "cluster", "pota", "sota"          # where a spot came from
DX, PARK, SUMMIT = "dx", "park", "summit"                # what kind of spot it is
NEW_COUNTRY, NEW_BAND = "NEW COUNTRY", "NEW BAND"

ADDR = "dxc.ve7cc.net:23"       # the node used until the operator names another (VE7CC-1, CC Cluster)
PORT = 23                       # ... and the port when an address names none: telnet's own
POTA_URL = "https://api.pota.app/spot/activator"
SOTA_URL = ""                   # none: see the top of this file
SOTA_WHY = ("Summits on the Air does not let a program read its list of spots until its management team has "
            "approved that program (the terms of its API, read 2026-12-08). Hertzmes has not asked yet, so it does "
            "not connect there. Until then a summit shows here when somebody names it in a DX cluster spot: "
            "choose SUMMITS in the KIND box to see only those.")

# every setting this module and its page use, with the value a missing one has
DEFAULTS = {"cluster_on": False, "cluster_addr": ADDR, "cluster_told": "", "cluster_alert": False,
            "pota_spots": False, "pota_url": "", "sota_spots": False, "sota_url": SOTA_URL,
            "spots_band": "", "spots_kind": "", "spots_age_min": 30, "spots_needed": False}

LIFE_S = 3600.0                 # a spot is forgotten after this long
ALERT_REPEAT_S = 3600.0         # the same station is not alerted for again within this time
POLL_S, POLL_LEAST_S = 120.0, 60.0      # how often a public list is read, and the least that may be asked for
LINE_MAX = 600                  # characters: a longer line is thrown away unread
RETRY_S, RETRY_MAX_S = 5.0, 300.0       # wait before trying again: doubled after each failure, up to the cap
STEADY_S = 60.0                 # a connection that lasted this long puts the wait back to RETRY_S
CONNECT_S = 10.0                # how long one address is given to answer
GREETING_S = 25.0               # how long a node is given to ask for the callsign
ANSWER_QUIET_S = 0.3            # a prompt is answered once the node has been quiet this long after it
PROMPT_QUIET_S = 2.0            # a prompt that ended its line counts once the node has been quiet this long
LOGIN_S = 4.0                   # after the callsign: this long without a complaint counts as logged in
KEEPALIVE_S = 300.0             # an empty line is sent this often
IDLE_S = 900.0                  # a node that has said nothing for this long is taken as gone
STOP_S = 1.5                    # the longest stop() waits for a thread
ADDRESSES = 4
_TICK = 0.25


def setting(settings, key: str):
    """A stored setting, or this module's own default for one that was never stored."""
    value = settings.get(key)
    return DEFAULTS.get(key) if value is None else value


# ---- one spot -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Spot:
    call: str                   # the station spotted
    freq: int                   # Hz
    spotter: str = ""           # who says so ("-#" at the end: a machine listening, not a person)
    comment: str = ""
    when: float = 0.0           # UTC seconds
    source: str = CLUSTER       # CLUSTER | POTA | SOTA: where it came from
    kind: str = DX              # DX | PARK | SUMMIT
    ref: str = ""               # the park or summit reference: "US-1234", "W4C/CM-001"
    ref_name: str = ""          # what the park or summit is called
    mode: str = ""              # CW, SSB, FT8, FT4, RTTY, PSK, JS8, SSTV, DIGI, FM, AM, or "" (cannot tell)
    guess: bool = False         # the mode is only where in the band it is, nobody said it
    gone: bool = False          # the list says this station has stopped (QRT): it is taken out, not kept
    needed: str = ""            # NEW_COUNTRY | NEW_BAND | "", against the log (set by the hub)
    country: str = ""           # the DXCC entity (set by the hub)

    @property
    def band(self) -> str:
        return band_for(self.freq)

    @property
    def key(self) -> tuple:
        """One spot is kept for each station on each band."""
        return self.call, self.band or f"{self.freq // 1_000_000} MHz"

    @property
    def khz(self) -> str:
        return f"{self.freq / 1000:.1f}"

    @property
    def mode_text(self) -> str:
        return self.mode + ("?" if self.mode and self.guess else "")


_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SPOT = re.compile(r"^DX\s+de\s+(?P<by>[A-Z0-9/#_-]{3,16}?)(?::\s*|\s+)(?P<khz>\d{3,9}(?:[.,]\d{1,3})?)\s+"
                   r"(?P<dx>[A-Z0-9/]{3,14})(?:\s+(?P<rest>.*))?$", re.I)
_TAIL = re.compile(r"^(?P<comment>.*?)\s*(?<![0-9A-Za-z])(?P<hhmm>[0-2]\d[0-5]\d)Z(?:\s+(?P<grid>[A-R]{2}\d{2}|[A-Z]{2}))?\s*$",
                   re.I)
_PARK_REF = re.compile(r"(?<![A-Z0-9/-])([A-Z]{1,2}-\d{4,5})(?![A-Z0-9-])")
_PARK_ANY = re.compile(r"(?<![A-Z0-9/-])([A-Z0-9]{1,4}-\d{4,5})(?![A-Z0-9-])")
_SUMMIT_REF = re.compile(r"(?<![A-Z0-9/-])([A-Z0-9]{1,3}/[A-Z]{2}-\d{3})(?![0-9])")
_MODE_WORDS = (("FT8", r"\bFT-?8\b"), ("FT4", r"\bFT-?4\b"), ("CW", r"\bCW\b|\b\d{1,2}\s*WPM\b"),
               ("RTTY", r"\bRTTY\b|\bFSK\b"), ("PSK", r"\bB?PSK(?:31|63|125)?\b"), ("JS8", r"\bJS8(?:CALL)?\b"),
               ("SSTV", r"\bSSTV\b"), ("SSB", r"\bSSB\b|\bUSB\b|\bLSB\b|\bPHONE\b"), ("FM", r"\bFM\b"),
               ("AM", r"\bAM\b"), ("DIGI", r"\bDIGI(?:TAL)?\b|\bDATA\b|\bMFSK\b|\bOLIVIA\b|\bVARA\b|\bFT2\b"))
_MODE_WORDS = tuple((mode, re.compile(pattern, re.I)) for mode, pattern in _MODE_WORDS)
_KNOWN_MODES = {"CW", "SSB", "FT8", "FT4", "RTTY", "PSK", "JS8", "SSTV", "DIGI", "FM", "AM"}
_SAME_AS = {"USB": "SSB", "LSB": "SSB", "PHONE": "SSB", "PSK31": "PSK", "PSK63": "PSK", "BPSK": "PSK",
            "DATA": "DIGI", "DIGITAL": "DIGI", "FSK": "RTTY", "JS8CALL": "JS8", "DV": "FM", "C4FM": "FM", "DMR": "FM"}


def looks_like_callsign(text: str) -> bool:
    text = (text or "").upper()
    return (3 <= len(text) <= 14 and bool(re.fullmatch(r"[A-Z0-9/]+", text)) and any(c.isdigit() for c in text)
            and any(c.isalpha() for c in text) and not text.startswith("/") and not text.endswith("/"))


@functools.lru_cache(maxsize=None)
def _plan(name: str):
    return bandplan.plan(name, bandplan.E)


def mode_at(freq: int) -> str:
    """What is usually sent on a frequency, by the band plan (United States custom: a guide)."""
    band = bandplan.band_of(int(freq))
    if band is None:
        return ""
    for mhz, what, _need in band.spots:
        if "FT8" in what and 0 <= freq - bandplan.hz(mhz) <= 3000:
            return "FT8"
    seg = next((s for s in _plan(band.name).open if s.lo <= freq < s.hi), None)
    if seg is None:
        return ""
    return {bandplan.CW: "CW", bandplan.BEACON: "CW", bandplan.DIGITAL: "DIGI", bandplan.VOICE: "SSB",
            bandplan.FM: "FM", bandplan.REPEATER: "FM"}.get(seg.kind, "")


def mode_of(comment: str, freq: int, said: str = "") -> tuple[str, bool]:
    """(the mode, whether it is only a guess from the place in the band). `said` is a mode a
    list names outright."""
    said = (said or "").strip().upper()
    said = _SAME_AS.get(said, said)
    if said in _KNOWN_MODES:
        return said, False
    for mode, pattern in _MODE_WORDS:
        if pattern.search(comment or "") and not (mode == "FM" and freq < 28_000_000):
            return mode, False
    where = mode_at(freq)
    return where, bool(where)


def rig_mode(spot: Spot) -> str:
    """The radio mode to hear a spot in ("" = leave the radio as it is)."""
    m = spot.mode
    if m in ("SSB", "SSTV"):
        return "LSB" if spot.freq < 10_000_000 and band_for(spot.freq) != "60m" else "USB"
    if m in ("FT8", "FT4", "JS8", "PSK", "DIGI"):
        return "DATA-U"
    return {"CW": "CW", "RTTY": "RTTY", "FM": "FM", "AM": "AM"}.get(m, "")


def log_mode(spot: Spot) -> str:
    """The logbook's word for a spot's mode ("" = cannot tell)."""
    return {"PSK": "PSK31", "DIGI": "", "SSTV": "SSB"}.get(spot.mode, spot.mode)


def reference(comment: str) -> tuple[str, str]:
    """(PARK | SUMMIT | DX, the reference) from what a spot's comment says: "POTA US-1234",
    "SOTA W4C/CM-001"."""
    text = (comment or "").upper()
    m = _SUMMIT_REF.search(text)
    if m:
        return SUMMIT, m.group(1)
    pota = re.search(r"\bPOTA\b|\bPARKS? ON THE AIR\b", text) is not None
    m = (_PARK_ANY if pota else _PARK_REF).search(text)
    if m and (pota or not re.search(r"\bIOTA\b", text)):       # an island (IOTA EU-005) is not a park
        return PARK, m.group(1)
    if pota:
        return PARK, ""
    if re.search(r"\bSOTA\b", text):
        return SUMMIT, ""
    return DX, ""


def _hhmm(hhmm: str, now: float) -> float:
    """The moment a time of day (UTC) nearest to now stands for."""
    t = time.gmtime(now)
    when = calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, int(hhmm[:2]), int(hhmm[2:]), 0))
    if when - now > 12 * 3600:
        when -= 86400                       # said just before midnight, read just after
    elif now - when > 12 * 3600:
        when += 86400
    return float(min(when, now))


def parse_spot(line: str, now: float | None = None) -> Spot | None:
    """A spot from one line of a cluster node, or None for anything else (announcements,
    weather, prompts, talk). Read by its words, not by its columns: nodes space them differently."""
    now = timesync.now() if now is None else now
    line = _CTRL.sub("", line or "").strip()
    m = _SPOT.match(line)
    if not m:
        return None
    try:
        freq = int(round(float(m.group("khz").replace(",", ".")) * 1000))
    except ValueError:
        return None
    call = m.group("dx").upper()
    if not (100_000 <= freq <= 250_000_000_000) or not looks_like_callsign(call):
        return None
    comment, when = (m.group("rest") or "").strip(), now
    tail = _TAIL.match(comment)
    if tail and int(tail.group("hhmm")[:2]) <= 23:
        comment, when = tail.group("comment").strip(), _hhmm(tail.group("hhmm"), now)
    comment = re.sub(r"\s+", " ", comment)
    mode, guess = mode_of(comment, freq)
    kind, ref = reference(comment)
    return Spot(call, freq, m.group("by").upper(), comment, when, CLUSTER, kind, ref, "", mode, guess)


def _iso(text, now: float) -> float:
    """"2026-12-08T11:32:20" (UTC, with or without a Z or fractions) as seconds; now if unreadable."""
    try:
        return float(min(calendar.timegm(time.strptime(str(text)[:19], "%Y-%m-%dT%H:%M:%S")), now))
    except (ValueError, TypeError):
        return now


def _text(value) -> str:
    return re.sub(r"\s+", " ", _CTRL.sub("", str(value))).strip() if value is not None else ""


def park_spots(rows, now: float | None = None) -> list[Spot]:
    """The Parks on the Air list (what `POTA_URL` answers with) as spots. A row whose comment
    says QRT (the operator has stopped) comes back marked `gone`."""
    now = timesync.now() if now is None else now
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("invalid"):
            continue
        call = _text(row.get("activator")).upper()
        try:
            freq = int(round(float(str(row.get("frequency")).replace(",", ".")) * 1000))        # kHz
        except (TypeError, ValueError):
            continue
        if not looks_like_callsign(call) or not (100_000 <= freq <= 250_000_000_000):
            continue
        comment = _text(row.get("comments"))
        mode, guess = mode_of(comment, freq, _text(row.get("mode")))
        out.append(Spot(call, freq, _text(row.get("spotter")).upper(), comment, _iso(row.get("spotTime"), now), POTA,
                        PARK, _text(row.get("reference")).upper(), _text(row.get("name") or row.get("parkName")),
                        mode, guess, gone=re.search(r"\bQRT\b", comment, re.I) is not None))
    return out


def summit_spots(rows, now: float | None = None) -> list[Spot]:
    """A Summits on the Air list as spots, in the layout its withdrawn address answered with.
    NOT USED until that programme has approved this one: see the top of this file."""
    now = timesync.now() if now is None else now
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        call = _text(row.get("activatorCallsign")).upper()
        region, summit = _text(row.get("associationCode")).upper(), _text(row.get("summitCode")).upper()
        try:
            freq = int(round(float(str(row.get("frequency")).replace(",", ".")) * 1_000_000))   # MHz
        except (TypeError, ValueError):
            continue
        if not looks_like_callsign(call) or not (100_000 <= freq <= 250_000_000_000) or "DEPRECATED" in (region, summit):
            continue
        comment = _text(row.get("comments"))
        mode, guess = mode_of(comment, freq, _text(row.get("mode")))
        out.append(Spot(call, freq, _text(row.get("callsign")).upper(), comment, _iso(row.get("timeStamp"), now), SOTA,
                        SUMMIT, f"{region}/{summit}" if region and summit else "", _text(row.get("summitDetails")),
                        mode, guess, gone=re.search(r"\bQRT\b", comment, re.I) is not None))
    return out


def needed(call: str, freq: int, worked) -> tuple[str, str]:
    """(NEW_COUNTRY | NEW_BAND | "", the country's name) for a station, against what the log
    holds (`tracker.Worked`): its country has never been worked, or not on this band."""
    ent = worked.countries.lookup(call) if worked is not None else None
    if ent is None:
        return "", ""
    name = ent.counts_as
    if name not in worked.all.entities:
        return NEW_COUNTRY, name
    band = band_for(freq)
    tally = worked.bands.get(band)
    if band and (tally is None or name not in tally.entities):
        return NEW_BAND, name
    return "", name


# ---- the spots kept ---------------------------------------------------------------------------------
class Store:
    """The newest spot of each station on each band. Used from ONE thread (the screens');
    `listeners` are called there, each with (the spots that are new or changed, the keys of
    those that went)."""

    def __init__(self, life_s: float = LIFE_S):
        self.life_s = life_s
        self.listeners: list = []
        self._by_key: dict[tuple, Spot] = {}
        self._came: dict[tuple, int] = {}       # the order they came in, for spots of the same minute
        self._count = 0

    def __len__(self) -> int:
        return len(self._by_key)

    def get(self, key) -> Spot | None:
        return self._by_key.get(key)

    def all(self) -> list[Spot]:
        """Every spot, the newest first (of those said in the same minute, the last to come in)."""
        return sorted(self._by_key.values(), key=lambda s: (-s.when, -self._came.get(s.key, 0)))

    def _tell(self, changed: list, removed: list) -> None:
        if changed or removed:
            for fn in list(self.listeners):
                fn(changed, removed)

    def update(self, add=(), remove=(), now: float | None = None) -> list[Spot]:
        """Take spots in and keys out in one go. Comes back with the spots that are new: a
        station not held on that band before, or held with an older time. A spot older than
        the one held, or too old to keep, changes nothing."""
        now = timesync.now() if now is None else now
        fresh, changed, removed = [], {}, []
        for key in remove:
            if self._by_key.pop(key, None) is not None:
                removed.append(key)
        for spot in add:
            key, old = spot.key, self._by_key.get(spot.key)
            if spot.gone:
                if old is not None and old.when <= spot.when:
                    del self._by_key[key]
                    changed.pop(key, None)
                    removed.append(key)
                continue
            if now - spot.when > self.life_s or (old is not None and old.when > spot.when):
                continue
            if old is not None and not spot.ref and old.ref and abs(old.freq - spot.freq) <= 5000:
                # the same activation spotted again by someone who did not name the park or summit
                spot = replace(spot, kind=old.kind, ref=old.ref, ref_name=old.ref_name)
            if old == spot:
                continue
            self._by_key[key] = changed[key] = spot
            self._count += 1
            self._came[key] = self._count
            if old is None or spot.when > old.when:
                fresh.append(spot)
        self._tell(list(changed.values()), removed)
        return fresh

    def add(self, spot: Spot, now: float | None = None) -> bool:
        return bool(self.update([spot], now=now))

    def clear(self, source: str | None = None) -> None:
        """Forget everything, or everything that came from one place."""
        gone = [k for k, s in self._by_key.items() if source is None or s.source == source]
        for key in gone:
            del self._by_key[key]
        self._tell([], gone)

    def prune(self, now: float | None = None) -> int:
        now = timesync.now() if now is None else now
        old = [k for k, s in self._by_key.items() if now - s.when > self.life_s]
        for key in old:
            del self._by_key[key]
        self._came = {key: n for key, n in self._came.items() if key in self._by_key}
        self._tell([], old)
        return len(old)

    def replace_marks(self, mark) -> None:
        """Work out NEW COUNTRY / NEW BAND again for every spot (the log has changed):
        `mark(spot)` gives the spot as it should be now."""
        changed = []
        for key, spot in list(self._by_key.items()):
            new = mark(spot)
            if new != spot:
                self._by_key[key] = new
                changed.append(new)
        self._tell(changed, [])

    def select(self, band: str = "", kind: str = "", max_age_s: float | None = None, needed_only: bool = False,
               now: float | None = None) -> list[Spot]:
        """The spots that pass the filters, newest first. band "" and kind "" pass everything."""
        now = timesync.now() if now is None else now
        age = self.life_s if max_age_s is None else min(max_age_s, self.life_s)
        return [s for s in self.all()
                if now - s.when <= age and (not band or s.band == band) and (not kind or s.kind == kind)
                and (not needed_only or s.needed)]

    def between(self, lo: float, hi: float) -> list[Spot]:
        return [s for s in self.all() if lo <= s.freq <= hi]


# ---- the telnet client --------------------------------------------------------------------------------
def login_callsign(text: str) -> str:
    """The callsign as a node is given it: capitals, `/P` and the like left off. ValueError
    when there is none or it could not be one."""
    call = max((text or "").strip().upper().split("/"), key=len)
    if not call:
        raise ValueError("the DX cluster needs the station's callsign (SETUP > STATION)")
    if not re.fullmatch(r"(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{3,10}(-\d{1,2})?", call):
        raise ValueError(f"{text!r} cannot be used as a callsign on the DX cluster")
    return call


def parse_addr(text: str) -> tuple[str, int]:
    """"host:port" or "host" -> (host, port). ValueError for anything that is not an address."""
    text = (text or "").strip() or ADDR
    host, sep, port = text.rpartition(":")
    if not sep:
        host, port = text, str(PORT)
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", host) or not port.isdigit() \
            or not 0 < int(port) < 65536:
        raise ValueError(f"'{text}' is not an address: write it as name:port, such as {ADDR}")
    return host, int(port)


def _why(error: Exception) -> str:
    if isinstance(error, socket.gaierror):
        return "its name could not be looked up (no internet?)"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "no answer"
    if isinstance(error, ConnectionError):
        return "the connection was broken"
    return str(error) or type(error).__name__


class _Refused(Exception):
    """The node will not have this station: trying again would only repeat it."""


_IAC = re.compile(rb"\xff[\xfb-\xfe].|\xff\xfa.*?\xff\xf0|\xff[\xf0-\xf9]", re.S)      # telnet's own chatter
_PROMPT = re.compile(r"(?:login|call(?:\s*sign)?)\s*[:>]\s*$", re.I)
_PASSWORD = re.compile(r"password\s*[:>]\s*$", re.I)


class _Reader:
    """Bytes in, whole lines of text out; `tail` is what has come since the last line ending
    (a log-in prompt has none)."""

    def __init__(self, limit: int = LINE_MAX):
        self.limit = limit
        self._buf = b""

    def feed(self, data: bytes) -> list[str]:
        self._buf = _IAC.sub(b"", self._buf + data)
        *whole, self._buf = self._buf.split(b"\n")
        if len(self._buf) > self.limit * 4:
            self._buf = b""
        return [text for text in (self._decode(raw) for raw in whole) if len(text) <= self.limit]

    @staticmethod
    def _decode(raw: bytes) -> str:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        return _CTRL.sub("", text).rstrip()

    @property
    def tail(self) -> str:
        return self._decode(self._buf)


class Client:
    """The connection to one cluster node, on a thread of its own.

    `on_spot(spot)` is called ON THAT THREAD for every spot. `on_state(text)` is told
    "connecting to <node>", "connected to <node>", "lost: <why>" and "refused: <why>" (the node
    will not have this station: nothing more is tried) on that thread, and "stopped" from
    `stop()`. Neither may block; what either raises is swallowed.

    The waits are attributes so that a test can shorten them before `start()`."""

    def __init__(self, callsign: str, host: str, port: int, on_spot=None, on_state=None, now=None):
        self.callsign = login_callsign(callsign)
        self.host, self.port = host, int(port)
        self.on_spot, self.on_state = on_spot, on_state
        self.now = now or timesync.now
        self.retry_s, self.retry_max_s, self.steady_s = RETRY_S, RETRY_MAX_S, STEADY_S
        self.connect_s, self.greeting_s, self.prompt_quiet_s, self.login_s = CONNECT_S, GREETING_S, PROMPT_QUIET_S, LOGIN_S
        self.answer_quiet_s = ANSWER_QUIET_S
        self.keepalive_s, self.idle_s = KEEPALIVE_S, IDLE_S
        self.state = "stopped"
        self.count = 0                  # spots handed on since start()
        self.connections = 0            # how many times a node has let this station in
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._connected = False
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    @property
    def node(self) -> str:
        return self.host if self.port == PORT else f"{self.host}:{self.port}"

    @property
    def running(self) -> bool:
        return self._stop is not None and not self._stop.is_set()

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self) -> None:
        if self.running:
            return
        self.count = 0
        stop = self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(stop,), name="dx-cluster", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        stop, thread = self._stop, self._thread
        if stop is None or stop.is_set():
            return
        stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(STOP_S)
        self._stop = self._thread = None
        self._connected = False
        self._say(None, "stopped")

    # ---- the thread ---------------------------------------------------------------------------
    def _say(self, stop: threading.Event | None, text: str) -> None:
        if stop is not None and stop.is_set():
            return
        self.state = text
        if self.on_state is not None:
            try:
                self.on_state(text)
            except Exception:
                pass

    def _send(self, text: str) -> bool:
        """Write one line. ONLY the callsign (the log-in) or an empty line gets through:
        anything else is a mistake in this module and is refused here, whoever asks."""
        if text not in ("", self.callsign):
            raise ValueError("only the callsign and empty lines are ever sent to a cluster node")
        with self._lock:
            if self._sock is None:
                return False
            try:
                self._sock.sendall(text.encode("ascii") + b"\r\n")
                return True
            except OSError:
                return False

    def _run(self, stop: threading.Event) -> None:
        wait = self.retry_s
        while not stop.is_set():
            self._say(stop, f"connecting to {self.node}")
            began = time.monotonic()
            sock, why, final = None, "", False
            try:
                sock = self._connect(stop)
                if sock is not None:
                    with self._lock:
                        self._sock = sock
                    why = self._session(stop, sock)
            except _Refused as refusal:
                why, final = str(refusal), True
            except Exception as error:              # nothing may end this thread but stop() or a refusal
                why = _why(error)
            was_in = self._hang_up(sock)
            if stop.is_set():
                break
            if final:
                self._say(stop, f"refused: {why}")
                return
            if was_in and time.monotonic() - began >= self.steady_s:
                wait = self.retry_s
            self._say(stop, f"lost: {why} (trying again in {wait:.0f} s)")
            stop.wait(wait)
            wait = min(wait * 2, self.retry_max_s)

    def _hang_up(self, sock: socket.socket | None) -> bool:
        if sock is None:
            return False
        with self._lock:
            mine = self._sock is sock
            was_in = mine and self._connected
            if mine:
                self._sock, self._connected = None, False
        try:
            sock.close()
        except OSError:
            pass
        return was_in

    def _connect(self, stop: threading.Event) -> socket.socket | None:
        """A connected socket, or None when told to stop meanwhile. Made without blocking, so
        that stop() never has to wait for a node that does not answer."""
        error: Exception = OSError("the node has no address")
        for family, kind, proto, _, address in socket.getaddrinfo(self.host, self.port,
                                                                  type=socket.SOCK_STREAM)[:ADDRESSES]:
            if stop.is_set():
                return None
            sock = socket.socket(family, kind, proto)
            try:
                sock.setblocking(False)
                sock.connect_ex(address)
                until = time.monotonic() + self.connect_s
                while True:
                    if stop.is_set():
                        sock.close()
                        return None
                    _, ready, failed = select.select([], [sock], [sock], _TICK)
                    if ready or failed:
                        break
                    if time.monotonic() > until:
                        raise TimeoutError
                if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                    raise OSError(f"{self.host} port {self.port} did not accept the connection")
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                sock.settimeout(_TICK)
                return sock
            except Exception as problem:
                error = problem
                sock.close()
        raise error

    def _session(self, stop: threading.Event, sock: socket.socket) -> str:
        """One connection from the greeting to its end. Why it ended comes back as words."""
        reader = _Reader()
        phase = "greeting"              # greeting -> login -> in
        began = heard = sent = time.monotonic()
        asked = 0.0                     # when a prompt that ended its line was seen (0 = none)
        login = 0.0
        while not stop.is_set():
            try:
                data = sock.recv(4096)
            except (TimeoutError, socket.timeout):
                data = None
            now = time.monotonic()
            if data == b"":
                return ("the node closed the connection after the callsign was given" if phase == "login"
                        else "the node closed the connection")
            lines = reader.feed(data) if data else []
            if data:
                heard = now
            tail = reader.tail
            quiet = now - heard             # how long the node has said nothing
            for line in lines:
                if phase == "greeting":
                    if _PROMPT.search(line):
                        asked = now
                    elif line.strip():
                        asked = 0.0         # it went on talking: that was not the prompt yet
                    continue
                if _PASSWORD.search(line):
                    raise _Refused("this node asks for a password, which Hertzmes does not send: name another node")
                spot = parse_spot(line, self.now())
                if phase == "login" and (spot is not None or re.search(rf"\b{re.escape(self.callsign)}\b", line, re.I)):
                    phase = self._logged_in(stop)
                if spot is not None:
                    self.count += 1
                    if self.on_spot is not None and not stop.is_set():
                        try:
                            self.on_spot(spot)
                        except Exception:
                            pass
            if phase == "greeting":
                # the prompt: "login: " with the node waiting after it, or a line that asked and then silence
                if (_PROMPT.search(tail) and quiet >= self.answer_quiet_s) or \
                        (asked and not tail.strip() and quiet >= self.prompt_quiet_s):
                    if not self._send(self.callsign):
                        return "the connection was broken"
                    phase, login, sent = "login", now, now
                elif now - began > self.greeting_s:
                    return "it did not ask for a callsign (is this a DX cluster node?)"     # and it was told nothing
            elif _PASSWORD.search(tail) and quiet >= self.answer_quiet_s:
                raise _Refused("this node asks for a password, which Hertzmes does not send: name another node")
            elif _PROMPT.search(tail) and quiet >= self.prompt_quiet_s:
                # asked for the callsign AGAIN, and waiting: it did not take the one it was given
                raise _Refused(f"the node did not accept the callsign {self.callsign}")
            elif phase == "login":
                if now - login >= self.login_s:
                    phase = self._logged_in(stop)
            else:
                if now - sent >= self.keepalive_s:
                    sent = now
                    if not self._send(""):
                        return "the connection was broken"
                if now - heard > self.idle_s:
                    return f"nothing heard from the node for {self.idle_s / 60:.0f} minutes"
        return ""

    def _logged_in(self, stop: threading.Event) -> str:
        if not stop.is_set():
            self._connected = True
            self.connections += 1
            self._say(stop, f"connected to {self.node}")
        return "in"


# ---- public lists read over the web ---------------------------------------------------------------------
def fetch_json(url: str, timeout: float = 20.0):
    """One public list. The request says what program asks and nothing about who runs it."""
    if not re.match(r"https?://", url or "", re.I):
        raise ValueError("not a web address")
    request = urllib.request.Request(url, headers={"User-Agent": f"Hertzmes/{__version__}", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read(4_000_000).decode("utf-8", "replace"))


class Poller:
    """Reads one public list every so often on a thread of its own. `on_spots(spots)` is given
    the whole list each time, `on_state(text)` what happened, both ON THAT THREAD."""

    def __init__(self, name: str, url: str, parse, on_spots=None, on_state=None, every_s: float = POLL_S,
                 fetch=None, now=None):
        self.name, self.url, self.parse = name, url, parse
        self.on_spots, self.on_state = on_spots, on_state
        self.every_s = max(POLL_LEAST_S, float(every_s))     # never more often than once a minute
        self.fetch = fetch              # None: `fetch_json`, whatever it is at that moment
        self.now = now or timesync.now
        self.state = "stopped"
        self.polls = 0
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._stop is not None and not self._stop.is_set()

    def start(self) -> None:
        if self.running:
            return
        stop = self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(stop,), name=f"spots-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        stop, self._stop, self._thread = self._stop, None, None
        if stop is not None:
            stop.set()                  # a request on its way is left to finish; what it brings is dropped
        self.state = "stopped"

    def poll_once(self, stop: threading.Event | None = None) -> None:
        try:
            rows = (self.fetch or fetch_json)(self.url)
            spots = self.parse(rows, self.now())
            text = f"{sum(1 for s in spots if not s.gone)} on the air at {time.strftime('%H%MZ', time.gmtime(self.now()))}"
        except Exception as error:
            spots, text = None, f"lost: {_why(error)}"
        if stop is not None and stop.is_set():
            return
        self.polls += 1
        self.state = text
        for fn, value in ((self.on_spots, spots), (self.on_state, text)):
            if fn is not None and value is not None:
                try:
                    fn(value)
                except Exception:
                    pass

    def _run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.poll_once(stop)
            stop.wait(self.every_s)


# ---- everything together ------------------------------------------------------------------------------------
class Hub:
    """The cluster client, the list readers and the store, switched by the settings.

    `get(key)` gives a setting (with this module's defaults), `worked()` the log's tallies
    (`tracker.Worked`) or None. What the threads bring waits in a queue; `wake()` is called
    (ON THEIR THREAD: it must only pass the word on) and `drain()`, called on the screens'
    thread, puts it in the store. `state` says in words what each source is doing."""

    def __init__(self, get, worked=None, now=None):
        self.get = get
        self.worked = worked or (lambda: None)
        self.now = now or timesync.now
        self.store = Store()
        self.client: Client | None = None
        self.pollers: dict[str, Poller] = {}
        self.state = {CLUSTER: "off", POTA: "off", SOTA: "off"}
        self.wake = lambda: None
        self._inbox: queue.SimpleQueue = queue.SimpleQueue()
        self._told: dict[str, float] = {}       # station -> when it was last alerted for

    # ---- switching --------------------------------------------------------------------------
    def apply(self) -> None:
        """Start and stop things as the settings say. Called at program start (when a switch
        was left on) and from the switches: never from anything that merely builds a screen."""
        self._apply_cluster()
        for name, key, url, parse in ((POTA, "pota_spots", self.get("pota_url") or POTA_URL, park_spots),
                                      (SOTA, "sota_spots", self.get("sota_url") or SOTA_URL, summit_spots)):
            want = bool(self.get(key)) and bool(url)
            have = self.pollers.get(name)
            if have is not None and (not want or have.url != url):
                have.stop()
                del self.pollers[name]
                have = None
            if not want:
                self.store.clear(name)
                self.state[name] = "off" if url or not self.get(key) else "not available"
            elif have is None:
                self.state[name] = "asking"
                poller = self.pollers[name] = Poller(name, url, parse, now=self.now)
                poller.on_spots = lambda spots, p=poller: self._post("list", p, spots)
                poller.on_state = lambda text, p=poller: self._post("state", p, text)
                poller.start()

    def _apply_cluster(self) -> None:
        want = bool(self.get("cluster_on"))
        wanted = None
        if want:
            try:
                host, port = parse_addr(self.get("cluster_addr"))
                wanted = (login_callsign(self.get("callsign") or ""), host, port)
            except ValueError as problem:
                self.state[CLUSTER] = str(problem)
        have = self.client
        if have is not None and (have.callsign, have.host, have.port) != wanted:
            have.stop()
            self.client = have = None
            self.store.clear(CLUSTER)
        if not want:
            self.state[CLUSTER] = "off"
        elif wanted is not None and have is None:
            client = self.client = Client(*wanted, now=self.now)
            client.on_spot = lambda spot, c=client: self._post("spot", c, spot)
            client.on_state = lambda text, c=client: self._post("state", c, text)
            self.state[CLUSTER] = f"connecting to {client.node}"
            client.start()

    def stop(self) -> None:
        """Hang everything up (the program is closing). The settings are left as they are."""
        if self.client is not None:
            self.client.stop()
            self.client = None
        for poller in self.pollers.values():
            poller.stop()
        self.pollers.clear()

    @property
    def active(self) -> bool:
        return self.client is not None or bool(self.pollers)

    # ---- from the threads to the store --------------------------------------------------------
    def _post(self, what: str, who, value) -> None:      # on a client's or a poller's thread
        self._inbox.put((what, who, value))
        try:
            self.wake()
        except Exception:
            pass

    def mark(self, spot: Spot) -> Spot:
        """A spot with its NEW COUNTRY / NEW BAND mark and its country, as the log stands."""
        mark, country = needed(spot.call, spot.freq, self.worked())
        return spot if (spot.needed, spot.country) == (mark, country) else replace(spot, needed=mark, country=country)

    def take(self, spots, source: str | None = None, whole: bool = False) -> list[Spot]:
        """Spots into the store, marked against the log. With `whole` the spots are everything
        that source has now: what it no longer lists is taken out. The new ones come back."""
        spots = [self.mark(s) for s in spots]
        remove = []
        if whole and source:
            keep = {s.key for s in spots if not s.gone}
            remove = [s.key for s in self.store.all() if s.source == source and s.key not in keep]
        return self.store.update(spots, remove, self.now())

    def drain(self) -> list[Spot]:
        """Everything the threads have brought since the last time, into the store and the
        state words. Comes back with the spots that are new. For the screens' thread."""
        fresh: list[Spot] = []
        while True:
            try:
                what, who, value = self._inbox.get_nowait()
            except queue.Empty:
                break
            if isinstance(who, Client):
                if who is not self.client:
                    continue                        # from a connection that has been switched off since
                if what == "spot":
                    fresh += self.take([value])
                else:
                    self.state[CLUSTER] = value
            elif self.pollers.get(who.name) is who:
                if what == "list":
                    fresh += self.take(value, who.name, whole=True)
                else:
                    self.state[who.name] = value
        return fresh

    def remark(self) -> None:
        """The log has changed: work the marks out again."""
        self.store.replace_marks(self.mark)

    def due_alerts(self, spots, now: float | None = None) -> list[Spot]:
        """Of some new spots, those worth an alert: a country never worked, each station once
        an hour at most."""
        now = self.now() if now is None else now
        due = []
        for spot in spots:
            if spot.needed == NEW_COUNTRY and now - self._told.get(spot.call, -1e12) >= ALERT_REPEAT_S:
                self._told[spot.call] = now
                due.append(spot)
        if len(self._told) > 5000:
            self._told = {call: t for call, t in self._told.items() if now - t < ALERT_REPEAT_S}
        return due


def alert_text(spots, limit: int = 3) -> str:
    """Several alerts that came together, as one line for the banner."""
    texts = [f"NEW COUNTRY {s.country}: {s.call} on {s.khz} kHz" + (f" {s.mode_text}" if s.mode else "")
             for s in spots]
    more = len(texts) - limit
    return "   ".join(texts[:limit]) + (f"   (+{more} more)" if more > 0 else "")


def band_names() -> list[str]:
    return [name for name, *_ in BANDS]


def hub(ctx) -> Hub:
    """The one hub of a running program, made at first use and kept on `ctx`. Making it
    connects to nothing."""
    made = getattr(ctx, "spot_hub", None)
    if made is None:
        made = ctx.spot_hub = Hub(lambda key: setting(ctx.settings, key), lambda: getattr(ctx, "worked", None))
    return made


def apply(ctx) -> None:
    """Start or stop the cluster connection and the list readers as the settings say. For
    program start (only what was left switched on connects) and for the SPOTS page's switches."""
    hub(ctx).apply()


def stop(ctx) -> None:
    """Hang up, if anything was ever started (for the program's shutdown)."""
    made = getattr(ctx, "spot_hub", None)
    if made is not None:
        made.stop()
