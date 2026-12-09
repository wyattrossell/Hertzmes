"""Net control: the roster of a session, and the ICS-309 made from it and from the day's other
traffic. Every test brings its own clock; the mailbox is a stand-in that can only be listed."""

import csv
import io
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from hertzmes import netcontrol
from hertzmes.netcontrol import Book, NetError

EST = timezone(timedelta(hours=-5))


def at(text: str, zone=timezone.utc) -> float:
    fmt = "%Y-%m-%d %H:%M:%S" if text.count(":") == 2 else "%Y-%m-%d %H:%M"
    return datetime.strptime(text, fmt).replace(tzinfo=zone).timestamp()


class Box:
    """A mailbox that can only be listed, as the MSG page's can."""

    def __init__(self, inbox=(), sent=()):
        self.folders = {"inbox": list(inbox), "sent": list(sent)}
        self.asked = []

    def list(self, folder):
        self.asked.append(folder)
        return self.folders[folder]


def mail(when, sender, to, subject, files=()):
    return SimpleNamespace(date=datetime.fromtimestamp(when, timezone.utc) if when else None, sender=sender,
                           to=list(to), subject=subject, attachments=list(files))


def running(tmp_path):
    """A net with members, started at 19:00 UTC on 8 December 2026 by N0ABC."""
    book = Book(tmp_path / "nets.json")
    net = book.add_net("tuesday net", 146_520_000, "FM", "W1AW Hiram\nK1ABC Bob, N0XYZ")
    return book, net, book.start(net, "n0abc", at("2026-12-08 19:00"))


def test_the_quick_line():
    q = netcontrol.parse_quick
    assert q("w1aw") == ("W1AW", "regular", "", "")
    assert q("  K1ABC   mobile ") == ("K1ABC", "mobile", "", "")
    assert q("K1ABC m traffic") == ("K1ABC", "mobile", "routine", "")
    assert q("n0xyz short time") == ("N0XYZ", "short", "", "")
    assert q("N0XYZ ST T PRIORITY") == ("N0XYZ", "short", "priority", "")
    assert q("W1AW traffic emergency flooding on Main St") == ("W1AW", "regular", "emergency", "flooding on Main St")
    assert q("W1AW priority") == ("W1AW", "regular", "priority", "")
    assert q("W1AW has a question, m") == ("W1AW", "regular", "", "has a question, m")     # a remark is left alone
    assert q("") == ("", "regular", "", "")
    assert netcontrol.looks_like_call("k1abc/m") and netcontrol.looks_like_call("SHELTER2")
    assert not netcontrol.looks_like_call("BOB") and not netcontrol.looks_like_call("12") \
        and not netcontrol.looks_like_call("W1AW!")


def test_nets_and_their_usual_members(tmp_path):
    book = Book(tmp_path / "nets.json")
    net = book.add_net("tuesday net", 146_520_000, "FM", "w1aw Hiram\nK1ABC Bob, N0XYZ\nW1AW/P again")
    assert net.name == "TUESDAY NET" and [(m.call, m.name) for m in net.members] == \
        [("W1AW", "Hiram"), ("K1ABC", "Bob"), ("N0XYZ", "")]                # W1AW/P is W1AW: listed once
    assert net.member_name("k1abc/m") == "Bob" and net.member_name("N9ZZZ") == ""
    assert net.members_text() == "W1AW Hiram\nK1ABC Bob\nN0XYZ"
    with pytest.raises(NetError, match="already a net"):
        book.add_net("Tuesday  Net")
    with pytest.raises(NetError, match="a name"):
        book.add_net("  ")
    book.change_net(net, "tuesday night net", 147_000_000, "FM", "W1AW Hiram")
    again = Book(book.path)
    assert [(n.name, n.freq, n.uid) for n in again.nets] == [("TUESDAY NIGHT NET", 147_000_000, net.uid)]
    assert [m.call for m in again.nets[0].members] == ["W1AW"]
    s = again.start(again.nets[0], "N0ABC", 1000.0)
    with pytest.raises(NetError, match="END NET first"):
        again.remove_net(again.nets[0])
    again.end(s, 2000.0)
    again.remove_net(again.nets[0])
    assert Book(book.path).nets == [] and len(Book(book.path).sessions) == 1     # the record of it stays


def test_a_session_and_its_roster(tmp_path):
    book, net, s = running(tmp_path)
    assert s.running and s.control == "N0ABC" and s.name == "TUESDAY NET" and s.where() == "146.5200 MHz FM"
    assert book.active() is s
    with pytest.raises(NetError, match="still running"):
        book.start(net, "N0ABC", at("2026-12-08 19:01"))
    with pytest.raises(NetError, match="callsign"):
        Book(tmp_path / "other.json").start(net, " ", 0.0)

    c, what = book.check_in(s, "w1aw", at("2026-12-08 19:02"), name="Hiram")
    assert what == "new" and (c.call, c.name, c.kind, c.traffic, c.out) == ("W1AW", "Hiram", "regular", "", 0.0)
    c2, what = book.check_in(s, "K1ABC", at("2026-12-08 19:03"), kind="mobile", traffic="priority", remarks="I-75")
    assert what == "new" and c2.words() == "mobile, with PRIORITY traffic"
    book.check_in(s, "N0XYZ", at("2026-12-08 19:04"), kind="short")
    assert s.counts() == {"in": 3, "here": 3, "traffic": 1}
    # the same station again (as W1AW/P): not a second entry; what is new is added to the first
    same, what = book.check_in(s, "W1AW/P", at("2026-12-08 19:05"), traffic="routine", remarks="one for K1ABC")
    assert what == "again" and same is c and c.traffic == "routine" and c.remarks == "one for K1ABC"
    assert len(s.checkins) == 3 and s.counts()["traffic"] == 2
    with pytest.raises(NetError, match="does not look like a callsign"):
        book.check_in(s, "BOB", at("2026-12-08 19:05"))

    out = book.check_out(s, "n0xyz", at("2026-12-08 19:20"))
    assert out.out == at("2026-12-08 19:20") and s.counts() == {"in": 3, "here": 2, "traffic": 2}
    with pytest.raises(NetError, match="has not checked in"):
        book.check_out(s, "N9ZZZ", at("2026-12-08 19:21"))
    back, what = book.check_in(s, "N0XYZ", at("2026-12-08 19:40"))
    assert what == "back" and back.out == 0.0 and back.kind == "short" and s.counts()["here"] == 3
    assert [(ln.frm, ln.text) for ln in s.lines] == [("N0XYZ", "Checked out"), ("N0XYZ", "Checked back in")]

    ln = book.log(s, at("2026-12-08 19:30"), "k1abc", "w1aw", "  Passed one  PRIORITY message ")
    assert (ln.frm, ln.to, ln.text) == ("K1ABC", "W1AW", "Passed one PRIORITY message")
    assert book.log(s, at("2026-12-08 19:31"), "", "", "Announcement read").frm == "N0ABC"     # net control's own
    with pytest.raises(NetError, match="a few words"):
        book.log(s, at("2026-12-08 19:32"), "A", "B", "   ")

    book.check_in(s, "N9NEW", at("2026-12-08 19:45"), name="Ann")
    assert book.learn_members(net, s) == 1 and [m.call for m in net.members][-1] == "N9NEW"
    book.remove_checkin(s, "N9NEW")
    assert s.find("N9NEW") is None

    book.end(s, at("2026-12-08 20:05"))
    assert not s.running and book.active() is None and book.last_session(net) is s
    with pytest.raises(NetError, match="has ended"):
        book.check_in(s, "W4AAA", at("2026-12-08 20:06"))

    # all of it is read back from the file
    again = Book(book.path)
    t = again.sessions[0]
    assert (t.uid, t.started, t.ended, t.freq, t.mode) == (s.uid, s.started, s.ended, 146_520_000, "FM")
    assert [(x.call, x.kind, x.traffic, x.remarks, x.out) for x in t.checkins] == \
        [(x.call, x.kind, x.traffic, x.remarks, x.out) for x in s.checkins]
    assert [(x.when, x.frm, x.to, x.text) for x in t.lines] == [(x.when, x.frm, x.to, x.text) for x in s.lines]
    assert again.sessions_between(at("2026-12-08 00:00"), at("2026-12-09 00:00")) == [t]
    assert again.sessions_between(at("2026-12-09 00:00"), at("2026-12-10 00:00")) == []
    book.path.write_text("{broken", encoding="utf-8")
    assert Book(book.path).nets == [] and Book(book.path).sessions == []


def filled(tmp_path):
    book, net, s = running(tmp_path)
    book.check_in(s, "W1AW", at("2026-12-08 19:02"), name="Hiram")
    book.check_in(s, "K1ABC", at("2026-12-08 19:03"), name="Bob", kind="mobile", traffic="priority",
                  remarks="northbound on I-75")
    book.log(s, at("2026-12-08 19:10"), "K1ABC", "W1AW", "Passed one PRIORITY message <for> the \"EOC\"")
    book.check_out(s, "W1AW", at("2026-12-08 19:30"))
    book.end(s, at("2026-12-08 20:05"))
    return book, net, s


def test_ics_309_rows_in_time_order_from_mixed_sources(tmp_path):
    book, net, s = filled(tmp_path)
    box = Box(inbox=[mail(at("2026-12-08 19:05"), "W4XYZ", ["N0ABC"], "Shelter status", ["a.txt"]),
                     mail(at("2026-12-07 19:05"), "W4XYZ", ["N0ABC"], "yesterday's"),
                     mail(0, "W4XYZ", ["N0ABC"], "no date at all")],
              sent=[mail(at("2026-12-08 19:50"), "N0ABC", ["W4XYZ", "SMTP:eoc@example.org"], "Re: Shelter status")])
    aprs = [{"when": at("2026-12-08 19:15"), "dir": "in", "call": "K1ABC-9", "text": "At the bridge", "via": "radio"},
            {"when": at("2026-12-08 19:16"), "dir": "out", "call": "K1ABC-9", "text": "Copy", "via": "radio"},
            {"when": at("2026-12-08 19:17"), "dir": "in", "call": "W9AAA", "text": "hello", "via": "internet"},
            {"when": at("2026-12-08 23:00"), "dir": "in", "call": "W9AAA", "text": "after the net", "via": "radio"},
            {"text": "broken entry"}]
    other = netcontrol.mail_rows(box, s.started, s.ended) \
        + netcontrol.mail_rows(Box(), s.started, s.ended, "Direct") \
        + netcontrol.aprs_rows(aprs, "N0ABC", s.started, s.ended)
    assert box.asked == ["inbox", "sent"]                                  # the mailbox was only listed
    form = netcontrol.ics309([s], other, s.started, s.ended, at("2026-12-08 20:06"), "n0abc", "Pat  Operator",
                             incident="winter storm")
    assert [r.when for r in form.rows] == sorted(r.when for r in form.rows)
    assert [(datetime.fromtimestamp(r.when, timezone.utc).strftime("%H%M"), r.frm, r.to, r.text, r.source)
            for r in form.rows] == [
        ("1900", "N0ABC", "NET", "TUESDAY NET opened on 146.5200 MHz FM. Net control: N0ABC.", "net"),
        ("1902", "W1AW", "N0ABC", "Checked in (Hiram)", "net"),
        ("1903", "K1ABC", "N0ABC", "Checked in (Bob), mobile, with PRIORITY traffic. northbound on I-75", "net"),
        ("1905", "W4XYZ", "N0ABC", "Winlink mail received: Shelter status [1 file]", "mail"),
        ("1910", "K1ABC", "W1AW", "Passed one PRIORITY message <for> the \"EOC\"", "net"),
        ("1915", "K1ABC-9", "N0ABC", "APRS message: At the bridge", "aprs"),
        ("1916", "N0ABC", "K1ABC-9", "APRS message: Copy", "aprs"),
        ("1917", "W9AAA", "N0ABC", "APRS message (by the internet feed): hello", "aprs"),
        ("1930", "W1AW", "N0ABC", "Checked out", "net"),
        ("1950", "N0ABC", "W4XYZ, SMTP:eoc@example.org", "Winlink mail sent: Re: Shelter status", "mail"),
        ("2005", "N0ABC", "NET", "TUESDAY NET closed. 2 checked in, 1 with traffic.", "net")]
    assert (form.incident, form.net, form.operator) == ("winter storm", "TUESDAY NET", "Pat Operator, N0ABC")
    assert form.period() == "2026-12-08 19:00 to 2026-12-08 20:05 UTC"
    # a mailbox that cannot be read adds nothing and stops nothing
    assert netcontrol.mail_rows(SimpleNamespace(list=lambda folder: 1 / 0), 0, 1e12) == []


def test_ics_309_as_text_csv_and_html(tmp_path):
    book, net, s = filled(tmp_path)
    form = netcontrol.ics309([s], [], s.started, s.ended, at("2026-12-08 20:06"), "N0ABC", "Pat Operator")
    text = form.text()
    lines = text.splitlines()
    assert lines[0] == "ICS 309   COMMUNICATIONS LOG"
    assert "1. Incident name:       TUESDAY NET" in lines                  # no incident named: the net's name
    assert "2. Operational period:  2026-12-08 19:00 to 2026-12-08 20:05 UTC" in lines
    assert "4. Radio operator:      Pat Operator, N0ABC" in lines
    assert "TIME  FROM        TO          MESSAGE" in lines
    assert "1902  W1AW        N0ABC       Checked in (Hiram)" in lines
    i = lines.index("1903  K1ABC       N0ABC       Checked in (Bob), mobile, with PRIORITY traffic.")
    assert lines[i + 1] == " " * 30 + "northbound on I-75"                 # a long message is folded under itself
    assert "7. Date and time prepared: 2026-12-08 20:06 UTC" in lines and lines[-1] == "8. Page 1 of 1"
    assert max(len(ln) for ln in lines) <= 84
    assert not any("---- 2026" in ln for ln in lines)                      # one day: no date lines between the rows

    rows = list(csv.reader(io.StringIO(form.csv())))
    assert rows[0] == ["date", "time (UTC)", "from", "to", "message", "source"]
    assert rows[1] == ["2026-12-08", "19:00", "N0ABC", "NET",
                       "TUESDAY NET opened on 146.5200 MHz FM. Net control: N0ABC.", "net"]
    assert rows[4] == ["2026-12-08", "19:10", "K1ABC", "W1AW", "Passed one PRIORITY message <for> the \"EOC\"", "net"]
    assert len(rows) == 1 + len(form.rows) and form.csv().endswith("\r\n")

    page = form.html()
    assert page.startswith("<!DOCTYPE html>") and "COMMUNICATIONS LOG" in page and "ICS 309" in page
    for box in ("1. Incident Name", "2. Operational Period", "3. Radio Net Name", "4. Radio Operator",
                "5. COMMUNICATIONS LOG", "6. Prepared By", "7. Date &amp; Time Prepared", "Page 1 of 1"):
        assert box in page, box
    assert "<td>1902</td><td>W1AW</td><td>N0ABC</td><td>Checked in (Hiram)</td>" in page
    assert "Passed one PRIORITY message &lt;for&gt; the &quot;EOC&quot;" in page and "<for>" not in page
    assert page.split("<tbody>")[1].split("</tbody>")[0].count("<tr><td>") == len(form.rows)

    made = form.write(tmp_path / "out")
    assert sorted(made) == ["csv", "html", "txt"]
    assert made["txt"].name == "ICS-309-TUESDAY-NET-20261208-200600.txt"
    assert made["txt"].read_text(encoding="utf-8") == text and made["html"].read_text(encoding="utf-8") == page
    assert made["csv"].read_bytes() == form.csv().encode("utf-8")          # line ends as written, not doubled


def test_ics_309_for_a_day_and_in_local_time(tmp_path):
    book, net, s = filled(tmp_path)
    late = book.start(net, "N0ABC", at("2026-12-08 23:50"))                # a second session, over midnight UTC
    book.check_in(late, "W1AW", at("2026-12-08 23:55"))
    book.check_in(late, "K1ABC", at("2026-12-09 00:10"))
    now = at("2026-12-09 00:20")
    start, end = netcontrol.day_bounds(at("2026-12-08 12:00"))
    assert (start, end) == (at("2026-12-08 00:00"), at("2026-12-09 00:00"))
    day = netcontrol.ics309(book.sessions_between(start, end), [], start, end, now, "N0ABC")
    assert [r.text for r in day.rows][-2:] == ["TUESDAY NET opened on 146.5200 MHz FM. Net control: N0ABC.",
                                               "Checked in"]              # 00:10 belongs to the next day
    assert day.net == "TUESDAY NET" and not day.days()
    # the running session by itself, up to now: two calendar days, so the dates are shown
    live = netcontrol.ics309([late], [], late.started, now, now, "N0ABC")
    assert live.days() and "      ---- 2026-12-09 ----" in live.text().splitlines()
    assert '<tr class="day"><td colspan="4">2026-12-09</td></tr>' in live.html()
    # the same log on a clock five hours behind: one evening, local times
    local = netcontrol.ics309([late], [], late.started, now, now, "N0ABC", zone=EST)
    assert not local.days() and local.period() == "2026-12-08 18:50 to 2026-12-08 19:20 local time"
    assert "1855  W1AW        N0ABC       Checked in" in local.text().splitlines()
    assert netcontrol.day_bounds(at("2026-12-09 02:00"), EST) == (at("2026-12-08 05:00"), at("2026-12-09 05:00"))
    # a day with no net at all is still a log: the station's own
    empty = netcontrol.ics309([], [], 0.0, 86400.0, 86400.0, "N0ABC")
    assert empty.net == "STATION N0ABC" and "(nothing was logged in this period)" in empty.text()
    assert "Nothing was logged in this period." in empty.html() and empty.file_stem().startswith("ICS-309-STATION-N0ABC-")
