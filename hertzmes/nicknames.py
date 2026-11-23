"""Nicknames: the operator's own names for stations, because a name is easier to remember
than a callsign.

A nickname belongs to one callsign and is known only to this program: it is shown beside
the callsign on the screens, and it can be typed wherever a callsign is asked for. It is
never transmitted; what goes on the air and into the log is always the callsign.

Kept in `nicknames.json` in the data folder as {"K1ABC": "Bob", ...}.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import config

MAX_LEN = 16
# what a callsign looks like (with an optional /P, /MM or prefix): a nickname must not, or
# typing it could mean either
_CALLSIGN = re.compile(r"^(?:[A-Z0-9]{1,4}/)?[A-Z]{0,2}[0-9]?[A-Z]{0,2}[0-9]+[A-Z]{1,4}(?:/[A-Z0-9]{1,4})?$")


class NicknameError(ValueError):
    """Why a nickname cannot be used, in words for the operator."""


def base_call(call: str) -> str:
    """K1ABC from K1ABC, <K1ABC>, K1ABC/P or VE3/K1ABC: the part that names the operator."""
    call = (call or "").strip().upper().strip("<>")
    if "/" not in call:
        return call
    parts = [p for p in call.split("/") if p]
    # the longest part that has a digit in it; a tie goes to the later one (VE3/K1ABC)
    best = ""
    for p in parts:
        if any(ch.isdigit() for ch in p) and len(p) >= len(best):
            best = p
    return best or call


def looks_like_callsign(text: str) -> bool:
    return bool(_CALLSIGN.match((text or "").strip().upper()))


def tidy(nick: str) -> str:
    return " ".join((nick or "").split())


class Nicknames:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else config.data_dir() / "nicknames.json"
        self._by_call: dict[str, str] = {}
        self._by_nick: dict[str, str] = {}       # nickname in lower case -> callsign
        self.listeners: list = []                # called with no arguments after every change
        self.load()

    # ---- storage ---------------------------------------------------------------------------
    def load(self) -> None:
        self._by_call, self._by_nick = {}, {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for call, nick in data.items():
            call, nick = base_call(str(call)), tidy(str(nick))[:MAX_LEN]
            if call and nick and nick.lower() not in self._by_nick:
                self._by_call[call] = nick
                self._by_nick[nick.lower()] = call

    def _store(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sorted(self._by_call.items())), indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # ---- reading ---------------------------------------------------------------------------
    def get(self, call: str) -> str:
        """The nickname of a callsign ("" if it has none). K1ABC/P is K1ABC."""
        return self._by_call.get(base_call(call), "")

    def named(self, call: str) -> str:
        """"K1ABC (Bob)", or just the callsign when it has no nickname."""
        nick = self.get(call)
        return f"{call} ({nick})" if nick else call

    def tag(self, call: str) -> str:
        """"  [Bob]" to put after a line that names the station, or ""."""
        nick = self.get(call)
        return f"  [{nick}]" if nick else ""

    def resolve(self, text: str) -> str:
        """What was typed where a callsign is expected: a nickname becomes its callsign,
        anything else comes back as it was."""
        return self._by_nick.get(tidy(text).lower(), text)

    def items(self) -> list[tuple[str, str]]:
        """(callsign, nickname), by nickname."""
        return sorted(self._by_call.items(), key=lambda kv: kv[1].lower())

    def __len__(self) -> int:
        return len(self._by_call)

    # ---- changing --------------------------------------------------------------------------
    def check(self, call: str, nick: str) -> tuple[str, str]:
        """The pair as it would be stored; NicknameError says why it cannot be."""
        call, nick = base_call(call), tidy(nick)
        if not call or not any(ch.isdigit() for ch in call) or not call.replace("/", "").isalnum():
            raise NicknameError("Enter the callsign the nickname is for.")
        if not nick:
            raise NicknameError("Enter a nickname.")
        if len(nick) > MAX_LEN:
            raise NicknameError(f"A nickname can be {MAX_LEN} characters at most.")
        if any(ch in nick for ch in ";,<>@[]()"):
            raise NicknameError("A nickname cannot contain ; , < > @ [ ] ( )")
        if looks_like_callsign(nick):
            raise NicknameError(f"{nick} looks like a callsign. Choose a name that cannot be mistaken for one.")
        other = self._by_nick.get(nick.lower())
        if other and other != call:
            raise NicknameError(f"{self._by_call[other]} is already the nickname of {other}.")
        return call, nick

    def set(self, call: str, nick: str) -> None:
        """Give a callsign a nickname; an empty nickname removes it."""
        if not tidy(nick):
            self.remove(call)
            return
        call, nick = self.check(call, nick)
        old = self._by_call.get(call)
        if old == nick:
            return
        if old:
            self._by_nick.pop(old.lower(), None)
        self._by_call[call] = nick
        self._by_nick[nick.lower()] = call
        self._changed()

    def remove(self, call: str) -> None:
        old = self._by_call.pop(base_call(call), None)
        if old:
            self._by_nick.pop(old.lower(), None)
            self._changed()

    def _changed(self) -> None:
        self._store()
        for fn in list(self.listeners):
            fn()
