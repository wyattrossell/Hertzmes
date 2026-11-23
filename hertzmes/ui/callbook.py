"""Callsign lookups for the screens: asked in the background, remembered, shown as a card.

The lookups go to HamQTH.com with the login from LOG > ACCOUNTS, so each one tells
HamQTH which callsign was looked up. They are made only when the operator does
something that asks for one (taps a station, opens the log window, presses LOOKUP).
"""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout

from .. import hamqth, prop
from ..geo import grid_to_latlon
from ..nicknames import MAX_LEN, NicknameError
from .widgets import FormDialog, button, label, touch_scroll

KEEP_FOUND_S = 24 * 3600.0
KEEP_MISSING_S = 3600.0


def base_of(call: str) -> str:
    return (call or "").strip().upper().strip("<>")


class Callbook(QObject):
    # callsign, hamqth.Station or None, and why not ("" when there is simply no entry)
    result = Signal(str, object, str)
    _finished = Signal(str, object, str)       # from the lookup thread to the GUI thread

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._cache: dict[str, tuple[float, object]] = {}
        self._asking: set[str] = set()
        self._finished.connect(self._on_finished)

    # ---- the account -----------------------------------------------------------------------
    def _account(self) -> dict:
        return self.ctx.logger.services().get("hamqth") or {}

    def available(self) -> bool:
        """True when a HamQTH login is saved and lookups have not been switched off."""
        cfg = self._account()
        return bool(cfg.get("callsign") and cfg.get("password")) and cfg.get("lookup", True) is not False

    def why_not(self) -> str:
        cfg = self._account()
        if not (cfg.get("callsign") and cfg.get("password")):
            return "Lookups need your HamQTH.com login: LOG > ACCOUNTS > HamQTH.com."
        return "Callsign lookups are switched off under LOG > ACCOUNTS > HamQTH.com."

    # ---- lookups -----------------------------------------------------------------------------
    def cached(self, call: str):
        """(known, station): known is False when nothing is remembered for this callsign."""
        hit = self._cache.get(base_of(call))
        if hit is None:
            return False, None
        when, station = hit
        if time.monotonic() - when > (KEEP_FOUND_S if station is not None else KEEP_MISSING_S):
            return False, None
        return True, station

    def request(self, call: str, fresh: bool = False) -> bool:
        """Look a callsign up; the answer arrives as `result`. False if no lookup can be made."""
        call = base_of(call)
        # only real callsigns are asked about (a monitoring station's made-up name is not one)
        if not call or not call.replace("/", "").isalnum() or not any(ch.isdigit() for ch in call) \
                or not self.available():
            return False
        known, station = self.cached(call)
        if known and not fresh:
            self.result.emit(call, station, "")
            return True
        if call in self._asking:
            return True
        self._asking.add(call)
        cfg = self._account()

        def work():
            station, problem = None, ""
            try:
                station = hamqth.client_for(cfg["callsign"], cfg["password"], cfg.get("url") or "").lookup(call)
            except hamqth.HamQthError as e:
                problem = str(e)
            except Exception as e:                   # a surprise must not leave the callsign "being asked" for ever
                problem = f"lookup failed: {e!r}"
            self._finished.emit(call, station, problem)

        threading.Thread(target=work, name="callbook", daemon=True).start()
        return True

    def _on_finished(self, call: str, station, problem: str) -> None:
        self._asking.discard(call)
        if not problem:
            self._cache[call] = (time.monotonic(), station)
            if len(self._cache) > 2000:
                self._cache.pop(next(iter(self._cache)))
        self.result.emit(call, station, problem)

    def summary(self, call: str) -> str:
        """What is already known about a callsign, as one line ("" if nothing yet)."""
        known, station = self.cached(call)
        if not known:
            return ""
        return station.summary() if station is not None else "not in the HamQTH callbook"

    def show(self, parent, call: str) -> None:
        """Open the card for a callsign, looking it up if that has not been done. Without a
        HamQTH login the card still opens: it is also where a nickname is given."""
        call = base_of(call)
        if not call:
            return
        StationCard(parent, self.ctx, call).exec()


# ---- nicknames ---------------------------------------------------------------------------
NICK_NOTE = ("Your own name for this station. It is shown beside the callsign and can be typed "
             "wherever a callsign is asked for. It stays on this computer: what is transmitted "
             "and logged is always the callsign. Leave it empty to remove the nickname.")


def ask_nickname(parent, ctx, call: str = "", suggestion: str = "") -> bool:
    """Ask for the nickname of a callsign (and for the callsign too when none is given).
    True if something was changed."""
    fixed = base_of(call)
    nick = ctx.nicknames.get(fixed) or suggestion
    typed = ""                                   # what was typed stays in the form when it is asked again
    while True:
        fields = [] if fixed else [("call", "CALLSIGN", typed, False)]
        fields.append(("nick", "NICKNAME", nick, False))
        v = FormDialog.ask(parent, f"NICKNAME FOR {fixed}" if fixed else "NEW NICKNAME", fields, "SAVE", NICK_NOTE)
        if v is None:
            return False
        typed = v.get("call", "").strip().upper()
        target, nick = fixed or typed, v["nick"]
        before = ctx.nicknames.get(target)
        try:
            ctx.nicknames.set(target, nick)
        except NicknameError as e:
            ctx.error(str(e))
            continue
        return ctx.nicknames.get(target) != before


class NicknamesDialog(QDialog):
    """Every nickname, to add, change and remove."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.list = QListWidget()
        self.list.setObjectName("decodes")
        touch_scroll(self.list)
        self.list.itemDoubleClicked.connect(lambda _i: self._edit())
        note = label("Nicknames are your own names for stations. They are shown beside the callsign and "
                     "can be typed wherever a callsign is asked for. They are never transmitted.", "note")
        note.setWordWrap(True)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("ADD", "primary", on_click=self._add))
        row.addWidget(button("CHANGE", on_click=self._edit))
        row.addWidget(button("REMOVE", "danger", on_click=self._remove))
        row.addWidget(button("CLOSE", on_click=self.accept))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("NICKNAMES", "title"))
        lay.addWidget(self.list, 1)
        lay.addWidget(note)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(520, win.width() - 60) if win else 520)
        self.setMinimumHeight(min(420, win.height() - 50) if win else 420)
        self._fill()

    def _fill(self, keep: str = "") -> None:
        self.list.clear()
        for call, nick in self.ctx.nicknames.items():
            item = QListWidgetItem(f"{nick:<{MAX_LEN}}  {call}")
            item.setData(Qt.UserRole, call)
            self.list.addItem(item)
            if call == keep:
                self.list.setCurrentItem(item)
        if not len(self.ctx.nicknames):
            item = QListWidgetItem("No nicknames yet. Tap ADD, or tap a station you hear and then NICKNAME.")
            item.setFlags(Qt.NoItemFlags)
            self.list.addItem(item)

    def _call(self) -> str:
        # the row the operator can see is selected, not the list's own idea of a current row
        picked = self.list.selectedItems()
        return (picked[0].data(Qt.UserRole) or "") if picked else ""

    def _add(self) -> None:
        if ask_nickname(self, self.ctx):
            self._fill()

    def _edit(self) -> None:
        call = self._call()
        if not call:
            self.ctx.error("Tap a nickname first.")
        elif ask_nickname(self, self.ctx, call):
            self._fill(call)

    def _remove(self) -> None:
        call = self._call()
        if not call:
            self.ctx.error("Tap a nickname first.")
            return
        self.ctx.nicknames.remove(call)
        self._fill()


def card_text(st: hamqth.Station, home: tuple[float, float] | None = None) -> str:
    """Everything worth reading about a station, as lines of text."""
    lines = []
    who = " / ".join(x for x in dict.fromkeys((st.nick, st.name)) if x)
    if who:
        lines.append(who)
    place = ", ".join(x for x in (st.qth, st.country) if x)
    if place:
        lines.append(place)
    zones = "  ".join(x for x in (f"CQ {st.cq}" if st.cq else "", f"ITU {st.itu}" if st.itu else "", st.continent,
                                  f"DXCC {st.dxcc}" if st.dxcc else "") if x)
    if zones:
        lines.append(zones)
    region = ", ".join(x for x in (st.state, st.county) if x)
    if region or st.iota:
        lines.append("  ".join(x for x in (region, f"IOTA {st.iota}" if st.iota else "") if x))
    if st.grid:
        where = f"Locator {st.grid}"
        if home:
            try:
                km, bearing = prop.distance_bearing(*home, *grid_to_latlon(st.grid[:6] if len(st.grid) >= 6 else st.grid[:4]))
                where += f"   {km:,.0f} km at {bearing:03.0f}°"
            except ValueError:
                pass
        lines.append(where)
    qsl = st.qsl_text()
    lines.append("QSL: " + (qsl if qsl else "nothing stated"))
    if st.licensed:
        lines.append(f"Licensed since {st.licensed}")
    if st.address:
        lines.append("Address: " + ", ".join(st.address))
    if st.web:
        lines.append(st.web)
    return "\n".join(lines)


class StationCard(QDialog):
    """The callbook entry of one station."""

    def __init__(self, parent, ctx, call: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx, self.call = ctx, call
        self.station = None                      # the callbook entry, once it has arrived
        self.title = label(ctx.nicknames.named(call), "title")
        self.body = label("Looking up...", "status")
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        credit = label(hamqth.CREDIT + ". The callbook is only as good as its entries: keep yours up to date "
                       "at hamqth.com.", "note")
        credit.setWordWrap(True)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("NICKNAME", on_click=self._nickname))
        row.addWidget(button("CLOSE", "primary", on_click=self.accept))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        lay.addWidget(credit)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(560, win.width() - 60) if win else 560)
        ctx.callbook.result.connect(self._result)
        if ctx.callbook.available():
            ctx.callbook.request(call)
        else:                                    # no lookups: say why, and what is known without one
            credit.hide()
            uses = ctx.lotw_text(call)
            self.body.setText(ctx.callbook.why_not() + (f"\n{uses[:1].upper()}{uses[1:]}." if uses else ""))

    def _nickname(self) -> None:
        # HamQTH's own nickname (or first name) for the station is offered as a start
        st = self.station
        suggestion = ((st.nick or st.first_name) if st is not None else "")[:MAX_LEN]
        if ask_nickname(self, self.ctx, self.call, suggestion):
            self.title.setText(self.ctx.nicknames.named(self.call))

    def _result(self, call: str, station, problem: str) -> None:
        if call != self.call:
            return
        try:
            self.station = None if problem else station
            if problem:
                self.body.setText(problem)
            elif station is None:
                self.body.setText(f"HamQTH has no entry for {call}.")
            else:
                home = None
                try:
                    home = grid_to_latlon(self.ctx.settings.get("grid"))
                except ValueError:
                    pass
                uses = self.ctx.lotw_text(call)         # from ARRL's own list, when it has been fetched
                self.body.setText(card_text(station, home) + (f"\n{uses[:1].upper()}{uses[1:]}" if uses else ""))
        except RuntimeError:                         # the card was closed while the answer was on its way
            pass
