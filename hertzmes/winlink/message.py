"""Winlink 2000 message structure (the "B2" message format) and its proposals.

Port of fbb/message.go, header.go, message_body.go, mid.go and proposal.go
of wl2k-go by Martin Hebnes Pedersen LA5NTA
(https://github.com/la5nta/wl2k-go, MIT licence).

A message on the wire is an RFC 822 style header, a blank line, the body
(exactly "Body:" bytes) and then each attachment (exactly the size given in
its "File:" header), every section followed by CRLF.

Header values are kept as str holding the raw wire bytes one-to-one
(ISO-8859-1), so a parsed message serialises back to the same bytes. Use the
properties (subject, to, text ...) for decoded values.
"""

from __future__ import annotations

import base64
import codecs
import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable

from . import lzhuf
from .errors import WinlinkError

DEFAULT_CHARSET = "ISO-8859-1"       # what RMS Express and the CMS actually use
DEFAULT_TRANSFER_ENCODING = "8bit"
DATE_FORMAT = "%Y/%m/%d %H:%M"       # always UTC
MAX_MID_LENGTH = 12
MAX_SUBJECT_LENGTH = 128
MAX_FILENAME_LENGTH = 255
_MAX_BODY_LINE = 1000 - 2            # bytes per body line, excluding CRLF

# Other layouts seen in the wild (RMS Relay, BPQ Mail); tried after DATE_FORMAT.
_DATE_FORMATS = (DATE_FORMAT, "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M", "%Y%m%d%H%M%S")

PRIVATE = "Private"

# Proposal codes and answers as they appear on the wire.
PROP_B2 = "C"                        # LZHUF compressed B2 message
ACCEPT, REJECT, DEFER = "+", "-", "="


# ---- addresses ----------------------------------------------------------------
@dataclass(frozen=True)
class Address:
    proto: str
    addr: str

    def __str__(self) -> str:
        return f"{self.proto}:{self.addr}" if self.proto else self.addr

    @classmethod
    def parse(cls, text: str) -> Address:
        """N0CALL, N0CALL@winlink.org (both a plain Winlink address) or an
        internet address, which gets the SMTP: prefix the system expects."""
        text = text.strip()
        parts = text.split(":")
        if len(parts) == 2:
            a = cls(parts[0], parts[1])
        else:
            parts = text.split("@")
            if len(parts) == 1:
                a = cls("", text)
            elif parts[1].lower() == "winlink.org":
                a = cls("", parts[0])
            else:
                a = cls("SMTP", text)
        return a if a.proto else cls("", a.addr.upper())


# ---- RFC 2047 words, the way Go's mime package writes them ----------------------
def _q_bytes(raw: bytes) -> str:
    out = []
    for b in raw:
        if b == 0x20:
            out.append("_")
        elif 0x21 <= b <= 0x7E and b not in b"=?_":
            out.append(chr(b))
        else:
            out.append(f"={b:02X}")
    return "".join(out)


def _needs_encoding(raw: bytes) -> bool:
    return any((b < 0x20 or b > 0x7E) and b != 0x09 for b in raw)


def encode_word(text: str, charset: str = DEFAULT_CHARSET) -> str:
    """Q-encode text if it is not plain ASCII; header fields must be ASCII only."""
    if charset.lower() != "utf-8":
        raw = text.encode(charset, "replace")
        if not _needs_encoding(raw):
            return raw.decode("ascii")
        return f"=?{charset}?q?{_q_bytes(raw)}?="
    if not _needs_encoding(text.encode("utf-8")):
        return text
    # UTF-8 is split into several words so none exceeds 75 characters.
    limit = 75 - len("=?UTF-8?q?") - len("?=")
    words, cur, cur_len = [], "", 0
    for ch in text:
        raw = ch.encode("utf-8")
        enc = _q_bytes(raw)
        enc_len = 1 if len(enc) == 1 else 3 * len(raw)
        if cur_len + enc_len > limit:
            words.append(cur)
            cur, cur_len = "", 0
        cur += enc
        cur_len += enc_len
    words.append(cur)
    return " ".join(f"=?{charset}?q?{w}?=" for w in words)


_WORD = re.compile(r"=\?([^?\s]+)\?([bBqQ])\?([^?\s]*)\?=")


def _decode_one(m: re.Match) -> str:
    charset, enc, payload = m.group(1), m.group(2).lower(), m.group(3)
    try:
        if enc == "b":
            raw = base64.b64decode(payload, validate=True)
        else:
            raw = re.sub(rb"=([0-9A-Fa-f]{2})", lambda h: bytes([int(h.group(1), 16)]),
                         payload.replace("_", " ").encode("latin-1"))
        return raw.decode(charset)
    except (ValueError, LookupError):
        return m.group(0)            # leave a word we cannot decode as it is


def decode_header(value: str) -> str:
    """Decode a header value: RFC 2047 words if present, otherwise raw bytes
    that are UTF-8 or ISO-8859-1 depending on which system last touched them."""
    if "=?" in value:
        # White space between two adjacent encoded words is not part of the text.
        value = re.sub(r"(\?=)\s+(?==\?)", r"\1", value)
        return _WORD.sub(_decode_one, value)
    raw = value.encode("latin-1", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return value


# ---- helpers --------------------------------------------------------------------
def canonical_key(key: str) -> str:
    """Mid, Content-Type ... header names are case-insensitive."""
    return "-".join(p[:1].upper() + p[1:].lower() for p in key.strip().split("-"))


def parse_date(text: str) -> datetime | None:
    """Date header to an aware UTC datetime. Empty gives None; garbage raises."""
    text = text.strip()
    if not text:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    try:
        d = parsedate_to_datetime(text)      # ordinary e-mail dates
    except (TypeError, ValueError):
        raise WinlinkError(f"cannot read message date {text!r}") from None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def generate_mid(callsign: str) -> str:
    """Unique 12 character message id: Base32 of an MD5 over time and callsign.

    The reference hashes a nanosecond timestamp; random bytes are mixed in
    here because the Windows clock is too coarse to guarantee uniqueness."""
    payload = f"{time.time_ns()}-{os.urandom(8).hex()}-{callsign}".encode("utf-8")
    return base64.b32encode(hashlib.md5(payload).digest()).decode("ascii")[:MAX_MID_LENGTH]


def _text_to_body(text: str) -> bytes:
    """CRLF line ends, lines of at most 1000 bytes, default charset."""
    out = bytearray()
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()                  # a final newline does not start another line
    for line in lines:
        raw = line.removesuffix("\r").encode(DEFAULT_CHARSET, "replace")
        while True:
            out += raw[:_MAX_BODY_LINE] + b"\r\n"
            raw = raw[_MAX_BODY_LINE:]
            if not raw:
                break
    return bytes(out)


@dataclass
class Attachment:
    name: str
    data: bytes = b""

    @property
    def size(self) -> int:
        return len(self.data)


# ---- the message ----------------------------------------------------------------
class Message:
    def __init__(self) -> None:
        self.header: dict[str, list[str]] = {}
        self.body: bytes = b""
        self.files: list[Attachment] = []

    # -- raw header access ---------------------------------------------------
    def get(self, key: str) -> str:
        v = self.header.get(canonical_key(key))
        return v[0] if v else ""

    def get_all(self, key: str) -> list[str]:
        return list(self.header.get(canonical_key(key), ()))

    def set(self, key: str, value: str) -> None:
        self.header[canonical_key(key)] = [value]

    def add(self, key: str, value: str) -> None:
        self.header.setdefault(canonical_key(key), []).append(value)

    def remove(self, key: str) -> None:
        self.header.pop(canonical_key(key), None)

    # -- decoded fields ------------------------------------------------------
    @property
    def mid(self) -> str:
        return self.get("Mid")

    @property
    def type(self) -> str:
        return self.get("Type")

    @property
    def mbo(self) -> str:
        return self.get("Mbo")

    @property
    def sender(self) -> str:
        """The From header as an address string (N0CALL or SMTP:user@host)."""
        return str(Address.parse(self.get("From")))

    @property
    def to(self) -> list[str]:
        return [str(Address.parse(a)) for a in self.get_all("To")]

    @property
    def cc(self) -> list[str]:
        return [str(Address.parse(a)) for a in self.get_all("Cc")]

    @property
    def receivers(self) -> list[str]:
        return self.to + self.cc

    def is_only_receiver(self, addr: str) -> bool:
        r = self.receivers
        return len(r) == 1 and r[0].lower() == str(Address.parse(addr)).lower()

    @property
    def subject(self) -> str:
        return decode_header(self.get("Subject"))

    @subject.setter
    def subject(self, text: str) -> None:
        self.set("Subject", encode_word(text, DEFAULT_CHARSET))

    @property
    def date(self) -> datetime | None:
        """UTC date of the message; None when missing or unreadable."""
        try:
            return parse_date(self.get("Date"))
        except WinlinkError:
            return None

    @date.setter
    def date(self, when: datetime) -> None:
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        self.set("Date", when.astimezone(timezone.utc).strftime(DATE_FORMAT))

    @property
    def body_size(self) -> int:
        """Size of the body as declared by the Body header."""
        try:
            return max(0, int(self.get("Body")))
        except ValueError:
            return 0

    @property
    def charset(self) -> str:
        m = re.search(r'charset\s*=\s*"?([^";\s]+)', self.get("Content-Type"), re.I)
        return m.group(1) if m else DEFAULT_CHARSET

    @property
    def text(self) -> str:
        """The body as text."""
        try:
            codec = codecs.lookup(self.charset).name
        except LookupError:
            codec = "latin-1"
        return self.body.decode(codec, "replace")

    @text.setter
    def text(self, text: str) -> None:
        self.set("Content-Transfer-Encoding", DEFAULT_TRANSFER_ENCODING)
        self.set("Content-Type", f"text/plain; charset={DEFAULT_CHARSET}")
        self.body = _text_to_body(text)
        self.set("Body", str(len(self.body)))

    def add_file(self, name: str, data: bytes) -> None:
        if not name:
            raise WinlinkError("an attachment needs a file name")
        f = Attachment(name, bytes(data))
        self.files.append(f)
        self.add("File", f"{f.size} {encode_word(name, DEFAULT_CHARSET)}")

    # -- checks ----------------------------------------------------------------
    def validate(self) -> None:
        """Raise if the Winlink system would refuse this message."""
        subject = self.get("Subject")
        if not self.mid:
            raise WinlinkError("message has no MID")
        if len(self.mid) > MAX_MID_LENGTH:
            raise WinlinkError("message MID is too long")
        if not self.receivers:
            raise WinlinkError("message has no recipient")
        if not self.get("From"):
            raise WinlinkError("message has no From address")
        if self.body_size == 0:
            raise WinlinkError("message body is empty")
        if not subject:
            raise WinlinkError("message has no subject")
        if len(subject) > MAX_SUBJECT_LENGTH:
            raise WinlinkError("message subject is too long")
        for f in self.files:
            if len(f.name) > MAX_FILENAME_LENGTH:
                raise WinlinkError(f"attachment file name too long: {f.name}")

    # -- wire format -------------------------------------------------------------
    def to_bytes(self) -> bytes:
        mid = self.mid
        if not mid:
            raise WinlinkError("message has no MID")
        parse_date(self.get("Date"))                 # refuse to write a bad date
        lines = [f"Mid: {mid}\r\n"]                  # Mid is defined to come first
        for key in sorted(k for k in self.header if k.lower() != "mid"):
            lines += [f"{key}: {v.strip()}\r\n" for v in self.header[key]]
        out = bytearray("".join(lines).encode("latin-1", "replace"))
        out += b"\r\n"
        out += self.body
        if self.files:
            out += b"\r\n"
        for f in self.files:                         # same order as the File headers
            out += f.data + b"\r\n"
        return bytes(out)

    @classmethod
    def from_bytes(cls, data: bytes) -> Message:
        m = cls()
        # Messages with stray CRLFs before the header have been seen on the air.
        pos = len(data) - len(data.lstrip(b"\t\n\v\f\r "))
        last = ""
        while True:
            nl = data.find(b"\n", pos)
            if nl < 0:
                raise WinlinkError("message header is incomplete")
            line = data[pos:nl].rstrip(b"\r").decode("latin-1")
            pos = nl + 1
            if not line:
                break
            if line[0] in " \t" and last:            # folded header line
                m.header[last][-1] += " " + line.strip(" \t")
                continue
            key, sep, value = line.partition(":")
            if not sep or not key.strip():
                raise WinlinkError(f"malformed message header line: {line[:40]!r}")
            last = canonical_key(key)
            m.header.setdefault(last, []).append(value.strip(" \t"))

        m.body, pos = _read_section(data, pos, m.body_size, "body")
        for value in m.get_all("File"):
            size, sep, name = value.partition(" ")
            if not sep or not size.isdigit():
                raise WinlinkError(f"cannot read attachment header {value!r}")
            # Winlink Express may send the name as raw UTF-8 or ISO-8859-1.
            blob, pos = _read_section(data, pos, int(size), "attachment")
            m.files.append(Attachment(decode_header(name), blob))
        parse_date(m.get("Date"))
        return m

    def proposal(self) -> Proposal:
        """Validate, serialise and compress the message for forwarding."""
        self.validate()
        raw = self.to_bytes()
        packed = lzhuf.compress(raw)
        return Proposal(code=PROP_B2, msg_type="EM", mid=self.mid,
                        title=self.subject or "No title", size=len(raw),
                        compressed_size=len(packed), data=packed)

    def __repr__(self) -> str:
        return f"<Message {self.mid} {self.subject!r} from {self.sender}>"


def _read_section(data: bytes, pos: int, size: int, what: str) -> tuple[bytes, int]:
    """Take size bytes at pos; they must be followed by CRLF or the end of data."""
    blob = data[pos:pos + size]
    if len(blob) != size:
        raise WinlinkError(f"message {what} is cut short")
    pos += size
    nl = data.find(b"\n", pos)
    if nl < 0:
        return blob, len(data)
    if data[pos:nl + 1] != b"\r\n":
        raise WinlinkError(f"message {what} is longer than its header says")
    return blob, nl + 1


def new_message(mycall: str, to: Iterable[str], subject: str, body: str,
                attachments: Iterable[Attachment | tuple[str, bytes]] = (),
                cc: Iterable[str] = ()) -> Message:
    """A private message from mycall, ready for the outbox."""
    if isinstance(to, str):
        to = [to]
    m = Message()
    m.set("Mid", generate_mid(mycall))
    m.date = datetime.now(timezone.utc)
    m.set("From", str(Address.parse(mycall)))
    m.set("Mbo", mycall)
    m.set("Type", PRIVATE)
    for a in to:
        m.add("To", str(Address.parse(a)))
    for a in cc:
        m.add("Cc", str(Address.parse(a)))
    m.subject = subject
    m.text = body
    for f in attachments:
        if isinstance(f, Attachment):
            m.add_file(f.name, f.data)
        else:
            m.add_file(f[0], f[1])
    return m


# ---- proposals --------------------------------------------------------------------
@dataclass
class PendingMessage:
    """Details the CMS announces about a waiting message (;PM: line)."""
    mid: str
    to: str
    sender: str
    subject: str
    size: int


@dataclass
class Proposal:
    """An offer to transfer one message, ours or the remote station's."""
    code: str = PROP_B2
    msg_type: str = "EM"
    mid: str = ""
    title: str = ""                  # the subject; only known for ours until received
    size: int = 0                    # uncompressed message size
    compressed_size: int = 0
    data: bytes = field(default=b"", repr=False)   # the compressed message
    answer: str = ""                 # ACCEPT, REJECT or DEFER once answered
    offset: int = 0
    pending: PendingMessage | None = None

    @property
    def complete(self) -> bool:
        return len(self.data) == self.compressed_size

    @property
    def precedence(self) -> int:
        """0 flash, 1 immediate, 2 priority, 3 routine (lower goes first)."""
        for level, mark in enumerate(("//WL2K Z/", "//WL2K O/", "//WL2K P/")):
            if mark in self.title:
                return level
        return 3

    def message(self) -> Message:
        return Message.from_bytes(lzhuf.decompress(self.data))
