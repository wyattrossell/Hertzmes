"""SETUP > TIME with the gpsd GPS source: the GPS SOURCE box and the gpsd address fit the small
screen, gpsd is used with no serial port chosen, the fix (with its satellites) is shown, a gpsd that
hangs up means no position, and AUTOMATIC takes a gpsd that answers. Against a pretend gpsd on a
local socket (tests/test_gpsd.py): no real gpsd, no receiver."""
import os, sys, tempfile, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_gpsd_%d" % os.getpid())
os.makedirs(home)
shot = os.path.join(out, "70_gpsd.png")
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication
def _hook(*a):
    print("".join(traceback.format_exception(*a)), flush=True); os._exit(1)
sys.excepthook = _hook
from hertzmes import timesync
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests.test_gpsd import FakeGpsd, tpv
app = QApplication([]); app.setStyle("Fusion")
ctx = Ctx()
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen); win.resize(853, 533); win.show()
def spin(fn, s=5):
    end = time.time() + s
    while time.time() < end:
        app.processEvents()
        if fn(): return True
        time.sleep(0.02)
    return bool(fn())
win.show_page("SETUP")
sp = win.setup_page
tt = sp.time_tab
sp.tabs.setCurrentWidget(tt)
spin(lambda: False, 0.4)
assert (win.width(), win.height()) == (853, 533), (win.width(), win.height())
m = int(ctx.settings.get("edge_margin"))
for w in (tt.source, tt.gpsd, tt.port, tt.baud, tt.grid_btn):
    assert w.isVisible() and w.height() >= 44, (w, w.height())
    p = w.mapTo(win, QPoint(0, 0))
    assert p.x() >= m and p.y() >= m and p.x() + w.width() <= 853 - m and p.y() + w.height() <= 533 - m, (w, p, w.size())
assert tt.note.mapTo(win, QPoint(0, 0)).y() + tt.note.height() <= 533
assert tt.source.currentData() == "serial"           # Windows: the serial port, as before
assert tt.port.isEnabled() and not tt.gpsd.isEnabled()
srv = FakeGpsd()
tt.gpsd.setEnabled(True); tt.gpsd.setText(f"127.0.0.1:{srv.port}"); tt._gpsd_typed()
assert ctx.settings.get("gpsd_addr") == f"127.0.0.1:{srv.port}" and ctx.time.gps_kind == ""    # GPS is not the source: nothing started
tt.source.select_data("gpsd"); tt._source_chosen()
assert ctx.settings.get("gps_source") == "gpsd" and not tt.port.isEnabled() and tt.gpsd.isEnabled()
assert ctx.time.gps_kind == ""
tt.src_btns["gps"].click()                            # no serial port chosen, and none needed
assert ctx.time.gps_kind == "gpsd", ctx.time.status
assert spin(lambda: b"?WATCH" in srv.heard)
for _ in range(3):
    srv.say({"class": "SKY", "hdop": 0.9, "uSat": 9, "nSat": 14}, tpv(3, ahead=0.8, lat=37.128912, lon=-84.083341)); spin(lambda: False, 0.1)
assert spin(lambda: timesync.clock.source == "gps" and ctx.time.gps_fix is not None)
spin(lambda: False, 0.7)
print("NOTE:", tt.note.text())
assert "3D fix, 9 of 14 satellites, HDOP 0.9" in tt.note.text()
assert tt.grid_btn.text().upper().startswith("GRID FROM GPS EM77WD")
assert (win.width(), win.height()) == (853, 533)
win.grab().save(shot)
srv.hang_up()
assert spin(lambda: ctx.time.gps_fix is None)
spin(lambda: "No fix" in tt.note.text(), 2)
print("NOTE:", tt.note.text())
assert (win.width(), win.height()) == (853, 533)
tt.source.select_data("auto"); tt._source_chosen()    # gpsd is up: automatic takes it
assert spin(lambda: ctx.time.gps_kind == "gpsd")
ctx.time.stop_gps(); srv.close(); ctx.shutdown()
print("OK", flush=True)
