"""Who hears me: reception reports from PSK Reporter (https://pskreporter.info).

Stations all over the world send PSK Reporter what they decode. Asking it for the
reports that name your callsign as the sender shows where your signal is getting
to. The question is one plain web request that contains your callsign and nothing
else about you; it is made only when the operator has switched this on, and no
more often than PSK Reporter asks of its users (once in five minutes).

Nothing is sent to PSK Reporter about what this program hears.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import __version__

URL = "https://retrieve.pskreporter.info/query"
MIN_INTERVAL_S = 300.0
USER_AGENT = f"Hertzmes/{__version__}"


@dataclass
class Report:
    call: str                # the station that heard you
    grid: str                # its locator ("" if it gave none)
    snr: int | None
    freq: int                # Hz
    mode: str
    when: float              # Unix time it heard you


def query_url(mycall: str, seconds: int = 3600, base: str = URL) -> str:
    args = {"senderCallsign": mycall.strip().upper(), "flowStartSeconds": -abs(int(seconds)),
            "rronly": 1, "noactive": 1, "rptlimit": 500}
    return base + "?" + urllib.parse.urlencode(args)


def parse(text: str, mycall: str = "") -> list[Report]:
    """Reception reports from PSK Reporter's XML. Raises ValueError if it is not that."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"not a PSK Reporter reply ({e})") from None
    if root.tag != "receptionReports":
        raise ValueError("not a PSK Reporter reply")
    mine = mycall.strip().upper()
    out = []
    for r in root.iter("receptionReport"):
        a = r.attrib
        call = a.get("receiverCallsign", "").strip().upper()
        if not call or (mine and a.get("senderCallsign", mine).strip().upper() != mine) or call == mine:
            continue
        try:
            freq = int(float(a.get("frequency", "0") or 0))
            when = float(a.get("flowStartSeconds", "0") or 0)
        except ValueError:
            continue
        try:
            snr = int(float(a["sNR"]))
        except (KeyError, ValueError):
            snr = None
        out.append(Report(call, a.get("receiverLocator", "").strip(), snr, freq, a.get("mode", "").strip(), when))
    return out


def fetch(mycall: str, seconds: int = 3600, base: str = URL, timeout: float = 20.0) -> list[Report]:
    """Ask PSK Reporter who has heard `mycall` in the last `seconds`. Blocking: call from a thread.
    Raises OSError (no network, refused) or ValueError (an answer that is not reports)."""
    if not mycall.strip():
        raise ValueError("no callsign set")
    req = urllib.request.Request(query_url(mycall, seconds, base), headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read(4_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise OSError(f"PSK Reporter answered {e.code} {e.reason}") from None
    return parse(text, mycall)


class Pacer:
    """Keeps requests at least MIN_INTERVAL_S apart, however often the screen asks."""

    def __init__(self, interval: float = MIN_INTERVAL_S, clock=time.monotonic):
        self.interval, self._clock = interval, clock
        self._last = -1e12

    def due(self) -> bool:
        return self._clock() - self._last >= self.interval

    def wait(self) -> float:
        """Seconds until the next request is allowed (0 if it is allowed now)."""
        return max(0.0, self.interval - (self._clock() - self._last))

    def mark(self) -> None:
        self._last = self._clock()
