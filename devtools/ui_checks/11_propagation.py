"""PROP page in the real UI: solar numbers (stand-in server, by hand, and NOAA for real), map, forecast grid."""
import tempfile
import os, sys, time, traceback, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_prop_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import prop, timesync
from hertzmes.config import Settings
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

WWV = """:Product: Geophysical Alert Message wwv.txt
:Issued: 2026 Nov 21 1810 UTC
# Prepared by the US Dept. of Commerce, NOAA, Space Weather Prediction Center
#
#          Geophysical Alert Message
#
Solar-terrestrial indices for 20 November follow.
Solar flux 153 and estimated planetary A-index 22.
The estimated planetary K-index at 1800 UTC on 21 November was 4.33.

Space weather for the past 24 hours has been minor.
"""
served = {"body": WWV, "status": 200, "hits": 0}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        served["hits"] += 1
        served["agent"] = self.headers.get("User-Agent", "")
        body = served["body"].encode()
        self.send_response(served["status"])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d/text/wwv.txt" % server.server_port

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)             # no surprise internet traffic during the scripted part
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


def pump(sec=0.3):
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


def fill_dialog(values, button_text):
    def act():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
        for key, text in values.items():
            dlg.edits[key].setText(text)
        QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text() == button_text), Qt.LeftButton)
    QTimer.singleShot(300, act)


pp = win.stack.widget(win.page_index["PROP"])
win.show_page("PROP")
pump(0.4)

# ---- nothing set yet: the page says what it needs ---------------------------------------------------
assert "SFI ?" in pp.indices.text() and "assumes a solar flux of 100" in pp.indices_note.text()
assert "SETUP > STATION" in pp.path_info.text() and not pp.hours
win.grab().save(os.path.join(out, "prop_empty.png"))

# touch targets
m = int(ctx.settings.get("edge_margin"))
for w in pp.findChildren(QPushButton) + pp.findChildren(QComboBox) + pp.findChildren(QLineEdit):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44, (w, w.height())
    assert tl.x() >= m and tl.y() >= m and tl.x() + w.width() <= win.width() - m \
        and tl.y() + w.height() <= win.height() - m, (w, tl, w.size())
gb = pp.grid.mapTo(win, QPoint(0, 0))
assert gb.y() + pp.grid.height() + pp.legend.height() <= win.height() - m + 8

# ---- station and target -----------------------------------------------------------------------------
ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
pump(0.2)
assert "tap the map" in pp.path_info.text()
pp.target.setText("jo62")
pp.target.editingFinished.emit()
pump(0.2)
assert pp.target.text() == "JO62" and ctx.settings.get("prop_target") == "JO62"
assert len(pp.hours) == 24 and pp.path is not None and 6200 < pp.path.km < 6500
assert "km" in pp.path_info.text() and "Beam 04" in pp.path_info.text() and "sun up" in pp.path_info.text()
assert "MUF" in pp.now_info.text()
print(pp.path_info.text().replace("\n", " | "), flush=True)
print(pp.now_info.text().replace("\n", " | "), flush=True)
assumed = [h.muf for h in pp.hours]

# a bad locator is refused and the old path stays
pp.target.setText("ZZ99")
pp.target.editingFinished.emit()
assert "not used" in pp.path_info.text() and ctx.settings.get("prop_target") == "JO62"
pp.target.setText("JO62")
pp.target.editingFinished.emit()

# ---- solar numbers from the (stand-in) NOAA file ------------------------------------------------------
pp.fetch(quiet=False, url=URL)
assert not pp.update_btn.isEnabled()
until(lambda: ctx.settings.get("prop_sfi") == 153, 5, "fetch")
pump(0.2)
assert served["hits"] == 1 and served["agent"].startswith("Hertzmes/") and "@" not in served["agent"]
assert pp.update_btn.isEnabled()
assert "SFI 153" in pp.indices.text() and "A 22" in pp.indices.text() and "K 4.33" in pp.indices.text()
assert "SSN 106" in pp.indices.text(), pp.indices.text()
assert "NOAA" in pp.indices_note.text() and "active" in pp.indices_note.text()
assert all(a > b for a, b in zip([h.muf for h in pp.hours], assumed))          # higher flux, higher MUF
assert Settings().get("prop_sfi") == 153 and Settings().get("prop_source") == "noaa"      # kept for next start

# a failed download leaves the numbers alone and says so
served["status"], served["body"] = 503, "busy"
notes.clear()
pp.fetch(quiet=False, url=URL)
until(lambda: any(l == "error" for l, _ in notes), 5, "error note")
assert ctx.settings.get("prop_sfi") == 153 and pp.update_btn.isEnabled()
served["status"], served["body"] = 200, "<html>maintenance</html>"
notes.clear()
pp.fetch(quiet=True, url=URL)                    # a quiet refresh never nags
until(lambda: pp.update_btn.isEnabled() and not pp._busy, 5, "quiet fetch")
pump(0.2)
assert not notes and ctx.settings.get("prop_sfi") == 153

# ---- by hand -----------------------------------------------------------------------------------------
fill_dialog({"sfi": "abc"}, "SAVE")
QTest.mouseClick(next(b for b in pp.findChildren(QPushButton) if b.text() == "SET BY HAND"), Qt.LeftButton)
assert ctx.settings.get("prop_sfi") == 153 and any("Not saved" in t for _, t in notes)
fill_dialog({"sfi": "72", "a": "5", "k": "1"}, "SAVE")
QTest.mouseClick(next(b for b in pp.findChildren(QPushButton) if b.text() == "SET BY HAND"), Qt.LeftButton)
pump(0.2)
assert ctx.settings.get("prop_sfi") == 72 and ctx.settings.get("prop_source") == "manual"
assert "SFI 72" in pp.indices.text() and "entered by hand" in pp.indices_note.text() and "quiet" in pp.indices_note.text()
low = [h.muf for h in pp.hours]
assert max(low) < max(assumed)

# ---- power changes the grid, not the MUF ----------------------------------------------------------------
def count(grade):
    return sum(pp.grid.cell_grade(b, h) == grade for b in range(len(prop.HF_BANDS)) for h in range(24))

pp.power.select_data(1500)
pp.power.activated.emit(pp.power.currentIndex())
big = (count("good"), count("closed"))
pp.power.select_data(5)
pp.power.activated.emit(pp.power.currentIndex())
small = (count("good"), count("closed"))
print("cells good/closed at 1500 W %s, at 5 W %s" % (big, small), flush=True)
assert big[0] > small[0] and ctx.settings.get("prop_power") == 5
assert [h.muf for h in pp.hours] == low
pp.power.select_data(100)
pp.power.activated.emit(pp.power.currentIndex())

# ---- tap the map: Japan ------------------------------------------------------------------------------------
frame = pp.map._frame()
spot = pp.map._xy(35.5, 139.5)
# at the tablet's size one pixel of this map is more than half a degree: tap the nearest pixel, not the one above
QTest.mouseClick(pp.map, Qt.LeftButton, pos=QPoint(round(spot.x()), round(spot.y())))
pump(0.2)
assert pp.target.text() == "PM95", pp.target.text()
assert 10500 < pp.path.km < 11200 and len(pp.hours) == 24

# ---- stations heard show up ----------------------------------------------------------------------------------
now = timesync.now()
ctx.heard.add("JA1XYZ", "PM95", -15, 14_074_000, "FT8", now - 60)
ctx.heard.add("K1ABC", "FN42", -3, 14_074_000, "FT8", now - 30)
ctx.heard.add("G4AAA", "IO91", -11, 7_074_000, "JS8", now - 4000)       # over an hour ago
pp._tick()
assert len(pp.map.spots) == 2 and "2 on 20m" in pp.heard_info.text() and "JA1XYZ" in pp.heard_info.text()
pump(0.2)
win.grab().save(os.path.join(out, "prop_japan.png"))

# ---- the long way round ----------------------------------------------------------------------------------------
short_km, short_text, short_cells = pp.path.km, pp.path_info.text(), (count("good"), count("closed"))
short_beam = int(short_text.split("Beam ")[1][:3])
QTest.mouseClick(pp.long_btn, Qt.LeftButton)
pump(0.2)
assert pp.long_btn.isChecked() and Settings().get("prop_long") is True
assert pp.path.long and pp.path.km == 2 * 3.141592653589793 * prop.R_EARTH - short_km and len(pp.hours) == 24
text = pp.path_info.text()
print(text.replace("\n", " | "), flush=True)
assert text.startswith("LONG PATH 2") and f"short path {short_beam:03d}" in text
assert f"Beam {(short_beam + 180) % 360:03d}" in text and "sun up" in text
assert pp.map.long_path and (count("good"), count("closed")) != short_cells
win.grab().save(os.path.join(out, "prop_japan_long.png"))
QTest.mouseClick(pp.long_btn, Qt.LeftButton)
pump(0.2)
assert not pp.path.long and pp.path_info.text() == short_text and Settings().get("prop_long") is False
pp.target.setText("JO62")
pp.target.editingFinished.emit()
ctx.set("theme", "day")
pump(0.3)
win.grab().save(os.path.join(out, "prop_day_theme.png"))
ctx.set("theme", "tactical")

# ---- decoded FT8 traffic feeds the map by itself ----------------------------------------------------------------
ctx.heard.spots.clear()
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
win.show_page("DIGI")
win.digi_page.set_mode("FT8")                 # (a tap on the mode already showing opens the tuning window)
until(lambda: len(ctx.heard.spots) >= 1, 50, "an FT8 station with a locator")
print("heard:", [(s.call, s.grid, s.mode) for s in ctx.heard.spots.values()], flush=True)
win.show_page("PROP")
pump(0.3)
assert len(pp.map.spots) >= 1

# ---- and the real thing, once (carries on if there is no internet) ----------------------------------------------
notes.clear()
QTest.mouseClick(pp.update_btn, Qt.LeftButton)
until(lambda: pp.update_btn.isEnabled() and not pp._busy, 20, "NOAA answer")
pump(0.3)
print("NOAA:", pp.indices.text(), "|", pp.indices_note.text(), "|", notes, flush=True)
if ctx.settings.get("prop_source") == "noaa":
    assert 60 <= ctx.settings.get("prop_sfi") <= 400
win.grab().save(os.path.join(out, "prop_live.png"))

server.shutdown()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
