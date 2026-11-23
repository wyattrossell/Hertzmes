"""A stand-in for HamQTH.com's API v2 on 127.0.0.1, for the tests and the screen checks.

It follows the API guide the operator supplied (hamqth.com/developers.php, November 2026):
login with a token, callbook lookup, real-time QSO add and replace, and the errors the guide
lists. The callbook entry for OK2CQR is the guide's own example.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

OK2CQR = {
    "callsign": "OK2CQR", "nick": "Petr", "name": "Petr Hlozek", "qth": "Neratovice", "dxcc": 503,
    "country": "Czech Republic", "continent": "EU", "cq": 15, "itu": 28, "utcOffset": 1.0,
    "location": {"lat": 50.253446, "lon": 14.515041, "grid": "JO70GG"},
    "address": {"name": "Petr Hlozek", "street": ["17. listopadu 1065"], "city": "Neratovice", "zip": "27711",
                "country": "Czech Republic", "dxcc": 503},
    "region": {"district": "BME", "usState": None, "usCounty": None, "oblast": None, "dok": None},
    "iota": None,
    "qsl": {"via": None, "bureau": True, "direct": True, "lotw": True, "eqsl": True},
    "email": "petr@example.com", "birthYear": 1982, "licensedSince": 1998,
    "links": {"web": "http://www.ok2cqr.com", "facebook": None, "twitter": None, "youtube": None, "linkedin": None},
    "picture": "https://www.hamqth.com/userfiles/o/ok/ok2cqr/_header/header.jpg?ver=13",
    "profile": "https://www.hamqth.com/ok2cqr",
}
# a station that hides most of itself, and one in the United States
K1ABC = {
    "callsign": "K1ABC", "nick": "Bob", "name": None, "qth": "Boston", "dxcc": 291, "country": "United States",
    "continent": "NA", "cq": 5, "itu": 8, "utcOffset": -5.0, "location": {"lat": 42.35, "lon": -71.06, "grid": "FN42hi"},
    "address": None, "region": {"district": None, "usState": "MA", "usCounty": "Suffolk", "oblast": None, "dok": None},
    "iota": "NA-046", "qsl": {"via": "W1XYZ", "bureau": False, "direct": None, "lotw": True, "eqsl": False},
    "email": None, "birthYear": None, "licensedSince": None, "links": None, "picture": None,
    "profile": "https://www.hamqth.com/k1abc",
}


def problem(status: int, title: str, detail: str) -> bytes:
    return json.dumps({"type": "about:blank", "title": title, "status": status, "detail": detail}).encode()


class FakeHamQth:
    def __init__(self, callsign: str = "N0ABC", password: str = "secret"):
        self.callsign, self.password = callsign, password
        self.book = {"OK2CQR": OK2CQR, "K1ABC": K1ABC}
        self.log: dict[tuple, dict] = {}          # (call, date, time, band, mode) -> the QSO as stored
        self.tokens: set[str] = set()
        self.wrong = 0
        self.locked = False
        self.down = False                          # answer 503 to everything
        self.requests: list[tuple] = []            # (method, path with query, Authorization, body text)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _go(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                outer.requests.append((method, self.path, self.headers.get("Authorization", ""), body))
                status, payload, extra = outer.handle(method, self.path, self.headers, body)
                self.send_response(status)
                self.send_header("Content-Type", "application/json" if status < 400 else "application/problem+json")
                self.send_header("Content-Length", str(len(payload)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                self._go("GET")

            def do_POST(self):
                self._go("POST")

            def do_PUT(self):
                self._go("PUT")

            def log_message(self, *a):
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/api/v2"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()

    def expire_tokens(self) -> None:
        """As if the hour were up: every token handed out stops working."""
        self.tokens.clear()

    def paths(self, method: str = "") -> list[str]:
        return [p for m, p, _, _ in self.requests if not method or m == method]

    # ---- the API ------------------------------------------------------------------------------
    @staticmethod
    def _key(q: dict) -> tuple:
        mode = "SSB" if q.get("mode") in ("USB", "LSB") else q.get("mode", "")
        return (q.get("call", "").upper(), q.get("qso_date", ""), q.get("time_on", "")[:4], q.get("band", "").upper(), mode)

    def handle(self, method, path, headers, body):
        if self.down:
            return 503, problem(503, "Service Unavailable", "Try again later."), {}
        url = urllib.parse.urlsplit(path)
        route = url.path
        if not route.startswith("/api/v2/"):
            return 404, problem(404, "Not Found", "No such endpoint."), {}
        route = route[len("/api/v2"):]
        if route == "/login" and method == "POST":
            try:
                data = json.loads(body)
            except ValueError:
                return 400, problem(400, "Bad Request", "The body is not JSON."), {}
            if self.locked:
                return 429, problem(429, "Too Many Requests", "Too many wrong passwords."), {"Retry-After": "120"}
            if data.get("callsign", "").upper() == self.callsign and data.get("password") == self.password:
                token = f"tok{len(self.requests)}"
                self.tokens.add(token)
                return 200, json.dumps({"token": token, "expiresIn": 3600}).encode(), {}
            self.wrong += 1
            self.locked = self.wrong >= 3
            return 401, problem(401, "Unauthorized", "Wrong callsign or password."), {}
        auth = headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] not in self.tokens:
            return 401, problem(401, "Unauthorized", "No token, or an expired one."), {}
        if route.startswith("/callbook/") and method == "GET":
            call = urllib.parse.unquote(route[len("/callbook/"):]).upper()
            entry = self.book.get(call)
            if entry is None:                      # a portable callsign finds the home record
                parts = sorted(call.split("/"), key=len, reverse=True)
                entry = self.book.get(parts[0]) if len(parts) > 1 else None
            if entry is None:
                return 404, problem(404, "Not Found", f"Callsign {call} not found."), {}
            return 200, json.dumps(entry).encode(), {}
        if route == "/log/qso" and method in ("POST", "PUT"):
            try:
                data = json.loads(body)
            except ValueError:
                return 400, problem(400, "Bad Request", "The body is not JSON."), {}
            q = data.get("qso") or {}
            if not (q.get("call") and q.get("qso_date") and q.get("time_on") and (q.get("band") or q.get("freq"))):
                return 422, problem(422, "Validation Failed", "call, qso_date, time_on and band or freq are required."), {}
            if not q["call"].replace("/", "").isalnum():
                return 422, problem(422, "Validation Failed", f"Invalid callsign {q['call']}."), {}
            key = self._key(q)
            if method == "PUT":
                old = self._key(data.get("original") or {})
                if old not in self.log:
                    return 404, problem(404, "Not Found", "The QSO is not in the log."), {}
                if key != old and key in self.log:
                    return 409, problem(409, "Conflict", "The QSO is in the log already."), {}
                del self.log[old]
                self.log[key] = q
                return 200, json.dumps({"call": q["call"]}).encode(), {}
            if key in self.log:
                return 409, problem(409, "Conflict", "The QSO is in the log already."), {}
            self.log[key] = q
            return 201, json.dumps({"call": q["call"], "date": q["qso_date"], "band": q.get("band")}).encode(), {}
        return 404, problem(404, "Not Found", "No such endpoint."), {}
