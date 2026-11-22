"""Listen to WSJT-X (and the programs that speak its protocol, such as JTDX and MSHV).

WSJT-X reports what it is doing in UDP datagrams, by default to 127.0.0.1 port 2237
(Settings > Reporting > UDP Server). This module only listens: it never sends
anything back, so it cannot make WSJT-X transmit, change frequency or log.

The format is WSJT-X's NetworkMessage (GPLv3 source, NetworkMessage.hpp): big-endian
Qt QDataStream fields behind a magic number, a schema number and a message type.
Four types are read here: 0 heartbeat, 1 status, 2 decode, 5 contact logged.
"""

from __future__ import annotations

import socket
import struct
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from .ft8.qso import parse as parse_message

MAGIC = 0xADBCCBDA
DEFAULT_ADDRESS = "127.0.0.1:2237"
HEARTBEAT, STATUS, DECODE, QSO_LOGGED, CLOSE = 0, 1, 2, 5, 6
# the one-character mode marks WSJT-X puts on decodes, for when no status has named the mode
MODE_MARKS = {"~": "FT8", "+": "FT4", "#": "JT65", "@": "JT9", "&": "MSK144", ":": "Q65",
              "$": "JT4", "`": "FST4", "^": "JT9"}


class FormatError(ValueError):
    """Not a WSJT-X datagram, or one cut short."""


@dataclass
class Heartbeat:
    id: str
    version: str = ""


@dataclass
class Status:
    id: str
    dial_hz: int = 0
    mode: str = ""
    dx_call: str = ""
    transmitting: bool = False
    de_call: str = ""
    de_grid: str = ""


@dataclass
class Decode:
    id: str
    new: bool = True
    ms: int = 0              # time of day, milliseconds after 00:00 UTC
    snr: int = 0
    dt: float = 0.0
    df: int = 0
    mode: str = ""           # WSJT-X's one-character mark
    message: str = ""
    low_confidence: bool = False
    off_air: bool = False    # played back from a recording, not heard now


@dataclass
class QsoLogged:
    """A contact the operator has just saved in WSJT-X's own log."""
    id: str
    call: str = ""
    grid: str = ""
    freq: int = 0            # Hz, the transmit frequency
    mode: str = ""
    sent: str = ""
    rcvd: str = ""
    name: str = ""
    comments: str = ""
    ts: float = 0.0          # Unix time the contact started (ended, if WSJT-X gave no start)


@dataclass
class Close:
    id: str


@dataclass
class Heard:
    """One station heard by WSJT-X, ready for the heard-station log."""
    call: str
    grid: str                # the word after the callsigns: a locator, or a report, or ""
    snr: int
    freq: int                # dial frequency, Hz (0 if WSJT-X has not said yet)
    mode: str


class _Reader:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def _take(self, fmt: str):
        size = struct.calcsize(fmt)
        if self.i + size > len(self.d):
            raise FormatError("datagram cut short")
        (value,) = struct.unpack_from(fmt, self.d, self.i)
        self.i += size
        return value

    def u8(self) -> int:
        return self._take(">B")

    def boolean(self) -> bool:
        return self._take(">B") != 0

    def u32(self) -> int:
        return self._take(">I")

    def i32(self) -> int:
        return self._take(">i")

    def u64(self) -> int:
        return self._take(">Q")

    def f64(self) -> float:
        return self._take(">d")

    def text(self) -> str:
        n = self.u32()
        if n == 0xFFFFFFFF:                  # Qt's "null string"
            return ""
        if self.i + n > len(self.d):
            raise FormatError("datagram cut short")
        raw = self.d[self.i:self.i + n]
        self.i += n
        return raw.decode("utf-8", "replace")

    def datetime(self) -> float:
        """A Qt QDateTime as Unix time (0.0 for an empty one)."""
        day = self._take(">q")               # Julian day number
        ms = self.u32()                      # milliseconds after midnight
        spec = self.u8()                     # 0 local time, 1 UTC, 2 offset from UTC, 3 time zone
        offset = 0
        if spec == 2:
            offset = self.i32()
        elif spec == 3:
            raise FormatError("a time with a named time zone is not read")
        if ms == 0xFFFFFFFF or not 2_400_000 < day < 2_600_000:
            return 0.0
        return (day - 2_440_588) * 86400.0 + ms / 1000.0 - offset

    @property
    def more(self) -> bool:
        return self.i < len(self.d)


def parse(data: bytes):
    """One datagram -> Heartbeat, Status, Decode or Close; None for a type not read here.
    Raises FormatError for anything that is not a WSJT-X message."""
    r = _Reader(data)
    if r.u32() != MAGIC:
        raise FormatError("not a WSJT-X datagram")
    schema = r.u32()
    if not 1 <= schema <= 3:
        raise FormatError(f"unknown schema {schema}")
    kind, ident = r.u32(), r.text()
    if kind == HEARTBEAT:
        version = ""
        if r.more:
            r.u32()                          # highest schema the sender accepts
            version = r.text() if r.more else ""
        return Heartbeat(ident, version)
    if kind == STATUS:
        st = Status(ident, dial_hz=r.u64(), mode=r.text(), dx_call=r.text())
        r.text()                             # report
        r.text()                             # transmit mode
        r.boolean()                          # transmit enabled
        st.transmitting = r.boolean()
        try:                                 # later fields were added over the years: take what is there
            r.boolean()                      # decoding
            r.u32()                          # receive audio frequency
            r.u32()                          # transmit audio frequency
            st.de_call = r.text()
            st.de_grid = r.text()
        except FormatError:
            pass
        return st
    if kind == DECODE:
        d = Decode(ident, new=r.boolean(), ms=r.u32(), snr=r.i32(), dt=r.f64(), df=r.u32(),
                   mode=r.text(), message=r.text())
        if r.more:
            d.low_confidence = r.boolean()
        if r.more:
            d.off_air = r.boolean()
        return d
    if kind == QSO_LOGGED:
        ended = r.datetime()
        q = QsoLogged(ident, call=r.text().strip().upper(), grid=r.text().strip(), freq=r.u64(), mode=r.text().strip(),
                      sent=r.text().strip(), rcvd=r.text().strip())
        q.ts = ended
        try:                                 # the rest is welcome but not needed to log the contact
            r.text()                         # transmit power
            q.comments = r.text().strip()
            q.name = r.text().strip()
            started = r.datetime()
            if started:
                q.ts = started
        except FormatError:
            pass
        return q
    if kind == CLOSE:
        return Close(ident)
    return None


def heard_from(decode: Decode, status: Status | None = None) -> Heard | None:
    """The sending station of a decode, or None for free text, a replay, or a decode WSJT-X
    itself doubts."""
    if not decode.new or decode.off_air or decode.low_confidence:
        return None
    words = decode.message.replace(" ", " ").split()
    while words and words[-1] in ("?", "a1", "a2", "a3", "a4", "a5", "a6", "a7"):
        words.pop()                          # WSJT-X's own marks after the message
    p = parse_message(" ".join(words))
    if p is None or not p.de:
        return None
    mode = (status.mode if status and status.mode else "") or MODE_MARKS.get(decode.mode, decode.mode)
    return Heard(p.de, p.extra, decode.snr, status.dial_hz if status else 0, mode)


def split_address(text: str) -> tuple[str, int]:
    text = (text or DEFAULT_ADDRESS).strip()
    host, sep, port = text.rpartition(":")
    if not sep:
        host, port = text, "2237"
    try:
        number = int(port)
        socket.inet_aton(host)
    except (ValueError, OSError):
        raise ValueError(f"not an address: {text!r} (expected something like {DEFAULT_ADDRESS})") from None
    if not 0 <= number <= 65535:         # 0 asks the system for any free port (used by the tests)
        raise ValueError(f"not a port number: {number}")
    return host, number


def open_socket(address: str) -> socket.socket:
    """A socket WSJT-X's reports arrive on. A group address (224.0.0.1 and the like) is joined,
    which lets several programs listen at once; a plain address belongs to one listener."""
    host, port = split_address(address)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if 224 <= int(host.split(".")[0]) <= 239:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", port))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(host) + socket.inet_aton("127.0.0.1"))
        else:
            sock.bind((host, port))
        sock.settimeout(0.5)
    except OSError:
        sock.close()
        raise
    return sock


class Listener(QObject):
    heard = Signal(object)               # Heard
    logged = Signal(object)              # QsoLogged: the operator saved a contact in WSJT-X
    stateChanged = Signal(str)           # one line for the operator

    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = False
        self.address = ""
        self.port = 0                    # the port actually bound (useful when asked for port 0)
        self.state = "The WSJT-X feed is off."
        self.count = 0                   # stations passed on since it was started
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._status: dict[str, Status] = {}
        self._versions: dict[str, str] = {}

    def _say(self, text: str) -> None:
        if text != self.state:
            self.state = text
            self.stateChanged.emit(text)

    def start(self, address: str = DEFAULT_ADDRESS) -> bool:
        self.stop()
        try:
            self._sock = open_socket(address)
        except ValueError as e:
            self._say(f"WSJT-X feed not started: {e}.")
            return False
        except OSError as e:
            self._say(f"WSJT-X feed not started: cannot listen on {address} ({e.strerror or e}). "
                      "Another program may already be using that port.")
            return False
        self.address, self.port = address, self._sock.getsockname()[1]
        self.count = 0
        self._status.clear()
        self._versions.clear()
        self._stop.clear()
        self.running = True
        self._say(f"Listening for WSJT-X on {address}: nothing received yet.")
        self._thread = threading.Thread(target=self._run, args=(self._sock,), name="wsjtx", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self.running:
            self.running = False
            self._say("The WSJT-X feed is off.")

    def _describe(self, ident: str) -> str:
        st = self._status.get(ident)
        name = ident + (f" {self._versions[ident]}" if self._versions.get(ident) else "")
        where = f": {st.mode} on {st.dial_hz / 1e6:.3f} MHz" if st and st.dial_hz else ""
        return f"{name}{where}, {self.count} station report{'' if self.count == 1 else 's'} received."

    def _run(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                data, _ = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break                        # closed by stop()
            try:
                msg = parse(data)
            except FormatError:
                continue                     # something else is using the port: ignore it
            if isinstance(msg, Heartbeat):
                if msg.version:
                    self._versions[msg.id] = msg.version
                self._say(self._describe(msg.id))
            elif isinstance(msg, Status):
                self._status[msg.id] = msg
                self._say(self._describe(msg.id))
            elif isinstance(msg, Decode):
                h = heard_from(msg, self._status.get(msg.id))
                if h is not None:
                    self.count += 1
                    self.heard.emit(h)
                    self._say(self._describe(msg.id))
            elif isinstance(msg, QsoLogged):
                if msg.call and msg.freq:
                    self.logged.emit(msg)
            elif isinstance(msg, Close):
                self._status.pop(msg.id, None)
                self._say(f"{msg.id} has closed. Still listening on {self.address}.")
