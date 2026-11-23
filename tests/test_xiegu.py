"""Xiegu X6100. The emulator repeats what a real radio answered on 2026-11-21."""

import pytest

from hertzmes.rig import Mode, RigError, models
from hertzmes.rig import detect
from hertzmes.rig.detect import CH342, PortInfo, probe_groups, probe_transport
from hertzmes.rig.icom import IcomRig, XieguRig
from hertzmes.rig.presets import Preset, build_rig, from_detection, resolve_port

from .emulators import EmuTransport, IcomEmu, X6100Emu

CAT = PortInfo("COM10", "USB Serial Device (COM10)", "5648064650", *CH342, "2")
CONSOLE = PortInfo("COM11", "USB Serial Device (COM11)", "5648064650", *CH342, "0")


def rig_for(emu):
    rig = XieguRig(lambda: EmuTransport(emu), models.get("xiegu-x6100"))
    rig.open()
    return rig


def test_reads_what_the_real_radio_reported():
    st = rig_for(X6100Emu()).poll()
    assert st.freq == 28_348_300 and st.mode == Mode.DATA_U          # USB with the data flag set
    assert st.ptt is False and st.split is False and st.smeter is not None


def test_set_mode_always_names_the_filter_in_use():
    emu = X6100Emu()
    emu.filter = 2
    rig = rig_for(emu)
    rig.poll()
    for mode, code, data in ((Mode.CW, 0x03, 0), (Mode.LSB, 0x00, 0), (Mode.AM, 0x02, 0), (Mode.FM, 0x05, 0),
                             (Mode.CWR, 0x07, 0), (Mode.DATA_L, 0x00, 1), (Mode.USB, 0x01, 0),
                             (Mode.DATA_U, 0x01, 1)):
        emu.log.clear()
        rig.set_mode(mode)
        assert (emu.mode, emu.data, emu.filter) == (code, data, 2), mode      # the operator's filter is kept
        assert emu.log[0] == f"06{code:02x}02"                                # never the short form
        assert rig.poll().mode == mode


def test_rtty_is_refused_rather_than_becoming_lsb():
    emu = X6100Emu()
    rig = rig_for(emu)
    for mode in (Mode.RTTY, Mode.RTTYR):
        with pytest.raises(RigError, match="no RTTY"):
            rig.set_mode(mode)
    assert emu.mode == 0x01 and not any(c.startswith("06") for c in emu.log)


def test_ptt_split_and_meter():
    emu = X6100Emu()
    rig = rig_for(emu)
    emu.log.clear()
    rig.poll()
    rig.set_freq(7_074_000)
    rig.set_mode(Mode.DATA_U)
    assert not any(c.startswith("1c00") and len(c) > 4 for c in emu.log)      # nothing so far keys the radio
    rig.set_ptt(True)
    st = rig.poll()
    assert emu.tx == 1 and st.ptt is True and st.smeter is None              # the meter means something else on transmit
    rig.set_ptt(False)
    assert emu.tx == 0 and rig.poll().ptt is False
    emu.split = 1
    st = rig.poll()
    assert st.split is True and st.tx_freq == 7_050_000        # the other VFO, as command 25 01 gave it on the radio
    rig.split_off()
    assert emu.split == 0 and rig.poll().split is False and rig.poll().tx_freq == 0


def test_an_unlisted_lookalike_is_handled_by_the_plain_icom_driver():
    """Chosen as "Generic Icom CI-V": the first set-mode goes unanswered, then the filter is added."""
    emu = X6100Emu()
    rig = IcomRig(lambda: EmuTransport(emu), models.get("generic-icom"), 0xA4)
    rig.open()
    rig.set_mode(Mode.CW)
    assert emu.mode == 0x03 and rig.mode_filter is True
    emu.log.clear()
    rig.set_mode(Mode.USB)
    assert emu.log[0] == "060101"                                            # no second wait for a reply


def test_icom_split_is_read_and_old_radios_are_not_asked_twice():
    emu = IcomEmu(0x94)
    rig = IcomRig(lambda: EmuTransport(emu), models.get("icom-ic7300"))
    rig.open()
    emu.split = 1
    assert rig.poll().split is True
    emu.split = 0x10                                                         # simplex on a VHF radio
    assert rig.poll().split is False
    old = IcomEmu(0x5E, data_mode=False)
    rig = IcomRig(lambda: EmuTransport(old), models.get("icom-ic718"))
    rig.open()
    old.log.clear()
    assert rig.poll().split is False and "0f" not in old.log


# ---- finding it ------------------------------------------------------------------------------
def test_detected_as_x6100_on_the_ch342_and_as_ic705_elsewhere(monkeypatch):
    hit = probe_transport(EmuTransport(X6100Emu(), baud=1200))
    assert hit[:3] == ("icom", 19200, "icom-ic705") and hit[4] == 0xA4       # by address alone it is an IC-705
    monkeypatch.setattr(detect, "SerialTransport", lambda port, baud: EmuTransport(X6100Emu(), baud=baud))
    det = detect.probe_port(CAT)
    assert (det.model_id, det.label, det.baud, det.civ, det.interface) == ("xiegu-x6100", "Xiegu X6100", 19200, 0xA4, "2")
    icom_usb = PortInfo("COM4", "IC-705", "IC-705 12001234 A", 0x0C26, 0x0036, "0")
    assert detect.probe_port(icom_usb).model_id == "icom-ic705"
    p = from_detection(det, "X6100")
    assert (p.model_id, p.port, p.baud, p.ptt, p.port_iface) == ("xiegu-x6100", "COM10", 19200, "cat", "2")
    assert isinstance(build_rig(p), XieguRig)


def test_scan_never_writes_to_the_console_port(monkeypatch):
    opened = []

    def fake_serial(port, baud):
        opened.append(port)
        return EmuTransport(X6100Emu(), baud=baud)

    monkeypatch.setattr(detect, "SerialTransport", fake_serial)
    monkeypatch.setattr(detect, "list_ports", lambda: [CONSOLE, CAT])        # the console sorts first by name
    monkeypatch.setattr(detect, "probe_rigctld", lambda: None)
    found = detect.scan()
    assert [d.port for d in found] == ["COM10"] and opened == ["COM10"]


def test_probe_groups_keep_other_ports_separate():
    other = PortInfo("COM3", "FTDI", "A1", 0x0403, 0x6001, "")
    lone = PortInfo("COM7", "CH342 with no serial number", "", *CH342, "0")
    groups = probe_groups([other, CONSOLE, CAT, lone])
    assert [[p.device for p in g] for g in groups] == [["COM3"], ["COM10", "COM11"], ["COM7"]]


def test_a_ch342_that_is_not_an_x6100_has_both_ports_probed(monkeypatch):
    opened = []

    class Silent:
        baud = 300

        def feed(self, data):
            return b""

    def fake_serial(port, baud):
        opened.append(port)
        return EmuTransport(Silent(), baud=baud)

    monkeypatch.setattr(detect, "SerialTransport", fake_serial)
    monkeypatch.setattr(detect, "list_ports", lambda: [CONSOLE, CAT])
    monkeypatch.setattr(detect, "probe_rigctld", lambda: None)
    assert detect.scan() == [] and opened == ["COM10", "COM11"]


# ---- keeping hold of the right port --------------------------------------------------------------
def test_preset_follows_the_cat_port_not_its_twin_when_windows_renumbers():
    p = Preset("X6100", "xiegu-x6100", port="COM10", port_serial="5648064650", port_iface="2")
    assert resolve_port(p, [CONSOLE, CAT]) == "COM10"
    moved = [PortInfo("COM5", "", "5648064650", *CH342, "0"), PortInfo("COM6", "", "5648064650", *CH342, "2")]
    assert resolve_port(p, moved) == "COM6"
    # a preset saved before the interface was recorded behaves as it always did
    old = Preset("X6100", "xiegu-x6100", port="COM10", port_serial="5648064650")
    assert resolve_port(old, moved) == "COM5"


def test_choosing_the_console_port_by_hand_is_refused(monkeypatch):
    monkeypatch.setattr(detect, "list_ports", lambda: [CONSOLE, CAT])
    with pytest.raises(RigError, match="console"):
        build_rig(Preset("X6100", "xiegu-x6100", port="COM11"))
    assert isinstance(build_rig(Preset("X6100", "xiegu-x6100", port="COM10")), XieguRig)
