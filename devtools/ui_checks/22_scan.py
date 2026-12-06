"""The SCAN page with an SDR receiver by itself (no transceiver): the wide LIVE waterfall, the list of
signals found and what each probably is, choosing one and listening, the listening modes, sweeping a
band, and the refusals to transmit. The HackRF is the stand-in program tests/fake_hackrf.py."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_scan_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import audio, sdr
from hertzmes.rig import Mode
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.test_sat import FakeSd

FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
hack_log = os.path.join(out, "hackrf_args.txt")
os.environ.update(FAKE_HACKRF_STATION="162475000", FAKE_HACKRF_PACE="1", FAKE_HACKRF_LOG=hack_log,
                  FAKE_HACKRF_STATIONS="146520000,162475000/15000,150100000/200000")

app = QApplication([])
app.setStyle("Fusion")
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
win.scan_page._program = FAKE + ["--sweep"]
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


def near(hz, tol=3000):
    return [s for s in sp.found if abs(s.freq - hz) <= tol]


# ---- an SDR receiver as the radio, by itself -----------------------------------------------------------------------
sp = win.scan_page
win.show_page("SCAN")
pump(0.4)
assert "connect a radio on the RIG page" in sp.state.text(), sp.state.text()
hackrf = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(hackrf)
ctx.presetsChanged.emit()
ctx.rig.connect_preset(hackrf)
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "SDR receiver connected")
assert ctx.rig.receive_only and ctx.sdr_rx()
ctx.rig.set_freq(162_400_000)
ctx.rig.set_mode(Mode.FM)

# ---- LIVE: everything the HackRF delivers, and the signal in it --------------------------------------------------------
until(lambda: ctx.sdr.connected and near(162_475_000), 12, "the station was found in the live view")
print("live span %.3f to %.3f MHz, %d signal(s): %s" % (sp.wf.f_lo / 1e6, sp.wf.f_hi / 1e6, len(sp.found),
      [sp.list.item(i).text() for i in range(sp.list.count())]), flush=True)
assert 2.3e6 < sp.wf.f_hi - sp.wf.f_lo < 2.5e6 and sp.wf.f_lo < 162_400_000 < sp.wf.f_hi
assert len(sp.found) <= 3, "noise is being listed as signals"
row = sp.found.index(near(162_475_000)[0])
assert "NOAA Weather Radio" in sp.list.item(row).text() and sp.list.item(row).text().lstrip().startswith("162.47")
assert "HackRF One on 162.4000 MHz, NFM" in sp.state.text(), sp.state.text()
for w, what in ((sp.where, "view chooser"), (sp.run_btn, "START/STOP"), (sp.listen_btn, "LISTEN")):
    inside(w, what)
for mode, b in sp.mode_btns.items():
    inside(b, mode + " button")
inside(sp.list, "signal list", 80)
inside(sp.wf, "waterfall", 140)
tl = sp.info.mapTo(win, QPoint(0, 0))
assert tl.y() + sp.info.height() <= win.height() - m

starts = len(open(hack_log).read().splitlines())
sp.list.setCurrentRow(row)                           # choose it: tuned, named, and the mode that fits
until(lambda: ctx.rig.state.freq == 162_475_000, 3, "tuned to the signal")
print(sp.info.text(), flush=True)
assert sp.info.text().startswith("162.4750 MHz. ") and "NOAA Weather Radio" in sp.info.text()
assert "narrow FM" in sp.info.text() and "alert bursts are decoded" in sp.info.text()
assert sp.mode_btns["NFM"].isChecked() and ctx.sdr.mode == "NFM" and sp.wf.marker == 162_475_000
win.grab().save(os.path.join(out, "scan_live.png"))
assert len(open(hack_log).read().splitlines()) == starts      # tuned inside what it already delivers

# NR: on by default; the stand-in station is one endless steady tone, which noise reduction counts as a
# whistle and takes out of what is HEARD, while the decoders go on getting it as it came
assert sp.nr_btn.isChecked() and ctx.voice.denoise and sp.nr_btn.height() >= 44
inside(sp.nr_btn, "NR")
sp.listen_btn.click()                                # heard on the laptop's speaker; nothing to talk into
until(lambda: ctx.voice.running and ctx.sdr.squelch_open, 6, "listening")
assert [(s.kind, s.device) for s in fake.streams if not s.closed] == [("out", 1)], "more than the speaker was opened"
raw = []
ctx.sdr.passive.append(raw.append)                   # beside the speaker, as a decoder listens
pump(3.0)                                            # long enough for it to learn the background
fake.pull(1, 48_000)
pump(0.6)
quiet = np.abs(np.concatenate([fake.pull(1, 4800) for _ in range(4)])).max()
raw_peak = np.abs(np.concatenate(raw)[-12_000:]).max()
assert raw_peak > 0.1, "the decoders' audio was changed"
ctx.sdr.passive.remove(raw.append)
sp.nr_btn.click()                                    # off: the speaker hears it as it came
assert not ctx.voice.denoise and not ctx.settings.get("noise_reduction")
assert not win.rig_page.nr_btn.isChecked(), "the NR switches on the other pages did not follow"
fake.pull(1, 48_000)
pump(0.8)
loud = np.abs(np.concatenate([fake.pull(1, 4800) for _ in range(4)])).max()
print(f"speaker peak with NR on {quiet:.3f}, off {loud:.3f}; the decoders' audio {raw_peak:.3f}", flush=True)
assert loud > 0.1, "nothing reached the speaker"
assert quiet < loud / 4, "noise reduction did not turn the steady whistle down"
assert sp.listen_btn.isChecked()

# the listening modes; broadcast FM stays chosen although the radio only knows "FM"
sp.mode_btns["AM"].click()
until(lambda: ctx.sdr.mode == "AM" and ctx.rig.state.mode == Mode.AM, 2, "AM")
sp.mode_btns["WFM"].click()
until(lambda: ctx.sdr.mode == "WFM" and ctx.rig.state.mode == Mode.FM, 2, "broadcast FM")
pump(1.0)
assert ctx.sdr.mode == "WFM" and sp.mode_btns["WFM"].isChecked()
sp.mode_btns["USB"].click()
until(lambda: ctx.sdr.mode == "USB" and ctx.rig.state.mode == Mode.USB, 2, "USB")
sp.mode_btns["NFM"].click()
until(lambda: ctx.sdr.mode == "NFM" and ctx.rig.state.mode == Mode.FM, 2, "narrow FM again")

# a tap on the waterfall away from any signal tunes to the bare frequency
x = int((161_900_000 - sp.wf.f_lo) / (sp.wf.f_hi - sp.wf.f_lo) * sp.wf.width())
QTest.mouseClick(sp.wf, Qt.LeftButton, pos=QPoint(x, sp.wf.height() // 2))
until(lambda: abs(ctx.rig.state.freq - 161_900_000) < 3000, 2, "tuned by a tap")
assert "Marine VHF" in sp.info.text() and "kHz wide" not in sp.info.text(), sp.info.text()

# ---- a sweep across a band: more signals, each one named -------------------------------------------------------------
assert sp.where.select_data("136:174")
sp.where.activated.emit(sp.where.currentIndex())
until(lambda: sp.sweep.running and not ctx.voice.running and not ctx.sdr.running, 5, "sweeping, and nothing else has the HackRF")
until(lambda: len(sp.found) >= 3 and near(146_520_000, 20_000) and near(150_100_000, 60_000), 12, "sweep found the signals")
print("sweep %.0f to %.0f MHz: %s" % (sp.wf.f_lo / 1e6, sp.wf.f_hi / 1e6,
      [sp.list.item(i).text() for i in range(sp.list.count())]), flush=True)
assert sp.wf.f_lo == 136e6 and abs(sp.wf.f_hi - 174e6) < 20_000 and len(sp.found) == 3, sp.found
assert all(abs(s.freq - want) <= 7000 for s, want in zip(sorted(sp.found, key=lambda s: s.freq),
                                                         (146_520_000, 150_100_000, 162_475_000))), sp.found
texts = " | ".join(sp.list.item(i).text() for i in range(sp.list.count()))
assert "Amateur 2 m" in texts and "NOAA Weather Radio" in texts and "Military and federal" in texts
assert "Sweeping 136 to 174 MHz" in sp.state.text()
x = int((146_520_000 - sp.wf.f_lo) / (sp.wf.f_hi - sp.wf.f_lo) * sp.wf.width()) + 6       # a finger, not a pin
QTest.mouseClick(sp.wf, Qt.LeftButton, pos=QPoint(x, sp.wf.height() // 2))
pump(0.3)
print(sp.info.text(), flush=True)
assert sp.info.text().startswith("146.5") and "Amateur 2 m" in sp.info.text() and "dB over the noise" in sp.info.text()
win.grab().save(os.path.join(out, "scan_sweep.png"))
sp.listen_btn.click()                                # LISTEN ends the sweep and goes to the signal
until(lambda: not sp.sweep.running and ctx.voice.running and ctx.sdr.connected, 8, "from sweeping to listening")
assert sp.where.currentData() == "live" and abs(ctx.rig.state.freq - 146_520_000) <= 7000
# a frequency read from a sweep is only good to a few kHz: the live view then finds the signal exactly
os.environ["FAKE_HACKRF_STATION"] = "162475000"
assert sp.where.select_data("136:174")
sp.where.activated.emit(sp.where.currentIndex())
until(lambda: sp.sweep.running and near(162_475_000, 7000), 12, "sweeping again")
sp.list.setCurrentRow(sp.found.index(near(162_475_000, 7000)[0]))
pump(0.3)
sp.listen_btn.click()
until(lambda: ctx.rig.state.freq == 162_475_000 and sp._coarse == 0.0, 12, "the live view refined the frequency")
assert sp.info.text().startswith("162.4750 MHz. ")
sp.listen_btn.click()
until(lambda: not ctx.voice.running, 2, "listening off")
lines = open(hack_log).read().splitlines()
assert all(" -t" not in ln and "-a 1" not in ln and "-x" not in ln for ln in lines), lines

# WIDE: twenty megahertz swept around wherever the receiver was tuned
ctx.rig.set_freq(148_000_000)
until(lambda: ctx.rig.state.freq == 148_000_000, 2, "tuned to 148 MHz")
assert sp.where.select_data("wide")
sp.where.activated.emit(sp.where.currentIndex())
until(lambda: sp.sweep.running and not ctx.sdr.running, 5, "the wide sweep started")
mid = round(ctx.rig.state.freq / 1e6)
assert (sp.sweep.lo, sp.sweep.hi) == (mid - 10, mid + 10), (sp.sweep.lo, sp.sweep.hi, ctx.rig.state.freq)
until(lambda: near(146_520_000, 20_000) and near(150_100_000, 60_000), 12, "the wide sweep found the signals")
assert sp.where.select_data("live")
sp.where.activated.emit(sp.where.currentIndex())
until(lambda: not sp.sweep.running and ctx.sdr.connected, 8, "live again")

# STOP, and leaving the page, let go of the receiver
sp.run_btn.click()
until(lambda: not ctx.sdr.running and sp.run_btn.text() == "START", 4, "stopped")
sp.run_btn.click()
until(lambda: ctx.sdr.running, 4, "started again")
win.show_page("LOG")
until(lambda: not ctx.sdr.running and not sp.sweep.running, 4, "let go on leaving the page")
win.show_page("RIG")                                 # the RIG page takes the receiver for its own waterfall
until(lambda: ctx.sdr.running, 4, "the RIG page shows the band")

# ---- a receiver does not transmit, whatever is pressed ---------------------------------------------------------------
notes.clear()
rp = win.rig_page
QTest.mousePress(rp.ptt, Qt.LeftButton)
until(lambda: told("cannot transmit", "error"), 2, "PTT refused")
QTest.mouseRelease(rp.ptt, Qt.LeftButton)
pump(0.3)
assert not ctx.rig.state.ptt
win.show_page("DIGI")
until(lambda: ctx.audio.running, 5, "DIGI hears through the receiver")
assert win.digi_page.transmit(np.zeros(1200, dtype=np.float32)) is False
assert told("This is a receiver: nothing can be sent", "error") and not ctx.audio.tx_active
win.show_page("RIG")

# ---- SETUP > RADIOS: nothing to fill in for a receiver ---------------------------------------------------------------
win.show_page("SETUP")
radios = win.setup_page.tabs.widget(0)
win.setup_page.tabs.setCurrentIndex(0)
radios._new()
radios.maker.select_data("SDR")
radios._maker_changed()
assert radios.model.currentData() == "sdr-receiver" and radios.ptt.currentData() == "none"
assert not any(w.isEnabled() for w in (radios.port, radios.baud, radios.ptt, radios.ptt_port, radios.audio_in, radios.audio_out))
assert "cannot transmit" in radios.status.text()
radios.name.setText("RX2")
p = radios._form_preset()
assert p is not None and (p.model_id, p.ptt, p.rx_in) == ("sdr-receiver", "none", sdr.IN)

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
