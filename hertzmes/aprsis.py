"""APRS from the internet, RECEIVE ONLY: what stations around a place are sending, as the
APRS-IS servers pass it on.

APRS-IS is the network of volunteer-run servers that gateways feed with what they hear on
the air. A client logs in over TCP with a callsign and is sent packets as lines of text,
one packet a line, in the form a TNC's monitor prints (`ax25.parse_tnc2` reads it).

`Feed` logs in with the passcode -1, which the network takes as "receive only", asks for
everything within so many kilometres of a place, and hands each packet on as an
`ax25.Report`. IT NEVER SENDS A PACKET: the only lines it ever writes are its login line and
`#filter` lines (`Feed._send` refuses anything else), so nothing it does can reach the air.
No Qt and nothing outside the standard library.

WHAT LEAVES THE COMPUTER: the callsign and the middle of the circle asked for go to the
server, in the login line. The place is rounded first (`filter_spec`): to a tenth of a
degree, about 11 km, for a circle of 50 km or more, and to a hundredth below that. Nothing
is sent before the server has greeted the way an APRS-IS server does.

Where the facts came from.
Read on 2026-12-03 at www.aprs-is.net/Connecting.aspx and /javAPRSFilter.aspx:
- the login line is `user mycall[-ss] pass passcode[ vers softwarename softwarevers[ UDP
  udpport][ servercommand]]`, its fields separated by spaces; the page's own example is
  `user AE5PL-TS pass -1 vers testsoftware 1.0_05 filter r/33.25/-96.5/50`;
- "-1 is used for receive-only", and only clients with a valid passcode may send data;
- the software's name and its version are one word each, without spaces;
- the server answers a connection "with a line starting with a #" and acknowledges the
  login with another; lines that begin with `#` are comments, and most servers send one
  from time to time when nothing else is passing;
- no line may be longer than 512 bytes with its CR LF (LINE_MAX is a little more generous);
- port 14580 is the "user-defined feed": until a filter is given it passes only messages
  addressed to the client;
- `r/lat/lon/dist` passes "posits and objects within dist km from lat/lon", lat and lon in
  signed decimal degrees (south and west negative), up to nine of them;
- a filter is given in the login line (the preferred way), or later "as a separate comment
  line (#filter r/33/-97/200)".
FROM MEMORY, not on those pages:
- the address `rotate.aprs2.net`, which hands out the Tier 2 servers in turn;
- the wording of the login acknowledgement, `# logresp CALL unverified, server T2NAME`
  ("unverified" is the normal answer to passcode -1). If a server words it otherwise the
  feed still counts itself connected at the first packet it is sent;
- that the login line ends in CR LF (the page says so only of packets);
- that servers send their idle comment about every 20 seconds (IDLE_S allows 90);
- that a receive-only client need send nothing to keep the connection.
NEVER TRIED AGAINST A REAL SERVER: only against `tests/aprsis_server.py`.
"""

from __future__ import annotations

import re
import select
import socket
import threading
import time

from . import __version__, ax25

HOST, PORT = "rotate.aprs2.net", 14580
SOFTWARE = "Hertzmes"           # the one-word name in the login line
RECEIVE_ONLY = "-1"             # the only passcode this module ever sends
LINE_MAX = 600                  # bytes: a longer line is thrown away unread
KM_DEFAULT, KM_MAX = 150, 1000  # the circle asked for, and the widest one that will be asked for
COARSE_KM = 50                  # from this radius up the middle of the circle is given to 0.1 degree
RETRY_S, RETRY_MAX_S = 5.0, 120.0   # wait before trying again: doubled after each failure, up to the cap
STEADY_S = 30.0                 # a connection that lasted this long puts the wait back to RETRY_S
CONNECT_S = 10.0                # how long one address is given to answer
GREETING_S = 10.0               # how long the server is given to say its first line
IDLE_S = 90.0                   # a server that has said nothing for this long is taken as gone
STOP_S = 1.5                    # the longest stop() waits for the thread
ADDRESSES = 4                   # of the addresses a name stands for, how many are tried in one go
_TICK = 0.25                    # how often the thread looks whether it has been told to stop
# the only two kinds of line that are ever written to a server, in full
_LOGIN_LINE = r"user [A-Z0-9-]{3,9} pass -1 vers [!-~]+ [!-~]+ filter r/-?\d+\.\d+/-?\d+\.\d+/\d+"
_FILTER_LINE = r"#filter r/-?\d+\.\d+/-?\d+\.\d+/\d+"


def login_callsign(text: str) -> str:
    """The callsign as the login line carries it: capitals, `/P` and the like left off, an
    SSID kept. ValueError when there is none or it could not be a callsign."""
    call = max((text or "").strip().upper().split("/"), key=len)
    if not call:
        raise ValueError("APRS from the internet needs the station's callsign")
    if not re.fullmatch(r"(?=[A-Z0-9]*[A-Z])[A-Z0-9]{3,7}(-[A-Z0-9]{1,2})?", call) or len(call) > 9:
        raise ValueError(f"{text!r} cannot be used as a callsign on APRS-IS")
    return call


def _place(lat: float, lon: float, km: float) -> tuple[float, float, int]:
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("the place is not on the globe")
    return float(lat), float(lon), int(max(1, min(KM_MAX, round(km))))


def filter_spec(lat: float, lon: float, km: float = KM_DEFAULT) -> str:
    """The range filter for a circle: "r/38.1/-84.5/150". The middle is rounded (see the
    top of this file) and the radius kept between 1 and KM_MAX km."""
    lat, lon, km = _place(lat, lon, km)
    places = 1 if km >= COARSE_KM else 2
    return f"r/{round(lat, places) + 0.0:.{places}f}/{round(lon, places) + 0.0:.{places}f}/{km}"


def login_line(callsign: str, lat: float, lon: float, km: float = KM_DEFAULT, version: str = __version__) -> str:
    """The one line that logs a receive-only client in, without its line ending."""
    words = re.sub(r"\s+", "_", (version or "").strip()) or "0"
    return (f"user {login_callsign(callsign)} pass {RECEIVE_ONLY} vers {SOFTWARE} {words} "
            f"filter {filter_spec(lat, lon, km)}")


def q_construct(line: str) -> tuple[str, str]:
    """How a packet came into the network, from the line `on_report` is given: the q
    construct and the name after it, ("qAR", "N0GATE") for a packet a gateway heard on the
    air, ("qAC", "T2SERVER") for one a station sent in over the internet. ("", "") when the
    line has none. `ax25.parse_tnc2` leaves these out of the frame's path."""
    hops = line.partition(":")[0].split(",")
    for n, hop in enumerate(hops):
        if re.fullmatch(r"q[A-Z][A-Za-z]", hop):
            return hop, (hops[n + 1] if n + 1 < len(hops) else "")
    return "", ""


def _readable(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _why(error: Exception) -> str:
    if isinstance(error, socket.gaierror):
        return "the server's name could not be looked up (no internet?)"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "no answer from the server"
    if isinstance(error, ConnectionError):
        return "the connection was broken"
    return str(error) or type(error).__name__


class _Lines:
    """Bytes in, whole lines out. A line longer than the limit is thrown away, however
    many pieces it arrives in."""

    def __init__(self, limit: int = LINE_MAX):
        self.limit = limit
        self.dropped = 0
        self._buf = bytearray()
        self._skip = False              # in the middle of a line that is already too long

    def feed(self, data: bytes) -> list[bytes]:
        out: list[bytes] = []
        self._buf += data
        while True:
            end = self._buf.find(b"\n")
            if end < 0:
                break
            line = bytes(self._buf[:end]).rstrip(b"\r")
            del self._buf[:end + 1]
            if self._skip or len(line) > self.limit:
                self._skip = False
                self.dropped += 1
            else:
                out.append(line)
        if len(self._buf) > self.limit:
            self._buf.clear()
            self._skip = True
        return out


class Feed:
    """The receive-only connection, on a thread of its own.

    `on_report(report, line)` is called ON THAT THREAD for every packet: an `ax25.Report`
    (kind "other" for what `ax25.parse_aprs` does not read) and the line as the server sent
    it. `on_state(text)` is told "connecting", "connected to <server name>", "lost: <why>"
    (also when a connection could not be made) on that thread, and "stopped" from `stop()`.
    Neither may block for long; what either raises is swallowed.

    The waits are attributes (`retry_s`, `retry_max_s`, `steady_s`, `connect_s`,
    `greeting_s`, `idle_s`) so that a test can shorten them before `start()`."""

    def __init__(self, callsign: str, lat: float, lon: float, km: float = KM_DEFAULT, host: str = HOST,
                 port: int = PORT, on_report=None, on_state=None, version: str = __version__):
        self.callsign = callsign
        self.host, self.port = host, int(port)
        self.on_report, self.on_state = on_report, on_state
        self.version = version
        self.retry_s, self.retry_max_s, self.steady_s = RETRY_S, RETRY_MAX_S, STEADY_S
        self.connect_s, self.greeting_s, self.idle_s = CONNECT_S, GREETING_S, IDLE_S
        self.state = "stopped"          # the last thing on_state was told
        self.server = ""                # the name the server gave itself at the last login
        self.count = 0                  # packets handed on since start()
        self.place = _place(lat, lon, km)       # (lat, lon, km) as given, the radius within its bounds
        self._lock = threading.Lock()   # the socket and what is written to it
        self._sock: socket.socket | None = None
        self._filter = ""               # the filter the server has from us on this connection
        self._connected = False
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    # ---- for the program ------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        """Started and not stopped, whether or not a server is answering."""
        return self._stop is not None and not self._stop.is_set()

    @property
    def connected(self) -> bool:
        """Logged in to a server at this moment."""
        return self._connected

    def start(self) -> None:
        """Begin (nothing happens if it is running already). ValueError without a callsign."""
        call = login_callsign(self.callsign)
        if self.running:
            return
        self.count = 0
        stop = self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(stop, call), name="aprs-is", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Hang up. Back within about a second: the thread is given STOP_S to finish and is
        left to end by itself if it is still waiting for a name to be looked up."""
        stop, thread = self._stop, self._thread
        if stop is None or stop.is_set():
            return
        stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(STOP_S)
        self._stop = self._thread = None
        self._connected = False
        self._say(None, "stopped")

    def set_place(self, lat: float, lon: float, km: float) -> None:
        """Ask for another circle. Connected, the server is sent a `#filter` line, and only
        when the rounded filter really differs from the one it has; not connected, the next
        login carries it."""
        self.place = _place(lat, lon, km)
        self._refilter()

    # ---- the thread -----------------------------------------------------------------------------
    def _say(self, stop: threading.Event | None, text: str) -> None:
        if stop is not None and stop.is_set():
            return                      # stop() has the last word
        self.state = text
        if self.on_state is not None:
            try:
                self.on_state(text)
            except Exception:
                pass

    def _send(self, text: str) -> bool:
        """Write one line. ONLY a receive-only login line or a filter line gets through:
        anything else is a mistake in this module and is refused here, whoever asks."""
        if not re.fullmatch(_LOGIN_LINE, text) and not re.fullmatch(_FILTER_LINE, text):
            raise ValueError("only a receive-only login line and filter lines are ever sent")
        with self._lock:
            if self._sock is None:
                return False
            try:
                self._sock.sendall(text.encode("ascii") + b"\r\n")
                return True
            except OSError:
                return False

    def _refilter(self) -> None:
        spec = filter_spec(*self.place)
        if self._connected and spec != self._filter and self._send("#filter " + spec):
            self._filter = spec

    def _run(self, stop: threading.Event, call: str) -> None:
        wait = self.retry_s
        while not stop.is_set():
            self._say(stop, "connecting")
            began = time.monotonic()
            sock, why = None, ""
            try:
                sock = self._connect(stop)
                if sock is not None:
                    with self._lock:
                        self._sock = sock
                    why = self._session(stop, call, sock)
            except Exception as error:              # nothing may end this thread but stop()
                why = _why(error)
            was_in = self._hang_up(sock)
            if stop.is_set():
                break
            self._say(stop, f"lost: {why}")
            if was_in and time.monotonic() - began >= self.steady_s:
                wait = self.retry_s
            stop.wait(wait)
            wait = min(wait * 2, self.retry_max_s)

    def _hang_up(self, sock: socket.socket | None) -> bool:
        """Close this thread's connection. True if it had been logged in."""
        if sock is None:
            return False
        with self._lock:
            mine = self._sock is sock
            was_in = mine and self._connected
            if mine:
                self._sock, self._connected, self._filter = None, False, ""
        try:
            sock.close()
        except OSError:
            pass
        return was_in

    def _connect(self, stop: threading.Event) -> socket.socket | None:
        """A connected socket, or None when told to stop meanwhile. The connection is made
        without blocking so that stop() never has to wait for a server that does not answer."""
        error: Exception = OSError("the server has no address")
        for family, kind, proto, _, address in socket.getaddrinfo(self.host, self.port,
                                                                  type=socket.SOCK_STREAM)[:ADDRESSES]:
            if stop.is_set():
                return None
            sock = socket.socket(family, kind, proto)
            try:
                sock.setblocking(False)
                sock.connect_ex(address)
                until = time.monotonic() + self.connect_s
                while True:
                    if stop.is_set():
                        sock.close()
                        return None
                    _, ready, failed = select.select([], [sock], [sock], _TICK)
                    if ready or failed:
                        break
                    if time.monotonic() > until:
                        raise TimeoutError
                if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                    raise OSError(f"{self.host} port {self.port} did not accept the connection")
                sock.settimeout(_TICK)
                return sock
            except Exception as problem:
                error = problem
                sock.close()
        raise error

    def _session(self, stop: threading.Event, call: str, sock: socket.socket) -> str:
        """One connection from the greeting to its end. Why it ended comes back as words."""
        lines = _Lines(LINE_MAX)
        greeted = False
        began = heard = time.monotonic()
        while not stop.is_set():
            try:
                data = sock.recv(4096)
            except (TimeoutError, socket.timeout):
                data = None
            now = time.monotonic()
            if data == b"":
                return "the server closed the connection"
            if data:
                heard = now
                for line in lines.feed(data):
                    if greeted:
                        self._line(stop, line)
                    elif not line.startswith(b"#"):
                        return "what answered is not an APRS-IS server"     # and it is told nothing
                    else:
                        greeted = True
                        place = self.place
                        if not self._send(login_line(call, *place, version=self.version)):
                            return "the connection was broken"
                        self._filter = filter_spec(*place)
            if not greeted and now - began > self.greeting_s:
                return "the server did not greet"
            if now - heard > self.idle_s:
                return f"nothing heard from the server for {self.idle_s:.0f} seconds"
        return ""

    def _logged_in(self, stop: threading.Event, server: str) -> None:
        if stop.is_set():
            return
        self.server = server
        self._connected = True
        self._say(stop, f"connected to {server}")
        self._refilter()                # the place may have changed while the login was on its way

    def _line(self, stop: threading.Event, raw: bytes) -> None:
        if raw.startswith(b"#"):
            # "# logresp N0ABC unverified, server T2NAME": unverified is what -1 is answered with
            m = re.match(r"#\s*logresp\s+\S+\s+\w+(?:\s*,\s*server\s+([^\s,]+))?", raw.decode("latin-1"))
            if m and not self._connected:
                self._logged_in(stop, m.group(1) or self.host)
            return
        try:
            frame = ax25.parse_tnc2(raw.decode("latin-1"))      # byte for byte
        except ValueError:
            return
        if not self._connected:                     # a server that words its acknowledgement differently
            self._logged_in(stop, self.host)
        report = ax25.parse_aprs(frame)
        self.count += 1
        if self.on_report is not None and not stop.is_set():
            try:
                self.on_report(report, _readable(raw))
            except Exception:
                pass
