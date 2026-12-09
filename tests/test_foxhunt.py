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


# ---- COLLABORATE: other hunters' bearings, and the cones --------------------------------------------------
def test_a_place_is_read_the_ways_people_say_it():
    want = pytest.approx((37.129, -84.083), abs=2e-5)
    for text in ("37.1290, -84.0830", "37.1290 -84.0830", "37.1290N 84.0830W", "N37 07.740 W084 04.980",
                 "W84 04.98 N37 07.74", "37-07.74N 84-04.98W"):
        assert fh.parse_place(text) == want, text
    assert fh.parse_place("37°07'44\"N 84°04'59\"W") == pytest.approx((37.12889, -84.08306), abs=1e-5)
    assert fh.parse_place("-33.5, 151.2") == (-33.5, 151.2)
    assert fh.parse_place("em77wd") == pytest.approx((37.14583, -84.125), abs=1e-4)      # a grid locator
    for bad in ("", "junk", "95, 10", "10, 181", "37N 84N", "37.1 84.1 5", "37.5 30 N 84 W", "37 61 N 84 10 W"):
        with pytest.raises(ValueError):
            fh.parse_place(bad)
    assert fh.parse_place(fh.place_text(37.129, -84.083)) == (37.129, -84.083)


def test_a_cone_is_as_wide_as_the_bearing_is_unsure():
    b = Bearing(*HOME, 90.0)
    assert fh.cone_width(b) == fh.CONE_DEG == 10.0 and fh.cone_width(Bearing(*HOME, 90.0, width=6.0)) == 6.0
    shape = fh.cone(b, 5000.0)
    assert shape[0] == HOME and len(shape) == 8
    assert fh.distance_bearing(*HOME, *shape[1]) == pytest.approx((5000.0, 85.0), abs=0.05)
    assert fh.distance_bearing(*HOME, *shape[-1]) == pytest.approx((5000.0, 95.0), abs=0.05)
    assert fh.in_cone(b, *fh.ahead(*HOME, 94.0, 3000.0)) and not fh.in_cone(b, *fh.ahead(*HOME, 96.0, 3000.0))
    assert not fh.in_cone(b, *fh.ahead(*HOME, 270.0, 3000.0))                           # not behind it
    assert not fh.in_cone(b, *fh.ahead(*HOME, 90.0, 6000.0), reach_m=5000.0)
    north = Bearing(*HOME, 358.0)                                                       # across north
    assert fh.in_cone(north, *fh.ahead(*HOME, 2.0, 1000.0)) and not fh.in_cone(north, *fh.ahead(*HOME, 4.0, 1000.0))


def test_the_cones_of_several_hunters_overlap_at_the_fox():
    fox = fh.ahead(*HOME, 47.0, 5000.0)
    places = [HOME, fh.ahead(*HOME, 137.0, 4000.0), fh.ahead(*HOME, 20.0, 9000.0)]
    hunters = [bearing_from(*p, fox) for p in places]
    hunters[1].who, hunters[2].who = "W4XYZ", "BOB"
    assert fh.overlap(hunters, *fox) == 3
    assert fh.overlap(hunters, *fh.ahead(*HOME, 47.0, 1500.0)) == 1                     # along one bearing only
    assert fh.overlap(hunters, *fh.ahead(*HOME, 227.0, 2000.0)) == 0
    fix, why = fh.locate(hunters)                # another hunter's bearing counts like one's own
    assert why == "" and fix.used == 3 and fh.distance_bearing(fix.lat, fix.lon, *fox)[0] < 5.0
    assert "bearing 047° true (050° by compass)" in fh.report_text(Bearing(*HOME, 47.0), -3.0)
    assert fh.report_text(Bearing(*HOME, 47.0)) == "37.12900, -84.08300, bearing 047° true"


def test_other_hunters_are_kept_with_the_hunt(tmp_path):
    hunt = fh.Hunt(tmp_path / "foxhunt.json")
    hunt.add(Bearing(*HOME, 47.0, 30.0, 12.0, 100.0))
    hunt.add(Bearing(37.10, -84.03, 334.0, when=200.0, by_hand=True, who="W4XYZ", width=6.0, magnetic=339.0))
    again = fh.Hunt(tmp_path / "foxhunt.json")
    assert [b.who for b in again.bearings] == ["", "W4XYZ"] and again.bearings[1].magnetic == 339.0
    assert again.others() == [(1, again.bearings[1])] and again.mine() == [again.bearings[0]]
    assert fh.cone_width(again.bearings[1]) == 6.0
    again.replace(1, Bearing(37.11, -84.03, 330.0, who="W4XYZ"))
    assert fh.Hunt(tmp_path / "foxhunt.json").bearings[1].bearing == 330.0
    # a hunt kept by an older copy of the program has none of the new fields
    (tmp_path / "old.json").write_text('[{"lat": 37.1, "lon": -84.0, "bearing": 10.0, "by_hand": true}]')
    assert fh.Hunt(tmp_path / "old.json").bearings[0].who == ""


# ---- reports sent between the hunters' programs ----------------------------------------------------------------
def test_a_report_is_one_short_line_read_back_exactly():
    b = Bearing(37.129004, -84.083001, 47.46, 30.0, 12.0, 100.0)
    line = fh.report_line(b, 146_565_000)
    assert line == "FOX1 37.12900 -84.08300 047.5 10 146.5650"
    got = fh.parse_report(line)
    assert got == fh.Report(37.129, -84.083, 47.5, 10.0, 146_565_000)
    assert fh.parse_report(fh.report_line(Bearing(*HOME, 359.97, width=6.0))) == fh.Report(*HOME, 0.0, 6.0, 0)
    # the longest it can be still leaves room for a signature (24 characters) in one APRS message
    worst = fh.report_line(Bearing(-37.12345, -179.54321, 359.9, width=20.0), 1_296_565_000)
    assert worst == "FOX1 -37.12345 -179.54321 359.9 20 1296.5650" and len(worst) <= 45
    assert len(fh.report_line(Bearing(-37.12345, -179.54321, 359.9, width=20.0))) + 24 <= fh.REPORT_MAX
    assert fh.parse_report(worst).hz == 1_296_565_000
    with pytest.raises(ValueError):
        fh.report_line(Bearing(95.0, 0.0, 10.0))


@pytest.mark.parametrize("junk", [
    "", "hello", "FOX2 37.12900 -84.08300 047.5 10", "FOX1 37.129 -84.083 047.5 10", "FOX1 37.12900 -84.08300 47.5 10",
    "FOX1 37.12900 -84.08300 047.5", "FOX1 37.12900 -84.08300 047.5 10 146.565", "FOX1 97.12900 -84.08300 047.5 10",
    "FOX1 37.12900 -184.08300 047.5 10", "FOX1 37.12900 -84.08300 360.0 10", "FOX1 37.12900 -84.08300 047.5 0",
    "FOX1 37.12900 -84.08300 047.5 95", "FOX1 37.12900 -84.08300 047.5 10 146.5650 more", "FOX1 37.12900 -84.08300 047.5 10 0.0100",
    "fox1 37.12900 -84.08300 047.5 10", "On my way FOX1 37.12900 -84.08300 047.5 10", "FOX1  37.12900 -84.08300 047.5 10"])
def test_a_line_that_is_not_fully_understood_is_refused(junk):
    with pytest.raises(ValueError):
        fh.parse_report(junk)


def test_reports_heard_become_pins_by_the_rules(tmp_path):
    hunt = fh.Hunt(tmp_path / "foxhunt.json")
    hunt.add(Bearing(*HOME, 47.0, 30.0, 12.0, 100.0))
    spot = fh.Report(37.10000, -84.03000, 334.0, 10.0, 146_565_000)
    take = lambda rep, sender="W4XYZ-7", **k: fh.take_in(hunt, sender, rep, me="N0ABC-9", fox_hz=146_565_000,
                                                         now=500.0, **k)
    assert take(spot) == ("new", 1)
    b = hunt.bearings[1]
    assert (b.who, b.heard, b.bearing, b.width, b.when, b.by_hand) == ("W4XYZ-7", "radio", 334.0, 10.0, 500.0, True)
    assert take(spot) == ("repeat", -1) and len(hunt.bearings) == 2             # said again: held already
    assert take(spot, "N0ABC-9") == ("own", -1) and take(spot, "n0abc-9 ") == ("own", -1)
    assert take(spot, "N0ABC-7") == ("new", 2)                                  # the operator's other station is a hunter
    hunt.remove(2)
    # a newer bearing from the same spot (20 m away) takes the older one's place; from a new spot it is a new pin
    near = fh.ahead(spot.lat, spot.lon, 90.0, 20.0)
    assert take(fh.Report(round(near[0], 5), round(near[1], 5), 340.0, 10.0)) == ("replaced", 1)
    assert len(hunt.bearings) == 2 and hunt.bearings[1].bearing == 340.0
    far = fh.ahead(spot.lat, spot.lon, 90.0, 400.0)
    assert take(fh.Report(round(far[0], 5), round(far[1], 5), 320.0, 10.0), via="internet") == ("new", 2)
    assert hunt.bearings[2].heard == "internet"
    # about another fox: left out; near enough in frequency, or no frequency known on either side: taken
    other = fh.Report(37.2, -84.1, 100.0, 10.0, 146_580_000)
    assert take(other, "K4AAA") == ("other fox", -1)
    assert fh.take_in(hunt, "K4AAA", other, fox_hz=0)[0] == "new"
    assert take(fh.Report(37.21, -84.1, 100.0, 10.0, 146_568_000), "K4BBB")[0] == "new"
    assert take(fh.Report(37.22, -84.1, 100.0, 10.0, 0), "K4CCC")[0] == "new"
    # nowhere near here: a report from another hunt altogether
    assert take(fh.Report(47.0, -122.0, 100.0, 10.0), "K7ZZZ", here=HOME) == ("far", -1)
    # what was typed in by hand is never overwritten by what is heard
    hunt.add(Bearing(37.3, -84.2, 10.0, by_hand=True, who="K4DDD"))
    n = len(hunt.bearings)
    assert take(fh.Report(37.3, -84.2, 25.0, 10.0), "K4DDD") == ("new", n) and hunt.bearings[n - 1].bearing == 10.0
    assert take(fh.Report(37.3, -84.2, 10.0, 10.0), "K4DDD") == ("repeat", -1)  # the same as the typed one: held
    assert take(fh.Report(37.3, -84.2, 30.0, 10.0), "K4DDD") == ("replaced", n)  # only the heard one gives way
    assert hunt.bearings[n - 1].bearing == 10.0 and not hunt.bearings[n - 1].heard
    again = fh.Hunt(tmp_path / "foxhunt.json")                                  # and it is all kept with the hunt
    assert [b.heard for b in again.bearings][:3] == ["", "radio", "internet"]
