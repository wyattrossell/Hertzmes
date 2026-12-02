"""B2F forwarding session: handshake, proposals and compressed message transfer.

Port of fbb/wl2k.go, handshake.go, b2f.go, helpers.go and secure.go of
wl2k-go by Martin Hebnes Pedersen LA5NTA
(https://github.com/la5nta/wl2k-go, MIT licence).

A Session runs over anything with ``write(bytes)`` and
``read_some(timeout) -> bytes`` (the hertzmes.rig.transport.Transport
interface), in one of two roles:

* client (default) - we called a CMS/RMS or another station; the remote
  speaks first and we take the first turn;
* master - we answered the call and open the handshake.

Progress is reported through ``on_event(kind, text)``:

    "rx" / "tx"   a protocol line received / sent
    "status"      what is happening, in words
    "progress"    "<mid> <bytes done>/<bytes total>" during a transfer
    "error"       why the session, or one message, failed

Not in the reference, and only exercised against this module itself: a master
given a password issues the ;PQ challenge and checks the ;PR answer (wl2k-go
only implements the answering side of secure login).
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .. import __version__
from .errors import LinkLost, WinlinkError
from .message import (ACCEPT, DEFER, PROP_B2, REJECT, Message, PendingMessage, Proposal,
                      Address, decode_header, encode_word)

MAX_BLOCK = 5            # proposals per block
# Protocol maximum is 255; 125 lets a block fit an AX.25 frame of paclen 128.
MAX_CHUNK = 125
OFFSET_LIMIT = 999999    # the protocol has six digits for a restart offset
LOCAL_SID = "B2FHM$"     # B2 compressed, basic FBB, hierarchical, MID, BID

_SOH, _STX, _EOT = 1, 2, 4
_MAX_TITLE = 300         # a title/offset field is at most 255 bytes by construction

# This salt was found in paclink-unix's source code (via wl2k-go).
_SECURE_SALT = bytes([
    77, 197, 101, 206, 190, 249,
    93, 200, 51, 243, 93, 237,
    71, 94, 239, 138, 68, 108,
    70, 185, 225, 137, 217, 16,
    51, 122, 193, 48, 194, 195,
    198, 175, 172, 169, 70, 84,
    61, 62, 104, 186, 114, 52,
    61, 168, 66, 129, 192, 208,
    187, 249, 232, 193, 41, 113,
    41, 45, 240, 16, 29, 228,
    208, 228, 61, 20])

EventFn = Callable[[str, str], None]


class _Told(WinlinkError):
    """A failure the remote already knows about, so it is not echoed back."""


def secure_login_response(challenge: str, password: str) -> str:
    """Eight digit answer to a ;PQ: challenge."""
    digest = hashlib.md5(challenge.encode("utf-8") + password.encode("utf-8")
                         + _SECURE_SALT).digest()
    pr = digest[3] & 0x3F
    for i in (2, 1, 0):
        pr = (pr << 8) | digest[i]
    return f"{pr:08d}"[-8:]


def is_login_failure(error: str) -> bool:
    """True if an error text from a session says the secure login failed."""
    return "secure login failed" in error.lower()


# ---- line level helpers -----------------------------------------------------------
def _clean(raw: bytes) -> str:
    return raw.decode("latin-1").strip().strip("\x00").strip()


def _remote_error(line: str) -> str:
    """Text of a '*** something went wrong' line, or '' if it is not one."""
    if not line.startswith("*"):
        return ""
    return line[line.rindex("*") + 1:].strip()


def parse_sid(line: str) -> str:
    """Option letters of a [name-version-options] line, e.g. 'B2FWIHJM$'."""
    m = re.search(r"\[.*-(.*)\]", line)
    if not m:
        raise WinlinkError(f"bad SID line: {line}")
    return m.group(1).upper()


def _parse_fw(line: str) -> list[str]:
    if not line.startswith(";FW: "):
        raise WinlinkError("malformed forward line")
    # A password hash may follow each address after '|'; it is of no use to us.
    return [str(Address.parse(a.split("|")[0])) for a in line[5:].split(" ") if a]


def _parse_pm(line: str) -> PendingMessage | None:
    parts = line.removeprefix(";PM: ").split(" ", 4)      # TO MID SIZE FROM SUBJECT
    if len(parts) != 5:
        return None
    size = int(parts[2]) if parts[2].isdigit() else 0
    return PendingMessage(mid=parts[1], to=str(Address.parse(parts[0])),
                          sender=str(Address.parse(parts[3])), subject=parts[4], size=size)


def parse_proposal(line: str) -> Proposal:
    """FC EM TJKYEIMMHSRB 527 123 0 -> Proposal. Only type C carries details."""
    p = Proposal(code=line[1:2], msg_type="")
    if p.code in ("A", "B"):
        return p                     # plain FBB proposals: recognised, never accepted
    if p.code not in ("C", "D"):
        raise WinlinkError(f"unsupported proposal code {p.code!r}")
    parts = line[3:].split(" ")
    if len(parts) < 5:
        raise WinlinkError(f"malformed proposal: {line}")
    if len(parts) > 5:
        raise WinlinkError(f"too many parts in proposal: {line}")
    if parts[0] not in ("EM", "CM"):
        raise WinlinkError(f"expected message type CM or EM, but found {parts[0]}")
    p.msg_type, p.mid = parts[0], parts[1]
    p.size = int(parts[2]) if parts[2].isdigit() else 0
    p.compressed_size = int(parts[3]) if parts[3].isdigit() else 0
    return p


def parse_proposal_answer(line: str, props: list[Proposal]) -> None:
    """Apply an 'FS +-=' answer line to the proposals it answers, in order."""
    s = line.removeprefix("FS").strip()
    i = 0
    while s:
        if i >= len(props):
            raise WinlinkError("got answer for more proposals than expected")
        p, c, s = props[i], s[0], s[1:]
        if c in "Yy+":
            p.answer = ACCEPT
        elif c in "NnRr-":
            p.answer = REJECT        # the remote already has it
        elif c in "Ll=Hh":
            p.answer = DEFER
        elif c in "Aa!":             # accept, starting at an offset
            m = re.match(r"\d+", s)
            if not m:
                raise WinlinkError("got offset request without offset")
            p.answer = ACCEPT
            p.offset = int(m.group())
            s = s[m.end():]
            if p.offset > OFFSET_LIMIT:   # RMS Express is known to ask for this
                p.offset = 0
        else:
            raise WinlinkError(f"invalid character ({c}) in proposal answer line")
        i += 1


def _line_sum(line: str) -> int:
    return sum(line.encode("latin-1", "replace")) + 0x0D


# ---- buffered reading over read_some ------------------------------------------------
class _Reader:
    def __init__(self, transport: Any, timeout: float, aborted: Callable[[], bool]):
        self._t = transport
        self._timeout = timeout
        self._aborted = aborted
        self._buf = bytearray()
        self._pos = 0

    def _fill(self) -> None:
        if self._pos > 8192:
            del self._buf[:self._pos]
            self._pos = 0
        deadline = time.monotonic() + self._timeout
        while True:
            if self._aborted():
                raise LinkLost("session aborted")
            left = deadline - time.monotonic()
            if left <= 0:
                raise LinkLost("timed out waiting for the remote station")
            started = time.monotonic()
            try:
                data = self._t.read_some(min(left, 0.5))
            except Exception as e:           # each transport has its own error type
                raise LinkLost(f"connection lost: {e}") from e
            if data:
                self._buf += data
                return
            if time.monotonic() - started < 0.005:
                time.sleep(0.005)            # a transport that polls instead of waiting

    def arrives_within(self, seconds: float) -> bool:
        """True as soon as something is waiting to be read; False if nothing came in that time."""
        end = time.monotonic() + seconds
        while self._pos >= len(self._buf):
            left = end - time.monotonic()
            if left <= 0:
                return False
            if self._aborted():
                raise LinkLost("session aborted")
            started = time.monotonic()
            try:
                data = self._t.read_some(min(left, 0.25))
            except Exception as e:
                raise LinkLost(f"connection lost: {e}") from e
            if data:
                self._buf += data
            elif time.monotonic() - started < 0.005:
                time.sleep(0.005)            # a transport that polls instead of waiting
        return True

    def byte(self) -> int:
        while self._pos >= len(self._buf):
            self._fill()
        b = self._buf[self._pos]
        self._pos += 1
        return b

    def peek_line_start(self) -> int:
        """First byte of the next line, without consuming it. A line feed left
        over from a remote that ends its lines with CR LF is skipped."""
        while True:
            while self._pos >= len(self._buf):
                self._fill()
            if self._buf[self._pos] != 0x0A:
                return self._buf[self._pos]
            self._pos += 1

    def exact(self, n: int) -> bytes:
        while len(self._buf) - self._pos < n:
            self._fill()
        out = bytes(self._buf[self._pos:self._pos + n])
        self._pos += n
        return out

    def until(self, term: int, limit: int) -> bytes:
        """Bytes up to term, which is consumed but not returned."""
        while True:
            i = self._buf.find(term, self._pos)
            if i >= 0:
                out = bytes(self._buf[self._pos:i])
                self._pos = i + 1
                return out
            if len(self._buf) - self._pos > limit:
                raise WinlinkError("remote sent an over-long line")
            self._fill()


# ---- the session -----------------------------------------------------------------------
@dataclass
class SessionResult:
    sent: list[str] = field(default_factory=list)       # MIDs delivered and confirmed
    rejected: list[str] = field(default_factory=list)   # MIDs the remote already had
    deferred: list[str] = field(default_factory=list)   # MIDs the remote wants later
    received: list[Message] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    remote_sid: str = ""
    completed: bool = False                             # the session ended with FQ

    @property
    def ok(self) -> bool:
        return self.completed and not self.errors

    @property
    def login_failed(self) -> bool:
        return any(is_login_failure(e) for e in self.errors)


class Session:
    """One B2F exchange. Create, call run() once, read the result."""

    def __init__(self, transport: Any, mycall: str, target: str, grid: str = "", *,
                 password: str = "",
                 outbound: Iterable[Message] = (),
                 answer: Callable[[Proposal], str] | None = None,
                 on_event: EventFn | None = None,
                 on_received: Callable[[Message], None] | None = None,
                 on_sent: Callable[[str, bool], None] | None = None,
                 master: bool = False,
                 collect_all: bool = False,
                 motd: Iterable[str] = (),
                 hello: Callable[[], Iterable[str]] | None = None,
                 on_comment: Callable[[str], None] | None = None,
                 timeout: float = 120.0):
        """
        password     Winlink account password; needed when the remote sends a
                     ;PQ: challenge. For a master: require this password.
        outbound     messages to offer.
        answer       called for each message offered to us; returns ACCEPT,
                     REJECT (we already have it) or DEFER. Default: accept.
        on_received  called with each message as soon as it has arrived; an
                     exception aborts the session so the remote keeps the message.
        on_sent      called as (mid, already_had) once the remote has confirmed.
        collect_all  for a master that is a gateway to somewhere else, as a CMS is: it
                     names no stations it collects for, so the caller hands over all its
                     mail, and `outbound` is offered as given (the owner has already
                     chosen what this caller may have).
        hello        called when our side of the handshake is sent; returns extra comment
                     lines (each beginning with ";") that go out straight after the SID.
                     The calling station sends its handshake after reading the other's, so
                     its lines can answer what `on_comment` was given.
        on_comment   called with each comment line of the remote's handshake that this
                     protocol does not know. Other software ignores such lines. An exception
                     ends the session.
        timeout      seconds of silence after which the link is given up.
        """
        self.mycall = mycall.upper()
        self.target = target.upper()
        self.grid = grid
        self.master = master
        self.collect_all = collect_all
        self.result = SessionResult()
        self.remote_fw: list[str] = []      # stations the remote collects mail for
        self._t = transport
        self._password = password
        self._pending = list(outbound)
        self._answer = answer
        self._on_event = on_event
        self._on_received = on_received
        self._on_sent = on_sent
        self._motd = list(motd)
        self._hello = hello
        self._on_comment = on_comment
        self._abort = False
        self._rd = _Reader(transport, timeout, lambda: self._abort)
        self._props: dict[str, Proposal] = {}        # compressing is slow: do it once
        self._pm: dict[str, PendingMessage] = {}
        self._challenge = ""                          # the one we issue as master
        self._response = ""                           # the remote's ;PR: answer
        self._remote_no_msgs = False
        self._quit_sent = False
        self._quit_received = False
        self._started = False
        self._login_answered = False                  # a ;PR: answer went out...
        self._heard_since = False                     # ...and the remote has said something since
        self._starred = ""                            # the last '***' line of the remote's greeting

    def abort(self) -> None:
        """Stop the session from another thread; run() returns with an error."""
        self._abort = True

    # -- plumbing ----------------------------------------------------------------
    def _event(self, kind: str, text: str) -> None:
        if self._on_event:
            self._on_event(kind, text)

    def _write(self, data: bytes) -> None:
        if self._abort:
            raise LinkLost("session aborted")
        try:
            self._t.write(data)
        except Exception as e:
            raise LinkLost(f"connection lost: {e}") from e

    def _send_line(self, line: str) -> None:
        self._event("tx", line)
        self._write(line.encode("latin-1", "replace") + b"\r")

    def _next_line(self, remote_errors: bool = True) -> str:
        line = _clean(self._rd.until(0x0D, 4096))
        self._heard_since = True
        self._event("rx", line)
        if remote_errors:
            err = _remote_error(line)
            if err:
                raise _Told(err)
        return line

    # -- run -----------------------------------------------------------------------
    def run(self) -> SessionResult:
        if self._started:                    # a session is used once
            return self.result
        self._started = True
        try:
            self._handshake()
            my_turn = not self.master
            while not (self._quit_sent or self._quit_received):
                if my_turn:
                    self._handle_outbound()
                else:
                    self._handle_inbound()
                my_turn = not my_turn
            self.result.completed = True
            self._event("status", "session complete")
        except LinkLost as e:
            text = str(e)
            if self._starred and not self.result.remote_sid and not self._abort:
                # hung up before the session began, after a '***' line: those were its reasons
                text = self._starred
            elif self._login_answered and not self._heard_since and not self._abort:
                # the usual reason for a server going silent at exactly this point
                text += (". The server ended the connection straight after the login was answered, "
                         "without a word: that usually means it did not accept the password")
            self._fail(text)
        except _Told as e:
            self._fail(str(e))
        except Exception as e:
            # A protocol error, or the mailbox could not store a message: tell
            # the remote, so it does not assume a message was delivered.
            # Other errors may name local files and are not put on the air.
            mine = isinstance(e, WinlinkError)
            self._fail(str(e) if mine else f"{type(e).__name__}: {e}")
            try:
                text = str(e) if mine else "Local error"
                self._t.write(f"*** {text}\r\n".encode("latin-1", "replace"))
            except Exception:
                pass
        return self.result

    def _fail(self, text: str) -> None:
        self.result.errors.append(text)
        self._event("error", text)

    # -- handshake -------------------------------------------------------------------
    def _handshake(self) -> None:
        if self.master:
            for line in self._motd:
                self._send_line(line)
            if self._password:
                self._challenge = f"{int.from_bytes(os.urandom(4), 'big') % 10 ** 8:08d}"
            self._send_handshake("")
        challenge = self._read_handshake()
        if not self.result.remote_sid:
            raise WinlinkError("no SID in handshake")
        if not self.master:
            self._send_handshake(challenge)
            # A server that refuses the login says so and hangs up at once. Over the internet,
            # anything sent after that makes the network discard its words before they are read
            # (Windows reports only "connection reset"), so the refusal is waited for first.
            grace = float(getattr(self._t, "login_grace", 0) or 0)
            if challenge and grace and self._rd.arrives_within(grace) \
                    and self._rd.peek_line_start() == ord("*"):
                self._next_line()            # raises with what the server said
        elif self._challenge:
            expect = secure_login_response(self._challenge, self._password)
            if self._response != expect:
                # Worded like the CMS, whose text is what clients look for.
                text = "[1] Secure login failed - account password does not match. - Disconnecting"
                self._send_line(f"*** {text}")
                raise _Told(text)

    def _read_handshake(self) -> str:
        challenge = ""
        while True:
            if self.master and self._rd.peek_line_start() == ord("F"):
                return challenge             # a protocol command: handshake is over
            # '***' lines from a server here may just be statistics, not errors.
            # (From a station that called us they are errors; the reference
            # ignores those too and then waits for the link to drop.)
            line = self._next_line(remote_errors=self.master)
            self._starred = _remote_error(line) or self._starred
            if line.startswith("[") and line.endswith("]"):
                sid = parse_sid(line)
                if "B2" not in sid:
                    raise WinlinkError("remote does not support B2 forwarding protocol")
                self.result.remote_sid = sid
            elif line.startswith(";FW"):
                self.remote_fw = _parse_fw(line)
            elif line.startswith(";PQ"):
                challenge = line[4:].strip()
            elif line.startswith(";PR") and self.master:
                self._response = line[4:].strip()
            elif line.endswith(">"):
                return challenge             # the prompt: our turn
            elif line.startswith(";") and self._on_comment is not None:
                self._on_comment(line)

    def _send_handshake(self, challenge: str) -> None:
        if challenge and not self._password:
            raise WinlinkError("the remote station asks for a password (secure login) "
                               "and none is set")
        if not self.collect_all:
            self._send_line(f";FW: {self.mycall}")
        self._send_line(f"[Hertzmes-{__version__.replace('-', '.')}-{LOCAL_SID}]")
        for line in (self._hello() if self._hello is not None else ()):
            self._send_line(line)
        if self._challenge:
            self._send_line(f";PQ: {self._challenge}")
        if challenge:
            self._send_line(f";PR: {secure_login_response(challenge, self._password)}")
            self._login_answered, self._heard_since = True, False
        self._send_line(f"; {self.target} DE {self.mycall} ({self.grid})"
                        + (">" if self.master else ""))

    # -- our turn ----------------------------------------------------------------------
    def _outbound(self) -> list[Proposal]:
        props = []
        for m in list(self._pending):
            mid = m.mid
            # A station collecting for certain calls only gets mail addressed to
            # (and only to) one of them; a CMS names none and takes everything.
            if self.remote_fw and not self.collect_all \
                    and not any(m.is_only_receiver(a) for a in self.remote_fw):
                continue
            try:
                p = self._props.get(mid) or m.proposal()
                if len(encode_word(p.title, "utf-8")) > 250:
                    raise WinlinkError("subject is too long to transmit")
            except WinlinkError as e:
                self._pending.remove(m)
                self._fail(f"message {mid or '?'} not sent: {e}")
                continue
            self._props[mid] = p
            props.append(p)
        props.sort(key=lambda p: (p.compressed_size, p.mid))
        props.sort(key=lambda p: p.precedence)          # stable: size order within a level
        return props

    def _forget(self, mid: str) -> None:
        self._pending = [m for m in self._pending if m.mid != mid]

    def _handle_outbound(self) -> None:
        props = self._outbound()
        if not props:
            # Nothing (more) to send: FF hands the turn over, FQ ends the
            # session when the remote has nothing either.
            try:
                self._send_line("FQ" if self._remote_no_msgs else "FF")
            except LinkLost:
                # As the reference: a CMS may hang up right after its own FQ,
                # which is then still waiting to be read.
                pass
            self._quit_sent = self._remote_no_msgs
            return

        outcome = self._send_block(props[:MAX_BLOCK])
        for mid, rejected in outcome.items():
            if rejected:
                self._mark_sent(mid, True)
        # The protocol has no acknowledgement. The only valid bytes after a
        # turn-over are 'F' or ';', so those confirm the block arrived; an
        # error would come as a '***' line.
        if self._rd.peek_line_start() not in b"F;":
            line = self._next_line()
            raise WinlinkError(f"unexpected response: {line!r}")
        for mid, rejected in outcome.items():
            if not rejected:
                self._mark_sent(mid, False)

    def _mark_sent(self, mid: str, rejected: bool) -> None:
        self._forget(mid)
        (self.result.rejected if rejected else self.result.sent).append(mid)
        self._event("status", f"{mid} already held by the remote station" if rejected
                    else f"{mid} delivered")
        if self._on_sent:
            self._on_sent(mid, rejected)

    def _send_block(self, props: list[Proposal]) -> dict[str, bool]:
        """Offer up to five messages and transmit the accepted ones.
        Returns {mid: rejected} for those that need no further attempt."""
        checksum = 0
        for p in props:
            line = f"F{p.code} {p.msg_type} {p.mid} {p.size} {p.compressed_size} 0"
            self._send_line(line)
            checksum += _line_sum(line)
        self._send_line(f"F> {-checksum & 0xFF:02X}")

        while True:
            line = self._next_line()
            if line.startswith("FS"):
                break
            if line.startswith(";PM"):
                self._note_pending(line)
            elif line and not line.startswith(";"):
                raise WinlinkError(f"expected proposal answer from remote, got {line!r}")
        for p in props:
            p.answer, p.offset = "", 0
        parse_proposal_answer(line, props)
        if not all(p.answer for p in props):
            raise WinlinkError("got answer for fewer proposals than offered")

        outcome: dict[str, bool] = {}
        for p in props:
            if p.answer == DEFER:
                self._forget(p.mid)          # not again in this session
                self.result.deferred.append(p.mid)
                self._event("status", f"{p.mid} deferred by the remote station")
            elif p.answer == REJECT:
                outcome[p.mid] = True
            elif p.answer == ACCEPT:
                self._write_compressed(p)
                outcome[p.mid] = False
        return outcome

    def _write_compressed(self, p: Proposal) -> None:
        # The title field must be ASCII only, so it is word-encoded.
        title = encode_word(p.title, "utf-8").encode("ascii", "replace")
        offset = str(p.offset).encode("ascii")
        if p.compressed_size < 6:            # smallest valid LZHUF block (empty)
            raise WinlinkError("invalid compressed data")
        self._event("status", f"sending {p.mid} [{p.title}] {p.compressed_size} bytes")
        self._write(bytes([_SOH, len(title) + len(offset) + 2]) + title + b"\x00"
                    + offset + b"\x00")
        data = p.data[p.offset:]
        checksum = 0
        step = max(MAX_CHUNK, len(data) // 20)
        mark = step
        for i in range(0, len(data), MAX_CHUNK):
            chunk = data[i:i + MAX_CHUNK]
            self._write(bytes([_STX, len(chunk)]) + chunk)
            checksum += sum(chunk)
            if i + len(chunk) >= mark:
                mark += step
                self._event("progress", f"{p.mid} {p.offset + i + len(chunk)}/{p.compressed_size}")
        self._write(bytes([_EOT, -checksum & 0xFF]))

    # -- the remote's turn -------------------------------------------------------------
    def _note_pending(self, line: str) -> None:
        pm = _parse_pm(line)
        if pm:
            self._pm[pm.mid] = pm

    def _handle_inbound(self) -> None:
        checksum = 0
        props: list[Proposal] = []
        while True:
            line = self._next_line()
            if line.startswith(";PM"):
                self._note_pending(line)
                continue
            if not line or line[0] == ";":
                continue                     # comment
            if len(line) < 2 or line[0] != "F":
                raise WinlinkError(f"got unexpected protocol line: {line!r}")
            cmd = line[:2]
            if cmd in ("FA", "FB", "FC", "FD"):
                checksum += _line_sum(line)
                p = parse_proposal(line)
                p.pending = self._pm.get(p.mid)
                props.append(p)
            elif cmd == "FF":                # no more messages
                self._remote_no_msgs = True
                break
            elif cmd == "FQ":
                self._quit_received = True
                break
            elif cmd == "F>":                # end of proposal block
                theirs = line[2:].strip()
                # (The reference requires the checksum; tolerate its absence.)
                if theirs:
                    try:
                        ok = int(theirs, 16) == -checksum & 0xFF
                    except ValueError:
                        ok = False
                    if not ok:
                        raise WinlinkError(f"proposal checksum error ({-checksum & 0xFF:02X}-{theirs})")
                if not props:
                    self._remote_no_msgs = True
                    return
                self._remote_no_msgs = False
                self._answer_proposals(props)
                break                        # turn-over is implied
            else:
                raise WinlinkError(f"unknown protocol command {line[1]!r}")

        for p in props:
            if p.answer != ACCEPT:
                continue
            self._read_compressed(p)
            msg = p.message()
            if self._on_received:
                self._on_received(msg)
            self.result.received.append(msg)
            self._event("status", f"received {p.mid} [{msg.subject}]")

    def _answer_proposals(self, props: list[Proposal]) -> None:
        seen: set[str] = set()
        for p in props:
            if p.mid in seen:
                # Radio-only gateways sometimes offer the same MID twice in a
                # block; take one copy and look at the others later.
                p.answer = DEFER
            elif p.code != PROP_B2:
                p.answer = DEFER             # a format we do not speak
            else:
                a = self._answer(p) if self._answer else ACCEPT
                p.answer = a if a in (ACCEPT, REJECT, DEFER) else DEFER
            seen.add(p.mid)
            word = {ACCEPT: "accepting", REJECT: "already have", DEFER: "deferring"}[p.answer]
            self._event("status", f"{word} {p.mid}")
        self._send_line("FS " + "".join(p.answer for p in props))

    def _read_compressed(self, p: Proposal) -> None:
        rd = self._rd
        c = rd.byte()
        if c == ord("*"):
            raise _Told("error from remote: " + self._next_line(remote_errors=False).lstrip("* "))
        if c != _SOH:
            raise WinlinkError(f"first byte of message block not as expected, got {c}")
        header_len = rd.byte()
        title = rd.until(0, _MAX_TITLE)
        offset = rd.until(0, _MAX_TITLE)
        if header_len != len(title) + len(offset) + 2:
            raise WinlinkError(f"header length mismatch: expected {header_len}, "
                               f"got {len(title) + len(offset) + 2}")
        # RMS Express and the CMS put the raw subject here, so decode it the same way.
        p.title = decode_header(title.decode("latin-1"))
        if not offset.isdigit():
            raise WinlinkError("offset header not parseable as integer")
        if int(offset) != p.offset:
            raise WinlinkError(f"expected offset {p.offset}, got {int(offset)}")
        self._event("status", f"receiving {p.mid} [{p.title}] {p.compressed_size} bytes")

        buf = bytearray()
        checksum = 0
        step = max(256, p.compressed_size // 20)
        mark = step
        while True:
            c = rd.byte()
            if c == _STX:
                chunk = rd.exact(rd.byte() or 256)
                buf += chunk
                checksum += sum(chunk)
                if len(buf) > p.compressed_size:
                    raise WinlinkError("more data than proposed")
                if len(buf) >= mark:
                    mark += step
                    self._event("progress", f"{p.mid} {len(buf)}/{p.compressed_size}")
            elif c == _EOT:
                if (checksum + rd.byte()) & 0xFF:
                    raise WinlinkError("bad checksum")
                if len(buf) != p.compressed_size:
                    raise WinlinkError("length mismatch after EOT")
                p.data = bytes(buf)
                return
            else:
                raise WinlinkError(f"unexpected byte in compressed stream: {c}")
