"""Contest and park / summit logging: references, each event's duplicates and score, serial numbers
kept across a restart, the Cabrillo and ADIF files line by line, the POTA file names, the messages."""

import calendar
import json

import pytest

from hertzmes import contest as c
from hertzmes.logbook import Logbook, adif_record

T0 = calendar.timegm((2026, 12, 8, 14, 0, 0))            # 14:00 UTC on 8 December 2026
DAY = 86400
ME = c.Station("N0ABC")                                  # United States, North America


def session(event, mine=None, name=""):
    ev = c.EVENTS[event]
    return c.Session("1", event, name or ev.default_name, c.clean_mine(ev, mine or {}))


def add(s, rows, call, mhz, mode, theirs=None, minutes=0, rst="599"):
    """A contact as the CONTEST page makes it, given the next number of the log and of the session."""
    q = c.make_qso(s, call, int(round(mhz * 1e6)), mode, rst, rst, c.clean_theirs(s.kind, theirs or {}),
                   T0 + minutes * 60)
    q.id = len(rows) + 1
    rows.append(q)
    s.ids.append(q.id)
    s.serial += 1
    return q


def marks(t):
    return [(r.qso.call, r.dupe, r.points, r.new) for r in t.rows]


# ---- references ---------------------------------------------------------------------------------------
def test_park_and_summit_references_are_checked_by_shape():
    for good in ("US-1234", "K-1234", "us-12345", "VE-0123", "9A-0001", " ja-1234 "):
        assert c.is_park(good), good
    for bad in ("US1234", "US-123", "US-123456", "USAAA-1234", "1234-5678", "W4K/EC-001", "", "US-12A4"):
        assert not c.is_park(bad), bad
    for good in ("W4K/EC-001", "g/ld-003", "VK3/VE-123", "W7W/KG-114", "9A/DH-001"):
        assert c.is_summit(good), good
    for bad in ("W4K-EC-001", "W4K/EC-01", "W4K/E-001", "W4K/EC-0011", "US-1234", "/EC-001", "W4K/EC001"):
        assert not c.is_summit(bad), bad
    assert c.ref_kind("us-1234") == c.POTA and c.ref_kind("w4k/ec-001") == c.SOTA and c.ref_kind("K1ABC") == ""
    assert c.refs("us-1234, K-0001 us-1234;US-5678") == ["US-1234", "K-0001", "US-5678"]     # each once, in order
    assert c.refs("") == [] and c.refs("w4k/ec-001") == ["W4K/EC-001"]
    with pytest.raises(ValueError, match="US-12 is not a park reference"):
        c.refs("US-1234 US-12", c.POTA)
    with pytest.raises(ValueError, match="not a summit reference"):
        c.refs("US-1234", c.SOTA)
    with pytest.raises(ValueError, match="neither a park"):
        c.refs("HELLO")
    with pytest.raises(ValueError, match="cannot be mixed"):
        c.refs("US-1234 W4K/EC-001")
    with pytest.raises(ValueError, match="One summit"):
        c.refs("W4K/EC-001 W4K/EC-002")


def test_what_is_typed_into_a_box_is_tidied_or_refused():
    fd, dx, gen, pota = c.EVENTS["fieldday"], c.EVENTS["dx"], c.EVENTS["general"], c.EVENTS["pota"]
    assert c.clean_mine(fd, {"class": " 3a ", "section": "ky"}) == {"class": "3A", "section": "KY"}
    assert c.clean_theirs(gen, {"nr": "012"}) == {"nr": "12"}
    assert c.clean_theirs(dx, {"zone": "05"}) == {"zone": "5"}
    assert c.clean_theirs(pota, {"park": ""}) == {"park": ""}                # park-to-park is not every contact
    assert c.clean_theirs(pota, {"park": "us-0001 us-0002"}) == {"park": "US-0001,US-0002"}
    for event, values, box, words in ((fd, {"class": "A3", "section": "KY"}, "class", "such as 3A"),
                                      (fd, {"class": "3A", "section": "K"}, "section", "two or three letters"),
                                      (gen, {"nr": ""}, "nr", "Fill in NR RCVD"),
                                      (gen, {"nr": "1A"}, "nr", "is a number"),
                                      (dx, {"zone": "41"}, "zone", "1 to 40"),
                                      (pota, {"park": "US-12"}, "park", "not a park reference")):
        with pytest.raises(c.Problem, match=words) as e:
            c.clean_theirs(event, values)
        assert e.value.box == box
    with pytest.raises(c.Problem, match="Fill in MY PARK"):
        c.clean_mine(pota, {})
    assert c.plausible_call("k1abc") and c.plausible_call("PJ4/K1ABC") and c.plausible_call("K1ABC/P")
    assert not c.plausible_call("K1") and not c.plausible_call("ABC") and not c.plausible_call("K1ABC/") \
        and not c.plausible_call("K1 ABC")


# ---- each event: what is a duplicate, and the score -----------------------------------------------------
def test_general_contest_once_per_band_and_mode_group_countries_multiply():
    s, rows = session("general"), []
    add(s, rows, "K1ABC", 14.030, "CW", {"nr": "12"})
    add(s, rows, "K1ABC", 14.035, "CW", {"nr": "12"}, 1)             # the same band and mode: a duplicate
    add(s, rows, "K1ABC", 14.250, "SSB", {"nr": "30"}, 2)            # phone is another matter
    add(s, rows, "K1ABC", 7.030, "CW", {"nr": "44"}, 3)              # so is another band
    add(s, rows, "DL1ABC", 14.031, "CW", {"nr": "5"}, 4)
    t = c.tally(s.kind, rows, ME)
    assert marks(t) == [("K1ABC", False, 1, ["United States ON 20m"]), ("K1ABC", True, 0, []), ("K1ABC", False, 1, []),
                        ("K1ABC", False, 1, ["United States ON 40m"]),
                        ("DL1ABC", False, 1, ["Fed. Rep. of Germany ON 20m"])]
    assert (t.contacts, t.dupes, t.points, t.mults, t.total) == (4, 1, 4, 3, 12)
    assert t.line(s.kind) == "4 QSOs  4 PTS x 3 = 12"
    assert [q.extra["stx"] for q in rows] == ["1", "2", "3", "4", "5"] and rows[0].extra["srx"] == "12"
    assert rows[0].notes == "NR 001 / 012" and rows[0].extra["contest_id"] == "CONTEST"
    assert s.kind.sent(s.mine, "599", 6) == "599 006"


def test_field_day_class_and_section_cw_and_digital_count_double():
    s, rows = session("fieldday", {"class": "3a", "section": "ky"}), []
    add(s, rows, "K1ABC", 14.250, "SSB", {"class": "2A", "section": "TN"})
    add(s, rows, "K1ABC", 14.030, "CW", {"class": "2A", "section": "TN"}, 1)
    add(s, rows, "K1ABC", 14.074, "FT8", {"class": "2A", "section": "TN"}, 2)
    add(s, rows, "K1ABC", 14.080, "RTTY", {"class": "2A", "section": "TN"}, 3)      # digital again: a duplicate
    add(s, rows, "W9XYZ", 7.200, "SSB", {"class": "1D", "section": "IL"}, 4)
    t = c.tally(s.kind, rows, ME)
    assert [(r.dupe, r.points) for r in t.rows] == [(False, 1), (False, 2), (False, 2), (True, 0), (False, 1)]
    assert t.rows[0].new == ["SECTION TN"] and t.rows[4].new == ["SECTION IL"]
    assert (t.points, t.mults, t.total) == (6, 2, 6)                 # sections are shown, not multiplied
    assert t.line(s.kind) == "4 QSOs  6 PTS  2 SECTIONS"
    q = rows[0]
    assert (q.rst_sent, q.rst_rcvd) == ("", "")                      # no report in this exchange
    assert q.extra == {"contest_id": "ARRL-FD", "class": "2A", "arrl_sect": "TN", "stx_string": "3A KY",
                       "srx_string": "2A TN"}
    assert s.kind.sent(s.mine, "59", 1) == "3A KY"


def test_qso_party_a_station_counts_again_from_another_place():
    s, rows = session("qsoparty", {"place": "ky"}), []
    add(s, rows, "K1ABC", 14.250, "SSB", {"place": "ma"})
    add(s, rows, "K1ABC", 14.255, "SSB", {"place": "MA"}, 1)         # a duplicate
    add(s, rows, "K4MOB", 14.250, "SSB", {"place": "BOYD"}, 2)
    add(s, rows, "K4MOB", 14.250, "SSB", {"place": "CLAY"}, 3)       # the mobile has crossed the county line
    add(s, rows, "W9XYZ", 14.030, "CW", {"place": "IL"}, 4)
    t = c.tally(s.kind, rows, ME)
    assert [(r.dupe, r.points, r.new) for r in t.rows] == [(False, 1, ["MA"]), (True, 0, []), (False, 1, ["BOYD"]),
                                                          (False, 1, ["CLAY"]), (False, 2, ["IL"])]
    assert (t.points, t.mults, t.total) == (5, 4, 20)
    assert s.kind.sent(s.mine, "59", 1) == "59 KY" and rows[0].extra["srx_string"] == "MA"


def test_dx_contest_points_by_continent_zones_and_countries_per_band():
    s, rows = session("dx", {"zone": "4"}), []
    add(s, rows, "K1ABC", 14.200, "SSB", {"zone": "5"})              # this station's own country: nothing
    add(s, rows, "VE3ABC", 14.200, "SSB", {"zone": "4"}, 1)          # the same continent: one
    add(s, rows, "DL1ABC", 14.200, "SSB", {"zone": "14"}, 2)         # another continent: three
    add(s, rows, "DL1ABC", 21.300, "SSB", {"zone": "14"}, 3)         # and again on another band
    add(s, rows, "DL1ABC", 21.305, "SSB", {"zone": "14"}, 4)         # a duplicate
    t = c.tally(s.kind, rows, ME)
    assert [(r.dupe, r.points) for r in t.rows] == [(False, 0), (False, 1), (False, 3), (False, 3), (True, 0)]
    assert t.rows[0].new == ["ZONE 5 ON 20m", "United States ON 20m"]        # no points, but it counts as these
    assert t.rows[3].new == ["ZONE 14 ON 15m", "Fed. Rep. of Germany ON 15m"]
    assert (t.points, t.mults, t.total) == (7, 8, 56)
    assert s.kind.sent(s.mine, "59", 1) == "59 04" and rows[2].extra["cqz"] == "14"
    assert s.kind.guess("JA1XYZ", ME) == {"zone": "25"} and s.kind.guess("QQ", ME) == {}
    # without knowing where this station is, every contact is one point
    assert c.tally(s.kind, rows[:3], c.Station("")).points == 3


def test_pota_activation_per_band_mode_day_and_park_to_park():
    s, rows = session("pota", {"park": "us-1234, us-5678"}), []
    add(s, rows, "K1ABC", 14.060, "CW")
    add(s, rows, "K1ABC", 14.061, "CW", None, 1)                     # a duplicate
    add(s, rows, "K1ABC", 14.250, "SSB", None, 2)                    # another mode
    add(s, rows, "K1ABC", 14.060, "CW", {"park": "US-0001"}, 3)      # the same station, now in a park itself
    add(s, rows, "K1ABC", 14.060, "CW", None, 24 * 60)               # the next UTC day
    t = c.tally(s.kind, rows, ME)
    assert [r.dupe for r in t.rows] == [False, True, False, False, False]
    assert t.rows[3].new == ["US-0001"] and t.line(s.kind) == "4 QSOs  1 PARK TO PARK"
    assert s.kind.progress(t.rows, T0 + 600) == "3 OF 10 CONTACTS TODAY (UTC)"
    assert s.kind.progress(t.rows, T0 + DAY) == "1 OF 10 CONTACTS TODAY (UTC)"
    assert rows[0].extra == {"my_sig": "POTA", "my_sig_info": "US-1234", "my_pota_ref": "US-1234,US-5678"}
    assert rows[3].extra["sig"] == "POTA" and rows[3].extra["sig_info"] == "US-0001" and rows[3].extra["pota_ref"] == "US-0001"
    assert rows[3].notes == "POTA US-1234,US-5678 P2P US-0001"
    assert s.kind.park(s.mine) == "US-1234 US-5678" and s.kind.sent(s.mine, "599", 1) == "599"
    for n in range(8):
        add(s, rows, f"W{n}AAA", 14.060, "CW", None, 5 + n)
    assert s.kind.progress(c.tally(s.kind, rows, ME).rows, T0 + 900) == "ACTIVATION COUNTS: 11 CONTACTS TODAY (UTC)"


def test_sota_activation_a_station_counts_once_a_day_whatever_the_band():
    s, rows = session("sota", {"summit": "w4k/ec-001"}), []
    add(s, rows, "K1ABC", 14.060, "CW")
    add(s, rows, "K1ABC", 7.030, "CW", None, 1)                      # another band: still the same station today
    add(s, rows, "K1ABC", 7.030, "CW", {"summit": "W4K/EC-005"}, 2)  # summit to summit is its own contact
    add(s, rows, "W9XYZ", 146.52, "FM", None, 3, "59")
    t = c.tally(s.kind, rows, ME)
    assert [r.dupe for r in t.rows] == [False, True, False, False]
    assert t.rows[2].new == ["W4K/EC-005"] and t.line(s.kind) == "3 QSOs  1 SUMMIT TO SUMMIT"
    assert s.kind.progress(t.rows, T0 + 600) == "2 OF 4 STATIONS TODAY (UTC)"
    assert rows[0].extra == {"my_sig": "SOTA", "my_sig_info": "W4K/EC-001", "my_sota_ref": "W4K/EC-001"}
    assert rows[2].extra["sota_ref"] == "W4K/EC-005" and rows[2].notes == "SOTA W4K/EC-001 S2S W4K/EC-005"


def test_hunting_logs_their_park_or_summit():
    s, rows = session("hunt"), []
    add(s, rows, "K1ABC", 14.060, "CW", {"ref": "us-0001"})
    add(s, rows, "K1ABC", 14.062, "CW", {"ref": "US-0001"}, 1)       # a duplicate
    add(s, rows, "K1ABC", 14.062, "CW", {"ref": "US-0002"}, 2)       # the activator has moved on
    add(s, rows, "W4SUM", 7.030, "CW", {"ref": "w4k/ec-001"}, 3)
    t = c.tally(s.kind, rows, ME)
    assert [r.dupe for r in t.rows] == [False, True, False, False] and t.line(s.kind) == "3 QSOs  3 REFERENCES"
    assert rows[0].extra == {"sig": "POTA", "sig_info": "US-0001", "pota_ref": "US-0001"}
    assert rows[3].extra == {"sig": "SOTA", "sig_info": "W4K/EC-001", "sota_ref": "W4K/EC-001"}
    with pytest.raises(c.Problem, match="Fill in THEIR PARK OR SUMMIT"):
        c.clean_theirs(s.kind, {"ref": ""})


def test_the_line_shown_while_a_callsign_is_typed():
    s, rows = session("general"), []
    add(s, rows, "K1ABC", 14.030, "CW", {"nr": "12"}, 2)
    add(s, rows, "K1ABC", 7.030, "CW", {"nr": "40"}, 3)
    t = c.tally(s.kind, rows, ME)

    def typed(call, mhz=14.030, mode="CW"):
        return c.check(s.kind, t, c.make_qso(s, call, int(mhz * 1e6), mode, "", "", {}, T0 + 600), ME)

    assert typed("K1").state == "" and typed("").text == ""
    v = typed("k1abc")
    assert v.state == "dupe" and v.text == "DUPE: K1ABC WORKED 14:02 ON 20m CW" and v.dupe is rows[0]
    v = typed("K1ABC", 21.030)
    assert v.state == "other" and v.text == "WORKED ON 20m CW, 40m CW: GOOD AGAIN HERE   NEW: United States ON 15m"
    assert typed("K1ABC", 14.250, "SSB").text == "WORKED ON 20m CW, 40m CW: GOOD AGAIN HERE"      # no new country on 20 m
    v = typed("DL1ABC")
    assert v.state == "new" and v.text == "NEW STATION   NEW: Fed. Rep. of Germany ON 20m" and v.new
    assert typed("W9XYZ").text == "NEW STATION"                      # the country is already worked on this band
    assert typed("K1AB").state == "new"                              # part of a callsign is not yet a duplicate


def test_rate_counts_the_last_ten_and_sixty_minutes():
    s, rows = session("general"), []
    for minutes in (0, 30, 52, 55, 59):
        add(s, rows, f"K{minutes}ABC", 14.030, "CW", {"nr": "1"}, minutes)
    assert c.rate(rows, T0 + 60 * 60) == (3, 4)                      # the first is exactly an hour old: gone
    assert c.rate(rows, T0 + 59 * 60) == (3, 5)
    assert c.rate([], T0) == (0, 0)


# ---- sessions kept in a file -------------------------------------------------------------------------------
def test_serial_numbers_carry_on_after_a_restart(tmp_path):
    path = tmp_path / "contests.json"
    store = c.Store(path)
    assert store.current() is None and store.sessions == []
    s = store.start("general", "my test cw", {}, T0)
    assert (s.name, s.serial, s.ids) == ("MY-TEST-CW", 1, []) and store.current() is s
    for qso_id in (7, 8, 9):
        store.logged(s, qso_id)
    again = c.Store(path)                                            # the program started again
    s2 = again.current()
    assert (s2.id, s2.event, s2.name, s2.serial, s2.ids, s2.started) == (s.id, "general", "MY-TEST-CW", 4, [7, 8, 9], T0)
    assert s2.kind.sent(s2.mine, "599", s2.serial) == "599 004"
    again.logged(s2, 10)
    assert c.Store(path).current().serial == 5
    # a contest that hands out numbers from somewhere else than 1
    assert c.Store(path).start("general", "", {}, T0, first=250).serial == 250


def test_sessions_are_started_ended_taken_up_again_and_forgotten(tmp_path):
    path = tmp_path / "contests.json"
    store = c.Store(path)
    with pytest.raises(c.Problem, match="not a park reference"):
        store.start("pota", "", {"park": "US-12"}, T0)
    assert store.sessions == []                                      # nothing was started
    park = store.start("pota", "", {"park": "us-1234"}, T0)
    fd = store.start("fieldday", "", {"class": "1b", "section": "ky"}, T0 + 60)
    assert park.name == "POTA" and park.title() == "POTA ACTIVATION: POTA  US-1234" and fd.title() == "FIELD DAY STYLE: ARRL-FD"
    assert store.current() is fd and park.id != fd.id
    store.end(fd.id, T0 + 120)
    assert store.current() is None and c.Store(path).get(fd.id).ended == T0 + 120
    store.use(park.id)
    assert store.current() is park
    store.change(park.id, "summer outing", {"park": "US-1234, US-5678"})
    assert c.Store(path).current().mine == {"park": "US-1234,US-5678"} and c.Store(path).current().name == "SUMMER-OUTING"
    with pytest.raises(c.Problem):
        store.change(park.id, "x", {"park": "nonsense"})
    assert store.current().mine == {"park": "US-1234,US-5678"}       # the old exchange stands
    store.use(fd.id)                                                 # an ended one is taken up again
    assert store.current() is fd and fd.ended == 0
    store.delete(fd.id)
    assert store.current() is None and [s.id for s in c.Store(path).sessions] == [park.id]
    assert store.start("hunt", "", {}, T0).id not in (park.id, fd.id)        # a number is never given twice


def test_a_damaged_file_loses_only_what_cannot_be_read(tmp_path):
    path = tmp_path / "contests.json"
    path.write_text(json.dumps({"current": "2", "sessions": [
        {"id": "1", "event": "no such event", "name": "X"}, {"event": "general"},
        {"id": "2", "event": "dx", "name": "CQ-WW", "mine": {"zone": "4"}, "serial": "3", "ids": [4, 5]}]}))
    store = c.Store(path)
    assert [s.id for s in store.sessions] == ["2"] and store.current().serial == 3 and store.current().ids == [4, 5]
    path.write_text("not json at all")
    assert c.Store(path).sessions == []


# ---- messages -------------------------------------------------------------------------------------------------
def test_messages_are_filled_in():
    assert c.fill("{CALL} {RST} {NR}", "n0abc", "k1abc", "599", 4) == "K1ABC 5NN 004"
    assert c.fill("{call} ur {Rst}", "N0ABC", "K1ABC", "579", cut=False) == "K1ABC ur 579"
    assert c.fill("CQ TEST {MYCALL}  {MYCALL}", "n0abc") == "CQ TEST N0ABC N0ABC"       # and tidied
    assert c.fill("{CALL} {EXCH}", "N0ABC", "K1ABC", exch="3a ky") == "K1ABC 3A KY"
    assert c.fill("PARK {PARK}", park="US-1234 US-5678") == "PARK US-1234 US-5678"
    assert c.fill("{CALL} {OTHER} {}", "N0ABC") == "{OTHER} {}"       # not one of ours: left; no callsign: nothing
    assert c.needs("{call} {RST} {NR} {WHAT}") == {"CALL", "RST", "NR"} and c.needs("TU") == set()
    # what each event puts in {EXCH} and {PARK}
    assert c.EVENTS["general"].exch({}, 7) == "007" and c.EVENTS["general"].park({}) == ""
    assert c.EVENTS["fieldday"].exch({"class": "3A", "section": "KY"}, 1) == "3A KY"
    assert c.EVENTS["dx"].exch({"zone": "4"}, 1) == "04"
    assert c.EVENTS["sota"].park({"summit": "W4K/EC-001"}) == "W4K/EC-001"
    assert c.EVENTS["hunt"].exch({}, 1) == ""
    for ev in c.EVENTS.values():
        assert len(ev.messages) == 8 and all(len(caption) <= 9 for caption, _ in ev.messages), ev.key


def test_messages_can_be_changed_for_one_kind_of_event_and_put_back(tmp_path):
    path = tmp_path / "contests.json"
    store = c.Store(path)
    usual = list(c.EVENTS["general"].messages)
    assert store.messages("general") == usual
    store.set_message("general", 0, "cq sprint", "cq  na {mycall}")
    assert c.Store(path).messages("general")[0] == ("CQ SPRINT", "cq na {mycall}")
    assert c.Store(path).messages("general")[1:] == usual[1:] and c.Store(path).messages("pota")[0][0] == "CQ"
    assert c.fill(store.messages("general")[0][1], "n0abc") == "cq na N0ABC"
    store.reset_messages("general")
    assert c.Store(path).messages("general") == usual


# ---- the files ---------------------------------------------------------------------------------------------------
def general_session():
    s, rows = session("general", name="TEST-CW"), []
    add(s, rows, "K1ABC", 14.030, "CW", {"nr": "12"})
    add(s, rows, "DL1ABC", 7.010, "CW", {"nr": "3"}, 5)
    add(s, rows, "W9XYZ", 146.52, "FM", {"nr": "7"}, 9, "59")
    return s, rows


def test_cabrillo_file_line_by_line():
    s, rows = general_session()
    assert c.cabrillo(s, list(reversed(rows)), "n0abc", "em77", ME).split("\n") == [
        "START-OF-LOG: 3.0",
        "CREATED-BY: Hertzmes 0.1.0",
        "CONTEST: TEST-CW",
        "CALLSIGN: N0ABC",
        "CATEGORY-OPERATOR: SINGLE-OP",
        "CATEGORY-BAND: ALL",
        "CATEGORY-MODE: MIXED",
        "CLAIMED-SCORE: 9",
        "GRID-LOCATOR: EM77",
        "OPERATORS: N0ABC",
        "QSO: 14030 CW 2026-12-08 1400 N0ABC         599    1      K1ABC         599    12",
        "QSO:  7010 CW 2026-12-08 1405 N0ABC         599    2      DL1ABC        599    3",
        "QSO:   144 FM 2026-12-08 1409 N0ABC         59     3      W9XYZ         59     7",
        "END-OF-LOG:",
        ""]


def test_cabrillo_exchange_columns_follow_the_event():
    s, rows = session("fieldday", {"class": "3a", "section": "ky"}), []
    add(s, rows, "K1ABC", 14.250, "SSB", {"class": "2A", "section": "TN"})
    lines = c.cabrillo(s, rows, "N0ABC", st=ME).split("\n")
    assert lines[2] == "CONTEST: ARRL-FD" and lines[5:8] == ["CATEGORY-BAND: 20M", "CATEGORY-MODE: SSB", "CLAIMED-SCORE: 1"]
    assert lines[8] == "OPERATORS: N0ABC"                            # no grid given: no GRID-LOCATOR line
    assert lines[9] == "QSO: 14250 PH 2026-12-08 1400 N0ABC         3A     KY     K1ABC         2A     TN"
    s, rows = session("dx", {"zone": "4"}), []
    add(s, rows, "DL1ABC", 21.250, "SSB", {"zone": "14"}, 0, "59")
    add(s, rows, "JA1XYZ", 21.090, "RTTY", {"zone": "25"}, 1)
    lines = c.cabrillo(s, rows, "N0ABC", st=ME).split("\n")
    assert lines[9] == "QSO: 21250 PH 2026-12-08 1400 N0ABC         59     04     DL1ABC        59     14"
    assert lines[10] == "QSO: 21090 RY 2026-12-08 1401 N0ABC         599    04     JA1XYZ        599    25"
    s, rows = session("qsoparty", {"place": "ky"}), []
    add(s, rows, "K4MOB", 3.550, "FT8", {"place": "boyd"})
    assert c.cabrillo(s, rows, "N0ABC", st=ME).split("\n")[9] == \
        "QSO:  3550 DG 2026-12-08 1400 N0ABC         599    KY     K4MOB         599    BOYD"
    assert c.cab_freq(50_125_000) == "50" and c.cab_freq(432_100_000) == "432" and c.cab_freq(1_296_000_000) == "1.2G"


def test_adif_file_line_by_line():
    s, rows = general_session()
    assert c.adif(list(reversed(rows)), "N0ABC", "EM77").split("\n") == [
        "Hertzmes log export",
        "<ADIF_VER:5>3.1.4 <PROGRAMID:8>Hertzmes<PROGRAMVERSION:5>0.1.0 <EOH>",
        "<CALL:5>K1ABC <QSO_DATE:8>20261208 <TIME_ON:6>140000 <BAND:3>20M <FREQ:9>14.030000 <MODE:2>CW "
        "<RST_SENT:3>599 <RST_RCVD:3>599 <CONTEST_ID:7>TEST-CW <STX:1>1 <SRX:2>12 <COMMENT:12>NR 001 / 012 "
        "<STATION_CALLSIGN:5>N0ABC <MY_GRIDSQUARE:4>EM77 <EOR>",
        "<CALL:6>DL1ABC <QSO_DATE:8>20261208 <TIME_ON:6>140500 <BAND:3>40M <FREQ:8>7.010000 <MODE:2>CW "
        "<RST_SENT:3>599 <RST_RCVD:3>599 <CONTEST_ID:7>TEST-CW <STX:1>2 <SRX:1>3 <COMMENT:12>NR 002 / 003 "
        "<STATION_CALLSIGN:5>N0ABC <MY_GRIDSQUARE:4>EM77 <EOR>",
        "<CALL:5>W9XYZ <QSO_DATE:8>20261208 <TIME_ON:6>140900 <BAND:2>2M <FREQ:10>146.520000 <MODE:2>FM "
        "<RST_SENT:2>59 <RST_RCVD:2>59 <CONTEST_ID:7>TEST-CW <STX:1>3 <SRX:1>7 <COMMENT:12>NR 003 / 007 "
        "<STATION_CALLSIGN:5>N0ABC <MY_GRIDSQUARE:4>EM77 <EOR>",
        ""]
    # the other exchanges, as their ADIF fields
    s, rows = session("fieldday", {"class": "3a", "section": "ky"}), []
    record = adif_record(add(s, rows, "K1ABC", 14.250, "SSB", {"class": "2A", "section": "TN"}), "N0ABC")
    assert "<CONTEST_ID:7>ARRL-FD <STX_STRING:5>3A KY <SRX_STRING:5>2A TN <CLASS:2>2A <ARRL_SECT:2>TN " in record
    assert "RST_SENT" not in record
    s, rows = session("sota", {"summit": "w4k/ec-001"}), []
    record = adif_record(add(s, rows, "K1ABC", 7.030, "CW", {"summit": "W4K/EC-005"}), "N0ABC")
    assert ("<SIG:4>SOTA <SIG_INFO:10>W4K/EC-005 <SOTA_REF:10>W4K/EC-005 <MY_SIG:4>SOTA <MY_SIG_INFO:10>W4K/EC-001 "
            "<MY_SOTA_REF:10>W4K/EC-001 ") in record
    s, rows = session("dx", {"zone": "4"}), []
    record = adif_record(add(s, rows, "DL1ABC", 21.250, "SSB", {"zone": "14"}), "N0ABC")
    assert "<CQZ:2>14 " in record and "<STX_STRING:2>04 <SRX_STRING:2>14 " in record


def test_pota_wants_a_file_for_each_park_and_each_utc_day():
    s, rows = session("pota", {"park": "us-1234, us-5678"}), []
    add(s, rows, "K1ABC", 14.060, "CW")                              # 14:00 on the 8th
    add(s, rows, "W9XYZ", 14.060, "CW", {"park": "US-0001,US-0002"}, 10 * 60)        # 00:00 on the 9th, from a two-fer
    add(s, rows, "N4DEF", 7.200, "SSB", None, 10 * 60 + 5, "59")
    files = c.pota_files(rows, "N0ABC", "EM77")
    assert list(files) == ["N0ABC@US-1234-20261208.adi", "N0ABC@US-1234-20261209.adi",
                           "N0ABC@US-5678-20261208.adi", "N0ABC@US-5678-20261209.adi"]
    first = files["N0ABC@US-1234-20261208.adi"].split("\n")
    assert first[0] == "Hertzmes log export" and len(first) == 4 and first[3] == ""
    assert first[2] == ("<CALL:5>K1ABC <QSO_DATE:8>20261208 <TIME_ON:6>140000 <BAND:3>20M <FREQ:9>14.060000 <MODE:2>CW "
                        "<RST_SENT:3>599 <RST_RCVD:3>599 <MY_SIG:4>POTA <MY_SIG_INFO:7>US-1234 <MY_POTA_REF:7>US-1234 "
                        "<COMMENT:20>POTA US-1234,US-5678 <STATION_CALLSIGN:5>N0ABC <MY_GRIDSQUARE:4>EM77 <EOR>")
    second = files["N0ABC@US-5678-20261209.adi"].split("\n")[2:-1]
    assert len(second) == 3                                          # the two-fer once for each of its parks, then N4DEF
    assert [("<CALL:5>W9XYZ " in r, "<CALL:5>N4DEF " in r) for r in second] == [(True, False), (True, False), (False, True)]
    assert "<SIG:4>POTA <SIG_INFO:7>US-0001 <POTA_REF:7>US-0001 <MY_SIG:4>POTA <MY_SIG_INFO:7>US-5678 <MY_POTA_REF:7>US-5678 " in second[0]
    assert "<SIG_INFO:7>US-0002 <POTA_REF:7>US-0002 " in second[1] and "<MY_SIG_INFO:7>US-5678 " in second[1]
    assert "SIG_INFO:7>US-000" not in second[2] and "<MY_POTA_REF:7>US-5678 " in second[2]
    assert all("US-1234" not in r.split("<COMMENT")[0] for r in second)      # each file names its own park only
    # the contacts themselves are untouched, and a callsign with a stroke still makes a file name
    assert rows[1].extra["my_pota_ref"] == "US-1234,US-5678" and rows[1].extra["pota_ref"] == "US-0001,US-0002"
    assert list(c.pota_files(rows[:1], "n0abc/p"))[0] == "N0ABC-P@US-1234-20261208.adi"
    assert c.export_files(s, rows, "N0ABC", "EM77") == files         # what EXPORT writes for a park activation
    assert c.export_files(s, rows, "N0ABC", "EM77", "adif").keys() == files.keys()


def test_export_file_names_and_writing(tmp_path):
    s, rows = general_session()
    assert list(c.export_files(s, rows, "N0ABC", "EM77", "cabrillo", ME)) == ["N0ABC-TEST-CW.log"]
    assert list(c.export_files(s, rows, "N0ABC", "EM77", "adif")) == ["N0ABC-TEST-CW-20261208.adi"]
    assert c.export_files(s, [], "N0ABC") == {}                      # nothing to write
    so, srows = session("sota", {"summit": "w4k/ec-001"}), []
    add(so, srows, "K1ABC", 7.030, "CW")
    assert list(c.export_files(so, srows, "N0ABC/P")) == ["N0ABC-P-SOTA-W4K-EC-001-20261208.adi"]
    h, hrows = session("hunt"), []
    add(h, hrows, "K1ABC", 7.030, "CW", {"ref": "US-0001"})
    assert list(c.export_files(h, hrows, "N0ABC")) == ["N0ABC-HUNTING-20261208.adi"]
    written = c.write_files(tmp_path / "out" / "Hertzmes", c.export_files(s, rows, "N0ABC", "EM77", "cabrillo", ME))
    assert [p.name for p in written] == ["N0ABC-TEST-CW.log"]
    raw = written[0].read_bytes()
    assert raw.startswith(b"START-OF-LOG: 3.0\nCREATED-BY") and raw.endswith(b"END-OF-LOG:\n") and b"\r" not in raw


# ---- the contact is an ordinary log entry ---------------------------------------------------------------------------
def test_the_exchange_survives_the_logbook(tmp_path):
    log = Logbook(tmp_path / "log.db")
    s = session("pota", {"park": "us-1234"})
    q = c.make_qso(s, "k1abc", 14_060_000, "CW", "599", "579", {"park": "US-0001"}, T0)
    back = log.get(log.save(q))
    assert back.extra == {"my_sig": "POTA", "my_sig_info": "US-1234", "my_pota_ref": "US-1234", "sig": "POTA",
                          "sig_info": "US-0001", "pota_ref": "US-0001"}
    assert (back.call, back.rst_rcvd, back.notes) == ("K1ABC", "579", "POTA US-1234 P2P US-0001")
    g = session("general")
    g.serial = 41
    back = log.get(log.save(c.make_qso(g, "DL1ABC", 7_010_000, "CW", "599", "599", {"nr": "8"}, T0 + 60)))
    assert back.extra == {"contest_id": "CONTEST", "stx": "41", "srx": "8"}
    # and what the session shows is counted from the log's own entries
    t = c.tally(g.kind, [back], ME)
    assert t.total == 1 and g.kind.rcvd_text(back) == "008"
