"""Drive the real UI off-screen at FZ-M1 logical size and save screenshots."""
import tempfile
import os, sys, time, traceback, tempfile, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home1_%d" % os.getpid())
shutil.rmtree(home, ignore_errors=True)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
sys.excepthook = _hook

from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes import sat

W, H = (int(sys.argv[1]), int(sys.argv[2])) if len(sys.argv) > 2 else (853, 533)
app = QApplication([])
app.setStyle("Fusion")
os.makedirs(home, exist_ok=True)
ISS = """ISS (ZARYA)
1 25544U 98067A   24001.50000000  .00016717  00000-0  10270-3 0  9009
2 25544  51.6400 208.9163 0006317  69.9862  25.2906 15.49560000 30005
SO-50
1 27607U 02058C   24001.50000000  .00002000  00000-0  30000-3 0  9990
2 27607  64.5550 120.0000 0030000  90.0000 270.0000 14.75000000100003
"""
sat.tle_cache_path().write_text(ISS)
ctx = Ctx()
ctx.settings.set("secure_enabled", True)      # secured messaging is opt-in (see 10_secure_toggle.py)
notes = []
ctx.notify.connect(lambda t, l: notes.append((l, t)))
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(W, H)
win.show()


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def shot(name):
    pump(0.25)
    win.grab().save(os.path.join(out, f"{name}_{W}.png"))


ctx.set("callsign", "N0CALL")
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
pump(0.8)
assert ctx.rig.connected, "sim did not connect"
shot("rig")

# tap the 1 kHz digit's upper half -> +1 kHz
fd = win.rig_page.freq
rect = next(r for r, p in fd._cells if p == 3)
QTest.mouseClick(fd, Qt.LeftButton, pos=QPoint(int(rect.center().x()), 10))
pump(0.6)
assert ctx.rig.state.freq == 14_075_000, ctx.rig.state.freq
# band + mode buttons
QTest.mouseClick(win.rig_page.band_btns["2m"], Qt.LeftButton)
pump(0.6)
assert ctx.rig.state.freq == 146_520_000 and ctx.rig.state.mode.value == "FM", ctx.rig.state
QTest.mouseClick(win.rig_page.mode_btns[next(m for m in win.rig_page.mode_btns if m.value == "DATA-U")], Qt.LeftButton)
pump(0.6)
assert ctx.rig.state.mode.value == "DATA-U"
# momentary PTT
QTest.mousePress(win.rig_page.ptt, Qt.LeftButton)
pump(0.6)
assert ctx.rig.state.ptt is True
shot("rig_tx")
QTest.mouseRelease(win.rig_page.ptt, Qt.LeftButton)
pump(0.6)
assert ctx.rig.state.ptt is False
# PTT must drop when leaving the page
QTest.mousePress(win.rig_page.ptt, Qt.LeftButton)
pump(0.4)
win.show_page("LOG")
pump(0.6)
assert ctx.rig.state.ptt is False, "PTT stayed keyed after leaving RIG page"

# log
lp = win.stack.currentWidget()
lp.call.setText("w1aw")
lp.notes.setText("first contact")
lp._add()
pump(0.3)
assert ctx.log.count() == 0                     # nothing is logged until the popup is confirmed
from hertzmes.ui.logging_ui import QsoDialog
dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QsoDialog) and w.isVisible())
assert dlg.call.text().upper() == "W1AW" and dlg.notes.text() == "first contact"
dlg._save()
pump(0.2)
assert ctx.log.count() == 1
shot("log")

win.show_page("SETUP")
shot("setup_radios")
win.setup_page.tabs.setCurrentIndex(1)
shot("setup_station")
win.setup_page.tabs.setCurrentIndex(2)
win.setup_page.rotor.kind.select_data("sim")
win.setup_page.rotor._toggle()
pump(0.8)
assert ctx.rotor.connected
shot("setup_rotor")

win.show_page("ROTOR")
rp = win.stack.currentWidget()
rp._goto(45, None)
pump(2.0)
shot("rotor")

win.show_page("SAT")
pump(1.2)
shot("sat")

ctx.settings.set("prop_auto", False)            # no internet traffic from this check
win.show_page("PROP")
pp = win.stack.currentWidget()
pp.target.setText("JO62")
pp.target.editingFinished.emit()
pump(0.3)
assert len(pp.hours) == 24 and "MUF" in pp.now_info.text()
shot("prop")

win.show_page("SECURE")
sp = win.stack.currentWidget()
shot("secure_locked")
sp.passphrase.setText("test-passphrase")
sp._unlock()
from hertzmes import secure
ctx.keystore.add("ALPHA NET", secure.derive_key("shared secret 123", "ALPHA NET"))
sp._refresh()
sp.input.setPlainText("Rally at grid FN31 at 0600Z. Bring spare batteries.")
ctx.set_protection("encrypt", "ALPHA NET")   # armed directly; the warning dialog is covered elsewhere
sp._encrypt()
armored = sp.output.toPlainText()
shot("secure")
sp.input.setPlainText(armored)
sp._decrypt()
assert sp.output.toPlainText().startswith("Rally at grid"), sp.result.text()
sp.input.setPlainText("Rally at 0600Z"); sp._sign()
sp.input.setPlainText(sp.output.toPlainText().replace("0600Z", "0700Z"))
sp._verify()
assert "AUTH FAILED" in sp.result.text(), sp.result.text()

win.show_page("DIGI")
shot("digi")

ctx.set("theme", "night")
win.show_page("RIG")
shot("rig_night")
ctx.set("theme", "day")
shot("rig_day")
ctx.error("Lost contact with radio: no reply to 'IF;' (check port, baud rate and radio CAT settings)")
shot("banner")

ctx.shutdown()
print("NOTES", notes)
print("ERRORS", len(errors))
for e in errors:
    print(e)
print("OK" if not errors else "FAILED")
