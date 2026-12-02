"""Kenwood TM-V71A: the driver against the pretend radio (hertzmes/rig/tmv71_sim.py), the
refusal to transmit outside the amateur bands, a whole satellite pass worked on both bands
at once, and the watchdogs. Nothing here has met the real radio."""

import time
from datetime import datetime, timedelta, timezone

import pytest
from PySide6.QtCore import QCoreApplication

from hertzmes import eventlog, idtimer, sat
from hertzmes.rig import Mode, RigError, manager as mgr_mod, models
from hertzmes.rig import kenwood_tmv71 as kw
from hertzmes.rig.detect import probe_transport
from hertzmes.rig.kenwood_tmv71 import TmV71Rig
from hertzmes.rig.manager import RigManager
from hertzmes.rig.other import HamlibRig
from hertzmes.rig.presets import Preset, build_rig
from hertzmes.rig.tmv71_sim import SimPort, TmV71Sim
from tests.emulators import EmuTransport, RigctldEmu
from tests.test_sat import ISS_TLE, OBS, T0

app = QCoreApplication.instance() or QCoreApplication([])
MODEL = models.get("kenwood-tmv71a")


def radio(sim=None, baud=None):
    sim = sim or TmV71Sim()
    port = SimPort(sim, baud)
    rig = TmV71Rig(lambda: port, MODEL)
    rig.open()
    return rig, sim, port


def writes(sim):
    """The FO lines that set something."""
    return [ln for ln in sim.log if ln.startswith("FO ") and "," in ln]


def wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---- connecting ------------------------------------------------------------------------------
def test_connect_and_identify():
    sim = TmV71Sim()
    sim.tx = True                                   # a program that died while keying left it so
    rig, sim, _ = radio(sim)
    assert rig.ident == "TM-V71" and sim.log[0] == "ID"
    assert sim.tx is False                          # connecting always puts the radio back to receive
    st = rig.poll()
    assert (st.freq, st.mode, st.ptt, st.split, st.smeter) == (146_520_000, Mode.FM, False, False, None)
    assert st.extra["radio"] == "TM-V71" and [b["freq"] for b in st.extra["bands"]] == [146_520_000, 446_000_000]


def test_another_radio_or_a_dead_line_is_not_taken_for_it():
    with pytest.raises(RigError, match="not a TM-V71"):
        radio(TmV71Sim(ident="TH-D74"))
    sim = TmV71Sim(baud=57600)
    port = SimPort(sim, 9600)                       # the wrong baud rate: the radio hears nothing
    with pytest.raises(RigError, match="no answer"):
        TmV71Rig(lambda: port, MODEL).open()
    assert port.closed
    assert radio(TmV71Sim(ident="TM-D710G"))[0].ident == "TM-D710G"     # the same commands


def test_the_model_list_and_presets_know_it():
    assert MODEL.protocol == "tmv71" and MODEL.baud == 57600 and MODEL.cat_ptt
    rig = build_rig(Preset("v", "kenwood-tmv71a", port="SIM"))
    assert isinstance(rig, TmV71Rig) and rig.full_duplex and rig.tx_tune and rig.tone_cat and rig.steps
    with pytest.raises(RigError, match="no serial port"):
        build_rig(Preset("v", "kenwood-tmv71a"))


def test_auto_detect_finds_it_with_a_question_that_only_reads():
    sim = TmV71Sim(baud=57600)
    hit = probe_transport(SimPort(sim, 1200))
    assert hit[:3] == ("tmv71", 57600, "kenwood-tmv71a")
    assert set(sim.log) <= {";ID;", "ID", ""} and not sim.sent
    assert probe_transport(SimPort(TmV71Sim(baud=9600, ident="TM-D710"), 1200))[2] == "kenwood-tmd710"


# ---- the exact words -------------------------------------------------------------------------
def test_every_line_ends_with_a_carriage_return_and_fo_is_spelt_exactly():
    rig, sim, port = radio()
    sent = []
    real = port.write
    port.write = lambda data: (sent.append(data), real(data))[1]
    rig.set_freq(145_850_000)
    assert all(d.endswith(b"\r") and d.count(b"\r") == 1 for d in sent)
    assert writes(sim) == ["FO 0,0145850000,0,0,0,0,0,0,08,08,000,00600000,0"]
    assert kw.cmd_fo_set(kw.Fo(1, 436_793_750, step=1, tone=1, tone_no=0, offset=5_000_000)) == \
        "FO 1,0436793750,1,0,0,1,0,0,00,08,000,05000000,0"
    assert (kw.cmd_id(), kw.cmd_bc_set(0, 1), kw.cmd_tx(), kw.cmd_rx(), kw.cmd_busy(1), kw.cmd_power_set(1, 2),
            kw.cmd_dual_set(False), kw.cmd_vm_set(0, 0)) == ("ID", "BC 0,1", "TX", "RX", "BY 1", "PC 1,2", "DL 0",
                                                              "VM 0,0")
    fo = kw.parse_fo("1,0436795000,A,2,1,0,1,0,08,12,023,05000000,1")
    assert (fo.band, fo.freq, fo.step, fo.shift, fo.reverse, fo.ctcss, fo.ctcss_no, fo.dcs_no, fo.offset, fo.mode) \
        == (1, 436_795_000, 10, 2, 1, 1, 12, 23, 5_000_000, 1)


def test_the_tone_table_is_the_references():
    assert len(kw.TONES) == 42
    assert [kw.tone_number(t) for t in (67.0, 74.4, 88.5, 91.5, 100.0, 141.3, 203.5, 254.1)] == \
        [0, 3, 8, 9, 12, 22, 32, 41]
    with pytest.raises(RigError, match="not one of this radio's tones"):
        kw.tone_number(68.0)


def test_frequencies_go_to_the_nearest_channel_the_radio_takes():
    assert kw.nearest_channel(145_851_300) == (145_850_000, 0)
    assert kw.nearest_channel(145_912_500) == (145_912_500, 1)       # a 12.5 kHz channel: sent as 6.25 kHz steps
    assert kw.nearest_channel(436_793_750) == (436_793_750, 1)
    assert kw.nearest_channel(436_797_000) == (436_795_000, 0)
    assert kw.nearest_channel(1_270_004_000) == (1_270_000_000, 3)   # up there the steps start at 10 kHz


# ---- both bands --------------------------------------------------------------------------------
def test_set_and_read_frequency_on_both_bands():
    rig, sim, _ = radio()
    rig.set_freq(145_851_300)                       # band A, to the nearest channel
    rig.set_band_freq(1, 436_793_750)               # band B, a 6.25 kHz channel
    assert sim.fo[0][1:3] == [145_850_000, 0] and sim.fo[1][1:3] == [436_793_750, 1]
    st = rig.poll()
    assert st.freq == 145_850_000 and [b["freq"] for b in st.extra["bands"]] == [145_850_000, 436_793_750]
    n = len(writes(sim))
    rig.set_freq(145_850_000)                       # already there: nothing is sent
    assert len(writes(sim)) == n
    rig.set_rx_band(1)                              # band B as the receiver: the roles swap
    rig.set_freq(435_000_000)
    assert sim.fo[1][1] == 435_000_000 and rig.poll().freq == 435_000_000 and rig.tx_band == 0


def test_a_band_on_a_memory_is_put_in_vfo_mode_first():
    rig, sim, _ = radio()
    sim.vm[0] = 1
    rig.set_freq(147_000_000)
    assert sim.vm[0] == 0 and sim.fo[0][1] == 147_000_000 and "VM 0,0" in sim.log


def test_a_frequency_the_radio_will_not_take_is_explained():
    rig, sim, _ = radio()
    with pytest.raises(RigError, match="will not take 50.0000 MHz on band A"):
        rig.set_freq(50_000_000)
    assert sim.fo[0][1] == 146_520_000
    with pytest.raises(RigError, match="FM"):
        rig.set_mode(Mode.USB)
    rig.set_band_freq(0, 121_500_000)
    rig.set_mode(Mode.AM)
    assert sim.fo[0][12] == 2 and rig.poll().mode == Mode.AM


def test_squelch_state_is_read_and_there_is_no_s_meter_to_read():
    rig, sim, _ = radio()
    sim.busy = [1, 0]
    st = rig.poll()
    assert [b["busy"] for b in st.extra["bands"]] == [True, False] and st.smeter is None
    assert sim.handle("SM 0") == "?"                # the radio has no such command
    with pytest.raises(RigError, match="did not understand"):
        rig._ask("SM 0")


def test_power_and_single_band_display():
    rig, sim, _ = radio()
    rig.set_power(2)                                # the band that transmits
    rig.set_power(1, 1)
    assert sim.power == [2, 1] and "PC 0,2" in sim.log
    rig.set_dual(False)
    assert sim.single == 1
    rig._polls = 0
    assert rig.poll().extra["dual"] is False and [b["power"] for b in rig.poll().extra["bands"]] == [2, 1]
    with pytest.raises(RigError):
        rig.set_power(3)


# ---- the pretend radio itself: lines it must not accept -------------------------------------------
def test_malformed_lines_are_turned_away():
    sim = TmV71Sim()
    for line in ("ZZ", "id", "FO", "FO 2", "FO 0,145850000", "FO 0,0145850000,0,0,0,0,0,0,08,08,000,00600000",
                 "FO 0,0145850000,0,0,0,0,0,0,08,08,000,00600000,0,0", "FO 0,0145850000,0,3,0,0,0,0,08,08,000,00600000,0",
                 "FO 0,0145850000,0,0,0,0,0,0,42,08,000,00600000,0", "FO 0,01458500x0,0,0,0,0,0,0,08,08,000,00600000,0",
                 "BC 0,5", "BC 0", "PC 0,9", "PC", "TX 1", "RX now", "BY", "BY 2", "DL 2", "VM 0,7", "ID 1", ""):
        assert sim.handle(line) == "?", line
    for line in ("FO 0,0145851000,0,0,0,0,0,0,08,08,000,00600000,0",      # not on the step
                 "FO 0,0050000000,0,0,0,0,0,0,08,08,000,00600000,0",      # band A does not go there
                 "FO 0,0900000000,3,0,0,0,0,0,08,08,000,00600000,0"):     # only band B does
        assert sim.handle(line) == "N", line
    assert sim.fo[0][1] == 146_520_000 and not sim.sent


def test_an_answer_that_makes_no_sense_is_an_error_not_a_guess():
    rig, sim, _ = radio()
    real = sim.handle
    sim.handle = lambda line: "FO 0,014585" if line == "FO 0" else real(line)
    with pytest.raises(RigError, match="fields"):
        rig.poll()
    sim.handle = lambda line: "FO 0,01458x0000,0,0,0,0,0,0,08,08,000,00600000,0" if line == "FO 0" else real(line)
    with pytest.raises(RigError, match="cannot be read"):
        rig.poll()
    sim.handle = lambda line: "FO 1,0446000000,0,0,0,0,0,0,08,08,000,05000000,0" if line == "FO 0" else real(line)
    with pytest.raises(RigError, match="answered for another"):
        rig.poll()
    sim.handle = lambda line: "BC 3,1" if line == "BC" else real(line)
    with pytest.raises(RigError, match="makes no sense"):
        rig.poll()


# ---- transmitting, and where it will not -----------------------------------------------------------
def test_ptt_by_cat():
    rig, sim, _ = radio()
    rig.set_ptt(True)
    assert sim.tx and sim.sent == [("cat", 146_520_000)] and rig.poll().ptt
    rig.set_ptt(False)
    assert not sim.tx and not rig.poll().ptt
    sim.rx_answer = "N"                             # a radio that refuses RX when it is already receiving
    rig.set_ptt(False)


@pytest.mark.parametrize("hz", [151_000_000, 143_995_000, 144_000_000, 148_000_000, 162_550_000, 420_000_000,
                                450_000_000, 462_562_500])
def test_keying_outside_the_amateur_bands_is_refused(hz):
    rig, sim, _ = radio()
    sim.fo[0][1] = hz                               # the operator turned the knob there: the radio would transmit
    with pytest.raises(RigError, match="TRANSMIT REFUSED"):
        rig.set_ptt(True)
    assert not sim.tx and not sim.sent and "TX" not in sim.log
    assert rig.poll().extra["bands"][0]["tx_ok"] is False


@pytest.mark.parametrize("hz", [144_005_000, 146_520_000, 147_995_000, 430_005_000, 446_000_000, 449_995_000])
def test_keying_inside_them_is_not(hz):
    rig, sim, _ = radio()
    rig.set_freq(hz)
    rig.set_ptt(True)
    assert sim.sent == [("cat", hz)]


def test_a_repeater_shift_that_leaves_the_band_is_refused_too():
    rig, sim, _ = radio()
    sim.fo[0][1], sim.fo[0][3] = 147_900_000, 1     # +600 kHz: it would transmit on 148.5
    with pytest.raises(RigError, match="148.5000 MHz"):
        rig.set_ptt(True)
    sim.fo[0][3] = 2                                # -600 kHz: 147.3, fine
    rig.set_ptt(True)
    assert sim.sent == [("cat", 147_300_000)]
    rig.set_ptt(False)
    sim.fo[0][1], sim.fo[0][4] = 144_300_000, 1     # reversed: which of the two it sends on is not known,
    with pytest.raises(RigError, match="143.7000 MHz"):   # and one of them is outside
        rig.set_ptt(True)


def test_a_transmit_frequency_outside_them_is_never_set():
    rig, sim, _ = radio()
    for hz in (151_000_000, 143_000_000, 451_000_000, 222_000_000):
        with pytest.raises(RigError, match="TRANSMIT FREQUENCY REFUSED"):
            rig.set_tx_freq(hz)
    assert sim.fo[1][1] == 446_000_000 and not writes(sim) and (sim.ctrl, sim.ptt) == (0, 0)


REAL_MENU = "1,4,0,1,0,4,1,0,10,0,0,0,0,0,0,2,0,0,0,0,2,0,1,0,0,8,0,0,00,02,14,0D,0C,0E,0,0,0,1,0,4,1,1"


def test_the_data_band_is_read_from_the_radio_s_menu():
    """What the user's TM-V71A answered to MU on 2026-12-01, when its DATA socket was seen to
    transmit on band B: field 38 is that band, field 39 the DATA speed."""
    assert kw.cmd_menu_read() == "MU"
    assert kw.parse_menu_data(REAL_MENU) == (kw.B, kw.B, 1200)
    fields = REAL_MENU.split(",")
    for code, want in ((0, (kw.A, kw.A)), (1, (kw.B, kw.B)), (2, (kw.A, kw.B)), (3, (kw.B, kw.A))):
        fields[37] = str(code)
        assert kw.parse_menu_data(",".join(fields))[:2] == want
    fields[38] = "1"
    assert kw.parse_menu_data(",".join(fields))[2] == 9600
    for odd in ("", "1,2,3", REAL_MENU + ",0", ",".join(fields[:37] + ["9"] + fields[38:]),
                ",".join(fields[:37] + ["x"] + fields[38:])):
        assert kw.parse_menu_data(odd) is None      # anything else: nothing is assumed

    rig, sim, _ = radio()
    assert rig.data == (kw.A, kw.A, 1200) and "MU" in sim.log
    x = rig.poll().extra
    assert (x["data_tx"], x["data_rx"], x["data_speed"]) == (0, 0, 1200)
    sim.data_band, sim.data_speed = 3, 1            # the operator changes menus 517 and 518
    for _ in range(13):
        x = rig.poll().extra                        # noticed at the next slow look
    assert (x["data_tx"], x["data_rx"], x["data_speed"]) == (1, 0, 9600)
    assert not [ln for ln in sim.log if ln.startswith("MU ")]      # the menu is only ever read


def test_keying_through_the_data_socket_is_judged_on_the_data_band():
    rig, sim, _ = radio()
    sim.fo[1][1] = 462_562_500                      # band B is somewhere it must not transmit
    rig.check_tx("cat")                             # by CAT it transmits on band A: allowed
    rig.check_tx("rts")                             # and so does the DATA socket, set to band A
    rig.poll()
    assert not rig.tx_fault and not rig.tx_fault_data
    sim.data_band = 1                               # the operator sets the DATA band to B
    with pytest.raises(RigError, match=r"band B is on 462.5625 MHz.*DATA BAND \(menu 517\), which is band B"):
        rig.check_tx("rts")                         # asked afresh: no waiting for a poll
    rig.check_tx("cat")
    rig.poll()
    assert "the DATA socket transmits on it" in rig.tx_fault_data and not rig.tx_fault
    sim.data_band = 2                               # transmit on A, hear B
    rig.check_tx("rts")
    sim.data_band = 3                               # transmit on B, hear A
    with pytest.raises(RigError, match="TRANSMIT REFUSED: band B"):
        rig.check_tx("rts")
    sim.fo[1][1], sim.fo[0][1] = 446_000_000, 151_820_000
    rig.check_tx("rts")                             # band A is out of band now, but nothing transmits there
    with pytest.raises(RigError, match="band A"):
        rig.check_tx("cat")


def test_a_radio_that_will_not_tell_its_data_band_needs_both_bands_inside():
    sim = TmV71Sim()
    sim.menu = False                                # it does not understand MU
    rig, sim, _ = radio(sim)
    assert rig.data is None and rig.poll().extra["data_tx"] is None
    sim.fo[1][1] = 462_562_500
    rig.check_tx("cat")
    with pytest.raises(RigError, match="would not tell the computer, so both bands have to be inside"):
        rig.check_tx("rts")
    rig.poll()
    assert "may be transmitting" in rig.tx_fault_data and not rig.tx_fault


def test_pretend_radio_answers_as_the_real_one_did():
    rig, sim, port = radio()
    assert sim.handle("TX") == "TX 0" and sim.handle("RX") == "RX"
    sim.busy = [1, 1]                               # both squelches open, as on the bench
    sim.handle("BC 1,1")
    assert sim.handle("TX") == "TX 1"               # the real radio's answer with band B as the PTT band
    assert (sim.handle("BY 0"), sim.handle("BY 1")) == ("BY 0,1", "BY 1,0")     # the sending band reads 0
    sim.handle("RX")
    assert sim.handle("BY 1") == "BY 1,1"
    sim.data_band = 1
    port.set_line("rts", True)                      # keyed through the DATA socket: band B again
    assert sim.handle("BY 1") == "BY 1,0" and sim.sent[-1] == ("data", 446_000_000)
    port.set_line("rts", False)
    assert sim.handle("MU") == "MU " + REAL_MENU and sim.handle("MU 1,2") == "?"


def test_split_onto_the_other_band_with_the_uplink_tone():
    rig, sim, _ = radio()
    sim.fo[1][3], sim.single = 2, 1                 # band B was left with a repeater shift, one band showing
    rig._polls = 0
    rig.poll()
    rig.set_tx_tone(67.0)
    rig.set_tx_freq(145_850_000)
    rig.set_freq(436_795_000)
    assert sim.fo[1] == [1, 145_850_000, 0, 0, 0, 1, 0, 0, 0, 8, 0, 5_000_000, 0]      # no shift, tone 67.0 sent
    assert (sim.ctrl, sim.ptt, sim.single) == (0, 1, 0)                                 # PTT on B, both bands on
    st = rig.poll()
    assert st.split and (st.freq, st.tx_freq) == (436_795_000, 145_850_000)
    assert st.extra["bands"][1]["tone"] == 67.0 and st.extra["ptt"] == 1
    rig.set_ptt(True)
    assert sim.sent == [("cat", 145_850_000)]
    rig.set_ptt(False)
    rig.set_tx_tone(0)
    assert sim.fo[1][5] == 0
    with pytest.raises(RigError, match="not one of this radio's tones"):
        rig.set_tx_tone(68.0)
    rig.split_off()
    assert (sim.ctrl, sim.ptt) == (0, 0) and not rig.poll().split


# ---- a whole pass, both bands at once ----------------------------------------------------------------
def test_a_pass_keeps_both_bands_on_the_doppler_curve_without_thrashing():
    s = sat.parse_tle(ISS_TLE)["SO-50"]
    p = sat.next_passes(s, OBS, start=T0, hours=48, min_el=30, limit=1)[0]
    tp = sat.transponder_for("SO-50")
    rig, sim, _ = radio()
    rig.set_tx_tone(tp.tone)
    step, sent, t, n = 5000, (None, None), p.aos, 0
    talking = (p.tca - timedelta(seconds=20), p.tca + timedelta(seconds=20))      # one over across closest approach
    while t <= p.los:
        lk = sat.look(s, OBS, t)
        tn = sat.tuning(tp, lk.range_rate)
        # the downlink and the uplink are each worked out from the range rate, then rounded
        assert tn.rx == pytest.approx(tp.down + lk.doppler(tp.down), abs=0.5)
        assert tn.tx == pytest.approx(tp.up - lk.doppler(tp.up), abs=1.0)
        rx, tx = sat.dial(tn.rx, step), sat.dial(tn.tx, step)
        want = talking[0] <= t <= talking[1]
        if want != sim.tx:
            rig.set_ptt(want)
        new_rx, new_tx, sent = sat.retune(sent, rx, tx, 250, not sim.tx)
        if new_rx is not None:
            rig.set_freq(new_rx)
        if new_tx is not None:
            rig.set_tx_freq(new_tx)
        # the receiver is never more than half a step from the true downlink, keyed or not
        assert abs(sim.fo[0][1] - tn.rx) <= step / 2 + 1
        if not sim.tx:
            assert abs(sim.fo[1][1] - tn.tx) <= step / 2 + 1     # and the uplink is right before PTT is pressed
        t += timedelta(seconds=0.5)                               # twice a second
        n += 1
    down = [f for b, f in sim.moved if b == 0]
    up = [f for b, f in sim.moved if b == 1]
    assert n > 600                                                # ten minutes or so, twice a second
    assert down[0] > tp.down > down[-1] and all(a - b == step for a, b in zip(down, down[1:]))    # falls, one step at a time
    assert up[0] < tp.up < up[-1] and all(b - a == step for a, b in zip(up, up[1:]))              # rises
    assert len(down) <= 6 and len(up) <= 3
    assert len(writes(sim)) == len(down) + len(up) + 1            # one line per move (and one for the tone): no thrashing
    assert len(sim.sent) == 1 and kw.in_ham_band(sim.sent[0][1]) and abs(sim.sent[0][1] - tp.up) <= step
    assert sim.fo[1][5] == 1 and sim.fo[1][8] == 0 and (sim.ctrl, sim.ptt) == (0, 1)


def test_retune_sends_only_what_has_moved():
    assert sat.retune((None, None), 100, 200, 5) == (100, 200, (100, 200))
    assert sat.retune((100, 200), 100, 200, 5) == (None, None, (100, 200))
    assert sat.retune((100, 200), 103, 196, 5) == (None, None, (100, 200))
    assert sat.retune((100, 200), 105, 196, 5) == (105, None, (105, 200))
    assert sat.retune((100, 200), 105, 195, 5, may_move_tx=False) == (105, None, (105, 200))
    assert sat.retune((100, None), 100, 0, 5) == (None, None, (100, None))        # nothing to transmit to


# ---- through the rig manager: the watchdogs ------------------------------------------------------------
class Station:
    """A manager connected to its own pretend radio."""

    def __init__(self, monkeypatch, ptt="cat", tx_timeout_s=180):
        self.sim = TmV71Sim()
        self.port = SimPort(self.sim)
        monkeypatch.setattr(mgr_mod, "build_rig", lambda p: TmV71Rig(lambda: self.port, MODEL))
        self.m = RigManager(tx_timeout_s)
        self.errors, self.events = [], []
        self.m.error.connect(self.errors.append)
        self.m.on_event = self.events.append
        self.preset = Preset("V71", "kenwood-tmv71a", port="COM99", ptt=ptt)
        self.m.connect_preset(self.preset)
        assert wait(lambda: self.m.connected and self.m.state.extra)

    def said(self, text):
        return any(text in e for e in self.errors)


@pytest.fixture
def station(monkeypatch):
    made = []

    def make(**kw_):
        made.append(Station(monkeypatch, **kw_))
        return made[-1]
    yield make
    for s in made:
        s.m.shutdown()


def test_manager_flags_and_events(station):
    s = station()
    assert s.m.full_duplex and s.m.tone_cat and s.m.tx_tune and s.m.steps == (5000, 6250) and s.m.cat
    s.m.set_freq(145_850_000)
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx and any("TRANSMITTING" in e for e in s.events))
    s.m.set_ptt(False)
    assert wait(lambda: not s.sim.tx)
    s.m.do("set_power", 2)
    s.m.do("no_such_thing")
    assert wait(lambda: s.said("cannot do that"))
    assert s.sim.power[0] == 2
    text = "\n".join(s.events)
    assert "CONNECTED V71 [Kenwood TM-V71A] PTT by cat" in text and "RECEIVE 145.850000 MHz" in text
    assert "PTT ON by cat\nTRANSMITTING ON 145.850000 MHz" in text      # the frequency as read from the radio
    assert "PTT OFF" in text and "set_power 2" in text


@pytest.mark.parametrize("method", ["cat", "rts"])
def test_manager_refuses_to_key_out_of_band_by_either_method(station, method):
    s = station(ptt=method)
    s.sim.fo[0][1] = 151_820_000                    # MURS: this radio would transmit there
    s.m.set_ptt(True)
    assert wait(lambda: s.said("TRANSMIT REFUSED"))
    assert not s.sim.sent and not s.port.lines["rts"] and not s.m.state.ptt
    assert any("REFUSED" in e for e in s.events)


def test_data_socket_keying_and_it_is_unkeyed_the_way_it_was_keyed(station):
    s = station(ptt="rts")
    s.m.set_ptt(True)
    assert wait(lambda: s.port.lines["rts"])
    assert s.sim.sent == [("data", 146_520_000)] and "TX" not in s.sim.log
    s.preset.ptt = "cat"                            # changed while keyed (the panel refuses; this is the backstop)
    s.m.set_ptt(False)
    assert wait(lambda: not s.port.lines["rts"])


def test_pass_watchdog_unkeys_when_the_pass_engine_stalls(station):
    s = station()
    s.m.pass_alive(0.6)
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx)
    end = time.time() + 1.5                         # the pass page goes on updating: the radio stays keyed
    while time.time() < end:
        s.m.pass_alive(0.6)
        app.processEvents()
        time.sleep(0.05)
    assert s.sim.tx and not s.errors
    assert wait(lambda: not s.sim.tx, 4), "a stalled pass engine left the radio keyed"      # ...and now it stops
    assert wait(lambda: s.said("Pass watchdog")) and not s.m.state.ptt
    s.errors.clear()
    s.m.pass_done()                                 # the pass is over: keying no longer depends on it
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx)
    time.sleep(1.0)
    app.processEvents()
    assert s.sim.tx and not s.errors


def test_tx_watchdog_still_applies(station):
    s = station(tx_timeout_s=0.5)
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx)
    assert wait(lambda: not s.sim.tx) and wait(lambda: s.said("TX watchdog"))


def test_knob_turned_out_of_band_while_keyed_stops_the_transmission(station):
    s = station()
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx)
    s.sim.fo[0][1] = 150_000_000
    assert wait(lambda: not s.sim.tx) and wait(lambda: s.said("TRANSMISSION STOPPED"))


def test_stop_tx_unkeys_whatever_the_program_believes(station):
    s = station()
    s.sim.handle("TX")                              # keyed behind the program's back
    s.port.lines["rts"] = True
    s.m.stop_tx()
    assert wait(lambda: not s.sim.tx and not s.port.lines["rts"])
    assert any(e.startswith("STOP TX") for e in s.events)


@pytest.mark.parametrize("method", ["cat", "rts"])
def test_a_radio_that_stops_answering_is_unkeyed_and_let_go(station, method):
    s = station(ptt=method)
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx or s.port.lines["rts"])
    s.sim.silent = True                             # the CAT cable came out
    assert wait(lambda: s.said("stopped answering"), 6)
    assert wait(lambda: not s.m.connected, 6) and s.said("Lost contact")
    assert not s.port.lines["rts"] and s.port.closed
    assert s.sim.log[-1] == "RX"                    # the last thing sent down the line


def test_a_serial_port_that_vanishes_is_handled(station):
    s = station()
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx)
    s.port.broken = True                            # the USB plug was pulled
    assert wait(lambda: not s.m.connected, 6)
    assert s.said("Lost contact") and not s.m.state.ptt and s.port.closed
    s.m.set_ptt(True)                               # and afterwards: an error, not a crash
    assert wait(lambda: s.said("no radio connected"))


def test_disconnect_and_exit_release_ptt(station):
    s = station()
    s.m.set_ptt(True)
    assert wait(lambda: s.sim.tx)
    s.m.disconnect_rig()
    assert wait(lambda: not s.m.connected) and not s.sim.tx
    s2 = station(ptt="rts")
    s2.m.set_ptt(True)
    assert wait(lambda: s2.port.lines["rts"])
    s2.m.shutdown()
    assert not s2.port.lines["rts"] and s2.port.closed


# ---- the same radio through Hamlib -----------------------------------------------------------------------
def test_hamlib_model_refuses_out_of_band_too():
    model = models.get("kenwood-tmv71a-hamlib")
    emu = RigctldEmu()
    rig = HamlibRig(lambda: EmuTransport(emu), model)
    rig.open()
    rig.set_ptt(True)                               # 432.1 MHz
    assert emu.tx == 1
    rig.set_ptt(False)
    emu.freq = 151_820_000
    with pytest.raises(RigError, match="TRANSMIT REFUSED"):
        rig.set_ptt(True)
    with pytest.raises(RigError, match="TRANSMIT REFUSED"):
        rig.check_tx("rts")
    assert emu.tx == 0
    with pytest.raises(RigError, match="TRANSMIT FREQUENCY REFUSED"):
        rig.set_tx_freq(155_000_000)
    plain = HamlibRig(lambda: EmuTransport(emu), models.get("hamlib"))     # any other radio: no limits of ours
    plain.open()
    plain.set_ptt(True)
    assert emu.tx == 1


# ---- the callsign reminder and the event log -----------------------------------------------------------
def test_id_reminder_counts_ten_minutes_of_a_contact():
    r = idtimer.IdReminder(10, lead_s=60, idle_s=180)
    assert not r.update(False, 0)                   # nothing transmitted: nothing to remind of
    assert not r.update(False, 5000)
    t0 = 10_000
    told = [t for t in range(t0, t0 + 1300, 5) if r.update((t - t0) % 60 < 20, t)]     # an over every minute
    assert told == [t0 + 540, t0 + 1080]            # at nine minutes, and nine minutes after that
    r = idtimer.IdReminder(10)
    assert not any(r.update(t < 30, t) for t in range(0, 3000, 5))      # one short call, then silence: no reminder
    r = idtimer.IdReminder(0)
    assert not any(r.update(True, t) for t in range(0, 3000, 5))        # switched off


def test_event_log_keeps_timestamped_lines_and_rolls_over(tmp_path):
    log = eventlog.EventLog(tmp_path / "radio_events.log", max_bytes=400)
    for i in range(30):
        log.write(f"PTT ON by cat,\n 145.850000 MHz #{i}")
    lines = (tmp_path / "radio_events.log").read_text().splitlines()
    assert (tmp_path / "radio_events.log.1").exists() and 1 <= len(lines) < 30
    assert lines[-1].endswith("PTT ON by cat, 145.850000 MHz #29")
    stamp = lines[-1].split("  ")[0]
    assert datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) and stamp.endswith("Z")
    assert log.tail(3)[-1] == lines[-1] and len(log.tail(3)) == 3


def test_the_band_that_transmits_follows_how_the_radio_is_keyed():
    sim = TmV71Sim()
    sim.data_band = 1                               # the DATA socket is on band B, as on the user's radio
    rig, sim, _ = radio(sim)
    st = rig.poll()
    assert st.extra["tx"] == 0 and st.extra["ptt"] == 0 and not st.split        # by CAT: the PTT band, A
    rig.data_keying = True                          # the preset keys through the DATA socket
    st = rig.poll()
    assert st.extra["tx"] == 1 and st.extra["ptt"] == 0                         # the radio's own PTT band is not it
    assert st.split and st.tx_freq == 446_000_000 and st.freq == 146_520_000
    rig.set_rx_band(1)                              # MAIN on the band the sound interface hears
    st = rig.poll()
    assert not st.split and st.freq == 446_000_000 and st.extra["tx"] == 1


@pytest.mark.parametrize("method,data", [("cat", False), ("rts", True)])
def test_manager_tells_the_driver_how_the_radio_is_keyed(station, method, data):
    s = station(ptt=method)
    assert wait(lambda: s.m.state.extra is not None and "tx" in s.m.state.extra)
    assert wait(lambda: s.m._rig.data_keying is data)
