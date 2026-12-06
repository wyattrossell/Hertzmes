"""Winlink forms: the standard ones, forms brought in from elsewhere, and forms made here.

A Winlink form is three files. A TEMPLATE (`Something.txt`) says which web page is filled in,
which one shows the result, and how the message is written from the fields:

    Form: ICS213_Initial.html,ICS213_Initial_Viewer.html
    ReplyTemplate: ICS213_SendReply.0
    To:
    Subject: ICS-213: <var Subjectline>
    Msg:
    1. Incident Name: <var inc_name>
    ...

What goes on the air is an ordinary message: the text made from the `Msg:` part, and one
attached file, `RMS_Express_Form_<viewer name>.xml`, holding every field. A station without the
form reads the text; one that has the form shows the viewer page with the fields put in. That is
how Winlink Express does it, and it is done the same way here so that the two understand each
other. The details (the attachment's name and layout, the template keywords, the insertion tags
and how fields come back from the web page) follow Pat's implementation
(github.com/la5nta/pat, internal/forms), read on 2026-12-05.

The standard forms are web pages with a good deal of script in them, so they are filled in in a
web browser, as in Winlink Express: `Server` hands the page to the browser on this computer only
(127.0.0.1) and takes the fields back when Submit is pressed. Forms made here (`Spec`) are
written out as the same three files, so that any Winlink program can use them, with one more
(`.form.json`) from which Hertzmes can show them in a window of its own.

No Qt here."""

from __future__ import annotations

import html
import json
import re
import secrets
import shutil
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape as xml_escape

from . import __version__, config

STANDARD = "Standard_Forms"          # the folder Winlink's standard forms come in
MINE = "My Forms"                    # forms added or made on this computer
VERSION_FILE = "Standard_Forms_Version.dat"
XML_PREFIX, XML_SUFFIX = "RMS_Express_Form_", ".xml"
PROGRAM = f"Hertzmes {__version__}"
NOT_AVAILABLE = "(Not available)"    # what a position tag reads when nothing is known
SEQ_FORMAT = "%03d"                  # my choice: Pat takes the format from its settings
MAX_POST = 10_000_000
MAX_XML = 2_000_000
SPEC_SUFFIX = ".form.json"


class FormError(Exception):
    """Something about a form that the operator should be told in words."""


# ----------------------------------------------------------------------------- files

def read_text(path: Path) -> str:
    """A form file as text. They are written on Windows: UTF-8 with or without a mark, or the
    Western code page."""
    raw = Path(path).read_bytes()
    for codec in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(codec)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _key(line: str) -> tuple[str, str]:
    """A template line as (keyword in lower case, the rest); ("", line) when it has no colon."""
    head, colon, rest = line.partition(":")
    return (head.strip().lower(), rest) if colon else ("", line)


@dataclass
class Template:
    """One form as its template file describes it."""
    path: Path
    root: Path                       # the tree it was found in
    mine: bool                       # in MY FORMS (it may be changed and deleted)
    text: str
    input_form: str = ""             # file names as the template writes them
    display_form: str = ""
    reply_template: str = ""

    @property
    def name(self) -> str:
        return self.path.stem

    @property
    def folder(self) -> str:
        try:
            rel = self.path.parent.relative_to(self.root)
        except ValueError:
            return ""
        return rel.as_posix() if rel.parts else ""

    @property
    def key(self) -> str:
        """What a setting remembers this form by."""
        where = MINE if self.mine else STANDARD
        return "/".join(p for p in (where, self.folder, self.path.name) if p)

    @property
    def spec_path(self) -> Path:
        return self.path.with_name(self.path.stem + SPEC_SUFFIX)

    @property
    def made_here(self) -> bool:
        return self.mine and self.spec_path.is_file()

    def header(self, keyword: str) -> str:
        """The value of a line such as To: or Subject: above the Msg: line, as written."""
        for line in self.text.splitlines():
            key, rest = _key(line)
            if key == "msg":
                break
            if key == keyword.lower():
                return rest.strip()
        return ""

    def body(self) -> str:
        """The Msg: part as written, tags and all."""
        lines = self.text.splitlines()
        for i, line in enumerate(lines):
            key, rest = _key(line)
            if key == "msg":
                return "\n".join(([rest] if rest.strip() else []) + lines[i + 1:])
        return ""


def read_template(path: Path, root: Path | None = None, mine: bool = False) -> Template:
    """Read a template file. FormError if it is not one (it has neither a Form: nor a Msg: line)."""
    path = Path(path)
    try:
        text = read_text(path)
    except OSError as e:
        raise FormError(f"cannot read {path.name}: {e}") from e
    t = Template(path, Path(root) if root else path.parent, mine, text)
    is_template = False
    for line in text.splitlines():
        key, rest = _key(line)
        if key == "msg":
            is_template = True
        elif key == "form":
            is_template = True
            first, _, second = rest.partition(",")
            t.input_form, t.display_form = first.strip(), second.strip()
        elif key == "replytemplate":
            t.reply_template = rest.strip()
    if not is_template:
        raise FormError(f"{path.name} is not a form template: it has no Form: or Msg: line")
    return t


def standard_dir() -> Path | None:
    """Where the standard forms are: in the data folder if they were put there, otherwise the
    folder kept beside the program."""
    for base in (config.data_dir() / "forms", Path(__file__).resolve().parent.parent,
                 Path(__file__).resolve().parent):
        p = base / STANDARD
        if p.is_dir():
            return p
    return None


def my_dir() -> Path:
    p = config.data_dir() / "forms" / MINE
    p.mkdir(parents=True, exist_ok=True)
    return p


def safe_file_name(text: str) -> str:
    """A file name from words the operator typed."""
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", text)
    clean = re.sub(r"\s+", " ", clean).strip(" .")
    return clean[:60]


class Library:
    """Every form on this computer: the standard tree and MY FORMS."""

    def __init__(self, standard: Path | None = None, mine: Path | None = None):
        self.standard = standard
        self.mine = mine
        self.templates: list[Template] = []
        self._files: dict[str, Path] = {}
        self.scan()

    def scan(self) -> None:
        self.templates, self._files = [], {}
        for root, mine in ((self.mine, True), (self.standard, False)):     # MY FORMS win a tie of names
            if root is None or not Path(root).is_dir():
                continue
            for p in sorted(Path(root).rglob("*")):
                if not p.is_file():
                    continue
                ext = p.suffix.lower()
                if ext in (".html", ".htm", ".0", ".txt"):
                    self._files.setdefault(p.name.lower(), p)
                if ext == ".txt" and p.name not in ("Changelog.txt",):
                    try:
                        self.templates.append(read_template(p, root, mine))
                    except FormError:
                        pass                                        # a text file that is not a template
        self.templates.sort(key=lambda t: (not t.mine, t.folder.lower(), t.name.lower()))

    def version(self) -> str:
        """The version of the standard forms, "" when they are not here."""
        if self.standard is None:
            return ""
        try:
            return "".join(read_text(Path(self.standard) / VERSION_FILE).split())
        except OSError:
            return ""

    def folders(self) -> list[str]:
        """The groups to choose from, MY FORMS first."""
        seen: dict[str, None] = {}
        for t in self.templates:
            seen.setdefault(MINE if t.mine else (t.folder.split("/")[0] or STANDARD), None)
        return list(seen)

    def group_of(self, t: Template) -> str:
        return MINE if t.mine else (t.folder.split("/")[0] or STANDARD)

    def by_key(self, key: str) -> Template | None:
        return next((t for t in self.templates if t.key == key), None)

    def resolve(self, name: str, beside: Path | None = None) -> Path | None:
        """The file a template names: in the template's own folder first (as written, then with
        .html, .0 and .txt added), then anywhere among the forms by its name alone."""
        name = (name or "").strip()
        if not name:
            return None
        base = Path(name.replace("\\", "/")).name          # a name, never a path out of the folder
        if beside is not None:
            for extra in ("", ".html", ".0", ".txt"):
                p = Path(beside) / (base + extra)
                if p.is_file():
                    return p
        for extra in ("", ".html", ".0", ".txt"):
            p = self._files.get((base + extra).lower())
            if p is not None:
                return p
        return None

    def input_path(self, t: Template) -> Path | None:
        return self.resolve(t.input_form, t.path.parent)

    def display_path(self, t: Template) -> Path | None:
        return self.resolve(t.display_form, t.path.parent)

    def reply_for(self, name: str) -> Template | None:
        """The reply template a received form names (`ICS213_SendReply.0`), if it is here."""
        base = Path((name or "").replace("\\", "/")).name
        if not base:
            return None
        if not Path(base).suffix:
            base += ".0"
        p = self._files.get(base.lower())
        if p is None:
            return None
        try:
            return read_template(p, p.parent, False)
        except FormError:
            return None

    # ---- MY FORMS ------------------------------------------------------------------------
    def add(self, source: Path) -> Template:
        """Bring a form in from somewhere else: the template and the pages it names are copied
        into MY FORMS. FormError if the file is not a template or a page it names is missing."""
        if self.mine is None:
            raise FormError("there is no folder for your own forms")
        source = Path(source)
        t = read_template(source)
        wanted = [source]
        for name in (t.input_form, t.display_form, t.reply_template):
            if not name:
                continue
            p = Library(None, None).resolve(name, source.parent) or self.resolve(name)
            if p is None:
                raise FormError(f"{source.name} names the page {name}, which is not in its folder. Keep the "
                                "form's files together and add it again.")
            wanted.append(p)
            if p.suffix.lower() == ".0":                    # a reply template names pages of its own
                try:
                    r = read_template(p)
                except FormError:
                    continue
                for more in (r.input_form, r.display_form):
                    q = Library(None, None).resolve(more, p.parent) if more else None
                    if q is not None:
                        wanted.append(q)
        Path(self.mine).mkdir(parents=True, exist_ok=True)
        for p in dict.fromkeys(wanted):
            target = Path(self.mine) / p.name
            if target.resolve() != p.resolve():
                shutil.copyfile(p, target)
        self.scan()
        return read_template(Path(self.mine) / source.name, self.mine, True)

    def files_of(self, t: Template) -> list[Path]:
        """The files that belong to one of MY FORMS and to no other of them."""
        def named(tt: Template) -> set[Path]:
            got = set()
            for name in (tt.input_form, tt.display_form, tt.reply_template):
                p = self.resolve(name, tt.path.parent)
                if p is None or p.parent != tt.path.parent:
                    continue
                got.add(p)
                if p.suffix.lower() == ".0":                # the reply template's own pages
                    try:
                        r = read_template(p)
                    except FormError:
                        continue
                    for more in (r.input_form, r.display_form):
                        q = self.resolve(more, p.parent)
                        if q is not None and q.parent == p.parent:
                            got.add(q)
            return got

        others: set[Path] = set()
        for o in self.templates:
            if o.mine and o.path != t.path:
                others |= named(o)
        mine = [t.path] + sorted(named(t) - others)
        if t.spec_path.is_file():
            mine.append(t.spec_path)
        return mine

    def delete(self, t: Template) -> None:
        """Remove one of MY FORMS from the disk. The standard forms are never deleted here."""
        if not t.mine:
            raise FormError("a standard form is hidden, not deleted")
        for p in self.files_of(t):
            try:
                p.unlink()
            except OSError as e:
                raise FormError(f"cannot delete {p.name}: {e}") from e
        self.scan()

    def save_text(self, t: Template, to: str, subject: str, body: str) -> Template:
        """Keep a template whose address, subject or text was changed by hand. One of MY FORMS is
        rewritten; a standard form is left alone and a copy goes into MY FORMS, which finds the
        standard pages by their names."""
        head = []
        for line in t.text.splitlines():
            key, _ = _key(line)
            if key == "msg":
                break
            if key in ("to", "subject", "subj"):
                continue
            if line.strip():
                head.append(line.rstrip())
        text = "\r\n".join(head + [f"To: {to.strip()}", f"Subject: {subject.strip()}", "Msg:"]
                           + body.replace("\r\n", "\n").split("\n")) + "\r\n"
        if t.mine:
            target = t.path
        else:
            if self.mine is None:
                raise FormError("there is no folder for your own forms")
            Path(self.mine).mkdir(parents=True, exist_ok=True)
            target = Path(self.mine) / t.path.name
        target.write_bytes(text.encode("utf-8"))
        self.scan()
        return read_template(target, self.mine, True)


# ----------------------------------------------------------------------------- the station

@dataclass
class Station:
    """What the tags say about the sending station."""
    callsign: str = ""
    grid: str = ""
    lat: float | None = None
    lon: float | None = None
    source: str = ""                 # where the position is from, in words for the form
    gps: bool = False                # the position is a GPS fix
    internet: bool = False


def _dm(value: float, pos: str, neg: str, width: int) -> str:
    deg = int(abs(value))
    return f"{deg:0{width}d}-{(abs(value) - deg) * 60:05.2f}{pos if value >= 0 else neg}"


def tags(station: Station, now: datetime | None = None, reply=None, seq: int = 0,
         form_folder: str = "") -> dict[str, str]:
    """Every insertion tag and its value. The same names are written <Tag> in a template and
    {Tag} in a page. `reply`: the message being answered (a winlink Message), for the reply tags."""
    local = (now or datetime.now().astimezone()).astimezone()
    utc = local.astimezone(timezone.utc)
    lat, lon = station.lat, station.lon
    here = lat is not None and lon is not None
    t = {
        "MsgSender": station.callsign, "Callsign": station.callsign, "Sender": station.callsign,
        "ProgramVersion": PROGRAM,
        "DateTime": local.strftime("%Y-%m-%d %H:%M:%S"),
        "UDateTime": utc.strftime("%Y-%m-%d %H:%M:%SZ"),
        "Date": local.strftime("%Y-%m-%d"), "UDate": utc.strftime("%Y-%m-%dZ"),
        "UDTG": utc.strftime("%d%H%MZ %b %Y").upper(),
        "Time": local.strftime("%H:%M:%S"), "UTime": utc.strftime("%H:%M:%SZ"),
        "Day": local.strftime("%A"), "UDay": utc.strftime("%A"),
        "GPS": f"{_dm(lat, 'N', 'S', 2)} {_dm(lon, 'E', 'W', 3)}" if here else NOT_AVAILABLE,
        "GPS_DECIMAL": (f"{abs(lat):.4f}{'N' if lat >= 0 else 'S'} {abs(lon):.4f}{'E' if lon >= 0 else 'W'}"
                        if here else NOT_AVAILABLE),
        "GPS_SIGNED_DECIMAL": f"{lat:.4f} {lon:.4f}" if here else NOT_AVAILABLE,
        "GPSValid": "YES" if station.gps and here else "NO",
        "GridSquare": station.grid,
        "Latitude": f"{lat:.4f}" if here else "", "Longitude": f"{lon:.4f}" if here else "",
        "GPSLatitude": f"{lat:.4f}" if here else "", "GPSLongitude": f"{lon:.4f}" if here else "",
        "Location_Source": station.source if here else "",
        "InternetAvailable": "YES" if station.internet else "NO",
        "decimal_separator": ".",
        "MsgIsReply": "True" if reply is not None else "False",
        "MsgIsForward": "False", "MsgIsAcknowledgement": "False",
        "SeqNum": SEQ_FORMAT % seq,
        "FormFolder": form_folder,
        "MsgTo": "", "MsgCc": "", "MsgSubject": "", "MsgP2P": "", "Speed": "", "course": "",
    }
    if reply is not None:
        when = reply.date
        lw = when.astimezone() if when else None
        uw = when.astimezone(timezone.utc) if when else None
        xml = b""
        for f in getattr(reply, "files", []):
            if f.name.startswith(XML_PREFIX) and f.name.endswith(XML_SUFFIX):
                xml = f.data
        t.update({
            "MsgOriginalSubject": reply.subject, "MsgOriginalSender": reply.sender,
            "MsgOriginalBody": reply.text, "MsgOriginalID": reply.mid,
            "MsgOriginalDate": lw.strftime("%Y-%m-%d %H:%M:%S") if lw else "",
            "MsgOriginalUtcDate": uw.strftime("%Y-%m-%dZ") if uw else "",
            "MsgOriginalUtcTime": uw.strftime("%H:%M:%SZ") if uw else "",
            "MsgOriginalLocalDate": lw.strftime("%Y-%m-%d") if lw else "",
            "MsgOriginalLocalTime": lw.strftime("%H:%M:%S") if lw else "",
            "MsgOriginalDTG": uw.strftime("%d%H%MZ %b %Y").upper() if uw else "",
            "MsgOriginalSize": str(len(reply.text.encode("utf-8"))),
            "MsgOriginalAttachmentCount": str(len(getattr(reply, "files", []))),
            "MsgOriginalXML": xml.decode("utf-8", "replace"),
        })
    return t


def substitute(text: str, found_tags: dict[str, str], values: dict[str, str], page: bool = False,
               convert=lambda v: v) -> str:
    """Tags and fields put into a template (<Tag>, <var name>) or a page ({Tag}, {var name}). The
    case of a name and spaces round it do not matter. A field nobody filled in leaves nothing
    behind; a tag that is not known is left as it is (in a page it may be script). It is done in
    one pass, so that what is put in is never searched for tags itself. `convert` is applied to
    every value put in."""
    opener, closer = (r"\{", r"\}") if page else ("<", ">")
    tag_of = {k.lower(): v for k, v in found_tags.items()}
    val_of = {k.lower(): v for k, v in values.items()}
    known = "|".join(re.escape(k) for k in sorted(val_of, key=len, reverse=True))
    # after "var": a name that was filled in (it may hold spaces), or else one plain word, so
    # that script such as {var n = 1;} is left alone
    name = (f"(?:{known})|" if known else "") + r"[\w.\-]{1,60}"
    tag_names = "|".join(re.escape(k) for k in sorted(tag_of, key=len, reverse=True)) or r"(?!)"
    pattern = re.compile(opener + r"\s*(?:var\s+(?P<var>" + name + r")|(?P<tag>" + tag_names + r"))\s*" + closer,
                         re.IGNORECASE)

    def put(m: re.Match) -> str:
        if m.group("tag") is not None:
            return convert(tag_of[m.group("tag").lower()])
        return convert(val_of.get(m.group("var").lower(), ""))

    return pattern.sub(put, text)


# ----------------------------------------------------------------------------- the message

@dataclass
class Built:
    """A message made from a filled-in form, ready for the compose window."""
    to: str = ""
    cc: str = ""
    subject: str = ""
    body: str = ""
    files: list[tuple[str, bytes]] = field(default_factory=list)
    form: str = ""                   # the form's name, for the operator


class Sequence:
    """The running number some forms put in their subject (<SeqNum>), kept between runs."""

    def __init__(self, path: Path | None = None):
        self.path = path or (config.data_dir() / "forms" / "sequence.json")

    def get(self) -> int:
        try:
            return int(config.load_json(self.path, {}).get("n", 0))
        except (TypeError, ValueError, AttributeError):
            return 0

    def set(self, n: int) -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        config.save_json(self.path, {"n": int(n)})
        return int(n)


def _xml_name(key: str) -> str:
    """A field's name as an XML element: the name itself, with anything XML forbids made a _."""
    name = re.sub(r"[^A-Za-z0-9_.\-]", "_", key.strip())
    return name if re.match(r"[A-Za-z_]", name or "0") else "_" + name


def form_xml(params: dict[str, str], values: dict[str, str]) -> bytes:
    """The attached file: the form's parameters, then every field, sorted by name."""
    order = ("xml_file_version", "rms_express_version", "submission_datetime", "senders_callsign",
             "grid_square", "display_form", "reply_template")
    out = ['<?xml version="1.0" encoding="UTF-8"?>', "<RMS_Express_Form>", "    <form_parameters>"]
    for k in order:
        out.append(f"        <{k}>{xml_escape(params.get(k, ''))}</{k}>")
    out += ["    </form_parameters>", "    <variables>"]
    for k in sorted(values):
        name = _xml_name(k)
        out.append(f"        <{name}>{xml_escape(str(values[k]).strip())}</{name}>")
    out += ["    </variables>", "</RMS_Express_Form>"]
    return ("\n".join(out)).encode("utf-8")


def xml_name(display_form: str) -> str:
    """The attachment's file name for a form whose viewer page is `display_form`."""
    stem = Path(display_form.replace("\\", "/")).name
    stem = stem[:-len(Path(stem).suffix)] if Path(stem).suffix else stem
    name = XML_PREFIX + stem + XML_SUFFIX
    return name if len(name) <= 255 else stem + XML_SUFFIX


def build(template: Template, values: dict[str, str], station: Station, library: Library | None = None,
          now: datetime | None = None, reply=None, sequence: Sequence | None = None) -> Built:
    """Write the message a filled-in form becomes. `values`: the fields, by name."""
    vals = {str(k).strip().lower(): ("" if v is None else str(v)) for k, v in values.items()}
    vals["msgisreply"] = "True" if reply is not None else "False"
    if reply is not None:
        vals.setdefault("msgoriginalbody", reply.text)
    vals.setdefault("msgsender", station.callsign)
    for k in ("msgto", "msgcc", "msgsubject", "msgbody", "msgp2p", "txtstr"):
        vals.setdefault(k, "")
    for k in ("msgisforward", "msgisacknowledgement"):
        vals.setdefault(k, "False")
    vals.setdefault("msgseqnum", "0")
    sequence = sequence or Sequence()
    seq = sequence.get()
    out = Built(form=template.name)
    in_body, body = False, []
    for raw in template.text.splitlines():
        line = substitute(raw, tags(station, now, reply, seq), vals)
        if in_body:
            body.append(line)
            continue
        key, rest = _key(line)
        if key == "msg":
            in_body = True
            if rest.strip():
                body.append(rest)
        elif key in ("def", "define"):
            name, eq, value = rest.partition("=")
            if eq and name.strip():
                vals[name.strip().lower()] = value.strip()
        elif key in ("subject", "subj"):
            out.subject = " ".join(rest.split())
        elif key == "to":
            out.to = rest.strip()
        elif key == "cc":
            out.cc = rest.strip()
        elif key == "seqinc":
            try:
                step = int(rest.strip() or "1")
            except ValueError:
                step = 0
            seq = sequence.set(seq + step)
        elif key == "seqset":
            try:
                seq = sequence.set(int(rest.strip()))
            except ValueError:
                pass
    out.body = "\n".join(body).rstrip() + "\n"
    if reply is not None:
        when = f"{reply.date:%Y-%m-%d %H:%M} UTC" if reply.date else ""
        out.body += f"--- {when} {reply.sender} wrote: ---\n" + "".join(
            f">{ln}\n" for ln in reply.text.splitlines())
    n = 1
    while f"attached_text{n}" in vals or f"attached_file{n}" in vals:      # a form may bring files of its own
        text, name = vals.pop(f"attached_text{n}", ""), vals.pop(f"attached_file{n}", "")
        if text:
            out.files.append((name.strip() or "FormData.txt", text.encode("utf-8")))
        n += 1
    if template.display_form:
        shown = template.display_form
        reply_name = template.reply_template
        if library is not None:
            p = library.display_path(template)
            shown = p.name if p is not None else shown
            r = library.resolve(reply_name, template.path.parent) if reply_name else None
            reply_name = r.name if r is not None else reply_name
        when = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        params = {"xml_file_version": "1.0", "rms_express_version": PROGRAM,
                  "submission_datetime": when.strftime("%Y%m%d%H%M%S"),
                  "senders_callsign": station.callsign, "grid_square": station.grid,
                  "display_form": shown, "reply_template": reply_name}
        out.files.insert(0, (xml_name(shown), form_xml(params, vals)))
    return out


# ----------------------------------------------------------------------------- a form received

@dataclass
class Received:
    """The form a message carries."""
    params: dict[str, str]
    values: dict[str, str]

    @property
    def display_form(self) -> str:
        return self.params.get("display_form", "")

    @property
    def reply_template(self) -> str:
        return self.params.get("reply_template", "")


def form_file(message):
    """The attached form file of a message, or None."""
    found = None
    for f in getattr(message, "files", []):
        if f.name.startswith(XML_PREFIX) and f.name.lower().endswith(XML_SUFFIX):
            found = f
    return found


def parse_xml(data: bytes) -> Received:
    """Read an attached form file. FormError if it is not one. A file that defines entities of
    its own is refused: no form needs them, and they are how such files are made dangerous."""
    if len(data) > MAX_XML:
        raise FormError("the form file is too large to be one")
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper():
        raise FormError("the form file is not a plain form file")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as e:
        raise FormError(f"the form file cannot be read: {e}") from e
    if root.tag != "RMS_Express_Form":
        raise FormError("the attached file is not a Winlink form")

    def children(tag: str) -> dict[str, str]:
        node = root.find(tag)
        return {} if node is None else {c.tag: "".join(c.itertext()) for c in node}

    return Received(children("form_parameters"), children("variables"))


_SUBMIT_URLS = [re.compile(p, re.IGNORECASE) for p in (
    r"http://\{FormServer\}:\{FormPort\}", r"http://localhost:\{FormPort\}", r"http://localhost:8001")]


def fill_page(page: str, found_tags: dict[str, str], values: dict[str, str], submit: str = "",
              host: str = "", port: str = "") -> str:
    """A form's page with tags and fields put in. `submit`: where its Submit button sends the
    fields ("" for a page that is only looked at). Values are made safe for a web page, so that
    nothing a message brings can become part of the page itself."""
    for rx in _SUBMIT_URLS:
        page = rx.sub(lambda _m: submit, page)
    page = re.sub(r"\{FormServer\}", host, page, flags=re.IGNORECASE)
    page = re.sub(r"\{FormPort\}", port, page, flags=re.IGNORECASE)
    return substitute(page, found_tags, values, page=True, convert=lambda v: html.escape(str(v), quote=True))


def plain_view(received: Received, title: str = "") -> str:
    """A page that simply lists a form's fields, for a form whose viewer is not on this computer."""
    rows = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>"
                   for k, v in sorted(received.values.items()) if v.strip())
    name = html.escape(title or received.display_form or "Form")
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>" + name + "</title><style>"
            "body{font-family:Arial,sans-serif;margin:24px}th{text-align:left;vertical-align:top;padding:4px 14px 4px 0;"
            "color:#345}td{white-space:pre-wrap;padding:4px 0}table{border-collapse:collapse}</style></head><body>"
            f"<h2>{name}</h2><p>The page that shows this form is not on this computer, so its fields are listed "
            f"as they were sent.</p><table>{rows}</table></body></html>")


def view_page(received: Received, library: Library, station: Station) -> str:
    """The page that shows a received form with its fields in place."""
    name = received.display_form
    path = library.resolve(name if Path(name).suffix else name + ".html") if name else None
    if path is None or path.suffix.lower() not in (".html", ".htm"):
        return plain_view(received)
    return fill_page(read_text(path), tags(station), {k.lower(): v for k, v in received.values.items()})


# ----------------------------------------------------------------------------- the browser's side

_DONE = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Hertzmes</title></head><body "
         "style='font-family:Arial,sans-serif;margin:40px'><h2>The form is back in Hertzmes.</h2>"
         "<p>You can close this window.</p><script>window.close()</script></body></html>")


def parse_post(content_type: str, body: bytes) -> dict[str, str]:
    """The fields a browser sent: names in lower case, the first value of each."""
    out: dict[str, str] = {}
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind == "multipart/form-data":
        msg = BytesParser(policy=policy.HTTP).parsebytes(
            b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name or part.get_filename():
                continue
            raw = part.get_payload(decode=True) or b""
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp1252", "replace")
            out.setdefault(str(name).strip().lower(), text.replace("\r\n", "\n"))
    elif kind == "application/x-www-form-urlencoded":
        for k, v in urllib.parse.parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True):
            out.setdefault(k.strip().lower(), v.replace("\r\n", "\n"))
    else:
        raise FormError("the browser sent the form in a way that is not understood")
    return out


class Server:
    """Hands form pages to a web browser on this computer and takes the fields back.

    It listens on 127.0.0.1 only, on a port the system picks. Every page has an address with a
    random part, a filled-in form is taken once, and fields are accepted only at such an address
    or from a page this server itself handed out, so no other web page can post a form here."""

    def __init__(self, library: Library):
        self.library = library
        self._pages: dict[str, str] = {}             # token -> page to look at
        self._fills: dict[str, tuple[str, object]] = {}     # token -> (page, what to do with the fields)
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "Hertzmes"

            def log_message(self, *_):
                pass

            def _send(self, code: int, text: str, kind: str = "text/html; charset=utf-8") -> None:
                data = text.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                kind, _, token = self.path.strip("/").partition("/")
                token = token.split("?")[0]
                with owner._lock:
                    page = owner._pages.get(token) if kind == "v" else \
                        (owner._fills.get(token) or (None,))[0] if kind == "f" else None
                if kind == "files":
                    return self._file(urllib.parse.unquote(token))
                if page is None:
                    return self._send(404, "<p>That page is not here any more. Open the form again from Hertzmes.</p>")
                self._send(200, page)

            def _file(self, rel: str) -> None:
                for root in (owner.library.mine, owner.library.standard):
                    if root is None:
                        continue
                    base = Path(root).resolve()
                    p = (base / rel).resolve()
                    if base in p.parents and p.is_file() and p.suffix.lower() in (
                            ".png", ".jpg", ".jpeg", ".gif", ".css", ".js", ".svg", ".ico"):
                        kinds = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                                 ".gif": "image/gif", ".css": "text/css", ".js": "text/javascript",
                                 ".svg": "image/svg+xml", ".ico": "image/x-icon"}
                        data = p.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", kinds[p.suffix.lower()])
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                self._send(404, "not found", "text/plain")

            def do_POST(self):
                kind, _, token = self.path.strip("/").partition("/")
                token = token.split("?")[0]
                origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
                with owner._lock:
                    if kind != "s" or token not in owner._fills:
                        # a page that builds the address itself posts to the bare server: taken only
                        # from one of our own pages, and only while exactly one form is waiting
                        ours = origin.rstrip("/").startswith(owner.base)
                        token = next(iter(owner._fills)) if ours and len(owner._fills) == 1 else ""
                    waiting = owner._fills.get(token)
                if waiting is None:
                    return self._send(404, "<p>No form is waiting for this. Open it again from Hertzmes.</p>")
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if not 0 <= length <= MAX_POST:
                    return self._send(413, "<p>Too much was sent for a form.</p>")
                try:
                    fields = parse_post(self.headers.get("Content-Type") or "", self.rfile.read(length))
                except FormError as e:
                    return self._send(400, f"<p>{html.escape(str(e))}</p>")
                with owner._lock:
                    owner._fills.pop(token, None)
                self._send(200, _DONE)
                try:
                    waiting[1](fields)
                except Exception:
                    pass                             # the operator's side reports its own trouble

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="forms", daemon=True)
        self._thread.start()

    def offer_fill(self, template: Template, station: Station, on_done, values: dict[str, str] | None = None,
                   reply=None, sequence: Sequence | None = None) -> str:
        """Make a form's page ready to be filled in and return its address. `on_done(fields)` is
        called (on another thread) when the browser sends it back."""
        path = self.library.input_path(template)
        if path is None:
            raise FormError(f"{template.name} names the page {template.input_form or '(none)'}, which is not "
                            "on this computer")
        token = secrets.token_urlsafe(16)
        try:
            rel = path.parent.relative_to(template.root).as_posix()
        except ValueError:
            rel = ""
        found = tags(station, reply=reply, seq=(sequence or Sequence()).get(),
                     form_folder=f"{self.base}/files/{urllib.parse.quote(rel)}".rstrip("/"))
        vals = {k.lower(): v for k, v in (values or {}).items()}
        if reply is not None:
            vals.setdefault("msgoriginalbody", reply.text)
        page = fill_page(read_text(path), found, vals, f"{self.base}/s/{token}", "127.0.0.1", str(self.port))
        with self._lock:
            self._fills[token] = (page, on_done)
        return f"{self.base}/f/{token}"

    def forget_fill(self, address: str) -> None:
        with self._lock:
            self._fills.pop(address.rstrip("/").rsplit("/", 1)[-1], None)

    def offer_view(self, page: str) -> str:
        """Make a page ready to be looked at and return its address."""
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._pages[token] = page
            for old in list(self._pages)[:-20]:      # the last twenty stay open
                del self._pages[old]
        return f"{self.base}/v/{token}"

    def close(self) -> None:
        try:
            self._httpd.shutdown()
            self._httpd.server_close()
        except Exception:
            pass
        self._thread.join(2.0)


# ----------------------------------------------------------------------------- forms made here

KINDS = [("line", "SHORT TEXT"), ("text", "LONG TEXT"), ("choice", "CHOICE"), ("check", "YES / NO"),
         ("datetime", "DATE + TIME"), ("number", "NUMBER"), ("heading", "HEADING")]
KIND_NAMES = dict(KINDS)
MAX_FIELDS = 60


@dataclass
class Field:
    kind: str = "line"
    label: str = ""
    options: list[str] = field(default_factory=list)     # for a choice
    in_subject: bool = False                              # its answer is added to the subject


@dataclass
class Spec:
    """A form as the operator made it."""
    title: str = ""
    to: str = ""
    fields: list[Field] = field(default_factory=list)
    version: int = 1

    def problems(self) -> str:
        """Why it cannot be saved yet, in words; "" when it can."""
        if not safe_file_name(self.title):
            return "Give the form a name."
        asked = [f for f in self.fields if f.kind != "heading"]
        if not asked:
            return "Add at least one thing to fill in."
        if len(self.fields) > MAX_FIELDS:
            return f"A form takes {MAX_FIELDS} lines at most."
        for i, f in enumerate(self.fields, 1):
            if f.kind not in KIND_NAMES:
                return f"Line {i} is of a kind this program does not know."
            if not f.label.strip():
                return f"Line {i} ({KIND_NAMES[f.kind]}) needs its words."
            if f.kind == "choice" and len([o for o in f.options if o.strip()]) < 2:
                return f"'{f.label.strip()}' needs at least two choices."
        return ""

    def names(self) -> list[str]:
        """The field name of each line ("" for a heading): made from its words, never two alike,
        and never one of the names Winlink keeps for itself."""
        taken = {"msgto", "msgcc", "msgsubject", "msgbody", "msgsender", "msgp2p", "msgisreply", "msgisforward",
                 "msgisacknowledgement", "msgseqnum", "msgoriginalbody", "txtstr", "submit", "templateversion"}
        out = []
        for f in self.fields:
            if f.kind == "heading":
                out.append("")
                continue
            base = re.sub(r"[^a-z0-9]+", "_", f.label.lower()).strip("_")[:24] or "field"
            if not base[0].isalpha():
                base = "f_" + base
            name, n = base, 2
            while name in taken:
                name, n = f"{base}_{n}", n + 1
            taken.add(name)
            out.append(name)
        return out

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> Spec:
        fields = [Field(str(f.get("kind", "line")), str(f.get("label", "")),
                        [str(o) for o in f.get("options", [])], bool(f.get("in_subject", False)))
                  for f in data.get("fields", []) if isinstance(f, dict)]
        return cls(str(data.get("title", "")), str(data.get("to", "")), fields, int(data.get("version", 1)))


def load_spec(template: Template) -> Spec | None:
    """The definition of a form made here, or None for any other form."""
    data = config.load_json(template.spec_path, None) if template.mine else None
    return Spec.from_json(data) if isinstance(data, dict) else None


def spec_defaults(spec: Spec, now: datetime | None = None) -> dict[str, str]:
    """What a new copy of the form starts with: the time, in its date and time fields."""
    now = (now or datetime.now().astimezone()).astimezone()         # the operator's own clock time
    return {name: now.strftime("%Y-%m-%d %H:%M") for f, name in zip(spec.fields, spec.names())
            if f.kind == "datetime"}


_PAGE_STYLE = ("body{font-family:Arial,Helvetica,sans-serif;margin:0;background:#eef1f4;color:#1c2733}"
               ".sheet{max-width:760px;margin:18px auto;background:#fff;border:1px solid #c5ccd3;border-radius:6px;"
               "padding:18px 24px 24px}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:22px 0 4px;"
               "padding-bottom:3px;border-bottom:2px solid #2f5d8a;color:#2f5d8a}.from{color:#566;font-size:13px;"
               "margin-bottom:14px}label{display:block;font-weight:bold;font-size:14px;margin:14px 0 4px}"
               "input[type=text],input[type=number],textarea,select{width:100%;box-sizing:border-box;font-size:16px;"
               "padding:8px;border:1px solid #9aa5b1;border-radius:4px;font-family:inherit}textarea{min-height:110px}"
               ".yn{font-weight:normal;margin-right:18px;display:inline}.yn input{transform:scale(1.4);margin-right:6px}"
               ".send{margin-top:22px;font-size:17px;padding:11px 26px;background:#2f5d8a;color:#fff;border:0;"
               "border-radius:4px}.v{white-space:pre-wrap;border-bottom:1px solid #d5dbe1;padding:3px 0 6px;"
               "min-height:20px}")


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def spec_template(spec: Spec, title: str) -> str:
    """The template file of a form made here."""
    names = spec.names()
    subject = title + "".join(f" - <var {n}>" for f, n in zip(spec.fields, names) if f.in_subject and n)
    # the address typed into the form comes back as the field msgto
    lines = [f"Form: {title} Initial.html,{title} Viewer.html", "To: <var msgto>",
             f"Subject: {subject}", "Msg:", title.upper(), ""]
    for f, name in zip(spec.fields, names):
        label = f.label.strip()
        if f.kind == "heading":
            lines += ([""] if lines[-1] else []) + [label.upper(), "-" * min(48, max(8, len(label)))]
        elif f.kind == "text":
            lines += [f"{label}:", f"<var {name}>", ""]
        else:
            lines.append(f"{label}: <var {name}>")
    lines += ["", "------------------------------------", "Sending station: <MsgSender>",
              "Sent with: <ProgramVersion>"]
    return "\r\n".join(lines) + "\r\n"


def spec_pages(spec: Spec, title: str) -> tuple[str, str]:
    """The page to fill in and the page that shows the result, for any Winlink program."""
    ask, show = [], []
    for f, name in zip(spec.fields, spec.names()):
        label = _esc(f.label.strip())
        if f.kind == "heading":
            ask.append(f"<h2>{label}</h2>")
            show.append(f"<h2>{label}</h2>")
            continue
        show.append(f"<label>{label}</label><div class=\"v\">{{var {name}}}</div>")
        if f.kind == "text":
            box = f"<textarea name=\"{name}\" id=\"{name}\"></textarea>"
        elif f.kind == "choice":
            box = (f"<select name=\"{name}\" id=\"{name}\"><option value=\"\"></option>" + "".join(
                f"<option value=\"{_esc(o.strip())}\">{_esc(o.strip())}</option>"
                for o in f.options if o.strip()) + "</select>")
        elif f.kind == "check":
            box = "".join(f"<label class=\"yn\"><input type=\"radio\" name=\"{name}\" value=\"{v}\">{v}</label>"
                          for v in ("YES", "NO"))
        elif f.kind == "number":
            box = f"<input type=\"number\" step=\"any\" name=\"{name}\" id=\"{name}\">"
        elif f.kind == "datetime":
            box = f"<input type=\"text\" name=\"{name}\" id=\"{name}\" value=\"{{DateTime}}\">"
        else:
            box = f"<input type=\"text\" name=\"{name}\" id=\"{name}\">"
        ask.append(f"<label for=\"{name}\">{label}</label>{box}")
    head = ("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{_esc(title)}</title><style>{_PAGE_STYLE}</style></head><body><div class=\"sheet\">"
            f"<h1>{_esc(title)}</h1>")
    initial = (head + "<div class=\"from\">From {MsgSender}</div>"
               "<form method=\"post\" enctype=\"multipart/form-data\" action=\"http://{FormServer}:{FormPort}\">"
               "<label for=\"msgto\">Send to (callsign or e-mail address)</label>"
               f"<input type=\"text\" name=\"msgto\" id=\"msgto\" value=\"{_esc(spec.to.strip())}\">"
               + "\n".join(ask) +
               "<input class=\"send\" type=\"submit\" name=\"Submit\" value=\"Submit\"></form></div></body></html>\n")
    viewer = (head + "<div class=\"from\">From {var msgsender}</div>" + "\n".join(show)
              + "</div></body></html>\n")
    return initial, viewer


def write_spec(spec: Spec, folder: Path, replacing: Template | None = None) -> Path:
    """Write a form made here as its files and return the template's path. `replacing`: the form
    this is a new version of (its files go if the name changed). FormError with the reason if it
    cannot be saved, or if another form already has that name."""
    why = spec.problems()
    if why:
        raise FormError(why)
    title = safe_file_name(spec.title)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{title}.txt"
    same = replacing is not None and replacing.path.resolve() == target.resolve()
    if target.exists() and not same:
        raise FormError(f"There is already a form called {title}. Give this one another name.")
    initial, viewer = spec_pages(spec, title)
    text = spec_template(spec, title)
    if replacing is not None and not same:
        for p in (replacing.path, replacing.spec_path,
                  replacing.path.with_name(replacing.path.stem + " Initial.html"),
                  replacing.path.with_name(replacing.path.stem + " Viewer.html")):
            try:
                p.unlink()
            except OSError:
                pass
    (folder / f"{title} Initial.html").write_bytes(initial.encode("utf-8"))
    (folder / f"{title} Viewer.html").write_bytes(viewer.encode("utf-8"))
    target.write_bytes(text.encode("utf-8"))
    config.save_json(folder / f"{title}{SPEC_SUFFIX}", spec.to_json())
    return target


def wait(seconds: float, done) -> bool:
    """True as soon as `done()` is, False after `seconds` (for tests and scripts)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if done():
            return True
        time.sleep(0.02)
    return bool(done())
