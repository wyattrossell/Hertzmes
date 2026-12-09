"""Byte transports: serial port and TCP. Drivers only ever talk to a Transport."""

from __future__ import annotations

import socket
import time

from .base import RigError


class Transport:
    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def read_some(self, timeout: float) -> bytes:
        """Return whatever arrives within timeout (possibly empty)."""
        raise NotImplementedError

    def flush_input(self) -> None:
        pass

    def configure(self, baud: int, stopbits: int = 1) -> None:
        pass

    def set_line(self, line: str, on: bool) -> None:
        raise RigError("this connection has no RTS/DTR lines")

    def close(self) -> None:
        pass

    # -- helpers built on read_some -------------------------------------
    def read_until(self, term: bytes, timeout: float) -> bytes:
        """Read up to and including term. Returns what was received if time runs out."""
        buf = getattr(self, "_pending", b"")
        self._pending = b""
        deadline = time.monotonic() + timeout
        while term not in buf:
            left = deadline - time.monotonic()
            if left <= 0:
                return buf
            buf += self.read_some(left)
        i = buf.index(term) + len(term)
        self._pending = buf[i:]
        return buf[:i]

    def read_exact(self, n: int, timeout: float) -> bytes:
        buf = getattr(self, "_pending", b"")
        self._pending = b""
        deadline = time.monotonic() + timeout
        while len(buf) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                return buf
            buf += self.read_some(left)
        self._pending = buf[n:]
        return buf[:n]

    def read_window(self, duration: float) -> bytes:
        """Collect everything that arrives during a fixed window."""
        buf = getattr(self, "_pending", b"")
        self._pending = b""
        deadline = time.monotonic() + duration
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return buf
            buf += self.read_some(left)


class SerialTransport(Transport):
    """Serial port that never asserts RTS/DTR on open.

    Many radios key the transmitter from RTS or DTR, so the lines are forced low
    before the port is opened rather than after.
    """

    def __init__(self, port: str, baud: int, stopbits: int = 1, bytesize: int = 8, parity: str = "N",
                 handshake: str = "", dtr: bool = False, rts: bool = False, pace: float = 0.0):
        """The extras are for old and unusual radios: 7 data bits, parity, RTS/CTS or XON/XOFF
        handshake, a line held ON for as long as the port is open (many level converters take
        their power from DTR or RTS: never the line that keys the transmitter), and a pause
        after everything sent, for radios that cannot take commands back to back."""
        import serial

        self._serial_mod = serial
        s = serial.Serial()
        s.port = port
        s.baudrate = baud
        s.bytesize = serial.SEVENBITS if bytesize == 7 else serial.EIGHTBITS
        s.parity = {"E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}.get((parity or "N").upper()[:1],
                                                                         serial.PARITY_NONE)
        s.stopbits = serial.STOPBITS_TWO if stopbits == 2 else serial.STOPBITS_ONE
        s.rtscts = handshake == "rtscts"
        s.xonxoff = handshake == "xonxoff"
        s.timeout = 0.02
        s.write_timeout = 1.0
        s.rts = bool(rts)
        s.dtr = bool(dtr)
        self._pace = max(0.0, float(pace))
        try:
            s.open()
        except (serial.SerialException, OSError) as e:
            raise RigError(f"cannot open {port}: {e}") from e
        self._s = s
        self._pending = b""

    def write(self, data: bytes) -> None:
        try:
            self._s.write(data)
            self._s.flush()
        except (self._serial_mod.SerialException, OSError) as e:
            raise RigError(f"serial write failed: {e}") from e
        if self._pace:
            time.sleep(self._pace)

    def read_some(self, timeout: float) -> bytes:
        try:
            self._s.timeout = max(0.001, min(timeout, 0.05))
            return self._s.read(self._s.in_waiting or 1)
        except (self._serial_mod.SerialException, OSError) as e:
            raise RigError(f"serial read failed: {e}") from e

    def flush_input(self) -> None:
        self._pending = b""
        try:
            self._s.reset_input_buffer()
        except (self._serial_mod.SerialException, OSError) as e:
            raise RigError(f"serial error: {e}") from e

    def configure(self, baud: int, stopbits: int = 1) -> None:
        try:
            self._s.baudrate = baud
            self._s.stopbits = (
                self._serial_mod.STOPBITS_TWO if stopbits == 2 else self._serial_mod.STOPBITS_ONE
            )
        except (self._serial_mod.SerialException, OSError, ValueError) as e:
            raise RigError(f"cannot set {baud} baud: {e}") from e
        self.flush_input()

    def set_line(self, line: str, on: bool) -> None:
        try:
            if line == "rts":
                self._s.rts = on
            elif line == "dtr":
                self._s.dtr = on
            else:
                raise RigError(f"unknown line {line!r}")
        except (self._serial_mod.SerialException, OSError) as e:
            raise RigError(f"cannot set {line}: {e}") from e

    def close(self) -> None:
        try:
            self._s.rts = False
            self._s.dtr = False
        except Exception:
            pass
        try:
            self._s.close()
        except Exception:
            pass


class TcpTransport(Transport):
    def __init__(self, host: str, port: int, timeout: float = 2.0):
        try:
            self._sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as e:
            raise RigError(f"cannot connect to {host}:{port}: {e}") from e
        self._pending = b""

    def write(self, data: bytes) -> None:
        try:
            self._sock.sendall(data)
        except OSError as e:
            raise RigError(f"network write failed: {e}") from e

    def read_some(self, timeout: float) -> bytes:
        self._sock.settimeout(max(0.001, timeout))
        try:
            data = self._sock.recv(4096)
        except socket.timeout:
            return b""
        except OSError as e:
            raise RigError(f"network read failed: {e}") from e
        if not data:
            raise RigError("connection closed by remote end")
        return data

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def parse_hostport(text: str, default_port: int) -> tuple[str, int]:
    text = text.strip() or "127.0.0.1"
    host, sep, port = text.rpartition(":")
    if not sep:
        return text, default_port
    try:
        return host or "127.0.0.1", int(port)
    except ValueError:
        raise RigError(f"bad address: {text!r}") from None
