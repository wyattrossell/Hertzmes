"""A V2 rotator controller (firmware 2.x: GPS, heading sensor, battery monitor) in the real UI.

Uses the pretend V2 controller ("Simulated V2 controller" link): nothing is opened, nothing
moves. Looks at the STATUS tab, the telemetry line on the ROTOR page, the station position
and clock taken from the rotator's GPS, true north from the heading, the status light's
colours on the SETTINGS tab, the sensor scan, and that this board is only ever offered its
own firmware (never the V1 build's).
"""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_v2_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QListWidget, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import fwloader, geomag, timesync
from hertzmes.rig import cm108
from hertzmes import winsound
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.rotator_tools import FirmwareLoader, RotatorTools

cm108.backend = cm108._Nowhere()                 # a radio interface left plugged in is none of this check's business
winsound.backend = winsound._Nowhere()

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.settings.set("grid", "EM77")
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))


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


def click(dlg, text):
    QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text().startswith(text) and b.isVisible()),
                     Qt.LeftButton)


def answer(owner, button_text, expect=()):
    """Press a button of the box that is about to open on top of `owner`."""
    def act():
        box = [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible() and w is not owner][-1]
        text = " ".join(lb.text() for lb in box.findChildren(QLabel))
        text += " " + " ".join(lw.item(i).text() for lw in box.findChildren(QListWidget) for i in range(lw.count()))
        assert all(word in text for word in expect), text
        assert box.width() <= 853 - 2 * m and box.height() <= 533 - 2 * m, (box.width(), box.height())
        click(box, button_text)
    QTimer.singleShot(300, act)


def fits(dlg, name):
    assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533 - 2 * m, (name, dlg.width(), dlg.height())
    for b in dlg.findChildren(QPushButton):
        if b.isVisible():
            assert b.height() >= 44 and b.width() >= 44, (name, b.text(), b.width(), b.height())
            tl = b.mapTo(dlg, QPoint(0, 0))
            assert tl.x() >= 0 and tl.x() + b.width() <= dlg.width() and tl.y() + b.height() <= dlg.height(), \
                (name, b.text())


# ---- connect to the pretend V2 controller ---------------------------------------------------------
win.show_page("SETUP")
tab = win.setup_page.rotor
win.setup_page.tabs.setCurrentWidget(tab)
tab.kind.select_data("openrotator")
tab.kind.activated.emit(tab.kind.currentIndex())
tab.link.select_data("sim2")
tab.link.activated.emit(tab.link.currentIndex())
pump(0.2)
assert "V2" in tab.link_help.text() and win.width() == 853
QTest.mouseClick(tab.btn, Qt.LeftButton)
until(lambda: ctx.rotor.connected, 5, "connect")
sim = ctx.rotor._rotor.sim
assert ctx.rotor.version == "OpenRotator 2.0.0" and "firmware 2.0.0" in tab.status.text()
assert "older" not in tab.status.text().lower() and not ctx.rotor.firmware_note     # never measured against 1.x
until(lambda: ctx.rotor.tlm is not None, 4, "telemetry asked for on the control link")
tlm = ctx.rotor.tlm
assert tlm.fix and abs(tlm.lat - 37.1289) < 1e-6 and tlm.volts == 15.8 and tlm.heading == 100.0

# ---- the ROTOR page: a second line with battery, heading and GPS -----------------------------------
win.show_page("ROTOR")
rp = win.stack.currentWidget()
until(lambda: rp.tools_btn.isVisible() and "15.8 V" in rp.ext.text(), 4, "telemetry on the ROTOR page")
dec = geomag.declination(37.1289, -84.0833)[0]
assert -8.0 < dec < -4.0                                     # London, Kentucky: about six degrees west
assert f"hdg {(100.0 + dec) % 360:.0f}° true" in rp.ext.text() and "GPS 9 sat" in rp.ext.text()
assert "Firmware 2.0.0" in rp.ext.text() and win.width() == 853
win.grab().save(os.path.join(out, "v2_rotor_page.png"))
seen = {}


def tools_script():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, RotatorTools) and w.isVisible())
    until(lambda: "az_spd" in dlg.params, 3, "settings read on opening")
    assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == [
        "OPERATE", "SET UP", "SETTINGS", "NETWORK", "FIRMWARE", "STATUS"]
    fits(dlg, "operate")

    # ---- STATUS ---------------------------------------------------------------------------------------
    dlg.tabs.setCurrentIndex(5)
    until(lambda: "37.12890° N" in dlg.tlm_rows["gps"].text(), 3, "telemetry on the STATUS tab")
    fits(dlg, "status")
    rows = {k: lb.text() for k, lb in dlg.tlm_rows.items()}
    assert "84.08330° W" in rows["gps"] and "9 satellites" in rows["gps"]
    assert "UTC" in rows["time"] and "on the pulse" in rows["time"] and "s off it" in rows["time"]
    assert "100° magnetic" in rows["heading"] and "TRUE" in rows["heading"] and "accuracy high" in rows["heading"]
    assert "15.80 V" in rows["battery"] and "drawing 0.35 A" in rows["battery"]
    assert rows["faults"] == "Nothing is wrong."
    dlg.grab().save(os.path.join(out, "v2_status.png"))

    # a battery going flat, then a sensor going away: the words follow
    sim.batt = 13.2
    until(lambda: "LOW" in dlg.tlm_rows["battery"].text() and "battery low" in dlg.tlm_rows["faults"].text(), 4, "low")
    sim.batt, sim.batt_amps = 15.1, 1.2
    until(lambda: "charging at 1.20 A" in dlg.tlm_rows["battery"].text(), 4, "charging")
    sim.imu["ok"] = False
    until(lambda: "heading sensor" in dlg.tlm_rows["faults"].text() and not dlg.hdg_btn.isEnabled(), 4, "IMU gone")
    assert "not answering" in dlg.tlm_rows["heading"].text()
    sim.imu["ok"] = True
    until(lambda: dlg.hdg_btn.isEnabled() and dlg.tlm_rows["faults"].text() == "Nothing is wrong.", 4, "IMU back")

    # the station's position and clock from the rotator's GPS
    assert dlg.pos_btn.text().endswith("OFF") and (ctx.settings.get("grid") or "") == "EM77"
    QTest.mouseClick(dlg.pos_btn, Qt.LeftButton)
    until(lambda: (ctx.settings.get("grid") or "").startswith("EM77xd"), 4, "grid from the rotator's GPS")
    assert ctx.time.gps_fix and abs(ctx.time.gps_fix[0] - 37.1289) < 1e-6 and dlg.pos_btn.text().endswith("ON")
    assert any("rotator's GPS" in t for _, t in notes)
    sim.gps_time = lambda: time.time() + 2.5                 # this computer's clock is 2.5 s slow
    QTest.mouseClick(dlg.clock_btn, Qt.LeftButton)
    until(lambda: timesync.clock.source == "rotator" and abs(timesync.clock.offset - 2.5) < 0.2, 8, "clock from GPS")
    assert dlg.clock_btn.text().endswith("ON") and ctx.settings.get("time_source") == "rotator"
    QTest.mouseClick(dlg.clock_btn, Qt.LeftButton)
    until(lambda: timesync.clock.source == "system" and timesync.clock.offset == 0.0, 3, "clock back on the computer")
    sim.gps_time = time.time

    # true north from the heading sensor
    assert float(ctx.settings.get("rotor_north") or 0.0) == 0.0
    answer(dlg, "CANCEL", ["100° magnetic", "TRUE", "hdg_off", "magnets"])
    click(dlg, "TRUE NORTH FROM HEADING")
    assert float(ctx.settings.get("rotor_north") or 0.0) == 0.0
    answer(dlg, "USE IT")
    click(dlg, "TRUE NORTH FROM HEADING")
    want = round((100.0 + dec) % 360.0, 1)
    until(lambda: abs(float(ctx.settings.get("rotor_north") or 0.0) - want) < 0.2, 3, "true-north correction stored")
    assert abs(ctx.rotor.correction - want) < 0.2
    ctx.set("rotor_north", 0.0)

    # the controller's own look at its sensors
    answer(dlg, "CLOSE", ["bus0", "06 4B", "bus1", "06 40", "IMU ok=1", "BATT ok=1", "GPS ok=1", "battery monitor"])
    click(dlg, "SENSOR SCAN")
    until(lambda: dlg.result.text() == "Sensor scan done.", 6, "scan shown")

    # ---- SETTINGS: this board's own settings, and colours typed as colours --------------------------------
    dlg.tabs.setCurrentIndex(2)
    pump(0.2)
    fits(dlg, "settings")
    rows = [dlg.plist.item(i).text() for i in range(dlg.plist.count())]
    assert len(rows) == 36 and rows[0].startswith("az_spd = 124.44") and not any(r.startswith("batt_min") for r in rows)
    assert any(r.startswith("batt_warn = 13.6") and "warn below" in r for r in rows)
    assert any(r.startswith("led_fault = #FF0000") for r in rows) and any(r.startswith("led_low = #FF8000") for r in rows)
    dlg.plist.setCurrentRow(next(i for i, r in enumerate(rows) if r.startswith("led_idle")))
    assert dlg.value.text() == "#00FF00"
    dlg.value.setText("teal")
    click(dlg, "SET")
    assert "six hex digits" in dlg.result.text() and sim.p["led_idle"] == 0x00FF00
    dlg.value.setText("#00A0A0")
    click(dlg, "SET")
    until(lambda: sim.p["led_idle"] == 0x00A0A0 and dlg.result.text() == "Controller: OK led_idle=41120", 3, "colour")
    until(lambda: any(dlg.plist.item(i).text().startswith("led_idle = #00A0A0") for i in range(dlg.plist.count())), 3,
          "colour shown")
    dlg.plist.setCurrentRow(next(i for i in range(dlg.plist.count()) if dlg.plist.item(i).text().startswith("batt_warn")))
    dlg.value.setText("14.0")
    click(dlg, "SET")
    until(lambda: sim.p["batt_warn"] == 14.0, 3, "battery warning level stored")
    dlg.grab().save(os.path.join(out, "v2_settings.png"))

    # ---- FIRMWARE: this board's own firmware, never the first build's ---------------------------------------
    dlg.tabs.setCurrentIndex(4)
    pump(0.2)
    fits(dlg, "firmware")
    info = dlg.fw_info.text()
    assert "running OpenRotator 2.0.0" in info and "V2 carrier board" in info, info
    assert "ready-built OpenRotator 2.0.0" in info and "1.2" not in info and "OLDER" not in info, info
    assert "OpenRotatorV2.ino" in info and dlg.update_btn.isEnabled()
    assert fwloader.load_image(family=2).family == 2 and fwloader.load_image().family == 1
    seen["tools"] = True
    click(dlg, "CLOSE")


QTimer.singleShot(400, tools_script)
QTest.mouseClick(rp.tools_btn, Qt.LeftButton)
assert seen.get("tools")
assert win.width() == 853 and win.height() == 533

# ---- the loader asks which board, and says which firmware each gets -----------------------------------
win.show_page("SETUP")


def loader_script():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, FirmwareLoader) and w.isVisible())
    fits(dlg, "loader")
    assert dlg.board_pick.currentData() == 1 and dlg.image.version.startswith("1.") and "V1 BUILD" in dlg.about.text()
    dlg.board_pick.select_data(2)
    dlg.board_pick.activated.emit(dlg.board_pick.currentIndex())
    assert dlg.image.family == 2 and dlg.image.version == "2.0.0" and "V2 CARRIER BOARD" in dlg.about.text()
    assert "DIFFERENT FIRMWARE" in dlg.status.text()
    fits(dlg, "loader, V2 chosen")
    dlg.grab().save(os.path.join(out, "v2_loader.png"))
    seen["loader"] = True
    click(dlg, "CLOSE")


QTimer.singleShot(400, loader_script)
QTest.mouseClick(tab.loader_btn, Qt.LeftButton)
pump(0.2)
assert seen.get("loader")

# ---- disconnecting takes the telemetry away ---------------------------------------------------------------
QTest.mouseClick(tab.btn, Qt.LeftButton)
until(lambda: not ctx.rotor.connected and ctx.rotor.tlm is None, 4, "disconnect")
win.show_page("ROTOR")
pump(0.2)
assert "15." not in rp.ext.text()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
