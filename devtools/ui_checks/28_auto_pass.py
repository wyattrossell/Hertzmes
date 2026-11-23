"""AUTO on the SAT page: an unattended pass recorded by an SDR receiver (the stand-in HackRF program),
with the page's clock moved to just before a pass, through it and past it. Then the same for a Meteor
weather satellite, whose recording is handed to the picture decoder afterwards."""
import tempfile
import os, sys, time, traceback
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_auto_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import sat, sdr, sigstore
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.test_sat import ISS_TLE

FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="436795000", FAKE_HACKRF_PACE="1")
# SO-50's elements twice more, under the names a Meteor satellite has in CelesTrak's weather group
so50_lines = ISS_TLE.split("SO-50\n")[1]
sat.tle_cache_path().write_text(ISS_TLE + "METEOR-M2 3\n" + so50_lines)

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("sdr_kind", "hackrf")
ctx.sdr._make = lambda: sdr.HackRf(FAKE)             # before anything can start a real hackrf_transfer
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("grid", "EM76")
obs = ctx.observer()
so50 = sat.parse_tle(ISS_TLE)["SO-50"]
the_pass = sat.next_passes(so50, obs, start=datetime(2024, 1, 2, tzinfo=timezone.utc), hours=48, min_el=30, limit=1)[0]
clock = {"base": the_pass.aos - timedelta(seconds=20), "t0": time.time()}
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


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def pick(name):
    row = next(i for i in range(sp.list.count()) if sp.list.item(i).text() == name)
    sp.list.setCurrentRow(row)
    pump(0.3)


def jump(to):
    clock["base"], clock["t0"] = to, time.time()


win.show_page("SAT")
sp = win.stack.currentWidget()
pick("SO-50")
p = sp.auto_btn.mapTo(win, QPoint(0, 0))
assert sp.auto_btn.height() >= 44 and p.x() + sp.auto_btn.width() <= win.width() - m
assert sp.listen_btn.width() >= 60 and sp.auto_btn.text() == "AUTO"

# ---- it needs an SDR receiver ------------------------------------------------------------------------------------
sp.auto_btn.click()
assert told("AUTO records with an SDR receiver", "error") and not sp.auto_btn.isChecked()
rx_preset = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(rx_preset)
ctx.rig.connect_preset(rx_preset)
until(lambda: ctx.rig.connected, 3, "SDR receiver connected")
sp.auto_btn.click()
assert sp.auto_btn.isChecked() and told(f"The next pass rises at {the_pass.aos:%H:%M} UTC")

# ---- before the pass nothing happens; as it rises the recording starts --------------------------------------------
win.show_page("LOG")                                 # AUTO works with another page showing
pump(2.5)
assert not ctx.recorder.running and not sp.doppler_btn.isChecked()
jump(the_pass.aos + timedelta(seconds=30))
until(lambda: ctx.recorder.running, 8, "recording started as the satellite rose")
assert sp.doppler_btn.isChecked() and told("AUTO: recording the pass of SO-50")
until(lambda: abs(ctx.rig.state.freq - sat.tuning(sp.tp, sat.look(so50, obs).range_rate).rx) < 400, 4,
      "following the Doppler shift")
pump(3.0)
assert ctx.recorder.seconds > 2.0 and ctx.sdr.tap is not None
jump(the_pass.los + timedelta(seconds=5))            # it has set
until(lambda: not ctx.recorder.running, 6, "recording stopped as the satellite set")
assert told("AUTO: the pass of SO-50 was recorded") and not sp.doppler_btn.isChecked() and ctx.sdr.tap is None
recs = sigstore.recordings()
assert len(recs) == 1 and recs[0].freq > 436_700_000 and 2.0 < recs[0].seconds < 30, recs
pump(2.0)                                            # the same pass is not recorded twice
assert not ctx.recorder.running and len(sigstore.recordings()) == 1

# ---- a Meteor weather satellite: recorded wide, then handed to the picture decoder ---------------------------------
win.show_page("SAT")
pick("METEOR-M2 3")
assert not sp.auto_btn.isChecked()                   # another satellite: AUTO was for SO-50
assert sp.tp is not None and sp.tp.picture == "lrpt" and sp.radio_btn.text() == "WEATHER PICTURES (LRPT)"
jump(the_pass.aos - timedelta(seconds=20))
sp._select("METEOR-M2 3")                            # its passes worked out again from the new time
sp.auto_btn.click()
assert sp.auto_btn.isChecked()
jump(the_pass.aos + timedelta(seconds=30))
until(lambda: ctx.recorder.running, 8, "Meteor pass recording")
assert ctx.sdr.mode == "WFM" and ctx.sdr.centre == ctx.sdr.freq        # wide, and centred on the signal
pump(2.5)
jump(the_pass.los + timedelta(seconds=5))
until(lambda: not ctx.recorder.running, 6, "Meteor recording stopped")
assert told("Making the picture from it now")
until(lambda: told("picture", "error") or told("Weather picture saved"), 120, "the picture decoder answered")
print([t for l, t in notes if "picture" in t.lower()][-1], flush=True)
assert not told("Weather picture saved")             # the stand-in sends no Meteor signal: no picture, and it says so
win.grab().save(os.path.join(out, "auto_pass.png"))
sp.auto_btn.click()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
