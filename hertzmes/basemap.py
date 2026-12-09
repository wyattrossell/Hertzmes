"""The offline base map behind the MAP page: coast, lakes and rivers, built-up areas, country,
state and county lines, highways and towns, all kept in the program (the folder `basemap`
beside this file) so that the map needs no internet. (The streets inside towns are not
kept in the program: see streets.py, which fetches them a county at a time when asked.) `devtools/build_basemap.py` makes
those files from public data: Natural Earth (public domain), the US Census Bureau's
boundary and TIGER/Line road files (public domain) and GeoNames (CC BY 4.0).

Positions are Web-Mercator "world" coordinates, as street maps use: x and y from 0 to 1
across the whole world, x eastward from 180 W, y southward from 85 N. A layer is a great
many small pieces (a stretch of road, the part of a lake inside one grid square), each a
run of 16-bit offsets from its own origin, with its bounding box kept apart so that the
pieces in view are found with one comparison. Nothing here needs Qt.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

DIR = Path(__file__).with_name("basemap")
BREAK = -32768                      # in a filled piece: the next ring starts here
MIN_ZOOM, MAX_ZOOM = 1, 16          # zoom z draws the world 256 * 2**z pixels wide
ROAD_FREEWAY, ROAD_US, ROAD_STATE = 0, 1, 2
# Beyond what comes with the program: the streets of the counties the operator has fetched
# (streets.py). These are the kinds of line in a county's file.
ST_FREEWAY, ST_HIGHWAY, ST_MAIN, ST_STREET, ST_RAMP, ST_SERVICE, ST_TRACK, ST_PATH = range(8)
STREETS_FROM = 13                   # the zoom from which a town's streets are drawn, where they are held
NAMES_FROM = 14                     # and from which roads have their names written along them
ADMIN_COUNTRY, ADMIN_STATE, ADMIN_COUNTY = 0, 1, 2
CREDIT = "Map: Natural Earth, US Census Bureau, GeoNames"


# ---- where things are -------------------------------------------------------------------
def to_world(lat: float, lon: float) -> tuple[float, float]:
    lat = max(-85.0, min(85.0, lat))
    return (lon + 180.0) / 360.0, 0.5 - math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) / (2 * math.pi)


def from_world(x: float, y: float) -> tuple[float, float]:
    return math.degrees(2 * math.atan(math.exp((0.5 - y) * 2 * math.pi)) - math.pi / 2), x * 360.0 - 180.0


def metres_per_pixel(lat: float, zoom: float) -> float:
    return 40_075_017.0 * math.cos(math.radians(lat)) / (256.0 * 2 ** zoom)


# ---- a layer ------------------------------------------------------------------------------
class Layer:
    def __init__(self, path: Path):
        with np.load(path) as z:
            self.xy = z["xy"]
            self.start = z["start"].astype(np.int64)
            self.ox, self.oy = z["ox"], z["oy"]
            self.bbox = z["bbox"]
            self.cls = z["cls"]
            self.label = z["label"]
            self.unit = float(z["unit"])
            text = str(z["names"])
        self.names = text.split("\n") if text else []

    def __len__(self) -> int:
        return len(self.cls)

    def pieces(self, x0: float, y0: float, x1: float, y1: float, classes=None) -> np.ndarray:
        """The numbers of the pieces that reach into a rectangle of the world."""
        b = self.bbox
        hit = (b[:, 2] >= x0) & (b[:, 0] <= x1) & (b[:, 3] >= y0) & (b[:, 1] <= y1)
        if classes is not None:
            hit &= np.isin(self.cls, classes)
        return np.nonzero(hit)[0]

    def rings(self, i: int) -> list:
        """A piece's points in world coordinates: one array for a line, one for each ring of
        a filled piece."""
        raw = self.xy[self.start[i]:self.start[i + 1]]
        cuts = np.nonzero(raw[:, 0] == BREAK)[0]
        parts = np.split(raw, cuts) if len(cuts) else [raw]
        out = []
        for k, part in enumerate(parts):
            if k:
                part = part[1:]                      # the marker itself
            if len(part):
                out.append(np.column_stack([self.ox[i] + part[:, 0] * self.unit,
                                            self.oy[i] + part[:, 1] * self.unit]))
        return out

    def name(self, i: int) -> str:
        n = int(self.label[i])
        return self.names[n] if 0 <= n < len(self.names) else ""


@lru_cache(maxsize=None)
def layer(name: str) -> Layer | None:
    """A layer by name (None when its file is not there: the map then goes without it)."""
    try:
        return Layer(DIR / f"{name}.npz")
    except (OSError, ValueError, KeyError):
        return None


def available() -> bool:
    return (DIR / "land_lo.npz").exists()


# ---- towns ----------------------------------------------------------------------------------
class Places:
    """Every town of a thousand people or more, the most populous first."""

    def __init__(self, path: Path):
        with np.load(path) as z:
            self.x, self.y, self.pop, self.capital = z["x"], z["y"], z["pop"], z["capital"]
            self.names = str(z["names"]).split("\n")

    def within(self, x0: float, y0: float, x1: float, y1: float, least: int, most: int = 400) -> list:
        """(name, x, y, population, is a capital) of towns of at least `least` people in a
        rectangle, the largest first, at most `most` of them."""
        n = int(np.searchsorted(-self.pop.astype(np.int64), -int(least), side="right"))
        x, y = self.x[:n], self.y[:n]
        idx = np.nonzero((x >= x0) & (x <= x1) & (y >= y0) & (y <= y1))[0][:most]
        return [(self.names[i], float(self.x[i]), float(self.y[i]), int(self.pop[i]), bool(self.capital[i]))
                for i in idx]


@lru_cache(maxsize=1)
def places() -> Places | None:
    try:
        return Places(DIR / "places.npz")
    except (OSError, ValueError, KeyError):
        return None


@lru_cache(maxsize=1)
def labels() -> dict:
    """{"states": [[name, x, y]], "counties": [[name, x, y, width]]} for the United States."""
    try:
        with open(DIR / "labels.json", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"states": [], "counties": []}


# ---- what is drawn at each zoom --------------------------------------------------------------
def least_population(zoom: int) -> int:
    """How small a town may be and still be named."""
    table = {1: 5_000_000, 2: 3_000_000, 3: 1_500_000, 4: 700_000, 5: 300_000, 6: 150_000, 7: 60_000,
             8: 25_000, 9: 10_000, 10: 4_000, 11: 2_000}
    return table.get(int(zoom), 1_000 if zoom > 11 else 5_000_000)


def plan(zoom: int) -> dict:
    """Which layers, and which classes of each, make up the map at a zoom."""
    z = int(zoom)
    hi = z >= 7
    out = {
        "land": "land_hi" if hi else "land_lo",
        "coast": "coast_hi" if hi else "coast_lo",
        "lakes": "lakes_hi" if hi else "lakes_lo",
        "shore": "shore_hi" if hi else "shore_lo",
        "rivers": None, "river_classes": (),
        "urban": z >= 7,
        "admin": (ADMIN_COUNTRY,) if z < 4 else (ADMIN_COUNTRY, ADMIN_STATE) if z < 8
        else (ADMIN_COUNTRY, ADMIN_STATE, ADMIN_COUNTY),
        "roads": None, "road_classes": (),
        "state_names": 4 <= z <= 7,
        "county_names": z >= 9,
        "least_population": least_population(z),
        "streets": (), "street_names": (),
    }
    # streets, where the operator has fetched them: first the main roads and a town's grid as
    # fine lines, then everything, and names from the zoom at which they can be read
    if z == 13:
        out["streets"] = (ST_MAIN, ST_STREET, ST_RAMP)
    elif z == 14:
        out["streets"] = (ST_FREEWAY, ST_HIGHWAY, ST_MAIN, ST_STREET, ST_RAMP)
        out["street_names"] = (ST_FREEWAY, ST_HIGHWAY, ST_MAIN)
    elif z == 15:
        out["streets"] = (ST_FREEWAY, ST_HIGHWAY, ST_MAIN, ST_STREET, ST_RAMP, ST_SERVICE, ST_TRACK)
        out["street_names"] = (ST_FREEWAY, ST_HIGHWAY, ST_MAIN, ST_STREET)
    elif z >= 16:
        out["streets"] = (ST_FREEWAY, ST_HIGHWAY, ST_MAIN, ST_STREET, ST_RAMP, ST_SERVICE, ST_TRACK, ST_PATH)
        out["street_names"] = (ST_FREEWAY, ST_HIGHWAY, ST_MAIN, ST_STREET, ST_SERVICE, ST_TRACK, ST_PATH)
    if 4 <= z < 7:
        out["rivers"], out["river_classes"] = "rivers_lo", (0,) if z < 6 else (0, 1)
    elif hi:
        out["rivers"], out["river_classes"] = "rivers_hi", (0, 1) if z < 9 else (0, 1, 2)
    if 5 <= z <= 7:
        out["roads"], out["road_classes"] = "roads_lo", (ROAD_FREEWAY,)
    elif 8 <= z <= 10:
        out["roads"], out["road_classes"] = "roads_mid", (ROAD_FREEWAY,) if z == 8 else (ROAD_FREEWAY, ROAD_US)
    elif z >= 11:
        out["roads"], out["road_classes"] = "roads_hi", (ROAD_FREEWAY, ROAD_US, ROAD_STATE)
    return out


def shield(text: str) -> tuple[str, str]:
    """A road's stored name as (kind, words): ("I", "75"), ("U", "25E"), ("S", "80"), or
    ("M", "Hal Rogers Pkwy") for a road known by a name."""
    kind, _, words = text.partition("|")
    return (kind, words) if words else ("", "")
