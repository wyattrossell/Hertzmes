"""Everything heard that says where it is: APRS stations and objects, ships, aircraft and
weather balloons. One entry per station, with the last few places it was seen, for the MAP
page. Nothing here needs the internet; entries not heard for a while are forgotten."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

from . import balloon, foxhunt

APRS, SHIP, PLANE, BALLOON = "aprs", "ship", "plane", "balloon"
# how long each kind is kept after it was last heard (a balloon that has landed is still wanted)
FORGET_S = {APRS: 3 * 3600.0, SHIP: 3600.0, PLANE: 300.0, BALLOON: 12 * 3600.0}
TRAIL = 30                                                      # places kept per station


@dataclass
class Track:
    key: str                        # "aprs:N0ABC-9", "ship:477553000", "plane:4840D6"
    kind: str                       # APRS, SHIP or PLANE
    label: str                      # what is written beside it on the map
    lat: float
    lon: float
    course: float | None = None     # degrees
    speed: str = ""                 # already in the units that kind uses ("55 km/h", "12 kn", "159 kt")
    height: str = ""                # aircraft and balloons
    detail: str = ""                # the decoder's own one-line summary
    symbol: str = ""                # APRS symbol table and code
    seen: float = 0.0
    trail: list = field(default_factory=list)      # (lat, lon) oldest first, the present place last
    alt_m: float | None = None      # height in metres where known: the antenna is tilted up to it
    aim: tuple | None = None        # a balloon: (lat, lon, is it only a guess) of where it will land


class Tracks:
    def __init__(self):
        self._items: dict[str, Track] = {}
        self._names: dict[int, str] = {}           # ship number -> name, from static reports that carry no position
        self._flights: dict[str, balloon.Flight] = {}      # weather balloons being followed, by serial number
        self._lock = threading.Lock()
        self.listeners: list = []                  # fn() after any change (called on the thread that changed it)

    def _put(self, kind: str, key: str, label: str, lat, lon, now: float, **info) -> Track | None:
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            return None
        with self._lock:
            t = self._items.get(key)
            if t is None:
                t = self._items[key] = Track(key, kind, label, lat, lon)
            t.label = label or t.label
            if (round(lat, 4), round(lon, 4)) != (round(t.lat, 4), round(t.lon, 4)) or not t.trail:
                t.trail = (t.trail + [(lat, lon)])[-TRAIL:]
            t.lat, t.lon, t.seen = lat, lon, now
            for k, v in info.items():
                if v not in (None, ""):
                    setattr(t, k, v)
        for fn in list(self.listeners):
            fn()
        return t

    # ---- from each decoder ------------------------------------------------------------------------
    def aprs(self, rep, now: float) -> Track | None:
        """An ax25.Report. Objects and items are kept under their own names."""
        if getattr(rep, "lat", None) is None:
            return None
        name = rep.name.strip() if rep.kind in ("object", "item") and rep.name else rep.source
        if rep.kind in ("object", "item") and not rep.alive:
            self.remove(f"{APRS}:{name}")
            return None
        speed = f"{rep.speed:.0f} km/h" if rep.speed else ""
        height = f"{rep.altitude:,.0f} m" if rep.altitude else ""
        return self._put(APRS, f"{APRS}:{name}", name, rep.lat, rep.lon, now, course=rep.course, speed=speed,
                         height=height, detail=rep.summary(), symbol=rep.symbol, alt_m=rep.altitude or None)

    def sonde(self, rep, now: float) -> Track | None:
        """A sonde.Report from a weather balloon. Its flight is followed (balloon.Flight) so
        that where it will land can be said."""
        flight = self._flights.get(rep.serial)
        if flight is None:
            flight = self._flights[rep.serial] = balloon.Flight(rep.serial)
        flight.add(rep, now)
        if rep.lat is None:
            return None
        land = flight.landing()
        speed = f"{rep.speed_ms * 3.6:.0f} km/h" if rep.speed_ms is not None else ""
        t = self._put(BALLOON, f"{BALLOON}:{rep.serial}", rep.serial, rep.lat, rep.lon, now, course=rep.heading,
                      speed=speed, height=f"{rep.alt_m:,.0f} m" if rep.alt_m is not None else "",
                      detail=flight.summary(), alt_m=rep.alt_m)
        if t is not None:
            t.aim = (land.lat, land.lon, land.guess) if land is not None else None
        return t

    def ship(self, rep, now: float) -> Track | None:
        """An ais.Report. Static reports carry the name but no position: it is kept for later."""
        if rep.name.strip():
            self._names[rep.mmsi] = rep.name.strip()
            with self._lock:
                t = self._items.get(f"{SHIP}:{rep.mmsi}")
                if t is not None:
                    t.label = rep.name.strip()
        label = self._names.get(rep.mmsi, str(rep.mmsi))
        speed = f"{rep.speed:.1f} kn" if rep.speed is not None else ""
        course = rep.heading if rep.heading is not None and rep.heading < 360 else rep.course
        return self._put(SHIP, f"{SHIP}:{rep.mmsi}", label, rep.lat, rep.lon, now, course=course, speed=speed,
                         detail=rep.summary())

    def planes(self, aircraft: list, now: float) -> None:
        """The aircraft table (adsb.Aircraft), as the aircraft view hands it over each second."""
        for p in aircraft:
            height = "on the ground" if p.on_ground else f"{p.altitude:,} ft" if p.altitude is not None else ""
            speed = f"{p.speed:.0f} kt" if p.speed is not None else ""
            self._put(PLANE, f"{PLANE}:{p.icao}", (p.callsign or "").strip() or p.icao, p.lat, p.lon, now,
                      course=p.track, speed=speed, height=height, detail=p.summary(),
                      alt_m=p.altitude * 0.3048 if p.altitude is not None and not p.on_ground else None)

    # ---- reading ------------------------------------------------------------------------------------
    def remove(self, key: str) -> None:
        with self._lock:
            self._items.pop(key, None)

    def current(self, now: float, kinds: set | None = None) -> list[Track]:
        """What is on the map now, oldest first (so that the newest is drawn on top)."""
        with self._lock:
            for key in [k for k, t in self._items.items() if now - t.seen > FORGET_S[t.kind]]:
                del self._items[key]
            return sorted((t for t in self._items.values() if kinds is None or t.kind in kinds),
                          key=lambda t: t.seen)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


def look_at(lat0: float, lon0: float, t: Track) -> tuple[float, float]:
    """(bearing, elevation) in degrees from a place on the ground to a track, for pointing an
    antenna: the elevation allows for the curve of the Earth, and is never below the horizon."""
    metres, bearing = foxhunt.distance_bearing(lat0, lon0, t.lat, t.lon)
    if not t.alt_m or t.alt_m <= 0:
        return bearing, 0.0
    if metres < 1.0:
        return bearing, 90.0
    drop = metres * metres / (2 * foxhunt.EARTH_M)       # how far the ground has curved away by there
    return bearing, max(0.0, min(90.0, math.degrees(math.atan2(t.alt_m - drop, metres))))
