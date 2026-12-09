"""CONTEST page: contests, and contacts from or to parks and summits (contest.py does the counting).

One row to type a contact into: the callsign, the reports and whatever the event's exchange is. The
radio's frequency and mode are taken as they are (typed here when no radio says). As the callsign is
typed the big line says DUPE, WORKED ON ANOTHER BAND or NEW; underneath, the session's contacts, the
score and the rate; at the bottom the messages on F1 to F8.

THE LOG RULE ON THIS PAGE: the row IS the check-and-save form, with everything on it, and pressing
LOG IT (or Enter) is the operator's confirmation. The contact then goes the way every confirmed
contact goes (`LogCoordinator._save`: the log, the uploads marked AUTO, the worked tables, the LOG
page), without a second window. A duplicate is not saved on the first press. Nothing is ever saved
without that press.

Messages are sent as Morse by the route of the DIGI > CW panel (`CwPanel._key`): the radio's own
keyer when it is in CW and has one this program can work, otherwise a tone through the sound card,
keyed through the rig manager so the TX watchdog applies. In a voice mode they are greyed: a voice
keyer is not built.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QListWidget, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import contest, secure, timesync
from ..geo import band_for
from ..logbook import LOG_MODES, log_mode_for
from ..lotw import mode_group
from ..rig import Mode
from .widgets import TouchCombo, button, confirm, field, label, touch_scroll

HOLDER = "contest"                               # this page's name among those that keep the sound running
SHOWN = 60                                       # contacts in the list (the newest)


def export_folder() -> Path:
    """Where the files go: the same folder as the LOG page's EXPORT."""
    return Path.home() / "Documents" / "Hertzmes"


def store(ctx) -> contest.Store:
    """The sessions, made at first use and kept for the run of the program."""
    if getattr(ctx, "contests", None) is None:
        ctx.contests = contest.Store()
    return ctx.contests


def _upper(edit: QLineEdit) -> QLineEdit:
    """Capitals as it is typed (callsigns and exchanges are)."""
    def fix(text: str) -> None:
        if text != text.upper():
            at = edit.cursorPosition()
            edit.setText(text.upper())
            edit.setCursorPosition(at)
    edit.textEdited.connect(fix)
    return edit


def _cell(caption: str, widget: QWidget) -> QWidget:
    """A box under its caption, as one thing that can be hidden or taken away."""
    w = QWidget()
    lay = field(caption, widget)
    lay.setContentsMargins(0, 0, 0, 0)
    w.setLayout(lay)
    return w


def _quiet(lb, wrap: bool = False):
    """A line of words that never makes the page wider than the screen."""
    lb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    lb.setWordWrap(wrap)
    return lb


# ==========================================================================================================
class ContestPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.store = store(ctx)
        self._st: contest.Station | None = None
        self._qsos: list = []
        self._tally = contest.Tally()
        self._known: set = set()                 # the ids in the log when it was last read
        self._armed = None                       # the duplicate LOG IT has been pressed for once
        self._auto: dict = {}                    # what was put in a box from the callsign alone
        self._guess_for = ""
        self._built = None                       # the event the exchange boxes were made for
        self._last_rig_mode = None
        self._band = ""
        self._sound_on = False
        self._saving = False
        self._state = ""
        self._cells: list = []
        self.boxes: dict[str, QLineEdit] = {}

        # ---- the entry row: this is the whole form -------------------------------------------------
        self.call = _upper(QLineEdit())
        self.call.setMaxLength(14)
        self.sent = _upper(QLineEdit())
        self.rcvd = _upper(QLineEdit())
        for w in (self.sent, self.rcvd):
            w.setMaxLength(4)
            w.setFixedWidth(58)
        self.sent_cell, self.rcvd_cell = _cell("SENT", self.sent), _cell("RCVD", self.rcvd)
        self.exch_lay = QHBoxLayout()
        self.exch_lay.setContentsMargins(0, 0, 0, 0)
        self.exch_lay.setSpacing(6)
        self.log_btn = button("LOG IT", "primary", on_click=self.log_it)
        self.log_btn.setFixedWidth(96)
        self.wipe_btn = button("WIPE", on_click=self.wipe)
        self.wipe_btn.setFixedWidth(70)
        entry = QHBoxLayout()
        entry.setSpacing(6)
        entry.addLayout(field("CALLSIGN", self.call), 1)
        entry.addWidget(self.sent_cell)
        entry.addWidget(self.rcvd_cell)
        entry.addLayout(self.exch_lay)
        entry.addWidget(self.log_btn, 0, Qt.AlignBottom)
        entry.addWidget(self.wipe_btn, 0, Qt.AlignBottom)

        # ---- the big line ------------------------------------------------------------------------
        self.verdict = _quiet(label(""))
        self.verdict.setFixedHeight(36)

        # ---- where the radio is, and what goes out ---------------------------------------------------
        self.mhz = QLineEdit()
        self.mhz.setFixedWidth(104)
        self.mhz.setPlaceholderText("MHz")
        self.band_lbl = label("", "value")
        self.band_lbl.setFixedWidth(64)
        self.mode = TouchCombo(LOG_MODES)
        self.mode.setFixedWidth(96)
        self.send_lbl = _quiet(label("", "value"))
        for w in (self.band_lbl, self.send_lbl):
            w.setFixedHeight(44)
        radio = QHBoxLayout()
        radio.setSpacing(6)
        radio.addLayout(field("FREQUENCY MHz", self.mhz))
        radio.addLayout(field("BAND", self.band_lbl))
        radio.addLayout(field("MODE", self.mode))
        radio.addLayout(field("YOU SEND", self.send_lbl), 1)

        # ---- the session's contacts, score and rate ---------------------------------------------------
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["UTC", "CALL", "BAND", "MODE", "SENT", "RCVD", "COUNTS"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(6, QHeaderView.Stretch)
        touch_scroll(self.table)
        self.score = _quiet(label("", "value"))
        self.score2 = _quiet(label("", "status"), wrap=True)
        self.rate = _quiet(label("", "status"), wrap=True)
        self.progress = _quiet(label("", "status"), wrap=True)
        self.event_btn = button("EVENT", on_click=self.events)
        self.export_btn = button("EXPORT", on_click=self.export)
        side = QVBoxLayout()
        side.setSpacing(4)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(label("SCORE", "caption"))
        side.addWidget(self.score)
        side.addWidget(self.score2)
        side.addWidget(self.rate)
        side.addWidget(self.progress)
        side.addStretch(1)
        pair = QHBoxLayout()
        pair.setSpacing(6)
        pair.addWidget(self.event_btn)
        pair.addWidget(self.export_btn)
        side.addLayout(pair)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(196)
        mid = QHBoxLayout()
        mid.setSpacing(8)
        mid.addWidget(self.table, 1)
        mid.addWidget(sw)

        # ---- the messages -------------------------------------------------------------------------------
        self.msg_btns = []
        msgs = QHBoxLayout()
        msgs.setSpacing(4)
        for n in range(8):
            b = button(f"F{n + 1}", "seg", on_click=lambda _=False, n=n: self.send_message(n))
            b.setFixedHeight(46)
            b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            msgs.addWidget(b, 1)
            self.msg_btns.append(b)
        self.note = _quiet(label("", "note"))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(entry)
        lay.addWidget(self.verdict)
        lay.addLayout(radio)
        lay.addLayout(mid, 1)
        lay.addLayout(msgs)
        lay.addWidget(self.note)

        for w in (self.call, self.sent, self.rcvd, self.mhz):
            w.returnPressed.connect(self.log_it)
        for w in (self.call, self.sent, self.rcvd):
            w.installEventFilter(self)
        self.call.textChanged.connect(self._typed)
        self.mhz.textChanged.connect(self._freq_typed)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.timer = QTimer(self)                # the rate, and the UTC day turning over
        self.timer.timeout.connect(self._show_score)
        ctx.rig.stateChanged.connect(self._rig_state)
        ctx.rig.connectionChanged.connect(lambda *_: (self._rig_state(ctx.rig.state),
                                                      QTimer.singleShot(0, self._sync_sound)))
        ctx.audio.txChanged.connect(lambda *_: self._message_state())
        ctx.logger.changed.connect(self._log_changed)
        ctx.settingsChanged.connect(self._setting)
        self._rst_default()
        self._rig_state(ctx.rig.state)
        self._reload()

    # ---- what is running -------------------------------------------------------------------------
    def session(self) -> contest.Session | None:
        return self.store.current()

    def station(self) -> contest.Station:
        me = (self.ctx.settings.get("callsign") or "").upper()
        if self._st is None or self._st.call != me:
            self._st = contest.Station(me, self.ctx.worked.countries)
        return self._st

    def contacts(self, session: contest.Session) -> list:
        """A session's contacts, from the log."""
        found = (self.ctx.log.get(i) for i in session.ids)
        return [q for q in found if q is not None]

    def _setting(self, key: str) -> None:
        if key == "theme":
            self._say(self.verdict.text(), self._state)
        elif key == "callsign":
            self._reload()

    def _log_changed(self) -> None:
        if not self._saving:
            self._reload()

    def _reload(self) -> None:
        """Read the session's contacts again (they may have been corrected or deleted on the LOG page)."""
        by_id = {q.id: q for q in self.ctx.log.entries()}
        self._known = set(by_id)
        gone = False
        for s in self.store.sessions:            # a deleted entry's number can be given to a later contact
            kept = [i for i in s.ids if i in by_id]
            if len(kept) != len(s.ids):
                s.ids, gone = kept, True
        if gone:
            self.store.save()
        s = self.session()
        self._qsos = [by_id[i] for i in s.ids] if s else []
        self._tally = contest.tally(s.kind, self._qsos, self.station()) if s else contest.Tally()
        self._show_session()

    def _show_session(self) -> None:
        s = self.session()
        ev = s.kind if s else None
        if self._built != (ev.key if ev else ""):
            self._build_boxes(ev)
        self.sent_cell.setVisible(bool(ev is None or ev.rst))
        self.rcvd_cell.setVisible(bool(ev is None or ev.rst))
        rows = list(reversed(self._tally.rows))[:SHOWN]
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            q = row.qso
            x = q.extra or {}
            sent = " ".join(v for v in (q.rst_sent, x.get("stx", "").zfill(3) if x.get("stx") else x.get("stx_string", "")) if v)
            counts = "DUPE" if row.dupe else " ".join(
                v for v in (f"{row.points} PT{'' if row.points == 1 else 'S'}" if ev.cabrillo else "",
                            ("NEW: " + ", ".join(row.new)) if row.new else "") if v)
            for c, v in enumerate((time.strftime("%H:%M", time.gmtime(q.ts)), q.call, contest.band(q), q.mode, sent,
                                   " ".join(v for v in (q.rst_rcvd, ev.rcvd_text(q)) if v), counts)):
                self.table.setItem(r, c, QTableWidgetItem(v))
        messages = self.store.messages(ev.key) if ev else []
        for n, b in enumerate(self.msg_btns):
            b.setText(f"F{n + 1}\n{messages[n][0]}" if ev else f"F{n + 1}")
            b.setToolTip(messages[n][1] if ev else "")
        self.export_btn.setEnabled(bool(self.store.sessions))
        self._show_send()
        self._show_score()
        self._message_state()
        self._guess_for = ""
        self._typed()

    def _build_boxes(self, ev) -> None:
        for cell in self._cells:
            cell.hide()                          # gone from the screen now, not when Qt gets round to it
            self.exch_lay.removeWidget(cell)
            cell.deleteLater()
        self._cells, self.boxes, self._auto = [], {}, {}
        for b in (ev.theirs if ev else ()):
            e = _upper(QLineEdit())
            e.setMaxLength(b.length)
            e.setFixedWidth(b.width)
            e.textChanged.connect(self._typed)
            e.returnPressed.connect(self.log_it)
            e.installEventFilter(self)
            cell = _cell(b.caption, e)
            self.exch_lay.addWidget(cell)
            self._cells.append(cell)
            self.boxes[b.key] = e
        self._built = ev.key if ev else ""

    def _show_send(self) -> None:
        s = self.session()
        self.send_lbl.setText(s.kind.sent(s.mine, self.sent.text().strip(), s.serial) if s else "")

    def _show_score(self) -> None:
        s = self.session()
        if s is None:
            for w in (self.score, self.score2, self.rate, self.progress):
                w.setText("")
            return
        t, now = self._tally, timesync.now()
        self.score.setText(str(t.total if s.kind.cabrillo else t.contacts))
        self.score2.setText(t.line(s.kind) + (f"  ({t.dupes} DUPE{'' if t.dupes == 1 else 'S'})" if t.dupes else ""))
        ten, hour = contest.rate(self._qsos, now)
        self.rate.setText(f"RATE  10 MIN: {ten}   60 MIN: {hour}")
        self.progress.setText(s.kind.progress(t.rows, now))

    # ---- the radio ---------------------------------------------------------------------------------
    def _rig_state(self, st) -> None:
        rig = self.ctx.rig
        mode = st.mode.value if st.mode else None
        if mode != self._last_rig_mode:
            self._last_rig_mode = mode
            m = log_mode_for(mode)               # a data mode says nothing: the operator's choice stands
            if m:
                self.mode.select_data(m)
            self._message_state()
            QTimer.singleShot(0, self._sync_sound)
        live = bool(rig.connected and st.freq)
        if live:
            text = f"{st.freq / 1e6:.5f}"
            if self.mhz.text() != text and (rig.cat or not self.mhz.hasFocus()):
                self.mhz.setText(text)
        self.mhz.setReadOnly(bool(live and rig.cat))     # a radio tuned by hand: the box is the operator's note
        if bool(st.ptt) != getattr(self, "_ptt", False):
            self._ptt = bool(st.ptt)
            self._message_state()

    def freq(self) -> int:
        """Where the contact is being made, in Hz (0: not known)."""
        try:
            hz = int(round(float(self.mhz.text().strip().replace(",", ".")) * 1e6))
        except ValueError:
            return 0
        return hz if 100_000 <= hz <= 250_000_000_000 else 0

    def _freq_typed(self, *_) -> None:
        b = band_for(self.freq())
        self.band_lbl.setText(b)
        if b != self._band:                      # only a change of band changes what counts as a duplicate
            self._band = b
            self._typed()

    def _rst_default(self) -> None:
        rst = "59" if mode_group(self.mode.currentData()) == "PHONE" else "599"
        for w in (self.sent, self.rcvd):
            w.setText(rst)

    def _mode_changed(self, *_) -> None:
        self._rst_default()
        self._show_send()
        self._message_state()
        QTimer.singleShot(0, self._sync_sound)
        self._typed()

    # ---- the sound, for Morse that goes out as a tone ---------------------------------------------------
    def _by_keyer(self) -> bool:
        rig = self.ctx.rig
        return bool(rig.connected and rig.keys_cw and rig.state.mode in (Mode.CW, Mode.CWR))

    def _sync_sound(self) -> None:
        """While this page shows with CW chosen and the radio cannot key the Morse itself, the radio's
        sound runs: the messages go out as a tone through it. Otherwise this page leaves it alone."""
        ctx, rig = self.ctx, self.ctx.rig
        p = rig.preset if rig.connected else None
        want = self.isVisible() and p is not None and not rig.receive_only and self.session() is not None \
            and self.mode.currentData() == "CW" and not self._by_keyer() \
            and (p.model.protocol == "sim" or bool(p.audio_out))
        if want and (not self._sound_on or not ctx.audio.running):
            ctx.hold_audio(HOLDER)
            if not ctx.audio.running:
                ctx.audio.scene = None
                ctx.audio.start(p.rx_in, p.audio_out, sim=p.model.protocol == "sim")
        elif not want and self._sound_on:
            ctx.release_audio(HOLDER)
        self._sound_on = bool(want)
        self._message_state()

    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(10_000)
        self._show_score()
        QTimer.singleShot(0, self._sync_sound)   # after the page being left has let go of the sound
        if not self.ctx.settings.get("osk"):     # with the on-screen keyboard on, a tap in the box brings it up
            self.call.setFocus()

    def hideEvent(self, e):
        self.timer.stop()
        QTimer.singleShot(0, self._sync_sound)
        super().hideEvent(e)

    # ---- the big line ---------------------------------------------------------------------------------
    def _say(self, text: str, state: str = "") -> None:
        c = self.ctx.colors
        colour = {"dupe": c["text"], "problem": c["tx"], "new": c["ok"], "logged": c["ok"],
                  "other": c["accent"]}.get(state, c["dim"])
        back, edge = (c["txbg"], c["tx"]) if state == "dupe" else (c["panel"], c["line"])
        self.verdict.setStyleSheet(f"font-size: {19 if len(text) <= 52 else 15}px; font-weight: 700; color: {colour}; "
                                   f"background: {back}; border: 1px solid {edge}; border-radius: 3px; padding: 0 8px;")
        self.verdict.setText(text)
        self._state = state

    def _problem(self, text: str, box: QLineEdit | None = None) -> None:
        self._say(text, "problem")
        if box is not None:
            box.setFocus()
            box.selectAll()

    def _given(self, ev) -> dict:
        """What is in the exchange boxes so far, as far as it makes sense."""
        out = {}
        for b in ev.theirs:
            try:
                out[b.key] = b.clean(self.boxes[b.key].text())
            except contest.Problem:
                out[b.key] = ""
        return out

    def _typed(self, *_) -> None:
        """Something about the contact in hand changed: say what it would be."""
        self._armed = None
        s = self.session()
        if s is None:
            self._say("NO EVENT RUNNING: TAP EVENT TO START ONE")
            return
        ev = s.kind
        call = self.call.text().strip().upper()
        if call != self._guess_for:              # what the callsign alone says (a zone), unless typed over
            self._guess_for = call
            guess = ev.guess(call, self.station()) if len(call) >= 3 else {}
            for key, e in self.boxes.items():
                now = e.text().strip()
                if not now or now == self._auto.get(key):
                    self._auto[key] = guess.get(key, "")
                    if now != self._auto[key]:
                        e.blockSignals(True)
                        e.setText(self._auto[key])
                        e.blockSignals(False)
        if len(call) < 3:
            self._say(s.title())
            return
        q = contest.make_qso(s, call, self.freq() or 1, self.mode.currentData(), "", "", self._given(ev), timesync.now())
        v = contest.check(ev, self._tally, q, self.station())
        self._say(v.text, v.state)

    # ---- the keyboard -----------------------------------------------------------------------------------
    def _chain(self) -> list:
        """The boxes Tab and the space bar go round: the callsign, the report received where real
        reports are given (parks and summits), then the exchange."""
        s = self.session()
        boxes = [self.call]
        if s is not None and s.kind.rst and not s.kind.cabrillo:
            boxes.append(self.rcvd)
        return boxes + list(self.boxes.values())

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Space, Qt.Key_Tab, Qt.Key_Backtab):
            chain = self._chain()
            if obj in chain:
                step = -1 if event.key() == Qt.Key_Backtab else 1
                nxt = chain[(chain.index(obj) + step) % len(chain)]
                nxt.setFocus()
                nxt.selectAll()
                return True
            if event.key() == Qt.Key_Space:      # a report has no space in it either
                self.call.setFocus()
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, e):
        key = e.key()
        if Qt.Key_F1 <= key <= Qt.Key_F8:
            self.send_message(key - Qt.Key_F1)
        elif key == Qt.Key_Escape:
            if self._sending():
                self.stop_sending()
            else:
                self.wipe()
        else:
            super().keyPressEvent(e)

    # ---- LOG IT and WIPE ----------------------------------------------------------------------------------
    def wipe(self) -> None:
        """Empty the row for the next contact."""
        self._auto, self._guess_for = {}, ""
        for e in self.boxes.values():
            e.blockSignals(True)
            e.clear()
            e.blockSignals(False)
        self._rst_default()
        self.call.clear()
        self._typed()
        self.call.setFocus()

    def log_it(self) -> None:
        """The operator's confirmation: the contact as it stands in the row goes into the log."""
        s = self.session()
        if s is None:
            self._problem("NO EVENT RUNNING: TAP EVENT TO START ONE")
            return
        ev = s.kind
        call = self.call.text().strip().upper()
        if not contest.plausible_call(call):
            self._problem(f"{call} DOES NOT LOOK LIKE A CALLSIGN" if call else "TYPE THE OTHER STATION'S CALLSIGN FIRST",
                          self.call)
            return
        hz = self.freq()
        if not hz:
            self._problem("NO FREQUENCY: CONNECT THE RADIO, OR TYPE THE MHz", None if self.mhz.isReadOnly() else self.mhz)
            return
        try:
            theirs = contest.clean_theirs(ev, {k: e.text() for k, e in self.boxes.items()})
        except contest.Problem as e:
            self._problem(str(e), self.boxes.get(e.box))
            return
        q = contest.make_qso(s, call, hz, self.mode.currentData(), self.sent.text().strip(), self.rcvd.text().strip(),
                             theirs, timesync.now())
        key = ev.dupe_key(q)
        if key in self._tally.seen and self._armed != key:
            self._say(f"DUPE: PRESS LOG IT AGAIN TO SAVE {call} ANYWAY", "dupe")
            self._armed = key                    # only for the contact exactly as it stands
            return
        nr = s.serial
        self._saving = True
        try:
            self.ctx.logger._save(q)             # the way every confirmed contact goes: log, uploads, LOG page
        finally:
            self._saving = False
        new = [x.id for x in self.ctx.log.entries(since=q.ts)
               if x.id not in self._known and x.call == q.call and x.ts == q.ts]
        if not new:                              # refused (the logger has said why)
            self._reload()
            return
        self.store.logged(s, max(new))
        win = self.window()                      # the row says it: the banner would lie over the message buttons
        if getattr(win, "banner", None) is not None and win.banner_text.text() == f"Logged {q.call}.":
            win.banner.hide()
        self.wipe()
        self._reload()
        row = next((r for r in self._tally.rows if r.qso.id == max(new)), None)
        marks = ("   NEW: " + ", ".join(row.new)) if row and row.new else ""
        self._say(f"LOGGED {call}" + (f"  NR {nr:03d}" if ev.serial else "") + marks, "logged")

    # ---- the messages on F1 to F8 --------------------------------------------------------------------------
    def _digi(self):
        return getattr(self.window(), "digi_page", None)

    def _sending(self) -> bool:
        digi = self._digi()
        return bool(self.ctx.audio.tx_active or (digi is not None and digi.tx_pending) or
                    (self.ctx.rig.connected and self.ctx.rig.state.ptt))

    def cannot_send(self) -> str:
        """"" when a message can go out, otherwise why not, in words for the operator."""
        rig = self.ctx.rig
        if self.session() is None:
            return "The message buttons belong to an event: tap EVENT to start one."
        if not rig.connected:
            return "F1 to F8 send Morse through the radio: connect it on the RIG page."
        if rig.receive_only:
            return "This is a receiver: nothing can be sent with it."
        mode = self.mode.currentData()
        if mode_group(mode) == "PHONE":
            return f"F1 to F8 are greyed: they send Morse, and this is a voice mode ({mode}). There is no voice keyer."
        if mode != "CW":
            return f"F1 to F8 are greyed: they send Morse only, and the mode is {mode}."
        return ""

    def _message_state(self) -> None:
        why = self.cannot_send()
        busy = self._sending()
        for b in self.msg_btns:
            b.setEnabled(not why and not busy)
        if why:
            self.note.setText(why)
            return
        digi = self._digi()
        wpm = int(digi.cw.speed.currentData()) if digi is not None else int(self.ctx.settings.get("cw_wpm") or 20)
        rig = self.ctx.rig
        if self._by_keyer():
            how = "by the radio's own keyer"
        elif rig.state.mode in (Mode.CW, Mode.CWR) and rig.preset is not None and rig.preset.model.protocol != "sim":
            how = ("as a tone through the sound card, which most radios do not send while in CW: put the radio in "
                   "USB and choose CW in the MODE box here")
        else:
            how = "as a tone through the sound card"
        self.note.setText(f"F1 to F8 (keys or buttons) send Morse {how}, {wpm} WPM (the speed is set on DIGI > CW). "
                          "ESC stops it.")

    def send_message(self, n: int) -> bool:
        """Send the message on button n (0 to 7), filled in, as Morse."""
        why = self.cannot_send()
        if why:
            self.ctx.error(why)
            return False
        s, digi = self.session(), self._digi()
        if digi is None:
            return False
        me = (self.ctx.settings.get("callsign") or "").upper()
        if not me:
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return False
        template = self.store.messages(s.event)[n][1]
        call = self.call.text().strip().upper()
        if "CALL" in contest.needs(template) and not call:
            self.ctx.error("That message names the other station: type its callsign first.")
            return False
        ev = s.kind
        text = contest.fill(template, me, call, self.sent.text().strip() or "599", s.serial, ev.exch(s.mine, s.serial),
                            ev.park(s.mine))
        if not text:
            self.ctx.error(f"F{n + 1} is empty: EVENT > MESSAGES gives it words.")
            return False
        try:
            payload = self.ctx.protect_text(text)        # whatever is armed on the SECURE page applies here too
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return False
        if not self._by_keyer() and not self.ctx.audio.running:
            self._sync_sound()
        if not digi.cw._key(payload.upper()):            # the DIGI > CW panel's own way of sending
            return False
        self.last_sent = text
        self._message_state()
        return True

    def stop_sending(self) -> None:
        digi = self._digi()
        if digi is not None:
            digi.stop_tx()
        if self.ctx.rig.connected and self.ctx.rig.keys_cw:
            self.ctx.rig.stop_tx()               # Morse being keyed by the radio itself stops too

    # ---- EVENT and EXPORT -----------------------------------------------------------------------------------
    def events(self) -> None:
        EventDialog(self.window(), self).exec()
        self._reload()
        QTimer.singleShot(0, self._sync_sound)
        if not self.ctx.settings.get("osk"):
            self.call.setFocus()

    def export(self, session: contest.Session | None = None) -> None:
        s = session or self.session() or max(self.store.sessions, key=lambda x: x.ended or x.started, default=None)
        if s is None:
            self.ctx.error("There is no event to export yet: tap EVENT to start one.")
            return
        ContestExport(self.window(), self.ctx, s, self.contacts(s), self.station()).exec()


# ==========================================================================================================
class _Dialog(QDialog):
    def __init__(self, parent, title: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 14, 16, 14)
        self.lay.setSpacing(8)
        self.title = label(title, "title")
        self.lay.addWidget(self.title)
        host = parent.window()
        self.setMinimumWidth(min(720, host.width() - 40))
        self.setMaximumSize(host.width(), host.height())


class EventDialog(_Dialog):
    """The sessions: start one, take one up again, change this station's exchange, end, export."""

    def __init__(self, parent, page: ContestPage):
        super().__init__(parent, "EVENTS")
        self.page, self.ctx, self.store = page, page.ctx, page.store
        self.list = QListWidget()
        self.list.setMinimumHeight(150)
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(lambda _: self._show())
        self.about = _quiet(label("", "note"), wrap=True)
        self.about.setMinimumHeight(32)
        self.new_btn = button("NEW EVENT", "primary", on_click=self._new)
        self.use_btn = button("USE THIS ONE", on_click=self._use)
        self.mine_btn = button("MY EXCHANGE", on_click=self._change)
        self.msg_btn = button("MESSAGES", on_click=self._messages)
        self.end_btn = button("END IT", on_click=self._end)
        self.del_btn = button("DELETE", "danger", on_click=self._delete)
        self.exp_btn = button("EXPORT", on_click=self._export)
        self.close_btn = button("CLOSE", on_click=self.accept)
        self.lay.addWidget(self.list, 1)
        self.lay.addWidget(self.about)
        for row in ((self.new_btn, self.use_btn, self.mine_btn, self.msg_btn),
                    (self.end_btn, self.del_btn, self.exp_btn, self.close_btn)):
            r = QHBoxLayout()
            r.setSpacing(6)
            for b in row:
                r.addWidget(b, 1)
            self.lay.addLayout(r)
        self._fill()

    def _fill(self, keep: str = "") -> None:
        keep = keep or self.store.current_id
        self.list.blockSignals(True)
        self.list.clear()
        self.rows = list(reversed(self.store.sessions))          # the newest first
        for s in self.rows:
            mark = "NOW    " if s.id == self.store.current_id and not s.ended else ("ENDED  " if s.ended else "            ")
            n = len(s.ids)
            self.list.addItem(f"{mark}{s.title()}   {n} contact{'' if n == 1 else 's'}   "
                              + time.strftime("%d %b %H:%MZ", time.gmtime(s.started)).upper())
        if not self.rows:
            self.list.addItem("No event yet. NEW EVENT starts a contest, a park or summit activation, or hunting.")
        at = next((i for i, s in enumerate(self.rows) if s.id == keep), 0)
        self.list.setCurrentRow(at)
        self.list.blockSignals(False)
        self._show()

    def selected(self) -> contest.Session | None:
        row = self.list.currentRow()
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def _show(self) -> None:
        s = self.selected()
        for b in (self.use_btn, self.mine_btn, self.msg_btn, self.end_btn, self.del_btn, self.exp_btn):
            b.setEnabled(s is not None)
        if s is None:
            self.about.setText("")
            return
        now = s.id == self.store.current_id and not s.ended
        self.use_btn.setEnabled(not now)
        self.end_btn.setEnabled(not s.ended)
        ev = s.kind
        mine = ev.sent(s.mine, "599" if ev.rst else "", s.serial)
        self.about.setText(ev.about + (f"  You send: {mine}." if mine else "")
                           + (f"  Your {'summit' if s.event == 'sota' else 'park'}: {ev.park(s.mine)}." if ev.park(s.mine) else ""))

    def _new(self) -> None:
        if SessionDialog(self, self.ctx, self.store).exec() == QDialog.Accepted:
            self.accept()                        # started: back to the page to work it

    def _use(self) -> None:
        s = self.selected()
        if s is not None:
            self.store.use(s.id)
            self.accept()

    def _change(self) -> None:
        s = self.selected()
        if s is not None:
            SessionDialog(self, self.ctx, self.store, s).exec()
            self._fill(s.id)

    def _messages(self) -> None:
        s = self.selected()
        if s is not None:
            MessagesDialog(self, self.store, s.event).exec()

    def _end(self) -> None:
        s = self.selected()
        if s is not None:
            self.store.end(s.id, timesync.now())
            self._fill(s.id)

    def _delete(self) -> None:
        s = self.selected()
        if s is not None and confirm(self, f"Forget {s.title()}? Its {len(s.ids)} contacts stay in the log; only the "
                                           "event (its score, its exports) goes.", "DELETE"):
            self.store.delete(s.id)
            self._fill()

    def _export(self) -> None:
        s = self.selected()
        if s is not None:
            self.page.export(s)


class SessionDialog(_Dialog):
    """A new event, or another name or exchange for one that is running."""

    def __init__(self, parent, ctx, store_: contest.Store, session: contest.Session | None = None):
        super().__init__(parent, "NEW EVENT" if session is None else "MY EXCHANGE")
        self.ctx, self.store, self.session = ctx, store_, session
        self._default = ""
        self.kind = TouchCombo()
        for ev in contest.EVENTS.values():
            self.kind.addItem(ev.name, ev.key)
        self.about = _quiet(label("", "note"), wrap=True)
        self.about.setMinimumHeight(32)
        self.name = _upper(QLineEdit())
        self.name.setMaxLength(32)
        self.first = QLineEdit("1")
        self.first.setMaxLength(5)
        self.first_cell = _cell("NEXT NUMBER TO SEND", self.first)
        self.caps = [label("", "caption"), label("", "caption")]
        self.edits = [_upper(QLineEdit()), _upper(QLineEdit())]
        self.cells = []
        for cap, e in zip(self.caps, self.edits):
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(2)
            v.addWidget(cap)
            v.addWidget(e)
            self.cells.append(w)
        self.problem = _quiet(label("", "note"), wrap=True)
        self.problem.setMinimumHeight(18)
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        g.addLayout(field("KIND OF EVENT", self.kind), 0, 0, 1, 2)
        g.addWidget(self.about, 1, 0, 1, 2)
        g.addLayout(field("ITS NAME (A CONTEST: AS ITS SPONSOR WRITES IT, LIKE CQ-WW-CW)", self.name), 2, 0)
        g.addWidget(self.first_cell, 2, 1)
        g.addWidget(self.cells[0], 3, 0)
        g.addWidget(self.cells[1], 3, 1)
        g.setColumnStretch(0, 3)
        g.setColumnStretch(1, 2)
        self.ok = button("START" if session is None else "SAVE", "primary", on_click=self._done)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        row.addWidget(self.ok)
        self.lay.addLayout(g)
        self.lay.addWidget(self.problem)
        self.lay.addLayout(row)
        for e in [self.name, self.first] + self.edits:
            e.returnPressed.connect(self._done)
        self.kind.currentIndexChanged.connect(self._kind)
        if session is not None:
            self.kind.select_data(session.event)
            self.kind.setEnabled(False)
        self._kind()
        if session is not None:
            self.name.setText(session.name)
            self.first.setText(str(session.serial))
            for b, e in zip(session.kind.mine, self.edits):
                e.setText(session.mine.get(b.key, "").replace(",", ", "))

    def chosen(self) -> contest.Event:
        return contest.EVENTS[self.kind.currentData()]

    def _kind(self, *_) -> None:
        ev = self.chosen()
        self.about.setText(ev.about)
        if not self.name.text().strip() or self.name.text() == self._default:
            self.name.setText(ev.default_name)
        self._default = ev.default_name
        self.first_cell.setVisible(ev.serial)
        for i, cell in enumerate(self.cells):
            box = ev.mine[i] if i < len(ev.mine) else None
            cell.setVisible(box is not None)
            self.edits[i].clear()
            if box is not None:
                self.caps[i].setText(box.caption)
                self.edits[i].setMaxLength(box.length)
                self.edits[i].setPlaceholderText(box.hint)
        if ev.key == "dx":                       # the zone the country file gives this callsign, to be corrected
            z = contest.Station(self.ctx.settings.get("callsign") or "", self.ctx.worked.countries)
            if z.mine is not None:
                self.edits[0].setText(str(z.mine.cq))
        self.problem.setText("")

    def _done(self) -> None:
        ev = self.chosen()
        values = {b.key: self.edits[i].text() for i, b in enumerate(ev.mine)}
        try:
            first = int(self.first.text().strip() or 1) if ev.serial else 1
            if not 0 < first < 100000:
                raise ValueError
        except ValueError:
            self.problem.setText("The next number to send is a number, 1 or more.")
            return
        try:
            if self.session is None:
                self.store.start(ev.key, self.name.text(), values, timesync.now(), first)
            else:
                self.store.change(self.session.id, self.name.text(), values)
                self.session.serial = first if ev.serial else self.session.serial
                self.store.save()
        except contest.Problem as e:
            self.problem.setText(str(e))
            box = next((self.edits[i] for i, b in enumerate(ev.mine) if b.key == e.box), None)
            if box is not None:
                box.setFocus()
            return
        self.accept()


class MessagesDialog(_Dialog):
    """The words on F1 to F8 for one kind of event."""

    def __init__(self, parent, store_: contest.Store, event: str):
        super().__init__(parent, f"MESSAGES: {contest.EVENTS[event].name}")
        self.store, self.kind = store_, event
        self._row = -1
        self.list = QListWidget()
        self.list.setMinimumHeight(130)
        touch_scroll(self.list)
        self.caption = _upper(QLineEdit())
        self.caption.setMaxLength(9)
        self.caption.setFixedWidth(130)
        self.text = _upper(QLineEdit())
        self.text.setMaxLength(120)
        hint = _quiet(label(f"In a message these stand for what is filled in as it is sent: {contest.TAGS}. "
                            "{NR} is the serial number, {EXCH} your exchange, {PARK} your park or summit; "
                            "{RST} goes out the short way (5NN).", "note"), wrap=True)
        hint.setMinimumHeight(34)
        edit = QHBoxLayout()
        edit.setSpacing(8)
        edit.addLayout(field("ON THE BUTTON", self.caption))
        edit.addLayout(field("WHAT IS SENT", self.text), 1)
        row = QHBoxLayout()
        row.addWidget(button("BACK TO THE USUAL ONES", on_click=self._reset))
        self.done_btn = button("DONE", "primary", on_click=self.accept)
        row.addWidget(self.done_btn)
        self.lay.addWidget(self.list, 1)
        self.lay.addLayout(edit)
        self.lay.addWidget(hint)
        self.lay.addLayout(row)
        self.list.currentRowChanged.connect(self._pick)
        for e in (self.caption, self.text):
            e.returnPressed.connect(self._keep)
        self._fill(0)

    def _fill(self, row: int) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for n, (caption, text) in enumerate(self.store.messages(self.kind)):
            self.list.addItem(f"F{n + 1}   {caption}:   {text}")
        self.list.blockSignals(False)
        self._row = -1
        self.list.setCurrentRow(row)

    def _pick(self, row: int) -> None:
        self._keep()
        self._row = row
        if row >= 0:
            caption, text = self.store.messages(self.kind)[row]
            self.caption.setText(caption)
            self.text.setText(text)

    def _keep(self) -> None:
        """What is in the two boxes becomes the message they were opened for."""
        row = self._row
        if row < 0:
            return
        caption, text = self.caption.text().strip(), self.text.text().strip()
        if (caption, text) != self.store.messages(self.kind)[row]:
            self.store.set_message(self.kind, row, caption or f"F{row + 1}", text)
            caption, text = self.store.messages(self.kind)[row]
            self.list.item(row).setText(f"F{row + 1}   {caption}:   {text}")

    def _reset(self) -> None:
        self.store.reset_messages(self.kind)
        self._fill(max(0, self.list.currentRow()))

    def done(self, result) -> None:
        self._keep()
        super().done(result)


class ContestExport(_Dialog):
    """A session written out: a Cabrillo file for a contest's sponsor, ADIF for everything else."""

    def __init__(self, parent, ctx, session: contest.Session, qsos: list, st: contest.Station):
        super().__init__(parent, f"EXPORT: {session.title()}")
        self.ctx, self.session, self.qsos, self.st = ctx, session, qsos, st
        self.folder = export_folder()
        ev = session.kind
        n = len(qsos)
        if session.event == "pota":
            words = ("Parks on the Air takes one ADIF file for each park and each UTC day, named the way its upload page "
                     "asks (CALL@US-1234-20261208.adi): that is how they are written.")
        elif session.event == "sota":
            words = "The ADIF file carries your summit, and theirs for summit-to-summit, for the SOTA database's upload."
        elif ev.cabrillo:
            words = ("The CABRILLO file is what a contest's sponsor asks for. Its CONTEST line is this event's name, and "
                     "its CATEGORY lines say only what the contacts show: check them against the rules before sending "
                     "it in. The score in it is this program's simple count, not the sponsor's. ADIF is for other "
                     "logging programs.")
        else:
            words = "The ADIF file carries each station's park or summit reference."
        note = _quiet(label(f"{n} contact{'' if n == 1 else 's'}. " + words, "note"), wrap=True)
        note.setMinimumHeight(64)
        self.lay.addWidget(note)
        row = QHBoxLayout()
        self.cab_btn = button("CABRILLO FILE", "primary", on_click=lambda: self.write("cabrillo"))
        self.cab_btn.setVisible(ev.cabrillo)
        self.adif_btn = button("ADIF FILES" if session.event == "pota" else "ADIF FILE", "" if ev.cabrillo else "primary",
                               on_click=lambda: self.write("adif"))
        row.addWidget(self.cab_btn)
        row.addWidget(self.adif_btn)
        self.lay.addLayout(row)
        self.result = _quiet(label("", "status"), wrap=True)
        self.result.setMinimumHeight(110)
        self.result.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lay.addWidget(self.result, 1)
        row2 = QHBoxLayout()
        self.open_btn = button("OPEN FOLDER", on_click=self._open)
        self.open_btn.setEnabled(False)
        row2.addWidget(self.open_btn)
        self.close_btn = button("CLOSE", on_click=self.accept)
        row2.addWidget(self.close_btn)
        self.lay.addLayout(row2)
        self.written: list[Path] = []

    def write(self, what: str) -> None:
        s = self.ctx.settings
        me = (s.get("callsign") or "").upper()
        if not me:
            self.result.setText("Set your callsign in SETUP > STATION first: the files are written under it.")
            return
        files = contest.export_files(self.session, self.qsos, me, s.get("grid") or "", what, self.st)
        if not files:
            self.result.setText("No contacts in this event yet; nothing was written.")
            return
        try:
            self.written = contest.write_files(self.folder, files)
        except OSError as e:
            self.result.setText(f"Export failed: {e}")
            return
        names = [p.name for p in self.written]
        more = f"\nand {len(names) - 5} more" if len(names) > 5 else ""
        self.result.setText(f"Wrote {len(names)} file{'' if len(names) == 1 else 's'} to\n{self.folder}\n"
                            + "\n".join(names[:5]) + more)
        self.open_btn.setEnabled(True)

    def _open(self) -> None:
        try:
            os.startfile(str(self.folder))       # Windows Explorer
        except (OSError, AttributeError):
            self.result.setText(f"Folder: {self.folder}")
