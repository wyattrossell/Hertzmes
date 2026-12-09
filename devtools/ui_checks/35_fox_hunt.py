"""The FOX page: a sweep with the simulated rotator and a stand-in SDR receiver finds the bearing, it
is kept with the place it was taken from, a second bearing from another place crosses the first, and
the distance and direction to the crossing are given. Also bearings put in by hand, MY SPOT, and what
the page says when it cannot give a fix. Nothing real is turned and no real receiver is opened."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_fox_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import df, foxhunt, sdr
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.widgets import FormDialog

FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="146565000", FAKE_HACKRF_PACE="1")
FIRST = (37.1290, -84.0830)                          # where the hunt starts: London, Kentucky
FOX = foxhunt.ahead(*FIRST, 60.0, 5000.0)            # the hidden transmitter: five kilometres off, toward 060
SECOND = foxhunt.ahead(*FIRST, 150.0, 4000.0)        # the second stop: four kilometres across that line
truth = {"from": FIRST}

# quicker steps than the real thing, and an antenna pattern laid over what the receiver reads: strongest
# toward the transmitter from wherever the hunter now is
RealSurvey = df.Survey
class QuickSurvey(RealSurvey):
    def __init__(self):
        super().__init__(step=30, settle_s=0.3, dwell_s=0.5)

    def update(self, now, az, level_db):
        _d, toward = foxhunt.distance_bearing(*truth["from"], *FOX)
        off = abs((az - toward + 180) % 360 - 180)
        return super().update(now, az, level_db - min(30.0, 12.0 * (off / 40.0) ** 2))
df.Survey = QuickSurvey

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("sdr_kind", "hackrf")
ctx.sdr._make = lambda: sdr.HackRf(FAKE)             # before anything can start a real hackrf_transfer
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77xd")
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


def told(word, level="error"):
    return [t for l, t in notes if l == level and word in t]


def answer(action, fill=None):
    def press():
        shown = [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()]
        dlg = next((w for w in shown if isinstance(w, FormDialog)), shown[0])
        for key, text in (fill or {}).items():
            dlg.edits[key].setText(text)
        dlg.accept()
    QTimer.singleShot(300, press)
    action()


def tap_map(lat, lon):
    pt = fp.map.xy(lat, lon)
    QTest.mouseClick(fp.map, Qt.LeftButton, pos=QPoint(round(pt.x()), round(pt.y())))
    pump(0.2)


# ---- reached from MORE, and everything on it within reach of a finger -----------------------------------------------
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["FOX"])
assert tile.isVisible() and tile.height() >= 56 and "FIND A HIDDEN TRANSMITTER" in tile.text()
last = win.nav.button(win.page_index["SETUP"])
assert last.mapTo(win, QPoint(0, 0)).y() + last.height() <= win.height() - m, "a MORE tile runs off the screen"
tile.click()
pump(0.4)
fp = win.fox_page
assert win.stack.currentWidget() is fp
for w in fp.findChildren(QPushButton):
    p = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible() and w.height() >= 44 and p.x() >= m and p.x() + w.width() <= win.width() - m \
        and p.y() + w.height() <= win.height() - m, (w.text(), p, w.size())
assert "TOO ROUGH" in fp.where.text() and "No bearings kept yet" in fp.answer.text()      # only the grid square so far
assert not fp.keep_btn.isEnabled() and fp.sweep_btn.text() == "SWEEP FOR A BEARING"

# ---- it says what it needs -------------------------------------------------------------------------------------------
fp.sweep_btn.click()
assert told("connect the rotator first")
win.setup_page.rotor.kind.select_data("sim")
win.setup_page.rotor._toggle()
until(lambda: ctx.rotor.connected, 3, "simulated rotator")
fp.sweep_btn.click()
assert told("needs something that measures the signal")
rx_preset = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(rx_preset)
ctx.rig.connect_preset(rx_preset)
until(lambda: ctx.rig.connected, 3, "SDR receiver")
ctx.rig.set_freq(146_565_000)
until(lambda: ctx.rig.state.freq == 146_565_000, 3, "on the fox's frequency")

# ---- MY SPOT: a tap on the map says exactly where the hunter is -------------------------------------------------------
fp.map.view(*FIRST, 13)
pump(0.3)
tap_map(*FIRST)                                      # MY SPOT is not on: a tap does nothing
assert fp.spot is None
fp.spot_btn.click()
assert told("Now tap the map where you are standing", "info")
tap_map(*FIRST)
assert fp.spot is not None and foxhunt.distance_bearing(*fp.spot, *FIRST)[0] < 25 and not fp.spot_btn.isChecked()
assert "from your tap on the map" in fp.where.text() and "37.129" in fp.where.text()

# ---- the first sweep --------------------------------------------------------------------------------------------------
fp.sweep_btn.click()
assert fp.sweep_btn.text() == "STOP"
until(lambda: ctx.sdr.connected, 8, "the page keeps the receiver running")
until(lambda: len(fp.survey.readings) >= 3, 60, "measuring")
assert "Sweeping:" in fp.text.text() and "signal" in fp.signal.text() and fp.map.readings
win.grab().save(os.path.join(out, "fox_sweeping.png"))
until(lambda: fp.survey.state == "done", 150, "once round")
bearing, contrast, peak = fp.result
print("first bearing %.1f (true 60), contrast %.1f dB: %s" % (bearing, contrast, fp.text.text()), flush=True)
assert abs(bearing - 60.0) < 8 and contrast > 15 and "Strongest toward" in fp.text.text() and "KEEP IT" in fp.text.text()
assert fp.keep_btn.isEnabled()
fp.keep_btn.click()
pump(0.3)
assert len(fp.hunt.bearings) == 1 and fp.list.count() == 1 and fp.list.item(0).text().startswith("1  0")
assert "Bearing 1 kept" in fp.text.text() and not fp.keep_btn.isEnabled()
assert "move a good way to one side" in fp.answer.text() and fp.map.fix is None      # one bearing: a direction, no distance
win.grab().save(os.path.join(out, "fox_one_bearing.png"))

# ---- the second stop: four kilometres across the line -------------------------------------------------------------------
truth["from"] = SECOND
fp.map.view(*SECOND, 13)
pump(0.3)
fp.spot_btn.click()
tap_map(*SECOND)
assert foxhunt.distance_bearing(*fp.spot, *SECOND)[0] < 25
fp.sweep_btn.click()
until(lambda: fp.survey.state == "done", 150, "second sweep")
want = foxhunt.distance_bearing(*SECOND, *FOX)[1]
print("second bearing %.1f (true %.1f)" % (fp.result[0], want), flush=True)
assert abs(fp.result[0] - want) < 8
fp.keep_btn.click()
pump(0.4)
fix = fp.map.fix
off = foxhunt.distance_bearing(fix.lat, fix.lon, *FOX)[0]
to_fox = foxhunt.distance_bearing(*SECOND, *FOX)[0]
print(fp.answer.text(), "| really %.0f m away; the fix is %.0f m off" % (to_fox, off), flush=True)
assert off < 1500 and off < 2.5 * fix.error_m                     # the crossing is near the transmitter, and admits its doubt
assert "THE BEARINGS CROSS AT 37.1" in fp.answer.text() and "from you, toward" in fp.answer.text()
assert "from 2 bearings" in fp.answer.text() and " mi (" in fp.answer.text()
view = fp.map.rect()
for lat, lon in (FIRST, SECOND, (fix.lat, fix.lon)):              # ALL was applied: both stops and the crossing are in view
    assert view.contains(fp.map.xy(lat, lon).toPoint())
win.grab().save(os.path.join(out, "fox_fix.png"))
on_disk = foxhunt.Hunt()                                          # kept on disk as it goes
assert len(on_disk.bearings) == 2 and on_disk.bearings[1].level_db is not None

# ---- a bearing by hand, from somewhere else again ------------------------------------------------------------------------
third = foxhunt.ahead(*FIRST, 330.0, 3500.0)
answer(fp.hand_btn.click, {"bearing": "north", "from": ""})
pump(0.3)
assert told("A bearing from 0 to 360") and len(fp.hunt.bearings) == 2
answer(fp.hand_btn.click, {"bearing": "%.0f" % foxhunt.distance_bearing(*third, *FOX)[1],
                           "from": "%.5f, %.5f" % third})
pump(0.3)
assert len(fp.hunt.bearings) == 3 and fp.hunt.bearings[2].by_hand and "hand" in fp.list.item(2).text()
better = fp.map.fix
assert "from 3 bearings" in fp.answer.text() and better.error_m < fix.error_m
assert foxhunt.distance_bearing(better.lat, better.lon, *FOX)[0] < 1000

# ---- deleting, and a new hunt ------------------------------------------------------------------------------------------------
fp.list.setCurrentRow(2)
assert fp.map.chosen_row == 2
delete = next(b for b in fp.findChildren(QPushButton) if b.text() == "DELETE")
delete.click()
assert len(fp.hunt.bearings) == 2 and "from 2 bearings" in fp.answer.text()
new = next(b for b in fp.findChildren(QPushButton) if b.text() == "NEW HUNT")
answer(new.click)
pump(0.3)
assert fp.hunt.bearings == [] and fp.map.fix is None and fp.list.count() == 0 and foxhunt.Hunt().bearings == []

# leaving the page stops a sweep and lets the receiver go
fp.sweep_btn.click()
until(lambda: fp.survey.state in ("turning", "settling", "measuring"), 5, "a sweep under way")
win.show_page("RIG")
pump(0.3)
assert fp.survey.state == "idle" and fp.sweep_btn.text() == "SWEEP FOR A BEARING" and not fp._listening

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
