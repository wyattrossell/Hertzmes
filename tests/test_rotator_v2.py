"""Open Rotator V2 (the carrier board: MT6701 encoders, GPS, IMU, battery monitor; firmware 2.x).

What can be tested with no board: that the firmware source says what the program expects,
that the two boards' firmwares are never mixed up, the telemetry line and the port it is
pushed on, and what Hertzmes does with it (position, clock, words). Everything runs against
the pretend V2 controller; nothing touches a serial port or a real network."""
import json
import re
import time
from pathlib import Path

import pytest

from hertzmes import fwloader, openrotator as orot, rotor as rotor_mod, rotor_tlm, timesync
from hertzmes.openrotator_sim import SimController, SimSerial, SimTcpServer
from hertzmes.openrotator_sim2 import SimControllerV2, SimTlmServer
from hertzmes.rig.base import RigError
from hertzmes.rig.transport import TcpTransport
from hertzmes.rotor import RotorManager

ROOT = Path(__file__).resolve().parent.parent
INO = ROOT / "firmware" / "OpenRotatorV2" / "OpenRotatorV2.ino"


def _direct():
    from PySide6.QtCore import Qt

    return Qt.DirectConnection


def wait(cond, what, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out: " + what)


def serial_rotor(c):
    r = orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0)
    r.open()
    return r


# ---- the firmware source ------------------------------------------------------------------------------
def test_the_v2_firmware_is_its_own_sketch_and_the_v1_one_is_untouched():
    ino = INO.read_text(encoding="utf-8")
    assert orot.bundled_version(board=2) == "2.0.0" and orot.bundled_version().startswith("1.")
    assert orot.firmware_path(2) == INO and orot.firmware_path().name == "OpenRotator.ino"
    v1 = orot.firmware_path().read_text(encoding="utf-8")
    assert "AS5600" in v1 and "MT6701" not in v1 and "TLM_PORT" not in v1
    # the hardware as the builder described it
    for text in ("#define PIN_AZ_STEP  25", "#define PIN_AZ_DIR   26", "#define PIN_EL_STEP  27",
                 "#define PIN_EL_DIR   14", "#define PIN_DRV_EN   13", "#define PIN_AZ_SDA   21",
                 "#define PIN_AZ_SCL   22", "#define PIN_EL_SDA   32", "#define PIN_EL_SCL   33",
                 "#define PIN_GPS_RX   16", "#define PIN_GPS_TX   17", "#define PIN_GPS_PPS   4",
                 "#define PIN_IMU_INT  35", "#define PIN_IMU_RST  23", "#define PIN_LED       5",
                 "#define MT6701_ADDR   0x06", "#define INA226_ADDR   0x40", "#define TLM_PORT      4534",
                 "#define ROTCTLD_PORT  4533", "{0x4A, 0x4B}", "Serial.begin(9600)", '"12345678"',
                 "rgbLedWrite(PIN_LED", "imu.begin(addr, Wire, PIN_IMU_INT, PIN_IMU_RST)", "Wire1.beginTransmission"):
        assert text in ino, text
    for gone in ("ETH.begin", "W5500", "PIN_BATT", "AS5600_ADDR", "$ETH\")"):
        assert gone not in ino, gone
    # nothing nobody asked for on the control links: every print is an answer to a line that came in
    assert "Serial.print" not in ino and "Serial.println" not in ino
    lib = (INO.parent / "src" / "bno08x" / "SparkFun_BNO08x_Arduino_Library.cpp").read_text(encoding="utf-8", errors="replace")
    assert '// Serial.println(F("I2C address found"));' in lib
    assert not [line for line in lib.splitlines()
                if "Serial.print" in line and not line.lstrip().startswith("//") and "I2C address found" in line]


def test_the_pretend_controller_has_the_firmware_s_settings_in_its_order():
    ino = INO.read_text(encoding="utf-8")
    table = ino[ino.index("static Param P[P_COUNT] = {"):ino.index("// ------------------------------------------------------------------- state")]
    names = re.findall(r'\{"([a-z_]+)",\s*([^,]+),', table)
    c = SimControllerV2()
    assert tuple(n for n, _ in names) == c.names() and len(names) == 36
    assert "batt_min" not in c.names()
    for name, text in names:
        want = float(int(text, 16)) if text.strip().startswith("0x") else float(text.strip().rstrip("f"))
        assert c._DEFAULT[name] == pytest.approx(want), name
    v1_only = set(orot.PARAM_HELP) - {"batt_min"}
    assert set(c.names()) == v1_only | set(orot.PARAM_HELP_V2)            # every one has its words for the operator
    assert set(orot.COLOUR_PARAMS) <= set(orot.PARAM_HELP_V2)
    assert c.gs232("$VER") == b"OpenRotator 2.0.0\r\n"
    assert c.gs232("$GET").decode().split("\r\n")[0] == "az_spd=124.44"
    assert b"led_fault=16711680" in c.gs232("$GET")                       # a colour in full, not 1.67117e+07
    assert c.gs232("$SET led_fault 255") == b"OK led_fault=255\r\n"
    assert c.gs232("$ETH OFF") == b"ERR unknown - try $HELP\r\n"


def test_the_telemetry_line_has_the_keys_the_firmware_writes():
    ino = INO.read_text(encoding="utf-8")
    line = SimControllerV2().tlm()
    def keys(d, prefix=""):
        for k, v in d.items():
            yield k
            if isinstance(v, dict):
                yield from keys(v)
    for key in keys(line):
        assert f'\\"{key}\\":' in ino, key
    assert '"enc_az", "enc_el", "imu", "ina226", "gps", "stall_az", "stall_el", "batt_cut"' in ino
    assert set(rotor_tlm.FAULT_WORDS) == {"enc_az", "enc_el", "imu", "ina226", "gps", "stall_az", "stall_el", "batt_cut"}
    assert '\\"batt_low\\"' in ino and "batt_low" in rotor_tlm.WARN_WORDS


def test_the_ready_built_v2_image_was_made_from_this_source():
    import hashlib

    manifest = json.loads((ROOT / "firmware" / "prebuilt_v2" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "2.0.0" and manifest["family"] == 2 and manifest["update_over_link"]
    assert manifest["source_sha256"] == hashlib.sha256(INO.read_bytes()).hexdigest(),         "OpenRotatorV2.ino changed since the image was built: compile it and run devtools/make_prebuilt.py ... OpenRotatorV2"
    assert manifest["app_size"] < 1966080                        # it fits its program slot


# ---- two boards, two firmwares ---------------------------------------------------------------------------
def test_each_board_is_only_ever_offered_its_own_firmware():
    assert orot.family("OpenRotator 1.2.1") == 1 and orot.family("OpenRotator 2.0.0") == 2
    assert orot.family("") == 1 and orot.family("2.4") == 2
    one, two = fwloader.load_image(), fwloader.load_image(family=2)
    assert one.family == 1 and one.version.startswith("1.") and two.family == 2 and two.version == "2.0.0"
    assert one.path.parent.name == "prebuilt" and two.path.parent.name == "prebuilt_v2"
    assert b"OpenRotator" in two.app() and b"2.0.0" in two.app() and two.over_link
    # a V2 controller is never told it is older than the V1 firmware, nor the other way about
    assert orot.firmware_notice("OpenRotator 2.0.0", "1.2.1") == ""
    assert orot.firmware_notice("OpenRotator 1.2.1", "2.0.0") == ""
    assert "includes 2.0.1" in orot.firmware_notice("OpenRotator 2.0.0", "2.0.1")
    assert orot.notice_for("OpenRotator 2.0.0") == "" and orot.notice_for("OpenRotator 1.0.0") != ""
    assert "OpenRotatorV2.ino" in orot.firmware_notice("OpenRotator 2.0.0", "2.5.0")


def test_an_update_over_the_link_sends_the_board_s_own_firmware(monkeypatch):
    c = SimControllerV2()
    monkeypatch.setattr(rotor_mod, "build_rotor", lambda cfg: serial_rotor(c))
    m = RotorManager()
    tools = []
    m.toolDone.connect(lambda *a: tools.append(a), type=_direct())
    try:
        m.connect_rotor({"type": "openrotator", "or_link": "bt"})
        wait(lambda: m.connected, "connect")
        m.tool("fw_update")
        wait(lambda: tools, "update", timeout=60)
        name, ok, text = tools[-1]
        assert ok and len(c.updates) == 1 and c.updates[0] == fwloader.load_image(family=2).app(), text
        assert c.updates[0] != fwloader.load_image().app()
    finally:
        m.shutdown()


# ---- the telemetry line ------------------------------------------------------------------------------------
FROM_FIRMWARE = ('{"t":"tlm","fw":"2.0.0","name":"Rotator-C4FC","up":4521,"state":"IDLE","cal":3,"az":181.3,'
                 '"azu":181.3,"el":22.0,"taz":181.3,"tel":22.0,"enc":{"az":"ok","el":"missing","azd":181.2,"eld":0.0},'
                 '"gps":{"ok":1,"fix":1,"sats":11,"lat":37.128912,"lon":-84.083341,"alt":381.4,"hdop":0.8,'
                 '"utc":"2026-12-06T21:03:05.123Z","pps":1,"age":0.4},'
                 '"imu":{"ok":1,"hdg":271.4,"roll":0.6,"pitch":-1.2,"acc":2,"accdeg":4.5},'
                 '"batt":{"ok":1,"v":13.42,"a":-1.250,"w":-16.78,"soc":14,"chg":0,"low":1,"cut":0},'
                 '"clients":2,"faults":["enc_el"],"warn":["batt_low"]}')


def test_a_line_is_read_and_put_into_words():
    t = rotor_tlm.parse(FROM_FIRMWARE, stamp=1796590985.0)
    assert (t.fw, t.name, t.up, t.state, t.cal, t.az, t.el) == ("2.0.0", "Rotator-C4FC", 4521, "IDLE", 3, 181.3, 22.0)
    assert (t.enc_az, t.enc_el, t.clients) == ("ok", "missing", 2)
    assert t.gps_ok and t.fix and t.sats == 11 and t.lat == 37.128912 and t.lon == -84.083341 and t.alt == 381.4
    assert t.utc == pytest.approx(1796590985.123) and t.pps and t.clock_offset == pytest.approx(0.123)
    assert t.imu_ok and t.heading == 271.4 and t.imu_acc == 2 and t.roll == 0.6 and t.pitch == -1.2
    assert t.batt_ok and t.volts == 13.42 and t.amps == -1.25 and t.soc == 14 and t.low and not t.cut and not t.charging
    assert t.faults == ["enc_el"] and t.warn == ["batt_low"]
    assert rotor_tlm.gps_text(t) == "GPS: 37.12891° N  84.08334° W  381 m  (11 satellites)"
    assert rotor_tlm.time_text(t) == "GPS time: 2026-12-06 21:03:05 UTC  (on the pulse)"
    assert rotor_tlm.heading_text(t) == "Heading: 271° magnetic   accuracy medium   roll +0.6°  pitch -1.2°"
    assert "= 265° TRUE  (declination 6.2° W)" in rotor_tlm.heading_text(t, -6.2)
    assert rotor_tlm.battery_text(t) == "Battery: 13.42 V  about 14 %  drawing 1.25 A (16.8 W)  LOW"
    assert rotor_tlm.fault_text(t) == ("elevation encoder not answering (elevation is running on its step count); "
                                       "battery low")
    assert rotor_tlm.summary(t, -6.2) == "13.4 V 14% LOW   hdg 265° true   GPS 11 sat   FAULT: enc_el, batt_low"


def test_what_is_not_answering_loses_its_numbers_and_junk_is_not_telemetry():
    d = json.loads(FROM_FIRMWARE)
    d["gps"].update(ok=0, fix=0, utc="")
    d["imu"]["ok"] = 0
    d["batt"]["ok"] = 0
    d["faults"] = ["gps", "imu", "ina226"]
    t = rotor_tlm.parse(json.dumps(d))
    assert not t.gps_ok and not t.fix and t.lat is None and t.utc is None and t.clock_offset is None
    assert not t.imu_ok and t.heading is None and not t.batt_ok and t.volts is None
    assert rotor_tlm.gps_text(t) == "GPS: not answering" and rotor_tlm.time_text(t) == "GPS time: none yet"
    assert rotor_tlm.heading_text(t, -6.0) == "Heading: sensor not answering"
    assert rotor_tlm.battery_text(t) == "Battery: monitor not answering"
    assert rotor_tlm.summary(t).startswith("no GPS   FAULT: gps, imu, ina226")
    d = json.loads(FROM_FIRMWARE)
    d["gps"].update(fix=0)                                       # receiver alive, no fix yet: time may still be there
    t = rotor_tlm.parse(json.dumps(d))
    assert t.gps_ok and not t.fix and t.lat is None and rotor_tlm.gps_text(t) == "GPS: no fix yet (11 satellites)"
    d["gps"].update(fix=1, lat=137.0)                            # nonsense is not a place
    assert rotor_tlm.parse(json.dumps(d)).lat is None
    d = json.loads(FROM_FIRMWARE)
    d["batt"].update(a=1.4, w=18.8, chg=1, low=0)
    d["warn"] = []
    assert "charging at 1.40 A" in rotor_tlm.battery_text(rotor_tlm.parse(json.dumps(d)))
    for junk in ("", "?>", "ERR unknown - try $HELP", "STATE=IDLE FAULT=NONE", "{", '{"t":"ack","ok":1}', "[1,2]",
                 '{"t":"settings","az_spd":124.44}'):
        assert rotor_tlm.parse(junk) is None, junk


def test_the_line_can_be_asked_for_on_either_kind_of_link():
    c = SimControllerV2()
    c.gps_time = lambda: time.time() + 4.0
    r = serial_rotor(c)
    t = r.telemetry()
    assert t.fw == "2.0.0" and t.fix and c.commands[-1] == "$TLM" and t.clock_offset == pytest.approx(4.0, abs=0.1)
    r.close()
    server = SimTcpServer(c)
    tcp = orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", server.port))
    tcp.open()
    try:
        assert tcp.telemetry().heading == 100.0
        lines = tcp.scan()
        assert lines[0].startswith("I2C bus0") and "06 4B" in lines[0] and "06 40" in lines[1] and len(lines) == 7
        assert tcp.encoders()["az"] == {"ok": True, "raw": 0.0, "plain": True}
        assert orot.enc_verdict(tcp.encoders()["az"])[:2] == ("ANSWERING", "good")
        w = orot.EncWatch()
        for a in range(0, 365, 5):
            w.add({"ok": True, "raw": float(a % 360), "plain": True})
        assert w.text() == "A whole turn seen: the angle went all the way round."
    finally:
        tcp.close()
        server.close()
    old = serial_rotor(SimController())                          # a V1 controller has no such thing
    with pytest.raises(RigError, match="no telemetry"):
        old.telemetry()
    old.close()


def test_the_telemetry_port_pushes_lines_and_takes_settings():
    c = SimControllerV2()
    srv = SimTlmServer(c, period=0.05)
    got, states = [], []
    reader = rotor_tlm.TlmReader("127.0.0.1", srv.port, on_tlm=got.append, on_state=states.append)
    reader.start()
    try:
        wait(lambda: len(got) >= 3, "pushed lines")
        assert reader.connected and states == [True] and got[0].fw == "2.0.0" and got[-1].fix
        assert reader.send({"set": {"batt_warn": 14.2, "led_bright": 12}})
        wait(lambda: c.p["batt_warn"] == 14.2 and c.p["led_bright"] == 12, "settings changed by JSON")
        assert json.loads(c.tlm_command('{"get":"settings"}'))["led_fault"] == 16711680
        assert json.loads(c.tlm_command('{"set":{"nonsense":1}}')) == {"t": "ack", "ok": 0,
                                                                         "err": "no such setting ($GET lists them)"}
        assert json.loads(c.tlm_command("what")) == {"t": "ack", "ok": 0, "err": "not understood"}
        srv.close()                                              # the controller goes away
    finally:
        reader.stop()
        srv.close()
    assert not reader.send({"cmd": "clear"})


# ---- the manager -------------------------------------------------------------------------------------------
def test_the_manager_asks_on_a_serial_link_and_drops_it_on_disconnect(monkeypatch):
    c = SimControllerV2()
    monkeypatch.setattr(rotor_mod, "build_rotor", lambda cfg: serial_rotor(c))
    m = RotorManager()
    seen, errors = [], []
    m.telemetryChanged.connect(seen.append, type=_direct())
    m.error.connect(errors.append, type=_direct())
    try:
        m.connect_rotor({"type": "openrotator", "or_link": "bt"})
        wait(lambda: m.connected and seen, "telemetry")
        assert m.has_telemetry and m._tlm_reader is None and m._tlm_every == 1.0
        assert seen[-1].volts == 15.8 and m.tlm is seen[-1]
        c.batt = 13.0
        wait(lambda: seen[-1].low, "the next line")
        tools = []
        m.toolDone.connect(lambda *a: tools.append(a), type=_direct())
        m.tool("scan")
        wait(lambda: tools, "scan")
        assert tools[-1][0] == "scan" and tools[-1][1] and "I2C bus1" in tools[-1][2]
        m.disconnect_rotor()
        wait(lambda: not m.connected, "disconnect")
        assert seen[-1] is None and m.tlm is None and not m.has_telemetry and not errors
    finally:
        m.shutdown()


def test_a_usb_cable_is_asked_less_often_and_a_v1_controller_not_at_all(monkeypatch):
    c = SimControllerV2()
    monkeypatch.setattr(rotor_mod, "build_rotor", lambda cfg: serial_rotor(c))
    m = RotorManager()
    try:
        m.connect_rotor({"type": "openrotator", "or_link": "usb"})
        wait(lambda: m.connected and m.tlm is not None, "telemetry")
        assert m._tlm_every == 3.0                               # a line is over half a second at 9600 baud
    finally:
        m.shutdown()
    v1 = SimController()
    monkeypatch.setattr(rotor_mod, "build_rotor", lambda cfg: serial_rotor(v1))
    m = RotorManager()
    try:
        m.connect_rotor({"type": "openrotator", "or_link": "bt"})
        wait(lambda: m.connected, "connect")
        time.sleep(1.3)
        assert not m.has_telemetry and m.tlm is None and "$TLM" not in v1.commands
    finally:
        m.shutdown()


def test_on_a_network_link_the_port_pushes_and_the_manager_stops_asking(monkeypatch):
    c = SimControllerV2()
    control, port = SimTcpServer(c), SimTlmServer(c, period=0.2)
    monkeypatch.setattr(rotor_mod, "build_rotor",
                        lambda cfg: orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", control.port)))
    m = RotorManager()
    seen = []
    m.telemetryChanged.connect(seen.append, type=_direct())
    try:
        m.connect_rotor({"type": "openrotator", "or_link": "wifi", "or_host_wifi": f"127.0.0.1:{control.port}",
                         "or_tlm_port": port.port})
        wait(lambda: m.connected and len(seen) >= 4, "pushed telemetry")
        assert m._tlm_reader is not None and m._tlm_reader.connected and port.clients == 1
        assert "$TLM" not in c.commands                          # the port is enough: nothing is asked for besides
        port.close()                                             # the port goes quiet: ask on the control link instead
        wait(lambda: "$TLM" in c.commands, "falls back to asking", timeout=8)
    finally:
        m.shutdown()
        control.close()
        port.close()


# ---- position and clock from the rotator's GPS -------------------------------------------------------------
class FakeCtx:
    def __init__(self, **settings):
        self.values = {"grid": "EM77", "time_source": "system", "rotor_gps_position": False, **settings}
        self.settings = self
        self.said = []

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def info(self, text):
        self.said.append(text)

    error = info


@pytest.fixture
def clock():
    was = (timesync.clock.offset, timesync.clock.source)
    yield timesync.clock
    timesync.clock.set(*was)


def test_the_rotator_s_gps_gives_position_and_time_only_when_asked_to(clock):
    from hertzmes.ui.time_ui import SOURCE_NAMES, SOURCE_TAGS, TimeManager

    assert SOURCE_NAMES["rotator"] == "ROTATOR GPS" and SOURCE_TAGS["rotator"] == "ROT"
    ctx = FakeCtx()
    tm = TimeManager(ctx)
    t = rotor_tlm.parse(FROM_FIRMWARE, stamp=1796590982.0)       # this computer is 3.123 s behind the GPS
    tm.feed_rotator(t)
    tm.feed_rotator(None)
    assert tm.gps_fix is None and ctx.values["grid"] == "EM77" and clock.source != "rotator"      # nothing asked for
    ctx.set("rotor_gps_position", True)
    tm.feed_rotator(t)
    assert tm.gps_fix == (37.128912, -84.083341) and ctx.values["grid"] == "EM77wd"
    assert ctx.said == ["Station position from the rotator's GPS: EM77wd."]
    tm.feed_rotator(t)
    assert len(ctx.said) == 1                                    # said once, not every second
    assert clock.source != "rotator"
    tm.use_rotator()
    assert ctx.values["time_source"] == "rotator" and "Waiting" in tm.status
    tm.feed_rotator(t)
    assert clock.source == "rotator" and clock.offset == pytest.approx(3.123) and "counted from the GPS pulse" in tm.status
    # one answer that came late on the link does not move the clock: the middle of the last five is used
    for stamp in (1796590982.0, 1796590982.0, 1796590980.5, 1796590982.01):
        tm.feed_rotator(rotor_tlm.parse(FROM_FIRMWARE, stamp=stamp))
    assert clock.offset == pytest.approx(3.123, abs=0.02)
    no_time = json.loads(FROM_FIRMWARE)
    no_time["gps"]["utc"] = ""
    tm.feed_rotator(rotor_tlm.parse(json.dumps(no_time)))
    assert "no time yet" in tm.status and clock.source == "rotator"
    tm.use_system()
    assert clock.source == "system" and clock.offset == 0.0
