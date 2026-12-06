"""An SDR as the receive side of a hand-tuned FM radio (a TH-9800 on a sound interface), in the real UI:
SETUP > SDR, the radio's bands on the RIG page, VOICE and the DIGI page hearing through the SDR, and a
satellite pass where the SDR follows the downlink by itself. rtl_tcp is the stand-in in
tests/rtl_server.py on 127.0.0.1; the keying line and sound devices are stand-ins too."""
import tempfile
import os, sys, time, traceback
from datetime import timedelta, datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_sdr_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import audio, sat, sdr
from hertzmes import winsound
from hertzmes.rig import Mode, cm108
from hertzmes.rig import manager as mgr_mod

cm108.backend = cm108._Nowhere()       # a Digirig Lite left plugged in must not change what the form offers
winsound.backend = winsound._Nowhere()
from hertzmes.rig.other import ManualRig
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.rtl_server import RtlStandIn
from tests.test_sat import ISS_TLE, FakeSd, Line

sat.tle_cache_path().write_text(ISS_TLE)
rtl = RtlStandIn(station_hz=146_520_000, pace=1.0)

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("sdr_addr", rtl.address)          # before anything can reach for the real port 1234
ctx.set("noise_reduction", False)                   # this check is about routing: the stand-in sends one steady tone
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM76")
obs = ctx.observer()
fake = FakeSd()
audio._hostapi_index = lambda sd_: 0
ctx.voice._sd = fake
line = Line()
real_build = mgr_mod.build_rig
mgr_mod.build_rig = lambda preset: ManualRig(lambda: line) if preset.model.protocol == "manual" else real_build(preset)

so50 = sat.parse_tle(ISS_TLE)["SO-50"]
the_pass = sat.next_passes(so50, obs, start=datetime(2024, 1, 2, tzinfo=timezone.utc), hours=48, min_el=30, limit=1)[0]
clock = {"base": the_pass.aos + timedelta(seconds=60), "t0": time.time()}
sat.utcnow = lambda: clock["base"] + timedelta(seconds=time.time() - clock["t0"])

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


def inside(w, what):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= 44, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


# ---- SETUP > SDR -----------------------------------------------------------------------------------------------------
win.show_page("SETUP")
tabs = win.setup_page.tabs
names = [tabs.tabText(i) for i in range(tabs.count())]
assert names[-1] == "SDR", names
bar = tabs.tabBar()
print("tab bar ends at", bar.tabRect(tabs.count() - 1).right(), "of", bar.width(), flush=True)
assert bar.tabRect(tabs.count() - 1).right() <= bar.width(), "the SDR tab does not fit in the tab bar"
tabs.setCurrentWidget(win.setup_page.sdr_tab)
tab = win.setup_page.sdr_tab
pump(0.3)
assert tab.addr.text() == rtl.address and tab.gain.currentData() == "auto" and tab.squelch.isChecked()
assert not tab.duplex.isChecked() and "Not in use" in tab.state.text()
assert tab.kind.currentData() == "rtl" and tab.where_cap.text().startswith("RTL_TCP ADDRESS")
for w, what in ((tab.kind, "RECEIVER"), (tab.addr, "address"), (tab.gain, "gain"), (tab.ppm, "correction"), (tab.squelch, "SQUELCH"),
                (tab.duplex, "HEAR WHILE TALKING"), (tab.test_btn, "TEST")):
    inside(w, what)
tl = tab.help.mapTo(win, QPoint(0, 0))
assert tl.y() + tab.help.height() <= win.height() - m, "the help text runs off the screen"
tab.test_btn.click()
until(lambda: told("RTL-SDR found"), 5, "TEST found the stand-in")
assert "tuner R820T" in told("RTL-SDR found")[0] and tab.test_btn.isEnabled()
tab.ppm.setText("two")
tab.ppm.editingFinished.emit()
assert told("whole number", "error") and ctx.settings.get("sdr_ppm") == 0
tab.ppm.setText("-2")
tab.ppm.editingFinished.emit()
tab.gain.select_data("30")
tab.gain.activated.emit(tab.gain.currentIndex())
assert ctx.settings.get("sdr_ppm") == -2 and ctx.settings.get("sdr_gain") == "30"
win.grab().save(os.path.join(out, "setup_sdr.png"))

# ---- the TH-9800: its four bands, FM only, receive through the SDR --------------------------------------------------
radios = tabs.widget(0)
tabs.setCurrentIndex(0)
radios._new()
radios.maker.select_data("TYT")
radios._maker_changed()
assert radios.model.currentData() == "tyt-th9800" and radios.ptt.currentData() == "rts"
assert radios.audio_in.findData(sdr.IN) == 1 and radios.audio_out.findData(sdr.IN) < 0
ht = Preset("TH-9800", "tyt-th9800", port="COM99", ptt="rts", audio_in=sdr.IN, audio_out="Radio TX")
ctx.presets.put(ht)
ctx.presetsChanged.emit()
ctx.rig.connect_preset(ht)
until(lambda: ctx.rig.connected, 3, "TH-9800 connected")
win.show_page("RIG")
rp = win.rig_page
pump(0.3)
on = sorted(n for n, b in rp.band_btns.items() if b.isEnabled())
assert on == ["10m", "2m", "6m", "70cm"], on
assert [mode.value for mode, b in rp.mode_btns.items() if b.isEnabled()] == ["FM", "DATA-FM"]
for band, hz in (("10m", 29_600_000), ("6m", 52_525_000), ("70cm", 446_000_000), ("2m", 146_520_000)):
    QTest.mouseClick(rp.band_btns[band], Qt.LeftButton)
    until(lambda: ctx.rig.state.freq == hz and ctx.rig.state.mode == Mode.FM, 2, band + " noted")
assert ctx.sdr_rx()                                   # (the RIG page's waterfall has the SDR running: December 2026)
win.grab().save(os.path.join(out, "rig_th9800.png"))

# VOICE: the SDR is heard on the laptop's speaker, tuned where the radio is
rp.voice_btn.click()
until(lambda: ctx.voice.running and ctx.sdr.connected, 5, "SDR receiving for the voice link")
until(lambda: rtl.last(1) == 146_520_000 - sdr.OFFSET and ctx.sdr.squelch_open, 5, "tuned to the radio's frequency")
assert rtl.last(4) == 300 and rtl.last(5) == 0xFFFFFFFE          # the gain and correction that were set
pump(0.6)
heard = np.concatenate([fake.pull(1, 4800) for _ in range(4)])
assert np.abs(heard).max() > 0.1, "nothing reached the speaker"
QTest.mouseClick(rp.band_btns["70cm"], Qt.LeftButton)            # move the radio: the SDR goes with it
until(lambda: rtl.last(1) == 446_000_000 - sdr.OFFSET, 3, "SDR followed to 70 cm")
until(lambda: not ctx.sdr.squelch_open, 3, "no station there")
QTest.mouseClick(rp.band_btns["2m"], Qt.LeftButton)
until(lambda: ctx.sdr.squelch_open, 4, "back on the station")
win.show_page("SETUP")
tabs.setCurrentWidget(tab)
pump(1.3)
print(tab.state.text(), flush=True)
assert "Receiving 146.5200 MHz FM. Tuner R820T" in tab.state.text() and "squelch OPEN" in tab.state.text()
win.show_page("RIG")
rp.voice_btn.click()
until(lambda: not ctx.voice.running, 3, "voice link off")
win.show_page("LOG")                                 # (the RIG page itself keeps the SDR, for its waterfall)
until(lambda: not ctx.sdr.running, 3, "SDR let go with the voice link")

# ---- DIGI: the decoders and the waterfall take their audio from the SDR ---------------------------------------------
rows = []
ctx.audio.spectrum.connect(lambda row, peak: rows.append(row))
win.show_page("DIGI")
dp = win.digi_page
until(lambda: ctx.audio.running and ctx.sdr.connected, 5, "audio from the SDR")
until(lambda: len(rows) > 20, 6, "waterfall rows")
print(dp.status.text(), flush=True)
assert dp.status.text() == "Audio: SDR receiver"
peak_hz = int(np.argmax(rows[-1])) * 12000 / 4096
assert abs(peak_hz - 1000) < 15, peak_hz                         # the station's tone, at 1 kHz on the waterfall
win.grab().save(os.path.join(out, "digi_sdr.png"))
win.show_page("LOG")
until(lambda: not ctx.audio.running and not ctx.sdr.running, 3, "SDR let go with the DIGI page")

# ---- a satellite pass: the SDR follows the downlink exactly, the operator only sets the transmitter ----------------------
win.show_page("SAT")
sp = win.stack.currentWidget()
row = next(i for i in range(sp.list.count()) if sp.list.item(i).text() == "SO-50")
sp.list.setCurrentRow(row)
pump(1.2)
tp = sp.tp
rx_shown = round(float(sp.vals["rx"].text()) * 1e6)
print("receive", sp.vals["rx"].text(), "transmit", sp.vals["tx"].text(), flush=True)
assert rx_shown % 5000 != 0 and abs(rx_shown - sat.tuning(tp, sat.look(so50, obs).range_rate).rx) < 300
assert sp.vals["tx"].text() == "145.8500" and sp.doppler_btn.text() == "DIAL PROMPTS"
notes.clear()
sp.doppler_btn.click()
sp.listen_btn.click()
until(lambda: ctx.voice.running and ctx.sdr.connected, 5, "listening through the SDR")
until(lambda: told("DIAL NOW"), 3, "told where to transmit")
assert told("DIAL NOW") == ["DIAL NOW: transmit 145.8500 MHz (the SDR receiver is following the downlink)"]
until(lambda: abs(ctx.rig.state.freq - sat.tuning(tp, sat.look(so50, obs).range_rate).rx) < 400, 3, "frequency noted")
until(lambda: abs(rtl.last(1) + sdr.OFFSET - ctx.rig.state.freq) == 0, 3, "SDR tuned to it")
first = ctx.rig.state.freq
QTest.mousePress(sp.talk_btn, Qt.LeftButton)                     # it goes on following while transmitting
until(lambda: ctx.rig.state.ptt and ("rts", True) in line.lines, 2, "keyed")
clock["base"] += timedelta(seconds=330)                          # to about the middle of the pass
until(lambda: ctx.rig.state.freq < first - 5000, 4, "followed down during the over")
until(lambda: rtl.last(1) + sdr.OFFSET == ctx.rig.state.freq, 3, "and so did the SDR")
QTest.mouseRelease(sp.talk_btn, Qt.LeftButton)
until(lambda: not ctx.rig.state.ptt, 2, "unkeyed")
pump(1.5)
assert len(told("DIAL NOW")) == 1                                 # a 2 m uplink is never moved: no more prompts
win.grab().save(os.path.join(out, "sat_sdr.png"))
sp.doppler_btn.click()
sp.listen_btn.click()
until(lambda: not ctx.sdr.running, 3, "SDR let go")

# ---- rtl_tcp goes away: said once, in words that say what to do --------------------------------------------------
notes.clear()
rtl.close()
sp.listen_btn.click()
until(lambda: told("rtl_tcp", "error"), 8, "told that rtl_tcp is not there")
pump(4.0)
assert len(told("rtl_tcp", "error")) == 1 and "SETUP > SDR" in told("rtl_tcp", "error")[0], notes
sp.listen_btn.click()

# ---- a HackRF One instead: received through the stand-in for its hackrf_transfer program -------------------------
FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
hack_log = os.path.join(out, "hackrf_args.txt")
os.environ.update(FAKE_HACKRF_STATION="146520000", FAKE_HACKRF_LOG=hack_log, FAKE_HACKRF_PACE="1")
sdr.find_hackrf = lambda path="": ""                 # as on a computer without the HackRF tools
win.show_page("SETUP")
tabs.setCurrentWidget(tab)
tab.kind.select_data("hackrf")
tab.kind.activated.emit(tab.kind.currentIndex())
pump(0.3)
assert ctx.settings.get("sdr_kind") == "hackrf" and tab.where_cap.text().startswith("HACKRF_TRANSFER PROGRAM")
assert tab.addr.text() == "" and "never made to transmit" in tab.help.text()
for w, what in ((tab.kind, "RECEIVER"), (tab.addr, "program"), (tab.test_btn, "TEST"), (tab.duplex, "HEAR WHILE TALKING")):
    inside(w, what)
tl = tab.help.mapTo(win, QPoint(0, 0))
assert tl.y() + tab.help.height() <= win.height() - m, "the HackRF help text runs off the screen"
notes.clear()
tab.test_btn.click()
until(lambda: told("The hackrf_transfer program was not found", "error"), 3, "told the tools are missing")
sdr.find_hackrf = lambda path="": r"X:\tools\hackrf_transfer.exe"
sdr.hackrf_info = lambda program: "HackRF One found, firmware 2026.01.3."
tab.test_btn.click()
until(lambda: told("HackRF One found"), 3, "TEST names the HackRF")
win.grab().save(os.path.join(out, "setup_sdr_hackrf.png"))
ctx.sdr._make = lambda: sdr.HackRf(FAKE)             # the receiver starts the stand-in program
win.show_page("RIG")
QTest.mouseClick(rp.band_btns["2m"], Qt.LeftButton)
until(lambda: ctx.rig.state.freq == 146_520_000, 2, "on 2 m")
# the RIG page's waterfall has the HackRF running already (December 2026): once it is on 2 m...
until(lambda: ctx.sdr.connected and ctx.sdr.freq == 146_520_000, 10, "the RIG page shows the band through the HackRF")
pump(0.5)
n0 = len(open(hack_log).read().splitlines())
rp.voice_btn.click()
until(lambda: ctx.voice.running and ctx.sdr.connected and ctx.sdr.squelch_open, 10, "hearing through the HackRF")
assert ctx.sdr.tuner == "HackRF One"
pump(0.6)
assert np.abs(np.concatenate([fake.pull(1, 4800) for _ in range(4)])).max() > 0.1, "nothing reached the speaker"
ctx.rig.set_freq(146_495_000)                        # the next channel down: followed in software, no restart
until(lambda: not ctx.sdr.squelch_open, 3, "off the station")
ctx.rig.set_freq(146_520_000)
until(lambda: ctx.sdr.squelch_open, 3, "and back on it")
starts = open(hack_log).read().splitlines()
print("hackrf_transfer was started with:", starts, flush=True)
assert len(starts) == n0 and starts[-1].startswith("-r - -f 145860000 -s 2400000 -a 0 -l 32 ")      # no restart
QTest.mouseClick(rp.band_btns["70cm"], Qt.LeftButton)            # another band: the program is started again there
until(lambda: len(open(hack_log).read().splitlines()) == n0 + 1, 5, "restarted for 70 cm")
rp.voice_btn.click()
win.show_page("LOG")                                 # (the RIG page itself keeps it, for its waterfall)
until(lambda: not ctx.sdr.running, 4, "HackRF let go")
assert all(" -t" not in ln and "-x" not in ln and "-a 1" not in ln for ln in open(hack_log).read().splitlines())

mgr_mod.build_rig = real_build
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
