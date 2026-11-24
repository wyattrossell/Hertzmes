"""Builds the offline base map in hertzmes/basemap/ from public map data.

    .venv\\Scripts\\python.exe -I devtools\\build_basemap.py <folder with the downloads>

The folder holds what these sources publish (nothing here is fetched by this script):
  ne\\        Natural Earth GeoJSON (github.com/nvkelso/natural-earth-vector, public domain):
             ne_50m_land, ne_10m_land, ne_50m_lakes, ne_10m_lakes, ne_10m_lakes_north_america,
             ne_50m_rivers_lake_centerlines, ne_10m_rivers_lake_centerlines,
             ne_10m_rivers_north_america, ne_10m_urban_areas,
             ne_10m_admin_0_boundary_lines_land, ne_10m_admin_1_states_provinces_lines,
             ne_10m_roads
  census\\    US Census Bureau cartographic boundary files (public domain):
             county_5m.zip (cb_2023_us_county_5m), state_5m.zip (cb_2023_us_state_5m)
  tiger\\     US Census Bureau TIGER/Line 2023 primary and secondary roads, one file a state
             (public domain): prisec_NN.zip (tl_2023_NN_prisecroads)
  geonames\\  GeoNames cities1000.zip (geonames.org, CC BY 4.0: credited in the README)

Everything is turned into Web-Mercator "world" coordinates (x and y from 0 to 1, y down)
and cut into small pieces whose points are 16-bit offsets from the piece's own origin, so
the program can pick out the pieces in view with one comparison and draw only those. See
hertzmes/basemap.py for the reading side.
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import time
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "hertzmes", "basemap")
EARTH = 40_075_017.0            # metres round the equator: one world unit there
SPAN = 60_000                   # a piece is never wider or taller than this many units
BREAK = -32768                  # in a filled piece: the next ring starts here
T0 = time.time()


def say(*a):
    print(f"[{time.time() - T0:6.0f}s]", *a, flush=True)


# ---- geometry ----------------------------------------------------------------------------
def merc(lonlat: np.ndarray) -> np.ndarray:
    lat = np.clip(lonlat[:, 1], -85.0, 85.0)
    x = (lonlat[:, 0] + 180.0) / 360.0
    y = 0.5 - np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)) / (2 * np.pi)
    return np.column_stack([x, y])


def metres(p: np.ndarray, m: float) -> float:
    """m metres as world units at this line's latitude."""
    y = float(p[len(p) // 2, 1])
    lat = 2 * math.atan(math.exp((0.5 - y) * 2 * math.pi)) - math.pi / 2
    return m / (EARTH * max(0.05, math.cos(lat)))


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


def densify(p: np.ndarray, longest: float) -> np.ndarray:
    """Put points into any stretch longer than `longest`, so that it can be cut into pieces."""
    d = np.hypot(*(p[1:] - p[:-1]).T)
    if len(d) == 0 or d.max() <= longest:
        return p
    out = [p[:1]]
    last = 0
    for i in np.nonzero(d > longest)[0]:
        out.append(p[last + 1:i + 1])
        n = int(math.ceil(d[i] / longest))
        t = np.arange(1, n)[:, None] / n
        out.append(p[i] + (p[i + 1] - p[i]) * t)
        last = i
    out.append(p[last + 1:])
    return np.concatenate(out)


def clip_half(p: np.ndarray, axis: int, v: float, keep_low: bool):
    """A ring (no repeated end point) cut by a straight edge; what is left on one side."""
    c = p[:, axis]
    inside = c <= v if keep_low else c >= v
    if inside.all():
        return p
    if not inside.any():
        return None
    nxt = np.roll(p, -1, axis=0)
    cross = inside != np.roll(inside, -1)
    t = (v - c[cross]) / (nxt[cross, axis] - c[cross])
    ip = p[cross] + (nxt[cross] - p[cross]) * t[:, None]
    ip[:, axis] = v
    i_in, i_x = np.nonzero(inside)[0], np.nonzero(cross)[0]
    order = np.argsort(np.concatenate([i_in.astype(float), i_x + 0.5]), kind="stable")
    return np.concatenate([p[i_in], ip])[order]


def tiles(rings: list, size: float):
    """One polygon (its rings, outer and holes alike) cut along a square grid: yields the
    rings that fall in each square. Odd-even filling of the cut rings gives the cut polygon."""
    allp = np.concatenate(rings)
    lo, hi = allp.min(axis=0), allp.max(axis=0)
    ix0, iy0 = int(math.floor(lo[0] / size)), int(math.floor(lo[1] / size))
    ix1, iy1 = int(math.floor(hi[0] / size)) + 1, int(math.floor(hi[1] / size)) + 1
    stack = [(rings, ix0, ix1, iy0, iy1)]
    while stack:
        rs, x0, x1, y0, y1 = stack.pop()
        if not rs:
            continue
        if x1 - x0 <= 1 and y1 - y0 <= 1:
            yield rs
            continue
        axis = 0 if x1 - x0 >= y1 - y0 else 1
        mid = (x0 + x1) // 2 if axis == 0 else (y0 + y1) // 2
        low = [q for q in (clip_half(r, axis, mid * size, True) for r in rs) if q is not None and len(q) >= 3]
        high = [q for q in (clip_half(r, axis, mid * size, False) for r in rs) if q is not None and len(q) >= 3]
        if axis == 0:
            stack.append((low, x0, mid, y0, y1))
            stack.append((high, mid, x1, y0, y1))
        else:
            stack.append((low, x0, x1, y0, mid))
            stack.append((high, x0, x1, mid, y1))


# ---- a layer being written ------------------------------------------------------------------
class Layer:
    def __init__(self, name: str, unit_exp: int):
        self.name, self.unit = name, 2.0 ** -unit_exp
        self.xy, self.start, self.ox, self.oy, self.bbox, self.cls, self.label = [], [0], [], [], [], [], []
        self.names: list[str] = []
        self._name_no: dict[str, int] = {}
        self.n = 0

    def name_no(self, text: str) -> int:
        if not text:
            return -1
        if text not in self._name_no:
            self._name_no[text] = len(self.names)
            self.names.append(text)
        return self._name_no[text]

    def _piece(self, q: np.ndarray, cls: int, label: int, breaks=None) -> None:
        mn, mx = q.min(axis=0), q.max(axis=0)
        assert (mx - mn <= SPAN + 2).all(), (self.name, mx - mn)
        o = (mn + mx) // 2
        off = (q - o).astype(np.int16)
        if breaks:
            parts, last = [], 0
            for b in breaks:
                parts += [off[last:b], np.array([[BREAK, BREAK]], np.int16)]
                last = b
            off = np.concatenate(parts + [off[last:]])
        self.xy.append(off)
        self.n += len(off)
        self.start.append(self.n)
        self.ox.append(o[0] * self.unit)
        self.oy.append(o[1] * self.unit)
        self.bbox.append((mn[0] * self.unit, mn[1] * self.unit, mx[0] * self.unit, mx[1] * self.unit))
        self.cls.append(cls)
        self.label.append(label)

    def line(self, p: np.ndarray, cls: int = 0, label: int = -1, most: int = 160) -> None:
        """A line, cut into pieces of at most `most` points that each fit a piece's span."""
        q = np.round(densify(p, self.unit * SPAN / 3) / self.unit).astype(np.int64)
        q = q[np.concatenate([[True], (q[1:] != q[:-1]).any(axis=1)])]
        i = 0
        while i < len(q) - 1:
            seg = q[i:i + most]
            fits = ((np.maximum.accumulate(seg, axis=0) - np.minimum.accumulate(seg, axis=0)) <= SPAN).all(axis=1)
            k = max(2, int(fits.sum()))
            self._piece(seg[:k], cls, label)
            i += k - 1

    def fill(self, rings: list, cls: int = 0) -> None:
        """The rings of one polygon inside one grid square."""
        qs = []
        for r in rings:
            q = np.round(r / self.unit).astype(np.int64)
            q = q[np.concatenate([[True], (q[1:] != q[:-1]).any(axis=1)])]
            if len(q) >= 3:
                qs.append(q)
        if not qs:
            return
        breaks = list(np.cumsum([len(q) for q in qs])[:-1])
        self._piece(np.concatenate(qs), cls, -1, breaks)

    def polygon(self, rings: list, cls: int = 0) -> None:
        size = self.unit * SPAN * 0.775            # the grid square: comfortably inside a piece's span
        size = 1.0 / round(1.0 / size)
        for rs in tiles(rings, size):
            self.fill(rs, cls)

    def save(self) -> None:
        if not self.cls:
            say(self.name, "is empty")
            return
        path = os.path.join(OUT, self.name + ".npz")
        np.savez_compressed(
            path, xy=np.concatenate(self.xy), start=np.array(self.start, np.uint32),
            ox=np.array(self.ox), oy=np.array(self.oy), bbox=np.array(self.bbox, np.float32),
            cls=np.array(self.cls, np.uint8), label=np.array(self.label, np.int32), unit=np.array(self.unit),
            names=np.array("\n".join(self.names)))
        say(f"{self.name}: {len(self.cls)} pieces, {self.n} points, {os.path.getsize(path) / 1e6:.2f} MB")


# ---- reading the sources ----------------------------------------------------------------------
def geojson(src: str, name: str):
    """(properties with lower-case keys, list of lines or rings as lon/lat arrays, is polygon)"""
    with open(os.path.join(src, "ne", name + ".geojson"), encoding="utf-8") as f:
        data = json.load(f)
    for ft in data["features"]:
        g = ft["geometry"]
        if not g:
            continue
        props = {k.lower(): v for k, v in ft["properties"].items()}
        kind, c = g["type"], g["coordinates"]
        if kind == "LineString":
            yield props, [np.array(c, float)[:, :2]], False
        elif kind == "MultiLineString":
            yield props, [np.array(x, float)[:, :2] for x in c], False
        elif kind == "Polygon":
            yield props, [np.array(x, float)[:, :2] for x in c], True
        elif kind == "MultiPolygon":
            for poly in c:
                yield props, [np.array(x, float)[:, :2] for x in poly], True


def dbf(data: bytes) -> list:
    n, hlen, rlen = struct.unpack("<IHH", data[4:12])
    fields, pos = [], 32
    while data[pos] != 0x0D:
        fields.append((data[pos:pos + 11].split(b"\0")[0].decode(), data[pos + 16]))
        pos += 32
    rows = []
    for i in range(n):
        rec = data[hlen + i * rlen: hlen + (i + 1) * rlen]
        off, row = 1, {}
        for name, ln in fields:
            row[name] = rec[off:off + ln].decode("latin1").strip()
            off += ln
        rows.append(row)
    return rows


def shapefile(path: str):
    """(attributes, parts as lon/lat arrays) for each line or polygon in a zipped shapefile."""
    with zipfile.ZipFile(path) as zf:
        shp = next(n for n in zf.namelist() if n.endswith(".shp"))
        rows = dbf(zf.read(shp[:-4] + ".dbf"))
        raw = zf.read(shp)
    pos, i = 100, 0
    while pos < len(raw):
        size = struct.unpack(">i", raw[pos + 4:pos + 8])[0] * 2
        rec = raw[pos + 8:pos + 8 + size]
        pos += 8 + size
        if struct.unpack("<i", rec[:4])[0] in (3, 5):
            nparts, npts = struct.unpack("<ii", rec[36:44])
            parts = list(np.frombuffer(rec, "<i4", nparts, 44)) + [npts]
            pts = np.frombuffer(rec, "<f8", npts * 2, 44 + 4 * nparts).reshape(-1, 2)
            yield rows[i], [pts[a:b] for a, b in zip(parts, parts[1:])]
        i += 1


# ---- the layers -----------------------------------------------------------------------------------
def land(src: str) -> None:
    for name, source, unit, tol in (("land_lo", "ne_50m_land", 22, 0.0), ("land_hi", "ne_10m_land", 24, 60.0)):
        fills, coast = Layer(name, unit), Layer(name.replace("land", "coast"), unit)
        for _props, rings, _ in geojson(src, source):
            rs = []
            for r in rings:
                p = merc(r)[:-1]                       # GeoJSON repeats the first point at the end
                if tol:
                    p = simplify(np.concatenate([p, p[:1]]), metres(p, tol))[:-1]
                if len(p) >= 3:
                    rs.append(p)
                    coast.line(np.concatenate([p, p[:1]]))
            if rs:
                fills.polygon(rs)
        fills.save()
        coast.save()


def water(src: str) -> None:
    for name, sources, unit, tol in (("lakes_lo", ("ne_50m_lakes",), 22, 0.0),
                                     ("lakes_hi", ("ne_10m_lakes", "ne_10m_lakes_north_america"), 24, 40.0)):
        fills, shore = Layer(name, unit), Layer(name.replace("lakes", "shore"), unit)
        for source in sources:
            for _props, rings, _ in geojson(src, source):
                rs = []
                for r in rings:
                    p = merc(r)[:-1]
                    if tol:
                        p = simplify(np.concatenate([p, p[:1]]), metres(p, tol))[:-1]
                    if len(p) >= 3:
                        rs.append(p)
                        shore.line(np.concatenate([p, p[:1]]))
                if rs:
                    fills.polygon(rs)
        fills.save()
        shore.save()
    for name, sources, unit, tol in (("rivers_lo", ("ne_50m_rivers_lake_centerlines",), 22, 0.0),
                                     ("rivers_hi", ("ne_10m_rivers_lake_centerlines", "ne_10m_rivers_north_america"),
                                      24, 40.0)):
        rivers = Layer(name, unit)
        for source in sources:
            for props, lines, _ in geojson(src, source):
                rank = props.get("scalerank") or 9
                cls = 0 if rank <= 5 else 1 if rank <= 8 else 2
                for ln in lines:
                    p = merc(ln)
                    if tol:
                        p = simplify(p, metres(p, tol))
                    if len(p) >= 2:
                        rivers.line(p, cls)
        rivers.save()


def urban(src: str) -> None:
    layer = Layer("urban", 23)
    for _props, rings, _ in geojson(src, "ne_10m_urban_areas"):
        rs = []
        for r in rings:
            p = merc(r)
            p = simplify(p, metres(p, 90.0))[:-1]
            if len(p) >= 3:
                rs.append(p)
        if rs:
            layer.polygon(rs)
    layer.save()


def ring_centre(p: np.ndarray) -> tuple:
    """Centre of area of a ring."""
    x, y = p[:, 0], p[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    cross = x * y1 - x1 * y
    area = cross.sum() / 2
    if abs(area) < 1e-18:
        return float(x.mean()), float(y.mean()), 0.0
    return float(((x + x1) * cross).sum() / (6 * area)), float(((y + y1) * cross).sum() / (6 * area)), abs(area)


def borders(src: str) -> dict:
    """Countries and states from Natural Earth; US counties and states from the Census
    Bureau's county file, in which a line shared by two counties appears in both: lines found
    twice are drawn once (as a state line where the two counties are in different states),
    and lines found only once (the coast, the national border) are left to the other layers."""
    out = Layer("admin", 24)                      # cls 0 country, 1 state or province, 2 county
    for props, lines, _ in geojson(src, "ne_10m_admin_0_boundary_lines_land"):
        for ln in lines:
            out.line(simplify(merc(ln), metres(merc(ln), 40.0)), 0)
    for props, lines, _ in geojson(src, "ne_10m_admin_1_states_provinces_lines"):
        if props.get("adm0_a3") == "USA" or "boundary" not in (props.get("featurecla") or "").lower():
            continue
        if (props.get("featurecla") or "") not in ("Admin-1 boundary", "Admin-1 region boundary"):
            continue
        for ln in lines:
            out.line(simplify(merc(ln), metres(merc(ln), 40.0)), 1)

    counties, labels = [], {"states": [], "counties": []}
    for row, parts in shapefile(os.path.join(src, "census", "county_5m.zip")):
        rings = [np.round(r * 1e6).astype(np.int64) for r in parts]
        counties.append((row, rings))
        big = max(parts, key=len)
        m = merc(big)
        cx, cy, _ = ring_centre(m[:-1])
        labels["counties"].append([row["NAME"], round(cx, 7), round(cy, 7),
                                   round(float(m[:, 0].max() - m[:, 0].min()), 6)])
    seen: dict = {}
    for ci, (row, rings) in enumerate(counties):
        for q in rings:
            a = q[:-1]
            b = q[1:]
            for (ax, ay), (bx, by) in zip(a.tolist(), b.tolist()):
                key = (ax, ay, bx, by) if (ax, ay) <= (bx, by) else (bx, by, ax, ay)
                seen.setdefault(key, []).append(ci)
    for ci, (row, rings) in enumerate(counties):
        for q in rings:
            pts = q.tolist()
            kinds = []
            for (ax, ay), (bx, by) in zip(pts[:-1], pts[1:]):
                key = (ax, ay, bx, by) if (ax, ay) <= (bx, by) else (bx, by, ax, ay)
                owners = seen[key]
                if len(owners) < 2 or min(owners) != ci:
                    kinds.append(-1)                  # the outer edge, or drawn by the other county
                else:
                    other = max(owners)
                    kinds.append(1 if counties[other][0]["STATEFP"] != row["STATEFP"] else 2)
            i = 0
            while i < len(kinds):
                j = i
                while j < len(kinds) and kinds[j] == kinds[i]:
                    j += 1
                if kinds[i] >= 0:
                    out.line(merc(q[i:j + 1] / 1e6), kinds[i])
                i = j
    out.save()
    for row, parts in shapefile(os.path.join(src, "census", "state_5m.zip")):
        best = max((ring_centre(merc(r)[:-1]) for r in parts), key=lambda c: c[2])
        labels["states"].append([row["NAME"], round(best[0], 6), round(best[1], 6)])
    return labels


ROAD_FREEWAY, ROAD_US, ROAD_STATE = 0, 1, 2


def shield(fullname: str, rttyp: str) -> str:
    """"I|75", "U|25E", "S|80", or "M|Hal Rogers Pkwy" for a road known by a name."""
    digits = [t for t in fullname.replace("-", " ").split() if any(ch.isdigit() for ch in t)]
    if rttyp in ("I", "U", "S") and digits:
        return f"{rttyp}|{digits[0]}"
    return f"M|{fullname}" if fullname else ""


def roads(src: str) -> None:
    lods = (("roads_lo", 20, 400.0), ("roads_mid", 22, 60.0), ("roads_hi", 24, 15.0))
    layers = [Layer(n, u) for n, u, _ in lods]
    seen = [set(), set(), set()]

    def add(p: np.ndarray, cls: int, text: str, lod_ok) -> None:
        q = p
        for k in (2, 1, 0):                           # the finest first; each coarser one from the one before
            if not lod_ok(k):
                return
            q = simplify(q, metres(q, lods[k][2]))
            if len(q) < 2:
                return
            a = tuple(np.round(q[0] * 4e6).astype(np.int64))
            b = tuple(np.round(q[-1] * 4e6).astype(np.int64))
            key = (min(a, b), max(a, b), len(q), cls)
            if key in seen[k]:
                continue                              # the same stretch under another of its names
            seen[k].add(key)
            layers[k].line(q, cls, layers[k].name_no(text))

    files = sorted(f for f in os.listdir(os.path.join(src, "tiger")) if f.startswith("prisec_"))
    for n, f in enumerate(files):
        # interstates first, so that where a road has several numbers the interstate's is kept
        rows = list(shapefile(os.path.join(src, "tiger", f)))
        rows.sort(key=lambda rp: "IUSMCO".find(rp[0]["RTTYP"] or "O"))
        for row, parts in rows:
            freeway, kind = row["MTFCC"] == "S1100", row["RTTYP"]
            if freeway:
                cls = ROAD_FREEWAY
            elif kind == "U":
                cls = ROAD_US
            elif kind == "S":
                cls = ROAD_STATE
            else:
                continue
            text = shield(row["FULLNAME"], kind)
            for part in parts:
                p = merc(part)
                add(p, cls, text, lambda k, c=cls, i=(kind == "I"): (k == 2) or (k == 1 and c <= ROAD_US)
                    or (k == 0 and c == ROAD_FREEWAY and i))
        if n % 8 == 7:
            say(f"roads: {n + 1}/{len(files)} states")
    for props, lines, _ in geojson(src, "ne_10m_roads"):       # everywhere else, from Natural Earth
        if props.get("sov_a3") == "USA" or (props.get("featurecla") or "") != "Road":
            continue
        kind = props.get("type") or ""
        if kind in ("Major Highway", "Beltway", "Bypass") or props.get("expressway"):
            cls = ROAD_FREEWAY
        elif kind == "Secondary Highway":
            cls = ROAD_US
        elif kind in ("Road", "Unknown"):
            cls = ROAD_STATE
        else:
            continue
        rank = props.get("scalerank") or 9
        for ln in lines:
            add(merc(ln), cls, "", lambda k, c=cls, r=rank: (k == 2) or (k == 1 and c <= ROAD_US)
                or (k == 0 and c == ROAD_FREEWAY and r <= 5))
    for layer in layers:
        layer.save()


# GeoNames gives this hamlet in Boyd County the population of a whole census division
# (288,649), which would put it on the map as Kentucky's third city
WRONG = {("Meads", "US", "KY")}


def places(src: str) -> None:
    with zipfile.ZipFile(os.path.join(src, "geonames", "cities1000.zip")) as zf:
        lines = zf.read("cities1000.txt").decode("utf-8").splitlines()
    rows = []
    for ln in lines:
        c = ln.split("\t")
        if c[7] in ("PPLX", "PPLQ", "PPLH", "PPLW", "PPLCH"):      # parts of towns, and places that are no more
            continue
        if (c[1], c[8], c[10]) in WRONG:
            continue
        rows.append((int(c[14] or 0), c[1], float(c[5]), float(c[4]), c[7] in ("PPLC", "PPLA")))
    rows.sort(key=lambda r: -r[0])
    xy = merc(np.array([(r[2], r[3]) for r in rows]))
    names = "\n".join(r[1] for r in rows)
    path = os.path.join(OUT, "places.npz")
    np.savez_compressed(path, x=xy[:, 0].astype(np.float32), y=xy[:, 1].astype(np.float32),
                        pop=np.array([r[0] for r in rows], np.uint32),
                        capital=np.array([r[4] for r in rows], bool), names=np.array(names))
    say(f"places: {len(rows)} towns, {os.path.getsize(path) / 1e6:.2f} MB")


def main() -> None:
    src = sys.argv[1]
    only = set(sys.argv[2:])
    os.makedirs(OUT, exist_ok=True)
    steps = {"land": land, "water": water, "urban": urban, "roads": roads, "places": places}
    for name, fn in steps.items():
        if not only or name in only:
            say("building", name)
            fn(src)
    if not only or "borders" in only:
        say("building borders")
        labels = borders(src)
        with open(os.path.join(OUT, "labels.json"), "w", encoding="utf-8") as f:
            json.dump(labels, f, ensure_ascii=False, separators=(",", ":"))
    total = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT))
    say(f"done: {total / 1e6:.1f} MB in {OUT}")


if __name__ == "__main__":
    main()
