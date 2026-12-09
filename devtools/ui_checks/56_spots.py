"""MORE > SPOTS and the band map on the RIG page, in the real UI: nothing connects until CLUSTER is
switched on behind its notice; spots from a stand-in cluster node arrive in the list with their NEW
COUNTRY / NEW BAND marks; the boxes that narrow the list; PARKS from a stand-in for the public list;
SUMMITS explaining why it is not read; TUNE moving the simulated radio; STATION; LOG IT through the
check-and-save window (a park's reference kept); an alert for a country not in the log; the spots named
on the RIG page's waterfall, a tap on a label tuning the radio, a tap anywhere else doing what it always
did; a wide view with an SDR receiver (the stand-in tests/fake_hackrf.py); and everything gone again when
switched off. The node is tests/cluster_server.py on this computer and the list a function here: nothing
leaves the computer, and nothing but the callsign is ever sent to the node."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_spots_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import alertsound, audio, cluster, logbook, sdr, timesync, winsound
from hertzmes.logbook import Qso
from hertzmes.rig import Mode, cm108
from hertzmes.rig.presets import Preset
from hertzmes.ui import rigfall, theme
from hertzmes.ui.callbook import StationCard
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import QsoDialog
from hertzmes.ui.main_window import MainWindow
from tests.cluster_server import FakeCluster
from tests.test_sat import FakeSd

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
alertsound.player = lambda samples, rate, speaker: None
beeps = []
QApplication.beep = staticmethod(lambda: beeps.append(1))
FAKE = [sys.executable, os.path.join(ROOT, "tests", "fake_hackrf.py")]
os.environ.update(FAKE_HACKRF_STATION="146520000", FAKE_HACKRF_PACE="1", FAKE_HACKRF_STATIONS="146520000,146940000/15000")

node = FakeCluster()
fetched = []


def stamp(ago_s):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - ago_s))


def parks(url, timeout=20.0):
    """The stand-in for the public list of park activations, in its real layout."""
    fetched.append(url)
    return [{"spotId": 1, "activator": "K4ZZZ", "frequency": "14268.5", "mode": "SSB", "reference": "US-0680",
             "parkName": None, "spotTime": stamp(120), "spotter": "N9ZZZ", "comments": "5x7 in IL", "source": "Web",
             "invalid": None, "name": "Big South Fork National River", "locationDesc": "US-KY,US-TN"},
            {"spotId": 2, "activator": "VE3ZZZ/P", "frequency": "7032", "mode": "CW", "reference": "CA-0123",
             "parkName": None, "spotTime": stamp(300), "spotter": "VE3ZZZ", "comments": "CQ POTA", "source": "Web",
             "invalid": None, "name": "Algonquin Provincial Park", "locationDesc": "CA-ON"},
            {"spotId": 3, "activator": "G4ZZZ/P", "frequency": "7074", "mode": "FT8", "reference": "GB-5102",
             "spotTime": stamp(60), "spotter": "G4ZZZ", "comments": "QRT", "invalid": None, "name": "Castle Hill"}]


cluster.fetch_json = parks                               # before anything can reach for the real list

ctx = Ctx()
ctx.settings.set("sdr_kind", "hackrf")
ctx.sdr._make = lambda: sdr.HackRf(FAKE)                 # before anything can start a real hackrf_transfer
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.settings.set("cluster_addr", node.addr)              # before anything can reach for a real node
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
for q in (Qso("DL1ABC", 14_074_000, "FT8"), Qso("K1ABC", 14_250_000, "SSB"), Qso("VE3ABC", 14_030_000, "CW")):
    ctx.log.save(q.cleaned())                            # a small log: Germany, the United States and Canada on 20 m
ctx.reload_worked()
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
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()} x {w.height()} px"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def size_ok():
    assert (win.width(), win.height()) == (853, 533), (win.width(), win.height())


def in_dialog(kind, body, after=300):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible() and w is not win)
        body(dlg)
    QTimer.singleShot(after, run)


def press(dlg, caption):
    next(b for b in dlg.findChildren(QPushButton) if b.text() == caption).click()


def tap(w, x, y):
    pos = QPoint(int(x), int(y))
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton,
                                              Qt.NoModifier))


def shot(name):
    pump(0.3)
    win.grab().save(os.path.join(out, name + ".png"))


def lines():
    return [sp.list.item(i).text() for i in range(sp.list.count())]


def calls():
    return [s.call for s in sp.rows]


def choose(call):
    sp.list.setCurrentRow(calls().index(call))


# ---- the tile behind MORE, and the page with everything off: nothing has gone near a node or a list ------------------------
tile = win.nav.button(win.page_index["SPOTS"])
assert tile.text().startswith("SPOTS\n")
win.more_btn.click()
pump(0.3)
inside(tile, "the SPOTS tile")
size_ok()
shot("more_tiles")
tile.click()
sp = win.extra["SPOTS"]
rp, fall, hub = win.rig_page, win.rig_page.fall, cluster.hub(ctx)
pump(0.4)
assert win.stack.currentWidget() is sp and sp.store is rp._spots
for w, what in ((sp.cluster_btn, "CLUSTER"), (sp.parks_btn, "PARKS"), (sp.summits_btn, "SUMMITS"), (sp.alert_btn, "ALERT"),
                (sp.band, "the band box"), (sp.kind, "the kind box"), (sp.age, "the age box"), (sp.needed_btn, "NEEDED"),
                (sp.addr, "the node box"), (sp.tune_btn, "TUNE"), (sp.station_btn, "STATION"), (sp.log_btn, "LOG IT")):
    inside(w, what)
size_ok()
assert not any(b.isChecked() for b in (sp.cluster_btn, sp.parks_btn, sp.summits_btn, sp.alert_btn))
assert sp.addr.text() == node.addr and "Nothing is switched on" in lines()[0]
assert sp.state.text().startswith("CLUSTER: off\nPARKS: off\nSUMMITS: not read")
assert node.connections == 0 and fetched == [] and not hub.active and len(sp.store) == 0
shot("spots_off")
sp.tune_btn.click()
assert told("Tap a spot in the list first", "error")

# ---- CLUSTER: refused without a callsign or with a node that is not an address; then the notice, once ----------------------
ctx.set("callsign", "")
sp.cluster_btn.click()
assert told("needs the station's callsign", "error") and not sp.cluster_btn.isChecked() and node.connections == 0
ctx.set("callsign", "N0ABC")
sp.addr.setText("no such thing")
sp.cluster_btn.click()
assert told("is not an address", "error") and not sp.cluster_btn.isChecked()
sp.addr.setText(node.addr)
seen = {}


def read_notice(dlg, answer):
    seen["text"] = " ".join(lb.text() for lb in dlg.findChildren(QLabel))
    seen["fits"] = dlg.width() <= win.width() - 2 * m and dlg.height() <= win.height() - 2 * m
    seen["buttons"] = [b.text() for b in dlg.findChildren(QPushButton)]
    assert all(b.height() >= 44 for b in dlg.findChildren(QPushButton))
    dlg.grab().save(os.path.join(out, "spots_notice.png"))
    press(dlg, answer)


in_dialog(QDialog, lambda dlg: read_notice(dlg, "CANCEL"))
sp.cluster_btn.click()
print("notice:", seen["text"], flush=True)
assert seen["fits"] and seen["buttons"] == ["CANCEL", "SWITCH ON"], seen
assert "your callsign N0ABC" in seen["text"] and node.addr in seen["text"] and "only listens" in seen["text"]
pump(0.5)
assert not sp.cluster_btn.isChecked() and node.connections == 0 and not ctx.settings.get("cluster_on")     # said no: nothing happened
in_dialog(QDialog, lambda dlg: read_notice(dlg, "SWITCH ON"))
sp.cluster_btn.click()
assert sp.cluster_btn.isChecked() and ctx.settings.get("cluster_on") is True
until(lambda: node.online and "connected to" in sp.state.text(), 15, lambda: sp.state.text())
print("login:", node.logins, "|", sp.state.text().splitlines()[0], flush=True)
assert node.logins == ["N0ABC"] and fetched == []
size_ok()

# ---- spots arrive: the list, the marks against the log, parks and summits named in a comment -------------------------------
node.spot("K1ABC", 14074.5, "JA1ZZZ", "FT8 -12 dB")                      # Japan is not in the log
node.spot("W3LPL-#", 7010.0, "DL5XYZ", "CW 15 dB 20 WPM CQ")             # Germany is, but not on 40 m
node.spot("K9AAA", 14250.0, "K4XYZ", "59 in IL")                         # the United States on 20 m: nothing new
node.spot("K9AAA", 14285.0, "W4XYZ/P", "POTA US-0680 SSB")
node.spot("G4AAA", 7032.0, "G4ABC/P", "SOTA G/LD-003 cw")
node.send("WWV de VE7CC <12>:   SFI=142, A=8, K=2, No Storms -> No Storms")
until(lambda: len(sp.rows) == 5, 10, lambda: f"five spots in the list: {lines()}")
text = "\n".join(lines())
print(text, flush=True)
assert calls() == ["G4ABC/P", "W4XYZ/P", "K4XYZ", "DL5XYZ", "JA1ZZZ"]     # the newest first
row = dict(zip(calls(), lines()))
assert " 14074.5 JA1ZZZ" in row["JA1ZZZ"] and "FT8" in row["JA1ZZZ"] and row["JA1ZZZ"].splitlines()[0].endswith("NEW COUNTRY")
assert "Japan" in row["JA1ZZZ"].splitlines()[1]
assert row["DL5XYZ"].splitlines()[0].endswith("CW    NEW BAND") and "Fed. Rep. of Germany" in row["DL5XYZ"]
assert "NEW" not in row["K4XYZ"] and "SSB?" in row["K4XYZ"] and "United States" in row["K4XYZ"]
assert "PARK  POTA US-0680" in row["W4XYZ/P"] and "SUMMIT  SOTA G/LD-003" in row["G4ABC/P"] and "NEW COUNTRY" in row["G4ABC/P"]
assert all(sp.list.item(i).sizeHint().height() >= 44 for i in range(sp.list.count()))
assert "5 spots heard" in sp.state.text() and "5 of 5 spots shown" in sp.detail.text()
choose("JA1ZZZ")
assert "JA1ZZZ  14074.5 kHz  FT8" in sp.detail.text() and "Japan: NEW COUNTRY" in sp.detail.text() and "from K1ABC" in sp.detail.text()
size_ok()
shot("spots_list")

# ---- the boxes that narrow the list -------------------------------------------------------------------------------------------
def pick(box, data):
    box.select_data(data)
    box.activated.emit(box.currentIndex())


pick(sp.band, "40m")
assert calls() == ["G4ABC/P", "DL5XYZ"] and ctx.settings.get("spots_band") == "40m"
pick(sp.band, "6m")
assert calls() == [] and "None of the 5 spots held passes" in lines()[0]
pick(sp.band, "")
pick(sp.kind, cluster.PARK)
assert calls() == ["W4XYZ/P"]
pick(sp.kind, cluster.SUMMIT)
assert calls() == ["G4ABC/P"]
pick(sp.kind, cluster.DX)
assert calls() == ["K4XYZ", "DL5XYZ", "JA1ZZZ"]
pick(sp.kind, "")
sp.needed_btn.click()
assert calls() == ["G4ABC/P", "DL5XYZ", "JA1ZZZ"] and ctx.settings.get("spots_needed") is True
sp.needed_btn.click()
node.spot("K9AAA", 21030.0, "ZS6AA", "CW", time.strftime("%H%M", time.gmtime(time.time() - 20 * 60)))     # said 20 minutes ago
until(lambda: "ZS6AA" in calls(), 8, "the older spot is in the list")
assert calls()[-1] == "ZS6AA"
pick(sp.age, 15)
assert "ZS6AA" not in calls() and len(calls()) == 5
pick(sp.age, 30)
pick(sp.band, "radio")
assert calls() == []                                     # no radio: nothing is on "its band"

# ---- TUNE: no radio is said; then the simulated radio goes to the spot, in the mode it is likely using ----------------------
pick(sp.band, "")
choose("DL5XYZ")
sp.tune_btn.click()
assert told("No radio is connected (RIG page). DL5XYZ on 7010.0 kHz CW", "error")
rp.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 4, "simulated radio connected")
assert not ctx.audio.running                             # this page does not need the radio's sound
sp.tune_btn.click()
until(lambda: ctx.rig.state.freq == 7_010_000 and ctx.rig.state.mode == Mode.CW, 4,
      lambda: f"tuned to the CW spot: {ctx.rig.state.freq} {ctx.rig.state.mode}")
assert told("Tuned to DL5XYZ on 7010.0 kHz CW.")
pick(sp.band, "radio")                                   # the radio is on 40 m now
until(lambda: calls() == ["G4ABC/P", "DL5XYZ"], 3, lambda: f"the radio's band: {calls()}")
pick(sp.band, "")
choose("K4XYZ")
sp.list.itemDoubleClicked.emit(sp.list.currentItem())    # a double tap tunes too
until(lambda: ctx.rig.state.freq == 14_250_000 and ctx.rig.state.mode == Mode.USB, 4, "tuned to the SSB spot")

# ---- STATION: the card the other pages open -----------------------------------------------------------------------------------
choose("JA1ZZZ")
in_dialog(StationCard, lambda dlg: (seen.__setitem__("card", dlg.title.text()),
                                    seen.__setitem__("card_fits", dlg.width() <= win.width() and dlg.height() <= win.height()),
                                    dlg.accept()))
sp.station_btn.click()
assert seen["card"] == "JA1ZZZ" and seen["card_fits"]

# ---- PARKS: the public list (the stand-in), read once on switching on; the one that has stopped is left out ---------------------
sp.parks_btn.click()
assert sp.parks_btn.isChecked() and told("Nothing about you is sent")
until(lambda: "VE3ZZZ/P" in calls() and "K4ZZZ" in calls(), 8, lambda: f"parks in the list: {calls()} {sp.state.text()}")
assert fetched == [cluster.POTA_URL] and "G4ZZZ/P" not in calls()
row = dict(zip(calls(), lines()))
assert "PARK US-0680 Big South Fork" in row["K4ZZZ"] and "NEW" not in row["K4ZZZ"].splitlines()[0]
assert row["VE3ZZZ/P"].splitlines()[0].endswith("NEW BAND") and "PARKS: 2 on the air at" in sp.state.text()
pick(sp.kind, cluster.PARK)
assert sorted(calls()) == ["K4ZZZ", "VE3ZZZ/P", "W4XYZ/P"]
size_ok()
shot("spots_parks")
pick(sp.kind, "")

# ---- SUMMITS: its own list may not be read, and the button says why instead of switching on ----------------------------------
in_dialog(QDialog, lambda dlg: (seen.__setitem__("why", " ".join(lb.text() for lb in dlg.findChildren(QLabel))),
                                seen.__setitem__("why_fits", dlg.width() <= win.width() and dlg.height() <= win.height()),
                                press(dlg, "CLOSE")))
sp.summits_btn.click()
assert "has approved that program" in seen["why"] and seen["why_fits"], seen
assert not sp.summits_btn.isChecked() and not ctx.settings.get("sota_spots") and fetched == [cluster.POTA_URL]

# ---- LOG IT: the check-and-save window, filled in; a park's reference is kept with the contact ---------------------------------
def qso_dialog():
    return next((w for w in app.topLevelWidgets() if isinstance(w, QsoDialog) and w.isVisible()), None)


choose("K4ZZZ")
sp.log_btn.click()
until(lambda: qso_dialog() is not None, 3, "the check-and-save window")
dlg = qso_dialog()
assert dlg.call.text() == "K4ZZZ" and dlg.mhz.text() == "14.268500" and dlg.mode.currentData() == "SSB"
assert dlg.width() <= win.width() and dlg.height() <= win.height()
assert "pota_ref" in logbook.EXTRA and dlg.extra == {"sig": "POTA", "sig_info": "US-0680", "pota_ref": "US-0680"}, dlg.extra
dlg.grab().save(os.path.join(out, "spots_log_it.png"))
assert len(ctx.log.entries()) == 3                       # nothing is in the log until SAVE
dlg._save()
until(lambda: len(ctx.log.entries()) == 4, 3, "saved")
saved = next(q for q in ctx.log.entries() if q.call == "K4ZZZ")
assert saved.freq == 14_268_500 and saved.extra.get("pota_ref") == "US-0680", saved
choose("JA1ZZZ")
sp.log_btn.click()
until(lambda: qso_dialog() is not None, 3, "the window again")
dlg = qso_dialog()
assert dlg.call.text() == "JA1ZZZ" and dlg.mode.currentData() == "FT8" and dlg.extra == {}
dlg._save()
until(lambda: len(ctx.log.entries()) == 5, 3, "saved")
until(lambda: "NEW" not in dict(zip(calls(), lines()))["JA1ZZZ"], 3, "Japan is in the log now: the mark is gone")
pump(0.3)

# ---- ALERT: a banner and the sound for a country the log does not have, each station once ------------------------------------
node.spot("K9AAA", 14076.2, "VK2AA", "FT8")
until(lambda: "VK2AA" in calls(), 8, "the spot arrived")
pump(2.0)
assert not told("NEW COUNTRY Australia") and not beeps     # ALERT is off: nothing is said
sp.alert_btn.click()
assert sp.alert_btn.isChecked() and ctx.settings.get("cluster_alert") is True and told("ALERT is on")
node.spot("K9AAA", 14021.0, "ZL1AA", "CW up 1")
node.spot("K9AAA", 14022.0, "K5XYZ", "CW")               # nothing new about this one
until(lambda: told("NEW COUNTRY New Zealand: ZL1AA on 14021.0 kHz CW"), 10, "the alert")
assert len(beeps) == 1 and not told("K5XYZ")
node.spot("K8AAA", 14021.5, "ZL1AA", "CW still there")
until(lambda: "still there" in "\n".join(lines()), 8, "spotted again")
pump(2.0)
assert len(told("NEW COUNTRY New Zealand")) == 1 and len(beeps) == 1     # the same station: not again within the hour
size_ok()
shot("spots_alert")

# ---- the band map: the spots are named on the RIG page's waterfall ---------------------------------------------------------------
ctx.rig.set_freq(14_074_000)
ctx.rig.set_mode(Mode.USB)
until(lambda: ctx.rig.state.freq == 14_074_000 and ctx.rig.state.mode == Mode.USB, 4, "on 14.074 USB")
ctx.set("rig_fall_span", 3000)
win.show_page("RIG")
until(lambda: ctx.audio.running and fall.live and fall.dial == 14_074_000 and fall.span == 3000, 6, "the waterfall is running")
pump(1.0)
labels, left = fall.labels()
print("3 kHz in view:", [(mk.text, mk.level, round(r.x()), round(r.y())) for r, mk in labels], flush=True)
assert sorted(mk.text for _r, mk in labels) == ["JA1ZZZ", "VK2AA"] and left == 0       # 14074.5 and 14076.2: both in view
by = {mk.text: (r, mk) for r, mk in labels}
assert by["VK2AA"][1].level == 2 and by["JA1ZZZ"][1].level == 0           # Australia is still wanted; Japan was logged
for r, mk in labels:
    assert abs(r.center().x() - fall._x(mk.hz)) < 2 and rigfall.SCALE_H < r.top() and r.bottom() < fall.height() * 0.6
    assert 0 <= r.left() and r.right() <= fall.width()
size_ok()
assert rp.freq.height() >= 80 and fall.height() >= 90, (rp.freq.height(), fall.height())
shot("rig_spots_3khz")
img = fall.grab().toImage()
dpr = img.devicePixelRatio()


def is_colour(x, y, want):
    """Is the picture that colour there? (A label a few seconds old is already a shade fainter.)"""
    got, want = img.pixelColor(int(x * dpr), int(y * dpr)), QColor(want)
    return max(abs(got.red() - want.red()), abs(got.green() - want.green()), abs(got.blue() - want.blue())) <= 6


r, _mk = by["VK2AA"]
assert is_colour(r.left() + 2, r.center().y(), ctx.colors["accent"])       # it stands out
r, _mk = by["JA1ZZZ"]
assert is_colour(r.left() + 2, r.center().y(), ctx.colors["panel"])
# a tap where there is no label does what it always did: the radio goes to the frequency under the finger
tap(fall, fall._x(14_075_600), fall.height() - 20)
until(lambda: ctx.rig.state.freq == 14_075_600, 4, lambda: f"tuned by a plain tap: {ctx.rig.state.freq}")
until(lambda: fall.dial == 14_075_600, 3, "the view followed")
# a tap on a label tunes to the station, in its mode
r, mk = next((r, mk) for r, mk in fall.labels()[0] if mk.text == "VK2AA")
tap(fall, r.center().x(), r.center().y())
until(lambda: ctx.rig.state.freq == 14_076_200 and ctx.rig.state.mode == Mode.DATA_U, 4,
      lambda: f"tuned by the label: {ctx.rig.state.freq} {ctx.rig.state.mode}")
assert told("VK2AA on 14076.2 kHz FT8")
# a finger beside the label still counts as on it; one further down the picture does not
ctx.rig.set_freq(14_074_000)
until(lambda: fall.dial == 14_074_000, 4, "back")
r, mk = next((r, mk) for r, mk in fall.labels()[0] if mk.text == "JA1ZZZ")
assert fall.mark_at(QPointF(r.center().x(), r.bottom() + 12)) is mk and fall.mark_at(QPointF(r.center().x(), fall.height() - 20)) is None
# more of the band in view: more labels, in rows where they would run into each other
for khz, dx in ((14071.0, "F5ZZZ"), (14072.2, "EA3ZZZ"), (14079.0, "PY2ZZ"), (14080.0, "LU1ZZ"), (14081.0, "CE3ZZ"),
                (14066.0, "OH2ZZ"), (14067.0, "SM5ZZ")):
    node.spot("K9AAA", khz, dx, "FT8")
until(lambda: len(sp.store.between(14_060_000, 14_090_000)) >= 9, 10, "more spots on 20 m")
for _ in range(3):
    rp.zoom_out.click()
assert fall.span == 24_000
pump(1.0)
labels, left = fall.labels()
rows = sorted({round(r.top()) for r, _mk in labels})
print("24 kHz in view:", len(labels), "labels in", len(rows), "rows,", left, "without room", flush=True)
assert len(labels) >= 8 and len(rows) >= 2
rects = [r for r, _mk in labels]
assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])     # none on top of another
shot("rig_spots_24khz")
size_ok()
# every theme: the labels can be read
for name, c in theme.THEMES.items():
    least = 3.0 if name == "night" else 4.5
    for level in (0, 1, 2):
        back, letters, _edge = rigfall.mark_colors(c, level)
        assert theme.contrast(letters, back) >= least, (name, level, theme.contrast(letters, back))
for name in ("night", "day"):
    ctx.set("theme", name)
    pump(0.5)
    size_ok()
    shot("rig_spots_" + name)
    win.show_page("SPOTS")
    shot("spots_" + name)
    assert sp.list.item(calls().index("VK2AA")).foreground().color().name() == ctx.colors["accent"]
    win.show_page("RIG")
ctx.set("theme", "tactical")
ctx.set("rig_fall_span", 3000)
pump(0.5)

# ---- an SDR receiver: a wide piece of the band, and many spots in it ----------------------------------------------------------------
for n in range(60):                                      # far more than there is room to name
    node.spot("K9AAA", 146400.0 + n * 3.5, f"K{n % 10}{chr(65 + n // 26)}{chr(65 + n % 26)}Z", "FM simplex")
node.spot("K9AAA", 146520.0, "ZD7ZZ", "FM")              # St. Helena, on the calling frequency: never worked
hackrf = Preset("HACKRF", "sdr-receiver", ptt="none")
ctx.presets.put(hackrf)
ctx.presetsChanged.emit()
ctx.rig.connect_preset(hackrf)
until(lambda: ctx.rig.connected and ctx.sdr_rx(), 6, "SDR receiver connected")
ctx.rig.set_freq(146_500_000)
ctx.rig.set_mode(Mode.FM)
until(lambda: ctx.sdr.connected and rp._fall_src == "sdr" and fall.live and fall.dial == 146_500_000, 20, "the SDR draws the band")
until(lambda: rp._sdr_rate > 2e6, 10, "the receiver said how much it delivers")
ctx.settings.set("rig_fall_span_sdr", 240_000)
rp._place_fall()
until(lambda: fall.span == 240_000 and len(sp.store.between(fall.lo, fall.hi)) == 61, 15, "240 kHz in view, the spots in it")
pump(1.5)
labels, left = fall.labels()
print("240 kHz in view:", len(labels), "labels,", left, "without room", flush=True)
assert len(labels) >= 20 and left >= 5 and len(labels) + left == 61       # the rest are counted: "+N MORE SPOTS"
assert len({round(r.top()) for r, _mk in labels}) == rigfall.MARK_ROWS
assert labels[0][1].text == "ZD7ZZ" and labels[0][1].level == 2          # the one that matters most is placed first
rects = [r for r, _mk in labels]
assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
size_ok()
shot("rig_spots_sdr")
r, mk = labels[0]
tap(fall, r.center().x(), r.center().y())
until(lambda: ctx.rig.state.freq == 146_520_000, 5, lambda: f"the receiver went to the station: {ctx.rig.state.freq}")
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 4, "disconnected")

# ---- another node typed in while the cluster is on: the notice again, for that node ----------------------------------------------
win.show_page("SPOTS")
pump(0.3)
other = FakeCluster(name="TEST-2")
sp.addr.setText(other.addr)
in_dialog(QDialog, lambda dlg: read_notice(dlg, "SWITCH ON"))
sp.addr.returnPressed.emit()
assert other.addr in seen["text"] and ctx.settings.get("cluster_addr") == other.addr
until(lambda: other.online and not node.online, 15, "moved to the other node")
assert other.logins == ["N0ABC"] and not [s for s in sp.store.all() if s.source == cluster.CLUSTER]       # the old node's spots went with it
other.spot("K9AAA", 28025.0, "ZS6AA", "CW")
until(lambda: "ZS6AA" in calls(), 8, "a spot from the other node")

# ---- switched off: everything is gone again, from the list and from the waterfall ---------------------------------------------------
sp.cluster_btn.click()
assert not sp.cluster_btn.isChecked() and not ctx.settings.get("cluster_on")
until(lambda: not other.online, 6, "hung up")
assert sorted(calls()) == ["K4ZZZ", "VE3ZZZ/P"]          # the parks are still on
assert sorted(mk.text for mk in fall.marks.values()) == ["K4ZZZ", "VE3ZZZ/P"]
sp.parks_btn.click()
pump(0.4)
assert len(sp.store) == 0 and calls() == [] and "Nothing is switched on" in lines()[0] and fall.marks == {}
assert not hub.active and sp.state.text().startswith("CLUSTER: off\nPARKS: off")
assert fall.labels() == ([], 0)
size_ok()
shot("spots_off_again")
# nothing but the callsign (and empty lines) was ever sent to either node, and the list was read once
assert node.others() == [] and other.others() == [] and node.logins == ["N0ABC"], (node.lines, other.lines)
assert fetched == [cluster.POTA_URL]
win.show_page("RIG")
pump(0.5)
size_ok()

node.close()
other.close()
cluster.stop(ctx)
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
