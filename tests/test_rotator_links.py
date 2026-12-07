"""Open Rotator firmware 1.2.0: Bluetooth and WiFi in the build, network settings from
Hertzmes, a firmware update over whatever link is connected, and encoders for one axis.

Everything here runs against the pretend controller; nothing touches a serial port."""

import hashlib

import pytest

from hertzmes import fwloader, openrotator as orot
from hertzmes.openrotator_sim import FW_CHUNK, SimController, SimSerial, SimTcpServer
from hertzmes.rig.base import RigError
from hertzmes.rig.transport import TcpTransport


def serial_rotor(c: SimController):
    r = orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0)
    r.open()
    return r


@pytest.fixture
def tcp():
    made = []

    def make(c: SimController):
        server = SimTcpServer(c)
        r = orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", server.port))
        r.open()
        made.append((server, r))
        return r

    yield make
    for server, r in made:
        r.close()
        server.close()


class Steps(fwloader.Reporter):
    def __init__(self):
        self.steps, self.fractions = [], []

    def step(self, text):
        self.steps.append(text)

    def progress(self, fraction):
        self.fractions.append(fraction)


# ---- the firmware source and the image built from it -----------------------------------------------------
def test_firmware_source_has_the_1_2_0_changes():
    ino = orot.firmware_path().read_text(encoding="utf-8")
    assert orot.bundled_version() == "1.2.1" and orot.LINK_UPDATE_FROM == "1.2.0"
    for text in ("#define USE_BLUETOOTH 1", "#define USE_WIFI      1", "#define USE_ETHERNET  0",
                 "#include <Update.h>", "static void firmwareUpdate(Channel &ch, char *arg)",
                 '"OK FW chunk=%u\\r\\n"', '"OK %u\\r\\n"', '"OK FW done - rebooting\\r\\n"',
                 '"ERR usage: $FW size md5\\r\\n"', '"ERR cannot start: %s\\r\\n"', "not a program image",
                 "#define FW_CHUNK      1024u", "Update.setMD5(md5)", "digitalWrite(PIN_DRV_EN, HIGH);",
                 "static bool  encOn(int i)", "if (!encOn(i)) { a.errMs = 0; continue; }",
                 "joined=%d ssid=%s", "MDNS.begin(devName)", "char buf[128]",
                 '"ERR usage: $WIFI OFF | AP [password] | STA ssid password\\r\\n"',
                 '"ERR password needs 8+ characters\\r\\n"', '"OK - $REBOOT to apply\\r\\n"',
                 "PartitionScheme=min_spiffs"):
        assert text in ino, text
    assert FW_CHUNK == fwloader.LINK_CHUNK == 1024
    assert orot.PARAM_HELP["enc_check"].startswith("encoders used") and len(orot.PARAM_HELP) == 21


def test_image_has_two_program_slots_and_leaves_the_settings_alone():
    image = fwloader.load_image()
    table = image.data[0x8000:0x8C00]
    names = [table[i + 12:i + 28].rstrip(b"\0").decode() for i in range(0, len(table), 32)
             if table[i:i + 2] == b"\xaa\x50"]
    assert names[:4] == ["nvs", "otadata", "app0", "app1"]
    assert int.from_bytes(table[4:8], "little") == fwloader.NVS[0]           # the settings stay where they were
    assert int.from_bytes(table[8:12], "little") == fwloader.NVS[1]
    assert [addr for addr, _ in image.regions()] == [0x1000, 0xE000]


def test_image_that_cannot_go_over_a_link_says_so(tmp_path):
    import json

    good = fwloader.load_image()
    (tmp_path / "fw.bin").write_bytes(good.data)
    manifest = {"version": "1.1.1", "chip": "ESP32", "file": "fw.bin", "sha256": hashlib.sha256(good.data).hexdigest()}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(fwloader.LoaderError, match="cannot be sent over a link"):
        fwloader.load_image(tmp_path).app()


# ---- update over the link -------------------------------------------------------------------------------
@pytest.mark.parametrize("link", ["serial", "tcp"])
def test_update_over_the_link_sends_the_whole_program(link, tcp):
    c = SimController(version="1.2.0")
    c.next_version = "1.2.1"
    r = serial_rotor(c) if link == "serial" else tcp(c)
    r.goto(90, 20)
    image = fwloader.load_image()
    rep = Steps()
    fwloader.update_over_link(r, image, rep)
    assert c.updates == [image.app()] and c.restarts == 1
    assert rep.fractions[0] == 0.0 and rep.fractions[-1] == 1.0 and rep.fractions == sorted(rep.fractions)
    assert rep.steps[0].startswith("Asking") and rep.steps[-1].endswith("is restarting.")
    assert any("Sending firmware 1.2.1" in s for s in rep.steps)
    assert c.state() != "MOVING"                                 # it stopped before taking the update
    assert "1.2.1" in r.version() and c.motors_on                # the new firmware, drivers on as after any start


def test_an_older_controller_is_told_to_use_the_cable():
    c = SimController(version="1.1.1")
    c.has_fw = False
    r = serial_rotor(c)
    with pytest.raises(fwloader.LoaderError, match="FIRMWARE LOADER over the USB cable"):
        fwloader.update_over_link(r, fwloader.load_image())
    assert not c.updates and c.motors_on


def test_the_old_memory_layout_is_explained():
    c = SimController()
    c.fw_room = False
    with pytest.raises(fwloader.LoaderError, match="laid out for an older firmware"):
        fwloader.update_over_link(serial_rotor(c), fwloader.load_image())
    assert not c.updates


def test_a_damaged_program_is_refused_and_the_old_firmware_stays():
    c = SimController()
    r = serial_rotor(c)
    image = fwloader.load_image()
    spoiled = fwloader.Image(image.version, image.chip, image.path,
                             image.data[:-1] + bytes([image.data[-1] ^ 0x55]), app_size=image.app_size,
                             app_md5=image.app_md5, over_link=True)
    with pytest.raises(fwloader.LoaderError, match="does not match its manifest"):
        fwloader.update_over_link(r, spoiled)
    # the same damage on the way (the checksum the controller was told no longer fits what arrives)
    sent = []
    real_write = r.t.write

    def write(data):
        sent.append(data)
        real_write(bytes([data[0] ^ 1]) + data[1:] if len(sent) == 5 else data)

    r.t.write = write
    with pytest.raises(fwloader.LoaderError, match="rejected what arrived: MD5 Check Failed"):
        fwloader.update_over_link(r, image)
    assert not c.updates and c.restarts == 0 and c.version == "1.2.1"
    assert r.status()["STATE"] == "MOTORSOFF"                    # released for the update and left that way


def test_something_that_is_not_a_program_is_refused_at_the_first_piece():
    c = SimController()
    t = SimSerial(c)
    blob = b"\x00" * 200000
    t.write(f"$FW {len(blob)} {hashlib.md5(blob).hexdigest()}\r".encode())
    assert t.read_some(0.1) == b"OK FW chunk=1024\r\n"
    t.write(blob[:FW_CHUNK])
    assert t.read_some(0.1) == b"ERR not a program image - update abandoned\r\n"
    t.write(b"$VER\r")
    assert t.read_some(0.1) == b"OpenRotator 1.2.1\r\n"         # back to commands
    for bad in ("$FW", "$FW 5000 abc", "$FW 200000 short"):
        t.write(bad.encode() + b"\r")
        assert t.read_some(0.1) == b"ERR usage: $FW size md5\r\n", bad


def test_cancelling_and_a_link_that_goes_quiet():
    c = SimController()
    r = serial_rotor(c)
    image = fwloader.load_image()
    rep = Steps()
    with pytest.raises(fwloader.LoaderError, match="Cancelled"):
        fwloader.update_over_link(r, image, rep, cancelled=lambda: len(rep.fractions) > 20)
    assert not c.updates

    c2 = SimController()
    r2 = serial_rotor(c2)
    count = [0]
    real_write = r2.t.write

    def write(data):
        count[0] += 1
        if count[0] < 12:
            real_write(data)                                     # after that the link swallows everything

    r2.t.write = write
    with pytest.raises(fwloader.LoaderError, match=r"The link went quiet at \d+%"):
        fwloader.update_over_link(r2, image, ack_timeout=0.3)
    assert not c2.updates


# ---- network settings -----------------------------------------------------------------------------------
def test_net_report_is_read_and_put_into_words():
    c = SimController()
    r = serial_rotor(c)
    net = r.network()
    assert net["has_wifi"] and net["wifi_mode"] == 1 and net["bt"] is True and net["name"] == "Rotator-51A0"
    assert not net["joined"] and orot.net_address(net) == "192.168.4.1:4533"
    text = orot.describe_net(net)
    assert 'its own network "Rotator-51A0"' in text and "Bluetooth: ON" in text
    assert orot.describe_net({}).startswith("The controller's network settings have not been read")
    # the firmware's own line, as $NET prints it
    real = orot.parse_net(["WIFI mode=2 ap=Rotator-C4FC ip=192.168.4.1 sta_ip=192.168.1.57 joined=1 ssid=Home Net 5",
                           "BT off name=Rotator-C4FC  rotctld port 4533"])
    assert (real["wifi_mode"], real["joined"], real["ssid"], real["sta_ip"], real["bt"]) == (
        2, True, "Home Net 5", "192.168.1.57", False)
    assert orot.net_address(real) == "192.168.1.57:4533" and "rotator-c4fc.local:4533" in orot.describe_net(real)
    usb_only = orot.parse_net(["BT on name=Rotator-30D8  rotctld port 4533"])       # a 1.1.1 build
    assert not usb_only["has_wifi"] and orot.net_address(usb_only) == ""
    assert "not in this controller's firmware" in orot.describe_net(usb_only)


def test_joining_a_router_and_coming_back(tcp):
    c = SimController()
    c.router = ("Home Net 5", "correct horse")
    r = serial_rotor(c)
    assert r.wifi_join("Home Net 5", "correct horse") == "OK - $REBOOT to apply"
    assert c.commands[-1] == '$WIFI STA "Home Net 5" correct horse'
    assert not r.network()["joined"]                             # nothing changes until it restarts
    assert r.reboot() == "OK rebooting"
    net = r.network()
    assert net["joined"] and net["ssid"] == "Home Net 5" and orot.net_address(net) == "192.168.1.57:4533"
    # a wrong password: set to join, not joined, and no address to offer
    r.wifi_join("Home Net 5", "wrong password")
    r.reboot()
    net = r.network()
    assert net["wifi_mode"] == 2 and not net["joined"] and orot.net_address(net) == ""
    assert "NOT joined" in orot.describe_net(net)
    # back to its own network, with and without a new password; and off; all the same over the network port
    r2 = tcp(c)
    assert r2.wifi_own() == "OK - $REBOOT to apply" and c.wifi_mode == 1 and c.wifi_pass == "wrong password"
    assert r2.wifi_own("newpass99") == "OK - $REBOOT to apply" and c.wifi_pass == "newpass99"
    assert r2.wifi_off() == "OK - $REBOOT to apply" and c.wifi_mode == 0
    assert orot.describe_net(r2.network()).startswith("WiFi: OFF.")
    assert r2.bluetooth(False) == "OK - $REBOOT to apply" and r2.network()["bt"] is False
    assert r2.wifi_join("plain", "") == "OK - $REBOOT to apply" and (c.ssid, c.wifi_pass) == ("plain", "")


@pytest.mark.parametrize("ssid,password,why", [
    ("", "password1", "network name has to be 1 to 32"), ("x" * 33, "password1", "network name has to be"),
    ("café", "password1", "plain letters"), ('say "hi"', "password1", "plain letters"),
    ("Home", "short", "password has to be 8 to 63"), ("Home", "x" * 64, "password has to be 8 to 63"),
    ("Home", "pässword1", "plain letters")])
def test_names_and_passwords_the_controller_could_not_take_are_refused_here(ssid, password, why):
    c = SimController()
    r = serial_rotor(c)
    before = list(c.commands)
    with pytest.raises(RigError, match=why):
        r.wifi_join(ssid, password)
    assert c.commands == before                                  # nothing was sent
    with pytest.raises(RigError):
        r.wifi_own("with space")
    with pytest.raises(RigError):
        r.wifi_own("short")
    assert c.commands == before


# ---- encoders for one axis -------------------------------------------------------------------------------
def test_one_axis_can_run_without_its_encoder():
    """A rotator with only azimuth finished: the missing elevation encoder must not stop azimuth."""
    c = SimController()
    r = serial_rotor(c)
    assert r.set_param("enc_check", 2) == "OK enc_check=2" and r.params()["cal"] == 0
    c.enc_off["el"] = 50.0                                       # elevation's encoder reads nonsense
    r.set_north(0)
    r.set_level()
    r.goto(40, 10)
    for _ in range(40):
        if r.status()["STATE"] != "MOVING":
            break
        import time
        time.sleep(0.1)
    st = r.status()
    assert st["FAULT"] == "NONE" and float(st["AZ"]) == pytest.approx(40, abs=0.5)
    assert float(st["EL"]) == pytest.approx(10, abs=0.5)        # elevation ran on its step count
    # azimuth is still watched: a stalled azimuth faults as before
    c.mech["az_spd"] = 26.6667 * 50                              # the antenna hardly follows the motor
    r.goto(200, 10)
    for _ in range(40):
        import time
        time.sleep(0.1)
        if r.status()["FAULT"] != "NONE":
            break
    assert r.status()["FAULT"] == "STALL_AZ"
    # 3 is the other way round, and anything else falls back to both
    assert r.set_param("enc_check", 3) == "OK enc_check=3"
    assert r.set_param("enc_check", 7) == "OK enc_check=1"
    assert orot.ENC_CHECK_WORDS == {0: "IGNORED", 1: "USED", 2: "AZIMUTH ONLY", 3: "ELEVATION ONLY"}


def test_missing_magnet_faults_only_the_axis_that_is_watched():
    c = SimController()
    c.magnets = False
    r = serial_rotor(c)
    r.set_param("enc_check", 3)
    r.clear_fault()
    assert r.status()["FAULT"] == "ENC_EL"
    r.set_param("enc_check", 0)
    r.clear_fault()
    assert r.status()["FAULT"] == "NONE"
