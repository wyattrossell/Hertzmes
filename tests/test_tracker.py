"""Country lookup, award counts and alerts for the GRID page."""

import pytest

from hertzmes import dxcc, tracker
from hertzmes.logbook import Qso
from hertzmes.prop import Spot

C = dxcc.load()


def where(call):
    e = C.lookup(call)
    return None if e is None else (e.counts_as, e.continent, e.cq)


def test_country_file_is_bundled_and_read():
    assert len(C) > 330 and C.version.isdigit() and len(C.version) == 8          # its date, e.g. 20261114
    usa, japan = C.lookup("K1ABC"), C.lookup("JA1XYZ")
    assert (usa.name, usa.prefix, usa.continent, usa.cq, usa.itu) == ("United States", "K", "NA", 5, 8)
    assert (japan.name, japan.prefix, japan.continent, japan.cq) == ("Japan", "JA", "AS", 25)
    # the file counts west longitudes as positive; here east is positive
    assert -100 < usa.lon < -80 and 130 < japan.lon < 145 and 30 < japan.lat < 40


@pytest.mark.parametrize("call,expect", [
    # A country that spans several zones gets the file's one zone for it (the United States: 5),
    # except for the individual callsigns the file lists. Zone counts are approximate for that reason.
    ("W1AW", ("United States", "NA", 5)), ("N0ABC", ("United States", "NA", 5)), ("KH6XYZ", ("Hawaii", "OC", 31)),
    ("KL7AA", ("Alaska", "NA", 1)), ("VE3ABC", ("Canada", "NA", 5)), ("G4AAA", ("England", "EU", 14)),
    ("GM4AAA", ("Scotland", "EU", 14)), ("DL1BBB", ("Fed. Rep. of Germany", "EU", 14)),
    ("EA3BBB", ("Spain", "EU", 14)), ("EA8CCC", ("Canary Islands", "AF", 33)), ("ZL1AAA", ("New Zealand", "OC", 32)),
    ("VK2DEF", ("Australia", "OC", 30)), ("LU5CCC", ("Argentina", "SA", 13)), ("ZS6ABC", ("South Africa", "AF", 38)),
    ("UA9ABC", ("Asiatic Russia", "AS", 17)), ("UA3ABC", ("European Russia", "EU", 16)),
])
def test_ordinary_callsigns(call, expect):
    assert where(call) == expect


def test_portable_and_odd_callsigns():
    assert where("K1ABC/P") == where("K1ABC") and where("K1ABC/QRP") == where("K1ABC")
    assert where("K1ABC/7")[0] == "United States"               # a call-area figure is not a country
    assert where("PJ4/K1ABC")[0] == "Bonaire" and where("K1ABC/VP9")[0] == "Bermuda"
    assert where("<PJ4/K1ABC>")[0] == "Bonaire" and where("k1abc")[0] == "United States"
    assert where("K1ABC/MM") is None and where("K1ABC/AM") is None       # at sea, in the air: no country
    assert where("") is None and where("QQ0QQ") is None and where("<...>") is None
    # the six areas that count separately only for the WAE awards count as their DXCC entity
    sicily = C.lookup("IT9ABC")
    assert (sicily.name, sicily.counts_as) == ("Sicily", "Italy") and where("I1ABC")[0] == "Italy"
    assert C.lookup("TA1ABC").counts_as == "Asiatic Turkey" and C.lookup("TA2ABC").counts_as == "Asiatic Turkey"


def test_an_unreadable_country_file_means_no_countries_not_a_crash(tmp_path):
    empty = dxcc.load(tmp_path / "missing.dat")
    assert len(empty) == 0 and empty.lookup("K1ABC") is None
    (tmp_path / "bad.dat").write_text("this is not a country file;;;\n:::\n", encoding="utf-8")
    assert dxcc.load(tmp_path / "bad.dat").lookup("K1ABC") is None
    one = dxcc.Countries("Testland: 14: 28: EU: 50.00: -10.00: -1.0: T9:\n    T9,=X1SPECIAL(15)[29]<51.5/-11.0>{AS};\n")
    assert one.lookup("T91ABC").name == "Testland" and one.lookup("T91ABC").lon == 10.0
    sp = one.lookup("X1SPECIAL")
    assert (sp.cq, sp.itu, sp.continent, sp.lat, sp.lon) == (15, 29, "AS", 51.5, 11.0)
    assert one.lookup("X1SPECIALS") is None                     # listed whole: only that callsign


# ---- what the log adds up to ----------------------------------------------------------------------
LOG = [Qso("K1ABC", 14_074_000, "FT8", "-07", "-09", "FN42"), Qso("W1AW", 14_074_000, "FT8", "", "", "FN31pr"),
       Qso("K1ABC", 7_074_000, "FT8", "", "", "FN42"), Qso("JA1XYZ", 21_074_000, "FT8", "", "", "PM95"),
       Qso("G4AAA", 7_078_000, "JS8", "", "", ""), Qso("IT9ABC", 14_074_000, "FT8", "", "", "JM68"),
       Qso("I1ABC", 14_074_000, "FT8", "", "", "RR73"), Qso("QQ0QQ", 14_074_000, "FT8", "", "", "AA00")]


def test_award_counts():
    w = tracker.Worked(C)
    w.load(LOG)
    assert w.contacts == 8
    assert w.all.squares == {"FN42", "FN31", "PM95", "JM68", "AA00"}            # RR73 is not a square
    assert w.all.entities == {"United States", "Japan", "England", "Italy"}     # Sicily counts as Italy
    assert w.all.continents == {"NA", "AS", "EU"} and w.missing_continents() == ["AF", "OC", "SA"]
    assert w.all.cq == {5, 25, 14, 15} and 5 not in w.missing_cq_zones() and len(w.missing_cq_zones()) == 36
    rows = {title: (total, dict(zip(tracker.AWARD_BANDS, bands))) for title, total, bands in w.table()}
    assert rows["GRID SQUARES"][0] == 5 and rows["GRID SQUARES"][1]["20m"] == 4 and rows["GRID SQUARES"][1]["40m"] == 1
    assert rows["DXCC ENTITIES"][0] == 4 and rows["DXCC ENTITIES"][1]["40m"] == 2 and rows["DXCC ENTITIES"][1]["15m"] == 1
    assert rows["CONTINENTS /6"][0] == 3 and rows["CQ ZONES /40"][0] == 4 and rows["GRID SQUARES"][1]["160m"] == 0
    w.load([])                                                  # a log emptied: everything goes back to nothing
    assert w.contacts == 0 and not w.all.squares and len(w.missing_cq_zones()) == 40


# ---- alerts ----------------------------------------------------------------------------------------
def spot(call, grid="", freq=14_074_000, snr=-7):
    return Spot(call, grid, snr, freq, "FT8", 1000.0)


def alerts():
    w = tracker.Worked(C)
    w.load(LOG)
    return tracker.Alerts(w)


def test_nothing_is_said_until_the_operator_asks():
    a = alerts()
    assert a.check(spot("ZL1AAA", "RF72"), 1000.0) == []        # a new square and a new country: switches are off
    assert a.flags(spot("ZL1AAA", "RF72")) == (True, True, "")  # though the screen can still mark it


def test_new_square_and_new_country():
    a = alerts()
    a.new_grid = a.new_dxcc = True
    got = a.check(spot("ZL1AAA", "RF72", 28_074_000, -16), 1000.0)
    assert [(x.kind, x.key) for x in got] == [("dxcc", "New Zealand"), ("grid", "RF72")]
    assert got[0].text == "NEW COUNTRY New Zealand: ZL1AAA on 10m (-16)"
    assert got[1].text == "NEW GRID RF72: ZL1AAA on 10m (-16)"
    assert a.check(spot("ZL1AAA", "RF72"), 1500.0) == []         # the same news is not repeated...
    assert a.check(spot("ZL2BBB", "RF72"), 1600.0) == []         # ...nor for another station in that square
    assert len(a.check(spot("ZL2BBB", "RF72"), 1000.0 + 3600)) == 2          # an hour on, it is said again
    # worked country, new square; worked square; a station with no locator has no square to be new
    assert [x.kind for x in a.check(spot("K9ZZZ", "EN52"), 2000.0)] == ["grid"]
    assert a.check(spot("N1XYZ", "FN42"), 2000.0) == []
    assert [x.kind for x in a.check(spot("VK2DEF", ""), 2000.0)] == ["dxcc"]
    assert a.check(spot("IT9XYZ", "JM68"), 2000.0) == []         # Sicily is Italy, which is in the log
    # logging the contact ends the alert
    a.worked.load(LOG + [Qso("VK2DEF", 14_074_000, "FT8", "", "", "QF56")])
    assert a.check(spot("VK3GHI", "QF22"), 9000.0)[0].kind == "grid" and a.flags(spot("VK3GHI", "QF22"))[1] is False


def test_watch_list():
    a = alerts()
    assert a.set_watch(" 3y0j, ja  fn42;FN  x  3Y0J ") == "3Y0J JA FN42 FN"       # tidied, no repeats, no 1-letter entries
    for call, grid, match in (("3Y0J", "JD15", "3Y0J"), ("JA1XYZ", "PM95", "JA"), ("N1XYZ", "FN42", "FN42"),
                              ("W2ABC", "FN20", "FN"), ("W9XYZ", "EN37", ""), ("JA1XYZ", "", "JA")):
        assert a.watched(call, grid[:4]) == match, call
    got = a.check(spot("JA1XYZ", "PM95", 21_074_000, -18), 1000.0)                # watched even though it is worked
    assert [(x.kind, x.text) for x in got] == [("watch", "WATCHED: JA1XYZ on 15m in PM95 (-18)")]
    assert a.check(spot("JA1XYZ", "PM95", 21_074_000), 1100.0) == []              # once an hour per station and band
    assert len(a.check(spot("JA1XYZ", "PM95", 14_074_000), 1100.0)) == 1          # another band is news
    assert a.set_watch("") == "" and a.watched("JA1XYZ", "PM95") == ""


def test_several_alerts_make_one_line():
    many = [tracker.Alert("grid", f"FN{i}", f"NEW GRID FN{i}") for i in range(5)]
    assert tracker.summarise(many) == "NEW GRID FN0   NEW GRID FN1   NEW GRID FN2   (+2 more)"
    assert tracker.summarise(many[:2]) == "NEW GRID FN0   NEW GRID FN1"
