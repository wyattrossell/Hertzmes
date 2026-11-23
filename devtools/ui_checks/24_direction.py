"""FIND DIRECTION on the ROTOR page: the simulated rotator is turned through a circle while the SDR
receiver (the stand-in HackRF program) measures; the signal strength is made to depend on the bearing
as a directional antenna would, and the answer is checked."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_df_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import df, sdr
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_track import DirectionFinder

FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="146520000", FAKE_HACKRF_PACE="1")
SOURCE = 130.0                                       # where the pretend transmitter is

# quicker steps than the real thing, and an antenna pattern laid over what the receiver reads
RealSurvey = df.Survey
class QuickSurvey(RealSurvey):
    def __init__(self):
        super().__init__(step=30, settle_s=0.3, dwell_s=0.5)

    def update(self, now, az, level_db):
        off = abs((az - SOURCE + 180) % 360 - 180)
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
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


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


win.show_page("ROTOR")
rp = win.stack.currentWidget()
assert rp.find_btn.isVisible() and rp.find_btn.height() >= 44
rp.find_btn.click()                                  # nothing connected: it says what it needs
assert told("connect the rotator first")
win.setup_page.rotor.kind.select_data("sim")
win.setup_page.rotor._toggle()
until(lambda: ctx.rotor.connected, 3, "simulated rotator")
rp.find_btn.click()
assert told("connect one on the RIG page")
rx_preset = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(rx_preset)
ctx.rig.connect_preset(rx_preset)
until(lambda: ctx.rig.connected and ctx.rig.state.freq == 146_520_000, 3, "SDR receiver on the signal")

result = {}

def drive():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, DirectionFinder) and w.isVisible())
    assert "146.5200 MHz NFM" in dlg.text.text() and dlg.go_btn.text() == "START"
    assert dlg.width() <= win.width() - 30 and dlg.height() <= win.height() - 30
    until(lambda: ctx.sdr.connected, 8, "the window keeps the receiver running")
    dlg.go_btn.click()
    assert dlg.go_btn.text() == "STOP"
    until(lambda: len(dlg.survey.readings) >= 3, 60, "measuring")
    assert "Measuring:" in dlg.text.text()
    dlg.grab().save(os.path.join(out, "direction_running.png"))
    until(lambda: dlg.survey.state == "done", 150, "the circle was completed")
    bearing, contrast = dlg.survey.result()
    print("bearing %.1f, contrast %.1f dB: %s" % (bearing, contrast, dlg.text.text()), flush=True)
    assert abs(bearing - SOURCE) < 8 and contrast > 15 and len(dlg.survey.readings) == 12
    assert "Strongest toward" in dlg.text.text() and "south-east" in dlg.text.text()
    assert dlg.rose.peak == bearing and dlg.go_btn.text() == "START"
    until(lambda: abs(ctx.rotor.az - round(bearing)) <= 3, 40, "the antenna was turned to the answer")
    dlg.grab().save(os.path.join(out, "direction_done.png"))
    dlg.go_btn.click()                               # a second run, stopped half way
    until(lambda: len(dlg.survey.readings) >= 1, 60, "second run measuring")
    dlg.go_btn.click()
    assert dlg.survey.state == "idle" and dlg.text.text() == "Stopped."
    result["ok"] = True
    dlg.reject()

QTimer.singleShot(400, drive)
rp.find_btn.click()
assert result.get("ok")
until(lambda: not ctx.sdr.running, 4, "the receiver was let go when the window closed")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
