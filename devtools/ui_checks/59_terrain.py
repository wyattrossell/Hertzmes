"""MORE > TERRAIN in the real UI, on made-up ground (a hill where the operator is, a ridge four
kilometres to the east): GET TERRAIN through its confirm with a stand-in for the internet (no
connection, CANCEL part way, then all of it), two points tapped, the verdict and the graph, the
frequency taken from the simulated radio, what is said where no terrain is held, the coverage
tint looked at pixel by pixel against the bare map, the night colours, and deleting it all.
Nothing here reaches the internet; about half a minute."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_terrain_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import gzip
import math
import urllib.error
import urllib.request

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import terrain, winsound
from hertzmes.rig import cm108
from hertzmes.ui import theme
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_terrain import TerrainDialog

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()


def _no_internet(*a, **k):
    raise AssertionError("this check must not reach the internet")


urllib.request.urlopen = _no_internet                # the real fetch would go through here

ME = (37.1290, -84.0830)                             # near London, Kentucky; square N37W085, 7 km from its east edge
EAST_M = 111_195.0 * math.cos(math.radians(ME[0]))
NORTH_M = 111_195.0


def ground(lats, lons):
    """Flat at 300 m, a hill 120 m high where the operator is, a ridge 150 m high 4 km east of it."""
    x, y = (lons - ME[1]) * EAST_M, (lats - ME[0]) * NORTH_M
    return 300.0 + 120.0 * np.exp(-(x ** 2 + y ** 2) / 500.0 ** 2) + 150.0 * np.exp(-((x - 4000.0) / 300.0) ** 2)


def east(metres, north=0.0):
    return ME[0] + north / NORTH_M, ME[1] + metres / EAST_M


def square(name, side):
    lat0, lon0 = terrain.tile_corner(name)
    lats = lat0 + 1 - np.arange(side) / (side - 1)
    lons = lon0 + np.arange(side) / (side - 1)
    return gzip.compress(np.rint(ground(lats[:, None], lons[None, :])).astype(">i2").tobytes(), 1)


asked = []
net = {"up": False, "hold": ""}                      # is there "internet", and a square to wait in until CANCEL


def fetch(name, stop=None, part=None):
    """The stand-in for the terrain store: the operator's own square at one arc second, as the
    real one sends them; the others already at three (the program takes either)."""
    asked.append(name)
    if not net["up"]:
        raise urllib.error.URLError("getaddrinfo failed")
    if name == net["hold"]:
        end = time.time() + 20
        while time.time() < end:
            if stop is not None and stop():
                raise terrain.Stopped()
            time.sleep(0.02)
        raise AssertionError("CANCEL never reached the fetch")
    if part is not None:
        part(4_100_000, 9_700_000)
    return square(name, 3601 if name == "N37W085" else 1201)


ctx = Ctx()
terrain.shared(ctx).fetch = fetch                    # before the page is made, and before anything is pressed
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t[:150], flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
ctx.settings.set("aprs_spot", [ME[0], ME[1]])        # the spot tapped on the MAP page: where the operator is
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


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()} x {w.height()} px"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def all_inside(state):
    """Every button and box of the page that shows is finger sized and off the screen's edge."""
    assert (win.width(), win.height()) == (853, 533), (state, win.width(), win.height())
    for w in tp.findChildren(QPushButton) + tp.findChildren(QComboBox):
        if w.isVisible():
            inside(w, f"{state}: {w.text() if isinstance(w, QPushButton) else w.currentText()}")


def in_dialog(kind, body, after=300):
    """Run body(dialog) once a window of that kind has opened (it blocks until answered)."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def answer(yes, seen=None, after=300):
    """Press FETCH / DELETE (or CANCEL) in the question that is about to be asked."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()
                   and not isinstance(w, TerrainDialog))
        if seen is not None:
            seen.append((" ".join(lb.text() for lb in dlg.findChildren(QLabel)), dlg.width(), dlg.height(),
                         min(b.height() for b in dlg.findChildren(QPushButton))))
        dlg.accept() if yes else dlg.reject()
    QTimer.singleShot(after, run)


def tap(w, x, y):
    pos = QPoint(int(x), int(y))
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton,
                                              Qt.NoModifier))


def tap_place(lat, lon):
    at = tp.map.xy(lat, lon)
    assert 4 < at.x() < tp.map.width() - 4 and 4 < at.y() < tp.map.height() - 4, "that place is not on the map"
    tap(tp.map, at.x(), at.y())
    pump(0.15)


def count(image, colour, box=None):
    """How many pixels of a picture are exactly that colour (inside a box of the widget, if given)."""
    want = QColor(colour).rgb()
    ratio = image.devicePixelRatio()
    x0, y0, x1, y1 = box or (0, 0, image.width() / ratio, image.height() / ratio)
    return sum(image.pixel(x, y) == want for y in range(int(y0 * ratio), int(y1 * ratio))
               for x in range(int(x0 * ratio), int(x1 * ratio)))


def shot(name):
    """The page by itself (a banner may be lying over the window), and the whole window."""
    tp.grab().save(os.path.join(out, name))
    win.grab().save(os.path.join(out, "window_" + name))


def choose(combo, data):
    """As a finger would: pick the entry, and the box says it was picked."""
    assert combo.select_data(data), data
    combo.activated.emit(combo.currentIndex())
    pump(0.15)


# ---- the tile behind MORE, and the page before anything has been fetched ------------------------------------------------
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["TERRAIN"])
inside(tile, "the TERRAIN tile")
assert tile.text().startswith("TERRAIN")
tile.click()
pump(0.4)
tp = win.extra["TERRAIN"]
assert win.stack.currentWidget() is tp and tp.terrain is terrain.shared(ctx)
all_inside("first look")
assert tp.view == "profile" and tp.profile_btn.isChecked() and tp.move_b.isChecked() and not tp.move_a.isChecked()
assert tp.graph.isVisible() and tp.freq_box.isVisible() and not tp.radius_box.isVisible()
assert tp.map.height() >= 150 and tp.graph.height() >= 100
assert tp.a() == ME and "A 37.1290N 84.0830W = YOU, from your spot on the MAP page" in tp.where.text()
assert "B: tap the map" in tp.where.text()
assert "No terrain is held on this computer yet: tap GET TERRAIN" in tp.text.text()
assert "Tap the map where the other station is" in tp.text.text()
assert "not reckoned" in tp.caveat.text() and "further" in tp.caveat.text()         # what it is not: said all the time
assert tp.ant_a.currentData() == 20 and tp.ant_b.currentData() == 5 and tp.ant_a.currentText() == "20 ft (6.1 m)" and tp.ant_b.currentText() == "5 ft (1.5 m)"
assert tp.freq.currentData() == 146_000_000 and tp.freq.findData("radio") < 0        # no radio connected: 2 m
assert tp.map.home == ME and abs(tp.map.centre[0] - ME[0]) < 0.01
assert asked == [] and tp.terrain.held() == []       # nothing was fetched by looking
win.grab().save(os.path.join(out, "terrain_empty.png"))

# two points with nothing held: it says so instead of drawing flat ground
B_EAST, B_WEST = east(8000.0), east(-6000.0)         # beyond the ridge (in the next square), and the open side
tp.map.view(ME[0], ME[1], 11)
pump(0.2)
tap_place(*B_EAST)
assert tp.b is not None and terrain.distance_bearing(tp.b, B_EAST)[0] < 120
assert tp.sight is not None and tp.sight.state == "unknown"
assert "NOT KNOWN: no terrain is held at A or B" in tp.text.text() and "GET TERRAIN" in tp.text.text()

# ---- GET TERRAIN: what it would fetch, asked first, no internet, CANCEL part way, then all of it -------------------------------
names = terrain.tiles_for(ME[0], ME[1], 100)
seen = {"asked": []}


def get_terrain(dlg):
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height() and min(
        b.height() for b in (dlg.close_btn, dlg.del_btn, dlg.get_btn)) >= 44 and min(
        c.height() for c in (dlg.round, dlg.reach)) >= 44
    assert [dlg.round.itemData(i) for i in range(dlg.round.count())] == ["me", "b"]      # A is where the operator is
    assert [dlg.reach.itemData(i) for i in range(dlg.reach.count())] == [100, 200, 400] and dlg.reach.currentData() == 100
    assert dlg.reach.currentText() == "62 mi (100 km)"
    assert "HELD NOW: No terrain is held" in dlg.held.text() and not dlg.del_btn.isEnabled()
    down = len(names) * terrain.DOWNLOAD_MB
    assert f"{len(names)} squares cover that; 0 are held. To fetch: {len(names)}, about {down:.0f} MB to download" \
        in dlg.plan.text(), dlg.plan.text()
    dlg.reach.select_data(400)                           # further out: many more squares, and it says how much
    pump(0.1)
    assert f"To fetch: {len(terrain.tiles_for(ME[0], ME[1], 400))}," in dlg.plan.text()
    seen["plan400"] = dlg.plan.text()
    dlg.reach.select_data(100)
    pump(0.1)
    dlg.grab().save(os.path.join(out, "terrain_get.png"))
    # asked first, and saying no fetches nothing
    answer(False, seen["asked"])
    dlg.get_btn.click()
    pump(0.2)
    assert asked == [] and not dlg.busy
    # no internet: said in plain words, nothing kept
    answer(True)
    dlg.get_btn.click()
    until(lambda: not dlg.busy and asked, 10, "the fetch gave up")
    pump(0.2)
    assert asked == [names[0]] and tp.terrain.held() == []
    assert "the internet could not be reached" in dlg.status.text() and told("the internet could not be reached", "error")
    assert dlg.get_btn.isEnabled() and dlg.close_btn.text() == "CLOSE"
    # with a connection: CANCEL while the third square is on its way keeps the two that came
    net["up"], net["hold"] = True, names[2]
    answer(True)
    dlg.get_btn.click()
    until(lambda: dlg.busy and names[2] in asked, 20, "the third square was asked for")
    pump(0.2)
    assert dlg.close_btn.text() == "CANCEL" and not dlg.get_btn.isEnabled() and not dlg.del_btn.isEnabled()
    assert f"Fetching square 3 of {len(names)} ({names[2]})" in dlg.status.text(), dlg.status.text()
    dlg.grab().save(os.path.join(out, "terrain_fetching.png"))
    dlg.close_btn.click()                                # CANCEL
    assert dlg.isVisible()                               # it stays to say how it ended
    until(lambda: not dlg.busy, 10, "the fetch stopped")
    pump(0.2)
    assert sorted(tp.terrain.held()) == sorted(names[:2]) and "stopped at your word" in dlg.status.text()
    assert f"{len(names)} squares cover that; 2 are held. To fetch: {len(names) - 2}," in dlg.plan.text()
    assert "HELD NOW: 2 squares of terrain held" in dlg.held.text() and dlg.del_btn.isEnabled()
    # and the rest
    net["hold"] = ""
    answer(True)
    dlg.get_btn.click()
    until(lambda: not dlg.busy and len(tp.terrain.held()) == len(names), 60, "all the squares were fetched")
    pump(0.2)
    assert "all of them are held: nothing to fetch" in dlg.plan.text() and not dlg.get_btn.isEnabled()
    assert f"{len(names) - 2} squares of terrain fetched (2 held already)." in dlg.status.text()
    seen["held"] = dlg.held.text()
    dlg.close_btn.click()


in_dialog(TerrainDialog, get_terrain)
tp.get_btn.click()
print(seen, flush=True)
assert seen["fits"] and len(seen["asked"]) == 1
question, qw, qh, qb = seen["asked"][0]
assert f"Fetch {len(names)} squares of terrain from the internet now?" in question and "MB to download" in question
assert "Nothing about you or this station is sent" in question and qw <= win.width() and qh <= win.height() and qb >= 44
assert told("This page now works there with no internet")
assert sorted(tp.terrain.held()) == sorted(names) and "N37W085" in names and "N37W084" in names
assert ctx.settings.get("terrain_get_km") == 100
kept = os.path.join(home, "terrain", "N37W085.hgt.gz")
assert os.path.getsize(kept) < 500_000 and len(gzip.decompress(open(kept, "rb").read())) == 2 * 1201 * 1201
assert abs(tp.terrain.height(*ME) - 420.0) < 2.0 and abs(tp.terrain.height(*east(4000.0)) - 450.0) < 8.0

# ---- PROFILE: the ridge is in the way ----------------------------------------------------------------------------------------
c = ctx.colors
s = tp.sight
assert s is not None and s.state == "blocked" and s.complete        # worked out again the moment the terrain arrived
assert abs(s.profile.distance_m - 8000.0) < 150 and abs(s.worst_at_m - 4000.0) < 150
assert "BLOCKED: the ground stands" in tp.text.text() and "above the sight line 2.5 mi (4.0 km) from A" in tp.text.text()
assert "No terrain is held" not in tp.text.text()
assert tp.map.sight is s and tp.graph.sight is s
tp.map.view(ME[0], ME[1], 11)
pump(0.3)
graph = tp.graph.grab().toImage()
assert count(graph, c["tx"]) > 150, count(graph, c["tx"])            # the ground over the line, and the line
assert count(graph, c["line"]) > 1500                                # the ground itself
picture = tp.map.grab().toImage()
at_b, at_a = tp.map.xy(*tp.b), tp.map.xy(*ME)
pal = tp.map.pal
assert count(picture, pal["ship"], (at_b.x() - 10, at_b.y() - 10, at_b.x() + 10, at_b.y() + 10)) > 80       # B's pin
assert count(picture, pal["home"], (at_a.x() - 10, at_a.y() - 10, at_a.x() + 10, at_a.y() + 10)) > 80       # A's
mid = tp.map.xy(*east(6000.0))                                       # the line beyond the ridge: drawn as blocked
assert count(picture, pal["home"], (mid.x() - 8, mid.y() - 5, mid.x() + 8, mid.y() + 5)) > 8
near = tp.map.xy(*east(2000.0))                                      # and in sight as far as the ridge
assert count(picture, pal["aprs"], (near.x() - 8, near.y() - 5, near.x() + 8, near.y() + 5)) > 8
shot("terrain_blocked.png")
all_inside("blocked")

# ---- B on the open side: in sight, the Fresnel zone not clear on 2 m; the frequency from the radio; clear on 70 cm ----------------
tap_place(*B_WEST)
s = tp.sight
assert s.state == "marginal" and s.clear and s.freq_hz == 146e6 and s.first_block_m is None, (s.state, s.worst_m)
assert "IN SIGHT, BUT ONLY JUST: " in tp.text.text() and "a full-strength signal wants" in tp.text.text() and "146.000 MHz" in tp.text.text()
graph = tp.graph.grab().toImage()
assert count(graph, c["accent"]) > 150 and count(graph, c["tx"]) == 0        # the line, in the colour for "only just"
shot("terrain_marginal.png")
all_inside("marginal")
need_2m = s.fresnel_need_m
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
until(lambda: tp.freq.currentData() == "radio", 5, "the radio's frequency is offered and used")
radio = ctx.rig.state.freq
assert tp.freq.currentText() == f"THE RADIO'S: {radio / 1e6:.4f} MHz" and tp.sight.freq_hz == radio
assert tp.sight.state == "marginal" and tp.sight.fresnel_need_m > 2 * need_2m       # at 14 MHz the zone is three times as wide
assert "IN SIGHT, BUT ONLY JUST" in tp.text.text() and f"{radio / 1e6:.3f} MHz" in tp.text.text()
choose(tp.freq, 446_000_000)                                         # a band by hand instead: the zone is narrow enough
assert tp.sight.freq_hz == 446e6 and tp.sight.state == "clear" and ctx.settings.get("terrain_freq") == 446_000_000
assert "CLEAR: nothing stands in the line" in tp.text.text() and "446.000 MHz is clear" in tp.text.text()
graph = tp.graph.grab().toImage()
assert count(graph, c["ok"]) > 150 and count(graph, c["tx"]) == 0
shot("terrain_clear.png")
choose(tp.ant_a, 5)                                                  # the antennas: lower, and the clearance with it
low = tp.sight.worst_m
choose(tp.ant_a, 100)
assert tp.sight.worst_m > low and tp.sight.height_a_m == 100 * 0.3048 and ctx.settings.get("terrain_ant_a_ft") == 100
choose(tp.ant_a, 20)

# ---- A somewhere else, and back ------------------------------------------------------------------------------------------------
tp.move_a.click()
assert tp.move_a.isChecked() and not tp.move_b.isChecked() and told("Now tap the map where A is to be")
tap_place(*east(-2000.0, 1500.0))
assert tp.a_spot is not None and terrain.distance_bearing(tp.a(), east(-2000.0, 1500.0))[0] < 120
assert "where you tapped" in tp.where.text() and tp.map.home == ME and tp.map.home_label == "YOU"
assert tp.move_b.isChecked() and abs(tp.sight.profile.distance_m - 4270.0) < 200            # the next tap is B again
tp.a_me.click()
pump(0.2)
assert tp.a_spot is None and tp.a() == ME and "= YOU" in tp.where.text()

# ---- where terrain is missing along the way it says so, and hatches the graph -------------------------------------------------------
tp.terrain.delete(["N37W084"])
tp.terrain_changed()
assert tp.sight.state == "clear"                     # B is still on the open side
tp.map.view(ME[0], -83.5, 8)
pump(0.3)
tap_place(*east(8000.0))                             # B in the square that is gone
assert tp.sight.state == "unknown" and "NOT KNOWN: no terrain is held at B" in tp.text.text()
tap_place(ME[0], -82.95)                             # B beyond it, where terrain is held again
s = tp.sight
assert s.state == "blocked" and not s.complete and abs(s.profile.missing_m - 88_000.0) < 4000
assert "BUT NO TERRAIN IS HELD for 55 mi" in tp.text.text() and "may be wrong" in tp.text.text()
graph = tp.graph.grab().toImage()
gap_x = tp.graph.width() * 0.5                       # the middle of the path is in the missing square
assert count(graph, c["line"], (gap_x - 20, 20, gap_x + 20, tp.graph.height() - 22)) == 0       # no ground drawn there
assert count(graph, c["dim"], (gap_x - 20, 20, gap_x + 20, tp.graph.height() - 22)) > 60        # hatched instead
shot("terrain_gap.png")
all_inside("gap")

# ---- COVERAGE: what the hilltop sees, tinted, and the map still to be read ----------------------------------------------------------
tp.cover_btn.click()
assert tp.view == "coverage" and ctx.settings.get("terrain_view") == "coverage"
assert not tp.graph.isVisible() and tp.radius_box.isVisible() and not tp.freq_box.isVisible()
assert tp.move_a.isChecked() and not tp.move_b.isEnabled()
choose(tp.radius, 10)
until(lambda: tp.cover is not None and not tp._cover_busy and tp.cover.radius_m == 10_000.0 and tp.map.cover is tp.cover,
      20, "the coverage was worked out")
pump(0.3)
cov = tp.cover
assert cov.at(*east(-5000.0)) is True and cov.at(*east(5500.0)) is False and cov.at(*east(9000.0)) is None
assert "FROM A (ground 1,37" in tp.text.text() and "antenna 20 ft above it) an antenna 5 ft above" in tp.text.text()
assert "out to 6.2 mi (10.0 km)" in tp.text.text() and "NO TERRAIN IS HELD for" in tp.text.text()
all_inside("coverage")
drawn = tp.map.grab().toImage()
shot("terrain_coverage.png")
grid, box = tp.map.grid, tp.map.box
tp.map.set_cover(None)
bare = tp.map.grab().toImage()
tp.map.set_cover(cov, grid, box)
ratio = drawn.devicePixelRatio()
same = {terrain.SEEN: [0, 0], terrain.HIDDEN: [0, 0], terrain.UNKNOWN: [0, 0], terrain.OUTSIDE: [0, 0]}
for y in range(52, tp.map.height() - 30, 3):         # clear of the key at the top and the scale at the bottom
    for x in range(4, tp.map.width() - 4, 3):
        spots = [tp.map.latlon(x + dx, y + dy) for dx in (-3, 0, 3) for dy in (-3, 0, 3)]
        kinds = set(cov.lookup(np.array([q[0] for q in spots]), np.array([q[1] for q in spots])).tolist())
        if len(kinds) != 1:
            continue                                 # too near where one kind of ground meets another
        px, py = int(x * ratio), int(y * ratio)
        kind = kinds.pop()
        same[kind][0] += drawn.pixel(px, py) == bare.pixel(px, py)
        same[kind][1] += 1
print("pixels left as the map was: in sight %s, hidden %s, no terrain %s, beyond the circle %s"
      % tuple(f"{a} of {b}" for a, b in (same[terrain.SEEN], same[terrain.HIDDEN], same[terrain.UNKNOWN],
                                         same[terrain.OUTSIDE])), flush=True)
assert same[terrain.SEEN][1] >= 800 and same[terrain.SEEN][0] <= 0.03 * same[terrain.SEEN][1], same        # tinted
assert same[terrain.HIDDEN][1] >= 150 and same[terrain.HIDDEN][0] >= 0.97 * same[terrain.HIDDEN][1], same  # untouched
assert same[terrain.UNKNOWN][1] >= 50 and 0.6 * same[terrain.UNKNOWN][1] <= same[terrain.UNKNOWN][0] \
    <= 0.96 * same[terrain.UNKNOWN][1], same         # hatched: most of it still the map
assert same[terrain.OUTSIDE][0] >= 0.95 * same[terrain.OUTSIDE][1], same
# the tint lets the map through: a tinted pixel is still nearer the map's own colour than the tint's
def far(p, q):
    return abs(p.red() - q.red()) + abs(p.green() - q.green()) + abs(p.blue() - q.blue())


tint = QColor(tp.map.cover_colours()[0])
spot = tp.map.xy(*east(-3000.0, 2500.0))
before, after = QColor(bare.pixel(int(spot.x() * ratio), int(spot.y() * ratio))), \
    QColor(drawn.pixel(int(spot.x() * ratio), int(spot.y() * ratio)))
assert 0 < far(after, before) < far(after, tint), (before.name(), after.name(), tint.name())

# a tap moves the antenna, and the coverage follows it
old = tp.cover
tap_place(*east(-3000.0, 2000.0))
until(lambda: tp.cover is not old and not tp._cover_busy and tp.map.cover is tp.cover, 20, "coverage from the new place")
assert terrain.distance_bearing(tp.cover.place, east(-3000.0, 2000.0))[0] < 120 and tp.a_spot is not None
assert abs(tp.cover.ground_m - 300.0) < 2 and tp.cover.at(*east(-3000.0, 5000.0)) is True
tp.a_me.click()
until(lambda: tp.cover.place == ME and not tp._cover_busy, 20, "coverage from where the operator is again")
assert tp.cover.at(*east(5500.0)) is False           # behind the ridge
choose(tp.ant_a, 500)                                # both on 500 ft towers: they see each other over it
choose(tp.ant_b, 500)
until(lambda: tp.cover.rx_height_m > 150 and tp.cover.antenna_m > 150 and not tp._cover_busy, 20,
      "coverage for tall masts at both ends")
assert tp.cover.at(*east(5500.0)) is True
choose(tp.ant_a, 20)
choose(tp.ant_b, 5)
until(lambda: tp.cover.rx_height_m < 2 and tp.cover.antenna_m < 7 and not tp._cover_busy and tp.map.cover is tp.cover,
      20, "and back")

# ---- the night theme stays red, and no theme makes the window grow --------------------------------------------------------------
ctx.set("theme", "night")
pump(0.5)
assert (win.width(), win.height()) == (853, 533)
drawn = tp.map.grab().toImage()
spot = tp.map.xy(*east(-3000.0, 2500.0))
box_px = [QColor(drawn.pixel(int((spot.x() + dx) * ratio), int((spot.y() + dy) * ratio)))
          for dx in range(-6, 7, 3) for dy in range(-6, 7, 3)]
assert all(q.red() > 40 and q.green() < 0.45 * q.red() and q.blue() < 0.45 * q.red() for q in box_px), \
    [q.name() for q in box_px]
shot("terrain_night_coverage.png")
tp.profile_btn.click()
pump(0.3)
assert tp.view == "profile" and tp.graph.isVisible() and tp.map.cover is None and tp.sight is not None
shot("terrain_night_profile.png")
for name in theme.THEMES:
    ctx.set("theme", name)
    pump(0.15)
    assert (win.width(), win.height()) == (853, 533), name
ctx.set("theme", "tactical")
pump(0.3)
all_inside("profile again")

# ---- leaving and coming back keeps it; DELETE IT ALL forgets the ground -----------------------------------------------------------
win.show_page("LOG")
pump(0.3)
assert not tp.timer.isActive()
win.show_page("TERRAIN")
pump(0.3)
assert tp.timer.isActive() and tp.sight is not None and tp.b is not None


def delete_all(dlg):
    assert f"HELD NOW: {len(names) - 1} squares of terrain held" in dlg.held.text() and "MB" in dlg.held.text()
    assert [dlg.round.itemData(i) for i in range(dlg.round.count())] == ["me", "b"]
    answer(False)
    dlg.del_btn.click()
    assert len(tp.terrain.held()) == len(names) - 1      # asked first
    answer(True)
    dlg.del_btn.click()
    pump(0.2)
    assert tp.terrain.held() == [] and "No terrain is held" in dlg.held.text() and not dlg.del_btn.isEnabled()
    assert dlg.get_btn.isEnabled()
    dlg.close_btn.click()


in_dialog(TerrainDialog, delete_all)
tp.get_btn.click()
pump(0.3)
assert tp.terrain.held() == [] and not [f for f in os.listdir(os.path.join(home, "terrain")) if f.endswith(".gz")]
assert tp.sight.state == "unknown" and "No terrain is held on this computer yet" in tp.text.text()
tp.cover_btn.click()
until(lambda: tp.cover is not None and not tp._cover_busy and tp.cover.ground_m is None, 20, "coverage with nothing held")
assert "no terrain is held where A stands" in tp.text.text() and tp.map.cover is not None
assert (win.width(), win.height()) == (853, 533)
shot("terrain_deleted.png")
assert len(asked) == 1 + 3 + (len(names) - 2)        # one try with no internet, three squares, then the rest: no more

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
