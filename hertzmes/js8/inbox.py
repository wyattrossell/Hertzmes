"""JS8 message store: messages sent to this station, and messages held for others.

Follows JS8Call's inbox conventions: a message addressed to me is UNREAD until it
has been looked at (then READ); a message another station asked me to hold
("MSG TO:") is STORE until its addressee has collected it (then DELIVERED).
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import config

UNREAD, READ, STORE, DELIVERED = "UNREAD", "READ", "STORE", "DELIVERED"
GROUP_KEEP_S = 48 * 3600.0       # mail held for a group is offered for two days (as JS8Call does)


def base_callsign(call: str) -> str:
    """K1ABC from K1ABC/P or VE3/K1ABC: the longest part that contains a digit."""
    parts = [p for p in call.upper().split("/") if any(ch.isdigit() for ch in p)]
    return max(parts, key=len) if parts else call.upper()


@dataclass
class Entry:
    id: int
    type: str
    to: str
    sender: str
    text: str
    path: str = ""           # relay path back to the sender, e.g. "W1AW>K1ABC"
    when: float = 0.0
    snr: int = 0
    freq: int = 0
    delivered_to: list = field(default_factory=list)     # mail held for a @GROUP: who has collected it


class Inbox:
    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "js8_inbox.json"
        data = config.load_json(self.path, None) or {}
        self.entries: list[Entry] = []
        for row in data.get("entries", []):
            try:
                self.entries.append(Entry(**row))
            except TypeError:
                pass                                      # written by a different version: skip it
        self._next = max([int(data.get("next", 1))] + [e.id + 1 for e in self.entries])

    def _save(self) -> None:
        config.save_json(self.path, {"next": self._next, "entries": [asdict(e) for e in self.entries]})

    def append(self, type_: str, to: str, sender: str, text: str, path: str = "", when: float | None = None,
               snr: int = 0, freq: int = 0) -> Entry:
        e = Entry(self._next, type_, to.upper(), sender.upper(), text, path,
                  time.time() if when is None else when, snr, freq)
        self._next += 1
        self.entries.append(e)
        self._save()
        return e

    def get(self, mid: int) -> Entry | None:
        return next((e for e in self.entries if e.id == mid), None)

    def set_type(self, mid: int, type_: str) -> bool:
        e = self.get(mid)
        if e is None:
            return False
        e.type = type_
        self._save()
        return True

    def delete(self, mid: int) -> None:
        self.entries = [e for e in self.entries if e.id != mid]
        self._save()

    def next_for(self, callsign: str) -> int:
        """Id of the oldest message being held for a station, or -1."""
        for want in (callsign.upper(), base_callsign(callsign)):
            for e in self.entries:
                if e.type == STORE and e.to == want and e.text.strip():
                    return e.id
        return -1

    def next_for_group(self, group: str, callsign: str, now: float | None = None) -> int:
        """Id of the oldest message held for a group that this station has not collected, or -1.
        A group message stays held: each station that collects it is noted instead."""
        now = time.time() if now is None else now
        who = {callsign.upper(), base_callsign(callsign)}
        for e in self.entries:
            if e.type == STORE and e.to == group.upper() and e.text.strip() \
                    and now - e.when < GROUP_KEEP_S and not who & set(e.delivered_to):
                return e.id
        return -1

    def mark_group_delivered(self, mid: int, callsign: str) -> bool:
        e = self.get(mid)
        if e is None:
            return False
        if callsign.upper() not in e.delivered_to:
            e.delivered_to.append(callsign.upper())
            self._save()
        return True

    def unread(self) -> list[Entry]:
        return [e for e in self.entries if e.type == UNREAD]

    def mark_all_read(self) -> None:
        changed = False
        for e in self.entries:
            if e.type == UNREAD:
                e.type, changed = READ, True
        if changed:
            self._save()
