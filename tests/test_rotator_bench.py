"""Open Rotator firmware 1.1.1: small travel limits and bench work without encoders.

Against the pretend controller only. The firmware-side wording and defaults are checked
against firmware/OpenRotator/OpenRotator.ino so the two cannot drift apart unnoticed.
"""
import time

import pytest

from hertzmes import openrotator as orot
from hertzmes import rotor as rotor_mod
from hertzmes.openrotator_sim import SimController, SimSerial, SimTcpServer
from hertzmes.rig.base import RigError
from hertzmes.rig.transport import TcpTransport
from hertzmes.rotor import RotorManager


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def rotor_for(c):
    r = orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0)
    r.open()
    return r


def run(r, clock, seconds):
    for _ in range(int(seconds * 2)):
        clock.t += 0.5
        r.position()


def test_firmware_source_has_the_1_1_1_changes():
    ino = orot.firmware_path().read_text(encoding="utf-8")
    assert orot.SMALL_TRAVEL_FROM == "1.1.1" and not orot.version_older(orot.bundled_version(), "1.1.1")
    for text in ('{"enc_check", 1, 0}', "P_ENC_CHECK", "static bool  encChecked()",
                 "if (!(P[P_AZ_MAX].val > P[P_AZ_MIN].val))",            # any travel with max above min
                 "(int32_t)(now - a.encBadMs) > 1000",                   # the fault timing fix
                 "magnetOk[i]", "if (!found) {", "float width = (i == AZ)"):
        assert text in ino, text
    assert "P[P_AZ_MAX].val - P[P_AZ_MIN].val < 360.0f" not in ino      # the old full-turn rule is gone
    assert list(orot.PARAM_HELP)[-1] == "enc_check" and len(orot.PARAM_HELP) == 21
    assert orot.BENCH_LIMITS["az_max"] - orot.BENCH_LIMITS["az_min"] == 40


def test_small_travel_limits_are_kept_and_targets_stay_inside_them():
    clock = Clock()
    c = SimController(clock=clock)
    server = SimTcpServer(c)
    try:
        r = rotor_for(c)
        assert r.apply(orot.BENCH_LIMITS) == []
        p = r.params()
        assert (p["az_min"], p["az_max"], p["el_min"], p["el_max"]) == (-20, 20, 0, 20)
        assert (p["az_vmax"], p["el_vmax"], p["jog_v"]) == (6, 6, 3)
        for az, el, want_az, want_el in ((10, 5, 10, 5), (90, 45, 20, 20), (270, 0, -20, 0), (350, 80, -10, 20),
                                         (180, 10, -20, 10), (15, 0, 15, 0)):      # 180 is as far from one end as the other: the lower
            r.goto(az, el)
            run(r, clock, 12)
            st = r.status()
            assert orot.stat_number(st, "AZU") == pytest.approx(want_az, abs=0.06), (az, st)
            assert orot.stat_number(st, "EL") == pytest.approx(want_el, abs=0.06), (el, st)
            assert st["STATE"] == "IDLE" and st["FAULT"] == "NONE"
        # the same over the network link
        tcp = orot.OpenRotatorTcp(lambda: TcpTransport("127.0.0.1", server.port))
        tcp.open()
        tcp.goto(120.0, 60.0)
        run(r, clock, 12)
        assert tcp.position() == (20.0, 20.0)
        # a jog runs to the limit and stops there
        r.jog("az", -1)
        run(r, clock, 20)
        assert orot.stat_number(r.status(), "AZU") == -20.0
        # nonsense travel (top below bottom) is put back to the defaults, as the firmware does
        assert r.set_param("az_max", -90) == "OK az_max=540" and r.params()["az_min"] == -180
        assert r.set_param("el_max", -5) == "OK el_max=90"
        # and the normal limits go back in one step
        assert r.apply(orot.BENCH_LIMITS) == [] and r.apply(orot.NORMAL_LIMITS) == []
        p = r.params()
        assert (p["az_min"], p["az_max"], p["el_max"], p["az_vmax"], p["jog_v"]) == (-180, 540, 90, 30, 6)
    finally:
        server.close()


def test_jog_before_calibration_goes_no_further_than_the_travel_width():
    clock = Clock()
    c = SimController(clock=clock)
    c.cal = 0
    r = rotor_for(c)
    assert r.apply(orot.BENCH_LIMITS) == []
    r.jog("az", +1)
    run(r, clock, 30)                                            # held far longer than it takes
    assert orot.stat_number(r.status(), "AZU") == pytest.approx(40.0, abs=0.06)    # width of -20..20
    r.jog("el", +1)
    run(r, clock, 30)
    assert orot.stat_number(r.status(), "EL") == pytest.approx(20.0, abs=0.06)


def test_bench_work_without_magnets():
    clock = Clock()
    c = SimController(clock=clock)
    c.cal = 0
    c.magnets = False                                            # encoders wired, magnets not fitted
    r = rotor_for(c)
    assert r.status()["FAULT"] == "ENC_AZ"
    assert r.clear_fault() == "OK"
    run(r, clock, 1)
    assert r.status()["FAULT"] == "ENC_AZ"                       # it comes straight back
    with pytest.raises(orot.Refused):
        r.jog("az", +1)                                          # so nothing can move
    # ignore the encoders
    assert r.set_param("enc_check", 0) == "OK enc_check=0"
    assert r.clear_fault() == "OK"
    run(r, clock, 3)
    st = r.status()
    assert st["FAULT"] == "NONE" and st["STATE"] == "IDLE" and st["CAL"] == "0"
    assert r.apply(orot.BENCH_LIMITS) == []
    r.jog("az", +1)                                              # now it turns
    run(r, clock, 2)
    r.jog_stop("az")
    assert orot.stat_number(r.status(), "AZU") == pytest.approx(6.0, abs=0.2)       # 3 degrees a second
    with pytest.raises(orot.Refused):
        r.goto(10, 5)                                            # targets still need calibration
    assert r.set_north(0) == "OK AZ=0.0" and r.set_level() == "OK EL=0.0"
    assert r.status()["CAL"] == "3"
    r.goto(15, 10)
    run(r, clock, 6)
    assert r.position() == (15.0, 10.0) and r.status()["FAULT"] == "NONE"
    r.goto(200, 80)                                              # held inside the bench limits:
    run(r, clock, 12)                                            # 200 is nearer the -20 end (shown as 340)
    assert r.position() == (340.0, 20.0)
    # any change of settings in this mode clears the calibration: nothing is checking the position
    assert r.set_param("jog_v", 2) == "OK jog_v=2" and r.status()["CAL"] == "0"
    # going back to using the encoders clears it too, and the missing magnets are noticed again
    r.set_north(0)
    assert r.set_param("enc_check", 1) == "OK enc_check=1" and r.params()["cal"] == 0
    run(r, clock, 1)
    assert r.status()["FAULT"] == "ENC_AZ"


def test_older_firmware_is_recognised_when_it_cannot_do_this():
    old = SimController(version="1.1.0")
    old.old_rules = True
    r = rotor_for(old)
    assert "enc_check" not in r.params() and len(r.params()) == 20
    problems = r.apply(orot.BENCH_LIMITS)
    assert "az_min: wanted -20, the controller kept -180" in problems
    assert "az_max: wanted 20, the controller kept 540" in problems
    assert not any(p.startswith(("el_max", "jog_v")) for p in problems)          # those it can do
    assert r.set_param("enc_check", 0).startswith("ERR usage")


def _direct():
    from PySide6.QtCore import Qt

    return Qt.DirectConnection


def wait(cond, what, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out: " + what)


@pytest.mark.parametrize("version,old", [("1.1.1", False), ("1.1.0", True)])
def test_manager_applies_a_preset_and_explains_a_refusal(monkeypatch, version, old):
    c = SimController(version=version)
    c.old_rules = old
    monkeypatch.setattr(rotor_mod, "build_rotor", lambda cfg: orot.OpenRotatorSerial(lambda: SimSerial(c), settle=0.0))
    m = RotorManager()
    tools, params = [], []
    m.toolDone.connect(lambda *a: tools.append(a), type=_direct())
    m.paramsChanged.connect(params.append, type=_direct())
    try:
        m.connect_rotor({"type": "openrotator"})
        wait(lambda: m.connected, "connect")
        m.tool("apply", orot.BENCH_LIMITS)
        wait(lambda: tools, "preset")
        name, ok, text = tools[-1]
        assert name == "apply" and params and params[-1]["el_max"] == 20
        if old:
            assert not ok and "az_min: wanted -20" in text and "older than 1.1.1" in text and "FIRMWARE tab" in text
            assert params[-1]["az_max"] == 540
        else:
            assert ok and text == "settings stored" and params[-1]["az_max"] == 20
    finally:
        m.shutdown()


def test_battery_not_measured_is_not_a_low_battery():
    """A controller with no battery sense wire reads under a volt on a floating pin."""
    stat = orot.parse_stat("STATE=IDLE FAULT=NONE CAL=3 AZ=0.0 AZU=0.0 EL=0.0 BATT=0.8V VER=1.1.1")
    assert "Battery not measured" in orot.describe(stat) and "0.8" not in orot.describe(stat)
    assert "Battery 10.2 V" in orot.describe({**stat, "BATT": "10.2V"})
