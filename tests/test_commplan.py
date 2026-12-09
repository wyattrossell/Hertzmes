"""The comm plan (PACE): what is on, what is next, the step by the clock, reminders given once.
Every test brings its own clock and time zone; nothing here looks at the computer's."""

from datetime import datetime, timedelta, timezone

import pytest

from hertzmes import commplan
from hertzmes.commplan import DAILY, DAYS, LOCAL, ONCE, UTC, Line, Plan, Reminders, Window

EST = timezone(timedelta(hours=-5))          # "local" in these tests: five hours behind UTC


def at(text: str, zone=timezone.utc) -> float:
    """The moment a clock in that zone shows "2026-12-07 07:30[:ss]"."""
    fmt = "%Y-%m-%d %H:%M:%S" if text.count(":") == 2 else "%Y-%m-%d %H:%M"
    return datetime.strptime(text, fmt).replace(tzinfo=zone).timestamp()


def plan_in(tmp_path, clock=LOCAL) -> Plan:
    p = Plan(tmp_path / "commplan.json", tz=EST)
    p.clock = clock
    return p


def net(name="MORNING NET", start="07:30", minutes=60, step_min=10, **more) -> Window:
    w = Window(name=name, start=commplan.parse_time(start), minutes=minutes, step_min=step_min, **more)
    w.lines["primary"] = Line(7_230_000, "LSB", "the usual net")
    w.lines["alternate"] = Line(3_985_000, "LSB", "")
    w.lines["contingency"] = Line(146_520_000, "FM", "simplex")
    w.lines["emergency"] = Line(0, "", "cell phone")
    return w


def test_what_the_operator_types():
    assert commplan.parse_freq("7.230") == 7_230_000 and commplan.parse_freq("146,520 MHz") == 146_520_000
    assert commplan.parse_freq("  ") == 0
    for bad in ("abc", "0.01", "99999"):
        with pytest.raises(ValueError):
            commplan.parse_freq(bad)
    assert commplan.freq_text(7_230_000) == "7.230" and commplan.freq_text(146_562_500) == "146.5625"
    assert [commplan.parse_time(t) for t in ("07:30", "7.30", "0730", "730", "19", "23:59z")] == \
        [450, 450, 450, 450, 1140, 1439]
    for bad in ("", "24:00", "7:60", "soon", "12345"):
        with pytest.raises(ValueError):
            commplan.parse_time(bad)
    assert commplan.parse_date("2026-12-24") == commplan.parse_date("12/24/2026") == "2026-12-24"
    for bad in ("2026-02-30", "tomorrow", "12-24"):
        with pytest.raises(ValueError):
            commplan.parse_date(bad)
    assert Line(7_230_000, "LSB", "the usual net").text() == "7.230 MHz LSB, the usual net"
    assert Line(0, "", "runner").text() == "runner" and not Line(0, "", "runner").empty
    assert Line().empty and Line(0, "FM", "  ").empty and Line().text() == ""


def test_a_daily_window_on_now_and_next(tmp_path):
    p = plan_in(tmp_path)
    w = p.add(net())
    assert p.current(at("2026-12-07 07:29", EST)) is None
    nxt = p.next(at("2026-12-07 07:29", EST))
    assert nxt.window is w and nxt.start == at("2026-12-07 07:30", EST) and nxt.end == at("2026-12-07 08:30", EST)
    on = p.current(at("2026-12-07 07:30", EST))
    assert on.window is w and on.start == nxt.start
    assert p.current(at("2026-12-07 08:29:59", EST)) is not None
    assert p.current(at("2026-12-07 08:30", EST)) is None                  # the end itself is outside
    # while it is on, "next" is tomorrow's
    assert p.next(at("2026-12-07 07:45", EST)).start == at("2026-12-08 07:30", EST)
    assert p.span_text(on) == "07:30 to 08:30 LOCAL"


def test_local_against_utc(tmp_path):
    p = plan_in(tmp_path, LOCAL)
    p.add(net())
    local_start = p.next(at("2026-12-07 00:00", EST)).start
    assert local_start == at("2026-12-07 12:30")                           # 07:30 five hours behind UTC
    p.set_clock(UTC)
    utc_start = p.next(at("2026-12-07 00:00")).start
    assert utc_start == at("2026-12-07 07:30") and local_start - utc_start == 5 * 3600
    assert p.span_text(p.next(at("2026-12-07 00:00"))) == "07:30 to 08:30 UTC"
    assert Plan(p.path, tz=EST).clock == UTC                               # the choice is kept with the plan


def test_a_window_across_midnight_belongs_to_the_day_it_starts(tmp_path):
    p = plan_in(tmp_path)
    p.add(net("LATE NET", "23:30", minutes=60, repeat=DAYS, days=[0]))     # Mondays; 2026-12-07 is one
    assert datetime(2026, 12, 7).weekday() == 0
    on = p.current(at("2026-12-08 00:15", EST))                            # Tuesday, a quarter past midnight
    assert on is not None and on.start == at("2026-12-07 23:30", EST) and on.end == at("2026-12-08 00:30", EST)
    assert p.current(at("2026-12-07 00:15", EST)) is None                  # Monday's small hours: Sunday's is not one
    assert p.current(at("2026-12-08 00:30", EST)) is None
    assert p.next(at("2026-12-08 00:15", EST)).start == at("2026-12-14 23:30", EST)


def test_chosen_weekdays_and_one_date(tmp_path):
    p = plan_in(tmp_path)
    w = p.add(net("EVENING NET", "19:00", repeat=DAYS, days=[0, 2, 4]))    # Monday, Wednesday, Friday
    assert w.when_text() == "MON WED FRI 19:00"
    assert p.next(at("2026-12-07 20:30", EST)).start == at("2026-12-09 19:00", EST)
    assert p.current(at("2026-12-08 19:10", EST)) is None                  # Tuesday
    assert p.current(at("2026-12-09 19:10", EST)) is not None
    assert p.next(at("2026-12-11 20:30", EST)).start == at("2026-12-14 19:00", EST)     # over the weekend
    p.remove(w)
    once = p.add(net("EXERCISE", "09:00", repeat=ONCE, date="2027-03-06"))
    assert once.when_text() == "2027-03-06 09:00"
    assert p.next(at("2026-12-07 12:00", EST)).start == at("2027-03-06 09:00", EST)     # months ahead, still found
    assert p.current(at("2027-03-06 09:30", EST)).window is once
    assert p.next(at("2027-03-06 09:30", EST)) is None and p.current(at("2027-03-07 09:30", EST)) is None


def test_two_windows_at_once_the_later_start_is_current(tmp_path):
    p = plan_in(tmp_path)
    p.add(net("ALL DAY WATCH", "00:00", minutes=1440, step_min=0))
    late = p.add(net("EVENING NET", "19:00"))
    assert [o.window.name for o in p.on(at("2026-12-07 19:05", EST))] == ["EVENING NET", "ALL DAY WATCH"]
    assert p.current(at("2026-12-07 19:05", EST)).window is late
    assert p.current(at("2026-12-07 12:00", EST)).window.name == "ALL DAY WATCH"


def test_the_step_by_the_clock(tmp_path):
    p = plan_in(tmp_path)
    w = p.add(net(step_min=10))
    o = p.next(at("2026-12-07 07:00", EST))
    t0 = o.start
    assert o.step(t0) == "primary" and o.step(t0 + 599) == "primary"
    assert o.step(t0 + 600) == "alternate" and o.step(t0 + 1200) == "contingency"
    assert o.step(t0 + 1800) == "emergency" and o.step(t0 + 3500) == "emergency"       # it stays on the last
    assert o.step_ends(t0 + 5) == t0 + 600 and o.step_ends(t0 + 1900) is None
    # an empty line is passed over
    w.lines["alternate"] = Line()
    assert w.filled() == ["primary", "contingency", "emergency"]
    assert o.step(t0 + 600) == "contingency" and o.step(t0 + 1200) == "emergency"
    # no minutes a step: the first line all the way
    w.step_min = 0
    assert o.step(t0 + 3000) == "primary" and o.step_ends(t0) is None
    # nothing filled in at all
    for s in commplan.STEPS:
        w.lines[s] = Line()
    assert o.step(t0) == ""


def test_reminders_are_given_once(tmp_path):
    p = plan_in(tmp_path)
    p.add(net(step_min=10))
    r = Reminders(p)
    start = at("2026-12-07 07:30", EST)
    assert r.due(start - 301, 5) == []                                     # more than five minutes to go
    soon = r.due(start - 299, 5)
    assert [x.kind for x in soon] == ["soon"] and soon[0].step == "primary"
    assert soon[0].text == ("COMM PLAN: MORNING NET starts in 5 minutes (07:30 LOCAL). PRIMARY: 7.230 MHz LSB, "
                            "the usual net.")
    assert r.due(start - 298, 5) == [] and r.due(start - 10, 5) == []      # said once
    began = r.due(start + 0.4, 5)
    assert [x.kind for x in began] == ["start"] and began[0].text.startswith("COMM PLAN: MORNING NET starts now.")
    assert r.due(start + 1.4, 5) == [] and r.due(start + 500, 5) == []
    move = r.due(start + 601, 5)
    assert [(x.kind, x.step) for x in move] == [("step", "alternate")]
    assert move[0].text == ("COMM PLAN: MORNING NET: the 10 minutes for PRIMARY are up. If you are not through, go "
                            "to ALTERNATE: 3.985 MHz LSB.")
    assert r.due(start + 602, 5) == []
    assert [(x.kind, x.step) for x in r.due(start + 1200, 5)] == [("step", "contingency")]
    assert [(x.kind, x.step) for x in r.due(start + 1805, 5)] == [("step", "emergency")]
    assert r.due(start + 2400, 5) == []                                    # on the last step: nothing more to suggest
    # the next day it is all said again
    assert [x.kind for x in r.due(start + 86400 - 60, 5)] == ["soon"]
    assert "starts in 1 minute " in r.due(start + 2 * 86400 - 30, 5)[0].text


def test_reminders_not_given_late_and_no_warning_when_switched_off(tmp_path):
    p = plan_in(tmp_path)
    p.add(net(step_min=10))
    start = at("2026-12-07 07:30", EST)
    late = Reminders(p)
    assert late.due(start + 200, 5) == []                                  # the program was started mid-window
    assert late.due(start + 600 + 100, 5) == []                            # and a step's moment was missed too
    assert [x.kind for x in late.due(start + 1200, 5)] == ["step"]         # the next one is given on time
    off = Reminders(p)
    assert off.due(start - 60, 0) == []                                    # 0 minutes of warning: none
    assert [x.kind for x in off.due(start + 1, 0)] == ["start"]            # the start is still reported (for AUTO TUNE)


def test_stored_and_read_back(tmp_path):
    p = plan_in(tmp_path)
    p.add(net("EVENING NET", "19:00", repeat=DAYS, days=[4, 0]))
    w = p.add(net())
    assert [x.name for x in p.windows] == ["MORNING NET", "EVENING NET"]   # by time of day
    q = Plan(p.path, tz=EST)
    assert [x.to_dict() for x in q.windows] == [x.to_dict() for x in p.windows]
    assert q.windows[1].days == [0, 4] and q.windows[0].lines["emergency"].note == "cell phone"
    changed = net("MORNING NET", "08:00")
    q.replace(q.windows[0], changed)
    assert changed.uid == w.uid and Plan(p.path).windows[0].start == 480
    q.remove(changed)
    assert [x.name for x in Plan(p.path).windows] == ["EVENING NET"]
    # a file somebody has damaged: what can be read is kept, the rest is left out
    p.path.write_text('{"clock": "utc", "windows": [{"name": "OK", "start": 60}, 7, {"repeat": "once", '
                      '"date": "never"}, {"start": "x"}]}', encoding="utf-8")
    r = Plan(p.path)
    assert r.clock == UTC and [x.name for x in r.windows] == ["OK"] and r.windows[0].minutes == 60
    p.path.write_text("not json", encoding="utf-8")
    assert Plan(p.path).windows == []


def test_the_plan_as_a_table(tmp_path):
    p = plan_in(tmp_path)
    p.add(net())
    p.add(net("EVENING NET", "19:00", repeat=DAYS, days=[0, 2], step_min=0))
    now = at("2026-12-08 14:03")
    text = p.table(now, "N0ABC")
    lines = text.splitlines()
    assert lines[0] == "COMMUNICATIONS PLAN (PACE)   STATION N0ABC"
    assert "LOCAL time" in lines[1] and "Prepared 2026-12-08 14:03 UTC" in lines[1]
    assert "MORNING NET:  EVERY DAY 07:30 LOCAL, 60 MIN, 10 MIN A STEP" in lines
    assert "EVENING NET:  MON WED 19:00 LOCAL, 60 MIN" in lines
    assert "  P PRIMARY      7.230          LSB      the usual net" in lines
    assert "  C CONTINGENCY  146.520        FM       simplex" in lines
    assert "  E EMERGENCY    -              -        cell phone" in lines
    assert max(len(ln) for ln in lines) <= 84                              # it has to fit a small screen
    out = p.export(tmp_path / "out" / "plan.txt", now, "N0ABC")
    assert out.read_text(encoding="utf-8") == text
    assert "No windows in the plan yet." in Plan(tmp_path / "none.json").table(now)
