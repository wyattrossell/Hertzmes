"""A batch of station tools in the real UI, all against simulators and stand-ins: the packet screen's
TOOLS (digipeater, the space station's set-up), SET TRUE NORTH after a direction sweep, POINT ANTENNA on
the map, and the REPEATERS page (found with a stand-in HackRF, saved as a file, written to the pretend
TM-V71A's memories). Nothing real is keyed, turned or opened."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_tools_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from pathlib import Path
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import ax25, df, foxhunt, repeaters, sdr, tracks
from hertzmes.rig import Mode, tmv71_sim
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_track import DirectionFinder
from hertzmes.ui.aprs_ui import PacketTools
from hertzmes.ui.widgets import FormDialog

FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="146940000", FAKE_HACKRF_PACE="1")
SOURCE = 130.0                                       # where the pretend transmitter is, for the direction sweep

RealSurvey = df.Survey
class QuickSurvey(RealSurvey):
    def __init__(self):
        super().__init__(step=30, settle_s=0.3, dwell_s=0.5)

    def update(self, now, az, level_db):
        off = abs((az - SOURCE + 180) % 360 - 180)
        return super().update(now, az, level_db - min(30.0, 12.0 * (off / 40.0) ** 2))
df.Survey = QuickSurvey
repeaters.ToneMeter.result = lambda self, least_s=1.5: 88.5 if self.seconds >= 1.0 else None   # the stand-in sends no tone

from hertzmes import sat
from tests.test_sat import ISS_TLE
sat.tle_cache_path().write_text(ISS_TLE)             # so that the next pass of the space station can be named

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("sdr_kind", "hackrf")
ctx.sdr._make = lambda: sdr.HackRf(FAKE)             # before anything can start a real hackrf_transfer
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t[:150], flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77xd")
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


def in_dialog(action, kind, body=None, fill=None, accept=True):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        for key, text in (fill or {}).items():
            dlg.edits[key].setText(text)
        if body:
            body(dlg)
        if dlg.isVisible():
            dlg.accept() if accept else dlg.reject()
    QTimer.singleShot(300, run)
    action()


def fits(w, what):
    p = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible() and w.height() >= 44 and p.x() >= m and p.x() + w.width() <= win.width() - m \
        and p.y() + w.height() <= win.height() - m, (what, p, w.size())


# ---- nine tiles behind MORE still fit -----------------------------------------------------------------------------
assert win.size().toTuple() == (853, 533)
win.more_btn.click()
pump(0.3)
for name in ("PROP", "GRID", "MAP", "PICTURES", "FOX", "REPEATERS", "ROTOR", "SETUP"):
    fits(win.nav.button(win.page_index[name]), name + " tile")

# ---- MAP > MY APRS > PACKET TOOLS: the digipeater --------------------------------------------------------------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
win.show_page("MAP")
dp = win.digi_page
assert "PKT" not in dp.mode_btns                     # packet is worked from the MAP page now
until(lambda: ctx.audio.running, 3, "audio running")
pk = win.map_page
pk.tune_aprs()
until(lambda: (ctx.rig.state.freq, ctx.rig.state.mode) == (144_390_000, Mode.FM), 3, "on the APRS frequency")
fits(pk.aprs_btn, "MY APRS")
assert pk.aprs_btn.text() == "MY APRS" and not ctx.settings.get("aprs_digi")
open_tools = lambda: PacketTools(win, pk).exec()
heard = ax25.Frame("APRS", "K1ABC-9", ["WIDE1-1", "WIDE2-1"], b"!3707.74N/08404.98W>on the way")
sent = []
real_transmit = ctx.audio.transmit
ctx.audio.transmit = lambda samples: (sent.append(np.array(samples)), real_transmit(samples))[1]
pk.heard.emit(heard, False)
pump(0.5)
assert not sent                                      # off: nothing is repeated


def tools(dlg):
    assert dlg.width() <= win.width() - 40 and dlg.height() <= win.height() - 20
    assert "Off: nothing is sent" in dlg.note.text() and "space station" in dlg.iss.text().lower()
    dlg.digi.select_data(ax25.DIGI_FILL)
    dlg._digi()
    assert "transmits by itself" in dlg.note.text()
    dlg.grab().save(os.path.join(out, "packet_tools.png"))


in_dialog(open_tools, PacketTools, tools)
assert ctx.settings.get("aprs_digi") == "fill" and pk.aprs_btn.text() == "DIGI ON"
heard2 = ax25.Frame("APRS", "K1ABC-9", ["WIDE1-1", "WIDE2-1"], b"!3707.80N/08404.90W>a little further")
pk.heard.emit(heard2, False)
until(lambda: len(sent) == 1 and ctx.rig.state.ptt, 3, "the packet was sent again")
dem = ax25.Demodulator()
again = dem.feed(sent[0]) + dem.feed(np.zeros(2400, np.float32))
print("repeated as", str(again[0]), flush=True)
assert again[0].path == ["N0ABC*", "WIDE2-1"] and again[0].source == "K1ABC-9" and again[0].info == heard2.info
assert any("[DIGI] repeated for K1ABC-9" in l for l in pk.packets)
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 10, "back to receive")
pk.heard.emit(ax25.Frame("APRS", "K1ABC-9", ["W2XYZ*", "WIDE1-1"], heard2.info), False)   # the same packet by another way
pk.heard.emit(ax25.Frame("APRS", "K1ABC-9", ["WIDE2-2"], b"!other"), False)             # not a fill-in's to repeat
pump(0.6)
assert len(sent) == 1 and pk.repeated == 1


# the space station
def iss(dlg):
    dlg.digi.select_data("")
    dlg._digi()
    dlg._iss()


in_dialog(open_tools, PacketTools, iss)
until(lambda: (ctx.rig.state.freq, ctx.rig.state.mode) == (145_825_000, Mode.FM), 3, "radio on the ISS frequency")
assert ctx.settings.get("aprs_path") == "ARISS" and pk.aprs_btn.text() == "MY APRS"
assert pk.can_send() == "", pk.can_send()        # the space station's frequency will do while the path is ARISS
assert told("Set for the space station")
pk.heard.emit(ax25.Frame("APRS", "N0ABC", ["RS0ISS*"], b"!3707.74N/08404.98W-Hertzmes"), False)
pump(0.3)
assert any("REPEATED BY THE SPACE STATION" in l for l in pk.packets) and told("went up to the space station")
ctx.audio.transmit = real_transmit

# ---- a rotator and an SDR receiver: SET TRUE NORTH after a direction sweep -------------------------------------------
win.setup_page.rotor.kind.select_data("sim")
win.setup_page.rotor._toggle()
until(lambda: ctx.rotor.connected, 3, "simulated rotator")
rx_preset = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(rx_preset)
ctx.rig.connect_preset(rx_preset)
until(lambda: ctx.rig.connected and ctx.rig.receive_only, 3, "SDR receiver")
ctx.rig.set_freq(146_940_000)
until(lambda: ctx.rig.state.freq == 146_940_000, 3, "on the signal")
win.show_page("ROTOR")
rp = win.stack.currentWidget()


def sweep(dlg):
    assert not dlg.north_btn.isEnabled()
    until(lambda: ctx.sdr.connected, 8, "receiver running")
    dlg.go_btn.click()
    until(lambda: dlg.survey.state == "done", 150, "once round")
    print(dlg.text.text(), flush=True)
    assert "Strongest toward" in dlg.text.text() and "The antenna's beam is" in dlg.text.text()
    assert dlg.north_btn.isEnabled() and abs(dlg.found - SOURCE) < 8
    found = dlg.found
    in_dialog(dlg.north_btn.click, FormDialog, fill={"true": "north"})
    assert ctx.settings.get("rotor_north") == 0.0                     # nonsense is refused
    in_dialog(dlg.north_btn.click, FormDialog, fill={"true": "%.0f" % (SOURCE + 5)})
    assert abs(ctx.settings.get("rotor_north") - (SOURCE + 5 - found)) < 0.11 and ctx.rotor.correction != 0
    assert not dlg.north_btn.isEnabled()


in_dialog(rp.find_btn.click, DirectionFinder, sweep, accept=False)
corr = ctx.settings.get("rotor_north")
print("true-north correction %+.1f" % corr, flush=True)
assert told("True north set") and 3.0 < corr < 9.0

# ---- MAP: POINT ANTENNA follows what is chosen ---------------------------------------------------------------------------
win.show_page("MAP")
mp = win.map_page
pump(0.4)
fits(mp.point_btn, "POINT ANTENNA")
for b in mp.kind_btns.values():
    fits(b, b.text())
home_at = mp._home_place()
ctx.tracks.clear()                                   # what the packet screen heard above is not wanted here
mp.refresh()
car = ax25.aprs_frame("K1ABC-9", ax25.position_info(*foxhunt.ahead(*home_at, 75.0, 8000.0), "/>", "mobile"), [])
ctx.positionHeard.emit("aprs", ax25.parse_aprs(car))
until(lambda: mp.list.count() == 1, 3, "a station on the map")
mp.point_btn.click()                                 # nothing chosen yet
assert told("Tap something on the map", "error") and not mp.point_btn.isChecked()
mp.list.setCurrentRow(0)
pump(0.2)
mp.point_btn.click()
assert mp.point_btn.isChecked()
want = (75.0 - corr) % 360                           # the rotator is told the bearing less its north error
until(lambda: abs(ctx.rotor._rotor._taz - want) <= 1.5, 3, "the rotator was turned to it")
until(lambda: abs(ctx.rotor.az - 75.0) <= 2.0, 40, "and the page shows the true bearing")
moved = ax25.aprs_frame("K1ABC-9", ax25.position_info(*foxhunt.ahead(*home_at, 110.0, 8000.0), "/>", "mobile"), [])
ctx.positionHeard.emit("aprs", ax25.parse_aprs(moved))
until(lambda: abs(ctx.rotor._rotor._taz - (110.0 - corr) % 360) <= 1.5, 4, "it follows as the station moves")
# a balloon is followed upward as well
class Rep:
    serial, climb_ms, speed_ms, heading = "S1234567", 5.0, 12.0, 90.0
up = foxhunt.ahead(*home_at, 200.0, 10_000.0)
Rep.lat, Rep.lon, Rep.alt_m = up[0], up[1], 10_000.0
ctx.positionHeard.emit("balloon", Rep)
until(lambda: mp.list.count() == 2, 3, "a balloon on the map")
assert "1 sondes." in mp.counts.text()
row = next(i for i in range(mp.list.count()) if mp.list.item(i).text().startswith("S1234567"))
mp.list.setCurrentRow(row)
until(lambda: abs(ctx.rotor._rotor._tel - 45.0) <= 1.5 and abs(ctx.rotor._rotor._taz - (200.0 - corr) % 360) <= 1.5, 6,
      "the antenna is tilted up at the balloon")
assert "Sonde S1234567" in mp.info.text() and "rough guess" in mp.info.text()
pump(0.4)
win.grab().save(os.path.join(out, "map_point_balloon.png"))
mp.point_btn.click()
assert not mp.point_btn.isChecked()

# ---- REPEATERS: found with the receiver, saved, and written to the radio ----------------------------------------------------
win.more_btn.click()
pump(0.2)
win.nav.button(win.page_index["REPEATERS"]).click()
pump(0.4)
rpt = win.repeaters_page
rpt.folder = Path(out) / "docs"
assert win.stack.currentWidget() is rpt
for w in rpt.findChildren(QPushButton):
    fits(w, w.text())
fits(rpt.bands, "bands")
rpt.bands.select_data("2 m")
rpt.find_btn.click()
assert rpt.finding and rpt.find_btn.text() == "STOP"
until(lambda: any(r.out == 146_940_000 for r in rpt.book.items), 60, "the stand-in repeater was found")
r = rpt.book.items[0]
print(rpt.list.item(0).text(), "|", rpt.status.text(), flush=True)
assert (r.out, r.offset, r.tone) == (146_940_000, -600_000, 88.5) and told("Repeater on 146.9400 MHz, tone 88.5 Hz")
pump(8.0)                                            # round the windows again: the same carrier is not listed twice
assert len(rpt.book.items) == 1 and rpt.list.count() == 1, [x.out for x in rpt.book.items]
win.grab().save(os.path.join(out, "repeaters.png"))
rpt.find_btn.click()
assert not rpt.finding and rpt.find_btn.text() == "FIND REPEATERS" and ctx.sdr.wide is None
rpt.list.setCurrentRow(0)
in_dialog(rpt.name_btn.click, FormDialog, fill={"name": "London", "tone": "88.5"})
assert rpt.book.items[0].name == "London"
rpt.export_btn.click()
text = (Path(out) / "docs" / "repeaters.csv").read_text()
assert "London,146.940000,-,0.600000,Tone,88.5" in text and told("saved to")
rpt.write_btn.click()                                # an SDR is connected: it says what it needs
assert told("works with the Kenwood TM-V71A", "error")
v71 = Preset("TM-V71A", "kenwood-tmv71a", port="SIM", ptt="cat")
ctx.presets.put(v71)
ctx.rig.connect_preset(v71)
until(lambda: ctx.rig.connected and ctx.rig.state.extra, 3, "pretend TM-V71A connected")
in_dialog(rpt.write_btn.click, FormDialog, fill={"first": "100"})
radio = tmv71_sim.shared
until(lambda: 100 in radio.memories, 3, "memory 100 written")
print("memory 100:", ",".join(radio.memories[100]), radio.names.get(100), flush=True)
assert radio.memories[100][:6] == ["100", "0146940000", "0", "2", "0", "1"] and radio.memories[100][8] == "08"
assert radio.names[100] == "LONDON" and told("repeaters sent to memory channels 100")
rpt.list.setCurrentRow(0)
rpt.tune_btn.click()
until(lambda: ctx.rig.state.freq == 146_940_000, 3, "TUNE TO IT")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
