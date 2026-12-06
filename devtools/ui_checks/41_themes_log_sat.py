"""The December 2026 screen changes that need no receiver, in the real UI: every theme on every
main page, the maps zooming where the pointer or the finger is, your own alert sounds, the RIG
row on the LOG page, and the radio's own frequencies on the SAT page turning the "good" colour
when they agree with the satellite's. Simulated radio; no sound is played and Windows' sound
settings are not read."""
import tempfile
import os, sys, time, traceback, wave
from datetime import timedelta, datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_look_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QFileDialog

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import alertsound, sat, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.rig.other import ManualRig
from hertzmes.ui import theme
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.sound_ui import AlertSoundsDialog
from tests.test_sat import ISS_TLE

sat.tle_cache_path().write_text(ISS_TLE)
cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
played = []
alertsound.player = lambda samples, rate, speaker: played.append((len(samples), rate, speaker))
beeps = []
QApplication.beep = staticmethod(lambda: beeps.append(1))

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM76")
obs = ctx.observer()
so50 = sat.parse_tle(ISS_TLE)["SO-50"]
T0 = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
the_pass = sat.next_passes(so50, obs, start=T0, hours=48, min_el=30, limit=1)[0]
clock = {"base": the_pass.aos + timedelta(seconds=90), "t0": time.time()}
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


def wheel(w, pos, up=True):
    e = QWheelEvent(QPointF(pos), QPointF(w.mapToGlobal(pos)), QPoint(0, 0), QPoint(0, 120 if up else -120),
                    Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(w, e)


def double_tap(w, pos):
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
                 QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind != QEvent.MouseButtonRelease else Qt.NoButton,
                                              Qt.NoModifier))


pump(0.3)

# ---- the simulated radio, and the LOG page's row of what the RIG page shows -------------------------------------------
win.show_page("LOG")
lp = win.stack.currentWidget()
pump(0.3)
row = lp.rig_row
assert "NO RADIO" in row.text() and "CONNECT ON RIG" in row.text(), row.text()
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
ctx.rig.set_freq(14_074_000)
ctx.rig.set_mode(Mode.DATA_U)
until(lambda: "14.07400" in row.text() and "20m" in row.text() and "RECEIVING" in row.text(), 3, "LOG row follows the radio: " + row.text())
print("LOG row:", row.text(), flush=True)
entry_top = lp.call.mapTo(lp, QPoint(0, 0)).y() - 15          # the entry row starts at its captions
assert row.y() == 0 and row.height() <= entry_top, (row.height(), entry_top)
assert abs(row.height() - (lp.call.height() + 15)) <= 6, (row.height(), lp.call.height())   # the same size as the entry row
assert row.width() == lp.width()                                # from the left edge to the right
assert lp.table.height() >= 150, lp.table.height()             # the list of contacts keeps room
for w, what in ((lp.call, "CALLSIGN"), (lp.plan, "BAND PLAN")):
    inside(w, what)
ctx.rig.set_ptt(True)
until(lambda: "ON AIR" in row.text(), 3, "LOG row shows transmitting")
ctx.rig.set_ptt(False)
until(lambda: "RECEIVING" in row.text(), 3, "and receiving again")
win.grab().save(os.path.join(out, "log_rig_row.png"))

# ---- every theme, on every main page: nothing breaks and the window keeps its size -------------------------------------
assert len(theme.THEMES) >= 10
setup = win.setup_page
station = next(setup.tabs.widget(i) for i in range(setup.tabs.count()) if setup.tabs.tabText(i) == "STATION")
assert [station.theme.itemText(i) for i in range(station.theme.count())] == list(theme.LABELS.values())
pages = ["RIG", "DIGI", "SCAN", "MSG", "LOG", "SAT", "GRID", "MAP", "PROP", "SETUP"]
for name in theme.THEMES:
    ctx.set("theme", name)
    assert ctx.colors == theme.THEMES[name]
    for page in pages:
        win.show_page(page)
        pump(0.05)
        assert (win.width(), win.height()) == (853, 533), (name, page, win.width(), win.height())
    win.show_page("RIG")
    pump(0.05)
    shot = win.grab().toImage()
    shot.save(os.path.join(out, f"theme_{name}.png"))
    back = shot.pixelColor(win.width() - 3, win.height() // 2).name()
    assert back in (theme.THEMES[name]["bg"], theme.THEMES[name]["panel"]), (name, back)      # the theme is really on
print("themes:", ", ".join(theme.LABELS.values()), flush=True)
ctx.set("theme", "tactical")

# ---- the GRID map zooms where the pointer is, and where a finger double-taps -------------------------------------------
win.show_page("GRID")
gp = win.stack.currentWidget()
pump(0.3)
gmap = gp.map
gmap.set_zoom(2.0, (20.0, 0.0))
spot = QPoint(int(gmap.width() * 0.3), int(gmap.height() * 0.4))
place = gmap.latlon(spot.x(), spot.y())
wheel(gmap, spot)
assert gmap.zoom == 4.0
after = gmap.latlon(spot.x(), spot.y())
assert abs(after[0] - place[0]) < 0.6 and abs(after[1] - place[1]) < 0.6, (place, after)     # the same place is under the pointer
wheel(gmap, spot, up=False)
assert gmap.zoom == 2.0
gmap.show_world()
wheel(gmap, spot, up=False)                              # already the whole world: nothing happens
assert gmap.zoom == 1.0
gmap.set_zoom(4.0, (30.0, -60.0))
spot = QPoint(int(gmap.width() * 0.7), int(gmap.height() * 0.6))
place = gmap.latlon(spot.x(), spot.y())
double_tap(gmap, spot)
after = gmap.latlon(spot.x(), spot.y())
assert gmap.zoom == 8.0 and abs(after[0] - place[0]) < 0.3 and abs(after[1] - place[1]) < 0.3, (gmap.zoom, place, after)
gmap.grab().save(os.path.join(out, "grid_zoomed.png"))
# the street map (MAP, FOX, REPEATERS) does the same
win.show_page("MAP")
mp = win.stack.currentWidget()
pump(0.3)
smap = mp.map
smap.view(37.13, -84.08, 8)
spot = QPoint(int(smap.width() * 0.2), int(smap.height() * 0.3))
place = smap.latlon(spot.x(), spot.y())
wheel(smap, spot)
after = smap.latlon(spot.x(), spot.y())
assert smap.zoom == 9 and abs(after[0] - place[0]) < 0.01 and abs(after[1] - place[1]) < 0.01, (place, after)
double_tap(smap, spot)
after = smap.latlon(spot.x(), spot.y())
assert smap.zoom == 10 and abs(after[0] - place[0]) < 0.01 and abs(after[1] - place[1]) < 0.01, (place, after)

# ---- your own alert sounds ---------------------------------------------------------------------------------------
ding = os.path.join(out, "ding dong.wav")
with wave.open(ding, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(8000)
    w.writeframes((0.3 * 32767 * np.sin(2 * np.pi * 880 * np.arange(4000) / 8000)).astype("<i2").tobytes())
song = os.path.join(out, "song.mp3")
open(song, "wb").write(b"ID3" + bytes(500))
picks = [song, ding]
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (picks.pop(0), ""))
seen = {}


def sounds(dlg):
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    seen["rows"] = list(dlg.names)
    assert dlg.names["dxcc"].text() == "Windows beep" and not dlg.beep["dxcc"].isEnabled()
    dlg.test["dxcc"].click()                             # nothing chosen: the ordinary beep
    assert len(beeps) == 1 and not played
    dlg.choose["dxcc"].click()                           # an MP3: refused in plain words, nothing changes
    assert told("not a WAV", "error") and dlg.names["dxcc"].text() == "Windows beep"
    dlg.choose["dxcc"].click()                           # a WAV: kept, and heard at once
    assert dlg.names["dxcc"].text() == "ding dong.wav" and dlg.beep["dxcc"].isEnabled()
    assert played == [(4000, 8000, "")], played
    for b in (dlg.choose["dxcc"], dlg.test["dxcc"], dlg.beep["dxcc"]):
        assert b.height() >= 44
    dlg.grab().save(os.path.join(out, "alert_sounds.png"))
    dlg.accept()


QTimer.singleShot(300, lambda: sounds(next(w for w in app.topLevelWidgets() if isinstance(w, AlertSoundsDialog))))
win.show_page("SETUP")
setup.tabs.setCurrentWidget(station)
pump(0.2)
inside(station.sounds_btn, "ALERT SOUNDS")
station.sounds_btn.click()
assert seen["fits"] and seen["rows"] == ["grid", "dxcc", "watch", "message"], seen
kept = ctx.settings.get("alert_sounds")["dxcc"]
assert kept["name"] == "ding dong.wav" and os.path.dirname(kept["file"]) == os.path.join(home, "sounds")
os.remove(ding)                                          # the original may go: the copy is what is played
played.clear()
ctx.play_alert("dxcc")
ctx.play_alert("grid")
assert len(played) == 1 and len(beeps) == 2              # the one with a sound of its own, and the one without
assert not ctx.set_alert_sound("dxcc", "") and "dxcc" not in ctx.settings.get("alert_sounds")

# ---- SAT: the radio's own frequencies beside the satellite's ------------------------------------------------------
win.show_page("SAT")
sp = win.stack.currentWidget()
pump(0.3)
row = next(i for i in range(sp.list.count()) if sp.list.item(i).text() == "SO-50")
sp.list.setCurrentRow(row)
pump(0.8)
c = ctx.colors
assert sp.vals["radio_rx"].isVisible() and not sp.radio_unknown.isVisible()
assert sp.vals["radio_rx"].text() == "14.0740", sp.vals["radio_rx"].text()       # where the radio really is
assert sp.radio_match == ("off", "off") and c["tx"] in sp.vals["radio_rx"].styleSheet()
assert "HIGH" in sp.radio_caps["radio_rx"].text() or "LOW" in sp.radio_caps["radio_rx"].text()
assert not sp.vals["rx"].styleSheet()
for w, what in ((sp.radio_btn, "transponder button"), (sp.track_btn, "ROTOR TRACK"), (sp.doppler_btn, "DOPPLER"),
                (sp.listen_btn, "LISTEN"), (sp.talk_btn, "TALK")):
    inside(w, what)
assert sp.passes_lbl.height() >= 44, sp.passes_lbl.height()
win.grab().save(os.path.join(out, "sat_radio_off.png"))
sp.doppler_btn.click()                                   # the program tunes the radio: now they agree
until(lambda: sp.radio_match == ("match", "match"), 5, f"radio on the satellite's frequencies: {sp.radio_match}")
assert c["ok"] in sp.vals["radio_rx"].styleSheet() and c["ok"] in sp.vals["rx"].styleSheet()
assert c["ok"] in sp.vals["radio_tx"].styleSheet() and c["ok"] in sp.vals["tx"].styleSheet()
assert sp.radio_caps["radio_rx"].text() == "RADIO RX: MATCH"
assert abs(float(sp.vals["radio_rx"].text()) - float(sp.vals["rx"].text())) < 0.0006
print("SAT:", sp.vals["rx"].text(), sp.vals["radio_rx"].text(), "|", sp.vals["tx"].text(), sp.vals["radio_tx"].text(), flush=True)
win.grab().save(os.path.join(out, "sat_radio_match.png"))
sp.doppler_btn.click()
until(lambda: not ctx.rig.state.split, 3, "split given back")
ctx.rig.set_freq(sp.tp.down + 50_000)                    # the operator moves the radio away: red again
until(lambda: sp.radio_match[0] == "off", 4, "moved off frequency")
assert c["tx"] in sp.vals["radio_rx"].styleSheet() and not sp.vals["rx"].styleSheet()
# a radio that cannot say where it is
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 3, "disconnected")
pump(0.8)
assert sp.radio_unknown.isVisible() and sp.radio_unknown.text() == "RADIO FREQ UNKNOWN"
assert c["tx"] in sp.radio_unknown.styleSheet() and not sp.vals["radio_rx"].isVisible()
win.grab().save(os.path.join(out, "sat_radio_unknown.png"))

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
