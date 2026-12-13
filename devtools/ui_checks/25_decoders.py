"""Decoding in the real UI, offline: a recording holding an APRS packet and a weather-radio alert is played
in place of the receiver and the text appears under MESSAGES DECODED (with a banner for the alert); and the
AIRCRAFT view fills its table from a stand-in for a HackRF on 1090 MHz."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_dec_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import ax25, same, sdr, sigstore
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.test_decoders import HEADER, POSITION, PlaneSource, _fm_from_audio

FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="146520000", FAKE_HACKRF_PACE="1")

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("sdr_kind", "hackrf")
ctx.sdr._make = lambda: sdr.HackRf(FAKE)             # before anything can start a real hackrf_transfer
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("grid", "JO22")                              # the Netherlands, where the reference aircraft are
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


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


def show(view):
    assert sp.show_what.select_data(view)
    sp.show_what.activated.emit(sp.show_what.currentIndex())
    pump(0.2)


def texts():
    return [sp.list.item(i).text() for i in range(sp.list.count())]


def make_recording(freq, audio, name_time):
    """A recording as REC would have made it, of a narrow-FM transmitter sending `audio`."""
    rec = sigstore.Recorder()
    rec.start(freq - sdr.OFFSET, freq, sdr.NFM, name_time)
    rec.samples(_fm_from_audio(audio, noise=0.03))
    rec.stop()


quiet = np.zeros(12_000, np.float32)
make_recording(144_390_000, np.concatenate([quiet, ax25.modulate(POSITION, amplitude=0.8), quiet, quiet]), 1_800_000_000.0)
make_recording(162_475_000, np.concatenate([quiet, same.encode(HEADER, 0.8), quiet, quiet, quiet]), 1_800_000_100.0)

sp = win.scan_page
rx_preset = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(rx_preset)
ctx.rig.connect_preset(rx_preset)
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "SDR receiver connected")
win.show_page("SCAN")
until(lambda: ctx.sdr.connected, 10, "receiver running")

# ---- a recorded packet, decoded on playback ----------------------------------------------------------------------
show("tapes")
assert len(texts()) == 2 and "162.4750 NFM" in texts()[0] and "144.3900 NFM" in texts()[1], texts()
sp.list.setCurrentRow(1)
until(lambda: ctx.sdr.tuner == "recording" and ctx.sdr.connected, 6, "playing the packet recording")
until(lambda: any(k == "APRS" for _, k, _, _ in ctx.messages.items), 15, "the packet was decoded")
when, kind, freq, text = ctx.messages.items[-1]
print(kind, freq, text, flush=True)
assert freq == 144_390_000 and text.startswith("N0ABC-9") and "38.123" in text and "on the road" in text
show("text")
assert len(texts()) == 1 and " APRS " in texts()[0]
sp.list.setCurrentRow(0)
assert "APRS on 144.3900 MHz: N0ABC-9" in sp.info.text()
pump(4.5)                                            # it plays round and round: the same packet is not listed again
assert len(ctx.messages.items) == 1
win.grab().save(os.path.join(out, "decoded_aprs.png"))

# ---- a recorded weather alert: decoded, listed, and shown whatever is on screen ---------------------------------------
show("tapes")
sp.list.setCurrentRow(next(i for i, t in enumerate(texts()) if "162.4750" in t))
until(lambda: ctx.rig.state.freq == 162_475_000, 4, "playing the alert recording")
until(lambda: told("WEATHER RADIO ALERT", "error"), 25, "the alert was decoded and shown")
alert = told("WEATHER RADIO ALERT", "error")[0]
print(alert, flush=True)
assert "on 162.475 MHz: Tornado Warning from the National Weather Service (station KJKL/NWS), for 3 areas in Kentucky" in alert
assert ctx.messages.items[-1][1] == "ALERT"
win.grab().save(os.path.join(out, "decoded_alert.png"))
show("tapes")
sp.list.setCurrentRow(0)                             # BACK TO THE RECEIVER
until(lambda: ctx.sdr.connected and ctx.sdr.tuner == "HackRF One", 8, "back on the receiver")

# ---- aircraft: a table from 1090 MHz -------------------------------------------------------------------------------
ctx.air_make = PlaneSource
assert sp.where.select_data("adsb")
sp.where.activated.emit(sp.where.currentIndex())
until(lambda: sp.air.running and not ctx.sdr.running, 5, "the aircraft view has the HackRF to itself")
until(lambda: len(sp.planes) >= 3, 12, "aircraft in the table")
pump(0.5)
print(texts(), "|", sp.state.text(), flush=True)
assert sp.show_what.currentData() == "air" and len(texts()) == 3
assert any(t.startswith("KLM1023") for t in texts()) and any("38.0k ft" in t and " km" in t for t in texts())
assert "HackRF on 1090 MHz: 3 aircraft in range" in sp.state.text()
row = next(i for i, t in enumerate(texts()) if "38.0k ft" in t)
sp.list.setCurrentRow(row)
print(sp.info.text(), flush=True)
assert "40621D: 38,000 ft" in sp.info.text() and "km away, bearing" in sp.info.text() and "messages heard" in sp.info.text()
win.grab().save(os.path.join(out, "aircraft.png"))
assert sp.where.select_data("live")                  # back to the live view: the aircraft decoder lets go
sp.where.activated.emit(sp.where.currentIndex())
until(lambda: not sp.air.running and ctx.sdr.connected, 8, "live again")
# without a HackRF the aircraft view says why not
ctx.settings.set("sdr_kind", "rtl")
notes.clear()
assert sp.where.select_data("adsb")
sp.where.activated.emit(sp.where.currentIndex())
pump(0.3)
assert told("Aircraft positions need a HackRF", "error") and not sp.air.running and sp.run_btn.text() == "START"

win.show_page("LOG")                                 # (the RIG page keeps the receiver, for its own waterfall)
until(lambda: not ctx.sdr.running, 4, "receiver let go")
win.show_page("RIG")

# ---- a radio's own sound card (here the simulator, in USB): NAVTEX and a weather fax chart ----------------------
from hertzmes import config, navtex, wefax
from hertzmes.rig import Mode

ctx.rig.connect_preset(ctx.presets.get("SIMULATOR"))
until(lambda: ctx.rig.connected and not ctx.sdr_rx(), 3, "the simulator connected")
ctx.rig.set_freq(8_682_000)
ctx.rig.set_mode(Mode.USB)
until(lambda: ctx.rig.state.freq == 8_682_000 and ctx.rig.state.mode == Mode.USB, 3, "tuned")
# The RIG page keeps the simulated band's sound running, and that reaches the decoders too: its blocks, mixed
# in between the ones handed over below, made the chart 46 to 56 lines tall in about one run in three.
win.show_page("LOG")
until(lambda: not ctx.audio.running, 3, "the sound engine is at rest")
before = len(ctx.messages.items)


def through_the_sound_card(audio):
    for i in range(0, len(audio), 1024):             # as the sound-card engine hands audio to its listeners
        while ctx.decoders._q.qsize() > 30:
            time.sleep(0.005)
        for fn in list(ctx.audio.monitors):
            fn(audio[i:i + 1024])
        if i % (1024 * 20) == 0:
            app.processEvents()


through_the_sound_card(navtex.encode("STORM WARNING. SEAS 6 METRES.", station="E", subject="B", serial=3))
until(lambda: any(k == "NAVTEX" for _, k, _, _ in ctx.messages.items[before:]), 15, "NAVTEX decoded")
_, _, freq, text = next(x for x in ctx.messages.items[before:] if x[1] == "NAVTEX")
print(text, flush=True)
assert freq == 8_682_000 and "EB03" in text and "STORM WARNING" in text
through_the_sound_card(np.concatenate([wefax.encode(wefax.test_chart(40), phasing_s=10, black_s=2),
                                       np.zeros(24_000, np.float32)]))
until(lambda: told("Weather fax chart saved"), 30, "the chart was saved")
pictures = list((config.data_dir() / "pictures").glob("fax-*.png"))
assert len(pictures) == 1 and pictures[0].stat().st_size > 1000
from PySide6.QtGui import QImage
img = QImage(str(pictures[0]))
assert img.width() == wefax.pixels_across(576) and 37 <= img.height() <= 43, (img.width(), img.height())

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
