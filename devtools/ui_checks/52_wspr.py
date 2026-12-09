"""MORE > WSPR in the real UI, with the simulated radio and a stand-in for the internet spot database
(nothing leaves this computer and nothing is transmitted):

- spots from the stand-in drawn on the map: the picture compared with LINES on and off and across a change
  of the time filter, the band filter, a tap on a station, zoom and drag, the night colours;
- OPTIONS: the two internet switches (off to begin with, WHO HEARS ME behind its notice), what each asks
  for, and that they are asked no more often than allowed;
- RECEIVE: a two-minute slot of sound holding two transmissions, fed through the page's own seams (its
  clock and its sound input) so that nobody waits two minutes, decoded by hertzmes/wspr.py into the list,
  the store and the map; it keeps running on another page;
- the band buttons; BEACON refused off frequency, in the wrong sideband, with a watchdog too short and for
  a callsign WSPR cannot carry; then sent: keyed through the DIGI page so that the tones begin a second
  after the even minute, 110.6 s of them, decoded again here; the slot it was sent in is not decoded.

The transmission is let run for a few seconds and the simulator's play position is then moved to two
seconds before its end (the simulator plays in real time). Set HERTZMES_WSPR_FULL=1 to wait out all 111
seconds instead and see the radio keyed for that long under the real watchdog. About 40 seconds, or three
minutes in full."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_wspr_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)
FULL = bool(os.environ.get("HERTZMES_WSPR_FULL"))

import json
import math
import random
import urllib.parse

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import timesync, winsound, wspr, wsprspots
from hertzmes.geo import grid_to_latlon
from hertzmes.rig import Mode, cm108
from hertzmes.ui import pages_wspr
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_wspr import BandDialog, WsprOptions

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
print("codec:", wspr.__file__, flush=True)

# ---- the stand-in for the spot database: answers in wspr.live's own layout, and keeps what it was asked ----
NOW = timesync.now()
rng = random.Random(52)
PLACES = ["FN42", "FN31", "EM12", "DM79", "CN87", "DM04", "EL96", "EN52", "FM18", "EM73", "IO91", "IO83", "JO62",
          "JO31", "JN48", "JN18", "IN80", "JN61", "KO85", "KP20", "JP50", "IM58", "KM18", "LL39", "MM41", "NK07",
          "OL72", "PM95", "QM05", "PM74", "QF56", "QF22", "RF73", "OC86", "KG33", "JF96", "GG66", "GF05", "FF46",
          "FJ92", "BL11", "BP51", "HP94", "IL18", "LK29", "OJ11", "NH56", "RE78"]
CALLS = ["K1ABC", "W2XYZ", "K5DEF", "N0GHI", "W7JKL", "K6MNO", "W4PQR", "K9STU", "N3VWX", "W4YZA", "G4AAA", "M0BCD",
         "DL1BBB", "DK2EFG", "DJ3HIJ", "F5KLM", "EA1NOP", "I2QRS", "RA3TUV", "OH2WXY", "LA1ZAB", "CT1CDE", "SV1FGH",
         "4X1IJK", "A41LMN", "VU2OPQ", "BD4RST", "JA1UVW", "JH3XYZ", "HL2ABC", "VK2DEF", "VK3GHI", "ZL2JKL", "YB1MNO",
         "ZS6XYZ", "ZS1PQR", "PY2STU", "LU1VWX", "CE3YZA", "HK3BCD", "KH6DEF", "KL7GHI", "TF3JKL", "EA8MNO", "A61PQR",
         "9V1STU", "VQ9VWX", "ZL4YZA"]
STN = dict(zip(CALLS, PLACES))


def row(tx, rx, age_s, band=14, snr=-18, power=37):
    a, b = grid_to_latlon(STN[tx]), grid_to_latlon(STN[rx])
    when = math.floor((NOW - age_s) / 120) * 120
    return {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(when)), "band": band, "rx_sign": rx,
            "rx_lat": round(b[0], 3), "rx_lon": round(b[1], 3), "rx_loc": STN[rx], "tx_sign": tx,
            "tx_lat": round(a[0], 3), "tx_lon": round(a[1], 3), "tx_loc": STN[tx],
            "distance": int(wsprspots.distance_km(*a, *b)), "frequency": 14_097_000 + rng.randint(0, 200),
            "power": power, "snr": snr, "drift": 0}


STN["N0ABC"] = "EM77"
ACTIVITY = [row("JA1UVW", "K6MNO", 300), row("K1ABC", "ZS6XYZ", 420, snr=-24)]      # one over the date line, one a long way
others = [c for c in CALLS if c != "ZS6XYZ"]
while len(ACTIVITY) < 280:
    tx, rx = rng.sample(others, 2)
    ACTIVITY.append(row(tx, rx, rng.uniform(250, 880), snr=rng.randint(-29, 4), power=rng.choice((23, 30, 37))))
HEARS_ME = [row("N0ABC", rx, age, band, snr) for rx, age, band, snr in
            (("G4AAA", 600, 14, -21), ("DL1BBB", 600, 14, -25), ("K6MNO", 2000, 7, -9), ("VK2DEF", 9000, 14, -27))]
EXPECT = len({(r["time"], r["band"], r["tx_sign"], r["rx_sign"]) for r in ACTIVITY + HEARS_ME})     # without repeats
asked = []


def fetch(url, timeout=25.0):
    sql = urllib.parse.unquote(url.split("?query=", 1)[1])
    asked.append(sql)
    assert url.startswith("https://db1.wspr.live/?query=SELECT") and sql.endswith(" FORMAT JSON"), url
    rows = HEARS_ME if "tx_sign = " in sql else ACTIVITY
    return json.dumps({"meta": [], "data": rows, "rows": len(rows)})


wsprspots.fetch_text = fetch                 # before the window exists: nothing here can reach the real database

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
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()}x{w.height()} px"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def in_dialog(kind, body, after=300):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def mouse(w, kind, x, y, held=Qt.LeftButton):
    pos = QPoint(int(x), int(y))
    QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton, held,
                                          Qt.NoModifier))


def tap(w, x, y):
    mouse(w, QEvent.MouseButtonPress, x, y)
    mouse(w, QEvent.MouseButtonRelease, x, y, Qt.NoButton)


def picture(w):
    """What a widget shows, as numbers: rows x columns x (blue, green, red)."""
    img = w.grab().toImage().convertToFormat(w.grab().toImage().Format.Format_RGB32)
    a = np.frombuffer(img.constBits(), dtype=np.uint8).reshape(img.height(), img.bytesPerLine())
    return a[:, :img.width() * 4].reshape(img.height(), img.width(), 4)[:, :, :3].astype(np.int16)


def differ(a, b):
    return int(np.count_nonzero(np.abs(a - b).max(axis=2) > 24))


def size_ok(where):
    assert (win.width(), win.height()) == (853, 533), (where, win.width(), win.height())


# ---- behind MORE, and the page with nothing on it yet ----------------------------------------------------------------
size_ok("at start")
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["WSPR"])
inside(tile, "the WSPR tile")
assert tile.text().startswith("WSPR")
tile.click()
pump(0.5)
wp = win.extra["WSPR"]
assert win.stack.currentWidget() is wp and wp.fetch is fetch
size_ok("WSPR shown")
for w in [w for w in wp.findChildren(QPushButton) + wp.findChildren(QComboBox) if w.window() is win]:
    inside(w, w.text() if isinstance(w, QPushButton) else "a filter box")
assert wp.map.width() >= 440 and wp.map.height() >= 380, (wp.map.width(), wp.map.height())      # most of the page
assert not wp.rx_btn.isChecked() and not wp.beacon_btn.isChecked()               # both off at every start
assert wp.lines_btn.isChecked() and wp.time_box.currentText() == "1 HOUR" and wp.band_box.currentText() == "ALL BANDS"
assert [wp.time_box.itemText(i) for i in range(4)] == ["15 MIN", "1 HOUR", "6 HOURS", "24 HOURS"]
for box in (wp.time_box, wp.band_box):       # the longest entry of each can be read in its box
    from PySide6.QtWidgets import QStyle, QStyleOptionComboBox
    opt = QStyleOptionComboBox()
    box.initStyleOption(opt)
    room = box.style().subControlRect(QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxEditField, box).width()
    longest = max(box.fontMetrics().horizontalAdvance(box.itemText(i)) for i in range(box.count()))
    assert longest <= room, (box.itemText(box.count() - 1), longest, room)
assert "No spots yet" in wp.count.text() and "Clock: COMPUTER CLOCK" in wp.status.text()
assert "right to a second" in wp.status.text() and "RECEIVE and BEACON are off" in wp.status.text()
assert wp.map.home is not None and abs(wp.map.home[0] - 37.5) < 0.01 and wp.map.home_label == "N0ABC"
assert 1400 <= wp.tone_hz <= 1600
bare = picture(wp.map)
win.grab().save(os.path.join(out, "wspr_empty.png"))
pump(2.5)
assert asked == [], asked                    # nothing is asked of the internet until a switch says so

# ---- OPTIONS: the internet switches, each with its notice -----------------------------------------------------------
seen = {}


def top_dialog(kind, body, after=300):
    """Like in_dialog, for a window that opens on top of another: the newest one of that kind."""
    def run():
        dlgs = [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible() and not isinstance(w, kind)]
        body(dlgs[-1])
    QTimer.singleShot(after, run)


def options(dlg):
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    seen["off"] = (dlg.net_btn.text(), dlg.me_btn.text())
    seen["power"], seen["share"] = dlg.power.currentText(), dlg.share.currentText()
    seen["notes"] = dlg.net_note.text() + " / " + dlg.me_note.text()
    for b in (dlg.net_btn, dlg.me_btn, dlg.close_btn, dlg.power, dlg.share):
        assert b.height() >= 44, b
    dlg.grab().save(os.path.join(out, "wspr_options.png"))
    dlg.net_btn.click()                      # sends nothing about the operator: no question before it

    def notice(box, accept):
        seen["notice"] = " ".join(lb.text() for lb in box.findChildren(type(dlg.net_note)))
        seen["notice_fits"] = box.width() <= win.width() and box.height() <= win.height()
        box.accept() if accept else box.reject()

    top_dialog(WsprOptions, lambda box: notice(box, False))
    dlg.me_btn.click()                       # the notice comes up, and is turned down
    seen["after_no"] = (dlg.me_btn.isChecked(), bool(pages_wspr.setting(ctx, "wspr_hears_me")))
    top_dialog(WsprOptions, lambda box: notice(box, True))
    dlg.me_btn.click()                       # and again, accepted
    seen["after_yes"] = (dlg.me_btn.isChecked(), bool(pages_wspr.setting(ctx, "wspr_hears_me")))
    dlg.power.select_data(30)
    dlg.power.select_data(37)
    seen["on"] = (dlg.net_btn.text(), dlg.me_btn.text())
    dlg.accept()


in_dialog(WsprOptions, options)
wp.opt_btn.click()
print(seen, flush=True)
assert seen["fits"] and seen["notice_fits"]
assert seen["off"] == ("BAND ACTIVITY: OFF", "WHO HEARS ME: OFF") and seen["on"] == ("BAND ACTIVITY: ON", "WHO HEARS ME: ON")
assert seen["power"] == "37 dBm = 5 W" and seen["share"] == "1 SLOT IN 5 (20%)"
assert "Nothing about you is sent" in seen["notes"] and "holds your callsign" in seen["notes"]
assert "sends your callsign, N0ABC, to the public spot database wspr.live" in seen["notice"]
assert seen["after_no"] == (False, False) and seen["after_yes"] == (True, True)
assert ctx.settings.get("wspr_net") is True and ctx.settings.get("wspr_dbm") == 37

# ---- the questions: one of each kind, the callsign only in the one that says so, and then no more for a while -------
until(lambda: len(asked) >= 2 and len(wp.spots) == EXPECT, 12, lambda: f"both kinds of spots fetched: {asked}")
assert "band = 14" in asked[0] and "N0ABC" not in asked[0] and "LIMIT 300" in asked[0]
assert "tx_sign = 'N0ABC'" in asked[1] and "subtractHours(now(), 1)" in asked[1]
pump(3.0)
assert len(asked) == 2, asked                # not again for two and a half minutes
assert wp.pace[wsprspots.ACTIVITY].wait() > 120 and wp.pace[wsprspots.HEARS_ME].wait() > 120
assert "Internet" in wp.status.text() and "of you" in wp.status.text(), wp.status.text()
size_ok("spots fetched")

# ---- the map: stations as dots, LINES on and off, the time filter, the band filter ------------------------------------
old = [wsprspots.Spot(math.floor((NOW - 3 * 3600) / 120) * 120, "40 m", 7_040_100, "VK3GHI", "QF22", -37.5, 145.0,
                      "TF3JKL", "HP94", 64.5, -21.0, -26, 37, 16900, 0, wsprspots.ACTIVITY),
       wsprspots.Spot(math.floor((NOW - 20 * 3600) / 120) * 120, "10 m", 28_126_100, "LU1VWX", "GF05", -34.5, -59.0,
                      "OH2WXY", "KP20", 60.5, 25.0, -19, 30, 13000, 0, wsprspots.ACTIVITY)]
wp.spots.add(old, NOW)
wp.refresh(force=True)
pump(0.3)
print("count line:", wp.count.text(), flush=True)
hour = wp.spots.query(timesync.now(), 3600)
assert len(hour) == len(wp.spots) - 3        # all but the two old ones and the one who heard N0ABC hours ago
assert wp.count.text().startswith(f"{len(hour)} spots, 49 stations, newest ") and "min old" in wp.count.text()
assert len(wp.map.tracks) == 49              # the 48 of the stand-in and this station
assert [wp.band_box.itemText(i) for i in range(wp.band_box.count())] == ["ALL BANDS", "40 m", "20 m"]
lines_on = picture(wp.map)
print("overlay drawn in %.1f ms, %d lines" % (wp.map.last_overlay_ms, wp.map.line_count), flush=True)
assert wp.map.line_count > 200 and wp.map.last_overlay_ms < 250
win.grab().save(os.path.join(out, "wspr_lines.png"))
assert differ(lines_on, bare) > 8000         # lines and dots all over the map
wp.lines_btn.click()
pump(0.3)
lines_off = picture(wp.map)
win.grab().save(os.path.join(out, "wspr_dots.png"))
assert ctx.settings.get("wspr_lines") is False and not wp.map.lines_on
dots = differ(lines_off, bare)
assert 300 < dots < differ(lines_on, bare) / 2, (dots, differ(lines_on, bare))        # the dots stay, the lines go
assert differ(lines_on, lines_off) > 5000
wp.lines_btn.click()
pump(0.3)
assert differ(picture(wp.map), lines_on) < 200 and ctx.settings.get("wspr_lines") is True

# the time filter: only the 40 m spot of three hours ago and the old one who heard N0ABC join at 6 HOURS; all at 24
wp.time_box.setCurrentIndex(2)
pump(0.3)
six = picture(wp.map)
assert ctx.settings.get("wspr_time") == 6 * 3600 and wp.count.text().startswith(f"{len(hour) + 2} spots, 49 stations")
assert differ(six, lines_on) > 150           # the long line from Australia to Iceland, and one to N0ABC
wp.time_box.setCurrentIndex(3)
pump(0.3)
assert wp.count.text().startswith(f"{len(hour) + 3} spots") and wp.band_box.count() == 4
assert wp.band_box.itemText(3) == "10 m"
wp.time_box.setCurrentIndex(0)               # 15 MIN: everything fetched is younger than that
pump(0.3)
quarter = wp.spots.query(timesync.now(), 900)
assert wp.count.text().startswith(f"{len(quarter)} spots") and len(quarter) < len(hour)
assert differ(picture(wp.map), six) > 150
# the band filter
wp.time_box.setCurrentIndex(2)
wp.band_box.setCurrentIndex(wp.band_box.findText("40 m"))
pump(0.3)
assert ctx.settings.get("wspr_band_filter") == "40 m" and wp.count.text().startswith("2 spots, 4 stations")
assert sorted(t.key for t in wp.map.tracks) == ["K6MNO", "N0ABC", "TF3JKL", "VK3GHI"] and wp.map.line_count == 2
forty = picture(wp.map)
win.grab().save(os.path.join(out, "wspr_40m.png"))
assert differ(forty, bare) < differ(six, bare) / 4
wp.band_box.setCurrentIndex(0)
wp.time_box.setCurrentIndex(1)
pump(0.3)
assert wp.count.text().startswith(f"{len(hour)} spots")

# a path over the date line is drawn in two pieces, one at each edge of the world
ja = [(poly, tx, rx) for poly, _box, tx, rx in wp.map._lines["20 m"] if (tx, rx) == ("JA1UVW", "K6MNO")]
assert len(ja) == 2 and {round(ja[0][0].last().x(), 6), round(ja[1][0].first().x(), 6)} == {0.0, 1.0}, ja

# ---- a tap on a station ---------------------------------------------------------------------------------------------
assert "Tap a station" in wp.info.text()
zs = wp.stations["ZS6XYZ"]
q = wp.map.xy(zs.lat, zs.lon)
tap(wp.map, q.x() + 2, q.y() - 2)
pump(0.2)
print("tapped:", wp.info.text().replace("\n", " | "), flush=True)
assert wp.map.chosen == "ZS6XYZ" and wp.info.text().startswith("ZS6XYZ  KG33")
km = wsprspots.distance_km(37.5, -85.0, zs.lat, zs.lon)
assert f"{km:,.0f} km" in wp.info.text() and "mi) from here, bearing 1" in wp.info.text()
assert "Hears 1" in wp.info.text() and "farthest" in wp.info.text() and "Last on 20 m" in wp.info.text()
k1 = wp.stations["K1ABC"]
q = wp.map.xy(k1.lat, k1.lon)
tap(wp.map, q.x(), q.y())
assert wp.map.chosen == "K1ABC" and "Heard by" in wp.info.text() and "best " in wp.info.text() and "dB" in wp.info.text()
ctx.nicknames.set("K1ABC", "Bob")
pump(0.2)
assert wp.info.text().startswith("K1ABC (Bob)  FN42"), wp.info.text()
win.grab().save(os.path.join(out, "wspr_station.png"))
me = wp.map.xy(37.5, -85.0)
tap(wp.map, me.x(), me.y())
assert wp.map.chosen == "N0ABC" and "(this station)" in wp.info.text() and "Heard by 3" in wp.info.text()
tap(wp.map, 12, wp.map.height() - 40)        # open sea: nothing is chosen
assert wp.map.chosen == "" and "Tap a station" in wp.info.text()

# ---- zoom (buttons, a double tap) and drag ------------------------------------------------------------------------------
z = wp.map.zoom                              # the lowest step: the whole world, as wide as the map
assert abs(wp.map.scale() - wp.map.width()) < 0.01 and z < 1
left, right = wp.map.xy(0.0, -180.0), wp.map.xy(0.0, 180.0)
assert abs(left.x()) < 0.01 and abs(right.x() - wp.map.width()) < 0.01
wp.zoom_btns[0].click()
assert wp.map.zoom == z                      # there is nothing further out
wp.zoom_btns[1].click()
assert wp.map.zoom == 2
mouse(wp.map, QEvent.MouseButtonDblClick, 100, 100)
assert wp.map.zoom == 3
centre = wp.map.centre
mouse(wp.map, QEvent.MouseButtonPress, 200, 200)
mouse(wp.map, QEvent.MouseMove, 150, 230)
mouse(wp.map, QEvent.MouseButtonRelease, 150, 230, Qt.NoButton)
assert wp.map.centre != centre and wp.map.chosen == ""
pump(0.3)
win.grab().save(os.path.join(out, "wspr_zoomed.png"))
wp.zoom_btns[0].click()
wp.zoom_btns[0].click()
assert wp.map.zoom == z
wp.all_btn.click()                           # every station in view again
pump(0.3)
area = wp.map.rect().adjusted(-2, -2, 2, 2)
assert all(area.contains(wp.map.xy(t.lat, t.lon).toPoint()) for t in wp.map.tracks)
size_ok("map driven")

# ---- the night colours: red only, lines and dots too ---------------------------------------------------------------------
ctx.set("theme", "night")
pump(0.5)
night = picture(wp.map)
win.grab().save(os.path.join(out, "wspr_night.png"))
assert int((night[:, :, 2] - np.maximum(night[:, :, 0], night[:, :, 1])).min()) >= 0      # red leads everywhere
size_ok("night")
ctx.set("theme", "tactical")
pump(0.5)
size_ok("day again")

# ---- RECEIVE: refused without a radio; with one, on, and still on when another page shows -------------------------------
wp.rx_btn.click()
assert not wp.rx_btn.isChecked() and told("Connect the radio on the RIG page first: WSPR is decoded", "error")
wp.beacon_btn.click()
assert not wp.beacon_btn.isChecked() and told("Connect the radio on the RIG page first: the beacon", "error")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
assert "wspr" not in ctx._audio_holders and wp.band_btn.text() == "BAND"
wp.rx_btn.click()
until(lambda: wp.rx_btn.isChecked() and ctx.audio.running and "wspr" in ctx._audio_holders, 5, "the radio's sound runs")
assert told("RECEIVE is on") and told("not on a WSPR frequency in upper sideband")
pump(1.2)
assert "RECEIVE: this slot ends in" in wp.status.text(), wp.status.text()

# the band buttons
def bands(dlg):
    seen["band_fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    seen["bands"] = list(dlg.buttons)
    assert all(b.height() >= 44 and b.width() >= 44 for b in dlg.buttons.values())
    dlg.grab().save(os.path.join(out, "wspr_bands.png"))
    dlg.buttons["20 m"].click()


in_dialog(BandDialog, bands)
wp.band_btn.click()
assert seen["band_fits"] and seen["bands"] == list(wspr.BANDS) and seen["bands"][0] == "160 m", seen
until(lambda: ctx.rig.state.freq == wspr.BANDS["20 m"] and ctx.rig.state.mode == Mode.USB, 5, "tuned to 20 m WSPR")
until(lambda: wp.band_btn.text() == "BAND: 20 m", 3, "the button says the band")
assert told("WSPR, 20 m: 14.0956 MHz USB") and ctx.settings.get("wspr_band") == "20 m"
win.show_page("LOG")
pump(1.5)
assert wp.rx_btn.isChecked() and ctx.audio.running and "wspr" in ctx._audio_holders and wp.beat.isActive()
win.show_page("WSPR")
pump(0.5)
size_ok("back on WSPR")

# ---- a slot of sound with two transmissions in it, through the page's own seams ------------------------------------------
fake = {"t": 0.0, "frozen": True, "mark": 0.0}


def clock():
    return fake["t"] if fake["frozen"] else fake["t"] + (time.monotonic() - fake["mark"])


def freeze(t):
    fake.update(t=float(t), frozen=True)


def run_from(t):
    fake.update(t=float(t), frozen=False, mark=time.monotonic())


def feed(seconds, sound=None, at=0):
    """Hand the page `seconds` of receive sound, the clock moving with it (nobody waits)."""
    n = int(seconds * 12000)
    noise = np.random.default_rng(1).standard_normal(n).astype(np.float32) * 0.05
    if sound is not None:
        noise[at:at + len(sound)] += sound[:n - at]
    for i in range(0, n, 4096):
        block = noise[i:i + 4096]
        fake["t"] += len(block) / 12000
        wp.heard(block)


S = math.floor(timesync.now() / 120) * 120 - 120          # the slot before this one
wp.take_engine = False                       # the sound comes from here, not from the simulated band
wp.clock = clock
freeze(S - 2.0)
wp.recorder.reset()
a = wspr.modulate(wspr.encode("K1ABC", "FN42", 37), 1450.0, 12000, 0.02)
b = wspr.modulate(wspr.encode("G4AAA", "IO91", 30), 1531.0, 12000, 0.008)
slot_sound = np.zeros(114 * 12000, dtype=np.float32)
slot_sound[12000:12000 + len(a)] += a                     # one second after the even minute
slot_sound[15600:15600 + len(b)] += b                     # and one that began 0.3 s late
t0 = time.time()
feed(2.0)                                    # the last two seconds of the slot before
assert wp.list.count() == 0
feed(114.5, slot_sound, 0)
run_from(fake["t"])
until(lambda: wp.list.count() == 3, 90, lambda: f"the slot decoded: {wp.heard_cap.text()!r}")
print("slot fed and decoded in %.1f s: %s" % (time.time() - t0, [wp.list.item(i).text() for i in range(3)]), flush=True)
assert wp.list.item(0).text().split() == ["dB", "DR", "CALL", "GRID", "dBm", "km"]       # what the columns are
rows = [wp.list.item(i).text().split() for i in (1, 2)]
assert rows[0][2:5] == ["K1ABC", "FN42", "37"] and rows[1][2:5] == ["G4AAA", "IO91", "30"], rows
assert -10 <= int(rows[0][0]) <= -5 and -18 <= int(rows[1][0]) <= -12, rows          # the SNR each was sent at
when = time.strftime("%H:%M", time.gmtime(S))
assert wp.heard_cap.text() == f"{when}Z 20 m: 2 HEARD HERE", wp.heard_cap.text()
mine = wp.spots.query(clock(), 900, source=wsprspots.HEARD)
assert [(s.tx, s.rx, s.rx_loc, s.band, s.when) for s in mine] == [("G4AAA", "N0ABC", "EM77", "20 m", S),
                                                                 ("K1ABC", "N0ABC", "EM77", "20 m", S)]
k = next(s for s in mine if s.tx == "K1ABC")
assert abs(k.freq - (wspr.BANDS["20 m"] + 1450)) <= 1 and 1250 < k.km < 1350 and k.dbm == 37      # dial + audio
assert os.path.exists(os.path.join(home, "wspr_spots.json"))
wp.list.itemClicked.emit(wp.list.item(1))    # a tap on a row chooses that station on the map
assert wp.map.chosen == "K1ABC" and "Heard by" in wp.info.text()
assert ("K1ABC", "N0ABC") in [(tx, rx) for polys in wp.map._lines.values() for _p, _b, tx, rx in polys]
pump(0.3)
win.grab().save(os.path.join(out, "wspr_decoded.png"))
size_ok("decoded")

# ---- BEACON: refused, in words, when it must be -------------------------------------------------------------------------
sent = []
digi = win.digi_page
really = digi.transmit


def transmit(samples, lead_ms=250, **k):
    at = clock()
    ok = really(samples, lead_ms=lead_ms, **k)
    sent.append((at, lead_ms, np.array(samples, dtype=np.float32), ok))
    return ok


digi.transmit = transmit
keyed = []
ctx.audio.txChanged.connect(lambda on: keyed.append((clock(), time.monotonic(), bool(on))))


def refused(words):
    n = len(told(words, "error"))
    wp.beacon_btn.click()
    assert not wp.beacon_btn.isChecked() and len(told(words, "error")) == n + 1 and not sent, (words, notes[-1])


ctx.rig.set_freq(14_074_000)
until(lambda: ctx.rig.state.freq == 14_074_000 and wp.band_btn.text() == "BAND", 5, "off the WSPR frequency")
refused("The radio is on 14.0740 MHz USB, not on a WSPR frequency in upper sideband")
wp.tune("20 m")
ctx.rig.set_mode(Mode.LSB)
until(lambda: ctx.rig.state.freq == wspr.BANDS["20 m"] and ctx.rig.state.mode == Mode.LSB, 5, "on frequency, wrong sideband")
refused("MHz LSB, not on a WSPR frequency in upper sideband")
wp.tune("20 m")
until(lambda: ctx.rig.state.mode == Mode.USB, 5, "upper sideband again")
ctx.set("tx_timeout_s", 100)
refused("the transmit watchdog would cut it off after 100")
ctx.set("tx_timeout_s", 180)                 # as it comes: the real watchdog stays in charge below
ctx.set("callsign", "PJ4/N0ABC")
refused("WSPR cannot carry that: PJ4/N0ABC")
ctx.set("callsign", "")
refused("Set your callsign")
ctx.set("callsign", "N0ABC")
ctx.set("grid", "")
refused("Set your grid square")
ctx.set("grid", "EM77")
pump(0.2)

# ---- BEACON sent: keyed so that the tones begin a second after the even minute, for 110.6 s -----------------------------
B = S + 240                                  # an even minute
wp.take_engine = True if FULL else False     # in full, the slot's own sound is recorded as it would be
wp.recorder.reset()
run_from(B - 6.5)
wp.beacon_btn.click()
assert wp.beacon_btn.isChecked() and told("BEACON is on: N0ABC EM77 37 dBm = 5 W goes out at the next even minute on 20 m")
until(lambda: wp._tx_slot == B, 5, "the slot is planned a few seconds before it")
pump(0.3)
assert "BEACON: sends in" in wp.status.text(), wp.status.text()
until(lambda: bool(sent), 10, "the radio is keyed")
at, lead, samples, ok = sent[0]
print("keyed %.3f s after the even minute, tones %.3f s after it" % (at - B, at - B + lead / 1000), flush=True)
assert ok and abs(at + lead / 1000 - (B + 1.0)) < 0.05 and 100 <= lead <= 450, (at - B, lead)
assert abs(len(samples) / 12000 - 110.592) < 0.01                     # 162 symbols
until(lambda: keyed and keyed[0][2] and ctx.rig.state.ptt, 5, "transmitting")
print("the sound began %.3f s after the even minute" % (keyed[0][0] - B), flush=True)
assert abs(keyed[0][0] - (B + 1.0)) < 0.45, keyed[0][0] - B
pump(1.2)
assert "BEACON: SENDING, 1" in wp.status.text(), wp.status.text()
win.grab().save(os.path.join(out, "wspr_sending.png"))
# what went out is this station's message, on this station's tone
back = wspr.decode(np.concatenate([np.zeros(12000, np.float32), samples]) +
                   np.random.default_rng(2).standard_normal(len(samples) + 12000).astype(np.float32) * 0.05)
print("sent:", back, flush=True)
assert len(back) == 1 and (back[0].call, back[0].grid, back[0].dbm) == ("N0ABC", "EM77", 37)
assert abs(back[0].freq_hz - wp.tone_hz) < 1.0 and 1400 <= back[0].freq_hz <= 1600 and abs(back[0].dt) < 0.2
skipped = 0.0
if FULL:
    until(lambda: len(keyed) >= 2 and not ctx.rig.state.ptt, 130, "the transmission ended by itself")
else:
    pump(2.0)
    pos = ctx.audio._sim_pos
    played = time.monotonic() - keyed[0][1]
    assert abs(pos / 12000 - played) < 1.0, (pos / 12000, played)          # the simulator plays it in real time
    assert ctx.rig.state.ptt and ctx.audio.tx_active
    jump = len(samples) - 2 * 12000
    skipped = (jump - ctx.audio._sim_pos) / 12000
    ctx.audio._sim_pos = jump                # (the simulator's own play position: two seconds from the end)
    until(lambda: len(keyed) >= 2 and not ctx.rig.state.ptt, 15, "the transmission ended")
lasted = keyed[1][1] - keyed[0][1] + skipped
print("sound for %.1f s%s" % (lasted, "" if FULL else " (%.1f s of it skipped)" % skipped), flush=True)
assert not keyed[1][2] and abs(lasted - 110.6) < 1.5, lasted
assert len(sent) == 1 and wp.sent == 1 and not told("TX watchdog", "error")
assert wp.beacon_btn.isChecked() and B in wp._tx_slots
assert not wp.schedule.decide(B + 120, 100) and wp.schedule.decide(B + 240, 100)      # never two slots running
# the slot it was sent in is not decoded
if FULL:
    until(lambda: "THIS STATION'S OWN" in wp.heard_cap.text(), 20, lambda: f"own slot passed over: {wp.heard_cap.text()!r}")
else:
    wp.take_engine = False
    wp.recorder.reset()
    freeze(B - 1.0)
    feed(116.0, slot_sound, 12000)           # even with two signals in it
    run_from(fake["t"])
    until(lambda: "THIS STATION'S OWN" in wp.heard_cap.text(), 5, lambda: f"own slot passed over: {wp.heard_cap.text()!r}")
pump(1.0)
assert wp.list.count() == 3 and not wp._decoding and len(wp.spots.query(clock(), 3600, source=wsprspots.HEARD)) == 2
size_ok("beacon sent")

# ---- both off: the sound is let go; what was heard is still there at the next start -----------------------------------
wp.beacon_btn.click()
wp.rx_btn.click()
pump(0.5)
assert not wp.beacon_btn.isChecked() and not wp.rx_btn.isChecked() and "wspr" not in ctx._audio_holders
assert not ctx.rig.state.ptt and "RECEIVE and BEACON are off" in wp.status.text()
again = wsprspots.Store(os.path.join(home, "wspr_spots.json"))
assert again.load(clock()) == len(wp.spots)
assert len(again.query(clock(), 3600, source=wsprspots.HEARD)) == 2
assert len(asked) <= 4, asked                # in all this time: each kind once, or twice if the pace allowed
for w in [w for w in wp.findChildren(QPushButton) + wp.findChildren(QComboBox) if w.window() is win]:
    inside(w, w.text() if isinstance(w, QPushButton) else "a filter box")
size_ok("at the end")
win.grab().save(os.path.join(out, "wspr_end.png"))

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
