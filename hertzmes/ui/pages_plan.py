"""PLAN page: the comm plan (PACE). A schedule of windows, each with a PRIMARY, ALTERNATE,
CONTINGENCY and EMERGENCY line (`hertzmes/commplan.py`). The page reminds the operator before a
window and at its start, whichever page is showing; shows what is on now or next with a
countdown; and tunes the radio to a line at a tap. It never transmits, and after the start of a
window it never retunes by itself: the operator may be in contact.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .. import commplan, timesync
from ..commplan import DAILY, DAYS, LETTERS, NAMES, ONCE, STEPS, UTC
from ..rig import Mode
from .widgets import TouchCombo, button, confirm, field, label, restyle, touch_scroll

REMIND_DEFAULT = 5                               # minutes of warning before a window (setting plan_remind_min)
REMIND_CHOICES = (0, 1, 2, 5, 10, 15, 30)
MODE_WORDS = [("", "LEAVE AS IT IS")] + [(m, m) for m in commplan.MODES if m]
WHENS = [(DAILY, "EVERY DAY"), (DAYS, "ON CHOSEN DAYS"), (ONCE, "ON ONE DATE")]


def remind_min(ctx) -> int:
    """Minutes of warning before a window: the setting, 5 until it has been chosen; 0 = none."""
    v = ctx.settings.get("plan_remind_min")
    try:
        return max(0, int(v)) if v is not None else REMIND_DEFAULT
    except (TypeError, ValueError):
        return REMIND_DEFAULT


def countdown(seconds: float) -> str:
    """1:02:03, or "2 DAYS 1:02:03"."""
    s = max(0, int(seconds + 0.999))
    days, s = divmod(s, 86400)
    text = f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{days} DAY{'S' if days != 1 else ''} {text}" if days else text


class WindowDialog(QDialog):
    """One window of the plan: its name, when it is, and its four lines."""

    def __init__(self, parent, plan: commplan.Plan, window: commplan.Window | None = None,
                 colors: dict | None = None):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.plan = plan
        self.kept: commplan.Window | None = None
        w = window or commplan.Window()
        zone = plan.clock_name()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("CHANGE A WINDOW" if window else "A NEW WINDOW", "title"))

        self.name = QLineEdit(w.name)
        self.name.setMaxLength(24)
        self.name.setPlaceholderText("MORNING NET")
        self.start = QLineEdit(commplan.time_text(w.start) if window else "")
        self.start.setPlaceholderText("07:30")
        self.minutes = QLineEdit(str(w.minutes))
        self.step = QLineEdit(str(w.step_min))
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("NAME", self.name), 5)
        top.addLayout(field(f"STARTS ({zone} TIME)", self.start), 3)
        top.addLayout(field("LASTS, MINUTES", self.minutes), 3)
        top.addLayout(field("MINUTES FOR EACH STEP (0 = STAY)", self.step), 4)
        lay.addLayout(top)

        self.when = TouchCombo()
        for key, text in WHENS:
            self.when.addItem(text, key)
        self.when.select_data(w.repeat)
        self.when.setFixedWidth(190)
        self.day_btns = []
        days = QWidget()
        dl = QHBoxLayout(days)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(4)
        for i, name in enumerate(commplan.DAY_NAMES):
            b = button(name, "seg", checkable=True)
            b.setChecked(i in w.days)
            b.setMinimumWidth(52)
            self.day_btns.append(b)
            dl.addWidget(b)
        self.date = QLineEdit(w.date)
        self.date.setPlaceholderText("2026-12-24")
        self.date.setFixedWidth(170)
        once = QWidget()
        ol = QHBoxLayout(once)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.addWidget(self.date)
        ol.addWidget(label("THE DATE: YEAR-MONTH-DAY", "note"))
        ol.addStretch(1)
        daily = label("At that time every day, by " + ("UTC." if plan.clock == UTC else "this computer's clock."),
                      "note")
        self.which = QStackedWidget()
        for page in (daily, days, once):
            self.which.addWidget(page)
        self.which.setFixedHeight(44)
        self.when.currentIndexChanged.connect(self.which.setCurrentIndex)
        self.which.setCurrentIndex(self.when.currentIndex())
        mid = QHBoxLayout()
        mid.setSpacing(8)
        mid.addLayout(field("WHEN", self.when))
        side = QVBoxLayout()
        side.setSpacing(2)
        side.addWidget(label("", "caption"))
        side.addWidget(self.which)
        mid.addLayout(side, 1)
        lay.addLayout(mid)

        head = QHBoxLayout()
        head.setSpacing(8)
        for text, width in (("TRY THEM IN THIS ORDER", 128), ("FREQUENCY, MHz", 120), ("MODE", 150)):
            c = label(text, "caption")
            c.setFixedWidth(width)
            head.addWidget(c)
        head.addWidget(label("NOTE (A NOTE ALONE IS FINE: \"CELL PHONE\", \"RUNNER\")", "caption"), 1)
        lay.addLayout(head)
        self.freq, self.mode, self.note = {}, {}, {}
        for s in STEPS:
            ln = w.lines[s]
            tag = label(f"{LETTERS[s]}  {NAMES[s]}")
            tag.setFixedWidth(128)
            f = QLineEdit(commplan.freq_text(ln.freq) if ln.freq else "")
            f.setFixedWidth(120)
            m = TouchCombo()
            for key, text in MODE_WORDS:
                m.addItem(text, key)
            m.select_data(ln.mode)
            m.setFixedWidth(150)
            n = QLineEdit(ln.note)
            n.setMaxLength(60)
            self.freq[s], self.mode[s], self.note[s] = f, m, n
            row = QHBoxLayout()
            row.setSpacing(8)
            for x in (tag, f, m):
                row.addWidget(x)
            row.addWidget(n, 1)
            lay.addLayout(row)

        self.problem = label("", "note")           # what is wrong with what was typed, said here: the
        self.problem.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)    # banner is behind this window
        if colors:
            self.problem.setStyleSheet(f"color: {colors['tx']}; font-weight: 600;")
        lay.addWidget(self.problem)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.ok = button("KEEP IT", "primary", on_click=self._keep)
        row.addWidget(self.ok)
        lay.addLayout(row)
        for e in [self.name, self.start, self.minutes, self.step, self.date] + list(self.freq.values()) \
                + list(self.note.values()):
            e.returnPressed.connect(self._keep)      # ENTER keeps it, from the on-screen keyboard too
            e.textEdited.connect(lambda _text: self.problem.setText(""))
        self.when.activated.connect(lambda _i: self.problem.setText(""))
        host = parent.window() if parent else None
        self.setFixedWidth(min(780, host.width() - 30) if host else 780)

    def _wrong(self, text: str, at: QWidget) -> None:
        self.problem.setText(text)
        at.setFocus()

    def _keep(self) -> None:
        name = " ".join(self.name.text().split()).upper()
        if not name:
            return self._wrong("Give the window a name, such as MORNING NET.", self.name)
        try:
            start = commplan.parse_time(self.start.text())
        except ValueError:
            return self._wrong("When it starts, as hours and minutes: 07:30 or 1900.", self.start)
        try:
            minutes = int(self.minutes.text())
            if not 1 <= minutes <= commplan.MOST_MINUTES:
                raise ValueError
        except ValueError:
            return self._wrong("How long it lasts: 1 to 1440 minutes.", self.minutes)
        try:
            step = int(self.step.text() or 0)
            if not 0 <= step <= minutes:
                raise ValueError
        except ValueError:
            return self._wrong("Minutes for each step: a number no bigger than the window (0 = stay on the first).",
                               self.step)
        repeat, days, when = self.when.currentData(), [], ""
        if repeat == DAYS:
            days = [i for i, b in enumerate(self.day_btns) if b.isChecked()]
            if not days:
                return self._wrong("Tap the days of the week it is on.", self.when)
        elif repeat == ONCE:
            try:
                when = commplan.parse_date(self.date.text())
            except ValueError:
                return self._wrong("The date as YEAR-MONTH-DAY: 2026-12-24.", self.date)
        lines = {}
        for s in STEPS:
            try:
                hz = commplan.parse_freq(self.freq[s].text())
            except ValueError:
                return self._wrong(f"{NAMES[s]}: the frequency in megahertz, such as 7.230 or 146.520 (or leave it "
                                   "empty).", self.freq[s])
            lines[s] = commplan.Line(hz, (self.mode[s].currentData() or "") if hz else "",
                                     " ".join(self.note[s].text().split()))
        if all(ln.empty for ln in lines.values()):
            return self._wrong("Fill in at least one line: a frequency, or a note.", self.freq["primary"])
        self.kept = commplan.Window(name=name, start=start, minutes=minutes, repeat=repeat, days=days, date=when,
                                    step_min=step, lines=lines)
        self.accept()


class PlanText(QDialog):
    """The plan as a table, to read and to copy."""

    def __init__(self, parent, text: str, where: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("THE COMM PLAN AS A TABLE", "title"))
        self.view = QPlainTextEdit(text)
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        touch_scroll(self.view)
        lay.addWidget(self.view, 1)
        self.where = label(where, "note")
        self.where.setWordWrap(True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.where)
        lay.addWidget(button("CLOSE", "primary", on_click=self.accept))
        host = parent.window() if parent else None
        self.resize(min(790, host.width() - 30) if host else 790, min(480, host.height() - 30) if host else 480)


class PlanPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.plan = commplan.Plan()
        self.reminders = commplan.Reminders(self.plan)
        self.clock = timesync.now                # the station clock; checks put their own here
        self.folder = Path.home() / "Documents" / "Hertzmes"
        self.last_export: Path | None = None
        self._shown: commplan.Occurrence | None = None       # the window the four buttons belong to

        # ---- the plan ----
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.itemDoubleClicked.connect(lambda _item: self.change())
        self.zone_btn = button("", on_click=self._zone)
        self.zone_btn.setFixedWidth(190)
        head = QHBoxLayout()
        head.setSpacing(6)
        cap = label("THE WINDOWS OF THE PLAN, AND THE FOUR WAYS THROUGH IN EACH", "caption")
        cap.setWordWrap(True)
        head.addWidget(cap, 1)
        head.addWidget(self.zone_btn)
        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.add_btn = button("ADD", "primary", on_click=self.add)
        self.change_btn = button("CHANGE", on_click=self.change)
        self.del_btn = button("DELETE", "danger", on_click=self.delete)
        self.export_btn = button("EXPORT", on_click=self.export)
        for b in (self.add_btn, self.change_btn, self.del_btn, self.export_btn):
            btns.addWidget(b)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(head)
        left.addWidget(self.list, 1)
        left.addLayout(btns)

        # ---- now ----
        self.now_cap = label("", "caption")
        self.now_name = label("", "title")
        self.now_when = label("", "status")
        self.count = label("", "value")
        self.by_clock = label("", "status")
        for lb in (self.now_cap, self.now_name, self.now_when, self.count, self.by_clock):
            lb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)     # what they say never sets a width
        self.step_btns = {}
        for s in STEPS:
            b = button("", on_click=lambda _=False, s=s: self.tune(s))
            b.setMinimumHeight(56)
            b.setStyleSheet("text-align: left; padding-left: 10px;")
            self.step_btns[s] = b
        self.auto_btn = button("", checkable=True, on_click=self._auto)
        self.auto_btn.setChecked(bool(ctx.settings.get("plan_auto_tune")))
        self.remind = TouchCombo()
        for n in REMIND_CHOICES:
            self.remind.addItem(f"WARN {n} MIN" if n else "NO WARNING", n)
        if not self.remind.select_data(remind_min(ctx)):
            self.remind.addItem(f"WARN {remind_min(ctx)} MIN", remind_min(ctx))
            self.remind.select_data(remind_min(ctx))
        self.remind.activated.connect(lambda _: ctx.set("plan_remind_min", int(self.remind.currentData())))
        self.status = label("", "note")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignTop)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.status.setMinimumHeight(30)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(5)
        for lb in (self.now_cap, self.now_name, self.now_when, self.count):
            right.addWidget(lb)
        for s in STEPS:
            right.addWidget(self.step_btns[s])
        right.addWidget(self.by_clock)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.auto_btn, 1)
        row.addWidget(self.remind, 1)
        right.addLayout(row)
        right.addWidget(self.status, 1)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(330)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)

        self._auto_text()
        self._fill()
        self.show_now()
        # the reminders run for as long as the program does, whichever page is showing
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)

    # ---- the list ----------------------------------------------------------------------------------------
    def _fill(self, keep: commplan.Window | None = None) -> None:
        self.zone_btn.setText(f"TIMES ARE: {'UTC' if self.plan.clock == UTC else 'LOCAL'}")
        self.list.clear()
        for w in self.plan.windows:
            steps = "   ".join(f"{LETTERS[s]} {commplan.freq_text(w.lines[s].freq) if w.lines[s].freq else w.lines[s].note[:12]}"
                               for s in w.filled())
            item = QListWidgetItem(f"{w.name}   {w.when_text()} {self.plan.clock_name()}, {w.minutes} MIN\n{steps}")
            item.setSizeHint(QSize(0, 54))
            self.list.addItem(item)
            if w is keep:
                self.list.setCurrentItem(item)
        if not self.plan.windows:
            self.status.setText("No windows yet. ADD one: a name, a time, and up to four ways of getting through "
                                "(PRIMARY, ALTERNATE, CONTINGENCY, EMERGENCY). You are reminded before each one, "
                                "whichever page is showing.")

    def chosen(self) -> commplan.Window | None:
        row = self.list.currentRow()
        return self.plan.windows[row] if 0 <= row < len(self.plan.windows) else None

    def add(self) -> None:
        dlg = WindowDialog(self.window(), self.plan, colors=self.ctx.colors)
        if dlg.exec() == QDialog.Accepted and dlg.kept is not None:
            self.plan.add(dlg.kept)
            self._fill(dlg.kept)
            self.status.setText(f"{dlg.kept.name} is in the plan.")
            self.show_now()

    def change(self) -> None:
        w = self.chosen()
        if w is None:
            self.ctx.error("Tap a window on the list first.")
            return
        dlg = WindowDialog(self.window(), self.plan, w, colors=self.ctx.colors)
        if dlg.exec() == QDialog.Accepted and dlg.kept is not None:
            self.plan.replace(w, dlg.kept)
            self._fill(dlg.kept)
            self.show_now()

    def delete(self) -> None:
        w = self.chosen()
        if w is None:
            self.ctx.error("Tap a window on the list first.")
            return
        if confirm(self.window(), f"Take {w.name} out of the plan?", "DELETE"):
            self.plan.remove(w)
            self._fill()
            self.show_now()

    def _zone(self) -> None:
        to_utc = self.plan.clock != UTC
        if self.plan.windows and not confirm(
                self.window(), "Read every window's time as " + ("UTC" if to_utc else "this computer's local time")
                + " from now on? The times as written stay the same; the moments they mean move.",
                "UTC" if to_utc else "LOCAL", danger=False, width=460):
            return
        self.plan.set_clock(UTC if to_utc else commplan.LOCAL)
        self._fill(self.chosen())
        self.show_now()

    def export(self) -> None:
        """The whole plan as a table: written to a file, and shown."""
        now = self.clock()
        text = self.plan.table(now, (self.ctx.settings.get("callsign") or "").upper())
        path = self.folder / f"comm-plan-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(now))}.txt"
        try:
            self.plan.export(path, now, (self.ctx.settings.get("callsign") or "").upper())
            self.last_export = path
            where = f"Written to {path}"
        except OSError as e:
            self.last_export = None
            where = f"The file could not be written ({e}); the table is here to read and copy."
        PlanText(self.window(), text, where).exec()

    # ---- now ----------------------------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.show_now()

    def tick(self) -> None:
        """Once a second: the reminders that are due, and the countdown."""
        now = self.clock()
        for r in self.reminders.due(now, remind_min(self.ctx)):
            self._remind(r)
        if self.isVisible():
            self.show_now(now)

    def show_now(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        plan = self.plan
        occ = plan.current(now)
        on = occ is not None
        if occ is None:
            occ = plan.next(now)
        self._shown = occ
        if occ is None:
            self.now_cap.setText("NOW")
            self.now_name.setText("NOTHING PLANNED")
            self.now_when.setText("")
            self.count.setText("")
            self.by_clock.setText("")
        else:
            w = occ.window
            self.now_name.setText(w.name)
            if on:
                self.now_cap.setText("ON NOW")
                self.now_when.setText(plan.span_text(occ))
                self.count.setText(f"ENDS IN {countdown(occ.end - now)}")
                ends = occ.step_ends(now)
                step = occ.step(now)
                self.by_clock.setText(
                    (f"BY THE CLOCK: {NAMES[step]}" if step else "")
                    + (f", NEXT STEP IN {countdown(ends - now)}" if ends is not None else ""))
            else:
                day = plan.wall(occ.start).date()
                today = plan.wall(now).date()
                which = "TODAY" if day == today else "TOMORROW" if (day - today).days == 1 \
                    else f"{plan.wall(occ.start):%a %d %b}".upper()
                self.now_cap.setText("NEXT")
                self.now_when.setText(f"{which} {plan.span_text(occ)}")
                self.count.setText(f"STARTS IN {countdown(occ.start - now)}")
                self.by_clock.setText("")
        by_clock = occ.step(now) if occ is not None and on else ""
        for s, b in self.step_btns.items():
            ln = occ.window.lines[s] if occ is not None else commplan.Line()
            if ln.freq:
                text = f"{LETTERS[s]}    {commplan.freq_text(ln.freq)} MHz {ln.mode}".rstrip() + f"\n{NAMES[s]}" \
                    + (f": {ln.note[:26]}" if ln.note else "")
            elif ln.note:
                text = f"{LETTERS[s]}    {ln.note[:30]}\n{NAMES[s]}: NOT A RADIO FREQUENCY"
            else:
                text = f"{LETTERS[s]}    -\n{NAMES[s]}: NOTHING SET"
            if b.text() != text:
                b.setText(text)
            b.setEnabled(not ln.empty)
            kind = "primary" if s == by_clock else ""        # the step the clock says is outlined
            if (b.property("kind") or "") != kind:
                b.setProperty("kind", kind)
                restyle(b)

    # ---- tuning, and the reminders ----------------------------------------------------------------------------
    def _auto_text(self) -> None:
        self.auto_btn.setText("AUTO TUNE: ON" if self.auto_btn.isChecked() else "AUTO TUNE: OFF")

    def _auto(self) -> None:
        on = self.auto_btn.isChecked()
        self.ctx.set("plan_auto_tune", bool(on))
        self._auto_text()
        self.status.setText("AUTO TUNE is on: at the start of each window a radio the computer can tune is put on "
                            "PRIMARY, unless it is transmitting. After that it is never retuned by itself."
                            if on else "AUTO TUNE is off: the radio is only tuned when you tap P, A, C or E.")

    def _put(self, line: commplan.Line) -> str:
        """Put the radio on a line that has a frequency. Returns "" when it was tuned, "hand" when
        the radio is tuned by hand (the frequency is only noted), or why it was not."""
        rig = self.ctx.rig
        if not rig.connected:
            return "no radio is connected"
        if rig.state.ptt:
            return "the radio is transmitting"
        rig.set_freq(line.freq)
        if line.mode:
            rig.set_mode(Mode(line.mode))
        return "" if rig.cat else "hand"

    def tune(self, step: str) -> bool:
        """A tap on P, A, C or E: the radio to that line. True if a radio was tuned."""
        occ = self._shown
        if occ is None:
            return False
        ln, name = occ.window.lines[step], NAMES[step]
        if ln.empty:
            return False
        if not ln.freq:
            self._say(f"{name} for {occ.window.name}: {ln.note}. That is not a radio frequency: nothing to tune.")
            return False
        why = self._put(ln)
        if why == "hand":
            self._say(f"{name}: this radio is tuned by hand. Put it on {ln.text()}.")
            return False
        if why:
            (self.ctx.error if "transmitting" in why else self.ctx.info)(
                f"Not tuned: {why}. {name} for {occ.window.name} is {ln.text()}.")
            self.status.setText(f"Not tuned: {why}. {name} is {ln.text()}.")
            return False
        self._say(f"Tuned to {name} for {occ.window.name}: {ln.text()}.")
        return True

    def _say(self, text: str) -> None:
        self.status.setText(text)
        self.ctx.info(text)

    def _remind(self, r: commplan.Reminder) -> None:
        quiet = remind_min(self.ctx) <= 0        # no warnings wanted: only say what AUTO TUNE did
        text = r.text
        if r.kind == "start":
            did = self._auto_tune(r.occ.window)
            if quiet and not did:
                return
            text += did
        elif quiet:
            return
        self.ctx.play_alert("message")
        self._say(text)

    def _auto_tune(self, w: commplan.Window) -> str:
        """At the start of a window, with AUTO TUNE on: the radio to PRIMARY. Returns what to add to
        the banner ("" = nothing was tried)."""
        ln = w.lines["primary"]
        if not self.ctx.settings.get("plan_auto_tune") or not ln.freq:
            return ""
        rig = self.ctx.rig
        if rig.connected and not rig.cat and not rig.state.ptt:
            return " This radio is tuned by hand: put it on PRIMARY yourself."
        why = self._put(ln)
        if why:
            return f" AUTO TUNE did not tune the radio: {why}."
        return " AUTO TUNE has put the radio on PRIMARY."
