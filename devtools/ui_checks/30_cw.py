"""DIGI > CW with the simulated radio: the waterfall puts the decoder on a station, the copy runs, the
station's callsign is taken from "DE K1ABC", a phrase and free text are sent, the contact goes to the log
through the check-and-save window, and HEAR plays the band on a stand-in speaker while the decoder
goes on getting the audio as it came."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_cw_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import audio, cw
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import QsoDialog
from hertzmes.ui.main_window import MainWindow
from tests.test_sat import FakeSd

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
fake = FakeSd()
audio._hostapi_index = lambda sd_: 0
ctx.voice._sd = fake                                 # a stand-in speaker: no real sound device is opened
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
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


assert win.size().toTuple() == (853, 533)
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
win.show_page("DIGI")
dp = win.digi_page
dp.mode_btns["CW"].click()
until(lambda: ctx.audio.running, 4, "audio running")
pump(0.5)
p = dp.cw
assert dp.mode == "CW" and dp.stack.currentWidget() is p and dp.wf.isVisible()
assert all(w.isVisible() for w in dp.freq_widgets)
for w in p.findChildren(QPushButton) + p.findChildren(QComboBox) + p.findChildren(QLineEdit) + list(dp.mode_btns.values()):
    if not w.isVisible():
        continue
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 40, (w, w.height())
    assert tl.x() >= m and tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        (w.text() if hasattr(w, "text") else w, tl, w.size())
for b in list(dp.mode_btns.values()) + list(p.phrase_btns.values()):
    assert b.fontMetrics().horizontalAdvance(b.text()) <= b.width() - 2, f"'{b.text()}' is cut off"
assert p.send_btn.mapTo(win, QPoint(0, 0)).x() > p.text.mapTo(win, QPoint(0, 0)).x(), "SEND is not right of the text"

# ---- the waterfall puts the decoder on the station at 700 Hz ---------------------------------------------------------
pump(2.0)
x = int(700 / audio.SPAN_HZ * dp.wf.width())
QTest.mouseClick(dp.wf, Qt.LeftButton, pos=QPoint(x + 3, dp.wf.height() // 2))
pump(0.3)
assert abs(dp.freq - 700) <= 25, dp.freq
until(lambda: "CQ CQ CQ DE K1ABC" in p.rx_view.toPlainText(), 75, "the station's CQ was copied (the band repeats every 33 s)")
print("copy:", p.rx_view.toPlainText().strip()[-80:], "|", dp.sig_lbl.text(), flush=True)
until(lambda: p.call.text() == "K1ABC", 5, "its callsign was taken from DE K1ABC")
assert "WPM" in dp.sig_lbl.text()
win.grab().save(os.path.join(out, "cw_copy.png"))

# ---- HEAR: the speaker gets the band, the decoder still gets it as it came --------------------------------------------
ctx.set("noise_reduction", False)
p.hear_btn.click()
assert ctx.voice.monitoring and ctx.settings.get("cw_hear") is True
pump(1.0)
assert np.abs(np.concatenate([fake.pull(1, 4800) for _ in range(6)])).max() > 0.01, "nothing reached the speaker"
ctx.set("noise_reduction", True)
assert p.nr_btn.isChecked() and win.rig_page.nr_btn.isChecked()

# ---- sending: a phrase, then free text -------------------------------------------------------------------------------
sent = []
real_transmit = ctx.audio.transmit
ctx.audio.transmit = lambda samples: (sent.append(np.array(samples, dtype=np.float32)), real_transmit(samples))[1]
p.phrase_btns["ANSWER"].click()
assert told("callsign in SETUP", "error") and not sent       # this station has no callsign yet
ctx.set("callsign", "N0ABC")
p.phrase_btns["ANSWER"].click()
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 4, "phrase being sent")
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 30, "phrase sent")
assert "[TX] K1ABC DE N0ABC N0ABC K" in p.rx_view.toPlainText()
d = cw.Decoder(tone_hz=dp.freq)                      # what went out is that text, in Morse, on the tone picked
heard = d.feed(np.concatenate([np.zeros(6000, np.float32), sent[-1], np.zeros(24000, np.float32)])) + d.flush()
assert "K1ABC DE N0ABC N0ABC K" in heard, heard
p.text.setText("tnx fer call ur rst 5nn")
p.send_btn.click()
until(lambda: ctx.audio.tx_active, 4, "free text being sent")
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 40, "free text sent")
assert "[TX] TNX FER CALL UR RST 5NN" in p.rx_view.toPlainText() and p.text.text() == ""
d = cw.Decoder(tone_hz=dp.freq)
heard = d.feed(np.concatenate([np.zeros(6000, np.float32), sent[-1], np.zeros(24000, np.float32)])) + d.flush()
assert "TNX FER CALL UR RST 5NN" in heard, heard

# ---- the contact to the log, only through the check-and-save window ------------------------------------------------------
p.rst_r.setText("579")
assert ctx.log.count() == 0
p.log_btn.click()
pump(0.3)
dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QsoDialog) and w.isVisible())
assert dlg.call.text() == "K1ABC" and ctx.log.count() == 0                # nothing until it is saved
win.grab().save(os.path.join(out, "cw_log.png"))
dlg._save()
pump(0.3)
q = ctx.log.entries()[0]
assert ctx.log.count() == 1 and q.call == "K1ABC" and q.mode == "CW" and (q.rst_sent, q.rst_rcvd) == ("599", "579")
assert p.call.text() == ""                           # ready for the next contact

# ---- double-tapping a callsign in the copy takes it -------------------------------------------------------------------
p.write_line("W7XYZ DE N4DEF")
cur = p.rx_view.document().find("N4DEF")
rect = p.rx_view.cursorRect(cur)
QTest.mouseDClick(p.rx_view.viewport(), Qt.LeftButton, pos=rect.center() - QPoint(8, 0))
pump(0.2)
assert p.call.text() == "N4DEF", p.call.text()

# ---- leaving the page lets the speaker go --------------------------------------------------------------------------------
win.show_page("RIG")
until(lambda: not ctx.voice.monitoring, 3, "speaker let go")
win.show_page("DIGI")
until(lambda: ctx.voice.monitoring, 4, "and taken again, since HEAR was left on")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
