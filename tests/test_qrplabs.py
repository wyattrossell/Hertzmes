"""QRP Labs QMX / QDX: TS-480 style CAT with digital on mode 6.

The emulator answers as a real QMX did on 2026-11-22 (firmware 1_04_010): `IF;` gave
`IF00014077000     +00000000006001000 ;` with the radio in split, receiving on VFO A
(14.077 MHz) and set to transmit on VFO B (14.074 MHz); `SP0;` took it out of split.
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
        self.freq_b = 14_074_000

    def handle(self, c):
        if c == "VN":
            return "VN1_04_010QMX;"
        if c == "SP":
            return f"SP{self.split};"
        if c in ("SP0", "SP1"):
            self.fr, self.ft = "0", c[2]            # split: receive on A, transmit on B
            return ""
        if c == "SM":
            return "SM026;"                         # the real radio on a dummy load; the scale is not known
        if c in ("SM0", "DA", "DA0", "DA1"):
            return "?;"                             # not implemented by the radio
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
    assert st.split is False and st.tx_freq == 0
    rig.set_freq(7_078_000)
    rig.set_mode(Mode.CW)
    assert emu.freq == 7_078_000 and emu.mode == "3"
    rig.set_mode(Mode.DATA_U)
    assert emu.mode == "6" and "DA1" not in emu.log
    # connecting, polling, tuning and mode changes never send a transmit command
    assert not any(c.startswith("TX") or c == "TQ1" for c in emu.log) and emu.tx == "0"
    assert isinstance(build_rig(Preset("q", "qrplabs-qmx", port="COM9")), KenwoodRig)


def test_split_as_the_real_radio_reported_it():
    emu = QmxEmu()
    emu.freq, emu.ft = 14_077_000, "1"
    assert emu.handle("IF") == "IF00014077000     +00000000006001000 ;"         # the real radio's reply, exactly
    rig = KenwoodRig(lambda: EmuTransport(emu), models.get("qrplabs-qmx"))
    rig.open()
    st = rig.poll()
    assert st.split is True and st.freq == 14_077_000 and st.tx_freq == 14_074_000      # it would send on VFO B
    emu.log.clear()
    rig.split_off()
    assert emu.log == ["SP0"]                                                   # one command, and not a transmit one
    st = rig.poll()
    assert st.split is False and st.tx_freq == 0 and st.freq == 14_077_000
    assert emu.handle("IF") == "IF00014077000     +00000000006000000 ;"         # as the real radio then answered
    assert emu.tx == "0"


def test_kenwood_split_is_ended_by_transmitting_on_the_receive_vfo():
    emu = KenwoodEmu("021")                   # TS-590: no SP command, split is FT differing from FR
    emu.ft = "1"
    rig = KenwoodRig(lambda: EmuTransport(emu), models.get("kenwood-ts590s"))
    rig.open()
    st = rig.poll()
    assert st.split is True and st.tx_freq == 14_200_000
    rig.split_off()
    assert emu.ft == "0" and "SP0" not in emu.log and rig.poll().split is False
    emu.fr, emu.ft = "1", "0"                 # receiving on B, transmitting on A
    st = rig.poll()
    assert st.split is True and st.tx_freq == 14_074_000
    rig.split_off()
    assert (emu.fr, emu.ft) == ("1", "1")


def test_a_qmx_is_always_sent_full_scale_sound():
    """Seen with a second receiver on 2026-12-19: the QMX made no power at 0.80 of full scale and full power
    at 0.85, so TX LEVEL (50 = 0.45) left it keyed and silent. Other radios still follow the setting."""
    from types import SimpleNamespace as NS
    from hertzmes.ui.pages_digi import DigiPage
    assert models.get("qrplabs-qmx").full_audio and models.get("qrplabs-qdx").full_audio
    assert not models.get("yaesu-ft891").full_audio and not models.get("qrplabs-qcx").full_audio

    def page(model, connected=True):
        rig = NS(connected=connected, preset=NS(model=models.get(model)))
        return NS(ctx=NS(rig=rig, tx_level=lambda: 50))
    assert DigiPage.amplitude(page("qrplabs-qmx")) == 1.0
    assert DigiPage.amplitude(page("yaesu-ft891")) == 0.45
    assert DigiPage.amplitude(page("qrplabs-qmx", connected=False)) == 0.45


def test_what_a_qmx_cannot_send_is_refused_with_the_reason():
    """A QMX makes one steady tone at a time: PSK31 and packet are refused before anything is keyed, the
    modes nobody has tried on it get a caution, and other radios are told nothing."""
    from types import SimpleNamespace as NS
    from hertzmes.ui.pages_digi import DigiPage

    def page(model, connected=True):
        return NS(ctx=NS(rig=NS(connected=connected, preset=NS(model=models.get(model)))))
    qmx, ft891 = page("qrplabs-qmx"), page("yaesu-ft891")
    assert "cannot send PSK31" in DigiPage.radio_cannot(qmx, "PSK31") and "Receiving PSK31 works" in DigiPage.radio_cannot(qmx, "PSK31")
    assert "cannot send packet" in DigiPage.radio_cannot(qmx, "PKT")
    for kind in ("", "FT8", "RTTY", "SSTV", "ALE"):
        assert DigiPage.radio_cannot(qmx, kind) == ""
    for kind in ("RTTY", "SSTV", "ALE"):
        assert "has not been tried" in DigiPage.radio_may_not(qmx, kind)
    assert DigiPage.radio_may_not(qmx, "FT8") == "" and DigiPage.radio_may_not(qmx, "PSK31") == ""
    for kind in ("PSK31", "PKT", "RTTY", "SSTV", "ALE", ""):
        assert DigiPage.radio_cannot(ft891, kind) == "" and DigiPage.radio_may_not(ft891, kind) == ""
        assert DigiPage.radio_cannot(page("qrplabs-qmx", connected=False), kind) == ""
