"""A stand-in for ARRL's LoTW web interface on 127.0.0.1, for the tests and the screen checks.

It follows ARRL's developer pages (lotw.arrl.org/lotw-help, read 2026-11-22): the confirmations
query at /lotwuser/lotwreport.adi, which answers a wrong login with a web page rather than ADIF,
and the user activity list at /lotw-user-activity.csv.
"""

from __future__ import annotations

import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer


def tag(name: str, value) -> str:
    value = str(value)
    return f"<{name}:{len(value)}>{value}\n"


class FakeLotw:
    def __init__(self, login: str = "n0abc", password: str = "webpass"):
        self.login, self.password = login, password
        # confirmations: dicts with call, band, mode, group, ts (QSO start), rx ("YYYY-MM-DD HH:MM:SS" matched),
        # and any of DXCC, COUNTRY, STATE, CNTY, CQZ, ITUZ, CONT, IOTA, GRIDSQUARE
        self.qsls: list[dict] = []
        self.users = "1A0C,2016-04-23,20:15:52\n"
        self.down = False
        self.queries: list[dict] = []
        self.hits: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                outer.hits.append(url.path)
                if outer.down:
                    self.send_error(503)
                    return
                if url.path == "/lotw-user-activity.csv":
                    body = outer.users.encode("ascii")
                elif url.path == "/lotwuser/lotwreport.adi":
                    q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                    outer.queries.append(q)
                    body = outer.report(q).encode("ascii")
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        base = f"http://127.0.0.1:{self._server.server_port}"
        self.report_url = base + "/lotwuser/lotwreport.adi"
        self.users_url = base + "/lotw-user-activity.csv"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()

    def confirm(self, call, band, mode, ts, rx, group="DATA", **details) -> None:
        self.qsls.append(dict(call=call, band=band, mode=mode, group=group, ts=ts, rx=rx, **details))

    def report(self, q: dict) -> str:
        if q.get("login", "").lower() != self.login or q.get("password") != self.password:
            return ("<!DOCTYPE HTML PUBLIC \"-//W3C//DTD HTML 4.01//EN\">\n<HTML><HEAD><TITLE>Logbook of the World"
                    "</TITLE></HEAD>\n<BODY><H3>Username/password incorrect</H3></BODY></HTML>\n")
        if q.get("qso_query") != "1":
            rows = []
        else:
            since = q.get("qso_qslsince", "")
            rows = sorted((r for r in self.qsls if r["rx"] >= since), key=lambda r: r["rx"], reverse=True)
        out = "ARRL Logbook of the World Status Report\nGenerated at 2026-11-22 05:00:00\n\n"
        out += tag("PROGRAMID", "LoTW")
        if rows:
            out += tag("APP_LoTW_LASTQSL", rows[0]["rx"])
        out += tag("APP_LoTW_NUMREC", len(rows)) + "<eoh>\n\n"
        for r in rows:
            t = time.gmtime(r["ts"])
            out += (tag("APP_LoTW_OWNCALL", "N0ABC") + tag("STATION_CALLSIGN", "N0ABC") + tag("CALL", r["call"])
                    + tag("BAND", r["band"]) + tag("MODE", r["mode"]) + tag("APP_LoTW_MODEGROUP", r["group"])
                    + tag("QSO_DATE", time.strftime("%Y%m%d", t)) + tag("TIME_ON", time.strftime("%H%M%S", t))
                    + tag("APP_LoTW_RXQSL", r["rx"]) + tag("QSL_RCVD", "Y") + tag("QSLRDATE", r["rx"][:10].replace("-", ""))
                    + tag("APP_LoTW_2xQSL", "Y"))
            if q.get("qso_qsldetail") == "yes":
                for key in ("DXCC", "COUNTRY", "STATE", "CNTY", "CQZ", "ITUZ", "CONT", "IOTA", "GRIDSQUARE"):
                    if key in r:
                        out += tag(key, r[key])
            out += "<eor>\n\n"
        return out + "<APP_LoTW_EOF>\n"
