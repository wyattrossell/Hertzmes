"""A pretend OpenRotator controller.

Used by the test suite and by the "Simulated controller" link, so the Open Rotator
screens can be tried with no hardware. Its replies, limits, refusal rules, azimuth
planning and command timeout follow firmware/OpenRotator/OpenRotator.ino (1.1.0),
read line by line, and agree with a real controller for every read-only command.
It also has "mechanics" that can be built wrong on purpose (`mech`): a different gear
ratio, a motor or an encoder that runs backwards. Then the encoder disagrees with the step
count, exactly the situation the commissioning tools exist to find. Things it does not
imitate: acceleration, the three-second delay before a low battery stops motion, and the
network set-up commands.
"""

from __future__ import annotations

import socket
import threading
import time

from .rig.transport import Transport

STATES = ("IDLE", "MOVING", "TIMEOUT", "NOPOWER", "MOTORSOFF", "FAULT")
FAULTS = ("NONE", "STALL_AZ", "STALL_EL", "ENC_AZ", "ENC_EL")
DEFAULT_VERSION = "1.1.1"
BOOT_JUNK = (b"ets Jul 29 2019 12:21:46\r\n\r\nrst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n"
             b"\xff\x00\xfeload:0x3fff0030,len:1184\r\nentry 0x400805e4\r\n")


class SimController:
    AZ_SPEED, EL_SPEED = 30.0, 15.0      # az_vmax, el_vmax (degrees per second)
    AZ_MIN, AZ_MAX = -180.0, 540.0       # az_min, az_max: unwrapped azimuth travel
    EL_MIN, EL_MAX = 0.0, 90.0
    BATT_MIN = 10.0                      # batt_min: below this the motors are inhibited
    WATCHDOG_S = 5.0                     # timeout_s
    REPLAN_IDLE_S, REPLAN_JUMP_DEG, REPLAN_JUMP_EL = 10.0, 45.0, 45.0

    def __init__(self, version: str | None = None, clock=time.monotonic):
        self.version = version or DEFAULT_VERSION
        self._clock = clock
        self._lock = threading.Lock()
        self.azu = 0.0                   # unwrapped azimuth: shows how far the cable is wound
        self.el = 0.0
        self.tazu, self.tel = 0.0, 0.0
        self.fault = "NONE"
        self.cal = 3                     # a real controller starts at 0 until north and level are set
        self.batt = 12.2
        self.motors_on = True
        self.timed_out = False
        self.extra_stat = ""             # appended to $STAT (tests: unknown keys must be ignored)
        self.commands: list[str] = []
        # settings that only matter to the commissioning tools (the rest are the attributes above)
        self.p = {"az_spd": 26.6667, "el_spd": 22.2222, "az_mdir": 1.0, "el_mdir": 1.0, "az_edir": 1.0,
                  "el_edir": 1.0, "az_zero": 0.0, "el_zero": 0.0, "accel": 60.0, "jog_v": 6.0, "stall_deg": 4.0,
                  "enc_check": 1.0}
        self.magnets = True              # False: encoders fitted but no magnets, so they read noise
        self.old_rules = False           # True: behave like firmware 1.1.0 (no small travel, no enc_check)
        # how this particular rotator was really built: the values the settings SHOULD have
        self.mech = {"az_spd": 26.6667, "el_spd": 22.2222, "az_mdir": 1.0, "el_mdir": 1.0,
                     "az_edir": 1.0, "el_edir": 1.0}
        self.enc_off = {"az": 0.0, "el": 0.0}     # encoder reading minus what the step count says
        self.ant = {"az": 0.0, "el": 0.0}         # how far the antenna has really turned (clockwise / up)
        self._vmax = {"az": self.AZ_SPEED, "el": self.EL_SPEED}
        self._bad_since = {"az": None, "el": None}
        self._last = clock()
        self._last_cmd = clock()
        self._last_target = clock() - self.REPLAN_IDLE_S - 1     # the first target is a new slew

    # -- motion --------------------------------------------------------------------------
    def _moving(self) -> bool:
        return abs(self.tazu - self.azu) > 0.02 or abs(self.tel - self.el) > 0.02

    def _blocked(self) -> str:
        if self.fault != "NONE":
            return "fault"
        if self.batt < self.BATT_MIN:
            return "inhibit"
        if not self.motors_on:
            return "motorsoff"
        return ""

    def _axis_moving(self, axis: str) -> bool:
        return abs((self.tazu - self.azu) if axis == "az" else (self.tel - self.el)) > 0.02

    def _move(self, dt: float) -> None:
        """Advance both axes, in small slices so stalls and resyncs happen when they would."""
        while dt > 1e-9 and self.fault == "NONE":
            h = min(dt, 0.05)
            dt -= h
            for axis, attr in (("az", "azu"), ("el", "el")):
                target = self.tazu if axis == "az" else self.tel
                cur = getattr(self, attr)
                step = self._vmax[axis] * h
                new = target if abs(target - cur) <= step else cur + (step if target > cur else -step)
                moved = new - cur
                if moved:
                    setattr(self, attr, new)
                    # what the mechanics really did with those steps
                    real = moved * self.p[axis + "_spd"] / self.mech[axis + "_spd"] \
                        * self.p[axis + "_mdir"] * self.mech[axis + "_mdir"]
                    self.ant[axis] += real
                    seen = real * self.p[axis + "_edir"] * self.mech[axis + "_edir"]
                    self.enc_off[axis] += seen - moved
                self._check_encoder(axis, h, bool(moved))

    def _check_encoder(self, axis: str, h: float, moving: bool) -> None:
        """encoderTask in the firmware: a stall while moving, a quiet correction while stopped."""
        if not self.p["enc_check"]:              # bench: the encoders are ignored
            self._bad_since[axis] = None
            return
        if not self.magnets:                     # a second of failed reads latches the fault
            if self.fault == "NONE":
                self.fault = "ENC_AZ"
                self._stop()
            return
        err = self.enc_off[axis]
        limit = self.p["stall_deg"] if moving else 1.5
        if abs(err) <= limit:
            self._bad_since[axis] = None
            return
        waited = (self._bad_since[axis] or 0.0) + h
        self._bad_since[axis] = waited
        if moving and waited > 0.4:
            self.fault = "STALL_AZ" if axis == "az" else "STALL_EL"
            self._believe_encoder(axis)
            self._stop()
        elif not moving and waited > 0.5:
            self._believe_encoder(axis)

    def _believe_encoder(self, axis: str) -> None:
        if not self.p["enc_check"]:              # bench: the step count is all there is
            return
        if axis == "az":
            self.azu += self.enc_off["az"]
            self.tazu = self.azu
        else:
            self.el += self.enc_off["el"]
            self.tel = self.el
        self.enc_off[axis] = 0.0
        self._bad_since[axis] = None

    def _advance(self) -> None:
        now = self._clock()
        if self._blocked():
            self.tazu, self.tel = self.azu, self.el
        elif self._moving() and now - self._last_cmd > self.WATCHDOG_S:
            # nobody has spoken for too long: it kept going until the timeout, then stopped
            self._move(max(0.0, self._last_cmd + self.WATCHDOG_S - self._last))
            if self._moving():
                self.tazu, self.tel, self.timed_out = self.azu, self.el, True
        else:
            self._move(now - self._last)
        if not self._moving():                   # stopped: time for the encoder to be believed
            idle = now - self._last
            for axis in ("az", "el"):
                self._check_encoder(axis, max(idle, 0.0), False)
        self._last = now

    def state(self) -> str:
        if self.fault != "NONE":
            return "FAULT"
        if self.batt < self.BATT_MIN:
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

    def _plan_az(self, az: float, el: float) -> float:
        """Which of az-360 / az / az+360 to drive to (planAz in the firmware): while tracking,
        the one nearest the present target; for a new slew, the one nearest mid-travel."""
        base = az % 360.0
        ref = self.tazu
        jump = abs((base - ref + 180.0) % 360.0 - 180.0)
        fresh = (self._clock() - self._last_target > self.REPLAN_IDLE_S
                 or (jump > self.REPLAN_JUMP_DEG and el < self.REPLAN_JUMP_EL))
        want = 0.5 * (self.AZ_MIN + self.AZ_MAX) if fresh else ref
        turns = [base + 360.0 * k for k in range(-2, 3)]
        options = [c for c in turns if self.AZ_MIN <= c <= self.AZ_MAX]
        if options:
            return min(options, key=lambda c: abs(c - want))
        if self.old_rules:
            return base
        # outside the travel on every turn (less than a full circle of travel): the nearest end
        clamped = [(abs(c - max(self.AZ_MIN, min(self.AZ_MAX, c))), max(self.AZ_MIN, min(self.AZ_MAX, c)))
                   for c in turns]
        return min(clamped)[1]

    def _go(self, az: float | None, el: float | None) -> str:
        """goTo in the firmware: "ok", "bad" (value out of range) or "refused"."""
        if self._blocked() or self.cal != 3:
            return "refused"
        if (az is not None and not -360.0 <= az <= 720.0) or (el is not None and not -90.0 <= el <= 180.0):
            return "bad"
        if el is not None:
            self.tel = max(self.EL_MIN, min(self.EL_MAX, el))            # soft limits
            self._vmax["el"] = self.EL_SPEED
        if az is not None:
            self.tazu = self._plan_az(az, self.tel)
            self._vmax["az"] = self.AZ_SPEED
        self._last_target = self._clock()
        self.timed_out = False
        return "ok"

    def _stop(self, axis: str = "") -> None:
        if axis != "el":
            self.tazu = self.azu
        if axis != "az":
            self.tel = self.el

    def _jog(self, axis: str, direction: int) -> str:
        """jog in the firmware: slowly until stopped, a soft limit, or the command timeout."""
        if self._blocked():
            return "refused"
        self._vmax[axis] = self.p["jog_v"]
        calibrated = self.cal & (1 if axis == "az" else 2)
        # not calibrated: the limits cannot be placed, so go no further than their width
        az_far = 720.0 if self.old_rules else self.AZ_MAX - self.AZ_MIN
        el_far = 720.0 if self.old_rules else self.EL_MAX - self.EL_MIN
        if axis == "az":
            self.tazu = ((self.AZ_MAX if direction > 0 else self.AZ_MIN) if calibrated
                         else self.azu + direction * az_far)
        else:
            self.tel = ((self.EL_MAX if direction > 0 else self.EL_MIN) if calibrated
                        else self.el + direction * el_far)
        self.timed_out = False
        return "ok"

    # -- settings ---------------------------------------------------------------------------------
    _ATTR = {"az_vmax": "AZ_SPEED", "el_vmax": "EL_SPEED", "az_min": "AZ_MIN", "az_max": "AZ_MAX",
             "el_min": "EL_MIN", "el_max": "EL_MAX", "timeout_s": "WATCHDOG_S", "batt_min": "BATT_MIN", "cal": "cal"}
    _ORDER = ("az_spd", "el_spd", "az_mdir", "el_mdir", "az_edir", "el_edir", "az_zero", "el_zero", "az_vmax",
              "el_vmax", "az_min", "az_max", "el_min", "el_max", "accel", "jog_v", "stall_deg", "timeout_s",
              "batt_min", "cal", "enc_check")
    _DEFAULT = {"az_spd": 26.6667, "el_spd": 22.2222, "az_mdir": 1.0, "el_mdir": 1.0, "az_edir": 1.0, "el_edir": 1.0,
                "az_zero": 0.0, "el_zero": 0.0, "az_vmax": 30.0, "el_vmax": 15.0, "az_min": -180.0, "az_max": 540.0,
                "el_min": 0.0, "el_max": 90.0, "accel": 60.0, "jog_v": 6.0, "stall_deg": 4.0, "timeout_s": 5.0,
                "batt_min": 10.0, "cal": 0.0, "enc_check": 1.0}

    def names(self) -> tuple:
        return tuple(n for n in self._ORDER if not (self.old_rules and n == "enc_check"))

    def get_param(self, name: str) -> float:
        return float(getattr(self, self._ATTR[name])) if name in self._ATTR else self.p[name]

    def _set_param(self, name: str, value: float) -> None:
        if name in self._ATTR:
            setattr(self, self._ATTR[name], int(value) if name == "cal" else value)
        else:
            self.p[name] = value
        for axis in ("az", "el"):                # the firmware's guard against nonsense
            if self.p[axis + "_spd"] < 1.0:
                self.p[axis + "_spd"] = self._DEFAULT[axis + "_spd"]
            for kind in ("_mdir", "_edir"):
                self.p[axis + kind] = 1.0 if self.p[axis + kind] >= 0 else -1.0
        if (self.AZ_MAX - self.AZ_MIN < 360.0) if self.old_rules else not self.AZ_MAX > self.AZ_MIN:
            self.AZ_MIN, self.AZ_MAX = -180.0, 540.0
        if not self.old_rules and not self.EL_MAX > self.EL_MIN:
            self.EL_MIN, self.EL_MAX = 0.0, 90.0
        if self.p["accel"] < 1.0:
            self.p["accel"] = self._DEFAULT["accel"]
        self.p["enc_check"] = 1.0 if self.p["enc_check"] else 0.0
        if name == "enc_check" or not self.p["enc_check"]:
            self.cal = 0                         # with or without encoders, the old calibration means nothing
        # a changed scale or direction makes the step count meaningless: start again from the encoders
        self._stop()
        for axis in ("az", "el"):
            self._believe_encoder(axis)

    # -- "$" commands (the same on every link) ------------------------------------------------
    def _dollar(self, line: str) -> str:
        word, _, arg = line.strip().partition(" ")
        cmd, arg = word.upper(), arg.strip()
        if cmd == "$STAT":
            return (f"STATE={self.state()} FAULT={self.fault} CAL={self.cal} AZ={self.azu % 360.0:.1f} "
                    f"AZU={self.azu:.1f} EL={self.el:.1f} TAZ={self.tazu:.1f} TEL={self.tel:.1f} "
                    f"ENCAZ={(self.azu + self.enc_off['az']) % 360.0:.1f} "
                    f"ENCEL={self.el + self.enc_off['el']:.1f} BATT={self.batt:.1f}V "
                    f"VER={self.version}{self.extra_stat}")
        if cmd == "$VER":
            return f"OpenRotator {self.version}"
        if cmd == "$CLEAR":
            self.fault = "NONE"
            for axis in ("az", "el"):
                self._believe_encoder(axis)
            return "OK"
        if cmd == "$GET":
            return "\r\n".join(f"{name}={self.get_param(name):g}" for name in self.names())
        if cmd == "$SET" and arg:
            name, _, value = arg.partition(" ")
            if value.strip() and name in self.names():
                if self._moving():
                    return "ERR stop first"
                try:
                    number = float(value.split()[0])
                except ValueError:
                    number = 0.0                         # strtof gives 0 for text it cannot read
                self._set_param(name, number)
                return f"OK {name}={self.get_param(name):g}"
            return "ERR usage: $SET name value ($GET lists names)"
        if cmd == "$DEFAULTS":
            for name, value in self._DEFAULT.items():
                self._set_param(name, value)
            return "OK rebooting"
        if cmd == "$REBOOT":
            self._stop()
            return "OK rebooting"
        if cmd == "$MOTORS" and arg:
            if arg.upper() not in ("ON", "OFF"):
                return "ERR usage: $MOTORS ON|OFF"
            self._stop()
            self.motors_on = arg.upper() == "ON"
            return "OK"
        if cmd in ("$NORTH", "$LEVEL") or cmd.startswith(("$AZ=", "$EL=")):
            azimuth = cmd[1] in "NA"
            try:
                here = float(cmd.partition("=")[2]) if "=" in cmd else 0.0
            except ValueError:
                here = 0.0                               # strtof gives 0 for text it cannot read
            if not -360.0 <= here <= 360.0:
                return "ERR bad value"
            if (azimuth and abs(self.tazu - self.azu) > 0.02) or (not azimuth and abs(self.tel - self.el) > 0.02):
                return "ERR axis moving or encoder not answering"
            if azimuth:
                self.azu = self.tazu = here % 360.0
                self.cal |= 1
                return f"OK AZ={here:.1f}"
            self.el = self.tel = here
            self.cal |= 2
            return f"OK EL={here:.1f}"
        return "ERR unknown - try $HELP"

    # -- the two protocols ----------------------------------------------------------------------
    def gs232(self, line: str) -> bytes:
        """One command (without its CR) -> the bytes the controller sends back."""
        with self._lock:
            self._touch(line)
            if line.strip().startswith("$"):
                return self._dollar(line).encode() + b"\r\n"
            cmd = line.strip().upper()
            az = int(round(self.azu % 360.0)) % 360
            el = max(0, min(180, int(round(self.el))))
            if cmd == "C2":
                return b"AZ=%03d EL=%03d\r\n" % (az, el)
            if cmd == "C":
                return b"AZ=%03d\r\n" % az
            if cmd == "B":
                return b"EL=%03d\r\n" % el
            if cmd == "S":
                self._stop()
                return b""
            if cmd in ("A", "E"):
                self._stop("az" if cmd == "A" else "el")
                return b""
            if cmd in ("R", "L", "U", "D"):
                axis, direction = {"R": ("az", 1), "L": ("az", -1), "U": ("el", 1), "D": ("el", -1)}[cmd]
                return b"" if self._jog(axis, direction) == "ok" else b"?>\r\n"
            if cmd[:1] in ("W", "M"):
                try:
                    values = [int(x) for x in cmd[1:].split()]
                except ValueError:
                    return b"?>\r\n"
                if cmd[0] == "W" and len(values) == 2 and 0 <= values[0] <= 450 and 0 <= values[1] <= 180:
                    result = self._go(float(values[0]), float(values[1]))
                elif cmd[0] == "M" and len(values) == 1 and 0 <= values[0] <= 450:
                    result = self._go(float(values[0]), None)
                else:
                    result = "bad"
                return b"" if result == "ok" else b"?>\r\n"      # silence means accepted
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
                self._stop()
                return b"RPRT 0\n"
            if cmd == "_":
                return f"OpenRotator {self.version}\n".encode()
            if cmd == "P" or cmd.startswith("P "):
                try:
                    az, el = (float(x) for x in cmd[1:].split())
                except ValueError:
                    return b"RPRT -1\n"
                return {"ok": b"RPRT 0\n", "bad": b"RPRT -1\n", "refused": b"RPRT -9\n"}[self._go(az, el)]
            return b"RPRT -1\n"

    # -- knobs for trying things out ----------------------------------------------------------------
    def simulate(self, what: str) -> None:
        with self._lock:
            if what == "stall":
                self.fault = "STALL_AZ"
                self._stop()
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

    def __init__(self, controller: SimController, boot_junk: bool = False, boot_s: float = 0.0):
        self.c = controller
        self._rx = BOOT_JUNK if boot_junk else b""
        self._tx = b""
        self._first_garbled = boot_junk      # junk left in the controller's own input spoils one command
        self._ready_at = time.monotonic() + boot_s       # still starting up: commands go unanswered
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
            if time.monotonic() < self._ready_at:
                continue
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
