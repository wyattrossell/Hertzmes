"""ARRL Logbook of The World: confirmations, and who uses it.

Written from ARRL's developer pages (lotw.arrl.org/lotw-help), read on 2026-11-22:

  developer-query-qsos-qsls   GET https://lotw.arrl.org/lotwuser/lotwreport.adi
        login, password, qso_query=1, qso_qsl=yes, qso_qsldetail=yes, qso_qslsince
        -> an ADIF file of the contacts LoTW has confirmed. A failed query returns
        an HTML page instead: "the absence of an ADIF end of header tag can be used
        to detect" it. The header's APP_LoTW_LASTQSL is kept and sent as
        qso_qslsince the next time, so that only new confirmations come back.
  developer-query-lotw-users  GET https://lotw.arrl.org/lotw-user-activity.csv
        callsign,date,time of every user's last upload; updated about weekly.

ARRL's interface takes the user name and password in the web address of the
query (over HTTPS). That is theirs to decide; it is the only way to ask.

Uploading is not here: LoTW accepts only logs signed by ARRL's TQSL program
(see logsync.py).
"""

from __future__ import annotations

import calendar
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, config
from .geo import band_for

REPORT_URL = "https://lotw.arrl.org/lotwuser/lotwreport.adi"
USERS_URL = "https://lotw.arrl.org/lotw-user-activity.csv"
USER_AGENT = f"Hertzmes/{__version__}"
EVERYTHING = "1900-01-01"                # qso_qslsince for the first query: every confirmation there is
MATCH_WINDOW_S = 30 * 60                 # LoTW itself matches contacts whose times are within 30 minutes
USERS_MAX_AGE_S = 7 * 86400.0            # ARRL updates the user list about once a week
# what a confirmation says about the other station -> the name the log keeps it under
_DETAILS = {"DXCC": "dxcc", "COUNTRY": "country", "STATE": "state", "CNTY": "cnty", "CQZ": "cqz", "ITUZ": "ituz",
            "CONT": "cont", "IOTA": "iota"}
_TAG = re.compile(r"<([A-Za-z0-9_]+)(?::(\d+))?(?::[^>]*)?>")
_PHONE = {"SSB", "USB", "LSB", "FM", "AM", "DIGITALVOICE", "PHONE"}


class LotwError(Exception):
    """LoTW could not be asked, or did not accept the question."""


def parse_adif(text: str) -> tuple[dict, list[dict]]:
    """An ADIF file as (header fields, records). Field names are upper case; raises ValueError
    when there is no end-of-header tag (LoTW sends a web page instead of ADIF when a query fails)."""
    header: dict[str, str] = {}
    records: list[dict] = []
    current: dict[str, str] = {}
    in_header = True
    pos = 0
    seen_eoh = False
    while True:
        m = _TAG.search(text, pos)
        if m is None:
            break
        name, length = m.group(1).upper(), m.group(2)
        pos = m.end()
        if name == "EOH":
            seen_eoh, in_header = True, False
            header, current = current, {}
        elif name == "EOR":
            if current and not in_header:
                records.append(current)
            current = {}
        elif length is not None:
            n = int(length)
            current[name] = text[pos:pos + n]
            pos += n
    if not seen_eoh:
        raise ValueError("no ADIF header")
    return header, records


def mode_group(mode: str) -> str:
    """CW, PHONE or DATA, the three groups LoTW sorts modes into."""
    m = (mode or "").upper()
    return "CW" if m == "CW" else ("PHONE" if m in _PHONE else "DATA")


@dataclass
class Confirmation:
    call: str
    band: str                # "20M"
    ts: int                  # start of the contact, UTC seconds
    mode: str = ""
    group: str = ""          # CW / PHONE / DATA
    qsl_date: str = ""       # YYYY-MM-DD the confirmation was made
    grid: str = ""
    details: dict = field(default_factory=dict)      # dxcc, country, state, cnty, cqz, ituz, cont, iota


@dataclass
class Report:
    last_qsl: str = ""       # APP_LoTW_LASTQSL: send as qso_qslsince next time
    confirmations: list = field(default_factory=list)


def report_from(text: str) -> Report:
    """What a lotwreport.adi answer holds. Raises LotwError if it is not a report."""
    try:
        header, records = parse_adif(text)
    except ValueError:
        said = " ".join(re.sub(r"<[^>]+>", " ", text).split())[:160]
        raise LotwError("LoTW did not accept the query. Check the LoTW user name and website password"
                        + (f" (LoTW said: {said})" if said else "") + ".") from None
    out = Report(last_qsl=header.get("APP_LOTW_LASTQSL", "").strip())
    for r in records:
        if r.get("QSL_RCVD", "").upper() != "Y":
            continue
        date, clock = r.get("QSO_DATE", ""), (r.get("TIME_ON", "") + "000000")[:6]
        try:
            ts = calendar.timegm(time.strptime(date + clock, "%Y%m%d%H%M%S"))
        except ValueError:
            continue
        call = r.get("CALL", "").strip().upper()
        if not call:
            continue
        qsl = r.get("QSLRDATE", "")
        details = {key: r[tag].strip() for tag, key in _DETAILS.items() if r.get(tag, "").strip()}
        for key in ("cqz", "ituz", "dxcc"):                   # LoTW pads these ("05"); the log keeps plain numbers
            if details.get(key, "").isdigit():
                details[key] = str(int(details[key]))
        mode = r.get("MODE", "").strip().upper()
        out.confirmations.append(Confirmation(
            call, r.get("BAND", "").strip().upper(), ts, mode,
            r.get("APP_LOTW_MODEGROUP", "").strip().upper() or mode_group(mode),
            f"{qsl[:4]}-{qsl[4:6]}-{qsl[6:8]}" if len(qsl) == 8 else "", r.get("GRIDSQUARE", "").strip(), details))
    return out


def report_url(login: str, password: str, since: str = "", base: str = REPORT_URL) -> str:
    params = {"login": login.strip(), "password": password, "qso_query": "1", "qso_qsl": "yes",
              "qso_qsldetail": "yes", "qso_qslsince": since or EVERYTHING}
    return (base or REPORT_URL) + "?" + urllib.parse.urlencode(params)


def _get(url: str, timeout: float, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(limit)
    except urllib.error.HTTPError as e:
        raise LotwError(f"LoTW answered {e.code} {e.reason}") from None
    except (OSError, ValueError) as e:
        # never str(e) of the request itself: the address carries the password
        raise LotwError(f"LoTW could not be reached: {getattr(e, 'reason', e.__class__.__name__)}") from None


def fetch_confirmations(login: str, password: str, since: str = "", base: str = "", timeout: float = 60.0) -> Report:
    """Ask LoTW which contacts it has confirmed since `since`. Blocking: call from a thread."""
    if not login.strip() or not password:
        raise LotwError("the LoTW user name and website password are not filled in")
    raw = _get(report_url(login, password, since, base or REPORT_URL), timeout, 50_000_000)
    return report_from(raw.decode("utf-8", "replace"))


# ---- matching confirmations to the log ---------------------------------------------------------
@dataclass
class Applied:
    new: list = field(default_factory=list)          # contacts newly confirmed (Qso)
    already: int = 0                                 # confirmations the log already knew
    unmatched: int = 0                               # confirmations with no contact in this log
    filled: int = 0                                  # contacts that gained details from the confirmation


def index_log(log) -> dict:
    """The log's contacts by (callsign, band), for matching many confirmations quickly."""
    index: dict[tuple[str, str], list] = {}
    for q in log.entries():
        index.setdefault((q.call.upper(), band_for(q.freq).upper()), []).append(q)
    return index


def find_contact(index: dict, c: Confirmation):
    """The contact a confirmation belongs to, or None. As ARRL advises: callsign, band, date and
    time; the mode only to choose between several."""
    hits = [q for q in index.get((c.call, c.band), []) if abs(q.ts - c.ts) <= MATCH_WINDOW_S]
    if len(hits) > 1:
        same = [q for q in hits if mode_group(q.mode) == c.group]
        hits = same or hits
    return min(hits, key=lambda q: abs(q.ts - c.ts)) if hits else None


def apply(log, report: Report) -> Applied:
    """Mark the confirmed contacts in the log, and take over what LoTW knows about the other
    station where the log has nothing (never replacing what is there)."""
    done = Applied()
    known = log.confirmations()
    index = index_log(log)
    for c in report.confirmations:
        q = find_contact(index, c)
        if q is None:
            done.unmatched += 1
            continue
        if known.get(q.id, {}).get("lotw"):
            done.already += 1
        else:
            log.set_confirmed(q.id, "lotw", c.qsl_date or time.strftime("%Y-%m-%d", time.gmtime()))
            known.setdefault(q.id, {})["lotw"] = c.qsl_date
            done.new.append(q)
        extra = dict(q.extra)
        for key, value in c.details.items():
            extra.setdefault(key, value)
        grid = q.grid or c.grid.upper()
        if extra != q.extra or grid != q.grid:
            log.set_details(q.id, grid, extra)
            q.extra, q.grid = extra, grid            # a second confirmation of the same contact sees them
            done.filled += 1
    return done


# ---- who uses LoTW -------------------------------------------------------------------------------
class Users:
    """ARRL's list of LoTW users with the date each last uploaded, kept in the data folder."""

    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "lotw_users.csv"
        self.last: dict[str, str] = {}               # callsign -> YYYY-MM-DD of its last upload
        self.loaded = False

    def load(self) -> int:
        """Read the stored copy (0 users if there is none)."""
        last: dict[str, str] = {}
        try:
            with open(self.path, "r", encoding="ascii", errors="replace") as f:
                for line in f:
                    call, _, rest = line.strip().partition(",")
                    if call and len(rest) >= 10 and rest[4] == "-":
                        last[call.upper()] = rest[:10]
        except OSError:
            pass
        self.last, self.loaded = last, True
        return len(last)

    def age_s(self) -> float:
        """Seconds since the stored copy was downloaded (infinite if there is none)."""
        try:
            return max(0.0, time.time() - os.path.getmtime(self.path))
        except OSError:
            return float("inf")

    def stale(self) -> bool:
        return self.age_s() > USERS_MAX_AGE_S

    def fetch(self, base: str = "", timeout: float = 120.0) -> int:
        """Download the list afresh and keep it. Returns the number of users. Blocking."""
        raw = _get(base or USERS_URL, timeout, 60_000_000)
        text = raw.decode("ascii", "replace")
        good = sum(1 for line in text.splitlines()[:50] if re.match(r"^[A-Z0-9/]+,\d{4}-\d{2}-\d{2},", line))
        if good < min(3, len(text.splitlines())) or not good:
            raise LotwError("what LoTW sent is not its user list")
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, self.path)
        return self.load()

    def last_upload(self, call: str) -> str:
        """YYYY-MM-DD of a station's last upload to LoTW, or "" if it is not a user (or no list)."""
        call = (call or "").strip().upper().strip("<>")
        if call in self.last:
            return self.last[call]
        parts = sorted((p for p in call.split("/") if p), key=len, reverse=True)
        return self.last.get(parts[0], "") if len(parts) > 1 else ""      # K1ABC/P counts as K1ABC

    def text(self, call: str, now: float | None = None) -> str:
        """One short phrase about a station and LoTW ("" when there is no list to go by)."""
        if not self.last:
            return ""
        date = self.last_upload(call)
        if not date:
            return "not a LoTW user"
        try:
            days = int(((time.time() if now is None else now) - calendar.timegm(time.strptime(date, "%Y-%m-%d"))) // 86400)
        except ValueError:
            return "LoTW user"
        if days <= 1:
            return "LoTW user, uploaded in the last day"
        if days < 60:
            return f"LoTW user, uploaded {days} days ago"
        if days < 365:
            return f"LoTW user, uploaded {days // 30} months ago"
        return f"LoTW user, but no upload since {date[:4]}"
