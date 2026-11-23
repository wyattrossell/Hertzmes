"""What has been worked, and what is worth an alert.

Everything here is counted from the logbook: "worked" means a contact is logged,
not that it has been confirmed by a card or by LoTW, which this program does not
know about.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from . import dxcc
from .geo import BANDS, band_for
from .prop import clean_grid

AWARD_BANDS = [name for name, *_ in BANDS[:11]]          # 160 m to 6 m: the columns of the table
US_ENTITIES = ("United States", "Alaska", "Hawaii")      # the three DXCC entities that make up the 50 states
US_STATES = frozenset("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
                      "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
REPEAT_S = 3600.0                                        # the same alert is not repeated within this time


@dataclass
class Tally:
    squares: set = field(default_factory=set)
    entities: set = field(default_factory=set)           # names of DXCC entities
    cq: set = field(default_factory=set)
    itu: set = field(default_factory=set)
    continents: set = field(default_factory=set)
    states: set = field(default_factory=set)             # US states, when a callbook or LoTW named one


class Worked:
    def __init__(self, countries: dxcc.Countries | None = None):
        self.countries = countries if countries is not None else dxcc.load()
        self.all = Tally()
        self.bands: dict[str, Tally] = {}
        self.contacts = 0

    def load(self, qsos) -> None:
        self.all, self.bands, self.contacts = Tally(), {}, 0
        for q in qsos:
            self.contacts += 1
            tallies = [self.all, self.bands.setdefault(band_for(q.freq), Tally())]
            square = clean_grid((q.grid or "")[:4])
            ent = self.countries.lookup(q.call)
            # what a callbook or a LoTW confirmation said about this very station beats the
            # country file's one zone for a whole country
            extra = getattr(q, "extra", None) or {}
            cq = int(extra["cqz"]) if extra.get("cqz", "").isdigit() else (ent.cq if ent else 0)
            itu = int(extra["ituz"]) if extra.get("ituz", "").isdigit() else (ent.itu if ent else 0)
            cont = extra.get("cont", "").upper() or (ent.continent if ent else "")
            state = extra.get("state", "").upper()
            in_usa = ent is not None and ent.counts_as in US_ENTITIES
            for t in tallies:
                if square:
                    t.squares.add(square)
                if ent is not None:
                    t.entities.add(ent.counts_as)
                if 1 <= cq <= 40:
                    t.cq.add(cq)
                if 1 <= itu <= 90:
                    t.itu.add(itu)
                if cont in dxcc.CONTINENTS:
                    t.continents.add(cont)
                if in_usa and state in US_STATES:
                    t.states.add(state)

    def table(self) -> list[tuple[str, int, list[int]]]:
        """Rows for the awards window: (what, total, count on each of AWARD_BANDS)."""
        rows = []
        for title, key in (("GRID SQUARES", "squares"), ("DXCC ENTITIES", "entities"), ("CQ ZONES /40", "cq"),
                           ("ITU ZONES", "itu"), ("CONTINENTS /6", "continents"), ("US STATES /50", "states")):
            per_band = [len(getattr(self.bands[b], key)) if b in self.bands else 0 for b in AWARD_BANDS]
            rows.append((title, len(getattr(self.all, key)), per_band))
        return rows

    def missing_continents(self) -> list[str]:
        # Antarctica has its own continent code but does not count for Worked All Continents
        return [c for c in ("AF", "AS", "EU", "NA", "OC", "SA") if c not in self.all.continents]

    def missing_cq_zones(self) -> list[int]:
        return [z for z in range(1, 41) if z not in self.all.cq]


@dataclass
class Alert:
    kind: str                # "watch" | "dxcc" | "grid"
    key: str
    text: str


class Alerts:
    """Decides which stations heard deserve the operator's attention."""

    def __init__(self, worked: Worked):
        self.worked = worked
        self.new_grid = False
        self.new_dxcc = False
        self.watch: list[str] = []
        self._told: dict[tuple[str, str], float] = {}

    def set_watch(self, text: str) -> str:
        """Take a watch list as typed ("3y0j, ja fn42") and return it tidied."""
        words = []
        for w in re.split(r"[\s,;]+", (text or "").upper()):
            if 1 < len(w) <= 12 and w.replace("/", "").isalnum() and w not in words:
                words.append(w)
        self.watch = words
        return " ".join(words)

    def watched(self, call: str, square: str) -> str:
        """The watch-list entry a station matches, or "". An entry is a whole callsign, the
        start of one (JA, 3Y0), a grid square (FN42) or a grid field (FN)."""
        for w in self.watch:
            if call == w or call.startswith(w) or square == w or (len(w) == 2 and square.startswith(w)
                                                                   and w[0] <= "R" and w[1] <= "R" and w.isalpha()):
                return w
        return ""

    def flags(self, spot) -> tuple[bool, bool, str]:
        """(new square, new country, watch-list match) for a station, whatever the switches say."""
        ent = self.worked.countries.lookup(spot.call)
        return (bool(spot.square) and spot.square not in self.worked.all.squares,
                ent is not None and ent.counts_as not in self.worked.all.entities,
                self.watched(spot.call, spot.square))

    def check(self, spot, now: float | None = None) -> list[Alert]:
        """Alerts due for a station just heard. Each is given once an hour at most."""
        now = time.time() if now is None else now
        new_square, new_country, match = self.flags(spot)
        band = band_for(spot.freq) or "?"
        where = f" in {spot.square}" if spot.square else ""
        found = []
        if match:
            found.append(Alert("watch", spot.call + band, f"WATCHED: {spot.call} on {band}{where} ({spot.snr:+03d})"))
        if self.new_dxcc and new_country:
            ent = self.worked.countries.lookup(spot.call)
            found.append(Alert("dxcc", ent.counts_as, f"NEW COUNTRY {ent.counts_as}: {spot.call} on {band} ({spot.snr:+03d})"))
        if self.new_grid and new_square:
            found.append(Alert("grid", spot.square, f"NEW GRID {spot.square}: {spot.call} on {band} ({spot.snr:+03d})"))
        due = []
        for a in found:
            if now - self._told.get((a.kind, a.key), -1e12) >= REPEAT_S:
                self._told[(a.kind, a.key)] = now
                due.append(a)
        if len(self._told) > 5000:
            self._told = {k: t for k, t in self._told.items() if now - t < REPEAT_S}
        return due


def summarise(alerts: list[Alert], limit: int = 3) -> str:
    """Several alerts that arrived together, as one line for the banner."""
    texts = [a.text for a in alerts]
    more = len(texts) - limit
    return "   ".join(texts[:limit]) + (f"   (+{more} more)" if more > 0 else "")
