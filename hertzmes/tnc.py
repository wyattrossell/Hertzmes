"""Links to external sound-card modems: VARA (HF/FM) and ARDOP.

These programs do the modulation themselves and expose a "TNC" interface on two
local TCP ports: one for commands and status, one for the data stream. Hertzmes
connects, asks the modem to call a station, keys the radio whenever the modem
asks for PTT (so CAT/PTT stays in one place, with the TX watchdog), and hands the
data stream to the Winlink session.

A connected link behaves like any other Transport: write() and read_some().
"""

from __future__ import annotations

import socket
import threading
import time

from .rig.base import RigError
from .rig.transport import Transport

VARA_PORTS = (8300, 8301)
ARDOP_PORTS = (8515, 8516)
VARA_BANDWIDTHS = ("500", "2300", "2750")


class TncError(RigError):
    pass


class _Tnc(Transport):
    name = "modem"

    def __init__(self, host: str = "127.0.0.1", cmd_port: int = 0, data_port: int = 0,
                 on_ptt=lambda on: None, on_event=lambda text: None):
        self.host, self.cmd_port, self.data_port = host, cmd_port, data_port
        self.on_ptt, self.on_event = on_ptt, on_event
        self._cmd_sock: socket.socket | None = None
        self._data_sock: socket.socket | None = None
        self._reader: threading.Thread | None = None
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._ended = threading.Event()          # link dropped or connect failed
        self._fail = ""
        self._ptt = False
        self._pending = b""
        self._mycall = ""
        self.peer = ""

    # ---- lifecycle -------------------------------------------------------------
    def open(self) -> None:
        try:
            self._cmd_sock = socket.create_connection((self.host, self.cmd_port), timeout=3)
            self._data_sock = socket.create_connection((self.host, self.data_port), timeout=3)
        except OSError as e:
            self.close()
            raise TncError(f"cannot reach {self.name} on {self.host}:{self.cmd_port} - is it "
                           f"running? ({e})") from e
        self._cmd_sock.settimeout(0.3)
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_commands, name="tnc", daemon=True)
        self._reader.start()

    def close(self) -> None:
        if self._cmd_sock is not None and self._connected.is_set() and not self._ended.is_set():
            try:
                self._send(self.DISCONNECT)
                self._ended.wait(8)              # let the modem finish the disconnect on air
            except TncError:
                pass
        self._stop.set()
        for s in (self._cmd_sock, self._data_sock):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        self._cmd_sock = self._data_sock = None
        if self._reader is not None and self._reader is not threading.current_thread():
            self._reader.join(timeout=2)
        self._set_ptt(False)                     # never leave the radio keyed

    def _set_ptt(self, on: bool) -> None:
        if on != self._ptt:
            self._ptt = on
            try:
                self.on_ptt(on)
            except Exception:
                pass

    # ---- command channel -----------------------------------------------------------
    def _send(self, text: str) -> None:
        if self._cmd_sock is None:
            raise TncError(f"{self.name} is not open")
        try:
            self._cmd_sock.sendall(text.encode("ascii") + b"\r")
        except OSError as e:
            raise TncError(f"{self.name} command failed: {e}") from e

    def _read_commands(self) -> None:
        buf = b""
        while not self._stop.is_set():
            try:
                data = self._cmd_sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            buf += data
            while b"\r" in buf:
                line, buf = buf.split(b"\r", 1)
                text = line.decode("ascii", "replace").strip()
                if text:
                    try:
                        self._handle(text)
                    except Exception as e:
                        self.on_event(f"{self.name}: error handling '{text}': {e!r}")
        if not self._stop.is_set():
            self._fail = self._fail or f"{self.name} closed the connection"
            self._ended.set()
        self._set_ptt(False)

    def _handle(self, text: str) -> None:
        raise NotImplementedError

    def _link_up(self, peer: str) -> None:
        self.peer = peer
        self._connected.set()
        self.on_event(f"Connected to {peer}")

    def _link_down(self, why: str) -> None:
        self._fail = self._fail or why
        self._ended.set()
        self._set_ptt(False)
        self.on_event(why)

    # ---- calling ---------------------------------------------------------------------
    def connect(self, mycall: str, target: str, timeout: float = 150.0,
                cancel=lambda: False) -> None:
        """Call target and wait for the link. Raises TncError if it does not come up."""
        self._connected.clear()
        self._ended.clear()
        self._fail = ""
        self._start_call(mycall.upper(), target.upper())
        self.on_event(f"Calling {target.upper()} via {self.name}...")
        deadline = time.monotonic() + timeout
        while not self._connected.is_set():
            if self._ended.is_set():
                raise TncError(self._fail or "connect failed")
            if cancel() or time.monotonic() > deadline:
                try:
                    self._send(self.ABORT)
                except TncError:
                    pass
                self._set_ptt(False)
                raise TncError("cancelled" if cancel() else f"no answer from {target.upper()}")
            time.sleep(0.05)

    # ---- answering ---------------------------------------------------------------------
    def listen(self, mycall: str) -> None:
        """Tell the modem to answer stations that call mycall. Then use wait_call()."""
        self._connected.clear()
        self._ended.clear()
        self._fail = ""
        self.peer = ""
        self._start_listen(mycall.upper())
        self.on_event(f"Listening for calls to {mycall.upper()} via {self.name}")

    def wait_call(self, timeout: float) -> str:
        """The callsign of a station that has just connected, or "" if none did within
        timeout. Raises TncError if the modem program has gone away."""
        if self._connected.wait(timeout):
            return self.peer or "?"
        if self._ended.is_set():
            raise TncError(self._fail or f"{self.name} stopped")
        return ""

    # ---- data stream --------------------------------------------------------------------
    def _recv(self, timeout: float) -> bytes:
        if self._data_sock is None:
            raise TncError("link closed")
        self._data_sock.settimeout(max(0.01, min(timeout, 0.5)))
        try:
            data = self._data_sock.recv(8192)
        except socket.timeout:
            if self._ended.is_set():
                raise TncError(self._fail or "link disconnected") from None
            return b""
        except OSError as e:
            raise TncError(f"link failed: {e}") from e
        if not data:
            raise TncError("modem closed the data connection")
        return data

    def flush_input(self) -> None:
        pass                                     # a stream link must never discard received data


class VaraTnc(_Tnc):
    """VARA HF or VARA FM. VARA is closed-source, licensed software that must be
    installed and running; this only drives it."""

    name = "VARA"
    DISCONNECT, ABORT = "DISCONNECT", "ABORT"

    def __init__(self, host="127.0.0.1", cmd_port=VARA_PORTS[0], data_port=VARA_PORTS[1],
                 bandwidth: str = "2300", **kw):
        super().__init__(host, cmd_port, data_port, **kw)
        self.bandwidth = bandwidth if bandwidth in VARA_BANDWIDTHS else ""

    def _start_call(self, mycall: str, target: str) -> None:
        self._mycall = mycall
        self._send(f"MYCALL {mycall}")
        self._send("LISTEN OFF")
        self._send("COMPRESSION OFF")            # Winlink traffic is already compressed
        if self.bandwidth:
            self._send(f"BW{self.bandwidth}")
        self._send(f"CONNECT {mycall} {target}")

    def _start_listen(self, mycall: str) -> None:
        self._mycall = mycall
        self._send(f"MYCALL {mycall}")
        self._send("COMPRESSION OFF")
        if self.bandwidth:
            self._send(f"BW{self.bandwidth}")
        self._send("LISTEN ON")

    def _handle(self, text: str) -> None:
        word = text.split()
        if text == "PTT ON":
            self._set_ptt(True)
        elif text == "PTT OFF":
            self._set_ptt(False)
        elif word[0] == "CONNECTED":
            # "CONNECTED source destination [bandwidth]": the far end is whichever is not us
            # (the destination when this station called, the source when it was called)
            ends = word[1:3]
            other = [c for c in ends if c.upper() != self._mycall]
            self._link_up(other[-1] if other else (ends[-1] if ends else ""))
        elif word[0] == "DISCONNECTED":
            self._link_down("Disconnected")
        elif word[0] in ("WRONG", "MISSING"):
            self.on_event(f"VARA: {text}")
        elif word[0] in ("BUSY", "REGISTERED", "LINK", "VERSION", "PENDING", "CANCELPENDING"):
            self.on_event(f"VARA: {text.lower()}")
        # OK, IAMALIVE, BUFFER n, SN, BITRATE: nothing to do

    def write(self, data: bytes) -> None:
        if self._data_sock is None or self._ended.is_set():
            raise TncError(self._fail or "link closed")
        try:
            self._data_sock.sendall(data)
        except OSError as e:
            raise TncError(f"link failed: {e}") from e

    def read_some(self, timeout: float) -> bytes:
        return self._recv(timeout)


class ArdopTnc(_Tnc):
    """ARDOP (ardopc / ARDOP_Win), the open-source HF ARQ modem."""

    name = "ARDOP"
    DISCONNECT, ABORT = "DISCONNECT", "ABORT"

    def __init__(self, host="127.0.0.1", cmd_port=ARDOP_PORTS[0], data_port=ARDOP_PORTS[1],
                 bandwidth: str = "500", grid: str = "", **kw):
        super().__init__(host, cmd_port, data_port, **kw)
        self.bandwidth, self.grid = bandwidth, grid
        self._frames = b""

    def _start_call(self, mycall: str, target: str) -> None:
        self._send("INITIALIZE")
        self._send(f"MYCALL {mycall}")
        if self.grid:
            self._send(f"GRIDSQUARE {self.grid}")
        self._send("PROTOCOLMODE ARQ")
        self._send(f"ARQBW {self.bandwidth}MAX")
        self._send("LISTEN FALSE")
        self._send(f"ARQCALL {target} 10")

    def _start_listen(self, mycall: str) -> None:
        self._send("INITIALIZE")
        self._send(f"MYCALL {mycall}")
        if self.grid:
            self._send(f"GRIDSQUARE {self.grid}")
        self._send("PROTOCOLMODE ARQ")
        self._send(f"ARQBW {self.bandwidth}MAX")
        self._send("LISTEN TRUE")

    def _handle(self, text: str) -> None:
        word = text.split()
        if text == "PTT TRUE":
            self._set_ptt(True)
        elif text == "PTT FALSE":
            self._set_ptt(False)
        elif word[0] == "CONNECTED":
            self._link_up(word[1] if len(word) > 1 else "")
        elif word[0] == "DISCONNECTED":
            self._link_down("Disconnected")
        elif word[0] == "FAULT":
            self.on_event(f"ARDOP: {text}")
        elif word[0] == "NEWSTATE" and len(word) > 1 and word[1] == "DISC" \
                and self._connected.is_set():
            self._link_down("Disconnected")

    def write(self, data: bytes) -> None:
        if self._data_sock is None or self._ended.is_set():
            raise TncError(self._fail or "link closed")
        try:
            for i in range(0, len(data), 60000):
                chunk = data[i:i + 60000]
                self._data_sock.sendall(len(chunk).to_bytes(2, "big") + chunk)
        except OSError as e:
            raise TncError(f"link failed: {e}") from e

    def read_some(self, timeout: float) -> bytes:
        """Unwrap ARDOP data frames: 2-byte length, 3-byte type, payload. Only ARQ
        payload belongs to the session; ID and error frames are dropped."""
        deadline = time.monotonic() + timeout
        while True:
            out = b""
            while len(self._frames) >= 2:
                n = int.from_bytes(self._frames[:2], "big")
                if len(self._frames) < 2 + n:
                    break
                frame, self._frames = self._frames[2:2 + n], self._frames[2 + n:]
                if frame[:3] == b"ARQ":
                    out += frame[3:]
            left = deadline - time.monotonic()
            if out or left <= 0:
                return out
            self._frames += self._recv(left)
