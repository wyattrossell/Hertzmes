"""Open Rotator: the ESP32-based OpenRotator controller.

The controller speaks the two protocols Hertzmes already has (GS-232 over USB or
Bluetooth serial, Hamlib rotctld over WiFi or Ethernet), so the drivers here are
thin layers over those backends. What they add: the controller's start-up quirks,
noticing a refused target, the "$" setup and status commands, and the firmware
version check.

The controller turns through north and unwinds its cable by itself, so nothing
here wraps or flips a bearing: the true azimuth (0-359) is sent as it is.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

from .rig.base import RigError
from .rotor import Gs232Rotor, RotctldRotor

LINKS = ["usb", "bt", "wifi", "eth", "sim"]
LINK_LABELS = {"usb": "USB cable", "bt": "Bluetooth", "wifi": "WiFi", "eth": "Ethernet cable",
               "sim": "Simulated controller"}
SERIAL_LINKS = ("usb", "bt")
NETWORK_LINKS = ("wifi", "eth")
DEFAULT_HOSTS = {"wifi": "192.168.4.1:4533", "eth": "169.254.45.33:4533"}
LINK_HELP = {
    "usb": "USB: pick the controller's COM port (9600 baud). It restarts when the port opens, "
           "so connecting takes about 2 seconds.",
    "bt": "Bluetooth: pair the controller in Windows first, then pick its OUTGOING "
          "\"Standard Serial over Bluetooth link\" COM port.",
    "wifi": "WiFi: join the controller's own network first. Its name is Rotator-XXXX and the "
            "default password is 12345678.",
    "eth": "Ethernet: one cable straight from this computer to the controller, with the "
           "computer's adapter left on automatic addressing.",
    "sim": "A pretend controller inside Hertzmes, for trying the screens with no hardware.",
}
BAUD = 9600
SETTLE_S = 2.0               # the ESP32 restarts when a serial port opens; wait, then discard its boot text
LOW_BATTERY_V = 10.5
STATUS_INTERVAL_S = 5.0
FIRMWARE_FILE = Path("firmware") / "OpenRotator" / "OpenRotator.ino"


class Refused(RigError):
    """The controller understood the target and would not act on it."""


# ---- status ---------------------------------------------------------------------------
def parse_stat(line: str) -> dict[str, str]:
    """KEY=value pairs from a $STAT line. Anything that is not a pair is ignored."""
    out: dict[str, str] = {}
    for token in line.split():
        key, sep, value = token.partition("=")
        if sep and key:
            out[key.upper()] = value
    return out


def stat_number(stat: dict, key: str) -> float | None:
    """A numeric field such as BATT=12.2V or AZU=420.5 (None if absent or not a number)."""
    m = re.match(r"\s*([-+]?\d+(?:\.\d+)?)", stat.get(key, ""))
    return float(m.group(1)) if m else None


def refusal_reason(stat: dict) -> str:
    """Why a target was refused, in the operator's words."""
    fault = stat.get("FAULT", "NONE").upper()
    state = stat.get("STATE", "").upper()
    if fault != "NONE":
        return f"Rotator fault: {fault}. Clear the obstruction, then press Clear Fault."
    if state == "NOPOWER":
        return "Rotator battery low or 12 V disconnected."
    if state == "MOTORSOFF":
        return "Rotator motors are off."
    if "CAL" in stat and stat["CAL"] != "3":
        return "Rotator not calibrated. Set north and level."
    return f"The rotator refused that target (state {state or 'unknown'})."


def describe(stat: dict) -> str:
    """One line for the rotator panel."""
    if not stat:
        return ""
    parts = [f"State {stat.get('STATE', '?')}", f"Fault {stat.get('FAULT', '?')}"]
    batt = stat_number(stat, "BATT")
    if batt is not None:
        parts.append(f"Battery {batt:.1f} V")
    azu = stat_number(stat, "AZU")
    if azu is not None:
        parts.append(f"Cable azimuth {azu:.1f}°")
    return "   ".join(parts)


# ---- firmware version -------------------------------------------------------------------
def parse_version(text: str) -> tuple[int, ...] | None:
    """(1, 0, 0) from "OpenRotator 1.0.0" or "1.0.0". Fields are compared as numbers."""
    m = re.search(r"(\d+(?:\.\d+)*)", text or "")
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def version_older(controller: str, bundled: str) -> bool:
    a, b = parse_version(controller), parse_version(bundled)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) < b + (0,) * (n - len(b))


def firmware_path() -> Path:
    """Where the firmware shipped with Hertzmes is (it may not exist)."""
    roots = [Path(__file__).resolve().parent.parent]
    if getattr(sys, "_MEIPASS", None):                   # packaged with PyInstaller
        roots.insert(0, Path(sys._MEIPASS))
    for root in roots:
        if (root / FIRMWARE_FILE).is_file():
            return root / FIRMWARE_FILE
    return roots[-1] / FIRMWARE_FILE


def bundled_version(path: Path | None = None) -> str | None:
    """The version in the bundled firmware's  #define FW_VERSION "x.y.z"  line."""
    try:
        text = (path or firmware_path()).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r'^\s*#\s*define\s+FW_VERSION\s+"([^"]+)"', text, re.M)
    return m.group(1) if m else None


def firmware_notice(controller: str, bundled: str | None, path: Path | None = None) -> str:
    """Text for the operator when the controller runs older firmware than is bundled, else ""."""
    if not bundled or not version_older(controller, bundled):
        return ""
    shown = ".".join(str(p) for p in parse_version(controller))
    return (f"The rotator runs firmware {shown}; Hertzmes includes {bundled}. To update, open "
            f"{path or firmware_path()} in the Arduino IDE and upload it to the controller.")


# ---- the "$" commands, shared by both links -----------------------------------------------
class _Extras:
    extended = True                  # RotorManager polls status and offers the tools
    wants_every_target = True        # send the true bearing every second; the controller does the rest
    el_max = 90.0

    def _dollar(self, cmd: str) -> str:
        raise NotImplementedError

    def status(self) -> dict[str, str]:
        return parse_stat(self._dollar("$STAT"))

    def clear_fault(self) -> str:
        return self._dollar("$CLEAR")

    def set_north(self, bearing: int) -> str:
        if not 0 <= int(bearing) <= 359:
            raise RigError("bearing must be 0 to 359")
        return self._dollar(f"$AZ={int(bearing)}")

    def set_level(self) -> str:
        return self._dollar("$LEVEL")

    def motors(self, on: bool) -> str:
        return self._dollar("$MOTORS ON" if on else "$MOTORS OFF")

    def _target(self, az: float, el: float | None) -> tuple[float, float]:
        """Azimuth 0-359.9 as given; an azimuth-only move keeps the elevation where it is."""
        if el is None:
            el = getattr(self, "_el_target", None)
            if el is None:
                el = self.position()[1] or 0.0
        self._el_target = max(0.0, min(self.el_max, float(el)))
        return float(az) % 360.0, self._el_target


class OpenRotatorSerial(_Extras, Gs232Rotor):
    """USB and Bluetooth: GS-232. Commands end in CR, replies in CR LF."""

    def __init__(self, open_transport, settle: float = SETTLE_S, sleep=time.sleep):
        super().__init__(open_transport)
        self._settle, self._sleep = settle, sleep

    def open(self) -> None:
        self.t = self._open_transport()
        try:
            if self._settle:
                self._sleep(self._settle)        # boot loader output finishes arriving...
            self.t.flush_input()                 # ...and is thrown away before the first command
            self.position()
        except RigError:
            self.close()
            raise

    def position(self):
        for _ in range(2):                       # a junk line ("?>") is discarded and asked again
            m = self._AZEL.search(self._ask(b"C2\r"))
            if m:
                return float(m.group(1)) % 360.0, float(m.group(2))
        raise RigError("no position from the rotator (check the port; is it the Open Rotator?)")

    def goto(self, az, el=None):
        az, el = self._target(az, el)
        self.t.flush_input()
        self.t.write(b"W%03d %03d\r" % (int(round(az)) % 360, int(round(el))))
        if b"?>" in self.t.read_until(b"\n", 0.2):       # silence means accepted
            raise Refused("the rotator refused that target")

    def _dollar(self, cmd: str) -> str:
        for _ in range(2):
            reply = self._ask(cmd.encode("ascii") + b"\r").decode("ascii", "replace").strip()
            if reply and reply != "?>":
                return reply
        raise RigError(f"no answer to {cmd}")

    def version(self) -> str:
        reply = self._dollar("$VER")
        if parse_version(reply) is None:
            raise RigError(f"unexpected version reply: {reply!r}")
        return reply


class OpenRotatorTcp(_Extras, RotctldRotor):
    """WiFi and Ethernet: Hamlib rotctld. Commands end in LF."""

    def _line(self, cmd: str, timeout: float = 1.5) -> str:
        self.t.flush_input()
        self.t.write(cmd.encode("ascii") + b"\n")
        raw = self.t.read_until(b"\n", timeout)
        if not raw.endswith(b"\n"):
            raise RigError("the rotator did not answer")
        return raw.decode("ascii", "replace").strip()

    def position(self):
        last: RigError | None = None
        for _ in range(2):
            try:
                az, el = super().position()
                return az % 360.0, el
            except RigError as e:
                last = e
        raise last

    def goto(self, az, el=None):
        az, el = self._target(az, el)
        az = round(az, 1) % 360.0                # 359.96 must not go out as 360.0
        reply = self._line(f"P {az:.1f} {el:.1f}")
        if reply == "RPRT 0":
            return
        if reply == "RPRT -9":
            raise Refused("the rotator refused that target")
        if reply == "RPRT -1":
            raise RigError(f"the rotator rejected the position {az:.1f} / {el:.1f}")
        raise RigError(f"unexpected reply from the rotator: {reply!r}")

    def stop(self):
        reply = self._line("S")
        if reply != "RPRT 0":
            raise RigError(f"unexpected reply to stop: {reply!r}")

    def _dollar(self, cmd: str) -> str:
        reply = self._line(cmd)
        if not reply or reply.startswith("RPRT"):
            raise RigError(f"no answer to {cmd}")
        return reply

    def version(self) -> str:
        reply = self._line("_")
        if parse_version(reply) is None:
            raise RigError(f"unexpected version reply: {reply!r}")
        return reply


def build(cfg: dict):
    """The right backend for the chosen link (cfg is the "rotor" setting)."""
    from .rig.transport import SerialTransport, TcpTransport, parse_hostport

    link = cfg.get("or_link", "usb")
    if link in SERIAL_LINKS:
        port = cfg.get(f"or_port_{link}", "")
        if not port:
            raise RigError("no COM port chosen for the Open Rotator")
        return OpenRotatorSerial(lambda: SerialTransport(port, BAUD))
    if link in NETWORK_LINKS:
        host, port = parse_hostport(cfg.get(f"or_host_{link}") or DEFAULT_HOSTS[link], 4533)
        return OpenRotatorTcp(lambda: TcpTransport(host, port))
    if link == "sim":
        from .openrotator_sim import SimController, SimSerial

        controller = SimController()
        rotor = OpenRotatorSerial(lambda: SimSerial(controller), settle=0.0)
        rotor.sim = controller
        return rotor
    raise RigError(f"unknown Open Rotator link {link!r}")
