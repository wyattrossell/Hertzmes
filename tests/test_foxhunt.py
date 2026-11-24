"""Fox hunting: where bearings cross, how sure that is, and the rough distance by strength."""

import math

import pytest

from hertzmes import foxhunt as fh
from hertzmes.foxhunt import Bearing

HOME = (37.1290, -84.0830)


def bearing_from(lat, lon, target, error=0.0, level=None):
    _d, b = fh.distance_bearing(lat, lon, *target)
    return Bearing(lat, lon, (b + error) % 360, level)


def test_flat_earth_arithmetic_holds_over_a_hunt():
    east = fh.at(*HOME, 1000.0, 0.0)
    assert fh.offset(*HOME, *east) == pytest.approx((1000.0, 0.0), abs=0.01)
    assert fh.distance_bearing(*HOME, *fh.ahead(*HOME, 47.0, 5000.0)) == pytest.approx((5000.0, 47.0), abs=0.05)
    assert fh.distance_bearing(*HOME, *fh.ahead(*HOME, 270.0, 800.0))[1] == pytest.approx(270.0, abs=0.01)
    # a degree of latitude is about 111 km
    assert fh.offset(37.0, -84.0, 38.0, -84.0)[1] == pytest.approx(111_195, rel=1e-3)


def test_two_bearings_cross_at_the_transmitter():
    fox = fh.ahead(*HOME, 47.0, 5000.0)
    second = fh.ahead(*HOME, 137.0, 3000.0)              # moved three kilometres across the first bearing
    fix, why = fh.locate([bearing_from(*HOME, fox), bearing_from(*second, fox)])
    assert why == "" and fix.used == 2 and fix.behind == 0
    assert fh.distance_bearing(fix.lat, fix.lon, *fox)[0] < 2.0
    # ten degrees at five kilometres is nearly one kilometre across each line, and the two lines
    # cross at only thirty degrees, so along them the crossing is unsure by more than twice that
    assert 1500 < fix.error_m < 3500
    wide, _ = fh.locate([bearing_from(*HOME, fox), bearing_from(*fh.ahead(*HOME, 137.0, 5000.0), fox)])
    assert wide.error_m < fix.error_m                    # moving further to the side crosses them better
    text = fh.describe(fix, second)
    assert "THE BEARINGS CROSS AT 37.1" in text and "from you, toward" in text and "from 2 bearings" in text
    metres = fh.distance_bearing(*second, *fox)[0]
    assert fh.miles_text(metres) in text


def test_more_bearings_average_out_their_errors():
    fox = fh.ahead(*HOME, 20.0, 4000.0)
    sites = [HOME, fh.ahead(*HOME, 110.0, 2500.0), fh.ahead(*HOME, 300.0, 2500.0), fh.ahead(*HOME, 60.0, 6000.0)]
    errors = [6.0, -5.0, 4.0, -7.0]
    two, _ = fh.locate([bearing_from(*s, fox, e) for s, e in zip(sites[:2], errors)])
    four, _ = fh.locate([bearing_from(*s, fox, e) for s, e in zip(sites, errors)])
    off_two = fh.distance_bearing(two.lat, two.lon, *fox)[0]
    off_four = fh.distance_bearing(four.lat, four.lon, *fox)[0]
    assert off_four < off_two and off_four < 700 and four.error_m < two.error_m
    assert off_four < 2 * four.error_m                   # and the error it admits to covers where it really is


def test_no_fix_is_given_when_the_bearings_cannot_give_one():
    fox = fh.ahead(*HOME, 47.0, 5000.0)
    assert fh.locate([]) == (None, "")
    fix, why = fh.locate([bearing_from(*HOME, fox)])
    assert fix is None and "move a good way to one side" in why
    fix, why = fh.locate([bearing_from(*HOME, fox), bearing_from(*fh.ahead(*HOME, 10.0, 5.0), fox)])
    assert fix is None and "same place" in why
    along = fh.ahead(*HOME, 47.0, 2000.0)                # moved straight towards it: the lines lie on each other
    fix, why = fh.locate([bearing_from(*HOME, fox), bearing_from(*along, fox, 3.0)])
    assert fix is None and "side by side" in why
    side = fh.ahead(*HOME, 137.0, 3000.0)                # the second points away from where the first says
    fix, why = fh.locate([Bearing(*HOME, 47.0), Bearing(*side, 140.0)])
    assert fix is None and "cross behind you" in why


def test_a_bearing_that_points_away_is_counted_not_obeyed():
    fox = fh.ahead(*HOME, 0.0, 4000.0)
    sites = [HOME, fh.ahead(*HOME, 90.0, 3000.0), fh.ahead(*HOME, 270.0, 3000.0)]
    good = [bearing_from(*s, fox) for s in sites]
    wrong = Bearing(*fh.ahead(*HOME, 0.0, 9000.0), 0.0)  # from beyond it, pointing on away from it
    fix, why = fh.locate(good + [wrong])
    assert fix is not None and fix.behind == 1 and "points away" in fh.describe(fix, HOME)
    assert fh.distance_bearing(fix.lat, fix.lon, *fox)[0] < 300


def test_rough_distance_from_how_much_stronger_it_became():
    fox = fh.ahead(*HOME, 47.0, 4000.0)
    nearer = fh.ahead(*HOME, 47.0, 2000.0)               # half way there: twice the voltage, 6 dB
    first = bearing_from(*HOME, fox, level=-60.0)
    second = bearing_from(*nearer, fox, level=-60.0 + 20 * math.log10(2))
    assert fh.range_by_strength(first, second) == pytest.approx(2000.0, rel=0.02)
    assert fh.range_by_strength(second, first) == pytest.approx(4000.0, rel=0.02)       # going away works too
    assert fh.range_by_strength(first, bearing_from(*nearer, fox, level=-60.5)) is None   # no real change
    assert fh.range_by_strength(first, bearing_from(*nearer, fox, level=-70.0)) is None   # weaker going nearer: no
    side = fh.ahead(*HOME, 137.0, 2000.0)
    assert fh.range_by_strength(first, bearing_from(*side, fox, level=-50.0)) is None     # moved across, not along
    assert fh.range_by_strength(first, bearing_from(*nearer, fox)) is None                # no strengths
    assert fh.miles_text(250) == "820 ft (250 m)" and fh.miles_text(4000) == "2.5 mi (4.0 km)"


def test_the_hunt_is_kept_between_runs(tmp_path):
    hunt = fh.Hunt(tmp_path / "foxhunt.json")
    assert hunt.bearings == [] and hunt.fix() == (None, "")
    fox = fh.ahead(*HOME, 47.0, 5000.0)
    hunt.add(bearing_from(*HOME, fox, level=-62.0))
    hunt.add(bearing_from(*fh.ahead(*HOME, 137.0, 3000.0), fox, level=-61.0))
    again = fh.Hunt(tmp_path / "foxhunt.json")
    assert len(again.bearings) == 2 and again.bearings[0].level_db == -62.0
    fix, _ = again.fix()
    assert fh.distance_bearing(fix.lat, fix.lon, *fox)[0] < 2.0 and again.strength_range() is None
    again.remove(0)
    assert len(fh.Hunt(tmp_path / "foxhunt.json").bearings) == 1
    again.clear()
    assert fh.Hunt(tmp_path / "foxhunt.json").bearings == []
