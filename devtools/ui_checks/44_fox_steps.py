"""The FOX page's numbered steps in the real UI: step 1 the fox's frequency (typed, saved, or picked
from what the SCAN page found), step 2 where the hunter is, step 3 a bearing with a hand-held antenna
(a signal bar and a tone that rises with the signal), and the page fitting a 7-inch screen. Simulated
radio; the tone is a stand-in and no sound device is opened."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_fox_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import foxtone, timesync, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_fox import FoxFreqDialog, HandHeldDialog, parse_mhz
from hertzmes.ui.widgets import FormDialog

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()


class FakeStream:
    opened = []

    def __init__(self, speaker, fill):
        self.speaker, self.fill, self.open = speaker, fill, True
        FakeStream.opened.append(self)

    def stop(self):
        self.open = False

    def close(self):
        pass


foxtone.opener = FakeStream

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
ctx.bookmarks.put("Club fox", 146_430_000, "NFM")
ctx.activity.note(145_310_000.0, 12_000.0, 22.0, "Amateur 2 m", timesync.now())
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
    raise AssertionError("timed out: " + (what() if callable(what) else what))


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def in_dialog(kind, body, after=300):
    """Run body(dialog) once a window of that kind has opened (it blocks until answered)."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def tap(w, x, y):
    pos = QPoint(int(x), int(y))
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton,
                                              Qt.NoModifier))


assert parse_mhz("146.565") == 146_565_000 and parse_mhz(" 146,565 MHz ") == 146_565_000
win.show_page("FOX")
fp = win.stack.currentWidget()
pump(0.4)

# ---- nothing done yet: step 1 is the one outlined, and the page says what to do -------------------------------------------
assert fp.steps() == [False, False, False, False]
assert fp.freq_btn.text() == "1  THE FOX'S FREQUENCY" and fp.freq_btn.property("kind") == "primary"
assert fp.spot_btn.text() == "2  WHERE AM I" and fp.spot_btn.property("kind") != "primary"
assert "Follow the numbers" in fp.text.text() and "NO RECEIVER" in fp.bar.text
for w, what in ((fp.freq_btn, "1 FREQUENCY"), (fp.spot_btn, "2 WHERE AM I"), (fp.sweep_btn, "SWEEP"),
                (fp.held_btn, "HAND-HELD"), (fp.hand_btn, "TYPE ONE IN"), (fp.keep_btn, "KEEP IT"),
                (fp.delete_btn, "DELETE"), (fp.new_btn, "NEW HUNT")):
    inside(w, what)
assert fp.list.height() >= 44 and fp.answer.height() >= 50 and fp.map.height() >= 300
assert (win.width(), win.height()) == (853, 533)
win.grab().save(os.path.join(out, "fox_steps_start.png"))

# choosing a frequency with no receiver: said plainly
in_dialog(FoxFreqDialog, lambda d: (d.edit.setText("146.565"), d.ok.click()))
fp.freq_btn.click()
assert told("Connect the receiver on the RIG page first", "error")

# ---- step 1 with the radio connected: the window offers saved ones, SCAN's bookmarks and what SCAN found -----------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
seen = {}


def choose(dlg):
    seen["rows"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height() and dlg.ok.height() >= 44
    dlg.grab().save(os.path.join(out, "fox_frequency.png"))
    dlg.edit.setText("nonsense")
    dlg.ok.click()                                       # not a frequency: said, and the window stays
    assert dlg.isVisible() and told("A frequency in megahertz", "error")
    # a frequency of the operator's own, saved under a name
    dlg.edit.setText("147.555")
    in_dialog(FormDialog, lambda f: (f.edits["name"].setText("Saturday hunt"), f.accept()), 200)
    dlg.save_btn.click()
    seen["after_save"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    row = next(i for i, t in enumerate(seen["after_save"]) if "SCAN BOOKMARK: Club fox" in t)
    dlg.list.setCurrentRow(row)                          # a tap on a row puts it in the box
    assert dlg.edit.text() == "146.4300" and not dlg.del_btn.isEnabled()
    dlg.ok.click()


in_dialog(FoxFreqDialog, choose)
fp.freq_btn.click()
print("\n".join(seen["rows"]), flush=True)
assert seen["fits"] and len(seen["rows"]) == 4, seen
assert "SAVED: 2 m fox hunts" in seen["rows"][0] and "146.5650" in seen["rows"][0]
assert "SCAN BOOKMARK: Club fox" in seen["rows"][2] and "SCAN FOUND IT just now: Amateur 2 m" in seen["rows"][3]
assert any("147.5550  SAVED: Saturday hunt" in t for t in seen["after_save"]), seen["after_save"]
until(lambda: ctx.rig.state.freq == 146_430_000 and ctx.rig.state.mode == Mode.FM, 3,
      lambda: f"the receiver is on it, in FM: {ctx.rig.state.freq} {ctx.rig.state.mode}")
assert told("Hunting 146.4300 MHz. The receiver is on it.")
until(lambda: fp.freq_btn.text() == "✓ 1  146.4300 MHz FM", 2, lambda: fp.freq_btn.text())
assert fp.steps()[0] and fp.freq_btn.property("kind") != "primary" and fp.spot_btn.property("kind") == "primary"
assert [f["hz"] for f in ctx.settings.get("fox_freqs")] == [3_579_545, 146_565_000, 147_555_000]
# an 80 m fox sends Morse
fp.tune(3_579_545)
until(lambda: ctx.rig.state.freq == 3_579_545 and ctx.rig.state.mode == Mode.CW, 3, "80 m fox in CW")
fp.tune(146_430_000)
until(lambda: ctx.rig.state.mode == Mode.FM, 3, "back")

# ---- step 2: where am I ------------------------------------------------------------------------------------------
fp.map.view(37.1290, -84.0830, 13)
pump(0.3)
fp.spot_btn.click()
assert fp.spot_btn.text() == "2  NOW TAP THE MAP" and told("Now tap the map")
tap(fp.map, fp.map.width() / 2, fp.map.height() / 2)
assert fp.spot is not None and abs(fp.spot[0] - 37.1290) < 0.001 and not fp.spot_btn.isChecked()
assert fp.spot_btn.text() == "✓ 2  WHERE AM I: SET" and fp.steps()[:2] == [True, True]
assert fp.sweep_btn.property("kind") == "primary" and fp.held_btn.property("kind") == "primary"     # step 3 is next

# ---- step 3 with an antenna in the hand: the bar, the tone, the bearing ---------------------------------------------------
until(lambda: fp._level() is not None and "SIGNAL" in fp.bar.text, 3, lambda: fp.bar.text)
held = {}


def swing(dlg):
    held["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height() and dlg.ok.height() >= 44
    assert dlg.tone_btn.isChecked() and dlg.tone.running and len(FakeStream.opened) == 1
    level = {"db": 12.0}
    fp._level = lambda: level["db"]                      # the antenna is swung: weak, strong, weak again
    dlg._again()
    for db in (12.0, 18.0, 40.0, 30.0, 14.0):
        level["db"] = db
        dlg.tick()
        held.setdefault("pitches", []).append(round(dlg.tone.want_hz))
    held["bar"] = dlg.bar.text
    assert dlg.best == 40.0 and dlg.bar.peak == 1.0 and 0.0 < dlg.bar.frac < 0.2
    block = FakeStream.opened[0].fill(512)               # what the speaker is given: a tone, not silence
    assert len(block) == 512 and float(abs(block).max()) > 0.1
    dlg.grab().save(os.path.join(out, "fox_hand_held.png"))
    dlg.ok.click()                                       # no bearing typed yet
    assert dlg.isVisible() and told("0 to 360 degrees", "error")
    dlg.tone_btn.click()                                 # the tone can be switched off
    assert not dlg.tone.running and not FakeStream.opened[0].open and not ctx.settings.get("fox_tone")
    dlg.edit.setText("75")
    dlg.ok.click()


real_level = fp._level
in_dialog(HandHeldDialog, swing)
fp.held_btn.click()
fp._level = real_level
print("pitches while swinging:", held["pitches"], "|", held["bar"], flush=True)
assert held["fits"] and held["pitches"][2] == max(held["pitches"]) == 1800 and held["pitches"][0] == 300
assert held["pitches"][1] < held["pitches"][3] < held["pitches"][2]
assert held["bar"] == "SIGNAL 14 dB    STRONGEST 40 dB"
assert len(fp.hunt.bearings) == 1
b = fp.hunt.bearings[0]
assert b.bearing == 75.0 and b.by_hand and b.level_db == 40.0 and b.contrast_db == 28.0 and abs(b.lat - fp.spot[0]) < 1e-9
assert fp.list.count() == 1 and "075" in fp.list.item(0).text() and "Step 4: move" in fp.text.text()
assert fp.steps() == [True, True, True, False]
ctx.settings.set("fox_tone", True)

# ---- step 4: the same from somewhere else gives the fix --------------------------------------------------------------
in_dialog(FormDialog, lambda f: (f.edits["bearing"].setText("20"), f.edits["from"].setText("37.1000, -84.0300"), f.accept()))
fp.hand_btn.click()
assert len(fp.hunt.bearings) == 2 and fp.steps() == [True, True, True, True], fp.steps()
assert "THE BEARINGS CROSS AT" in fp.answer.text(), fp.answer.text()
pump(0.3)
assert (win.width(), win.height()) == (853, 533)
win.grab().save(os.path.join(out, "fox_steps_done.png"))
# a new hunt starts the numbers again (the receiver stays where it is)
in_dialog(type(None), lambda d: None) if False else None
from hertzmes.ui import pages_fox
pages_fox.confirm = lambda *a, **k: True
fp.new_btn.click()
assert not fp.hunt.bearings and fp.steps()[0] is False and fp.freq_btn.property("kind") == "primary"

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
