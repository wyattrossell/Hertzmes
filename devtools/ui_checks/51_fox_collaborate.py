"""COLLABORATE on the FOX page in the real UI: other hunters' places and bearings typed in (true or by
compass, the place as numbers, in degrees and minutes, or tapped on the map), each drawn as a pin with
a cone, and the map left clear where the most cones overlap. The picture itself is looked at: shaded
inside one cone, untouched where all of them agree. No radio, no sound device."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_collab_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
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

from hertzmes import foxhunt, geomag, timesync, winsound
from hertzmes.rig import cm108
from hertzmes.ui import pages_fox
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_fox import CollabDialog, ReportDialog
from hertzmes.ui.widgets import FormDialog

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()

FOX = (37.1500, -84.0600)                            # the hidden transmitter, near London, Kentucky
ME = (37.1290, -84.0830)
XYZ = (37.1000, -84.0300)                            # W4XYZ reads a place and a compass bearing over the air
BOB = (37.1700, -84.0000)                            # Bob can only say where he is on the map

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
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


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def in_dialog(kind, body, after=300):
    """Run body(dialog) once a window of that kind has opened (it blocks until answered)."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def tap(w, x, y):
    pos = QPoint(int(x), int(y))
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton,
                                              Qt.NoModifier))


def fits(dlg):
    return dlg.width() <= win.width() and dlg.height() <= win.height()


def minutes(lat, lon):
    """A place the way a hand-held GPS shows it: N37 06.000 W084 01.800."""
    def part(value, pos, neg, digits):
        d = int(abs(value))
        return f"{pos if value >= 0 else neg}{d:0{digits}d} {(abs(value) - d) * 60:06.3f}"
    return part(lat, "N", "S", 2) + " " + part(lon, "E", "W", 3)


win.show_page("FOX")
fp = win.stack.currentWidget()
pump(0.4)
fp.map.view(37.140, -84.040, 11)
pump(0.3)

# ---- the button: on the page, finger sized, inside the edge margin, and the window has not grown ------------------------
assert fp.collab_btn.text() == "COLLABORATE"
for w, what in ((fp.collab_btn, "COLLABORATE"), (fp.sweep_btn, "SWEEP"), (fp.hand_btn, "TYPE ONE IN"),
                (fp.new_btn, "NEW HUNT")):
    inside(w, what)
assert fp.map.height() >= 300 and fp.list.height() >= 44 and (win.width(), win.height()) == (853, 533)
assert "TOO ROUGH" in fp.where.text()

# ---- the first hunter: read over the air as degrees and minutes and a compass bearing --------------------------------------
true_xyz = foxhunt.distance_bearing(*XYZ, *FOX)[1]
dec = geomag.declination(*XYZ, 0.0, timesync.now())[0]
compass_xyz = round((true_xyz - dec) % 360, 1)
seen = {}


def first_report(dlg):
    seen["report_fits"] = fits(dlg) and dlg.ok.height() >= 44 and dlg.map_btn.height() >= 44
    assert dlg.way.currentData() == "true" and dlg.cone.currentData() == foxhunt.CONE_DEG
    dlg.who.setText("W4XYZ")
    dlg.ok.click()                                       # no bearing yet
    assert dlg.isVisible() and told("0 to 360 degrees", "error")
    dlg.bearing.setText(f"{compass_xyz:g}")
    dlg.way.select_data("compass")
    dlg.place.setText("somewhere north of town")
    dlg.ok.click()                                       # not a place
    assert dlg.isVisible() and told("as LATITUDE, LONGITUDE", "error")
    dlg.place.setText("37.1000, 84.0300")                # the minus sign forgotten: that is in China
    dlg.ok.click()
    assert dlg.isVisible() and told("need a minus sign", "error"), notes[-1]
    dlg.place.setText(minutes(*XYZ))
    dlg.cone.select_data(6.0)
    dlg.grab().save(os.path.join(out, "collab_report.png"))
    dlg.ok.click()


def first_time(dlg):
    seen["collab_fits"] = fits(dlg) and dlg.add_btn.height() >= 44
    assert "Nobody else's bearing yet" in dlg.list.item(0).text()
    assert not dlg.del_btn.isEnabled() and not dlg.edit_btn.isEnabled()
    assert "once you have taken one" in dlg.mine.text()
    in_dialog(ReportDialog, first_report)
    dlg.add_btn.click()
    seen["rows"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    assert dlg.del_btn.isEnabled() and dlg.edit_btn.isEnabled()
    dlg.grab().save(os.path.join(out, "collab_list.png"))
    dlg.accept()


in_dialog(CollabDialog, first_time)
fp.collab_btn.click()
print(seen, flush=True)
assert seen["collab_fits"] and seen["report_fits"] and len(seen["rows"]) == 1
assert "W4XYZ" in seen["rows"][0] and "37.10000N 84.03000W" in seen["rows"][0] and "±3°" in seen["rows"][0]
assert f"({compass_xyz:03.0f}° by compass)" in seen["rows"][0], seen["rows"]
b = fp.hunt.bearings[0]
assert b.who == "W4XYZ" and b.width == 6.0 and b.magnetic == compass_xyz and abs(b.bearing - true_xyz) < 0.11
assert abs(b.lat - XYZ[0]) < 1e-6 and abs(b.lon - XYZ[1]) < 1e-6
assert ctx.settings.get("fox_bearing_way") == "compass"          # the next report starts the same way
assert fp.collab_btn.text() == "COLLABORATE: 1" and fp.list.count() == 1 and "W4XYZ" in fp.list.item(0).text()
assert fp.steps()[2] is False                            # somebody else's bearing is not the operator's step 3
assert fp.map.clear is None and fp.map.agree == 0        # one cone: nothing overlaps yet

# ---- the operator's own bearing, typed in with the place in degrees and minutes ---------------------------------------------
true_me = foxhunt.distance_bearing(*ME, *FOX)[1]
in_dialog(FormDialog, lambda f: (f.edits["bearing"].setText(f"{true_me:.1f}"), f.edits["from"].setText(minutes(*ME)),
                                 f.accept()))
fp.hand_btn.click()
assert len(fp.hunt.bearings) == 2 and not fp.hunt.bearings[1].who and abs(fp.hunt.bearings[1].lat - ME[0]) < 1e-6
fp.spot = ME
fp._refresh()
assert "THE BEARINGS CROSS AT" in fp.answer.text()
fp.map.view(37.140, -84.040, 11)
pump(0.3)
assert fp.map.agree == 2 and fp.map.clear is not None

# ---- the second hunter: where he is has to be pointed at on the map -----------------------------------------------------------
true_bob = foxhunt.distance_bearing(*BOB, *FOX)[1]


def bob_report(dlg):
    assert dlg.way.currentData() == "compass"            # as the last one was given
    dlg.who.setText("Bob")
    dlg.bearing.setText(f"{true_bob:.1f}")
    dlg.way.select_data("true")
    dlg.map_btn.click()                                  # the window goes away so that the map can be tapped


def second_time(dlg):
    assert "YOURS TO PASS ON: 37.12900, -84.08300, bearing" in dlg.mine.text() and "by compass" in dlg.mine.text()
    in_dialog(ReportDialog, bob_report)
    dlg.add_btn.click()


in_dialog(CollabDialog, second_time)
fp.collab_btn.click()
assert fp._draft is not None and fp._draft["who"] == "Bob" and fp.collab_btn.text() == "NOW TAP THE MAP"
assert told("Now tap the map where Bob is standing")
assert not [w for w in app.topLevelWidgets() if isinstance(w, (CollabDialog, ReportDialog)) and w.isVisible()]


def bob_placed(dlg):
    seen["bob"] = (dlg.who.text(), dlg.bearing.text(), dlg.way.currentData(), dlg.place.text())
    dlg.ok.click()


at = fp.map.xy(*BOB)
in_dialog(ReportDialog, bob_placed)
tap(fp.map, at.x(), at.y())
print("after the tap:", seen["bob"], flush=True)
assert seen["bob"][:3] == ("Bob", f"{true_bob:.1f}", "true")
lat, lon = foxhunt.parse_place(seen["bob"][3])
assert foxhunt.distance_bearing(lat, lon, *BOB)[0] < 80, seen["bob"]         # within a pixel or two of the tap
assert fp._draft is None and fp.collab_btn.text() == "COLLABORATE: 2" and len(fp.hunt.bearings) == 3
assert fp.hunt.bearings[2].who == "Bob" and fp.hunt.bearings[2].magnetic is None
fix, _ = fp.hunt.fix()
assert fix is not None and fix.used == 3 and foxhunt.distance_bearing(fix.lat, fix.lon, *FOX)[0] < 150

# ---- the picture: shaded in one cone, untouched where all three agree ----------------------------------------------------------
fp.map.view(37.140, -84.040, 11)
pump(0.4)
assert fp.map.agree == 3 and fp.map.clear is not None
assert fp.map.clear.contains(fp.map.xy(*FOX))
assert len({fp.map.colour_of(i) for i in range(3)}) == 3             # each hunter in a colour of their own
win.grab().save(os.path.join(out, "collab_three.png"))
fp.map.view(*FOX, 13)                                    # closer in, to look at the patch itself
pump(0.4)
assert fp.map.agree == 3 and fp.map.clear.contains(fp.map.xy(*FOX))
drawn = fp.map.grab().toImage()
win.grab().save(os.path.join(out, "collab_patch.png"))
bearings, fp.map.bearings, fp.map.fix = fp.map.bearings, [], None
bare = fp.map.grab().toImage()
fp.map.bearings = bearings
fp._refresh()
ratio = drawn.devicePixelRatio()
same = {0: [0, 0], 1: [0, 0], 2: [0, 0], 3: [0, 0]}          # cones over the place -> [pixels the same, pixels looked at]
for y in range(4, fp.map.height() - 30, 3):
    for x in range(4, fp.map.width() - 4, 3):
        n = foxhunt.overlap(bearings, *fp.map.latlon(x, y))
        px, py = int(x * ratio), int(y * ratio)
        same[n][0] += drawn.pixel(px, py) == bare.pixel(px, py)
        same[n][1] += 1
print("pixels left as the map was, by how many cones cover them:",
      {n: f"{a} of {b}" for n, (a, b) in same.items()}, flush=True)
assert same[3][1] >= 40 and same[3][0] >= 0.97 * same[3][1], same      # the patch where all agree shows the map itself
assert same[1][1] >= 500 and same[1][0] <= 0.05 * same[1][1], same     # a single cone is shaded
assert same[2][1] >= 20 and same[2][0] <= 0.10 * same[2][1], same      # so is where only two of the three overlap
assert same[0][0] >= 0.9 * same[0][1], same                            # and outside the cones nothing is changed

# ---- a report is changed: its boxes come back as they were typed -----------------------------------------------------------------
def change_xyz(dlg):
    seen["back"] = (dlg.who.text(), dlg.bearing.text(), dlg.way.currentData(), dlg.cone.currentData(), dlg.place.text())
    dlg.bearing.setText(f"{(compass_xyz + 60) % 360:g}")     # a bearing that points well away from the fox
    dlg.ok.click()


def third_time(dlg):
    assert dlg.list.count() == 2
    dlg.list.setCurrentRow(0)
    in_dialog(ReportDialog, change_xyz)
    dlg.edit_btn.click()
    dlg.accept()


in_dialog(CollabDialog, third_time)
fp.collab_btn.click()
assert seen["back"] == ("W4XYZ", f"{compass_xyz:g}", "compass", 6.0, "37.10000, -84.03000"), seen["back"]
assert len(fp.hunt.bearings) == 3 and abs(fp.hunt.bearings[0].bearing - (true_xyz + 60) % 360) < 0.11
fp.map.view(37.140, -84.040, 11)
pump(0.3)
assert fp.map.agree == 2 and fp.map.clear is not None     # no place has all three now: the clear patches are where two agree
assert fp.map.clear.contains(fp.map.xy(*FOX))             # the other two still agree at the fox

# ---- a hunter is taken out again -------------------------------------------------------------------------------------------
def fourth_time(dlg):
    dlg.list.setCurrentRow(0)
    dlg.del_btn.click()
    assert dlg.list.count() == 1 and "Bob" in dlg.list.item(0).text()
    dlg.accept()


in_dialog(CollabDialog, fourth_time)
fp.collab_btn.click()
assert [b.who for b in fp.hunt.bearings] == ["", "Bob"] and fp.collab_btn.text() == "COLLABORATE: 1"

# ---- COLLABORATE pressed while a tap is waited for drops the report in hand; leaving the page does too ---------------------------
def start_pick(dlg):
    in_dialog(ReportDialog, lambda r: (r.who.setText("K4ZZZ"), r.bearing.setText("10"), r.map_btn.click()))
    dlg.add_btn.click()


in_dialog(CollabDialog, start_pick)
fp.collab_btn.click()
assert fp._draft is not None
in_dialog(CollabDialog, lambda d: d.accept())
fp.collab_btn.click()
assert fp._draft is None and fp.collab_btn.text() == "COLLABORATE: 1" and len(fp.hunt.bearings) == 2

# ---- the night theme stays red, and a new hunt forgets the other hunters too -----------------------------------------------------
fp.map.set_style("night")
pump(0.3)
assert {fp.map.colour_of(i) for i in range(2)} == {"#ff4a3d"}
fp.map.grab().save(os.path.join(out, "collab_night.png"))
fp.map.set_style("day")
pages_fox.confirm = lambda *a, **k: True
fp.new_btn.click()
pump(0.3)
assert not fp.hunt.bearings and fp.collab_btn.text() == "COLLABORATE" and fp.map.clear is None
assert (win.width(), win.height()) == (853, 533)

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
