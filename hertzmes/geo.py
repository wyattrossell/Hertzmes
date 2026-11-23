"""Band plan helpers and Maidenhead locator maths."""

from __future__ import annotations

# name, low Hz, high Hz, default frequency Hz (common digital/calling spot), default mode
BANDS = [
    ("160m", 1_800_000, 2_000_000, 1_840_000, "LSB"),
    ("80m", 3_500_000, 4_000_000, 3_573_000, "LSB"),
    ("60m", 5_250_000, 5_450_000, 5_357_000, "USB"),
    ("40m", 7_000_000, 7_300_000, 7_074_000, "LSB"),
    ("30m", 10_100_000, 10_150_000, 10_136_000, "USB"),
    ("20m", 14_000_000, 14_350_000, 14_074_000, "USB"),
    ("17m", 18_068_000, 18_168_000, 18_100_000, "USB"),
    ("15m", 21_000_000, 21_450_000, 21_074_000, "USB"),
    ("12m", 24_890_000, 24_990_000, 24_915_000, "USB"),
    ("10m", 28_000_000, 29_700_000, 28_074_000, "USB"),
    ("6m", 50_000_000, 54_000_000, 50_313_000, "USB"),
    ("2m", 144_000_000, 148_000_000, 146_520_000, "FM"),
    ("70cm", 420_000_000, 450_000_000, 446_000_000, "FM"),
    ("23cm", 1_240_000_000, 1_300_000_000, 1_294_500_000, "FM"),
]


# FM simplex calling frequencies (US band plan), for a radio that only does FM
FM_CALLING = {"10m": 29_600_000, "6m": 52_525_000, "2m": 146_520_000, "70cm": 446_000_000,
              "23cm": 1_294_500_000}


def band_for(freq_hz: int) -> str:
    for name, lo, hi, _, _ in BANDS:
        if lo <= freq_hz <= hi:
            return name
    return ""


def latlon_to_grid(lat: float, lon: float) -> str:
    """Six-character Maidenhead locator for a position."""
    lon = min(179.999999, max(-180.0, lon)) + 180.0
    lat = min(89.999999, max(-90.0, lat)) + 90.0
    return (chr(65 + int(lon // 20)) + chr(65 + int(lat // 10))
            + str(int(lon % 20 // 2)) + str(int(lat % 10))
            + chr(97 + int(lon % 2 * 12)) + chr(97 + int(lat % 1 * 24)))


def grid_to_latlon(grid: str) -> tuple[float, float]:
    """Maidenhead locator (4, 6 or 8 chars) -> (lat, lon) of the square's centre."""
    g = grid.strip()
    if len(g) not in (4, 6, 8):
        raise ValueError("locator must be 4, 6 or 8 characters")
    g = g.upper()
    try:
        lon = (ord(g[0]) - 65) * 20.0 - 180.0
        lat = (ord(g[1]) - 65) * 10.0 - 90.0
        if not ("A" <= g[0] <= "R" and "A" <= g[1] <= "R"):
            raise ValueError
        lon += int(g[2]) * 2.0
        lat += int(g[3]) * 1.0
        lon_step, lat_step = 2.0, 1.0
        if len(g) >= 6:
            if not ("A" <= g[4] <= "X" and "A" <= g[5] <= "X"):
                raise ValueError
            lon += (ord(g[4]) - 65) * (2.0 / 24)
            lat += (ord(g[5]) - 65) * (1.0 / 24)
            lon_step, lat_step = 2.0 / 24, 1.0 / 24
        if len(g) == 8:
            lon += int(g[6]) * (2.0 / 240)
            lat += int(g[7]) * (1.0 / 240)
            lon_step, lat_step = 2.0 / 240, 1.0 / 240
    except (ValueError, IndexError):
        raise ValueError(f"invalid locator: {grid!r}") from None
    return lat + lat_step / 2, lon + lon_step / 2
