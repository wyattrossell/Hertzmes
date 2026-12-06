"""A stand-in for an APRS-IS server on 127.0.0.1, for the tests and the screen checks.

It greets with a comment line, takes the login line, answers
`# logresp CALL unverified, server T2TEST` (the wording real servers use is from memory; see
`hertzmes/aprsis.py`) and then sends whatever the test has queued. Everything the client
writes is kept, so a test can show that nothing but a login and filter lines was ever sent.
One client at a time.
"""

from __future__ import annotations

import queue
import socket
import threading
import time


class FakeAprsIs:
    def __init__(self, name: str = "T2TEST", greeting: str | None = "# aprsc 2.1.19-stand-in"):
        self.name = name
        self.greeting = greeting                # None: say nothing on connection
        self.answer = True                      # False: take the login and never acknowledge it
        self.raw = b""                          # every byte received, all connections together
        self.lines: list[str] = []              # every line received, in order, without its ending
        self.logins: list[str] = []             # the login lines among them
        self.connections = 0
        self.online = False                     # a client is connected and has logged in
        self._out: queue.Queue = queue.Queue()
        self._drop = threading.Event()
        self._closed = threading.Event()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(5)
        self._listener.settimeout(0.05)
        self.host, self.port = "127.0.0.1", self._listener.getsockname()[1]
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    # ---- for the test -----------------------------------------------------------------------------
    def send(self, line: str | bytes) -> None:
        """Queue one line for the client that is logged in, or for the next one to log in.
        Text is sent as UTF-8 with CR LF after it; bytes are sent exactly as given."""
        self._out.put(line if isinstance(line, bytes) else line.encode("utf-8") + b"\r\n")

    def drop(self) -> None:
        """Hang up on the client that is connected (the server goes on accepting)."""
        self._drop.set()

    def close(self) -> None:
        self._closed.set()
        self._thread.join(2)
        self._listener.close()

    def wait(self, what, seconds: float = 5.0) -> bool:
        """Until what() is true, for at most so long."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if what():
                return True
            time.sleep(0.01)
        return bool(what())

    def others(self) -> list[str]:
        """Lines received that are neither a login nor a filter line: there should be none."""
        return [text for text in self.lines if not (text.startswith("user ") or text.startswith("#filter "))]

    # ---- the server -------------------------------------------------------------------------------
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
        if self.greeting is not None:
            conn.sendall(self.greeting.encode("ascii") + b"\r\n")
        pending = b""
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
                if text.startswith("user ") and not self.online:
                    self.logins.append(text)
                    if self.answer:
                        call = (text.split() + ["?"])[1]
                        conn.sendall(f"# logresp {call} unverified, server {self.name}\r\n".encode("ascii"))
                    self.online = True
