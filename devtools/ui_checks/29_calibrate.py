"""SETUP > SDR > CALIBRATE: the frequency error measured on a time station's carrier and corrected, with a
pretend receiver whose crystal is 4 ppm fast. Run twice: once with a receiver that counts the correction
one way, once with one that counts it the other way (the window has to find out which)."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_cal_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import sdr
from hertzmes.rig import Mode
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_setup import CalibrateDialog

CRYSTAL_PPM = 4.0                                   # the pretend receiver's crystal runs this fast


class PretendReceiver:
    """A receiver hearing WWV's carrier on exactly 10 MHz, its own crystal CRYSTAL_PPM out, the correction
    counted the usual way or the other way round."""

    tuner = "pretend"
    min_hz, max_hz = 1_000_000, 2_000_000_000
    inverted = False

    def __init__(self):
        self.freq, self.ppm, self.n = 0, 0, 0
        self.rng = np.random.default_rng(1)

    def open(self): pass
    def close(self): pass
    def set_rate(self, hz): pass
    def set_gain(self, db): pass

    def set_ppm(self, ppm):
        self.ppm = ppm

    def set_freq(self, hz):
        self.freq = hz

    def read(self, n):
        time.sleep(n / sdr.RATE / 4)                 # four times faster than real time
        left = (CRYSTAL_PPM + self.ppm if self.inverted else CRYSTAL_PPM - self.ppm) * 1e-6
        tuned = self.freq * (1 + left)               # where the receiver really is
        t = (self.n + np.arange(n)) / sdr.RATE
        self.n += n
        f = 10_000_000 - tuned                       # WWV, as it lands in the samples
        x = 0.3 * np.exp(2j * np.pi * f * t) if abs(f) < sdr.RATE / 2 else 0
        return (x + 0.03 * (self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n))).astype(np.complex64)


app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.sdr._make = PretendReceiver                      # before anything can start a real receiver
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


win.show_page("SETUP")
tab = win.setup_page.sdr_tab
win.setup_page.tabs.setCurrentWidget(tab)
pump(0.3)
assert tab.cal_btn.isVisible() and tab.cal_btn.height() >= 44

result = {}


def drive(expect_ppm: int):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, CalibrateDialog) and w.isVisible())
        assert dlg.which.currentData() == 10_000_000 and "MEASURE listens" in dlg.text.text()
        assert dlg.width() <= win.width() - 40
        if not ctx.rig.connected:
            dlg.go_btn.click()
            assert "Connect the SDR receiver" in dlg.text.text()
            result["refused"] = True
            dlg.reject()
            return
        dlg.go_btn.click()
        until(lambda: ctx.rig.state.freq == 10_000_000 and ctx.rig.state.mode == Mode.AM, 3, "tuned to WWV")
        until(lambda: dlg.text.text().startswith(("Done", "The correction did not", "The carrier was not")), 60,
              "the measurement finished")
        print(dlg.text.text(), flush=True)
        dlg.grab().save(os.path.join(out, f"calibrate_{expect_ppm}.png"))
        result["text"] = dlg.text.text()
        dlg.accept()
    return run


# without an SDR receiver connected it says what it needs
QTimer.singleShot(300, drive(0))
tab.cal_btn.click()
assert result.get("refused")

rx_preset = Preset("PRETEND", "sdr-receiver", ptt="none")
ctx.presets.put(rx_preset)
ctx.rig.connect_preset(rx_preset)
until(lambda: ctx.rig.connected, 3, "receiver connected")
ctx.rig.set_freq(146_520_000)
pump(0.5)

for inverted, expect in ((False, 4), (True, -4)):
    PretendReceiver.inverted = inverted
    ctx.settings.set("sdr_ppm", 0)
    tab.ppm.setText("0")
    result.clear()
    QTimer.singleShot(300, drive(expect))
    tab.cal_btn.click()
    # 4 ppm of where the pretend receiver is really tuned (60 kHz below 10 MHz) is 39.8 Hz
    assert result["text"].startswith("Done: the carrier was -39.8 Hz off"), result
    assert ctx.settings.get("sdr_ppm") == expect and tab.ppm.text() == str(expect)
    until(lambda: ctx.rig.state.freq == 146_520_000, 3, "the radio was put back where it was")
    until(lambda: not ctx.sdr.running and ctx.sdr.tap is None, 4, "the receiver was let go")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
