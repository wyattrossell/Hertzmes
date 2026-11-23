"""Stand-ins for a mail provider's two servers, on 127.0.0.1: one that takes mail (SMTP) and
one that holds an inbox (IMAP). Just enough of each protocol for Python's own smtplib and
imaplib; they are not real mail servers and nothing they are given leaves this computer.
"""

from __future__ import annotations

import base64
import shlex
import socket
import threading


class _Server:
    def __init__(self):
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.srv.settimeout(0.3)
        self.port = self.srv.getsockname()[1]
        self.address = f"127.0.0.1:{self.port}"
        self.logins = 0                          # how many times a login was tried
        self._stop = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self._stop:
            try:
                sock, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._safely, args=(sock,), daemon=True).start()

    def _safely(self, sock):
        try:
            self._serve(sock, sock.makefile("rb"))
        except OSError:
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def close(self):
        self._stop = True
        try:
            self.srv.close()
        except OSError:
            pass


class SmtpStandIn(_Server):
    def __init__(self, user: str, password: str):
        self.user, self.password = user, password
        self.sent: list[tuple[str, list[str], bytes]] = []      # (from, [to], the message as sent)
        self.refuse: set[str] = set()                           # recipients this server will not take
        self.hello = ""
        super().__init__()

    def _serve(self, sock, rd):
        def say(text):
            sock.sendall(text.encode("ascii") + b"\r\n")

        say("220 standin ESMTP")
        sender, rcpt, authed = "", [], False
        while True:
            line = rd.readline()
            if not line:
                return
            text = line.decode("latin-1").rstrip("\r\n")
            verb = text.upper()
            if verb.startswith(("EHLO", "HELO")):
                self.hello = text[5:]
                sock.sendall(b"250-standin\r\n250 AUTH PLAIN\r\n")
            elif verb.startswith("AUTH PLAIN"):
                self.logins += 1
                parts = base64.b64decode(text.split()[2]).split(b"\0")
                authed = [p.decode() for p in parts[1:]] == [self.user, self.password]
                say("235 2.7.0 Accepted" if authed else "535 5.7.8 Username and Password not accepted")
            elif verb.startswith("MAIL FROM:"):
                if not authed:
                    say("530 5.7.0 Authentication required")
                    continue
                sender, rcpt = text[10:].strip().strip("<>"), []
                say("250 OK")
            elif verb.startswith("RCPT TO:"):
                who = text[8:].strip().strip("<>")
                if who in self.refuse:
                    say("550 5.1.1 No such user here")
                else:
                    rcpt.append(who)
                    say("250 OK")
            elif verb == "DATA":
                if not rcpt:
                    say("554 5.5.1 No valid recipients")
                    continue
                say("354 Go ahead")
                body = b""
                while True:
                    ln = rd.readline()
                    if not ln or ln == b".\r\n":
                        break
                    body += ln[1:] if ln.startswith(b"..") else ln
                self.sent.append((sender, rcpt, body))
                say("250 2.0.0 OK queued")
            elif verb == "QUIT":
                say("221 Bye")
                return
            else:
                say("250 OK")


class ImapStandIn(_Server):
    def __init__(self, user: str, password: str):
        self.user, self.password = user, password
        self.messages: list[tuple[int, bytes]] = []             # (uid, the message)
        self.commands: list[str] = []                           # every command but LOGIN, as received
        self._next = 1
        super().__init__()

    def add(self, raw: bytes | str) -> int:
        """Put a message in the inbox; returns its UID."""
        if isinstance(raw, str):
            raw = raw.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")
        uid = self._next
        self._next += 1
        self.messages.append((uid, raw))
        return uid

    def _serve(self, sock, rd):
        def say(text):
            sock.sendall(text.encode("ascii") + b"\r\n")

        say("* OK IMAP4rev1 standin ready")
        while True:
            line = rd.readline()
            if not line:
                return
            tag, _, rest = line.decode("latin-1").rstrip("\r\n").partition(" ")
            verb = rest.upper()
            if not verb.startswith("LOGIN"):
                self.commands.append(rest)
            if verb == "CAPABILITY":
                say("* CAPABILITY IMAP4rev1")
                say(f"{tag} OK done")
            elif verb.startswith("LOGIN"):
                self.logins += 1
                words = shlex.split(rest)[1:]
                if words == [self.user, self.password]:
                    say(f"{tag} OK logged in")
                else:
                    say(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials")
            elif verb.startswith(("EXAMINE", "SELECT")):
                say(f"* {len(self.messages)} EXISTS")
                say("* OK [UIDVALIDITY 7] UIDs valid")
                say(f"* OK [UIDNEXT {self._next}] Predicted next UID")
                say(f"{tag} OK [READ-ONLY] done")
            elif verb.startswith("UID SEARCH"):
                what = verb[len("UID SEARCH"):].strip()
                low = int(what.split()[1].split(":")[0]) if what.startswith("UID") else 0
                hits = [u for u, _ in self.messages if u >= low]
                if what.startswith("UID") and not hits and self.messages:
                    hits = [self.messages[-1][0]]               # "n:*" always names the newest: IMAP's rule
                say("* SEARCH " + " ".join(str(u) for u in hits))
                say(f"{tag} OK done")
            elif verb.startswith("UID FETCH"):
                uid = int(verb.split()[2])
                for seq, (u, raw) in enumerate(self.messages, 1):
                    if u == uid:
                        sock.sendall(f"* {seq} FETCH (UID {u} BODY[] {{{len(raw)}}}\r\n".encode("ascii")
                                     + raw + b")\r\n")
                say(f"{tag} OK done")
            elif verb == "LOGOUT":
                say("* BYE")
                say(f"{tag} OK done")
                return
            else:
                say(f"{tag} BAD unknown command")
