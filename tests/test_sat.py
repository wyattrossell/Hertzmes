"""Satellite radio work: the frequency table, Doppler, tuning plans, a radio with no CAT,
a transmit frequency of its own, and speech through the computer."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from hertzmes import sat, voice
from hertzmes.rig import Mode
from hertzmes.rig.base import RigError
from hertzmes.rig.other import ManualRig, SimRig
from hertzmes.rig.presets import Preset, build_rig

ISS_TLE = """ISS (ZARYA)
1 25544U 98067A   24001.50000000  .00016717  00000-0  10270-3 0  9009
2 25544  51.6400 208.9163 0006317  69.9862  25.2906 15.49560000 30005
SO-50
1 27607U 02058C   24001.50000000  .00002000  00000-0  30000-3 0  9990
2 27607  64.5550 120.0000 0030000  90.0000 270.0000 14.75000000100003
"""
OBS = sat.Observer(36.8, -84.0)                       # EM76
T0 = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)


# ---- the table -------------------------------------------------------------------------
def test_names_match_whole_words_only():
    assert [t.label for t in sat.transponders_for("ISS (ZARYA)")] == ["FM REPEATER", "SSTV PICTURES",
                                                                     "PACKET 145.825"]
    assert sat.transponders_for("SWISSCUBE") == []            # "ISS" is inside it
    assert sat.transponders_for("FUNCUBE-1 (AO-73)")[0].down == 145_960_000
    assert [t.label for t in sat.transponders_for("OSCAR 7 (AO-7)")] == ["LINEAR MODE B",
                                                                        "LINEAR MODE A (10 m)"]
    assert sat.transponders_for("TEVEL2-4")[0].up == 145_970_000
    assert sat.transponder_for("NOTHING-1") is None


def test_the_repeater_offsets_and_tones():
    so50 = sat.transponder_for("SAUDISAT 1C (SO-50)")
    assert (so50.down, so50.up, so50.tone, so50.arm_tone) == (436_795_000, 145_850_000, 67.0, 74.4)
    assert "67 Hz" in so50.describe() and "74.4 Hz" in so50.describe()
    po101 = sat.transponder_for("DIWATA-2B")
    assert (po101.down, po101.up, po101.tone) == (145_900_000, 437_500_000, 141.3)
    iss = sat.transponder_for("ISS (ZARYA)", "SSTV PICTURES")
    assert iss.kind == sat.DOWNLINK and iss.up == 0 and iss.down == 145_800_000
    assert sat.transponder_for("ISS (ZARYA)", "no such label").label == "FM REPEATER"


def test_linear_transponders_carry_their_passband():
    rs44 = sat.transponder_for("RS-44 (DOSAAF-85)")
    assert (rs44.down, rs44.up, rs44.width) == (435_640_000, 145_965_000, 60_000)
    assert rs44.invert and rs44.mode == "USB" and rs44.tx_mode == "LSB"
    mode_a = sat.transponder_for("OSCAR 7 (AO-7)", "LINEAR MODE A (10 m)")
    assert not mode_a.invert and mode_a.down == 29_450_000 and mode_a.tx_mode == "USB"


def test_the_operators_own_frequencies_come_first():
    mine = {"down": 436_800_000, "up": 145_855_000, "tone": 88.5, "mode": "FM"}
    tp = sat.transponder_for("SO-50", "", mine)
    assert (tp.label, tp.kind, tp.down, tp.up, tp.tone) == (sat.MINE, sat.FM, 436_800_000, 145_855_000, 88.5)
    assert sat.transponder_for("SO-50", "FM REPEATER", mine).down == 436_795_000      # the built-in is still there
    assert sat.transponder_for("NOTHING-1", "", {"down": 137_100_000}).kind == sat.DOWNLINK
    lin = sat.custom({"down": 435_640_000, "up": 145_965_000, "mode": "USB"})
    assert lin.kind == sat.LINEAR and lin.invert and lin.tx_mode == "LSB"
    assert sat.custom({}) is None and sat.custom(None) is None
    assert sat.transponder_for("SO-50", "", {}).label == "FM REPEATER"


# ---- Doppler ---------------------------------------------------------------------------
def test_doppler_moves_receive_and_transmit_opposite_ways():
    so50 = sat.transponder_for("SO-50")
    coming = sat.tuning(so50, -7.0)                   # approaching at 7 km/s
    assert coming.rx == pytest.approx(436_795_000 + 10_199, abs=2)      # heard high
    assert coming.tx == pytest.approx(145_850_000 - 3_405, abs=2)       # so send low
    going = sat.tuning(so50, +7.0)
    assert going.rx < so50.down < coming.rx and going.tx > so50.up > coming.tx
    overhead = sat.tuning(so50, 0.0)
    assert (overhead.rx, overhead.tx) == (so50.down, so50.up)
    assert sat.tuning(sat.transponder_for("ISS", "SSTV PICTURES"), -7.0).tx == 0.0


def test_agrees_with_the_older_downlink_shift():
    lk = sat.Look(0, 45, 800, -5.2)
    so50 = sat.transponder_for("SO-50")
    assert sat.tuning(so50, lk.range_rate).rx == pytest.approx(so50.down + lk.doppler(so50.down), abs=0.01)


def test_passband_offset_on_an_inverting_transponder():
    rs44 = sat.transponder_for("RS-44")
    t = sat.tuning(rs44, 0.0, offset=10_000)          # 10 kHz up the downlink
    assert (t.rx, t.tx) == (435_650_000, 145_955_000)  # is 10 kHz down the uplink
    mode_a = sat.transponder_for("AO-7", "LINEAR MODE A (10 m)")
    t = sat.tuning(mode_a, 0.0, offset=10_000)
    assert (t.rx, t.tx) == (29_460_000, 145_910_000)


def test_dial_rounds_to_the_radios_step():
    assert sat.dial(436_802_400, 5000) == 436_800_000
    assert sat.dial(436_802_600, 5000) == 436_805_000
    assert sat.dial(145_851_300, 2500) == 145_852_500


# ---- the plan for a hand-tuned radio ---------------------------------------------------
def _a_pass(name="SO-50", min_el=30):
    s = sat.parse_tle(ISS_TLE)[name]
    p = sat.next_passes(s, OBS, start=T0, hours=48, min_el=min_el, limit=1)[0]
    return s, p


def test_plan_walks_down_through_the_pass():
    s, p = _a_pass()
    tp = sat.transponder_for("SO-50")
    plan = sat.dial_plan(s, OBS, p, tp, 5000)
    rx = [st.rx for st in plan]
    assert plan[0].at == p.aos
    assert rx[0] > tp.down > rx[-1]                    # high at the start, low at the end
    assert all(a >= b for a, b in zip(rx, rx[1:]))     # and never back up
    assert tp.down in rx                               # the middle of the pass is on the nominal frequency
    assert all(st.rx % 5000 == 0 and st.tx % 5000 == 0 for st in plan)
    assert max(rx) - min(rx) <= 20_000                 # 70 cm: within 10 kHz either way
    assert all(st.tx == tp.up for st in plan)          # a 2 m FM uplink is left where it is
    assert len(plan) == 5                              # the usual five memories for SO-50
    assert all(a.at < b.at for a, b in zip(plan, plan[1:]))
    # every moment of the pass is within half a step of what the plan says
    t, i = p.aos, 0
    while t <= p.los:
        while i + 1 < len(plan) and plan[i + 1].at <= t:
            i += 1
        assert abs(sat.tuning(tp, sat.look(s, OBS, t).range_rate).rx - plan[i].rx) <= 2600
        t += timedelta(seconds=20)


def test_a_70cm_uplink_is_stepped_and_a_2m_one_is_not():
    po101 = sat.transponder_for("PO-101")              # down 145.900, up 437.500
    assert sat.hand_tuning(po101, -7.0, 5000) == (145_905_000, 437_490_000)
    assert sat.hand_tuning(po101, +7.0, 5000) == (145_895_000, 437_510_000)
    so50 = sat.transponder_for("SO-50")                # down 436.795, up 145.850
    assert sat.hand_tuning(so50, -7.0, 5000) == (436_805_000, 145_850_000)
    assert sat.hand_tuning(so50, -7.0, 2500) == (436_805_000, 145_850_000)
    assert sat.hand_tuning(sat.transponder_for("ISS", "SSTV PICTURES"), -7.0, 5000) == (145_805_000, 0)


def test_a_finer_step_means_more_changes():
    s, p = _a_pass()
    tp = sat.transponder_for("SO-50")
    assert len(sat.dial_plan(s, OBS, p, tp, 2500)) > len(sat.dial_plan(s, OBS, p, tp, 5000))


def test_receive_only_plan():
    s, p = _a_pass("ISS (ZARYA)", 20)
    plan = sat.dial_plan(s, OBS, p, sat.transponder_for("ISS", "SSTV PICTURES"), 5000)
    assert plan and all(st.tx == 0 for st in plan)
    assert {st.rx for st in plan} <= {145_795_000, 145_800_000, 145_805_000}


# ---- a radio with no CAT ---------------------------------------------------------------
class Line:
    def __init__(self):
        self.lines, self.closed = [], False

    def set_line(self, line, on):
        self.lines.append((line, on))

    def close(self):
        self.closed = True


def test_manual_rig_remembers_what_it_is_told_and_keys_by_line():
    line = Line()
    rig = ManualRig(lambda: line)
    rig.open()
    assert rig.cat is False and rig.tx_tune is False
    assert rig.poll().freq == 0 and rig.poll().mode == Mode.FM
    rig.set_freq(436_795_000)
    assert rig.poll().freq == 436_795_000
    rig.set_line("rts", True)
    assert line.lines == [("rts", True)]
    with pytest.raises(RigError):
        rig.set_ptt(True)
    with pytest.raises(RigError):
        rig.set_tx_freq(145_850_000)
    rig.close()
    assert line.closed


def test_manual_preset_needs_a_port_only_for_its_keying_line():
    with pytest.raises(RigError):
        build_rig(Preset("HT", "manual", ptt="rts"))
    vox = build_rig(Preset("HT", "manual", ptt="none"))
    vox.open()                                         # nothing to open
    with pytest.raises(RigError):
        vox.set_line("rts", True)
    assert isinstance(build_rig(Preset("HT", "manual", ptt="rts", ptt_port="COM99")), ManualRig)


def test_manager_keys_a_manual_radio_through_rts():
    from hertzmes.rig import manager as mgr_mod

    line = Line()
    real = mgr_mod.build_rig
    mgr_mod.build_rig = lambda preset: ManualRig(lambda: line)
    m = mgr_mod.RigManager(tx_timeout_s=180)
    try:
        m.connect_preset(Preset("HT", "manual", port="COM99", ptt="rts"))
        _wait(lambda: m.connected)
        assert m.cat is False and m.tx_tune is False
        m.set_freq(436_800_000)
        m.set_ptt(True)
        _wait(lambda: ("rts", True) in line.lines)
        m.set_ptt(False)
        _wait(lambda: ("rts", False) in line.lines)
        _wait(lambda: m.state.freq == 436_800_000)
    finally:
        mgr_mod.build_rig = real
        m.shutdown()
    assert line.closed


def _wait(cond, timeout=3.0):
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


# ---- a transmit frequency of its own ---------------------------------------------------
def test_sim_rig_takes_a_transmit_frequency():
    rig = SimRig()
    rig.set_freq(436_795_000)
    rig.set_tx_freq(145_850_000)
    st = rig.poll()
    assert st.split and st.tx_freq == 145_850_000 and st.freq == 436_795_000
    rig.split_off()
    assert not rig.poll().split


def test_kenwood_and_icom_and_hamlib_send_the_split_commands():
    from hertzmes.rig import models
    from hertzmes.rig.ascii_cat import KenwoodRig, YaesuRig
    from hertzmes.rig.icom import IcomRig, freq_to_bcd
    from hertzmes.rig.other import HamlibRig

    class Wire:
        def __init__(self, replies=()):
            self.sent, self.replies = [], list(replies)

        def write(self, data):
            self.sent.append(bytes(data))

        def flush_input(self):
            pass

        def read_until(self, term, timeout):
            return self.replies.pop(0) if self.replies else b""

    kw = KenwoodRig(None, models.get("kenwood-ts2000"))
    kw.t = Wire()
    kw.set_tx_freq(145_850_000)
    kw.set_tx_freq(145_849_000)
    assert kw.t.sent == [b"FB00145850000;", b"FT1;", b"FB00145849000;"]       # split switched on once

    ic = IcomRig(None, models.get("icom-ic705"))
    ok = b"\xfe\xfe\xe0\xa4\xfb\xfd"
    ic.t = Wire([ok, ok])
    ic.set_tx_freq(145_850_000)
    assert ic.t.sent == [b"\xfe\xfe\xa4\xe0\x25\x01" + freq_to_bcd(145_850_000) + b"\xfd",
                         b"\xfe\xfe\xa4\xe0\x0f\x01\xfd"]

    hl = HamlibRig(None)
    hl.t = Wire([b"RPRT 0\n", b"RPRT 0\n", b"RPRT 0\n"])
    hl.set_tx_freq(145_850_000)
    hl.set_tx_freq(145_849_000)
    assert hl.t.sent == [b"S 1 VFOB\n", b"I 145850000\n", b"I 145849000\n"]

    assert YaesuRig.tx_tune is False                   # not offered: the commands differ by model


# ---- speech through the computer -------------------------------------------------------
class FakeStream:
    def __init__(self, sd, kind, device, callback):
        self.sd, self.kind, self.device, self.callback = sd, kind, device, callback
        self.running = self.closed = False

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def close(self):
        self.closed = True


class FakeSd:
    """Four devices: 0 laptop microphone, 1 laptop speaker, 2 radio in, 3 radio out."""
    DEVICES = [("Laptop mic", 1, 0), ("Laptop speaker", 0, 2), ("Radio RX", 1, 0), ("Radio TX", 0, 2)]

    def __init__(self, default_in=0, default_out=1):
        self.streams = []
        self._defaults = (default_in, default_out)
        self.default = type("D", (), {"hostapi": 0})()

    def query_hostapis(self, index=None):
        api = {"name": "Fake", "default_input_device": self._defaults[0],
               "default_output_device": self._defaults[1]}
        return api if index is not None else [api]

    def query_devices(self, index=None):
        devs = [{"name": n, "hostapi": 0, "max_input_channels": i, "max_output_channels": o}
                for n, i, o in self.DEVICES]
        return devs if index is None else devs[index]

    def InputStream(self, device, callback, **kw):
        self.streams.append(FakeStream(self, "in", device, callback))
        return self.streams[-1]

    def OutputStream(self, device, callback, **kw):
        self.streams.append(FakeStream(self, "out", device, callback))
        return self.streams[-1]

    def stream(self, kind, device):
        return next(s for s in self.streams if (s.kind, s.device) == (kind, device) and not s.closed)

    def push(self, device, value, frames=480):
        self.stream("in", device).callback(np.full((frames, 1), value, dtype=np.float32), frames, None, None)

    def pull(self, device, frames=480):
        out = np.full((frames, 1), 9.0, dtype=np.float32)
        self.stream("out", device).callback(out, frames, None, None)
        return out[:, 0]


@pytest.fixture
def fake_sd(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "linux")      # no WASAPI look-up in the device helpers
    return FakeSd()


def test_voice_listens_until_talk_and_only_then_passes_the_microphone(fake_sd):
    link = voice.VoiceLink(sd=fake_sd)
    link.denoise = False                               # this test is about routing: the sound must pass unchanged
    said = []
    link.error.connect(said.append)
    assert link.start("Radio RX", "Radio TX") and not said and link.running
    assert all(s.running for s in fake_sd.streams) and len(fake_sd.streams) == 4

    fake_sd.push(2, 0.25)                              # the radio is heard on the speaker
    assert np.allclose(fake_sd.pull(1), 0.25)
    assert np.allclose(fake_sd.pull(1), 0.0)           # and silence once it has all been played
    fake_sd.push(0, 0.5)                               # the microphone goes nowhere
    assert np.allclose(fake_sd.pull(3), 0.0)

    link.talk(True)
    fake_sd.push(0, 0.5)
    assert np.allclose(fake_sd.pull(3), 0.5)           # now it reaches the radio
    assert link.mic_peak() == pytest.approx(0.5)
    fake_sd.push(2, 0.25)                              # and the speaker is quiet
    assert np.allclose(fake_sd.pull(1), 0.0)

    fake_sd.push(0, 0.5)
    link.talk(False)
    assert np.allclose(fake_sd.pull(3), 0.0)           # what was still waiting is not sent late
    fake_sd.push(2, 0.25)
    assert np.allclose(fake_sd.pull(1), 0.25)

    link.stop()
    assert all(s.closed for s in fake_sd.streams) and not link.running


def test_voice_does_not_fall_behind(fake_sd):
    link = voice.VoiceLink(sd=fake_sd)
    link.denoise = False                               # this test is about routing: the sound must pass unchanged
    assert link.start("Radio RX", "Radio TX")
    for i in range(100):                               # a second of audio nobody collected
        fake_sd.push(2, i / 100)
    got = np.concatenate([fake_sd.pull(1) for _ in range(100)])
    heard = got[got != 0.0]
    assert 0 < len(heard) <= voice.MAX_BUFFER + 480    # only the newest quarter second survives
    assert heard[-1] == pytest.approx(0.99)
    link.stop()


def test_voice_refuses_the_computers_own_devices(fake_sd):
    link = voice.VoiceLink(sd=fake_sd)
    said = []
    link.error.connect(said.append)
    assert not link.start("", "")                      # the preset names no sound device
    assert "SETUP > RADIOS" in said[-1] and not fake_sd.streams
    looped = FakeSd(default_in=2, default_out=1)       # Windows took the radio as its microphone
    link = voice.VoiceLink(sd=looped)
    link.error.connect(said.append)
    assert not link.start("Radio RX", "Radio TX")
    assert "default" in said[-1] and not looped.streams
    assert not link.start("Radio RX", "No such device") and "not found" in said[-1]
    link.talk(True)                                    # nothing to do, and no error
    assert not link.talking
