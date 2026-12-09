"""Terrain: the height of the ground, kept on this computer, and what it says about a radio path.

Three questions are answered here (no Qt; the TERRAIN page asks them):
  * the ground along the path between two stations (`Terrain.profile`),
  * whether one antenna can see the other (`Terrain.line_of_sight`): the straight line between
    them over a curved earth (4/3 of its real radius, the usual allowance for the way VHF bends
    in ordinary air), how far it clears the ground at its worst place, and whether 60 percent of
    the first Fresnel zone is clear as well (judged over the middle eight tenths of the path:
    see FRESNEL_ENDS),
  * where a hilltop can see (`Terrain.coverage`): radials swept outward from it.

WHAT THIS IS NOT. It is line of sight and Fresnel clearance and nothing more: bending over a
ridge (diffraction), trees, buildings and reflections are not reckoned, and the heights are one
sample every 90 m or so. VHF often gets further than the sight line, and sometimes less far.

The data. One-degree squares of heights in the SRTM "HGT" form: a square is named after its
south-west corner (N37W085 covers 37 to 38 north, 85 to 84 west), its rows run from the north
edge southward, its samples are big-endian 16-bit metres, and the last row and column are the
first of the next square. They are fetched, only when the operator asks, from the public
"Terrain Tiles" set kept on Amazon's open data store (checked 2026-12-08 with one download:
N37W085.hgt.gz is 9.7 MB, gzip of 3601 x 3601 samples, one arc second; a square that does not
exist answers 404; squares of open sea do exist, 3 to 4 MB, not looked into). Each is reduced
to three arc seconds (1201 x 1201) on arrival and kept as `terrain\\<name>.hgt.gz` in the data
folder, which is the ordinary SRTM3 form: such a file from anywhere else may be put there too.

Heights below sea level are read as sea level (my choice: the set gives the sea floor under the
sea, and a path over water is stopped by the water, not by the bottom), and a sample with no
height (-32768) as sea level too."""

from __future__ import annotations

import gzip
import math
import os
import threading
import urllib.error
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import config

EARTH_M = 6_371_000.0
LIGHT = 299_792_458.0
SIDE, FULL = 1201, 3601             # samples along a square kept here (3 arc seconds), and as fetched (1)
VOID = -32768
K = 4.0 / 3.0                       # how much bigger the earth is taken to be, for the bending of VHF in air
FRESNEL_SHARE = 0.6                 # this much of the first Fresnel zone clear = as good as free space
FRESNEL_ENDS = 0.1                  # the zone is not judged over the first and last tenth of a path (my choice)
URL = "https://s3.amazonaws.com/elevation-tiles-prod/skadi/{band}/{name}.hgt.gz"
CREDIT = "Heights: Terrain Tiles on AWS Open Data (Mapzen; SRTM, USGS and others)"      # the wording is FROM MEMORY
DOWNLOAD_MB = 10.0                  # one square on its way in (9.7 for hill country; flat land and sea less)
KEPT_MB = 1.5                       # and once reduced and kept (1.4 measured for hill country)
RADII_KM = (100, 200, 400)          # what GET TERRAIN offers
SEEN, HIDDEN, UNKNOWN, OUTSIDE = 1, 0, -1, -2
CAVEAT = ("Sight line and Fresnel clearance only: bending over ridges, trees and buildings are not reckoned. VHF "
          "often gets further than this says.")


class Stopped(Exception):
    """The operator pressed CANCEL in the middle of a square."""


# ---- words ------------------------------------------------------------------------------------------
def miles_text(metres: float) -> str:
    """A distance the way the FOX page and the map's scale say it: miles first, kilometres after."""
    miles = metres / 1609.344
    if metres < 400:
        return f"{metres * 3.28084:.0f} ft ({metres:.0f} m)"
    return f"{miles:.1f} mi ({metres / 1000:.1f} km)" if miles < 20 else f"{miles:.0f} mi ({metres / 1000:.0f} km)"


def feet_text(metres: float) -> str:
    return f"{metres * 3.28084:,.0f} ft ({metres:,.0f} m)"


def place_text(lat: float, lon: float) -> str:
    return f"{abs(lat):.4f}{'N' if lat >= 0 else 'S'} {abs(lon):.4f}{'E' if lon >= 0 else 'W'}"


# ---- squares ----------------------------------------------------------------------------------------
def tile_name(lat: float, lon: float) -> str:
    """The square a place is in, named after its south-west corner."""
    la, lo = math.floor(lat), math.floor((lon + 180.0) % 360.0 - 180.0)
    return f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}"


def tile_corner(name: str) -> tuple[int, int]:
    """(lat, lon) of a square's south-west corner. ValueError if that is not a square's name."""
    if len(name) != 7 or name[0] not in "NS" or name[3] not in "EW" or not (name[1:3] + name[4:]).isdigit():
        raise ValueError(f"not a terrain square: {name!r}")
    return (int(name[1:3]) * (1 if name[0] == "N" else -1), int(name[4:]) * (1 if name[3] == "E" else -1))


def distance_bearing(a, b) -> tuple[float, float]:
    """Metres along the great circle from a to b, and the bearing to set out on (degrees from true north)."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    dlo = lo2 - lo1
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin(dlo / 2) ** 2
    bearing = math.atan2(math.sin(dlo) * math.cos(la2),
                         math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dlo))
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(h))), math.degrees(bearing) % 360.0


def ahead(place, bearing, metres):
    """The places `metres` away along a bearing (either may be an array): (lats, lons)."""
    la1, lo1 = math.radians(place[0]), math.radians(place[1])
    b, d = np.radians(np.asarray(bearing, float)), np.asarray(metres, float) / EARTH_M
    la2 = np.arcsin(np.clip(math.sin(la1) * np.cos(d) + math.cos(la1) * np.sin(d) * np.cos(b), -1.0, 1.0))
    lo2 = lo1 + np.arctan2(np.sin(b) * np.sin(d) * math.cos(la1), np.cos(d) - math.sin(la1) * np.sin(la2))
    return np.degrees(la2), (np.degrees(lo2) + 180.0) % 360.0 - 180.0


def _away(place, lats, lons):
    """(metres, bearing) from a place to many others."""
    la1, lo1 = math.radians(place[0]), math.radians(place[1])
    la2, lo2 = np.radians(np.asarray(lats, float)), np.radians(np.asarray(lons, float))
    dlo = lo2 - lo1
    h = np.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * np.cos(la2) * np.sin(dlo / 2) ** 2
    bearing = np.arctan2(np.sin(dlo) * np.cos(la2),
                         math.cos(la1) * np.sin(la2) - math.sin(la1) * np.cos(la2) * np.cos(dlo))
    return 2 * EARTH_M * np.arcsin(np.minimum(1.0, np.sqrt(h))), np.degrees(bearing) % 360.0


def tiles_for(lat: float, lon: float, radius_km: float) -> list[str]:
    """The squares any part of which is within radius_km of a place, nearest first."""
    reach = radius_km * 1000.0 + 500.0
    dlat = math.degrees(reach / EARTH_M)
    lo_lat, hi_lat = max(-90, math.floor(lat - dlat)), min(89, math.floor(lat + dlat))
    worst = max(0.05, math.cos(math.radians(min(89.0, max(abs(lat - dlat), abs(lat + dlat))))))
    dlon = min(180.0, dlat / worst)
    found = []
    for la in range(lo_lat, hi_lat + 1):
        for lo in range(math.floor(lon - dlon), math.floor(lon + dlon) + 1):
            near = (min(la + 1.0, max(float(la), lat)), min(lo + 1.0, max(float(lo), lon)))
            away = distance_bearing((lat, lon), near)[0]
            if away <= reach:
                name = tile_name(la + 0.5, lo + 0.5)
                if name not in [n for _, n in found]:
                    found.append((away, name))
    return [name for _, name in sorted(found)]


def estimate(count: int) -> tuple[float, float]:
    """(megabytes to download, megabytes kept afterwards) for that many squares: round figures."""
    return count * DOWNLOAD_MB, count * KEPT_MB


def reduce(raw: bytes) -> np.ndarray:
    """A square as it comes (HGT bytes, 3601 x 3601 at one arc second, or 1201 x 1201 already) as
    1201 x 1201 heights in metres, north row first. Every sample kept is the mean of the nine
    round it, as in SRTM's own three arc second sets; along an edge only the samples of that edge
    are used, so that two squares still agree exactly where they meet. ValueError if it is neither."""
    side = int(round(math.sqrt(len(raw) // 2)))
    if side * side * 2 != len(raw) or side not in (SIDE, FULL):
        raise ValueError(f"not a square of heights ({len(raw)} bytes)")
    a = np.frombuffer(raw, ">i2").reshape(side, side)
    if side == SIDE:
        return a.astype(np.int16)
    ok = a != VOID
    v = np.pad(np.where(ok, a, 0).astype(np.float32), 1)
    w = np.pad(ok.astype(np.float32), 1)

    def mean(rows, cols):
        s = sum(v[1 + dy:1 + dy + side:3, 1 + dx:1 + dx + side:3] for dy in rows for dx in cols)
        n = sum(w[1 + dy:1 + dy + side:3, 1 + dx:1 + dx + side:3] for dy in rows for dx in cols)
        return np.where(n > 0, np.rint(s / np.maximum(n, 1.0)), VOID).astype(np.int16)

    out = mean((-1, 0, 1), (-1, 0, 1))
    along_rows, along_cols = mean((0,), (-1, 0, 1)), mean((-1, 0, 1), (0,))
    out[0, :], out[-1, :] = along_rows[0, :], along_rows[-1, :]
    out[:, 0], out[:, -1] = along_cols[:, 0], along_cols[:, -1]
    for r in (0, -1):
        for c in (0, -1):
            out[r, c] = a[r, c]
    return out


def _fetch(name: str, stop=None, part=None, timeout: float = 30.0) -> bytes | None:
    """One square from the internet, as it is kept there (gzip of an HGT file); None when there is
    no such square. `stop()` is asked between pieces and ends it with Stopped; `part(done, total)`
    is told how far it has got. Nothing is sent but the square's name."""
    url = URL.format(band=name[:3], name=name)
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:      # the library's own plain name
            total = int(r.headers.get("Content-Length") or 0)
            got = bytearray()
            while True:
                if stop is not None and stop():
                    raise Stopped()
                piece = r.read(65536)
                if not piece:
                    return bytes(got)
                got += piece
                if part is not None:
                    part(len(got), total)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def why(e: Exception) -> str:
    """A failed fetch in plain words."""
    if isinstance(e, urllib.error.HTTPError):
        return f"the terrain store answered with error {e.code}"
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return "the internet could not be reached (no connection, or it is too slow)"
    if isinstance(e, (ValueError, EOFError, gzip.BadGzipFile)):
        return "what came back was not terrain data (a log-in page of a public network, perhaps)"
    return str(e) or e.__class__.__name__


@dataclass
class Fetched:
    """What GET TERRAIN did."""
    new: int = 0                    # squares fetched and kept
    sea: int = 0                    # squares the store does not have: kept as sea level
    already: int = 0                # held before
    stopped: bool = False           # CANCEL was pressed
    error: str = ""                 # why it ended early, in plain words

    def text(self) -> str:
        got = self.new + self.sea
        said = f"{got} square{'' if got == 1 else 's'} of terrain fetched" if got else "No terrain fetched"
        if self.already:
            said += f" ({self.already} held already)"
        if self.stopped:
            said += "; stopped at your word"
        if self.error:
            said += f". It ended early: {self.error}"
        return said + "."


# ---- what is worked out -----------------------------------------------------------------------------
@dataclass
class Profile:
    """The ground along the great circle from a to b."""
    a: tuple
    b: tuple
    distance_m: float
    dist: np.ndarray                # metres from a
    lats: np.ndarray
    lons: np.ndarray
    ground: np.ndarray              # metres above sea level; NaN where no terrain is held

    def gaps(self) -> list[tuple[float, float]]:
        """The stretches with no terrain held: [(from metres, to metres)]."""
        missing = np.isnan(self.ground)
        edges = np.flatnonzero(np.diff(np.concatenate(([False], missing, [False])).astype(np.int8)))
        last = len(missing) - 1
        return [(float(self.dist[max(0, start - 1)]), float(self.dist[min(last, end)]))
                for start, end in zip(edges[0::2], edges[1::2])]

    @property
    def missing_m(self) -> float:
        if len(self.dist) < 2:
            return 0.0 if not np.isnan(self.ground).any() else self.distance_m
        return float(np.isnan(self.ground).mean() * self.distance_m)


@dataclass
class Sight:
    """Can the antenna at a see the antenna at b?"""
    profile: Profile
    height_a_m: float               # the antennas, above the ground they stand on
    height_b_m: float
    freq_hz: float
    k: float
    state: str                      # "clear", "marginal" (in sight, Fresnel zone not), "blocked", "unknown"
    clear: bool | None = None       # the straight line clears the ground (None: an end has no terrain held)
    fresnel_clear: bool | None = None       # and 60 percent of the first Fresnel zone as well
    complete: bool = False          # terrain is held for the whole path
    worst_m: float | None = None    # the least height of the line over the ground (negative: under it by that much)
    worst_at_m: float = 0.0         # how far from a that is
    worst_place: tuple | None = None
    fresnel_worst: float | None = None      # the least clearance as a share of the first Fresnel radius there
    fresnel_at_m: float = 0.0
    fresnel_need_m: float = 0.0     # 60 percent of the first Fresnel radius at that place
    fresnel_over_m: float = 0.0     # and how far the line is over the ground there
    first_block_m: float | None = None      # where the line first meets the ground
    bulge: np.ndarray | None = None         # the earth's curve along the path, metres (0 at both ends)
    ray: np.ndarray | None = None           # the line between the antennas, metres above sea level
    fresnel: np.ndarray | None = None       # the first Fresnel radius along it, metres

    def numbers(self) -> str:
        """Distance, bearing and the heights of both ends, in words."""
        p = self.profile
        _, bearing = distance_bearing(p.a, p.b)
        ends = []
        for name, ground, mast in (("A", p.ground[0], self.height_a_m), ("B", p.ground[-1], self.height_b_m)):
            if np.isnan(ground):
                ends.append(f"{name}: ground height not held")
            else:
                ends.append(f"{name}: ground {feet_text(float(ground))}, antenna {mast * 3.28084:.0f} ft above it")
        return f"A to B {miles_text(p.distance_m)}, toward {bearing:03.0f}°. " + ". ".join(ends) + "."

    def verdict(self) -> str:
        """What it comes to, in plain words."""
        p = self.profile
        if self.state == "unknown":
            which = [n for n, g in (("A", p.ground[0]), ("B", p.ground[-1])) if np.isnan(g)]
            return (f"NOT KNOWN: no terrain is held at {' or '.join(which)}. GET TERRAIN fetches it.")
        at = f"{miles_text(self.worst_at_m)} from A"
        if self.state == "blocked":
            said = f"BLOCKED: the ground stands {feet_text(-self.worst_m)} above the sight line {at}."
        elif self.state == "marginal":
            said = (f"IN SIGHT, BUT ONLY JUST: {miles_text(self.fresnel_at_m)} from A the line is "
                    f"{feet_text(max(0.0, self.fresnel_over_m))} above the ground, and a full-strength signal wants "
                    f"{feet_text(self.fresnel_need_m)} clear there (60 percent of the first Fresnel zone at "
                    f"{self.freq_hz / 1e6:.3f} MHz): expect it weaker.")
        else:
            share = self.worst_at_m / p.distance_m if p.distance_m > 0 else 0.5
            if FRESNEL_ENDS <= share <= 1.0 - FRESNEL_ENDS:
                said = f"CLEAR: the line clears the ground by {feet_text(self.worst_m)} at its closest, {at}"
            else:                                # nearest the ground beside an antenna: that says nothing new
                said = (f"CLEAR: nothing stands in the line (it is nearest the ground beside "
                        f"{'A' if share < 0.5 else 'B'}'s own antenna)")
            said += f", and 60 percent of the first Fresnel zone at {self.freq_hz / 1e6:.3f} MHz is clear."
        if not self.complete:
            said += (f" BUT NO TERRAIN IS HELD for {miles_text(p.missing_m)} of this path: that part was left out, "
                     "so this may be wrong. GET TERRAIN fetches it.")
        return said


@dataclass
class Coverage:
    """Where an antenna can be seen from: radials swept outward from it."""
    place: tuple
    antenna_m: float
    rx_height_m: float
    radius_m: float
    k: float
    ground_m: float | None          # the ground where the antenna stands (None: no terrain held there)
    bearings: np.ndarray            # degrees, one for each radial
    dists: np.ndarray               # metres, one for each step outward
    seen: np.ndarray                # [radial, step]: in sight
    known: np.ndarray               # [radial, step]: terrain is held all the way out to here

    def lookup(self, lats, lons) -> np.ndarray:
        """SEEN, HIDDEN, UNKNOWN (no terrain held that far) or OUTSIDE (beyond the radius) for each place."""
        d, b = _away(self.place, lats, lons)
        step = float(self.dists[0])
        radial = np.rint(b / (360.0 / len(self.bearings))).astype(int) % len(self.bearings)
        ring = np.clip(np.rint(d / step).astype(int) - 1, 0, len(self.dists) - 1)
        out = np.where(self.known[radial, ring], np.where(self.seen[radial, ring], SEEN, HIDDEN), UNKNOWN)
        if self.ground_m is not None:
            out = np.where(d < step / 2, SEEN, out)      # where the antenna itself stands
        return np.where(d > self.radius_m, OUTSIDE, out).astype(np.int8)

    def at(self, lat: float, lon: float) -> bool | None:
        """In sight of the antenna (True), not (False), or not known / beyond the radius (None)."""
        got = int(self.lookup(np.array([lat]), np.array([lon]))[0])
        return True if got == SEEN else False if got == HIDDEN else None

    @property
    def share(self) -> float | None:
        """The part of the ground whose terrain is held that is in sight, 0 to 1 (None: none is held)."""
        weight = np.broadcast_to(self.dists, self.seen.shape)         # a ring's area grows with its distance
        known = float((weight * self.known).sum())
        return None if known <= 0 else float((weight * (self.seen & self.known)).sum()) / known

    @property
    def known_share(self) -> float:
        weight = np.broadcast_to(self.dists, self.seen.shape)
        return float((weight * self.known).sum() / weight.sum())

    def furthest_m(self) -> float:
        """The furthest ground in sight."""
        rings = np.nonzero((self.seen & self.known).any(axis=0))[0]
        return float(self.dists[rings[-1]]) if len(rings) else 0.0

    def text(self) -> str:
        if self.ground_m is None:
            return "NOT KNOWN: no terrain is held where A stands. GET TERRAIN fetches it."
        share = self.share
        said = (f"FROM A (ground {feet_text(self.ground_m)}, antenna {self.antenna_m * 3.28084:.0f} ft above it) an "
                f"antenna {self.rx_height_m * 3.28084:.0f} ft above the ground is in sight over "
                f"{100 * (share or 0.0):.0f} percent of the ground out to {miles_text(self.radius_m)}; the furthest "
                f"is {miles_text(self.furthest_m())} away. The tint is where.")
        if self.known_share < 0.995:
            said += (f" NO TERRAIN IS HELD for {100 * (1 - self.known_share):.0f} percent of the circle (hatched): "
                     "GET TERRAIN fetches it.")
        return said


# ---- the store, and the working out -----------------------------------------------------------------
class Terrain:
    """The squares held in a folder, and what they say. `fetch(name, stop, part)` brings one square
    from the internet (bytes as `_fetch` gives them, None for "there is none"): tests and checks put
    a stand-in there, and nothing but `get` ever calls it."""

    def __init__(self, folder: Path | str | None = None, fetch=None, cache: int = 24):
        self.folder = Path(folder) if folder is not None else config.data_dir() / "terrain"
        self.fetch = fetch or _fetch
        self._cache: OrderedDict[str, np.ndarray | None] = OrderedDict()
        self._room = cache
        self._lock = threading.RLock()

    # ---- what is held -----------------------------------------------------------------------------
    def _path(self, name: str) -> Path:
        return self.folder / f"{name}.hgt.gz"

    def _sea(self, name: str) -> Path:
        return self.folder / f"{name}.sea"

    def has(self, name: str) -> bool:
        return self._path(name).exists() or self._sea(name).exists()

    def held(self) -> list[str]:
        """The names of the squares held, in order."""
        names = set()
        if self.folder.is_dir():
            for f in self.folder.iterdir():
                name = f.name.split(".")[0]
                if f.name in (f"{name}.hgt.gz", f"{name}.sea"):
                    try:
                        tile_corner(name)
                    except ValueError:
                        continue
                    names.add(name)
        return sorted(names)

    def size_bytes(self) -> int:
        return sum(p.stat().st_size for n in self.held() for p in (self._path(n), self._sea(n)) if p.exists())

    def held_text(self) -> str:
        names = self.held()
        if not names:
            return "No terrain is held on this computer yet."
        corners = [tile_corner(n) for n in names]
        south, north = min(c[0] for c in corners), max(c[0] for c in corners) + 1
        west, east = min(c[1] for c in corners), max(c[1] for c in corners) + 1

        def deg(v: int, pos: str, neg: str) -> str:
            return f"{abs(v)}°{pos if v >= 0 else neg}"
        return (f"{len(names)} square{'' if len(names) == 1 else 's'} of terrain held, "
                f"{self.size_bytes() / 1e6:.1f} MB, between {deg(south, 'N', 'S')} and {deg(north, 'N', 'S')}, "
                f"{deg(west, 'E', 'W')} and {deg(east, 'E', 'W')}.")

    def store(self, name: str, heights: np.ndarray | None) -> None:
        """Keep a square (1201 x 1201 metres, north row first); None = there is none, it is sea."""
        tile_corner(name)
        self.folder.mkdir(parents=True, exist_ok=True)
        if heights is None:
            self._path(name).unlink(missing_ok=True)
            self._sea(name).write_bytes(b"")
        else:
            a = np.asarray(heights)
            if a.shape != (SIDE, SIDE):
                raise ValueError(f"a square kept here is {SIDE} x {SIDE}, not {a.shape}")
            tmp = self.folder / f"{name}.tmp"
            tmp.write_bytes(gzip.compress(a.astype(">i2").tobytes(), 6))
            os.replace(tmp, self._path(name))
            self._sea(name).unlink(missing_ok=True)
        with self._lock:
            self._cache.pop(name, None)

    def delete(self, names=None) -> int:
        """Forget squares (all of them when none are named). How many went."""
        gone = 0
        for name in (self.held() if names is None else list(names)):
            for p in (self._path(name), self._sea(name)):
                if p.exists():
                    p.unlink()
                    gone += 1
        with self._lock:
            self._cache.clear()
        return gone

    def missing(self, names) -> list[str]:
        return [n for n in names if not self.has(n)]

    def get(self, names, progress=None, stop=None) -> Fetched:
        """Fetch the squares named that are not held yet, reduce and keep them. Runs where it is
        called (the page calls it from a thread of its own). `progress(done, total, name, got,
        size)` is told before each square and as its bytes come in; `stop()` returning True ends
        it between pieces. The first failure ends it: what was fetched before is kept."""
        names = list(names)
        want = self.missing(names)
        out = Fetched(already=len(names) - len(want))
        for i, name in enumerate(want):
            if stop is not None and stop():
                out.stopped = True
                break
            if progress is not None:
                progress(i, len(want), name, 0, 0)
            try:
                raw = self.fetch(name, stop, None if progress is None else
                                 (lambda got, size, i=i, name=name: progress(i, len(want), name, got, size)))
                if raw is None:
                    self.store(name, None)
                    out.sea += 1
                else:
                    self.store(name, reduce(gzip.decompress(raw)))
                    out.new += 1
            except Stopped:
                out.stopped = True
                break
            except Exception as e:           # no internet, a damaged file, a full disk: say which, and stop
                out.error = f"{name}: {why(e)}"
                break
        if progress is not None:
            progress(out.new + out.sea, len(want), "", 0, 0)
        return out

    # ---- heights ----------------------------------------------------------------------------------
    def _tile(self, name: str) -> np.ndarray | None:
        with self._lock:
            if name in self._cache:
                self._cache.move_to_end(name)
                return self._cache[name]
            tile = None
            try:
                if self._path(name).exists():
                    a = reduce(gzip.decompress(self._path(name).read_bytes()))
                    tile = np.maximum(a, 0)              # voids and the sea floor read as sea level
                elif self._sea(name).exists():
                    tile = _SEA
            except (OSError, ValueError, EOFError):
                tile = None                              # a damaged file is as good as none
            self._cache[name] = tile
            while len(self._cache) > self._room:
                self._cache.popitem(last=False)
            return tile

    def heights(self, lats, lons, _edges: bool = True) -> np.ndarray:
        """The ground at many places, metres above sea level, between the samples by straight
        lines both ways (bilinear); NaN where no square is held."""
        lats = np.asarray(lats, float)
        lons = (np.asarray(lons, float) + 180.0) % 360.0 - 180.0
        lats, lons = np.broadcast_arrays(lats, lons)
        out = np.full(lats.shape, np.nan)
        la, lo = np.floor(lats).astype(np.int64), np.floor(lons).astype(np.int64)
        key = la * 1000 + lo
        for k in np.unique(key[np.isfinite(lats) & np.isfinite(lons)]):
            la0, lo0 = int((k + 500) // 1000), int((k + 500) % 1000 - 500)
            if not -90 <= la0 < 90:
                continue
            tile = self._tile(tile_name(la0 + 0.5, lo0 + 0.5))
            if tile is None:
                continue
            m = key == k
            r, c = (la0 + 1 - lats[m]) * (SIDE - 1), (lons[m] - lo0) * (SIDE - 1)
            r0 = np.clip(np.floor(r).astype(np.int64), 0, SIDE - 2)
            c0 = np.clip(np.floor(c).astype(np.int64), 0, SIDE - 2)
            fr, fc = r - r0, c - c0
            out[m] = ((1 - fr) * ((1 - fc) * tile[r0, c0] + fc * tile[r0, c0 + 1])
                      + fr * ((1 - fc) * tile[r0 + 1, c0] + fc * tile[r0 + 1, c0 + 1]))
        if _edges:
            # a place exactly on the line between two squares belongs to the northern or eastern
            # one by its name, but the other one's last row or column is the same ground
            edge = np.isnan(out) & ((lats == la) | (lons == lo))
            if edge.any():
                out[edge] = self.heights(lats[edge] - 1e-9 * (lats[edge] == la[edge]),
                                         lons[edge] - 1e-9 * (lons[edge] == lo[edge]), _edges=False)
        return out

    def height(self, lat: float, lon: float) -> float | None:
        """The ground at a place, metres above sea level; None where no square is held."""
        h = float(self.heights(np.array([lat]), np.array([lon]))[0])
        return None if math.isnan(h) else h

    # ---- a path -----------------------------------------------------------------------------------
    def profile(self, a, b, n: int | None = None) -> Profile:
        """The ground at n places evenly along the great circle from a to b (both ends among
        them). Without n: one about every 60 m, 4,000 at most."""
        a, b = (float(a[0]), float(a[1])), (float(b[0]), float(b[1]))
        total, bearing = distance_bearing(a, b)
        if n is None:
            n = int(max(50, min(4000, total / 60.0 + 2)))
        dist = np.linspace(0.0, total, max(2, int(n)))
        lats, lons = ahead(a, bearing, dist)
        lats[0], lons[0], lats[-1], lons[-1] = a[0], a[1], b[0], b[1]
        return Profile(a, b, total, dist, lats, lons, self.heights(lats, lons))

    def line_of_sight(self, a, height_a_m: float, b, height_b_m: float, freq_hz: float, k: float = K,
                      n: int | None = None) -> Sight:
        """Whether an antenna height_a_m above the ground at a can see one height_b_m above the
        ground at b. The earth is curved (k times its real radius: 4/3 for VHF in ordinary air),
        the line between the antennas is straight; the first Fresnel zone is reckoned at freq_hz.
        Where terrain is not held along the way that part is left out and `complete` is False;
        with none held at an end nothing can be said (state "unknown")."""
        p = self.profile(a, b, n)
        sight = Sight(p, float(height_a_m), float(height_b_m), float(freq_hz), float(k), "unknown")
        d, total = p.dist, p.distance_m
        sight.bulge = d * (total - d) / (2.0 * k * EARTH_M)
        sight.fresnel = np.sqrt(np.maximum(0.0, (LIGHT / max(1.0, freq_hz)) * d * (total - d) / max(total, 1e-9)))
        sight.complete = not bool(np.isnan(p.ground).any())
        if np.isnan(p.ground[0]) or np.isnan(p.ground[-1]):
            return sight
        top_a, top_b = p.ground[0] + height_a_m, p.ground[-1] + height_b_m
        sight.ray = top_a + (top_b - top_a) * (d / total if total > 0 else 0.0)
        over = sight.ray - (p.ground + sight.bulge)          # the line's height over the ground, NaN where unknown
        inner = over[1:-1]
        if len(inner) == 0 or np.isnan(inner).all():
            sight.clear, sight.fresnel_clear, sight.state = True, True, "clear"
            sight.worst_m, sight.fresnel_worst = float(min(height_a_m, height_b_m)), None
            return sight
        i = int(np.nanargmin(inner)) + 1
        sight.worst_m, sight.worst_at_m = float(over[i]), float(d[i])
        sight.worst_place = (float(p.lats[i]), float(p.lons[i]))
        sight.clear = bool(sight.worst_m >= 0.0)
        # The Fresnel zone is judged over the middle of the path only. Close to an antenna the zone
        # is narrower than the antenna is high off the ground a few metres out and no wider than
        # that for a long way, so beside a hand-held on level ground the ground is always "in the
        # zone": judged there, no path to a hand-held would ever be called clear.
        mid = (d[1:-1] >= FRESNEL_ENDS * total) & (d[1:-1] <= (1.0 - FRESNEL_ENDS) * total)
        with np.errstate(invalid="ignore", divide="ignore"):
            share = np.where(mid, inner / sight.fresnel[1:-1], np.nan)
        if np.isnan(share).all():
            sight.fresnel_clear = sight.clear
        else:
            j = int(np.nanargmin(share)) + 1
            sight.fresnel_worst, sight.fresnel_at_m = float(share[j - 1]), float(d[j])
            sight.fresnel_need_m = float(FRESNEL_SHARE * sight.fresnel[j])
            sight.fresnel_over_m = float(over[j])
            sight.fresnel_clear = bool(sight.clear and sight.fresnel_worst >= FRESNEL_SHARE)
        under = np.nonzero(np.nan_to_num(inner, nan=1.0) < 0.0)[0]
        sight.first_block_m = float(d[under[0] + 1]) if len(under) else None
        sight.state = "blocked" if not sight.clear else "clear" if sight.fresnel_clear else "marginal"
        return sight

    # ---- all round a hilltop ------------------------------------------------------------------------
    def coverage(self, place, antenna_m: float, radius_km: float, rx_height_m: float, k: float = K,
                 radials: int = 720, step_m: float | None = None) -> Coverage:
        """Where an antenna antenna_m above the ground at `place` can see an antenna rx_height_m
        above the ground, out to radius_km: radials swept outward, each place in sight when the
        line to it rises at least as steeply as the line to every piece of ground nearer in
        (heights taken off for the earth's curve, k as in line_of_sight). Beyond the first place
        on a radial where no terrain is held nothing is known."""
        place = (float(place[0]), float(place[1]))
        radius_m = float(radius_km) * 1000.0
        step = float(step_m) if step_m else max(90.0, radius_m / 700.0)
        dists = np.arange(1, int(radius_m / step) + 1) * step
        bearings = np.arange(radials) * (360.0 / radials)
        ground = self.height(*place)
        if ground is None or len(dists) == 0:
            blank = np.zeros((radials, len(dists)), bool)
            return Coverage(place, antenna_m, rx_height_m, radius_m, k, None, bearings, dists, blank, blank.copy())
        lats, lons = ahead(place, bearings[:, None], dists[None, :])
        h = self.heights(lats, lons)
        known = np.logical_and.accumulate(~np.isnan(h), axis=1)
        eye = ground + antenna_m
        z = np.where(known, h, -1e9) - dists ** 2 / (2.0 * k * EARTH_M)      # as seen on a flat earth
        slope = (z - eye) / dists
        nearer = np.empty_like(slope)                        # the steepest line to any ground nearer in
        nearer[:, 0] = -np.inf
        nearer[:, 1:] = np.maximum.accumulate(slope, axis=1)[:, :-1]
        seen = known & ((z + rx_height_m - eye) / dists >= nearer - 1e-12)
        return Coverage(place, float(antenna_m), float(rx_height_m), radius_m, float(k), float(ground), bearings,
                        dists, seen, known)


_SEA = np.zeros((SIDE, SIDE), np.int16)


def shared(ctx) -> Terrain:
    """The one Terrain of the running program, made at first use and kept on ctx: any page that
    wants the height of the ground asks here."""
    t = getattr(ctx, "terrain", None)
    if t is None:
        t = ctx.terrain = Terrain()
    return t
