"""Texts to and from a mobile telephone through the APRS text gateway.

The gateway is the APRS station `SMS`, run by NA7Q (aprs.wiki). Its how-to page
(https://aprs.wiki/howto/, read 2026-12-20) is where every format here comes from:

    to SMS:    @9876543210 No cell coverage. Get me on the radio!
    from SMS:  @9876543210 Did you forget your cellphone?
    the telephone writes to the gateway's number:  @WA7BF-3 Did you forget your cellphone?
    to SMS:    APRSM            (send me the texts I missed)

The number is ten digits in the United States and Canada with NO leading 1, eleven in
Australia, twelve in the United Kingdom. A telephone number has to be opted in at aprs.wiki
before the gateway carries anything to it. The gateway repeats a text up to three times until
it is acknowledged. The older gateway SMSGTE is gone: nothing here speaks to it.

No Qt, and nothing here sends anything: it only shapes and reads message text.
"""

from __future__ import annotations

import re

from . import ax25

GATEWAY = "SMS"
OPT_IN = "aprs.wiki"
MISSED = "APRSM"                # asks the gateway for the texts that came while this station was off the air
LENGTHS = (10, 11, 12)          # US / Canada, Australia, United Kingdom

# what a telephone keyboard writes that a packet should not carry
_PLAIN = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
          "…": "...", " ": " ", "\t": " ", "\r": " ", "\n": " "}


def is_gateway(call: str) -> bool:
    return (call or "").upper().strip() in (GATEWAY, GATEWAY + "-0")


def number(text: str) -> str:
    """A telephone number as the gateway wants it (digits alone, no leading 1 on a North American
    number). ValueError, in words for the operator, when it cannot be one."""
    raw = (text or "").strip()
    if re.search(r"[A-Za-z]", raw):
        raise ValueError("A telephone number has digits only.")
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] == "1" and not raw.startswith("+6"):
        digits = digits[1:]                      # 1 606 555 0123: the gateway wants it without the 1
    if len(digits) not in LENGTHS:
        raise ValueError(f"That is {len(digits)} digits. The gateway takes 10 (United States and Canada, "
                         "area code first, no 1 in front), 11 (Australia) or 12 (United Kingdom).")
    return digits


def pretty(digits: str) -> str:
    """606-555-0123 for a ten-digit number; any other as it is."""
    return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}" if len(digits) == 10 else digits


def plain(text: str) -> str:
    """The words as they can go in a packet: one line, plain quotes and dashes, no characters outside
    ASCII (they are left out), and none of the three an APRS message may not hold."""
    out = "".join(_PLAIN.get(ch, ch) for ch in (text or ""))
    out = "".join(ch for ch in out if " " <= ch <= "~" and ch not in "|~{")
    return re.sub(r" {2,}", " ", out).strip()


def room(digits: str) -> int:
    """How many letters of text fit in one message to that number."""
    return ax25.MESSAGE_MAX - len(digits) - 2


def compose(to: str, text: str) -> str:
    """The message to send to GATEWAY. ValueError, in words, if the number or the text will not do."""
    digits = number(to)
    words = plain(text)
    if not words:
        raise ValueError("There is nothing to send: write the text.")
    if len(words) > room(digits):
        raise ValueError(f"Too long by {len(words) - room(digits)}: {room(digits)} letters fit in one text. "
                         "Send it in two.")
    return f"@{digits} {words}"


def parse(text: str):
    """(telephone number, words) of a message that came from GATEWAY, or None when it is something
    else the gateway said (a refusal, a note)."""
    m = re.match(r"\s*@(\d{10,12})\s+(.*\S)\s*$", text or "", re.S)
    return (m.group(1), m.group(2)) if m else None


def lost_in(text: str) -> str:
    """The characters of a text that would be left out of the packet, each once."""
    kept = plain(text)
    gone = []
    for ch in (text or ""):
        if ch not in _PLAIN and ch not in kept and ch not in gone and not ch.isspace():
            gone.append(ch)
    return "".join(gone)


class Phones:
    """The operator's own names for telephone numbers, kept on this computer and never sent.

    Since the address book exists this is only a front for it (hertzmes/contacts.py): a name for a
    number is a contact with that telephone number, so there is ONE store. `store` is the settings;
    the book is the one in the settings' folder. The old setting `aprs_phones` is read once, to make
    the first contacts of a new book, and is not written any more."""

    KEY = "aprs_phones"

    def __init__(self, store):
        from . import contacts                  # here, not at the top: contacts reads this module's number()
        self.store = store
        self.book = contacts.for_settings(store)

    def all(self) -> dict:
        """{digits: name} of every contact that has a telephone number."""
        return {c.phone: c.name for c in self.book.all() if c.phone}

    def name(self, digits: str) -> str:
        c = self.book.by_phone(digits)
        return c.name if c else ""

    def named(self, digits: str) -> str:
        name = self.name(digits)
        return f"{name} ({pretty(digits)})" if name else pretty(digits)

    def find(self, text: str) -> str:
        """The number meant by what was typed: a number, or one of the names."""
        c = self.book.find(text)
        if c is not None:
            if not c.phone:
                raise ValueError(f"{c.name} is in the address book but has no telephone number.")
            return c.phone
        return number(text)

    def keep(self, digits: str, name: str) -> None:
        """Give a number a name. A contact already holding the number is renamed; else a contact of that
        name without a number gets it; else a new contact is made. An empty name takes the number away:
        a contact that was nothing but that name and number is removed, one with other details (a
        callsign, an e-mail address, notes, groups) stays, without the number."""
        from . import contacts

        name = " ".join((name or "").split())[:20]
        have = self.book.by_phone(digits)
        if not name:
            if have is not None:
                if have.only_name_and_number:
                    self.book.remove(have.id)
                else:
                    self.book.update(have.id, phone="")
            return
        try:
            if have is not None:
                self.book.update(have.id, name=name)
                return
            same = self.book.find(name)
            if same is not None and not same.phone:
                self.book.update(same.id, phone=digits)
            else:
                self.book.add(name, phone=digits)
        except contacts.ContactError as e:
            raise ValueError(str(e)) from None
