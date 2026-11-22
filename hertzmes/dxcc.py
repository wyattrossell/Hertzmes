"""Which country a callsign belongs to.

The table is `cty.dat`, the country file kept by Jim Reisert AD1C
(https://www.country-files.com) and shipped with most amateur radio logging
programs, WSJT-X among them. It is read as it comes; nothing in it is edited.
A newer copy can simply replace the file.

Each entry gives a DXCC entity's name, CQ and ITU zones, continent, a reference
position and the callsign prefixes that belong to it. A callsign is matched by
its longest listed prefix; a few callsigns are listed whole.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

FILE = Path(__file__).with_name("cty.dat")
CONTINENTS = ("AF", "AN", "AS", "EU", "NA", "OC", "SA")
# The file also lists six areas that count separately only for the WAE awards (marked "*").
# For DXCC they belong to these entities.
WAE_PARENT = {"4U1V": "OE", "GM/s": "GM", "IG9": "I", "IT9": "I", "JW/b": "JW", "TA1": "TA"}
# Endings that say how a station is operating, not where
_PORTABLE = {"P", "M", "QRP", "A", "R", "B", "LH", "J", "AE", "AG", "KT"}
_AFLOAT = {"MM", "AM"}                    # at sea or in the air: no country at all
_ALIAS = re.compile(r"^(=?)([A-Z0-9/]+)((?:\([^)]*\)|\[[^\]]*\]|<[^>]*>|\{[^}]*\}|~[^~]*~)*)$")


@dataclass(frozen=True)
class Entity:
    name: str                # as the file names it, e.g. "Fed. Rep. of Germany"
    prefix: str              # the entity's main prefix, e.g. "DL"
    cq: int
    itu: int
    continent: str
    lat: float               # degrees, north positive
    lon: float               # degrees, EAST positive (the file itself counts west as positive)
    dxcc: str = ""           # name of the DXCC entity this counts as (differs only for the WAE areas)

    @property
    def counts_as(self) -> str:
        return self.dxcc or self.name


class Countries:
    def __init__(self, text: str = ""):
        self.entities: dict[str, Entity] = {}          # by main prefix
        self.version = ""
        self._exact: dict[str, Entity] = {}
        self._prefix: dict[str, Entity] = {}
        self._longest = 0
        if text:
            self._parse(text)

    def __len__(self) -> int:
        return len(self.entities)

    def _parse(self, text: str) -> None:
        for block in text.replace("\r", "").split(";"):
            head, _, aliases = block.strip().partition("\n")
            fields = [f.strip() for f in head.split(":")]
            if len(fields) < 8:
                continue
            try:
                main = fields[7].lstrip("*")
                ent = Entity(fields[0], main, int(fields[1]), int(fields[2]), fields[3],
                             float(fields[4]), -float(fields[5]))
            except ValueError:
                continue
            self.entities[main] = ent
            for token in aliases.replace("\n", "").split(","):
                m = _ALIAS.match(token.strip())
                if not m:
                    continue
                exact, call, mods = m.groups()
                if call.startswith("VER") and exact and call[3:].isdigit():
                    self.version = call[3:]              # the file's date, carried as a made-up callsign
                    continue
                e = ent
                for kind, value in re.findall(r"([(\[<{~])([^)\]>}~]*)", mods):
                    try:
                        if kind == "(":
                            e = replace(e, cq=int(value))
                        elif kind == "[":
                            e = replace(e, itu=int(value))
                        elif kind == "{":
                            e = replace(e, continent=value)
                        elif kind == "<":
                            lat, lon = value.split("/")
                            e = replace(e, lat=float(lat), lon=-float(lon))
                    except ValueError:
                        pass
                if exact:
                    self._exact[call] = e
                else:
                    self._prefix[call] = e
                    self._longest = max(self._longest, len(call))
        # the WAE areas count as their parent entity (their own position and zones are kept)
        for main, parent in WAE_PARENT.items():
            if main in self.entities and parent in self.entities:
                name = self.entities[parent].name
                self.entities[main] = replace(self.entities[main], dxcc=name)
                for table in (self._exact, self._prefix):
                    for key, e in table.items():
                        if e.prefix == main:
                            table[key] = replace(e, dxcc=name)

    def _by_prefix(self, text: str) -> Entity | None:
        for n in range(min(len(text), self._longest), 0, -1):
            e = self._prefix.get(text[:n])
            if e is not None:
                return e
        return None

    def lookup(self, call: str) -> Entity | None:
        """The entity a callsign belongs to, or None (unknown prefix, or a station at sea)."""
        call = (call or "").strip().upper().strip("<>")
        if not call:
            return None
        if call in self._exact:
            return self._exact[call]
        if "/" in call:
            parts = [p for p in call.split("/") if p]
            if parts and parts[-1] in _AFLOAT:
                return None
            kept = [p for i, p in enumerate(parts) if i == 0 or not (p in _PORTABLE or p.isdigit())]
            if len(kept) >= 2:
                # PJ4/K1ABC or K1ABC/VP9: the shorter piece says where the station is
                call = min(kept[:2], key=len)
                if call in self._exact:
                    return self._exact[call]
            elif kept:
                call = kept[0]
        return self._by_prefix(call)


_loaded: Countries | None = None


def load(path: Path | None = None) -> Countries:
    """The bundled table (read once). An unreadable file gives an empty table: every lookup is None."""
    global _loaded
    if path is None and _loaded is not None:
        return _loaded
    try:
        table = Countries((path or FILE).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        table = Countries()
    if path is None:
        _loaded = table
    return table
