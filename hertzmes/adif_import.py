"""Bringing an old log in: ADIF files as Ham Radio Deluxe, WSJT-X, QRZ.com, LoTW and most other
logging programs write them (the ADI form, ".adi" / ".adif"). No Qt in here.

Three steps, so that the operator sees what would happen before anything is saved:

    parsed = read(path)                     # the file -> contacts (slow part; any thread)
    plan = plan_import(parsed, log.entries(), log.confirmations())      # compared with the log
    done = store(log, plan, offer_upload=False)                         # one transaction

What is read
  - A header or none, tags in any case, <TAG:len> and <TAG:len:type>, text between records, files
    in UTF-8 or in Windows' own character set (Windows-1252), lengths counted in bytes or in
    characters. <APP_...> fields are ignored. ADX (the XML form of ADIF) is NOT read: read() says so.
  - CALL, QSO_DATE + TIME_ON (a contact with no time is taken as 00:00 UTC), FREQ, BAND, MODE,
    SUBMODE, RST_SENT, RST_RCVD, GRIDSQUARE, NAME, COMMENT and NOTES, and every field that
    logbook.EXTRA knows (QTH, COUNTRY, STATE, zones ...).
  - Confirmations: LOTW_QSL_RCVD, EQSL_QSL_RCVD and QSL_RCVD of Y (or V) with their dates.
    They are kept in the log as "lotw", "eqsl" and "card" (a paper card). In a report downloaded
    from LoTW itself QSL_RCVD is LoTW's own confirmation, and is kept as "lotw".

Choices made here
  - FREQUENCY WHEN THE FILE GIVES ONLY A BAND: the band's lower edge (20M -> 14.000000 MHz,
    2M -> 144.000000). The log has no band column: the LOG page, the worked tables and the awards
    all work the band out from the frequency, so the contact lands on the right band, and a round
    .0000 in the MHz column is the sign that the frequency itself was not in the file.
  - MODE: the log's own names where it has them (USB / LSB / SSB -> SSB, MFSK + FT4 -> FT4,
    MFSK + JS8 -> JS8, PSK + PSK31 -> PSK31, PACKET -> PKT). Any other mode is kept under its own
    name (the submode where ADIF puts the real name there: MFSK + FST4 -> FST4, PSK + PSK63 ->
    PSK63), which the LOG page and the check-and-save window show as it is. Where a submode would
    otherwise be dropped (OLIVIA 8/500, JT65B ...) it is added to the notes as "[mode ...]".
  - ALREADY IN THE LOG = same callsign (K1ABC/P counts as K1ABC), same band, same kind of mode
    (Morse, speech, digital) and starting within 30 minutes: the rule LoTW uses, and lotw.apply.
    Such a contact is not added again; its locator, name and further details are filled in where
    the log has nothing (never replacing what is there) and confirmations are taken over. The
    same goes for a contact that is in the file twice.
  - UPLOADS: unless offer_upload is asked for, every imported contact is marked as dealt with for
    EVERY online logbook, so an old log is never sent out by surprise.

The band edges for bands the program has no table for are FROM MEMORY of the ADIF specification.
"""

from __future__ import annotations

import calendar
import datetime
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import logbook, logsync, lotw
from .geo import BANDS
from .logbook import LOG_MODES, Qso

MAX_BYTES = 300_000_000                  # a file larger than this is not a log
WINDOW_S = lotw.MATCH_WINDOW_S           # "the same contact" starts within this of the one in the log
IMPORTED = "imported: not sent from here"    # what the upload mark of an imported contact says
SERVICES = {"lotw": "LoTW", "eqsl": "eQSL", "card": "a paper card"}     # confirmations: name in the log -> words

# ADIF band name -> lower edge, Hz. The program's own bands (geo.BANDS) come first and win, because
# everything else works the band out with them; the rest are from memory of the ADIF band list.
_ADIF_EDGES = {"2190m": 135_700, "630m": 472_000, "560m": 501_000, "160m": 1_800_000, "80m": 3_500_000,
               "60m": 5_060_000, "40m": 7_000_000, "30m": 10_100_000, "20m": 14_000_000, "17m": 18_068_000,
               "15m": 21_000_000, "12m": 24_890_000, "10m": 28_000_000, "8m": 40_000_000, "6m": 50_000_000,
               "5m": 54_000_001, "4m": 70_000_000, "2m": 144_000_000, "1.25m": 222_000_000,
               "70cm": 420_000_000, "33cm": 902_000_000, "23cm": 1_240_000_000, "13cm": 2_300_000_000,
               "9cm": 3_300_000_000, "6cm": 5_650_000_000, "3cm": 10_000_000_000, "1.25cm": 24_000_000_000,
               "6mm": 47_000_000_000, "4mm": 75_500_000_000, "2.5mm": 119_980_000_000,
               "2mm": 134_000_000_000, "1mm": 241_000_000_000}
_ADIF_TOPS = {"2190m": 137_800, "630m": 479_000, "560m": 504_000, "8m": 45_000_000, "5m": 69_900_000,
              "4m": 71_000_000, "1.25m": 225_000_000, "33cm": 928_000_000, "13cm": 2_450_000_000,
              "9cm": 3_500_000_000, "6cm": 5_925_000_000, "3cm": 10_500_000_000, "1.25cm": 24_250_000_000,
              "6mm": 47_200_000_000, "4mm": 81_000_000_000, "2.5mm": 123_000_000_000,
              "2mm": 149_000_000_000, "1mm": 250_000_000_000}
BAND_FREQ: dict[str, int] = {**_ADIF_EDGES, **{name: lo for name, lo, _hi, _f, _m in BANDS}}
_RANGES = [(name, lo, hi) for name, lo, hi, _f, _m in BANDS] \
    + [(name, _ADIF_EDGES[name], top) for name, top in _ADIF_TOPS.items()]

_TAG = re.compile(r"<([A-Za-z0-9_]+)(?::(\d+))?(?::[^<>]*)?>")
_INNER = re.compile(r"<(?:[A-Za-z0-9_]+:\d+(?::[^<>]*)?|[Ee][Oo][RrHh])>")     # a tag inside a value: its length was wrong
_CALL = re.compile(r"^[A-Z0-9/]{3,20}$")
_GRID = re.compile(r"^[A-R]{2}[0-9]{2}(?:[A-X]{2}(?:[0-9]{2})?)?$")
_UMBRELLA = {"MFSK", "PSK", "DIGITALVOICE", "DYNAMIC"}       # ADIF modes whose SUBMODE is the real name
_VOICE = {"DIGITALVOICE", "C4FM", "DMR", "DSTAR", "FREEDV", "M17", "FREEDATA"}
_SAME = {"USB": "SSB", "LSB": "SSB", "SSB": "SSB", "PACKET": "PKT", "PKT": "PKT"}


class AdifError(Exception):
    """The file as a whole cannot be used (the words are for the operator)."""


@dataclass
class Skipped:
    number: int              # which record of the file, counting from 1
    what: str                # the callsign and date it gives, as far as it has them
    why: str


@dataclass
class Item:
    """One contact read from the file."""
    qso: Qso
    band: str
    number: int = 0
    confirmed: dict = field(default_factory=dict)        # "lotw" / "eqsl" / "card" -> YYYY-MM-DD ("" = not said)


@dataclass
class Parsed:
    name: str = ""                                       # the file's name
    program: str = ""                                    # PROGRAMID of the header ("" if none)
    records: int = 0                                     # records in the file
    items: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    stations: dict = field(default_factory=dict)         # STATION_CALLSIGN / OPERATOR -> how many contacts
    encoding: str = ""


@dataclass
class Plan:
    """What an import would do, worked out before anything is saved."""
    parsed: Parsed
    new: list = field(default_factory=list)              # Items to add
    already: int = 0                                     # contacts the log holds already
    repeats: int = 0                                     # contacts that are in the file a second time
    updates: dict = field(default_factory=dict)          # qso id -> [grid, name, extra, {service: date}]
    filled: int = 0                                      # contacts in the log that gain details
    confirmations: int = 0                               # confirmations that would be new to the log

    @property
    def skipped(self) -> list:
        return self.parsed.skipped

    def span(self) -> tuple[int, int] | None:
        """First and last start time of the contacts to add (None when there are none)."""
        if not self.new:
            return None
        times = [i.qso.ts for i in self.new]
        return min(times), max(times)

    def bands(self) -> list[tuple[str, int]]:
        """(band, contacts to add), in the order of the bands."""
        counts: dict[str, int] = {}
        for i in self.new:
            counts[i.band] = counts.get(i.band, 0) + 1
        order = {name: n for n, name in enumerate(sorted(BAND_FREQ, key=BAND_FREQ.get))}
        return sorted(counts.items(), key=lambda kv: order.get(kv[0], 999))


@dataclass
class Stored:
    added: int = 0
    filled: int = 0
    confirmations: int = 0
    offered: bool = False                                # left waiting for the online logbooks


# ---- the file --------------------------------------------------------------------------------------------
def decode(raw: bytes) -> tuple[str, str]:
    """The file's bytes as text, and which character set that was."""
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "replace"), "utf-8"
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace"), "utf-16"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace"), "cp1252"


def _by_bytes(text: str, pos: int, n: int) -> str:
    """The value that is n UTF-8 bytes long from pos (some programs count bytes, as ADIF says)."""
    used, end = 0, pos
    while end < len(text) and used < n:
        used += len(text[end].encode("utf-8"))
        end += 1
    return text[pos:end]


def records(text: str, utf8: bool = True):
    """(header fields, iterator of records). Field names are upper case, values as written."""
    header: dict[str, str] = {}

    def walk():
        current: dict[str, str] = {}
        careful = utf8 and not text.isascii()
        pos, size = 0, len(text)
        while True:
            m = _TAG.search(text, pos)
            if m is None:
                break
            name, length = m.group(1).upper(), m.group(2)
            pos = m.end()
            if name == "EOH":
                header.update(current)
                current = {}
            elif name == "EOR":
                if current:
                    yield current
                current = {}
            elif length is not None:
                n = int(length)
                value = text[pos:pos + n]
                if careful and not value.isascii():
                    # counted in bytes or in characters? Whichever leaves the next tag next is right
                    short = _by_bytes(text, pos, n)
                    after = text[pos + len(short):pos + len(short) + 40].lstrip()
                    if short != value and (not after or after[0] == "<"):
                        value = short
                if "<" in value:
                    inner = _INNER.search(value)
                    if inner is not None:                # the length was too long: stop at the next tag
                        value = value[:inner.start()]
                pos = min(size, pos + len(value))
                current[name] = value
        if current and any(k in current for k in ("CALL", "QSO_DATE")):
            yield current                                # a last record with no <EOR> after it

    return header, walk()


def band_of(freq: int) -> str:
    """The band a frequency is in ("" outside every band known here)."""
    for name, lo, hi in _RANGES:
        if lo <= freq <= hi:
            return name
    return ""


def base_call(call: str) -> str:
    """K1ABC/P, VP9/K1ABC and K1ABC/QRP are all K1ABC."""
    parts = [p for p in (call or "").upper().split("/") if p]
    return max(parts, key=len) if parts else ""


def group(mode: str) -> str:
    """CW, PHONE or DATA."""
    m = (mode or "").upper()
    return "PHONE" if m in _VOICE else lotw.mode_group(m)


def log_mode(mode: str, submode: str = "") -> tuple[str, str]:
    """(the mode as the log keeps it, a submode that this drops or "")."""
    m, s = " ".join((mode or "").upper().split()), " ".join((submode or "").upper().split())
    if m in _SAME:
        return _SAME[m], ""                              # the sideband follows from the band: not kept
    if s in LOG_MODES:
        return s, ""
    if s in _SAME:
        return _SAME[s], ""
    if m in _UMBRELLA and s:
        return s[:12], ""
    if not m:
        return s[:12], ""
    return m[:12], (s if s and s != m else "")


def _text(r: dict, tag: str) -> str:
    """A field's value on one line (the _INTL form of it when only that is there)."""
    value = r.get(tag) or r.get(tag + "_INTL") or ""
    return " ".join(value.split())


def _when(r: dict) -> int:
    date = re.sub(r"\D", "", r.get("QSO_DATE", ""))
    clock = re.sub(r"\D", "", r.get("TIME_ON", ""))
    if len(date) != 8:
        raise ValueError(f"its date is not a date ({r.get('QSO_DATE', '').strip()[:12]})" if date
                         else "it has no date")
    if len(clock) not in (0, 4, 6):
        raise ValueError(f"its time is not a time ({r.get('TIME_ON', '').strip()[:10]})")
    clock = (clock + "000000")[:6]
    try:
        when = datetime.datetime(int(date[:4]), int(date[4:6]), int(date[6:8]),
                                 int(clock[:2]), int(clock[2:4]), int(clock[4:6]))
    except ValueError:
        raise ValueError(f"its date and time are not real ones ({date[:4]}-{date[4:6]}-{date[6:8]} "
                         f"{clock[:2]}:{clock[2:4]})") from None
    return calendar.timegm(when.timetuple())


def _freq(r: dict) -> int:
    raw = r.get("FREQ", "").strip().replace(",", ".")
    if raw:
        try:
            hz = int(round(float(raw) * 1e6))
        except (ValueError, OverflowError):
            hz = 0
        if 100_000 <= hz <= 250_000_000_000:
            return hz
    band = "".join(r.get("BAND", "").lower().split())
    if band in BAND_FREQ:
        return BAND_FREQ[band]
    if raw or band:
        raise ValueError("neither its frequency nor its band can be used ("
                         + " ".join(x for x in (raw[:12], band[:8]) if x) + ")")
    raise ValueError("it has no frequency and no band")


def _qsl_date(value: str, today: str) -> str:
    d = re.sub(r"\D", "", value or "")
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else today


def contact(r: dict, number: int = 0, now: float | None = None, from_lotw: bool = False) -> Item:
    """One ADIF record as a contact for the log. Raises ValueError (words for the operator) when
    the record cannot be a contact."""
    call = "".join(r.get("CALL", "").upper().split())
    if not call:
        raise ValueError("it has no callsign")
    if not _CALL.match(call) or not any(c.isdigit() for c in call) or not any(c.isalpha() for c in call):
        raise ValueError(f"its callsign does not look like one ({call[:20]})")
    ts = _when(r)
    if ts < 0:
        raise ValueError("it is dated before 1970, which this log cannot hold")
    now = time.time() if now is None else now
    if ts > now + 86400:
        raise ValueError("its date is in the future")
    freq = _freq(r)
    mode, dropped = log_mode(r.get("MODE", ""), r.get("SUBMODE", ""))
    if not mode:
        raise ValueError("it has no mode")
    grid = "".join(r.get("GRIDSQUARE", "").upper().split())
    if not _GRID.match(grid):
        grid = ""                                        # a locator that is not one is left out, not the contact
    notes = _text(r, "COMMENT")
    more = _text(r, "NOTES")
    if more and more.lower() not in notes.lower():
        notes = f"{notes}; {more}" if notes else more
    if dropped:
        notes = f"{notes} [mode {dropped}]".strip()
    extra = {}
    for key, tag in logbook.EXTRA.items():
        value = _text(r, tag)
        if value:
            extra[key] = str(int(value)) if key in ("cqz", "ituz", "dxcc") and value.isdigit() else value
    if extra.get("state"):
        extra["state"] = extra["state"].upper()
    today = time.strftime("%Y-%m-%d", time.gmtime(now))
    confirmed = {}
    if r.get("LOTW_QSL_RCVD", "").strip().upper() in ("Y", "V"):
        confirmed["lotw"] = _qsl_date(r.get("LOTW_QSLRDATE", ""), today)
    if r.get("EQSL_QSL_RCVD", "").strip().upper() in ("Y", "V"):
        confirmed["eqsl"] = _qsl_date(r.get("EQSL_QSLRDATE", ""), today)
    if r.get("QSL_RCVD", "").strip().upper() in ("Y", "V"):
        # in a report fetched from LoTW this field is LoTW's own confirmation; anywhere else a card
        lotw_s = from_lotw or any(k.startswith("APP_LOTW") for k in r)
        confirmed.setdefault("lotw" if lotw_s else "card", _qsl_date(r.get("QSLRDATE", ""), today))
    qso = Qso(call, freq, mode, _text(r, "RST_SENT")[:12], _text(r, "RST_RCVD")[:12], grid, _text(r, "NAME"),
              notes, ts, None, extra)
    return Item(qso, band_of(freq), number, confirmed)


def parse(raw: bytes, name: str = "", progress=None, now: float | None = None) -> Parsed:
    """A file's bytes as contacts. progress(records done, records in the file) is called now and then."""
    if not raw.strip():
        raise AdifError("This file is empty.")
    text, encoding = decode(raw)
    start = text.lstrip()[:2000].lower()
    if start.startswith("<?xml") or "<adx" in start:
        raise AdifError("This is an ADX file (the XML form of ADIF), which Hertzmes does not read. Export the "
                        "log again as ADI (a file ending in .adi or .adif) and import that.")
    total = len(re.findall(r"<[Ee][Oo][Rr]>", text))
    header, walk = records(text, encoding == "utf-8")
    out = Parsed(name=name, encoding=encoding)
    from_lotw = None
    for r in walk:
        if from_lotw is None:                            # the header is complete once the first record is here
            out.program = " ".join(header.get("PROGRAMID", "").split())[:40]
            from_lotw = out.program.lower() == "lotw"
        out.records += 1
        try:
            item = contact(r, out.records, now, from_lotw)
        except ValueError as e:
            what = " ".join(x for x in ("".join(r.get("CALL", "").split())[:14],
                                        r.get("QSO_DATE", "").strip()[:8]) if x)
            out.skipped.append(Skipped(out.records, what, str(e)))
        else:
            out.items.append(item)
            mine = "".join((r.get("STATION_CALLSIGN") or r.get("OPERATOR") or "").upper().split())[:20]
            if mine:
                out.stations[mine] = out.stations.get(mine, 0) + 1
        if progress is not None and out.records % 500 == 0:
            progress(out.records, max(total, out.records))
    if progress is not None:
        progress(out.records, max(total, out.records))
    if not out.records:
        raise AdifError("No contacts were found in this file. An ADIF log has one record for each contact, "
                        "each ending in <EOR>.")
    return out


def read(path, progress=None, now: float | None = None) -> Parsed:
    """An ADIF file as contacts. Raises AdifError when the file cannot be used at all."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise AdifError(f"This file is larger than {MAX_BYTES // 1_000_000} MB: too large to be a log.")
        raw = path.read_bytes()
    except OSError as e:
        raise AdifError(f"The file could not be read: {e.strerror or e}.") from None
    return parse(raw, path.name, progress, now)


# ---- compared with the log -----------------------------------------------------------------------------------
def _gaps(grid: str, name: str, extra: dict, item: Item) -> tuple[str, str, dict]:
    """What is known, with what the file adds where there was nothing."""
    q = item.qso
    out = dict(extra)
    for key, value in (q.extra or {}).items():
        if value and not out.get(key):
            out[key] = value
    return grid or q.grid, name or q.name, out


def plan_import(parsed: Parsed, entries, confirmations: dict | None = None) -> Plan:
    """What importing would do to a log that holds `entries` (Qso, as Logbook.entries() gives them)
    with `confirmations` (as Logbook.confirmations() gives them). Nothing is changed."""
    plan = Plan(parsed)
    known = {qid: dict(v) for qid, v in (confirmations or {}).items()}
    gaining: set = set()                                 # contacts in the log that gain a locator, a name or details
    index: dict[tuple[str, str, str], list] = {}         # (callsign, band, kind of mode) -> [(start, what)]
    for q in entries:
        index.setdefault((base_call(q.call), band_of(q.freq), group(q.mode)), []).append((q.ts, q))
    for item in parsed.items:
        q = item.qso
        key = (base_call(q.call), item.band, group(q.mode))
        near = [(abs(ts - q.ts), n) for n, (ts, _what) in enumerate(index.get(key, ())) if abs(ts - q.ts) <= WINDOW_S]
        if not near:
            index.setdefault(key, []).append((q.ts, item))
            plan.new.append(item)
            plan.confirmations += len(item.confirmed)
            continue
        hit = index[key][min(near)[1]][1]
        if isinstance(hit, Item):                        # in the file a second time: one contact, the fuller of the two
            plan.repeats += 1
            h = hit.qso
            h.grid, h.name, h.extra = _gaps(h.grid, h.name, h.extra or {}, item)
            for service, date in item.confirmed.items():
                if service not in hit.confirmed:
                    hit.confirmed[service] = date
                    plan.confirmations += 1
            continue
        plan.already += 1
        as_logged = (hit.grid, hit.name, dict(hit.extra or {}))
        was = plan.updates.get(hit.id)                   # an earlier record of the file was this contact too
        grid, name, extra, marks = was if was else (*as_logged, {})
        grid, name, extra = _gaps(grid, name, extra, item)
        gained = {s: d for s, d in item.confirmed.items() if s not in known.get(hit.id, {})}
        if (grid, name, extra) != as_logged or gained or was:
            plan.updates[hit.id] = [grid, name, extra, {**marks, **gained}]
            known.setdefault(hit.id, {}).update(gained)
            plan.confirmations += len(gained)
        if (grid, name, extra) != as_logged:
            gaining.add(hit.id)
    plan.filled = len(gaining)
    return plan


def store(log, plan: Plan, offer_upload: bool = False) -> Stored:
    """Save what the plan holds, in one transaction. The contacts are marked as dealt with for every
    online logbook unless offer_upload is True (then they wait for UPLOAD like any other contact)."""
    dealt = () if offer_upload else tuple(logsync.SERVICES)
    confirmed = {n: i.confirmed for n, i in enumerate(plan.new) if i.confirmed}
    updates = [(qid, grid, name, extra, marks) for qid, (grid, name, extra, marks) in plan.updates.items()]
    ids = log.add_many([i.qso for i in plan.new], dealt, confirmed, updates, IMPORTED)
    return Stored(len(ids), plan.filled, plan.confirmations, bool(offer_upload and ids))


# ---- words for the operator ---------------------------------------------------------------------------------
def _n(count: int, one: str, many: str = "") -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


def why_skipped(skipped: list, show: int = 3) -> list[str]:
    """Why records could not be read: the reasons counted, then the first few records themselves."""
    if not skipped:
        return []
    kinds: dict[str, int] = {}
    for s in skipped:
        kind = re.sub(r" \([^)]*\)$", "", s.why)         # the reason without the particular value
        kinds[kind] = kinds.get(kind, 0) + 1
    lines = [f"{_n(len(skipped), 'record')} could not be read and will be left out: "
             + "; ".join(f"{n:,} where {kind}" for kind, n in sorted(kinds.items(), key=lambda kv: -kv[1])[:4])
             + "."]
    for s in skipped[:show]:
        lines.append(f"   record {s.number:,}" + (f" ({s.what})" if s.what else "") + f": {s.why}")
    if len(skipped) > show:
        lines.append(f"   ... and {len(skipped) - show:,} more")
    return lines


def summary(plan: Plan, my_call: str = "") -> list[str]:
    """What the import window shows before anything is saved."""
    p = plan.parsed
    lines = [f"{p.name or 'This file'}: {_n(p.records, 'record')}"
             + (f", written by {p.program}" if p.program else "") + "."]
    lines.append(f"{_n(len(plan.new), 'contact')} to add."
                 + (f"   {_n(plan.already, 'is', 'are')} already in the log and will not be added again."
                    if plan.already else "")
                 + (f"   {_n(plan.repeats, 'is', 'are')} in the file twice (taken once)." if plan.repeats else ""))
    span = plan.span()
    if span:
        first, last = (time.strftime("%d %b %Y", time.gmtime(t)) for t in span)
        lines.append(f"From {first} to {last}." if first != last else f"All on {first}.")
        lines.append("Bands: " + ", ".join(f"{band or 'outside the bands'} {n:,}" for band, n in plan.bands()) + ".")
    extras = []
    if plan.filled:
        extras.append(f"{_n(plan.filled, 'contact')} already in the log will gain details the file has "
                      "(nothing you entered is replaced)")
    if plan.confirmations:
        extras.append(f"{_n(plan.confirmations, 'confirmation')} (LoTW, eQSL or card) will be taken over")
    if extras:
        lines.append(".  ".join(extras) + ".")
    lines += why_skipped(plan.skipped)
    others = {c: n for c, n in p.stations.items() if base_call(c) != base_call(my_call)} if my_call else {}
    if others:
        names = ", ".join(sorted(others, key=others.get, reverse=True)[:3])
        lines.append(f"NOTE: {_n(sum(others.values()), 'contact')} in this file were made as {names}, "
                     f"not as {my_call.upper()}. Import them only if this is your own log.")
    return lines
