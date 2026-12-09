"""Direct mail: store-and-forward messages from one Hertzmes station straight to another.

It works the way Winlink does between a station and a gateway, with no gateway and nobody
else's network: a message waits in the outbox until its station is reached (over the
internet, or through a VARA or ARDOP modem), and in one contact both stations hand over
what they hold for each other. The answering side is this module's `Direct.apply()`; the
calling side is `Direct.call()`.

Keys. Every station has one Diffie-Hellman key pair (X25519), made the first time direct
mail is used. The private half never leaves this computer (it is kept in the secrets file,
which Windows encrypts for this login). The public halves are exchanged in the handshake of
the first contact between two stations and kept from then on; later contacts name only a
short fingerprint, and the keys are not sent again. From its own private key and the other
station's public key, each side works out the same shared secret, which nobody listening
can. It is used for two things:

* PROOF. A station whose key is already held has to prove, at every contact, that it still
  holds the private half before any mail is handed to it. That is authentication: it hides
  nothing.
* ENCRYPTION, only when the operator has switched secured messaging on (SETUP > SECURITY).
  The text of a message is then sealed with the pair's shared key, in the same "FDX" form
  the SECURE page uses. With the switch off, everything goes in clear.

What a first contact cannot do is tell an impostor from the real station: whoever answers
(or calls) first under a callsign has its key kept. So the keys have fingerprints for the
two operators to compare, a key once kept is never replaced by another one, and a station
that turns up with a different key is turned away until the operator removes the old one.

OTHER WINLINK PROGRAMS. The contact itself is Winlink's own peer-to-peer exchange (B2F with
`;FW:`), so a station running Winlink Express or Pat in its peer-to-peer mode can be called, and
can call here: it says nothing about keys, so it is worked in clear and nothing can be encrypted
for it. That is only done for a callsign NO key is kept for. A callsign whose key is kept has to
prove it every time, whatever program it says it is, so nobody can collect a Hertzmes station's
mail by leaving the keys out.

The handshake lines this adds to a B2F session (comment lines: other software ignores them):

    ;HK: <callsign> <my fingerprint> <the fingerprint I hold for you, or -> [<nonce>]
    ;PK: <my public key, Base32>          only when the other side holds none for me
    ;HP: <proof>                          from the caller, when the answerer sent a nonce

No Qt here. The listeners run on threads this module starts; what happens is reported
through `on_event`.
"""

from __future__ import annotations

import collections
import hashlib
import hmac
import os
import socket
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import config, secure, tnc
from .rig.base import RigError
from .gateway import NET_LAN, NET_LOCAL, RETRY_MODEM_S, Gateway, base_call
from .rig.transport import parse_hostport
from .winlink.b2f import Session, SessionResult
from .winlink.errors import WinlinkError
from .winlink.mailbox import INBOX, OUTBOX, SENT, Mailbox
from .winlink.message import ACCEPT, REJECT, Message, Proposal

DEFAULT_PORT = 8774                  # beside Winlink's 8772 / 8773, so the mail gateway can run as well
LINK_NET, LINK_VARA, LINK_ARDOP, LINK_PACKET = "net", "vara", "ardop", "packet"
SECRET_NAME = "direct_private"       # the private key's name in the secrets file
KEY_NAME = "DIRECT "                 # how a pair's key is named where a decrypted message says which key opened it

# These words are mixed into every fingerprint, proof and shared key. Changing any of them
# would make every station on an older copy a stranger: they stay as they are.
_LABEL = b"Hertzmes/direct/v1"


class DirectError(Exception):
    pass


# ==========================================================================================
# Keys
# ==========================================================================================
def fingerprint(public: bytes) -> str:
    """Sixteen characters two operators can read to each other to check a key."""
    return hashlib.sha256(_LABEL + b"/fp" + public).hexdigest()[:16].upper()


def spaced(fp: str) -> str:
    return " ".join(fp[i:i + 4] for i in range(0, len(fp), 4))


def public_from_text(text: str) -> bytes:
    try:
        raw = secure.unb32("".join(text.upper().split()))
    except secure.SecureError:
        raise DirectError("a damaged public key was received") from None
    if len(raw) != 32:
        raise DirectError("a public key of the wrong length was received")
    return raw


class Identity:
    """This station's own key pair."""

    def __init__(self, private: X25519PrivateKey):
        self._private = private
        self.public = private.public_key().public_bytes(serialization.Encoding.Raw,
                                                        serialization.PublicFormat.Raw)
        self.fingerprint = fingerprint(self.public)

    @classmethod
    def load(cls, secrets, create: bool = True) -> Identity | None:
        """The key pair kept in the secrets file; made and kept there if there is none yet."""
        text = secrets.get(SECRET_NAME)
        if text:
            try:
                return cls(X25519PrivateKey.from_private_bytes(secure.unb32(text)))
            except (secure.SecureError, ValueError):
                raise DirectError("this station's direct-mail key cannot be read from the secrets file") from None
        if not create:
            return None
        private = X25519PrivateKey.generate()
        raw = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                    serialization.NoEncryption())
        secrets.set(SECRET_NAME, secure.b32(raw))
        if not secrets.get(SECRET_NAME):
            raise DirectError("this station's direct-mail key could not be kept in the secrets file")
        return cls(private)

    def _derive(self, their_public: bytes, purpose: bytes) -> bytes:
        try:
            shared = self._private.exchange(X25519PublicKey.from_public_bytes(their_public))
        except ValueError:
            raise DirectError("the other station's public key is not usable") from None
        both = b"".join(sorted((self.public, their_public)))      # the same at both ends
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=_LABEL,
                    info=purpose + b"|" + both).derive(shared)

    def message_key(self, their_public: bytes) -> bytes:
        """The key the two stations seal message text with."""
        return self._derive(their_public, b"message")

    def proof(self, their_public: bytes, nonce: str, caller: str, answerer: str) -> str:
        """What the calling station says to show it holds its private key."""
        said = f"{nonce}|{base_call(caller)}|{base_call(answerer)}".encode("ascii", "replace")
        return secure.b32(hmac.new(self._derive(their_public, b"proof"), said, hashlib.sha256).digest()[:16])


@dataclass
class Peer:
    call: str
    public: bytes
    added: str = ""
    seen: str = ""
    checked: bool = False            # the operators have compared fingerprints

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.public)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


class KeyBook:
    """The public keys of the stations met so far, by callsign (K1ABC/P and K1ABC-7 are K1ABC)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.peers: dict[str, Peer] = {}
        for call, d in (config.load_json(self.path, {}) or {}).items():
            try:
                self.peers[call] = Peer(call, public_from_text(d["key"]), d.get("added", ""),
                                        d.get("seen", ""), bool(d.get("checked")))
            except (DirectError, KeyError, TypeError, AttributeError):
                continue

    def _save(self) -> None:
        config.save_json(self.path, {p.call: {"key": secure.b32(p.public), "added": p.added, "seen": p.seen,
                                              "checked": p.checked} for p in self.peers.values()})

    def get(self, call: str) -> Peer | None:
        return self.peers.get(base_call(call))

    def add(self, call: str, public: bytes) -> Peer:
        """Keep a station's key. A key already kept is NEVER replaced: that takes `forget` first."""
        with self._lock:
            call = base_call(call)
            have = self.peers.get(call)
            if have is not None:
                if have.public != public:
                    raise DirectError(f"a different key is already kept for {call}")
                return have
            self.peers[call] = Peer(call, public, _today(), _today())
            self._save()
            return self.peers[call]

    def touch(self, call: str) -> None:
        with self._lock:
            p = self.get(call)
            if p is not None:
                p.seen = _today()
                self._save()

    def set_checked(self, call: str, checked: bool) -> None:
        with self._lock:
            p = self.get(call)
            if p is not None:
                p.checked = bool(checked)
                self._save()

    def forget(self, call: str) -> None:
        with self._lock:
            if self.peers.pop(base_call(call), None) is not None:
                self._save()


# ==========================================================================================
# The handshake lines
# ==========================================================================================
def _hk(call: str, mine: str, held: str, nonce: str = "") -> str:
    return f";HK: {call} {mine} {held or '-'}" + (f" {nonce}" if nonce else "")


@dataclass
class _Hello:
    """What the other station said about keys in its handshake."""
    call: str = ""
    fingerprint: str = ""
    held: str = ""                   # the fingerprint it holds for us ("-" = none)
    nonce: str = ""
    public: bytes | None = None
    proof: str = ""
    seen: bool = False               # an ;HK: line came at all

    def take(self, line: str) -> bool:
        """Read one comment line; True if it was one of ours."""
        head, _, rest = line.partition(":")
        words = rest.split()
        if head == ";HK" and len(words) >= 3:
            self.call, self.fingerprint, self.held = words[0].upper(), words[1].upper(), words[2].upper()
            self.nonce = words[3] if len(words) > 3 else ""
            self.seen = True
        elif head == ";PK" and words:
            self.public = public_from_text(words[0])
        elif head == ";HP" and words:
            self.proof = words[0].upper()
        else:
            return False
        return True


# ==========================================================================================
# The station
# ==========================================================================================
class Direct:
    def __init__(self, settings, secrets, *, root: Path | None = None,
                 on_event: Callable[[str], None] | None = None,
                 key_radio: Callable[[bool], None] | None = None):
        self.settings, self.secrets = settings, secrets
        self.root = Path(root) if root else config.data_dir() / "direct"
        self.box = Mailbox(self.root)                    # the operator's direct mail: inbox, outbox, sent
        self.book = KeyBook(self.root / "keys.json")
        self.on_event = on_event
        self.on_mail: Callable[[Message], None] | None = None     # a message arrived (from a session thread)
        self.key_radio = key_radio or (lambda on: None)
        self.log: collections.deque[str] = collections.deque(maxlen=300)
        self.port = 0                                    # the port actually listened on
        self._identity: Identity | None = None
        self._keys: dict[bytes, bytes] = {}              # their public key -> the pair's message key
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._server: socket.socket | None = None
        self._modem = None
        # other radio links, by name: fn() -> a link with open / listen / wait_call / close, as the
        # modems have. The program puts its built-in packet link here (LINK_PACKET).
        self.links: dict[str, Callable[[], object]] = {}
        self._modem_lock = threading.Lock()              # taking the modem up, against being told to let go
        self._hold = threading.Event()                   # set: the modem is wanted for an outgoing call
        self._running_as: tuple | None = None

    # ---- what the operator has set -------------------------------------------------------
    def mycall(self) -> str:
        return (self.settings.get("callsign") or "").upper().strip()

    def identity(self) -> Identity:
        if self._identity is None:
            had = Identity.load(self.secrets, create=False)
            self._identity = had or Identity.load(self.secrets)
            if had is None:
                # also what happens when the secrets file was made under another Windows login and
                # cannot be read here: stations that kept the old key will turn this one away
                self._say("A direct-mail key was made for this station. Fingerprint "
                          f"{spaced(self._identity.fingerprint)}.")
        return self._identity

    def _say(self, text: str) -> None:
        self.log.append(time.strftime("%H:%M:%S ", time.gmtime()) + text)
        if self.on_event is not None:
            try:
                self.on_event(text)
            except Exception:
                pass

    def host_for(self, call: str) -> str:
        """The internet address last used for a station ("" if none)."""
        return (self.settings.get("direct_hosts") or {}).get(base_call(call), "")

    def remember_host(self, call: str, address: str) -> None:
        hosts = dict(self.settings.get("direct_hosts") or {})
        if hosts.get(base_call(call)) != address:
            hosts[base_call(call)] = address
            self.settings.set("direct_hosts", hosts)

    # ---- sealing and opening message text ------------------------------------------------------
    def message_key(self, call: str) -> bytes | None:
        peer = self.book.get(call)
        if peer is None:
            return None
        key = self._keys.get(peer.public)
        if key is None:
            key = self._keys[peer.public] = self.identity().message_key(peer.public)
        return key

    def encrypt_for(self, call: str, text: str) -> str:
        """Seal `text` so that only `call` (and this station) can read it."""
        key = self.message_key(call)
        if key is None:
            raise DirectError(f"no key is held for {base_call(call)} yet: the keys are exchanged at the first "
                              "contact with that station")
        return secure.encrypt(key, text)

    def reading_keys(self) -> dict[str, bytes]:
        """Every pair key, named for `secure.inspect_line`. Empty until this station has a key."""
        if not self.book.peers:
            return {}
        if self._identity is None:
            try:
                self._identity = Identity.load(self.secrets, create=False)
            except DirectError:
                return {}
            if self._identity is None:
                return {}
        try:
            return {KEY_NAME + p.call: self.message_key(p.call) for p in list(self.book.peers.values())}
        except DirectError:
            return {}

    # ---- one contact, either way round -------------------------------------------------------------
    def _session(self, transport, peer_call: str, master: bool, on_event, timeout: float) -> SessionResult:
        me, ident = self.mycall(), self.identity()
        station = base_call(peer_call)
        said = _Hello()
        known = self.book.get(station)                   # as things stood before this contact
        nonce = os.urandom(8).hex().upper() if master and known else ""
        state = {"proved": False, "plain": False}

        def plain() -> None:
            """The other station said nothing about keys: another Winlink program. Once."""
            if not state["plain"]:
                state["plain"] = True
                note(f"{station} is not a Hertzmes station (it named no key): plain Winlink peer-to-peer. "
                     "Mail goes in clear and nothing can be encrypted for it.")

        def note(text: str) -> None:
            self._say(text)
            if on_event is not None:
                on_event("status", text)

        def learn() -> None:
            """Keep the key the other station sent, if none is kept for it yet."""
            if said.public is None or self.book.get(station) is not None:
                return
            if said.fingerprint and fingerprint(said.public) != said.fingerprint:
                raise WinlinkError("the public key received does not fit the fingerprint sent with it")
            self.book.add(station, said.public)
            note(f"First contact with {station}: its key is kept. Fingerprint {spaced(fingerprint(said.public))}: "
                 "compare it with the operator by voice before trusting it.")

        def check_caller() -> None:
            """Answering: the caller's handshake is complete. Is it who it says?"""
            if known is None:
                learn()                                  # nobody to check against yet
                if not said.seen:
                    plain()
                return
            if said.public is not None and said.public != known.public or \
                    said.fingerprint and said.fingerprint != known.fingerprint:
                raise WinlinkError(f"[1] {me} holds a different key for {station}: its operator has to remove "
                                   "that key before a new one is accepted - Disconnecting")
            want = ident.proof(known.public, nonce, station, me)
            if not hmac.compare_digest(said.proof.encode(), want.encode()):
                raise WinlinkError(f"[1] proof of {station}'s key failed or was not given - Disconnecting")
            state["proved"] = True

        def on_comment(line: str) -> None:
            if said.take(line):
                if not master:
                    check_answerer_line()
            elif master and " DE " in line:               # the caller's last handshake line
                check_caller()

        def check_answerer_line() -> None:
            """Calling: look at what the answering station has said so far."""
            if not said.seen:
                return
            if base_call(said.call) != station:
                raise WinlinkError(f"called {station} and was answered by {said.call}")
            if known is not None and said.fingerprint != known.fingerprint:
                raise WinlinkError(
                    f"{station} answered with a different key (fingerprint {spaced(said.fingerprint)}) from the "
                    f"one kept here ({spaced(known.fingerprint)}). Nothing was sent. If its operator confirms "
                    "the new key by voice, remove the old one under KEYS and call again")
            if known is None and said.held not in ("", "-"):
                raise WinlinkError(
                    f"{station} holds a key for {me} and wants proof of it, but {station}'s own key is not "
                    "kept here. Both operators have to remove each other's key under KEYS; the keys are "
                    "then exchanged afresh at the next contact")
            if said.held not in ("", "-") and said.held != ident.fingerprint:
                raise WinlinkError(
                    f"{station} holds a different key for {me} from this station's present one. Its operator "
                    f"has to remove {me} under KEYS; the keys are then exchanged afresh at the next contact")

        def hello() -> list[str]:
            if master:
                lines = [_hk(me, ident.fingerprint, known.fingerprint if known else "", nonce)]
                if known is None:
                    lines.append(";PK: " + secure.b32(ident.public))
                return lines
            if not said.seen:
                if known is not None:
                    raise WinlinkError(f"{station} answered without naming its key, though one is kept for it "
                                       "here. Nothing was sent. If it now runs another program, remove its "
                                       "key under KEYS and call again")
                plain()
                return []
            check_answerer_line()
            learn()
            theirs = self.book.get(station)
            lines = [_hk(me, ident.fingerprint, theirs.fingerprint if theirs else "")]
            if said.held in ("", "-"):
                lines.append(";PK: " + secure.b32(ident.public))
            if said.nonce and theirs is not None:
                lines.append(";HP: " + ident.proof(theirs.public, said.nonce, me, station))
            return lines

        held = []
        for e in self.box.list(OUTBOX):
            if any(base_call(a) == station for a in e.to):
                held.append(self.box.read(OUTBOX, e.mid, mark_read=False))

        def answer(p: Proposal) -> str:
            return REJECT if self.box.exists(INBOX, p.mid) else ACCEPT

        def on_received(m: Message) -> None:
            if base_call(m.sender) != station:
                raise WinlinkError("direct mail is only taken from the station that wrote it")
            if not any(base_call(a) == base_call(me) for a in m.to):
                raise WinlinkError(f"that message is not addressed to {me}")
            self.box.save(INBOX, m, unread=True)
            if self.on_mail is not None:
                try:
                    self.on_mail(m)
                except Exception:
                    pass

        def on_sent(mid: str, _already_held: bool) -> None:
            self.box.move(mid, OUTBOX, SENT)

        session = Session(transport, me, peer_call, self.settings.get("grid") or "",
                          outbound=held, answer=answer, on_received=on_received, on_sent=on_sent,
                          on_event=on_event, master=master, hello=hello, on_comment=on_comment,
                          motd=[f"Hertzmes direct mail {me}"] if master else (), timeout=timeout)
        result = session.run()
        if result.remote_sid and self.book.get(station) is not None:
            self.book.touch(station)
        result.proved = state["proved"]                  # the caller showed it holds its key
        result.plain = state["plain"]                    # another Winlink program: no keys at all
        return result

    def call(self, transport, peer_call: str, on_event=None, timeout: float = 120.0) -> SessionResult:
        """Run one contact as the calling station, on a link that is already up. Closes it."""
        try:
            return self._session(transport, peer_call, False, on_event, timeout)
        finally:
            try:
                transport.close()
            except Exception:
                pass

    def connect_net(self, peer_call: str, address: str, timeout: float = 30.0):
        """Open the internet link to a station and answer its two opening questions."""
        from .winlink import telnet

        host, port = parse_hostport(address, DEFAULT_PORT)
        t = telnet.connect_cms(self.mycall(), "", host, port, timeout, telnet_password="DIRECT")
        t.target = peer_call.upper()
        return t

    # ---- answering -------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._running_as is not None

    def problems(self) -> list[str]:
        out = []
        if not self.mycall():
            out.append("no callsign is set (SETUP > STATION)")
        return out

    def apply(self) -> None:
        """Start, stop or restart answering to match the settings. Safe to call after any change."""
        s = self.settings
        want = None
        if s.get("direct_answer") and not self.problems():
            want = (s.get("direct_net") or NET_LOCAL, int(s.get("direct_port") or DEFAULT_PORT),
                    s.get("direct_modem") or "none", self.mycall(), str(s.get("vara_ports")),
                    str(s.get("ardop_ports")), s.get("tnc_host"),
                    bool(s.get("gateway_enabled")) and s.get("gateway_modem"))
        if want is not None and want == self._running_as:
            return
        self.stop()
        if want is None:
            if s.get("direct_answer"):
                self._say("Not answering: " + "; ".join(self.problems()) + ".")
            return
        try:
            self.identity()
        except DirectError as e:
            self._say(f"Not answering: {e}.")
            return
        self._stop = threading.Event()
        self._running_as = want
        net, port, modem = want[:3]
        self.port = 0
        if net in (NET_LOCAL, NET_LAN):
            try:
                self._server = socket.create_server(("127.0.0.1" if net == NET_LOCAL else "", port))
                self._server.settimeout(0.5)
                self.port = self._server.getsockname()[1]
                self._start_thread(self._accept_loop, "direct-net")
                where = "this computer only" if net == NET_LOCAL else "this computer and its network"
                self._say(f"Answering direct-mail calls on port {self.port} ({where}).")
            except OSError as e:
                self._server = None
                self._say(f"Cannot listen on port {port}: {e}")
        if modem in self.links:
            self._start_thread(self._modem_loop, "direct-link", modem)
        elif modem in (LINK_VARA, LINK_ARDOP):
            if want[-1] == modem:
                self._say(f"The mail gateway is using the {modem.upper()} modem: direct mail is not answering "
                          "radio calls. Switch the gateway's modem off to have it answer them.")
            else:
                self._start_thread(self._modem_loop, "direct-modem", modem)
        self._say("Direct mail is answering.")

    def _start_thread(self, target, name: str, *args) -> None:
        t = threading.Thread(target=target, name=name, args=(self._stop, *args), daemon=True)
        self._threads.append(t)
        t.start()

    def stop(self) -> None:
        if self._running_as is None:
            return
        self._running_as = None
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            self._server = None
        m = self._modem
        if m is not None:
            threading.Thread(target=m.close, daemon=True).start()
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(timeout=3)
        self._threads = []
        self.port = 0
        self._say("Direct mail has stopped answering.")

    def hold_modem(self, on: bool) -> None:
        """An outgoing radio call needs the modem: stop answering on it meanwhile."""
        if on:
            with self._modem_lock:                       # the loop is either not started on it or has named it
                self._hold.set()
                m = self._modem
            if m is not None:
                m.close()
                deadline = time.monotonic() + 3.0
                while self._modem is not None and time.monotonic() < deadline:
                    time.sleep(0.02)
        else:
            self._hold.clear()

    def serve(self, transport, caller: str, link: str, timeout: float = 120.0) -> SessionResult | None:
        """Run one contact with a station that has called. Closes nothing."""
        caller = (caller or "").upper().strip()
        if not base_call(caller) or base_call(caller) == base_call(self.mycall()):
            self._say(f"A call over {link} gave no usable callsign ({caller or 'none'}) and was turned away.")
            try:
                transport.write(b"*** A callsign other than this station's own is needed - Disconnecting\r")
            except Exception:
                pass
            return None
        lines: list[str] = []

        def on_event(kind: str, text: str) -> None:
            if kind in ("rx", "tx"):
                text = ("< " if kind == "rx" else "> ") + text
            lines.append(text)

        self._say(f"{caller} called over {link}.")
        result = self._session(transport, caller, True, on_event, timeout)
        outcome = "; ".join(result.errors) or "no errors"
        how = " (key proved)" if result.proved else ""
        self._say(f"{caller}{how}: took {len(result.received)}, gave {len(result.sent) + len(result.rejected)}"
                  + ("." if result.ok else f". Problem: {outcome}"))
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
            (self.root / "last_session.txt").write_text(
                "\n".join([stamp, f"link: {link}", f"station: {caller}", *lines, "outcome: " + outcome]) + "\n",
                encoding="utf-8")
        except OSError:
            pass
        return result

    # -- internet --
    def _accept_loop(self, stop: threading.Event) -> None:
        srv = self._server
        while not stop.is_set() and srv is not None:
            try:
                sock, peer = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._net_session, args=(sock, peer[0]), name="direct-session",
                             daemon=True).start()

    def _net_session(self, sock: socket.socket, peer: str) -> None:
        from .winlink.telnet import SocketTransport

        t = SocketTransport(sock)
        try:
            # the same two questions a Winlink server asks, so the same client code fits
            t.write(b"\rCallsign :\r")
            caller = Gateway._read_line(t).upper()
            t.write(b"Password :\r")
            Gateway._read_line(t)                            # a fixed word: the proof comes in the handshake
            result = self.serve(t, caller, f"internet ({peer})")
            if result is not None and result.errors and not result.completed:
                time.sleep(2.0)                              # guessing is made slow
        except Exception as e:
            self._say(f"A connection from {peer} ended early: {e}")
        finally:
            time.sleep(0.3)                                  # let the last words leave before the reset
            t.close()

    # -- VARA / ARDOP --
    def _modem_loop(self, stop: threading.Event, kind: str) -> None:
        s = self.settings
        told = ""
        while not stop.is_set():
            if self._hold.is_set():
                stop.wait(0.2)
                continue
            try:
                self._modem_lock.acquire()
                try:
                    if self._hold.is_set():
                        continue
                    t = self._modem_for(kind)
                    self._modem = t
                finally:
                    self._modem_lock.release()
                t.open()
                try:
                    t.listen(self.mycall())
                    if told != "up":
                        self._say(f"Answering {t.name} calls to {self.mycall()}.")
                        told = "up"
                    caller = ""
                    while not stop.is_set() and not self._hold.is_set() and not caller:
                        caller = t.wait_call(0.5)
                    if caller:
                        self.serve(t, caller, t.name, timeout=180.0)
                finally:
                    t.close()                                # disconnects on the air and unkeys
                    self._modem = None
            except RigError as e:                            # (a modem's or the packet link's own error)
                if self._hold.is_set() or stop.is_set():
                    continue                                 # closed on purpose, for an outgoing call
                if told != str(e):
                    told = str(e)
                    self._say(f"Modem: {e}. Trying again every {RETRY_MODEM_S:.0f} s.")
                stop.wait(RETRY_MODEM_S)
            except Exception as e:
                self._say(f"Modem: unexpected {type(e).__name__}: {e}")
                stop.wait(RETRY_MODEM_S)
        self.key_radio(False)

    def _modem_for(self, kind: str):
        """The link to answer on: one handed in (packet), or the VARA / ARDOP modem program."""
        s = self.settings
        if kind in self.links:
            return self.links[kind]()
        cmd_port, data_port = s.get("vara_ports" if kind == LINK_VARA else "ardop_ports")
        if kind == LINK_VARA:
            cls, kw = tnc.VaraTnc, {"bandwidth": str(s.get("vara_bandwidth"))}
        else:
            cls, kw = tnc.ArdopTnc, {"grid": s.get("grid") or ""}
        return cls(s.get("tnc_host"), int(cmd_port), int(data_port), on_ptt=self.key_radio,
                   on_event=lambda text: None, **kw)

