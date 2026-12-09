"""Net control: the nets this operator runs, a session of a net with its check-in roster and the
lines net control writes down, and the ICS-309 communications log made from a session or a day.

A net has a name, a usual frequency and mode, and its usual members (for a roll call). A session
is one time the net was run: when it started and ended, who net control was, the stations that
checked in (regular, short time or mobile; with traffic and its precedence, or without; remarks;
checked out or not) and the log lines typed during it. Check-ins are NOT contacts in the station
log.

The ICS-309 is built from the sessions and from whatever other traffic of the period it is handed
(the page hands it the mail of the MSG page and the APRS messages), in time order, and written as
a printable HTML page laid out like the form, as plain text and as CSV. The form's layout (boxes
1 to 8: incident name, operational period, net name, operator, the log with TIME / FROM / TO /
MESSAGE, prepared by, date prepared, page) is written from memory of the form, not from a copy.

No Qt here, no radio, and no clock of its own: every function is given the time.
Kept in `nets.json` in the data folder.
"""

from __future__ import annotations

import csv
import html
import io
import re
import textwrap
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config
from .nicknames import base_call

REGULAR, SHORT, MOBILE = "regular", "short", "mobile"
KINDS = (REGULAR, SHORT, MOBILE)
KIND_WORDS = {REGULAR: "REGULAR", SHORT: "SHORT TIME", MOBILE: "MOBILE"}
PRECEDENCES = ("routine", "welfare", "priority", "emergency")      # of the traffic a station lists, least first
KEEP_SESSIONS = 300                      # the oldest sessions are dropped beyond this many
LOCAL = "local"                          # as a zone: this computer's own time zone
_KIND_KEYS = {"MOBILE": MOBILE, "M": MOBILE, "SHORT": SHORT, "ST": SHORT, "SHORT-TIME": SHORT}
_TRAFFIC_KEYS = ("TRAFFIC", "QTC", "T")
_PREC_KEYS = {"ROUTINE": "routine", "R": "routine", "WELFARE": "welfare", "W": "welfare",
              "PRIORITY": "priority", "P": "priority", "EMERGENCY": "emergency", "E": "emergency"}


class NetError(ValueError):
    """Why something cannot be done, in words for the operator."""


def tidy_call(text: str) -> str:
    return "".join((text or "").upper().split())


def looks_like_call(text: str) -> bool:
    """Loose on purpose: letters, digits and / or -, with at least one digit and one letter. Tactical
    callsigns ("EOC", "SHELTER 2") are typed as log lines or with a digit ("SHELTER2")."""
    t = tidy_call(text)
    return bool(re.fullmatch(r"[A-Z0-9/-]{3,12}", t)) and any(c.isdigit() for c in t) and any(c.isalpha() for c in t)


def parse_quick(text: str) -> tuple:
    """What net control types on the quick line: a callsign, then if wanted MOBILE (or M), SHORT (ST),
    TRAFFIC (T, QTC) with ROUTINE / WELFARE / PRIORITY / EMERGENCY, and after those any remark.
    Returns (callsign, kind, traffic, remarks); the callsign is "" when nothing was typed."""
    words = (text or "").split()
    if not words:
        return "", REGULAR, "", ""
    call, kind, traffic = words[0].upper().strip(",;"), REGULAR, ""
    i = 1
    while i < len(words):
        w = words[i].upper().strip(",;")
        if w in _KIND_KEYS:
            kind = _KIND_KEYS[w]
            if w == "SHORT" and i + 1 < len(words) and words[i + 1].upper().strip(",;") == "TIME":
                i += 1
        elif w in _TRAFFIC_KEYS:
            traffic = "routine"
            nxt = words[i + 1].upper().strip(",;") if i + 1 < len(words) else ""
            if nxt in _PREC_KEYS:
                traffic = _PREC_KEYS[nxt]
                i += 1
        elif len(w) > 1 and w in _PREC_KEYS:         # the word by itself: PRIORITY means priority traffic
            traffic = _PREC_KEYS[w]
        else:
            break
        i += 1
    return call, kind, traffic, " ".join(words[i:])


# ---- what is kept ----------------------------------------------------------------------------------------
@dataclass
class Member:
    call: str
    name: str = ""


@dataclass
class Net:
    name: str
    freq: int = 0                        # Hz, the usual frequency (0 = not said)
    mode: str = ""
    members: list = field(default_factory=list)      # [Member], the stations usually on it
    uid: str = ""

    def __post_init__(self):
        self.uid = self.uid or uuid.uuid4().hex[:12]
        self.members = [m if isinstance(m, Member) else Member(str(m.get("call", "")), str(m.get("name", "")))
                        for m in self.members if isinstance(m, (Member, dict))]

    def member_name(self, call: str) -> str:
        want = base_call(call)
        return next((m.name for m in self.members if base_call(m.call) == want), "")

    def members_text(self) -> str:
        """One member a line, "CALLSIGN NAME", as the form for a net shows them."""
        return "\n".join(f"{m.call} {m.name}".strip() for m in self.members)

    def set_members_text(self, text: str) -> None:
        """Members as typed: one a line (or separated by commas), a callsign and after it a name."""
        seen, out = set(), []
        for part in re.split(r"[\n,;]+", text or ""):
            words = part.split()
            if not words:
                continue
            call = words[0].upper()
            if base_call(call) not in seen:
                seen.add(base_call(call))
                out.append(Member(call, " ".join(words[1:])[:24]))
        self.members = out


@dataclass
class CheckIn:
    call: str
    when: float
    name: str = ""
    kind: str = REGULAR
    traffic: str = ""                    # "" = none listed, or one of PRECEDENCES
    remarks: str = ""
    out: float = 0.0                     # when it checked out (0 = still in)

    def words(self) -> str:
        """"mobile, with PRIORITY traffic" / "short time" / ""."""
        parts = [] if self.kind == REGULAR else [KIND_WORDS[self.kind].lower()]
        if self.traffic:
            parts.append(f"with {self.traffic.upper()} traffic")
        return ", ".join(parts)


@dataclass
class LogLine:
    when: float
    frm: str
    to: str
    text: str


@dataclass
class Session:
    net: str                             # the net's uid
    name: str                            # its name when the session was run
    control: str                         # net control's callsign
    started: float
    freq: int = 0
    mode: str = ""
    ended: float = 0.0                   # 0 = still running
    checkins: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    uid: str = ""

    def __post_init__(self):
        self.uid = self.uid or uuid.uuid4().hex[:12]

    @property
    def running(self) -> bool:
        return not self.ended

    def find(self, call: str) -> CheckIn | None:
        want = base_call(tidy_call(call))
        return next((c for c in self.checkins if base_call(c.call) == want), None)

    def counts(self) -> dict:
        """How many checked in, how many of them are still in, and how many listed traffic."""
        return {"in": len(self.checkins), "here": sum(1 for c in self.checkins if not c.out),
                "traffic": sum(1 for c in self.checkins if c.traffic)}

    def where(self) -> str:
        return f"{self.freq / 1e6:.4f} MHz {self.mode}".strip() if self.freq else ""


def _session_from(d: dict) -> Session | None:
    try:
        s = Session(net=str(d.get("net") or ""), name=str(d["name"]), control=str(d.get("control") or ""),
                    started=float(d["started"]), freq=int(d.get("freq") or 0), mode=str(d.get("mode") or ""),
                    ended=float(d.get("ended") or 0.0), uid=str(d.get("uid") or ""))
        for c in d.get("checkins") or []:
            s.checkins.append(CheckIn(call=str(c["call"]), when=float(c["when"]), name=str(c.get("name") or ""),
                                      kind=c.get("kind") if c.get("kind") in KINDS else REGULAR,
                                      traffic=c.get("traffic") if c.get("traffic") in PRECEDENCES else "",
                                      remarks=str(c.get("remarks") or ""), out=float(c.get("out") or 0.0)))
        for ln in d.get("lines") or []:
            s.lines.append(LogLine(float(ln["when"]), str(ln.get("frm") or ""), str(ln.get("to") or ""),
                                   str(ln.get("text") or "")))
        return s
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


class Book:
    """The nets and their sessions, kept in nets.json."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else config.data_dir() / "nets.json"
        self.nets: list[Net] = []
        self.sessions: list[Session] = []            # oldest first
        self.load()

    # ---- storage -----------------------------------------------------------------------------------------
    def load(self) -> None:
        data = config.load_json(self.path, {})
        data = data if isinstance(data, dict) else {}
        self.nets, self.sessions = [], []
        for d in data.get("nets") or []:
            try:
                self.nets.append(Net(name=str(d["name"]), freq=int(d.get("freq") or 0), mode=str(d.get("mode") or ""),
                                     members=list(d.get("members") or []), uid=str(d.get("uid") or "")))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        for d in data.get("sessions") or []:
            s = _session_from(d) if isinstance(d, dict) else None
            if s is not None:
                self.sessions.append(s)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        del self.sessions[:-KEEP_SESSIONS]
        config.save_json(self.path, {"nets": [asdict(n) for n in self.nets],
                                     "sessions": [asdict(s) for s in self.sessions]})

    # ---- nets ----------------------------------------------------------------------------------------------
    def net(self, uid: str) -> Net | None:
        return next((n for n in self.nets if n.uid == uid), None)

    def add_net(self, name: str, freq: int = 0, mode: str = "", members_text: str = "") -> Net:
        name = " ".join((name or "").split()).upper()
        if not name:
            raise NetError("Give the net a name.")
        if any(n.name == name for n in self.nets):
            raise NetError(f"There is already a net called {name}.")
        n = Net(name, int(freq or 0), mode or "")
        n.set_members_text(members_text)
        self.nets.append(n)
        self.save()
        return n

    def change_net(self, net: Net, name: str, freq: int = 0, mode: str = "", members_text: str = "") -> Net:
        name = " ".join((name or "").split()).upper()
        if not name:
            raise NetError("Give the net a name.")
        if any(n.name == name and n is not net for n in self.nets):
            raise NetError(f"There is already a net called {name}.")
        net.name, net.freq, net.mode = name, int(freq or 0), mode or ""
        net.set_members_text(members_text)
        self.save()
        return net

    def remove_net(self, net: Net) -> None:
        """The net goes; the sessions it was run in stay (they are the record)."""
        if self.active() is not None and self.active().net == net.uid:
            raise NetError("That net is running: END NET first.")
        self.nets.remove(net)
        self.save()

    # ---- sessions ------------------------------------------------------------------------------------------
    def active(self) -> Session | None:
        return next((s for s in reversed(self.sessions) if s.running), None)

    def last_session(self, net: Net | None = None) -> Session | None:
        """The newest session (of that net, if one is named), running or ended."""
        return next((s for s in reversed(self.sessions) if net is None or s.net == net.uid), None)

    def start(self, net: Net, control: str, now: float, freq: int = 0, mode: str = "") -> Session:
        control = tidy_call(control)
        if not control:
            raise NetError("Net control is this station: set your callsign in SETUP > STATION first.")
        running = self.active()
        if running is not None:
            raise NetError(f"{running.name} is still running: END NET first.")
        s = Session(net=net.uid, name=net.name, control=control, started=float(now),
                    freq=int(freq or net.freq or 0), mode=(mode if freq else net.mode) or mode or "")
        self.sessions.append(s)
        self.save()
        return s

    def end(self, session: Session, now: float) -> None:
        if session.running:
            session.ended = float(now)
            self.save()

    def check_in(self, session: Session, call: str, now: float, name: str = "", kind: str = REGULAR,
                 traffic: str = "", remarks: str = "") -> tuple:
        """A station checks in. Returns (its entry, what happened): "new"; "again" when it was
        already in (what is given now is added to what is there: a kind other than regular, traffic,
        a remark); "back" when it had checked out and is back."""
        call = tidy_call(call)
        if not looks_like_call(call):
            raise NetError(f"{call or 'That'} does not look like a callsign.")
        if not session.running:
            raise NetError("That net has ended.")
        kind = kind if kind in KINDS else REGULAR
        traffic = traffic if traffic in PRECEDENCES else ""
        c = session.find(call)
        if c is None:
            c = CheckIn(call, float(now), " ".join((name or "").split())[:24], kind, traffic, remarks.strip())
            session.checkins.append(c)
            what = "new"
        else:
            what = "again"
            if c.out:                                # the earlier going and this coming back stay on the record
                session.lines.append(LogLine(c.out, c.call, session.control, "Checked out"))
                session.lines.append(LogLine(float(now), c.call, session.control, "Checked back in"))
                c.out, what = 0.0, "back"
            if kind != REGULAR:
                c.kind = kind
            if traffic:
                c.traffic = traffic
            if remarks.strip():
                c.remarks = "; ".join(x for x in (c.remarks, remarks.strip()) if x)
            if name and not c.name:
                c.name = name
        self.save()
        return c, what

    def check_out(self, session: Session, call: str, now: float) -> CheckIn:
        c = session.find(call)
        if c is None:
            raise NetError(f"{tidy_call(call)} has not checked in.")
        if not c.out:
            c.out = float(now)
            self.save()
        return c

    def remove_checkin(self, session: Session, call: str) -> None:
        """A check-in typed by mistake: gone, as if it had not been."""
        c = session.find(call)
        if c is not None:
            session.checkins.remove(c)
            self.save()

    def log(self, session: Session, now: float, frm: str, to: str, text: str) -> LogLine:
        text = " ".join((text or "").split())
        if not text:
            raise NetError("A log line needs a few words.")
        ln = LogLine(float(now), (frm or "").strip().upper() or session.control,
                     (to or "").strip().upper() or session.control, text)
        session.lines.append(ln)
        self.save()
        return ln

    def learn_members(self, net: Net, session: Session) -> int:
        """Add the stations that checked in to a session to the net's usual members. Returns how many were new."""
        have = {base_call(m.call) for m in net.members}
        new = [c for c in session.checkins if base_call(c.call) not in have]
        net.members += [Member(c.call, c.name) for c in new]
        if new:
            self.save()
        return len(new)

    def sessions_between(self, start: float, end: float) -> list:
        """The sessions any part of which falls in that time (a running one lasts until `end`)."""
        return [s for s in self.sessions if s.started < end and (s.ended or end) > start]


# ---- the ICS-309 communications log --------------------------------------------------------------------------
@dataclass
class Row:
    when: float
    frm: str
    to: str
    text: str
    source: str = "net"                  # "net" | "mail" | "aprs"


def session_rows(s: Session) -> list:
    """Everything a session holds, as log rows: the opening, each check-in and check-out, the lines
    net control typed, the closing."""
    rows = [Row(s.started, s.control, "NET", f"{s.name} opened" + (f" on {s.where()}" if s.where() else "")
                + f". Net control: {s.control}.")]
    for c in s.checkins:
        text = "Checked in" + (f" ({c.name})" if c.name else "") + (f", {c.words()}" if c.words() else "") \
            + (f". {c.remarks}" if c.remarks else "")
        rows.append(Row(c.when, c.call, s.control, text))
        if c.out:
            rows.append(Row(c.out, c.call, s.control, "Checked out"))
    rows += [Row(ln.when, ln.frm, ln.to, ln.text) for ln in s.lines]
    if s.ended:
        n = s.counts()
        rows.append(Row(s.ended, s.control, "NET", f"{s.name} closed. {n['in']} checked in, {n['traffic']} with "
                                                   "traffic."))
    return rows


def mail_rows(box, start: float, end: float, kind: str = "Winlink") -> list:
    """The mail of a mailbox (the MSG page's, or direct mail's) sent or received in that time, as log
    rows. Only reads: `box.list("inbox")` and `box.list("sent")`. The time is the one written in the
    message (when it was composed), which is all a stored message says."""
    rows = []
    for folder, way in (("inbox", "received"), ("sent", "sent")):
        try:
            entries = box.list(folder)
        except Exception:                            # a mailbox that cannot be read adds nothing
            continue
        for e in entries:
            when = e.date.timestamp() if getattr(e, "date", None) else None
            if when is None or not start <= when < end:
                continue
            files = f" [{len(e.attachments)} file{'s' if len(e.attachments) != 1 else ''}]" if e.attachments else ""
            rows.append(Row(when, e.sender, ", ".join(e.to), f"{kind} mail {way}: {e.subject}{files}", "mail"))
    return rows


def aprs_rows(mail, me: str, start: float, end: float) -> list:
    """APRS messages to and from this station (the program's list of them) in that time, as log rows."""
    rows = []
    for m in mail or []:
        try:
            when, call, text = float(m["when"]), str(m["call"]), str(m["text"])
        except (KeyError, TypeError, ValueError):
            continue
        if not start <= when < end:
            continue
        net = " (by the internet feed)" if m.get("via", "radio") != "radio" else ""
        if m.get("dir") == "in":
            rows.append(Row(when, call, me, f"APRS message{net}: {text}", "aprs"))
        else:
            rows.append(Row(when, me, call, f"APRS message: {text}", "aprs"))
    return rows


def _zone(zone):
    return None if zone == LOCAL else (zone or timezone.utc)


def wall(ts: float, zone=None) -> datetime:
    """The date and time a clock shows at that moment: UTC (zone None), this computer's zone
    (LOCAL), or a zone given."""
    z = _zone(zone)
    return datetime.fromtimestamp(ts).astimezone() if z is None else datetime.fromtimestamp(ts, z)


def zone_name(zone=None) -> str:
    return "UTC" if zone is None or zone is timezone.utc else "local time"


def day_bounds(now: float, zone=None) -> tuple:
    """The start and end (seconds) of the day that moment falls in, on that clock."""
    w = wall(now, zone)
    start = w.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


@dataclass
class Ics309:
    """One communications log, ready to be written."""
    incident: str                        # box 1
    start: float                         # box 2: the operational period
    end: float
    net: str                             # box 3: the net's name, or the station's position
    operator: str                        # box 4: name and callsign
    rows: list                           # box 5, in time order
    prepared: float                      # box 7
    zone: object = None                  # the clock the times are written on (None = UTC)

    def period(self) -> str:
        a, b = wall(self.start, self.zone), wall(self.end, self.zone)
        return f"{a:%Y-%m-%d %H:%M} to {b:%Y-%m-%d %H:%M} {zone_name(self.zone)}"

    def prepared_text(self) -> str:
        return f"{wall(self.prepared, self.zone):%Y-%m-%d %H:%M} {zone_name(self.zone)}"

    def days(self) -> bool:
        """Does the log run over more than one calendar day (the date is then shown with the times)?"""
        dates = {wall(r.when, self.zone).date() for r in self.rows}
        return len(dates) > 1

    # ---- plain text ------------------------------------------------------------------------------------------
    def text(self, width: int = 84) -> str:
        out = ["ICS 309   COMMUNICATIONS LOG", "",
               f"1. Incident name:       {self.incident}",
               f"2. Operational period:  {self.period()}",
               f"3. Radio net name:      {self.net}",
               f"4. Radio operator:      {self.operator}", "",
               f"5. Communications log (times are {zone_name(self.zone)})",
               f"{'TIME':<6}{'FROM':<12}{'TO':<12}MESSAGE", "-" * width]
        room = max(20, width - 30)
        day, dated = None, self.days()
        for r in self.rows:
            w = wall(r.when, self.zone)
            if dated and w.date() != day:
                day = w.date()
                out.append(f"      ---- {day.isoformat()} ----")
            frm, to = r.frm[:11], r.to[:11]
            lines = textwrap.wrap(r.text, room) or [""]
            out.append(f"{w:%H%M}  {frm:<12}{to:<12}{lines[0]}")
            out += [" " * 30 + more for more in lines[1:]]
        if not self.rows:
            out.append("      (nothing was logged in this period)")
        out += ["-" * width, f"6. Prepared by: {self.operator}",
                f"7. Date and time prepared: {self.prepared_text()}", "8. Page 1 of 1"]
        return "\n".join(out) + "\n"

    # ---- CSV -------------------------------------------------------------------------------------------------
    def csv(self) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\r\n")
        w.writerow(["date", f"time ({zone_name(self.zone)})", "from", "to", "message", "source"])
        for r in self.rows:
            t = wall(r.when, self.zone)
            w.writerow([t.strftime("%Y-%m-%d"), t.strftime("%H:%M"), r.frm, r.to, r.text, r.source])
        return buf.getvalue()

    # ---- HTML, laid out like the form, for printing ----------------------------------------------------------------
    def html(self) -> str:
        e = html.escape
        body, day, dated = [], None, self.days()
        for r in self.rows:
            w = wall(r.when, self.zone)
            if dated and w.date() != day:
                day = w.date()
                body.append(f'<tr class="day"><td colspan="4">{day.isoformat()}</td></tr>')
            body.append(f"<tr><td>{w:%H%M}</td><td>{e(r.frm)}</td><td>{e(r.to)}</td><td>{e(r.text)}</td></tr>")
        if not self.rows:
            body.append('<tr><td colspan="4">Nothing was logged in this period.</td></tr>')
        return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>ICS 309 Communications Log: {e(self.incident)}</title>
<style>
@page {{ margin: 12mm; }}
body {{ font-family: Arial, Helvetica, sans-serif; font-size: 10.5pt; color: #000; background: #fff; margin: 12px; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border: 1px solid #000; padding: 3px 6px; vertical-align: top; text-align: left; }}
.box small {{ display: block; font-size: 8pt; font-weight: bold; }}
.title {{ font-size: 15pt; font-weight: bold; text-align: center; }}
thead th {{ background: #ddd; font-size: 9pt; }}
thead {{ display: table-header-group; }}
tr {{ page-break-inside: avoid; }}
tr.day td {{ background: #eee; font-weight: bold; text-align: center; }}
.log td:nth-child(1) {{ width: 4em; white-space: nowrap; }}
.log td:nth-child(2), .log td:nth-child(3) {{ width: 9em; }}
</style></head><body>
<table class="box">
<tr><td class="title" rowspan="2">COMMUNICATIONS LOG<br><span style="font-size:9pt">ICS 309</span></td>
<td><small>1. Incident Name</small>{e(self.incident)}</td>
<td><small>2. Operational Period (Date / Time)</small>{e(self.period())}</td></tr>
<tr><td><small>3. Radio Net Name (for NCOs) or Position / Tactical Call</small>{e(self.net)}</td>
<td><small>4. Radio Operator (Name, Call Sign)</small>{e(self.operator)}</td></tr>
</table>
<table class="log">
<thead><tr><th colspan="4">5. COMMUNICATIONS LOG (times are {e(zone_name(self.zone))})</th></tr>
<tr><th>Time</th><th>FROM<br>Call Sign / ID</th><th>TO<br>Call Sign / ID</th><th>Message</th></tr></thead>
<tbody>
{chr(10).join(body)}
</tbody></table>
<table class="box">
<tr><td><small>6. Prepared By (Name, Call Sign)</small>{e(self.operator)}</td>
<td><small>7. Date &amp; Time Prepared</small>{e(self.prepared_text())}</td>
<td><small>8.</small>Page 1 of 1</td></tr>
</table>
</body></html>
"""

    # ---- the three files ------------------------------------------------------------------------------------------
    def file_stem(self) -> str:
        name = re.sub(r"[^A-Za-z0-9]+", "-", self.net or self.incident).strip("-")[:30] or "log"
        return f"ICS-309-{name}-{datetime.fromtimestamp(self.prepared, timezone.utc):%Y%m%d-%H%M%S}"

    def write(self, folder: Path | str) -> dict:
        """Write the log into that folder as .html, .txt and .csv. Returns {"html": path, ...}.
        OSError if it cannot be written."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        stem = self.file_stem()
        made = {}
        for ext, text in (("html", self.html()), ("txt", self.text()), ("csv", self.csv())):
            path = folder / f"{stem}.{ext}"
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            made[ext] = path
        return made


def ics309(sessions, other_rows, start: float, end: float, prepared: float, station: str, operator_name: str = "",
           incident: str = "", zone=None) -> Ics309:
    """The communications log for those sessions and the other traffic handed in, in time order.
    For one session give [session] and its own start and end; for a day, the day's sessions and
    bounds. Rows outside the period are left out (a session that began earlier still shows its
    part in the period)."""
    station = tidy_call(station)
    rows = [r for s in sessions for r in session_rows(s)] + list(other_rows or [])
    rows = [r for r in rows if start <= r.when <= end]
    rows.sort(key=lambda r: r.when)                  # stable: rows of the same moment keep their order
    names = list(dict.fromkeys(s.name for s in sessions))
    net = ", ".join(names) if names else f"STATION {station}".strip()
    who = ", ".join(x for x in (" ".join((operator_name or "").split()), station) if x)
    return Ics309(incident=" ".join((incident or "").split()) or net, start=start, end=end, net=net, operator=who,
                  rows=rows, prepared=prepared, zone=zone)
