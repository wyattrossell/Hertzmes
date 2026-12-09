"""A stand-in for a DX cluster node on 127.0.0.1, for the tests and the screen check.

It greets the way the public nodes do (some lines of welcome, then `login: ` with no line
ending), takes one line as the callsign, says hello with a prompt line of its own and then
sends whatever the test has queued. Everything the client writes is kept, so a test can show
that nothing but the callsign and empty lines was ever sent. One client at a time.

The greeting is modelled on what three public nodes said on 2026-12-08 (read without sending
them anything); what follows the callsign is from memory of DX Spider.
"""

from __future__ import annotations

import queue
import socket
import threading
import time

GREETING = ("Welcome to the TEST-1 stand-in cluster node\r\n"
            "Please login with a callsign indicating your correct country\r\n"
            "Please enter your call: \r\n"
            "\r\n")


class FakeCluster:
    def __init__(self, name: str = "TEST-1", greeting: str = GREETING, prompt: str = "login: "):
        self.name = name
        self.greeting = greeting
        self.prompt = prompt                    # what asks for the callsign ("" = never asks)
        self.password = False                   # True: ask for a password after the callsign
        self.refuse = False                     # True: answer the callsign by asking for it again
        self.raw = b""                          # every byte received, all connections together
        self.lines: list[str] = []              # every line received, in order, without its ending
        self.logins: list[str] = []             # the first line of each connection
        self.connections = 0
        self.online = False                     # a client is connected and has given a callsign
        self._out: queue.Queue = queue.Queue()
        self._drop = threading.Event()
        self._closed = threading.Event()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(5)
        self._listener.settimeout(0.05)
        self.host, self.port = "127.0.0.1", self._listener.getsockname()[1]
        self.addr = f"{self.host}:{self.port}"
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    # ---- for the test -----------------------------------------------------------------------------
    def send(self, line: str | bytes) -> None:
        """Queue one line for the client that is logged in, or for the next one to log in.
        Text is sent as UTF-8 with CR LF after it; bytes are sent exactly as given."""
        self._out.put(line if isinstance(line, bytes) else line.encode("utf-8") + b"\r\n")

    def spot(self, spotter: str, khz: float, dx: str, comment: str = "", hhmm: str | None = None) -> None:
        """Queue a spot in the columns DX Spider uses."""
        hhmm = hhmm or time.strftime("%H%M", time.gmtime())
        self.send(f"DX de {spotter + ':':<10}{khz:>8.1f}  {dx:<12} {comment:<30} {hhmm}Z")

    def drop(self) -> None:
        """Hang up on the client that is connected (the node goes on accepting)."""
        self._drop.set()

    def close(self) -> None:
        self._closed.set()
        self._thread.join(2)
        self._listener.close()

    def wait(self, what, seconds: float = 5.0) -> bool:
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if what():
                return True
            time.sleep(0.01)
        return bool(what())

    def others(self) -> list[str]:
        """Lines received that are neither a callsign given at log-in nor empty: there should be none."""
        return [text for text in self.lines if text and text not in self.logins]

    # ---- the node -----------------------------------------------------------------------------------
    def _accept(self) -> None:
        while not self._closed.is_set():
            try:
                conn, _ = self._listener.accept()
            except (TimeoutError, socket.timeout):
                continue
            except OSError:
                return
            self.connections += 1
            self._drop.clear()
            try:
                self._serve(conn)
            except OSError:
                pass
            finally:
                self.online = False
                conn.close()

    def _serve(self, conn: socket.socket) -> None:
        conn.settimeout(0.02)
        conn.sendall(b"\xff\xfb\x01" + (self.greeting + self.prompt).encode("ascii"))     # with a telnet option, as some do
        pending, first = b"", True
        while not self._closed.is_set() and not self._drop.is_set():
            while self.online:
                try:
                    conn.sendall(self._out.get_nowait())
                except queue.Empty:
                    break
            try:
                data = conn.recv(4096)
            except (TimeoutError, socket.timeout):
                continue
            if not data:
                return
            self.raw += data
            pending += data
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                text = line.rstrip(b"\r").decode("latin-1")
                self.lines.append(text)
                if not first:
                    continue
                first = False
                self.logins.append(text)
                if self.refuse:
                    conn.sendall(f"Sorry {text} is an invalid callsign\r\n{self.prompt}".encode("ascii"))
                elif self.password:
                    conn.sendall(b"password: ")
                else:
                    stamp = time.strftime("%d-%b-%Y %H%MZ", time.gmtime())
                    conn.sendall(f"{text}\r\nHello {text}, this is {self.name} running the stand-in\r\n"
                                 f"{text} de {self.name} {stamp} dxspider >\r\n".encode("ascii"))
                    self.online = True
