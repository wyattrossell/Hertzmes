"""LoTW confirmations and the LoTW user list, against the stand-in in lotw_server.py (written from
ARRL's developer pages; never yet run against lotw.arrl.org with a real account)."""

import calendar

import pytest

from hertzmes import dxcc, lotw, tracker
from hertzmes.logbook import Logbook, Qso

from .lotw_server import FakeLotw

T0 = calendar.timegm((2026, 11, 20, 14, 30, 0))


@pytest.fixture
def server():
    s = FakeLotw()
    yield s
    s.close()


def filled(tmp_path):
    log = Logbook(tmp_path / "log.db")
    ids = {
        "k1abc20": log.save(Qso("K1ABC", 14_074_000, "FT8", "-07", "-09", "FN42", ts=T0)),
        "k1abc40": log.save(Qso("K1ABC", 7_074_000, "FT8", "-01", "-03", "FN42", ts=T0 + 3600)),
        "ja": log.save(Qso("JA1XYZ", 21_074_000, "FT8", "-18", "-20", "", ts=T0 + 7200)),
        "ssb": log.save(Qso("W1AW", 14_250_000, "SSB", "59", "59", "", ts=T0 + 9000)),
        "cw": log.save(Qso("W1AW", 14_030_000, "CW", "599", "599", "", ts=T0 + 9300)),
        "g4": log.save(Qso("G4AAA", 7_078_000, "JS8", "", "", "IO91", "Ann", ts=T0 + 10000,
                           extra={"state": "", "country": "England", "cqz": "14"})),
    }
    return log, ids


# ---- reading what LoTW sends --------------------------------------------------------------------------
def test_adif_is_read_and_a_web_page_is_not():
    header, records = lotw.parse_adif("Some report\n<PROGRAMID:4>LoTW\n<APP_LoTW_NUMREC:1>1\n<eoh>\n"
                                      "<CALL:5>K1ABC<BAND:3>20M <mode:3>FT8\n<QSO_DATE:8:D>20261120<eor>\n<APP_LoTW_EOF>")
    assert header == {"PROGRAMID": "LoTW", "APP_LOTW_NUMREC": "1"}
    assert records == [{"CALL": "K1ABC", "BAND": "20M", "MODE": "FT8", "QSO_DATE": "20261120"}]
    assert lotw.parse_adif("<eoh>") == ({}, [])
    for page in ("<HTML><BODY>Username/password incorrect</BODY></HTML>", "", "plain text"):
        with pytest.raises(ValueError):
            lotw.parse_adif(page)
    with pytest.raises(lotw.LotwError, match="Username/password incorrect"):
        lotw.report_from("<HTML><BODY><H3>Username/password incorrect</H3></BODY></HTML>")
    assert [lotw.mode_group(m) for m in ("CW", "SSB", "usb", "FM", "FT8", "JS8", "RTTY", "")] == \
        ["CW", "PHONE", "PHONE", "PHONE", "DATA", "DATA", "DATA", "DATA"]


def test_the_query_is_as_arrl_documents_it(server):
    url = lotw.report_url("n0abc", "web pass&", "2026-11-20 14:00:00")
    assert url.startswith("https://lotw.arrl.org/lotwuser/lotwreport.adi?login=n0abc&password=web+pass%26&")
    assert "qso_query=1" in url and "qso_qsl=yes" in url and "qso_qsldetail=yes" in url
    assert "qso_qslsince=2026-11-20+14%3A00%3A00" in url
    assert "qso_qslsince=1900-01-01" in lotw.report_url("n0abc", "x")       # the first time: everything
    server.confirm("K1ABC", "20M", "FT8", T0, "2026-11-21 08:00:00", DXCC="291", COUNTRY="UNITED STATES OF AMERICA",
                   STATE="MA", CNTY="MA,SUFFOLK", CQZ="05", ITUZ="08", GRIDSQUARE="FN42hi")
    rep = lotw.fetch_confirmations("N0ABC", "webpass", "", server.report_url)
    assert rep.last_qsl == "2026-11-21 08:00:00"
    (c,) = rep.confirmations
    assert (c.call, c.band, c.ts, c.mode, c.group, c.qsl_date, c.grid) == \
        ("K1ABC", "20M", T0, "FT8", "DATA", "2026-11-21", "FN42hi")
    assert c.details == {"dxcc": "291", "country": "UNITED STATES OF AMERICA", "state": "MA", "cnty": "MA,SUFFOLK",
                         "cqz": "5", "ituz": "8"}
    assert server.queries[0]["qso_qslsince"] == "1900-01-01" and server.queries[0]["qso_qsldetail"] == "yes"


def test_trouble_is_said_plainly_and_never_shows_the_password(server):
    with pytest.raises(lotw.LotwError, match="did not accept the query.*Username/password incorrect"):
        lotw.fetch_confirmations("N0ABC", "nope", "", server.report_url)
    with pytest.raises(lotw.LotwError, match="not filled in"):
        lotw.fetch_confirmations("", "", "", server.report_url)
    server.down = True
    with pytest.raises(lotw.LotwError, match="503"):
        lotw.fetch_confirmations("N0ABC", "webpass", "", server.report_url)
    server.close()
    with pytest.raises(lotw.LotwError) as e:
        lotw.fetch_confirmations("N0ABC", "s3cr3t-pw", "", server.report_url, timeout=3)
    assert "could not be reached" in str(e.value) and "s3cr3t-pw" not in str(e.value)


# ---- putting confirmations into the log -------------------------------------------------------------------
def test_confirmations_mark_the_right_contacts(server, tmp_path):
    log, ids = filled(tmp_path)
    server.confirm("K1ABC", "20M", "FT8", T0 + 600, "2026-11-21 08:00:00", STATE="MA", CQZ="05", DXCC="291",
                   COUNTRY="UNITED STATES OF AMERICA", GRIDSQUARE="FN42hi")              # their clock was 10 min out
    server.confirm("JA1XYZ", "15M", "FT8", T0 + 7200, "2026-11-21 09:00:00", GRIDSQUARE="PM95", CQZ="25", ITUZ="45")
    server.confirm("W1AW", "20M", "CW", T0 + 9200, "2026-11-21 10:00:00", group="CW", STATE="CT")
    server.confirm("K1ABC", "40M", "FT8", T0 + 3600 + 3000, "2026-11-21 11:00:00")        # 50 minutes out: not ours
    server.confirm("ZL1AAA", "10M", "FT8", T0, "2026-11-21 12:00:00")                     # uploaded from another log
    done = lotw.apply(log, lotw.fetch_confirmations("N0ABC", "webpass", "", server.report_url))
    assert sorted(q.call for q in done.new) == ["JA1XYZ", "K1ABC", "W1AW"] and done.unmatched == 2 and done.already == 0
    marks = log.confirmations()
    assert set(marks) == {ids["k1abc20"], ids["ja"], ids["cw"]}                           # the CW one, not the SSB one
    assert marks[ids["k1abc20"]] == {"lotw": "2026-11-21"}
    # what LoTW knows about the other station fills gaps in the log, and never replaces what is there
    k1, ja, cw = log.get(ids["k1abc20"]), log.get(ids["ja"]), log.get(ids["cw"])
    assert k1.grid == "FN42" and k1.extra == {"state": "MA", "cqz": "5", "dxcc": "291", "country": "UNITED STATES OF AMERICA"}
    assert ja.grid == "PM95" and ja.extra == {"cqz": "25", "ituz": "45"} and cw.extra == {"state": "CT"}
    assert done.filled == 3
    # filling in details is not an edit by the operator: nothing is queued for upload again
    log.set_upload(ids["ja"], "hamqth", True)
    log.set_details(ids["ja"], "PM95", {"cqz": "25", "ituz": "45", "iota": "AS-007"})
    assert log.upload_marks()[ids["ja"]] == {"hamqth": True} and log.get(ids["ja"]).extra["iota"] == "AS-007"
    # asked again: nothing is new, nothing is filled twice
    again = lotw.apply(log, lotw.fetch_confirmations("N0ABC", "webpass", "", server.report_url))
    assert again.new == [] and again.already == 3 and again.filled == 0 and again.unmatched == 2
    # the next query asks only for what came after the last one
    since = lotw.fetch_confirmations("N0ABC", "webpass", "2026-11-21 12:00:00", server.report_url)
    assert [c.call for c in since.confirmations] == ["ZL1AAA"] and since.last_qsl == "2026-11-21 12:00:00"
    assert lotw.fetch_confirmations("N0ABC", "webpass", "2026-11-22", server.report_url).confirmations == []
    # deleting a contact takes its confirmation with it; the log file keeps the rest
    log.delete(ids["cw"])
    assert set(Logbook(tmp_path / "log.db").confirmations()) == {ids["k1abc20"], ids["ja"]}


def test_confirmed_award_counts_and_states(tmp_path):
    log, ids = filled(tmp_path)
    log.set_details(ids["k1abc20"], "FN42", {"state": "MA", "cqz": "5"})
    log.set_details(ids["ssb"], "FN31", {"state": "CT"})
    log.set_details(ids["ja"], "PM95", {"state": "13"})         # a Japanese prefecture is not a US state
    log.set_confirmed(ids["k1abc20"], "lotw", "2026-11-21")
    log.set_confirmed(ids["ja"], "lotw", "2026-11-21")
    countries = dxcc.load()
    worked, confirmed = tracker.Worked(countries), tracker.Worked(countries)
    entries, marks = log.entries(), log.confirmations()
    worked.load(entries)
    confirmed.load([q for q in entries if marks.get(q.id)])
    rows = lambda w: {title: total for title, total, _ in w.table()}
    assert rows(worked)["US STATES /50"] == 2 and worked.all.states == {"MA", "CT"}
    assert rows(worked)["DXCC ENTITIES"] == 3 and rows(confirmed)["DXCC ENTITIES"] == 2
    assert rows(confirmed)["US STATES /50"] == 1 and rows(confirmed)["GRID SQUARES"] == 2 and confirmed.contacts == 2
    # a zone that a callbook or LoTW gave for the station itself is used instead of the country's one zone
    log.set_details(ids["ssb"], "FN31", {"state": "CT", "cqz": "4", "ituz": "7", "cont": "NA"})
    worked.load(log.entries())
    assert {4, 5} <= worked.all.cq and 7 in worked.all.itu


# ---- who uses LoTW ---------------------------------------------------------------------------------------------
def test_user_list(server, tmp_path):
    users = lotw.Users(tmp_path / "lotw_users.csv")
    assert users.load() == 0 and users.stale() and users.text("K1ABC") == "" and users.last_upload("K1ABC") == ""
    server.users = ("1A0C,2016-04-23,20:15:52\nK1ABC,2026-11-21,03:10:00\nJA1XYZ,2026-10-02,11:00:00\n"
                    "G4AAA,2026-03-15,09:00:00\nW9XYZ,2019-05-02,23:59:59\nVE3/K9ZZZ,2026-11-19,00:00:01\n")
    assert users.fetch(server.users_url) == 6 and not users.stale() and users.age_s() < 60
    now = calendar.timegm((2026, 11, 22, 5, 0, 0))
    assert users.text("k1abc", now) == "LoTW user, uploaded in the last day"
    assert users.text("JA1XYZ", now) == "LoTW user, uploaded 51 days ago"
    assert users.text("G4AAA", now) == "LoTW user, uploaded 8 months ago"
    assert users.text("W9XYZ", now) == "LoTW user, but no upload since 2019"
    assert users.text("ZL1AAA", now) == "not a LoTW user"
    assert users.text("K1ABC/P", now) == users.text("K1ABC", now) and users.text("<K1ABC>", now) != "not a LoTW user"
    assert users.last_upload("VE3/K9ZZZ") == "2026-11-19"       # listed under its own portable callsign
    # kept on disk for the next start
    again = lotw.Users(tmp_path / "lotw_users.csv")
    assert again.load() == 6 and again.last_upload("JA1XYZ") == "2026-10-02"
    # something that is not the list is refused and the stored copy stays
    server.users = "<html>Service unavailable</html>"
    with pytest.raises(lotw.LotwError, match="not its user list"):
        users.fetch(server.users_url)
    assert users.last_upload("K1ABC") == "2026-11-21" and lotw.Users(tmp_path / "lotw_users.csv").load() == 6
    server.down = True
    with pytest.raises(lotw.LotwError):
        users.fetch(server.users_url)
    import os
    old = now - 8 * 86400
    os.utime(tmp_path / "lotw_users.csv", (old, old))
    assert users.stale() is (users.age_s() > 7 * 86400)
