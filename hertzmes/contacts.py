"""The address book: the people the operator writes to, with a telephone number, an e-mail address and a
callsign for each, so none of it has to be remembered. A contact can be tagged into groups (FAMILY,
TAC GROUP, EMERGENCY ...), and a whole group can be chosen at once where a text or a message is written.

Kept in `contacts.json` in the data folder:
    {"version": 1, "groups": ["FAMILY", ...], "contacts": [{"id", "name", "callsign", "phone", "email",
                                                           "notes", "groups"}, ...]}
The list of groups is kept in the file on its own, so a group with nobody in it still exists.

Everything stays on this computer: nothing in this module sends anything. A telephone number is kept as
`aprs_sms.number()` gives it (digits alone), because that is the form the text gateway takes.

No Qt. `shared(directory)` gives every caller in one data folder the same book (and a test with another
folder its own); `for_settings(settings)` finds the folder from the settings object, so the pages and the
older `aprs_sms.Phones` front all meet the same one.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from . import aprs_sms, config

STARTER_GROUPS = ("FAMILY", "TAC GROUP", "EMERGENCY")      # the operator's own examples
GROUP_LEN = 20
NAME_LEN = 40
NOTES_LEN = 500
_EMAIL = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
_CALL = re.compile(r"^[A-Z0-9]+(?:[/-][A-Z0-9]+)*$")


class ContactError(ValueError):
    """Why a contact or group cannot be kept, in words for the operator."""


@dataclass
class Contact:
    id: str
    name: str
    callsign: str = ""
    phone: str = ""                    # digits alone ("" = none)
    email: str = ""
    notes: str = ""
    groups: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "callsign": self.callsign, "phone": self.phone,
                "email": self.email, "notes": self.notes, "groups": list(self.groups)}

    @property
    def only_name_and_number(self) -> bool:
        """True when nothing but the name and the telephone number is kept: taking the number away would
        leave nothing worth keeping."""
        return not (self.callsign or self.email or self.notes or self.groups)


def group_name(text: str) -> str:
    """A group's name as it is kept: capitals, single spaces. ContactError when it cannot be one."""
    name = " ".join((text or "").upper().split())
    if not name:
        raise ContactError("A group needs a name.")
    if len(name) > GROUP_LEN:
        raise ContactError(f"A group name can be {GROUP_LEN} letters at most.")
    if any(ch in name for ch in ";,"):
        raise ContactError("A group name cannot contain ; or ,")
    return name


def _clean(name="", callsign="", phone="", email="", notes="") -> dict:
    """The fields as they will be kept, or ContactError saying which one is wrong."""
    name = " ".join((name or "").split())
    if not name:
        raise ContactError("A contact needs a name.")
    if len(name) > NAME_LEN:
        raise ContactError(f"A name can be {NAME_LEN} letters at most.")
    callsign = (callsign or "").strip().upper()
    if callsign and (not _CALL.match(callsign) or len(callsign) > 12):
        raise ContactError(f"{callsign} does not look like a callsign (letters and digits, such as K1ABC or K1ABC-9).")
    digits = ""
    if (phone or "").strip():
        try:
            digits = aprs_sms.number(phone)
        except ValueError as e:
            raise ContactError(str(e)) from None
    email = (email or "").strip()
    if email and not _EMAIL.match(email):
        raise ContactError(f"{email} does not look like an e-mail address (name@example.org).")
    return {"name": name, "callsign": callsign, "phone": digits, "email": email,
            "notes": (notes or "").strip()[:NOTES_LEN]}


class Book:
    """The contacts and the groups. `path` None keeps the book in memory only (tests, a store with no folder)."""

    def __init__(self, path: Path | str | None = None, legacy: dict | None = None):
        self.path = Path(path) if path else None
        self.listeners: list = []                  # called with no arguments after every change
        self._contacts: dict[str, Contact] = {}
        self._groups: list[str] = []
        fresh = self.path is None or not self.path.exists()
        if not fresh:
            self._load()
        else:
            self._groups = list(STARTER_GROUPS)
            self._migrate(legacy)
            if self.path is not None:
                self._store()

    # ---- storage ---------------------------------------------------------------------------
    def _load(self) -> None:
        data = config.load_json(self.path, {})
        if not isinstance(data, dict):
            data = {}
        groups = data.get("groups")
        for g in groups if isinstance(groups, list) else []:
            try:
                g = group_name(str(g))
            except ContactError:
                continue
            if g not in self._groups:
                self._groups.append(g)
        for d in data.get("contacts") or []:
            if not isinstance(d, dict) or not str(d.get("id") or "").strip():
                continue
            try:
                f = _clean(str(d.get("name", "")), str(d.get("callsign", "")), str(d.get("phone", "")),
                           str(d.get("email", "")), str(d.get("notes", "")))
            except ContactError:
                continue                           # a hand-edited line that no longer fits: left out, not fatal
            mine = []
            for g in d.get("groups") or []:
                try:
                    g = group_name(str(g))
                except ContactError:
                    continue
                if g not in self._groups:
                    self._groups.append(g)
                if g not in mine:
                    mine.append(g)
            c = Contact(str(d["id"]), groups=mine, **f)
            self._contacts[c.id] = c

    def _migrate(self, legacy) -> None:
        """The names the text window used to keep for telephone numbers (setting `aprs_phones`) become contacts."""
        if not isinstance(legacy, dict):
            return
        for digits, name in legacy.items():
            try:
                f = _clean(str(name), phone=str(digits))
            except ContactError:
                continue
            if not self.by_phone(f["phone"]):
                c = Contact(self._new_id(), groups=[], **f)
                self._contacts[c.id] = c

    def _store(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        config.save_json(self.path, {"version": 1, "groups": list(self._groups),
                                     "contacts": [c.to_dict() for c in self.all()]})

    def _changed(self) -> None:
        self._store()
        for fn in list(self.listeners):
            fn()

    def _new_id(self) -> str:
        while True:
            i = secrets.token_hex(4)
            if i not in self._contacts:
                return i

    # ---- reading ---------------------------------------------------------------------------
    def all(self) -> list[Contact]:
        return sorted(self._contacts.values(), key=lambda c: (c.name.lower(), c.id))

    def __len__(self) -> int:
        return len(self._contacts)

    def get(self, cid: str) -> Contact | None:
        return self._contacts.get(cid)

    def by_phone(self, digits: str) -> Contact | None:
        digits = (digits or "").strip()
        return next((c for c in self.all() if digits and c.phone == digits), None)

    def find(self, text: str) -> Contact | None:
        """The contact whose name is exactly what was typed (capitals do not matter)."""
        want = " ".join((text or "").lower().split())
        return next((c for c in self.all() if want and c.name.lower() == want), None)

    def search(self, text: str) -> list[Contact]:
        """Contacts holding every word typed, in the name, callsign, number, address, notes or a group."""
        words = (text or "").lower().split()
        if not words:
            return self.all()
        out = []
        for c in self.all():
            hay = " ".join([c.name, c.callsign, c.phone, c.email, c.notes] + c.groups).lower()
            # a word that is only digits and dashes may match a number however it was typed (606-555 or 6065550)
            if all(w in hay or (re.fullmatch(r"[\d\-().+]+", w) and re.sub(r"\D", "", w) in c.phone) for w in words):
                out.append(c)
        return out

    def groups(self) -> list[str]:
        return list(self._groups)

    def members(self, group: str) -> list[Contact]:
        g = " ".join((group or "").upper().split())
        return [c for c in self.all() if g in c.groups]

    # ---- contacts --------------------------------------------------------------------------
    def _groups_of(self, groups) -> list[str]:
        out = []
        for g in groups or []:
            g = group_name(g)
            if g not in self._groups:                # tagging into a group that does not exist yet makes it
                self._groups.append(g)
            if g not in out:
                out.append(g)
        return out

    def _check_phone_free(self, digits: str, cid: str = "") -> None:
        other = self.by_phone(digits)
        if other is not None and other.id != cid:
            raise ContactError(f"{aprs_sms.pretty(digits)} already belongs to {other.name}.")

    def add(self, name: str, callsign: str = "", phone: str = "", email: str = "", notes: str = "",
            groups=()) -> Contact:
        f = _clean(name, callsign, phone, email, notes)
        self._check_phone_free(f["phone"])
        c = Contact(self._new_id(), groups=self._groups_of(groups), **f)
        self._contacts[c.id] = c
        self._changed()
        return c

    def update(self, cid: str, **changes) -> Contact:
        """Change fields of a contact (any of name, callsign, phone, email, notes, groups)."""
        c = self._contacts.get(cid)
        if c is None:
            raise ContactError("That contact is not in the address book any more.")
        merged = {k: changes.get(k, getattr(c, k)) for k in ("name", "callsign", "phone", "email", "notes")}
        f = _clean(**merged)
        self._check_phone_free(f["phone"], cid)
        groups = self._groups_of(changes["groups"]) if "groups" in changes else c.groups
        for k, v in f.items():
            setattr(c, k, v)
        c.groups = groups
        self._changed()
        return c

    def remove(self, cid: str) -> None:
        if self._contacts.pop(cid, None) is not None:
            self._changed()

    # ---- groups ----------------------------------------------------------------------------
    def add_group(self, name: str) -> str:
        g = group_name(name)
        if g in self._groups:
            raise ContactError(f"{g} is already a group.")
        self._groups.append(g)
        self._changed()
        return g

    def rename_group(self, old: str, new: str) -> str:
        old, new = group_name(old), group_name(new)
        if old not in self._groups:
            raise ContactError(f"{old} is not a group.")
        if new != old and new in self._groups:
            raise ContactError(f"{new} is already a group.")
        self._groups[self._groups.index(old)] = new
        for c in self._contacts.values():
            c.groups = [new if g == old else g for g in c.groups]
        self._changed()
        return new

    def remove_group(self, name: str) -> None:
        """The group goes; its members lose the tag and stay in the book."""
        g = group_name(name)
        if g in self._groups:
            self._groups.remove(g)
            for c in self._contacts.values():
                c.groups = [x for x in c.groups if x != g]
            self._changed()


# ---- one book for everyone in a data folder ---------------------------------------------------------
_shared: dict[str, Book] = {}


def shared(directory: Path | str | None = None, legacy: dict | None = None) -> Book:
    """The book of a data folder (the current one when none is named). The first time a folder has no
    book, the names kept earlier for telephone numbers (`legacy`, or `aprs_phones` in that folder's own
    settings file) become its first contacts."""
    folder = Path(directory) if directory else config.data_dir()
    key = str(folder.resolve())
    book = _shared.get(key)
    if book is None:
        path = folder / "contacts.json"
        if legacy is None and not path.exists():
            stored = config.load_json(folder / "settings.json", {})
            legacy = stored.get("aprs_phones") if isinstance(stored, dict) else None
        book = _shared[key] = Book(path, legacy)
    return book


def for_settings(store) -> Book:
    """The book that goes with a settings object: in the folder of its file. A store with no file (a
    plain dict, as tests use) gets a book in memory, made once for that object, from its own names."""
    path = getattr(store, "path", None)
    if path is not None:
        return shared(Path(path).parent, store.get(aprs_sms.Phones.KEY))
    book = getattr(store, "_contacts_book", None)
    if book is None:
        book = Book(None, store.get(aprs_sms.Phones.KEY))
        try:
            store._contacts_book = book
        except AttributeError:                      # a store that takes no attributes: the caller keeps the book
            pass
    return book
