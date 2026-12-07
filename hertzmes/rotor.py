"""Antenna rotator control: Yaesu GS-232A/B, Hamlib rotctld, Open Rotator, and a simulator."""

from __future__ import annotations

import queue
import re
import threading
import time

from PySide6.QtCore import QObject, Signal

from .rig.base import RigError
from .rig.transport import SerialTransport, TcpTransport, Transport, parse_hostport

ROTOR_TYPES = ["none", "sim", "gs232", "rotctld", "openrotator"]


class Rotor:
    has_elevation = True
    extended = False             # has status, faults and setup tools (see openrotator.py)
    wants_every_target = False   # send a tracking target every second rather than on a 2 degree change

    def open(self) -> None: ...
    def close(self) -> None: ...
    def position(self) -> tuple[float, float | None]: raise NotImplementedError
    def goto(self, az: float, el: float | None = None) -> None: raise NotImplementedError
    def stop(self) -> None: raise NotImplementedError


class _TransportRotor(Rotor):
    def __init__(self, open_transport):
        self._open_transport = open_transport
        self.t: Transport | None = None

    def open(self) -> None:
        self.t = self._open_transport()
        try:
            self.position()
        except RigError:
            self.close()
            raise

    def close(self) -> None:
        if self.t:
            self.t.close()
            self.t = None


class Gs232Rotor(_TransportRotor):
    """Yaesu GS-232A/B and the many controllers that emulate it (K3NG, ERC, SPID...)."""

    _AZEL = re.compile(rb"(?:AZ=|\+0)\s*(\d{3})\s*(?:EL=|\+0)\s*(\d{3})")
    _AZ = re.compile(rb"(?:AZ=|\+0)\s*(\d{3})")

    def __init__(self, open_transport):
        super().__init__(open_transport)
        self.has_elevation = True

    def _ask(self, cmd: bytes) -> bytes:
        self.t.flush_input()
        self.t.write(cmd)
        return self.t.read_until(b"\n", 0.8)

    def position(self):
        if self.has_elevation:
            m = self._AZEL.search(self._ask(b"C2\r"))
            if m:
                return float(m.group(1)), float(m.group(2))
        m = self._AZ.search(self._ask(b"C\r"))
        if not m:
            raise RigError("no reply from rotator (check port and baud rate)")
        self.has_elevation = False        # azimuth-only controller
        return float(m.group(1)), None

    def goto(self, az, el=None):
        az = int(round(az)) % 360
        if el is None or not self.has_elevation:
            self.t.write(b"M%03d\r" % az)
        else:
            self.t.write(b"W%03d %03d\r" % (az, int(round(max(0.0, min(180.0, el))))))

    def stop(self):
        self.t.write(b"S\r")


class RotctldRotor(_TransportRotor):
    def _cmd(self, line: str, nlines: int) -> list[str]:
        self.t.flush_input()
        self.t.write(line.encode() + b"\n")
        out: list[str] = []
        while len(out) < nlines:
            raw = self.t.read_until(b"\n", 1.5)
            if not raw.endswith(b"\n"):
                raise RigError("rotctld did not answer")
            s = raw.decode("ascii", "replace").strip()
            if s.startswith("RPRT"):
                if s[4:].strip() != "0":
                    raise RigError(f"rotctld error {s[4:].strip()}")
                break
            out.append(s)
        return out

    def position(self):
        try:
            az, el = self._cmd("p", 2)
            return float(az) % 360, float(el)
        except ValueError:
            raise RigError("bad position from rotctld") from None

    def goto(self, az, el=None):
        self._cmd(f"P {az % 360:.1f} {max(0.0, el or 0.0):.1f}", 0)

    def stop(self):
        self._cmd("S", 0)


class SimRotor(Rotor):
    SPEED = 12.0     # degrees per second

    def __init__(self):
        self._az, self._el = 0.0, 0.0
        self._taz, self._tel = 0.0, 0.0
        self._last = time.monotonic()

    def _advance(self):
        now = time.monotonic()
        step = self.SPEED * (now - self._last)
        self._last = now
        for cur, tgt in (("_az", self._taz), ("_el", self._tel)):
            v = getattr(self, cur)
            setattr(self, cur, tgt if abs(tgt - v) <= step else v + math_sign(tgt - v) * step)

    def position(self):
        self._advance()
        return self._az, self._el

    def goto(self, az, el=None):
        self._advance()
        self._taz = az % 360
        if el is not None:
            self._tel = max(0.0, min(90.0, el))

    def stop(self):
        self._advance()
        self._taz, self._tel = self._az, self._el


def math_sign(x: float) -> float:
    return 1.0 if x > 0 else -1.0


def build_rotor(cfg: dict) -> Rotor | None:
    kind = cfg.get("type", "none")
    if kind == "sim":
        return SimRotor()
    if kind == "gs232":
        port, baud = cfg.get("port", ""), int(cfg.get("baud") or 9600)
        if not port:
            raise RigError("no serial port set for the rotator")
        return Gs232Rotor(lambda: SerialTransport(port, baud))
    if kind == "rotctld":
        host, port = parse_hostport(cfg.get("host", ""), 4533)
        return RotctldRotor(lambda: TcpTransport(host, port))
    if kind == "openrotator":
        from . import openrotator

        return openrotator.build(cfg)
    return None


class RotorManager(QObject):
    positionChanged = Signal(float, object)      # az, el or None
    connectionChanged = Signal(bool)
    error = Signal(str)
    info = Signal(str)
    statusChanged = Signal(object)               # dict from the controller's status line ({} = none)
    toolDone = Signal(str, bool, str)            # tool name, worked, the controller's reply
    paramsChanged = Signal(object)               # dict of the controller's settings
    measureDone = Signal(object)                 # dict from openrotator.measure_axis
    netChanged = Signal(object)                  # dict from openrotator.parse_net (the controller's radio links)
    encChanged = Signal(object)                  # dict from openrotator.parse_enc, or {"error": words}
    telemetryChanged = Signal(object)            # rotor_tlm.Telemetry from a V2 controller; None when it stops
    fwProgress = Signal(float, str)              # an update over the link: fraction done, what is happening
    passChanged = Signal(bool)                   # a satellite pass is being tracked

    def __init__(self, parent=None):
        super().__init__(parent)
        self.connected = False
        self.az, self.el = 0.0, None
        # how far the controller's idea of north is from true north, degrees: true bearing =
        # what the controller says + this. Found by pointing at a transmitter whose bearing is
        # known (ROTOR page > FIND DIRECTION > SET TRUE NORTH). 0 leaves everything as it was.
        self.correction = 0.0
        self._rotor: Rotor | None = None
        # extras for controllers that report status (Open Rotator)
        self.extended = False
        self.wants_every_target = False
        self.simulated = False
        self.status: dict = {}
        self.version = ""                # as reported by the controller
        self.firmware_note = ""          # set when the controller's firmware is older than the bundled one
        self.pass_active = False
        self._stat_at = 0.0
        self._stat_due = False
        self._stat_every = 5.0
        self.can_jog = False
        self.params: dict = {}
        self.net: dict = {}
        self.fw_cancel = False           # set by the tools window to abandon an update over the link
        # a V2 controller's telemetry (GPS, heading, battery): pushed on its port 4534 when the
        # link is a network one, asked for with $TLM on the control link otherwise
        self.tlm = None
        self.has_telemetry = False
        self._tlm_at = 0.0
        self._tlm_every = 1.0
        self._tlm_fails = 0
        self._tlm_pushed = 0.0
        self._tlm_reader = None
        self._refusal = ("", 0.0)
        self._battery_warned = False
        self._q: queue.Queue = queue.Queue()
        self._stop = False
        self._fails = 0
        self._thread = threading.Thread(target=self._run, name="rotor", daemon=True)
        self._thread.start()

    def connect_rotor(self, cfg: dict) -> None:
        self._q.put(lambda: self._connect(dict(cfg)))

    def disconnect_rotor(self) -> None:
        self._q.put(self._disconnect)

    def goto(self, az: float, el: float | None = None) -> None:
        self._q.put(lambda: self._goto(az, el))

    def _goto(self, az: float, el: float | None) -> None:
        from .openrotator import Refused, refusal_reason

        try:
            self._need().goto((az - self.correction) % 360.0 if self.correction else az, el)
        except Refused:
            # say why, in the operator's words, instead of failing silently; a tracking pass
            # repeats its target every second, so the same reason is shown once in a while
            reason = refusal_reason(self._read_status() or {})
            now = time.monotonic()
            if (reason, True) != (self._refusal[0], now - self._refusal[1] < 15.0):
                self._refusal = (reason, now)
                self.error.emit(reason)

    def tool(self, name: str, arg=None) -> None:
        """Run one of the controller's setup commands: clear_fault, set_north (arg: bearing),
        set_level, motors (arg: True/False). The outcome arrives as toolDone."""
        self._q.put(lambda: self._tool(name, arg))

    def _tool(self, name: str, arg) -> None:
        from . import openrotator

        rotor = self._need()
        if not rotor.extended:
            raise RigError("this rotator has no setup commands")
        if name == "jog_stop":                   # stopping is always allowed
            rotor.jog_stop(arg or "")
            self._read_status()
            return
        if name == "enc":                        # only a question: allowed during a pass, and never a banner
            try:
                self.encChanged.emit(rotor.encoders())
            except RigError as e:
                self.encChanged.emit({"error": str(e)})
            return
        if self.pass_active:
            raise RigError("not while a satellite pass is being tracked")
        if name == "jog":
            try:
                rotor.jog(*arg)
            except openrotator.Refused:
                self.error.emit(openrotator.refusal_reason(self._read_status() or {}))
            return
        if name == "params":
            self.params = rotor.params()
            self.paramsChanged.emit(dict(self.params))
            return
        if name == "apply":                      # several settings at once (limit presets)
            try:
                problems = rotor.apply(dict(arg))
            except RigError as e:
                self.toolDone.emit(name, False, str(e))
                raise
            self.params = rotor.params()
            self.paramsChanged.emit(dict(self.params))
            if problems and openrotator.version_older(self.version, openrotator.SMALL_TRAVEL_FROM):
                problems.append("This controller's firmware is older than "
                                f"{openrotator.SMALL_TRAVEL_FROM}, which is needed for small travel limits and "
                                "for ignoring the encoders: load the included firmware (FIRMWARE tab).")
            self.toolDone.emit(name, not problems, "settings stored" if not problems else "; ".join(problems))
            self._read_status()
            return
        if name == "net":
            self.net = rotor.network()
            self.netChanged.emit(dict(self.net))
            return
        if name == "scan":                       # a V2 controller looks at its own sensors
            try:
                lines = rotor.scan()
            except RigError as e:
                self.toolDone.emit(name, False, str(e))
                raise
            self.toolDone.emit(name, not lines[-1].startswith("ERR"), "\n".join(lines))
            return
        if name == "fw_update":
            self._fw_update(rotor)
            return
        if name == "measure":
            try:
                result = openrotator.measure_axis(rotor, arg, on_status=self._measure_status)
            except RigError as e:
                self.toolDone.emit(name, False, str(e))
                raise
            finally:
                self._read_status()
            self.measureDone.emit(result)
            return
        call = {"clear_fault": rotor.clear_fault, "set_level": rotor.set_level,
                "set_north": lambda: rotor.set_north(arg), "motors": lambda: rotor.motors(bool(arg)),
                "set_param": lambda: rotor.set_param(*arg), "reboot": rotor.reboot,
                "defaults": rotor.defaults, "wifi_off": rotor.wifi_off,
                "wifi_own": lambda: rotor.wifi_own(arg or ""), "wifi_join": lambda: rotor.wifi_join(*arg),
                "bluetooth": lambda: rotor.bluetooth(bool(arg))}[name]
        try:
            reply = call()
        except RigError as e:
            self.toolDone.emit(name, False, str(e))
            raise
        ok = reply.upper().startswith("OK")
        if not ok:
            self.error.emit(reply)               # "ERR ..." is shown exactly as the controller sent it
        self.toolDone.emit(name, ok, reply)
        if name in ("reboot", "defaults"):
            time.sleep(1.5)                      # it is restarting; the next poll finds it again
        if name in ("set_param", "defaults"):
            try:
                self.params = rotor.params()
                self.paramsChanged.emit(dict(self.params))
            except RigError:
                pass
        if name in ("wifi_off", "wifi_own", "wifi_join", "bluetooth", "reboot"):
            try:
                self.net = rotor.network()
                self.netChanged.emit(dict(self.net))
            except RigError:
                pass
        self._read_status()

    def _fw_update(self, rotor) -> None:
        """Send the firmware that ships with Hertzmes over the link the rotator is connected by."""
        from . import fwloader, openrotator

        manager = self

        class Rep(fwloader.Reporter):
            last = ""

            def step(self, text):
                self.last = text
                manager.fwProgress.emit(-1.0, text)

            def progress(self, fraction):
                manager.fwProgress.emit(float(fraction), self.last)

        self.fw_cancel = False
        try:
            board = openrotator.family(self.version)
            image = fwloader.load_image(family=board)        # only ever this board's own firmware
            if image.family != board:
                raise fwloader.LoaderError(f"The ready-built firmware found is for another board "
                                           f"({image.version}); this controller runs {self.version}.")
            fwloader.update_over_link(rotor, image, Rep(), cancelled=lambda: self.fw_cancel)
        except fwloader.LoaderError as e:
            self.toolDone.emit("fw_update", False, str(e))
            self.error.emit(str(e))
            self._read_status()
            return
        # it is restarting: a USB link answers again in a few seconds, a radio link has dropped
        version = ""
        for _ in range(8):
            time.sleep(1.0)
            try:
                version = rotor.version()
                break
            except RigError:
                continue
        if version:
            self.version = version
            self.firmware_note = openrotator.notice_for(version)
            self.toolDone.emit("fw_update", True, f"Updated. The controller restarted and is running {version}.")
            self._read_status()
            return
        self.toolDone.emit("fw_update", True, f"Firmware {image.version} was sent and accepted. The link dropped "
                           "when the controller restarted: press CONNECT again in SETUP > ROTATOR.")
        self._disconnect()

    def _measure_status(self, st: dict) -> None:
        """Status read during a measurement: show it, and keep the position display alive."""
        from .openrotator import stat_number

        self.status = st
        self.statusChanged.emit(st)
        az, el = stat_number(st, "AZ"), stat_number(st, "EL")
        if az is not None:
            if self.correction:
                az = (az + self.correction) % 360.0
            self.az, self.el = az, el
            self.positionChanged.emit(az, el)

    def set_status_interval(self, seconds: float) -> None:
        """How often an extended controller is asked for its status (5 s normally; the setup
        tools ask for 1 s while they are open so the readout is live)."""
        self._stat_every = max(0.5, float(seconds))

    def simulate(self, what: str) -> None:
        """Simulated controller only: cause a fault, a low battery, lost calibration..."""
        def job():
            sim = getattr(self._need(), "sim", None)
            if sim is not None:
                sim.simulate(what)
                self._read_status()
        self._q.put(job)

    def set_pass_active(self, on: bool) -> None:
        if on != self.pass_active:
            self.pass_active = on
            self.passChanged.emit(on)

    def _read_status(self) -> dict | None:
        """Ask an extended controller how it is. None if it did not answer."""
        from .openrotator import LOW_BATTERY_V, NO_BATTERY_SENSE_V, stat_number

        rotor = self._rotor
        if rotor is None or not rotor.extended:
            return None
        self._stat_at, self._stat_due = time.monotonic(), False
        try:
            st = rotor.status()
        except RigError:
            return None
        self.status = st
        self.statusChanged.emit(st)
        batt = stat_number(st, "BATT")
        if batt is not None:
            # a controller with no battery sense wire reads a volt or less: that is not a flat battery
            if NO_BATTERY_SENSE_V <= batt < LOW_BATTERY_V and not self._battery_warned:
                self._battery_warned = True
                self.error.emit(f"Rotator battery is low: {batt:.1f} V.")
            elif batt >= LOW_BATTERY_V + 0.3:
                self._battery_warned = False
        return st

    def stop(self) -> None:
        self._q.put(lambda: self._need().stop())

    def shutdown(self) -> None:
        if self._stop:
            return
        self._q.put(self._disconnect)
        self._q.put(lambda: setattr(self, "_stop", True))
        self._thread.join(timeout=3)

    def _need(self) -> Rotor:
        if not self._rotor:
            raise RigError("no rotator connected")
        return self._rotor

    def _connect(self, cfg: dict) -> None:
        self._disconnect()
        rotor = build_rotor(cfg)
        if rotor is None:
            return
        rotor.open()
        self._rotor, self._fails = rotor, 0
        self.extended, self.wants_every_target = rotor.extended, rotor.wants_every_target
        self.can_jog = bool(getattr(rotor, "can_jog", False))
        self.params = {}
        self.simulated = getattr(rotor, "sim", None) is not None
        self.status, self.version, self.firmware_note = {}, "", ""
        self._battery_warned, self._refusal = False, ("", 0.0)
        if rotor.extended:
            from . import openrotator

            try:
                self.version = rotor.version()
            except RigError:
                self.version = ""                # an odd reply here is no reason to refuse the link
            self.firmware_note = openrotator.notice_for(self.version)
            if openrotator.parse_version(self.version) and not openrotator.version_older(
                    self.version, openrotator.TELEMETRY_FROM):
                self._start_telemetry(cfg)
        self.connected = True
        self.connectionChanged.emit(True)
        if rotor.extended:
            self._read_status()
            if self.firmware_note:
                self.info.emit(self.firmware_note)

    def _start_telemetry(self, cfg: dict) -> None:
        from . import openrotator, rotor_tlm
        from .rig.transport import parse_hostport

        link = cfg.get("or_link", "usb")
        self.has_telemetry = True
        self._tlm_every = 3.0 if link == "usb" else 1.0      # a line takes over half a second at 9600 baud
        self._tlm_at, self._tlm_fails = 0.0, 0
        if link in openrotator.NETWORK_LINKS:
            host, _ = parse_hostport(cfg.get(f"or_host_{link}") or openrotator.DEFAULT_HOSTS[link], 4533)
            port = int(cfg.get("or_tlm_port") or openrotator.TELEMETRY_PORT)
            self._tlm_pushed = time.monotonic()              # give the port three seconds before asking instead
            self._tlm_reader = rotor_tlm.TlmReader(host, port, on_tlm=self._tlm_line)
            self._tlm_reader.start()

    def _tlm_line(self, tlm) -> None:
        """A line pushed on the telemetry port (called from the reader's thread)."""
        self._tlm_pushed = time.monotonic()
        self.tlm = tlm
        self.telemetryChanged.emit(tlm)

    def _read_tlm(self) -> None:
        self._tlm_at = time.monotonic()
        try:
            tlm = self._rotor.telemetry()
        except RigError:
            self._tlm_fails += 1
            if self._tlm_fails == 3 and self.tlm is not None:
                self.tlm = None
                self.telemetryChanged.emit(None)
            return
        self._tlm_fails = 0
        self.tlm = tlm
        self.telemetryChanged.emit(tlm)

    def _disconnect(self) -> None:
        if self._tlm_reader is not None:
            self._tlm_reader.stop()
            self._tlm_reader = None
        self.has_telemetry = False
        if self.tlm is not None:
            self.tlm = None
            self.telemetryChanged.emit(None)
        if self._rotor:
            try:
                self._rotor.stop()
            except Exception:
                pass
            try:
                self._rotor.close()
            except Exception:
                pass
            self._rotor = None
        self.extended = self.wants_every_target = self.simulated = self.can_jog = False
        self._stat_every = 5.0
        if self.status:
            self.status = {}
            self.statusChanged.emit({})
        if self.connected:
            self.connected = False
            self.connectionChanged.emit(False)

    def _run(self) -> None:
        last = 0.0
        while not self._stop:
            try:
                job = self._q.get(timeout=0.5)
            except queue.Empty:
                job = None
            if job:
                try:
                    job()
                except RigError as e:
                    self.error.emit(str(e))
                except Exception as e:
                    self.error.emit(f"internal error: {e!r}")
            if self._rotor and time.monotonic() - last >= 0.5:
                last = time.monotonic()
                try:
                    self.az, self.el = self._rotor.position()
                    if self.correction:
                        self.az = (self.az + self.correction) % 360.0
                    self._fails = 0
                    self.positionChanged.emit(self.az, self.el)
                except RigError as e:
                    self._fails += 1
                    if self._fails >= 4:
                        self.error.emit(f"Lost contact with rotator: {e}")
                        self._disconnect()
            if self._rotor and self.has_telemetry and time.monotonic() - self._tlm_at >= self._tlm_every \
                    and time.monotonic() - self._tlm_pushed > 3.0:
                self._read_tlm()
            # status is asked for far less often than position, and straight after a refusal
            if self._rotor and self._rotor.extended and (
                    self._stat_due or time.monotonic() - self._stat_at >= self._stat_every):
                self._read_status()
