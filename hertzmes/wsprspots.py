"""WSPR spots: who heard whom, when, on which band and how well, kept for the WSPR page's map.

A spot is one reception of one two-minute WSPR transmission. They come from three places:

  heard here      this station's own decodes (the transmitter is the station decoded, the
                  receiver is this station at its own locator)
  who hears me    from the internet: the spots that name this callsign as the transmitter.
                  The question holds the callsign, so it is only asked while the operator has
                  switched that on
  band activity   from the internet: the newest spots between any stations on one band.
                  Nothing about the operator is in that question

The internet source is the public WSPR Live database (https://wspr.live), run by volunteers:
one SQL question in a web address, answered as JSON. Its column names and units below were
checked against a real answer and against its documentation on 2026-12-08. They ask that every
question be limited by time and band and name few columns, and allow 20 questions a minute;
this program asks each kind at most once in two and a half minutes.

Nothing here sends spots anywhere (reporting to WSPRnet is not built), and nothing here has Qt
in it. Also here, because they are sums and not screens: great-circle paths for the map, the
recorder that cuts the radio's sound into two-minute slots, and the beacon's choice of slots.
"""

from __future__ import annotations

import calendar
import json
import math
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from . import __version__, config
from .geo import grid_to_latlon

SLOT_S = 120                              # a WSPR slot: transmissions start a second after an even minute
HEARD, HEARS_ME, ACTIVITY = "heard", "hears-me", "activity"
SOURCE_WORDS = {HEARD: "heard here", HEARS_ME: "from the internet: heard you",
                ACTIVITY: "from the internet: band activity"}

# name, WSPR Live's number for the band, the USB dial frequency in Hz (the signals are 1400 to
# 1600 Hz above it). The numbers and frequencies are WSPR Live's own band table, but for 60 metres,
# which has two: the table's 5287.2 kHz is outside what a US license allows, so the one given
# here is the other, as in wspr.py (and that one is FROM MEMORY there).
BANDS = (("2200 m", -1, 136_000), ("630 m", 0, 474_200), ("160 m", 1, 1_836_600), ("80 m", 3, 3_568_600),
         ("60 m", 5, 5_364_700), ("40 m", 7, 7_038_600), ("30 m", 10, 10_138_700), ("20 m", 14, 14_095_600),
         ("17 m", 18, 18_104_600), ("15 m", 21, 21_094_600), ("12 m", 24, 24_924_600), ("10 m", 28, 28_124_600),
         ("6 m", 50, 50_293_000), ("4 m", 70, 70_091_000), ("2 m", 144, 144_489_000),
         ("70 cm", 432, 432_300_000), ("23 cm", 1296, 1_296_500_000))
BAND_ORDER = {name: i for i, (name, _n, _hz) in enumerate(BANDS)}
EXTRA_DIALS = {"60 m": (5_287_200,)}      # the other 60 metre frequency: spots from there are 60 m too
ON_DIAL_HZ = 25                           # a radio this close to a dial frequency is "on" it

KEEP_S = 24 * 3600.0                      # nothing older than the longest time filter is kept
CAP = 4000                                # nor more spots than this (the oldest go first)
FILE = "wspr_spots.json"

LIVE_URL = "https://db1.wspr.live/"
MIN_FETCH_S = 150.0                       # each kind of question at most this often
USER_AGENT = f"Hertzmes/{__version__}"
COLUMNS = ("time, band, rx_sign, rx_lat, rx_lon, rx_loc, tx_sign, tx_lat, tx_lon, tx_loc, "
           "distance, frequency, power, snr, drift")


# ---- bands ----------------------------------------------------------------------------------------
def band_name(number: int) -> str:
    """WSPR Live's band number as a name ("20 m"); a number it has no name for is given in MHz."""
    for name, n, _hz in BANDS:
        if n == int(number):
            return name
    return f"{int(number)} MHz"


def band_number(name: str) -> int | None:
    for band, n, _hz in BANDS:
        if band == name:
            return n
    return None


def dial(name: str) -> int | None:
    """The USB dial frequency of a band's WSPR segment, Hz."""
    for band, _n, hz in BANDS:
        if band == name:
            return hz
    return None


def band_for(freq_hz: float) -> str:
    """The WSPR band a frequency belongs to ("" if it is near none of them)."""
    for name, _n, hz in BANDS:
        for d in (hz,) + EXTRA_DIALS.get(name, ()):
            if abs(freq_hz - d) <= max(5_000.0, d * 0.002):
                return name
    return ""


def on_dial(freq_hz: float, dials: dict | None = None) -> str:
    """The band whose WSPR dial frequency a radio is on ("" when it is on none). `dials`:
    name -> Hz, when the caller has a table of its own (the codec's)."""
    table = dials if dials is not None else {name: hz for name, _n, hz in BANDS}
    for name, hz in table.items():
        if abs(freq_hz - hz) <= ON_DIAL_HZ:
            return name
    return ""


def watts(dbm: float) -> float:
    return 10 ** (dbm / 10.0) / 1000.0


def power_text(dbm: float) -> str:
    """"37 dBm = 5 W", as the operator reads power."""
    w = watts(dbm)
    if w >= 1:
        words = f"{w:.0f} W" if abs(w - round(w)) < 0.06 * w else f"{w:.1f} W"
    else:
        words = f"{w * 1000:.0f} mW"
    return f"{int(dbm)} dBm = {words}"


# ---- places ---------------------------------------------------------------------------------------
def place_of(locator: str) -> tuple[float, float] | None:
    """The middle of a locator's square, or None when it is not a locator."""
    try:
        return grid_to_latlon((locator or "").strip())
    except ValueError:
        return None


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a1, b1, a2, b2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((a2 - a1) / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin((b2 - b1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Which way to point from the first place to reach the second, degrees from true north."""
    a1, b1, a2, b2 = map(math.radians, (lat1, lon1, lat2, lon2))
    y = math.sin(b2 - b1) * math.cos(a2)
    x = math.cos(a1) * math.sin(a2) - math.sin(a1) * math.cos(a2) * math.cos(b2 - b1)
    return math.degrees(math.atan2(y, x)) % 360.0


def great_circle(lat1: float, lon1: float, lat2: float, lon2: float, step_km: float = 300.0,
                 most: int = 48) -> list:
    """Points (lat, lon) along the shortest way round the globe from one place to another, both
    ends included, close enough together to be drawn as straight pieces. Longitudes are -180 to
    180: a path over the date line jumps from one edge to the other (see split_date_line)."""
    a1, b1, a2, b2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((a2 - a1) / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin((b2 - b1) / 2) ** 2
    d = 2 * math.asin(min(1.0, math.sqrt(h)))            # the angle between them, seen from the Earth's centre
    n = int(max(1, min(most - 1, math.ceil(d * 6371.0 / step_km))))
    if d < 1e-9 or abs(math.pi - d) < 1e-6:              # the same place, or opposite ends of the Earth (any way is shortest)
        return [(lat1, lon1), (lat2, lon2)]
    out = []
    for i in range(n + 1):
        f = i / n
        p, q = math.sin((1 - f) * d) / math.sin(d), math.sin(f * d) / math.sin(d)
        x = p * math.cos(a1) * math.cos(b1) + q * math.cos(a2) * math.cos(b2)
        y = p * math.cos(a1) * math.sin(b1) + q * math.cos(a2) * math.sin(b2)
        z = p * math.sin(a1) + q * math.sin(a2)
        out.append((math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))))
    out[0], out[-1] = (lat1, lon1), (lat2, lon2)
    return out


def split_date_line(points: list) -> list:
    """A path cut where it crosses the date line, so that a flat map does not draw it right
    across the world: a list of pieces, each ending and beginning exactly on the edge."""
    pieces, piece = [], []
    for lat, lon in points:
        if piece:
            lat0, lon0 = piece[-1]
            if abs(lon - lon0) > 180.0:
                far = lon + (360.0 if lon < lon0 else -360.0)       # where it would be if the map went on
                edge = 180.0 if far > lon0 else -180.0
                t = (edge - lon0) / (far - lon0) if far != lon0 else 0.0
                cross = lat0 + t * (lat - lat0)
                piece.append((cross, edge))
                pieces.append(piece)
                piece = [(cross, -edge)]
        piece.append((lat, lon))
    if piece:
        pieces.append(piece)
    return [p for p in pieces if len(p) > 1] or pieces


# ---- a spot ---------------------------------------------------------------------------------------
@dataclass
class Spot:
    when: float                    # the start of its two-minute slot, Unix time
    band: str                      # "20 m"
    freq: int                      # Hz, as received
    tx: str                        # the station that sent it
    tx_loc: str
    tx_lat: float | None           # None: it gave no locator
    tx_lon: float | None
    rx: str                        # the station that heard it
    rx_loc: str
    rx_lat: float | None
    rx_lon: float | None
    snr: int                       # dB, in 2500 Hz
    dbm: int                       # the power the transmitter said it was using
    km: int                        # how far apart they are (-1: not known)
    drift: int                     # Hz a minute, as the receiver reported it
    source: str                    # HEARD, HEARS_ME or ACTIVITY

    def key(self) -> tuple:
        return int(self.when // SLOT_S), self.band, self.tx, self.rx

    def placed(self) -> bool:
        return None not in (self.tx_lat, self.tx_lon, self.rx_lat, self.rx_lon)


def heard_spot(when: float, freq_hz: float, call: str, locator: str, dbm: int, snr: float, drift: float,
               my_call: str, my_locator: str) -> Spot:
    """A decode made at this station, as a spot."""
    tx, rx = place_of(locator), place_of(my_locator)
    km = int(round(distance_km(*tx, *rx))) if tx and rx else -1
    return Spot(math.floor(when / SLOT_S) * SLOT_S, band_for(freq_hz), int(round(freq_hz)),
                call.strip().upper(), (locator or "").strip(), tx[0] if tx else None, tx[1] if tx else None,
                (my_call or "").strip().upper() or "HERE", (my_locator or "").strip(),
                rx[0] if rx else None, rx[1] if rx else None, int(round(snr)), int(dbm), km,
                int(round(drift)), HEARD)


@dataclass
class Station:
    """What the spots in view say about one station."""
    call: str
    loc: str = ""
    lat: float | None = None
    lon: float | None = None
    heard_by: set = field(default_factory=set)       # the stations that heard it
    heard: set = field(default_factory=set)          # the stations it heard
    best_snr: int | None = None                      # the strongest it was heard
    best_km: int = -1                                # the farthest it was heard, or heard from
    last: float = 0.0
    band: str = ""                                   # of its newest spot


def stations(spots: list) -> dict:
    """callsign -> Station, from a list of spots."""
    out: dict[str, Station] = {}
    for s in spots:
        for call, loc, lat, lon, sent in ((s.tx, s.tx_loc, s.tx_lat, s.tx_lon, True),
                                          (s.rx, s.rx_loc, s.rx_lat, s.rx_lon, False)):
            st = out.get(call)
            if st is None:
                st = out[call] = Station(call)
            if lat is not None and (st.lat is None or len(loc) > len(st.loc)):
                st.loc, st.lat, st.lon = loc, lat, lon       # the finest locator anybody gave for it
            if s.when >= st.last:
                st.last, st.band = s.when, s.band
            st.best_km = max(st.best_km, s.km)
            if sent:
                st.heard_by.add(s.rx)
                if st.best_snr is None or s.snr > st.best_snr:
                    st.best_snr = s.snr
            else:
                st.heard.add(s.tx)
    return out


def paths(spots: list) -> list:
    """One spot for each pair of stations and band (the newest), for the lines on the map."""
    seen, out = set(), []
    for s in sorted(spots, key=lambda s: -s.when):
        k = (s.tx, s.rx, s.band)
        if k not in seen and s.placed() and (s.tx_lat, s.tx_lon) != (s.rx_lat, s.rx_lon):
            seen.add(k)
            out.append(s)
    return out


# ---- the store ------------------------------------------------------------------------------------
class Store:
    """The spots of the last day, without repeats, kept between starts."""

    def __init__(self, path: Path | str | None = None, keep_s: float = KEEP_S, cap: int = CAP):
        self.path = Path(path) if path is not None else config.data_dir() / FILE
        self.keep_s, self.cap = float(keep_s), int(cap)
        self._spots: dict[tuple, Spot] = {}
        self._lock = threading.Lock()
        self.version = 0                         # goes up whenever what is held changes

    def __len__(self) -> int:
        return len(self._spots)

    def add(self, spots, now: float | None = None) -> int:
        """Take spots in; how many of them were new. One heard here takes the place of the same
        one from the internet (it is this station's own report of it)."""
        new, spots = 0, list(spots)
        with self._lock:
            for s in spots:
                k = s.key()
                old = self._spots.get(k)
                if old is None:
                    new += 1
                elif not (s.source == HEARD and old.source != HEARD):
                    continue
                self._spots[k] = s
            if spots:
                self._trim(now)
                self.version += 1
        return new

    def _trim(self, now: float | None) -> None:
        if now is not None:
            for k in [k for k, s in self._spots.items() if now - s.when > self.keep_s]:
                del self._spots[k]
        if len(self._spots) > self.cap:
            for s in sorted(self._spots.values(), key=lambda s: s.when)[:len(self._spots) - self.cap]:
                del self._spots[s.key()]

    def clear(self) -> None:
        with self._lock:
            self._spots.clear()
            self.version += 1

    def query(self, now: float, age_s: float, band: str = "", source: str = "") -> list:
        """The spots no older than age_s (and of one band, and from one source, if given),
        newest first."""
        with self._lock:
            found = [s for s in self._spots.values()
                     if -SLOT_S <= now - s.when <= age_s and (not band or s.band == band)
                     and (not source or s.source == source)]
        found.sort(key=lambda s: (-s.when, s.tx, s.rx))
        return found

    def bands(self, now: float, age_s: float) -> list:
        """The bands that have spots in that time, lowest frequency first."""
        with self._lock:
            names = {s.band for s in self._spots.values() if -SLOT_S <= now - s.when <= age_s}
        return sorted(names, key=lambda b: (BAND_ORDER.get(b, 99), b))

    # ---- between starts ----
    def save(self) -> bool:
        with self._lock:
            rows = [asdict(s) for s in sorted(self._spots.values(), key=lambda s: s.when)]
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "spots": rows}, f, separators=(",", ":"))
            os.replace(tmp, self.path)
        except OSError:
            return False
        return True

    def load(self, now: float | None = None) -> int:
        data = config.load_json(self.path, {})
        rows = data.get("spots", []) if isinstance(data, dict) else []
        got = []
        for r in rows:
            try:
                got.append(Spot(**r))
            except TypeError:
                continue                         # written by another version: that one is let go
        with self._lock:
            self._spots = {s.key(): s for s in got}
            self._trim(now)
            self.version += 1
        return len(self._spots)


# ---- the internet ---------------------------------------------------------------------------------
def activity_query(band: str, minutes: int = 20, limit: int = 300) -> str:
    """The question for the newest spots between any stations on one band."""
    n = band_number(band)
    if n is None:
        raise ValueError(f"{band!r} is not a band the spot database knows")
    return (f"SELECT {COLUMNS} FROM wspr.rx WHERE time > subtractMinutes(now(), {int(minutes)}) "
            f"AND band = {n} ORDER BY time DESC LIMIT {int(limit)}")


def hears_me_query(call: str, hours: int = 6, limit: int = 500) -> str:
    """The question for the spots that name a callsign as the transmitter. The callsign is in
    the question: that is the one thing about the operator this sends."""
    sign = (call or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9/]{3,12}", sign):
        raise ValueError("there is no callsign to ask about (SETUP > STATION)" if not sign else
                         f"{sign!r} cannot be asked about: letters, digits and / only")
    bands = ", ".join(str(n) for _name, n, _hz in BANDS)
    return (f"SELECT {COLUMNS} FROM wspr.rx WHERE time > subtractHours(now(), {int(hours)}) "
            f"AND band IN ({bands}) AND tx_sign = '{sign}' ORDER BY time DESC LIMIT {int(limit)}")


def query_url(sql: str, base: str = LIVE_URL) -> str:
    return base + "?query=" + urllib.parse.quote(sql + " FORMAT JSON")


def fetch_text(url: str, timeout: float = 25.0) -> str:
    """One web request (blocking: call it from a thread). OSError if it did not work."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(8_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        words = ""
        try:
            words = e.read(300).decode("utf-8", "replace").strip().splitlines()[0][:160]
        except (OSError, IndexError):
            pass
        raise OSError(f"the spot database answered {e.code} {e.reason}" + (f": {words}" if words else "")) from None
    except urllib.error.URLError as e:
        raise OSError(f"the spot database could not be reached ({e.reason})") from None


def parse_live(text: str, source: str) -> list:
    """Spots from WSPR Live's JSON answer. ValueError if it is not one."""
    try:
        data = json.loads(text)
        rows = data["data"]
    except (ValueError, KeyError, TypeError):
        first = (text or "").strip().splitlines()[0][:120] if (text or "").strip() else "nothing"
        raise ValueError(f"not an answer from the spot database ({first})") from None
    if not isinstance(rows, list):
        raise ValueError("not an answer from the spot database")
    out = []
    for r in rows:
        try:
            when = calendar.timegm(time.strptime(r["time"], "%Y-%m-%d %H:%M:%S"))
            tx, rx = str(r["tx_sign"]).strip().upper(), str(r["rx_sign"]).strip().upper()
            if not tx or not rx:
                continue
            tx_loc, rx_loc = str(r.get("tx_loc") or "").strip(), str(r.get("rx_loc") or "").strip()
            # the database works the places out from the locators; a station with no locator has neither
            tx_at = (float(r["tx_lat"]), float(r["tx_lon"])) if tx_loc else None
            rx_at = (float(r["rx_lat"]), float(r["rx_lon"])) if rx_loc else None
            out.append(Spot(math.floor(when / SLOT_S) * SLOT_S, band_name(int(r["band"])), int(r["frequency"]),
                            tx, tx_loc, tx_at[0] if tx_at else None, tx_at[1] if tx_at else None,
                            rx, rx_loc, rx_at[0] if rx_at else None, rx_at[1] if rx_at else None,
                            int(r["snr"]), int(r["power"]), int(r["distance"]) if tx_at and rx_at else -1,
                            int(r.get("drift") or 0), source))
        except (KeyError, TypeError, ValueError):
            continue                             # one odd row does not spoil the rest
    return out


class Pacer:
    """Keeps one kind of question at least `interval` seconds apart, however often the screen asks."""

    def __init__(self, interval: float = MIN_FETCH_S, clock=time.monotonic):
        self.interval, self._clock = float(interval), clock
        self._last = -1e12

    def due(self) -> bool:
        return self._clock() - self._last >= self.interval

    def wait(self) -> float:
        return max(0.0, self.interval - (self._clock() - self._last))

    def mark(self) -> None:
        self._last = self._clock()


# ---- two-minute slots of the radio's sound ---------------------------------------------------------
class SlotRecorder:
    """Cuts the radio's receive sound into WSPR slots by the station clock.

    `clock()` gives the time now (the end of the block being fed); `feed(block)` takes the
    sound as it comes. When `keep_s` seconds of a slot have been heard (a transmission is over
    by then), `on_slot(start, sound, first_s)` is called on the feeding thread: `start` is the
    even minute, `sound` runs from that minute on (silence where nothing was recorded) and
    `first_s` says how far into the slot the recording began. Sound that went missing (the
    sound engine was restarted) leaves a gap; what follows stays in its right place."""

    def __init__(self, clock, on_slot, rate: int = 12000, keep_s: float = 114.0):
        self.clock, self.on_slot, self.rate = clock, on_slot, int(rate)
        self.keep = int(keep_s * rate)
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._slot = None
            self._buf = np.zeros(self.keep, dtype=np.float32)
            self._pos = 0
            self._first = 0.0
            self._done = False

    def progress(self) -> tuple:
        """(the slot being recorded or None, seconds of it recorded so far)."""
        return self._slot, self._pos / self.rate

    def feed(self, block) -> None:
        block = np.asarray(block, dtype=np.float32)
        if not len(block):
            return
        start = float(self.clock()) - len(block) / self.rate
        ready = []
        with self._lock:
            if self._slot is None or abs((start - self._slot) * self.rate - self._pos) > self.rate // 2:
                # the first sound, or some was lost on the way: this block goes where the clock says.
                # Otherwise one block follows another, so that a clock read a moment late moves nothing.
                slot = math.floor(start / SLOT_S) * SLOT_S
                pos = int(round((start - slot) * self.rate))
                if slot != self._slot:
                    self._begin(slot, pos)
                else:
                    self._pos = pos
            whole = SLOT_S * self.rate
            while len(block):
                n = min(len(block), whole - self._pos)
                a, b = max(0, self._pos), min(self._pos + n, self.keep)
                if b > a:
                    self._buf[a:b] = block[a - self._pos:b - self._pos]
                self._pos += n
                if not self._done and self._pos >= self.keep:
                    self._done = True
                    ready.append((float(self._slot), self._buf, self._first))
                block = block[n:]
                if self._pos >= whole:            # the even minute: the next slot begins with the very next sample
                    self._begin(self._slot + SLOT_S, 0)
        for slot in ready:
            self.on_slot(*slot)

    def _begin(self, slot: float, pos: int) -> None:
        self._slot, self._buf = slot, np.zeros(self.keep, dtype=np.float32)
        self._pos, self._first = pos, max(0, pos) / self.rate
        self._done = pos >= self.keep            # begun after a transmission would have ended: nothing to hand over


class Schedule:
    """Which slots the beacon transmits in: a share of them, picked at random, never two running."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.last: float | None = None            # the last slot it chose

    def decide(self, slot: float, percent: float) -> bool:
        if self.last is not None and 0 <= slot - self.last <= SLOT_S:
            return False                          # that one, or the one straight after it
        if self.rng.random() * 100.0 >= float(percent):
            return False
        self.last = float(slot)
        return True
