"""Weather balloons (radiosondes): following one flight and saying where it will come down.

A sonde reports where it is, how fast it climbs and which way the wind is carrying it, once
a second. On the way up that gives the wind at every height. Once the balloon has burst
and the sonde is falling under its parachute, where it will land is worked out by letting
it fall through those same winds: fast in the thin air high up, slowing as the air
thickens (a parachute's speed goes as one over the square root of the air's density).
While it is still climbing only a rough guess can be made, from an assumed burst height
and landing speed, and it is labelled as a guess.

No Qt and no hardware here. Heights are metres, speeds metres a second."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import foxhunt

LAYER_M = 250.0                 # winds are kept for layers this thick
ASSUMED_BURST_M = 30_000.0      # where a weather balloon usually bursts, for the guess made on the way up
ASSUMED_LANDING_MS = 6.0        # how fast one usually comes down near the ground, for the same guess


def density_ratio(alt_m: float) -> float:
    """Air density over its sea-level value (standard atmosphere, good enough to 35 km)."""
    h = max(0.0, alt_m)
    if h < 11_000:
        return (1 - 2.25577e-5 * h) ** 4.25588
    return 0.29708 * math.exp(-(h - 11_000) / 6341.6)


@dataclass
class Landing:
    lat: float
    lon: float
    seconds: float              # until it lands
    guess: bool                 # True on the way up: burst height and landing speed are assumed


@dataclass
class Flight:
    serial: str
    ground_m: float = 0.0       # the height of the ground where it will land (the launch height is a fair stand-in)
    winds: dict = field(default_factory=dict)     # layer number -> (east m/s, north m/s) seen there
    lat: float | None = None
    lon: float | None = None
    alt_m: float = 0.0
    climb_ms: float = 0.0
    top_m: float = 0.0          # the highest it has been seen
    burst: bool = False
    seen: float = 0.0
    first_alt: float | None = None

    def add(self, rep, now: float) -> None:
        """Take one report (sonde.Report) into account."""
        if rep.lat is None or rep.alt_m is None:
            return
        self.lat, self.lon, self.alt_m, self.seen = rep.lat, rep.lon, float(rep.alt_m), now
        if self.first_alt is None:
            self.first_alt = self.alt_m
            if self.alt_m < 3000 and (rep.climb_ms or 0) > 1.0:
                self.ground_m = max(0.0, self.alt_m - 20.0)     # heard from near the launch: that is the ground
        if rep.climb_ms is not None:
            self.climb_ms = float(rep.climb_ms)
        if rep.speed_ms is not None and rep.heading is not None:
            a = math.radians(rep.heading)
            self.winds[int(self.alt_m // LAYER_M)] = (rep.speed_ms * math.sin(a), rep.speed_ms * math.cos(a))
        self.top_m = max(self.top_m, self.alt_m)
        if self.climb_ms < -2.0 and self.alt_m < self.top_m - 150.0:
            self.burst = True

    def _wind(self, alt_m: float) -> tuple[float, float]:
        """The wind seen nearest to a height (none seen at all: no drift)."""
        if not self.winds:
            return 0.0, 0.0
        layer = int(alt_m // LAYER_M)
        return self.winds[min(self.winds, key=lambda k: abs(k - layer))]

    def _fall(self, lat: float, lon: float, alt_m: float, sea_level_ms: float) -> tuple[float, float, float]:
        """Let it fall from a place through the winds: (lat, lon, seconds) where it lands."""
        east = north = seconds = 0.0
        h = alt_m
        while h > self.ground_m:
            step = min(LAYER_M, h - self.ground_m)
            speed = sea_level_ms / math.sqrt(max(1e-4, density_ratio(h - step / 2)))
            t = step / speed
            we, wn = self._wind(h - step / 2)
            east, north, seconds = east + we * t, north + wn * t, seconds + t
            h -= step
        return (*foxhunt.at(lat, lon, east, north), seconds)

    def landing(self) -> Landing | None:
        if self.lat is None:
            return None
        if self.burst and self.climb_ms < -0.5:
            # its own speed now says what parachute it has: carry that down to the ground
            sea_level = -self.climb_ms * math.sqrt(density_ratio(self.alt_m))
            lat, lon, seconds = self._fall(self.lat, self.lon, self.alt_m, max(1.5, sea_level))
            return Landing(lat, lon, seconds, guess=False)
        if self.burst or self.climb_ms < 0.5:
            return None                              # floating, or on the ground: nothing to work out
        # still climbing: up to the usual burst height through the winds above (taken as the
        # highest seen so far), then down again
        east = north = seconds = 0.0
        h = self.alt_m
        while h < max(ASSUMED_BURST_M, self.alt_m):
            t = LAYER_M / self.climb_ms
            we, wn = self._wind(h)
            east, north, seconds = east + we * t, north + wn * t, seconds + t
            h += LAYER_M
        top = foxhunt.at(self.lat, self.lon, east, north)
        lat, lon, more = self._fall(top[0], top[1], h, ASSUMED_LANDING_MS)
        return Landing(lat, lon, seconds + more, guess=True)

    def summary(self) -> str:
        if self.lat is None:
            return f"Sonde {self.serial}: no position yet."
        state = ("falling" if self.burst and self.climb_ms < -0.5 else "climbing" if self.climb_ms > 0.5
                 else "on the ground or floating")
        text = f"Sonde {self.serial}: {self.alt_m:,.0f} m ({self.alt_m * 3.28084:,.0f} ft), {state}"
        if abs(self.climb_ms) > 0.5:
            text += f" at {abs(self.climb_ms):.1f} m/s"
        land = self.landing()
        if land is not None:
            mins = land.seconds / 60
            text += (f". {'A rough guess: it' if land.guess else 'It'} will land in about {mins:.0f} minutes at "
                     f"{abs(land.lat):.4f}{'N' if land.lat >= 0 else 'S'} {abs(land.lon):.4f}{'E' if land.lon >= 0 else 'W'}")
        return text + "."
