"""Logbook, secret storage, and online-logbook uploads against local stand-in servers.

The stand-ins reply the way each service's documentation (or, for QRZ and Club
Log, its published parameter names) describes; no real service is contacted.
"""

import json
import sqlite3
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from hertzmes import logsync
from hertzmes.logbook import Logbook, Qso, adif_record
from hertzmes.secretstore import SecretStore

Q1 = Qso("k1abc", 14_074_000, "FT8", "-07", "-12", "fn42", ts=1_700_000_000)
Q2 = Qso("W9XYZ", 7_078_000, "JS8", "+03", "", "EN37", "Pat", "first JS8 contact", ts=1_700_000_600)


# ---- logbook --------------------------------------------------------------------
def test_save_edit_and_upload_marks(tmp_path):
    log = Logbook(tmp_path / "log.db")
    a, b = log.save(Q1), log.save(Q2)
    assert log.get(a).call == "K1ABC" and log.get(a).grid == "FN42" and log.get(b).name == "Pat"
    assert [q.call for q in log.pending("qrz")] == ["K1ABC", "W9XYZ"]
    log.set_upload(a, "qrz", True, "logged")
    log.set_upload(b, "qrz", False, "rejected")
    assert [q.id for q in log.pending("qrz")] == [b]             # failures stay pending
    assert log.upload_marks() == {a: {"qrz": True}, b: {"qrz": False}}
    edited = log.get(a)
    edited.rst_rcvd = "-15"
    assert log.save(edited) == a and log.count() == 2
    assert log.get(a).rst_rcvd == "-15"
    assert a in [q.id for q in log.pending("qrz")]               # corrected QSO goes out again
    log.delete(b)
    assert log.count() == 1 and b not in log.upload_marks()
    with pytest.raises(ValueError):
        log.save(Qso("", 14_074_000, "FT8"))
    with pytest.raises(ValueError):
        log.save(Qso("K1ABC", 0, "FT8"))


def test_opens_log_written_by_earlier_version(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(str(path))
    db.execute("""CREATE TABLE qso(id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, call TEXT NOT NULL,
                  freq INTEGER NOT NULL, mode TEXT NOT NULL, rst_sent TEXT, rst_rcvd TEXT,
                  grid TEXT, notes TEXT)""")
    db.execute("INSERT INTO qso(ts,call,freq,mode,rst_sent,rst_rcvd,grid,notes) "
               "VALUES(1700000000,'W1AW',14074000,'FT8','-10','-12','FN31','old entry')")
    db.commit()
    db.close()
    log = Logbook(path)
    q = log.entries()[0]
    assert (q.call, q.notes, q.name) == ("W1AW", "old entry", "")
    q.name = "Hiram"
    log.save(q)
    assert Logbook(path).entries()[0].name == "Hiram"


def test_adif_records_and_export(tmp_path):
    r = adif_record(Q1.cleaned(), "n0abc", "fn31pr")
    assert r.startswith("<CALL:5>K1ABC ") and r.endswith("<EOR>")
    for part in ("<QSO_DATE:8>20231114", "<TIME_ON:6>221320", "<BAND:3>20M", "<FREQ:9>14.074000",
                 "<MODE:3>FT8", "<RST_SENT:3>-07", "<GRIDSQUARE:4>FN42",
                 "<STATION_CALLSIGN:5>N0ABC", "<MY_GRIDSQUARE:6>FN31PR"):
        assert part in r
    assert "SUBMODE" not in r
    js8 = adif_record(Q2.cleaned())
    assert "<MODE:4>MFSK" in js8 and "<SUBMODE:3>JS8" in js8 and "<NAME:3>Pat" in js8
    assert "<BAND:3>40M" in js8 and "<COMMENT:17>first JS8 contact" in js8
    assert "<SUBMODE:3>FT4" in adif_record(Qso("K1ABC", 14_080_000, "FT4", ts=1))
    log = Logbook(tmp_path / "log.db")
    log.save(Q1)
    log.save(Q2)
    assert log.export_adif(tmp_path / "all.adi", "N0ABC") == 2
    assert log.export_adif(tmp_path / "new.adi", "N0ABC", since=1_700_000_300) == 1
    text = (tmp_path / "new.adi").read_text()
    assert "<EOH>" in text and text.count("<EOR>") == 1 and "W9XYZ" in text


# ---- secrets ----------------------------------------------------------------------------
def test_secret_store(tmp_path):
    s = SecretStore(tmp_path / "secrets.json")
    s.set("log.qrz.key", "ABCD-1234-EFGH-5678")
    raw = (tmp_path / "secrets.json").read_bytes()
    again = SecretStore(tmp_path / "secrets.json")
    assert again.get("log.qrz.key") == "ABCD-1234-EFGH-5678"
    assert again.get("missing") == ""
    if sys.platform == "win32":
        assert b"ABCD-1234" not in raw and b"QUJDRC0xMjM0" not in raw      # neither plain nor base64
    again.set("log.qrz.key", "")
    assert SecretStore(tmp_path / "secrets.json").get("log.qrz.key") == ""


# ---- stand-in services -------------------------------------------------------------------
class FakeWeb:
    """HTTP server that answers with whatever `reply(path, params)` returns."""

    def __init__(self, reply):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n).decode("utf-8")
                parsed = urllib.parse.urlparse(self.path)
                if "json" in (self.headers.get("Content-Type") or ""):
                    params = json.loads(body)
                else:
                    params = {k: v[0] for k, v in urllib.parse.parse_qs(body or parsed.query).items()}
                outer.requests.append((self.command, parsed.path, params, dict(self.headers)))
                status, text = reply(parsed.path, params)
                data = text.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _serve

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def web():
    servers = []

    def make(reply):
        servers.append(FakeWeb(reply))
        return servers[-1]

    yield make
    for s in servers:
        s.close()


QSOS = [Qso("K1ABC", 14_074_000, "FT8", "-07", "-12", "FN42", ts=1_700_000_000, id=1),
        Qso("W9XYZ", 7_078_000, "JS8", "+03", "", "EN37", ts=1_700_000_600, id=2),
        Qso("G4AAA", 7_078_000, "JS8", "+01", "", "IO91", ts=1_700_001_200, id=3)]


def test_qrz(web):
    def reply(path, p):
        assert p["KEY"] == "KEY-1"
        if p["ACTION"] == "STATUS":
            return 200, "RESULT=OK&CALLSIGN=N0ABC&COUNT=12"
        if "K1ABC" in p["ADIF"]:
            return 200, "RESULT=OK&LOGID=130877825&COUNT=1"
        if "W9XYZ" in p["ADIF"]:
            return 200, "RESULT=FAIL&REASON=Unable to add QSO to database: duplicate&EXTENDED="
        return 200, "RESULT=FAIL&REASON=wrong station_callsign for this logbook"

    srv = web(reply)
    cfg = {"key": "KEY-1", "url": srv.url}
    res = logsync.upload("qrz", cfg, QSOS, "N0ABC", "FN31")
    assert [r.ok for r in res] == [True, True, False]
    assert "130877825" in res[0].detail and "already" in res[1].detail and "wrong station" in res[2].detail
    method, _, params, headers = srv.requests[0]
    assert method == "POST" and params["ACTION"] == "INSERT" and "<CALL:5>K1ABC" in params["ADIF"]
    assert "<STATION_CALLSIGN:5>N0ABC" in params["ADIF"] and headers["User-Agent"].startswith("Hertzmes/")
    assert logsync.test("qrz", cfg).ok

    bad = web(lambda path, p: (200, "RESULT=AUTH&REASON=invalid api key 0000"))
    res = logsync.upload("qrz", {"key": "nope", "url": bad.url}, QSOS, "N0ABC")
    assert res[0].ok is False and res[0].stop and res[1:] == [None, None]
    assert len(bad.requests) == 1                       # stopped after the refusal
    assert not logsync.test("qrz", {"key": "nope", "url": bad.url}).ok


def test_qrz_says_why_it_refused(web):
    # what the real server sent for an unknown key on 2026-11-22: 401, reason in the body
    unknown = web(lambda path, p: (401, "STATUS=AUTH&RESULT=AUTH&REASON=invalid api key\n&EXTENDED="))
    r = logsync.test("qrz", {"key": " nope ", "url": unknown.url})
    assert not r.ok and "does not know this key" in r.detail and "invalid api key" in r.detail
    assert unknown.requests[0][2]["KEY"] == "nope"       # spaces from a paste are dropped
    res = logsync.upload("qrz", {"key": "nope", "url": unknown.url}, QSOS, "N0ABC")
    assert res[0].stop and res[1:] == [None, None] and "does not know" in res[0].detail

    # a refusal with a reason of its own is passed on, with the usual cause
    paid = web(lambda path, p: (403, "RESULT=AUTH&REASON=user does not have a valid QRZ subscription"))
    r = logsync.test("qrz", {"key": "KEY-1", "url": paid.url})
    assert not r.ok and "valid QRZ subscription" in r.detail and "paid QRZ subscription" in r.detail

    # a page from something in front of QRZ, not QRZ's own answer
    page = web(lambda path, p: (403, "<html><body><h1>Access denied</h1></body></html>"))
    r = logsync.test("qrz", {"key": "KEY-1", "url": page.url})
    assert not r.ok and "HTTP 403" in r.detail and "Access denied" in r.detail


def test_clublog(web):
    def reply(path, p):
        assert (p["email"], p["password"], p["callsign"], p["api"]) == ("me@example.org", "app-pw", "N0ABC", "APIKEY")
        return (400, "QSO rejected: bad band") if "G4AAA" in p["adif"] else (200, "QSO OK")

    srv = web(reply)
    cfg = {"email": "me@example.org", "password": "app-pw", "callsign": "N0ABC", "api": "APIKEY",
           "url": srv.url}
    res = logsync.upload("clublog", cfg, QSOS, "N0ABC")
    assert [r.ok for r in res] == [True, True, False] and "rejected" in res[2].detail
    many = [Qso("K1ABC", 14_074_000, "FT8", ts=1_700_000_000 + i, id=i) for i in range(9)]
    res = logsync.upload("clublog", cfg, many, "N0ABC")
    assert sum(r is not None for r in res) == 5 and res[5:] == [None] * 4      # no backlogs
    forbidden = web(lambda path, p: (403, "Login rejected"))
    res = logsync.upload("clublog", dict(cfg, url=forbidden.url), QSOS, "N0ABC")
    assert res[0].stop and res[1:] == [None, None] and len(forbidden.requests) == 1
    assert logsync.upload("clublog", {"email": "x"}, QSOS, "N0ABC")[0].stop     # incomplete details


def test_eqsl(web):
    def reply(path, p):
        assert p["EQSL_USER"] == "N0ABC" and p["EQSL_PSWD"] == "secret"
        assert "<EOH>" in p["ADIFData"] and "<APP_EQSL_QTH_NICKNAME:4>HOME" in p["ADIFData"]
        if "K1ABC" in p["ADIFData"]:
            return 200, ("<!-- Reply form eQSL.cc ADIF Real-time Interface -->\n<HTML><BODY>"
                         "Information: Received 250 bytes<BR>Result: 1 out of 1 records added<BR>")
        if "W9XYZ" in p["ADIFData"]:
            return 200, "Warning: Y=2023 M=11 D=14 Bad record: Duplicate<BR>Result: 0 out of 1 records added"
        return 200, "Warning: Y=2023 M=11 D=14 Bad Band/Freq: 7.078<BR>Result: 0 out of 1 records added"

    srv = web(reply)
    cfg = {"user": "N0ABC", "password": "secret", "nickname": "HOME", "url": srv.url}
    res = logsync.upload("eqsl", cfg, QSOS, "N0ABC")
    assert [r.ok for r in res] == [True, True, False] and "Bad Band" in res[2].detail
    assert srv.requests[0][0] == "GET"
    bad = web(lambda path, p: (200, "Error: No match on eQSL_User/eQSL_Pswd"))
    res = logsync.upload("eqsl", dict(cfg, url=bad.url), QSOS, "N0ABC")
    assert res[0].stop and res[1:] == [None, None]


def test_wavelog(web):
    def reply(path, p):
        if path.endswith("/api/version"):
            return (200, '{"status": "ok", "version": "2.0"}') if p["key"] == "wl-key" else \
                (401, '{"status": "failed", "reason": "missing or invalid api key"}')
        assert path == "/index.php/api/qso" and p["type"] == "adif" and p["station_profile_id"] == "3"
        if p["key"] != "wl-key":
            return 401, '{"status":"failed","reason":"missing api key"}'
        return 201, '{"status":"created","type":"adif"}'

    srv = web(reply)
    cfg = {"url": srv.url + "/", "key": "wl-key", "station": "3"}
    res = logsync.upload("wavelog", cfg, QSOS[:2], "N0ABC")
    assert [r.ok for r in res] == [True, True]
    method, path, params, headers = srv.requests[0]
    assert method == "POST" and headers["Content-Type"] == "application/json"
    assert headers["Accept"] == "application/json" and "<CALL:5>K1ABC" in params["string"]
    assert logsync.test("wavelog", cfg).ok
    assert not logsync.test("wavelog", dict(cfg, key="bad")).ok
    res = logsync.upload("wavelog", dict(cfg, key="bad"), QSOS, "N0ABC")
    assert res[0].stop and res[1:] == [None, None]


def test_unreachable_service_is_reported_not_raised():
    res = logsync.upload("qrz", {"key": "k", "url": "http://127.0.0.1:9"}, QSOS, "N0ABC")
    assert res[0].ok is False and res[0].stop and "connection" in res[0].detail and res[1:] == [None, None]
    assert not logsync.test("qrz", {"key": "k", "url": "http://127.0.0.1:9"}).ok


@pytest.mark.skipif(sys.platform != "win32", reason="uses a batch file as a stand-in for TQSL")
@pytest.mark.parametrize("line,ok", [("Final Status: Success (0)", True),
                                     ("Final Status: No QSOs were processed since some QSOs were duplicates or out of date range (8)", True),
                                     ("Final Status: LoTW Connection error (11)", False)])
def test_lotw_through_tqsl(tmp_path, line, ok):
    fake = tmp_path / "tqsl.bat"
    safe = line.replace("(", "^(").replace(")", "^)")
    fake.write_text(f"@echo off\r\necho %* > \"{tmp_path / 'args.txt'}\"\r\necho 05:00:00 PM {safe} 1>&2\r\n")
    cfg = {"location": "Home Station", "tqsl": str(fake)}
    res = logsync.upload("lotw", cfg, QSOS, "N0ABC", "FN31")
    assert [r.ok for r in res] == [ok] * 3
    args = (tmp_path / "args.txt").read_text()
    assert "-d -u -a compliant -x -l" in args and "Home Station" in args and args.strip().endswith(".adi")
    assert logsync.test("lotw", cfg).ok
    missing = logsync.upload("lotw", {"location": "Home", "tqsl": str(tmp_path / "nope.exe")}, QSOS, "N0ABC")
    assert missing[0].stop and "TQSL is not installed" in missing[0].detail
