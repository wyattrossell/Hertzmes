"""Winlink over the internet ("telnet"): log in to a CMS and run an exchange.

Port of transport/telnet/dial.go of wl2k-go by Martin Hebnes Pedersen LA5NTA
(https://github.com/la5nta/wl2k-go, MIT licence).

The CMS asks "Callsign :" and "Password :" before the B2F session starts.
Every station answers that password prompt with the same fixed word; the
operator's own Winlink password is only ever used for the secure login
challenge inside the session, where it is hashed and not sent in the clear.
"""

from __future__ import annotations

import socket
import time
from typing import Any

from .b2f import EventFn, Session, SessionResult
from .errors import LinkLost, WinlinkError
from .mailbox import INBOX, OUTBOX, SENT, Mailbox
from .message import ACCEPT, REJECT, Message, Proposal

CMS_HOST = "cms.winlink.org"         # the reference dials server.winlink.org
CMS_PORT = 8772
CMS_TARGET = "WL2K"                  # call used for a CMS in "; WL2K DE ..."
CMS_TELNET_PASSWORD = "CMSTelnet"    # answer to the telnet "Password :" prompt


class SocketTransport:
    """TCP connection with the write/read_some interface the B2F session uses."""

    # how long a session waits, after answering the login challenge, for the server to refuse it
    login_grace = 1.5

    def __init__(self, sock: socket.socket, target: str = "", pending: bytes = b""):
        self._sock = sock
        self._pending = pending      # bytes read past the login prompts
        self.target = target         # call sign of the station at the other end

    def write(self, data: bytes) -> None:
        try:
            self._sock.settimeout(30.0)
            self._sock.sendall(data)
        except OSError as e:
            raise LinkLost(f"network write failed: {e}") from e

    def read_some(self, timeout: float) -> bytes:
        """Return whatever arrives within timeout (possibly empty)."""
        if self._pending:
            data, self._pending = self._pending, b""
            return data
        self._sock.settimeout(max(0.001, timeout))
        try:
            data = self._sock.recv(4096)
        except socket.timeout:
            return b""
        except OSError as e:
            raise LinkLost(f"network read failed: {e}") from e
        if not data:
            raise LinkLost("connection closed by remote end")
        return data

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def connect_cms(mycall: str, password: str = "", host: str = CMS_HOST, port: int = CMS_PORT,
                timeout: float = 30.0, *,
                telnet_password: str = CMS_TELNET_PASSWORD) -> SocketTransport:
    """Connect to a CMS and answer its login prompts; the returned transport
    is positioned at the start of the B2F handshake.

    password is the operator's Winlink password. It is accepted so the same
    credentials can be handed to connect_cms() and exchange(), but it is NOT
    sent here: the telnet prompt gets telnet_password, as in the reference.
    """
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as e:
        raise WinlinkError(f"cannot connect to {host}:{port}: {e}") from e
    t = SocketTransport(sock, target=CMS_TARGET)
    deadline = time.monotonic() + timeout
    buf = b""
    try:
        while True:
            while b"\r" not in buf:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise WinlinkError(f"no login prompt from {host}:{port}")
                buf += t.read_some(left)
            line, _, buf = buf.partition(b"\r")
            prompt = line.decode("latin-1").strip().lower()
            if prompt.startswith("callsign"):
                t.write(mycall.upper().encode("ascii", "replace") + b"\r")
            elif prompt.startswith("password"):
                t.write(telnet_password.encode("latin-1", "replace") + b"\r")
                break
    except WinlinkError as e:
        t.close()
        raise WinlinkError(f"error while logging in: {e}") from e
    t._pending = buf
    return t


def exchange(transport: Any, mailbox: Mailbox, mycall: str, grid: str, password: str = "",
             target: str = "", on_event: EventFn | None = None, *,
             timeout: float = 120.0) -> SessionResult:
    """Run one full session as the calling station and close the transport.

    Offers everything in the outbox (a delivered message moves to sent) and
    stores what is received in the inbox, unread. Messages already in the
    inbox are refused. Never raises for link or protocol trouble: look at
    result.errors.
    """
    result = SessionResult()
    try:
        outbound: list[Message] = []
        for entry in mailbox.list(OUTBOX):
            outbound.append(mailbox.read(OUTBOX, entry.mid, mark_read=False))

        def answer(p: Proposal) -> str:
            return REJECT if mailbox.exists(INBOX, p.mid) else ACCEPT

        def on_sent(mid: str, rejected: bool) -> None:
            # "Rejected" means the remote already holds it: delivered either way.
            mailbox.move(mid, OUTBOX, SENT)

        session = Session(transport, mycall, target or getattr(transport, "target", "") or CMS_TARGET,
                          grid, password=password, outbound=outbound, answer=answer,
                          on_event=on_event, on_sent=on_sent,
                          on_received=lambda m: mailbox.save(INBOX, m, unread=True),
                          timeout=timeout)
        result = session.run()
    except WinlinkError as e:
        result.errors.append(str(e))
        if on_event:
            on_event("error", str(e))
    finally:
        close = getattr(transport, "close", None)
        if close:
            try:
                close()
            except Exception:
                pass
    return result
