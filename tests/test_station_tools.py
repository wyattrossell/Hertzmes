"""A batch of station tools: the APRS digipeater, the antenna pattern and true north from a
rotator sweep, pointing the antenna at something on the map, weather-balloon flights and
where they land, real Morse from a radio's own keyer, and transmit audio set from the ALC."""

import math
import time

import pytest
from PySide6.QtCore import QCoreApplication

from hertzmes import ax25, balloon, df, foxhunt, tracks, txlevel
from hertzmes.rig import Mode, RigError, manager as mgr_mod, models
from hertzmes.rig.ascii_cat import KenwoodRig, YaesuRig
from hertzmes.rig.manager import RigManager
from hertzmes.rig.presets import Preset
from hertzmes.rotor import RotorManager
from tests.emulators import EmuTransport, YaesuEmu
from tests.test_qrplabs import QmxEmu

app = QCoreApplication.instance() or QCoreApplication([])


def wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---- the digipeater ---------------------------------------------------------------------------
def frame(path, source="K1ABC-9", info=b"!3707.74N/08404.98W>"):
    return ax25.Frame("APRS", source, list(path), info)


def test_fill_in_digipeater_takes_the_place_of_wide1_1_only():
    again = ax25.digipeat(frame(["WIDE1-1", "WIDE2-1"]), "n0abc", ax25.DIGI_FILL)
    assert again.path == ["N0ABC*", "WIDE2-1"] and again.source == "K1ABC-9" and again.info == frame([]).info
    assert ax25.digipeat(frame(["WIDE2-2"]), "N0ABC", ax25.DIGI_FILL) is None            # not a fill-in's to take
    assert ax25.digipeat(frame(["K2XYZ*", "WIDE1-1"]), "N0ABC", ax25.DIGI_FILL).path == ["K2XYZ*", "N0ABC*"]
    assert ax25.digipeat(frame(["N0ABC", "WIDE2-1"]), "N0ABC", ax25.DIGI_FILL).path == ["N0ABC*", "WIDE2-1"]


def test_wide_digipeater_counts_the_hops_down():
    assert ax25.digipeat(frame(["WIDE2-2"]), "N0ABC", ax25.DIGI_WIDE).path == ["N0ABC*", "WIDE2-1"]
    assert ax25.digipeat(frame(["K2XYZ*", "WIDE2-1"]), "N0ABC", ax25.DIGI_WIDE).path == ["K2XYZ*", "N0ABC*", "WIDE2*"]
    assert ax25.digipeat(frame(["WIDE1-1", "WIDE2-1"]), "N0ABC", ax25.DIGI_WIDE).path == ["N0ABC*", "WIDE2-1"]


def test_what_is_never_repeated():
    f = frame(["WIDE1-1"])
    assert ax25.digipeat(f, "N0ABC", ax25.DIGI_OFF) is None and ax25.digipeat(f, "", ax25.DIGI_FILL) is None
    assert ax25.digipeat(frame(["WIDE1-1"], source="N0ABC"), "N0ABC") is None             # our own
    assert ax25.digipeat(frame(["N0ABC*", "WIDE2-1"]), "N0ABC", ax25.DIGI_WIDE) is None   # been through here already
    assert ax25.digipeat(frame(["K2XYZ*", "WIDE2*"]), "N0ABC", ax25.DIGI_WIDE) is None    # no hop left
    assert ax25.digipeat(frame([]), "N0ABC", ax25.DIGI_WIDE) is None                      # sent direct
    assert ax25.digipeat(frame(["ARISS"]), "N0ABC", ax25.DIGI_WIDE) is None               # someone else's alias
    full = frame(["A1AA*", "B1BB*", "C1CC*", "D1DD*", "E1EE*", "F1FF*", "G1GG*", "WIDE2-2"])
    assert ax25.digipeat(full, "N0ABC", ax25.DIGI_WIDE) is None                           # the path would not fit
    seen = ax25.Dupes(again_s=30)
    assert seen.fresh(f, 100.0) and not seen.fresh(frame(["K2XYZ*", "WIDE1-1"]), 110.0)   # the same packet by another way
    assert seen.fresh(frame(["WIDE1-1"], info=b"!other"), 110.0) and seen.fresh(f, 131.0)
    # what is sent can be sent: it survives the modem
    out = ax25.digipeat(f, "N0ABC")
    assert ax25.Frame.decode(out.encode()).path == ["N0ABC*"]


def test_packets_from_the_space_station_are_recognised():
    assert ax25.via_space_station(frame(["RS0ISS*"])) and ax25.via_space_station(frame(["NA1SS-1*", "WIDE2*"]))
    assert not ax25.via_space_station(frame(["ARISS"])) and not ax25.via_space_station(frame(["WIDE1-1"]))


# ---- the antenna, from a sweep --------------------------------------------------------------------
def sweep(source=130.0, step=15, width=40.0):
    return {a: -20.0 - min(30.0, 12.0 * (abs((a - source + 180) % 360 - 180) / width) ** 2) for a in range(0, 360, step)}


def test_pattern_gives_beamwidth_and_front_to_back():
    p = df.pattern(sweep(135.0, 15), 15)
    assert p["peak"] == 135 and p["beamwidth"] == pytest.approx(40.0, abs=4) and p["front_to_back"] == pytest.approx(30, abs=1)
    assert "38° wide" in df.describe_pattern(p) and "30 dB down off the back" in df.describe_pattern(p)
    narrow, wide = df.pattern(sweep(90.0, 5, 20.0), 5), df.pattern(sweep(90.0, 5, 60.0), 5)
    assert narrow["beamwidth"] < p["beamwidth"] < wide["beamwidth"]
    flat = df.pattern({a: -40.0 for a in range(0, 360, 15)}, 15)
    assert "not directional" in df.describe_pattern(flat)
    assert df.pattern({0: -20.0, 15: -22.0}, 15) is None                 # not the whole circle yet


def test_true_north_from_a_transmitter_whose_bearing_is_known():
    assert df.north_correction(0.0, 127.0, 130.0) == pytest.approx(3.0)       # it read 3 degrees low
    assert df.north_correction(3.0, 130.0, 130.0) == pytest.approx(3.0)       # already right: nothing changes
    assert df.north_correction(3.0, 131.0, 130.0) == pytest.approx(2.0)
    assert df.north_correction(0.0, 358.0, 2.0) == pytest.approx(4.0) and df.north_correction(0.0, 2.0, 358.0) == pytest.approx(-4.0)


def test_rotator_bearings_are_corrected_both_ways():
    m = RotorManager()
    try:
        m.connect_rotor({"type": "sim"})
        assert wait(lambda: m.connected)
        m.correction = 5.0                       # the controller's north is 5 degrees west of true north
        m.goto(90.0, 0.0)
        assert wait(lambda: abs(m._rotor._taz - 85.0) < 0.01)            # told to go 5 degrees less...
        assert wait(lambda: abs(m.az - 90.0) < 1.0, 12)                  # ...and what is shown is the true bearing
        m.correction = 0.0
        m.goto(10.0, 0.0)
        assert wait(lambda: abs(m._rotor._taz - 10.0) < 0.01)            # none set: exactly as before
    finally:
        m.shutdown()


# ---- pointing at things ------------------------------------------------------------------------------
def test_look_at_gives_bearing_and_elevation():
    here = (37.1290, -84.0830)
    north = foxhunt.ahead(*here, 0.0, 10_000.0)
    ground = tracks.Track("aprs:X", tracks.APRS, "X", *north)
    assert tracks.look_at(*here, ground) == pytest.approx((0.0, 0.0), abs=0.01)
    plane = tracks.Track("plane:Y", tracks.PLANE, "Y", *foxhunt.ahead(*here, 90.0, 10_000.0), alt_m=10_000.0)
    az, el = tracks.look_at(*here, plane)
    assert az == pytest.approx(90.0, abs=0.01) and el == pytest.approx(45.0, abs=0.1)
    far = tracks.Track("plane:Z", tracks.PLANE, "Z", *foxhunt.ahead(*here, 200.0, 400_000.0), alt_m=10_000.0)
    assert tracks.look_at(*here, far)[1] == 0.0                          # below the horizon: never pointed at the ground
    overhead = tracks.Track("balloon:S", tracks.BALLOON, "S", *here, alt_m=20_000.0)
    assert tracks.look_at(*here, overhead)[1] == 90.0


# ---- weather balloons -----------------------------------------------------------------------------------
class Rep:
    def __init__(self, serial, lat, lon, alt, climb, speed, heading):
        self.serial, self.lat, self.lon, self.alt_m = serial, lat, lon, alt
        self.climb_ms, self.speed_ms, self.heading = climb, speed, heading


def fly(flight_or_tracks, start=(37.0, -85.0), top=30_000.0, climb=5.0, wind=(20.0, 90.0), fall_at_sea=6.0, until_alt=None):
    """A balloon straight up to `top` in a steady wind and down again under a parachute, a report
    every ten seconds; stops when it has fallen to `until_alt`. Returns (last place, seconds left)."""
    lat, lon, alt, t, rising = start[0], start[1], 300.0, 0.0, True
    a = math.radians(wind[1])
    while True:
        rate = climb if rising else -fall_at_sea / math.sqrt(balloon.density_ratio(alt))
        rep = Rep("S1234567", lat, lon, alt, rate, wind[0], wind[1])
        (flight_or_tracks.sonde if hasattr(flight_or_tracks, "sonde") else flight_or_tracks.add)(rep, t)
        if not rising and until_alt is not None and alt <= until_alt:
            return (lat, lon), alt, t
        lat, lon = foxhunt.at(lat, lon, wind[0] * math.sin(a) * 10, wind[0] * math.cos(a) * 10)
        alt += rate * 10
        t += 10
        if rising and alt >= top:
            rising = False
        if alt <= 300.0:
            return (lat, lon), alt, t


def test_air_thins_with_height():
    assert balloon.density_ratio(0) == pytest.approx(1.0) and balloon.density_ratio(5500) == pytest.approx(0.57, abs=0.02)
    assert balloon.density_ratio(11_000) == pytest.approx(0.297, abs=0.005) and balloon.density_ratio(30_000) < 0.02


def test_landing_is_worked_out_on_the_way_down():
    f = balloon.Flight("S1234567")
    _place, alt, t_now = fly(f, until_alt=15_000.0)
    assert f.burst and f.climb_ms < -10 and f.top_m >= 29_000
    land = f.landing()
    truth = balloon.Flight("S1234567")
    where, _alt, t_end = fly(truth)                      # the same flight, followed to the ground
    off = foxhunt.distance_bearing(land.lat, land.lon, *where)[0]
    print("predicted from %.0f m: %.0f m off, %.0f s (really %.0f s)" % (alt, off, land.seconds, t_end - t_now))
    assert not land.guess and off < 1500 and land.seconds == pytest.approx(t_end - t_now, rel=0.1)
    text = f.summary()
    assert "falling at" in text and "will land in about" in text and "rough guess" not in text


def test_on_the_way_up_it_is_only_a_guess_and_says_so():
    f = balloon.Flight("S7654321")
    for k in range(60):
        f.add(Rep("S7654321", 37.0, -85.0 + k * 0.001, 300.0 + k * 50.0, 5.0, 15.0, 90.0), k * 10.0)
    land = f.landing()
    assert land.guess and land.lon > -85.0 + 0.5 and land.seconds > 3600        # east of here, more than an hour off
    assert "A rough guess" in f.summary() and "climbing at 5.0 m/s" in f.summary()
    assert f.ground_m == pytest.approx(280.0)            # heard from the launch: that height is the ground
    g = balloon.Flight("S0")
    assert g.landing() is None and "no position yet" in g.summary()


def test_a_balloon_goes_on_the_map_with_where_it_will_land():
    store = tracks.Tracks()
    fly(store, until_alt=20_000.0)
    items = store.current(5000.0, {tracks.BALLOON})
    assert len(items) == 1 and items[0].key == "balloon:S1234567" and items[0].alt_m <= 20_000
    assert items[0].aim is not None and items[0].aim[2] is False and "will land" in items[0].detail
    assert tracks.FORGET_S[tracks.BALLOON] >= 6 * 3600   # one that has landed is still wanted


# ---- transmit audio from the ALC --------------------------------------------------------------------------
def test_audio_is_raised_until_the_alc_moves_then_held_under_it():
    auto, level, said = txlevel.AutoLevel(), 30, []
    for _ in range(12):
        auto.start()
        auto.reading(0 if level < 70 else 60, 12)        # this radio's ALC starts working at 70 %
        change = auto.finish(level)
        if change is None:
            break
        level = change[0]
        said.append(change[1])
    assert level == 60 and auto.ceiling == 70            # just under where the ALC began to work, and it stays there
    assert "raised from 30% to 40%" in said[0] and "lowered from 70% to 60%" in said[-1]
    auto.start()
    auto.reading(0)
    assert auto.finish(60) is None                       # not pushed back up into it
    auto.start()
    auto.reading(200)
    assert auto.finish(60)[0] == 40                      # far too much: two steps at once
    auto.start()
    assert auto.finish(50) is None                       # a radio that reports no ALC: left alone
    auto.reset()
    auto.reading(0)
    assert auto.finish(50)[0] == 60                      # another band: learn again


# ---- real Morse from the radio's own keyer -------------------------------------------------------------------
def test_qmx_keys_text_with_its_own_keyer():
    emu = QmxEmu()
    rig = KenwoodRig(lambda: EmuTransport(emu), models.get("qrplabs-qmx"))
    rig.open()
    assert rig.keys_cw
    with pytest.raises(RigError, match="CW mode first"):
        rig.send_cw("CQ CQ DE N0ABC", 20)                # it is in a data mode
    rig.set_mode(Mode.CW)
    rig.send_cw("cq cq de n0abc;  k", 22)
    assert emu.wpm == 22 and emu.keyed == ["CQ CQ DE N0ABC K"] and emu.log[-2:] == ["KS022", "KY CQ CQ DE N0ABC K"]
    with pytest.raises(RigError, match="too long"):
        rig.send_cw("X" * 100, 20)
    rig.stop_cw()
    assert emu.log[-1] == "RX"
    plain = KenwoodRig(lambda: EmuTransport(type(emu).__mro__[1]("021")), models.get("kenwood-ts590s"))
    assert not plain.keys_cw                             # only where the command is known to exist


def test_ft891_keys_text_and_reports_its_meters():
    emu = YaesuEmu("0650")
    rig = YaesuRig(lambda: EmuTransport(emu), models.get("yaesu-ft891"))
    rig.open()
    with pytest.raises(RigError, match="CW mode first"):
        rig.send_cw("TEST", 20)
    rig.set_mode(Mode.CW)
    rig.poll()
    rig.send_cw("cq de n0abc", 18)
    assert (emu.wpm, emu.break_in, emu.played) == (18, "1", ["CQ DE N0ABC"])
    assert emu.log[-4:] == ["KS018", "BI1", "KM1CQ DE N0ABC", "KY6"]
    with pytest.raises(RigError, match="too long"):
        rig.send_cw("X" * 51, 20)
    assert rig.poll().extra is None                      # receiving: no transmit meters
    emu.tx, emu.meters = "1", {"4": 42, "5": 180, "6": 9}
    assert rig.poll().extra == {"alc": 42, "power": 180, "swr": 9}
    emu.meters = None                                    # a model that has no such command

    def no_meters(c, real=emu.handle):
        return "?;" if c.startswith("RM") else real(c)
    emu.handle = no_meters
    emu.meters = {"4": 0, "5": 0, "6": 0}
    st = rig.poll()
    assert st.extra is None and st.ptt and not rig._meters_ok           # it carries on without them


def test_cw_by_the_radio_is_held_to_the_tx_watchdog(monkeypatch):
    emu = QmxEmu()
    emu.mode = "3"
    rig = KenwoodRig(lambda: EmuTransport(emu), models.get("qrplabs-qmx"))
    monkeypatch.setattr(mgr_mod, "build_rig", lambda p: rig)
    m = RigManager(tx_timeout_s=30)
    errors, events = [], []
    m.error.connect(errors.append)
    m.on_event = events.append
    try:
        m.connect_preset(Preset("q", "qrplabs-qmx", port="COM9"))
        assert wait(lambda: m.connected and m.state.mode == Mode.CW) and m.keys_cw
        m.send_cw("CQ DE N0ABC", 20, 8.0)
        assert wait(lambda: getattr(emu, "keyed", []) == ["CQ DE N0ABC"])
        assert wait(lambda: m.state.ptt)                 # shown as transmitting while the keyer runs
        assert any("CW by the radio's keyer, 20 WPM, 8 s: CQ DE N0ABC" in e for e in events)
        m.send_cw("A LONG ONE", 5, 45.0)
        assert wait(lambda: any("longer than the TX watchdog allows" in e for e in errors))
        assert emu.keyed == ["CQ DE N0ABC"]
        m.stop_tx()
        assert wait(lambda: emu.log[-1] == "RX" or "RX" in emu.log[-3:])
    finally:
        m.shutdown()
