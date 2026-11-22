"""PSK Reporter's reception reports. The reply below is laid out as PSK Reporter documents it
(pskreporter.info/pskdev.html); the server here is a stand-in on 127.0.0.1."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from hertzmes import pskreporter as pskr

REPLY = """<?xml version="1.0"?>
<receptionReports currentSeconds="1795000600">
  <lastSequenceNumber value="123456789"/>
  <maxFlowStartSeconds value="1795000500"/>
  <receptionReport receiverCallsign="G4AAA" receiverLocator="IO91wm" senderCallsign="N0ABC" senderLocator="FN31pr"
     frequency="14075512" flowStartSeconds="1795000500" mode="FT8" isSender="1" receiverDXCC="England" sNR="-12" />
  <receptionReport receiverCallsign="ja1xyz" receiverLocator="PM95" senderCallsign="N0ABC"
     frequency="21075100" flowStartSeconds="1795000200" mode="FT8" sNR="-19" />
  <receptionReport receiverCallsign="W9XYZ" receiverLocator="" senderCallsign="N0ABC"
     frequency="7075000" flowStartSeconds="1795000100" />
  <receptionReport receiverCallsign="K1ABC" receiverLocator="FN42" senderCallsign="W1AW"
     frequency="14075000" flowStartSeconds="1795000100" mode="FT8" sNR="-3" />
  <receptionReport receiverCallsign="N0ABC" receiverLocator="FN31pr" senderCallsign="N0ABC"
     frequency="14075000" flowStartSeconds="1795000100" mode="FT8" sNR="5" />
  <receptionReport receiverCallsign="DL1BBB" receiverLocator="JO62" senderCallsign="N0ABC"
     frequency="not a number" flowStartSeconds="1795000100" mode="FT8" />
  <activeReceiver callsign="K1ABC" locator="FN42" frequency="14075000" mode="FT8" />
</receptionReports>
"""


def test_reports_are_read():
    got = pskr.parse(REPLY, "n0abc")
    assert [(r.call, r.grid, r.snr, r.freq, r.mode, r.when) for r in got] == [
        ("G4AAA", "IO91wm", -12, 14_075_512, "FT8", 1_795_000_500.0),
        ("JA1XYZ", "PM95", -19, 21_075_100, "FT8", 1_795_000_200.0),
        ("W9XYZ", "", None, 7_075_000, "", 1_795_000_100.0)]            # no locator, no report: still someone who heard
    # left out: a report of another sender, my own receiver, a line that cannot be read, the monitor list
    assert pskr.parse("<receptionReports/>") == []
    for bad in ("", "<html>busy</html>", "not xml at all <", "<other/>"):
        with pytest.raises(ValueError):
            pskr.parse(bad)


def test_the_question_carries_the_callsign_and_nothing_else_about_the_operator():
    url = pskr.query_url(" n0abc ", 3600)
    assert url.startswith("https://retrieve.pskreporter.info/query?")
    assert "senderCallsign=N0ABC" in url and "flowStartSeconds=-3600" in url and "rronly=1" in url
    assert "appcontact" not in url and "@" not in url and "locator" not in url.lower()
    assert pskr.USER_AGENT.startswith("Hertzmes/") and "@" not in pskr.USER_AGENT


def test_fetch_against_a_stand_in_server():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen["path"], seen["agent"] = self.path, self.headers.get("User-Agent", "")
            body = seen.get("body", REPLY).encode()
            self.send_response(seen.get("status", 200))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/query"
    try:
        got = pskr.fetch("N0ABC", 21600, base)
        assert [r.call for r in got] == ["G4AAA", "JA1XYZ", "W9XYZ"]
        assert "senderCallsign=N0ABC" in seen["path"] and "flowStartSeconds=-21600" in seen["path"]
        assert seen["agent"].startswith("Hertzmes/")
        seen["status"], seen["body"] = 503, "busy"
        with pytest.raises(OSError, match="503"):
            pskr.fetch("N0ABC", 3600, base)
        seen["status"], seen["body"] = 200, "<html>maintenance</html>"
        with pytest.raises(ValueError):
            pskr.fetch("N0ABC", 3600, base)
        with pytest.raises(ValueError, match="no callsign"):
            pskr.fetch("  ", 3600, base)
    finally:
        server.shutdown()
    with pytest.raises(OSError):                                 # nothing listening: reported, not a crash
        pskr.fetch("N0ABC", 3600, base, timeout=2)


def test_requests_are_kept_five_minutes_apart():
    now = [1000.0]
    pacer = pskr.Pacer(clock=lambda: now[0])
    assert pacer.due() and pacer.wait() == 0
    pacer.mark()
    assert not pacer.due() and pacer.wait() == 300
    now[0] += 299
    assert not pacer.due() and pacer.wait() == 1
    now[0] += 1
    assert pacer.due()
