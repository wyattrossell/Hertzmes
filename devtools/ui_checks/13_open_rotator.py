"""Open Rotator in the real UI, against the simulated controller (no hardware needed)."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_openrot_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import openrotator, sat
from hertzmes.config import Settings
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_track import RotatorTools

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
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


def inside(w):
    tl = w.mapTo(win, QPoint(0, 0))
    return (w.height() >= 44 and tl.x() >= m and tl.y() >= m and tl.x() + w.width() <= win.width() - m
            and tl.y() + w.height() <= win.height() - m)


def said(text):
    return any(text in t for _, t in notes)


# ---- SETUP > ROTATOR ---------------------------------------------------------------------------------
win.show_page("SETUP")
tab = win.setup_page.rotor
win.setup_page.tabs.setCurrentWidget(tab)
pump(0.3)
assert not tab.link.isVisible() and tab.host_label.text() == "ROTCTLD HOST:PORT"       # other types look as before
tab.kind.select_data("rotctld")
tab.kind.activated.emit(tab.kind.currentIndex())
tab.host.setText("10.0.0.5:4533")                        # someone's existing rotctld setting
assert tab.kind.findData("openrotator") >= 0 and tab.kind.itemText(tab.kind.findData("openrotator")) == "Open Rotator"
tab.kind.select_data("openrotator")
tab.kind.activated.emit(tab.kind.currentIndex())
pump(0.2)
assert tab.link.isVisible() and tab.link_help.isVisible()
assert [tab.link.itemData(i) for i in range(tab.link.count())] == ["usb", "bt", "wifi", "eth", "sim", "sim2"]


def choose(link):
    tab.link.select_data(link)
    tab.link.activated.emit(tab.link.currentIndex())
    pump(0.15)


choose("usb")
assert tab.port.isEnabled() and not tab.host.isEnabled() and not tab.baud.isEnabled()
assert "2 seconds" in tab.link_help.text()
choose("bt")
assert tab.port.isEnabled() and "Standard Serial over Bluetooth" in tab.link_help.text()
choose("wifi")
assert tab.host.isEnabled() and not tab.port.isEnabled() and tab.host.text() == "192.168.4.1:4533"
assert "Rotator-XXXX" in tab.link_help.text() and "12345678" in tab.link_help.text()
win.grab().save(os.path.join(out, "openrot_setup_wifi.png"))
tab.host.setText("192.168.4.1:5000")                     # editable
choose("eth")
assert tab.host.text() == "169.254.45.33:4533"
choose("wifi")
assert tab.host.text() == "192.168.4.1:5000"             # each link remembers its own address
for w in tab.findChildren(QPushButton) + tab.findChildren(QComboBox) + tab.findChildren(QLineEdit):
    if w.isVisible():
        assert inside(w), (w, w.geometry())
cfg = tab.config()
assert cfg["host"] == "10.0.0.5:4533" and cfg["or_host_wifi"] == "192.168.4.1:5000"    # rotctld setting untouched
assert cfg["or_host_eth"] == "169.254.45.33:4533" and cfg["type"] == "openrotator"

# a link nobody is listening on: the failure is shown where the operator is looking
tab.host.setText("127.0.0.1:9")
QTest.mouseClick(tab.btn, Qt.LeftButton)
assert tab.status.text().startswith("Connecting")
until(lambda: tab.status.text().startswith("Not connected:"), 8, "connection failure shown")
print(tab.status.text(), flush=True)
notes.clear()

# the simulated controller
choose("sim")
assert not tab.host.isEnabled() and not tab.port.isEnabled()
QTest.mouseClick(tab.btn, Qt.LeftButton)
until(lambda: ctx.rotor.connected, 5, "connect to the simulated controller")
pump(0.3)
assert tab.btn.text() == "DISCONNECT" and "Open Rotator connected, firmware 1.2.1" in tab.status.text()
bundled = openrotator.bundled_version()
print("bundled firmware:", bundled, "|", tab.status.text(), flush=True)
assert bundled == "1.2.1"                                 # read from firmware/OpenRotator/OpenRotator.ino
assert "No firmware file" not in tab.status.text() and not ctx.rotor.firmware_note     # same version: no notice
assert Settings().get("rotor")["or_link"] == "sim" and Settings().get("rotor")["type"] == "openrotator"
win.grab().save(os.path.join(out, "openrot_setup_connected.png"))

# ---- ROTOR page: status line and moving -------------------------------------------------------------------
win.show_page("ROTOR")
rp = win.stack.currentWidget()
until(lambda: "State IDLE" in rp.ext.text(), 3, "status line")
assert rp.ext.isVisible() and rp.tools_btn.isVisible() and inside(rp.tools_btn)
assert "Fault NONE" in rp.ext.text() and "Battery 12.2 V" in rp.ext.text() and "Cable azimuth" in rp.ext.text()
assert "Firmware 1.2.1" in rp.ext.text()
sim = ctx.rotor._rotor.sim
rp._goto(45, None)
until(lambda: abs(ctx.rotor.az - 45) < 1, 8, "turned to 45")
assert any(c == "W045 000" for c in sim.commands) and not sim.timed_out
until(lambda: "State MOVING" in rp.ext.text() or "State IDLE" in rp.ext.text(), 1, "status follows")
win.grab().save(os.path.join(out, "openrot_rotor.png"))

# ---- a refused target says why ------------------------------------------------------------------------------
ctx.rotor.simulate("stall")
pump(0.4)
rp._goto(90, None)
until(lambda: said("Rotator fault: STALL_AZ. Clear the obstruction, then press Clear Fault."), 3, "fault message")
until(lambda: "Fault STALL_AZ" in rp.ext.text(), 2, "fault on the status line")
assert ctx.rotor.connected

# ---- ROTATOR TOOLS ---------------------------------------------------------------------------------------------
seen = {}


def click(dlg, text):
    QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text() == text), Qt.LeftButton)


def tools_script():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, RotatorTools) and w.isVisible())
    seen["size"] = (dlg.width(), dlg.height())
    seen["buttons"] = [(b.text(), b.height()) for b in dlg.findChildren(QPushButton) if b.isVisible()]
    assert "Fault STALL_AZ" in dlg.state.text()
    dlg.grab().save(os.path.join(out, "openrot_tools.png"))
    click(dlg, "CLEAR FAULT")
    until(lambda: dlg.result.text() == "Controller: OK", 3, "clear fault reply")
    until(lambda: "Fault NONE" in dlg.state.text(), 2, "fault gone")

    # Set North: a bad bearing is caught; a good one needs the confirmation
    dlg.bearing.setText("400")
    click(dlg, "SET NORTH")
    assert "0 to 359" in dlg.result.text() and "$AZ=400" not in sim.commands

    def confirm_script(expect, button_text):
        def act():
            box = [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible() and w is not dlg][-1]
            text = " ".join(lb.text() for lb in box.findChildren(QLabel))
            seen.setdefault("confirms", []).append(text)
            assert all(word in text for word in expect), text
            assert box.width() <= 853 - 2 * m and box.height() <= 533 - 2 * m
            click(box, button_text)
        QTimer.singleShot(250, act)

    dlg.bearing.setText("270")
    confirm_script(["270", "coax", "untwisted"], "CANCEL")
    click(dlg, "SET NORTH")
    assert not any(c.startswith("$AZ=") for c in sim.commands)                 # cancelled: nothing sent
    confirm_script(["270", "coax", "untwisted"], "SET NORTH")
    click(dlg, "SET NORTH")
    until(lambda: dlg.result.text() == "Controller: OK AZ=270.0", 3, "set north reply")
    assert "$AZ=270" in sim.commands
    confirm_script(["level", "horizon"], "SET LEVEL")
    click(dlg, "SET LEVEL")
    until(lambda: dlg.result.text() == "Controller: OK EL=0.0", 3, "set level reply")

    click(dlg, "MOTORS OFF")
    until(lambda: "State MOTORSOFF" in dlg.state.text(), 3, "motors off shown")
    click(dlg, "MOTORS ON")
    until(lambda: "State IDLE" in dlg.state.text(), 3, "motors on shown")

    # an error from the controller is shown exactly as sent
    ctx.rotor.goto(100, 0)
    pump(0.3)
    confirm_script(["270"], "SET NORTH")
    click(dlg, "SET NORTH")
    refusal = "ERR axis moving or encoder not answering"
    until(lambda: dlg.result.text() == "Controller: " + refusal, 3, "ERR shown")
    assert said(refusal)

    # a pass begins: the tools switch off
    ctx.rotor.set_pass_active(True)
    pump(0.1)
    assert not any(b.isEnabled() for b in dlg.tools) and "pass" in dlg.result.text()
    ctx.rotor.set_pass_active(False)
    pump(0.1)
    assert all(b.isEnabled() for b in dlg.tools)
    seen["done"] = True
    click(dlg, "CLOSE")


QTimer.singleShot(300, tools_script)
QTest.mouseClick(rp.tools_btn, Qt.LeftButton)
pump(0.2)
assert seen.get("done"), "the tools script did not run to the end"
print("tools dialog", seen["size"], seen["buttons"], flush=True)
assert seen["size"][0] <= 853 - 2 * m and seen["size"][1] <= 533 - 2 * m
assert all(h >= 44 for _, h in seen["buttons"])
assert abs(ctx.rotor.az - 270) < 120                      # north was redefined, then it started towards 100

# low battery is announced once; no power refuses with its own reason
notes.clear()
ctx.rotor.simulate("lowbatt")
until(lambda: said("Rotator battery is low: 10.2 V."), 3, "low battery warning")
ctx.rotor.simulate("nopower")
pump(0.3)
rp._goto(10, None)
until(lambda: said("Rotator battery low or 12 V disconnected."), 3, "no power reason")
ctx.rotor.simulate("power")
ctx.rotor.simulate("uncal")
pump(0.3)
notes.clear()
rp._goto(20, None)
until(lambda: said("Rotator not calibrated. Set north and level."), 3, "calibration reason")
ctx.rotor.tool("set_north", 0)
ctx.rotor.tool("set_level")
until(lambda: ctx.rotor.status.get("CAL") == "3", 3, "calibrated again")

# ---- SAT page: a pass sends the true bearing every second and locks the tools ---------------------------------
ctx.set("grid", "FN31pr")
win.show_page("SAT")
sp = win.stack.currentWidget()


class Look:
    range_km = 900.0

    def __init__(self, az, el):
        self.az, self.el = az, el

    def doppler(self, f):
        return 0.0


t0 = time.time()
real_look = sat.look
sat.look = lambda s, obs, when=None: Look((350.0 + 4.0 * (time.time() - t0)) % 360.0, 25.0)      # crosses north
sp.sats = {"TESTSAT": object()}
sp.current = "TESTSAT"
sim.commands.clear()
QTest.mouseClick(sp.track_btn, Qt.LeftButton)
until(lambda: ctx.rotor.pass_active, 3, "pass active")
win.show_page("ROTOR")
pump(0.2)
assert not rp.tools_btn.isEnabled() and "PASS" in rp.tools_btn.text()
pump(5.0)
targets = [c for c in sim.commands if c.startswith("W")]
print("targets during 5 s of a pass:", targets, flush=True)
assert 4 <= len(targets) <= 7                              # about one a second, not only on a 2 degree change
azs = [int(c[1:4]) for c in targets]
assert all(0 <= a <= 359 for a in azs) and any(a >= 350 for a in azs) and any(a <= 15 for a in azs)
assert all(c.endswith(" 025") for c in targets)
assert not sim.timed_out and sim.commands.count("$STAT") <= 3
until(lambda: abs((ctx.rotor.az - (350.0 + 4.0 * (time.time() - t0))) % 360.0) < 6
      or abs((ctx.rotor.az - (350.0 + 4.0 * (time.time() - t0))) % 360.0) > 354, 20, "antenna follows the satellite")
win.show_page("SAT")
QTest.mouseClick(sp.track_btn, Qt.LeftButton)              # tracking off: tools come back
pump(0.3)
assert not ctx.rotor.pass_active and rp.tools_btn.isEnabled()

# ---- before a pass: the rotator is turned to where the satellite will rise -------------------------------------
from datetime import timedelta

sat.look = lambda s, obs, when=None: Look(200.0, -8.0)     # still below the horizon
now = sat.utcnow()


def a_pass(starts_in):
    return sat.Pass(now + timedelta(seconds=starts_in), now + timedelta(seconds=starts_in + 600),
                    now + timedelta(seconds=starts_in + 300), 40.0, 123.0, 301.0)


sp.passes = [a_pass(900)]
sim.commands.clear()
notes.clear()
QTest.mouseClick(sp.track_btn, Qt.LeftButton)              # tracking on, a quarter of an hour early
pump(2.5)
assert not any(c.startswith("W") for c in sim.commands)    # too early: the antenna is left where it is
sp.passes = [a_pass(120)]
until(lambda: "W123 000" in sim.commands, 3, "turned towards the rise bearing")
assert said("Rotator turning to 123°") and not ctx.rotor.pass_active
until(lambda: abs(ctx.rotor.az - 123) < 2, 40, "waiting at the rise bearing")
assert sim.commands.count("W123 000") == 1 and not sim.timed_out      # sent once, not every second
assert rp.tools_btn.isEnabled()                            # not a pass yet: the tools stay available
QTest.mouseClick(sp.track_btn, Qt.LeftButton)
pump(0.3)
sat.look = real_look

# ---- disconnect: the extras disappear -------------------------------------------------------------------------------
win.show_page("SETUP")
QTest.mouseClick(tab.btn, Qt.LeftButton)
until(lambda: not ctx.rotor.connected, 3, "disconnect")
pump(0.2)
win.show_page("ROTOR")
assert not rp.ext.isVisible() and not rp.tools_btn.isVisible()

# the plain simulator rotator still behaves as it always did
win.show_page("SETUP")
tab.kind.select_data("sim")
tab.kind.activated.emit(tab.kind.currentIndex())
assert not tab.link.isVisible()
QTest.mouseClick(tab.btn, Qt.LeftButton)
until(lambda: ctx.rotor.connected, 3, "old simulator connects")
pump(0.3)
assert tab.status.text() == "Rotator connected." and not ctx.rotor.extended
win.show_page("ROTOR")
assert not rp.ext.isVisible() and not rp.tools_btn.isVisible()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
