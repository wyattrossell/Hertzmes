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

LINKS = ["usb", "bt", "wifi", "eth", "sim", "sim2"]
LINK_LABELS = {"usb": "USB cable", "bt": "Bluetooth", "wifi": "WiFi", "eth": "Ethernet cable",
               "sim": "Simulated controller", "sim2": "Simulated V2 controller"}
SERIAL_LINKS = ("usb", "bt")
NETWORK_LINKS = ("wifi", "eth")
DEFAULT_HOSTS = {"wifi": "192.168.4.1:4533", "eth": "169.254.45.33:4533"}
LINK_HELP = {
    "usb": "USB: pick the controller's COM port (9600 baud). It restarts when the port opens, "
           "so connecting takes about 2 seconds.",
    "bt": "Bluetooth: pair the controller in Windows first, then pick its OUTGOING "
          "\"Standard Serial over Bluetooth link\" COM port. Needs firmware 1.2.0 or later "
          "(the included build has Bluetooth).",
    "wifi": "WiFi: either join the controller's own network (its name is Rotator-XXXX, the default "
            "password is 12345678, the address 192.168.4.1:4533), or have the controller join your "
            "router (ROTATOR TOOLS > NETWORK, over USB or Bluetooth) and put the address it shows "
            "here. Needs firmware 1.2.0 or later.",
    "eth": "Ethernet: one cable straight from this computer to the controller, with the "
           "computer's adapter left on automatic addressing. Needs a W5500 module and firmware "
           "built with Ethernet on (the included build has USB, Bluetooth and WiFi).",
    "sim": "A pretend controller inside Hertzmes, for trying the screens with no hardware.",
    "sim2": "A pretend V2 controller (the carrier board with GPS, heading sensor and battery monitor), "
            "for trying its screens with no hardware. Its GPS says it is in London, Kentucky.",
}
BAUD = 9600
SETTLE_S = 2.0               # the ESP32 restarts when a serial port opens; wait, then discard its boot text
OPEN_TRIES = 3               # position requests at connect (each waits up to 1.6 s for an answer)
LOW_BATTERY_V = 10.5
NO_BATTERY_SENSE_V = 3.0     # a reading this low is a floating pin: the build has no battery sense wire
STATUS_INTERVAL_S = 5.0
FIRMWARE_FILE = Path("firmware") / "OpenRotator" / "OpenRotator.ino"
# Two boards, two firmwares. The first number of the version a controller reports says which
# it is: 1.x = the first build (AS5600 encoders), 2.x = the V2 carrier board (MT6701 encoders,
# GPS, IMU, battery monitor, telemetry). Neither is ever offered the other's firmware.
FIRMWARE_FILES = {1: FIRMWARE_FILE, 2: Path("firmware") / "OpenRotatorV2" / "OpenRotatorV2.ino"}
BOARD_NAMES = {1: "V1 build (AS5600 encoders)", 2: "V2 carrier board (MT6701, GPS, IMU, battery)"}
TELEMETRY_FROM = "2.0.0"     # firmware with $TLM and the telemetry port
TELEMETRY_PORT = 4534


# The controller's settings ($GET / $SET), in its own order, with what each one is for.
PARAM_HELP = {
    "az_spd": "azimuth: motor steps per degree of antenna movement",
    "el_spd": "elevation: motor steps per degree of antenna movement",
    "az_mdir": "azimuth motor direction (1 or -1)",
    "el_mdir": "elevation motor direction (1 or -1)",
    "az_edir": "azimuth encoder direction (1 or -1)",
    "el_edir": "elevation encoder direction (1 or -1)",
    "az_zero": "azimuth encoder reading at north (set by SET NORTH)",
    "el_zero": "elevation encoder reading when level (set by SET LEVEL)",
    "az_vmax": "azimuth top speed, degrees per second",
    "el_vmax": "elevation top speed, degrees per second",
    "az_min": "azimuth travel: lowest unwound bearing, degrees",
    "az_max": "azimuth travel: highest unwound bearing, degrees",
    "el_min": "elevation travel: lowest angle, degrees",
    "el_max": "elevation travel: highest angle, degrees",
    "accel": "acceleration, degrees per second squared",
    "jog_v": "jog speed, degrees per second",
    "stall_deg": "encoder-versus-motor error that counts as a stall, degrees",
    "timeout_s": "stop if no command arrives for this many seconds",
    "batt_min": "volts below which the motors are held off (0 = no check, for bench work)",
    "cal": "calibration done: 1 azimuth, 2 elevation, 3 both",
    "enc_check": "encoders used: 1 both, 0 neither (bench, open loop), 2 azimuth only, 3 elevation only",
}
# What the V2 carrier board's firmware (2.x) has besides (it has no batt_min).
PARAM_HELP_V2 = {
    "batt_warn": "battery: warn below this many volts",
    "batt_cut": "battery: cut the motors off below this many volts (0 = never)",
    "batt_hyst": "battery: volts above a limit before its state is given up again",
    "batt_full": "battery: volts taken as 100 percent for the charge estimate",
    "batt_empty": "battery: volts taken as 0 percent for the charge estimate",
    "batt_sign": "battery current: 1 or -1, whichever makes charging read positive",
    "batt_mohm": "battery pack resistance in milliohms, to steady the charge estimate under load (0 = not used)",
    "shunt_mohm": "the current shunt, milliohms",
    "hdg_off": "heading: degrees added to the heading sensor's reading (how it sits on the base)",
    "hdg_dir": "heading: 1 or -1, which way round the sensor counts",
    "gps_baud": "GPS receiver's baud rate",
    "led_bright": "status light brightness, 0 to 255",
    "led_idle": "status light colour when idle (#RRGGBB)",
    "led_client": "status light colour when a program is connected (#RRGGBB)",
    "led_low": "status light colour when the battery is low (#RRGGBB)",
    "led_fault": "status light colour when something is wrong (#RRGGBB)",
}
PARAM_WORDS = {**PARAM_HELP, **PARAM_HELP_V2}        # every setting either firmware has, with what it is for
COLOUR_PARAMS = ("led_idle", "led_client", "led_low", "led_fault")       # whole numbers that are 0xRRGGBB
ENC_CHECK_WORDS = {0: "IGNORED", 1: "USED", 2: "AZIMUTH ONLY", 3: "ELEVATION ONLY"}
# Settings for seeing a half-built rotator turn: a little travel, slowly. And the normal ones.
BENCH_LIMITS = {"az_min": -20.0, "az_max": 20.0, "el_min": 0.0, "el_max": 20.0,
                "az_vmax": 6.0, "el_vmax": 6.0, "jog_v": 3.0}
NORMAL_LIMITS = {"az_max": 540.0, "az_min": -180.0, "el_max": 90.0, "el_min": 0.0,
                 "az_vmax": 30.0, "el_vmax": 15.0, "jog_v": 6.0}
SMALL_TRAVEL_FROM = "1.1.1"  # firmware that accepts azimuth travel under a full turn, and enc_check
LINK_UPDATE_FROM = "1.2.0"   # firmware that takes a new program over any link ($FW), and one-axis enc_check
SENSORS_FROM = "1.2.1"       # firmware with $ENC: what each angle sensor says about its magnet
MEASURE_STALL_DEG = 400.0    # stall detection out of the way while a measurement compares motor and encoder
STALL_OFF_ABOVE = 45.0       # a stall_deg this large means detection is effectively off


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
        parts.append(f"Battery {batt:.1f} V" if batt >= NO_BATTERY_SENSE_V else "Battery not measured")
    azu = stat_number(stat, "AZU")
    if azu is not None:
        parts.append(f"Cable azimuth {azu:.1f}°")
    return "   ".join(parts)


# ---- the angle sensors themselves ($ENC) ------------------------------------------------
# The AS5600's status bits, as the controller passes them on.
ENC_DETECTED, ENC_WEAK, ENC_STRONG = 0x20, 0x10, 0x08
ENC_GAIN_MAX = 128                   # the chip's gain on 3.3 V runs 0 to 128; at either end it has run out
ENC_GAIN_GOOD = (32, 96)             # "about the middle" (my choice of band)
ENC_CENTRED = 1.15                   # field strength may change this much round the turn and still count as centred
AXIS_NAMES = {"az": "AZIMUTH", "el": "ELEVATION"}


def parse_enc(line: str) -> dict:
    """What $ENC says, as {"az": {...}, "el": {...}}; each axis has ok, and if it answered
    raw (degrees), status, gain and field. {} if the line is not an $ENC answer."""
    words = line.split()
    if not words or words[0] != "ENC":
        return {}
    out: dict = {}
    axis = None
    for word in words[1:]:
        if word in ("AZ", "EL"):
            axis = word.lower()
            out[axis] = {"ok": False}
            continue
        key, sep, value = word.partition("=")
        if axis is None or not sep:
            continue
        try:
            if key == "raw":
                if value != "ERR":
                    out[axis]["raw"] = float(value)
                    out[axis]["ok"] = True
            elif key == "st":
                out[axis]["status"] = int(value, 16)
            elif key == "agc":
                out[axis]["gain"] = int(value)
            elif key == "mag":
                out[axis]["field"] = int(value)
        except ValueError:
            out[axis]["ok"] = False
    for reading in out.values():
        if reading.get("ok") and not {"status", "gain", "field"} & set(reading):
            reading["plain"] = True          # a V2 controller's MT6701: the angle and nothing about the magnet
        elif not {"raw", "status", "gain", "field"} <= set(reading):
            reading["ok"] = False
    return out if "az" in out and "el" in out else {}


def enc_verdict(reading: dict) -> tuple[str, str, str]:
    """(word, kind, what to do) for one sensor. kind is "good", "warn" or "bad"."""
    if not reading or not reading.get("ok"):
        return ("NOT ANSWERING", "bad", "The controller cannot read this sensor at all: check its four wires "
                                        "(power, ground, SDA, SCL).")
    if reading.get("plain"):
        return ("ANSWERING", "good", "This kind of sensor (MT6701) reports its angle and nothing about its magnet. "
                                     "Turn the axis a whole turn: the angle should go round evenly, with no jumps.")
    status, gain = reading["status"], reading["gain"]
    if status & ENC_STRONG or gain <= 0:
        return "TOO STRONG", "bad", "The magnet is too close to the chip: open the gap."
    if not status & ENC_DETECTED:
        return ("NO MAGNET", "bad", "The chip sees no usable magnet: bring the magnet closer and over the "
                                    "middle of the chip. The controller raises an encoder fault like this.")
    if status & ENC_WEAK or gain >= ENC_GAIN_MAX:
        return ("TOO WEAK", "warn", "A magnet is seen but the chip is at full gain: bring the magnet closer "
                                    "(0.5 to 3 mm from the chip's face) or use a stronger one.")
    if not ENC_GAIN_GOOD[0] <= gain <= ENC_GAIN_GOOD[1]:
        way = "a little closer" if gain > ENC_GAIN_GOOD[1] else "a little further away"
        return "USABLE", "warn", f"It works, with little in hand: the magnet could be {way}."
    return "GOOD", "good", "Strength is right. Turn the axis a whole turn to see whether it is centred."


class EncWatch:
    """One sensor followed while its axis is turned: how much the field strength changes
    round the turn says how well the magnet is centred over the chip."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.lo = self.hi = None
        self.turned = 0.0            # degrees of sensor angle swept so far (either way, added up)
        self._last = None
        self.worst = "good"

    def add(self, reading: dict) -> None:
        if not reading or not reading.get("ok"):
            self.worst = "bad"
            return
        field, raw = reading.get("field"), reading["raw"]
        self.plain = field is None
        if field is not None:
            self.lo = field if self.lo is None else min(self.lo, field)
            self.hi = field if self.hi is None else max(self.hi, field)
        if self._last is not None:
            step = abs((raw - self._last + 180.0) % 360.0 - 180.0)
            if step > 0.3:                       # not the last digit flickering at rest
                self.turned += step
        self._last = raw
        kind = enc_verdict(reading)[1]
        if kind == "bad" or (kind == "warn" and self.worst == "good"):
            self.worst = kind

    @property
    def ratio(self) -> float | None:
        if not self.lo or self.hi is None:
            return None
        return self.hi / self.lo

    def text(self) -> str:
        """One line on centring."""
        if getattr(self, "plain", False):
            if self.turned < 350.0:
                return f"Turn this axis one whole turn ({self.turned:.0f}° of sensor angle seen so far)."
            return "A whole turn seen: the angle went all the way round."
        if self.lo is None:
            return "No reading yet."
        seen = f"field strength {self.lo} to {self.hi}"
        if self.turned < 350.0:
            return (f"Turn this axis one whole turn to judge centring ({self.turned:.0f}° of sensor angle "
                    f"seen so far; {seen}).")
        ratio = self.ratio
        if ratio is None:
            return f"A whole turn seen; {seen}: the field vanished somewhere on the way round."
        if ratio <= ENC_CENTRED:
            return f"A whole turn seen; {seen}: it hardly changes, so the magnet is CENTRED."
        return (f"A whole turn seen; {seen}: it changes {ratio:.1f} times over, so the magnet is OFF CENTRE "
                "(or tilted). A sensor like this reads the angle unevenly round the turn.")


def describe_enc(reading: dict) -> str:
    """The numbers of one sensor, on one line."""
    if not reading or not reading.get("ok"):
        return "no answer from the sensor"
    if reading.get("plain"):
        return f"angle {reading['raw']:.1f}°"
    status = reading["status"]
    bits = [word for bit, word in ((ENC_DETECTED, "magnet seen"), (ENC_WEAK, "too weak"), (ENC_STRONG, "too strong"))
            if status & bit] or ["no magnet"]
    return (f"angle {reading['raw']:.1f}°   gain {reading['gain']} of {ENC_GAIN_MAX}   "
            f"field strength {reading['field']}   ({', '.join(bits)})")


# ---- network settings -------------------------------------------------------------------
def parse_net(lines: list[str]) -> dict:
    """What $NET says, as a dict: name, bt (on/off as stored), and if the build has WiFi:
    wifi_mode (0 off, 1 own network, 2 join a router), ap_ip, sta_ip, joined, ssid."""
    out: dict = {"lines": list(lines), "has_wifi": False, "name": "", "bt": None}
    for line in lines:
        kind, _, rest = line.strip().partition(" ")
        if kind == "WIFI":
            head, sep, ssid = rest.partition(" ssid=")
            pairs = dict(tok.split("=", 1) for tok in head.split() if "=" in tok)
            try:
                mode = int(pairs.get("mode", "0"))
            except ValueError:
                mode = 0
            out.update(has_wifi=True, wifi_mode=mode, ap_ip=pairs.get("ip", ""), sta_ip=pairs.get("sta_ip", ""),
                       joined=pairs.get("joined") == "1" if "joined" in pairs
                       else pairs.get("sta_ip", "0.0.0.0") not in ("", "0.0.0.0"),
                       ssid=ssid if sep else "", name=pairs.get("ap", out["name"]))
        elif kind == "BT":
            words = rest.split()
            out["bt"] = bool(words) and words[0].lower() == "on"
            for tok in words:
                if tok.startswith("name="):
                    out["name"] = tok[5:]
    return out


def describe_net(net: dict) -> str:
    """Two or three lines for the NETWORK tab."""
    if not net:
        return "The controller's network settings have not been read yet."
    name = net.get("name") or "Rotator-XXXX"
    lines = []
    if not net.get("has_wifi"):
        lines.append("WiFi: not in this controller's firmware (it needs 1.2.0: FIRMWARE tab).")
    elif net["wifi_mode"] == 0:
        lines.append("WiFi: OFF.")
    elif net["wifi_mode"] == 2 and net["joined"]:
        lines.append(f"WiFi: joined \"{net['ssid']}\". Address {net['sta_ip']}:4533, or by name "
                     f"{name.lower()}.local:4533. This computer stays on the same router.")
    elif net["wifi_mode"] == 2:
        lines.append(f"WiFi: set to join \"{net['ssid']}\" but NOT joined (wrong name or password, or out of "
                     f"range). After 15 seconds it puts up its own network {name} instead.")
    else:
        lines.append(f"WiFi: its own network \"{name}\", address {net.get('ap_ip') or '192.168.4.1'}:4533. "
                     "Join that network from this computer (it has no internet).")
    if net.get("bt") is not None:
        lines.append(f"Bluetooth: {'ON' if net['bt'] else 'OFF'}, pairs as {name}.")
    return "\n".join(lines)


def net_address(net: dict) -> str:
    """host:port for the WiFi link box, from what $NET said ("" if WiFi is off or not joined)."""
    if not net or not net.get("has_wifi") or net["wifi_mode"] == 0:
        return ""
    if net["wifi_mode"] == 2:
        return f"{net['sta_ip']}:4533" if net["joined"] else ""
    return f"{net.get('ap_ip') or '192.168.4.1'}:4533"


def _wifi_text(what: str, text: str, lo: int, hi: int) -> str:
    if not lo <= len(text) <= hi:
        raise RigError(f"the {what} has to be {lo} to {hi} characters")
    if any(not 32 <= ord(c) < 127 for c in text) or '"' in text:
        raise RigError(f"the {what} may only have plain letters, digits and signs (no accents, no double quote)")
    return text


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


def family(version: str) -> int:
    """Which board a controller is, from the version it reports: 2 for 2.x and later, else 1."""
    v = parse_version(version)
    return 2 if v and v[0] >= 2 else 1


def firmware_path(board: int = 1) -> Path:
    """Where the firmware shipped with Hertzmes for that board is (it may not exist)."""
    where = FIRMWARE_FILES.get(board, FIRMWARE_FILE)
    roots = [Path(__file__).resolve().parent.parent]
    if getattr(sys, "_MEIPASS", None):                   # packaged with PyInstaller
        roots.insert(0, Path(sys._MEIPASS))
    for root in roots:
        if (root / where).is_file():
            return root / where
    return roots[-1] / where


def notice_for(controller: str) -> str:
    """firmware_notice against the firmware bundled for that controller's own board."""
    return firmware_notice(controller, bundled_version(board=family(controller)))


def bundled_version(path: Path | None = None, board: int = 1) -> str | None:
    """The version in the bundled firmware's  #define FW_VERSION "x.y.z"  line."""
    try:
        text = (path or firmware_path(board)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r'^\s*#\s*define\s+FW_VERSION\s+"([^"]+)"', text, re.M)
    return m.group(1) if m else None


def firmware_notice(controller: str, bundled: str | None, path: Path | None = None) -> str:
    """Text for the operator when the controller runs older firmware than is bundled FOR ITS
    BOARD, else "". `bundled` is that board's bundled version (None = nothing bundled)."""
    board = family(controller)
    if not bundled or family(bundled) != board or not version_older(controller, bundled):
        return ""
    shown = ".".join(str(p) for p in parse_version(controller))
    return (f"The rotator runs firmware {shown}; Hertzmes includes {bundled}. To update, open "
            f"{path or firmware_path(board)} in the Arduino IDE and upload it to the controller.")


# ---- the "$" commands, shared by both links -----------------------------------------------
class _Extras:
    extended = True                  # RotorManager polls status and offers the tools
    wants_every_target = True        # send the true bearing every second; the controller does the rest
    el_max = 90.0
    can_jog = False                  # the controller only has jog commands on its serial links
    _eol = b"\n"

    def _dollar(self, cmd: str) -> str:
        raise NotImplementedError

    def _dollar_lines(self, cmd: str) -> list[str]:
        """A command whose answer is several lines ($GET): read until the controller goes quiet."""
        self.t.flush_input()
        self.t.write(cmd.encode("ascii") + self._eol)
        lines: list[str] = []
        while True:
            raw = self.t.read_until(b"\n", 0.25 if lines else 1.0)
            if not raw.endswith(b"\n"):
                break
            text = raw.decode("ascii", "replace").strip()
            if text and text != "?>":
                lines.append(text)
        return lines

    def params(self) -> dict[str, float]:
        """Every setting stored in the controller."""
        out: dict[str, float] = {}
        for _ in range(2):
            for line in self._dollar_lines("$GET"):
                name, sep, value = line.partition("=")
                try:
                    if sep:
                        out[name.strip()] = float(value)
                except ValueError:
                    pass
            if out:
                return out
        raise RigError("the controller did not list its settings")

    def set_param(self, name: str, value: float) -> str:
        if name not in PARAM_WORDS:
            raise RigError(f"unknown setting {name!r}")
        return self._dollar(f"$SET {name} {float(value):g}")

    def apply(self, values: dict) -> list[str]:
        """Store several settings. Returns what the controller did not accept, in words."""
        problems = []
        for name, value in values.items():
            reply = self.set_param(name, value)
            if not reply.upper().startswith("OK"):
                problems.append(f"{name}: {reply}")
        now = self.params()
        for name, value in values.items():
            if name in now and abs(now[name] - value) > 1e-3 and not any(p.startswith(name + ":") for p in problems):
                problems.append(f"{name}: wanted {value:g}, the controller kept {now[name]:g}")
        return problems

    def reboot(self) -> str:
        return self._dollar("$REBOOT")

    def telemetry(self):
        """A V2 controller's telemetry line ($TLM, firmware 2.0.0), as a rotor_tlm.Telemetry.
        Its `stamp` is this computer's time when the question went out: the controller stamps
        the line with its GPS time as it answers, a few milliseconds later."""
        from . import rotor_tlm

        self.t.flush_input()
        sent = time.time()
        self.t.write(b"$TLM" + self._eol)
        text = self.t.read_until(b"\n", 2.0).decode("ascii", "replace").strip()   # 0.6 s of line at 9600 baud
        tlm = rotor_tlm.parse(text, stamp=sent + 0.01)
        if tlm is None:
            if "unknown" in text.lower():
                raise RigError(f"this controller's firmware has no telemetry (it came with {TELEMETRY_FROM})")
            raise RigError("the controller's telemetry was not understood")
        return tlm

    def scan(self) -> list[str]:
        """A V2 controller's own look at its sensors ($SCAN): what answers on each I2C bus and
        every sensor's reading, as its lines. It stops to look, so the gaps are long."""
        self.t.flush_input()
        self.t.write(b"$SCAN" + self._eol)
        lines: list[str] = []
        end = time.monotonic() + 20.0
        while time.monotonic() < end:
            raw = self.t.read_until(b"\n", 8.0 if not lines else 4.0)
            if not raw.endswith(b"\n"):
                break
            text = raw.decode("ascii", "replace").strip()
            if text == "OK":
                return lines
            if text and text != "?>":
                lines.append(text)
            if text.startswith("ERR"):
                break
        if not lines:
            raise RigError("no answer to the sensor scan")
        return lines

    def encoders(self) -> dict:
        """What each angle sensor says for itself ($ENC, firmware 1.2.1): see parse_enc."""
        reply = self._dollar("$ENC")
        out = parse_enc(reply)
        if not out:
            if "unknown" in reply.lower():
                raise RigError(f"this controller's firmware has no sensor read-out (it came with {SENSORS_FROM})")
            raise RigError(f"the controller's sensor read-out was not understood: {reply!r}")
        return out

    # network settings: stored by the controller, in effect after its next restart
    def network(self) -> dict:
        return parse_net(self._dollar_lines("$NET"))

    def wifi_off(self) -> str:
        return self._dollar("$WIFI OFF")

    def wifi_own(self, password: str = "") -> str:
        """Its own network (access point). An empty password keeps the one it has."""
        if not password:
            return self._dollar("$WIFI AP")
        if password != password.strip() or " " in password:
            raise RigError("the password may not have spaces in it")
        return self._dollar("$WIFI AP " + _wifi_text("password", password, 8, 63))

    def wifi_join(self, ssid: str, password: str) -> str:
        """Join a router's network. The password is sent to the controller and kept only there."""
        ssid = _wifi_text("network name", ssid.strip(), 1, 32)
        if password:
            _wifi_text("password", password, 8, 63)
        name = f'"{ssid}"' if " " in ssid else ssid
        return self._dollar(f"$WIFI STA {name} {password}".rstrip())

    def bluetooth(self, on: bool) -> str:
        return self._dollar("$BT ON" if on else "$BT OFF")

    def defaults(self) -> str:
        return self._dollar("$DEFAULTS")

    def jog(self, axis: str, direction: int) -> None:
        raise RigError("Jogging needs the USB or Bluetooth link: the controller has no jog command "
                       "on its network port.")

    def jog_stop(self, axis: str = "") -> None:
        self.stop()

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

    can_jog = True
    _eol = b"\r"
    _JOG = {("az", 1): b"R", ("az", -1): b"L", ("el", 1): b"U", ("el", -1): b"D"}

    def jog(self, axis: str, direction: int) -> None:
        """Turn slowly until told to stop (or a soft limit, or the controller's command timeout).
        Works before calibration, which is the point: it is how the antenna gets to north."""
        self.t.flush_input()
        self.t.write(self._JOG[(axis, 1 if direction > 0 else -1)] + b"\r")
        if b"?>" in self.t.read_until(b"\n", 0.2):
            raise Refused("the rotator refused to jog")

    def jog_stop(self, axis: str = "") -> None:
        self.t.write({"az": b"A\r", "el": b"E\r"}.get(axis, b"S\r"))

    def __init__(self, open_transport, settle: float = SETTLE_S, sleep=time.sleep):
        super().__init__(open_transport)
        self._settle, self._sleep = settle, sleep

    def open(self) -> None:
        self.t = self._open_transport()
        try:
            if self._settle:
                self._sleep(self._settle)        # boot loader output finishes arriving...
            self.t.flush_input()                 # ...and is thrown away before the first command
            # A controller that did restart may still be starting its radios (several seconds
            # with no encoders or Ethernet module fitted): ask a few times before giving up.
            for attempt in range(OPEN_TRIES):
                try:
                    self.position()
                    break
                except RigError:
                    if attempt == OPEN_TRIES - 1:
                        raise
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


def _unwrapped(samples: list[float], wraps: bool) -> float:
    """Total change across a series of readings; an azimuth encoder wraps at 360."""
    total = 0.0
    for a, b in zip(samples, samples[1:]):
        d = b - a
        total += (d + 180.0) % 360.0 - 180.0 if wraps else d
    return total


def measure_axis(rotor, axis: str, seconds: float = 4.0, sleep=time.sleep, on_status=None) -> dict:
    """Jog one axis the positive way (clockwise / up) for a few seconds and compare how far
    the motor was told to go with how far the encoder says the antenna went.

    Returns a dict: commanded and seen (degrees), spd_now and spd_suggested (steps per
    degree), same_direction, and `problem` ("" when the two agree well enough to judge).
    Stall detection is set aside for the measurement and always put back."""
    if not rotor.can_jog:
        raise RigError("Measuring needs the USB or Bluetooth link (it uses the jog command).")
    key, enc_key = ("AZU", "ENCAZ") if axis == "az" else ("EL", "ENCEL")
    params = rotor.params()
    stall, spd_now = params.get("stall_deg", 4.0), params.get(f"{axis}_spd", 0.0)
    if stall >= STALL_OFF_ABOVE:
        stall = 4.0                              # left over from an interrupted measurement: do not keep it
    reply = rotor.set_param("stall_deg", MEASURE_STALL_DEG)
    if not reply.upper().startswith("OK"):
        raise RigError(reply)
    believed: list[float] = []
    seen: list[float] = []
    state = ""
    try:
        def sample() -> None:
            nonlocal state
            st = rotor.status()
            if on_status:
                on_status(st)
            a, b = stat_number(st, key), stat_number(st, enc_key)
            if a is None or b is None:
                raise RigError("the controller's status has no position in it")
            believed.append(a)
            seen.append(b)
            state = st.get("STATE", "")

        sample()
        rotor.jog(axis, +1)
        for _ in range(max(2, int(round(seconds / 0.5)))):
            sleep(0.5)
            sample()                             # also keeps the controller's command timeout fed
            if state not in ("MOVING", "IDLE"):
                break
    finally:
        try:
            rotor.jog_stop(axis)
            for _ in range(12):                  # settings cannot be changed while it is still turning
                sleep(0.25)
                if rotor.status().get("STATE") != "MOVING":
                    break
        finally:
            rotor.set_param("stall_deg", stall)
    commanded = believed[-1] - believed[0]
    turned = _unwrapped(seen, axis == "az")
    out = {"axis": axis, "commanded": commanded, "seen": turned, "spd_now": spd_now, "spd_suggested": spd_now,
           "same_direction": turned >= 0, "problem": ""}
    if state not in ("MOVING", "IDLE"):
        out["problem"] = f"The controller stopped the test: it reports {state}."
    elif commanded < 2.0:
        out["problem"] = "The motor was hardly told to move. Is the axis already at the end of its travel?"
    elif abs(turned) < 0.5:
        out["problem"] = ("The encoder did not see the antenna move. Check that the motor turns the axis "
                          "(driver power and current, wiring, the gear coupling) and that the encoder's magnet "
                          "turns with the axis.")
    else:
        out["spd_suggested"] = spd_now * commanded / abs(turned)
    return out


def describe_measure(m: dict) -> str:
    """What a measurement found, and what to do about it, for the operator."""
    name = "Azimuth" if m["axis"] == "az" else "Elevation"
    way = "clockwise (seen from above)" if m["axis"] == "az" else "upwards"
    text = (f"{name}: the motor was told to turn {m['commanded']:.1f}\u00b0 and the encoder saw "
            f"{m['seen']:+.1f}\u00b0.")
    if m["problem"]:
        return text + " " + m["problem"]
    off = abs(m["spd_suggested"] / m["spd_now"] - 1.0) if m["spd_now"] else 0.0
    if off <= 0.03:
        text += " The scale is right."
    else:
        text += (f" Steps per degree should be about {m['spd_suggested']:.4f} (it is {m['spd_now']:g}): "
                 "APPLY SCALE sets it.")
    if not m["same_direction"]:
        text += (f" Motor and encoder disagree about direction. If the antenna turned {way}, press the FLIP "
                 "ENCODER button for this axis; if it turned the other way, press FLIP MOTOR.")
    else:
        text += f" If the antenna did not turn {way}, flip BOTH the motor and the encoder for this axis."
    return text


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
    if link in ("sim", "sim2"):
        from .openrotator_sim import SimController, SimSerial
        from .openrotator_sim2 import SimControllerV2

        controller = SimControllerV2() if link == "sim2" else SimController()
        rotor = OpenRotatorSerial(lambda: SimSerial(controller), settle=0.0)
        rotor.sim = controller
        return rotor
    raise RigError(f"unknown Open Rotator link {link!r}")
