"""Satellite tracking: SGP4 propagation, look angles, Doppler and pass prediction."""

from __future__ import annotations

import math
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sgp4.api import Satrec, jday

from . import config, timesync

TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle"
C_KM_S = 299_792.458
_A = 6378.137                       # WGS-84 equatorial radius, km
_E2 = 6.69437999014e-3

# Common FM/linear birds: name fragment -> (downlink Hz, uplink Hz, mode)
TRANSPONDERS = {
    "ISS": (437_800_000, 145_990_000, "FM"),
    "SO-50": (436_795_000, 145_850_000, "FM"),
    "AO-91": (145_960_000, 435_250_000, "FM"),
    "AO-27": (436_795_000, 145_850_000, "FM"),
    "PO-101": (145_900_000, 437_500_000, "FM"),
    "RS-44": (435_640_000, 145_965_000, "USB"),
    "AO-7": (145_950_000, 432_150_000, "USB"),
    "FO-29": (435_850_000, 145_950_000, "USB"),
    "IO-117": (435_310_000, 435_310_000, "DATA-U"),
}


def transponder_for(name: str):
    up = name.upper()
    for key, val in TRANSPONDERS.items():
        if key in up:
            return val
    return None


def utcnow() -> datetime:
    """Current UTC from the station clock."""
    return datetime.fromtimestamp(timesync.now(), timezone.utc)


@dataclass
class Observer:
    lat: float
    lon: float
    alt_m: float = 0.0


@dataclass
class Look:
    az: float
    el: float
    range_km: float
    range_rate: float      # km/s, positive = receding

    def doppler(self, freq_hz: float) -> float:
        """Shift to add to a downlink frequency (subtract it from an uplink)."""
        return -freq_hz * self.range_rate / C_KM_S


@dataclass
class Pass:
    aos: datetime
    los: datetime
    tca: datetime
    max_el: float
    aos_az: float
    los_az: float


def parse_tle(text: str) -> dict[str, Satrec]:
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    sats: dict[str, Satrec] = {}
    i = 0
    while i + 1 < len(lines):
        if lines[i].startswith("1 ") and lines[i + 1].startswith("2 "):
            name, l1, l2, i = lines[i][2:7], lines[i], lines[i + 1], i + 2
        elif i + 2 < len(lines) and lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
            name, l1, l2, i = lines[i].strip(), lines[i + 1], lines[i + 2], i + 3
        else:
            i += 1
            continue
        try:
            sats[name] = Satrec.twoline2rv(l1, l2)
        except Exception:
            continue
    return sats


def elements_age_days(sat: Satrec, when: datetime | None = None) -> float:
    """Age of the orbital elements. Predictions drift badly after a couple of weeks."""
    when = (when or utcnow()).astimezone(timezone.utc)
    jd, fr = jday(when.year, when.month, when.day, when.hour, when.minute, when.second)
    return (jd + fr) - (sat.jdsatepoch + sat.jdsatepochF)


def gmst(jd: float, fr: float = 0.0) -> float:
    """Greenwich mean sidereal time in radians (IAU 1982)."""
    t = ((jd - 2451545.0) + fr) / 36525.0
    sec = 67310.54841 + (876600.0 * 3600 + 8640184.812866) * t + 0.093104 * t * t - 6.2e-6 * t ** 3
    return math.radians((sec % 86400.0) / 240.0)


def _observer_ecef(obs: Observer):
    lat, lon = math.radians(obs.lat), math.radians(obs.lon)
    n = _A / math.sqrt(1 - _E2 * math.sin(lat) ** 2)
    h = obs.alt_m / 1000.0
    return ((n + h) * math.cos(lat) * math.cos(lon),
            (n + h) * math.cos(lat) * math.sin(lon),
            (n * (1 - _E2) + h) * math.sin(lat))


def _azel(sat: Satrec, obs: Observer, when: datetime):
    when = when.astimezone(timezone.utc)
    jd, fr = jday(when.year, when.month, when.day, when.hour, when.minute,
                  when.second + when.microsecond / 1e6)
    err, r, _ = sat.sgp4(jd, fr)
    if err:
        raise ValueError(f"SGP4 error {err} (elements too old?)")
    g = gmst(jd, fr)
    x = math.cos(g) * r[0] + math.sin(g) * r[1]
    y = -math.sin(g) * r[0] + math.cos(g) * r[1]
    ox, oy, oz = _observer_ecef(obs)
    dx, dy, dz = x - ox, y - oy, r[2] - oz
    lat, lon = math.radians(obs.lat), math.radians(obs.lon)
    south = math.sin(lat) * math.cos(lon) * dx + math.sin(lat) * math.sin(lon) * dy - math.cos(lat) * dz
    east = -math.sin(lon) * dx + math.cos(lon) * dy
    up = math.cos(lat) * math.cos(lon) * dx + math.cos(lat) * math.sin(lon) * dy + math.sin(lat) * dz
    rng = math.sqrt(dx * dx + dy * dy + dz * dz)
    return math.degrees(math.atan2(east, -south)) % 360.0, math.degrees(math.asin(up / rng)), rng


def look(sat: Satrec, obs: Observer, when: datetime | None = None) -> Look:
    when = when or utcnow()
    az, el, rng = _azel(sat, obs, when)
    half = timedelta(seconds=0.5)
    rate = _azel(sat, obs, when + half)[2] - _azel(sat, obs, when - half)[2]
    return Look(az, el, rng, rate)


def next_passes(sat: Satrec, obs: Observer, start: datetime | None = None, hours: float = 24,
                min_el: float = 5.0, limit: int = 6) -> list[Pass]:
    """Passes whose peak elevation reaches min_el. AOS/LOS are horizon crossings."""
    start = (start or utcnow()).astimezone(timezone.utc)
    step = timedelta(seconds=30)

    def el(t):
        return _azel(sat, obs, t)[1]

    def crossing(lo, hi):          # el(lo) and el(hi) straddle the horizon
        rising = el(hi) > 0
        for _ in range(12):
            mid = lo + (hi - lo) / 2
            if (el(mid) > 0) == rising:
                hi = mid
            else:
                lo = mid
        return hi

    passes: list[Pass] = []
    t, end = start, start + timedelta(hours=hours)
    try:
        prev = el(t)
        aos = t if prev > 0 else None
        peak, peak_t = (prev, t) if prev > 0 else (-90.0, t)
        while t < end and len(passes) < limit:
            nxt = t + step
            cur = el(nxt)
            if prev <= 0 < cur:
                aos, peak, peak_t = crossing(t, nxt), cur, nxt
            elif cur > 0 and cur > peak:
                peak, peak_t = cur, nxt
            if prev > 0 >= cur and aos is not None:
                los = crossing(t, nxt)
                if peak >= min_el:
                    passes.append(Pass(aos, los, peak_t, peak, _azel(sat, obs, aos)[0],
                                       _azel(sat, obs, los)[0]))
                aos, peak = None, -90.0
            prev, t = cur, nxt
    except ValueError:
        pass
    return passes


def tle_cache_path():
    return config.data_dir() / "tle_amateur.txt"


def fetch_tle(url: str = TLE_URL, timeout: float = 15) -> str:
    """Download current amateur-satellite elements and cache them for offline use."""
    req = urllib.request.Request(url, headers={"User-Agent": "Hertzmes"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("ascii", "replace")
    if not parse_tle(text):
        raise ValueError("server did not return orbital elements")
    tle_cache_path().write_text(text, encoding="ascii")
    return text


def load_cached_tle() -> dict[str, Satrec]:
    try:
        return parse_tle(tle_cache_path().read_text(encoding="ascii"))
    except OSError:
        return {}
