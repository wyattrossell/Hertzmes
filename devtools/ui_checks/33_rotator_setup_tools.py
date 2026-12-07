"""ROTATOR TOOLS (set-up, settings, firmware) and the firmware loader, in the real UI.

Uses the simulated controller, built wrong on purpose, and a stand-in for the ESP32 board:
no serial port is opened and nothing is written to hardware.
"""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_rtools_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import fwloader
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.rotator_tools import FirmwareLoader, RotatorTools, SensorsDialog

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


def click(dlg, text):
    QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text().startswith(text) and b.isVisible()),
                     Qt.LeftButton)


def answer(owner, button_text, expect=()):
    """Press a button of the confirmation box that is about to open on top of `owner`."""
    def act():
        box = [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible() and w is not owner][-1]
        text = " ".join(lb.text() for lb in box.findChildren(QLabel))
        assert all(word in text for word in expect), text
        assert box.width() <= 853 - 2 * m and box.height() <= 533 - 2 * m, (box.width(), box.height())
        click(box, button_text)
    QTimer.singleShot(250, act)


def fits(dlg, name):
    assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533 - 2 * m, (name, dlg.width(), dlg.height())
    for b in dlg.findChildren(QPushButton):
        if b.isVisible():
            assert b.height() >= 44 and b.width() >= 44, (name, b.text(), b.width(), b.height())
            tl = b.mapTo(dlg, QPoint(0, 0))
            assert tl.x() >= 0 and tl.x() + b.width() <= dlg.width() and tl.y() + b.height() <= dlg.height(), \
                (name, b.text())


# ---- connect to a simulated controller that was "built wrong" ----------------------------------------
win.show_page("SETUP")
tab = win.setup_page.rotor
win.setup_page.tabs.setCurrentWidget(tab)
tab.kind.select_data("openrotator")
tab.kind.activated.emit(tab.kind.currentIndex())
tab.link.select_data("sim")
tab.link.activated.emit(tab.link.currentIndex())
pump(0.2)
assert tab.loader_btn.isVisible() and tab.loader_btn.height() >= 44          # the loader is reachable with no link
win.grab().save(os.path.join(out, "setup_rotator_loader_button.png"))
QTest.mouseClick(tab.btn, Qt.LeftButton)
until(lambda: ctx.rotor.connected, 5, "connect")
sim = ctx.rotor._rotor.sim
sim.cal = 0                                      # a new build: not calibrated yet
win.show_page("ROTOR")
rp = win.stack.currentWidget()
until(lambda: rp.tools_btn.isVisible(), 3, "tools button")
seen = {}


def tools_script():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, RotatorTools) and w.isVisible())
    until(lambda: "az_spd" in dlg.params, 3, "settings read on opening")
    assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == [
        "OPERATE", "SET UP", "SETTINGS", "NETWORK", "FIRMWARE"]
    until(lambda: "Encoders:" in dlg.state.text() and "not calibrated" in dlg.state.text(), 3, "live readout")
    fits(dlg, "operate")

    # ---- SET UP ---------------------------------------------------------------------------------------
    dlg.tabs.setCurrentIndex(1)
    pump(0.2)
    fits(dlg, "set up")
    dlg.grab().save(os.path.join(out, "tools_setup.png"))
    assert all(b.isEnabled() for b in dlg.jog_only)
    # hold a jog button: it moves; let go: it stops. Works although nothing is calibrated.
    right = dlg.jog_btns[("az", 1)]
    QTest.mousePress(right, Qt.LeftButton)
    until(lambda: "State MOVING" in dlg.state.text(), 3, "jog started")
    assert "R" in sim.commands
    QTest.mouseRelease(right, Qt.LeftButton)
    until(lambda: "State IDLE" in dlg.state.text() or "State FAULT" in dlg.state.text(), 4, "jog stopped")
    assert "A" in sim.commands
    # now the same rotator "built wrong": azimuth geared 5:1 where the firmware assumes 6:1, and
    # its encoder reading backwards. That shows up as a stall as soon as it moves any distance.
    sim.mech["az_spd"] = 22.2222
    sim.mech["az_edir"] = -1.0
    QTest.mousePress(right, Qt.LeftButton)
    until(lambda: "Fault STALL_AZ" in dlg.state.text(), 6, "stall from the wrong scale")
    QTest.mouseRelease(right, Qt.LeftButton)
    dlg.tabs.setCurrentIndex(0)
    click(dlg, "CLEAR FAULT")
    until(lambda: "Fault NONE" in dlg.state.text(), 3, "fault cleared")
    dlg.tabs.setCurrentIndex(1)

    # MEASURE finds both problems
    answer(dlg, "CANCEL", ["azimuth", "four seconds", "room to turn"])
    click(dlg, "MEASURE AZIMUTH")
    assert "$SET stall_deg 400" not in sim.commands                          # cancelled: nothing happened
    answer(dlg, "START", ["azimuth", "clockwise"])
    click(dlg, "MEASURE AZIMUTH")
    until(lambda: dlg._measuring, 2, "measurement started")
    assert not dlg.measure_az.isEnabled() and not dlg.flip_btns["az_mdir"].isEnabled()
    until(lambda: not dlg._measuring, 12, "measurement finished")
    text = dlg.result.text()
    print("measure:", text, flush=True)
    assert "Steps per degree should be about 22." in text and "FLIP ENCODER" in text
    assert dlg.apply_scale.isEnabled() and sim.p["stall_deg"] == 4.0 and sim.fault == "NONE"
    dlg.grab().save(os.path.join(out, "tools_measured.png"))
    click(dlg, "APPLY SCALE")
    until(lambda: abs(sim.p["az_spd"] - 22.2222) < 0.5, 3, "scale applied")
    assert not dlg.apply_scale.isEnabled()
    assert dlg.flip_btns["az_edir"].text().endswith("(+)")
    click(dlg, "FLIP AZ ENCODER")
    until(lambda: sim.p["az_edir"] == -1.0, 3, "encoder flipped")
    until(lambda: dlg.flip_btns["az_edir"].text().endswith("(−)"), 3, "button shows the new direction")
    assert "SET NORTH" in dlg.result.text()                                   # reminded to calibrate again
    answer(dlg, "START")
    click(dlg, "MEASURE AZIMUTH")
    until(lambda: dlg._measuring, 2, "second measurement started")
    until(lambda: not dlg._measuring, 12, "second measurement finished")
    assert "The scale is right." in dlg.result.text() and not dlg.apply_scale.isEnabled(), dlg.result.text()

    # bench mode: the battery check off and on again
    assert dlg.bench.text() == "BATTERY CHECK: 10 V"
    click(dlg, "BATTERY CHECK")
    until(lambda: dlg.bench.text() == "BATTERY CHECK: OFF", 3, "battery check off")
    assert sim.BATT_MIN == 0
    click(dlg, "BATTERY CHECK")
    until(lambda: dlg.bench.text() == "BATTERY CHECK: 10 V", 3, "battery check on")

    # the bench row: ignore the encoders (no magnets fitted), a small slow envelope, and back again
    assert dlg.enc_btn.text() == "ENCODERS: USED" and dlg.bench_limits.text() == "BENCH LIMITS"
    answer(dlg, "CANCEL", ["IGNORE", "magnets", "Calibration is cleared"])
    click(dlg, "ENCODERS")
    assert sim.p["enc_check"] == 1
    answer(dlg, "IGNORE ENCODERS")
    click(dlg, "ENCODERS")
    until(lambda: dlg.enc_btn.text() == "ENCODERS: IGNORED", 3, "encoders ignored")
    assert sim.p["enc_check"] == 0 and sim.cal == 0 and "SET NORTH" in dlg.result.text()
    answer(dlg, "SET BENCH LIMITS", ["-20", "elevation", "NORMAL LIMITS"])
    click(dlg, "BENCH LIMITS")
    until(lambda: dlg.bench_limits.text() == "BENCH LIMITS (ON)", 4, "bench limits on")
    assert (sim.AZ_MIN, sim.AZ_MAX, sim.EL_MAX, sim.p["jog_v"]) == (-20, 20, 20, 3)
    assert dlg.result.text() == "Controller: settings stored"
    fits(dlg, "set up, bench row")
    dlg.grab().save(os.path.join(out, "tools_bench.png"))
    QTest.mousePress(right, Qt.LeftButton)                   # uncalibrated jog: stops by itself at the width
    until(lambda: sim.azu - 0 > 5, 6, "bench jog moving")
    QTest.mouseRelease(right, Qt.LeftButton)
    until(lambda: "State IDLE" in dlg.state.text(), 4, "bench jog stopped")
    assert sim.fault == "NONE"                               # no stall faults with the encoders ignored
    click(dlg, "NORMAL LIMITS")
    until(lambda: dlg.bench_limits.text() == "BENCH LIMITS", 4, "normal limits back")
    assert (sim.AZ_MIN, sim.AZ_MAX, sim.EL_MAX, sim.p["jog_v"]) == (-180, 540, 90, 6)
    click(dlg, "ENCODERS")                                   # back on needs no confirmation
    until(lambda: dlg.enc_btn.text() == "ENCODERS: USED", 3, "encoders used again")

    # ---- SENSORS: what each angle sensor says about its magnet, live ---------------------------------------
    def sensors_script():
        sd = next(w for w in app.topLevelWidgets() if isinstance(w, SensorsDialog) and w.isVisible())
        word = lambda axis: sd.rows[axis]["word"].text()
        until(lambda: word("az") == "GOOD" and word("el") == "GOOD", 4, "both sensors good")
        fits(sd, "sensors")
        assert "gain 64 of 128" in sd.rows["az"]["numbers"].text() and sd.rows["az"]["gain"].value() == 64
        assert "one whole turn" in sd.rows["az"]["centre"].text()
        sim.enc_dead.add("el")                               # a sensor with a wire off
        until(lambda: word("el") == "NOT ANSWERING", 3, "elevation sensor gone")
        assert "four wires" in sd.rows["el"]["advice"].text() and word("az") == "GOOD"
        sim.enc_dead.clear()
        until(lambda: word("el") == "GOOD", 3, "elevation sensor back")
        b = sd.jog_btns[("az", 1)]                           # turn the axis while watching
        QTest.mousePress(b, Qt.LeftButton)
        until(lambda: sd.watch["az"].turned > 3, 6, "the sensor seen turning")
        QTest.mouseRelease(b, Qt.LeftButton)
        sd.watch["az"].turned = 400.0                        # as after a whole turn
        until(lambda: "CENTRED" in sd.rows["az"]["centre"].text(), 3, "centring judged")
        sd.grab().save(os.path.join(out, "tools_sensors.png"))
        seen["sensors_width"] = win.width()
        click(sd, "START OVER")
        assert sd.watch["az"].turned == 0
        click(sd, "CLOSE")

    QTimer.singleShot(300, sensors_script)
    click(dlg, "SENSORS")
    assert seen.get("sensors_width") == 853
    ctx.rotor.version = "OpenRotator 1.2.0"                  # a controller from before $ENC

    def old_sensors_script():
        sd = next(w for w in app.topLevelWidgets() if isinstance(w, SensorsDialog) and w.isVisible())
        assert sd.rows["az"]["word"].text() == "NOT AVAILABLE" and "1.2.1" in sd.note.text()
        assert "FIRMWARE tab" in sd.note.text() and not sd.timer.isActive()
        seen["old_sensors"] = True
        click(sd, "CLOSE")

    QTimer.singleShot(300, old_sensors_script)
    click(dlg, "SENSORS")
    assert seen.get("old_sensors")
    ctx.rotor.version = "OpenRotator 1.2.1"
    until(lambda: not sim._moving(), 4, "the jog stopped")

    # ---- SETTINGS -----------------------------------------------------------------------------------------
    dlg.tabs.setCurrentIndex(2)
    pump(0.2)
    fits(dlg, "settings")
    rows = [dlg.plist.item(i).text() for i in range(dlg.plist.count())]
    assert len(rows) == 21 and rows[0].startswith("az_spd = 22.") and "steps per degree" in rows[0]
    dlg.plist.setCurrentRow(-1)                  # nothing chosen
    click(dlg, "SET")
    assert "Tap a setting first." in dlg.result.text()
    dlg.plist.setCurrentRow(next(i for i, r in enumerate(rows) if r.startswith("jog_v")))
    assert dlg.value.text() == "6"
    dlg.value.setText("fast")
    click(dlg, "SET")
    assert "has to be a number" in dlg.result.text() and sim.p["jog_v"] == 6
    dlg.value.setText("3")
    click(dlg, "SET")
    until(lambda: sim.p["jog_v"] == 3 and dlg.result.text() == "Controller: OK jog_v=3", 3, "setting stored")
    until(lambda: any(dlg.plist.item(i).text().startswith("jog_v = 3") for i in range(dlg.plist.count())), 3, "list")
    dlg.grab().save(os.path.join(out, "tools_settings.png"))
    answer(dlg, "CANCEL", ["calibration", "WiFi", "restarts"])
    click(dlg, "FACTORY DEFAULTS")
    assert sim.p["jog_v"] == 3
    answer(dlg, "RESET EVERYTHING")
    click(dlg, "FACTORY DEFAULTS")
    until(lambda: sim.p["jog_v"] == 6 and sim.p["az_spd"] == 26.6667, 6, "factory defaults")

    # ---- NETWORK ---------------------------------------------------------------------------------------------
    dlg.tabs.setCurrentIndex(3)
    until(lambda: 'its own network "Rotator-51A0"' in dlg.net_info.text(), 3, "network settings read")
    pump(0.2)
    fits(dlg, "network")
    assert "192.168.4.1:4533" in dlg.net_info.text() and dlg.bt_btn.text() == "BLUETOOTH: ON"
    assert dlg.use_addr.isEnabled() and "192.168.4.1:4533" in dlg.use_addr.text()
    click(dlg, "JOIN ROUTER")
    assert "network name first" in dlg.result.text()
    sim.router = ("Shack Net", "correct horse 9")
    dlg.ssid.setText("Shack Net")
    dlg.wifi_pass.setText("short")
    click(dlg, "JOIN ROUTER")
    assert "8 to 63 characters" in dlg.result.text() and sim.wifi_mode == 1
    dlg.wifi_pass.setText("correct horse 9")
    answer(dlg, "CANCEL", ["Shack Net", "keep its internet", "does not keep it", "15 seconds"])
    click(dlg, "JOIN ROUTER")
    assert sim.wifi_mode == 1
    answer(dlg, "JOIN")
    click(dlg, "JOIN ROUTER")
    until(lambda: sim.wifi_mode == 2 and "RESTART TO APPLY" in dlg.result.text(), 3, "router stored")
    assert sim.commands.count('$WIFI STA "Shack Net" correct horse 9') == 1
    assert dlg.wifi_pass.text() == ""                        # the password is not kept on the screen
    until(lambda: "NOT joined" in dlg.net_info.text(), 3, "stored but not yet in effect")
    assert not dlg.use_addr.isEnabled()
    click(dlg, "RESTART TO APPLY")
    until(lambda: 'joined "Shack Net"' in dlg.net_info.text(), 5, "joined after the restart")
    assert "192.168.1.57:4533" in dlg.net_info.text() and "rotator-51a0.local:4533" in dlg.net_info.text()
    fits(dlg, "network, joined")
    dlg.grab().save(os.path.join(out, "tools_network.png"))
    click(dlg, "USE 192.168.1.57:4533")
    until(lambda: ctx.settings.get("rotor")["or_host_wifi"] == "192.168.1.57:4533", 2, "address stored")
    assert tab._hosts["wifi"] == "192.168.1.57:4533" and "SETUP > ROTATOR" in dlg.result.text()
    assert "correct horse" not in str(ctx.settings.get("rotor"))            # the password went nowhere but the controller
    click(dlg, "BLUETOOTH")
    until(lambda: dlg.bt_btn.text() == "BLUETOOTH: OFF" and sim.bt is False, 3, "bluetooth off")
    click(dlg, "BLUETOOTH")
    until(lambda: dlg.bt_btn.text() == "BLUETOOTH: ON", 3, "bluetooth on")
    click(dlg, "OWN NETWORK")
    until(lambda: sim.wifi_mode == 1, 3, "own network again")
    click(dlg, "WIFI OFF")
    until(lambda: "WiFi: OFF." in dlg.net_info.text(), 3, "wifi off")
    click(dlg, "OWN NETWORK")
    until(lambda: sim.wifi_mode == 1, 3, "own network again")

    # ---- FIRMWARE --------------------------------------------------------------------------------------------
    dlg.tabs.setCurrentIndex(4)
    pump(0.2)
    fits(dlg, "firmware")
    info = dlg.fw_info.text()
    assert "running OpenRotator 1.2.1" in info and "ready-built OpenRotator 1.2.1" in info and "OLDER" not in info
    assert dlg.loader_btn.isEnabled() and dlg.update_btn.isEnabled() and "no BOOT button" in info
    dlg.grab().save(os.path.join(out, "tools_firmware.png"))
    # update over the link the rotator is connected by: confirm, watch it go, the controller restarts
    answer(dlg, "CANCEL", ["1.2.1", "motors", "keeps the firmware it has", "settings are kept"])
    click(dlg, "UPDATE OVER THIS LINK")
    assert not sim.updates and not dlg._updating
    sim.next_version = "1.2.1"
    answer(dlg, "SEND FIRMWARE")
    click(dlg, "UPDATE OVER THIS LINK")
    until(lambda: dlg._updating, 2, "update started")
    assert not dlg.update_btn.isEnabled() and not dlg.clear_btn.isEnabled() and not dlg.join_btn.isEnabled()
    until(lambda: not dlg._updating, 60, "update finished")
    assert len(sim.updates) == 1 and sim.updates[0][0] == 0xE9 and dlg.fw_bar.value() == 1000
    assert "restarted and is running OpenRotator 1.2.1" in dlg.result.text(), dlg.result.text()
    until(lambda: "running OpenRotator 1.2.1" in dlg.fw_info.text(), 3, "the tab shows the new version")
    assert ctx.rotor.connected and dlg.update_btn.isEnabled()
    fits(dlg, "firmware, updated")
    dlg.grab().save(os.path.join(out, "tools_firmware_updated.png"))
    # a controller with older firmware: the button explains instead of trying
    ctx.rotor.version = "OpenRotator 1.1.1"
    dlg._show_firmware()
    assert not dlg.update_btn.isEnabled() and "needs 1.2.0 or later" in dlg.fw_info.text()
    ctx.rotor.version = "OpenRotator 1.2.1"
    dlg._show_firmware()

    # a pass begins: every tool that changes something switches off, STOP stays
    ctx.rotor.set_pass_active(True)
    pump(0.1)
    assert not any(b.isEnabled() for b in (*dlg.tools, *dlg.setup_tools, *dlg.settings_tools, *dlg.jog_only,
                                           *dlg.net_tools, dlg.update_btn))
    assert dlg.stop_btn.isEnabled()
    ctx.rotor.set_pass_active(False)
    pump(0.1)
    assert dlg.measure_az.isEnabled() and dlg.set_btn.isEnabled()
    seen["done"] = True
    click(dlg, "CLOSE")


QTimer.singleShot(300, tools_script)
QTest.mouseClick(rp.tools_btn, Qt.LeftButton)
pump(0.3)
assert seen.get("done"), "the tools script did not run to the end"
assert ctx.rotor._stat_every == 5.0                    # back to the ordinary status interval
assert not any("stall detection" in t.lower() for _, t in notes)

# on a network link the jog and measure buttons are off, with the reason shown
ctx.rotor.can_jog = False
def nojog_script():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, RotatorTools) and w.isVisible())
    dlg.tabs.setCurrentIndex(1)
    pump(0.2)
    assert not any(b.isEnabled() for b in dlg.jog_only) and dlg.flip_btns["az_mdir"].isEnabled()
    assert any("USB or Bluetooth" in lb.text() for lb in dlg.findChildren(QLabel))
    seen["nojog"] = True
    click(dlg, "CLOSE")
QTimer.singleShot(300, nojog_script)
QTest.mouseClick(rp.tools_btn, Qt.LeftButton)
pump(0.2)
assert seen.get("nojog")
ctx.rotor.can_jog = True


# ---- the firmware loader, against a stand-in board ----------------------------------------------------------
class FakeBoard:
    NORMAL = b"rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n"
    DOWNLOAD = b"boot:0x3 (DOWNLOAD_BOOT(UART0/UART1/SDIO_REI_REO_V2))\r\nwaiting for download\r\n"

    def __init__(self, boot_after=0, chip="ESP32"):
        self.boot_after, self.chip, self.resets, self.calls = boot_after, chip, 0, []

    def boot_message(self, port):
        self.resets += 1
        time.sleep(0.15)
        return self.DOWNLOAD if self.resets > self.boot_after else self.NORMAL

    def connect(self, port, reporter):
        self.calls.append("connect")
        return self.chip

    def prepare(self):
        pass

    def set_reporter(self, reporter):
        self.rep = reporter

    def erase(self, address, size):
        self.calls.append(("erase", address, size))

    def write(self, address, data):
        for i in range(1, 6):
            time.sleep(0.08)
            self.rep.progress(i / 5)
        self.calls.append(("write", address, len(data)))

    def reset(self):
        self.calls.append("reset")

    def close(self):
        pass

    def running_version(self, port, timeout=15.0):
        return "OpenRotator 1.1.1"


def run_loader(board, script):
    dlg = FirmwareLoader(win, ctx, "COM99", backend_factory=lambda: board)
    QTimer.singleShot(200, lambda: script(dlg))
    dlg.exec()
    return dlg


def loader_ok(dlg):
    fits(dlg, "loader")
    assert dlg.port.currentData() == "COM99" and dlg.keep.isChecked()
    assert dlg.keep.text() == "KEEP CONTROLLER SETTINGS" and dlg.load_btn.isEnabled()
    assert any("Nothing is downloaded" in lb.text() and "1.2.1" in lb.text() for lb in dlg.findChildren(QLabel))
    dlg.grab().save(os.path.join(out, "loader_idle.png"))
    click(dlg, "LOAD FIRMWARE")
    until(lambda: dlg.status.text().startswith("HOLD THE BOOT BUTTON"), 6, "asked for BOOT")
    assert dlg.status.property("kind") == "title" and not dlg.load_btn.isEnabled()
    assert dlg.close_btn.text() == "CANCEL" and dlg.close_btn.isEnabled()
    dlg.grab().save(os.path.join(out, "loader_hold_boot.png"))
    until(lambda: dlg.status.text().startswith("Writing firmware"), 8, "writing")
    assert not dlg.close_btn.isEnabled()                    # no cancelling half way through a write
    dlg.reject()                                            # nor closing with Esc
    assert dlg.isVisible()
    until(lambda: dlg.status.text().startswith("Done."), 10, "finished")
    assert dlg.bar.value() == 1000 and "OpenRotator 1.1.1" in dlg.status.text() and dlg.load_btn.isEnabled()
    dlg.grab().save(os.path.join(out, "loader_done.png"))
    click(dlg, "CLOSE")


assert ctx.rotor.connected
board = FakeBoard(boot_after=6)
dlg = run_loader(board, loader_ok)
assert dlg.version == "OpenRotator 1.1.1" and not ctx.rotor.connected       # the link was dropped to free the port
assert [c for c in board.calls if isinstance(c, tuple) and c[0] == "write"][0][1] == 0x1000
assert not any(isinstance(c, tuple) and c[0] == "erase" for c in board.calls)
assert any("Firmware loaded" in t for _, t in notes)


def loader_erase(dlg):
    QTest.mouseClick(dlg.keep, Qt.LeftButton)
    assert dlg.keep.text() == "ERASE CONTROLLER SETTINGS"
    answer(dlg, "CANCEL", ["calibration", "erased"])
    click(dlg, "LOAD FIRMWARE")
    assert not dlg._running
    answer(dlg, "ERASE AND LOAD")
    click(dlg, "LOAD FIRMWARE")
    until(lambda: dlg.status.text().startswith("Done."), 10, "finished")
    click(dlg, "CLOSE")


board = FakeBoard()
run_loader(board, loader_erase)
assert ("erase", 0x9000, 0x5000) in board.calls


def loader_wrong_chip(dlg):
    click(dlg, "LOAD FIRMWARE")
    until(lambda: "This board is an ESP32-C3" in dlg.status.text(), 6, "wrong chip refused")
    assert "Nothing was changed" in dlg.status.text() and dlg.load_btn.isEnabled() and dlg.close_btn.text() == "CLOSE"
    click(dlg, "CLOSE")


board = FakeBoard(chip="ESP32-C3")
run_loader(board, loader_wrong_chip)
assert not any(isinstance(c, tuple) for c in board.calls)


def loader_cancel(dlg):
    click(dlg, "LOAD FIRMWARE")
    until(lambda: dlg.status.text().startswith("HOLD THE BOOT BUTTON"), 6, "asked for BOOT")
    click(dlg, "CANCEL")
    until(lambda: "Cancelled. Nothing was changed" in dlg.status.text(), 4, "cancelled")
    click(dlg, "CLOSE")


board = FakeBoard(boot_after=10 ** 6)
run_loader(board, loader_cancel)
assert board.calls == []

# the same loader opens from SETUP > ROTATOR, for a board that cannot be connected to yet
win.show_page("SETUP")


def from_setup():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, FirmwareLoader) and w.isVisible())
    seen["setup_loader"] = True
    click(dlg, "CLOSE")


QTimer.singleShot(300, from_setup)
QTest.mouseClick(tab.loader_btn, Qt.LeftButton)
pump(0.2)
assert seen.get("setup_loader")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
