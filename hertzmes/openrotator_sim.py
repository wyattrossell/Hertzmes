"""A pretend OpenRotator controller.

Used by the test suite and by the "Simulated controller" link, so the Open Rotator
screens can be tried with no hardware. It follows the controller's documented
behaviour: both protocols, the "$" commands, refusals, the 5-second command
watchdog, and (optionally) the junk an ESP32 prints when its serial port opens.
It has not been compared with the real firmware.
"""

from __future__ import annotations

import socket
import threading
import time

from .rig.transport import Transport

STATES = ("IDLE", "MOVING", "TIMEOUT", "NOPOWER", "MOTORSOFF", "FAULT")
FAULTS = ("NONE", "STALL_AZ", "STALL_EL", "ENC_AZ", "ENC_EL")
BOOT_JUNK = (b"ets Jul 29 2019 12:21:46\r\n\r\nrst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n"
             b"\xff\x00\xfeload:0x3fff0030,len:1184\r\nentry 0x400805e4\r\n")


class SimController:
    AZ_SPEED, EL_SPEED = 12.0, 8.0       # degrees per second
    WATCHDOG_S = 5.0
    WRAP_LIMIT = 270.0                   # how far past north either way the cable allows

    def __init__(self, version: str = "1.0.0", clock=time.monotonic):
        self.version = version
        self._clock = clock
        self._lock = threading.Lock()
        self.azu = 0.0                   # unwrapped azimuth: shows how far the cable is wound
        self.el = 0.0
        self.tazu, self.tel = 0.0, 0.0
        self.fault = "NONE"
        self.cal = 3
        self.batt = 12.2
        self.motors_on = True
        self.timed_out = False
        self.extra_stat = ""             # appended to $STAT (tests: unknown keys must be ignored)
        self.commands: list[str] = []
        self._last = clock()
        self._last_cmd = clock()

    # -- motion --------------------------------------------------------------------------
    def _moving(self) -> bool:
        return abs(self.tazu - self.azu) > 0.05 or abs(self.tel - self.el) > 0.05

    def _advance(self) -> None:
        now = self._clock()
        dt, self._last = now - self._last, now
        if self._moving() and now - self._last_cmd > self.WATCHDOG_S:
            self.tazu, self.tel, self.timed_out = self.azu, self.el, True      # nobody is talking: stop
        if not self._can_move():
            self.tazu, self.tel = self.azu, self.el
            return
        for attr, target, speed in (("azu", self.tazu, self.AZ_SPEED), ("el", self.tel, self.EL_SPEED)):
            cur = getattr(self, attr)
            step = speed * dt
            setattr(self, attr, target if abs(target - cur) <= step else cur + (step if target > cur else -step))

    def _can_move(self) -> bool:
        return self.fault == "NONE" and self.batt >= 9.5 and self.motors_on and self.cal == 3

    def state(self) -> str:
        if self.fault != "NONE":
            return "FAULT"
        if self.batt < 9.5:
            return "NOPOWER"
        if not self.motors_on:
            return "MOTORSOFF"
        if self._moving():
            return "MOVING"
        return "TIMEOUT" if self.timed_out else "IDLE"

    def _touch(self, line: str) -> None:
        self.commands.append(line)
        self._advance()
        self._last_cmd = self._clock()

    def _set_target(self, az: float, el: float) -> str:
        if not (0.0 <= az < 360.0 and 0.0 <= el <= 90.0):
            return "bad"
        if not self._can_move():
            return "refused"
        delta = (az - self.azu % 360.0 + 180.0) % 360.0 - 180.0      # shortest way round...
        target = self.azu + delta
        if abs(target) > self.WRAP_LIMIT:                             # ...unless the cable says no
            target -= 360.0 if target > 0 else -360.0
        self.tazu, self.tel, self.timed_out = target, el, False
        return "ok"

    # -- "$" commands (the same on every link) ------------------------------------------------
    def _dollar(self, line: str) -> str:
        cmd = line.strip().upper()
        if cmd == "$STAT":
            az = self.azu % 360.0
            return (f"STATE={self.state()} FAULT={self.fault} CAL={self.cal} AZ={az:.1f} AZU={self.azu:.1f} "
                    f"EL={self.el:.1f} TAZ={self.tazu % 360.0:.1f} TEL={self.tel:.1f} ENCAZ={az:.1f} "
                    f"ENCEL={self.el:.1f} BATT={self.batt:.1f}V VER={self.version}{self.extra_stat}")
        if cmd == "$VER":
            return f"OpenRotator {self.version}"
        if cmd == "$CLEAR":
            self.fault = "NONE"
            return "OK"
        if cmd.startswith("$AZ="):
            try:
                bearing = float(cmd[4:])
            except ValueError:
                return "ERR BAD BEARING"
            if not 0.0 <= bearing < 360.0:
                return "ERR BEARING OUT OF RANGE"
            if self._moving():
                return "ERR MOVING"
            self.azu = self.tazu = bearing
            self.cal |= 1
            return f"OK AZ={bearing:.1f}"
        if cmd == "$LEVEL":
            if self._moving():
                return "ERR MOVING"
            self.el = self.tel = 0.0
            self.cal |= 2
            return "OK EL=0.0"
        if cmd in ("$MOTORS ON", "$MOTORS OFF"):
            self.motors_on = cmd.endswith("ON")
            return "OK"
        return "ERR UNKNOWN COMMAND"

    # -- the two protocols ----------------------------------------------------------------------
    def gs232(self, line: str) -> bytes:
        """One command (without its CR) -> the bytes the controller sends back."""
        with self._lock:
            self._touch(line)
            cmd = line.strip().upper()
            if cmd.startswith("$"):
                return self._dollar(cmd).encode() + b"\r\n"
            if cmd == "C2":
                return b"AZ=%03d EL=%03d\r\n" % (int(round(self.azu % 360.0)) % 360, int(round(self.el)))
            if cmd == "S":
                self.tazu, self.tel = self.azu, self.el
                return b""
            if cmd.startswith("W"):
                try:
                    az, el = (float(x) for x in cmd[1:].split())
                except ValueError:
                    return b"?>\r\n"
                return b"" if self._set_target(az, el) == "ok" else b"?>\r\n"
            return b"?>\r\n"

    def rotctl(self, line: str) -> bytes:
        """One command (without its LF) -> the bytes the controller sends back."""
        with self._lock:
            self._touch(line)
            cmd = line.strip()
            if cmd.startswith("$"):
                return self._dollar(cmd).encode() + b"\r\n"
            if cmd == "p":
                return b"%.2f\n%.2f\n" % (self.azu % 360.0, self.el)
            if cmd == "S":
                self.tazu, self.tel = self.azu, self.el
                return b"RPRT 0\n"
            if cmd == "_":
                return f"OpenRotator {self.version}\n".encode()
            if cmd.startswith("P "):
                try:
                    az, el = (float(x) for x in cmd[2:].split())
                except ValueError:
                    return b"RPRT -1\n"
                return {"ok": b"RPRT 0\n", "bad": b"RPRT -1\n", "refused": b"RPRT -9\n"}[self._set_target(az, el)]
            return b"RPRT -1\n"

    # -- knobs for trying things out ----------------------------------------------------------------
    def simulate(self, what: str) -> None:
        with self._lock:
            if what == "stall":
                self.fault = "STALL_AZ"
            elif what == "lowbatt":
                self.batt = 10.2
            elif what == "nopower":
                self.batt = 8.9
            elif what == "power":
                self.batt = 12.2
            elif what == "uncal":
                self.cal = 0


class SimSerial(Transport):
    """The controller's USB or Bluetooth serial port, as a Hertzmes transport."""

    def __init__(self, controller: SimController, boot_junk: bool = False):
        self.c = controller
        self._rx = BOOT_JUNK if boot_junk else b""
        self._tx = b""
        self._first_garbled = boot_junk      # junk left in the controller's own input spoils one command
        self.flushes = 0
        self.flushed_before_first_write = None
        self.writes: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        if self.flushed_before_first_write is None:
            self.flushed_before_first_write = self.flushes > 0 and not self._rx
        self.writes.append(data)
        self._tx += data
        while b"\r" in self._tx:
            line, self._tx = self._tx.split(b"\r", 1)
            if self._first_garbled:
                self._first_garbled = False
                self._rx += b"?>\r\n"
                continue
            self._rx += self.c.gs232(line.decode("ascii", "replace"))

    def read_some(self, timeout: float) -> bytes:
        if not self._rx:
            time.sleep(min(timeout, 0.005))
        data, self._rx = self._rx, b""
        return data

    def flush_input(self) -> None:
        self.flushes += 1
        self._rx = b""
        self._pending = b""

    def close(self) -> None:
        self.closed = True


class SimTcpServer:
    """The controller's rotctld port on 127.0.0.1, for the WiFi and Ethernet links."""

    def __init__(self, controller: SimController):
        self.c = controller
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port = self._sock.getsockname()[1]
        self.address = f"127.0.0.1:{self.port}"
        self._stop = False
        threading.Thread(target=self._accept, name="openrotator-sim", daemon=True).start()

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn) -> None:
        buf = b""
        with conn:
            while not self._stop:
                try:
                    data = conn.recv(1024)
                except OSError:
                    return
                if not data:
                    return
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        conn.sendall(self.c.rotctl(line.decode("ascii", "replace")))
                    except OSError:
                        return

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
