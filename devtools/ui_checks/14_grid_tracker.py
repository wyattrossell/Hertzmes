"""GRID page in the real UI: stations heard by this program and by a stand-in WSJT-X, countries for
stations without a locator, alerts, the awards window, a contact logged in WSJT-X, and who-hears-me
from a stand-in PSK Reporter. Nothing here talks to the real WSJT-X port or to the internet."""
import tempfile
import os, sys, time, traceback, socket, struct, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_grid_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import pskreporter, timesync, wsjtx
from hertzmes.config import Settings
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import QsoDialog
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_grid import AwardsDialog, GridOptions

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.settings.set("callsign", "N0ABC")
ctx.settings.set("grid", "FN31pr")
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


def rows():
    return [gp.roster.item(i).text() for i in range(gp.roster.count())]


def said(text):
    return any(text in t for _, t in notes)


def shot(name, widget=None):
    pump(0.15)
    (widget or win).grab().save(os.path.join(out, name + ".png"))


def click(root, text):
    QTest.mouseClick(next(b for b in root.findChildren(QPushButton) if b.text() == text and b.isVisible()), Qt.LeftButton)


seen = {}


def in_dialog(kind, opener, fn):
    """Open a modal window with `opener`, run fn(window) inside it, close it."""
    def act():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        seen[kind.__name__] = (dlg.width(), dlg.height(), [(b.text(), b.height()) for b in dlg.findChildren(QPushButton)])
        assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533 - 2 * m, (dlg.width(), dlg.height())
        assert all(b.height() >= 44 for b in dlg.findChildren(QPushButton))
        assert all(e.height() >= 42 for e in dlg.findChildren(QLineEdit))
        fn(dlg)
        seen["ran"] = True
        click(dlg, "CLOSE")
    seen["ran"] = False
    QTimer.singleShot(300, act)
    opener()
    pump(0.1)
    assert seen["ran"], "the window's script did not finish"


# ---- the page exists, fits, and says what it is waiting for -----------------------------------------
assert "GRID" in win.page_index
win.show_page("GRID")
gp = win.grid_page
pump(0.3)
assert win.stack.currentWidget() is gp
nav = win.rail_buttons                               # six pages and MORE; GRID itself is behind MORE
print("navigation buttons:", [(b.text(), b.height()) for b in nav], "KBD", win.kbd_btn.height(), flush=True)
assert all(b.height() >= 44 for b in nav) and win.kbd_btn.height() >= 44 and win.more_btn.isChecked()
assert win.size().toTuple() == (853, 533), win.size()                           # the tablet's size, for real
for w in gp.findChildren(QPushButton) + gp.findChildren(QComboBox):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44, (w.text() if hasattr(w, "text") else w, w.height())
    assert tl.x() >= m and tl.y() >= m and tl.x() + w.width() <= win.width() - m \
        and tl.y() + w.height() <= win.height() - m, (w, tl, w.size())
for w in (gp.map, gp.roster, gp.detail, gp.counts):
    tl = w.mapTo(win, QPoint(0, 0))
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, (w, tl, w.size())
assert rows() == ["No stations heard yet."] and gp.counts.text() == "0 stn  0 sq  0 new"
assert "The WSJT-X feed is off." in gp.detail.text() and not gp.path_btn.isEnabled()
assert gp.counts.fontMetrics().horizontalAdvance("188 stn  144 sq  120 new") <= gp.counts.width()
shot("grid_empty")

# ---- stations decoded by this program ---------------------------------------------------------------
now = timesync.now()
ctx.heard.add("K1ABC", "FN42", -7, 14_074_000, "FT8", now - 60)
ctx.heard.add("W9XYZ", "EN37", -12, 14_074_000, "FT8", now - 120)
ctx.heard.add("W9XYZ", "-09", -11, 14_074_000, "FT8", now - 45)        # a report: still placed in EN37
ctx.heard.add("JA1XYZ", "PM95", -18, 21_074_000, "FT8", now - 200)
ctx.heard.add("G4AAA", "IO91wm", -14, 7_078_000, "JS8", now - 1800)    # half an hour ago
ctx.heard.add("VK2DEF", "RR73", -20, 14_074_000, "FT8", now - 30)      # never sent a locator: shown on Australia
ctx.heard.add("W1AW", "FN31", -1, 14_074_000, "FT8", now - 20)         # same field as K1ABC, another square
gp.refresh()
print("\n".join("   " + r for r in rows()), flush=True)
assert [r.split()[0] for r in rows()] == ["W1AW", "VK2DEF", "W9XYZ", "K1ABC", "JA1XYZ", "G4AAA"]      # newest first
assert rows()[2].split()[1:4] == ["EN37", "-11", "20m"] and rows()[1].split()[1] == "~VK"
assert gp.counts.text() == "6 stn  5 sq  5 new" and set(gp.map.squares) == {"FN31", "FN42", "EN37", "PM95", "IO91"}
assert set(gp.map.unplaced) == {"~VK"} and -40 < gp.map.unplaced["~VK"][0] < -15 and 120 < gp.map.unplaced["~VK"][1] < 150
assert not notes                                           # alerts are off until asked for
shot("grid_world")

# ---- OPTIONS: the feed, the alerts, the watch list -----------------------------------------------------
ctx.settings.set("wsjtx_addr", "127.0.0.1:0")          # any free port, not the real one


def options_1(dlg):
    assert dlg.feed.isChecked() and not ctx.wsjtx.running           # the setting is on; a check never starts the real feed
    QTest.mouseClick(dlg.feed, Qt.LeftButton)                       # off
    assert not dlg.feed.isChecked() and Settings().get("wsjtx_feed") is False and "feed is off" in dlg.state.text()
    QTest.mouseClick(dlg.feed, Qt.LeftButton)                       # on
    assert dlg.feed.isChecked() and ctx.wsjtx.running and Settings().get("wsjtx_feed") is True
    assert "nothing received yet" in dlg.state.text()
    assert not dlg.a_grid.isChecked() and not dlg.a_dxcc.isChecked() and not dlg.pskr.isChecked() and dlg.wlog.isChecked()
    QTest.mouseClick(dlg.a_grid, Qt.LeftButton)
    QTest.mouseClick(dlg.a_dxcc, Qt.LeftButton)
    assert ctx.alerts.new_grid and ctx.alerts.new_dxcc and Settings().get("grid_alert_dxcc") is True
    dlg.watch.setText("ea3, fn31 ;x")
    dlg.watch.editingFinished.emit()
    assert dlg.watch.text() == "EA3 FN31" and ctx.alerts.watch == ["EA3", "FN31"] and Settings().get("grid_watch") == "EA3 FN31"
    shot("grid_options", dlg)


in_dialog(GridOptions, lambda: QTest.mouseClick(gp.options_btn, Qt.LeftButton), options_1)
print("options window", seen["GridOptions"], flush=True)
assert "nothing received yet" in gp.detail.text()
# W1AW was heard before the watch list existed: the screen marks it now, in the roster and on the map
assert gp.map.marks.get("FN31") == "watch"

# ---- a stand-in WSJT-X on another band ----------------------------------------------------------------
def text(s):
    raw = s.encode()
    return struct.pack(">I", len(raw)) + raw


def packet(kind, body=b""):
    return struct.pack(">III", wsjtx.MAGIC, 2, kind) + text("WSJT-X") + body


udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
send = lambda data: udp.sendto(data, ("127.0.0.1", ctx.wsjtx.port))
send(packet(0, struct.pack(">I", 3) + text("2.7.0") + text("rev")))
send(packet(1, struct.pack(">Q", 28_074_000) + text("FT8") + text("") + text("") + text("FT8") + struct.pack(">BB", 0, 0)))


def wsjtx_decode(message, snr):
    send(packet(2, struct.pack(">BIidI", 1, 43_215_000, snr, 0.2, 1500) + text("~") + text(message) + struct.pack(">BB", 0, 0)))


wsjtx_decode("CQ ZL1AAA RF72", -16)
wsjtx_decode("N0ABC EA3BBB JN11", -5)
wsjtx_decode("K1ABC LU5CCC -13", -19)                  # no locator, never heard before
wsjtx_decode("TNX FOR QSO 73", -3)                     # free text: nobody to place
until(lambda: len(ctx.heard.recent(timesync.now(), located=False)) == 9, 5, "three stations from WSJT-X")
gp.refresh()
assert sorted(r.split()[0] for r in rows()[:3]) == ["EA3BBB", "LU5CCC", "ZL1AAA"]
assert any(r.split()[:2] == ["ZL1AAA", "RF72"] and "10m" in r for r in rows())
assert any(r.split()[:2] == ["LU5CCC", "~LU"] for r in rows()) and set(gp.map.unplaced) == {"~VK", "~LU"}
assert gp.counts.text() == "9 stn  7 sq  7 new"
assert "WSJT-X 2.7.0: FT8 on 28.074 MHz, 3 station reports received." in gp.detail.text(), gp.detail.text()

# the alerts asked for arrive together as one message, wherever the operator is
until(lambda: any(l == "info" and "NEW" in t for l, t in notes), 4, "alert banner")
banner = next(t for l, t in notes if "NEW" in t)
assert "NEW COUNTRY New Zealand: ZL1AAA on 10m (-16)" in banner or "NEW GRID RF72: ZL1AAA on 10m (-16)" in banner
assert "WATCHED: EA3BBB on 10m in JN11 (-05)" in banner or "more)" in banner
assert len([1 for l, t in notes if "NEW" in t or "WATCHED" in t]) == 1          # one banner, not eight
notes.clear()
wsjtx_decode("CQ ZL1AAA RF72", -15)                    # heard again a moment later: nothing is said twice
pump(2.2)
assert not notes

# ---- tap a station: where it is, how far ---------------------------------------------------------------
def tap_row(call):
    i = next(i for i in range(gp.roster.count()) if gp.roster.item(i).text().startswith(call))
    gp.roster.scrollToItem(gp.roster.item(i))
    pump(0.05)
    QTest.mouseClick(gp.roster.viewport(), Qt.LeftButton, pos=gp.roster.visualItemRect(gp.roster.item(i)).center())
    pump(0.1)


tap_row("ZL1AAA")
print(gp.detail.text().replace("\n", " | "), flush=True)
d = gp.detail.text()
assert "ZL1AAA  RF72  New Zealand  10m FT8  -15 dB" in d and "via WSJT-X" in d
assert "NEW COUNTRY" in d and "NEW GRID" in d and " km at " in d and "CQ zone 32" in d
assert gp.map.selected == "RF72" and gp.path_btn.isEnabled()
assert gp.map.centre == (0.0, 0.0)                         # the whole world is in view: nothing to move
gp.map.set_zoom(4.0)
tap_row("ZL1AAA")
assert gp.map.centre[1] > 100 and gp.map.centre[0] < -20   # zoomed in, it comes round to New Zealand
gp.map.show_world()
tap_row("LU5CCC")                                          # no locator: shown on its country, distance approximate
print(gp.detail.text().replace("\n", " | "), flush=True)
d = gp.detail.text()
assert "LU5CCC  no locator  Argentina" in d and "about " in d and " km at " in d and "NEW COUNTRY" in d
assert not gp.path_btn.isEnabled() and gp.map.selected == "~LU"
tap_row("K1ABC")
assert "NEW GRID" in gp.detail.text() and "via" not in gp.detail.text() and "United States" in gp.detail.text()
tap_row("EA3BBB")
assert "WATCHED (EA3)" in gp.detail.text()
shot("grid_world_marks")
# a tap on the open diamond over Argentina picks the station there
lat, lon, _ = gp.map.unplaced["~LU"]
QTest.mouseClick(gp.map, Qt.LeftButton, pos=gp.map.xy(lat, lon).toPoint())
pump(0.1)
assert gp.map.selected == "~LU" and gp.detail.text().startswith("LU5CCC") and gp.roster.currentItem().text().startswith("LU5CCC")

# ---- a contact saved in WSJT-X is offered for this log: nothing is logged silently ---------------------------
def qdatetime(unix):
    day, ms = divmod(int(unix * 1000), 86_400_000)
    return struct.pack(">qIB", day + 2_440_588, ms, 1)


before = ctx.log.count()
t_on = int(timesync.now()) - 90
send(packet(5, qdatetime(t_on + 60) + text("ZL1AAA") + text("RF72") + struct.pack(">Q", 28_075_300) + text("FT8")
            + text("-16") + text("-09") + text("5") + text("") + text("Kiri") + qdatetime(t_on) + text("") + text("N0ABC")
            + text("FN31") + text("") + text("") + text("")))
until(lambda: any(isinstance(w, QsoDialog) and w.isVisible() for w in app.topLevelWidgets()), 5, "the check-and-save window")
qd = next(w for w in app.topLevelWidgets() if isinstance(w, QsoDialog) and w.isVisible())
assert ctx.log.count() == before                           # shown, not yet stored
assert (qd.call.text(), qd.grid.text(), qd.mhz.text(), qd.sent.text(), qd.rcvd.text(), qd.name.text()) == \
    ("ZL1AAA", "RF72", "28.075300", "-16", "-09", "Kiri")
assert qd.mode.currentData() == "FT8" and qd.width() <= 853 - 2 * m
shot("grid_wsjtx_logged", qd)
click(qd, "SAVE TO LOG")
pump(0.3)
assert ctx.log.count() == before + 1 and said("Logged ZL1AAA.")
gp.refresh()
tap_row("ZL1AAA")
assert "grid worked before" in gp.detail.text() and "NEW" not in gp.detail.text()        # the log knows it now
assert gp.counts.text() == "9 stn  7 sq  6 new" and "RF72" in gp.map.worked
ctx.settings.set("wsjtx_log", False)                       # switched off: WSJT-X's log is left to WSJT-X
send(packet(5, qdatetime(t_on + 60) + text("EA3BBB") + text("JN11") + struct.pack(">Q", 28_075_300) + text("FT8")
            + text("-05") + text("-12")))
pump(0.8)
assert not any(isinstance(w, QsoDialog) and w.isVisible() for w in app.topLevelWidgets()) and ctx.log.count() == before + 1
ctx.settings.set("wsjtx_log", True)

# ---- AWARDS: what the log adds up to -----------------------------------------------------------------------
ctx.log.add("K1ABC", 14_074_000, "FT8", "-07", "-09", "FN42")
ctx.log.add("G4AAA", 7_078_000, "JS8", "", "", "IO91wm")
ctx.logger.changed.emit()


def awards(dlg):
    from PySide6.QtWidgets import QLabel
    labels = [lb.text() for lb in dlg.findChildren(QLabel)]
    table = next(t for t in labels if "GRID SQUARES" in t)
    print(table, flush=True)
    seen["awards"] = (table, " ".join(labels))
    shot("grid_awards", dlg)


in_dialog(AwardsDialog, lambda: QTest.mouseClick(gp.awards_btn, Qt.LeftButton), awards)
table, everything = seen["awards"]
lines = table.splitlines()
assert lines[0].split() == ["ALL", "160", "80", "60", "40", "30", "20", "17", "15", "12", "10", "6"]
assert lines[1].split()[:3] == ["GRID", "SQUARES", "3"] and lines[2].split()[:3] == ["DXCC", "ENTITIES", "3"]
assert lines[5].split()[:3] == ["CONTINENTS", "/6", "3"]
assert "Worked: from 3 logged contacts" in everything and "Continents still to work: AF AS SA" in everything
assert lines[6].split()[:3] == ["US", "STATES", "/50"]
# no LoTW login here and nothing confirmed: one table, and a pointer to where confirmations are set up
assert "CONFIRMED BY LoTW" not in everything and "LOG > ACCOUNTS > LoTW sets that up" in everything
gp.refresh()
assert gp.counts.text() == "9 stn  7 sq  4 new"

# ---- filters ------------------------------------------------------------------------------------------------
gp.band.select_data("20m")
gp.band.activated.emit(gp.band.currentIndex())
assert sorted(r.split()[0] for r in rows()) == ["K1ABC", "VK2DEF", "W1AW", "W9XYZ"]
assert all("20m" in r for r in rows()) and Settings().get("grid_band") == "20m" and set(gp.map.unplaced) == {"~VK"}
gp.band.select_data("")
gp.band.activated.emit(gp.band.currentIndex())
gp.window_box.select_data(900)
gp.window_box.activated.emit(gp.window_box.currentIndex())
assert not any(r.startswith("G4AAA") for r in rows()) and "IO91" not in gp.map.squares      # half an hour old
gp.window_box.select_data(3600)
gp.window_box.activated.emit(gp.window_box.currentIndex())
assert any(r.startswith("G4AAA") for r in rows()) and Settings().get("grid_window") == 3600

# ---- the map: zoom, drag, tap ---------------------------------------------------------------------------------
gp.map.show_world()
assert gp.map.zoom == 1.0
plus = next(b for b in gp.findChildren(QPushButton) if b.text() == "+")
minus = next(b for b in gp.findChildren(QPushButton) if b.text() == "−")
world = next(b for b in gp.findChildren(QPushButton) if b.text() == "WORLD")
for _ in range(3):
    QTest.mouseClick(plus, Qt.LeftButton)
assert gp.map.zoom == 8.0
tap_row("W1AW")
shot("grid_zoomed_northeast")
pos = gp.map.xy(42.5, -71.0).toPoint()                    # the middle of FN42
assert gp.map.rect().contains(pos)
QTest.mouseClick(gp.map, Qt.LeftButton, pos=pos)
pump(0.1)
assert gp.map.selected == "FN42" and gp.detail.text().startswith("K1ABC")
assert gp.roster.currentItem().text().startswith("K1ABC")
QTest.mouseClick(gp.map, Qt.LeftButton, pos=gp.map.xy(36.5, -60.0).toPoint())         # open ocean: nothing there
assert gp.map.selected == "" and not gp.path_btn.isEnabled() and "Tap a station" in gp.detail.text()
before_c = gp.map.centre
start = QPoint(gp.map.width() // 2, gp.map.height() // 2)
QTest.mousePress(gp.map, Qt.LeftButton, pos=start)
QTest.mouseMove(gp.map, start + QPoint(-60, 30))
QTest.mouseRelease(gp.map, Qt.LeftButton, pos=start + QPoint(-60, 30))
pump(0.1)
assert gp.map.centre[1] > before_c[1] and gp.map.centre[0] > before_c[0]   # dragged left and down: looking east and north
assert gp.map.selected == ""                                              # a drag does not choose a square
QTest.mouseClick(minus, Qt.LeftButton)
assert gp.map.zoom == 4.0
for _ in range(6):
    QTest.mouseClick(plus, Qt.LeftButton)
assert gp.map.zoom == 32.0                                                # and no further
QTest.mouseClick(world, Qt.LeftButton)
assert gp.map.zoom == 1.0

# ---- HEARS ME: who reported hearing this station (a stand-in PSK Reporter) ------------------------------------------
served = {"hits": 0, "paths": []}


def reply():
    t = int(timesync.now())
    return f"""<?xml version="1.0"?>
<receptionReports>
  <receptionReport receiverCallsign="G4AAA" receiverLocator="IO91wm" senderCallsign="N0ABC" frequency="14075512"
     flowStartSeconds="{t - 120}" mode="FT8" sNR="-12" />
  <receptionReport receiverCallsign="FONMAN-LKNONA" receiverLocator="EL98" senderCallsign="N0ABC" frequency="14075512"
     flowStartSeconds="{t - 400}" mode="FT8" sNR="-21" />
  <receptionReport receiverCallsign="PY2ZZZ" receiverLocator="" senderCallsign="N0ABC" frequency="21075100"
     flowStartSeconds="{t - 900}" mode="FT8" sNR="-17" />
</receptionReports>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        served["hits"] += 1
        served["paths"].append(self.path)
        body = (reply() if served.get("ok", True) else "busy").encode()
        self.send_response(200 if served.get("ok", True) else 503)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
gp.pskr_url = "http://127.0.0.1:%d/query" % server.server_port
notes.clear()
gp.view.select_data("hears")
gp.view.activated.emit(gp.view.currentIndex())
pump(0.5)
assert rows() == ["Nobody reported yet."] and gp.counts.text() == "0 hear me  0 sq"
assert "PSK Reporter is switched off" in gp.detail.text() and served["hits"] == 0      # nothing is asked until switched on
assert Settings().get("grid_view") == "hears"


def options_2(dlg):
    QTest.mouseClick(dlg.pskr, Qt.LeftButton)
    assert Settings().get("pskr_enabled") is True


in_dialog(GridOptions, lambda: QTest.mouseClick(gp.options_btn, Qt.LeftButton), options_2)
until(lambda: len(rows()) == 3 and not gp._asking, 6, "reports from the stand-in PSK Reporter")
print("\n".join("   " + r for r in rows()), flush=True)
assert served["hits"] == 1 and "senderCallsign=N0ABC" in served["paths"][0] and "appcontact" not in served["paths"][0]
assert [r.split()[0] for r in rows()] == ["G4AAA", "FONMAN-LK", "PY2ZZZ"]
assert rows()[2].split()[1] == "~PY" and gp.counts.text() == "3 hear me  2 sq"
assert "PSK Reporter: 3 reports of N0ABC" in gp.detail.text()
assert not gp.map.marks and not notes                      # no "new" marks and no alerts in this view
tap_row("G4AAA")
assert "via PSK Reporter" in gp.detail.text() and "England" in gp.detail.text() and "NEW" not in gp.detail.text()
shot("grid_hears_me")
for _ in range(3):                                         # the screen refreshes every two seconds;
    gp.refresh()                                           # PSK Reporter is asked once in five minutes
pump(0.5)
assert served["hits"] == 1
served["ok"] = False                                       # the site is busy: said plainly, old reports kept
gp.pacer = pskreporter.Pacer()                             # as if five minutes had gone by
gp.refresh()
until(lambda: "could not be asked" in gp.pskr_state, 6, "failure reported")
assert len(rows()) == 3 and "503" in gp.pskr_state and served["hits"] == 2
gp.refresh()
pump(0.3)
assert served["hits"] == 2 and "could not be asked" in gp.detail.text() or gp.choice      # not asked again straight away
server.shutdown()
gp.view.select_data("heard")
gp.view.activated.emit(gp.view.currentIndex())
assert len(rows()) == 9 and gp.counts.text() == "9 stn  7 sq  4 new"

# ---- other themes -------------------------------------------------------------------------------------------------
tap_row("EA3BBB")
gp.map.set_zoom(4.0, (45.0, 5.0))
ctx.set("theme", "day")
shot("grid_day_europe")
ctx.set("theme", "night")
shot("grid_night")
ctx.set("theme", "tactical")

# ---- PATH: forecast to the station chosen ---------------------------------------------------------------------------
tap_row("JA1XYZ")
QTest.mouseClick(gp.path_btn, Qt.LeftButton)
pump(0.3)
assert win.stack.currentWidget() is win.prop_page and win.prop_page.target.text() == "PM95"
assert win.prop_page.path is not None and 10000 < win.prop_page.path.km < 11500
assert ctx.settings.get("prop_target") == "PM95"
assert len(win.prop_page.map.spots) >= 6                 # the forecast map draws only the stations it can place

# ---- the feed cannot start: said once, switch shown off ---------------------------------------------------------------
win.show_page("GRID")
blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
blocker.bind(("127.0.0.1", 0))


def options_3(dlg):
    QTest.mouseClick(dlg.feed, Qt.LeftButton)              # off
    assert not ctx.wsjtx.running
    ctx.settings.set("wsjtx_addr", "127.0.0.1:%d" % blocker.getsockname()[1])
    notes.clear()
    QTest.mouseClick(dlg.feed, Qt.LeftButton)              # on, but the port is taken
    assert not dlg.feed.isChecked() and not ctx.wsjtx.running and Settings().get("wsjtx_feed") is False
    assert "Another program may already be using that port" in dlg.state.text()


in_dialog(GridOptions, lambda: QTest.mouseClick(gp.options_btn, Qt.LeftButton), options_3)
assert any(l == "error" and "Another program may already be using that port" in t for l, t in notes), notes
blocker.close()
udp.close()

# ---- with secured messaging on the rail is unchanged: SECURE is one more tile behind MORE ---------------------------------
ctx.set_secure_enabled(True)
pump(0.3)
nav = win.rail_buttons
print("with SECURE:", [(b.text(), b.height()) for b in nav], "KBD", win.kbd_btn.height(), flush=True)
assert len(nav) == 7 and all(b.height() >= 44 for b in nav) and win.kbd_btn.height() >= 44
win.more_btn.click()
pump(0.3)
tiles = [win.nav.button(win.page_index[n]) for n in ("PROP", "GRID", "ROTOR", "SECURE", "SETUP")]
assert win.stack.currentIndex() == win.more_index and all(t.isVisible() and t.height() >= 56 for t in tiles)
assert win.nav.checkedButton() is None and win.more_btn.isChecked()
tiles[3].click()
pump(0.3)
assert win.stack.currentIndex() == win.page_index["SECURE"] and win.more_btn.isChecked()
win.rail_buttons[0].click()
pump(0.3)
assert win.stack.currentIndex() == win.page_index["RIG"] and not win.more_btn.isChecked()
last = win.kbd_btn.mapTo(win, QPoint(0, 0))
assert last.y() + win.kbd_btn.height() <= win.height() - m

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
