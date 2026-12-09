"""MORE > PLAN in the real UI: the comm plan (PACE). A window added by its form (the mistakes said in the
form, ENTER keeps it), NOW with its countdown on a clock the check moves, the reminder before a window and
at its start (also while another page shows), AUTO TUNE putting the simulated radio on PRIMARY, a tap on A
tuning it, a line that is only a note, the step reminder that does NOT retune, nothing tuned while the
radio transmits or with no radio, a radio tuned by hand, EXPORT to a scratch folder, CHANGE, DELETE, UTC.
Simulated radio only; no sound is played. About fifteen seconds."""
import tempfile
import os, sys, time, traceback
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_plan_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import alertsound, commplan, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_plan import PlanPage, PlanText, WindowDialog

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
alertsound.player = lambda samples, rate, speaker: None
beeps = []
QApplication.beep = staticmethod(lambda: beeps.append(1))       # the alert sound, when none was chosen

EST = timezone(timedelta(hours=-5))                  # "local" for this check, whatever the computer's zone is


def at(text, zone=EST):
    fmt = "%Y-%m-%d %H:%M:%S" if text.count(":") == 2 else "%Y-%m-%d %H:%M"
    return datetime.strptime(text, fmt).replace(tzinfo=zone).timestamp()


ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))


def pump(sec=0.2):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def until(cond, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out: " + what)


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def size_ok():
    assert win.width() == 853 and win.height() == 533, win.size()


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()}x{w.height()}"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def in_dialog(kind, body, after=300):
    """Run body(dialog) once a window of that kind has opened (it blocks until answered)."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def fits(dlg):
    assert dlg.width() <= 853 and dlg.height() <= 533, dlg.size()
    for w in dlg.findChildren(QPushButton) + dlg.findChildren(QLineEdit) + dlg.findChildren(QComboBox):
        if w.isVisible() and w.parent().metaObject().className() != "QComboBoxPrivateContainer":
            assert w.height() >= 44 and w.width() >= 44, (w.metaObject().className(), w.size())


# ---- the tile behind MORE, and the empty page ---------------------------------------------------------------------
size_ok()
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["PLAN"])
inside(tile, "the PLAN tile")
assert tile.text().startswith("PLAN")
win.grab().save(os.path.join(out, "more_tiles.png"))
tile.click()
pump(0.4)
pp = win.extra["PLAN"]
assert isinstance(pp, PlanPage) and win.stack.currentWidget() is pp
clock = [at("2026-12-07 07:20")]                     # a Monday morning
pp.clock = lambda: clock[0]
pp.plan.tz = EST
pp.folder = os.path.join(out, "exports")
from pathlib import Path
pp.folder = Path(pp.folder)
pp.tick()
size_ok()
for w in pp.findChildren(QPushButton) + pp.findChildren(QComboBox):
    inside(w, w.metaObject().className() + " " + getattr(w, "text", lambda: "")()[:20])
assert pp.now_name.text() == "NOTHING PLANNED" and "No windows yet" in pp.status.text()
assert not any(b.isEnabled() for b in pp.step_btns.values())
assert pp.auto_btn.text() == "AUTO TUNE: OFF" and not ctx.settings.get("plan_auto_tune")      # off until asked for
assert pp.remind.currentData() == 5 and pp.zone_btn.text() == "TIMES ARE: LOCAL"
win.grab().save(os.path.join(out, "plan_empty.png"))
pp.change()
assert told("Tap a window on the list first", "error")

# ---- a window added by the form: mistakes are said in the form, ENTER keeps it ---------------------------------------
seen = {}


def fill(dlg):
    fits(dlg)
    dlg.ok.click()
    assert "Give the window a name" in dlg.problem.text() and dlg.isVisible()
    dlg.name.setText("morning net")
    dlg.start.setText("7:61")
    dlg.ok.click()
    assert "When it starts" in dlg.problem.text()
    dlg.start.setText("0730")
    dlg.minutes.setText("60")
    dlg.step.setText("10")
    dlg.ok.click()
    assert "at least one line" in dlg.problem.text()
    dlg.freq["primary"].setText("7.230")
    dlg.mode["primary"].select_data("LSB")
    dlg.note["primary"].setText("the usual net")
    dlg.freq["alternate"].setText("abc")
    dlg.ok.click()
    assert "ALTERNATE: the frequency in megahertz" in dlg.problem.text()
    dlg.freq["alternate"].setText("3.985")
    dlg.mode["alternate"].select_data("LSB")
    dlg.freq["contingency"].setText("146,520")
    dlg.mode["contingency"].select_data("FM")
    dlg.note["contingency"].setText("simplex")
    dlg.note["emergency"].setText("cell phone")
    assert dlg.which.currentIndex() == 0                 # EVERY DAY: neither the days nor the date
    dlg.when.setCurrentIndex(1)
    assert dlg.which.currentIndex() == 1 and all(b.isVisible() and b.width() >= 44 for b in dlg.day_btns)
    dlg.grab().save(os.path.join(out, "plan_form_days.png"))
    dlg.ok.click()
    assert "Tap the days" in dlg.problem.text()
    dlg.when.setCurrentIndex(2)
    dlg.date.setText("next week")
    dlg.ok.click()
    assert "YEAR-MONTH-DAY" in dlg.problem.text()
    dlg.when.setCurrentIndex(0)
    fits(dlg)
    dlg.grab().save(os.path.join(out, "plan_form.png"))
    seen["form"] = dlg.size()
    QTest.keyClick(dlg.note["emergency"], Qt.Key_Return)      # a hardware keyboard: ENTER keeps it


in_dialog(WindowDialog, fill)
pp.add_btn.click()
pump(0.3)
assert "form" in seen, "the form never opened"
assert [w.name for w in pp.plan.windows] == ["MORNING NET"]
w = pp.plan.windows[0]
assert (w.start, w.minutes, w.step_min, w.repeat) == (450, 60, 10, commplan.DAILY)
assert w.lines["contingency"].freq == 146_520_000 and w.lines["emergency"].text() == "cell phone"
assert os.path.exists(os.path.join(home, "commplan.json"))
assert pp.list.count() == 1 and "MORNING NET   EVERY DAY 07:30 LOCAL, 60 MIN" in pp.list.item(0).text()
assert "P 7.230   A 3.985   C 146.520   E cell phone" in pp.list.item(0).text()
size_ok()

# ESC leaves the form without keeping anything
in_dialog(WindowDialog, lambda dlg: QTest.keyClick(dlg, Qt.Key_Escape))
pp.add_btn.click()
pump(0.2)
assert len(pp.plan.windows) == 1

# ---- NOW: the next window and its countdown -------------------------------------------------------------------------
pp.tick()
assert pp.now_cap.text() == "NEXT" and pp.now_name.text() == "MORNING NET"
assert pp.now_when.text() == "TODAY 07:30 to 08:30 LOCAL" and pp.count.text() == "STARTS IN 0:10:00"
clock[0] += 61
pp.tick()
assert pp.count.text() == "STARTS IN 0:08:59"
assert pp.step_btns["primary"].text() == "P    7.230 MHz LSB\nPRIMARY: the usual net"
assert pp.step_btns["emergency"].text() == "E    cell phone\nEMERGENCY: NOT A RADIO FREQUENCY"
assert all(b.isEnabled() for b in pp.step_btns.values())
assert not told("COMM PLAN") and not beeps           # nine minutes to go: no reminder yet
size_ok()
win.grab().save(os.path.join(out, "plan_next.png"))

# ---- the reminder five minutes before: a banner and the alert sound, once ---------------------------------------------
clock[0] = at("2026-12-07 07:25:01")
pp.tick()
assert told("COMM PLAN: MORNING NET starts in 5 minutes (07:30 LOCAL). PRIMARY: 7.230 MHz LSB, the usual net.")
assert len(beeps) == 1 and win.banner.isVisible() and "starts in 5 minutes" in win.banner_text.text()
pp.tick()
clock[0] += 30
pp.tick()
assert len(told("starts in")) == 1 and len(beeps) == 1
size_ok()
win.grab().save(os.path.join(out, "plan_reminder.png"))

# ---- at the start, with AUTO TUNE on, the simulated radio goes to PRIMARY ----------------------------------------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
assert ctx.rig.state.freq != 7_230_000
pp.auto_btn.click()
assert ctx.settings.get("plan_auto_tune") is True and pp.auto_btn.text() == "AUTO TUNE: ON"
clock[0] = at("2026-12-07 07:30:00") + 0.5
pp.tick()
assert told("COMM PLAN: MORNING NET starts now.") and told("AUTO TUNE has put the radio on PRIMARY")
until(lambda: ctx.rig.state.freq == 7_230_000 and ctx.rig.state.mode == Mode.LSB, 5, "the radio on PRIMARY")
assert len(beeps) == 2 and not ctx.rig.state.ptt
assert pp.now_cap.text() == "ON NOW" and pp.now_when.text() == "07:30 to 08:30 LOCAL"
assert pp.count.text() == "ENDS IN 1:00:00" and pp.by_clock.text() == "BY THE CLOCK: PRIMARY, NEXT STEP IN 0:10:00"
assert pp.step_btns["primary"].property("kind") == "primary" and not pp.step_btns["alternate"].property("kind")
size_ok()
win.grab().save(os.path.join(out, "plan_on_now.png"))

# ---- a tap on A tunes the radio; a line that is only a note says so ---------------------------------------------------
pp.step_btns["alternate"].click()
until(lambda: ctx.rig.state.freq == 3_985_000 and ctx.rig.state.mode == Mode.LSB, 5, "the radio on ALTERNATE")
assert told("Tuned to ALTERNATE for MORNING NET: 3.985 MHz LSB.")
pp.step_btns["emergency"].click()
pump(0.6)
assert told("EMERGENCY for MORNING NET: cell phone. That is not a radio frequency") and ctx.rig.state.freq == 3_985_000

# ---- when a step's minutes are up it is suggested, and the radio is left where it is -----------------------------------
clock[0] = at("2026-12-07 07:40:01")
pp.tick()
assert told("the 10 minutes for PRIMARY are up. If you are not through, go to ALTERNATE: 3.985 MHz LSB.")
assert len(beeps) == 3
pp.step_btns["contingency"].click()
until(lambda: ctx.rig.state.freq == 146_520_000 and ctx.rig.state.mode == Mode.FM, 5, "the radio on CONTINGENCY")
clock[0] = at("2026-12-07 07:50:01")
pp.tick()
pump(0.8)
assert told("go to CONTINGENCY") and ctx.rig.state.freq == 146_520_000
pp.step_btns["primary"].click()
until(lambda: ctx.rig.state.freq == 7_230_000, 5, "back on PRIMARY")
clock[0] = at("2026-12-07 08:00:01")
pp.tick()
pump(0.8)
assert told("go to EMERGENCY: cell phone") and ctx.rig.state.freq == 7_230_000       # suggested, never retuned
assert pp.by_clock.text() == "BY THE CLOCK: EMERGENCY" and pp.step_btns["emergency"].property("kind") == "primary"
assert pp.count.text() == "ENDS IN 0:29:59"

# ---- nothing is tuned while the radio transmits -----------------------------------------------------------------------
ctx.rig.set_ptt(True)
until(lambda: ctx.rig.state.ptt, 5, "the simulated radio keyed")
pp.step_btns["alternate"].click()
pump(0.8)
assert told("Not tuned: the radio is transmitting", "error") and ctx.rig.state.freq == 7_230_000
ctx.rig.set_ptt(False)
until(lambda: not ctx.rig.state.ptt, 5, "the simulated radio unkeyed")

# ---- the reminder comes whichever page is showing; AUTO TUNE again the next morning -------------------------------------
win.show_page("LOG")
pump(0.3)
assert not pp.isVisible()
before = len(beeps)
clock[0] = at("2026-12-08 07:26:00")
pp.tick()
assert told("starts in 4 minutes") and len(beeps) == before + 1 and win.banner.isVisible()
ctx.rig.set_ptt(True)
until(lambda: ctx.rig.state.ptt, 5, "keyed again")
ctx.rig.set_freq(14_074_000)
clock[0] = at("2026-12-08 07:30:01")
pp.tick()
pump(0.8)
assert told("AUTO TUNE did not tune the radio: the radio is transmitting.") and ctx.rig.state.freq != 7_230_000
ctx.rig.set_ptt(False)
until(lambda: not ctx.rig.state.ptt, 5, "unkeyed again")
size_ok()

# ---- no warning wanted: nothing is said before, and at the start only what AUTO TUNE did --------------------------------
win.show_page("PLAN")
pump(0.3)
pp.remind.setCurrentIndex(pp.remind.findData(0))
pp.remind.activated.emit(pp.remind.currentIndex())
assert ctx.settings.get("plan_remind_min") == 0
said = len(notes)
clock[0] = at("2026-12-09 07:28:00")
pp.tick()
clock[0] = at("2026-12-09 07:30:01")
pp.tick()
new = [t for _l, t in notes[said:]]
assert len(new) == 1 and "starts now" in new[0] and "AUTO TUNE has put the radio on PRIMARY" in new[0], new
until(lambda: ctx.rig.state.freq == 7_230_000, 5, "the radio on PRIMARY again")
pp.auto_btn.click()
assert ctx.settings.get("plan_auto_tune") is False
said = len(notes)
clock[0] = at("2026-12-10 07:30:01")
pp.tick()
clock[0] = at("2026-12-10 07:40:01")
pp.tick()
assert len(notes) == said                            # no warnings and no AUTO TUNE: silence
pp.remind.setCurrentIndex(pp.remind.findData(5))
pp.remind.activated.emit(pp.remind.currentIndex())

# ---- with no radio, and with a radio tuned by hand ---------------------------------------------------------------------
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 5, "radio disconnected")
pp.step_btns["alternate"].click()
assert told("Not tuned: no radio is connected. ALTERNATE for MORNING NET is 3.985 MHz LSB.")
ht = Preset("HANDHELD", "manual", ptt="none")
ctx.presets.put(ht)
ctx.presetsChanged.emit()
ctx.rig.connect_preset(ht)
until(lambda: ctx.rig.connected and ctx.rig.preset.name == "HANDHELD", 5, "the hand-tuned radio connected")
assert not ctx.rig.cat
pp.step_btns["contingency"].click()
assert told("CONTINGENCY: this radio is tuned by hand. Put it on 146.520 MHz FM, simplex.")
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 5, "hand-tuned radio disconnected")
size_ok()

# ---- EXPORT: the table on screen and in a file in the scratch folder -----------------------------------------------------
def read_table(dlg):
    fits(dlg)
    text = dlg.view.toPlainText()
    assert text.startswith("COMMUNICATIONS PLAN (PACE)   STATION N0ABC")
    assert "MORNING NET:  EVERY DAY 07:30 LOCAL, 60 MIN, 10 MIN A STEP" in text
    assert "  E EMERGENCY    -              -        cell phone" in text
    assert "Written to " in dlg.where.text() and str(pp.folder) in dlg.where.text()
    dlg.grab().save(os.path.join(out, "plan_export.png"))
    seen["table"] = text
    dlg.accept()


in_dialog(PlanText, read_table)
pp.export_btn.click()
pump(0.3)
assert "table" in seen and pp.last_export is not None and pp.last_export.parent == pp.folder
assert pp.last_export.read_text(encoding="utf-8") == seen["table"]
assert pp.last_export.name == "comm-plan-20261210-124001.txt"       # named by the station clock, UTC

# ---- CHANGE (also by a double tap), a dated window, TIMES ARE: UTC, DELETE ------------------------------------------------
def to_evening(dlg):
    assert dlg.name.text() == "MORNING NET" and dlg.start.text() == "07:30" and dlg.freq["primary"].text() == "7.230"
    assert dlg.mode["contingency"].currentData() == "FM" and dlg.note["emergency"].text() == "cell phone"
    dlg.name.setText("Evening Net")
    dlg.start.setText("19:00")
    dlg.when.setCurrentIndex(1)
    dlg.day_btns[0].click()
    dlg.day_btns[3].click()
    dlg.grab().save(os.path.join(out, "plan_form_change.png"))
    dlg.ok.click()


pp.list.setCurrentRow(0)
in_dialog(WindowDialog, to_evening)
pp.change_btn.click()
pump(0.3)
w2 = pp.plan.windows[0]
assert w2.uid == w.uid and w2.name == "EVENING NET" and w2.days == [0, 3] and w2.repeat == commplan.DAYS
assert "EVENING NET   MON THU 19:00 LOCAL" in pp.list.item(0).text() and pp.list.currentRow() == 0


def exercise(dlg):
    dlg.name.setText("exercise")
    dlg.start.setText("09:00")
    dlg.when.setCurrentIndex(2)
    dlg.date.setText("12/12/2026")
    dlg.note["primary"].setText("repeater 146.940")
    dlg.ok.click()


in_dialog(WindowDialog, exercise)
pp.add_btn.click()
pump(0.3)
assert [x.name for x in pp.plan.windows] == ["EVENING NET", "EXERCISE"] and pp.plan.windows[1].date == "2026-12-12"
pp.tick()                                            # Thursday 10 December, 07:40 local
assert pp.now_cap.text() == "NEXT" and pp.now_name.text() == "EVENING NET"
assert pp.now_when.text() == "TODAY 19:00 to 20:00 LOCAL" and pp.count.text() == "STARTS IN 11:19:59"
assert pp.step_btns["primary"].property("kind") in ("", None)       # nothing is on: no step is outlined
clock[0] = at("2026-12-10 20:30")
pp.tick()
assert pp.now_name.text() == "EXERCISE" and pp.now_when.text() == "SAT 12 DEC 09:00 to 10:00 LOCAL"
assert pp.count.text() == "STARTS IN 1 DAY 12:30:00"
assert pp.step_btns["primary"].text() == "P    repeater 146.940\nPRIMARY: NOT A RADIO FREQUENCY"
assert not pp.step_btns["alternate"].isEnabled()

in_dialog(QDialog, lambda dlg: dlg.accept())         # "read every window's time as UTC from now on?"
pp.zone_btn.click()
pump(0.3)
assert pp.plan.clock == commplan.UTC and pp.zone_btn.text() == "TIMES ARE: UTC"
assert "EVENING NET   MON THU 19:00 UTC" in pp.list.item(0).text()
pp.tick()                                            # 20:30 local is 01:30 UTC on Friday: the exercise is 31.5 h off
assert pp.now_when.text() == "TOMORROW 09:00 to 10:00 UTC" and pp.count.text() == "STARTS IN 1 DAY 7:30:00"
in_dialog(QDialog, lambda dlg: dlg.reject())
pp.zone_btn.click()
pump(0.3)
assert pp.plan.clock == commplan.UTC                 # CANCEL leaves it

# the night theme: red only, and still 853 x 533
ctx.set("theme", "night")
pump(0.4)
size_ok()
win.grab().save(os.path.join(out, "plan_night.png"))
ctx.set("theme", "tactical")
pump(0.3)
size_ok()

pp.list.setCurrentRow(1)
in_dialog(QDialog, lambda dlg: dlg.reject())
pp.del_btn.click()
pump(0.3)
assert len(pp.plan.windows) == 2
in_dialog(QDialog, lambda dlg: dlg.accept())
pp.del_btn.click()
pump(0.3)
assert [x.name for x in pp.plan.windows] == ["EVENING NET"] and pp.list.count() == 1

# what was stored is what a new start of the program reads
again = commplan.Plan()
assert again.clock == commplan.UTC and [x.to_dict() for x in again.windows] == [x.to_dict() for x in pp.plan.windows]
size_ok()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
