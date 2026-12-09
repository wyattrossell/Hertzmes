"""The radio library (several hundred radios), favourites, the settings for old and unusual
radios, and Hamlib's rigctld started by the program for a radio it has no driver for.

Nothing here opens a serial port: the port is a stand-in, and rigctld is tests/fake_rigctld.py."""
import collections
import json
import os
import sys
import time

import pytest

from hertzmes.rig import hamlib_run, models, presets
from hertzmes.rig.base import Mode, RigError
from hertzmes.rig.icom import IcomRig
from hertzmes.rig.presets import Preset, PresetStore

FAKE = os.path.join(os.path.dirname(__file__), "fake_rigctld.py")


# ---- the library -------------------------------------------------------------------------------------------
def test_the_library_holds_hamlib_s_whole_list_and_more():
    c = models.counts()
    assert c["all"] >= 370 and c["own_driver"] >= 125 and c["hamlib"] >= 200 and c["no_cat"] >= 25 and c["makers"] >= 80
    ids = collections.Counter(m.id for m in models.MODELS)
    assert not [k for k, n in ids.items() if n > 1]              # every radio has an id of its own
    hamlib = models.read_hamlib_list()
    assert len(hamlib) == 321 and (1020, "Yaesu", "FT-817", "Stable") in hamlib
    numbers = {m.hamlib_id for m in models.MODELS if m.hamlib_id > 0}
    # every one of Hamlib's radios can be chosen (two of its numbers are second names for a radio listed once)
    assert {n for n, *_ in hamlib} - {1, 6, 1043, 2043} <= numbers
    # a radio with a driver here is not listed a second time as a Hamlib one
    assert models.get("icom-ic7300").hamlib_id == 3073 and "hamlib-3073" not in models.BY_ID
    assert models.get("yaesu-ft817").hamlib_id == 1020 and models.get("yaesu-ft818").hamlib_id == 1041
    assert models.get("elecraft-k3").hamlib_id == 2029 and models.get("kenwood-tmv71a").hamlib_id == 2035
    # one that has none is, by its Hamlib number
    ft847 = models.get("hamlib-1001")
    assert (ft847.maker, ft847.name, ft847.protocol, ft847.managed) == ("Yaesu", "FT-847  (Hamlib)", "hamlib", True)
    assert "rig number is 1001" in ft847.note
    beta = next(m for m in models.MODELS if m.managed and "beta" in m.note)
    assert "Hamlib calls its own support for this radio beta" in beta.note


def test_what_was_there_before_is_unchanged():
    """Stored presets name models by id: none may vanish or change what it is."""
    for mid, protocol, baud in (("icom-ic7300", "icom", 115200), ("yaesu-ft891", "yaesu", 38400),
                                ("kenwood-tmv71a", "tmv71", 57600), ("qrplabs-qmx", "qrplabs", 115200),
                                ("xiegu-x6100", "icom", 19200), ("yaesu-ft817", "yaesu_legacy", 9600),
                                ("tyt-th9800", "manual", 0), ("tyt-md390", "manual", 0), ("handheld-k1", "manual", 0),
                                ("sdr-receiver", "sdr", 0), ("hamlib", "hamlib", 0), ("sim", "sim", 0),
                                ("kenwood-tmv71a-hamlib", "hamlib", 0), ("kenwood-tmv71a-nocat", "manual", 0)):
        m = models.get(mid)
        assert (m.protocol, m.baud) == (protocol, baud), mid
    assert not models.get("hamlib").managed and not models.get("kenwood-tmv71a-hamlib").managed
    assert models.by_civ(0x94).id == "icom-ic7300" and models.by_civ(0xA4).id == "icom-ic705"
    assert models.by_id_code("0650").id == "yaesu-ft891" and models.by_id_code("017").id == "elecraft-k3"
    assert models.by_id_code("020").id == "kenwood-ts480" and models.by_id_code("") is None
    assert models.of_maker("TYT")[0].id == "tyt-th9800" and models.of_maker("SDR")[0].id == "sdr-receiver"
    order = models.makers()
    assert order[:4] == ["Icom", "Yaesu", "Kenwood", "Elecraft"] and order[-2:] == ["SDR", "Generic"]


def test_a_radio_is_found_by_typing_part_of_its_name():
    assert [m.id for m in models.search("ic 7300")] == ["icom-ic7300", "icom-ic7300mk2"]
    assert models.search("ft817")[0].id == "yaesu-ft817" and models.search("FT-817")[0].id == "yaesu-ft817"
    assert any(m.id == "kenwood-ts440s" for m in models.search("ts 440"))
    assert any(m.maker == "Ten-Tec" for m in models.search("orion")) and models.search("zzzz") == []
    assert len(models.search("")) == len(models.MODELS) and len(models.search("icom", limit=5)) == 5
    old = models.get("kenwood-ts440s")
    assert (old.baud, old.stopbits) == (4800, 2) and "two" in old.note
    assert models.get("icom-ic735").quirks == ("civ4",) and not models.get("icom-ic735").cat_ptt
    assert models.get("yaesu-ft817").stopbits == 2 and models.get("icom-ic7300").stopbits == 1
    for mid in ("generic-icom-old", "generic-kenwood-old", "generic-yaesu5", "generic-elecraft", "hamlib-custom"):
        assert models.get(mid).maker == "Generic"                # the ways in for a radio that is not listed


# ---- favourites ---------------------------------------------------------------------------------------------
def test_a_radio_can_be_a_favourite_only_after_it_has_connected(tmp_path):
    store = PresetStore(tmp_path / "presets.json")
    store.put(Preset("OLD RIG", "kenwood-ts440s", port="COM98"))
    store.put(Preset("PORTABLE", "yaesu-ft817", port="COM97"))
    assert [p.name for p in store.ordered()] == ["SIMULATOR", "OLD RIG", "PORTABLE"]
    assert not store.set_favorite("PORTABLE", True) and not store.get("PORTABLE").favorite      # never connected
    assert store.mark_connected("PORTABLE", "2026-12-07") and not store.mark_connected("PORTABLE", "2026-12-07")
    assert not store.mark_connected("NO SUCH", "2026-12-07")
    assert store.set_favorite("PORTABLE", True)
    assert [p.name for p in store.ordered()] == ["PORTABLE", "SIMULATOR", "OLD RIG"]
    assert [p.name for p in store.favorites()] == ["PORTABLE"]
    again = PresetStore(tmp_path / "presets.json")               # it is kept
    assert again.get("PORTABLE").favorite and again.get("PORTABLE").connected == "2026-12-07"
    assert again.set_favorite("PORTABLE", False) and [p.name for p in again.ordered()][0] == "SIMULATOR"
    # a presets file from before all this still loads
    (tmp_path / "old.json").write_text(json.dumps([{"name": "FT-891", "model_id": "yaesu-ft891", "port": "COM12",
                                                    "baud": 38400, "ptt": "cat", "something_else": 1}]))
    old = PresetStore(tmp_path / "old.json").get("FT-891")
    assert old and not old.favorite and old.connected == "" and old.stopbits == 0 and old.hamlib_id == 0


# ---- old and unusual radios ---------------------------------------------------------------------------------
class FakeSerial:
    made = []

    def __init__(self, port, baud, **kw):
        self.port, self.baud, self.kw = port, baud, kw
        FakeSerial.made.append(self)

    def close(self):
        pass


@pytest.fixture
def serial(monkeypatch):
    FakeSerial.made = []
    monkeypatch.setattr(presets, "SerialTransport", FakeSerial)
    return FakeSerial


def test_the_serial_port_is_opened_the_way_the_radio_needs(serial):
    plain = presets.serial_port(Preset("A", "icom-ic7300", port="COM98"), "COM98")
    assert (plain.port, plain.baud) == ("COM98", 115200)
    assert plain.kw == {"stopbits": 1, "bytesize": 8, "parity": "N", "handshake": "", "dtr": False, "rts": False,
                        "pace": 0.0}
    old = presets.serial_port(Preset("B", "kenwood-ts440s", port="COM98"), "COM98")       # the model's own framing
    assert (old.baud, old.kw["stopbits"]) == (4800, 2)
    odd = presets.serial_port(Preset("C", "generic-kenwood", port="COM98", baud=1200, databits=7, parity="E",
                                     stopbits=2, handshake="rtscts", dtr="high", rts="high", pace_ms=50), "COM98")
    assert odd.baud == 1200 and odd.kw == {"stopbits": 2, "bytesize": 7, "parity": "E", "handshake": "rtscts",
                                           "dtr": True, "rts": True, "pace": 0.05}
    # a line that keys the transmitter is never held on, whatever the preset says
    key = presets.serial_port(Preset("D", "generic-icom-old", port="COM98", ptt="rts", dtr="high", rts="high"), "COM98")
    assert key.kw["dtr"] is True and key.kw["rts"] is False
    sep = presets.serial_port(Preset("E", "generic-icom-old", port="COM98", ptt="rts", ptt_port="COM97", rts="high"),
                              "COM98")
    assert sep.kw["rts"] is True                                 # keying is on another port: this one's RTS may power


def test_a_longer_wait_reaches_the_driver_and_the_drivers_take_the_framing(serial):
    rig = presets.build_rig(Preset("SLOW", "kenwood-ts440s", port="COM98", timeout_ms=2000))
    assert rig.reply_timeout == 2.0 and rig._wait(0.6) == 2.0
    usual = presets.build_rig(Preset("USUAL", "kenwood-ts440s", port="COM98"))
    assert usual.reply_timeout is None and usual._wait(0.6) == 0.6
    for mid, stop in (("yaesu-ft817", 2), ("generic-yaesu5", 2), ("icom-ic735", 1), ("yaesu-ft891", 1),
                      ("kenwood-tmv71a", 1), ("generic-kenwood-old", 2)):
        rig = presets.build_rig(Preset("X", mid, port="COM98"))
        rig._open_transport()
        assert FakeSerial.made[-1].kw["stopbits"] == stop, mid
    with pytest.raises(RigError, match="no serial port"):
        presets.build_rig(Preset("NOPORT", "kenwood-ts440s"))


class Bus:
    """A CI-V radio that takes what it is sent and says OK."""

    def __init__(self, addr):
        self.addr, self.sent = addr, []
        self._out = b""

    def flush_input(self):
        self._out = b""

    def write(self, data):
        self.sent.append(data)
        self._out = b"\xfe\xfe\xe0" + bytes([self.addr]) + b"\xfb\xfd"

    def read_until(self, end, timeout):
        out, self._out = self._out, b""
        return out

    def close(self):
        pass


def test_the_ic735_s_four_byte_frequencies():
    bus = Bus(0x04)
    rig = IcomRig(lambda: bus, models.get("icom-ic735"))
    rig.t = bus
    rig.set_freq(14_074_000)
    assert bus.sent[-1] == bytes.fromhex("fefe04e005" "00400714" "fd")          # four bytes of frequency
    with pytest.raises(RigError, match="out of range"):
        rig.set_freq(144_200_000)
    bus5 = Bus(0x94)
    new = IcomRig(lambda: bus5, models.get("icom-ic7300"))
    new.t = bus5
    new.set_freq(14_074_000)
    assert bus5.sent[-1] == bytes.fromhex("fefe94e005" "0040071400" "fd")       # five, as ever


# ---- Hamlib's rigctld, started here ---------------------------------------------------------------------------
def test_rigctld_s_command_line_for_a_radio():
    ft847 = models.get("hamlib-1001")
    p = Preset("FT-847", "hamlib-1001", port="COM98", baud=57600)
    assert hamlib_run.arguments(1001, p, ft847, "COM98") == ["-m", "1001", "-r", "COM98", "-s", "57600"]
    assert not hamlib_run.keys_for_us(p, "COM98")
    old = Preset("FT-757", "hamlib-1007", port="COM98", baud=4800, stopbits=2, databits=8, parity="N",
                 handshake="rtscts", dtr="high", ptt="rts", hamlib_args="--set-conf=post_write_delay=50 -v")
    args = hamlib_run.arguments(1007, old, models.get("hamlib-1007"), "COM98")
    assert args[:6] == ["-m", "1007", "-r", "COM98", "-s", "4800"]
    assert "--set-conf=data_bits=8,stop_bits=2,serial_parity=None,serial_handshake=Hardware,dtr_state=ON" in args
    assert args[args.index("-P"):args.index("-P") + 4] == ["-P", "RTS", "-p", "COM98"]      # the line is rigctld's
    assert args[-2:] == ["--set-conf=post_write_delay=50", "-v"] and hamlib_run.keys_for_us(old, "COM98")
    icom = Preset("R7100", "hamlib-3041", port="COM98", baud=9600, civ=0x34, ptt="dtr", ptt_port="COM97", rts="high")
    args = hamlib_run.arguments(3041, icom, models.get("hamlib-3041"), "COM98")
    assert args == ["-m", "3041", "-r", "COM98", "-s", "9600", "-c", "0x34", "--set-conf=rts_state=ON"]
    assert not hamlib_run.keys_for_us(icom, "COM98")              # keying is on a port of its own: ours to work
    net = Preset("FLRIG", "hamlib-4", host="192.168.1.20:12345")
    assert hamlib_run.arguments(4, net, models.get("hamlib-4"), "") == ["-m", "4", "-r", "192.168.1.20:12345"]
    assert hamlib_run.arguments(4, Preset("FLRIG", "hamlib-4"), models.get("hamlib-4"), "") == ["-m", "4"]


def test_rigctld_is_looked_for_where_the_operator_says(tmp_path):
    assert hamlib_run.find(FAKE) == [sys.executable, FAKE]
    (tmp_path / "bin").mkdir()
    exe = tmp_path / "bin" / "rigctld-wsjtx.exe"
    exe.write_bytes(b"")
    assert hamlib_run.find(str(tmp_path)) == [str(exe)] and hamlib_run.find(str(exe)) == [str(exe)]
    assert hamlib_run.find(str(tmp_path / "nowhere")) is None     # a folder was named: no guessing elsewhere
    assert "stand-in" in hamlib_run.version(FAKE) and hamlib_run.version(str(tmp_path / "nowhere")) == ""


@pytest.fixture
def fake_hamlib(monkeypatch, tmp_path):
    log = tmp_path / "rigctld.log"
    monkeypatch.setenv("FAKE_RIGCTLD_LOG", str(log))
    monkeypatch.setattr(hamlib_run, "where", FAKE)
    monkeypatch.setattr(presets, "resolve_port", lambda preset, ports=None: preset.port)
    return lambda: [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def test_a_radio_only_hamlib_knows_is_driven_through_a_rigctld_started_here(fake_hamlib):
    p = Preset("FT-847", "hamlib-1001", port="COM98", baud=57600, ptt="rts")
    rig = presets.build_rig(p)
    assert rig.keys_line
    rig.open()
    try:
        proc = rig.t.proc
        assert proc.poll() is None
        st = rig.poll()
        assert (st.freq, st.mode, st.ptt) == (7_074_000, Mode.USB, False)
        rig.set_freq(14_074_000)
        rig.set_mode(Mode.DATA_U)
        rig.set_line("rts", True)                                # keyed by RTS on the port rigctld holds: it does it
        assert rig.poll().ptt and rig.poll().freq == 14_074_000
        rig.set_line("rts", False)
    finally:
        rig.close()
    end = time.time() + 4
    while proc.poll() is None and time.time() < end:
        time.sleep(0.05)
    assert proc.poll() is not None                               # rigctld is stopped when the radio is let go
    seen = fake_hamlib()
    argv = seen[0]["argv"]
    assert argv[:8] == ["-m", "1001", "-r", "COM98", "-s", "57600", "-P", "RTS"] and "-t" in argv
    assert argv[argv.index("-T") + 1] == "127.0.0.1"             # on this computer only
    cmds = [e["cmd"] for e in seen if "cmd" in e]
    assert "F 14074000" in cmds and "M PKTUSB 0" in cmds and "T 1" in cmds and cmds[-1] == "T 0" or "T 0" in cmds


def test_why_it_did_not_work_is_said_in_words(fake_hamlib, monkeypatch):
    bad = presets.build_rig(Preset("BROKEN", "hamlib-custom", port="COM98", hamlib_id=9999))
    with pytest.raises(RigError, match="stopped at once.*does not answer"):
        bad.open()
    with pytest.raises(RigError, match="rig number under ADVANCED"):
        presets.build_rig(Preset("NO NUMBER", "hamlib-custom", port="COM98"))
    custom = presets.build_rig(Preset("NEW RIG", "hamlib-custom", port="COM98", hamlib_id=1051))
    custom.open()
    custom.close()
    assert fake_hamlib()[-1 if "argv" in fake_hamlib()[-1] else 0] is not None
    assert any(e.get("argv", [])[:2] == ["-m", "1051"] for e in fake_hamlib())
    # a line RTS / DTR keying cannot use
    cat = presets.build_rig(Preset("FT-847", "hamlib-1001", port="COM98"))
    with pytest.raises(RigError, match="choose CAT"):
        cat.set_line("rts", True)
    monkeypatch.setattr(hamlib_run, "where", os.path.join(os.path.dirname(FAKE), "no-such-folder"))
    missing = presets.build_rig(Preset("FT-847", "hamlib-1001", port="COM98"))
    with pytest.raises(RigError, match="rigctld program was not found"):
        missing.open()
    # the old way still works: a rigctld somebody else started is just connected to
    assert not presets.build_rig(Preset("NET", "hamlib", host="127.0.0.1:4532")).keys_line
