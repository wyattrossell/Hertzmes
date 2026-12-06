"""The RIG page's waterfall in the real UI: it shares the room with the frequency, shows the band on
its real frequencies, is made wider and narrower, tunes the radio where it is tapped and fine-tunes
with the mouse wheel. First the simulated radio (heard as through a sound card, 3 kHz at a time),
then an SDR receiver by itself (the stand-in program tests/fake_hackrf.py, 2.4 MHz at a time)."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_rigfall_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import audio, sdr, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.rig.presets import Preset
from hertzmes.ui import rigfall
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.test_sat import FakeSd

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="146520000", FAKE_HACKRF_PACE="1",
                  FAKE_HACKRF_STATIONS="146520000,146940000/15000,145230000/15000")

ctx = Ctx()
ctx.settings.set("sdr_kind", "hackrf")
ctx.sdr._make = lambda: sdr.HackRf(FAKE)             # before anything can start a real hackrf_transfer
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
fake = FakeSd()
audio._hostapi_index = lambda sd_: 0
ctx.voice._sd = fake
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


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def tap(w, x):
    pos = QPoint(int(x), w.height() - 20)
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton,
                                              Qt.NoModifier))


def wheel(w, up=True):
    pos = QPoint(w.width() // 2, w.height() // 2)
    QApplication.sendEvent(w, QWheelEvent(QPointF(pos), QPointF(w.mapToGlobal(pos)), QPoint(0, 0),
                                          QPoint(0, 120 if up else -120), Qt.NoButton, Qt.NoModifier,
                                          Qt.NoScrollPhase, False))


def bright(fall, hz, reach=None):
    """How bright the newest rows of the waterfall are at a frequency (0 to 255)."""
    reach = reach if reach is not None else fall.span / 150
    a = int((hz - reach - fall.lo) / fall.span * rigfall.COLS)
    b = int((hz + reach - fall.lo) / fall.span * rigfall.COLS) + 1
    a, b = max(0, a), min(rigfall.COLS, b)
    return float(fall._data[:6, a:b].max()) if b > a else 0.0


rp = win.rig_page
fall = rp.fall
pump(0.4)
assert "Connect a radio" in fall.note and not rp.zoom_in.isEnabled()

# ---- the simulated radio: 3 kHz of the band at a time, drawn where it really is ---------------------------------------
rp.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
ctx.rig.set_freq(14_074_000)
ctx.rig.set_mode(Mode.USB)
until(lambda: ctx.rig.state.freq == 14_074_000 and ctx.rig.state.mode == Mode.USB, 3, "tuned")
until(lambda: ctx.audio.running and fall.live and fall.dial == 14_074_000, 4, "the waterfall is running")
pump(1.5)
assert fall.kind == rigfall.BAND and fall.span == 3000 and abs(fall.centre - 14_075_500) < 1, (fall.centre, fall.span)
# the simulated band has carriers 400, 1100 and 1900 Hz above 14.074: they are drawn on those frequencies
for off in (400, 1100, 1900):
    assert bright(fall, 14_074_000 + off) > 140, (off, bright(fall, 14_074_000 + off))
assert bright(fall, 14_074_000 + 750) < 90 and bright(fall, 14_074_000 + 2500) < 90
for w, what in ((rp.zoom_in, "zoom in"), (rp.zoom_out, "zoom out"), (rp.ptt, "PTT"), (rp.connect_btn, "CONNECT"),
                (rp.band_btns["20m"], "20m"), (rp.mode_btns[Mode.USB], "USB")):
    inside(w, what)
assert rp.freq.height() >= 80 and fall.height() >= 90, (rp.freq.height(), fall.height())     # both have room
assert (win.width(), win.height()) == (853, 533)
print("frequency %d px high, waterfall %d x %d px" % (rp.freq.height(), fall.width(), fall.height()), flush=True)
win.grab().save(os.path.join(out, "rig_fall_usb.png"))

# ---- a tap tunes the radio to the frequency under it ------------------------------------------------------------
tap(fall, fall._x(14_075_100))
until(lambda: ctx.rig.state.freq == 14_075_100, 3, f"tuned by the tap: {ctx.rig.state.freq}")
until(lambda: fall.dial == 14_075_100, 2, "the marker followed")
pump(1.0)
# the carrier that was at 1100 Hz is now on the dial; the one 800 Hz above it is still where it belongs
assert bright(fall, 14_075_900) > 140, bright(fall, 14_075_900)
assert rp.freq.freq() == 14_075_100

# ---- the wheel is the fine tuning: 10 Hz a notch in SSB -------------------------------------------------------------
wheel(fall, up=True)
wheel(fall, up=True)
wheel(fall, up=True)
until(lambda: ctx.rig.state.freq == 14_075_130, 3, f"three notches up: {ctx.rig.state.freq}")
wheel(fall, up=False)
until(lambda: ctx.rig.state.freq == 14_075_120, 3, "one notch down")

# ---- wider and narrower ------------------------------------------------------------------------------------------
ctx.rig.set_freq(14_074_000)
until(lambda: fall.dial == 14_074_000, 3, "back")
rp.zoom_out.click()
assert fall.span == 6000 and ctx.settings.get("rig_fall_span") == 6000
rp.zoom_out.click()
rp.zoom_out.click()
assert fall.span == 24_000
pump(0.8)
# what was drawn has moved with the view: the carriers are still on their frequencies, in a narrower strip
assert bright(fall, 14_075_100, 150) > 140 and bright(fall, 14_083_000, 150) == 0     # and nothing where it has not listened
# tuning across the band paints it: go up 11.7 kHz, where another station is, then look at the whole stretch
ctx.rig.set_freq(14_085_000)
until(lambda: fall.dial == 14_085_000, 3, "tuned up the band")
pump(1.2)
assert bright(fall, 14_085_700, 150) > 140, bright(fall, 14_085_700, 150)        # the station 11.7 kHz up
win.grab().save(os.path.join(out, "rig_fall_wide.png"))
for _ in range(8):
    rp.zoom_out.click()
assert fall.span == 96_000 and not rp.zoom_out.isEnabled()
for _ in range(12):
    rp.zoom_in.click()
assert fall.span == 500 and not rp.zoom_in.isEnabled()
ctx.set("rig_fall_span", 3000)
rp._place_fall()

# ---- lower sideband: a higher pitch is a lower frequency ---------------------------------------------------------
ctx.rig.set_freq(14_076_000)
ctx.rig.set_mode(Mode.LSB)
until(lambda: ctx.rig.state.mode == Mode.LSB and fall.dial == 14_076_000, 3, "LSB")
fall.clear()
pump(1.2)
assert abs(fall.centre - 14_074_500) < 1                 # the view is below the dial now
assert bright(fall, 14_075_100) > 140 and bright(fall, 14_074_400) > 140, (bright(fall, 14_075_100), bright(fall, 14_074_400))
assert bright(fall, 14_075_500) < 90

# ---- FM: the picture is the sound, and a tap cannot tune ----------------------------------------------------------
ctx.rig.set_mode(Mode.FM)
until(lambda: ctx.rig.state.mode == Mode.FM and fall.kind == rigfall.SOUND, 3, "FM")
before = ctx.rig.state.freq
tap(fall, fall.width() // 2)
pump(0.4)
assert ctx.rig.state.freq == before and told("pitch of the sound")
wheel(fall, up=True)                                     # the wheel still tunes: 2.5 kHz a notch in FM
until(lambda: ctx.rig.state.freq == before + 2500, 3, "FM step")
ctx.rig.set_mode(Mode.USB)
until(lambda: fall.kind == rigfall.BAND, 3, "USB again")

# ---- the DIGI page takes the sound over, and gives it back ----------------------------------------------------------
win.show_page("DIGI")
pump(0.6)
assert ctx.audio.running and ctx._audio_holders == {"digi"}, ctx._audio_holders
assert (win.width(), win.height()) == (853, 533)         # with audio running (it used to push the window wider)
win.show_page("RIG")
pump(0.6)
assert ctx.audio.running and ctx._audio_holders == {"rig"}, ctx._audio_holders
win.show_page("LOG")
pump(0.4)
assert not ctx.audio.running and not ctx._audio_holders  # nobody is looking: the sound card is let go
win.show_page("RIG")
until(lambda: ctx.audio.running, 3, "running again")

# ---- an SDR receiver: a wide piece of the band at once -------------------------------------------------------------
hackrf = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(hackrf)
ctx.presetsChanged.emit()
ctx.rig.connect_preset(hackrf)
until(lambda: ctx.rig.connected and ctx.sdr_rx(), 4, "SDR receiver connected")
ctx.rig.set_freq(146_700_000)
ctx.rig.set_mode(Mode.FM)
until(lambda: ctx.sdr.connected and rp._fall_src == "sdr" and fall.live and fall.dial == 146_700_000, 12, "the SDR draws the band")
assert not ctx.audio.running                             # the sound-card engine is not needed for this
until(lambda: rp._sdr_rate > 2e6, 8, f"the receiver said how much it delivers: {rp._sdr_rate}")
for _ in range(6):
    rp.zoom_out.click()
until(lambda: fall.span == 2_400_000, 3, f"the whole of what the HackRF delivers: {fall.span}")
pump(2.5)
assert bright(fall, 146_520_000, 6000) > 120, bright(fall, 146_520_000, 6000)      # the station, 180 kHz below the dial
assert bright(fall, 146_250_000, 6000) < 90 and bright(fall, 146_940_000, 6000) < 90
assert np.count_nonzero(fall._data[:4].max(axis=0)) > 0.97 * rigfall.COLS      # the whole width is picture: the view sits on what is delivered
win.grab().save(os.path.join(out, "rig_fall_sdr.png"))
tap(fall, fall._x(146_520_500))                          # a tap near the station: tuned onto its channel
until(lambda: ctx.rig.state.freq == 146_520_000, 4, f"tuned by the tap: {ctx.rig.state.freq}")
until(lambda: ctx.sdr.freq == 146_520_000, 4, "the receiver followed")
rp.zoom_in.click()
rp.zoom_in.click()
assert fall.span == 480_000 and fall.lo < 146_520_000 < fall.hi
pump(1.0)
assert bright(fall, 146_520_000, 4000) > 120
wheel(fall, up=True)                                     # narrow FM on the SDR: 2.5 kHz a notch
until(lambda: ctx.rig.state.freq == 146_522_500, 4, f"wheel: {ctx.rig.state.freq}")
win.show_page("SCAN")                                    # the SCAN page takes the receiver's picture over
pump(1.0)
assert ctx.sdr.wide == win.scan_page._wide
win.show_page("RIG")
pump(0.8)
assert ctx.sdr.wide == rp._wide
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 3, "disconnected")
pump(0.5)
assert ctx.sdr.wide is None and "Connect a radio" in fall.note

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
