"""HamQTH.com: callbook lookups and the operator's logbook there.

Written from HamQTH's API v2 guide (https://www.hamqth.com/developers.php), as the
operator supplied it on 2026-11-22. What is used:

    POST /api/v2/login                 callsign + password -> a token good for an hour
    GET  /api/v2/callbook/{callsign}   who a station is
    POST /api/v2/log/qso               add one contact to the operator's log on HamQTH
    PUT  /api/v2/log/qso               replace a contact that was corrected here

The password is sent only to the login, in the body of a POST, never in a web
address. The token is kept for its hour and renewed when HamQTH says it has run
out. A wrong password is never retried in a loop: HamQTH locks a login out after
several, and says for how long.

HamQTH is free and asks only that programs using it say so:
Data provided by HamQTH.com.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import __version__
from .geo import band_for

URL = "https://www.hamqth.com/api/v2"
USER_AGENT = f"Hertzmes/{__version__}"
APP = "Hertzmes"
TIMEOUT = 20
CREDIT = "Data provided by HamQTH.com"
# log mode -> (ADIF MODE, SUBMODE), as in logbook.py
_ADIF = {"FT4": ("MFSK", "FT4"), "JS8": ("MFSK", "JS8"), "PSK31": ("PSK", "PSK31")}
# what HamQTH stores for a contact besides the essentials (lower-case ADIF names)
EXTRA_FIELDS = ("qth", "state", "cnty", "dxcc", "cqz", "ituz", "cont", "iota", "qsl_via")


class HamQthError(Exception):
    """HamQTH answered with an error. `status` is the HTTP status (0 = it could not be reached)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class AuthError(HamQthError):
    """The login was refused. Do not try again with the same details."""


@dataclass
class Station:
    callsign: str
    nick: str = ""
    name: str = ""
    qth: str = ""
    country: str = ""
    continent: str = ""
    cq: int | None = None
    itu: int | None = None
    dxcc: int | None = None
    grid: str = ""
    lat: float | None = None
    lon: float | None = None
    state: str = ""
    county: str = ""
    iota: str = ""
    qsl_via: str = ""
    bureau: bool | None = None
    direct: bool | None = None
    lotw: bool | None = None
    eqsl: bool | None = None
    licensed: int | None = None
    address: list = field(default_factory=list)      # lines of the postal address, as the station shows it
    web: str = ""
    profile: str = ""

    @property
    def first_name(self) -> str:
        """What to call the operator: the name they go by on the air, else their full name."""
        return self.nick or self.name

    def qsl_text(self) -> str:
        ways = [text for flag, text in ((self.lotw, "LoTW"), (self.eqsl, "eQSL"), (self.bureau, "bureau"),
                                        (self.direct, "direct")) if flag]
        if self.qsl_via:
            ways.append(f"via {self.qsl_via}")
        return ", ".join(ways)

    def summary(self) -> str:
        """One line for a status label: "Petr, Neratovice, Czech Republic. QSL: LoTW, eQSL"."""
        where = ", ".join(x for x in (self.first_name, self.qth, self.country) if x)
        qsl = self.qsl_text()
        return where + (f". QSL: {qsl}" if qsl else "")

    def extra(self) -> dict:
        """The details a logged contact carries besides those the log has columns for."""
        pairs = (("qth", self.qth), ("country", self.country), ("state", self.state), ("cnty", self.county),
                 ("dxcc", self.dxcc), ("cqz", self.cq), ("ituz", self.itu), ("cont", self.continent),
                 ("iota", self.iota), ("qsl_via", self.qsl_via))
        return {k: str(v) for k, v in pairs if v not in (None, "")}


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def station_from(data: dict) -> Station:
    """A callbook answer as HamQTH sends it. Anything the station hides arrives as null."""
    loc = data.get("location") or {}
    adr = data.get("address") or {}
    reg = data.get("region") or {}
    qsl = data.get("qsl") or {}
    links = data.get("links") or {}
    lines = [_text(adr.get("name"))] + [_text(s) for s in (adr.get("street") or [])]
    lines.append(" ".join(x for x in (_text(adr.get("zip")), _text(adr.get("city"))) if x))
    lines.append(_text(adr.get("country")))
    return Station(
        callsign=_text(data.get("callsign")).upper(), nick=_text(data.get("nick")), name=_text(data.get("name")),
        qth=_text(data.get("qth")), country=_text(data.get("country")), continent=_text(data.get("continent")),
        cq=data.get("cq"), itu=data.get("itu"), dxcc=data.get("dxcc"), grid=_text(loc.get("grid")),
        lat=loc.get("lat"), lon=loc.get("lon"), state=_text(reg.get("usState")), county=_text(reg.get("usCounty")),
        iota=_text(data.get("iota")), qsl_via=_text(qsl.get("via")), bureau=qsl.get("bureau"),
        direct=qsl.get("direct"), lotw=qsl.get("lotw"), eqsl=qsl.get("eqsl"), licensed=data.get("licensedSince"),
        address=[x for x in lines if x], web=_text(links.get("web")), profile=_text(data.get("profile")))


def qso_fields(q, my_grid: str = "") -> dict:
    """A logged contact as HamQTH's real-time interface wants it: lower-case ADIF names, ADIF values."""
    t = time.gmtime(q.ts)
    mode, sub = _ADIF.get(q.mode, (q.mode, ""))
    out = {"call": q.call, "qso_date": time.strftime("%Y%m%d", t), "time_on": time.strftime("%H%M", t),
           "band": band_for(q.freq).upper(), "mode": mode, "submode": sub, "freq": f"{q.freq / 1e6:.6f}",
           "rst_sent": q.rst_sent, "rst_rcvd": q.rst_rcvd, "name": q.name, "gridsquare": q.grid,
           "my_gridsquare": my_grid.upper()}
    for key in EXTRA_FIELDS:
        out[key] = str((getattr(q, "extra", None) or {}).get(key, "") or "")
    return {k: v for k, v in out.items() if v}


def qso_key(q) -> dict:
    """What identifies a contact already in the log on HamQTH."""
    f = qso_fields(q)
    return {k: f[k] for k in ("call", "qso_date", "time_on", "band", "mode") if k in f}


class Client:
    def __init__(self, callsign: str, password: str, base: str = URL, clock=time.monotonic):
        self.callsign, self.password = callsign.strip().upper(), password
        self.base = (base or URL).rstrip("/")
        self._clock = clock
        self._token = ""
        self._token_until = 0.0
        self._refused = ""               # why the login was refused, until the details change
        self._locked_until = 0.0         # HamQTH's lock-out after several wrong passwords
        self.logins = 0                  # how many times a login was sent (for the tests)

    # ---- plumbing -------------------------------------------------------------------------
    def _send(self, method: str, path: str, body: dict | None = None, token: str = ""):
        """(status, parsed JSON or None, headers). Raises HamQthError if HamQTH cannot be reached."""
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                status, raw, got = resp.status, resp.read(2_000_000), resp.headers
        except urllib.error.HTTPError as e:
            status, raw, got = e.code, e.read(200_000), e.headers
        except (OSError, ValueError) as e:
            raise HamQthError(f"HamQTH could not be reached: {getattr(e, 'reason', e)}") from None
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw.strip() else None
        except ValueError:
            parsed = None
        return status, parsed, got

    @staticmethod
    def _detail(parsed, status: int) -> str:
        if isinstance(parsed, dict) and parsed.get("detail"):
            return str(parsed["detail"])[:200]
        return f"HTTP {status}"

    def login(self) -> str:
        """A token, asking HamQTH for one only when the last has run out."""
        now = self._clock()
        if self._token and now < self._token_until:
            return self._token
        if self._refused and now >= self._locked_until > 0:
            self._refused, self._locked_until = "", 0.0          # the lock-out is over: one more try is fair
        if self._refused:
            raise AuthError(self._refused, 401)
        if not self.callsign or not self.password:
            raise AuthError("the HamQTH callsign and password are not filled in", 401)
        self.logins += 1
        status, parsed, headers = self._send("POST", "/login", {"callsign": self.callsign, "password": self.password})
        if status == 200 and isinstance(parsed, dict) and parsed.get("token"):
            self._token = str(parsed["token"])
            life = float(parsed.get("expiresIn") or 3600)
            self._token_until = now + max(60.0, life - 60.0)     # renew a minute early
            return self._token
        if status == 429:
            try:
                wait = float(headers.get("Retry-After") or 600)
            except ValueError:
                wait = 600.0
            self._locked_until = now + wait
            self._refused = (f"HamQTH has locked this login for {max(1, round(wait / 60))} min after several wrong "
                             "passwords. Check the password under LOG > ACCOUNTS.")
            raise AuthError(self._refused, 429)
        if status == 401:
            # remembered: the same wrong password is not sent again (that is what gets a login locked)
            self._refused = "HamQTH did not accept that callsign and password. Check them under LOG > ACCOUNTS."
            raise AuthError(self._refused, 401)
        raise HamQthError("HamQTH login failed: " + self._detail(parsed, status), status)

    def _authed(self, method: str, path: str, body: dict | None = None):
        status, parsed, headers = self._send(method, path, body, self.login())
        if status == 401:                                         # the token ran out early: one new login
            self._token = ""
            status, parsed, headers = self._send(method, path, body, self.login())
        return status, parsed, headers

    # ---- callbook ---------------------------------------------------------------------------
    def lookup(self, callsign: str) -> Station | None:
        """The callbook entry of a station, or None when HamQTH has none."""
        call = callsign.strip().upper()
        if not call:
            return None
        path = "/callbook/" + urllib.parse.quote(call, safe="") + "?" + urllib.parse.urlencode({"app": APP})
        status, parsed, _ = self._authed("GET", path)
        if status == 200 and isinstance(parsed, dict):
            return station_from(parsed)
        if status == 404:
            return None
        if status in (401, 403):
            raise AuthError("HamQTH refused the lookup: " + self._detail(parsed, status), status)
        raise HamQthError("HamQTH lookup failed: " + self._detail(parsed, status), status)

    # ---- the log on HamQTH ---------------------------------------------------------------------
    def add_qso(self, fields: dict) -> tuple[int, str]:
        """Add one contact. (status, HamQTH's words): 201 added, 409 already there, 422 refused."""
        status, parsed, _ = self._authed("POST", "/log/qso", {"qso": fields})
        return status, "" if status == 201 else self._detail(parsed, status)

    def replace_qso(self, original: dict, fields: dict) -> tuple[int, str]:
        """Replace a contact that is in the log (found by `original`) with its corrected version."""
        status, parsed, _ = self._authed("PUT", "/log/qso", {"original": original, "qso": fields})
        return status, "" if 200 <= status < 300 else self._detail(parsed, status)


_clients: dict[tuple, Client] = {}


def client_for(callsign: str, password: str, base: str = "") -> Client:
    """One client per account, so that its token (and a refused login) is remembered."""
    key = (callsign.strip().upper(), password, (base or URL).rstrip("/"))
    if key not in _clients:
        if len(_clients) > 8:
            _clients.clear()
        _clients[key] = Client(callsign, password, base or URL)
    return _clients[key]
