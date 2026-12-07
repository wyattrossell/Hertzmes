"""Telemetry from an Open Rotator V2 controller (firmware 2.x): GPS, magnetic heading, battery
and what is wrong, as one JSON line. The controller sends a line a second on TCP port 4534
and gives the same line to `$TLM` on any of its links; either way it lands here.

No Qt. `parse` turns a line into a `Telemetry`; `TlmReader` follows port 4534 in a thread;
the words for the operator are made here too, so that every screen says the same thing."""

from __future__ import annotations

import calendar
import json
import socket
import threading
import time
from dataclasses import dataclass, field

PORT = 4534

# What each entry of the controller's fault list means, for the operator.
FAULT_WORDS = {
    "enc_az": "azimuth encoder not answering (azimuth is running on its step count)",
    "enc_el": "elevation encoder not answering (elevation is running on its step count)",
    "imu": "heading sensor (IMU) not answering",
    "ina226": "battery monitor not answering",
    "gps": "GPS receiver not answering",
    "stall_az": "azimuth stalled: clear the obstruction, then CLEAR FAULT",
    "stall_el": "elevation stalled: clear the obstruction, then CLEAR FAULT",
    "batt_cut": "battery empty: the motors are cut off",
}
WARN_WORDS = {"batt_low": "battery low"}
IMU_ACCURACY = {0: "unreliable", 1: "low", 2: "medium", 3: "high"}


@dataclass
class Telemetry:
    fw: str = ""
    name: str = ""
    up: int = 0                      # seconds since the controller started
    state: str = ""
    cal: int = 0
    az: float = 0.0
    el: float = 0.0
    enc_az: str = ""                 # "ok", "missing" or "off"
    enc_el: str = ""
    gps_ok: bool = False             # the receiver is sending sentences
    fix: bool = False
    sats: int = 0
    lat: float | None = None         # only with a fix
    lon: float | None = None
    alt: float | None = None
    hdop: float | None = None
    utc: float | None = None         # seconds since 1970, as the controller stamped the line
    pps: bool = False                # ... counted from the GPS's pulse a second
    imu_ok: bool = False
    heading: float | None = None     # MAGNETIC, degrees
    roll: float | None = None
    pitch: float | None = None
    imu_acc: int = 0                 # 0 unreliable .. 3 high
    imu_acc_deg: float | None = None
    batt_ok: bool = False
    volts: float | None = None
    amps: float | None = None        # positive while charging
    watts: float | None = None
    soc: float | None = None         # percent, an estimate
    charging: bool = False
    low: bool = False
    cut: bool = False
    clients: int = 0
    faults: list = field(default_factory=list)
    warn: list = field(default_factory=list)
    stamp: float = 0.0               # this computer's time (time.time()) at the moment `utc` was true

    @property
    def clock_offset(self) -> float | None:
        """How far this computer's clock is behind the GPS, in seconds (None: no GPS time)."""
        if self.utc is None or not self.stamp:
            return None
        return self.utc - self.stamp


def _utc(text: str) -> float | None:
    """'2026-12-06T21:03:05.123Z' as seconds since 1970."""
    try:
        whole, _, frac = text.rstrip("Z").partition(".")
        t = time.strptime(whole, "%Y-%m-%dT%H:%M:%S")
        return calendar.timegm(t) + (float("0." + frac) if frac else 0.0)
    except (ValueError, TypeError):
        return None


def parse(line: str, stamp: float | None = None) -> Telemetry | None:
    """A telemetry line as a Telemetry, or None if it is not one. Missing parts are left at
    'not known'; a part the controller says is not answering loses its numbers."""
    try:
        d = json.loads(line)
    except (ValueError, TypeError):
        return None
    if not isinstance(d, dict) or d.get("t") != "tlm":
        return None

    def num(group: dict, key: str) -> float | None:
        v = group.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    enc, gps, imu, batt = (d.get(k) if isinstance(d.get(k), dict) else {} for k in ("enc", "gps", "imu", "batt"))
    t = Telemetry(fw=str(d.get("fw", "")), name=str(d.get("name", "")), up=int(num(d, "up") or 0),
                  state=str(d.get("state", "")), cal=int(num(d, "cal") or 0),
                  az=num(d, "az") or 0.0, el=num(d, "el") or 0.0,
                  enc_az=str(enc.get("az", "")), enc_el=str(enc.get("el", "")),
                  clients=int(num(d, "clients") or 0),
                  faults=[str(f) for f in d.get("faults", []) if isinstance(f, str)],
                  warn=[str(f) for f in d.get("warn", []) if isinstance(f, str)],
                  stamp=time.time() if stamp is None else stamp)
    t.gps_ok = bool(gps.get("ok"))
    t.fix = t.gps_ok and bool(gps.get("fix"))
    t.sats = int(num(gps, "sats") or 0)
    if t.fix:
        t.lat, t.lon, t.alt, t.hdop = num(gps, "lat"), num(gps, "lon"), num(gps, "alt"), num(gps, "hdop")
        if t.lat is None or t.lon is None or not (-90 <= t.lat <= 90 and -180 <= t.lon <= 180):
            t.fix, t.lat, t.lon = False, None, None
    if t.gps_ok and gps.get("utc"):
        t.utc = _utc(str(gps.get("utc")))
        t.pps = t.utc is not None and bool(gps.get("pps"))
    t.imu_ok = bool(imu.get("ok"))
    if t.imu_ok:
        t.heading, t.roll, t.pitch = num(imu, "hdg"), num(imu, "roll"), num(imu, "pitch")
        t.imu_acc = int(num(imu, "acc") or 0)
        t.imu_acc_deg = num(imu, "accdeg")
    t.batt_ok = bool(batt.get("ok"))
    if t.batt_ok:
        t.volts, t.amps, t.watts, t.soc = num(batt, "v"), num(batt, "a"), num(batt, "w"), num(batt, "soc")
        t.charging = bool(batt.get("chg"))
    t.low, t.cut = bool(batt.get("low")), bool(batt.get("cut"))
    return t


# ---- words -----------------------------------------------------------------------------
def fault_text(t: Telemetry) -> str:
    """What is wrong, in a sentence ("" when nothing is)."""
    parts = [FAULT_WORDS.get(f, f) for f in t.faults] + [WARN_WORDS.get(w, w) for w in t.warn]
    return "; ".join(parts)


def gps_text(t: Telemetry) -> str:
    if not t.gps_ok:
        return "GPS: not answering"
    if not t.fix or t.lat is None or t.lon is None:
        return f"GPS: no fix yet ({t.sats} satellites)"
    ns, ew = ("N" if t.lat >= 0 else "S"), ("E" if t.lon >= 0 else "W")
    text = f"GPS: {abs(t.lat):.5f}° {ns}  {abs(t.lon):.5f}° {ew}"
    if t.alt is not None:
        text += f"  {t.alt:.0f} m"
    return text + f"  ({t.sats} satellites)"


def time_text(t: Telemetry) -> str:
    if t.utc is None:
        return "GPS time: none yet"
    clock = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t.utc))
    return f"GPS time: {clock} UTC" + ("  (on the pulse)" if t.pps else "  (no pulse: within a second)")


def heading_text(t: Telemetry, declination: float | None = None) -> str:
    """Magnetic heading, and the true one when the declination is known."""
    if not t.imu_ok or t.heading is None:
        return "Heading: sensor not answering"
    text = f"Heading: {t.heading:.0f}° magnetic"
    if declination is not None:
        way = "E" if declination >= 0 else "W"
        text += f" = {(t.heading + declination) % 360.0:.0f}° TRUE  (declination {abs(declination):.1f}° {way})"
    text += f"   accuracy {IMU_ACCURACY.get(t.imu_acc, '?')}"
    if t.roll is not None and t.pitch is not None:
        text += f"   roll {t.roll:+.1f}°  pitch {t.pitch:+.1f}°"
    return text


def battery_text(t: Telemetry) -> str:
    if not t.batt_ok or t.volts is None:
        return "Battery: monitor not answering"
    text = f"Battery: {t.volts:.2f} V"
    if t.soc is not None:
        text += f"  about {t.soc:.0f} %"
    if t.amps is not None:
        if t.charging:
            text += f"  charging at {abs(t.amps):.2f} A"
        elif abs(t.amps) >= 0.01:
            text += f"  drawing {abs(t.amps):.2f} A"
        if t.watts is not None:
            text += f" ({abs(t.watts):.1f} W)"
    if t.cut:
        text += "  EMPTY: MOTORS CUT OFF"
    elif t.low:
        text += "  LOW"
    return text


def summary(t: Telemetry, declination: float | None = None) -> str:
    """One line for a status strip."""
    parts = []
    if t.batt_ok and t.volts is not None:
        parts.append(f"{t.volts:.1f} V" + (f" {t.soc:.0f}%" if t.soc is not None else "")
                     + (" CHG" if t.charging else "") + (" LOW" if t.low or t.cut else ""))
    if t.imu_ok and t.heading is not None:
        parts.append(f"hdg {(t.heading + declination) % 360.0:.0f}° true" if declination is not None
                     else f"hdg {t.heading:.0f}° mag")
    parts.append(f"GPS {t.sats} sat" if t.fix else ("GPS no fix" if t.gps_ok else "no GPS"))
    if t.faults or t.warn:
        parts.append("FAULT: " + ", ".join(t.faults + t.warn))
    return "   ".join(parts)


# ---- port 4534 ---------------------------------------------------------------------------
class TlmReader:
    """Follows a controller's telemetry port: connects, hands each line on as a Telemetry,
    and connects again if the link drops. `on_tlm` is called from the reader's own thread."""

    RETRY_S = 3.0
    LATENCY_S = 0.01             # a line is this old when it arrives, near enough, on a local network

    def __init__(self, host: str, port: int = PORT, on_tlm=lambda t: None, on_state=lambda up: None):
        self.host, self.port = host, int(port)
        self.on_tlm, self.on_state = on_tlm, on_state
        self.connected = False
        self.lines = 0
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="rotor-telemetry", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            s, self._sock = self._sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def send(self, obj: dict) -> bool:
        """One JSON command ({"get":"settings"}, {"set":{...}}, {"cmd":"clear"}). False if not connected."""
        with self._lock:
            s = self._sock
        if s is None:
            return False
        try:
            s.sendall(json.dumps(obj, separators=(",", ":")).encode("ascii") + b"\n")
            return True
        except OSError:
            return False

    def _state(self, up: bool) -> None:
        if up != self.connected:
            self.connected = up
            try:
                self.on_state(up)
            except Exception:
                pass

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                s = socket.create_connection((self.host, self.port), timeout=3.0)
            except OSError:
                self._state(False)
                self._stop.wait(self.RETRY_S)
                continue
            s.settimeout(0.5)
            with self._lock:
                self._sock = s
            self._state(True)
            buf = b""
            quiet_since = time.monotonic()
            try:
                while not self._stop.is_set():
                    try:
                        data = s.recv(4096)
                    except socket.timeout:
                        if time.monotonic() - quiet_since > 6.0:     # a line a second is promised
                            break
                        continue
                    if not data:
                        break
                    at = time.time() - self.LATENCY_S
                    quiet_since = time.monotonic()
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        t = parse(line.decode("ascii", "replace"), stamp=at)
                        if t is not None:
                            self.lines += 1
                            try:
                                self.on_tlm(t)
                            except Exception:
                                pass
                    if len(buf) > 8192:
                        buf = b""
            except OSError:
                pass
            with self._lock:
                self._sock = None
            try:
                s.close()
            except OSError:
                pass
            self._state(False)
            self._stop.wait(0.5)
