"""Commissioning tools for the Open Rotator and the firmware loader.

Everything here runs against the pretend controller or a stand-in for the board: no test
opens a serial port or writes to hardware.
"""
import hashlib
import json
import time

import pytest

from hertzmes import fwloader
from hertzmes import openrotator as orot
from hertzmes import rotor as rotor_mod
from hertzmes.openrotator_sim import SimController, SimSerial, SimTcpServer
from hertzmes.rig.base import RigError
from hertzmes.rig.transport import TcpTransport
from hertzmes.rotor import RotorManager


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def serial_rotor(c):
    r = orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0)
    r.open()
    return r


def stepped(clock):
    """A sleep() that moves the pretend controller's clock instead of waiting."""
    def sleep(seconds):
        clock.t += seconds
    return sleep


# ---- settings ---------------------------------------------------------------------------------
def test_settings_can_be_read_and_changed_on_both_links():
    c = SimController()
    server = SimTcpServer(c)
    try:
        tcp = orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", server.port))
        tcp.open()
        for r in (serial_rotor(c), tcp):
            p = r.params()
            assert list(p) == list(orot.PARAM_HELP) and len(p) == 21          # every setting, in the firmware's order
            assert (p["az_spd"], p["el_spd"], p["az_vmax"], p["az_min"], p["az_max"]) == (26.6667, 22.2222, 30, -180, 540)
            assert r.set_param("jog_v", 3) == "OK jog_v=3" and r.params()["jog_v"] == 3
            assert r.set_param("az_mdir", -7) == "OK az_mdir=-1"              # the controller tidies it
            assert r.set_param("az_mdir", 1) == "OK az_mdir=1"
            assert r.set_param("az_spd", 0.2) == "OK az_spd=26.6667"          # nonsense is replaced by the default
            with pytest.raises(RigError):
                r.set_param("no_such_thing", 1)
            r.goto(200, 0)
            assert r.set_param("jog_v", 6) == "ERR stop first"                # its own words, passed on
            r.stop()
            assert r.set_param("jog_v", 6) == "OK jog_v=6"
            assert r.reboot() == "OK rebooting"
        assert tcp.defaults() == "OK rebooting" and tcp.params()["cal"] == 0   # factory fresh: not calibrated
    finally:
        server.close()


# ---- jogging ------------------------------------------------------------------------------------
def test_jog_moves_slowly_until_stopped_and_works_before_calibration():
    clock = Clock()
    c = SimController(clock=clock)
    c.cal = 0
    r = serial_rotor(c)
    assert r.can_jog
    with pytest.raises(orot.Refused):
        r.goto(90, 10)                                           # a target needs calibration...
    r.jog("az", +1)                                              # ...a jog does not
    clock.t += 5.0
    assert r.position()[0] == pytest.approx(30, abs=1)           # 6 degrees a second
    r.jog_stop("az")
    clock.t += 5.0
    assert r.position()[0] == pytest.approx(30, abs=1) and c.commands[-4:] == ["R", "C2", "A", "C2"]
    r.jog("el", +1)
    r.jog("az", -1)
    clock.t += 2.0
    r.position()
    r.jog_stop()                                                 # everything
    az, el = r.position()
    assert az == pytest.approx(18, abs=1) and el == pytest.approx(12, abs=1) and "S" in c.commands
    # calibrated: a jog runs to the travel limit and no further
    c.cal = 3
    r.jog("el", +1)
    for _ in range(40):
        clock.t += 0.5
        r.position()
    assert r.position()[1] == 90.0
    # blocked for the same reasons a target is
    c.motors_on = False
    with pytest.raises(orot.Refused):
        r.jog("az", +1)


def test_jog_is_not_offered_on_the_network_links():
    c = SimController()
    server = SimTcpServer(c)
    try:
        r = orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", server.port))
        r.open()
        assert not r.can_jog
        with pytest.raises(RigError, match="USB or Bluetooth"):
            r.jog("az", 1)
        with pytest.raises(RigError, match="USB or Bluetooth"):
            orot.measure_axis(r, "az")
        assert not any(x in ("R", "L", "U", "D") for x in c.commands)
    finally:
        server.close()


# ---- measuring a newly built axis ------------------------------------------------------------------
def measure(c, clock, axis):
    return orot.measure_axis(serial_rotor(c), axis, seconds=4.0, sleep=stepped(clock))


def test_measure_confirms_a_correctly_built_axis():
    clock = Clock()
    c = SimController(clock=clock)
    c.cal = 0
    m = measure(c, clock, "az")
    assert m["problem"] == "" and m["same_direction"] and m["commanded"] == pytest.approx(24, abs=1)
    assert m["spd_suggested"] == pytest.approx(26.6667, rel=0.02)
    text = orot.describe_measure(m)
    assert "The scale is right." in text and "APPLY SCALE" not in text
    assert c.p["stall_deg"] == 4.0 and c.fault == "NONE"         # stall detection put back
    assert c.state() == "IDLE"                                   # and it was stopped again


def test_measure_finds_a_wrong_gear_ratio_and_a_backwards_encoder():
    clock = Clock()
    c = SimController(clock=clock)
    c.mech["az_spd"] = 22.2222                                   # built 5:1, firmware assumes 6:1
    c.mech["az_edir"] = -1.0                                     # encoder magnet reads the other way
    # without the tool, the first move ends in a stall fault and no explanation
    r = serial_rotor(c)
    r.goto(90, 0)
    for _ in range(4):
        clock.t += 0.5
        r.position()
    assert r.status()["FAULT"] == "STALL_AZ"
    r.clear_fault()
    m = orot.measure_axis(r, "az", seconds=4.0, sleep=stepped(clock))
    assert m["problem"] == "" and not m["same_direction"]
    assert m["spd_suggested"] == pytest.approx(22.2222, rel=0.02)
    text = orot.describe_measure(m)
    assert "Steps per degree should be about 22." in text and "FLIP ENCODER" in text and "FLIP MOTOR" in text
    assert c.fault == "NONE" and c.p["stall_deg"] == 4.0
    # apply what it found: the axis now moves without stalling, and the encoder agrees
    assert r.set_param("az_spd", round(m["spd_suggested"], 4)).startswith("OK")
    assert r.set_param("az_edir", -1) == "OK az_edir=-1"
    again = orot.measure_axis(r, "az", seconds=4.0, sleep=stepped(clock))
    assert again["same_direction"] and "The scale is right." in orot.describe_measure(again)
    r.goto(200, 0)
    for _ in range(20):
        clock.t += 0.5
        r.position()
    st = r.status()
    assert st["FAULT"] == "NONE" and abs(orot.stat_number(st, "ENCAZ") - orot.stat_number(st, "AZ")) < 0.5


def test_measure_reports_an_axis_that_does_not_turn_and_always_restores_stall_detection():
    clock = Clock()
    c = SimController(clock=clock)
    c.mech["el_spd"] = 1e9                                       # motor not coupled: steps move nothing
    m = measure(c, clock, "el")
    assert "did not see the antenna move" in m["problem"] and "magnet" in orot.describe_measure(m)
    assert c.p["stall_deg"] == 4.0
    # interrupted half way (the link drops): stall detection is still put back
    r = serial_rotor(c)
    calls = {"n": 0}
    real = r.status

    def flaky():
        calls["n"] += 1
        if calls["n"] == 3:
            raise RigError("link lost")
        return real()

    r.status = flaky
    with pytest.raises(RigError, match="link lost"):
        orot.measure_axis(r, "az", seconds=4.0, sleep=stepped(clock))
    assert c.p["stall_deg"] == 4.0 and c.state() == "IDLE"
    # found switched off from some earlier accident: the test does not preserve that
    c.p["stall_deg"] = 400.0
    measure(c, clock, "az")
    assert c.p["stall_deg"] == 4.0
    # a controller that refuses (motors off) is reported, not measured
    c.motors_on = False
    with pytest.raises(orot.Refused):
        measure(c, clock, "az")
    assert c.p["stall_deg"] == 4.0


# ---- through the manager ------------------------------------------------------------------------------
def _direct():
    from PySide6.QtCore import Qt

    return Qt.DirectConnection


@pytest.fixture
def session(monkeypatch):
    made = []

    def make(controller):
        monkeypatch.setattr(rotor_mod, "build_rotor",
                            lambda cfg: orot.OpenRotatorSerial(lambda: SimSerial(controller), settle=0.0))
        m = RotorManager()
        log = {"errors": [], "tools": [], "params": [], "measured": [], "stats": []}
        m.error.connect(log["errors"].append, type=_direct())
        m.toolDone.connect(lambda *a: log["tools"].append(a), type=_direct())
        m.paramsChanged.connect(log["params"].append, type=_direct())
        m.measureDone.connect(log["measured"].append, type=_direct())
        m.statusChanged.connect(log["stats"].append, type=_direct())
        m.connect_rotor({"type": "openrotator"})
        wait(lambda: m.connected and log["stats"], "connect")
        made.append(m)
        return m, log

    yield make
    for m in made:
        m.shutdown()


def wait(cond, what, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out: " + what)


def test_manager_runs_the_setup_tools(session):
    c = SimController()
    m, log = session(c)
    assert m.can_jog
    m.tool("params")
    wait(lambda: log["params"], "settings read")
    assert log["params"][-1]["az_spd"] == 26.6667 and m.params["jog_v"] == 6
    m.tool("set_param", ("batt_min", 0))
    wait(lambda: log["tools"], "set")
    assert log["tools"][-1] == ("set_param", True, "OK batt_min=0")
    wait(lambda: log["params"][-1]["batt_min"] == 0, "settings re-read after a change")
    # jog: starts, the position follows, stops
    m.tool("jog", ("az", 1))
    wait(lambda: m.az >= 3, "jogging")
    m.tool("jog_stop", "az")
    wait(lambda: c.state() == "IDLE", "stopped")
    assert "R" in c.commands and "A" in c.commands
    # the live readout: status as often as asked while the tools are open
    m.set_status_interval(0.5)
    n = len(log["stats"])
    time.sleep(1.6)
    assert len(log["stats"]) - n >= 2
    m.set_status_interval(5.0)
    # a pass in progress: tools refuse, but stopping always works
    m.set_pass_active(True)
    m.tool("set_param", ("jog_v", 2))
    m.tool("jog", ("az", 1))
    wait(lambda: sum("satellite pass" in e for e in log["errors"]) >= 2, "refused during a pass")
    assert c.p["jog_v"] == 6
    m.tool("jog_stop", "")
    wait(lambda: c.commands[-1] in ("S", "$STAT", "C2") and "S" in c.commands, "stop allowed")
    m.set_pass_active(False)
    # a refused jog says why
    c.motors_on = False
    m.tool("jog", ("el", 1))
    wait(lambda: "Rotator motors are off." in log["errors"], "refusal reason")


def test_manager_measures_an_axis(session):
    c = SimController()
    c.mech["el_spd"] = 44.4444                                   # elevation geared 10:1, not 5:1
    m, log = session(c)
    m.tool("measure", "el")
    wait(lambda: log["measured"], "measurement", timeout=12.0)
    result = log["measured"][0]
    assert result["axis"] == "el" and result["spd_suggested"] == pytest.approx(44.4444, rel=0.05)
    assert c.p["stall_deg"] == 4.0 and m.connected
    assert len(log["stats"]) >= 6                                # the readout stayed alive during it


# ---- the firmware loader ----------------------------------------------------------------------------------
def test_ready_built_image_matches_the_source_in_this_folder():
    image = fwloader.load_image()
    assert image.version == orot.bundled_version() == "1.2.0" and image.chip == "ESP32"
    source = orot.firmware_path().read_bytes()
    assert image.source_sha256 == hashlib.sha256(source).hexdigest(), \
        "firmware/OpenRotator/OpenRotator.ino has changed since firmware/prebuilt was built: rebuild it"
    regions = image.regions()
    assert [addr for addr, _ in regions] == [0x1000, 0xE000]
    boot, rest = regions[0][1], regions[1][1]
    assert boot[0] == 0xE9 and rest[0x2000] == 0xE9              # bootloader, and the program at 0x10000
    assert 0x1000 + len(boot) <= fwloader.NVS[0]                 # nothing is written over the settings area
    assert b"OpenRotator" in rest and b"1.2.0" in rest and len(rest) > 400_000
    assert image.links.startswith("USB, Bluetooth and WiFi")     # what the source has switched on
    flags = dict(line.split()[1:3] for line in source.decode("utf-8").splitlines() if line.startswith("#define USE_"))
    assert flags == {"USE_BLUETOOTH": "1", "USE_WIFI": "1", "USE_ETHERNET": "0"}
    app = image.app()                                            # the program alone, for an update over a link
    assert image.over_link and app[0] == 0xE9 and len(app) == image.app_size <= 0x1E0000
    assert rest[0x2000:0x2000 + len(app)] == app and hashlib.md5(app).hexdigest() == image.app_md5


def test_damaged_or_missing_image_is_refused(tmp_path):
    with pytest.raises(fwloader.LoaderError, match="no ready-built firmware"):
        fwloader.load_image(tmp_path)
    good = fwloader.load_image()
    (tmp_path / "fw.bin").write_bytes(good.data[:-1] + b"\x00")
    manifest = {"version": "1.1.1", "chip": "ESP32", "file": "fw.bin", "sha256": hashlib.sha256(good.data).hexdigest()}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(fwloader.LoaderError, match="does not match its manifest"):
        fwloader.load_image(tmp_path)
    (tmp_path / "fw.bin").write_bytes(b"not firmware" * 9000)
    manifest["sha256"] = hashlib.sha256((tmp_path / "fw.bin").read_bytes()).hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(fwloader.LoaderError, match="not an ESP32 flash image"):
        fwloader.load_image(tmp_path)


class FakeBoard:
    """Stands in for the ESP32 and esptool. `auto` boards enter loading mode by themselves;
    the others only while BOOT is held (after `boot_after` resets)."""

    NORMAL = b"ets Jul 29 2019\r\nrst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n"
    DOWNLOAD = b"rst:0x1 (POWERON_RESET),boot:0x3 (DOWNLOAD_BOOT(UART0/UART1/SDIO_REI_REO_V2))\r\nwaiting for download\r\n"

    def __init__(self, auto=True, boot_after=None, chip="ESP32", silent=False, fail_write=False, answers=True):
        self.auto, self.boot_after, self.chip, self.silent = auto, boot_after, chip, silent
        self.fail_write, self.answers = fail_write, answers
        self.resets = 0
        self.calls = []
        self.flash = {}
        self.reporter = None

    def boot_message(self, port):
        self.resets += 1
        if self.silent:
            return b""
        if self.auto or (self.boot_after is not None and self.resets > self.boot_after):
            return self.DOWNLOAD
        return self.NORMAL

    def connect(self, port, reporter):
        self.calls.append("connect")
        return self.chip

    def prepare(self):
        self.calls.append("prepare")

    def set_reporter(self, reporter):
        self.reporter = reporter

    def erase(self, address, size):
        self.calls.append(("erase", address, size))

    def write(self, address, data):
        if self.fail_write:
            raise RuntimeError("Packet content transfer stopped")
        self.reporter.progress(0.5)
        self.flash[address] = bytes(data)
        self.calls.append(("write", address, len(data)))

    def reset(self):
        self.calls.append("reset")

    def close(self):
        self.calls.append("close")

    def running_version(self, port, timeout=15.0):
        return "OpenRotator 1.1.1" if self.answers else ""


class Collect(fwloader.Reporter):
    def __init__(self):
        self.steps, self.fractions, self.boot = [], [], []

    def step(self, text):
        self.steps.append(text)

    def progress(self, fraction):
        self.fractions.append(fraction)

    def need_boot(self, on):
        self.boot.append(on)


def load(board, **kw):
    rep = Collect()
    kw.setdefault("sleep", lambda s: None)
    return fwloader.flash("COM9", fwloader.load_image(), reporter=rep, backend=board, **kw), rep


def test_loader_updates_a_board_and_keeps_its_settings():
    board = FakeBoard(auto=True)
    version, rep = load(board)
    assert version == "OpenRotator 1.1.1"
    image = fwloader.load_image()
    assert board.calls == ["connect", "prepare", ("write", 0x1000, len(image.regions()[0][1])),
                           ("write", 0xE000, len(image.regions()[1][1])), "reset", "close"]
    assert not any(c[0] == "erase" for c in board.calls if isinstance(c, tuple))     # settings untouched
    assert all(not (addr < 0xE000 and addr + len(blob) > 0x9000) for addr, blob in board.flash.items())
    assert board.flash[0xE000][0x2000:] == image.data[0x10000:]                  # the program, byte for byte
    assert rep.boot == [False] and rep.steps[-1] == "Done. The controller is running OpenRotator 1.1.1."
    assert rep.fractions[0] == 0.0 and rep.fractions[-1] == 1.0
    assert rep.fractions == sorted(rep.fractions) and 0.0 < rep.fractions[1] < 0.1       # small part first, scaled


def test_loader_erases_settings_only_when_asked():
    board = FakeBoard()
    load(board, keep_settings=False)
    assert board.calls[2] == ("erase", 0x9000, 0x5000) and board.calls[3][0] == "write"


def test_loader_asks_for_the_boot_button_when_the_board_needs_it():
    board = FakeBoard(auto=False, boot_after=5)                  # held after a few seconds
    version, rep = load(board)
    assert version == "OpenRotator 1.1.1" and board.resets == 6
    assert rep.boot == [True, False]
    assert any(s.startswith("HOLD THE BOOT BUTTON") for s in rep.steps)
    assert "You can let go of BOOT." in " ".join(rep.steps)


def test_loader_gives_up_cleanly_without_touching_the_board():
    for board, words in ((FakeBoard(auto=False), "never entered its loading mode"),
                         (FakeBoard(silent=True), "Nothing came back from COM9")):
        with pytest.raises(fwloader.LoaderError, match=words) as e:
            load(board, boot_wait=0.05, sleep=time.sleep)
        assert "Nothing was changed" in str(e.value) and board.calls == []
    board = FakeBoard(auto=False)
    with pytest.raises(fwloader.LoaderError, match="Cancelled"):
        load(board, cancelled=lambda: board.resets >= 3)
    assert board.calls == [] and board.resets == 3
    with pytest.raises(fwloader.LoaderError, match="choose the COM port"):
        fwloader.flash("", fwloader.load_image(), backend=FakeBoard())


def test_loader_refuses_the_wrong_kind_of_chip():
    board = FakeBoard(chip="ESP32-S3")
    with pytest.raises(fwloader.LoaderError, match="This board is an ESP32-S3") as e:
        load(board)
    assert "Nothing was changed" in str(e.value)
    assert board.calls == ["connect", "close"] and board.flash == {}


def test_loader_reports_a_failed_write_and_a_silent_controller():
    board = FakeBoard(fail_write=True)
    with pytest.raises(fwloader.LoaderError, match="Loading failed: Packet content transfer stopped") as e:
        load(board)
    assert "run the loader again" in str(e.value) and board.calls[-1] == "close"
    board = FakeBoard(answers=False)
    with pytest.raises(fwloader.LoaderError, match="did not answer afterwards"):
        load(board)
    assert "reset" in board.calls
