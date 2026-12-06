"""What the SCAN page keeps: bookmarks, the record of signals heard, recordings and their playback, the
bookmark scanner and the list of decoded text. An SDR receiver alone; the HackRF is the stand-in
program tests/fake_hackrf.py."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_keep_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import audio, sdr, sigstore, timesync
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.widgets import FormDialog
from tests.test_sat import FakeSd

FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="162475000", FAKE_HACKRF_PACE="1")

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("sdr_kind", "hackrf")
ctx.sdr._make = lambda: sdr.HackRf(FAKE)             # before anything can start a real hackrf_transfer
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
audio._hostapi_index = lambda sd_: 0
ctx.voice._sd = FakeSd()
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
    assert w.isVisible() and w.height() >= least, f"{what}: shown={w.isVisible()} height={w.height()}"
    assert tl.x() >= m and tl.y() >= m and tl.x() + w.width() <= win.width() - m and \
        tl.y() + w.height() <= win.height() - m, f"{what} is outside the margins"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def answer(action, fill=None):
    """Run `action` (which opens a window and waits) and press its right-hand button."""
    def press():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
        if fill and isinstance(dlg, FormDialog):
            for key, text in fill.items():
                dlg.edits[key].setText(text)
        dlg.accept()
    QTimer.singleShot(300, press)
    action()


def show(view):
    assert sp.show_what.select_data(view)
    sp.show_what.activated.emit(sp.show_what.currentIndex())
    pump(0.2)


def texts():
    return [sp.list.item(i).text() for i in range(sp.list.count())]


sp = win.scan_page
rx_preset = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(rx_preset)
ctx.rig.connect_preset(rx_preset)
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "SDR receiver connected")
ctx.rig.set_freq(162_400_000)
win.show_page("SCAN")
until(lambda: ctx.sdr.connected and [s for s in sp.found if abs(s.freq - 162_475_000) < 3000], 12, "station found")
for w, what in ((sp.show_what, "list chooser"), (sp.save_btn, "SAVE"), (sp.rec_btn, "REC"), (sp.step_btn, "SCAN"),
                (sp.listen_btn, "LISTEN")):
    inside(w, what)
inside(sp.list, "list", 70)

# ---- a bookmark from the signal chosen --------------------------------------------------------------------------
sp.list.setCurrentRow(0)
until(lambda: ctx.rig.state.freq == 162_475_000, 3, "tuned")
answer(sp.save_btn.click, {"name": "Weather"})
assert [(b.name, b.freq, b.mode) for b in ctx.bookmarks.items] == [("Weather", 162_475_000, "NFM")]
assert told("Saved: Weather, 162.4750 MHz NFM")
ctx.bookmarks.put("Quiet channel", 162_000_000, sdr.NFM)
ctx.bookmarks.put("Elsewhere", 161_500_000, sdr.NFM)
show("marks")
print(texts(), flush=True)
assert len(texts()) == 3 and texts()[2].split()[0] == "162.4750" and texts()[2].endswith("Weather")
assert sp.save_btn.text() == "DELETE"
sp.list.setCurrentRow(1)                             # tapping a bookmark goes there
until(lambda: ctx.rig.state.freq == 162_000_000, 2, "tuned to a bookmark")
assert "Bookmark: Quiet channel" in sp.info.text()
assert sigstore.Bookmarks().at(162_475_000).name == "Weather"         # and they are on disk

# ---- everything found is remembered -----------------------------------------------------------------------------
show("heard")
print(texts(), flush=True)
assert len(texts()) == 1 and texts()[0].split()[:2] == ["162.4750", "now"] and "NOAA" in texts()[0]
assert sp.save_btn.text() == "CLEAR"
sp.list.setCurrentRow(0)
until(lambda: ctx.rig.state.freq == 162_475_000, 2, "tuned to something heard before")
assert "NOAA Weather Radio. Found 1 time(s)" in sp.info.text(), sp.info.text()

# ---- record, then play it back in place of the receiver ---------------------------------------------------------
show("found")
until(lambda: ctx.sdr.squelch_open, 4, "on the station")
sp.rec_btn.click()
until(lambda: ctx.recorder.running and ctx.recorder.seconds > 2.0, 6, "recording")
assert sp.rec_btn.isChecked() and sp.rec_btn.text().endswith(" s")
sp.rec_btn.click()
until(lambda: told("Recorded"), 2, "recording stopped")
assert not ctx.recorder.running and sp.rec_btn.text() == "REC" and ctx.sdr.tap is None
recs = sigstore.recordings()
assert len(recs) == 1 and recs[0].freq == 162_475_000 and 1.9 < recs[0].seconds < 4.0, recs
assert recs[0].path.with_suffix(".wav").stat().st_size > 40_000
show("tapes")
assert texts() == [recs[0].label] and sp.save_btn.text() == "DELETE"
sp.list.setCurrentRow(0)
until(lambda: ctx.sdr.connected and ctx.sdr.tuner == "recording", 6, "playing the recording")
until(lambda: ctx.sdr.squelch_open, 4, "the recorded station is heard")
assert texts()[0] == "BACK TO THE RECEIVER" and "Playing the recording" in sp.info.text()
assert "recording on 162.4750 MHz" in sp.state.text(), sp.state.text()
win.grab().save(os.path.join(out, "scan_playback.png"))
sp.rec_btn.click()                                   # a recording of a recording is refused
pump(0.2)
assert told("Recording needs the LIVE view", "error") and not sp.rec_btn.isChecked()
sp.list.setCurrentRow(0)                             # back to the receiver
until(lambda: ctx.sdr.connected and ctx.sdr.tuner == "HackRF One", 8, "back on the receiver")
assert texts() == [recs[0].label]

# ---- the scanner steps through the bookmarks and stays where someone is ------------------------------------------
visited = []
ctx.rig.stateChanged.connect(lambda st: visited.append(st.freq) if not visited or visited[-1] != st.freq else None)
sp.step_btn.click()
assert sp.step_btn.isChecked() and sp.show_what.currentData() == "marks"
until(lambda: 161_500_000 in visited and 162_000_000 in visited, 8, "stepped over the quiet bookmarks")
until(lambda: ctx.rig.state.freq == 162_475_000 and ctx.sdr.squelch_open, 8, "reached the station")
pump(3.0)
assert ctx.rig.state.freq == 162_475_000, "it did not stay on the busy bookmark"
assert "Scanning: 162.4750 MHz NFM, Weather" in sp.info.text() and sp.list.currentRow() == 2
win.grab().save(os.path.join(out, "scan_scanner.png"))
sp.step_btn.click()
at = ctx.rig.state.freq
pump(1.5)
assert not sp.step_btn.isChecked() and ctx.rig.state.freq == at

# ---- decoded text is listed, newest first ---------------------------------------------------------------------------
show("text")
notes.clear()
ctx.decodedText.emit("APRS", 144_390_000, "N0ABC-9: position 38.123N 84.456W")       # as the decoders hand text on
ctx.decodedText.emit("ALERT", 162_475_000, "Required Weekly Test from the National Weather Service")
pump(0.3)
assert len(texts()) == 2 and " ALERT " in texts()[0] and " APRS " in texts()[1], texts()
assert told("WEATHER RADIO ALERT on 162.475 MHz: Required Weekly Test", "error")    # an alert is shown on any screen
sp.list.setCurrentRow(0)
assert "ALERT on 162.4750 MHz: Required Weekly Test" in sp.info.text()
assert "\tAPRS\t144.3900\tN0ABC-9" in open(ctx.messages.path, encoding="utf-8").read()   # and it is on disk

# ---- deleting -----------------------------------------------------------------------------------------------------
show("marks")
sp.list.setCurrentRow(0)
answer(sp.save_btn.click)
assert [b.name for b in ctx.bookmarks.items] == ["Quiet channel", "Weather"] and len(texts()) == 2
show("tapes")
sp.list.setCurrentRow(0)
until(lambda: ctx.sdr.tuner == "recording", 6, "playing again (a tap on a recording plays it)")
answer(sp.save_btn.click)                            # deleting the one being played stops it first
until(lambda: sigstore.recordings() == [] and texts() == [], 5, "recording deleted")
until(lambda: ctx.sdr.connected and ctx.sdr.tuner == "HackRF One", 8, "back on the receiver after the delete")
assert not list((sigstore.recordings_dir()).iterdir())
show("heard")
answer(sp.save_btn.click)
assert texts() == [] and not ctx.activity.items

win.show_page("LOG")                                     # (the RIG page keeps the receiver, for its own waterfall)
until(lambda: not ctx.sdr.running, 4, "receiver let go")
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
