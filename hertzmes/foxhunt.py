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
    who: str = ""               # the hunter who reported it (COLLABORATE); "" = the operator's own
    width: float = 0.0          # the whole angle of its cone on the map, degrees; 0 = the usual (CONE_DEG)
    magnetic: float | None = None       # the compass bearing as it was given, when it was given that way
    heard: str = ""             # "" typed in; "radio" or "internet" when the hunter's own program sent it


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


# ---- cones: a bearing drawn as wide as it is unsure -------------------------------------------------------
CONE_DEG = 10.0                 # the whole angle of a cone that names none: 5 degrees either side
CONE_CHOICES = ((6.0, "NARROW: 3° EITHER SIDE"), (10.0, "USUAL: 5° EITHER SIDE"), (20.0, "WIDE: 10° EITHER SIDE"))
FAR_M = 300_000.0               # another hunter further off than this is a slip of the finger


def cone_width(b: Bearing) -> float:
    return b.width if b.width and b.width > 0 else CONE_DEG


def cone(b: Bearing, reach_m: float, steps: int = 6) -> list:
    """The corners of a bearing's cone as (lat, lon): the place it was taken from, then its far
    edge from the left side round to the right."""
    half = cone_width(b) / 2.0
    return [(b.lat, b.lon)] + [ahead(b.lat, b.lon, b.bearing - half + 2 * half * i / steps, reach_m)
                               for i in range(steps + 1)]


def in_cone(b: Bearing, lat: float, lon: float, reach_m: float | None = None) -> bool:
    metres, bearing = distance_bearing(b.lat, b.lon, lat, lon)
    if reach_m is not None and metres > reach_m:
        return False
    return metres < 0.5 or _apart(bearing, b.bearing) <= cone_width(b) / 2.0


def overlap(bearings: list, lat: float, lon: float, reach_m: float | None = None) -> int:
    """How many of the bearings' cones a place lies in."""
    return sum(1 for b in bearings if in_cone(b, lat, lon, reach_m))


# ---- a place as somebody reads it out ---------------------------------------------------------------------
def parse_place(text: str) -> tuple[float, float]:
    """(lat, lon) from what a hunter reads off a phone or a GPS: "37.1290, -84.0830",
    "37.1290N 84.0830W", "N37 07.740 W084 04.980", "37°07'44\"N 84°04'59\"W", or a grid
    locator. ValueError if it is none of those."""
    import re

    from .geo import grid_to_latlon

    t = text.strip().upper()
    if re.fullmatch(r"[A-R]{2}\d{2}([A-X]{2}(\d{2})?)?", t):
        return grid_to_latlon(t)
    letters = re.findall(r"[NSEW]", t)
    if len(letters) not in (0, 2) or re.search(r"[A-Z]", re.sub(r"[NSEW]", "", t)):
        raise ValueError("not a place")
    if letters and (letters[0] in "NS") == (letters[1] in "NS"):
        raise ValueError("two of the same kind")
    # with N S E W given a hyphen only separates ("37-07.74N"); without them it is a minus sign
    numbers = re.findall(r"\d+(?:\.\d+)?" if letters else r"-?\d+(?:\.\d+)?", t)
    if len(numbers) not in (2, 4, 6):
        raise ValueError("not a place")
    n = len(numbers) // 2

    def angle(parts: list, limit: float) -> float:
        degrees = abs(float(parts[0]))
        rest = [float(p) for p in parts[1:]]
        if any(r < 0 or r >= 60 for r in rest) or (rest and "." in parts[0]):
            raise ValueError("minutes or seconds out of range")
        value = degrees + sum(r / 60 ** (i + 1) for i, r in enumerate(rest))
        if value > limit:
            raise ValueError("out of range")
        return -value if parts[0].startswith("-") else value

    first, second = numbers[:n], numbers[n:]
    if letters and letters[0] in "EW":               # given longitude first
        first, second, letters = second, first, letters[::-1]
    lat, lon = angle(first, 90.0), angle(second, 180.0)
    if letters:
        lat, lon = (-lat if letters[0] == "S" else lat), (-lon if letters[1] == "W" else lon)
    return lat, lon


def place_text(lat: float, lon: float) -> str:
    """A place as it is put back in a box to be changed."""
    return f"{lat:.5f}, {lon:.5f}"


def report_text(b: Bearing, declination: float | None = None) -> str:
    """One bearing in the words to pass to the other hunters."""
    text = f"{place_text(b.lat, b.lon)}, bearing {b.bearing:03.0f}° true"
    if declination is not None:
        text += f" ({(b.bearing - declination) % 360:03.0f}° by compass)"
    return text


# ---- a report as it goes over the air -----------------------------------------------------------------------
# One line that another copy of this program reads back exactly:
#     FOX1 37.12900 -84.08300 047.5 10 146.5650
# the tag (the 1 is the version), latitude and longitude to five decimals (about a metre), the TRUE
# bearing to a tenth, the whole angle of the cone in degrees, and, when it is known, the fox's
# frequency in MHz. It is 45 characters at the most, so it fits one APRS message (67) even with a
# signature after it.
REPORT_TAG = "FOX1"
REPORT_GROUP = "FOXHUNT"        # the name the APRS message is addressed to: every hunter's program reads it
REPORT_MAX = 67                 # the most text one APRS message carries
SAME_SPOT_M = 30.0              # a hunter's newer report from within this of the older one replaces it
FREQ_APART_HZ = 5000            # a report about a fox further than this from ours is about another fox


@dataclass(frozen=True)
class Report:
    lat: float
    lon: float
    bearing: float              # true
    width: float                # the whole angle of the cone
    hz: int = 0                 # the fox's frequency, 0 when the sender did not know it


def report_line(b: Bearing, hz: int = 0) -> str:
    """A bearing as the line that is sent."""
    if not (-90.0 <= b.lat <= 90.0 and -180.0 <= b.lon <= 180.0):
        raise ValueError("the place is not on the globe")
    bearing = round(b.bearing % 360.0, 1) % 360.0
    width = min(90, max(1, int(round(cone_width(b)))))
    text = f"{REPORT_TAG} {b.lat:.5f} {b.lon:.5f} {bearing:05.1f} {width}"
    if hz and 100_000 <= int(hz) <= 6_000_000_000:
        text += f" {int(hz) / 1e6:.4f}"
    return text


def parse_report(text: str) -> Report:
    """What a line written by `report_line` says. ValueError for anything else: a line is taken
    only when every part of it is understood."""
    import re

    m = re.fullmatch(r"FOX1 (-?\d{1,2}\.\d{5}) (-?\d{1,3}\.\d{5}) (\d{3}\.\d) ([1-9]\d?)(?: (\d{1,4}\.\d{4}))?",
                     text.strip())
    if not m:
        raise ValueError("not a fox hunt report")
    lat, lon, bearing, width = float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4))
    hz = int(round(float(m.group(5)) * 1e6)) if m.group(5) else 0
    if abs(lat) > 90.0 or abs(lon) > 180.0 or bearing >= 360.0 or width > 90.0 or (hz and hz < 100_000):
        raise ValueError("a fox hunt report with a number out of range")
    return Report(lat, lon, bearing, width, hz)


def take_in(hunt, sender: str, report: Report, me: str = "", fox_hz: int = 0, now: float = 0.0,
            via: str = "radio", here: tuple[float, float] | None = None) -> tuple[str, int]:
    """Put a report heard on the air into the hunt. Returns (what happened, the bearing's row):
    "new" (a pin of its own), "replaced" (the same hunter's older report from the same spot), or
    with row -1: "own" (it is this station's), "other fox" (it names a frequency that is not
    this hunt's), "far" (it is from nowhere near here), "repeat" (it is held already). A report
    typed in by hand is never replaced."""
    who = sender.strip().upper()
    if not who or who == me.strip().upper():
        return "own", -1
    if report.hz and fox_hz and abs(report.hz - fox_hz) > FREQ_APART_HZ:
        return "other fox", -1
    if here is not None and distance_bearing(here[0], here[1], report.lat, report.lon)[0] > FAR_M:
        return "far", -1
    older = -1
    for i, b in enumerate(hunt.bearings):
        if b.who.upper() != who or distance_bearing(b.lat, b.lon, report.lat, report.lon)[0] > SAME_SPOT_M:
            continue
        if _apart(b.bearing, report.bearing) < 0.05 and abs(cone_width(b) - report.width) < 0.5:
            return "repeat", -1
        if b.heard:
            older = i
    new = Bearing(report.lat, report.lon, report.bearing, when=now, by_hand=True, who=who, width=report.width,
                  heard=via or "radio")
    if older >= 0:
        hunt.replace(older, new)
        return "replaced", older
    hunt.add(new)
    return "new", len(hunt.bearings) - 1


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

    def replace(self, i: int, b: Bearing) -> None:
        if 0 <= i < len(self.bearings):
            self.bearings[i] = b
            self.save()

    def others(self) -> list:
        """(row, bearing) for each bearing another hunter reported."""
        return [(i, b) for i, b in enumerate(self.bearings) if b.who]

    def mine(self) -> list:
        return [b for b in self.bearings if not b.who]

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
