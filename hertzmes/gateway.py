"""Mail gateway: this station as the bridge between radio and ordinary e-mail.

A station out in the field reaches this one (over the internet, through a VARA or ARDOP
modem, or with a JS8 message) and hands over its mail. This station sends it on through the
operator's own e-mail account, collects the replies from that account, and holds them until
the field station next asks. Nothing here depends on anybody else's network.

The rules it keeps:
- only the callsigns on the operator's list may use it, and they must know its password
  (asked as a challenge, as Winlink does: the password itself never travels);
- e-mail is put on the air only when it comes from an address the operator has listed,
  or is an answer to a message one of the stations sent through the gateway;
- the mail account's inbox is only ever read, never changed, and only mail that arrives
  after the gateway was switched on is looked at.

No Qt here. Everything that waits (the mail servers, a calling station) runs on threads this
module starts; what happens is reported through `on_event`.
"""

from __future__ import annotations

import collections
import email
import email.policy
import hashlib
import html
import imaplib
import re
import smtplib
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, make_msgid, parseaddr
from pathlib import Path
from typing import Callable

from . import config, tnc
from .js8 import inbox as js8box
from .winlink.b2f import Session, SessionResult
from .winlink.errors import WinlinkError
from .winlink.mailbox import INBOX, OUTBOX, SENT, Mailbox
from .winlink.message import ACCEPT, REJECT, Message, Proposal, new_message

DEFAULT_PORT = 8772                  # the port Winlink's servers use, so the MSG page's link fits as it is
POLL_S = 300.0                       # how often the mail account is asked for new mail
MAX_AIR_CHARS = 6000                 # the most text of one e-mail that is put on the air
JS8_CHARS = 160                      # ... and of one e-mail told over JS8
MAX_PER_POLL = 20
RETRY_MODEM_S = 20.0
NET_OFF, NET_LOCAL, NET_LAN = "off", "local", "lan"

# Mail servers of the common providers, filled in when the server boxes are left empty.
KNOWN_SERVERS = {
    "gmail.com": ("smtp.gmail.com:465", "imap.gmail.com:993"),
    "googlemail.com": ("smtp.gmail.com:465", "imap.gmail.com:993"),
    "yahoo.com": ("smtp.mail.yahoo.com:465", "imap.mail.yahoo.com:993"),
    "aol.com": ("smtp.aol.com:465", "imap.aol.com:993"),
    "icloud.com": ("smtp.mail.me.com:587", "imap.mail.me.com:993"),
    "me.com": ("smtp.mail.me.com:587", "imap.mail.me.com:993"),
    "outlook.com": ("smtp-mail.outlook.com:587", "outlook.office365.com:993"),
    "hotmail.com": ("smtp-mail.outlook.com:587", "outlook.office365.com:993"),
    "fastmail.com": ("smtp.fastmail.com:465", "imap.fastmail.com:993"),
}

FOOTER = ("\n\n-- \nSent by amateur radio from {who} through the {gw} mail gateway.\n"
          "A reply to this message reaches {who} by radio: please keep it short and in plain "
          "text (attachments are not carried). Radio can be heard by anyone, so put nothing "
          "private in a reply.\n")

_ADDRESS = re.compile(r"[^@\s<>,;:\"()\[\]\\]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*")
_JS8_EMAIL = re.compile(r"^E-?MAIL\s+(\S+@\S+?)[,:]?\s+(.+)$", re.S | re.I)


class GatewayError(Exception):
    pass


def base_call(call: str) -> str:
    """K1ABC from K1ABC-10, K1ABC/P or VE3/K1ABC."""
    call = re.sub(r"-[0-9A-Z]{1,2}$", "", (call or "").upper().strip())
    parts = [p for p in call.split("/") if any(ch.isdigit() for ch in p)]
    return max(parts, key=len) if parts else call


def split_list(text: str) -> list[str]:
    return [w for w in re.split(r"[\s,;]+", text or "") if w]


def _hostport(text: str, default: int) -> tuple[str, int]:
    host, sep, port = (text or "").strip().rpartition(":")
    if not sep:
        return (text or "").strip(), default
    try:
        return host, int(port)
    except ValueError:
        raise GatewayError(f"bad server address: {text!r}") from None


def _is_local(host: str) -> bool:
    return host in ("127.0.0.1", "localhost", "::1")


# ---- the mail account -----------------------------------------------------------------
@dataclass
class Account:
    address: str = ""                # the gateway's own e-mail address
    user: str = ""                   # login name, if it is not the address
    password: str = ""
    smtp: str = ""                   # host:port (465 = encrypted from the start, else STARTTLS)
    imap: str = ""                   # host:port (993 = encrypted from the start, else STARTTLS)

    @property
    def login(self) -> str:
        return self.user or self.address

    def with_known_servers(self) -> Account:
        known = KNOWN_SERVERS.get(self.address.rpartition("@")[2].lower(), ("", ""))
        return Account(self.address, self.user, self.password, self.smtp or known[0],
                       self.imap or known[1])

    def problem(self) -> str:
        """What is still missing, or ""."""
        if not _ADDRESS.fullmatch(self.address):
            return "the mail account's e-mail address is not filled in"
        if not self.password:
            return "the mail account's password is not filled in"
        if not self.smtp or not self.imap:
            return "the mail account's sending (SMTP) and receiving (IMAP) servers are not filled in"
        return ""

    def fingerprint(self) -> str:
        text = "\n".join((self.login, self.password, self.smtp, self.imap))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tls() -> ssl.SSLContext:
    return ssl.create_default_context()


def open_smtp(acc: Account, timeout: float = 30.0) -> smtplib.SMTP:
    """Connect and log in. The password is only ever sent over an encrypted connection
    (a server on this computer excepted: that is how the tests stand in for one)."""
    host, port = _hostport(acc.smtp, 465)
    # the name given in the greeting is fixed: the default would be this computer's own name
    hello = "[127.0.0.1]"
    try:
        if port == 465:
            s = smtplib.SMTP_SSL(host, port, local_hostname=hello, timeout=timeout, context=_tls())
        else:
            s = smtplib.SMTP(host, port, local_hostname=hello, timeout=timeout)
            s.ehlo()
            if s.has_extn("starttls"):
                s.starttls(context=_tls())
                s.ehlo()
            elif not _is_local(host):
                s.close()
                raise GatewayError(f"{host}:{port} offers no encryption, so the password was not sent")
        s.login(acc.login, acc.password)
    except smtplib.SMTPAuthenticationError as e:
        raise _Refused(f"the mail server refused the login for sending ({e.smtp_code}): "
                       f"{_server_words(e.smtp_error)}") from e
    except (smtplib.SMTPException, OSError) as e:
        raise GatewayError(f"cannot reach the sending server {host}:{port}: {e}") from e
    return s


def open_imap(acc: Account, timeout: float = 30.0) -> imaplib.IMAP4:
    host, port = _hostport(acc.imap, 993)
    try:
        if port == 993:
            c = imaplib.IMAP4_SSL(host, port, ssl_context=_tls(), timeout=timeout)
        else:
            c = imaplib.IMAP4(host, port, timeout=timeout)
            if "STARTTLS" in c.capabilities:
                c.starttls(_tls())
            elif not _is_local(host):
                c.shutdown()
                raise GatewayError(f"{host}:{port} offers no encryption, so the password was not sent")
    except (imaplib.IMAP4.error, OSError) as e:
        raise GatewayError(f"cannot reach the receiving server {host}:{port}: {e}") from e
    try:
        c.login(acc.login, acc.password)
    except imaplib.IMAP4.error as e:
        try:
            c.shutdown()
        except Exception:
            pass
        raise _Refused(f"the mail server refused the login for receiving: {_server_words(e)}") from e
    except OSError as e:
        raise GatewayError(f"lost the receiving server {host}:{port}: {e}") from e
    return c


class _Refused(GatewayError):
    """The server said no to the login name or password."""


def _server_words(raw) -> str:
    if isinstance(raw, bytes):
        raw = raw.decode("latin-1", "replace")
    text = " ".join(str(raw).split())
    if text.startswith("b'") or text.startswith('b"'):
        text = text[2:-1]
    return text[:200]


# ---- one message, both ways -------------------------------------------------------------
def to_email(msg: Message, acc: Account, gateway_call: str) -> tuple[EmailMessage, list[str]]:
    """A message that came in by radio, as the e-mail that goes out, and who it goes to."""
    who = base_call(msg.sender)
    to = [a[5:] for a in msg.to if a.upper().startswith("SMTP:")]
    cc = [a[5:] for a in msg.cc if a.upper().startswith("SMTP:")]
    bad = [a for a in to + cc if not _ADDRESS.fullmatch(a)]
    if bad:
        raise GatewayError(f"not an e-mail address: {', '.join(bad)}")
    if not to + cc:
        raise GatewayError("no e-mail address to send to")
    em = EmailMessage()
    em["From"] = formataddr((f"{who} via radio", acc.address))
    em["To"] = ", ".join(to or cc)
    if to and cc:
        em["Cc"] = ", ".join(cc)
    em["Subject"] = " ".join(msg.subject.split()) or "(no subject)"
    em["Date"] = format_datetime(msg.date or datetime.now(timezone.utc))
    domain = acc.address.rpartition("@")[2] or "localhost"
    em["Message-ID"] = make_msgid(idstring=re.sub(r"[^A-Za-z0-9]", "", msg.mid), domain=domain)
    body = msg.text.replace("\r\n", "\n").rstrip()
    em.set_content(body + FOOTER.format(who=who, gw=base_call(gateway_call)))
    for f in msg.files:
        em.add_attachment(f.data, maintype="application", subtype="octet-stream", filename=f.name)
    return em, to + cc


def _plain_text(em) -> tuple[str, list[str]]:
    """The readable text of an e-mail, and the names of what was attached to it."""
    files = []
    try:
        for part in em.iter_attachments():
            files.append(part.get_filename() or part.get_content_type())
    except Exception:
        pass
    text = ""
    try:
        part = em.get_body(preferencelist=("plain",))
        if part is not None:
            text = part.get_content()
        else:
            part = em.get_body(preferencelist=("html",))
            if part is not None:
                text = _from_html(part.get_content())
    except Exception:
        text = ""
    return (text if isinstance(text, str) else ""), files


def _from_html(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", "", page)
    page = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", page)
    return html.unescape(re.sub(r"(?s)<[^>]+>", "", page))


def trim_reply(text: str) -> str:
    """Take out what a mail program adds to a reply: the copy of the message being answered.
    Every character costs air time."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(?m)^On [^\n]{0,200}(\n[^\n]{0,120})?wrote:[ \t]*\n(?=\s*>)", "", text)
    cut = re.search(r"(?m)^(-{2,}\s*Original Message\s*-{2,}|_{20,}|-- ?)\s*$", text)
    if cut:
        text = text[:cut.start()]
    lines = [ln.rstrip() for ln in text.split("\n") if not ln.lstrip().startswith(">")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def from_email(em, to_call: str, gateway_call: str) -> Message:
    """An e-mail from the account, as the message a station collects by radio."""
    sender = parseaddr(str(em.get("From", "")))[1].lower()
    text, files = _plain_text(em)
    text = trim_reply(text)
    if len(text) > MAX_AIR_CHARS:
        text = text[:MAX_AIR_CHARS] + f"\n[cut here by the gateway: {len(text) - MAX_AIR_CHARS} more characters]"
    for name in files:
        text += f"\n[attachment not carried: {name}]"
    subject = " ".join(str(em.get("Subject", "")).split())[:90] or "(no subject)"
    msg = new_message(base_call(gateway_call), [to_call], subject, text.strip() or "(no text)")
    while len(msg.get("Subject")) > 120 and len(subject) > 10:     # accents make the sent form longer
        subject = subject[:len(subject) * 2 // 3]
        msg.subject = subject
    msg.set("From", f"SMTP:{sender}")
    when = em.get("Date")
    try:
        if when is not None and when.datetime is not None:
            msg.date = when.datetime
    except (AttributeError, ValueError, TypeError):
        pass
    return msg


def _subject_key(subject: str) -> str:
    """A subject without the "Re:" and "Fwd:" a mail program puts in front, for comparing."""
    s = " ".join(subject.split()).lower()
    while True:
        cut = re.sub(r"^(re|aw|sv|fw|fwd)\s*(\[\d+\])?\s*:\s*", "", s)
        if cut == s:
            return s
        s = cut


def looks_forged(em) -> bool:
    """True when the mail provider itself marked the sender's address as not genuine."""
    for value in em.get_all("Authentication-Results", []):
        v = str(value).lower()
        if "dmarc=fail" in v or ("spf=fail" in v and "dkim=pass" not in v):
            return True
    return False


# ---- the gateway --------------------------------------------------------------------------
class Gateway:
    def __init__(self, settings, secrets, *, root: Path | None = None,
                 on_event: Callable[[str], None] | None = None,
                 key_radio: Callable[[bool], None] | None = None):
        self.settings, self.secrets = settings, secrets
        self.root = Path(root) if root else config.data_dir() / "gateway"
        # inbox: from stations, waiting to go out as e-mail.  outbox: waiting for a station to
        # collect.  sent: done, either way.
        self.box = Mailbox(self.root)
        self._state_path = self.root / "state.json"
        self._state = config.load_json(self._state_path, {}) or {}
        self.on_event = on_event
        self.key_radio = key_radio or (lambda on: None)
        self.js8_inbox: js8box.Inbox | None = None       # set by the JS8 screen
        self.log: collections.deque[str] = collections.deque(maxlen=300)
        self.poll_s = POLL_S
        self.port = 0                                    # the port actually listened on
        self._lock = threading.RLock()                   # state file
        self._mail_lock = threading.Lock()               # one conversation with the mail servers at a time
        self._stop = threading.Event()
        self._kick = threading.Event()
        self._fetch_now = False
        self._threads: list[threading.Thread] = []
        self._server: socket.socket | None = None
        self._modem = None
        self._refused = ""                               # fingerprint of an account the server said no to
        self._running_as: tuple | None = None

    # ---- what the operator has set --------------------------------------------------------
    def enabled(self) -> bool:
        return bool(self.settings.get("gateway_enabled"))

    def mycall(self) -> str:
        return (self.settings.get("callsign") or "").upper().strip()

    def modem_call(self) -> str:
        """The callsign the modem answers to: K1ABC-10 unless another was set. Gateways
        conventionally use -10, and it lets a field station with the same callsign call home."""
        return (self.settings.get("gateway_modem_call") or "").upper().strip() \
            or (f"{base_call(self.mycall())}-10" if self.mycall() else "")

    def stations(self) -> list[str]:
        out = []
        for c in split_list(self.settings.get("gateway_stations")):
            c = base_call(c)
            if c and c not in out:
                out.append(c)
        return out

    def senders(self) -> set[str]:
        return {a.lower() for a in split_list(self.settings.get("gateway_senders"))}

    def password(self) -> str:
        return self.secrets.get("gateway_password")

    def account(self) -> Account:
        cfg = self.settings.get("gateway_mail") or {}
        return Account(str(cfg.get("address") or "").strip(), str(cfg.get("user") or "").strip(),
                       self.secrets.get("gateway_mail_password"), str(cfg.get("smtp") or "").strip(),
                       str(cfg.get("imap") or "").strip()).with_known_servers()

    def problems(self) -> list[str]:
        """Why the gateway cannot work yet (empty when it can)."""
        out = []
        if not self.mycall():
            out.append("the station callsign is not set (SETUP > STATION)")
        if not self.stations():
            out.append("no station is allowed to use it yet")
        if not self.password():
            out.append("the station password is not set")
        p = self.account().problem()
        if p:
            out.append(p)
        return out

    def allowed(self, call: str) -> bool:
        return bool(call) and base_call(call) in self.stations()

    def listed(self, address: str) -> bool:
        """Is this one of the addresses the operator lets write in at any time?"""
        address = address.lower().strip()
        listed = self.senders()
        return bool(address) and (address in listed or "@" + address.rpartition("@")[2] in listed)

    def why_not(self, em) -> str:
        """Why this e-mail may not be put on the air ("" when it may). Mail from a listed
        address always may. Otherwise it must be an answer to something a station sent through
        the gateway, from the address it was sent to: the account may be one the operator also
        uses for ordinary mail, and none of that belongs on the air."""
        sender = parseaddr(str(em.get("From", "")))[1].lower()
        if self.listed(sender):
            return ""
        if sender not in self._routes():
            return "not an approved sender"
        refs = f"{em.get('In-Reply-To', '')} {em.get('References', '')}"
        if any(i and i in refs for i in self._state.get("sent_ids", [])):
            return ""
        # some mail providers put their own Message-ID on what they send, so an answer is also
        # known by its subject: the one this address was written to about, behind "Re:"
        if [sender, _subject_key(str(em.get("Subject", "")))] in self._state.get("sent_subjects", []):
            return ""
        return ("not an answer to a message sent through the gateway (list the address under "
                "STATIONS to let all its mail through)")

    # ---- state ------------------------------------------------------------------------------
    def _routes(self) -> dict:
        return self._state.setdefault("routes", {})

    def _save_state(self) -> None:
        with self._lock:
            try:
                config.save_json(self._state_path, self._state)
            except OSError:
                pass

    def _say(self, text: str) -> None:
        self.log.append(time.strftime("%H:%M:%S ", time.gmtime()) + text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:
                pass

    def waiting(self) -> tuple[int, dict[str, int]]:
        """(messages waiting to go out as e-mail, {station: messages held for it})."""
        held: dict[str, int] = {}
        for e in self.box.list(OUTBOX):
            for a in e.to:
                if ":" not in a:
                    held[base_call(a)] = held.get(base_call(a), 0) + 1
        return len(self.box.list(INBOX)), held

    # ---- starting and stopping ----------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._running_as is not None

    def apply(self) -> None:
        """Start, stop or restart to match the settings. Safe to call after any change."""
        s = self.settings
        want = None
        if self.enabled() and not self.problems():
            want = (s.get("gateway_net") or NET_LOCAL, int(s.get("gateway_port") or DEFAULT_PORT),
                    s.get("gateway_modem") or "none", self.modem_call(),
                    str(s.get("vara_ports")), str(s.get("ardop_ports")), s.get("tnc_host"))
        if want is not None and want == self._running_as:
            return
        self.stop()
        if want is None:
            if self.enabled():
                self._say("Not running: " + "; ".join(self.problems()) + ".")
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
                self._start_thread(self._accept_loop, "gateway-net")
                where = "this computer only" if net == NET_LOCAL else "this computer and its network"
                self._say(f"Answering internet links on port {self.port} ({where}).")
            except OSError as e:
                self._server = None
                self._say(f"Cannot listen on port {port}: {e}")
        if modem in ("vara", "ardop"):
            self._start_thread(self._modem_loop, "gateway-modem", modem)
        self._start_thread(self._mail_loop, "gateway-mail")
        self._say("Gateway is on.")

    def _start_thread(self, target, name: str, *args) -> None:
        t = threading.Thread(target=target, name=name, args=(self._stop, *args), daemon=True)
        self._threads.append(t)
        t.start()

    def stop(self) -> None:
        if self._running_as is None:
            return
        self._running_as = None
        self._stop.set()
        self._kick.set()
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
        self._say("Gateway is off.")

    def check_now(self) -> None:
        """Send what is waiting and look for new mail without waiting for the next round."""
        self._fetch_now = True
        self._kick.set()

    # ---- the mail round -------------------------------------------------------------------------
    def _mail_loop(self, stop: threading.Event) -> None:
        next_poll = 0.0
        while not stop.is_set():
            now = time.monotonic()
            due = now >= next_poll or self._fetch_now
            if due or self._kick.is_set():
                self._kick.clear()
                self._fetch_now = False
                self.cycle(fetch=due)
                if due:
                    next_poll = time.monotonic() + self.poll_s
            self._kick.wait(1.0)

    def cycle(self, fetch: bool = True) -> None:
        """One round with the mail servers. Never raises."""
        with self._mail_lock:
            for step in ((self.deliver, self.fetch) if fetch else (self.deliver,)):
                try:
                    step()
                except GatewayError as e:
                    self._say(f"Mail: {e}")
                except Exception as e:                   # a bug here must not end the gateway
                    self._say(f"Mail: unexpected {type(e).__name__}: {e}")

    def _account_for_use(self) -> Account:
        acc = self.account()
        p = acc.problem()
        if p:
            raise GatewayError(p)
        if acc.fingerprint() == self._refused:
            raise GatewayError("the mail server refused this login, so it is not tried again until the "
                               "account is changed or TEST is pressed (SETUP > GATEWAY)")
        return acc

    def _note_refusal(self, acc: Account, e: Exception) -> None:
        if isinstance(e, _Refused):
            self._refused = acc.fingerprint()            # asking again and again locks accounts

    def test_account(self) -> str:
        """Log in to both servers and say what was found. Sends and changes nothing."""
        acc = self.account()
        p = acc.problem()
        if p:
            raise GatewayError(p)
        self._refused = ""
        with self._mail_lock:
            try:
                open_smtp(acc).quit()
                c = open_imap(acc)
            except GatewayError as e:
                self._note_refusal(acc, e)
                raise
            try:
                typ, data = c.select("INBOX", readonly=True)
                count = data[0].decode("ascii", "replace") if typ == "OK" and data and data[0] else "?"
            finally:
                self._close_imap(c)
        return f"Sending works. Receiving works ({count} messages in the account's inbox; none were touched)."

    @staticmethod
    def _close_imap(c) -> None:
        try:
            c.logout()
        except Exception:
            pass

    # -- out: radio to e-mail --
    def deliver(self) -> int:
        """Send everything that came in from stations. Returns how many went out."""
        entries = sorted(self.box.list(INBOX), key=lambda e: e.date.timestamp() if e.date else 0)
        if not entries:
            return 0
        acc = self._account_for_use()
        smtp = None
        sent = 0
        try:
            for e in entries:
                msg = self.box.read(INBOX, e.mid, mark_read=False)
                origin = base_call(msg.sender)
                internet = [a for a in msg.receivers if a.upper().startswith("SMTP:")]
                calls = [a for a in msg.receivers if ":" not in a]
                problems = []
                if internet:
                    try:
                        em, to = to_email(msg, acc, self.mycall())
                    except GatewayError as err:
                        problems.append(str(err))
                    else:
                        if smtp is None:
                            try:
                                smtp = open_smtp(acc)
                            except GatewayError as err:
                                self._note_refusal(acc, err)
                                raise
                        try:
                            refused = smtp.send_message(em, from_addr=acc.address, to_addrs=to)
                        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused,
                                smtplib.SMTPDataError) as err:
                            problems.append(f"the mail server would not take it: {_server_words(err)}")
                        except (smtplib.SMTPException, OSError) as err:
                            raise GatewayError(f"sending stopped, it will be tried again: {err}") from err
                        else:
                            for addr, why in (refused or {}).items():
                                problems.append(f"{addr} was refused: {_server_words(why)}")
                            with self._lock:
                                ids = self._state.setdefault("sent_ids", [])
                                ids.append(str(em["Message-ID"]))
                                del ids[:-300]
                                subjects = self._state.setdefault("sent_subjects", [])
                                for addr in to:
                                    self._routes()[addr.lower()] = origin
                                    pair = [addr.lower(), _subject_key(str(em["Subject"]))]
                                    if pair not in subjects:
                                        subjects.append(pair)
                                del subjects[:-300]
                            self._save_state()
                            sent += 1
                            self._say(f"E-mail from {origin} sent to {', '.join(to)}: {msg.subject[:50]}")
                strangers = [c for c in calls if not self.allowed(c)]
                if strangers:
                    problems.append(f"{', '.join(strangers)}: not a station of this gateway (it reaches "
                                    "e-mail addresses and its own stations only)")
                if any(self.allowed(c) for c in calls):
                    self.box.save(OUTBOX, msg)               # held for the station it names
                    self.box.delete(INBOX, e.mid)
                    self._say(f"Message from {origin} held for {', '.join(c for c in calls if self.allowed(c))}.")
                else:
                    self.box.move(e.mid, INBOX, SENT)
                if problems:
                    self._bounce(origin, msg.subject, problems)
        finally:
            if smtp is not None:
                try:
                    smtp.quit()
                except Exception:
                    pass
        return sent

    def _bounce(self, station: str, subject: str, problems: list[str]) -> None:
        text = "The gateway could not deliver your message.\n" + "\n".join("- " + p for p in problems)
        self._say(f"Not delivered for {station}: {'; '.join(problems)}")
        self._hold(station, "", f"Not delivered: {subject}"[:90], text)

    def _hold(self, station: str, sender: str, subject: str, text: str) -> None:
        """Keep a note for a station until it next calls (and tell it over JS8 if that is its way in)."""
        msg = new_message(base_call(self.mycall()) or station, [station], subject, text)
        if sender:
            msg.set("From", f"SMTP:{sender}")
        self.box.save(OUTBOX, msg)
        self._js8_notice(station, sender, subject, text)

    # -- in: e-mail to radio --
    def fetch(self) -> int:
        """Look in the mail account for new mail from approved senders. Returns how many
        messages are now held for stations because of it."""
        acc = self._account_for_use()
        try:
            c = open_imap(acc)
        except GatewayError as e:
            self._note_refusal(acc, e)
            raise
        held = 0
        try:
            typ, _ = c.select("INBOX", readonly=True)        # read-only: the mailbox is never changed
            if typ != "OK":
                raise GatewayError("the mail account has no INBOX folder that can be opened")
            validity = (c.response("UIDVALIDITY")[1] or [None])[0]
            validity = validity.decode("ascii", "replace") if validity else ""
            box_key = f"{acc.login}|{acc.imap}|{validity}"
            last = int(self._state.get("last_uid") or 0)
            if self._state.get("mailbox") != box_key:
                # first look at this mailbox: start from here, older mail stays off the air
                nxt = (c.response("UIDNEXT")[1] or [None])[0]
                if nxt:
                    last = int(nxt) - 1
                else:
                    typ, data = c.uid("SEARCH", None, "ALL")
                    last = max([int(u) for u in (data[0] or b"").split()] or [0])
                with self._lock:
                    self._state["mailbox"], self._state["last_uid"] = box_key, last
                self._save_state()
                self._say("Watching the mail account from now on (mail that was already there is left alone).")
                return 0
            typ, data = c.uid("SEARCH", None, f"UID {last + 1}:*")
            uids = sorted(u for u in (int(x) for x in (data[0] or b"").split()) if u > last)
            for uid in uids[:MAX_PER_POLL]:
                typ, data = c.uid("FETCH", str(uid), "(BODY.PEEK[])")
                raw = next((part[1] for part in data or [] if isinstance(part, tuple)), None)
                if raw:
                    try:
                        held += self._take_email(email.message_from_bytes(raw, policy=email.policy.default))
                    except (WinlinkError, GatewayError) as e:
                        self._say(f"An e-mail could not be turned into a radio message: {e}")
                with self._lock:
                    self._state["last_uid"] = uid
                self._save_state()
        except (imaplib.IMAP4.error, OSError) as e:
            raise GatewayError(f"reading the mail account failed: {e}") from e
        finally:
            self._close_imap(c)
        return held

    def _take_email(self, em) -> int:
        if str(em.get("Message-ID", "")) in self._state.get("sent_ids", []):
            return 0                                         # our own outgoing mail, seen again
        sender = parseaddr(str(em.get("From", "")))[1].lower()
        if str(em.get("Auto-Submitted", "no")).lower().split(";")[0].strip() != "no":
            self._say(f"Automatic reply from {sender or 'unknown'} left off the air.")
            return 0
        why = self.why_not(em)
        if why:
            self._say(f"Mail from {sender or 'unknown'} left off the air: {why}.")
            return 0
        if looks_forged(em):
            self._say(f"Mail claiming to be from {sender} left off the air: the mail provider "
                      "marked it as not genuine.")
            return 0
        stations = self.stations()
        station = self._routes().get(sender)
        if station not in stations:
            station = stations[0] if stations else ""
        if not station:
            return 0
        msg = from_email(em, station, self.mycall())
        self.box.save(OUTBOX, msg)
        self._say(f"E-mail from {sender} is held for {station}: {msg.subject[:50]}")
        reply = msg.subject.lower().startswith("re:")
        self._js8_notice(station, sender, "" if reply else msg.subject, msg.text)
        return 1

    # ---- JS8: short messages ----------------------------------------------------------------------
    def js8_on(self) -> bool:
        return self.enabled() and bool(self.settings.get("gateway_js8"))

    def js8_message(self, sender: str, text: str) -> str | None:
        """A JS8 MSG that reached this station. "EMAIL address text" from one of the gateway's
        stations is queued as an e-mail; returns a line for the screen, or None when the
        message is not for the gateway."""
        hit = _JS8_EMAIL.match(text.strip())
        if not hit or not self.js8_on():
            return None
        if not self.allowed(sender):
            return f"GATEWAY: {sender} asked for an e-mail but is not on the list of stations"
        address, body = hit.group(1).lower(), hit.group(2).strip()
        if not _ADDRESS.fullmatch(address):
            return f"GATEWAY: {address} is not an e-mail address; nothing sent"
        origin = base_call(sender)
        msg = new_message(origin, [address], f"Radio message from {origin}", body)
        self.box.save(INBOX, msg)
        with self._lock:
            self._state.setdefault("via", {})[origin] = "js8"
            self._routes()[address] = origin
        self._save_state()
        self._kick.set()
        if not self.running:                                 # still goes out: at the next start
            return f"GATEWAY: e-mail for {address} from {origin} is queued (the gateway is not running)"
        return f"GATEWAY: e-mail for {address} from {origin} is queued"

    def _js8_notice(self, station: str, sender: str, subject: str, text: str) -> None:
        """A station that comes in by JS8 gets the start of the e-mail held the JS8 way, to be
        collected with QUERY MSGS. (The whole of it still waits for a faster link.)"""
        if self.js8_inbox is None or not self.js8_on() \
                or self._state.get("via", {}).get(station) != "js8":
            return
        line = " ".join(f"{subject}: {text}".split()) if subject else " ".join(text.split())
        line = line.split(" -- Sent by amateur radio")[0]
        if len(line) > JS8_CHARS:
            line = line[:JS8_CHARS].rstrip() + " (MORE)"
        head = f"EMAIL FROM {sender}: " if sender else "GATEWAY: "
        self.js8_inbox.append(js8box.STORE, station, base_call(self.mycall()), (head + line).upper())

    # ---- a station connects (internet or modem) -----------------------------------------------------
    def serve(self, transport, caller: str, link: str, timeout: float = 120.0) -> SessionResult | None:
        """Run one exchange with a station that has connected. Closes nothing."""
        caller = (caller or "").upper().strip()
        if not self.allowed(caller):
            self._say(f"{caller or 'A station'} connected over {link} and was turned away: not on the list.")
            try:
                transport.write(b"*** Not authorised to use this gateway - Disconnecting\r")
            except Exception:
                pass
            return None
        station = base_call(caller)
        held = []
        for e in self.box.list(OUTBOX):
            if any(base_call(a) == station for a in e.to if ":" not in a):
                held.append(self.box.read(OUTBOX, e.mid, mark_read=False))
        lines: list[str] = []

        def on_event(kind: str, text: str) -> None:
            if kind in ("rx", "tx"):
                if text.startswith((";PQ", ";PR")):
                    text = text[:4] + " (not kept)"
                text = ("< " if kind == "rx" else "> ") + text
            lines.append(text)

        def answer(p: Proposal) -> str:
            return REJECT if self.box.exists(INBOX, p.mid) or self.box.exists(SENT, p.mid) else ACCEPT

        def on_received(m: Message) -> None:
            if base_call(m.sender) != station:
                raise WinlinkError("this gateway only takes mail written by the station that is connected")
            self.box.save(INBOX, m)

        self._say(f"{caller} connected over {link}; {len(held)} message(s) waiting for it.")
        session = Session(transport, self.mycall(), caller, self.settings.get("grid") or "",
                          password=self.password(), outbound=held, answer=answer,
                          on_received=on_received, on_event=on_event,
                          on_sent=lambda mid, _had: self.box.move(mid, OUTBOX, SENT),
                          master=True, collect_all=True,
                          motd=[f"Hertzmes mail gateway {self.mycall()}"], timeout=timeout)
        result = session.run()
        outcome = "; ".join(result.errors) or "no errors"
        self._say(f"{caller}: took {len(result.received)}, gave {len(result.sent) + len(result.rejected)}"
                  + ("." if result.ok else f". Problem: {outcome}"))
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
            (self.root / "last_session.txt").write_text(
                "\n".join([stamp, f"link: {link}", f"station: {caller}", *lines, "outcome: " + outcome]) + "\n",
                encoding="utf-8")
        except OSError:
            pass
        if result.completed:
            with self._lock:
                self._state.setdefault("via", {})[station] = "b2f"
            self._save_state()
        if result.received:
            self._kick.set()                                 # send it on now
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
            threading.Thread(target=self._net_session, args=(sock, peer[0]), name="gateway-session",
                             daemon=True).start()

    def _net_session(self, sock: socket.socket, peer: str) -> None:
        from .winlink.telnet import SocketTransport

        t = SocketTransport(sock)
        try:
            # the same two questions a Winlink server asks, so any Winlink-style client fits
            t.write(b"\rCallsign :\r")
            caller = self._read_line(t).upper()
            t.write(b"Password :\r")
            self._read_line(t)                               # the fixed word every client sends: not the password
            result = self.serve(t, caller, f"internet ({peer})")
            if result is not None and result.login_failed:
                time.sleep(2.0)                              # guessing passwords is made slow
        except Exception as e:
            self._say(f"A connection from {peer} ended early: {e}")
        finally:
            time.sleep(0.3)                                  # let the last words leave before the reset
            t.close()

    @staticmethod
    def _read_line(t, timeout: float = 30.0) -> str:
        deadline = time.monotonic() + timeout
        buf = b""
        while b"\r" not in buf and b"\n" not in buf:
            left = deadline - time.monotonic()
            if left <= 0 or len(buf) > 200:
                raise GatewayError("no answer to the login questions")
            buf += t.read_some(left)
        line, _, rest = buf.replace(b"\n", b"\r").partition(b"\r")
        t._pending = rest.lstrip(b"\r") + t._pending
        return line.decode("latin-1").strip()

    # -- VARA / ARDOP --
    def _modem_loop(self, stop: threading.Event, kind: str) -> None:
        s = self.settings
        told = ""
        while not stop.is_set():
            call = self.modem_call()
            try:
                cmd_port, data_port = s.get("vara_ports" if kind == "vara" else "ardop_ports")
                if kind == "vara":
                    cls, kw = tnc.VaraTnc, {"bandwidth": str(s.get("vara_bandwidth"))}
                else:
                    cls, kw = tnc.ArdopTnc, {"grid": s.get("grid") or ""}
                t = cls(s.get("tnc_host"), int(cmd_port), int(data_port), on_ptt=self.key_radio,
                        on_event=lambda text: None, **kw)
                self._modem = t
                t.open()
                try:
                    t.listen(call)
                    if told != "up":
                        self._say(f"Answering {t.name} calls to {call}.")
                        told = "up"
                    caller = ""
                    while not stop.is_set() and not caller:
                        caller = t.wait_call(0.5)
                    if caller:
                        self.serve(t, caller, t.name, timeout=180.0)
                finally:
                    t.close()                                # disconnects on the air and unkeys
                    self._modem = None
            except tnc.TncError as e:
                if told != str(e):
                    told = str(e)
                    self._say(f"Modem: {e}. Trying again every {RETRY_MODEM_S:.0f} s.")
                stop.wait(RETRY_MODEM_S)
            except Exception as e:
                self._say(f"Modem: unexpected {type(e).__name__}: {e}")
                stop.wait(RETRY_MODEM_S)
        self.key_radio(False)
