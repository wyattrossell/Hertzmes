"""A repeater directory kept on this computer, for looking repeaters up with no internet.

Nothing is fetched here and no repeater data comes with the program. RepeaterBook.com's rules
(its wiki pages `exports`, `data_use` and `api`, read 2026-12-03) forbid a program bundling,
mirroring or bulk-downloading its listings, but a registered user may export files from the
website "for their own personal use". So the operator exports a file there (or gets one from
any other source: a club's list, CHIRP, a programming package) and Hertzmes IMPORTS it and
keeps what it read in `repeater_directory.json` in the data folder. Where the data is
RepeaterBook's, they ask for the credit in `CREDIT` to be shown, and that it is not passed on.

`read()` chooses the layout from what is in the file, never from its name. (Everything marked
VERIFIED below was read on 2026-12-03 through the web-fetch tool, which reports on a page and
quotes from it rather than showing all of it; no real export file has been seen.)

- CHIRP's CSV (Location, Name, Frequency, Duplex, Offset, Tone, rToneFreq, cToneFreq, DtcsCode,
  ... Mode, Comment). VERIFIED from CHIRP's `chirp/drivers/generic_csv.py` (github.com/kk7ds/chirp):
  the column names, Duplex "", "+", "-", "split" (Offset is then the transmit
  frequency) and "off", the BOM, lines beginning "#". What the Tone column's words mean ("Tone":
  rToneFreq is sent; "TSQL": cToneFreq both ways; "DTCS"; "Cross" with CrossMode) is FROM MEMORY
  of CHIRP. Two makers of such files are known: RepeaterBook's own CHIRP export puts the callsign
  in Name and the town in Comment (ONE row of it seen, quoted in CHIRP's issue 9269:
  `132,"WD7F",146.94000,-,0.60000,Tone,110.9,103.5,023,NN,FM,5,"Tucson",`), and CHIRP's own
  RepeaterBook query writes Name = landmark or callsign and Comment = "CALL near City, County
  County, State USE notes" (VERIFIED from `chirp/sources/repeaterbook.py`). Both are understood.
  In that one RepeaterBook row cToneFreq (103.5) looks like the repeater's downlink tone although
  the Tone column says only "Tone"; it is NOT taken as one, because CHIRP's own files carry a
  meaningless 88.5 there.
- Any other CSV with a header row: columns are found by KEYWORDS in the header, whatever the
  capitals, spaces or underscores. Header names VERIFIED from a source: RepeaterBook's API field
  names (Frequency, Input Freq, PL, TSQ, Nearest City, Landmark, County, State, Lat, Long,
  Callsign, Use, Operational Status, FM Analog, DMR, D-Star, System Fusion, NXDN, APCO P-25,
  Notes; a "D" before a PL value means DCS; "CSQ" means none: CHIRP's `repeaterbook.py` and the
  record in its issue 9269), RepeaterBook's ARNDEx exchange format (CALLSIGN, UPLINK_FREQUENCY,
  DOWNLINK_FREQUENCY, OFFSET as + - S X, UPLINK_CTCSS, DOWNLINK_CTCSS, NEAR_CITY, LANDMARK,
  REGION = county, STATE, LATITUDE, LONGITUDE, ACCESS as O C P, the 0 / 1 mode columns: its wiki
  page `arndex`) and RT Systems' layout (Receive Frequency, Transmit Frequency, Offset Frequency,
  Offset Direction, Operating Mode, Name, Tone Mode, CTCSS, DCS, Comment: CHIRP's
  `generic_csv.py`; the words in its Offset Direction and Tone Mode cells are from memory).
  A GUESS: the header of RepeaterBook's plain "CSV" export. No copy of it could be found. From
  memory it is something like Output Freq, Input Freq, Offset, Uplink Tone, Downlink Tone, Call,
  Location, County, State, Modes, Digital Access; the keyword matching is there so that it does
  not matter. A file with no row of column names at all (RepeaterBook's TravelPlus export may be
  one: its wiki page lists thirteen fields and no header) is NOT read. KML is not read either.
- GPX waypoints. The GPX format itself is topografix.com's; what RepeaterBook writes into
  <name> and <desc> is a GUESS (its wiki says only "frequency, tone, and repeater notes"), so
  frequency, shift, tone and callsign are looked for anywhere in the waypoint's text. Its wiki
  also says the coordinates are approximate and are not for visiting a repeater's site.

The shift sizes used when a file says only "+" or "-" are the band plan's in `repeaters.py`
where it has one; 33 cm and 23 cm (12 MHz) are FROM MEMORY. A file is only ever read as text
and numbers: nothing in it is run, followed or looked up. No Qt here."""

from __future__ import annotations

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from . import config, foxhunt, repeaters

WEBSITE = "https://www.repeaterbook.com/"
CREDIT = "Data courtesy of RepeaterBook.com"        # the wording its data-use page asks for

MAX_BYTES = 50 * 1024 * 1024    # a bigger file is refused
MAX_ROWS = 200_000              # rows (or waypoints) read from one file; the rest is left
SAME_HZ = 1_000                 # two entries this close in frequency may be one repeater ...
SAME_M = 2_000.0                # ... if they are this close on the ground,
FAR_M = 50_000.0                # ... or have one callsign and are not this far apart
WIDTH = 60                      # characters in a line of the list

# where the amateur bands are, for entries outside the repeater segments of repeaters.SEGMENTS (MHz)
BANDS = (("10 m", 28.0, 29.7), ("6 m", 50.0, 54.0), ("2 m", 144.0, 148.0), ("1.25 m", 219.0, 225.0),
         ("70 cm", 420.0, 450.0), ("33 cm", 902.0, 928.0), ("23 cm", 1240.0, 1300.0))
# the usual size of a repeater's shift, for files that say only "+" or "-" (Hz)
USUAL_SHIFT = {"10 m": 100_000, "6 m": 500_000, "2 m": 600_000, "1.25 m": 1_600_000, "70 cm": 5_000_000,
               "33 cm": 12_000_000, "23 cm": 12_000_000}

# what a file may call a mode, and what it is called here (FM is always put first)
_MODES = ((r"\bN?FM\b|\bFMN\b|\bANALOG(UE)?\b", "FM"), (r"\bDMR\b", "DMR"), (r"\bD[- ]?STAR\b|\bDV\b", "D-STAR"),
          (r"\bC4FM\b|\bYSF\b|\bFUSION\b|\bDN\b", "C4FM"), (r"\bP[- ]?25\b", "P25"), (r"\bNXDN\b", "NXDN"),
          (r"\bM17\b", "M17"), (r"\bTETRA\b", "TETRA"))
# columns that say yes or no to one mode (the header, made plain by _plain, must be exactly this)
_FLAGS = ((r"(fm )?analog(ue)?( capable| fm( wide| narrow)?)?|fm", "FM"), (r"dmr( capable)?", "DMR"),
          (r"d ?star( capable)?", "D-STAR"), (r"(yaesu )?(system fusion|c4fm|ysf)( capable)?", "C4FM"),
          (r"(apco )?p ?25( capable)?", "P25"), (r"nxdn( capable)?", "NXDN"), (r"m17", "M17"),
          (r"tetra( capable)?", "TETRA"))
# (what it is, header patterns tried in turn on the columns not yet taken, headers it is never). The
# order matters: the particular ones first, the bare word "frequency" last.
_COLUMNS = (
    ("lat", (r"^lat(itude)?$", r"^lat(itude)?\b", r"\blatitude\b"), ""),
    ("lon", (r"^(lon|long|lng|longitude)$", r"^(lon|long|lng|longitude)\b", r"\blongitude\b"), ""),
    ("tmode", (r"^tone (mode|type)$",), ""),
    ("inp", (r"\b(input|uplink)\b.*\bfreq", r"\b(transmit|tx)\b.*\bfreq", r"^(input|uplink|tx)$"),
     r"\b(tone|ctcss|pl|dcs)\b"),
    ("duplex", (r"^duplex$", r"\b(offset|shift)\b.*\b(dir|direction|sign)\b", r"^(dir|direction)$"), ""),
    ("offset", (r"^(offset|shift)$", r"\b(offset|shift)\b"), ""),
    ("dcs", (r"^(dcs|dtcs|dtcscode)$", r"\b(dcs|dtcs)\b"), r"polarity|\brx\b"),
    ("tsq", (r"\btsq\b", r"\bdownlink\b.*\b(tone|ctcss|pl)\b", r"\b(tone|ctcss|pl)\b.*\b(downlink|out)\b",
             r"^(decode|ctonefreq|rx tone|rx ctcss)$"), r"mode"),
    ("tone", (r"\buplink\b.*\b(tone|ctcss|pl)\b",
              r"^(pl|ctcss|tone|pl tone|ctcss tone|tx tone|tx ctcss|encode|rtonefreq)$", r"\b(pl|ctcss|tones?)\b"),
     r"mode|type"),
    ("call", (r"^call ?signs?$", r"^call$", r"\bcall ?sign\b", r"^call\b"), r"contact|trustee|sponsor"),
    ("place", (r"\bnear(est)? (city|town)\b", r"^(city|town|location|qth)$", r"\b(city|town|location|qth)\b"), ""),
    ("landmark", (r"^landmark$",), ""),
    ("county", (r"^county$", r"\bcounty\b", r"^region$"), ""),
    ("state", (r"^(state|st pr|st|prov|province|state province)$", r"\b(state|province)\b"), r"\bid\b|country"),
    ("use", (r"^(use|access)$", r"^use\b", r"\bmembership\b"), ""),
    ("mode", (r"^(operating |op )?modes?$", r"\bmodes?\b"), r"tone|cross|duplex"),
    ("status", (r"\boperational\b", r"^(op )?status$"), ""),
    ("notes", (r"^(notes?|comments?|remarks?)$", r"\b(notes?|comments?|remarks?|description)\b"), ""),
    ("name", (r"^name$",), ""),
    ("out", (r"\b(output|downlink)\b.*\bfreq", r"\b(receive|rx)\b.*\bfreq",
             r"^(frequency|freq|output|downlink)( mhz| khz| hz)?$", r"\bfreq"), r"\b(tone|ctcss|pl|dcs|offset|shift)\b"),
)
_CHIRP = {"location", "name", "frequency", "duplex", "offset"}       # a header with all of these is CHIRP's

_TIDY = {0x2212: "-", 0x2013: "-", 0xB0: " ", 0xA0: " "}             # a real minus sign, a dash, a degree sign, a hard space
_QTY = re.compile(r"^\s*([+-]?)\s*(\d[\d.,]*|[.,]\d+)\s*(mhz|khz|hz)?\.?\s*$", re.I)
# a number with a decimal point that is not part of a longer one, and not one with a sign of its own in front
_DEC = re.compile(r"(?<![\d.])(?<!(?<![A-Za-z0-9])[+-])(\d{2,5})\.(\d{1,6})(?![\d.])(?:\s*(mhz))?", re.I)
_CALL = re.compile(r"[A-Z]{1,2}\d{1,2}[A-Z]{1,4}|\d[A-Z]{1,2}\d[A-Z]{1,4}")
_NOT_CALLS = {"C4FM"}
_PLUS = {"+", "plus", "pos", "positive", "up"}
_MINUS = {"-", "minus", "neg", "negative", "down"}
_SIMPLEX = {"x", "simplex", "simp", "none", "off", "0"}
_YES = {"yes", "y", "1", "true", "t", "x"}
_STATUS = {"0": "Off-air", "3": "Testing"}                           # ARNDEx's OPERATIONAL numbers worth a note
_USE = {"O": "OPEN", "C": "CLOSED", "P": "PRIVATE"}


def band_of(hz: float) -> str:
    """The band a frequency is in ("2 m", "70 cm", ...), "" if it is in none of those known here."""
    seg = repeaters.segment_of(hz)
    return seg[0] if seg else next((name for name, lo, hi in BANDS if lo * 1e6 <= hz <= hi * 1e6), "")


def usual_shift(out_hz: float, sign: int = 0) -> int:
    """The shift a repeater on this frequency usually has. With a sign (+1 or -1) only the usual SIZE is
    used; without one the band plan's own direction is. 0 when nothing is known for that frequency."""
    plan = repeaters.standard_offset(out_hz)
    if not sign:
        return plan or 0
    return sign * (abs(plan) if plan else USUAL_SHIFT.get(band_of(out_hz), 0))


def far_text(metres: float) -> str:
    """A distance for a list: miles and kilometres, 13 characters at most."""
    mi, km = metres / 1609.344, metres / 1000.0
    return f"{mi:.1f}mi {km:.1f}km" if km < 99.95 else f"{mi:.0f}mi {km:.0f}km"


@dataclass
class Entry:
    out: int                    # Hz the repeater transmits on
    offset: int = 0             # its input is this far from that (0: simplex)
    tone: float = 0.0           # CTCSS it wants to hear, the uplink tone (0: none said)
    tsq: float = 0.0            # CTCSS it sends, the downlink tone (0: none said)
    dcs: str = ""               # DCS code, three digits ("": none)
    call: str = ""
    place: str = ""             # city or nearest town
    county: str = ""
    state: str = ""             # as the file wrote it: "KY" or "Kentucky"
    lat: float | None = None
    lon: float | None = None
    mode: str = "FM"            # "FM", "DMR", "D-STAR", "C4FM", "P25", "NXDN", several joined by "+", or the file's word
    use: str = ""               # OPEN, CLOSED, PRIVATE
    notes: str = ""
    source: str = ""            # the name of the file it came from

    @property
    def band(self) -> str:
        return band_of(self.out)

    @property
    def modes(self) -> tuple:
        return tuple(m for m in self.mode.upper().split("+") if m)

    def distance_m(self, home) -> float | None:
        """Metres from `home` (lat, lon); None when either place is not known."""
        if not home or self.lat is None or self.lon is None or home[0] is None or home[1] is None:
            return None
        return foxhunt.distance_bearing(float(home[0]), float(home[1]), self.lat, self.lon)[0]

    def line(self, home=None) -> str:
        """One row for a list in a fixed-width font, WIDTH characters at most: frequency in MHz, shift,
        tone (or DCS code, or the mode of a digital repeater that has neither), callsign, place, and with
        `home` (lat, lon) the distance in miles and kilometres when the entry has coordinates."""
        shift = f"{self.offset / 1e6:+.4f}".rstrip("0").rstrip(".") if self.offset else "simplex"
        access = f"{self.tone:.1f}" if self.tone else f"D{self.dcs}" if self.dcs else self.mode if self.mode != "FM" else ""
        head = f"{self.out / 1e6:9.4f} {shift[:7]:<7} {access[:6]:<6} {self.call[:7]:<7} "
        apart = self.distance_m(home)
        far = f" {far_text(apart):>13}" if apart is not None else ""
        place = self.place or self.county
        if not far and place and self.state:
            place = f"{place}, {self.state}"
        room = max(0, WIDTH - len(head) - len(far))
        return (head + f"{(place or self.state)[:room]:<{room}}" + far).rstrip()


class Entries(list):
    """What `read` gives: a list of Entry that also says how the file was read."""

    layout = ""                 # "CHIRP", "CSV" or "GPX"
    skipped = 0                 # rows left out because no usable frequency was in them
    truncated = False           # the file had more than MAX_ROWS rows; the rest was not read


# ---------------------------------------------------------------------------------------------
# Words and numbers as files write them
# ---------------------------------------------------------------------------------------------

def _s(text, most: int) -> str:
    """Text from a file made safe to keep and show: one line, nothing unprintable, not too long."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())[:most]


def _plain(header: str) -> str:
    """A column name (or a word from a cell) for comparing: small letters and digits, single spaces."""
    return re.sub(r"[^a-z0-9]+", " ", str(header)[:80].lower()).strip()


def _float(text: str) -> float | None:
    t = text.strip().replace(" ", "")
    t = t.replace(",", ".") if t.count(",") == 1 and "." not in t else t.replace(",", "")
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _hz(text: str) -> int:
    """A frequency as a file writes it, in Hz; 0 if it is not one. "146.940", "146.94 MHz", "146940000"
    and "146940" (kHz) are all 146.94 MHz: with no unit, the size of the number says which it is."""
    m = _QTY.match((text or "").translate(_TIDY))
    if not m or m.group(1):
        return 0
    v, unit = _float(m.group(2)), (m.group(3) or "").lower()
    if v is None or v <= 0:
        return 0
    hz = _in_hz(v, unit, 20_000, 20e6)
    return int(round(hz)) if 1e6 <= hz <= 250e9 else 0


def _in_hz(v: float, unit: str, mhz_below: float, khz_below: float) -> float:
    """A number in Hz by its unit, or with no unit by its size: MHz below one mark, kHz below the other."""
    if unit == "mhz" or (not unit and v < mhz_below):
        return v * 1e6
    return v * 1e3 if unit == "khz" or (not unit and v < khz_below) else v


def _sign(text: str) -> int | None:
    """+1, -1 or 0 (simplex) from a cell that only says which way; None when it says nothing of the kind
    ("split" too: where the input is has to come from somewhere else)."""
    t = (text or "").translate(_TIDY).strip().lower()
    return 1 if t in _PLUS else -1 if t in _MINUS else 0 if t in _SIMPLEX else None


def _shift(text: str) -> tuple[int | None, int | None]:
    """(size in Hz, direction) from an offset cell; either is None when the cell does not say.
    "-0.6" "+5" "-600 kHz" "+0.600 MHz" "600000" give both or the size; "+" only the direction."""
    way = _sign(text)
    if way is not None:
        return (0, 0) if way == 0 else (None, way)
    m = _QTY.match((text or "").translate(_TIDY))
    if not m:
        return None, None
    v, unit = _float(m.group(2)), (m.group(3) or "").lower()
    if v is None:
        return None, None
    size = _in_hz(v, unit, 100, 100_000)
    if size > 2e9:
        return None, None
    way = 0 if size == 0 else 1 if m.group(1) == "+" else -1 if m.group(1) else None
    return int(round(size)), way


def _tone(text: str) -> tuple[float, str]:
    """(CTCSS in Hz, DCS code) from a tone cell: "100.0", "PL 100.0 Hz", "D023", "DCS 023", "023" (a DCS
    code: no such tone), and nothing for "CSQ", "Restricted", "1750" or an empty cell."""
    t = (text or "").strip().upper()
    m = re.search(r"\b(?:DCS|DTCS|DPL)\s*[:=]?\s*(\d{1,3})\b|\bD(\d{3})[NIR]?\b|\b(\d{3})\s*(?:DCS|DTCS|DPL)\b", t)
    if m:
        return 0.0, _dcs(next(g for g in m.groups() if g))
    m = re.search(r"\d+(?:[.,]\d+)?", t)
    if not m:
        return 0.0, ""
    v = float(m.group(0).replace(",", "."))
    if 60.0 <= v <= 260.0:
        return round(v, 1), ""
    return 0.0, _dcs(m.group(0)) if re.fullmatch(r"\d{3}", m.group(0)) else ""


def _dcs(digits: str) -> str:
    code = digits.strip().zfill(3)
    return code if re.fullmatch(r"[0-7]{3}", code) and code != "000" else ""


def _mode(text: str, flags=(), free: bool = True) -> str:
    """The mode or modes a file names, in this module's words. `flags`: modes its yes / no columns named.
    With `free`, a word that is none of the known ones is kept as the file wrote it."""
    t = " ".join(str(text or "").upper().split())
    got = [name for pattern, name in _MODES if re.search(pattern, t)]
    got += [m for m in flags if m not in got]
    if not got:
        return _s(t, 12) if free and t else "FM"
    return "+".join(sorted(got, key=lambda m: m != "FM"))


def _use(text: str) -> str:
    t = _s(text, 12).upper()
    return _USE.get(t, t)


def _coord(text: str, most: float) -> float | None:
    m = re.fullmatch(r"\s*([+-]?\d+(?:[.,]\d+)?)\s*([NSEW])?\s*", (text or "").translate(_TIDY), re.I)
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    if (m.group(2) or "").upper() in ("S", "W"):
        v = -abs(v)
    return round(v, 6) if abs(v) <= most else None


def _where(lat_text: str, lon_text: str) -> tuple[float | None, float | None]:
    lat, lon = _coord(lat_text, 90.0), _coord(lon_text, 180.0)
    if lat is None or lon is None or (lat == 0.0 and lon == 0.0):       # 0, 0 is "not filled in", not a place
        return None, None
    return lat, lon


def _is_call(text: str) -> bool:
    t = text.strip().upper().split("/")[0]
    return bool(_CALL.fullmatch(t)) and t not in _NOT_CALLS


def _base(call: str) -> str:
    """A callsign for comparing: K4ABC/R and k4abc-1 are K4ABC."""
    return re.split(r"[/\-\s]", call.strip().upper())[0]


def _join(*parts: str) -> str:
    return " ".join(p for p in parts if p)


# ---------------------------------------------------------------------------------------------
# Reading a file
# ---------------------------------------------------------------------------------------------

def read(path) -> Entries:
    """The repeaters in one exported file (CHIRP CSV, another CSV with a header row, or GPX waypoints:
    told apart by what is in the file). Rows with no usable frequency are left out and counted in
    `.skipped`. ValueError, in words for the operator, when the file is none of these, cannot be read,
    is too big, or has no usable row in it."""
    path = Path(path)
    name = _s(path.name, 120)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError(f"{name} is too big to be a repeater list (more than {MAX_BYTES // (1024 * 1024)} MB).")
        with open(path, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
    except OSError as e:
        raise ValueError(f"{name} could not be opened: {e.strerror or e}.") from None
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{name} is too big to be a repeater list (more than {MAX_BYTES // (1024 * 1024)} MB).")
    text = _decode(raw, name)
    start = text.lstrip()[:2000].lower()
    if start.startswith("<"):
        if "<kml" in start:
            raise ValueError(f"{name} is a KML file, which is not read here. Export the list as CSV, CHIRP or GPX.")
        if "<gpx" not in start and "<wpt" not in text:
            raise ValueError(f"{name} is not a repeater list this program knows (CSV, CHIRP CSV or GPX waypoints).")
        found = _read_gpx(text, name)
    else:
        found = _read_csv(text, name)
    if not found:
        why = f" ({found.skipped} rows had no usable frequency)" if found.skipped else ""
        raise ValueError(f"No repeaters could be read from {name}{why}.")
    return found


def _decode(raw: bytes, name: str) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")           # a spreadsheet's "Unicode text"
    if b"\x00" in raw[:8192]:
        raise ValueError(f"{name} is not a text file (a spreadsheet or a packed file?). "
                         "Export the list as CSV, CHIRP or GPX.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _delimiter(text: str) -> str:
    """Comma, semicolon, tab or bar: whichever the first lines with anything in them use most."""
    lines = [ln for ln in text.splitlines()[:200] if ln.strip() and not ln.lstrip().startswith("#")][:5]
    bare = [re.sub(r'"[^"]*"', "", ln) for ln in lines]
    return max(",;\t|", key=lambda d: sum(ln.count(d) for ln in bare))


def _columns(header: list) -> tuple[dict, dict]:
    """Which column is what, from a header row: ({what: column}, {column: mode it says yes or no to})."""
    names = [_plain(h) for h in header]
    found: dict[str, int] = {}
    taken: set[int] = set()
    for what, patterns, never in _COLUMNS:
        for pattern in patterns:
            i = next((i for i, n in enumerate(names) if n and i not in taken and re.search(pattern, n)
                      and not (never and re.search(never, n))), None)
            if i is not None:
                found[what] = i
                taken.add(i)
                break
    flags = {i: mode for i, n in enumerate(names) if i not in taken
             for pattern, mode in _FLAGS if re.fullmatch(pattern, n)}
    return found, flags


def _read_csv(text: str, source: str) -> Entries:
    found = Entries()
    found.layout = "CSV"
    cols: dict[str, int] | None = None
    flags: dict[int, str] = {}
    chirp = False
    looked = rows = 0
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(text)):
            if not any(c.strip() for c in row) or row[0].lstrip().startswith("#"):
                continue
            if cols is None:                             # still looking for the header row
                names = [_plain(c) for c in row]
                if _CHIRP <= set(names):
                    chirp, cols = True, {n: i for i, n in reversed(list(enumerate(names))) if n}
                    found.layout = "CHIRP"
                else:
                    maybe, flags = _columns(row)
                    if "out" in maybe:
                        cols = maybe
                    elif (looked := looked + 1) >= 25:
                        break
                continue
            if (rows := rows + 1) > MAX_ROWS:
                found.truncated = True
                break

            def cell(what: str, row=row) -> str:
                i = cols.get(what)
                return row[i].strip() if i is not None and i < len(row) else ""

            on = [mode for i, mode in flags.items() if i < len(row) and row[i].strip().lower() in _YES]
            e = _from_chirp(cell) if chirp else _from_row(cell, "duplex" in cols, on)
            if e is None:
                found.skipped += 1
            else:
                e.source = source
                found.append(e)
    except csv.Error as e:
        raise ValueError(f"{source} could not be read as a table: {e}.") from None
    if cols is None:
        raise ValueError(f"{source} does not look like a repeater list: no row of column names with a frequency "
                         "among them was found. This program reads CSV, CHIRP CSV and GPX files.")
    return found


def _from_chirp(cell) -> Entry | None:
    """One memory of a CHIRP CSV file."""
    out = _hz(cell("frequency"))
    if not out:
        return None
    duplex = cell("duplex").lower()
    size = _hz(cell("offset")) if duplex == "split" else (_shift(cell("offset").lstrip("+-"))[0] or 0)
    offset = size if duplex == "+" else -size if duplex == "-" else size - out if duplex == "split" and size else 0
    kind, cross = cell("tone").upper(), cell("crossmode").upper()
    rtone, ctone = _tone(cell("rtonefreq"))[0], _tone(cell("ctonefreq"))[0]
    tone = tsq = 0.0
    dcs = ""
    if kind == "TONE":
        tone = rtone
    elif kind.startswith("TSQL"):
        tone = tsq = ctone or rtone
    elif kind.startswith("DTCS"):
        dcs = _dcs(cell("dtcscode"))
    elif kind == "CROSS" and "->" in cross:
        sent, heard = cross.split("->", 1)
        tone = rtone if sent == "TONE" else 0.0
        tsq = ctone if heard == "TONE" else 0.0
        dcs = _dcs(cell("dtcscode")) if sent == "DTCS" else ""
    name, comment = _s(cell("name"), 40), _s(cell("comment"), 300)
    e = Entry(out, offset, tone, tsq, dcs, mode=_mode(cell("mode")))
    m = re.match(r"(\S+) near ([^,]+)(?:, ([^,]+) County)?(?:, (.+?))?(?:\s+(OPEN|CLOSED|PRIVATE)\b\s*(.*))?$", comment)
    if m and _is_call(m.group(1)):                       # CHIRP's own RepeaterBook query wrote the comment
        e.call, e.place, e.county = m.group(1).upper()[:12], m.group(2).strip()[:60], (m.group(3) or "")[:40]
        e.state, e.use = (m.group(4) or "").strip()[:30], m.group(5) or ""
        e.notes = _join("" if _base(name) == _base(e.call) else name, m.group(6) or "")
    elif _is_call(name):                                 # RepeaterBook's CHIRP export: callsign, and the town as comment
        e.call = name.upper()[:12]
        e.place, e.notes = (comment, "") if len(comment) <= 40 else ("", comment)
    else:
        e.call, e.notes = name[:12], comment
    return e


def _from_row(cell, has_duplex: bool, modes_on: list) -> Entry | None:
    """One row of a CSV file whose columns were found by their headers."""
    out = _hz(cell("out"))
    if not out:
        return None
    notes: list[str] = []
    # where it listens: a signed offset says it all; else the input frequency; else a size and a direction
    size, way = _shift(cell("offset"))
    said = [w for w in (way, _sign(cell("duplex")), _sign(cell("inp"))) if w is not None]
    if has_duplex and not cell("duplex") and way is None:
        said.insert(0, 0)                                # CHIRP's habit: an empty duplex cell is simplex
    inp = _hz(cell("inp"))
    if size is not None and way is not None:
        offset = way * size
    elif inp:
        offset = inp - out
    elif said and said[0] == 0:
        offset = 0
    elif size:
        offset = said[0] * size if said else int(math.copysign(size, usual_shift(out) or 1))
        if not said:
            notes.append("(shift direction assumed)")
    elif said:
        offset = usual_shift(out, said[0])
    else:
        offset = 0
    if abs(offset) >= out:
        offset = 0
    # what opens it
    tone, dcs = _tone(cell("tone"))
    tsq, dcs2 = _tone(cell("tsq"))
    code = _dcs(re.sub(r"\D", "", cell("dcs"))[:3] or "0")
    how = _plain(cell("tmode"))                          # a column that says which of them is in use, if there is one
    if how in ("none", "off", "no"):
        tone, tsq, dcs = 0.0, 0.0, ""
    elif how == "tone":
        tsq, dcs = 0.0, ""
    elif how in ("t sql", "tsql", "tone sql", "tone squelch", "ctcss"):
        tone = tsq = tsq or tone
        dcs = ""
    elif how in ("dcs", "dtcs"):
        tone, tsq, dcs = 0.0, 0.0, dcs or dcs2 or code
    else:
        dcs = dcs or dcs2 or ("" if tone or tsq else code)       # a code beside a tone is a file's filler
    # who and where
    call, name = _s(cell("call"), 12).upper(), _s(cell("name"), 40)
    place, landmark = _s(cell("place"), 60), _s(cell("landmark"), 60)
    if not call and name:
        if _is_call(name):
            call = name.upper()[:12]
        elif not place:
            place = name
        else:
            notes.append(name)
    if landmark and not place:
        place = landmark
    elif landmark and landmark.lower() not in place.lower():
        notes.append(landmark)
    status = _s(cell("status"), 20)
    status = _STATUS.get(status, "" if status.isdigit() or status.lower() in ("on-air", "on air", "unknown") else status)
    lat, lon = _where(cell("lat"), cell("lon"))
    return Entry(out, offset, tone, tsq, dcs, call, place, _s(cell("county"), 40), _s(cell("state"), 30), lat, lon,
                 _mode(cell("mode"), modes_on), _use(cell("use")), _s(_join(status, *notes, _s(cell("notes"), 300)), 300))


def _read_gpx(text: str, source: str) -> Entries:
    found = Entries()
    found.layout = "GPX"
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I):
        raise ValueError(f"{source} declares a document type of its own, which a waypoint file has no need of: not read.")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"{source} is damaged or is not GPX: {e}.") from None
    seen = 0
    for wpt in root.iter():
        if not isinstance(wpt.tag, str) or wpt.tag.rsplit("}", 1)[-1].lower() != "wpt":
            continue
        if (seen := seen + 1) > MAX_ROWS:
            found.truncated = True
            break
        said: dict[str, str] = {}
        for child in wpt:                                # height, time, symbol and links are not looked at
            tag = child.tag.rsplit("}", 1)[-1].lower() if isinstance(child.tag, str) else ""
            if tag in ("name", "cmt", "desc", "type"):
                said[tag] = _join(said.get(tag, ""), _s(child.text or "", 400))
            elif tag == "extensions":
                said["type"] = _join(said.get("type", ""), _s(" ".join(child.itertext()), 400))
        e = _from_words(said.get("name", ""), _join(said.get("cmt", ""), said.get("desc", "")), said.get("type", ""))
        if e is None:
            found.skipped += 1
            continue
        e.lat, e.lon = _where(wpt.get("lat") or "", wpt.get("lon") or "")
        e.source = source
        found.append(e)
    return found


def _from_words(name: str, told: str, more: str = "") -> Entry | None:
    """A repeater from a waypoint's free text (its name, its comment and description, anything else):
    whatever frequency, shift, tone and callsign can be found in it. None when no frequency is."""
    name, told, more = (p.translate(_TIDY) for p in (name, told, more))
    text = " | ".join(p for p in (name, told, more) if p)
    # The frequency: a number followed by "MHz" for choice, else the first one inside an amateur band,
    # else the first above 180 (below that it could as well be a latitude or longitude written out).
    # A number like 100.0 or 146.2 with nothing after it is taken for a tone, not a frequency.
    listens = re.search(r"\b(?:input|uplink)\b[^\d|]{0,12}(\d{2,5}\.\d{2,6})", text, re.I)
    best = None                                          # (how sure, the match)
    for m in _DEC.finditer(text):
        if listens and m.start() == listens.start(1):
            continue                                     # that one is where it listens
        v = float(f"{m.group(1)}.{m.group(2)}")
        tone_like = len(m.group(2)) == 1 and v in repeaters.TONES
        sure = (3 if m.group(3) else 0 if tone_like or v > 30_000.0 else 2 if band_of(v * 1e6) else 1 if v > 180.0 else 0)
        if sure and (best is None or sure > best[0]):
            best = (sure, m)
    if best is None:
        return None
    at = best[1]
    out = int(round(float(f"{at.group(1)}.{at.group(2)}") * 1e6))
    e = Entry(out, mode=_mode(text, free=False))
    # The shift: said after the word "offset" or "shift"; or a signed number with its unit; or the
    # input frequency; or a bare + or - joined to the frequency; or the word "simplex"; or the band plan's.
    assumed = ""
    said = re.search(r"\b(?:offset|shift)\b\s*[:=]?\s*([+-]?\s*(?:\d+(?:\.\d+)?)?\s*(?:mhz|khz|hz)?)", text, re.I)
    size, way = _shift(said.group(1)) if said else (None, None)
    if size is None and way is None:
        said = re.search(r"(?<![\w.])([+-]\d+(?:\.\d+)?\s*(?:mhz|khz))\b", text, re.I)
        size, way = _shift(said.group(1)) if said else (None, None)
    if way is None:
        joined = re.match(r"([+-])(?![\d.\w])|\s?\(([+-])\)", text[at.end(3) if at.group(3) else at.end(2):])
        way = None if not joined else 1 if "+" in joined.group(0) else -1
    if size is not None and way is not None:
        e.offset = way * size
    elif listens and _hz(listens.group(1)):
        e.offset = _hz(listens.group(1)) - out
    elif size:
        e.offset = int(math.copysign(size, usual_shift(out) or 1))
        assumed = "(shift direction assumed)"
    elif way:
        e.offset = usual_shift(out, way)
    elif not re.search(r"\bsimplex\b", text, re.I) and usual_shift(out):
        e.offset = usual_shift(out)
        assumed = "(shift assumed from the band plan)"
    if abs(e.offset) >= out:
        e.offset = 0
    # the tones
    m = (re.search(r"\b(?:pl|ctcss|tone|t)\b\s*[:=]?\s*(\d{2,3}(?:\.\d)?)(?![\d.])", text, re.I)
         or re.search(r"(?<![\d.])(\d{2,3}(?:\.\d)?)\s*hz\b", text, re.I))
    if m:
        e.tone = _tone(m.group(1))[0]
    else:
        e.tone = next((float(f"{d.group(1)}.{d.group(2)}") for d in _DEC.finditer(text) if d.start() != at.start()
                       and len(d.group(2)) == 1 and float(f"{d.group(1)}.{d.group(2)}") in repeaters.TONES), 0.0)
    m = re.search(r"\b(?:tsq|tsql|downlink tone)\b\s*[:=]?\s*(\d{2,3}(?:\.\d)?)(?![\d.])", text, re.I)
    e.tsq = _tone(m.group(1))[0] if m else 0.0
    m = re.search(r"\b(?:DCS|DTCS|DPL)\s*[:=]?\s*(\d{3})\b|\bD(\d{3})[NI]?\b", text.upper())
    e.dcs = _dcs(m.group(1) or m.group(2)) if m else ""
    # who and where
    calls = [c for part in (name, told) for c in re.findall(rf"\b(?:{_CALL.pattern})\b", part.upper())
             if c not in _NOT_CALLS]
    e.call = calls[0] if calls else ""
    # the place: what is left of the waypoint's name without the callsign, the numbers and the radio words
    left = re.sub(r"\b\d+(?:\.\d+)?\b|\bD\d{3}[NI]?\b|(?<![A-Za-z])[+-]|[+-](?![A-Za-z])|[()|:;=]"
                  r"|\b(?:mhz|khz|hz|offset|shift|tone|pl|ctcss|tsql?|dcs|simplex|input|uplink|t|open|closed|private)\b"
                  + "".join(f"|{pattern}" for pattern, _ in _MODES), " ", name, flags=re.I)
    left = _s(re.sub(re.escape(e.call), " ", left, flags=re.I) if e.call else left, 60).strip(" ,.-/")
    e.place = left if len(re.findall(r"[^\W\d_]", left)) >= 3 else ""
    m = re.search(r"\b(OPEN|CLOSED|PRIVATE)\b", text.upper())
    e.use = m.group(1) if m else ""
    e.notes = _s(_join(told, assumed), 300)
    return e


# ---------------------------------------------------------------------------------------------
# The directory that is kept
# ---------------------------------------------------------------------------------------------

def same_repeater(a: Entry, b: Entry) -> bool:
    """Whether two entries are one repeater: the same frequency (within SAME_HZ) and either the same
    callsign (unless both give coordinates that are FAR_M or more apart: one club, two sites) or, when
    both give coordinates, within SAME_M of each other. Two entries with no callsign and no coordinates
    to compare are the same only if place, state and shift all agree."""
    if abs(a.out - b.out) > SAME_HZ:
        return False
    apart = a.distance_m((b.lat, b.lon))
    if apart is not None and apart <= SAME_M:
        return True
    ca, cb = _base(a.call), _base(b.call)
    if ca and ca == cb:
        return apart is None or apart < FAR_M
    if not ca and not cb and apart is None:
        return (bool(a.place) and a.place.lower() == b.place.lower() and a.state.lower() == b.state.lower()
                and a.offset == b.offset)
    return False


def _entry(d) -> Entry | None:
    """An Entry from what was kept in the file, or None if it is not one."""
    try:
        out = int(d["out"])
        if out <= 0:
            return None
        lat, lon = d.get("lat"), d.get("lon")
        where = (float(lat), float(lon)) if lat is not None and lon is not None else (None, None)
        if where[0] is not None and not (abs(where[0]) <= 90.0 and abs(where[1]) <= 180.0):
            where = (None, None)
        return Entry(out, int(d.get("offset", 0)), float(d.get("tone", 0.0)), float(d.get("tsq", 0.0)),
                     _s(d.get("dcs", ""), 3), _s(d.get("call", ""), 12), _s(d.get("place", ""), 60),
                     _s(d.get("county", ""), 40), _s(d.get("state", ""), 30), where[0], where[1],
                     _s(d.get("mode", "FM"), 40) or "FM", _s(d.get("use", ""), 12), _s(d.get("notes", ""), 300),
                     _s(d.get("source", ""), 120))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


class Directory:
    """The repeaters imported so far, from however many files."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else config.data_dir() / "repeater_directory.json"
        self.items: list[Entry] = []
        kept = config.load_json(self.path, [])
        for d in kept if isinstance(kept, list) else []:
            e = _entry(d)
            if e is not None:
                self.items.append(e)

    def save(self) -> None:
        """Written small: what an entry does not say is left out of the file."""
        empty = {"lat": (None,), "lon": (None,), "mode": ("", "FM")}
        rows = [{k: v for k, v in asdict(e).items() if k == "out" or v not in empty.get(k, ("", 0))} for e in self.items]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        config.save_json(self.path, rows)

    def sources(self) -> dict[str, int]:
        """The files the entries came from, and how many entries each now accounts for (an entry a later
        file brought up to date counts for the later file)."""
        count: dict[str, int] = {}
        for e in self.items:
            count[e.source] = count.get(e.source, 0) + 1
        return count

    def add(self, entries, source_name: str) -> tuple[int, int]:
        """Take in what `read` gave. A repeater already here (see `same_repeater`) is brought up to date,
        not listed twice: what the new file says replaces the old, what it leaves empty is kept.
        Returns (how many were new, how many were brought up to date)."""
        name = _s(Path(str(source_name)).name, 120)      # the file's name only, never the folder it was in
        near: dict[int, list[Entry]] = {}
        for e in self.items:
            near.setdefault(e.out // SAME_HZ, []).append(e)
        added = updated = 0
        for new in entries:
            if not isinstance(new, Entry) or new.out <= 0:
                continue
            new = replace(new, source=name)
            k = new.out // SAME_HZ
            old = next((e for j in (k, k - 1, k + 1) for e in near.get(j, ()) if same_repeater(e, new)), None)
            if old is None:
                self.items.append(new)
                near.setdefault(k, []).append(new)
                added += 1
                continue
            access, was = bool(new.tone or new.tsq or new.dcs), old.out // SAME_HZ
            for f in fields(Entry):
                v = getattr(new, f.name)
                if f.name in ("lat", "lon"):
                    take = new.lat is not None and new.lon is not None
                elif f.name in ("tone", "tsq", "dcs"):
                    take = access                        # the three go together: a new tone ends an old DCS code
                else:
                    take = f.name in ("out", "offset") or v not in ("", None)
                if take:
                    setattr(old, f.name, v)
            if old.out // SAME_HZ != was:                # its frequency was put right: file it where it now is
                near[was].remove(old)
                near.setdefault(old.out // SAME_HZ, []).append(old)
            updated += 1
        self.items.sort(key=lambda e: (e.out, e.call, e.place))
        self.save()
        return added, updated

    def remove_source(self, name: str) -> int:
        """Forget everything that came from one file. Returns how many entries went."""
        before = len(self.items)
        self.items = [e for e in self.items if e.source != name]
        self.save()
        return before - len(self.items)

    def clear(self) -> None:
        self.items = []
        self.save()

    def search(self, home=None, band: str = "", text: str = "", within_km: float | None = None, mode: str = "",
               limit: int = 500) -> list[Entry]:
        """Entries that fit, the nearest first when `home` (lat, lon) is given (those with no coordinates
        after them, by frequency), otherwise by frequency. `band` as "2 m" or "2m"; `mode` as "DMR" (a
        repeater that does FM and DMR is found under either);
        `text`: every word of it must be in the callsign, place, county, state or notes, or begin the
        frequency in MHz ("146.94"); `within_km` (with `home`) leaves out what is farther or has no
        coordinates; `limit` 0 for no limit."""
        want_band = band.replace(" ", "").lower()
        want_modes = _mode(mode).split("+") if mode.strip() else []
        words = text.lower().split()
        found = []
        for e in self.items:
            if want_band and e.band.replace(" ", "").lower() != want_band:
                continue
            if not all(m in e.modes for m in want_modes):
                continue
            if words:
                mhz = f"{e.out / 1e6:.4f}"
                hay = " ".join((e.call, e.place, e.county, e.state, e.notes)).lower()
                if not all(w in hay or mhz.startswith(w) for w in words):
                    continue
            apart = e.distance_m(home)
            if within_km is not None and home and (apart is None or apart > within_km * 1000.0):
                continue
            found.append((apart is None, apart or 0.0, e.out, e.call, e))
        found.sort(key=lambda t: t[:4])
        return [t[4] for t in (found[:limit] if limit else found)]


# ---------------------------------------------------------------------------------------------
# Handing on
# ---------------------------------------------------------------------------------------------

def to_found(entry: Entry) -> repeaters.Repeater:
    """A directory entry as the repeater finder keeps them, for the code that writes a radio's memories
    and the CHIRP file (`repeaters.Book`, `TmV71Rig.write_memory`): the name is the callsign. Only the
    uplink CTCSS tone goes across; that form has no place for a DCS code or a mode."""
    return repeaters.Repeater(out=int(entry.out), offset=int(entry.offset), tone=float(entry.tone),
                              name=entry.call or entry.place[:12])


def website_url(lat: float | None = None, lon: float | None = None, band: str = "", state: str = "") -> str:
    """The page to open in the operator's own browser to search for and export repeaters. It is always
    RepeaterBook's home page: the address form of its search results could not be verified from a public
    page or from anyone's source (its wiki names the proximity search, `/repeaters/prox2.php`, but no
    parameters), and a guessed one that fails is worse than one more tap. So nothing about the operator
    is in it, not even the place; should a verified form be put here, the coordinates must be rounded to
    two decimals and nothing else added."""
    return WEBSITE
