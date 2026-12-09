"""Contests, and contacts from or to parks and summits (no Qt).

An EVENT is a kind of operating with an exchange of its own: what this station sends, what it is
given back, what counts as working the same station twice, and how a simple score is counted.
A SESSION is one outing under an event: its name, this station's side of the exchange, the next
serial number and which log entries belong to it. Sessions are kept in `contests.json` in the data
folder; the contacts themselves are ordinary log entries (`logbook.Qso`) whose `extra` carries the
exchange under ADIF's own field names, so they show on the LOG page and upload like any other.

THE SCORES ARE SIMPLIFICATIONS. Every real contest has rules of its own (points by distance or by
continent, multipliers per band or per mode, bonus points, power multipliers); what is counted here
is the common shape of each kind, enough to see how the day is going. The sponsor's own log checker
works the real score out from the Cabrillo file. Each event's docstring says what it leaves out.

Park references look like US-1234 (older ones K-1234), summit references like W4K/EC-001. Only the
shape is checked: no list of parks or summits is kept here.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import __version__, config, dxcc
from .geo import band_for
from .logbook import Qso, adif_header, adif_record
from .lotw import mode_group

# ---- park and summit references ------------------------------------------------------------------
_PARK = re.compile(r"^(?=[A-Z0-9]*[A-Z])[A-Z0-9]{1,4}-\d{4,5}$")
_SUMMIT = re.compile(r"^(?=[A-Z0-9]*[A-Z])[A-Z0-9]{1,4}/[A-Z]{2}-\d{3}$")
PARK_LIKE, SUMMIT_LIKE = "US-1234", "W4K/EC-001"
POTA, SOTA = "POTA", "SOTA"
POTA_NEEDS, SOTA_NEEDS = 10, 4              # contacts in one UTC day for an activation to count


def is_park(text: str) -> bool:
    return bool(_PARK.match((text or "").strip().upper()))


def is_summit(text: str) -> bool:
    return bool(_SUMMIT.match((text or "").strip().upper()))


def ref_kind(text: str) -> str:
    """POTA for a park reference, SOTA for a summit reference, "" for neither."""
    return POTA if is_park(text) else (SOTA if is_summit(text) else "")


def refs(text: str, kind: str = "") -> list[str]:
    """The references in what was typed ("us-1234, US-5678"), tidied, each once. `kind` POTA or SOTA
    asks for that sort only; "" takes either, but not both together. ValueError says which word is
    not a reference."""
    out: list[str] = []
    for word in re.split(r"[\s,;]+", (text or "").strip().upper()):
        if not word:
            continue
        found = ref_kind(word)
        if not found or (kind and found != kind):
            if kind == POTA:
                raise ValueError(f"{word} is not a park reference: they look like {PARK_LIKE}")
            if kind == SOTA:
                raise ValueError(f"{word} is not a summit reference: they look like {SUMMIT_LIKE}")
            raise ValueError(f"{word} is neither a park ({PARK_LIKE}) nor a summit ({SUMMIT_LIKE}) reference")
        if word not in out:
            out.append(word)
    if len({ref_kind(r) for r in out}) > 1:
        raise ValueError("Parks and summits cannot be mixed in one box")
    if len(out) > 1 and ref_kind(out[0]) == SOTA:
        raise ValueError("One summit at a time")
    return out


# ---- small helpers ---------------------------------------------------------------------------------
def band(q) -> str:
    return band_for(int(q.freq)) or f"{q.freq / 1e6:.3f}MHz"


def day(ts: float) -> str:
    """The UTC day of a time, as 20261208."""
    return time.strftime("%Y%m%d", time.gmtime(ts))


def _x(q, key: str) -> str:
    return str((q.extra or {}).get(key, "") or "")


def _each(text: str) -> list[str]:
    return [w for w in text.split(",") if w]


def plausible_call(text: str) -> bool:
    """Could this be a callsign? Letters and figures (and a stroke), at least one of each."""
    t = (text or "").strip().upper()
    return bool(re.match(r"^(?=.*[A-Z])(?=.*\d)[A-Z0-9]+(/[A-Z0-9]+){0,2}$", t)) and 3 <= len(t) <= 14


class Problem(ValueError):
    """Something typed into a box will not do. `box` is the key of the box."""

    def __init__(self, box: str, text: str):
        super().__init__(text)
        self.box = box


@dataclass(frozen=True)
class Box:
    """One thing that is typed: part of this station's exchange, or of the other station's."""
    key: str
    caption: str
    kind: str = "text"              # serial | class | section | zone | text | park | summit | ref
    required: bool = True
    width: int = 84
    length: int = 12
    hint: str = ""

    def clean(self, text: str) -> str:
        """What was typed, tidied; Problem if it will not do."""
        t = (text or "").strip().upper()
        if not t:
            if self.required:
                raise Problem(self.key, f"Fill in {self.caption}.")
            return ""
        try:
            if self.kind == "serial":
                if not t.isdigit() or not 0 < int(t) < 100000:
                    raise ValueError(f"{self.caption} is a number, such as 12")
                return str(int(t))
            if self.kind == "class":
                if not re.match(r"^\d{1,2}[A-F]$", t):
                    raise ValueError(f"{self.caption} is transmitters and a letter A to F, such as 3A")
                return t
            if self.kind == "section":
                if not re.match(r"^[A-Z]{2,3}$", t):
                    raise ValueError(f"{self.caption} is two or three letters, such as KY (DX for stations abroad)")
                return t
            if self.kind == "zone":
                if not t.isdigit() or not 1 <= int(t) <= 40:
                    raise ValueError(f"{self.caption} is a CQ zone, 1 to 40")
                return str(int(t))
            if self.kind == "park":
                return ",".join(refs(t, POTA))
            if self.kind == "summit":
                return ",".join(refs(t, SOTA))
            if self.kind == "ref":
                return ",".join(refs(t))
            if len(t) > self.length or not re.match(r"^[A-Z0-9/ -]+$", t):
                raise ValueError(f"{self.caption}: letters and figures only, {self.length} at most")
            return " ".join(t.split())
        except Problem:
            raise
        except ValueError as e:
            raise Problem(self.key, str(e) + ".") from None


class Station:
    """This station, for the scores that need to know where it is."""

    def __init__(self, call: str = "", countries: dxcc.Countries | None = None):
        self.call = (call or "").strip().upper()
        self.countries = countries if countries is not None else dxcc.load()
        self.mine = self.countries.lookup(self.call) if self.call else None

    def entity(self, call: str):
        return self.countries.lookup(call)

    def zone(self, call: str) -> int:
        e = self.entity(call)
        return e.cq if e else 0


# ---- the kinds of event -----------------------------------------------------------------------------
class Event:
    key = ""
    name = ""
    about = ""
    default_name = ""               # what a new session is called until the operator says otherwise
    mine: tuple = ()                # Boxes: this station's side, set when the session starts
    theirs: tuple = ()              # Boxes: what the other station gives
    rst = True                      # signal reports are exchanged
    serial = False                  # a serial number is sent, counting up
    cabrillo = True                 # there is a contest sponsor to send a Cabrillo file to
    multiplies = False              # the score is points times multipliers
    mult_word = ""                  # what the "NEW" things are called
    messages: tuple = ()            # ((caption, text), ...) for F1 to F8

    # -- what goes on the air, and into the log entry ------------------------------------------------
    def exch(self, mine: dict, nr: int) -> str:
        """This station's exchange without the report: what {EXCH} stands for."""
        return " ".join(mine.get(b.key, "") for b in self.mine if mine.get(b.key)).replace(",", " ")

    def sent(self, mine: dict, rst: str, nr: int) -> str:
        return " ".join(x for x in (rst if self.rst else "", self.exch(mine, nr)) if x)

    def park(self, mine: dict) -> str:
        """This station's park or summit: what {PARK} stands for."""
        return ""

    def extra(self, name: str, mine: dict, nr: int, theirs: dict) -> dict:
        """The exchange as ADIF fields, for the log entry's `extra`."""
        return {}

    def rcvd_text(self, q) -> str:
        """What the other station gave, for the list of contacts."""
        return _x(q, "srx_string")

    def note(self, q) -> str:
        """A few words for the log entry's NOTES, so the LOG page shows what kind of contact it was."""
        return ""

    # -- duplicates and score -------------------------------------------------------------------------
    def dupe_key(self, q) -> tuple:
        return (q.call.upper(), band(q), mode_group(q.mode))

    def points(self, q, st: Station) -> int:
        return 1

    def mults(self, q, st: Station) -> list:
        """[(what makes it one, what to call it)]: things worth a NEW mark."""
        return []

    def progress(self, rows, now: float) -> str:
        """A line of its own under the score (how far an activation has got), or ""."""
        return ""

    def guess(self, call: str, st: Station) -> dict:
        """What the other station will most likely give, from its callsign alone: {box key: text}.
        Offered in the box; whatever the operator types instead stands."""
        return {}

    # -- Cabrillo columns --------------------------------------------------------------------------------
    def cab(self, q) -> tuple[list, list]:
        return [q.rst_sent, _x(q, "stx_string")], [q.rst_rcvd, _x(q, "srx_string")]


def _by_mode(q) -> int:
    return 1 if mode_group(q.mode) == "PHONE" else 2


class General(Event):
    """Signal report and serial number, the exchange of most small contests. A station counts once on
    each band in each of CW, phone and digital. One point a contact; each country counts once a band
    as a multiplier. (Real contests differ: points by continent or distance, other multipliers.)"""
    key, name = "general", "GENERAL CONTEST"
    about = "Signal report and serial number (599 001). Works for most small contests."
    default_name = "CONTEST"
    theirs = (Box("nr", "NR RCVD", "serial", width=76, length=5),)
    serial, multiplies, mult_word = True, True, "COUNTRIES"
    messages = (("CQ", "CQ TEST {MYCALL} {MYCALL}"), ("EXCH", "{CALL} {RST} {NR}"), ("TU", "TU {MYCALL}"),
                ("MY CALL", "{MYCALL}"), ("HIS CALL", "{CALL}"), ("AGN?", "AGN?"), ("NR?", "NR?"), ("QRL?", "QRL?"))

    def exch(self, mine, nr):
        return f"{nr:03d}"

    def extra(self, name, mine, nr, theirs):
        return {"contest_id": name, "stx": str(nr), "srx": theirs.get("nr", "")}

    def rcvd_text(self, q):
        return _x(q, "srx").zfill(3) if _x(q, "srx") else ""

    def note(self, q):
        return f"NR {int(_x(q, 'stx') or 0):03d} / {self.rcvd_text(q)}"

    def mults(self, q, st):
        e = st.entity(q.call)
        return [(("c", band(q), e.counts_as), f"{e.counts_as} ON {band(q)}")] if e else []

    def cab(self, q):
        return [q.rst_sent, _x(q, "stx")], [q.rst_rcvd, _x(q, "srx")]


class FieldDay(Event):
    """Class and section, as in ARRL Field Day and Winter Field Day: no signal report. A station counts
    once on each band in each of CW, phone and digital. Phone is one point, CW and digital two.
    (Left out: the power multiplier and the bonus points, which the entry form asks for.)"""
    key, name = "fieldday", "FIELD DAY STYLE"
    about = "Class and section (3A KY), no signal report. Field Day, Winter Field Day."
    default_name = "ARRL-FD"
    mine = (Box("class", "MY CLASS", "class", length=3, hint="3A"), Box("section", "MY SECTION", "section", length=3, hint="KY"))
    theirs = (Box("class", "CLASS", "class", width=70, length=3), Box("section", "SECTION", "section", width=76, length=3))
    rst, mult_word = False, "SECTIONS"
    messages = (("CQ", "CQ FD {MYCALL} {MYCALL}"), ("EXCH", "{CALL} {EXCH}"), ("TU", "TU {MYCALL} FD"),
                ("MY CALL", "{MYCALL}"), ("HIS CALL", "{CALL}"), ("AGN?", "AGN?"), ("SECT?", "SECT?"), ("QRL?", "QRL?"))

    def extra(self, name, mine, nr, theirs):
        return {"contest_id": name, "class": theirs.get("class", ""), "arrl_sect": theirs.get("section", ""),
                "stx_string": self.exch(mine, nr),
                "srx_string": " ".join(x for x in (theirs.get("class", ""), theirs.get("section", "")) if x)}

    def note(self, q):
        return f"FD {_x(q, 'srx_string')}"

    def points(self, q, st):
        return _by_mode(q)

    def mults(self, q, st):
        s = _x(q, "arrl_sect")
        return [(("sect", s), f"SECTION {s}")] if s else []

    def cab(self, q):
        return _x(q, "stx_string").split(), [_x(q, "class"), _x(q, "arrl_sect")]


class QsoParty(Event):
    """Report and a place: a state, province or county, as the party's rules spell it. A station counts
    once on each band in each of CW, phone and digital, and again from another place (a mobile in the
    next county). Phone one point, CW and digital two; each different place is a multiplier.
    (Real parties differ: some count multipliers per band or per mode, many add bonus stations.)"""
    key, name = "qsoparty", "STATE QSO PARTY STYLE"
    about = "Signal report and a state, province or county (59 KY). State and regional QSO parties."
    default_name = "QSO-PARTY"
    mine = (Box("place", "MY STATE OR COUNTY", "text", length=8, hint="KY or the county's letters"),)
    theirs = (Box("place", "STATE / COUNTY", "text", width=110, length=8),)
    multiplies, mult_word = True, "PLACES"
    messages = (("CQ", "CQ QP {MYCALL} {MYCALL}"), ("EXCH", "{CALL} {RST} {EXCH}"), ("TU", "TU {MYCALL}"),
                ("MY CALL", "{MYCALL}"), ("HIS CALL", "{CALL}"), ("AGN?", "AGN?"), ("QTH?", "QTH?"), ("QRL?", "QRL?"))

    def extra(self, name, mine, nr, theirs):
        return {"contest_id": name, "stx_string": self.exch(mine, nr), "srx_string": theirs.get("place", "")}

    def note(self, q):
        return f"QP {_x(q, 'srx_string')}"

    def dupe_key(self, q):
        return super().dupe_key(q) + (_x(q, "srx_string"),)

    def points(self, q, st):
        return _by_mode(q)

    def mults(self, q, st):
        s = _x(q, "srx_string")
        return [(("place", s), s)] if s else []


class Dx(Event):
    """Report and CQ zone, as in CQ World Wide. A station counts once a band in each mode group. A
    contact with this station's own country scores nothing (it still counts for multipliers), one on
    the same continent scores one, one on another continent three; each zone and each country counts
    once a band as a multiplier. (Left out: CQ WW's two points between North American countries; the
    zone of a big country is taken from what the station sends, as it should be.)"""
    key, name = "dx", "DX CONTEST STYLE"
    about = "Signal report and CQ zone (599 05). CQ World Wide and contests like it."
    default_name = "CQ-WW"
    mine = (Box("zone", "MY CQ ZONE", "zone", length=2, hint="1 to 40"),)
    theirs = (Box("zone", "ZONE", "zone", width=64, length=2),)
    multiplies, mult_word = True, "ZONES + COUNTRIES"
    messages = (("CQ", "CQ TEST {MYCALL} {MYCALL}"), ("EXCH", "{CALL} {RST} {EXCH}"), ("TU", "TU {MYCALL}"),
                ("MY CALL", "{MYCALL}"), ("HIS CALL", "{CALL}"), ("AGN?", "AGN?"), ("ZONE?", "ZONE?"), ("QRL?", "QRL?"))

    def exch(self, mine, nr):
        return f"{int(mine.get('zone') or 0):02d}"

    def extra(self, name, mine, nr, theirs):
        z = theirs.get("zone", "")
        return {"contest_id": name, "stx_string": self.exch(mine, nr), "srx_string": z.zfill(2) if z else "", "cqz": z}

    def note(self, q):
        return f"ZONE {_x(q, 'srx_string')}"

    def guess(self, call, st):
        z = st.zone(call)
        return {"zone": str(z)} if z else {}

    def points(self, q, st):
        e = st.entity(q.call)
        if e is None or st.mine is None:
            return 1
        if e.counts_as == st.mine.counts_as:
            return 0
        return 1 if e.continent == st.mine.continent else 3

    def mults(self, q, st):
        out = []
        z = _x(q, "cqz")
        if z:
            out.append((("z", band(q), z), f"ZONE {z} ON {band(q)}"))
        e = st.entity(q.call)
        if e:
            out.append((("c", band(q), e.counts_as), f"{e.counts_as} ON {band(q)}"))
        return out


class PotaActivation(Event):
    """Parks on the Air, from a park (or from several at once). The other station's park, when it is in
    one too, makes it park-to-park. A station counts again on another band, in another mode group, on
    another UTC day, or from another park. An activation counts with ten contacts in one UTC day."""
    key, name = "pota", "POTA ACTIVATION"
    about = "You are in a park (Parks on the Air). Their park too, when it is park-to-park."
    default_name = "POTA"
    mine = (Box("park", "MY PARK (SEVERAL: COMMAS)", "park", length=40, hint=PARK_LIKE),)
    theirs = (Box("park", "THEIR PARK (P2P)", "park", required=False, width=130, length=24),)
    cabrillo, mult_word = False, "PARK TO PARK"
    messages = (("CQ", "CQ POTA DE {MYCALL} {MYCALL} K"), ("REPORT", "{CALL} UR {RST} {RST} BK"),
                ("TU", "TU 73 DE {MYCALL}"), ("MY CALL", "{MYCALL}"), ("HIS CALL", "{CALL}"), ("AGN?", "AGN?"),
                ("PARK", "PARK {PARK}"), ("QRL?", "QRL?"))
    sig, mine_key, needs, what = POTA, "my_pota_ref", POTA_NEEDS, "pota_ref"

    def park(self, mine):
        return (mine.get(self.mine[0].key) or "").replace(",", " ")

    def exch(self, mine, nr):
        return self.park(mine)

    def sent(self, mine, rst, nr):
        return rst                               # the park is not part of every over

    def extra(self, name, mine, nr, theirs):
        my = mine.get(self.mine[0].key, "")
        out = {"my_sig": self.sig, "my_sig_info": _each(my)[0] if my else "", self.mine_key: my}
        their = theirs.get(self.theirs[0].key, "")
        if their:
            out.update({"sig": self.sig, "sig_info": _each(their)[0], self.what: their})
        return out

    def rcvd_text(self, q):
        return _x(q, self.what).replace(",", " ")

    def note(self, q):
        their = _x(q, self.what)
        return f"{self.sig} {_x(q, self.mine_key)}" + (f" {'P2P' if self.sig == POTA else 'S2S'} {their}" if their else "")

    def dupe_key(self, q):
        return super().dupe_key(q) + (day(q.ts), _x(q, self.what))

    def mults(self, q, st):
        return [(("ref", r), r) for r in _each(_x(q, self.what))]

    def progress(self, rows, now):
        today = len({r.qso.call.upper() for r in rows if day(r.qso.ts) == day(now)}) if self.sig == SOTA \
            else sum(1 for r in rows if not r.dupe and day(r.qso.ts) == day(now))
        what = "STATIONS" if self.sig == SOTA else "CONTACTS"
        if today >= self.needs:
            return f"ACTIVATION COUNTS: {today} {what} TODAY (UTC)"
        return f"{today} OF {self.needs} {what} TODAY (UTC)"


class SotaActivation(PotaActivation):
    """Summits on the Air, from a summit. The other station's summit makes it summit-to-summit. A
    station counts once a UTC day whatever the band (again from another summit); the activation
    counts with four different stations. (The points a summit is worth are not known here.)"""
    key, name = "sota", "SOTA ACTIVATION"
    about = "You are on a summit (Summits on the Air). Their summit too, when it is summit-to-summit."
    default_name = "SOTA"
    mine = (Box("summit", "MY SUMMIT", "summit", length=12, hint=SUMMIT_LIKE),)
    theirs = (Box("summit", "THEIR SUMMIT (S2S)", "summit", required=False, width=130, length=12),)
    mult_word = "SUMMIT TO SUMMIT"
    messages = (("CQ", "CQ SOTA DE {MYCALL} {MYCALL} K"), ("REPORT", "{CALL} UR {RST} {RST} BK"),
                ("TU", "TU 73 DE {MYCALL}"), ("MY CALL", "{MYCALL}"), ("HIS CALL", "{CALL}"), ("AGN?", "AGN?"),
                ("REF", "REF {PARK}"), ("QRL?", "QRL?"))
    sig, mine_key, needs, what = SOTA, "my_sota_ref", SOTA_NEEDS, "sota_ref"

    def dupe_key(self, q):
        return (q.call.upper(), day(q.ts), _x(q, self.what))


class Hunting(Event):
    """Working stations that are in parks or on summits, from anywhere. The reference they give is what
    is logged. The same station at the same reference counts again on another band, in another mode
    group or on another UTC day. (The programs' own rules for hunter and chaser credit differ in
    detail; their websites count from the activator's log, not from this one.)"""
    key, name = "hunt", "POTA / SOTA HUNTING"
    about = "You work stations in parks or on summits. Their reference is logged."
    default_name = "HUNTING"
    theirs = (Box("ref", "THEIR PARK OR SUMMIT", "ref", width=150, length=24),)
    cabrillo, mult_word = False, "REFERENCES"
    messages = (("MY CALL", "{MYCALL}"), ("REPORT", "{CALL} UR {RST} {RST} BK"), ("TU", "TU 73 DE {MYCALL}"),
                ("CALL X2", "{MYCALL} {MYCALL}"), ("HIS CALL", "{CALL}"), ("AGN?", "AGN?"), ("REF?", "REF?"),
                ("QRL?", "QRL?"))

    def sent(self, mine, rst, nr):
        return rst

    def extra(self, name, mine, nr, theirs):
        ref = theirs.get("ref", "")
        if not ref:
            return {}
        kind = ref_kind(_each(ref)[0])
        return {"sig": kind, "sig_info": _each(ref)[0], "pota_ref" if kind == POTA else "sota_ref": ref}

    @staticmethod
    def _ref(q) -> str:
        return _x(q, "pota_ref") or _x(q, "sota_ref")

    def rcvd_text(self, q):
        return self._ref(q).replace(",", " ")

    def note(self, q):
        return f"{_x(q, 'sig')} {self._ref(q)}".strip()

    def dupe_key(self, q):
        return super().dupe_key(q) + (day(q.ts), self._ref(q))

    def mults(self, q, st):
        return [(("ref", r), r) for r in _each(self._ref(q))]


EVENTS: dict[str, Event] = {e.key: e for e in (General(), FieldDay(), QsoParty(), Dx(), PotaActivation(),
                                               SotaActivation(), Hunting())}


# ---- a session ---------------------------------------------------------------------------------------
@dataclass
class Session:
    id: str
    event: str
    name: str
    mine: dict = field(default_factory=dict)         # this station's side of the exchange, by Box key
    serial: int = 1                                  # the next serial number to send
    ids: list = field(default_factory=list)          # the log entries that belong to it
    started: int = 0
    ended: int = 0

    @property
    def kind(self) -> Event:
        return EVENTS[self.event]

    def title(self) -> str:
        own = self.kind.park(self.mine)
        return f"{self.kind.name}: {self.name}" + (f"  {own}" if own and own not in self.name else "")


def clean_mine(event: Event, values: dict) -> dict:
    """This station's side of the exchange as typed, tidied; Problem if a box will not do."""
    return {b.key: b.clean(values.get(b.key, "")) for b in event.mine}


def clean_theirs(event: Event, values: dict) -> dict:
    return {b.key: b.clean(values.get(b.key, "")) for b in event.theirs}


def make_qso(session: Session, call: str, freq: int, mode: str, rst_sent: str, rst_rcvd: str, theirs: dict,
             ts: float) -> Qso:
    """The log entry for a contact of this session (what was given is taken as already tidied)."""
    ev = session.kind
    q = Qso(call.strip().upper(), int(freq), mode, rst_sent if ev.rst else "", rst_rcvd if ev.rst else "",
            ts=int(ts), extra={k: v for k, v in ev.extra(session.name, session.mine, session.serial, theirs).items() if v})
    q.notes = ev.note(q)
    return q


class Store:
    """The sessions, and the messages on the buttons, kept in contests.json."""

    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "contests.json"
        data = config.load_json(self.path, {})
        data = data if isinstance(data, dict) else {}
        self.sessions: list[Session] = []
        for s in data.get("sessions") or []:
            try:
                if s["event"] in EVENTS:
                    self.sessions.append(Session(str(s["id"]), s["event"], str(s.get("name") or ""),
                                                 dict(s.get("mine") or {}), max(1, int(s.get("serial") or 1)),
                                                 [int(i) for i in s.get("ids") or []], int(s.get("started") or 0),
                                                 int(s.get("ended") or 0)))
            except (KeyError, TypeError, ValueError):
                continue                             # one unreadable session does not lose the others
        self.current_id = str(data.get("current") or "")
        self._messages: dict = {k: v for k, v in (data.get("messages") or {}).items() if k in EVENTS}
        self._next = int(data.get("next") or 1)

    def save(self) -> None:
        config.save_json(self.path, {
            "current": self.current_id, "next": self._next, "messages": self._messages,
            "sessions": [{"id": s.id, "event": s.event, "name": s.name, "mine": s.mine, "serial": s.serial,
                          "ids": s.ids, "started": s.started, "ended": s.ended} for s in self.sessions]})

    def get(self, sid: str) -> Session | None:
        return next((s for s in self.sessions if s.id == sid), None)

    def current(self) -> Session | None:
        s = self.get(self.current_id)
        return s if s is not None and not s.ended else None

    def start(self, event: str, name: str, mine: dict, now: float, first: int = 1) -> Session:
        """A new session, made the current one. `mine` as typed: Problem if a box will not do."""
        ev = EVENTS[event]
        s = Session(str(self._next), event, tidy_name(name) or ev.default_name, clean_mine(ev, mine),
                    max(1, int(first)), [], int(now))
        self._next += 1
        self.sessions.append(s)
        self.current_id = s.id
        self.save()
        return s

    def change(self, sid: str, name: str, mine: dict) -> None:
        """Another name, or another exchange of this station's, from now on (contacts already logged
        keep what was sent with them)."""
        s = self.get(sid)
        s.mine = clean_mine(s.kind, mine)
        s.name = tidy_name(name) or s.kind.default_name
        self.save()

    def use(self, sid: str) -> None:
        """Make a session the current one (an ended one is taken up again)."""
        s = self.get(sid)
        if s is not None:
            s.ended = 0
            self.current_id = sid
            self.save()

    def end(self, sid: str, now: float) -> None:
        s = self.get(sid)
        if s is not None:
            s.ended = int(now)
            if self.current_id == sid:
                self.current_id = ""
            self.save()

    def delete(self, sid: str) -> None:
        """Forget a session. Its contacts stay in the log."""
        self.sessions = [s for s in self.sessions if s.id != sid]
        if self.current_id == sid:
            self.current_id = ""
        self.save()

    def logged(self, session: Session, qso_id: int) -> None:
        """A contact of this session has gone into the log: it belongs to the session, and the next
        serial number is one more."""
        session.ids.append(int(qso_id))
        session.serial += 1
        self.save()

    # ---- the messages on F1 to F8 --------------------------------------------------------------------
    def messages(self, event: str) -> list[tuple[str, str]]:
        own = self._messages.get(event) or []
        out = []
        for i, (caption, text) in enumerate(EVENTS[event].messages):
            try:
                c, t = own[i]
                out.append((str(c), str(t)))
            except (IndexError, TypeError, ValueError):
                out.append((caption, text))
        return out

    def set_message(self, event: str, n: int, caption: str, text: str) -> None:
        rows = [list(m) for m in self.messages(event)]
        rows[n] = [" ".join(caption.upper().split())[:9], " ".join(text.split())]
        self._messages[event] = rows
        self.save()

    def reset_messages(self, event: str) -> None:
        self._messages.pop(event, None)
        self.save()


def tidy_name(name: str) -> str:
    """A session's name: also the CONTEST line of its Cabrillo file, so no spaces."""
    return re.sub(r"[^A-Z0-9-]+", "-", (name or "").strip().upper()).strip("-")[:32]


# ---- duplicates, score, rate ----------------------------------------------------------------------------
@dataclass
class Row:
    qso: Qso
    dupe: bool
    points: int
    new: list


@dataclass
class Tally:
    rows: list = field(default_factory=list)         # oldest first
    contacts: int = 0                                # not counting duplicates
    dupes: int = 0
    points: int = 0
    mults: int = 0
    total: int = 0
    seen: set = field(default_factory=set)
    have: set = field(default_factory=set)

    def line(self, event: Event) -> str:
        """The score in words."""
        n = f"{self.contacts} QSO{'' if self.contacts == 1 else 's'}"
        if event.multiplies:
            return f"{n}  {self.points} PTS x {self.mults} = {self.total}"
        return (n + (f"  {self.points} PTS" if event.cabrillo else "")
                + (f"  {self.mults} {event.mult_word}" if self.mults else ""))


def tally(event: Event, qsos, st: Station | None = None) -> Tally:
    """Go through a session's contacts in the order they were made: which are duplicates, what each
    scores, and which brought something new."""
    st = st or Station()
    t = Tally()
    for q in sorted(qsos, key=lambda q: (q.ts, q.id or 0)):
        key = event.dupe_key(q)
        dupe = key in t.seen
        t.seen.add(key)
        new, pts = [], 0
        if dupe:
            t.dupes += 1
        else:
            pts = event.points(q, st)
            for what, label in event.mults(q, st):
                if what not in t.have:
                    t.have.add(what)
                    new.append(label)
            t.contacts += 1
            t.points += pts
        t.rows.append(Row(q, dupe, pts, new))
    t.mults = len(t.have)
    t.total = t.points * max(1, t.mults) if event.multiplies else t.points
    return t


@dataclass
class Verdict:
    state: str = ""                  # "" nothing to say yet | dupe | other (worked, but not here) | new
    text: str = ""
    dupe: Qso | None = None          # the contact this one would repeat
    new: list = field(default_factory=list)


def check(event: Event, done: Tally, q: Qso, st: Station | None = None) -> Verdict:
    """What to tell the operator about a contact that is being typed (`q`, as far as it has got)."""
    st = st or Station()
    call = q.call.strip().upper()
    if len(call) < 3:
        return Verdict()
    key = event.dupe_key(q)
    new = [label for what, label in event.mults(q, st) if what not in done.have]
    marks = ("   NEW: " + ", ".join(new)) if new else ""
    same = [r.qso for r in done.rows if r.qso.call.upper() == call]
    if key in done.seen:
        was = next(o for o in reversed(same) if event.dupe_key(o) == key)
        return Verdict("dupe", f"DUPE: {call} WORKED {time.strftime('%H:%M', time.gmtime(was.ts))} ON "
                               f"{band(was)} {was.mode}", was, [])
    if same:
        where = []
        for o in same:
            w = f"{band(o)} {mode_group(o.mode)}"
            if w not in where:
                where.append(w)
        return Verdict("other", f"WORKED ON {', '.join(where[:4])}: GOOD AGAIN HERE{marks}", None, new)
    return Verdict("new", f"NEW STATION{marks}", None, new)


def rate(qsos, now: float) -> tuple[int, int]:
    """Contacts in the last 10 and the last 60 minutes."""
    return (sum(1 for q in qsos if 0 <= now - q.ts < 600), sum(1 for q in qsos if 0 <= now - q.ts < 3600))


# ---- the messages on the buttons --------------------------------------------------------------------------
_TAG = re.compile(r"\{(MYCALL|CALL|RST|NR|EXCH|PARK)\}", re.I)
TAGS = "{MYCALL} {CALL} {RST} {NR} {EXCH} {PARK}"


def needs(template: str) -> set:
    """The names in braces a message uses."""
    return {m.upper() for m in _TAG.findall(template or "")}


def fill(template: str, mycall: str = "", call: str = "", rst: str = "", nr: int = 0, exch: str = "",
         park: str = "", cut: bool = True) -> str:
    """A message with the names in braces filled in. `cut`: the report in Morse shorthand (5NN for
    599), as it is always sent. A name that is not one of ours is left as it is."""
    report = (rst or "").strip().upper()
    if cut:
        report = report.replace("9", "N")
    values = {"MYCALL": mycall.upper(), "CALL": call.upper(), "RST": report, "NR": f"{int(nr):03d}",
              "EXCH": exch.upper(), "PARK": park.upper()}
    return " ".join(_TAG.sub(lambda m: values[m.group(1).upper()], template or "").split())


# ---- Cabrillo ------------------------------------------------------------------------------------------------
_CAB_MODE = {"CW": "CW", "SSB": "PH", "AM": "PH", "FM": "FM", "RTTY": "RY"}
_CAB_VHF = ((50e6, 54e6, "50"), (70e6, 71e6, "70"), (144e6, 148e6, "144"), (222e6, 225e6, "222"),
            (420e6, 450e6, "432"), (902e6, 928e6, "902"), (1240e6, 1300e6, "1.2G"))


def cab_freq(hz: int) -> str:
    """Cabrillo's frequency column: kHz below 30 MHz, the band's name above."""
    if hz < 30_000_000:
        return str(int(hz // 1000))
    return next((name for lo, hi, name in _CAB_VHF if lo <= hz <= hi), str(int(hz // 1000)))


def _category_mode(qsos) -> str:
    modes = {q.mode for q in qsos}
    groups = {mode_group(m) for m in modes}
    if len(groups) != 1:
        return "MIXED"
    if groups == {"CW"}:
        return "CW"
    if groups == {"PHONE"}:
        return "FM" if modes == {"FM"} else "SSB"
    return "RTTY" if modes == {"RTTY"} else "DIGI"


def cabrillo(session: Session, qsos, my_call: str, grid: str = "", st: Station | None = None) -> str:
    """The session as a Cabrillo 3.0 file. The CATEGORY lines say only what can be told from the
    contacts (one operator, the band or ALL, the mode); the sponsor's rules decide the rest."""
    ev = session.kind
    me = my_call.strip().upper()
    rows = sorted(qsos, key=lambda q: (q.ts, q.id or 0))
    bands = {band(q) for q in rows}
    head = ["START-OF-LOG: 3.0", f"CREATED-BY: Hertzmes {__version__}", f"CONTEST: {session.name}",
            f"CALLSIGN: {me}", "CATEGORY-OPERATOR: SINGLE-OP",
            f"CATEGORY-BAND: {bands.pop().upper() if len(bands) == 1 else 'ALL'}",
            f"CATEGORY-MODE: {_category_mode(rows) if rows else 'MIXED'}",
            f"CLAIMED-SCORE: {tally(ev, rows, st or Station(me)).total}"]
    if grid:
        head.append(f"GRID-LOCATOR: {grid.strip().upper()}")
    head.append(f"OPERATORS: {me}")
    lines = []
    for q in rows:
        t = time.gmtime(q.ts)
        sent, rcvd = ev.cab(q)
        cols = [f"{cab_freq(q.freq):>5}", f"{_CAB_MODE.get(q.mode, 'DG'):<2}", time.strftime("%Y-%m-%d %H%M", t),
                f"{me:<13}"] + [f"{c:<6}" for c in sent] + [f"{q.call.upper():<13}"] + [f"{c:<6}" for c in rcvd]
        lines.append(("QSO: " + " ".join(cols)).rstrip())
    return "\n".join(head + lines + ["END-OF-LOG:"]) + "\n"


# ---- ADIF -------------------------------------------------------------------------------------------------------
def adif(qsos, my_call: str, my_grid: str = "") -> str:
    return adif_header() + "".join(adif_record(q, my_call, my_grid) + "\n"
                                   for q in sorted(qsos, key=lambda q: (q.ts, q.id or 0)))


def file_call(call: str) -> str:
    """A callsign as part of a file name (K1ABC/P cannot be one as it stands)."""
    return re.sub(r"[^A-Z0-9]+", "-", call.strip().upper()).strip("-") or "NOCALL"


def pota_files(qsos, my_call: str, my_grid: str = "") -> dict[str, str]:
    """What Parks on the Air asks an activator for: one ADIF file for each park and each UTC day,
    named CALL@US-1234-20261208.adi. In each file the contacts say that one park; a contact with a
    station that was in several parks is written once for each of theirs. Contacts not made from a
    park are left out."""
    piles: dict[tuple, list] = {}
    for q in sorted(qsos, key=lambda q: (q.ts, q.id or 0)):
        for park in _each(_x(q, "my_pota_ref")):
            theirs = _each(_x(q, "pota_ref")) or [""]
            for their in theirs:
                extra = dict(q.extra, my_sig=POTA, my_sig_info=park, my_pota_ref=park)
                if their:
                    extra.update(sig=POTA, sig_info=their, pota_ref=their)
                piles.setdefault((park, day(q.ts)), []).append(replace(q, extra=extra))
    return {f"{file_call(my_call)}@{park}-{when}.adi": adif(rows, my_call, my_grid)
            for (park, when), rows in sorted(piles.items())}


def export_files(session: Session, qsos, my_call: str, my_grid: str = "", what: str = "adif",
                 st: Station | None = None) -> dict[str, str]:
    """File name -> text, for a session. `what`: "adif" or "cabrillo"."""
    qsos = list(qsos)
    if not qsos:
        return {}
    first = day(min(q.ts for q in qsos))
    stem = f"{file_call(my_call)}-{tidy_name(session.name) or session.kind.default_name}"
    if what == "cabrillo":
        return {f"{stem}.log": cabrillo(session, qsos, my_call, my_grid, st)}
    if session.event == "pota":
        return pota_files(qsos, my_call, my_grid)
    if session.event == "sota":
        ref = re.sub(r"[^A-Z0-9]+", "-", session.mine.get("summit", "")).strip("-")
        stem = f"{file_call(my_call)}-SOTA-{ref}" if ref else stem
    return {f"{stem}-{first}.adi": adif(qsos, my_call, my_grid)}


def write_files(folder: Path, files: dict[str, str]) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name, text in files.items():
        path = folder / name
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        out.append(path)
    return out
