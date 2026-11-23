"""HamQTH.com: login, callbook lookups and the log, against the stand-in in hamqth_server.py
(written from the API v2 guide the operator supplied; never yet run against hamqth.com itself)."""

import calendar
import json

import pytest

from hertzmes import hamqth, logsync
from hertzmes.logbook import Logbook, Qso, adif_record

from .hamqth_server import OK2CQR, FakeHamQth

TS = calendar.timegm((2026, 11, 22, 3, 41, 27))


@pytest.fixture
def server():
    s = FakeHamQth()
    yield s
    s.close()


def client(server, password="secret"):
    return hamqth.Client("n0abc", password, server.url)


# ---- the callbook ---------------------------------------------------------------------------------
def test_the_guides_own_example_is_read():
    st = hamqth.station_from(OK2CQR)
    assert (st.callsign, st.nick, st.name, st.qth, st.country) == ("OK2CQR", "Petr", "Petr Hlozek", "Neratovice", "Czech Republic")
    assert (st.continent, st.cq, st.itu, st.dxcc, st.grid) == ("EU", 15, 28, 503, "JO70GG")
    assert (st.bureau, st.direct, st.lotw, st.eqsl, st.qsl_via) == (True, True, True, True, "")
    assert st.licensed == 1998 and st.web == "http://www.ok2cqr.com" and st.profile.endswith("/ok2cqr")
    assert st.address == ["Petr Hlozek", "17. listopadu 1065", "27711 Neratovice", "Czech Republic"]
    assert st.first_name == "Petr" and st.summary() == "Petr, Neratovice, Czech Republic. QSL: LoTW, eQSL, bureau, direct"
    assert st.extra() == {"qth": "Neratovice", "country": "Czech Republic", "dxcc": "503", "cqz": "15", "ituz": "28",
                          "cont": "EU"}
    # a station that hides nearly everything: nulls everywhere, nothing breaks
    bare = hamqth.station_from({"callsign": "x1y", "name": None, "location": None, "address": None, "region": None,
                                "qsl": None, "links": None})
    assert bare.callsign == "X1Y" and bare.summary() == "" and bare.extra() == {} and bare.address == []
    assert bare.qsl_text() == "" and bare.first_name == ""


def test_lookup_logs_in_once_and_keeps_the_token(server):
    c = client(server)
    st = c.lookup("ok2cqr")
    assert st.callsign == "OK2CQR" and st.grid == "JO70GG"
    us = c.lookup("K1ABC")
    assert (us.state, us.county, us.iota, us.qsl_via, us.name, us.first_name) == ("MA", "Suffolk", "NA-046", "W1XYZ", "", "Bob")
    assert us.qsl_text() == "LoTW, via W1XYZ" and us.extra()["state"] == "MA"
    assert c.lookup("OK2CQR/P").callsign == "OK2CQR"            # a portable callsign finds the home entry
    assert c.lookup("ZZ9ZZZ") is None and c.lookup("") is None  # no entry is an answer, not an error
    assert c.logins == 1 and len(server.paths("POST")) == 1     # one login for all of that
    # what went over the wire: the password only in the body of the login, the token in a header
    login = server.requests[0]
    assert login[:2] == ("POST", "/api/v2/login") and json.loads(login[3]) == {"callsign": "N0ABC", "password": "secret"}
    assert all("secret" not in path for path in server.paths())
    assert all(auth.startswith("Bearer tok") for m, p, auth, _ in server.requests[1:])
    assert "/api/v2/callbook/OK2CQR%2FP?app=Hertzmes" in server.paths("GET")


def test_an_expired_token_is_renewed_once(server):
    c = client(server)
    assert c.lookup("OK2CQR") is not None
    server.expire_tokens()                                      # the hour is up on HamQTH's side
    assert c.lookup("K1ABC").callsign == "K1ABC"
    assert c.logins == 2
    # and on this side: after 59 minutes a new one is asked for before using the old
    now = [0.0]
    c2 = hamqth.Client("N0ABC", "secret", server.url, clock=lambda: now[0])
    c2.lookup("OK2CQR")
    now[0] = 3000.0
    c2.lookup("OK2CQR")
    assert c2.logins == 1
    now[0] = 3541.0
    c2.lookup("OK2CQR")
    assert c2.logins == 2


def test_a_wrong_password_is_tried_once_not_until_the_login_is_locked(server):
    c = client(server, "wrong")
    for _ in range(5):
        with pytest.raises(hamqth.AuthError, match="did not accept"):
            c.lookup("OK2CQR")
    assert c.logins == 1 and server.wrong == 1 and not server.locked      # five lookups, one wrong login sent
    # the same account elsewhere in the program is the same client, so it does not try either
    assert hamqth.client_for("N0ABC", "wrong", server.url) is hamqth.client_for("n0abc", "wrong", server.url + "/")
    # corrected details are a new client and work at once
    assert hamqth.client_for("N0ABC", "secret", server.url).lookup("OK2CQR") is not None


def test_a_locked_login_is_left_alone_for_as_long_as_hamqth_says(server):
    server.locked = True
    now = [0.0]
    c = hamqth.Client("N0ABC", "secret", server.url, clock=lambda: now[0])
    with pytest.raises(hamqth.AuthError, match="locked this login for 2 min"):
        c.lookup("OK2CQR")
    now[0] = 100.0
    with pytest.raises(hamqth.AuthError):
        c.lookup("OK2CQR")
    assert c.logins == 1                                        # nothing sent while locked
    server.locked = False
    now[0] = 121.0                                              # Retry-After was 120 seconds
    assert c.lookup("OK2CQR") is not None and c.logins == 2


def test_trouble_is_reported_not_raised_as_something_else(server):
    c = client(server)
    server.down = True
    with pytest.raises(hamqth.HamQthError, match="login failed"):
        c.lookup("OK2CQR")
    server.close()
    with pytest.raises(hamqth.HamQthError, match="could not be reached"):
        hamqth.Client("N0ABC", "secret", server.url).lookup("OK2CQR")
    with pytest.raises(hamqth.AuthError, match="not filled in"):
        hamqth.Client("", "", "http://127.0.0.1:9").lookup("OK2CQR")


# ---- the log ---------------------------------------------------------------------------------------
def test_a_contact_as_hamqth_wants_it():
    q = Qso("OK2CQR", 14_074_500, "FT4", "-07", "-11", "JO70GG", "Petr", "nice signal", TS, None,
            {"qth": "Neratovice", "country": "Czech Republic", "dxcc": "503", "cqz": "15", "ituz": "28", "cont": "EU"})
    f = hamqth.qso_fields(q, "fn31pr")
    assert f == {"call": "OK2CQR", "qso_date": "20261122", "time_on": "0341", "band": "20M", "mode": "MFSK",
                 "submode": "FT4", "freq": "14.074500", "rst_sent": "-07", "rst_rcvd": "-11", "name": "Petr",
                 "gridsquare": "JO70GG", "my_gridsquare": "FN31PR", "qth": "Neratovice", "dxcc": "503", "cqz": "15",
                 "ituz": "28", "cont": "EU"}
    assert hamqth.qso_key(q) == {"call": "OK2CQR", "qso_date": "20261122", "time_on": "0341", "band": "20M", "mode": "MFSK"}
    plain = hamqth.qso_fields(Qso("K1ABC", 7_200_000, "SSB", "59", "59", ts=TS))
    assert plain == {"call": "K1ABC", "qso_date": "20261122", "time_on": "0341", "band": "40M", "mode": "SSB",
                     "freq": "7.200000", "rst_sent": "59", "rst_rcvd": "59"}


def cfg(server, password="secret"):
    return {"callsign": "N0ABC", "password": password, "url": server.url}


def test_saved_contacts_go_to_the_log_on_hamqth(server):
    q1 = Qso("OK2CQR", 14_074_500, "FT8", "-07", "-11", "JO70", "Petr", ts=TS, id=1)
    q2 = Qso("K1ABC", 7_074_000, "FT8", "-01", "-03", "FN42", ts=TS + 60, id=2)
    got = logsync.upload("hamqth", cfg(server), [q1, q2], "N0ABC", "FN31pr")
    assert [(r.ok, r.detail) for r in got] == [(True, "added to the HamQTH log")] * 2
    assert len(server.log) == 2 and len([p for p in server.paths("POST") if p.endswith("/login")]) == 1
    stored = server.log[("OK2CQR", "20261122", "0341", "20M", "FT8")]
    assert stored["gridsquare"] == "JO70" and stored["my_gridsquare"] == "FN31PR" and stored["name"] == "Petr"
    # sent again (after a crash, say): HamQTH says it has it, which counts as done
    again = logsync.upload("hamqth", cfg(server), [q1], "N0ABC")
    assert (again[0].ok, again[0].detail) == (True, "already in the HamQTH log") and len(server.log) == 2
    # one HamQTH will not take: reported for that contact, the next still goes
    bad = Qso("X!", 14_074_000, "FT8", ts=TS, id=3)
    q4 = Qso("G4AAA", 14_074_000, "FT8", ts=TS + 120, id=4)
    got = logsync.upload("hamqth", cfg(server), [bad, q4], "N0ABC")
    assert got[0].ok is False and "did not accept the contact: Invalid callsign X!" in got[0].detail and not got[0].stop
    assert got[1].ok is True and len(server.log) == 3
    assert logsync.test("hamqth", cfg(server)).ok
    assert logsync.SERVICES["hamqth"].short == "HQ" and "Data provided by HamQTH.com" in logsync.SERVICES["hamqth"].help


def test_a_refused_login_stops_the_upload_at_once(server):
    qs = [Qso("OK2CQR", 14_074_500, "FT8", ts=TS + i * 60, id=i) for i in range(4)]
    got = logsync.upload("hamqth", cfg(server, "nope"), qs, "N0ABC")
    assert got[0].ok is False and got[0].stop and "did not accept" in got[0].detail and got[1:] == [None, None, None]
    assert server.wrong == 1 and server.log == {}               # one wrong login, not four
    r = logsync.test("hamqth", cfg(server, "nope"))
    assert not r.ok and server.wrong == 1                       # the TEST button does not send it again either
    assert not logsync.test("hamqth", {"callsign": "N0ABC", "password": ""}).ok
    server.down = True
    got = logsync.upload("hamqth", cfg(server), qs[:2], "N0ABC")
    assert got[0].ok is False and got[0].stop and got[1] is None


def test_a_corrected_contact_replaces_the_one_on_hamqth(server):
    old = Qso("OK2CQR", 14_074_500, "FT8", "-07", "-11", "JO70", ts=TS, id=7)
    assert logsync.upload("hamqth", cfg(server), [old], "N0ABC")[0].ok
    # the operator corrects the band and the report here
    logsync.hamqth_replaces(old)
    new = Qso("OK2CQR", 7_074_500, "FT8", "-09", "-11", "JO70", ts=TS, id=7)
    got = logsync.upload("hamqth", cfg(server), [new], "N0ABC")
    assert (got[0].ok, got[0].detail) == (True, "corrected in the HamQTH log")
    assert list(server.log) == [("OK2CQR", "20261122", "0341", "40M", "FT8")]          # one record, the corrected one
    assert server.log[("OK2CQR", "20261122", "0341", "40M", "FT8")]["rst_sent"] == "-09"
    assert [m for m, p, _, _ in server.requests if p.endswith("/log/qso")] == ["POST", "PUT"]
    # a correction to a contact HamQTH does not have (deleted there, say) is added instead
    ghost = Qso("K1ABC", 14_074_000, "FT8", ts=TS, id=8)
    logsync.hamqth_replaces(ghost)
    got = logsync.upload("hamqth", cfg(server), [Qso("K1ABC", 14_076_000, "FT8", ts=TS + 300, id=8)], "N0ABC")
    assert (got[0].ok, got[0].detail) == (True, "added to the HamQTH log") and len(server.log) == 2


# ---- what the log keeps -----------------------------------------------------------------------------
def test_the_log_keeps_the_callbook_details_and_exports_them(tmp_path):
    log = Logbook(tmp_path / "log.db")
    extra = {"qth": "Neratovice", "country": "Czech Republic", "cqz": "15", "ituz": "28", "cont": "EU", "dxcc": "503",
             "state": "", "nonsense": "dropped"}
    qid = log.save(Qso("ok2cqr", 14_074_500, "FT8", "-07", "-11", "jo70gg", "Petr", "", TS, None, extra))
    back = Logbook(tmp_path / "log.db").get(qid)
    assert back.extra == {"qth": "Neratovice", "country": "Czech Republic", "cqz": "15", "ituz": "28", "cont": "EU",
                          "dxcc": "503"}                        # empty and unknown entries are not kept
    rec = adif_record(back, "N0ABC", "FN31pr")
    for part in ("<QTH:10>Neratovice ", "<COUNTRY:14>Czech Republic ", "<DXCC:3>503 ", "<CQZ:2>15 ", "<ITUZ:2>28 ",
                 "<CONT:2>EU "):
        assert part in rec, part
    assert "STATE" not in rec and rec.endswith("<EOR>")
    # a contact without any is exported exactly as before
    plain = adif_record(Qso("K1ABC", 14_074_000, "FT8", "-01", "-03", "FN42", ts=TS), "N0ABC")
    assert "QTH" not in plain and "COUNTRY" not in plain
    # an edit keeps them; a log written before this column existed still opens
    back.rst_sent = "-05"
    log.save(back)
    assert log.get(qid).extra["qth"] == "Neratovice"
    import sqlite3
    old = tmp_path / "old.db"
    db = sqlite3.connect(old)
    db.execute("CREATE TABLE qso(id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, call TEXT NOT NULL, freq INTEGER NOT NULL,"
               " mode TEXT NOT NULL, rst_sent TEXT, rst_rcvd TEXT, grid TEXT, notes TEXT, name TEXT DEFAULT '')")
    db.execute("INSERT INTO qso(ts, call, freq, mode) VALUES(?,?,?,?)", (TS, "W1AW", 14_074_000, "FT8"))
    db.commit()
    db.close()
    assert [(q.call, q.extra) for q in Logbook(old).entries()] == [("W1AW", {})]
