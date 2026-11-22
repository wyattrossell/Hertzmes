import pytest

from hertzmes.rig import Mode, RigError, models
from hertzmes.rig.ascii_cat import KenwoodRig, YaesuRig
from hertzmes.rig.detect import PortInfo, probe_transport
from hertzmes.rig.icom import IcomRig, bcd_to_freq, freq_to_bcd
from hertzmes.rig.other import HamlibRig, SimRig
from hertzmes.rig.presets import Preset, PresetStore, build_rig, resolve_port
from hertzmes.rig.yaesu_legacy import YaesuLegacyRig

from .emulators import (EmuTransport, Ft817Emu, IcomEmu, KenwoodEmu, RigctldEmu,
                        YaesuEmu)


def make(cls, emu, model_id, **kw):
    rig = cls(lambda: EmuTransport(emu), models.get(model_id), **kw)
    rig.open()
    return rig


def roundtrip(rig, modes):
    rig.set_freq(7_123_450)
    assert rig.poll().freq == 7_123_450
    for m in modes:
        rig.set_mode(m)
        assert rig.poll().mode == m, m
    assert rig.poll().ptt is False
    assert rig.poll().smeter is not None
    rig.set_ptt(True)
    st = rig.poll()
    assert st.ptt is True and st.smeter is None
    rig.set_ptt(False)
    assert rig.poll().ptt is False


ALL = [Mode.LSB, Mode.USB, Mode.CW, Mode.CWR, Mode.AM, Mode.FM, Mode.RTTY, Mode.RTTYR]
DATA = [Mode.DATA_U, Mode.DATA_L, Mode.DATA_FM]


def test_kenwood_ts590():
    emu = KenwoodEmu("021")
    rig = make(KenwoodRig, emu, "kenwood-ts590s")
    roundtrip(rig, ALL + DATA + [Mode.USB])
    assert emu.da == "0"                      # plain USB clears the data flag
    assert rig.poll().smeter == pytest.approx(9.0)
    rig.set_mode(Mode.DATA_U)
    rig.set_ptt(True)
    assert emu.log[-1] == "TX1"               # data audio input, not the mic
    rig.set_ptt(False)


def test_kenwood_without_data_flag():
    emu = KenwoodEmu("019", elecraft=False)
    rig = make(KenwoodRig, emu, "kenwood-ts2000")
    rig.set_mode(Mode.DATA_U)
    assert rig.poll().mode == Mode.USB
    assert "DA1" not in emu.log


def test_elecraft():
    rig = make(KenwoodRig, KenwoodEmu("017", elecraft=True), "elecraft-kx3")
    roundtrip(rig, [Mode.LSB, Mode.USB, Mode.CW, Mode.AM, Mode.FM, Mode.DATA_U, Mode.DATA_L])
    assert rig.poll().smeter == pytest.approx(9.0)


def test_yaesu_new_cat():
    emu = YaesuEmu("0670")
    rig = make(YaesuRig, emu, "yaesu-ft991a")
    roundtrip(rig, ALL + DATA)
    rig.set_freq(432_100_000)
    assert emu.freq == 432_100_000


def test_yaesu_8_digit_models():
    emu = YaesuEmu("0310", digits=8)
    rig = make(YaesuRig, emu, "yaesu-ft950")
    rig.set_freq(3_573_000)
    assert emu.freq == 3_573_000
    with pytest.raises(RigError):
        rig.set_freq(144_000_000)


@pytest.mark.parametrize("echo", [True, False])
def test_icom(echo):
    emu = IcomEmu(0x94, echo=echo)
    rig = make(IcomRig, emu, "icom-ic7300")
    roundtrip(rig, ALL + DATA + [Mode.USB])
    assert emu.data == 0
    assert rig.poll().smeter == pytest.approx(9.0)
    rig.set_freq(1_296_100_000)
    assert rig.poll().freq == 1_296_100_000


def test_icom_wrong_address_and_old_models():
    with pytest.raises(RigError):
        make(IcomRig, IcomEmu(0x94), "icom-ic7300", civ=0x88)
    emu = IcomEmu(0x5E, data_mode=False)
    rig = make(IcomRig, emu, "icom-ic718")
    rig.set_mode(Mode.DATA_U)
    assert rig.poll().mode == Mode.USB
    with pytest.raises(RigError):
        rig.set_ptt(True)                     # IC-718 must be keyed by RTS/DTR
    rig.set_line("rts", True)
    assert rig.t.lines["rts"] is True


def test_icom_bcd():
    assert freq_to_bcd(14_074_000) == bytes.fromhex("0040071400")
    assert bcd_to_freq(bytes.fromhex("0040071400")) == 14_074_000


def test_ft817():
    emu = Ft817Emu()
    rig = make(YaesuLegacyRig, emu, "yaesu-ft817")
    roundtrip(rig, [Mode.LSB, Mode.USB, Mode.CW, Mode.CWR, Mode.AM, Mode.FM,
                    Mode.DATA_U, Mode.DATA_FM])
    assert rig.poll().smeter == 7.0


def test_hamlib():
    rig = make(HamlibRig, RigctldEmu(), "hamlib")
    roundtrip(rig, ALL + DATA)
    assert rig.poll().smeter == pytest.approx(7.0)


def test_sim():
    rig = SimRig()
    roundtrip(rig, ALL + DATA)


def test_dead_port_fails_open():
    emu = KenwoodEmu("021", baud=115200)
    rig = KenwoodRig(lambda: EmuTransport(emu, baud=9600), models.get("kenwood-ts590s"))
    with pytest.raises(RigError):
        rig.open()
    assert rig.t is None


@pytest.mark.parametrize("emu,expect", [
    (KenwoodEmu("021", baud=115200), ("kenwood", 115200, "kenwood-ts590s")),
    (KenwoodEmu("019", baud=9600), ("kenwood", 9600, "kenwood-ts2000")),
    (KenwoodEmu("017", baud=38400, elecraft=True), ("elecraft", 38400, "elecraft-k3")),
    (KenwoodEmu("999", baud=4800), ("kenwood", 4800, "generic-kenwood")),
    (YaesuEmu("0670", baud=38400), ("yaesu", 38400, "yaesu-ft991a")),
    (YaesuEmu("0650", baud=4800), ("yaesu", 4800, "yaesu-ft891")),
    (YaesuEmu("9999", baud=9600), ("yaesu", 9600, "generic-yaesu")),
    (IcomEmu(0x94, baud=115200), ("icom", 115200, "icom-ic7300")),
    (IcomEmu(0xA4, baud=19200, echo=False), ("icom", 19200, "icom-ic705")),
    (IcomEmu(0x33, baud=9600), ("icom", 9600, "generic-icom")),
    (Ft817Emu(baud=9600), ("yaesu_legacy", 9600, "yaesu-ft817")),
    (Ft817Emu(baud=4800), ("yaesu_legacy", 4800, "yaesu-ft817")),
])
def test_detect(emu, expect):
    hit = probe_transport(EmuTransport(emu, baud=1200))
    assert hit is not None
    assert hit[:3] == expect
    if expect[0] == "icom":
        assert hit[4] == emu.addr


def test_detect_nothing():
    class Silent:
        baud = 300

        def feed(self, data):
            return b""

    assert probe_transport(EmuTransport(Silent(), baud=1200)) is None


def test_presets(tmp_path):
    store = PresetStore(tmp_path / "p.json")
    assert store.names() == ["SIMULATOR"]
    store.put(Preset("7300 HF", "icom-ic7300", port="COM5", baud=115200, civ=0x94,
                     port_serial="ABC"))
    store.put(Preset("991 SHACK", "yaesu-ft991a", port="COM7", ptt="rts"))
    again = PresetStore(tmp_path / "p.json")
    assert again.names() == ["SIMULATOR", "7300 HF", "991 SHACK"]
    assert again.get("991 SHACK").ptt == "rts"
    again.put(Preset("7300 PORTABLE", "icom-ic7300", port="COM9"), replace="7300 HF")
    again.delete("SIMULATOR")
    assert PresetStore(tmp_path / "p.json").names() == ["7300 PORTABLE", "991 SHACK"]


def test_port_follows_usb_serial():
    p = Preset("x", "icom-ic7300", port="COM5", port_serial="ABC")
    assert resolve_port(p, [PortInfo("COM5", "", "ABC")]) == "COM5"
    assert resolve_port(p, [PortInfo("COM12", "", "ABC"), PortInfo("COM5", "", "ZZZ")]) == "COM12"
    assert resolve_port(p, [PortInfo("COM3", "", "ZZZ")]) == "COM5"


def test_build_rig_types():
    assert isinstance(build_rig(Preset("s", "sim")), SimRig)
    assert isinstance(build_rig(Preset("i", "icom-ic705", port="COM1")), IcomRig)
    with pytest.raises(RigError):
        build_rig(Preset("i", "icom-ic705"))
