"""SSTV in the real UI with the simulator: receive a picture, then send one and watch it come back."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_sstv_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import simband, sstv
from hertzmes.ui import panel_sstv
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


def psnr(a, b):
    mse = np.mean((a.astype(float) - b.astype(float)) ** 2)
    return 99.0 if mse == 0 else 10 * np.log10(255 ** 2 / mse)


ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
win.show_page("DIGI")
dp = win.digi_page
QTest.mouseClick(dp.mode_btns["SSTV"], Qt.LeftButton)
pump(0.5)
sp = dp.sstv
sp.folder = __import__("pathlib").Path(home) / "pictures"
assert dp.panel is sp and dp.stack.currentWidget() is sp
assert not dp.wf.isVisible() and not dp.freq_lbl.isVisible()
assert ctx.settings.get("digi_mode") == "SSTV"

# every control is finger sized and clear of the screen edge
border = int(ctx.settings.get("edge_margin"))
for w in sp.findChildren(QPushButton) + sp.findChildren(QComboBox) + list(dp.mode_btns.values()):
    if not w.isVisible():
        continue
    top_left = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44, (w.text() if hasattr(w, "text") else w, w.height())
    assert w.width() >= 44, (w.text() if hasattr(w, "text") else w, w.width())
    assert top_left.x() >= border and top_left.y() >= border, (w, top_left)
    assert top_left.x() + w.width() <= win.width() - border and top_left.y() + w.height() <= win.height() - border, \
        (w.text() if hasattr(w, "text") else w, top_left, w.size(), win.size())

# ---- tuning the radio to where SSTV is ---------------------------------------------------------
from PySide6.QtCore import QTimer
from hertzmes.rig import Mode

notes = []
ctx.notify.connect(lambda t, l: notes.append((l, t)))


def in_tune_window(body):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, panel_sstv.SstvTune) and w.isVisible())
        body(dlg)
        if dlg.isVisible():
            dlg.reject()
    QTimer.singleShot(300, run)
    QTest.mouseClick(sp.freq_btn, Qt.LeftButton)


assert ctx.rig.state.freq == 14_074_000                         # the simulated radio starts on the FT8 frequency
QTest.mouseClick(sp.auto_btn, Qt.LeftButton)
until(lambda: (ctx.rig.state.freq, ctx.rig.state.mode) == (14_230_000, Mode.USB), 2, "AUTO TUNE on 20 m")
assert sp.tuned.text() == "20 m: 14.230 MHz USB", sp.tuned.text()
ctx.rig.set_freq(7_074_000)
until(lambda: ctx.rig.state.freq == 7_074_000, 2, "radio moved to 40 m")
QTest.mouseClick(sp.auto_btn, Qt.LeftButton)
until(lambda: (ctx.rig.state.freq, ctx.rig.state.mode) == (7_171_000, Mode.LSB), 2, "AUTO TUNE on 40 m")
ctx.rig.set_freq(10_136_000)                                    # a band with no SSTV frequency: the nearest that has
until(lambda: ctx.rig.state.freq == 10_136_000, 2, "radio moved to 30 m")
QTest.mouseClick(sp.auto_btn, Qt.LeftButton)
until(lambda: ctx.rig.state.freq == 14_230_000, 2, "AUTO TUNE from 30 m")


def look(dlg):
    assert list(dlg.std_btns) == ["80 m", "40 m", "20 m", "15 m", "10 m", "6 m", "2 m", "ISS"]
    assert dlg.std_btns["15 m"].text() == "15 m   21.340 USB" and dlg.width() <= win.width() - 40
    assert all(b.height() >= 44 for b in dlg.std_btns.values()) and dlg.height() <= win.height()
    dlg.grab().save(os.path.join(out, "sstv_frequencies.png"))
    QTest.mouseClick(dlg.std_btns["ISS"], Qt.LeftButton)        # tunes and closes
    assert not dlg.isVisible()


in_tune_window(look)
until(lambda: (ctx.rig.state.freq, ctx.rig.state.mode) == (145_800_000, Mode.FM), 2, "the space station's frequency")
assert sp.tuned.text() == "ISS: 145.800 MHz FM"


def special(dlg):
    dlg.mhz.setText("somewhere")
    dlg._special()
    assert dlg.isVisible() and any("A frequency in MHz" in t for l, t in notes if l == "error")
    dlg.mhz.setText("14.233")
    dlg.mode.select_data("USB")
    dlg._special()
    assert not dlg.isVisible()


in_tune_window(special)
until(lambda: (ctx.rig.state.freq, ctx.rig.state.mode) == (14_233_000, Mode.USB), 2, "a frequency of the operator's own")
assert ctx.settings.get("sstv_special") == {"hz": 14_233_000, "mode": "USB"} and sp.tuned.text().startswith("YOUR OWN")
in_tune_window(lambda dlg: (_ for _ in ()).throw(AssertionError(dlg.mhz.text())) if dlg.mhz.text() != "14.2330" else None)
QTest.mouseClick(sp.auto_btn, Qt.LeftButton)                    # and AUTO TUNE is the usual one again
until(lambda: ctx.rig.state.freq == 14_230_000, 2, "back on the usual frequency")
pump(0.3)

# ---- receive: the simulated station sends Robot 36 -------------------------------------------
until(lambda: sp.decoder.active, 12, "picture start")
assert sp.decoder.mode.name == "Robot 36" and "ROBOT 36" in sp.rx_info.text()
until(lambda: sp.decoder.line > 120, 30, "half a picture")
pump(0.2)
win.grab().save(os.path.join(out, "sstv_rx_half.png"))
until(lambda: sp.last_saved is not None, 30, "picture finished and saved")
got = panel_sstv.to_array(QImage(str(sp.last_saved)))
want = simband.sstv_picture(320, 240)
print("received", sp.last_saved.name, got.shape, "PSNR vs what the station sent: %.1f dB" % psnr(got, want), flush=True)
assert got.shape == (240, 320, 3) and psnr(got, want) > 22
assert "SAVED" in sp.rx_info.text()
win.grab().save(os.path.join(out, "sstv_rx_done.png"))

# ---- prepare a picture to send ------------------------------------------------------------------
big = QImage(1600, 1000, QImage.Format_RGB888)
p = QPainter(big)
g = QLinearGradient(0, 0, 1600, 1000)
g.setColorAt(0, QColor("#102a5c")); g.setColorAt(0.5, QColor("#d9822b")); g.setColorAt(1, QColor("#2c7a3f"))
p.fillRect(big.rect(), g)
p.setBrush(QColor("#f5e9c8")); p.setPen(Qt.NoPen)
p.drawEllipse(1050, 180, 380, 380)
p.setBrush(QColor("#101010"))
p.drawRect(150, 600, 500, 250)
p.end()
src = os.path.join(home, "photo.png")
big.save(src)
assert sp.set_source(QImage(src), "photo.png")
assert not sp.set_source(QImage(os.path.join(home, "missing.png")), "missing.png")       # refused, old one kept
assert sp.source_name == "photo.png"

for name, m in sstv.MODES.items():                 # every mode gets exactly its own size
    sp.mode.select_data(name)
    sp._mode_changed()
    assert sp.tx_array.shape == (m.height, m.width, 3) and sp.tx_array.dtype == np.uint8, name
sp.mode.select_data("Robot 36")
sp._mode_changed()
assert "1600x1000 -> 320x240" in sp.tx_info.text() and "37 s" in sp.tx_info.text(), sp.tx_info.text()

# callsign overlay on and off
assert sp.overlay.isChecked()
with_call = sp.tx_array.copy()
QTest.mouseClick(sp.overlay, Qt.LeftButton)
plain = sp.tx_array.copy()
diff = np.abs(with_call.astype(int) - plain.astype(int)).max(axis=2)
print("overlay touches %d pixels, rows %d-%d" % ((diff > 40).sum(), np.where(diff.max(axis=1) > 40)[0].min(),
                                                  np.where(diff.max(axis=1) > 40)[0].max()), flush=True)
assert (diff > 40).sum() > 400 and not (diff[60:] > 0).any()            # only the top strip changes
assert ctx.settings.get("sstv_overlay") is False
# whole picture instead of filling the frame: black bars above and below (1.6:1 into 4:3)
QTest.mouseClick(sp.crop, Qt.LeftButton)
assert sp.crop.text() == "WHOLE PICTURE" and sp.tx_array[:15].max() == 0 and sp.tx_array[120].max() > 100
QTest.mouseClick(sp.crop, Qt.LeftButton)
assert sp.tx_array[:15].max() > 0
QTest.mouseClick(sp.overlay, Qt.LeftButton)
assert np.array_equal(sp.tx_array, with_call)
pump(0.2)
win.grab().save(os.path.join(out, "sstv_tx_ready.png"))

# ---- send it: what goes to the radio must decode back into the picture on screen -------------------
sent = []
real_transmit = ctx.audio.transmit
ctx.audio.transmit = lambda samples: (sent.append(np.array(samples)), real_transmit(samples))[1]
QTest.mouseClick(sp.send_btn, Qt.LeftButton)
until(lambda: ctx.audio.tx_active, 3, "transmit audio")
assert ctx.rig.state.ptt and not sp.send_btn.isEnabled() and "Sending Robot 36" in sp.tx_info.text()
assert not sp.decoder.active                       # the receiver is deaf while transmitting
pump(1.0)
win.grab().save(os.path.join(out, "sstv_tx_sending.png"))
assert len(sent) == 1 and abs(len(sent[0]) / 12000 - sstv.MODES["Robot 36"].seconds) < 0.01
assert abs(np.abs(sent[0]).max() - dp.amplitude()) < 0.01
check = sstv.Decoder()
for i in range(0, len(sent[0]), 1024):
    check.feed(sent[0][i:i + 1024])
check.feed(np.zeros(12000, np.float32))
print("transmitted audio decodes to the prepared picture: PSNR %.1f dB" % psnr(check.image, with_call), flush=True)
assert not check.active and psnr(check.image, with_call) > 22
until(lambda: not ctx.audio.tx_active, 45, "end of transmission")
pump(0.5)
assert not ctx.rig.state.ptt and sp.send_btn.isEnabled()
ctx.audio.transmit = real_transmit

# ---- STOP TX cuts a transmission short ---------------------------------------------------------------
QTest.mouseClick(sp.send_btn, Qt.LeftButton)
until(lambda: ctx.audio.tx_active, 3, "second transmit")
pump(1.5)
stop = next(b for b in sp.findChildren(QPushButton) if b.text() == "STOP TX")
QTest.mouseClick(stop, Qt.LeftButton)
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 3, "stop")

# ---- joining a transmission late: START RX NOW ---------------------------------------------------------
sp.rx_mode.select_data("Martin M2")
QTest.mouseClick(next(b for b in sp.findChildren(QPushButton) if b.text() == "START RX NOW"), Qt.LeftButton)
assert sp.decoder.active and sp.decoder.mode.name == "Martin M2" and "sync" in sp.rx_info.text()

# another mode brings the waterfall and the frequency controls back
QTest.mouseClick(dp.mode_btns["PSK31"], Qt.LeftButton)
pump(0.3)
assert dp.wf.isVisible() and dp.freq_lbl.isVisible() and not sp.decoder.active
win.grab().save(os.path.join(out, "sstv_then_psk.png"))
QTest.mouseClick(dp.mode_btns["SSTV"], Qt.LeftButton)
QTest.mouseClick(next(b for b in sp.findChildren(QPushButton) if b.text() == "START RX NOW"), Qt.LeftButton)
assert sp.decoder.active

# leaving the page stops everything (for a page that uses no sound: the RIG page has its waterfall)
win.show_page("LOG")
pump(0.3)
assert not sp.decoder.active and not ctx.audio.running

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
