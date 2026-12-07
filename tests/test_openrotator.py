"""Open Rotator against the pretend controller in hertzmes/openrotator_sim.py.

The simulator follows firmware/OpenRotator/OpenRotator.ino; no controller running that
firmware had been connected when these were written.
"""
import time

import pytest

from hertzmes import openrotator as orot
from hertzmes import rotor as rotor_mod
from hertzmes.openrotator_sim import BOOT_JUNK, SimController, SimSerial, SimTcpServer
from hertzmes.rig.base import RigError
from hertzmes.rotor import Gs232Rotor, RotctldRotor, RotorManager, build_rotor


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def server():
    made = []

    def make(controller):
        s = SimTcpServer(controller)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def serial_rotor(controller, junk=False, settle=0.0, sleeps=None):
    port = SimSerial(controller, boot_junk=junk)
    r = orot.OpenRotatorSerial(lambda: port, settle=settle,
                               sleep=(sleeps.append if sleeps is not None else time.sleep))
    return r, port


def tcp_rotor(controller, server):
    s = server(controller)
    from hertzmes.rig.transport import TcpTransport

    return orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", s.port))


def both_links(controller, server):
    return [("serial", serial_rotor(controller)[0]), ("tcp", tcp_rotor(controller, server))]


# ---- connecting on each link -----------------------------------------------------------------
def test_usb_and_bluetooth_wait_then_flush_before_the_first_command(monkeypatch):
    for link in ("usb", "bt"):
        c = SimController()
        opened, sleeps = [], []

        def fake_serial(port, baud, c=c):
            opened.append((port, baud))
            return SimSerial(c, boot_junk=True)

        monkeypatch.setattr("hertzmes.rig.transport.SerialTransport", fake_serial)
        r = build_rotor({"type": "openrotator", "or_link": link, f"or_port_{link}": "COM7"})
        assert isinstance(r, orot.OpenRotatorSerial) and isinstance(r, Gs232Rotor)
        r._sleep = sleeps.append
        c.azu, c.el = 123.0, 45.0
        c.tazu, c.tel = 123.0, 45.0
        r.open()
        assert opened == [("COM7", 9600)]
        assert sleeps == [2.0]                                   # waited for the ESP32 to restart
        assert r.t.flushed_before_first_write is True            # boot text thrown away, then the first command
        # the controller answered the first command with "?>" (junk in its own input); asked again
        assert r.t.writes[:2] == [b"C2\r", b"C2\r"] and c.commands == ["C2"]
        assert r.position() == (123.0, 45.0)
        assert r.version() == "OpenRotator 1.2.1"


def test_boot_junk_would_break_a_port_opened_without_the_flush():
    """Why the flush matters: the same junk, read as a reply, is not a position."""
    assert Gs232Rotor._AZEL.search(BOOT_JUNK) is None


def test_serial_port_never_raises_dtr_or_rts(monkeypatch):
    """Raising either line resets an ESP32. Both must be low before the port is opened."""
    import serial

    events = []

    class Recorder:
        def __init__(self):
            object.__setattr__(self, "in_waiting", 0)

        def __setattr__(self, name, value):
            events.append((name, value))
            object.__setattr__(self, name, value)

        def open(self):
            events.append(("open", None))

        def reset_input_buffer(self):
            events.append(("flush", None))

        def close(self):
            pass

    monkeypatch.setattr(serial, "Serial", Recorder)
    from hertzmes.rig.transport import SerialTransport

    SerialTransport("COM7", 9600)
    names = [e[0] for e in events]
    assert ("dtr", False) in events and ("rts", False) in events
    assert names.index("dtr") < names.index("open") and names.index("rts") < names.index("open")
    assert ("dtr", True) not in events and ("rts", True) not in events
    assert ("baudrate", 9600) in events


@pytest.mark.parametrize("link", ["wifi", "eth"])
def test_wifi_and_ethernet_use_rotctld(link, server):
    c = SimController(version="1.2.0")
    s = server(c)
    c.azu = c.tazu = 200.25
    c.el = c.tel = 33.5
    r = build_rotor({"type": "openrotator", "or_link": link, f"or_host_{link}": s.address})
    assert isinstance(r, orot.OpenRotatorTcp) and isinstance(r, RotctldRotor)
    r.open()
    assert r.position() == (200.25, 33.5)                       # two decimals come through
    assert r.version() == "OpenRotator 1.2.0" and c.commands[-1] == "_"
    r.goto(10.04, 20)
    assert c.commands[-1] == "P 10.0 20.0"
    r.stop()
    assert c.commands[-1] == "S"
    r.close()


def test_default_addresses_and_missing_port():
    assert orot.DEFAULT_HOSTS == {"wifi": "192.168.4.1:4533", "eth": "169.254.45.33:4533"}
    assert "Rotator-XXXX" in orot.LINK_HELP["wifi"] and "12345678" in orot.LINK_HELP["wifi"]
    with pytest.raises(RigError, match="COM port"):
        build_rotor({"type": "openrotator", "or_link": "usb"})
    with pytest.raises(RigError):
        build_rotor({"type": "openrotator", "or_link": "carrier pigeon"})
    sim = build_rotor({"type": "openrotator", "or_link": "sim"})
    sim.open()
    assert sim.position() == (0.0, 0.0) and sim.sim is not None


def test_existing_rotator_types_are_untouched():
    assert Gs232Rotor.extended is False and RotctldRotor.extended is False
    assert Gs232Rotor.wants_every_target is False
    old = {"type": "rotctld", "port": "", "baud": 9600, "host": "127.0.0.1:4533"}      # settings from before
    assert type(build_rotor(old)) is RotctldRotor
    assert build_rotor({"type": "none"}) is None


# ---- targets -----------------------------------------------------------------------------------
def test_true_bearing_is_sent_with_no_wrap_or_flip(server):
    c = SimController()
    c.azu = c.tazu = 350.0
    for name, r in both_links(c, server):
        r.open()
        r.goto(10, 20)                                           # across north: just the bearing
        assert c.commands[-1] in ("W010 020", "P 10.0 20.0"), name
        r.goto(359.96, 5)                                        # must not go out as 360
        assert c.commands[-1] in ("W000 005", "P 0.0 5.0"), name
        r.goto(725.0, 95)                                        # tidied into range, nothing cleverer
        assert c.commands[-1] in ("W005 090", "P 5.0 90.0"), name
        r.goto(180)                                              # azimuth only: elevation stays put
        assert c.commands[-1] in ("W180 090", "P 180.0 90.0"), name


CAUSES = [
    ("stall", lambda c: setattr(c, "fault", "STALL_AZ"),
     "Rotator fault: STALL_AZ. Clear the obstruction, then press Clear Fault."),
    ("nopower", lambda c: setattr(c, "batt", 8.9), "Rotator battery low or 12 V disconnected."),
    ("motorsoff", lambda c: setattr(c, "motors_on", False), "Rotator motors are off."),
    ("uncal", lambda c: setattr(c, "cal", 1), "Rotator not calibrated. Set north and level."),
]


@pytest.mark.parametrize("name,cause,message", CAUSES)
def test_refused_target_gives_the_reason(name, cause, message, server):
    for link in ("serial", "tcp"):
        c = SimController()
        r = serial_rotor(c)[0] if link == "serial" else tcp_rotor(c, server)
        r.open()
        r.goto(90, 10)                                           # accepted while all is well
        cause(c)
        with pytest.raises(orot.Refused):
            r.goto(120, 10)
        assert orot.refusal_reason(r.status()) == message, link


def test_reasons_are_reported_in_order_of_importance():
    stat = {"FAULT": "ENC_EL", "STATE": "NOPOWER", "CAL": "0"}
    assert orot.refusal_reason(stat).startswith("Rotator fault: ENC_EL.")
    assert orot.refusal_reason({"FAULT": "NONE", "STATE": "NOPOWER", "CAL": "0"}).startswith("Rotator battery")
    assert orot.refusal_reason({"FAULT": "NONE", "STATE": "MOTORSOFF", "CAL": "0"}) == "Rotator motors are off."
    assert "state IDLE" in orot.refusal_reason({"FAULT": "NONE", "STATE": "IDLE", "CAL": "3"})
    assert "unknown" in orot.refusal_reason({})


def test_bad_value_is_not_called_a_refusal(server):
    c = SimController()
    r = tcp_rotor(c, server)
    r.open()
    r.el_max = 500.0                                             # let a silly elevation reach the controller
    with pytest.raises(RigError, match="rejected") as e:
        r.goto(10, 200)
    assert not isinstance(e.value, orot.Refused)
    r.goto(10, 150)                                              # within what it accepts: held at its own limit
    assert c.tel == 90.0


# ---- status ----------------------------------------------------------------------------------------
def test_status_line_is_parsed_tolerantly(server):
    line = ("STATE=IDLE FAULT=NONE CAL=3 AZ=60.1 AZU=60.1 EL=10.0 TAZ=60.1 TEL=10.0 ENCAZ=60.1 "
            "ENCEL=10.0 BATT=12.2V VER=1.0.0")
    st = orot.parse_stat(line)
    assert st["STATE"] == "IDLE" and st["FAULT"] == "NONE" and st["CAL"] == "3" and st["VER"] == "1.0.0"
    assert orot.stat_number(st, "BATT") == 12.2 and orot.stat_number(st, "AZU") == 60.1
    odd = orot.parse_stat("  state=MOVING  NEWKEY=whatever garbage =5 TEMP=41C BATT=abc AZU=-415.5 X= \r\n")
    assert odd["STATE"] == "MOVING" and odd["NEWKEY"] == "whatever" and "GARBAGE" not in odd
    assert orot.stat_number(odd, "BATT") is None and orot.stat_number(odd, "AZU") == -415.5
    assert orot.stat_number(odd, "MISSING") is None and orot.parse_stat("") == {}
    assert orot.describe({}) == ""
    assert orot.describe(st) == "State IDLE   Fault NONE   Battery 12.2 V   Cable azimuth 60.1°"
    c = SimController()
    c.extra_stat = " FUTURE=1 HEAP=20480"
    for name, r in both_links(c, server):
        r.open()
        got = r.status()
        assert got["STATE"] == "IDLE" and got["BATT"] == "12.2V" and got["FUTURE"] == "1", name


def test_controller_plans_north_crossings_itself():
    """Hertzmes only ever sends the true bearing; the turn-counting is the controller's."""
    clock = Clock()
    c = SimController(clock=clock)
    r, _ = serial_rotor(c)
    r.open()

    def run(seconds):
        for _ in range(int(seconds * 2)):
            clock.t += 0.5
            r.position()

    r.goto(350, 10)                                              # a new slew: on the centre turn
    run(15)
    assert orot.stat_number(r.status(), "AZU") == 350.0
    for bearing in (355, 0, 5, 10, 15):                          # a pass crossing north, a target a second
        r.goto(bearing, 10)
        run(1)
    run(3)
    st = r.status()
    assert st["AZ"] == "15.0" and orot.stat_number(st, "AZU") == 375.0      # straight through, not 345 degrees back
    assert [x for x in c.commands if x.startswith("W")][-5:] == ["W355 010", "W000 010", "W005 010",
                                                                 "W010 010", "W015 010"]
    clock.t += 11.0                                              # the pass is over
    r.position()
    r.goto(20, 10)                                               # next slew: back to the centre turn, cable unwound
    run(15)
    st = r.status()
    assert orot.stat_number(st, "AZU") == 20.0 and st["STATE"] == "IDLE"


def test_simulator_uses_the_firmware_s_own_words():
    """The pretend controller must not drift from the firmware it stands in for."""
    from hertzmes import openrotator_sim as sim

    path = orot.firmware_path()
    assert path.is_file(), "firmware/OpenRotator/OpenRotator.ino is missing"
    ino = path.read_text(encoding="utf-8")
    assert orot.bundled_version() == sim.DEFAULT_VERSION == "1.2.1"
    for text in ('"AZ=%03d EL=%03d\\r\\n"', '"?>\\r\\n"', '"%.2f\\n%.2f\\n"', '"RPRT 0\\n"', '"RPRT -1\\n"',
                 '"RPRT -9\\n"', "ERR axis moving or encoder not answering", "ERR bad value",
                 "ERR unknown - try $HELP", "ERR usage: $MOTORS ON|OFF", "STATE=%s FAULT=%s CAL=%d AZ=%.1f AZU=%.1f",
                 "ENCAZ=%.1f ENCEL=%.1f BATT=%.1fV VER=%s", '"az_vmax", 30', '"el_vmax", 15', '"az_min", -180',
                 '"az_max", 540', '"batt_min", 10.0f', '"timeout_s", 5', "REPLAN_IDLE_MS    10000u",
                 "REPLAN_JUMP_DEG   45.0f", "Serial.begin(9600)", "ROTCTLD_PORT  4533",
                 "IPAddress(169, 254, 45, 33)", '"12345678"', '"Rotator-%02X%02X"'):
        assert text in ino, text
    c = SimController()
    assert (c.AZ_SPEED, c.EL_SPEED, c.AZ_MIN, c.AZ_MAX, c.BATT_MIN, c.WATCHDOG_S) == (30, 15, -180, 540, 10.0, 5.0)
    assert c.gs232("$BOGUS") == b"ERR unknown - try $HELP\r\n"
    assert c.gs232("$MOTORS MAYBE") == b"ERR usage: $MOTORS ON|OFF\r\n"
    assert c.gs232("$AZ=400") == b"ERR bad value\r\n" and c.gs232("$north") == b"OK AZ=0.0\r\n"
    assert c.gs232("W500 010") == b"?>\r\n" and c.gs232("M090") == b"" and c.gs232("B") == b"EL=000\r\n"
    assert c.rotctl("P 800 10") == b"RPRT -1\n" and c.rotctl("P abc") == b"RPRT -1\n"


def test_connecting_waits_for_a_controller_that_is_still_starting():
    c = SimController()
    c.azu = c.tazu = 77.0
    port = SimSerial(c, boot_s=1.0)                              # deaf for its first second
    r = orot.OpenRotatorSerial(lambda: port, settle=0.0)
    r.open()
    assert r.position()[0] == 77.0 and len(port.writes) >= 3


# ---- tools ---------------------------------------------------------------------------------------------
def test_tools_on_both_links(server):
    c = SimController()
    for name, r in both_links(c, server):
        r.open()
        c.fault = "STALL_EL"
        assert r.status()["STATE"] == "FAULT"
        assert r.clear_fault() == "OK" and c.fault == "NONE" and c.commands[-1] == "$CLEAR", name
        c.cal = 0
        assert r.set_north(275) == "OK AZ=275.0" and c.commands[-1] == "$AZ=275", name
        assert r.position()[0] == 275.0 and c.cal == 1
        assert r.set_level() == "OK EL=0.0" and c.cal == 3, name
        assert r.motors(False) == "OK" and c.commands[-1] == "$MOTORS OFF" and not c.motors_on
        assert r.status()["STATE"] == "MOTORSOFF"
        assert r.motors(True) == "OK" and c.commands[-1] == "$MOTORS ON" and c.motors_on
        with pytest.raises(RigError):
            r.set_north(360)                                     # caught before anything is sent
        assert c.commands[-1] == "$MOTORS ON"
        r.goto(90, 0)
        assert r.set_north(0).startswith("ERR")                  # the controller's own refusal comes back as it is


# ---- firmware version ------------------------------------------------------------------------------------
def test_versions_compare_by_number_not_by_text():
    assert orot.parse_version("OpenRotator 1.0.0") == (1, 0, 0) and orot.parse_version("2.5") == (2, 5)
    assert orot.parse_version("no digits") is None and orot.parse_version("") is None
    assert orot.version_older("OpenRotator 0.9.9", "1.0.0")
    assert not orot.version_older("OpenRotator 1.0.0", "1.0.0")
    assert not orot.version_older("OpenRotator 1.0.1", "1.0.0")
    assert orot.version_older("1.9.0", "1.10.0") and not orot.version_older("1.10.0", "1.9.0")
    assert not orot.version_older("1.0", "1.0.0") and orot.version_older("1.0", "1.0.1")
    assert not orot.version_older("garbage", "1.0.0")


def test_bundled_version_is_read_from_the_firmware_file(tmp_path):
    ino = tmp_path / "OpenRotator.ino"
    ino.write_text('// OpenRotator\n#include <WiFi.h>\n  #define FW_VERSION "1.2.10"   // shown by $VER\n'
                   '#define OTHER "9.9.9"\n', encoding="utf-8")
    assert orot.bundled_version(ino) == "1.2.10"
    ino.write_text("// no version here\n", encoding="utf-8")
    assert orot.bundled_version(ino) is None
    assert orot.bundled_version(tmp_path / "missing.ino") is None
    assert orot.firmware_path().as_posix().endswith("firmware/OpenRotator/OpenRotator.ino")
    note = orot.firmware_notice("OpenRotator 1.2.9", "1.2.10", ino)
    assert "1.2.9" in note and "1.2.10" in note and str(ino) in note and "Arduino IDE" in note
    assert orot.firmware_notice("OpenRotator 1.2.10", "1.2.10", ino) == ""
    assert orot.firmware_notice("OpenRotator 1.3.0", "1.2.10", ino) == ""
    assert orot.firmware_notice("OpenRotator 1.0.0", None, ino) == ""


# ---- the manager: polling, status, messages ------------------------------------------------------------------
class Session:
    """A RotorManager wired to a pretend controller, with everything it reports collected."""

    def __init__(self, monkeypatch, controller, bundled="1.1.1"):
        self.c = controller
        monkeypatch.setattr(rotor_mod, "build_rotor",
                            lambda cfg: orot.OpenRotatorSerial(lambda: SimSerial(controller), settle=0.0))
        monkeypatch.setattr(orot, "bundled_version", lambda path=None, board=1: bundled)
        self.m = RotorManager()
        self.errors, self.infos, self.stats, self.tools = [], [], [], []
        self.m.error.connect(self.errors.append, type=_direct())
        self.m.info.connect(self.infos.append, type=_direct())
        self.m.statusChanged.connect(self.stats.append, type=_direct())
        self.m.toolDone.connect(lambda *a: self.tools.append(a), type=_direct())
        self.m.connect_rotor({"type": "openrotator"})
        self.wait(lambda: self.m.connected and self.stats, "connect")

    def wait(self, cond, what, timeout=4.0):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timed out: " + what)

    def close(self):
        self.m.shutdown()


def _direct():
    from PySide6.QtCore import Qt

    return Qt.DirectConnection


@pytest.fixture
def session(monkeypatch):
    made = []

    def make(controller=None, bundled="1.1.1"):
        s = Session(monkeypatch, controller or SimController(), bundled)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def test_manager_reports_version_status_and_low_battery(session):
    s = session()
    m = s.m
    assert m.extended and m.wants_every_target and m.version == "OpenRotator 1.2.1" and m.firmware_note == ""
    assert s.stats[0]["STATE"] == "IDLE" and not s.infos and not s.errors
    assert s.c.commands[:3] == ["C2", "$VER", "$STAT"]
    s.c.batt = 10.4
    m._stat_at = 0.0                                               # as if five seconds had gone by
    s.wait(lambda: s.errors, "battery warning")
    assert s.errors == ["Rotator battery is low: 10.4 V."]
    m._stat_at = 0.0
    s.wait(lambda: len(s.stats) >= 3, "another status")
    assert len(s.errors) == 1                                      # said once, not every five seconds
    m.disconnect_rotor()
    s.wait(lambda: not m.connected, "disconnect")
    assert not m.extended and m.status == {} and s.stats[-1] == {}


@pytest.mark.parametrize("controller,bundled,expect", [("0.9.0", "1.0.0", True), ("1.0.0", "1.0.0", False),
                                                       ("1.1.1", "1.0.0", False), ("1.9.0", "1.10.0", True),
                                                       ("1.0.0", None, False)])
def test_manager_firmware_notice(session, controller, bundled, expect):
    s = session(SimController(version=controller), bundled)
    assert bool(s.m.firmware_note) == expect and bool(s.infos) == expect
    if expect:
        assert controller in s.infos[0] and bundled in s.infos[0] and "OpenRotator.ino" in s.infos[0]


@pytest.mark.parametrize("name,cause,message", CAUSES)
def test_manager_says_why_a_target_was_refused(session, name, cause, message):
    s = session()
    cause(s.c)
    before = len(s.stats)
    s.m.goto(120, 10)
    s.wait(lambda: s.errors, "refusal message")
    assert message in s.errors and len(s.stats) > before           # status was read because of the refusal
    assert "$STAT" in s.c.commands[-3:]
    s.m.goto(121, 10)                                              # tracking repeats the target every second...
    s.m.goto(122, 10)
    time.sleep(0.6)
    assert s.errors.count(message) == 1                            # ...the same reason is not shown each time
    assert s.m.connected                                           # and a refusal does not drop the link


def test_manager_tools(session):
    s = session()
    s.c.fault = "STALL_AZ"
    s.m.tool("clear_fault")
    s.wait(lambda: s.tools, "clear fault")
    assert s.tools[-1] == ("clear_fault", True, "OK") and s.c.fault == "NONE"
    s.m.tool("set_north", 90)
    s.wait(lambda: len(s.tools) == 2, "set north")
    assert s.tools[-1] == ("set_north", True, "OK AZ=90.0") and "$AZ=90" in s.c.commands
    s.wait(lambda: s.m.az == 90.0, "position follows")
    s.m.goto(200, 0)
    s.m.tool("set_north", 10)                                      # while it is turning: the controller says no
    s.wait(lambda: len(s.tools) == 3, "set north refused")
    refusal = "ERR axis moving or encoder not answering"
    assert s.tools[-1] == ("set_north", False, refusal) and s.errors[-1] == refusal        # shown verbatim
    s.m.set_pass_active(True)
    s.m.tool("motors", False)
    s.wait(lambda: any("satellite pass" in e for e in s.errors), "blocked during a pass")
    assert s.c.motors_on and "$MOTORS OFF" not in s.c.commands
    s.m.set_pass_active(False)
    s.m.tool("motors", False)
    s.wait(lambda: not s.c.motors_on, "motors off")


def test_position_polling_keeps_the_controller_moving(session):
    """The controller stops if it hears nothing for a while; the 2 Hz poll is what prevents that."""
    c = SimController()
    c.WATCHDOG_S = 1.2                                             # 5 s in the real thing; shortened for the test
    s = session(c)
    s.m.goto(150, 0)                                               # 150 degrees at 30 degrees a second: 5 s
    s.wait(lambda: abs(s.m.az - 150.0) < 0.6, "arrived", timeout=10.0)
    assert not c.timed_out
    polls = [x for x in c.commands if x == "C2"]
    assert len(polls) >= 5 and c.commands.count("$STAT") <= 3      # position often, status seldom
    # and the watchdog itself: silence stops the simulated controller
    quiet = SimController(clock=(clock := Clock()))
    quiet.gs232("W300 000")                                        # ten seconds away
    clock.t += 2.0
    assert quiet.gs232("C2") == b"AZ=060 EL=000\r\n"
    clock.t += 8.0                                                 # nobody talks for eight seconds
    assert quiet.gs232("$STAT").decode().startswith("STATE=TIMEOUT")
    assert quiet.azu == pytest.approx(210.0)                       # ran for the five allowed, then stopped
