"""Streets for the offline map: every road, street and track of a US county, with its name.

The base map that comes with the program (basemap.py) stops at freeways, US and state
highways. The streets inside towns are far too much to ship for a whole country (about
4 GB), so they are fetched a county at a time, ONLY when the operator asks, from the US
Census Bureau's TIGER/Line 2023 "all roads" files (public domain; one zipped shapefile a
county, `tl_2023_<county number>_roads.zip`, with the fields LINEARID, FULLNAME, RTTYP and
MTFCC), and turned into one compact file a county in `streets\\` in the data folder. After
that the map needs no internet. Nothing about the operator or the station is sent: these
are plain downloads of public files, and which counties were asked for is all the Census
Bureau's server sees.

`counties.json` beside this file lists every county with its state, the box it lies in and
the size of its roads file. It was made from two public Census Bureau files: the
cartographic boundary file `cb_2023_us_county_5m` (names, states, outlines) and the
directory listing of `www2.census.gov/geo/tiger/TIGER2023/ROADS/` (sizes).

A county's file has the layout of a base-map layer (basemap.Layer): lines in the map's own
world coordinates, cut into pieces of 16-bit offsets with their boxes kept apart, a class
for each piece (below) and its name. A second name of a line already stored is kept as a
piece of class + ALIAS: it is there to be written, not drawn.

No Qt here."""

from __future__ import annotations

import io
import json
import math
import os
import struct
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import basemap, config

YEAR = 2023
URL = "https://www2.census.gov/geo/tiger/TIGER2023/ROADS/tl_2023_{fips}_roads.zip"
CREDIT = "Streets: US Census Bureau, TIGER/Line 2023"

# what a line is (the numbers are the base map's, so that its plan for each zoom can name them)
FREEWAY, HIGHWAY, MAIN, STREET = basemap.ST_FREEWAY, basemap.ST_HIGHWAY, basemap.ST_MAIN, basemap.ST_STREET
RAMP, SERVICE, TRACK, PATH = basemap.ST_RAMP, basemap.ST_SERVICE, basemap.ST_TRACK, basemap.ST_PATH
CLASSES = (FREEWAY, HIGHWAY, MAIN, STREET, RAMP, SERVICE, TRACK, PATH)
CLASS_WORDS = {FREEWAY: "freeway", HIGHWAY: "highway", MAIN: "main road", STREET: "street", RAMP: "ramp",
               SERVICE: "service road, alley or drive", TRACK: "track", PATH: "path"}
ALIAS = 16                          # class + ALIAS: another name of a line already stored
# whose number a road carries (the Census Bureau's RTTYP)
ROUTE_NONE, ROUTE_I, ROUTE_US, ROUTE_STATE, ROUTE_COUNTY, ROUTE_OTHER = range(6)
_ROUTES = {"I": ROUTE_I, "U": ROUTE_US, "S": ROUTE_STATE, "C": ROUTE_COUNTY, "O": ROUTE_OTHER}

UNIT_EXP = 26                       # a point is kept to 2**-26 of the world: half a metre in Kentucky
SPAN = 60_000                       # a piece is never wider or taller than this many units
MOST = 120                          # nor longer than this many points
TOLERANCE_M = 1.0                   # points within this of the line through their neighbours are dropped
EARTH = 40_075_017.0
DISK_SHARE = 0.2                    # a county's file here against the size of its download (0.19 for the one real county tried)
CACHE = 8                           # counties kept in memory at once

BREAK = basemap.BREAK


class StreetsError(Exception):
    """Something the operator can be told in a sentence."""


def folder() -> Path:
    return config.data_dir() / "streets"


# ---- the list of counties -------------------------------------------------------------------
@dataclass(frozen=True)
class CountyInfo:
    fips: str                       # five digits: two of the state, three of the county
    name: str                       # "Franklin County"
    state: str                      # "KY"
    west: float
    south: float
    east: float
    north: float
    kb: int                         # the size of its roads file to fetch

    @property
    def box(self) -> tuple[float, float, float, float]:
        """The box it lies in, in world coordinates (x0, y0, x1, y1)."""
        x0, y1 = basemap.to_world(self.south, self.west)
        x1, y0 = basemap.to_world(self.north, self.east)
        return x0, y0, x1, y1

    def distance_km(self, lat: float, lon: float) -> float:
        """From a place to the nearest point of the county's box (0 inside it)."""
        la = min(max(lat, self.south), self.north)
        lo = min(max(lon, self.west), self.east)
        return _km(lat, lon, la, lo)


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


@lru_cache(maxsize=1)
def _table() -> tuple[dict, dict]:
    try:
        with open(Path(__file__).with_name("counties.json"), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}, {}
    rows = {c[0]: CountyInfo(c[0], c[1], c[2], float(c[3]), float(c[4]), float(c[5]), float(c[6]), int(c[7]))
            for c in doc.get("counties", [])}
    return rows, dict(doc.get("states", {}))


def counties() -> list[CountyInfo]:
    return list(_table()[0].values())


def county(fips: str) -> CountyInfo | None:
    return _table()[0].get(str(fips))


def states() -> list[tuple[str, str]]:
    """(two letters, name) of every state and territory there are road files for, by name."""
    return sorted(_table()[1].items(), key=lambda s: s[1])


def state_name(state: str) -> str:
    return _table()[1].get(state.upper(), state.upper())


def counties_of(state: str) -> list[CountyInfo]:
    """Every county of a state (two letters, or its name), by name."""
    want = state.strip().upper()
    by_name = {name.upper(): code for code, name in _table()[1].items()}
    want = by_name.get(want, want)
    return sorted((c for c in counties() if c.state == want), key=lambda c: c.name)


def counties_near(lat: float, lon: float, km: float) -> list[CountyInfo]:
    """The counties any part of which may lie within `km` of a place, the nearest first. It
    goes by the box a county lies in, so now and then one a little further off comes too."""
    found = [(c.distance_km(lat, lon), c) for c in counties()
             if abs(lat - c.south) < 30 or abs(lat - c.north) < 30]
    return [c for d, c in sorted(found, key=lambda dc: (dc[0], dc[1].fips)) if d <= km]


def estimate(which) -> tuple[int, int]:
    """(bytes to fetch, bytes it will take on this computer, roughly) for some counties."""
    kb = sum((county(f) if isinstance(f, str) else f).kb for f in which if isinstance(f, CountyInfo) or county(f))
    return kb * 1024, int(kb * 1024 * DISK_SHARE)


def megabytes(n: float) -> str:
    mb = n / 1e6
    return f"{mb:.0f} MB" if mb >= 10 else f"{mb:.1f} MB" if mb >= 0.1 else "under 0.1 MB"


# ---- reading the Census Bureau's file -----------------------------------------------------------
def _dbf(data: bytes) -> list[dict]:
    n, hlen, rlen = struct.unpack("<IHH", data[4:12])
    fields, pos = [], 32
    while pos < len(data) and data[pos] != 0x0D:
        fields.append((data[pos:pos + 11].split(b"\0")[0].decode("ascii", "replace"), data[pos + 16]))
        pos += 32
    rows = []
    for i in range(n):
        rec = data[hlen + i * rlen: hlen + (i + 1) * rlen]
        off, row = 1, {}
        for name, ln in fields:
            row[name] = rec[off:off + ln].decode("utf-8", "replace").strip()
            off += ln
        rows.append(row)
    return rows


def read_roads(data: bytes):
    """(attributes, parts as lon/lat arrays) of every line in a zipped roads shapefile."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            shp = next(n for n in zf.namelist() if n.lower().endswith(".shp"))
            rows = _dbf(zf.read(shp[:-4] + ".dbf"))
            raw = zf.read(shp)
    except (zipfile.BadZipFile, StopIteration, KeyError, struct.error) as e:
        raise StreetsError("what came is not a roads file from the Census Bureau") from e
    pos, i = 100, 0
    while pos + 8 <= len(raw) and i < len(rows):
        size = struct.unpack(">i", raw[pos + 4:pos + 8])[0] * 2
        rec = raw[pos + 8:pos + 8 + size]
        pos += 8 + size
        if len(rec) >= 44 and struct.unpack("<i", rec[:4])[0] == 3:
            nparts, npts = struct.unpack("<ii", rec[36:44])
            parts = list(np.frombuffer(rec, "<i4", nparts, 44)) + [npts]
            pts = np.frombuffer(rec, "<f8", npts * 2, 44 + 4 * nparts).reshape(-1, 2)
            yield rows[i], [pts[a:b] for a, b in zip(parts, parts[1:])]
        i += 1


def classify(mtfcc: str, rttyp: str = "") -> int | None:
    """What kind of line a Census Bureau feature code is (None: not drawn). The Bureau has
    no class between "secondary road" and "local road", so a local road that carries a
    state, US or county route number is taken as a main road."""
    code = mtfcc.strip().upper()
    if code == "S1100":
        return FREEWAY
    if code == "S1200":
        return HIGHWAY
    if code == "S1400":
        return MAIN if rttyp.strip().upper() in ("I", "U", "S", "C") else STREET
    if code == "S1630":
        return RAMP
    if code in ("S1640", "S1730", "S1740", "S1750", "S1780"):       # service drive, alley, private road, parking lot
        return SERVICE
    if code == "S1500":
        return TRACK
    if code in ("S1710", "S1720", "S1820", "S1830"):                # walkway, stairs, bike path, bridle path
        return PATH
    return None


def tidy(name: str) -> str:
    """A road's name as the map writes it ("I- 64" is the Bureau's way of writing I-64)."""
    name = " ".join(name.split())
    return name.replace("I- ", "I-") if name.startswith("I- ") else name


def _merc(lonlat: np.ndarray) -> np.ndarray:
    lat = np.clip(lonlat[:, 1], -85.0, 85.0)
    return np.column_stack([(lonlat[:, 0] + 180.0) / 360.0,
                            0.5 - np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)) / (2 * np.pi)])


def simplify(p: np.ndarray, tol: float) -> np.ndarray:
    """Douglas-Peucker: drop points that are within tol of the line through their neighbours."""
    n = len(p)
    if n < 3:
        return p
    keep = np.zeros(n, bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        seg = p[b] - p[a]
        rel = p[a + 1:b] - p[a]
        length = math.hypot(seg[0], seg[1])
        if length == 0.0:
            d = np.hypot(rel[:, 0], rel[:, 1])
        else:
            d = np.abs(rel[:, 0] * seg[1] - rel[:, 1] * seg[0]) / length
        i = int(d.argmax())
        if d[i] > tol:
            m = a + 1 + i
            keep[m] = True
            stack.append((a, m))
            stack.append((m, b))
    return p[keep]


def in_view(x: np.ndarray, y: np.ndarray, w: float, h: float, margin: float = 0.0):
    """The longest unbroken part of a line (screen coordinates) that lies inside the picture,
    cut where it crosses the edge: (xs, ys), or None when no part of it is in view."""
    x0, y0 = x[:-1], y[:-1]
    dx, dy = x[1:] - x0, y[1:] - y0
    t0, t1 = np.zeros(len(dx)), np.ones(len(dx))
    with np.errstate(divide="ignore", invalid="ignore"):
        for step, gap in ((-dx, x0 - margin), (dx, w - margin - x0), (-dy, y0 - margin), (dy, h - margin - y0)):
            r = gap / step
            t0 = np.where(step < 0, np.maximum(t0, r), t0)
            t1 = np.where(step > 0, np.minimum(t1, r), t1)
            t1 = np.where((step == 0) & (gap < 0), -1.0, t1)
    seen = t1 > t0
    if not seen.any():
        return None
    part = np.hypot(dx, dy) * np.where(seen, t1 - t0, 0.0)
    best, best_len, first, run = None, 0.0, None, 0.0
    t0l, t1l, seenl, partl = t0.tolist(), t1.tolist(), seen.tolist(), part.tolist()
    for k in range(len(seenl) + 1):
        ok = k < len(seenl) and seenl[k]
        if ok and first is not None and t0l[k] > 0.0:            # it left the picture and came back: a new part
            if run > best_len:
                best, best_len = (first, k - 1), run
            first, run = None, 0.0
        if ok:
            if first is None:
                first = k
            run += partl[k]
            if t1l[k] < 1.0 or k == len(seenl) - 1:
                if run > best_len:
                    best, best_len = (first, k), run
                first, run = None, 0.0
        elif first is not None:
            if run > best_len:
                best, best_len = (first, k - 1), run
            first, run = None, 0.0
    if best is None:
        return None
    a, b = best
    xs = np.concatenate([[x0[a] + t0[a] * dx[a]], x0[a:b + 1] + t1[a:b + 1] * dx[a:b + 1]])
    ys = np.concatenate([[y0[a] + t0[a] * dy[a]], y0[a:b + 1] + t1[a:b + 1] * dy[a:b + 1]])
    return xs, ys



class _Writer:
    """A county's lines being gathered (the writing side of basemap.Layer's layout)."""

    def __init__(self):
        self.unit = 2.0 ** -UNIT_EXP
        self.xy, self.start, self.ox, self.oy, self.bbox, self.cls, self.label, self.route = [], [0], [], [], [], [], [], []
        self.names: list[str] = []
        self._name_no: dict[str, int] = {}
        self._seen: dict[bytes, set] = {}
        self.n = 0

    def name_no(self, text: str) -> int:
        if not text:
            return -1
        if text not in self._name_no:
            self._name_no[text] = len(self.names)
            self.names.append(text)
        return self._name_no[text]

    def line(self, world: np.ndarray, cls: int, name: str, route: int) -> None:
        q = np.round(world / self.unit).astype(np.int64)
        q = q[np.concatenate([[True], (q[1:] != q[:-1]).any(axis=1)])]
        if len(q) < 2:
            return
        # the same line under another of its names: kept once to draw, and once more for each name
        key = min(q.tobytes(), q[::-1].tobytes())
        had = self._seen.get(key)
        if had is not None:
            if not name or name in had:
                return
            had.add(name)
            cls |= ALIAS
        else:
            self._seen[key] = {name}
        label = self.name_no(name)
        i = 0
        while i < len(q) - 1:
            seg = q[i:i + MOST]
            fits = ((np.maximum.accumulate(seg, axis=0) - np.minimum.accumulate(seg, axis=0)) <= SPAN).all(axis=1)
            k = max(2, int(fits.sum()))
            piece = seg[:k]
            if not fits[:k].all():                   # one stretch longer than a piece can hold: put points into it
                a, b = piece[0], piece[1]
                steps = int(np.abs(b - a).max() // (SPAN // 2)) + 1
                mid = np.round(a + (b - a) * (np.arange(1, steps)[:, None] / steps)).astype(np.int64)
                q = np.concatenate([q[:i + 1], mid, q[i + 1:]])
                continue
            mn, mx = piece.min(axis=0), piece.max(axis=0)
            o = (mn + mx) // 2
            self.xy.append((piece - o).astype(np.int16))
            self.n += len(piece)
            self.start.append(self.n)
            self.ox.append(o[0] * self.unit)
            self.oy.append(o[1] * self.unit)
            self.bbox.append((mn[0] * self.unit, mn[1] * self.unit, mx[0] * self.unit, mx[1] * self.unit))
            self.cls.append(cls)
            self.label.append(label)
            self.route.append(route)
            i += k - 1

    def arrays(self) -> dict:
        return dict(xy=np.concatenate(self.xy) if self.xy else np.zeros((0, 2), np.int16),
                    start=np.array(self.start, np.uint32), ox=np.array(self.ox, np.float64),
                    oy=np.array(self.oy, np.float64), bbox=np.array(self.bbox, np.float32).reshape(-1, 4),
                    cls=np.array(self.cls, np.uint8), label=np.array(self.label, np.int32),
                    route=np.array(self.route, np.uint8), unit=np.array(self.unit),
                    names=np.array("\n".join(self.names)))


def convert(data: bytes) -> dict:
    """A county's zipped roads shapefile as the arrays of its file here."""
    rows = []
    for row, parts in read_roads(data):
        cls = classify(row.get("MTFCC", ""), row.get("RTTYP", ""))
        if cls is None:
            continue
        kind = (row.get("RTTYP") or "").strip().upper()
        name = tidy(row.get("FULLNAME", ""))
        # the more important first, so that a line with several names is drawn as the most it is
        # (a US highway that is also a town's Main Street is drawn as the highway, and named as both)
        rows.append((cls, "IUSCOM".find(kind) if kind and kind in "IUSCOM" else 9, len(rows), name,
                     _ROUTES.get(kind, ROUTE_NONE), parts))
    rows.sort(key=lambda r: r[:3])
    out = _Writer()
    for cls, _order, _n, name, route, parts in rows:
        for part in parts:
            if len(part) < 2:
                continue
            p = _merc(np.asarray(part, float))
            lat = float(part[len(part) // 2][1])
            p = simplify(p, TOLERANCE_M / (EARTH * max(0.05, math.cos(math.radians(lat)))))
            out.line(p, cls, name, route)
    if not out.cls:
        raise StreetsError("that roads file has no roads in it")
    return out.arrays()


# ---- a county held on this computer ----------------------------------------------------------------
class Held(basemap.Layer):
    """A county's streets, read from its file: a base-map layer with each piece's route kind."""

    def __init__(self, path: Path):
        super().__init__(path)
        with np.load(path) as z:
            self.route = z["route"]
        self.base = self.cls & (ALIAS - 1)           # the class without the "another name" mark
        self.alias = (self.cls & ALIAS) != 0

    def line(self, i: int) -> np.ndarray:
        """A piece's points in world coordinates."""
        raw = self.xy[self.start[i]:self.start[i + 1]].astype(np.float64)
        raw *= self.unit
        raw[:, 0] += self.ox[i]
        raw[:, 1] += self.oy[i]
        return raw

    def drawn(self, x0: float, y0: float, x1: float, y1: float, classes=None) -> np.ndarray:
        """The pieces to draw in a rectangle: each line once, whatever its names."""
        return self.pieces(x0, y0, x1, y1, CLASSES if classes is None else classes)

    def named(self, x0: float, y0: float, x1: float, y1: float, classes=None) -> np.ndarray:
        """The pieces with a name in a rectangle, second names of a line among them."""
        b = self.bbox
        hit = (b[:, 2] >= x0) & (b[:, 0] <= x1) & (b[:, 3] >= y0) & (b[:, 1] <= y1) & (self.label >= 0)
        if classes is not None:
            hit &= np.isin(self.base, classes)
        return np.nonzero(hit)[0]


@dataclass
class Line:
    """One stretch of road from a query."""
    cls: int
    name: str
    route: int
    points: np.ndarray              # world coordinates, one row a point
    alias: bool = False             # another name of a stretch that is also given without this mark
    fips: str = ""


def _write_json(path: Path, doc) -> None:
    tmp = path.with_name(path.name + ".tmp")
    for attempt in range(6):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=0)
            os.replace(tmp, path)
            return
        except PermissionError:                      # Windows had the file open for a moment (a virus scanner)
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


class Store:
    """What is held in one folder: the index, the counties' files, and the few in memory."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else folder()
        self._lock = threading.RLock()
        self._open: OrderedDict[str, Held] = OrderedDict()
        self.generation = 0                          # goes up whenever what is held changes: maps draw again
        self.index: dict[str, dict] = {}
        try:
            with open(self.root / "index.json", encoding="utf-8") as f:
                doc = json.load(f)
            self.index = {k: v for k, v in doc.get("counties", {}).items()
                          if isinstance(v, dict) and len(v.get("box", ())) == 4 and (self.root / f"{k}.npz").exists()}
        except (OSError, ValueError, AttributeError):
            pass

    # -- what is held
    def path(self, fips: str) -> Path:
        return self.root / f"{fips}.npz"

    def has(self, fips: str) -> bool:
        return fips in self.index

    def held(self) -> list[dict]:
        """An entry for each county held: fips, name, state, box, bytes, pieces, points, names, fetched."""
        with self._lock:
            return sorted((dict(v, fips=k) for k, v in self.index.items()), key=lambda e: (e["state"], e["name"]))

    def by_state(self) -> list[tuple[str, int, int]]:
        """(state, counties held, bytes) for each state something is held of."""
        out: dict[str, list] = {}
        for e in self.held():
            row = out.setdefault(e["state"], [0, 0])
            row[0] += 1
            row[1] += int(e.get("bytes", 0))
        return [(s, n, size) for s, (n, size) in sorted(out.items())]

    def size(self) -> int:
        return sum(int(e.get("bytes", 0)) for e in self.index.values())

    def _save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        _write_json(self.root / "index.json", {"year": YEAR, "credit": CREDIT, "counties": self.index})

    # -- putting a county in, taking it out
    def add(self, fips: str, data: bytes, stamp: str = "") -> dict:
        """Convert a county's zipped roads file and keep it. Returns its index entry."""
        arrays = convert(data)
        info = county(fips)
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f"{fips}.tmp.npz"
        np.savez_compressed(tmp, **arrays)
        b = arrays["bbox"]
        entry = {"name": info.name if info else f"County {fips}", "state": info.state if info else "",
                 "box": [float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 2].max()), float(b[:, 3].max())],
                 "bytes": tmp.stat().st_size, "pieces": int(len(arrays["cls"])), "points": int(len(arrays["xy"])),
                 "names": len(str(arrays["names"]).split("\n")) if str(arrays["names"]) else 0,
                 "fetched": stamp}
        with self._lock:
            self._open.pop(fips, None)
            os.replace(tmp, self.path(fips))
            self.index[fips] = entry
            self._save()
            self.generation += 1
        return dict(entry, fips=fips)

    def get(self, fips: str, fetcher=None, stamp: str = "") -> dict:
        """Fetch one county and keep it."""
        return self.add(fips, (fetcher or fetch)(fips), stamp)

    def get_many(self, which, progress=None, cancelled=None, fetcher=None, stamp: str = "", skip_held: bool = True) -> dict:
        """Fetch several counties one after another. `progress(done, total, name)` is called
        before each and at the end; `cancelled()` is asked before each. Returns {"got": n,
        "skipped": n (held already), "failed": [(name, why)], "cancelled": bool, "offline":
        bool}. It stops at the first county for which the server cannot be reached at all (no
        internet), so that a hundred are not tried in vain."""
        todo = [str(f.fips if isinstance(f, CountyInfo) else f) for f in which]
        out = {"got": 0, "skipped": 0, "failed": [], "cancelled": False, "offline": False}
        n = 0
        for n, fips in enumerate(todo):
            info = county(fips)
            name = f"{info.name}, {info.state}" if info else fips
            if cancelled is not None and cancelled():
                out["cancelled"] = True
                break
            if progress is not None:
                progress(n, len(todo), name)
            if skip_held and self.has(fips):
                out["skipped"] += 1
                continue
            try:
                self.get(fips, fetcher, stamp)
                out["got"] += 1
            except Offline as e:
                out["failed"].append((name, str(e)))
                out["offline"] = True
                break
            except (StreetsError, OSError, ValueError) as e:
                out["failed"].append((name, str(e) or type(e).__name__))
        if progress is not None:
            progress(len(todo) if not (out["cancelled"] or out["offline"]) else n, len(todo), "")
        return out

    def delete(self, fips: str) -> bool:
        with self._lock:
            if fips not in self.index:
                return False
            del self.index[fips]
            self._open.pop(fips, None)
            self._save()
            self.generation += 1
        try:
            self.path(fips).unlink()
        except OSError:
            pass
        return True

    def delete_state(self, state: str) -> int:
        gone = [e["fips"] for e in self.held() if e["state"] == state.upper()]
        return sum(1 for f in gone if self.delete(f))

    # -- looking
    def in_box(self, x0: float, y0: float, x1: float, y1: float) -> list[str]:
        """The counties held whose box reaches into a rectangle of the world."""
        if not self.index:
            return []
        with self._lock:
            return [k for k, v in self.index.items()
                    if v["box"][2] >= x0 and v["box"][0] <= x1 and v["box"][3] >= y0 and v["box"][1] <= y1]

    def layer(self, fips: str) -> Held | None:
        """A county's lines, read when first wanted; only the last few asked for stay in memory."""
        with self._lock:
            lay = self._open.get(fips)
            if lay is not None:
                self._open.move_to_end(fips)
                return lay
            if fips not in self.index:
                return None
            try:
                lay = Held(self.path(fips))
            except (OSError, ValueError, KeyError):
                return None
            self._open[fips] = lay
            while len(self._open) > CACHE:
                self._open.popitem(last=False)
            return lay

    def layers(self, x0: float, y0: float, x1: float, y1: float) -> list[tuple[str, Held]]:
        out = []
        for fips in self.in_box(x0, y0, x1, y1):
            lay = self.layer(fips)
            if lay is not None:
                out.append((fips, lay))
        return out

    def in_memory(self) -> list[str]:
        return list(self._open)

    def query(self, x0: float, y0: float, x1: float, y1: float, classes=None, aliases: bool = True) -> list[Line]:
        """Every stretch of road that reaches into a rectangle of the world (by its own box),
        the most important first."""
        out = []
        for fips, lay in self.layers(x0, y0, x1, y1):
            b = lay.bbox
            hit = (b[:, 2] >= x0) & (b[:, 0] <= x1) & (b[:, 3] >= y0) & (b[:, 1] <= y1)
            if classes is not None:
                hit &= np.isin(lay.base, classes)
            if not aliases:
                hit &= ~lay.alias
            for i in np.nonzero(hit)[0]:
                out.append(Line(int(lay.base[i]), lay.name(int(i)), int(lay.route[i]), lay.line(int(i)),
                                bool(lay.alias[i]), fips))
        out.sort(key=lambda ln: ln.cls)
        return out

    def names_near(self, lat: float, lon: float, metres: float = 60.0) -> list[str]:
        """The names of the roads that pass within some metres of a place, the nearest first."""
        x, y = basemap.to_world(lat, lon)
        d = metres / (EARTH * max(0.05, math.cos(math.radians(lat))))
        found: dict[str, float] = {}
        for ln in self.query(x - d, y - d, x + d, y + d):
            if not ln.name:
                continue
            a, b = ln.points[:-1], ln.points[1:]
            ab = b - a
            t = np.clip(((x - a[:, 0]) * ab[:, 0] + (y - a[:, 1]) * ab[:, 1]) / np.maximum((ab ** 2).sum(axis=1), 1e-30), 0, 1)
            near = float(np.hypot(a[:, 0] + t * ab[:, 0] - x, a[:, 1] + t * ab[:, 1] - y).min())
            if near <= d and near < found.get(ln.name, 9.0):
                found[ln.name] = near
        return sorted(found, key=found.get)


_stores: dict[str, Store] = {}


def store() -> Store:
    """The streets held in the data folder (one Store a folder, made when first asked for)."""
    root = folder()
    key = str(root)
    s = _stores.get(key)
    if s is None:
        s = _stores[key] = Store(root)
    return s


# ---- fetching ------------------------------------------------------------------------------------------
class Offline(StreetsError):
    """The Census Bureau's server could not be reached at all."""


def _fetch(fips: str, timeout: float = 60.0) -> bytes:
    """A county's zipped roads file from the Census Bureau. Only the county's number is sent."""
    url = URL.format(fips=fips)
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:      # the library's own plain name
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise StreetsError("the Census Bureau has no roads file for that county") from e
        raise StreetsError(f"the Census Bureau's server answered with error {e.code}") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise Offline("The Census Bureau's server could not be reached: is this computer on the internet?") from e


fetch = _fetch                      # tests and checks put a stand-in here: fn(fips) -> the zip's bytes


# ---- a made-up county, for tests and checks -----------------------------------------------------------
def write_shapefile(lines) -> bytes:
    """A zipped roads shapefile like the Census Bureau's, from (FULLNAME, RTTYP, MTFCC,
    [(lon, lat), ...]) rows. For tests and screen checks: nothing real is ever written."""
    shp, dbf = [], []
    for n, (name, rttyp, mtfcc, pts) in enumerate(lines):
        p = np.asarray(pts, "<f8").reshape(-1, 2)
        body = struct.pack("<i4d2i", 3, p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max(), 1, len(p)) \
            + struct.pack("<i", 0) + p.tobytes()
        shp.append(struct.pack(">2i", n + 1, len(body) // 2) + body)
        dbf.append(b" " + f"{1100000000 + n:<22}".encode() + name.encode("utf-8")[:100].ljust(100)
                   + rttyp.encode().ljust(1) + mtfcc.encode().ljust(5))
    allp = np.concatenate([np.asarray(ln[3], float).reshape(-1, 2) for ln in lines])
    body = b"".join(shp)
    head = struct.pack(">i5i", 9994, 0, 0, 0, 0, 0) + struct.pack(">i", (100 + len(body)) // 2) \
        + struct.pack("<2i", 1000, 3) + struct.pack("<8d", allp[:, 0].min(), allp[:, 1].min(), allp[:, 0].max(),
                                                    allp[:, 1].max(), 0, 0, 0, 0)
    fields = (("LINEARID", 22), ("FULLNAME", 100), ("RTTYP", 1), ("MTFCC", 5))
    rlen = 1 + sum(ln for _, ln in fields)
    dhead = struct.pack("<B3BIHH20x", 3, 123, 1, 1, len(lines), 32 + 32 * len(fields) + 1, rlen)
    for fname, ln in fields:
        dhead += fname.encode().ljust(11, b"\0") + b"C" + b"\0" * 4 + bytes([ln, 0]) + b"\0" * 14
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("tl_2023_00000_roads.shp", head + body)
        zf.writestr("tl_2023_00000_roads.dbf", dhead + b"\r" + b"".join(dbf) + b"\x1a")
        zf.writestr("tl_2023_00000_roads.cpg", "UTF-8")
    return out.getvalue()
