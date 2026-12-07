"""Open Rotator firmware 1.2.1: $ENC, what each angle sensor says about its magnet, and the
SENSORS read-out built on it. The lines marked "from the board" are what the user's rotator
answered on 2026-12-06 (both magnets too far from their chips and off centre).

Against the pretend controller only; nothing touches a serial port."""
import time

from hertzmes import openrotator as orot
from hertzmes import rotor as rotor_mod
from hertzmes.openrotator_sim import SimController, SimSerial, SimTcpServer
from hertzmes.rig.base import RigError
from hertzmes.rig.transport import TcpTransport
from hertzmes.rotor import RotorManager

BOARD = "ENC AZ raw=42.98 st=30 agc=128 mag=466 EL raw=284.94 st=30 agc=128 mag=1103"     # from the board
BOARD_LOST = "ENC AZ raw=144.67 st=10 agc=128 mag=152 EL raw=284.94 st=30 agc=128 mag=1101"  # from the board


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


def test_the_firmware_has_the_command_and_says_it_this_way():
    ino = orot.firmware_path().read_text(encoding="utf-8")
    assert '!strcmp(line, "$ENC")' in ino and '" %s raw=%.2f st=%02X agc=%u mag=%u"' in ino
    assert '" %s raw=ERR"' in ino and "0x0B" in ino and "0x1A" in ino and "0x1B" in ino
    assert "$STAT $VER $NET $ENC $GET" in ino                      # it is in $HELP
    assert not orot.version_older(orot.bundled_version(), orot.SENSORS_FROM)


def test_the_answer_is_read_axis_by_axis():
    enc = orot.parse_enc(BOARD)
    assert enc["az"] == {"ok": True, "raw": 42.98, "status": 0x30, "gain": 128, "field": 466}
    assert enc["el"]["raw"] == 284.94 and enc["el"]["field"] == 1103
    dead = orot.parse_enc("ENC AZ raw=ERR EL raw=10.00 st=20 agc=60 mag=1800")
    assert dead["az"] == {"ok": False} and dead["el"]["ok"]
    for junk in ("", "?>", "ERR unknown - try $HELP", "ENC", "ENC AZ raw=1.0 st=20 agc=1 mag=2",
                 "STATE=IDLE FAULT=NONE"):
        assert orot.parse_enc(junk) == {}, junk
    half = orot.parse_enc("ENC AZ raw=1.00 st=zz agc=60 mag=1800 EL raw=2.00 st=20 agc=60")
    assert not half["az"]["ok"] and not half["el"]["ok"]           # a line cut short is not a reading


def test_each_sensor_gets_a_word_and_what_to_do_about_it():
    def word(status, gain, ok=True):
        return orot.enc_verdict({"ok": ok, "raw": 1.0, "status": status, "gain": gain, "field": 900})[0]

    assert word(0x20, 64) == "GOOD"
    assert word(0x20, 32) == "GOOD" and word(0x20, 96) == "GOOD"
    assert word(0x20, 110) == "USABLE" and word(0x20, 12) == "USABLE"
    assert "closer" in orot.enc_verdict({"ok": True, "raw": 1, "status": 0x20, "gain": 110, "field": 9})[2]
    assert "further" in orot.enc_verdict({"ok": True, "raw": 1, "status": 0x20, "gain": 12, "field": 9})[2]
    assert word(0x30, 128) == "TOO WEAK"                           # the user's rotator, both axes
    assert word(0x20, 128) == "TOO WEAK"                           # full gain says so even without the bit
    assert word(0x10, 128) == "NO MAGNET"                          # its azimuth for 40 percent of the turn
    assert word(0x00, 128) == "NO MAGNET"
    assert word(0x28, 0) == "TOO STRONG" and word(0x20, 0) == "TOO STRONG"
    assert word(0x20, 64, ok=False) == "NOT ANSWERING" and orot.enc_verdict({})[0] == "NOT ANSWERING"
    az = orot.parse_enc(BOARD)["az"]
    name, kind, advice = orot.enc_verdict(az)
    assert (name, kind) == ("TOO WEAK", "warn") and "closer" in advice
    assert orot.enc_verdict(orot.parse_enc(BOARD_LOST)["az"])[:2] == ("NO MAGNET", "bad")
    line = orot.describe_enc(az)
    assert "angle 43.0°" in line and "gain 128 of 128" in line and "field strength 466" in line
    assert "magnet seen, too weak" in line
    assert orot.describe_enc({"ok": False}) == "no answer from the sensor"


def reading(raw, field, status=0x20, gain=64):
    return {"ok": True, "raw": raw % 360.0, "status": status, "gain": gain, "field": field}


def test_centring_is_judged_from_the_field_round_a_whole_turn():
    w = orot.EncWatch()
    assert w.text() == "No reading yet."
    for k in range(10):                                            # standing still: the last digit flickers
        w.add(reading(100.0 + 0.09 * (k % 2), 1800))
    assert w.turned == 0 and "one whole turn" in w.text() and "(0° of sensor angle" in w.text()
    for a in range(0, 200, 5):
        w.add(reading(100.0 + a, 1800 + (a % 3)))
    assert 190 <= w.turned <= 200 and "one whole turn" in w.text()
    for a in range(200, 365, 5):
        w.add(reading(100.0 + a, 1800 + (a % 3)))
    assert w.turned >= 350 and "CENTRED" in w.text() and "1800 to 1802" in w.text()
    # the user's azimuth on 2026-12-06: 145 to 605 round the turn
    w.reset()
    assert w.lo is None and w.turned == 0
    for a in range(0, 365, 5):
        w.add(reading(a, 375 + int(230 * (1 if a % 180 < 90 else -1)), status=0x30, gain=128))
    assert "OFF CENTRE" in w.text() and "4.2 times" in w.text() and w.worst == "warn"
    w.add({"ok": False})
    assert w.worst == "bad"
    # back and forth over the same quarter turn is not a whole turn, however long it goes on... it adds up,
    # so the words say "sensor angle seen", not "turned": both directions count
    w.reset()
    for a in list(range(0, 90, 5)) + list(range(90, 0, -5)):
        w.add(reading(a, 1000))
    assert 170 <= w.turned <= 180


def test_both_kinds_of_link_ask_the_controller():
    c = SimController()
    c.azu, c.el = 123.4, 10.0
    r = orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0)
    r.open()
    enc = r.encoders()
    assert enc["az"]["ok"] and abs(enc["az"]["raw"] - 123.4) < 0.01 and enc["az"]["status"] == 0x20
    assert orot.enc_verdict(enc["az"])[0] == "GOOD" and c.commands[-1] == "$ENC"
    c.enc_dead.add("el")
    assert r.encoders()["el"] == {"ok": False}
    c.enc_dead.clear()
    c.magnets = False
    assert orot.enc_verdict(r.encoders()["az"])[0] == "NO MAGNET"
    r.close()
    server = SimTcpServer(SimController())
    t = orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", server.port))
    t.open()
    try:
        assert t.encoders()["el"]["gain"] == 64
    finally:
        t.close()
        server.close()


def test_older_firmware_is_explained_not_guessed_at():
    c = SimController(version="1.2.0")
    c.has_enc = False
    r = orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0)
    r.open()
    try:
        r.encoders()
        raise AssertionError("an old controller answered $ENC")
    except RigError as e:
        assert "no sensor read-out" in str(e) and "1.2.1" in str(e)
    finally:
        r.close()


def test_the_manager_passes_readings_on_and_never_raises_a_banner_for_them(monkeypatch):
    c = SimController()
    monkeypatch.setattr(rotor_mod, "build_rotor", lambda cfg: orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0))
    m = RotorManager()
    seen, errors = [], []
    m.encChanged.connect(seen.append, type=_direct())
    m.error.connect(errors.append, type=_direct())
    try:
        m.connect_rotor({"type": "openrotator"})
        wait(lambda: m.connected, "connect")
        m.tool("enc")
        wait(lambda: seen, "a reading")
        assert seen[-1]["az"]["ok"] and seen[-1]["el"]["field"] == 1800
        m.set_pass_active(True)                                    # it is only a question: allowed during a pass
        m.tool("enc")
        wait(lambda: len(seen) >= 2, "a reading during a pass")
        m.set_pass_active(False)
        c.has_enc = False
        m.tool("enc")
        wait(lambda: len(seen) >= 3, "an old controller's answer")
        assert "no sensor read-out" in seen[-1]["error"] and not errors
    finally:
        m.shutdown()
