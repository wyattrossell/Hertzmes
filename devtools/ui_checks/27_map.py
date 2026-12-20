"""The MAP page: APRS stations (from the PKT panel and from the SDR's decoders), ships and aircraft
on one map, the list nearest first, tapping, the kind switches, LISTEN 1090 (a stand-in for a HackRF on
1090 MHz), and the MORE page's tiles. Also GRID FROM GPS and the Morse switch in SETUP."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_map_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import ais, ax25, timesync, tracks
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.test_decoders import PlaneSource

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.air_make = PlaneSource                           # before anything can start a real hackrf_transfer
ctx.settings.set("sdr_kind", "hackrf")
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("grid", "JO22")                              # the Netherlands, where the reference aircraft are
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


def rows():
    return [mp.list.item(i).text() for i in range(mp.list.count())]


# ---- reached by the APRS button down the side -----------------------------------------------------------------------
assert win.size().toTuple() == (853, 533)
tile = win.nav.button(win.page_index["MAP"])
assert tile in win.rail_buttons and tile.isVisible() and tile.height() >= 44 and tile.text() == "APRS"
win.more_btn.click()
pump(0.3)
last = win.nav.button(win.page_index["SETUP"])
assert last.mapTo(win, QPoint(0, 0)).y() + last.height() <= win.height() - m, "a MORE tile runs off the screen"
tile.click()
pump(0.4)
mp = win.map_page
assert win.stack.currentWidget() is mp and not win.more_btn.isChecked() and tile.isChecked()
assert "Nothing with a position heard yet" in mp.info.text() and rows() == []
for w in mp.findChildren(QPushButton):
    p = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44 and p.x() >= m and p.x() + w.width() <= win.width() - m \
        and p.y() + w.height() <= win.height() - m, (w.text(), p, w.size())

# ---- the map itself: a street map in colour, from the program's own data ---------------------------------------------
from hertzmes import basemap
from hertzmes.ui.streetmap import PALETTES

sm = mp.map
assert basemap.available() and sm.palette_name() == "day" and not mp.dark_btn.isChecked()


def colours():
    """The colours found on the map, sampled every few pixels."""
    img = sm.grab().toImage()
    return {img.pixelColor(x, y).name() for x in range(2, img.width() - 2, 3) for y in range(2, img.height() - 2, 3)}


sm.view(37.13, -84.08, 10)                           # London, Kentucky: the interstate, US 25, a lake, county lines
pump(0.3)
seen = colours()
day = PALETTES["day"]
print("map drawn in %.0f ms; %d colours" % (sm.last_render_ms, len(seen)), flush=True)
assert {day["land"], day["fw"], day["sea"], day["urban"]} <= seen, "land, a freeway, water and a town's area are drawn"
assert sm.last_render_ms < 2500
win.grab().save(os.path.join(out, "map_kentucky.png"))
sm.view(37.13, -84.08, 12)
pump(0.3)
assert day["st"] in colours()                        # close in, the state highways (white) are there as well
win.grab().save(os.path.join(out, "map_kentucky_close.png"))
sm.view(30.0, -40.0, 6)                              # the middle of the Atlantic: nothing but sea
pump(0.2)
assert colours() - {day["sea"]} <= {c for c in colours() if c != day["land"]} and day["land"] not in colours()

plus = next(b for b in mp.findChildren(QPushButton) if b.text() == "+")
minus = next(b for b in mp.findChildren(QPushButton) if b.text() == "-")
sm.view(37.13, -84.08, 9)
plus.click()
assert sm.zoom == 10
minus.click()
minus.click()
assert sm.zoom == 8
sm.view(37.13, -84.08, 99)
assert sm.zoom == basemap.MAX_ZOOM
sm.view(37.13, -84.08, -5)
assert sm.zoom == basemap.MIN_ZOOM
sm.view(37.13, -84.08, 10)
pump(0.2)
before = sm.centre                                   # dragging moves the map with the finger
mid = sm.rect().center()
QTest.mousePress(sm, Qt.LeftButton, pos=mid)
QTest.mouseMove(sm, QPoint(mid.x() - 60, mid.y() + 40))
QTest.mouseMove(sm, QPoint(mid.x() - 120, mid.y() + 80))
QTest.mouseRelease(sm, Qt.LeftButton, pos=QPoint(mid.x() - 120, mid.y() + 80))
pump(0.3)
moved_to = sm.xy(*before)
assert abs(moved_to.x() - (mid.x() - 120)) < 2 and abs(moved_to.y() - (mid.y() + 80)) < 2, moved_to
assert sm.centre[1] > before[1] and sm.centre[0] > before[0] and sm._pix_key == sm._key()

mp.dark_btn.click()                                  # dark colours, kept
pump(0.3)
assert ctx.settings.get("map_style") == "dark" and sm.palette_name() == "dark"
assert PALETTES["dark"]["land"] in colours() and day["land"] not in colours()
win.grab().save(os.path.join(out, "map_dark.png"))
ctx.set("theme", "night")                            # the night theme is red only, whatever the switch says
pump(0.3)
assert sm.palette_name() == "night" and PALETTES["night"]["land"] in colours()
ctx.set("theme", "tactical")
mp.dark_btn.click()
pump(0.3)
assert ctx.settings.get("map_style") == "day" and day["land"] in colours()
home_btn = next(b for b in mp.findChildren(QPushButton) if b.text() == "HOME")
home_btn.click()                                     # this station in the middle, close in
pump(0.2)
spot = sm.xy(*sm.home)
assert sm.zoom >= 10 and abs(spot.x() - sm.width() / 2) < 2 and abs(spot.y() - sm.height() / 2) < 2

# ---- positions from the decoders: an APRS car, an APRS object, a ship -----------------------------------------------
car = ax25.aprs_frame("PA3XYZ-9", ax25.position_info(52.30, 4.80, "/>", "on the A4"), [])
obj = ax25.aprs_frame("PA3XYZ", b";NET      *092345z5210.00N/00430.00E-Net control here", [])   # a 9-character name
assert ax25.parse_aprs(obj).kind == "object" and ax25.parse_aprs(obj).lat is not None
ctx.positionHeard.emit("aprs", ax25.parse_aprs(car))
ctx.positionHeard.emit("aprs", ax25.parse_aprs(obj))
ship = ais.decode_armored("177KQJ5000G?tO`K>RA1wUbN0TKH")            # moored in Seattle: far from here
ctx.positionHeard.emit("ship", ship)
until(lambda: len(rows()) == 3, 3, "three things on the map")
print(rows(), "|", mp.counts.text(), flush=True)
assert rows()[0].startswith("PA3XYZ-9") and rows()[1].startswith("NET") and rows()[2].startswith("477553000")
assert "26km" in rows()[0] and "50km" in rows()[1]                  # nearest first
assert "2 APRS  1 ships  0 planes." in mp.counts.text()
assert [t.kind for t in mp.map.tracks].count(tracks.APRS) == 2

# a packet at 9600 baud, which only this page decodes, comes to the map as well, and into PACKETS HEARD
moved = ax25.aprs_frame("PA3XYZ-9", ax25.position_info(52.31, 4.81, "/>", "on the A4"), [])
mp.heard.emit(moved, True)
pump(0.2)
assert "PA3XYZ-9" in mp.packets[-1] and mp.packets[-1].endswith("(9600)")
until(lambda: len(rows()) == 3, 3, "map refreshed")
car_track = next(t for t in mp.map.tracks if t.key == "aprs:PA3XYZ-9")
assert len(car_track.trail) == 2 and abs(car_track.lat - 52.31) < 0.01

# ---- tapping: the list, and the map itself ---------------------------------------------------------------------------
mp.list.setCurrentRow(0)
pump(0.2)
print(mp.info.text(), flush=True)
assert mp.map.chosen == "aprs:PA3XYZ-9" and "PA3XYZ-9" in mp.info.text() and "km away, bearing" in mp.info.text()
spot = mp.map.xy(car_track.lat, car_track.lon)
mp.map.chosen = ""
QTest.mouseClick(mp.map, Qt.LeftButton, pos=QPoint(int(spot.x()) + 4, int(spot.y()) + 3))
pump(0.2)
assert mp.map.chosen == "aprs:PA3XYZ-9" and mp.list.currentRow() == 0
win.grab().save(os.path.join(out, "map_aprs.png"))

# ---- the kind switches --------------------------------------------------------------------------------------------------
mp.kind_btns[tracks.APRS].click()
pump(0.4)
assert rows() and all(r.startswith("477553000") for r in rows()) and ctx.settings.get("map_kinds") == ["ship", "plane", "balloon"]
mp.kind_btns[tracks.APRS].click()
pump(0.4)
assert len(rows()) == 3

# ---- aircraft: LISTEN 1090 runs the decoder only while the page is open -------------------------------------------------
mp.air_btn.click()
until(lambda: ctx.air.running, 3, "aircraft decoder running")
# of the three stand-in aircraft only 40621D sends a position; the other two send their name and speed
until(lambda: any(t.key == "plane:40621D" for t in mp.map.tracks), 12, "the aircraft on the map")
pump(0.5)
print(rows(), "|", mp.counts.text(), flush=True)
assert "Listening on 1090 MHz." in mp.counts.text()
plane = next(t for t in mp.map.tracks if t.key == "plane:40621D")
assert plane.height == "38,000 ft" and abs(plane.lat - 52.26) < 0.02
mp._fit()
pump(0.2)
from PySide6.QtCore import QRectF
view = QRectF(mp.map.rect())
assert all(view.contains(mp.map.xy(t.lat, t.lon)) for t in mp.map.tracks), "ALL left something out of view"
wide = mp.map.zoom                                   # Seattle and the Netherlands both in view
mp.kind_btns[tracks.SHIP].click()
mp._fit()
pump(0.3)
assert mp.map.zoom >= 8.0 and mp.map.zoom > wide, mp.map.zoom    # only the Dutch things: close in
assert all(view.contains(mp.map.xy(t.lat, t.lon)) for t in mp.map.tracks)
win.grab().save(os.path.join(out, "map_all.png"))
win.show_page("RIG")
until(lambda: not ctx.air.running, 4, "the HackRF was let go on leaving the page")
assert ctx.settings.get("map_air") is True
win.show_page("MAP")
until(lambda: ctx.air.running, 4, "and taken again on coming back")
mp.air_btn.click()
until(lambda: not ctx.air.running, 4, "LISTEN 1090 off")
ctx.settings.set("sdr_kind", "rtl")
notes.clear()
mp.air_btn.click()
pump(0.3)
assert told("Aircraft positions need a HackRF", "error") and not mp.air_btn.isChecked() and not ctx.air.running

# ---- SETUP: the Morse switch and GRID FROM GPS ----------------------------------------------------------------------------
win.show_page("SETUP")
tab = win.setup_page.sdr_tab
win.setup_page.tabs.setCurrentWidget(tab)
pump(0.3)
p = tab.morse.mapTo(win, QPoint(0, 0))
assert tab.morse.height() >= 44 and p.y() + tab.morse.height() <= win.height() - m, "the Morse switch runs off the screen"
assert not ctx.settings.get("decode_morse")
tab.morse.click()
assert ctx.settings.get("decode_morse") is True and ctx.decoders._morse()
tt = win.setup_page.time_tab
win.setup_page.tabs.setCurrentWidget(tt)
pump(0.3)
assert tt.grid_btn.isChecked() and ctx.settings.get("gps_position") is True
fix = timesync.GpsFix(valid=True, lat=37.81, lon=-83.95)
ctx.time._on_gps(0.0, fix)
pump(0.2)
from hertzmes.geo import latlon_to_grid
want = latlon_to_grid(37.81, -83.95)[:4].upper() + latlon_to_grid(37.81, -83.95)[4:6].lower()
assert ctx.settings.get("grid") == want and told(f"Station position from the GPS receiver: {want}")
assert tt.grid_btn.text().upper() == f"GRID FROM GPS {want}".upper()
ctx.time._on_gps(0.0, timesync.GpsFix(valid=True, lat=37.812, lon=-83.951))   # the same square: said once
assert len(told("Station position from the GPS")) == 1
tt.grid_btn.click()
ctx.time._on_gps(0.0, timesync.GpsFix(valid=True, lat=40.0, lon=-75.0))
assert ctx.settings.get("grid") == want and ctx.settings.get("gps_position") is False

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
