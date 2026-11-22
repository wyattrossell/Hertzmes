"""QRP Labs QMX / QDX: TS-480 style CAT with digital on mode 6.

The emulator below follows QRP Labs' published CAT command list as understood
when written; it has not been compared with a real radio.
"""

from hertzmes.rig import Mode, models
from hertzmes.rig.ascii_cat import KenwoodRig
from hertzmes.rig.detect import probe_transport
from hertzmes.rig.presets import Preset, build_rig

from .emulators import EmuTransport, KenwoodEmu


class QmxEmu(KenwoodEmu):
    def __init__(self):
        super().__init__("020", baud=115200)
        self.mode = "6"

    def handle(self, c):
        if c == "VN":
            return "VN1_00_027;"
        if c in ("SM0", "DA", "DA0", "DA1"):
            return "?;"                       # not implemented by the radio
        return super().handle(c)


def test_detected_as_qrplabs_not_ts480():
    hit = probe_transport(EmuTransport(QmxEmu(), baud=1200))
    assert hit[:3] == ("qrplabs", 115200, "qrplabs-qmx")
    # a real TS-480 has no VN command and stays a TS-480
    assert probe_transport(EmuTransport(KenwoodEmu("020", baud=9600), baud=1200))[2] == "kenwood-ts480"


def test_driver_modes_and_no_transmit_on_connect():
    emu = QmxEmu()
    rig = KenwoodRig(lambda: EmuTransport(emu), models.get("qrplabs-qmx"))
    rig.open()
    st = rig.poll()
    assert st.mode == Mode.DATA_U and st.freq == 14_074_000 and st.ptt is False
    assert st.smeter is None                  # meter query rejected: quietly switched off
    rig.set_freq(7_078_000)
    rig.set_mode(Mode.CW)
    assert emu.freq == 7_078_000 and emu.mode == "3"
    rig.set_mode(Mode.DATA_U)
    assert emu.mode == "6" and "DA1" not in emu.log
    # connecting, polling, tuning and mode changes never send a transmit command
    assert not any(c.startswith("TX") or c == "TQ1" for c in emu.log) and emu.tx == "0"
    assert isinstance(build_rig(Preset("q", "qrplabs-qmx", port="COM9")), KenwoodRig)
