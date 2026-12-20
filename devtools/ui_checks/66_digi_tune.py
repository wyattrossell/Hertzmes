"""DIGI page: tapping the selected mode's button again opens the tuning window; a band tunes the radio
to that mode's usual frequency. Simulated radio, hidden window."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
home = tempfile.mkdtemp(prefix="hertzmes_ui_")
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def _hook(*a):
    print("".join(traceback.format_exception(*a)), flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.rig import Mode
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_digi import DigiTune

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: notes.append((l, t)))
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


def in_window(act):
    """Press a mode button that opens the window, and do `act(dialog)` inside it."""
    seen = []

    def look():
        dlg = next((w for w in app.topLevelWidgets() if isinstance(w, DigiTune) and w.isVisible()), None)
        if dlg is None:
            return
        seen.append(dlg)
        try:
            act(dlg)
        finally:
            if dlg.isVisible():
                dlg.reject()
    QTimer.singleShot(300, look)
    return seen


ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
ctx.rig.set_freq(14_200_000)
ctx.rig.set_mode(Mode.USB)
until(lambda: ctx.rig.state.freq == 14_200_000, 3, "radio on 14.200")
win.show_page("DIGI")
dp = win.digi_page
pump(0.5)
assert dp.mode == "FT8"

# ---- the selected mode's button again: the window, with the radio's band marked ----
def first(dlg):
    assert list(dlg.band_btns) == ["160 m", "80 m", "40 m", "30 m", "20 m", "17 m", "15 m", "12 m", "10 m", "6 m", "2 m"]
    assert "14.0740" in dlg.band_btns["20 m"].text() and dlg.band_btns["20 m"].property("kind") == "primary"
    assert dlg.band_btns["40 m"].property("kind") != "primary"
    assert dlg.width() <= win.width() and dlg.height() <= win.height(), (dlg.width(), dlg.height())
    for b in dlg.band_btns.values():
        assert b.height() >= 44, b.height()
    dlg.grab().save(os.path.join(home, "tune_ft8.png"))
    QTest.mouseClick(dlg.band_btns["40 m"], Qt.LeftButton)
    assert not dlg.isVisible(), "the window stayed open after a band was chosen"
seen = in_window(first)
QTest.mouseClick(dp.mode_btns["FT8"], Qt.LeftButton)
assert seen, "tapping FT8 again did not open the tuning window"
until(lambda: ctx.rig.state.freq == 7_074_000, 3, "radio on 7.074")
until(lambda: ctx.rig.state.mode == Mode.USB, 3, "upper sideband")
assert dp.mode == "FT8" and dp.mode_btns["FT8"].isChecked()
assert any("FT8, 40 m: 7.0740 MHz" in t for _, t in notes), notes
assert ctx.settings.get("digi_band") == "40 m"

# ---- another mode: the radio is NOT moved, the operator is told how to get there ----
notes.clear()
QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)
pump(0.4)
assert dp.mode == "JS8" and ctx.rig.state.freq == 7_074_000
assert any("Tap JS8 again" in t for _, t in notes), notes
seen = in_window(lambda dlg: QTest.mouseClick(dlg.band_btns["40 m"], Qt.LeftButton))
QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)
assert seen
until(lambda: ctx.rig.state.freq == 7_078_000, 3, "radio on the JS8 frequency")
notes.clear()
QTest.mouseClick(dp.mode_btns["FT8"], Qt.LeftButton)
pump(0.3)
QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)       # back to a mode the radio is already right for
pump(0.3)
assert not any("Tap JS8 again" in t for _, t in notes), notes

# ---- Morse: the dial allows for the tone ----
QTest.mouseClick(dp.mode_btns["CW"], Qt.LeftButton)
pump(0.4)
tone = int(dp.freq)
seen = in_window(lambda dlg: QTest.mouseClick(dlg.band_btns["20 m"], Qt.LeftButton))
QTest.mouseClick(dp.mode_btns["CW"], Qt.LeftButton)
assert seen
until(lambda: ctx.rig.state.freq == 14_060_000 - tone, 3, "dial the tone below 14.060")

# ---- SSTV and packet tune from their own panels: no window ----
for mode in ("SSTV", "PKT"):
    QTest.mouseClick(dp.mode_btns[mode], Qt.LeftButton)
    pump(0.3)
    seen = in_window(lambda dlg: None)
    QTest.mouseClick(dp.mode_btns[mode], Qt.LeftButton)
    pump(0.6)
    assert not seen and dp.mode == mode

# ---- no radio: it says so and moves nothing ----
QTest.mouseClick(dp.mode_btns["FT8"], Qt.LeftButton)
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 3, "disconnected")
notes.clear()
seen = in_window(lambda dlg: QTest.mouseClick(dlg.band_btns["20 m"], Qt.LeftButton))
QTest.mouseClick(dp.mode_btns["FT8"], Qt.LeftButton)
pump(0.3)
assert seen and any(l == "error" and "Connect a radio" in t for l, t in notes), notes
assert win.width() == 853 and win.height() == 533, (win.width(), win.height())
ctx.shutdown()
print("OK")
