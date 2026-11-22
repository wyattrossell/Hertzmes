"""Solar and geomagnetic indices from NOAA's Geophysical Alert Message.

The same text WWV and WWVH read out at 18 and 45 minutes past the hour, so an
operator without internet can copy the three numbers by ear and enter them by hand.
The request is a plain download of a public file; nothing about the station is sent.
"""

from __future__ import annotations

import calendar
import re
import urllib.request
from dataclasses import dataclass

from . import __version__

URL = "https://services.swpc.noaa.gov/text/wwv.txt"
_MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep",
                                       "Oct", "Nov", "Dec"), 1)}


@dataclass
class Indices:
    sfi: float                # 10.7 cm solar flux
    a: float | None           # planetary A index (yesterday)
    k: float | None           # latest planetary K index
    issued: float             # Unix time the message was issued (0 if not stated)


def parse_wwv(text: str) -> Indices:
    m = re.search(r"Solar flux\s+(\d+(?:\.\d+)?)", text, re.I)
    if not m:
        raise ValueError("no solar flux in the message")
    sfi = float(m.group(1))
    if not 50 <= sfi <= 500:
        raise ValueError(f"solar flux {sfi:g} is not believable")
    a = re.search(r"A-index\s+(\d+(?:\.\d+)?)", text, re.I)
    k = re.search(r"K-index at .*? was\s+(\d+(?:\.\d+)?)", text, re.I | re.S)
    issued = 0.0
    t = re.search(r":Issued:\s*(\d{4})\s+(\w{3})\s+(\d{1,2})\s+(\d{2})(\d{2})\s+UTC", text)
    if t and t.group(2) in _MONTHS:
        issued = float(calendar.timegm((int(t.group(1)), _MONTHS[t.group(2)], int(t.group(3)),
                                        int(t.group(4)), int(t.group(5)), 0)))
    return Indices(sfi, float(a.group(1)) if a else None, float(k.group(1)) if k else None, issued)


def fetch(url: str = URL, timeout: float = 10.0) -> Indices:
    req = urllib.request.Request(url, headers={"User-Agent": f"Hertzmes/{__version__}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return parse_wwv(resp.read(20000).decode("ascii", "replace"))


def k_text(k: float | None) -> str:
    """What a K index means for HF, in a few words."""
    if k is None:
        return ""
    if k < 3:
        return "quiet"
    if k < 4:
        return "unsettled"
    if k < 5:
        return "active: polar paths degraded"
    return "storm: expect poor HF, especially over the poles"
