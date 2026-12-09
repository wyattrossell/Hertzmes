"""Streets on the offline map: the STREETS window on the MAP page (counties round the operator, a whole
state, the notice before anything is fetched, progress, CANCEL, no internet, what is held, DELETE), and
the map itself zoomed in past its old closest view until a town's streets and their names are drawn, by
day, dark and in the night theme. The internet is a stand-in that hands out MADE-UP counties (a grid of
tree streets and numbered avenues, a freeway, a highway that is also Main St): nothing leaves this computer."""
import tempfile
import os, sys, threading, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_streets_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook
threading.excepthook = lambda args: _hook(args.exc_type, args.exc_value, args.exc_traceback)

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import basemap, streets, winsound
from hertzmes.rig import cm108
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.streetmap import NAME_APART, PALETTES
from hertzmes.ui.streets_ui import StreetsDialog
from tests.test_streets import FRANKLIN, ORDINALS, TREES, made_up_county, middle

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()

# ---- the stand-in for the Census Bureau's server, in place BEFORE anything could ask ----------------------------------
asked = []
net = {"up": True, "slow": 0.0}


def fake_fetch(fips):
    asked.append(fips)
    if not net["up"]:
        raise streets.Offline("The Census Bureau's server could not be reached: is this computer on the internet?")
    if net["slow"]:
        time.sleep(net["slow"])
    return made_up_county(fips)


def never(*_a, **_k):
    raise AssertionError("the check reached for the real internet")


streets.fetch = fake_fetch
streets._fetch = never

TOWN = middle(FRANKLIN)                              # where the made-up town of Franklin County, Kentucky is
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t[:140], flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("aprs_spot", [TOWN[0] + 0.01, TOWN[1] + 0.01])     # the operator's place, as tapped with MY SPOT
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


def inside(w, what, of=None, least=44):
    of = of or win
    tl = w.mapTo(of, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()}x{w.height()}"
    edge = m if of is win else 0
    assert tl.x() >= edge and tl.y() >= edge and tl.x() + w.width() <= of.width() - edge \
        and tl.y() + w.height() <= of.height() - edge, f"{what} at {tl.x()},{tl.y()} size {w.size()} in {of.size()}"


def same_size():
    assert (win.width(), win.height()) == (853, 533), win.size()


def answer(yes, seen, after=350):
    """Answer the next yes-or-no notice (it blocks until answered), keeping what it said and its size."""
    def run():
        box = next(w for w in app.topLevelWidgets() if type(w) is QDialog and w.isVisible())
        seen.append((" ".join(lb.text() for lb in box.findChildren(QLabel)), box.width(), box.height()))
        for b in box.findChildren(QPushButton):
            assert b.height() >= 44, b.text()
        box.grab().save(os.path.join(out, "streets_notice_%d.png" % len(seen)))
        box.accept() if yes else box.reject()
    QTimer.singleShot(after, run)


def picture(sm):
    """The map's own picture (without what the page draws over it), and how many of its dots a pixel is."""
    pump(0.25)
    assert sm._pix is not None and sm._pix_key == sm._key()
    return sm._pix.toImage(), sm._pix.devicePixelRatio()


def colours(sm, step=2):
    img, _ = picture(sm)
    return {img.pixelColor(x, y).name() for x in range(1, img.width() - 1, step) for y in range(1, img.height() - 1, step)}


def differ(a, b, step=3):
    """The share of the pixels looked at that differ between two pictures of the same size."""
    assert a.size() == b.size()
    pts = [(x, y) for x in range(0, a.width(), step) for y in range(0, a.height(), step)]
    return sum(1 for x, y in pts if a.pixel(x, y) != b.pixel(x, y)) / len(pts)


def near_colours(sm, x, y, reach=14):
    img, dpr = picture(sm)
    cx, cy = int(x * dpr), int(y * dpr)
    r = int(reach * dpr)
    return {img.pixelColor(px, py).name() for px in range(max(0, cx - r), min(img.width(), cx + r))
            for py in range(max(0, cy - r), min(img.height(), cy + r))}


def names(sm):
    return [n for n, *_ in sm.street_labels]


# ---- the MAP page: the way in, and the map with no streets held ---------------------------------------------------------
win.show_page("MAP")
pump(0.5)
mp = win.map_page
sm = mp.map
same_size()
assert mp.streets_btn.text() == "STREETS"
inside(mp.streets_btn, "STREETS")
for b in mp.findChildren(QPushButton):               # and it pushed nothing else off the screen
    inside(b, b.text())
assert sm.height() >= 380 and sm.width() >= 420
day, dark, night = PALETTES["day"], PALETTES["dark"], PALETTES["night"]

assert streets.store().held() == [] and not os.path.exists(os.path.join(home, "streets"))
sm.view(*TOWN, 12)
far_before, _ = picture(sm)
sm.view(*TOWN, 13)
plus = next(b for b in mp.findChildren(QPushButton) if b.text() == "+")
minus = next(b for b in mp.findChildren(QPushButton) if b.text() == "-")
for want in (14, 15, 16, 16):                        # the + button goes three steps further than it used to
    plus.click()
    assert sm.zoom == want, sm.zoom
assert basemap.MAX_ZOOM == 16
minus.click()
minus.click()
assert sm.zoom == 14
QTest.mouseDClick(sm, Qt.LeftButton, pos=sm.rect().center())      # a double tap zooms in there too
assert sm.zoom == 15
sm.view(*TOWN, 15)
close_before, _ = picture(sm)
assert sm.streets_drawn == 0 and sm.street_labels == [] and sm.no_streets
assert day["land"] in colours(sm)
win.grab().save(os.path.join(out, "streets_none.png"))
print("no streets held: zoom 15 drawn in %.0f ms" % sm.last_render_ms, flush=True)
assert asked == [], "something was fetched without being asked for"

# ---- the STREETS window -----------------------------------------------------------------------------------------------
ROUND = streets.counties_near(TOWN[0] + 0.01, TOWN[1] + 0.01, 25)
assert 4 <= len(ROUND) <= 20 and ROUND[0].fips == FRANKLIN
seen = []
done = {}


def window(dlg):
    store = streets.store()
    assert dlg.width() <= win.width() and dlg.height() <= win.height(), dlg.size()
    for b in dlg.near_btns + [dlg.state_btn, dlg.close_btn]:
        inside(b, b.text(), dlg)
    assert [b.text() for b in dlg.near_btns] == ["25 KM", "50 KM", "100 KM"] and all(b.isEnabled() for b in dlg.near_btns)
    assert dlg.state.height() >= 44 and dlg.state.currentData() == "KY" and dlg.state.currentText() == "Kentucky"
    assert "the spot you tapped on the map" in dlg.where.text() and f"{abs(TOWN[1] + 0.01):.2f}W" in dlg.where.text()
    assert dlg.list.item(0).text() == "No streets yet." and not dlg.del_btn.isEnabled() and not dlg.cancel_btn.isVisible()
    assert "Nothing is fetched until you choose" in dlg.status.text() and "Census Bureau" in dlg.status.text()
    dlg.grab().save(os.path.join(out, "streets_window_empty.png"))

    # the counties round me: told how many and how much first, and saying no fetches nothing
    answer(False, seen)
    dlg.near_btns[0].click()
    pump(0.2)
    said = seen[-1][0]
    print("NOTICE:", said.replace("\n", " "), flush=True)
    assert f"Fetch the streets of {len(ROUND)} counties within 25 km of you?" in said
    assert "MB to fetch over the internet" in said and "MB kept on this computer" in said
    assert "Nothing about you or this station is sent" in said and "those are the ones round you" in said
    assert seen[-1][1] <= win.width() and seen[-1][2] <= win.height()
    assert asked == [] and store.held() == [] and not dlg._busy

    answer(True, seen)
    dlg.near_btns[0].click()
    until(lambda: not dlg._busy and len(store.held()) == len(ROUND), 60, "the counties round the operator were fetched")
    pump(0.2)
    assert sorted(asked) == sorted(c.fips for c in ROUND) and dlg.changed
    assert f"Fetched {len(ROUND)} counties." in dlg.status.text() and "Zoom in on the map" in dlg.status.text()
    assert not dlg.bar.isVisible() and not dlg.cancel_btn.isVisible()
    rows = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    print(rows[:3], dlg.held_cap.text(), flush=True)
    ky = sum(1 for c in ROUND if c.state == "KY")
    assert rows[0].startswith(f"Kentucky: {ky} counties, ") and rows[0].endswith("MB")
    assert any(r.strip().startswith("Franklin County, ") for r in rows) and len(rows) == len(ROUND) + len({c.state for c in ROUND})
    assert dlg.held_cap.text().startswith("HELD ON THIS COMPUTER: ")
    dlg.grab().save(os.path.join(out, "streets_window_held.png"))

    # asked again: all held already, nothing fetched
    n = len(asked)
    dlg.near_btns[0].click()
    assert "are held already" in dlg.status.text() and len(asked) == n and len(seen) == 2

    # no internet: a plain message, nothing changed
    net["up"] = False
    dlg.state.select_data("OH")
    answer(True, seen)
    dlg.state_btn.click()
    until(lambda: not dlg._busy, 20, "the fetch gave up")
    pump(0.2)
    assert "Fetch the streets of 88 counties of Ohio?" in seen[-1][0] and "those are the ones round you" not in seen[-1][0]
    print("OFFLINE:", dlg.status.text(), flush=True)
    assert "could not be reached: is this computer on the internet?" in dlg.status.text()
    assert "Nothing was changed." in dlg.status.text() and len(asked) == n + 1          # one try, not eighty-eight
    assert len(store.held()) == len(ROUND)
    dlg.grab().save(os.path.join(out, "streets_window_offline.png"))
    net["up"] = True

    # a whole state, slowly, and CANCEL part of the way through: what came is kept
    net["slow"] = 0.25
    dlg.state.select_data("IN")
    answer(True, seen)
    dlg.state_btn.click()
    until(lambda: dlg._busy and dlg.bar.isVisible() and dlg.bar.value() >= 2, 30, "two counties of Indiana came")
    assert "Fetch the streets of 92 counties of Indiana?" in seen[-1][0]
    assert dlg.status.text().startswith("Fetching ") and " of 92: " in dlg.status.text()
    inside(dlg.cancel_btn, "CANCEL", dlg)
    assert not dlg.state_btn.isEnabled() and not dlg.near_btns[0].isEnabled() and not dlg.del_btn.isEnabled()
    dlg.grab().save(os.path.join(out, "streets_window_busy.png"))
    dlg.cancel_btn.click()
    until(lambda: not dlg._busy, 20, "CANCEL stopped the fetching")
    pump(0.2)
    net["slow"] = 0.0
    indiana = [e for e in store.held() if e["state"] == "IN"]
    print("CANCELLED:", dlg.status.text(), flush=True)
    assert 2 <= len(indiana) < 20 and dlg.status.text().startswith(f"Stopped. {len(indiana)} counties were fetched")
    assert dlg.state_btn.isEnabled() and not dlg.cancel_btn.isVisible() and not dlg.bar.isVisible()

    # DELETE: a whole state, then one county; each asked first
    rows = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    dlg.list.setCurrentRow(next(i for i, r in enumerate(rows) if r.startswith("Indiana: ")))
    assert dlg.del_btn.isEnabled() and dlg.del_btn.text() == "DELETE THE STATE"
    inside(dlg.del_btn, "DELETE", dlg)
    answer(False, seen)
    dlg.del_btn.click()
    assert len([e for e in store.held() if e["state"] == "IN"]) == len(indiana)         # CANCEL in the notice: still there
    answer(True, seen)
    dlg.del_btn.click()
    assert f"all {len(indiana)} counties held of Indiana" in seen[-1][0]
    assert not [e for e in store.held() if e["state"] == "IN"] and "Deleted" in dlg.status.text()
    other = next(c for c in ROUND if c.fips != FRANKLIN)
    rows = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    dlg.list.setCurrentRow(next(i for i, r in enumerate(rows) if r.strip().startswith(other.name + ", ")))
    assert dlg.del_btn.text() == "DELETE THE COUNTY"
    answer(True, seen)
    dlg.del_btn.click()
    assert other.name in seen[-1][0] and not store.has(other.fips) and store.has(FRANKLIN)
    assert not os.path.exists(os.path.join(home, "streets", other.fips + ".npz"))
    assert len(store.held()) == len(ROUND) - 1
    for _text, w, h in seen:
        assert w <= win.width() and h <= win.height()
    done["window"] = True
    QTest.keyClick(dlg, Qt.Key_Escape)               # Esc closes it


QTimer.singleShot(350, lambda: window(next(w for w in app.topLevelWidgets() if isinstance(w, StreetsDialog) and w.isVisible())))
mp.streets_btn.click()                               # blocks until the window is closed
pump(0.3)
assert done.get("window") and not [w for w in app.topLevelWidgets() if isinstance(w, StreetsDialog) and w.isVisible()]
same_size()
assert os.path.exists(os.path.join(home, "streets", "index.json")) and os.path.exists(os.path.join(home, "streets", FRANKLIN + ".npz"))

# ---- the map now: the town's streets, and their names written along them ---------------------------------------------
sm.view(*TOWN, 15)
close_after, dpr = picture(sm)
print("zoom 15 with streets: %.0f ms, %d stretches, names: %s" % (sm.last_render_ms, sm.streets_drawn, sorted(names(sm))), flush=True)
assert sm.streets_drawn >= 20 and not sm.no_streets
assert differ(close_before, close_after) > 0.03, "the picture did not change when the streets came"
found = colours(sm)
assert {day["st"], day["us"], day["text"], day["halo"]} <= found, "streets (white), the US highway and names are drawn"
tree_streets = {f"{t} St" for t in TREES}
avenues = {f"{n} Ave" for n in ORDINALS}
assert len(set(names(sm)) & tree_streets) >= 3 and len(set(names(sm)) & avenues) >= 2, names(sm)
assert {"US Hwy 60", "Main St"} & set(names(sm)), "the highway through town is named"
for name, x, y, angle in sm.street_labels:
    assert 0 <= x <= sm.width() and 0 <= y <= sm.height() and -90.5 <= angle <= 90.5, (name, x, y, angle)   # upright
    there = near_colours(sm, x, y)
    assert day["text"] in there and day["halo"] in there, (name, "is not written where the layout says")
    if name in tree_streets:
        assert abs(abs(angle) - 90) < 2, (name, angle)       # along the street: these run north and south
    if name in avenues:
        assert abs(angle) < 2, (name, angle)                 # and these east and west
for i, a in enumerate(sm.street_labels):             # no name on top of another, none repeated close by
    for b in sm.street_labels[i + 1:]:
        apart = abs(a[1] - b[1]) + abs(a[2] - b[2])
        assert apart >= 12, (a, b)
        assert a[0] != b[0] or apart >= NAME_APART, (a, b)
win.grab().save(os.path.join(out, "streets_town_15.png"))
same_size()

plus.click()                                         # the closest view
img16, _ = picture(sm)
print("zoom 16: %.0f ms, %d stretches, names: %s" % (sm.last_render_ms, sm.streets_drawn, sorted(names(sm))), flush=True)
assert sm.zoom == 16 and sm.streets_drawn >= 8 and len(names(sm)) >= 4
assert sm.last_render_ms < 600, sm.last_render_ms    # about 30 ms on a quiet computer; other checks may be running
win.grab().save(os.path.join(out, "streets_town_16.png"))
sm.view(TOWN[0] - 0.0085, TOWN[1] - 0.0105, 16)      # a road in one long bend: its name bends with it
pump(0.3)
bend = [lb for lb in sm.street_labels if lb[0] == "River Bend Rd"]
assert len(bend) == 1 and 10 < abs(bend[0][3]) < 80, sm.street_labels
win.grab().save(os.path.join(out, "streets_bend_16.png"))

sm.view(*TOWN, 14)                                   # a step out: the grid as fine lines, only the bigger roads named
pump(0.3)
print("zoom 14: %.0f ms, names: %s" % (sm.last_render_ms, sorted(names(sm))), flush=True)
assert sm.streets_drawn >= 20 and names(sm) and not set(names(sm)) & (tree_streets | avenues)
assert set(names(sm)) <= {"US Hwy 60", "Main St", "I-64", "State Hwy 1211", "Old Mill Rd"}
assert day["lane"] in colours(sm, 1) and day["fw"] in colours(sm)
win.grab().save(os.path.join(out, "streets_town_14.png"))
sm.view(*TOWN, 13)
pump(0.3)
assert sm.streets_drawn >= 20 and names(sm) == []
sm.view(*TOWN, 12)                                   # and from there out the map is exactly what it always was
far_after, _ = picture(sm)
assert sm.streets_drawn == 0 and differ(far_before, far_after, 1) == 0.0

# ---- DARK, and the night theme (red only) ---------------------------------------------------------------------------------
sm.view(*TOWN, 15)
mp.dark_btn.click()
pump(0.3)
found = colours(sm)
assert sm.palette_name() == "dark" and {dark["land"], dark["st"], dark["us"], dark["text"]} <= found
assert day["st"] not in found and len(names(sm)) >= 5
win.grab().save(os.path.join(out, "streets_dark.png"))
ctx.set("theme", "night")
pump(0.4)
img, _ = picture(sm)
assert sm.palette_name() == "night" and len(names(sm)) >= 5
assert {night["land"], night["st"], night["text"]} <= colours(sm)
for x in range(0, img.width(), 2):
    for y in range(0, img.height(), 2):
        c = QColor(img.pixel(x, y))
        assert c.green() <= 0x50 and c.blue() <= 0x48 and c.red() >= c.green(), (x, y, c.name())     # nothing but red
win.grab().save(os.path.join(out, "streets_night.png"))
inside(mp.streets_btn, "STREETS at night")
ctx.set("theme", "tactical")
mp.dark_btn.click()
pump(0.3)
assert sm.palette_name() == "day"
same_size()

# ---- the same streets on the other page that uses the map ----------------------------------------------------------------
win.show_page("FOX")
pump(0.4)
fp = win.stack.currentWidget()
fp.map.view(*TOWN, 15)
pump(0.4)
assert fp.map.streets_drawn >= 20 and len(fp.map.street_labels) >= 3, "the FOX page's map has the streets too"
fp.map.step_zoom(1)
assert fp.map.zoom == 16
win.grab().save(os.path.join(out, "streets_fox.png"))
same_size()
win.show_page("MAP")
pump(0.4)

# ---- deleted again: the map goes back to what it was --------------------------------------------------------------------


def wipe(dlg):
    store = streets.store()
    while store.held():
        rows = [dlg.list.item(i).text() for i in range(dlg.list.count())]
        dlg.list.setCurrentRow(next(i for i, r in enumerate(rows) if not r.startswith(" ")))
        answer(True, seen, 200)
        dlg.del_btn.click()
    assert dlg.list.item(0).text() == "No streets yet." and dlg.held_cap.text() == "HELD ON THIS COMPUTER"
    done["wipe"] = True
    dlg.close_btn.click()


QTimer.singleShot(350, lambda: wipe(next(w for w in app.topLevelWidgets() if isinstance(w, StreetsDialog) and w.isVisible())))
mp.streets_btn.click()
pump(0.3)
assert done.get("wipe") and streets.store().held() == []
assert sorted(os.listdir(os.path.join(home, "streets"))) == ["index.json"]
sm.view(*TOWN, 15)
gone, _ = picture(sm)
assert sm.streets_drawn == 0 and sm.street_labels == [] and sm.no_streets and differ(close_before, gone, 1) == 0.0
same_size()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
