"""The band plan on the LOG page: the drop-down between the contact count and EDIT, the window it
opens (the band as a bar and a list, for the license class chosen in SETUP > STATION), and how the
plan changes with the license."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_plan_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.ui.bandplan_ui import BandPlanDialog
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.notify.connect(lambda t, l: print("NOTE", l, t, flush=True))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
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


def inside(w, what):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible() and w.height() >= 44, f"{what}: {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m and tl.x() + w.width() <= win.width() - m \
        and tl.y() + w.height() <= win.height() - m, f"{what} at {tl.x()},{tl.y()} size {w.width()}x{w.height()}"


def open_plan(band, body):
    """Choose a band in the LOG page's box; `body(dialog)` runs inside the window it opens."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, BandPlanDialog) and w.isVisible())
        body(dlg)
        dlg.accept()
    QTimer.singleShot(300, run)
    lp.plan.setCurrentIndex(lp.plan.findData(band))
    lp.plan.activated.emit(lp.plan.currentIndex())


def lines(dlg):
    return [dlg.rows.item(i).text() for i in range(dlg.rows.count())]


win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")

# ---- SETUP > STATION: the license class ---------------------------------------------------------------------------
win.show_page("SETUP")
from hertzmes.ui.pages_setup import StationTab
st = win.setup_page.findChild(StationTab)
win.setup_page.tabs.setCurrentWidget(st)
pump(0.3)
inside(st.license, "LICENSE CLASS")
assert st.license.currentData() == "" and [st.license.itemText(i) for i in range(st.license.count())] == \
    ["NOT SET (SHOW EVERYTHING)", "NOVICE", "TECHNICIAN", "GENERAL", "ADVANCED", "AMATEUR EXTRA"]
win.grab().save(os.path.join(out, "plan_setup.png"))

# ---- LOG: the box sits between the count and EDIT -------------------------------------------------------------------
win.show_page("LOG")
lp = win.stack.currentWidget()
pump(0.3)
edit = next(b for b in lp.findChildren(QPushButton) if b.text() == "EDIT")
inside(lp.plan, "BAND PLAN box")
for b in lp.findChildren(QPushButton):
    if b.isVisible():
        inside(b, b.text())
x_info, x_plan, x_edit = (w.mapTo(win, QPoint(0, 0)).x() for w in (lp.info, lp.plan, edit))
assert x_info < x_plan < x_edit and lp.plan.currentText() == "BAND PLAN"
assert [lp.plan.itemText(i) for i in range(lp.plan.count())][:7] == ["BAND PLAN", "160 m", "80 m", "60 m", "40 m",
                                                                    "30 m", "20 m"]
win.grab().save(os.path.join(out, "plan_log.png"))


# no license chosen yet: the whole band, and a line saying where to choose
def not_set(dlg):
    assert dlg.title.text() == "20 m BAND PLAN   ·   LICENSE NOT SET: EVERYTHING SHOWN"
    assert dlg.width() <= win.width() - 20 and dlg.height() <= win.height() - 20
    assert lines(dlg)[0].startswith("14.000 – 14.070    CW") and "THE RADIO IS HERE" in lines(dlg)[1]   # the simulator is on 14.074
    assert "Choose your license class in SETUP > STATION" in dlg.note.text()
    assert dlg.bar.radio_hz == 14_074_000


open_plan("20 m", not_set)
assert lp.plan.currentText() == "BAND PLAN"                      # the box goes back to its caption

# ---- a General license -------------------------------------------------------------------------------------------------
st.license.setCurrentIndex(st.license.findData("general"))
st.license.activated.emit(st.license.currentIndex())
assert ctx.settings.get("license_class") == "general"


def general(dlg):
    got = lines(dlg)
    print("\n".join(got), flush=True)
    assert dlg.title.text() == "20 m BAND PLAN   ·   GENERAL"
    assert got[0].startswith("14.025 – 14.070    CW")
    assert got[1].startswith("14.070 – 14.0995    DIGITAL") and "THE RADIO IS HERE" in got[1]
    assert any(g.startswith("14.225 – 14.350    PHONE") for g in got)
    assert "14.000 – 14.025    NOT ON THIS LICENSE    Amateur Extra only" in got
    assert "14.175 – 14.225    NOT ON THIS LICENSE    Advanced and Amateur Extra only" in got
    assert got[-1].startswith("WHERE TO LOOK:") and "14.074 FT8" in got[-1] and "14.230 SSTV" in got[-1]
    assert len(dlg.bar.plan.closed) == 3 and "Choose your license" not in dlg.note.text()
    dlg.grab().save(os.path.join(out, "plan_20m_general.png"))
    for b in (dlg.prev_btn, dlg.next_btn):
        assert b.height() >= 44
    assert (dlg.prev_btn.text(), dlg.next_btn.text()) == ("◄  30 m", "17 m  ►")
    dlg.next_btn.click()                                         # on to the next band without closing
    assert dlg.title.text().startswith("17 m BAND PLAN") and lines(dlg)[0].startswith("18.068 – 18.100    CW")
    dlg.prev_btn.click()
    dlg.prev_btn.click()
    assert dlg.title.text().startswith("30 m BAND PLAN") and "200 W PEP" in dlg.note.text()


open_plan("20 m", general)

# ---- a Technician: Morse only on 80 m, nothing on 20 m, everything on 2 m ----------------------------------------------
ctx.set("license_class", "technician")


def tech_80(dlg):
    got = lines(dlg)
    assert dlg.title.text().endswith("TECHNICIAN") and got[0].startswith("3.525 – 3.600    CW    CW only on this license")
    assert not any(g.startswith("WHERE TO LOOK") for g in got)   # FT8 and SSTV there are not a Technician's
    assert any("General, Advanced and Amateur Extra only" in g for g in got)


def tech_20(dlg):
    assert "A Technician license has no privileges on 20 m." in dlg.note.text()
    assert lines(dlg) == ["14.000 – 14.025    NOT ON THIS LICENSE    Amateur Extra only",
                          "14.025 – 14.150    NOT ON THIS LICENSE    General, Advanced and Amateur Extra only",
                          "14.150 – 14.175    NOT ON THIS LICENSE    Amateur Extra only",
                          "14.175 – 14.225    NOT ON THIS LICENSE    Advanced and Amateur Extra only",
                          "14.225 – 14.350    NOT ON THIS LICENSE    General, Advanced and Amateur Extra only"]


def tech_2m(dlg):
    got = lines(dlg)
    assert got[0].startswith("144.000 – 144.100    CW") and any("146.520 is the national calling" in g for g in got)
    assert "146.520 FM simplex calling" in got[-1]
    dlg.grab().save(os.path.join(out, "plan_2m_technician.png"))


open_plan("80 m", tech_80)
open_plan("20 m", tech_20)
open_plan("2 m", tech_2m)

# the night theme keeps it red
ctx.set("theme", "night")
open_plan("40 m", lambda dlg: dlg.grab().save(os.path.join(out, "plan_night.png")))
ctx.set("theme", "tactical")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
