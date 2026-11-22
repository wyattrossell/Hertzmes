"""Time sync in the real UI: TIME tab, real internet time servers, and lining up with decoded signals."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_time_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import timesync
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.notify.connect(lambda t, l: print("NOTE", l, t, flush=True))
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


def pump(sec=0.3):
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


ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
win.show_page("SETUP")
tabs = win.setup_page.tabs
tt = win.setup_page.time_tab
tabs.setCurrentWidget(tt)
pump(0.7)
assert "COMPUTER CLOCK" in tt.detail.text() and tt.src_btns["system"].isChecked()
assert win.clock.text().endswith("PC"), win.clock.text()

# internet time, for real (a plain SNTP query; nothing about the station is sent)
QTest.mouseClick(tt.src_btns["ntp"], Qt.LeftButton)
until(lambda: timesync.clock.source == "ntp" or "failed" in ctx.time.status, 15, "NTP answer")
print("NTP:", ctx.time.status, flush=True)
if timesync.clock.source == "ntp":
    assert abs(timesync.clock.offset) < 5, "this PC's clock is more than 5 s off?"
    pump(1.1)
    assert win.clock.text().endswith("NTP") and tt.src_btns["ntp"].isChecked()
win.grab().save(os.path.join(out, "time_tab.png"))

# manual nudges
ctx.time.use_system()
QTest.mouseClick(next(b for b in tt.findChildren(type(tt.grid_btn)) if b.text() == "+1 s"), Qt.LeftButton)
QTest.mouseClick(next(b for b in tt.findChildren(type(tt.grid_btn)) if b.text() == "+0.1 s"), Qt.LeftButton)
assert timesync.clock.offset == 1.1 and timesync.clock.source == "manual"
assert ctx.settings.get("time_source") == "manual" and ctx.settings.get("time_offset") == 1.1

# decoded signals: with the clock 1.1 s fast, the simulated FT8 stations look 1.1 s late
ctx.time.sync_from_signals()                    # nothing decoded yet: refused
assert timesync.clock.source == "manual"
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
win.show_page("DIGI")
sl = win.digi_page.slot
until(lambda: len(ctx.time.last_dts) >= 3, 50, "an FT8 period with three decodes")
print("DTs seen with the clock 1.1 s fast:", ctx.time.last_dts, flush=True)
assert all(0.6 < d < 1.6 for d in ctx.time.last_dts), ctx.time.last_dts
assert ctx.time.sync_from_signals()
print("after sync from signals: offset %.2f s" % timesync.clock.offset, ctx.time.status, flush=True)
assert abs(timesync.clock.offset) < 0.35 and timesync.clock.source == "signals"
until(lambda: len(ctx.time.last_dts) >= 2, 40, "next period")
pump(0.3)
print("DTs after sync:", ctx.time.last_dts, flush=True)
assert all(abs(d) < 0.5 for d in ctx.time.last_dts), ctx.time.last_dts

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
