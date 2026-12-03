"""Keying through a pin of a C-Media sound chip (a Digirig Lite), against a stand-in for the system."""

import time

import pytest
from PySide6.QtCore import QCoreApplication

from hertzmes.rig import cm108
from hertzmes.rig import manager as mgr_mod
from hertzmes.rig.base import RigError
from hertzmes.rig.kenwood_tmv71 import TmV71Rig
from hertzmes.rig.manager import RigManager
from hertzmes.rig.models import get
from hertzmes.rig.other import ManualRig
from hertzmes.rig.presets import PTT_METHODS, Preset, build_rig
from hertzmes.rig.tmv71_sim import SimPort, TmV71Sim

app = QCoreApplication.instance() or QCoreApplication([])      # the manager's signals arrive through it
ON, OFF = bytes((0, 0, 4, 4, 0)), bytes((0, 0, 0, 4, 0))
LITE = cm108.Device("hid-lite", 0x0D8C, 0x0012, "box-1",
                    ("Microphone (2- USB Audio Device)", "Speakers (2- USB Audio Device)"))
MOBILE = cm108.Device("hid-mobile", 0x0D8C, 0x0012, "box-2",
                      ("Microphone (USB Audio Device)", "Speakers (USB Audio Device)"))


class Handle:
    def __init__(self, sys_, path):
        self.sys, self.path, self.closed = sys_, path, False

    def write(self, data):
        if self.sys.broken:
            raise OSError("the device is not connected")
        self.sys.wrote.append((self.path, bytes(data)))

    def close(self):
        self.closed = True


class System:
    """What the program sees of the computer: the interfaces connected and what was written."""

    def __init__(self, *devs):
        self.devs, self.wrote, self.handles, self.broken = list(devs), [], [], False

    def devices(self):
        return list(self.devs)

    def open(self, path):
        self.handles.append(Handle(self, path))
        return self.handles[-1]

    def pin(self, path="hid-lite"):
        """True while that interface's pin is high (the radio keyed)."""
        last = [d for p, d in self.wrote if p == path]
        return bool(last) and last[-1] == ON


@pytest.fixture
def system(monkeypatch):
    def make(*devs):
        s = System(*devs)
        monkeypatch.setattr(cm108, "backend", s)
        return s
    return make


def wait(cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    app.processEvents()
    return bool(cond())


# ---- the report and the chips ---------------------------------------------------------------------------
def test_the_report_is_the_one_dire_wolf_writes():
    assert cm108.report(True) == ON and cm108.report(False) == OFF           # GPIO 3: the third bit
    assert cm108.report(True, 1) == bytes((0, 0, 1, 1, 0))
    assert cm108.report(True, 4) == bytes((0, 0, 8, 8, 0))
    with pytest.raises(RigError):
        cm108.report(True, 0)


def test_which_chips_have_the_pin():
    assert cm108.is_family(0x0D8C, 0x0012)            # CM108B: a Digirig Lite
    assert cm108.is_family(0x0D8C, 0x000C) and cm108.is_family(0x0D8C, 0x013A)
    assert cm108.is_family(0x1209, 0x7388)            # the AIOC cable
    assert not cm108.is_family(0x0D8C, 0x0014) and not cm108.is_family(0x10C4, 0xEA60)


# ---- which interface ------------------------------------------------------------------------------------
def test_one_interface_is_one_entry_however_many_parts_windows_shows(system):
    twin = cm108.Device("hid-lite-col02", 0x0D8C, 0x0012, "box-1", LITE.sounds)
    system(LITE, twin, MOBILE)
    assert [d.path for d in cm108.devices()] == ["hid-lite", "hid-mobile"]
    assert LITE.label == "2- USB Audio Device" and MOBILE.label == "USB Audio Device"
    assert cm108.Device("x", 0x0D8C, 0x0012).label == "C-Media 0D8C:0012"


def test_the_preset_s_sound_device_says_which_interface_is_keyed(system):
    system(MOBILE, LITE)
    assert cm108.find("Speakers (2- USB Audio Device)") is LITE
    assert cm108.find("", "Microphone (2- USB Audio Device)") is LITE
    assert cm108.find("Speakers (USB Audio Device)", "Microphone (2- USB Audio Device)") is MOBILE
    with pytest.raises(RigError, match="More than one"):
        cm108.find("", "")                            # the system default: no telling which
    with pytest.raises(RigError, match="More than one"):
        cm108.find("Speakers (Realtek(R) Audio)")
    assert LITE.sound(["Speakers (Realtek(R) Audio)", "Speakers (2- USB Audio Device)"]) \
        == "Speakers (2- USB Audio Device)"
    assert LITE.sound(["Speakers (USB Audio Device)"]) == ""


def test_the_only_interface_is_used_and_none_is_an_error(system):
    system(LITE)
    assert cm108.find("", "") is LITE and cm108.find("Speakers (Realtek(R) Audio)") is LITE
    system()
    with pytest.raises(RigError, match="No sound interface"):
        cm108.find("Speakers (2- USB Audio Device)")


def test_an_interface_beside_a_serial_chip_is_not_taken_for_a_lite(system):
    class Port:
        def __init__(self, vid, pid):
            self.vid, self.pid = vid, pid

    system(LITE)
    assert cm108.standalone(ports=[]) == [LITE]
    assert cm108.standalone(ports=[Port(0x1A86, 0x7523)]) == [LITE]          # some other serial adapter
    assert cm108.standalone(ports=[Port(0x10C4, 0xEA60)]) == []              # a Digirig Mobile is plugged in
    assert cm108.standalone(ports=[Port(0x10C4, 0xEA70)]) == []              # an FT-891's own USB serial ports


def test_with_nothing_put_in_its_place_no_interface_is_seen():
    assert cm108.devices() == []                      # conftest: tests never see the real one
    with pytest.raises(RigError):
        cm108.backend.open("anything")


# ---- the pin --------------------------------------------------------------------------------------------
def test_the_pin_is_low_on_opening_and_on_closing(system):
    s = system(LITE)
    line = cm108.Line(LITE)
    assert s.wrote == [("hid-lite", OFF)]             # opened: not keyed, whatever was left behind
    line.set_line("cm108", True)
    assert s.pin()
    line.set_line("cm108", False)
    assert not s.pin()
    with pytest.raises(RigError):
        line.set_line("rts", True)                    # it is not a serial port
    line.set_line("cm108", True)
    line.close()
    assert not s.pin() and s.handles[0].closed
    line.close()                                      # twice is harmless
    with pytest.raises(RigError):
        line.set_line("cm108", True)


def test_an_interface_pulled_out_is_an_error_not_a_crash(system):
    s = system(LITE)
    line = cm108.Line(LITE)
    s.broken = True
    with pytest.raises(RigError, match="keying pin"):
        line.set_line("cm108", True)
    line.close()
    assert s.handles[0].closed
    with pytest.raises(RigError):
        cm108.Line(LITE)                              # and it cannot be opened while it is gone
    assert s.handles[1].closed


# ---- presets and the rig manager ------------------------------------------------------------------------
def test_a_handheld_on_a_lite_needs_no_serial_port():
    assert "cm108" in PTT_METHODS
    m = get("handheld-k1")
    assert m.protocol == "manual" and m.bands == ("2m", "70cm") and not m.cat_ptt
    rig = build_rig(Preset("HT", "handheld-k1", ptt="cm108"))
    assert isinstance(rig, ManualRig)
    rig.open()                                        # nothing to open
    rig.close()


def station(monkeypatch, preset, tx_timeout_s=180):
    m = RigManager(tx_timeout_s)
    errors, events = [], []
    m.error.connect(errors.append)
    m.on_event = events.append
    m.connect_preset(preset)
    return m, errors, events


HT = Preset("HT", "handheld-k1", ptt="cm108", audio_in="Microphone (2- USB Audio Device)",
            audio_out="Speakers (2- USB Audio Device)")


def test_the_manager_keys_a_handheld_by_the_pin_of_its_own_interface(system, monkeypatch):
    s = system(MOBILE, LITE)
    m, errors, events = station(monkeypatch, HT)
    try:
        assert wait(lambda: m.connected)
        assert s.wrote == [("hid-lite", OFF)] and not m.cat
        m.set_ptt(True)
        assert wait(lambda: s.pin() and m.state.ptt)
        # a radio tuned by hand: the log does not pretend to know where it is transmitting
        assert wait(lambda: any("TRANSMITTING (tuned by hand: frequency not noted)" in e for e in events))
        m.set_ptt(False)
        assert wait(lambda: not s.pin() and not m.state.ptt)
        m.set_freq(446_000_000)
        assert wait(lambda: m.state.freq == 446_000_000)
        m.set_ptt(True)
        assert wait(lambda: any("TRANSMITTING (tuned by hand: noted as 446.000000 MHz)" in e for e in events))
        m.set_ptt(False)
        assert wait(lambda: not s.pin() and not m.state.ptt)
        m.set_ptt(True)
        assert wait(s.pin)
        m.stop_tx()                                   # STOP TX
        assert wait(lambda: not s.pin() and not m.state.ptt)
        m.set_ptt(True)
        assert wait(s.pin)
        m.disconnect_rig()                            # never left keyed
        assert wait(lambda: not m.connected and not s.pin() and s.handles[0].closed)
        assert all(p == "hid-lite" for p, _ in s.wrote)       # the other interface was never touched
        text = "\n".join(events)
        assert "PTT by cm108" in text and "PTT ON by cm108" in text and not errors
    finally:
        m.shutdown()


def test_the_tx_watchdog_lowers_the_pin(system, monkeypatch):
    s = system(LITE)
    m, errors, _ = station(monkeypatch, HT, tx_timeout_s=0.6)
    try:
        assert wait(lambda: m.connected)
        m.set_ptt(True)
        assert wait(s.pin)
        assert wait(lambda: not s.pin() and any("TX watchdog" in e for e in errors), 4)
    finally:
        m.shutdown()


def test_no_interface_means_no_connection(system, monkeypatch):
    system()
    m, errors, _ = station(monkeypatch, HT)
    try:
        assert wait(lambda: any("No sound interface" in e for e in errors))
        assert not m.connected
    finally:
        m.shutdown()


def test_an_interface_pulled_out_while_keyed_is_reported(system, monkeypatch):
    s = system(LITE)
    m, errors, _ = station(monkeypatch, HT)
    try:
        assert wait(lambda: m.connected)
        s.broken = True
        m.set_ptt(True)
        assert wait(lambda: any("keying pin" in e for e in errors))
        assert not m.state.ptt and not s.pin()
    finally:
        m.shutdown()


def test_a_two_band_radio_keyed_by_the_pin_is_judged_on_its_data_band(system, monkeypatch):
    """A TM-V71A with CAT on a serial port and its DATA socket on a Lite: keyed by the pin it
    transmits on the DATA band, and the band guard looks at that band."""
    s = system(LITE)
    sim = TmV71Sim()
    port = SimPort(sim)
    monkeypatch.setattr(mgr_mod, "build_rig", lambda p: TmV71Rig(lambda: port, get("kenwood-tmv71a")))
    v71 = Preset("V71", "kenwood-tmv71a", port="COM99", ptt="cm108", audio_out="Speakers (2- USB Audio Device)")
    m, errors, _ = station(monkeypatch, v71)
    try:
        assert wait(lambda: m.connected and m.state.extra)
        sim.data_band = 1
        assert wait(lambda: m.state.extra.get("tx") == 1, 6)          # the panel shows the band that will send
        sim.fo[1][1] = 462_562_500                                    # the DATA band is put out of band
        m.set_ptt(True)
        assert wait(lambda: any("TRANSMIT REFUSED" in e for e in errors))
        assert not s.pin() and not m.state.ptt
        sim.fo[1][1] = 446_000_000
        m.set_ptt(True)
        assert wait(s.pin)
        m.set_ptt(False)
        assert wait(lambda: not s.pin())
    finally:
        m.shutdown()
