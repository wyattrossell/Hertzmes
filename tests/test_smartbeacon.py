"""SmartBeaconing: the time between beacons follows the speed, and a corner gets one of
its own. The numbers are the usual settings, worked out by hand from the rule in
`hertzmes/smartbeacon.py`."""

import pytest

from hertzmes.smartbeacon import MPH, SmartBeacon, turned


def _after(beacon: SmartBeacon, speed, course, start: float = 1000.0, limit: int = 4000) -> int:
    """Seconds after a beacon sent at `start` until the next one is due, asked once a second."""
    beacon.sent(start, course)
    for second in range(1, limit):
        if beacon.due(start + second, speed, course):
            return second
    raise AssertionError("never due")


def test_the_first_beacon_is_due_at_once():
    b = SmartBeacon()
    assert b.due(5.0, 0.0, 0.0) and b.why == "first"
    assert SmartBeacon().due(5.0, None, None)
    b.sent(5.0, 0.0)
    assert not b.due(6.0, 0.0, 0.0) and b.why == ""
    b.reset()
    assert b.due(6.0, 0.0, 0.0)


def test_standing_still_is_the_slow_rate():
    b = SmartBeacon()
    assert b.interval(0) == 1800 and b.interval(7.9) == 1800
    assert _after(b, 0.0, 0.0) == 1800 and b.why == "time"
    assert _after(b, 5.0, 123.0) == 1800


def test_fast_is_the_fast_rate():
    b = SmartBeacon()
    assert b.interval(96) == 180 and b.interval(140) == 180
    assert _after(b, 96.0, 90.0) == 180 and b.why == "time"
    assert _after(b, 130.0, 90.0) == 180


def test_in_between_the_time_is_longer_as_the_speed_is_lower():
    b = SmartBeacon()
    assert b.interval(48) == pytest.approx(360) and b.interval(24) == pytest.approx(720)
    assert b.interval(32) == pytest.approx(540) and b.interval(64) == pytest.approx(270)
    assert _after(b, 48.0, 90.0) == 360 and _after(b, 24.0, 90.0) == 720
    speeds = [8, 10, 20, 40, 60, 80, 95.9, 96]
    times = [b.interval(v) for v in speeds]
    assert times == sorted(times, reverse=True)
    assert b.interval(8) == 1800                         # never slower than standing still (180 x 96 / 8 = 2160)
    assert b.interval(9.6) == pytest.approx(1800) and b.interval(12) == pytest.approx(1440)


def test_a_sharp_turn_at_speed_gets_a_beacon_once_the_turn_time_is_up():
    b = SmartBeacon()
    b.sent(1000.0, 90.0)
    assert not b.due(1005.0, 60.0, 180.0)                # turned, but only 5 s since the last beacon
    assert not b.due(1014.9, 60.0, 180.0)
    assert b.due(1015.0, 60.0, 180.0) and b.why == "turn"
    b.sent(1015.0, 180.0)
    assert not b.due(1040.0, 60.0, 180.0)                # straight on: nothing until the time is up
    assert not b.due(1040.0, 60.0, 200.0)                # a bend, not a corner
    assert b.due(1040.0, 60.0, 250.0)


def test_how_sharp_a_turn_must_be_depends_on_the_speed():
    b = SmartBeacon()
    # 30 degrees and 255 degree-miles-an-hour: at 60 mph that is 34.25 degrees, at 10 mph 55.5
    assert b.turn_threshold(60 * MPH) == pytest.approx(34.25)
    assert b.turn_threshold(10 * MPH) == pytest.approx(55.5)
    b.sent(0.0, 0.0)
    assert not b.due(20.0, 60 * MPH, 34.0) and b.due(20.0, 60 * MPH, 35.0)
    assert not b.due(20.0, 10 * MPH, 50.0) and b.due(20.0, 10 * MPH, 56.0)
    assert not b.due(20.0, 60 * MPH, 360 - 34.0) and b.due(20.0, 60 * MPH, 360 - 35.0)     # either way round
    b.sent(0.0, 350.0)
    assert not b.due(20.0, 60 * MPH, 20.0) and b.due(20.0, 60 * MPH, 30.0)                 # across north
    assert turned(350, 20) == 30 and turned(20, 350) == 30 and turned(0, 180) == 180 and turned(90, 90) == 0


def test_no_corners_below_the_low_speed():
    b = SmartBeacon()
    b.sent(1000.0, 90.0)
    for second in range(1, 1800):                        # a parked GPS receiver's course wanders
        assert not b.due(1000.0 + second, 3.0, (90 + 97 * second) % 360)
    assert b.due(2800.0, 3.0, 270.0) and b.why == "time"


def test_a_beacon_sent_without_a_course_takes_the_first_course_seen():
    b = SmartBeacon()
    b.sent(1000.0, None)                                 # parked: the receiver gave no course
    assert not b.due(1020.0, 60.0, 90.0)                 # nothing to compare with yet: this becomes the course
    assert not b.due(1021.0, 60.0, 100.0)
    assert b.due(1022.0, 60.0, 180.0) and b.why == "turn"


def test_without_gps_it_is_a_plain_timer():
    b = SmartBeacon()
    assert b.interval(None) == 600
    assert _after(b, None, None) == 600 and b.why == "time"
    assert _after(b, 120.0, None) == 600                 # a speed without a course: still the plain timer
    assert _after(b, None, 90.0) == 600
    b = SmartBeacon(plain_s=120)
    b.sent(1000.0, 90.0)
    assert not b.due(1100.0, None, None)                 # no fix: the course is not looked at
    assert b.due(1120.0, None, None)


def test_a_clock_that_goes_backwards_does_not_silence_it():
    b = SmartBeacon()
    b.sent(5000.0, 0.0)
    assert b.due(100.0, 0.0, 0.0)


def test_other_settings_and_settings_that_make_no_sense():
    b = SmartBeacon(slow_rate_s=600, fast_rate_s=60, low_speed_kmh=5, high_speed_kmh=100, turn_min_deg=20,
                    turn_slope=0, turn_time_s=5)
    assert (b.interval(2), b.interval(50), b.interval(100)) == (600, 120, 60)
    b.sent(0.0, 0.0)
    assert not b.due(4.0, 50.0, 21.0) and b.due(5.0, 50.0, 21.0) and not b.due(5.0, 50.0, 20.0)
    for bad in (dict(slow_rate_s=60, fast_rate_s=120), dict(fast_rate_s=0), dict(low_speed_kmh=0),
                dict(low_speed_kmh=100, high_speed_kmh=50), dict(turn_min_deg=-1), dict(turn_time_s=-1),
                dict(plain_s=0), dict(turn_slope=-5)):
        with pytest.raises(ValueError):
            SmartBeacon(**bad)
