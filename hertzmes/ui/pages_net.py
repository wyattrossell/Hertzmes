"""NET page: net control. Choose or make a net, START NET, check stations in by typing a
callsign and ENTER or by tapping the usual members in a roll call, keep remarks and log lines,
END NET, and write the ICS-309 communications log of the session or of the day (with the mail of
the MSG page and the APRS messages of that time in it) as a printable page, as text and as CSV.

Check-ins are not contacts: nothing here goes into the station log, and nothing is transmitted.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QSizePolicy, QVBoxLayout, QWidget)

from .. import netcontrol, timesync
from ..netcontrol import KIND_WORDS, KINDS, PRECEDENCES, NetError
from ..winlink import Mailbox
from .widgets import FormDialog, TouchCombo, button, confirm, field, label, restyle, touch_scroll

MODES = ("", "FM", "USB", "LSB", "AM", "CW", "DATA-U", "DATA-L", "DATA-FM")
SESSION, TODAY = "session", "today"


def hhmm(ts: float) -> str:
    return time.strftime("%H%MZ", time.gmtime(ts))


def parse_mhz(text: str) -> int:
    """A frequency as typed, in megahertz, in Hz; empty = 0. ValueError if it is neither."""
    t = (text or "").strip().lower().replace("mhz", "").replace(",", ".").strip()
    if not t:
        return 0
    hz = int(round(float(t) * 1e6))
    if not 100_000 <= hz <= 6_000_000_000:
        raise ValueError("out of range")
    return hz


def _error_style(lbl, ctx) -> None:
    lbl.setStyleSheet(f"color: {ctx.colors['tx']}; font-weight: 600;")


class NetDialog(QDialog):
    """A net: its name, where it usually meets, and who is usually on it."""

    def __init__(self, parent, page, net: netcontrol.Net | None = None):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx, self.net = page, page.ctx, net
        self.kept: netcontrol.Net | None = None
        self.deleted = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("CHANGE A NET" if net else "A NEW NET", "title"))
        self.name = QLineEdit(net.name if net else "")
        self.name.setMaxLength(30)
        self.name.setPlaceholderText("TUESDAY NIGHT NET")
        self.freq = QLineEdit(f"{net.freq / 1e6:.4f}" if net and net.freq else "")
        self.freq.setPlaceholderText("146.520")
        self.mode = TouchCombo()
        for m in MODES:
            self.mode.addItem(m or "NOT SAID", m)
        self.mode.select_data(net.mode if net else "")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("NAME OF THE NET", self.name), 5)
        top.addLayout(field("USUAL FREQUENCY, MHz", self.freq), 3)
        top.addLayout(field("MODE", self.mode), 2)
        lay.addLayout(top)
        lay.addWidget(label("ITS USUAL MEMBERS, FOR THE ROLL CALL: ONE A LINE, THE CALLSIGN AND THEN A NAME", "caption"))
        self.members = QPlainTextEdit(net.members_text() if net else "")
        self.members.setPlaceholderText("W1AW Hiram\nK1ABC Bob")
        self.members.setMinimumHeight(120)
        touch_scroll(self.members)
        lay.addWidget(self.members, 1)
        self.problem = label("", "note")
        self.problem.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        _error_style(self.problem, self.ctx)
        lay.addWidget(self.problem)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.del_btn = button("DELETE NET", "danger", on_click=self._delete)
        self.learn_btn = button("ADD WHO CHECKED IN LAST TIME", on_click=self._learn)
        if net is not None:
            row.addWidget(self.del_btn)
            row.addWidget(self.learn_btn)
        self.ok = button("KEEP IT", "primary", on_click=self._keep)
        row.addWidget(self.ok)
        lay.addLayout(row)
        for e in (self.name, self.freq):
            e.returnPressed.connect(self._keep)
            e.textEdited.connect(lambda _text: self.problem.setText(""))
        host = parent.window() if parent else None
        self.resize(min(760, host.width() - 30) if host else 760, min(430, host.height() - 30) if host else 430)

    def _learn(self) -> None:
        last = self.page.book.last_session(self.net)
        if last is None or not last.checkins:
            self.problem.setText("This net has not been run yet: nobody to add.")
            return
        have = {netcontrol.base_call(ln.split()[0]) for ln in self.members.toPlainText().splitlines() if ln.split()}
        new = [f"{c.call} {c.name}".strip() for c in last.checkins if netcontrol.base_call(c.call) not in have]
        if new:
            self.members.setPlainText("\n".join([self.members.toPlainText().strip()] + new).strip())
        self.problem.setText(f"{len(new)} added from the session of {time.strftime('%d %b', time.gmtime(last.started))}."
                             if new else "Everyone who checked in last time is already listed.")

    def _delete(self) -> None:
        if not confirm(self, f"Delete the net {self.net.name}? The record of the times it was run is kept.",
                       "DELETE NET"):
            return
        try:
            self.page.book.remove_net(self.net)
        except NetError as e:
            self.problem.setText(str(e))
            return
        self.deleted = True
        self.accept()

    def _keep(self) -> None:
        try:
            hz = parse_mhz(self.freq.text())
        except ValueError:
            self.problem.setText("The usual frequency in megahertz, such as 146.520 (or leave it empty).")
            self.freq.setFocus()
            return
        book, mode = self.page.book, (self.mode.currentData() or "") if hz else ""
        try:
            if self.net is None:
                self.kept = book.add_net(self.name.text(), hz, mode, self.members.toPlainText())
            else:
                self.kept = book.change_net(self.net, self.name.text(), hz, mode, self.members.toPlainText())
        except NetError as e:
            self.problem.setText(str(e))
            self.name.setFocus()
            return
        self.accept()


class CheckInDialog(QDialog):
    """One station on the roster: its name, how it checked in, its traffic, remarks."""

    def __init__(self, parent, page, entry: netcontrol.CheckIn):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx, self.entry = page, page.ctx, entry
        self.removed = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label(f"{entry.call}, CHECKED IN {hhmm(entry.when)}"
                            + (f", OUT {hhmm(entry.out)}" if entry.out else ""), "title"))
        self.name = QLineEdit(entry.name)
        self.name.setMaxLength(24)
        self.kind = TouchCombo()
        for k in KINDS:
            self.kind.addItem(KIND_WORDS[k], k)
        self.kind.select_data(entry.kind)
        self.traffic = TouchCombo()
        self.traffic.addItem("NO TRAFFIC", "")
        for p in PRECEDENCES:
            self.traffic.addItem(f"{p.upper()} TRAFFIC", p)
        self.traffic.select_data(entry.traffic)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("NAME", self.name), 3)
        top.addLayout(field("CHECKED IN AS", self.kind), 2)
        top.addLayout(field("TRAFFIC LISTED", self.traffic), 3)
        lay.addLayout(top)
        self.remarks = QLineEdit(entry.remarks)
        self.remarks.setMaxLength(120)
        lay.addLayout(field("REMARKS", self.remarks))
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject))
        row.addWidget(button("REMOVE", "danger", on_click=self._remove))
        row.addWidget(button("LOOK UP", on_click=self._look_up))
        self.ok = button("KEEP IT", "primary", on_click=self._keep)
        row.addWidget(self.ok)
        lay.addLayout(row)
        note = label("REMOVE is for a callsign typed by mistake. LOOK UP opens the station's card (an online "
                     "lookup, if a callbook account is set up under LOG > ACCOUNTS).", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        for e in (self.name, self.remarks):
            e.returnPressed.connect(self._keep)
        host = parent.window() if parent else None
        self.setFixedWidth(min(720, host.width() - 40) if host else 720)

    def _look_up(self) -> None:
        self.ctx.callbook.show(self, self.entry.call)
        if not self.name.text().strip():             # a nickname given on the card is the name here
            self.name.setText(self.ctx.nicknames.get(self.entry.call))

    def _remove(self) -> None:
        if confirm(self, f"Take {self.entry.call} off the roster, as if it had not checked in?", "REMOVE"):
            self.removed = True
            self.accept()

    def _keep(self) -> None:
        e = self.entry
        e.name = " ".join(self.name.text().split())
        e.kind, e.traffic = self.kind.currentData(), self.traffic.currentData() or ""
        e.remarks = " ".join(self.remarks.text().split())
        self.accept()


class Ics309Dialog(QDialog):
    """The ICS-309 communications log: of this session or of today, shown, written as three
    files, or handed to the MSG page as a message."""

    def __init__(self, parent, page):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx = page, page.ctx
        self.form: netcontrol.Ics309 | None = None
        self.files: dict = {}
        self.mail: tuple | None = None               # (subject, text) when SEND AS MAIL was tapped
        s = page.session()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("ICS-309 COMMUNICATIONS LOG", "title"))
        self.what = TouchCombo()
        if s is not None:
            self.what.addItem(f"THIS SESSION: {s.name}, {time.strftime('%d %b', time.gmtime(s.started)).upper()} "
                              f"{hhmm(s.started)}", SESSION)
        self.what.addItem("TODAY: EVERY NET, MAIL AND APRS MESSAGE", TODAY)
        self.zone = TouchCombo()
        self.zone.addItem("TIMES IN UTC", False)
        self.zone.addItem("TIMES IN LOCAL TIME", True)
        self.zone.select_data(bool(self.ctx.settings.get("net_309_local")))
        self.zone.setFixedWidth(210)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("WHAT GOES IN IT", self.what), 1)
        top.addLayout(field("THE CLOCK", self.zone))
        lay.addLayout(top)
        self.incident = QLineEdit(s.name if s is not None else "")
        self.incident.setMaxLength(60)
        self.operator = QLineEdit(self.ctx.settings.get("net_operator_name") or "")
        self.operator.setMaxLength(40)
        self.operator.setPlaceholderText("your name, as it goes on the form")
        mid = QHBoxLayout()
        mid.setSpacing(8)
        mid.addLayout(field("1. INCIDENT OR EVENT NAME", self.incident), 1)
        mid.addLayout(field("4. RADIO OPERATOR'S NAME (KEPT ON THIS COMPUTER ONLY)", self.operator), 1)
        lay.addLayout(mid)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.view.setMinimumHeight(100)
        touch_scroll(self.view)
        lay.addWidget(self.view, 1)
        self.where = label("", "note")
        self.where.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.where)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CLOSE", on_click=self.accept))
        self.mail_btn = button("SEND AS MAIL", on_click=self._mail)
        row.addWidget(self.mail_btn)
        self.write_btn = button("WRITE THE FILES", "primary", on_click=self.write)
        row.addWidget(self.write_btn)
        lay.addLayout(row)
        self.what.activated.connect(lambda _: self.build())
        self.zone.activated.connect(lambda _: self.build())
        for e in (self.incident, self.operator):
            e.editingFinished.connect(self.build)
            e.returnPressed.connect(self.build)
        host = parent.window() if parent else None
        self.resize(min(800, host.width() - 24) if host else 800, min(500, host.height() - 24) if host else 500)
        self.build()

    def build(self) -> None:
        """Make the log afresh from what is chosen, and show it."""
        local = bool(self.zone.currentData())
        for key, value in (("net_309_local", local), ("net_operator_name", " ".join(self.operator.text().split()))):
            if (self.ctx.settings.get(key) or type(value)()) != value:
                self.ctx.settings.set(key, value)
        self.form = self.page.make_309(self.what.currentData(), incident=self.incident.text(),
                                       operator=self.operator.text(), local=local)
        self.view.setPlainText(self.form.text())
        self.where.setText(f"{len(self.form.rows)} lines. WRITE THE FILES makes a page to print (.html), plain text "
                           "and a table (.csv).")

    def write(self) -> bool:
        self.build()
        try:
            self.files = self.form.write(self.page.folder)
        except OSError as e:
            self.files = {}
            self.where.setText(f"The files could not be written: {e}")
            return False
        self.page.last_files = dict(self.files)
        self.where.setText(f"Written to {self.files['html'].parent}: {self.files['html'].name}, .txt and .csv")
        return True

    def _mail(self) -> None:
        self.build()
        f = self.form
        day = netcontrol.wall(f.start, f.zone)
        self.mail = (f"ICS-309 {f.net} {day:%Y-%m-%d}", f.text())
        self.accept()


class NetPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.book = netcontrol.Book()
        self.clock = timesync.now                # the station clock; checks put their own here
        self.folder = Path.home() / "Documents" / "Hertzmes"     # where the LOG page's export puts its files too
        self.last_files: dict = {}
        self._shown: list = []                   # the check-ins in the roster's rows
        self._last = ""                          # the last thing done, said under the count

        # ---- which net, and running it ----
        self.net_box = TouchCombo()
        self.net_box.activated.connect(lambda _: self._net_chosen())
        self.new_btn = button("NEW", on_click=self.new_net)
        self.new_btn.setFixedWidth(70)
        self.edit_btn = button("CHANGE", on_click=self.change_net)
        self.edit_btn.setFixedWidth(90)
        self.run_btn = button("START NET", "primary", on_click=self.toggle)
        self.run_btn.setFixedWidth(130)
        self.form_btn = button("ICS-309", on_click=self.ics309)
        self.form_btn.setFixedWidth(100)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(self.net_box, 1)
        for b in (self.new_btn, self.edit_btn, self.run_btn, self.form_btn):
            top.addWidget(b)

        # ---- the quick line ----
        self.quick = QLineEdit()
        self.quick.setPlaceholderText("CALLSIGN, THEN ENTER = CHECKED IN.  AFTER IT IF WANTED: MOBILE, SHORT, "
                                      "TRAFFIC PRIORITY, A REMARK")
        self.quick.returnPressed.connect(self.enter)

        # ---- the roster and the roll call ----
        self.state = label("", "status")
        self.state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.roster = QListWidget()
        touch_scroll(self.roster)
        self.roster.itemDoubleClicked.connect(lambda _item: self.change())
        self.roster.currentRowChanged.connect(lambda _row: self._buttons())
        self.members = QListWidget()
        touch_scroll(self.members)
        self.members.itemClicked.connect(self._member_tapped)
        left = QVBoxLayout()
        left.setSpacing(4)
        left.addWidget(self.state)
        left.addWidget(self.roster, 1)
        right = QVBoxLayout()
        right.setSpacing(4)
        cap = label("ROLL CALL: TAP WHO ANSWERS", "status")
        right.addWidget(cap)
        right.addWidget(self.members, 1)
        rw = QWidget()
        rw.setLayout(right)
        right.setContentsMargins(0, 0, 0, 0)
        rw.setFixedWidth(210)
        mid = QHBoxLayout()
        mid.setSpacing(8)
        mid.addLayout(left, 1)
        mid.addWidget(rw)

        # ---- what is done with a station, the log line, the count ----
        self.change_btn = button("CHANGE", on_click=self.change)
        self.out_btn = button("CHECK OUT", on_click=self.check_out)
        self.line_btn = button("LOG LINE", on_click=self.log_line)
        for b in (self.change_btn, self.out_btn, self.line_btn):
            b.setFixedWidth(118)
        self.count = label("", "status")
        self.count.setWordWrap(True)
        self.count.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        for b in (self.change_btn, self.out_btn, self.line_btn):
            bottom.addWidget(b)
        bottom.addWidget(self.count, 1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(top)
        lay.addWidget(self.quick)
        lay.addLayout(mid, 1)
        lay.addLayout(bottom)
        ctx.nicknamesChanged.connect(lambda: self.refresh())
        ctx.settingsChanged.connect(lambda key: key == "theme" and self.refresh())
        self._nets()
        self.refresh()

    # ---- which net -----------------------------------------------------------------------------------------
    def net(self) -> netcontrol.Net | None:
        """The net chosen in the box (while one runs, that one)."""
        return self.book.net(self.net_box.currentData() or "")

    def session(self) -> netcontrol.Session | None:
        """The session on the screen: the one running, else the last one of the net chosen."""
        return self.book.active() or (self.book.last_session(self.net()) if self.net() else None)

    def _nets(self, select: str = "") -> None:
        running = self.book.active()
        select = (running.net if running else "") or select or self.net_box.currentData() or ""
        self.net_box.blockSignals(True)
        self.net_box.clear()
        for n in self.book.nets:
            self.net_box.addItem(n.name + (f"   {n.freq / 1e6:.4f} MHz {n.mode}".rstrip() if n.freq else ""), n.uid)
        if not self.book.nets:
            self.net_box.addItem("NO NET YET: TAP NEW", "")
        self.net_box.select_data(select)
        self.net_box.blockSignals(False)

    def _net_chosen(self) -> None:
        self.refresh()

    def new_net(self) -> None:
        dlg = NetDialog(self.window(), self)
        if dlg.exec() == QDialog.Accepted and dlg.kept is not None:
            self._nets(dlg.kept.uid)
            self.refresh()
            self._say(f"{dlg.kept.name} is ready: START NET when it begins.")

    def change_net(self) -> None:
        n = self.net()
        if n is None:
            self.ctx.error("There is no net to change yet: tap NEW.")
            return
        dlg = NetDialog(self.window(), self, n)
        if dlg.exec() == QDialog.Accepted:
            self._nets()
            self.refresh()

    # ---- running it ----------------------------------------------------------------------------------------
    def toggle(self) -> None:
        s = self.book.active()
        if s is not None:
            n = s.counts()
            if not confirm(self.window(), f"End {s.name}? {n['in']} checked in, {n['traffic']} with traffic.",
                           "END NET", danger=False):
                return
            self.book.end(s, self.clock())
            self.refresh()
            self._say(f"{s.name} ended at {hhmm(s.ended)}. ICS-309 writes its communications log.", banner=True)
            return
        n = self.net()
        if n is None:
            self.ctx.error("Make a net first: tap NEW.")
            return
        rig = self.ctx.rig
        st = rig.state if rig.connected else None
        freq, mode = (int(st.freq), st.mode.value if st.mode else "") if st is not None and st.freq else (0, "")
        try:
            s = self.book.start(n, self.ctx.settings.get("callsign") or "", self.clock(), freq, mode)
        except NetError as e:
            self.ctx.error(str(e))
            return
        self.refresh()
        where = (f" on {s.where()}" + (" (where the radio is)" if freq else " (its usual frequency)")) if s.freq else ""
        self._say(f"{s.name} started at {hhmm(s.started)}{where}. Net control: {s.control}.", banner=True)

    def enter(self) -> None:
        """ENTER on the quick line: that station is checked in."""
        text = self.quick.text().strip()
        if not text:
            return
        s = self.book.active()
        if s is None:
            self.ctx.error("No net is running: START NET first.")
            return
        nick = self.ctx.nicknames
        whole = nick.resolve(text)                   # a nickname typed in place of the callsign
        if whole != text:
            call, kind, traffic, remarks = whole, netcontrol.REGULAR, "", ""
        else:
            call, kind, traffic, remarks = netcontrol.parse_quick(text)
            call = nick.resolve(call)
        if self._check_in(s, call, kind, traffic, remarks):
            self.quick.clear()

    def _check_in(self, s, call: str, kind: str = netcontrol.REGULAR, traffic: str = "", remarks: str = "") -> bool:
        net = self.book.net(s.net)
        name = self.ctx.nicknames.get(call) or (net.member_name(call) if net else "")
        try:
            c, what = self.book.check_in(s, call, self.clock(), name, kind, traffic, remarks)
        except NetError as e:
            self.ctx.error(str(e))
            return False
        self.refresh(select=c)
        who = c.call + (f" ({c.name})" if c.name else "")
        self._say(f"{who} checked in at {hhmm(c.when)}" + (f", {c.words()}" if c.words() else "") + "."
                  if what == "new" else
                  f"{who} is back (it had checked out)." if what == "back" else
                  f"{who} was already checked in at {hhmm(c.when)}"
                  + (": what you typed was added to its entry." if (kind != netcontrol.REGULAR or traffic or remarks)
                     else "."))
        return True

    def _member_tapped(self, item) -> None:
        s = self.book.active()
        if s is None:
            self.ctx.error("No net is running: START NET first.")
            return
        self._check_in(s, item.data(Qt.UserRole))

    # ---- the roster -----------------------------------------------------------------------------------------
    def chosen(self) -> netcontrol.CheckIn | None:
        row = self.roster.currentRow()
        return self._shown[row] if 0 <= row < len(self._shown) else None

    def change(self) -> None:
        s, c = self.session(), self.chosen()
        if s is None or c is None:
            self.ctx.error("Tap a station on the roster first.")
            return
        dlg = CheckInDialog(self.window(), self, c)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.removed:
            self.book.remove_checkin(s, c.call)
            self.refresh()
            self._say(f"{c.call} is off the roster.")
            return
        self.book.save()
        self.refresh(select=c)

    def check_out(self) -> None:
        s, c = self.book.active(), self.chosen()
        if s is None:
            self.ctx.error("No net is running.")
            return
        if c is None:
            self.ctx.error("Tap a station on the roster first.")
            return
        if c.out:                                    # the button reads CHECK BACK IN then
            self._check_in(s, c.call)
            return
        self.book.check_out(s, c.call, self.clock())
        self.refresh(select=c)
        self._say(f"{c.call} checked out at {hhmm(c.out)}.")

    def log_line(self) -> None:
        s = self.book.active()
        if s is None:
            self.ctx.error("No net is running: START NET first.")
            return
        c = self.chosen()
        v = FormDialog.ask(self.window(), "A LINE FOR THE LOG", [
            ("frm", "FROM (CALLSIGN OR POSITION)", c.call if c else s.control, False),
            ("to", "TO", s.control if c else "NET", False),
            ("text", "THE MESSAGE IN A FEW WORDS", "", False)], "LOG IT",
            "It is kept with the time now and goes into the ICS-309. It is not transmitted.")
        if v is None:
            return
        try:
            ln = self.book.log(s, self.clock(), v["frm"], v["to"], v["text"])
        except NetError as e:
            self.ctx.error(str(e))
            return
        self.refresh()
        self._say(f"Logged at {hhmm(ln.when)}: {ln.frm} to {ln.to}: {ln.text}")

    def _say(self, text: str, banner: bool = False) -> None:
        self._last = text
        self._count()
        if banner:
            self.ctx.info(text)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def refresh(self, select: netcontrol.CheckIn | None = None) -> None:
        running = self.book.active()
        s = self.session()
        keep = select or self.chosen()
        self.net_box.setEnabled(running is None)
        self.new_btn.setEnabled(running is None)
        text, kind = ("END NET", "danger") if running is not None else ("START NET", "primary")
        if self.run_btn.text() != text:
            self.run_btn.setText(text)
            self.run_btn.setProperty("kind", kind)
            restyle(self.run_btn)
        if s is None:
            self.state.setText("NO SESSION YET: CHOOSE OR MAKE A NET, THEN START NET")
        else:
            day = time.strftime("%d %b", time.gmtime(s.started)).upper()
            self.state.setText(f"{s.name}  {day} {hhmm(s.started)}"
                               + (f" TO {hhmm(s.ended)} (ENDED)" if s.ended else "  RUNNING")
                               + (f"  {s.where()}" if s.freq else "") + f"  NET CONTROL {s.control}")
        named = self.ctx.nicknames.get
        self._shown = list(reversed(s.checkins)) if s is not None else []      # the newest at the top
        self.roster.blockSignals(True)
        self.roster.clear()
        for c in self._shown:
            name = c.name or named(c.call)
            first = f"{hhmm(c.when)}  {c.call}" + (f"  {name}" if name else "") \
                + (f"   {c.words().upper()}" if c.words() else "")
            second = ", ".join(x for x in (f"CHECKED OUT {hhmm(c.out)}" if c.out else "", c.remarks) if x)
            item = QListWidgetItem(first + "\n" + (second or " "))
            item.setSizeHint(QSize(0, 50))
            self.roster.addItem(item)
            if c is keep:
                self.roster.setCurrentItem(item)
        self.roster.blockSignals(False)
        # the usual members: who has answered, who has not
        net = self.book.net(s.net) if running is not None else self.net()
        self.members.clear()
        for m in (net.members if net else []):
            c = running.find(m.call) if running is not None else None
            mark = "" if c is None else "   OUT" if c.out else "   IN"
            item = QListWidgetItem(f"{m.call}  {m.name or named(m.call)}".rstrip() + mark)
            item.setData(Qt.UserRole, m.call)
            item.setSizeHint(QSize(0, 46))
            if c is not None and not c.out:          # answered: dimmed, the ones still to call stand out
                item.setForeground(QColor(self.ctx.colors["dim"]))
            self.members.addItem(item)
        self._count()
        self._buttons()

    def _buttons(self) -> None:
        c = self.chosen()
        self.out_btn.setText("CHECK BACK IN" if c is not None and c.out and self.book.active() else "CHECK OUT")

    def _count(self) -> None:
        s = self.session()
        said = self._last
        if s is None:
            self.count.setText(said)
            return
        n = s.counts()
        self.count.setText(f"{n['in']} CHECKED IN, {n['here']} STILL HERE, {n['traffic']} WITH TRAFFIC"
                           + (f"\n{said}" if said else ""))

    # ---- the ICS-309 ------------------------------------------------------------------------------------------
    def other_rows(self, start: float, end: float) -> list:
        """The other traffic of that time that the program holds: the mail of the MSG page (Winlink
        and direct) and the APRS messages. The mailboxes are only listed, never changed."""
        me = (self.ctx.settings.get("callsign") or "").upper()
        rows = []
        for make, kind in ((Mailbox, "Winlink"), (lambda: self.ctx.direct.box, "Direct")):
            try:
                rows += netcontrol.mail_rows(make(), start, end, kind)
            except Exception:                        # mail that cannot be read is left out of the log
                continue
        return rows + netcontrol.aprs_rows(self.ctx.aprs_mail, me, start, end)

    def make_309(self, what: str = SESSION, incident: str = "", operator: str = "", local: bool = False):
        now = self.clock()
        zone = netcontrol.LOCAL if local else None
        s = self.session()
        if what == SESSION and s is not None:
            start, end, sessions = s.started, (s.ended or now), [s]
        else:
            start, end = netcontrol.day_bounds(now, zone)
            sessions = self.book.sessions_between(start, end)
        return netcontrol.ics309(sessions, self.other_rows(start, end), start, end, now,
                                 self.ctx.settings.get("callsign") or "", operator, incident, zone)

    def ics309(self) -> None:
        dlg = Ics309Dialog(self.window(), self)
        dlg.exec()
        if dlg.mail is not None:
            self.send_as_mail(*dlg.mail)

    def send_as_mail(self, subject: str, text: str) -> None:
        """Hand the log to the MSG page's window for a new message (addressed and sent from there)."""
        win = self.window()
        index = getattr(win, "page_index", {}).get("MSG")
        if index is None:
            self.ctx.error("The MSG page is not there to take it.")
            return
        win.show_page("MSG")
        msg = win.stack.widget(index)
        QTimer.singleShot(0, lambda: msg.compose("", subject, text))
