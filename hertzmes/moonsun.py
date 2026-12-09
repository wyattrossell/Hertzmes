"""The Sun and the Moon, for the SAT page: where each is in the sky from a place on the Earth, how
far away, how fast that distance is changing, and when it next rises and sets. No Qt, no internet.

The arithmetic is Jean Meeus' "Astronomical Algorithms" (2nd edition): chapter 25 for the Sun (its
"low accuracy" method, good to about 0.01 degree), chapter 47 for the Moon (the sixty main periodic
terms each of longitude, latitude and distance: about 10" in longitude, 4" in latitude), chapter 22
for nutation and the obliquity (the short series), chapter 12 for sidereal time. The Moon is close
enough for the observer's place on the Earth to move it by up to a degree: that is taken out exactly,
by subtracting the observer's own position from the Moon's (no small-angle formula).

A `Body` stands in for a satellite's orbital elements: `sat.look(MOON, observer)` and
`sat.next_passes(SUN, observer)` take one, which is how the SAT page tracks them with the code it
uses for satellites. Elevations are geometric (the middle of the disc against the true horizon, no
bending by the air), as they are for satellites: an almanac's sunrise is about four minutes earlier
because it counts the upper edge and the air's bending; `rises_sets(..., horizon=ALMANAC_SUN)` gives
the almanac's kind.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import sat

AU_KM = 149_597_870.7
C_KM_S = sat.C_KM_S
EARTH_KM = 6378.137
# TT - UT in seconds. It was 69.2 s at the start of 2026 and has hardly moved since 2017; an error of
# ten seconds here moves the Moon by 0.0015 degree, so it is not worked out more finely than this.
DELTA_T = 69.2
# the Moon's nearest and farthest (centre to centre, the extremes of several centuries), km
MOON_NEAREST_KM, MOON_FARTHEST_KM = 356_400.0, 406_700.0
# what "path 0.0 dB" on the SAT page means: the Moon at its nearest and straight overhead
MOON_BEST_KM = MOON_NEAREST_KM - EARTH_KM
ALMANAC_SUN = -0.8333          # almanac sunrise: upper edge on the horizon, 34' of bending by the air
ALMANAC_MOON = -0.8333         # the same for the Moon, near enough (its disc changes size a little)

_J2000 = 2451545.0
_rad, _deg = math.radians, math.degrees


def julian_day(when: datetime) -> float:
    """Julian day (UT) of a moment."""
    return when.astimezone(timezone.utc).timestamp() / 86400.0 + 2440587.5


def centuries(when: datetime) -> float:
    """Julian centuries of dynamical time from J2000.0: the T of Meeus' formulas."""
    return (julian_day(when) + DELTA_T / 86400.0 - _J2000) / 36525.0


def nutation(t: float) -> tuple[float, float]:
    """(nutation in longitude, nutation in obliquity), degrees: Meeus' short series, good to 0.5"."""
    om = _rad(125.04452 - 1934.136261 * t)
    ls = _rad(280.4665 + 36000.7698 * t)             # the Sun's mean longitude
    lm = _rad(218.3165 + 481267.8813 * t)            # the Moon's
    dpsi = -17.20 * math.sin(om) - 1.32 * math.sin(2 * ls) - 0.23 * math.sin(2 * lm) + 0.21 * math.sin(2 * om)
    deps = 9.20 * math.cos(om) + 0.57 * math.cos(2 * ls) + 0.10 * math.cos(2 * lm) - 0.09 * math.cos(2 * om)
    return dpsi / 3600.0, deps / 3600.0


def mean_obliquity(t: float) -> float:
    """The tilt of the Earth's axis without nutation, degrees."""
    return 23.0 + 26.0 / 60 + (21.448 - 46.8150 * t - 0.00059 * t * t + 0.001813 * t ** 3) / 3600.0


def sun(t: float) -> tuple[float, float, float]:
    """The Sun at T: (apparent longitude in degrees, the true obliquity corrected as Meeus does for
    this method, distance in AU). Chapter 25, low accuracy."""
    l0 = 280.46646 + 36000.76983 * t + 0.0003032 * t * t
    m = _rad(357.52911 + 35999.05029 * t - 0.0001537 * t * t)
    e = 0.016708634 - 0.000042037 * t - 0.0000001267 * t * t
    c = ((1.914602 - 0.004817 * t - 0.000014 * t * t) * math.sin(m)
         + (0.019993 - 0.000101 * t) * math.sin(2 * m) + 0.000289 * math.sin(3 * m))
    true_lon, v = l0 + c, m + _rad(c)
    r = 1.000001018 * (1 - e * e) / (1 + e * math.cos(v))
    om = _rad(125.04 - 1934.136 * t)
    lon = true_lon - 0.00569 - 0.00478 * math.sin(om)            # aberration and nutation
    eps = mean_obliquity(t) + 0.00256 * math.cos(om)
    return lon % 360.0, eps, r


# Meeus table 47.A: multiples of D, M, M', F; the coefficient of the sine for the longitude
# (millionths of a degree) and of the cosine for the distance (metres)
_MOON_LR = (
    (0, 0, 1, 0, 6288774, -20905355), (2, 0, -1, 0, 1274027, -3699111), (2, 0, 0, 0, 658314, -2955968),
    (0, 0, 2, 0, 213618, -569925), (0, 1, 0, 0, -185116, 48888), (0, 0, 0, 2, -114332, -3149),
    (2, 0, -2, 0, 58793, 246158), (2, -1, -1, 0, 57066, -152138), (2, 0, 1, 0, 53322, -170733),
    (2, -1, 0, 0, 45758, -204586), (0, 1, -1, 0, -40923, -129620), (1, 0, 0, 0, -34720, 108743),
    (0, 1, 1, 0, -30383, 104755), (2, 0, 0, -2, 15327, 10321), (0, 0, 1, 2, -12528, 0),
    (0, 0, 1, -2, 10980, 79661), (4, 0, -1, 0, 10675, -34782), (0, 0, 3, 0, 10034, -23210),
    (4, 0, -2, 0, 8548, -21636), (2, 1, -1, 0, -7888, 24208), (2, 1, 0, 0, -6766, 30824),
    (1, 0, -1, 0, -5163, -8379), (1, 1, 0, 0, 4987, -16675), (2, -1, 1, 0, 4036, -12831),
    (2, 0, 2, 0, 3994, -10445), (4, 0, 0, 0, 3861, -11650), (2, 0, -3, 0, 3665, 14403),
    (0, 1, -2, 0, -2689, -7003), (2, 0, -1, 2, -2602, 0), (2, -1, -2, 0, 2390, 10056),
    (1, 0, 1, 0, -2348, 6322), (2, -2, 0, 0, 2236, -9884), (0, 1, 2, 0, -2120, 5751),
    (0, 2, 0, 0, -2069, 0), (2, -2, -1, 0, 2048, -4950), (2, 0, 1, -2, -1773, 4130),
    (2, 0, 0, 2, -1595, 0), (4, -1, -1, 0, 1215, -3958), (0, 0, 2, 2, -1110, 0),
    (3, 0, -1, 0, -892, 3258), (2, 1, 1, 0, -810, 2616), (4, -1, -2, 0, 759, -1897),
    (0, 2, -1, 0, -713, -2117), (2, 2, -1, 0, -700, 2354), (2, 1, -2, 0, 691, 0),
    (2, -1, 0, -2, 596, 0), (4, 0, 1, 0, 549, -1423), (0, 0, 4, 0, 537, -1117),
    (4, -1, 0, 0, 520, -1571), (1, 0, -2, 0, -487, -1739), (2, 1, 0, -2, -399, 0),
    (0, 0, 2, -2, -381, -4421), (1, 1, 1, 0, 351, 0), (3, 0, -2, 0, -340, 0),
    (4, 0, -3, 0, 330, 0), (2, -1, 2, 0, 327, 0), (0, 2, 1, 0, -323, 1165),
    (1, 1, -1, 0, 299, 0), (2, 0, 3, 0, 294, 0), (2, 0, -1, -2, 0, 8752),
)
# table 47.B: the same multiples, and the coefficient of the sine for the latitude
_MOON_B = (
    (0, 0, 0, 1, 5128122), (0, 0, 1, 1, 280602), (0, 0, 1, -1, 277693), (2, 0, 0, -1, 173237),
    (2, 0, -1, 1, 55413), (2, 0, -1, -1, 46271), (2, 0, 0, 1, 32573), (0, 0, 2, 1, 17198),
    (2, 0, 1, -1, 9266), (0, 0, 2, -1, 8822), (2, -1, 0, -1, 8216), (2, 0, -2, -1, 4324),
    (2, 0, 1, 1, 4200), (2, 1, 0, -1, -3359), (2, -1, -1, 1, 2463), (2, -1, 0, 1, 2211),
    (2, -1, -1, -1, 2065), (0, 1, -1, -1, -1870), (4, 0, -1, -1, 1828), (0, 1, 0, 1, -1794),
    (0, 0, 0, 3, -1749), (0, 1, -1, 1, -1565), (1, 0, 0, 1, -1491), (0, 1, 1, 1, -1475),
    (0, 1, 1, -1, -1410), (0, 1, 0, -1, -1344), (1, 0, 0, -1, -1335), (0, 0, 3, 1, 1107),
    (4, 0, 0, -1, 1021), (4, 0, -1, 1, 833), (0, 0, 1, -3, 777), (4, 0, -2, 1, 671),
    (2, 0, 0, -3, 607), (2, 0, 2, -1, 596), (2, -1, 1, -1, 491), (2, 0, -2, 1, -451),
    (0, 0, 3, -1, 439), (2, 0, 2, 1, 422), (2, 0, -3, -1, 421), (2, 1, -1, 1, -366),
    (2, 1, 0, 1, -351), (4, 0, 0, 1, 331), (2, -1, 1, 1, 315), (2, -2, 0, -1, 302),
    (0, 0, 1, 3, -283), (2, 1, 1, -1, -229), (1, 1, 0, -1, 223), (1, 1, 0, 1, 223),
    (0, 1, -2, -1, -220), (2, 1, -1, -1, -220), (1, 0, 1, 1, -185), (2, -1, -2, -1, 181),
    (0, 1, 2, 1, -177), (4, 0, -2, -1, 176), (4, -1, -1, -1, 166), (1, 0, 1, -1, -164),
    (4, 0, 1, -1, 132), (1, 0, -1, -1, -119), (4, -1, 0, -1, 115), (2, -2, 0, 1, 107),
)


def moon_sums(t: float) -> tuple[float, float, float, float]:
    """(the Moon's mean longitude in degrees, and Meeus' three sums: longitude and latitude in
    millionths of a degree, distance in metres). Chapter 47."""
    lp = 218.3164477 + 481267.88123421 * t - 0.0015786 * t * t + t ** 3 / 538841 - t ** 4 / 65194000
    d = _rad(297.8501921 + 445267.1114034 * t - 0.0018819 * t * t + t ** 3 / 545868 - t ** 4 / 113065000)
    m = _rad(357.5291092 + 35999.0502909 * t - 0.0001536 * t * t + t ** 3 / 24490000)
    mp = _rad(134.9633964 + 477198.8675055 * t + 0.0087414 * t * t + t ** 3 / 69699 - t ** 4 / 14712000)
    f = _rad(93.2720950 + 483202.0175233 * t - 0.0036539 * t * t - t ** 3 / 3526000 + t ** 4 / 863310000)
    a1, a2, a3 = _rad(119.75 + 131.849 * t), _rad(53.09 + 479264.290 * t), _rad(313.45 + 481266.484 * t)
    e = 1 - 0.002516 * t - 0.0000074 * t * t          # the Earth's orbit is getting rounder
    ee = (1.0, e, e * e)
    sl = sr = sb = 0.0
    for kd, km, kmp, kf, cl, cr in _MOON_LR:
        arg, k = kd * d + km * m + kmp * mp + kf * f, ee[abs(km)]
        sl += cl * k * math.sin(arg)
        sr += cr * k * math.cos(arg)
    for kd, km, kmp, kf, cb in _MOON_B:
        sb += cb * ee[abs(km)] * math.sin(kd * d + km * m + kmp * mp + kf * f)
    lr = _rad(lp)
    sl += 3958 * math.sin(a1) + 1962 * math.sin(lr - f) + 318 * math.sin(a2)        # Venus, the Earth's shape, Jupiter
    sb += (-2235 * math.sin(lr) + 382 * math.sin(a3) + 175 * math.sin(a1 - f) + 175 * math.sin(a1 + f)
           + 127 * math.sin(lr - mp) - 115 * math.sin(lr + mp))
    return lp, sl, sb, sr


def moon(t: float) -> tuple[float, float, float]:
    """The Moon at T: (longitude and latitude in degrees for the mean equinox of the date, distance
    between the centres of the Earth and the Moon in km)."""
    lp, sl, sb, sr = moon_sums(t)
    return (lp + sl / 1e6) % 360.0, sb / 1e6, 385000.56 + sr / 1000.0


def equatorial(lon: float, lat: float, eps: float) -> tuple[float, float]:
    """Ecliptic longitude and latitude to right ascension and declination, all in degrees."""
    lo, la, ep = _rad(lon), _rad(lat), _rad(eps)
    ra = math.atan2(math.sin(lo) * math.cos(ep) - math.tan(la) * math.sin(ep), math.cos(lo))
    dec = math.asin(math.sin(la) * math.cos(ep) + math.cos(la) * math.sin(ep) * math.sin(lo))
    return _deg(ra) % 360.0, _deg(dec)


def sidereal(jd: float) -> float:
    """Mean sidereal time at Greenwich for a Julian day in UT, degrees (Meeus 12.4)."""
    t = (jd - _J2000) / 36525.0
    return (280.46061837 + 360.98564736629 * (jd - _J2000) + 0.000387933 * t * t - t ** 3 / 38710000.0) % 360.0


def sun_place(t: float) -> tuple[float, float, float]:
    """The Sun from the Earth's centre: (right ascension, declination, distance in km), apparent."""
    lon, eps, r = sun(t)
    ra, dec = equatorial(lon, 0.0, eps)
    return ra, dec, r * AU_KM


def moon_place(t: float) -> tuple[float, float, float]:
    """The Moon from the Earth's centre: (right ascension, declination, distance in km), apparent."""
    lon, lat, dist = moon(t)
    dpsi, deps = nutation(t)
    ra, dec = equatorial(lon + dpsi, lat, mean_obliquity(t) + deps)
    return ra, dec, dist


def _observer(obs) -> tuple[float, float, float]:
    """Where the observer is from the Earth's centre, km, on the turning Earth (WGS-84)."""
    lat, lon = _rad(obs.lat), _rad(obs.lon)
    e2 = 6.69437999014e-3
    n = EARTH_KM / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    h = getattr(obs, "alt_m", 0.0) / 1000.0
    return ((n + h) * math.cos(lat) * math.cos(lon), (n + h) * math.cos(lat) * math.sin(lon),
            (n * (1 - e2) + h) * math.sin(lat))


@dataclass(frozen=True)
class Body:
    """The Sun or the Moon, to be handed to `sat.look` and `sat.next_passes` where a satellite's
    orbital elements would go."""
    name: str
    tunable: bool                # MY FREQUENCIES makes sense for it (moonbounce)
    about: str                   # for the operator: what can and cannot be done with it
    pass_step_s: float = 300.0   # how finely its rises and sets are searched for: it crosses the sky in hours

    def place(self, t: float) -> tuple[float, float, float]:
        return moon_place(t) if self.name == "MOON" else sun_place(t)

    def azel(self, obs, when: datetime) -> tuple[float, float, float]:
        """(azimuth, elevation in degrees, distance in km) from the observer's own place."""
        jd = julian_day(when)
        t = (jd + DELTA_T / 86400.0 - _J2000) / 36525.0
        ra, dec, dist = self.place(t)
        dpsi, deps = nutation(t)
        # the hour angle at Greenwich, from the apparent sidereal time
        gha = _rad(sidereal(jd) + dpsi * math.cos(_rad(mean_obliquity(t) + deps)) - ra)
        d = _rad(dec)
        x, y, z = dist * math.cos(d) * math.cos(gha), -dist * math.cos(d) * math.sin(gha), dist * math.sin(d)
        ox, oy, oz = _observer(obs)
        dx, dy, dz = x - ox, y - oy, z - oz
        lat, lon = _rad(obs.lat), _rad(obs.lon)
        south = math.sin(lat) * math.cos(lon) * dx + math.sin(lat) * math.sin(lon) * dy - math.cos(lat) * dz
        east = -math.sin(lon) * dx + math.cos(lon) * dy
        up = math.cos(lat) * math.cos(lon) * dx + math.cos(lat) * math.sin(lon) * dy + math.sin(lat) * dz
        rng = math.sqrt(dx * dx + dy * dy + dz * dz)
        return _deg(math.atan2(east, -south)) % 360.0, _deg(math.asin(up / rng)), rng

    def look(self, obs, when: datetime | None = None) -> sat.Look:
        """Azimuth, elevation, distance and how fast the distance is changing (km/s, positive =
        going away; most of it is the Earth's turning carrying the observer along)."""
        return sat.look(self, obs, when)

    def passes(self, obs, start: datetime | None = None, hours: float = 72, min_el: float = 5.0,
               limit: int = 3) -> list:
        """Its next times above the horizon, as `sat.Pass`: rise, set, highest point, bearings."""
        return sat.next_passes(self, obs, start, hours, min_el, limit)


MOON = Body("MOON", True,
            "The Moon has no transponder of its own: it is a mirror. MY FREQUENCIES sets the frequency you work "
            "on (the same both ways for moonbounce), and DOPPLER then follows the shift of a signal coming from "
            "the Moon, one way, as for a satellite. Your own echo comes back shifted twice as far: that figure "
            "is under RISES AND SETS.")
SUN = Body("SUN", False,
           "The Sun sends noise on every frequency, so there is nothing to tune and no Doppler shift to follow. "
           "ROTOR TRACK follows it: sun noise is a way to check where an antenna really points.")
BODIES = {b.name: b for b in (MOON, SUN)}


def is_body(thing) -> bool:
    return isinstance(thing, Body)


@dataclass
class Event:
    when: datetime
    rise: bool
    az: float


def rises_sets(body: Body, obs, start: datetime, hours: float = 24.0, horizon: float = 0.0) -> list[Event]:
    """Every time in the next `hours` that the middle of the body crosses `horizon` degrees of
    elevation. 0 is the true horizon, as the SAT page counts; ALMANAC_SUN is what a printed sunrise means."""
    step = timedelta(seconds=body.pass_step_s)
    start = start.astimezone(timezone.utc)

    def el(t):
        return body.azel(obs, t)[1] - horizon

    found: list[Event] = []
    t, end, prev = start, start + timedelta(hours=hours), el(start)
    while t < end:
        nxt = t + step
        cur = el(nxt)
        if (prev <= 0) != (cur <= 0):
            lo, hi, rising = t, nxt, cur > 0
            for _ in range(16):
                mid = lo + (hi - lo) / 2
                if (el(mid) > 0) == rising:
                    hi = mid
                else:
                    lo = mid
            found.append(Event(hi, rising, body.azel(obs, hi)[0]))
        prev, t = cur, nxt
    return found


# ---- moonbounce ------------------------------------------------------------------------------------------

def echo_delay(range_km: float) -> float:
    """Seconds until one's own signal comes back from the Moon."""
    return 2.0 * range_km / C_KM_S


def echo_doppler(freq_hz: float, range_rate: float) -> float:
    """How far one's own echo comes back from where it was sent, Hz: there and back, so twice the
    one-way shift. Positive = higher (the Moon is rising: the Earth's turning carries us towards it)."""
    return -2.0 * freq_hz * range_rate / C_KM_S


def path_db(range_km: float) -> float:
    """How many dB weaker an echo is than with the Moon at its nearest and overhead: the signal thins
    out with the square of the distance on the way there and again on the way back."""
    return 40.0 * math.log10(max(range_km, 1.0) / MOON_BEST_KM)


def moon_line(lk, freq_hz: float = 0.0) -> str:
    """The SAT page's extra line for the Moon, from a `sat.Look` and the receive frequency shown
    (0 = none set)."""
    shift = f"{echo_doppler(freq_hz, lk.range_rate):+,.0f} Hz" if freq_hz else "set MY FREQUENCIES for its shift"
    return (f"{lk.range_km:,.0f} km: own echo after {echo_delay(lk.range_km):.2f} s, {shift}. "
            f"Path {path_db(lk.range_km):.1f} dB worse than at its closest.")
