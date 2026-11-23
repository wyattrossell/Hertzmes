"""Split in the real UI, with the simulated radio: the status strip names the transmit frequency, the
RIG page offers SPLIT OFF, and a digital transmission started in split says where it is going."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_split_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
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


def split_notes():
    return [t for l, t in notes if l == "error" and "SPLIT" in t]


rp = win.rig_page
rp.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
pump(0.4)
assert not rp.split_btn.isVisible() and "SPLIT" not in win.freq_lbl.text()

# ---- the radio goes into split (as the operator's QMX was found): listening on A, sending on B --------------
sim = ctx.rig._rig
sim.state.freq, sim.state.split, sim.state.tx_freq = 14_077_000, True, 14_074_000
until(lambda: ctx.rig.state.split, 2, "split reported")
pump(0.3)
print(win.freq_lbl.text(), flush=True)
assert "14.07700" in win.freq_lbl.text() and "SPLIT: TX 14.07400" in win.freq_lbl.text()
assert rp.split_btn.isVisible() and rp.split_btn.text() == "SPLIT OFF" and rp.split_btn.height() >= 44
tl = rp.split_btn.mapTo(win, QPoint(0, 0))
assert tl.x() >= m and tl.y() >= m and tl.x() + rp.split_btn.width() <= win.width() - m
assert rp.ptt.isVisible() and rp.ptt.height() >= 120            # the PTT button keeps its size
win.grab().save(os.path.join(out, "split_rig.png"))

# ---- a digital transmission in split says where it is going, once, and still goes out --------------------------
win.show_page("DIGI")
dp = win.digi_page
dp.set_mode("PSK31")
until(lambda: ctx.audio.running, 3, "audio start")
notes.clear()
dp.kb.tx_edit.setText("test")
dp.kb.send()
until(lambda: ctx.rig.state.ptt and ctx.audio.tx_active, 3, "transmitting")
assert len(split_notes()) == 1, notes
print(split_notes()[0], flush=True)
assert "going out on 14.074000 MHz, not on 14.077000 MHz" in split_notes()[0] and "SPLIT OFF is on the RIG page" in split_notes()[0]
win.grab().save(os.path.join(out, "split_digi_warning.png"))
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 30, "transmission finished")
dp.kb.tx_edit.setText("again")
dp.kb.send()
until(lambda: ctx.audio.tx_active, 3, "second transmission")
assert len(split_notes()) == 1                                  # not repeated for every over
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 30, "second transmission finished")

# ---- SPLIT OFF ---------------------------------------------------------------------------------------------------
win.show_page("RIG")
pump(0.2)
QTest.mouseClick(rp.split_btn, Qt.LeftButton)
until(lambda: not ctx.rig.state.split, 2, "split off")
pump(0.3)
assert not sim.state.split and not rp.split_btn.isVisible() and "SPLIT" not in win.freq_lbl.text()
assert ctx.rig.state.freq == 14_077_000 and ctx.rig.state.tx_freq == 0
win.show_page("DIGI")
dp._split_told = -1e9                                           # as if a minute had passed
notes.clear()
dp.kb.tx_edit.setText("clear")
dp.kb.send()
until(lambda: ctx.audio.tx_active, 3, "transmission out of split")
assert not split_notes()
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 30, "finished")

# a radio whose split cannot be switched from here says so instead of doing nothing
sim.state.split = True
sim.split_off = lambda: (_ for _ in ()).throw(__import__("hertzmes.rig.base", fromlist=["RigError"]).RigError(
    "split cannot be switched off from here on this radio: use the radio's own control"))
until(lambda: ctx.rig.state.split, 2, "split again")
win.show_page("RIG")
pump(0.2)
notes.clear()
QTest.mouseClick(rp.split_btn, Qt.LeftButton)
until(lambda: any("use the radio's own control" in t for _, t in notes), 2, "explained")
assert ctx.rig.state.split and rp.split_btn.isVisible()

# disconnecting takes the button away
rp._toggle_connect()
until(lambda: not ctx.rig.connected, 3, "disconnect")
pump(0.2)
assert not rp.split_btn.isVisible()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
