"""HF propagation: path prediction, sun position, day/night line, heard-station log.

The prediction is a port of MINIMUF 3.5 (QST, December 1982) and of the path
calculation built around it by David L. Mills in his `minimuf` program:

    Copyright (c) David L. Mills 1994-1998

    Permission to use, copy, modify, and distribute this software and its
    documentation for any purpose and without fee is hereby granted, provided
    that the above copyright notice appears in all copies and that both the
    copyright notice and this permission notice appear in supporting
    documentation, and that the name University of Delaware not be used in
    advertising or publicity pertaining to distribution of the software without
    specific, written prior permission. The University of Delaware makes no
    representations about the suitability this software for any purpose. It is
    provided "as is" without express or implied warranty.

MINIMUF is a small empirical model. Its authors quote an rms error of 3-5 MHz in
the MUF; it knows nothing of geomagnetic storms, sporadic E or local noise. Use it
for the shape of the day, not as a promise.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

R_EARTH = 6371.2          # km
H_E, H_F = 110.0, 320.0   # mean layer heights, km
GAMMA = 1.42              # geomagnetic constant
RSENS = -123.0            # receiver sensitivity, dBm (0.15 uV: 10 dB S/N for SSB/CW)
SLOSS, GLOSS, MPATH = 10.0, 3.0, 3.0      # system loss, ground-reflection loss, multipath threshold (dB)
NOISE = 10 * math.log10(1.380622e-23 * 290.0 * 2500.0) + 30.0      # thermal noise in 2.5 kHz, dBm
D2R = math.pi / 180.0
DAY_LIMIT = 100.8 * D2R   # sun zenith angle beyond which a reflection point counts as night

# band name, frequency used for the prediction (MHz)
HF_BANDS = [("160m", 1.9), ("80m", 3.6), ("60m", 5.36), ("40m", 7.1), ("30m", 10.13), ("20m", 14.1),
            ("17m", 18.1), ("15m", 21.1), ("12m", 24.9), ("10m", 28.3)]


def _sgn(x: float) -> float:
    return 0.0 if x == 0 else (1.0 if x > 0 else -1.0)


def _clip(x: float) -> float:
    return -1.0 if x < -1.0 else (1.0 if x > 1.0 else x)


def spots(flux: float) -> float:
    """Sunspot number for a 10.7 cm solar flux (fit to the ARRL Handbook curve)."""
    if flux < 65.0:
        return 0.0
    if flux < 110.0:
        return 108.36 - 0.005896 * (flux - 200.6) ** 2
    if flux < 213.0:
        return 60.0 + 1.0680 * (flux - 110.0)
    return 384.0 - 0.0011059 * (flux - 652.9) ** 2


def _along(lat0: float, lon0: float, bearing: float, g: float) -> tuple[float, float]:
    """The point g radians from (lat0, lon0) on the given bearing (clockwise from north).
    Radians, longitude WEST positive in and out (not wrapped)."""
    lat = math.asin(_clip(math.sin(lat0) * math.cos(g) + math.cos(lat0) * math.sin(g) * math.cos(bearing)))
    east = math.atan2(math.sin(bearing) * math.sin(g) * math.cos(lat0),
                      math.cos(g) - math.sin(lat0) * math.sin(lat))
    return lat, lon0 - east


def _bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Short-path bearing at point 1 towards point 2. Radians, longitude WEST positive."""
    east = lon1 - lon2
    return math.atan2(math.sin(east) * math.cos(lat2),
                      math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(east))


def minimuf(flux: float, month: float, day: float, hour: float,
            lat1: float, lon1: float, lat2: float, lon2: float, long_path: bool = False) -> float:
    """MINIMUF 3.5: classical MUF (MHz) of a path. Angles in radians, longitudes WEST positive.

    long_path applies the same control-point method the other way round the globe (the
    points 2000 km in from each end of the long arc). That is an extension: the published
    model and its error figures are for short paths.
    """
    ssn = spots(flux)
    dist = math.acos(_clip(math.sin(lat1) * math.sin(lat2)
                           + math.cos(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)))
    p, q = math.sin(lat2), math.cos(lat2)
    a = (math.sin(lat1) - p * math.cos(dist)) / (q * math.sin(dist))
    if long_path:
        dist = 2 * math.pi - dist
    k6 = max(1.0, 1.59 * dist)
    y1 = 0.0172 * (10.0 + (month - 1.0) * 30.4 + day)
    y2 = 0.409 * math.cos(y1)
    f = math.sin(min(math.pi / 2, 2.5 * dist / k6))
    m9 = 1.0 + 2.5 * f * math.sqrt(f)
    points = []                                          # control points: (latitude, longitude 0..2 pi)
    if long_path:
        g = dist / (2.0 * k6)
        for lat0, lon0, towards in ((lat2, lon2, _bearing(lat2, lon2, lat1, lon1)),
                                    (lat1, lon1, _bearing(lat1, lon1, lat2, lon2))):
            y3, f = _along(lat0, lon0, towards + math.pi, g)         # away from the other station
            points.append((y3, f % (2 * math.pi)))
    else:
        k1 = 1.0 / (2.0 * k6)
        while k1 <= 1.0 - 1.0 / (2.0 * k6):
            g = dist * k1
            c = _clip(p * math.cos(g) + q * math.sin(g) * a)
            y3 = math.pi / 2 - math.acos(c)              # latitude of the control point
            f = _clip((math.cos(g) - c * p) / (q * math.sqrt(max(1e-12, 1.0 - c * c))))
            f = lon2 + _sgn(math.sin(lon1 - lon2)) * math.acos(f)        # its longitude
            if f < 0.0:
                f += 2 * math.pi
            if f >= 2 * math.pi:
                f -= 2 * math.pi
            points.append((y3, f))
            k1 += abs(0.9999 - 1.0 / k6)
    muf = 100.0
    for y3, f in points:
        f = 3.82 * f + 12.0 + 0.13 * (math.sin(y1) + 1.2 * math.sin(2.0 * y1))
        k8 = f - 12.0 * (1.0 + _sgn(f - 24.0)) * _sgn(abs(f - 24.0))   # local noon, UTC hours
        if math.cos(y3 + y2) <= -0.26:                   # polar night
            k9, g0 = 0.0, 0.0
        else:
            f = (-0.26 + math.sin(y2) * math.sin(y3)) / (math.cos(y2) * math.cos(y3) + 0.001)
            k9 = max(1e-6, 12.0 - math.atan(f / math.sqrt(abs(1.0 - f * f) + 1e-300)) * 7.639437)  # day length
            t = k8 - k9 / 2.0 + 12.0 * (1.0 - _sgn(k8 - k9 / 2.0)) * _sgn(abs(k8 - k9 / 2.0))      # sunrise
            t4 = (k8 + k9 / 2.0 - 12.0 * (1.0 + _sgn(k8 + k9 / 2.0 - 24.0))
                  * _sgn(abs(k8 + k9 / 2.0 - 24.0)))                                               # sunset
            c0 = abs(math.cos(y3 + y2))
            t9 = max(0.1, 9.7 * c0 ** 9.6)
            g8 = math.pi * t9 / k9
            if (t4 < t and (hour - t4) * (t - hour) > 0.0) or (t4 >= t and (hour - t) * (t4 - hour) <= 0.0):
                f = hour + 12.0 * (1.0 + _sgn(t4 - hour)) * _sgn(abs(t4 - hour))                   # night
                f = (t4 - f) / 2.0
                g0 = c0 * (g8 * (math.exp(-k9 / t9) + 1.0)) * math.exp(f) / (1.0 + g8 * g8)
            else:                                                                                  # day
                f = hour + 12.0 * (1.0 + _sgn(t - hour)) * _sgn(abs(t - hour))
                g = math.pi * (f - t) / k9
                f = (t - f) / t9
                g0 = c0 * (math.sin(g) + g8 * (math.exp(f) - math.cos(g))) / (1.0 + g8 * g8)
                f = c0 * (g8 * (math.exp(-k9 / t9) + 1.0)) * math.exp((k9 - 24.0) / 2.0) / (1.0 + g8 * g8)
                g0 = max(g0, f)
        f = (1.0 + ssn / 250.0) * m9 * math.sqrt(6.0 + 58.0 * math.sqrt(max(0.0, g0)))
        f *= 1.0 - 0.1 * math.exp((k9 - 24.0) / 3.0)
        f *= 1.0 + 0.1 * (1.0 - _sgn(lat1) * _sgn(lat2))
        f *= 1.0 - 0.1 * (1.0 + _sgn(abs(math.sin(y3)) - math.cos(y3)))
        muf = min(muf, f)
    return muf


# ---- path prediction ------------------------------------------------------------------
@dataclass
class Mode:
    """The best ray path found for one frequency."""
    margin: float            # dB above the receiver sensitivity (RSENS)
    hops: int
    light: str               # "j" all hops in daylight, "n" all in darkness, "x" mixed
    multipath: bool = False  # another path is within 3 dB: expect fading
    below_e: bool = False    # under the E-layer MUF: the F-layer path may be cut off
    grade: str = ""          # "good" | "fair" | "weak" (see grade())


@dataclass
class Hour:
    hour: int
    muf: float               # MHz
    sun: float               # sun elevation at the path midpoint, degrees
    modes: dict = field(default_factory=dict)     # frequency (MHz) -> Mode, or None when closed


def grade(mode: Mode | None) -> str:
    """good: comfortable voice copy. fair: readable. weak: below what voice needs, but
    narrow digital modes (FT8, JS8) may still get through. closed: no path."""
    if mode is None:
        return "closed"
    if mode.margin >= 20.0:
        return "good"
    return "fair" if mode.margin >= 0.0 else "weak"


class Path:
    """A fixed path. Latitudes and longitudes in degrees, east positive.

    long_path takes the great circle the other way round the globe.
    """

    def __init__(self, lat1: float, lon1: float, lat2: float, lon2: float, min_elevation: float = 10.0,
                 long_path: bool = False):
        self.long = bool(long_path)
        self.lat1, self.lon1 = lat1 * D2R, -lon1 * D2R          # the model works west-positive
        self.lat2, self.lon2 = lat2 * D2R, -lon2 * D2R
        theta = self.lon1 - self.lon2
        if theta >= math.pi:
            theta -= 2 * math.pi
        if theta <= -math.pi:
            theta += 2 * math.pi
        self.theta = theta
        d = math.acos(_clip(math.sin(self.lat1) * math.sin(self.lat2)
                            + math.cos(self.lat1) * math.cos(self.lat2) * math.cos(theta)))
        if d < 100.0 / R_EARTH:
            raise ValueError("the stations are too close for a sky-wave prediction (under 100 km)")
        if math.pi - d < 100.0 / R_EARTH:
            raise ValueError("the stations are opposite each other on the globe: every direction is "
                             "the same distance, so no single path can be predicted")
        self.d = d
        b1 = math.acos(_clip((math.sin(self.lat2) - math.sin(self.lat1) * math.cos(d))
                             / (math.cos(self.lat1) * math.sin(d))))
        self.b1 = 2 * math.pi - b1 if theta < 0 else b1         # bearing at station 1
        b2 = math.acos(_clip((math.sin(self.lat1) - math.sin(self.lat2) * math.cos(d))
                             / (math.cos(self.lat2) * math.sin(d))))
        self.b2 = 2 * math.pi - b2 if theta >= 0 else b2
        if self.long:                                           # the same great circle, the other way
            d = self.d = 2 * math.pi - d
            self.b1, self.b2 = (self.b1 + math.pi) % (2 * math.pi), (self.b2 + math.pi) % (2 * math.pi)
        self.km = d * R_EARTH
        # fewest hops whose take-off angle clears the horizon clutter
        hop = int(d / (2.0 * math.acos(R_EARTH / (R_EARTH + H_F))))
        beta = 0.0
        while beta < min_elevation * D2R:
            hop += 1
            dhop = d / (hop * 2.0)
            beta = math.atan((math.cos(dhop) - R_EARTH / (R_EARTH + H_F)) / math.sin(dhop))
        self.hop = hop
        f = R_EARTH * math.cos(beta) / (R_EARTH + H_F)
        self._phi_f = math.atan(f / math.sqrt(1.0 - f * f))     # F-layer angle of incidence

    def _zenith(self, dist: float, lats: float, lons: float) -> float:
        """Sun zenith angle (rad) at the point `dist` radians along the path from station 1."""
        if self.long:           # more than half way round: the short-path formula below cannot follow it
            latr, lonr = _along(self.lat1, self.lon1, self.b1, dist)
            return math.acos(_clip(math.sin(latr) * math.sin(lats)
                                   + math.cos(latr) * math.cos(lats) * math.cos(lons - lonr)))
        latr = math.pi / 2 - math.acos(_clip(math.cos(dist) * math.sin(self.lat1)
                                             + math.sin(dist) * math.cos(self.lat1) * math.cos(self.b1)))
        lonr = math.acos(_clip((math.cos(dist) - math.sin(latr) * math.sin(self.lat1))
                               / (math.cos(latr) * math.cos(self.lat1))))
        if self.theta < 0.0:
            lonr = -lonr
        lonr = self.lon1 - lonr
        if lonr >= math.pi:
            lonr -= 2 * math.pi
        if lonr <= -math.pi:
            lonr += 2 * math.pi
        thetar = lons - lonr
        return math.acos(_clip(math.sin(latr) * math.sin(lats) + math.cos(latr) * math.cos(lats) * math.cos(thetar)))

    def predict(self, flux: float, month: int, day: int, hour: int, power_w: float, freqs) -> Hour:
        d, ssn = self.d, spots(flux)
        muf = minimuf(flux, month, day, hour, self.lat1, self.lon1, self.lat2, self.lon2, self.long)
        fc_f = muf * math.cos(self._phi_f)                      # F-layer critical frequency (secant law)
        lats = 23.5 * D2R * math.sin(((month - 1.0) * 365.25 / 12.0 + day - 80.0) / 365.25 * 2 * math.pi)
        lons = (hour * 15.0 - 180.0) * D2R                      # subsolar point, west positive
        # The reference raises the layer 30 km at all hours (its day/night test can never
        # choose the night height); kept as is, because that is the version its published
        # results come from.
        height = H_F + 30.0
        hops = {}
        for h in range(self.hop, self.hop + 3):
            dhop = d / (h * 2.0)
            beta = math.atan((math.cos(dhop) - R_EARTH / (R_EARTH + height)) / math.sin(dhop))
            length = 2.0 * h * math.sin(dhop) * (R_EARTH + height) / math.cos(beta)
            # layer geometry for this number of hops
            b = math.atan((math.cos(dhop) - R_EARTH / (R_EARTH + H_F)) / math.sin(dhop))
            f = R_EARTH * math.cos(b) / (R_EARTH + H_E)
            phi_e = math.atan(f / math.sqrt(1.0 - f * f))
            f = R_EARTH * math.cos(b) / (R_EARTH + H_F)
            phi_f = math.atan(f / math.sqrt(1.0 - f * f))
            muf_e, absorb, day_hops, night_hops = 0.0, 0.0, False, False
            dist = dhop
            while dist < d:                                     # each reflection zone
                psi = self._zenith(dist, lats, lons)
                c = math.cos(psi)
                fc_e = 0.9 * ((180.0 + 1.44 * ssn) * c) ** 0.25 if c > 0.0 else 0.0
                fc_e = max(fc_e, 0.005 * ssn)
                muf_e = max(muf_e, fc_e / math.cos(phi_e))
                if psi > DAY_LIMIT:
                    psi, night_hops = DAY_LIMIT, True
                else:
                    day_hops = True
                c = max(0.0, math.cos(90.0 / 100.8 * psi))
                absorb += max(0.1, (1.0 + 0.0037 * ssn) * c ** 1.3)
                dist += dhop * 2
            hops[h] = (beta, length, fc_f / math.cos(phi_f), muf_e, absorb,
                       "x" if day_hops and night_hops else ("j" if day_hops else "n"))
        out = Hour(hour, muf, 90.0 - self._zenith(d / 2.0, lats, lons) / D2R)
        tx_dbm = 10.0 * math.log10(max(power_w, 1e-3)) + 30.0
        for freq in freqs:
            level, best, signals = NOISE, 0, {}
            for h, (beta, length, muf_f, muf_e, absorb, light) in hops.items():
                if freq >= 0.85 * muf_f:
                    continue
                signal = tx_dbm - (32.44 + 20.0 * math.log10(length * freq) + SLOSS)
                f = R_EARTH * math.cos(beta) / (R_EARTH + H_E)
                f = math.atan(f / math.sqrt(1.0 - f * f))
                signal -= 677.2 * absorb / math.cos(f) / ((freq + GAMMA) ** 1.98 + 10.2)
                signal -= h * GLOSS
                signals[h] = signal
                if freq < muf_e:
                    signal -= MPATH
                if signal > level:
                    level, best = signal, h
            if not best:
                out.modes[freq] = None
                continue
            others = sum(10 ** (2.0 / 10.0 * s) for h, s in signals.items() if h != best)
            multipath = bool(others) and level < 10.0 / 2.0 * math.log10(others) + MPATH
            m = Mode(signals[best] - RSENS, best, hops[best][5], multipath, freq < hops[best][3])
            m.grade = grade(m)
            out.modes[freq] = m
        return out

    def day(self, flux: float, month: int, day: int, power_w: float, freqs) -> list[Hour]:
        return [self.predict(flux, month, day, h, power_w, freqs) for h in range(24)]


# ---- great circles and the sun (degrees, east positive) ------------------------------------
def distance_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    """Short-path distance (km) and initial bearing (degrees true)."""
    p1, p2, dl = lat1 * D2R, lat2 * D2R, (lon2 - lon1) * D2R
    d = math.acos(_clip(math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(dl)))
    b = math.atan2(math.sin(dl) * math.cos(p2),
                   math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl))
    return d * R_EARTH, (b / D2R) % 360.0


def great_circle(lat1: float, lon1: float, lat2: float, lon2: float, n: int = 64,
                 long_path: bool = False) -> list[tuple[float, float]]:
    """Points (lat, lon) along the short path (or the long one), for drawing."""
    a = [math.cos(lat1 * D2R) * math.cos(lon1 * D2R), math.cos(lat1 * D2R) * math.sin(lon1 * D2R), math.sin(lat1 * D2R)]
    b = [math.cos(lat2 * D2R) * math.cos(lon2 * D2R), math.cos(lat2 * D2R) * math.sin(lon2 * D2R), math.sin(lat2 * D2R)]
    w = math.acos(_clip(sum(x * y for x, y in zip(a, b))))
    if w < 1e-9 or math.pi - w < 1e-9:
        return [(lat1, lon1), (lat2, lon2)]
    if long_path:
        w -= 2 * math.pi                                # the same two ends, reached the other way round
    pts = []
    for i in range(n + 1):
        f = i / n
        s1, s2 = math.sin((1 - f) * w) / math.sin(w), math.sin(f * w) / math.sin(w)
        x, y, z = (s1 * a[k] + s2 * b[k] for k in range(3))
        pts.append((math.atan2(z, math.hypot(x, y)) / D2R, math.atan2(y, x) / D2R))
    return pts


def subsolar(ts: float) -> tuple[float, float]:
    """Latitude and longitude where the sun is overhead at Unix time ts (about 0.1 degree)."""
    days = ts / 86400.0 - 10957.5                      # days since 2000-01-01 12:00 UTC
    g = (357.529 + 0.98560028 * days) * D2R            # mean anomaly
    q = 280.459 + 0.98564736 * days                    # mean longitude
    lam = (q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) * D2R
    eps = (23.439 - 0.00000036 * days) * D2R
    dec = math.asin(math.sin(eps) * math.sin(lam))
    ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam)) / D2R
    eot = ((q - ra + 180.0) % 360.0 - 180.0) * 4.0     # equation of time, minutes
    hours = (ts % 86400.0) / 3600.0
    lon = -15.0 * (hours - 12.0 + eot / 60.0)
    return dec / D2R, (lon + 180.0) % 360.0 - 180.0


def sun_elevation(lat: float, lon: float, ts: float) -> float:
    slat, slon = subsolar(ts)
    c = (math.sin(lat * D2R) * math.sin(slat * D2R)
         + math.cos(lat * D2R) * math.cos(slat * D2R) * math.cos((lon - slon) * D2R))
    return 90.0 - math.acos(_clip(c)) / D2R


def terminator(ts: float, step: float = 2.0) -> tuple[list[tuple[float, float]], bool]:
    """The day/night line as (lon, lat) from -180 to 180, and whether night lies north of it."""
    slat, slon = subsolar(ts)
    if abs(slat) < 0.01:
        slat = 0.01
    pts, lon = [], -180.0
    while lon <= 180.0:
        pts.append((lon, math.atan(-math.cos((lon - slon) * D2R) / math.tan(slat * D2R)) / D2R))
        lon += step
    return pts, slat < 0


def sun_times(lat: float, lon: float, ts: float) -> tuple[float | None, float | None]:
    """UTC hours of sunrise and sunset on the day of ts (None in polar day or night)."""
    start = ts - ts % 86400.0
    rise = sset = None
    prev = sun_elevation(lat, lon, start) + 0.833
    for i in range(1, 289):                             # five-minute steps
        cur = sun_elevation(lat, lon, start + i * 300.0) + 0.833
        if (prev < 0) != (cur < 0):
            hour = ((i - 1) + prev / (prev - cur)) * 300.0 / 3600.0
            if cur >= 0:
                rise = hour
            else:
                sset = hour
        prev = cur
    return rise, sset


# ---- stations actually heard -------------------------------------------------------------
@dataclass
class Spot:
    call: str
    grid: str
    snr: int
    freq: int                # Hz (dial)
    mode: str
    when: float
    source: str = ""         # "" = decoded by this program; otherwise who passed it on ("WSJT-X")

    @property
    def square(self) -> str:
        """The four-character grid square, or "" when the station's locator is not known."""
        return self.grid[:4].upper()


def clean_grid(text: str) -> str:
    """A locator as stations send it (FN42 or FN42ab), or "" for anything else. FT8 puts
    reports and sign-offs where the locator goes, and RR73 would pass for one."""
    from .geo import grid_to_latlon

    g = (text or "").strip()
    if len(g) not in (4, 6) or g[:4].upper() == "RR73":
        return ""
    try:
        grid_to_latlon(g)
    except ValueError:
        return ""
    return g[:4].upper() + g[4:].lower()


class HeardLog:
    """Every station decoded on the air: direct evidence of what is open. A station is
    placed by the locator it sent; one that has not sent it this time is placed by the
    last locator it was heard with (or logged with), and listed without a place if there
    has never been one."""

    KEEP = 6 * 3600.0
    MAX_GRIDS = 20000

    def __init__(self):
        self.spots: dict[tuple[str, str], Spot] = {}      # (call, band) -> latest
        self.grids: dict[str, str] = {}                   # callsign -> last locator known
        self.listeners: list = []                         # called with each Spot as it is added

    def add(self, call: str, grid: str, snr: int, freq: int, mode: str, when: float | None = None,
            source: str = "", any_name: bool = False) -> Spot | None:
        """any_name: take a monitoring station's made-up name (PSK Reporter has receivers called
        things like FONMAN-LKNONA) where a decoded message must yield a real callsign."""
        from .geo import band_for

        call = (call or "").strip("<>").upper()
        if any_name:
            if not (2 <= len(call) <= 20) or not call.replace("/", "").replace("-", "").replace("_", "").isalnum():
                return None
        elif not (3 <= len(call) <= 12) or not call.replace("/", "").isalnum() \
                or not any(ch.isdigit() for ch in call) or not any(ch.isalpha() for ch in call):
            return None                                   # a hashed "<...>", a fragment, free text
        grid = clean_grid(grid)
        if grid:
            if len(self.grids) >= self.MAX_GRIDS and call not in self.grids:
                self.grids.pop(next(iter(self.grids)))
            if len(grid) >= len(self.grids.get(call, "")) or self.grids[call][:4] != grid[:4]:
                self.grids[call] = grid                   # keep a six-character one over a later FN42
        grid = self.grids.get(call, "")
        when = time.time() if when is None else when
        spot = self.spots[(call, band_for(freq))] = Spot(call, grid, snr, freq, mode, when, source)
        if len(self.spots) > 4000:
            self.prune(when)
        for tell in self.listeners:
            tell(spot)
        return spot

    def learn(self, call: str, grid: str) -> None:
        """A locator known from elsewhere (the logbook): used until the station sends its own."""
        call, grid = (call or "").strip().upper(), clean_grid(grid)
        if call and grid and call not in self.grids and len(self.grids) < self.MAX_GRIDS:
            self.grids[call] = grid

    def prune(self, now: float) -> None:
        self.spots = {k: s for k, s in self.spots.items() if now - s.when <= self.KEEP}

    def recent(self, now: float, seconds: float = 3600.0, band: str = "", located: bool = True) -> list[Spot]:
        """Stations heard in the last `seconds`; only those with a known place unless located=False."""
        return [s for (_, b), s in self.spots.items()
                if now - s.when <= seconds and (not band or b == band) and (s.grid or not located)]
