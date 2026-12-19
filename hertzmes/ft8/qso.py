"""FT8/FT4 contact sequencing.

Standard exchange, as used by WSJT-X:

    CQ K1ABC FN42          (caller)
    K1ABC W9XYZ EN37       (answer with grid)
    W9XYZ K1ABC -11        (report)
    K1ABC W9XYZ R-09       (roger + report)
    W9XYZ K1ABC RR73       (confirm)
    K1ABC W9XYZ 73         (sign off)

Sequencer holds one contact's state, decides what to send next from what was
just heard, and reports when the contact is complete enough to log.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_REPORT = re.compile(r"^(R?)([+-]\d{2})$")
_GRID = re.compile(r"^[A-R]{2}\d{2}$")

IDLE, CALLING_CQ, ANSWERING, SEND_REPORT, SEND_ROGER, SEND_RR73, SEND_73, DONE = range(8)
STATE_NAMES = ["IDLE", "CALLING CQ", "CALLING", "REPORT", "ROGER", "RR73", "73", "DONE"]


@dataclass
class Parsed:
    to: str
    de: str
    extra: str

    @property
    def is_cq(self) -> bool:
        return self.to == "CQ" or self.to.startswith("CQ ")


def parse(text: str) -> Parsed | None:
    """Split a standard message into (to, from, extra). None for free text."""
    w = text.split()
    if len(w) >= 2 and w[0] == "CQ":
        if len(w) == 2:
            return Parsed("CQ", w[1], "")
        if len(w) == 3 and _GRID.match(w[2]):
            return Parsed("CQ", w[1], w[2])
        if len(w) == 3:                          # CQ DX K1ABC
            return Parsed("CQ " + w[1], w[2], "")
        if len(w) == 4:                          # CQ DX K1ABC FN42
            return Parsed("CQ " + w[1], w[2], w[3])
        return None
    if len(w) in (2, 3):
        return Parsed(w[0].strip("<>"), w[1].strip("<>"), w[2] if len(w) == 3 else "")
    return None


def base_call(call: str) -> str:
    """Callsign without /P, /R style suffixes, for matching."""
    parts = [p for p in call.strip("<>").split("/") if p]
    return max(parts, key=len) if parts else ""


@dataclass
class Completed:
    call: str
    grid: str
    sent: str
    rcvd: str


@dataclass
class Sequencer:
    mycall: str
    mygrid: str = ""
    state: int = IDLE
    dx_call: str = ""
    dx_grid: str = ""
    rpt_sent: str = ""
    rpt_rcvd: str = ""
    repeats: int = 0                      # times the current message has been sent
    max_repeats: int = 6
    completed: list = field(default_factory=list)
    _logged: bool = False

    # ---- operator actions ------------------------------------------------------
    def call_cq(self) -> None:
        self._reset(CALLING_CQ)

    def answer(self, dx_call: str, dx_grid: str = "", snr: int | None = None) -> None:
        """Start a contact with a station heard calling CQ (or anyone else)."""
        self._reset(ANSWERING)
        self.dx_call, self.dx_grid = dx_call, dx_grid
        if snr is not None:
            self.rpt_sent = _fmt(snr)

    def halt(self) -> None:
        self._reset(IDLE)

    def _reset(self, state: int) -> None:
        self.state, self.repeats, self._logged = state, 0, False
        self.dx_call = self.dx_grid = self.rpt_sent = self.rpt_rcvd = ""

    @property
    def active(self) -> bool:
        return self.state not in (IDLE, DONE)

    # ---- transmit side -------------------------------------------------------------
    def next_tx(self) -> str | None:
        """Text for the coming transmit period, or None to stay silent."""
        me, dx = self.mycall, self.dx_call
        grid4 = self.mygrid[:4].upper()
        if self.state == CALLING_CQ:
            return f"CQ {me} {grid4}".strip()
        if self.state == ANSWERING:
            return f"{dx} {me} {grid4}".strip()
        if self.state == SEND_REPORT:
            return f"{dx} {me} {self.rpt_sent}"
        if self.state == SEND_ROGER:
            return f"{dx} {me} R{self.rpt_sent}"
        if self.state == SEND_RR73:
            return f"{dx} {me} RR73"
        if self.state == SEND_73:
            return f"{dx} {me} 73"
        return None

    def sent(self) -> None:
        """Call after each transmission. Ends one-shot messages and gives up on a
        station that has stopped answering."""
        self.repeats += 1
        if self.state in (SEND_73, SEND_RR73):
            # RR73 and 73 close a contact and are sent once: the contact is in the log by then, and the
            # panel switches transmitting off (RR73 used to go out twice, with TX left on after the log).
            self._finish()
        elif self.state != CALLING_CQ and self.repeats >= self.max_repeats:
            self.state = IDLE

    # ---- receive side --------------------------------------------------------------
    def heard(self, text: str, snr: int) -> bool:
        """Feed one decoded message. Returns True if it advanced this contact."""
        p = parse(text)
        if p is None or p.is_cq or base_call(p.to) != base_call(self.mycall):
            return False
        de = p.de
        if self.state in (IDLE, DONE):
            return False
        if self.state != CALLING_CQ and base_call(de) != base_call(self.dx_call):
            return False                         # someone else calling us mid-contact
        before = (self.state, self.rpt_rcvd)
        m = _REPORT.match(p.extra)
        if self.state == CALLING_CQ:
            self.dx_call = de
            self.rpt_sent = _fmt(snr)
            if _GRID.match(p.extra):
                self.dx_grid, self.state = p.extra, SEND_REPORT
            elif m and not m.group(1):
                self.rpt_rcvd, self.state = m.group(2), SEND_ROGER
            else:
                self.dx_call = ""
                return False
        elif m and m.group(1):                   # R-09: they have our report
            self.rpt_rcvd = m.group(2)
            if not self.rpt_sent:
                self.rpt_sent = _fmt(snr)
            self.state = SEND_RR73
        elif m:                                  # -09: their report to us
            self.rpt_rcvd = m.group(2)
            if not self.rpt_sent:
                self.rpt_sent = _fmt(snr)
            self.state = SEND_ROGER
        elif p.extra in ("RRR", "RR73"):
            if self.state in (SEND_ROGER, SEND_73):
                self.state = SEND_73
                self._log()
        elif p.extra == "73":
            if self.state in (SEND_RR73, SEND_73, SEND_ROGER):
                self._finish()
        elif _GRID.match(p.extra) and self.state in (ANSWERING, SEND_REPORT):
            self.dx_grid = p.extra               # they are (still) calling us with a grid
            if not self.rpt_sent:
                self.rpt_sent = _fmt(snr)
            self.state = SEND_REPORT
        changed = (self.state, self.rpt_rcvd) != before
        if changed:
            self.repeats = 0
            if self.state == SEND_RR73:
                self._log()                      # both reports exchanged: contact is good
        return changed

    def _log(self) -> None:
        if not self._logged and self.dx_call and self.rpt_sent and self.rpt_rcvd:
            self._logged = True
            self.completed.append(Completed(self.dx_call, self.dx_grid, self.rpt_sent,
                                            self.rpt_rcvd))

    def _finish(self) -> None:
        self._log()
        self.state = DONE


def _fmt(snr: int) -> str:
    return f"{max(-30, min(32, int(snr))):+03d}"
