"""The SCAN page's December 2026 additions in the real UI. With the simulated radio (an ordinary radio,
heard through a sound card): what it hears shown on its real frequencies, STEP tuning it across 100 kHz
and finding the stations there, and the picture frozen with its sound. With an SDR receiver (the stand-in
program tests/fake_hackrf.py): LISTEN switched off freezes the picture with the last half minute, a tap on
the transmission plays it again from what was kept, in the mode chosen, and each stretch played is kept as
a clip that can be exported. No sound is really played."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_scanfs_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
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

from hertzmes import alertsound, audio, capture, scan, sdr, winsound
from hertzmes.dsp import FS
from hertzmes.rig import Mode, cm108
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.test_sat import FakeSd

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
played = []
alertsound.player = lambda samples, rate, speaker: played.append((np.array(samples), rate, speaker))
alertsound.stopper = lambda: None
FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="146520000", FAKE_HACKRF_PACE="1")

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


def tap(w, x, y):
    pos = QPoint(int(x), int(y))
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton,
                                              Qt.NoModifier))


def pitch(a, rate=FS):
    a = np.asarray(a, dtype=np.float64)
    a = a - a.mean()
    spec = np.abs(np.fft.rfft(a * np.hanning(len(a))))
    return float(np.argmax(spec[5:]) + 5) * rate / len(a)


def choose(view):
    assert sp.where.select_data(view), view
    sp.where.activated.emit(sp.where.currentIndex())


def show(what):
    assert sp.show_what.select_data(what)
    sp.show_what.activated.emit(sp.show_what.currentIndex())
    return [sp.list.item(i).text() for i in range(sp.list.count())]


def near(hz, tol=200):
    return [s for s in sp.found if abs(s.freq - hz) <= tol]


sp = win.scan_page
wf = sp.wf
sp._export_dir = os.path.join(out, "my clips")
assert [sp.where.itemText(i) for i in range(sp.where.count())][2:5] == [
    "STEP THE RADIO: 100 kHz AROUND IT", "STEP THE RADIO: 500 kHz AROUND IT", "STEP THE RADIO: THE WHOLE BAND IT IS ON"]

# ---- an ordinary radio (the simulated one): LIVE is the 3 kHz it hears, on its real frequencies ----------------------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
ctx.rig.set_freq(14_074_000)
ctx.rig.set_mode(Mode.USB)
until(lambda: ctx.rig.state.freq == 14_074_000 and ctx.rig.state.mode == Mode.USB, 3, "tuned")
win.show_page("SCAN")
until(lambda: ctx.audio.running and sp._sound_on, 4, "the sound of the radio is running for this page")
until(lambda: near(14_074_400) and near(14_075_100) and near(14_075_900), 8,
      lambda: f"the three stations in what it hears: {[s.freq for s in sp.found]}")
assert abs(wf.f_lo - 14_074_000) < 5 and abs(wf.f_hi - 14_077_000) < 5, (wf.f_lo, wf.f_hi)
assert "3 kHz it hears on 14.0740 MHz" in sp.state.text(), sp.state.text()
for w, what in ((sp.where, "the view"), (sp.run_btn, "STOP"), (sp.listen_btn, "LISTEN"), (sp.save_btn, "SAVE")):
    inside(w, what)
assert (win.width(), win.height()) == (853, 533)

# ---- STOP freezes it, with its sound: a tap plays from that moment -----------------------------------------------------
pump(2.5)
sp.run_btn.click()
assert sp._frozen and wf.frozen and sp.run_btn.text() == "START" and "FROZEN" in sp.state.text()
rows_then = wf._times.copy()
pump(0.6)
assert np.array_equal(wf._times, rows_then)              # nothing is drawn while it is frozen
y = wf._top() + 4.5 * (wf.height() - wf._top()) / 160    # the fifth row down: a little while ago
assert wf.when_at(y) > 0
tap(wf, wf._x(14_075_100), y)
until(lambda: played, 3, "the sound from then is played")
sound, rate, _speaker = played[-1]
assert rate == FS and len(sound) > FS // 4
spec = np.abs(np.fft.rfft(sound * np.hanning(len(sound))))
tones = sorted(round(float(i) * FS / len(sound) / 100) * 100 for i in np.argsort(spec)[-40:])
assert {400, 1100, 1900} <= set(tones), tones           # the three stations' whistles, as the radio heard them
assert "Playing" in sp.info.text() and len(ctx.clips.items()) == 1, sp.info.text()
assert "14.0740 USB" in ctx.clips.items()[0].label, ctx.clips.items()[0].label
win.grab().save(os.path.join(out, "scan_frozen_sound.png"))
sp.run_btn.click()                                       # START: it runs again
assert not sp._frozen and not wf.frozen and sp.held is None
until(lambda: wf._times[0] > rows_then[0], 3, "rows are drawn again")

# ---- STEP: the radio itself tuned across 100 kHz, a step at a time -------------------------------------------------------
choose("step:100000")
assert isinstance(sp._stepper, scan.Stepper) and len(sp._stepper.dials) == 42
until(lambda: ctx.rig.state.freq == sp._stepper.dials[0] or sp._stepper.i > 0, 4, "the radio went to the first step")
assert "Stepping SIMULATOR from 14.024 to 14.1" in sp.state.text(), sp.state.text()
t0 = time.time()
until(lambda: sp._stepper is not None and sp._stepper.passes >= 1, 90, lambda: f"one pass (at step {sp._stepper.i})")
print("one pass of 100 kHz with the simulated radio took %.0f s" % (time.time() - t0), flush=True)
pump(1.0)
want = [14_074_000 + off for off in (-7300, -2600, 400, 1100, 1900, 5200, 11_700)]
got = sorted(s.freq for s in sp.found)
print("stepped: found", ["%.4f" % (f / 1e6) for f in got], flush=True)
assert len(got) == 7 and all(min(abs(f - w) for f in got) <= 150 for w in want), got
assert abs(wf.f_lo - 14_024_000) < 1 and 14_124_000 <= wf.f_hi < 14_125_000, (wf.f_lo, wf.f_hi)
win.grab().save(os.path.join(out, "scan_stepped.png"))
# STOP puts the radio back where it was
sp.run_btn.click()
until(lambda: ctx.rig.state.freq == 14_074_000, 4, lambda: f"the radio was put back: {ctx.rig.state.freq}")
assert sp._stepper is None and not sp._frozen            # a stepped picture has no sound to hold
# choosing one of the signals found stops the stepping and goes to it
choose("step:100000")
until(lambda: sp._stepper is not None and sp._stepper.passes >= 1, 90, "a pass again")
show("found")
row = next(i for i, s in enumerate(sp.found) if abs(s.freq - 14_085_700) <= 150)
sp.list.setCurrentRow(row)
until(lambda: abs(ctx.rig.state.freq - (14_085_700 - 1500)) <= 150, 4, lambda: f"tuned below it: {ctx.rig.state.freq}")
assert sp._stepper is None and sp.where.currentData() == "live" and "1.5 kHz below" in sp.info.text()
until(lambda: any(abs(s.freq - 14_085_700) <= 100 for s in sp.found), 8, "and there it is, in what the radio hears now")
ctx.rig.set_ptt(True)                                    # (a transmission while LIVE is nothing to this page)
until(lambda: ctx.rig.state.ptt, 2, "keyed")
ctx.rig.set_ptt(False)
until(lambda: not ctx.rig.state.ptt, 2, "unkeyed")
# stepping is given up the moment the radio transmits
choose("step:100000")
until(lambda: sp._stepper is not None and sp._stepper.i >= 2, 20, "stepping")
ctx.rig.set_ptt(True)
until(lambda: sp._stepper is None and told("the radio is transmitting", "error"), 4, "stepping stopped for the transmission")
ctx.rig.set_ptt(False)
until(lambda: not ctx.rig.state.ptt, 2, "unkeyed")

# ---- an SDR receiver: LISTEN off freezes the picture and the last half minute ---------------------------------------------
played.clear()
hackrf = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(hackrf)
ctx.presetsChanged.emit()
ctx.rig.connect_preset(hackrf)
until(lambda: ctx.rig.connected and ctx.sdr_rx(), 4, "SDR receiver connected")
ctx.rig.set_freq(146_700_000)
ctx.rig.set_mode(Mode.FM)
choose("live")
until(lambda: ctx.sdr.connected and near(146_520_000, 3000), 15, "the station is in the live view")
assert not ctx.audio.running                             # the sound-card engine has been let go
sp.listen_btn.click()
until(lambda: ctx.voice.running, 3, "listening")
pump(3.0)                                                # a few seconds go by: the transmission one wants to hear again
assert sp.ring.held_s > 2.0
sp.listen_btn.click()                                    # LISTEN off
until(lambda: not ctx.voice.running, 3, "listening off")
assert sp._frozen and wf.frozen and sp.run_btn.text() == "START" and not sp._live_on
assert sp.held is not None and sp.held.end - sp.held.start > 2.0
assert wf.kept is not None and wf.kept[1] - wf.kept[0] > 2.3e6          # a HackRF: everything in the picture was kept
until(lambda: not ctx.sdr.running, 4, "the receiver is let go while frozen")
# a tap on the station, two seconds back: its tone (1000 Hz) is heard again
when = wf._times[0] - 2.0
row = int(np.argmin(np.abs(wf._times[:60] - when)))
y = wf._top() + (row + 0.5) * (wf.height() - wf._top()) / 160
tap(wf, wf._x(146_521_500), y)
until(lambda: played, 10, "played again from what was kept")
sound, rate, _speaker = played[-1]
print("heard again: %.1f s, pitch %.0f Hz" % (len(sound) / rate, pitch(sound[FS // 4:])), flush=True)
assert rate == FS and 1.0 < len(sound) / rate < 3.5 and abs(pitch(sound[FS // 4:]) - 1000) < 15
assert wf.marker == 146_520_000 and wf.heard is not None and "146.5200 MHz as NFM" in sp.info.text(), sp.info.text()
clips = ctx.clips.items()
assert len(clips) == 2 and "146.5200 NFM" in clips[0].label, [c.label for c in clips]
win.grab().save(os.path.join(out, "scan_frozen_sdr.png"))
# another way of listening, another tap: the same moment in AM
sp.mode_btns[sdr.AM].click()
pump(0.3)
tap(wf, wf._x(146_520_000), y)
until(lambda: len(played) >= 2 and "as AM" in sp.info.text(), 10, "played again as AM")
first = ctx.clips.items()[0].label
assert len(ctx.clips.items()) == 3 and "146.52" in first and " AM " in first, first
# a tap above the waterfall says how to do it
tap(wf, wf._x(146_520_000), 30)
assert "below the line" in sp.info.text()
assert ctx.rig.state.freq == 146_700_000                 # none of this tunes the receiver

# ---- CLIPS: what was heard again, and EXPORT ------------------------------------------------------------------------
texts = show("clips")
print("clips:", texts, flush=True)
assert len(texts) == 3 and sp.save_btn.text() == "EXPORT"
n = len(played)
sp.list.setCurrentRow(2)                                 # the first one, from the simulated radio
assert len(played) == n + 1 and "Playing the clip" in sp.info.text()
sp.save_btn.click()
kept = os.listdir(sp._export_dir)
assert len(kept) == 1 and kept[0].endswith("14.0740MHz_USB.wav") and told("Saved for good as"), kept
back, rate = capture.Clip(os.path.join(sp._export_dir, kept[0])).read()
assert rate == FS and len(back) > FS // 4
# only the ten newest are kept
for k in range(12):
    ctx.clips.save(sound, 146_520_000 + k, "NFM", time.time() + 100 + k)
assert len(show("clips")) == 10 and len(os.listdir(sp._export_dir)) == 1     # the one exported is nobody's to overwrite
inside(sp.save_btn, "EXPORT")
assert (win.width(), win.height()) == (853, 533)

# ---- START (or LISTEN) goes on ----------------------------------------------------------------------------------------
sp.listen_btn.click()
until(lambda: ctx.voice.running and sp._live_on and not sp._frozen, 6, "LISTEN goes on live")
assert sp.held is None and not wf.frozen and sp.run_btn.text() == "STOP"
until(lambda: sp.ring.held_s > 0.5, 6, "and what goes by is kept again")
win.show_page("LOG")
pump(0.5)
assert sp.ring.held_s == 0 and not sp._frozen            # leaving the page gives the memory back

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
