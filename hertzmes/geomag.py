"""Magnetic declination from the World Magnetic Model: how far magnetic north is from true
north at a place and date, so that a compass heading can be turned into a true one.

    true heading = magnetic heading + declination        (declination is positive EAST)

The numbers are NOAA / British Geological Survey's WMM2025 coefficients (`wmm2025.cof`,
public domain, valid 2025.0 to 2030.0; NOAA NCEI Geomagnetic Modeling Team and British
Geological Survey, 2024, World Magnetic Model 2025, doi:10.25921/aqfd-sd83). The arithmetic
is the standard spherical-harmonic sum of the model's technical report, written here from
its equations; `tests/test_geomag.py` holds it to NOAA's own published test values.

After 2030 a new coefficient file is needed: `declination` still answers from this one,
and says so through `valid`."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

COF = Path(__file__).with_name("wmm2025.cof")
A_WGS, F_WGS = 6378.137, 1.0 / 298.257223563     # the ellipsoid heights and latitudes refer to (km)
RE = 6371.2                                      # the model's reference radius (km)


@dataclass
class Model:
    epoch: float
    name: str
    n_max: int
    g: list
    h: list
    gd: list
    hd: list

    @property
    def until(self) -> float:
        return self.epoch + 5.0


@dataclass
class Field:
    x: float                 # north, nT
    y: float                 # east, nT
    z: float                 # down, nT
    declination: float       # degrees, positive east
    inclination: float       # degrees, positive down
    valid: bool              # the date is inside the model's five years

    @property
    def h(self) -> float:
        return math.hypot(self.x, self.y)

    @property
    def f(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)


def read_model(path: Path = COF) -> Model:
    lines = path.read_text(encoding="ascii").splitlines()
    head = lines[0].split()
    epoch, name = float(head[0]), head[1]
    rows = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 6 or line.strip().startswith("9999"):
            continue
        rows.append((int(parts[0]), int(parts[1]), *(float(v) for v in parts[2:6])))
    n_max = max(r[0] for r in rows)
    size = n_max + 1
    g = [[0.0] * size for _ in range(size)]
    h = [[0.0] * size for _ in range(size)]
    gd = [[0.0] * size for _ in range(size)]
    hd = [[0.0] * size for _ in range(size)]
    for n, m, gv, hv, gdv, hdv in rows:
        g[n][m], h[n][m], gd[n][m], hd[n][m] = gv, hv, gdv, hdv
    return Model(epoch, name, n_max, g, h, gd, hd)


@lru_cache(maxsize=1)
def model() -> Model:
    return read_model()


def decimal_year(when: float | None = None) -> float:
    """A time in seconds since 1970 (now, if left out) as a year with a fraction."""
    t = time.gmtime(time.time() if when is None else when)
    days = 366 if (t.tm_year % 4 == 0 and (t.tm_year % 100 != 0 or t.tm_year % 400 == 0)) else 365
    return t.tm_year + (t.tm_yday - 1 + (t.tm_hour + t.tm_min / 60.0) / 24.0) / days


def field(lat: float, lon: float, alt_km: float = 0.0, year: float | None = None, mdl: Model | None = None) -> Field:
    """The magnetic field at a geodetic latitude and longitude (degrees), a height above the
    ellipsoid (km) and a decimal year."""
    mdl = mdl or model()
    year = decimal_year() if year is None else year
    dt = year - mdl.epoch
    phi, lam = math.radians(lat), math.radians(lon)
    # geodetic to geocentric
    e2 = F_WGS * (2.0 - F_WGS)
    rc = A_WGS / math.sqrt(1.0 - e2 * math.sin(phi) ** 2)
    p = (rc + alt_km) * math.cos(phi)
    zc = (rc * (1.0 - e2) + alt_km) * math.sin(phi)
    r = math.hypot(p, zc)
    phic = math.asin(zc / r)                     # geocentric latitude
    ct, st = math.sin(phic), math.cos(phic)      # cos and sin of the colatitude
    st = max(st, 1e-10)                          # the poles themselves: keep the east part finite
    n_max = mdl.n_max
    # Schmidt semi-normalised associated Legendre functions of cos(colatitude), and d/d(colatitude)
    size = n_max + 1
    P = [[0.0] * size for _ in range(size)]
    dP = [[0.0] * size for _ in range(size)]
    P[0][0] = 1.0
    for n in range(1, size):
        if n == 1:
            P[1][1], dP[1][1] = st, ct
        else:
            k = math.sqrt((2.0 * n - 1.0) / (2.0 * n))
            P[n][n] = k * st * P[n - 1][n - 1]
            dP[n][n] = k * (st * dP[n - 1][n - 1] + ct * P[n - 1][n - 1])
        for m in range(n):
            a = (2.0 * n - 1.0)
            b = math.sqrt((n - 1.0) ** 2 - m * m) if n >= 2 else 0.0
            d = math.sqrt(n * n - m * m)
            prev2, dprev2 = (P[n - 2][m], dP[n - 2][m]) if n >= 2 else (0.0, 0.0)
            P[n][m] = (a * ct * P[n - 1][m] - b * prev2) / d
            dP[n][m] = (a * (ct * dP[n - 1][m] - st * P[n - 1][m]) - b * dprev2) / d
    xs = ys = zs = 0.0
    ratio = RE / r
    power = ratio * ratio
    for n in range(1, size):
        power *= ratio                           # (a/r)^(n+2)
        for m in range(n + 1):
            g = mdl.g[n][m] + dt * mdl.gd[n][m]
            h = mdl.h[n][m] + dt * mdl.hd[n][m]
            cm, sm = math.cos(m * lam), math.sin(m * lam)
            xs += power * (g * cm + h * sm) * dP[n][m]
            ys += power * m * (g * sm - h * cm) * P[n][m]
            zs -= power * (n + 1) * (g * cm + h * sm) * P[n][m]
    ys /= st
    # back from the geocentric frame to the geodetic one
    psi = phic - phi
    x = xs * math.cos(psi) - zs * math.sin(psi)
    z = xs * math.sin(psi) + zs * math.cos(psi)
    y = ys
    dec = math.degrees(math.atan2(y, x))
    inc = math.degrees(math.atan2(z, math.hypot(x, y)))
    return Field(x, y, z, dec, inc, mdl.epoch <= year <= mdl.until)


def declination(lat: float, lon: float, alt_km: float = 0.0, when: float | None = None) -> tuple[float, bool]:
    """(degrees east of true north that a compass points, whether the model still covers the date)."""
    f = field(lat, lon, alt_km, decimal_year(when))
    return f.declination, f.valid


def true_heading(magnetic: float, lat: float, lon: float, alt_km: float = 0.0, when: float | None = None) -> float:
    return (magnetic + declination(lat, lon, alt_km, when)[0]) % 360.0
