"""Fox hunting: finding a hidden transmitter from bearings.

One bearing says which way the transmitter lies, not how far. The distance comes from taking
bearings at two or more different places: the lines cross at the transmitter. That is all
there is to it, and it is what this module works out, with an honest idea of how far off
the crossing may be. A second, rougher, estimate comes from how much stronger the signal
became after moving towards it (free space: twice as strong in voltage is half as far);
hills and buildings upset that one badly, so it is only ever offered as a rough check.

No Qt and no hardware here. Distances are metres, bearings degrees from true north."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config

EARTH_M = 6_371_000.0
BEARING_ERROR_DEG = 10.0        # how far off one swept bearing may well be (the sweep steps 15 degrees)


@dataclass
class Bearing:
    lat: float                  # where it was taken
    lon: float
    bearing: float              # which way the signal was strongest
    level_db: float | None = None       # how strong it read at its strongest (the receiver's own scale)
    contrast_db: float | None = None    # how much stronger than the weakest direction
    when: float = 0.0
    by_hand: bool = False


@dataclass
class Fix:
    lat: float
    lon: float
    error_m: float              # how far off it may well be (one sigma, the worse direction)
    used: int                   # how many bearings went into it
    behind: int = 0             # how many of them point away from it (reflections, mistakes)


def offset(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    """(metres east, metres north) of a place from another: good for the few tens of
    kilometres a hunt covers."""
    return (math.radians(lon - lon0) * EARTH_M * math.cos(math.radians((lat + lat0) / 2)),
            math.radians(lat - lat0) * EARTH_M)


def at(lat0: float, lon0: float, east: float, north: float) -> tuple[float, float]:
    lat = lat0 + math.degrees(north / EARTH_M)
    return lat, lon0 + math.degrees(east / (EARTH_M * math.cos(math.radians((lat + lat0) / 2))))


def ahead(lat: float, lon: float, bearing: float, metres: float) -> tuple[float, float]:
    """The place `metres` away along a bearing."""
    a = math.radians(bearing)
    return at(lat, lon, metres * math.sin(a), metres * math.cos(a))


def distance_bearing(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    e, n = offset(lat0, lon0, lat, lon)
    return math.hypot(e, n), math.degrees(math.atan2(e, n)) % 360.0


def _apart(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def locate(bearings: list, error_deg: float = BEARING_ERROR_DEG) -> tuple[Fix | None, str]:
    """Where the bearings cross. Returns (fix, "") or (None, why there is none yet)."""
    if len(bearings) < 2:
        return None, ("Take a bearing here, then move a good way to one side and take another: "
                      "where the two lines cross is the transmitter." if bearings else "")
    lat0 = sum(b.lat for b in bearings) / len(bearings)
    lon0 = sum(b.lon for b in bearings) / len(bearings)
    pts = [offset(lat0, lon0, b.lat, b.lon) for b in bearings]
    if max(math.hypot(p[0] - q[0], p[1] - q[1]) for p in pts for q in pts) < 30.0:
        return None, "The bearings were all taken at the same place: move a good way to one side and take another."
    # two lines that run nearly side by side cross somewhere, but nowhere that can be trusted
    spread = max(min(_apart(a.bearing, b.bearing), 180.0 - _apart(a.bearing, b.bearing))
                 for a in bearings for b in bearings)
    if spread < 8.0:
        return None, ("The bearings run nearly side by side, so where they cross cannot be trusted. Move across "
                      "the line of the bearing, not along it, and take another.")
    dirs = [(math.sin(math.radians(b.bearing)), math.cos(math.radians(b.bearing))) for b in bearings]
    weights = [1.0] * len(bearings)
    x = y = 0.0
    for _ in range(3):                           # nearer bearings count for more: their lines are surer there
        sxx = sxy = syy = bx = by = 0.0
        for (px, py), (dx, dy), w in zip(pts, dirs, weights):
            nx, ny = dy, -dx                     # across the line
            sxx += w * nx * nx
            sxy += w * nx * ny
            syy += w * ny * ny
            c = nx * px + ny * py
            bx += w * nx * c
            by += w * ny * c
        det = sxx * syy - sxy * sxy
        if abs(det) < 1e-9 * (sxx + syy) ** 2:
            return None, "The bearings do not cross anywhere definite."
        x, y = (syy * bx - sxy * by) / det, (sxx * by - sxy * bx) / det
        weights = [1.0 / max(50.0, math.hypot(x - px, y - py) * math.tan(math.radians(error_deg))) ** 2
                   for px, py in pts]
    behind = sum(1 for (px, py), (dx, dy) in zip(pts, dirs) if (x - px) * dx + (y - py) * dy <= 0)
    if behind * 2 >= len(bearings):
        return None, ("The bearings spread apart instead of coming together: they cross behind you. One of them "
                      "is probably a reflection. Take it again, or take another somewhere else.")
    # how far off: each line is unsure by its distance times the bearing error, across itself
    sxx = sxy = syy = 0.0
    for (px, py), (dx, dy) in zip(pts, dirs):
        nx, ny = dy, -dx
        s2 = max(20.0, math.hypot(x - px, y - py) * math.tan(math.radians(error_deg))) ** 2
        sxx += nx * nx / s2
        sxy += nx * ny / s2
        syy += ny * ny / s2
    det = sxx * syy - sxy * sxy
    mean, diff = (sxx + syy) / 2, math.hypot((sxx - syy) / 2, sxy)
    error = math.sqrt(1.0 / max(1e-12, mean - diff)) if det > 0 else float("inf")
    lat, lon = at(lat0, lon0, x, y)
    return Fix(lat, lon, error, len(bearings), behind), ""


def range_by_strength(first: Bearing, second: Bearing) -> float | None:
    """A rough distance from the second place to the transmitter, from how the signal changed
    between two bearings taken along much the same line (None when the two do not allow it:
    taken side by side, the same strength, or no strengths at all)."""
    if first.level_db is None or second.level_db is None:
        return None
    moved, direction = distance_bearing(first.lat, first.lon, second.lat, second.lon)
    towards = (first.bearing + _apart(second.bearing, first.bearing) / 2 *
               (1 if ((second.bearing - first.bearing + 360) % 360) < 180 else -1)) % 360
    off = _apart(direction, towards)
    if moved < 30.0 or (35.0 < off < 145.0):
        return None                              # moved across the bearing: strength says little
    along = moved * math.cos(math.radians(off))  # towards the transmitter if positive
    ratio = 10 ** ((second.level_db - first.level_db) / 20.0)        # nearer by this factor, in free space
    if abs(ratio - 1.0) < 0.19 or (ratio > 1.0) != (along > 0):      # under 1.5 dB, or it got weaker going nearer
        return None
    return along / (ratio - 1.0)


def describe(fix: Fix, here: tuple[float, float] | None) -> str:
    """A fix in words: how far and which way from where the operator is, and how sure."""
    where = f"{abs(fix.lat):.5f}{'N' if fix.lat >= 0 else 'S'} {abs(fix.lon):.5f}{'E' if fix.lon >= 0 else 'W'}"
    text = f"THE BEARINGS CROSS AT {where}"
    if here is not None:
        metres, bearing = distance_bearing(here[0], here[1], fix.lat, fix.lon)
        text += f": {miles_text(metres)} from you, toward {bearing:03.0f}°"
    text += f". Likely within {miles_text(fix.error_m)} of there (from {fix.used} bearings)."
    if fix.behind:
        text += f" {fix.behind} of them points away from it: a reflection, perhaps."
    return text


def miles_text(metres: float) -> str:
    miles = metres / 1609.344
    if metres < 400:
        return f"{metres * 3.28084:.0f} ft ({metres:.0f} m)"
    return f"{miles:.1f} mi ({metres / 1000:.1f} km)" if miles < 20 else f"{miles:.0f} mi ({metres / 1000:.0f} km)"


class Hunt:
    """The bearings kept for the hunt in hand (`foxhunt.json` in the data folder), so that
    closing the program between two stops does not lose the first."""

    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "foxhunt.json"
        self.bearings: list[Bearing] = []
        known = set(Bearing.__dataclass_fields__)
        for d in config.load_json(self.path, []):
            try:
                self.bearings.append(Bearing(**{k: v for k, v in d.items() if k in known}))
            except TypeError:
                continue

    def save(self) -> None:
        config.save_json(self.path, [asdict(b) for b in self.bearings])

    def add(self, b: Bearing) -> None:
        self.bearings.append(b)
        self.save()

    def remove(self, i: int) -> None:
        if 0 <= i < len(self.bearings):
            del self.bearings[i]
            self.save()

    def clear(self) -> None:
        self.bearings = []
        self.save()

    def fix(self) -> tuple[Fix | None, str]:
        return locate(self.bearings)

    def strength_range(self) -> float | None:
        """The rough distance by signal strength from the last place, if the last two swept
        bearings allow one."""
        swept = [b for b in self.bearings if b.level_db is not None]
        return range_by_strength(swept[-2], swept[-1]) if len(swept) >= 2 else None
