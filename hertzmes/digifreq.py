"""Where each sound-card mode is usually worked: the dial frequency for every band, so that the DIGI page
can put the radio there in one tap. No Qt.

THE FREQUENCIES ARE FROM MEMORY of what WSJT-X, JS8Call and the band plans use (US practice); nothing was
fetched for them. They are upper-sideband DIAL frequencies: the signals sit 0 to 3 kHz above. 60 m is left
out on purpose (its rules differ from country to country and by channel). SSTV and packet are not here:
their panels have tuning of their own.

CW is listed by the frequency the SIGNAL should be on (the QRP calling frequencies): the DIGI page sends
Morse as a tone in upper sideband, so `dial()` takes the tone's pitch off."""
from __future__ import annotations

import math

BANDS = ("160 m", "80 m", "40 m", "30 m", "20 m", "17 m", "15 m", "12 m", "10 m", "6 m", "2 m")

# the edges used to say which band a radio is on (Hz; generous, world-wide)
EDGES = {"160 m": (1_800_000, 2_000_000), "80 m": (3_500_000, 4_000_000), "40 m": (7_000_000, 7_300_000),
         "30 m": (10_100_000, 10_150_000), "20 m": (14_000_000, 14_350_000), "17 m": (18_068_000, 18_168_000),
         "15 m": (21_000_000, 21_450_000), "12 m": (24_890_000, 24_990_000), "10 m": (28_000_000, 29_700_000),
         "6 m": (50_000_000, 54_000_000), "2 m": (144_000_000, 148_000_000)}

DIALS = {
    "FT8": {"160 m": 1_840_000, "80 m": 3_573_000, "40 m": 7_074_000, "30 m": 10_136_000, "20 m": 14_074_000,
            "17 m": 18_100_000, "15 m": 21_074_000, "12 m": 24_915_000, "10 m": 28_074_000, "6 m": 50_313_000,
            "2 m": 144_174_000},
    "FT4": {"80 m": 3_575_000, "40 m": 7_047_500, "30 m": 10_140_000, "20 m": 14_080_000, "17 m": 18_104_000,
            "15 m": 21_140_000, "12 m": 24_919_000, "10 m": 28_180_000, "6 m": 50_318_000, "2 m": 144_170_000},
    "JS8": {"160 m": 1_842_000, "80 m": 3_578_000, "40 m": 7_078_000, "30 m": 10_130_000, "20 m": 14_078_000,
            "17 m": 18_104_000, "15 m": 21_078_000, "12 m": 24_922_000, "10 m": 28_078_000, "6 m": 50_318_000,
            "2 m": 144_178_000},
    "PSK31": {"160 m": 1_838_000, "80 m": 3_580_000, "40 m": 7_070_000, "30 m": 10_142_000, "20 m": 14_070_000,
              "17 m": 18_100_000, "15 m": 21_070_000, "12 m": 24_920_000, "10 m": 28_120_000, "6 m": 50_290_000},
    "RTTY": {"80 m": 3_590_000, "40 m": 7_080_000, "30 m": 10_140_000, "20 m": 14_085_000, "17 m": 18_105_000,
             "15 m": 21_085_000, "12 m": 24_925_000, "10 m": 28_085_000},
    "CW": {"160 m": 1_810_000, "80 m": 3_560_000, "40 m": 7_030_000, "30 m": 10_106_000, "20 m": 14_060_000,
           "17 m": 18_096_000, "15 m": 21_060_000, "12 m": 24_906_000, "10 m": 28_060_000, "6 m": 50_090_000},
}
TONE_MODES = ("CW",)                 # listed by where the signal is: the dial goes the tone's pitch below


def bands(mode: str) -> tuple:
    """The bands a mode has a usual frequency on, low to high; empty for a mode not listed here."""
    table = DIALS.get(mode, {})
    return tuple(b for b in BANDS if b in table)


def dial(mode: str, band: str, pitch_hz: float = 0.0) -> int:
    """The dial frequency (Hz, upper sideband) for a mode on a band; 0 when there is none."""
    hz = DIALS.get(mode, {}).get(band, 0)
    if hz and mode in TONE_MODES:
        hz -= int(round(pitch_hz))
    return hz


def band_of(hz: float) -> str:
    """The band a frequency is in ("" outside every band listed)."""
    for name, (lo, hi) in EDGES.items():
        if lo <= hz <= hi:
            return name
    return ""


def nearest_band(mode: str, hz: float) -> str:
    """The band to offer first: the one the radio is on if the mode is worked there, else the nearest
    (by ratio, as bands go) that it is worked on; 20 m when the radio's frequency is not known."""
    have = bands(mode)
    if not have:
        return ""
    here = band_of(hz)
    if here in have:
        return here
    if hz <= 0:
        return "20 m" if "20 m" in have else have[0]
    return min(have, key=lambda b: abs(math.log(hz / DIALS[mode][b])))


def on_frequency(mode: str, hz: float, pitch_hz: float = 0.0, slack_hz: int = 50) -> bool:
    """Is the radio already on one of the mode's usual dial frequencies?"""
    band = band_of(hz)
    want = dial(mode, band, pitch_hz)
    return bool(want) and abs(hz - want) <= slack_hz
