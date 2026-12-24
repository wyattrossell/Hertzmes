"""Station clock: one corrected UTC time for everything that depends on timing.

FT8, FT4 and JS8 only work if the clock is within about a second of UTC. The
program never changes the computer's clock (that needs administrator rights);
it keeps an offset and applies it wherever time matters. Ways to set the offset:

  system    trust the computer's clock (Windows keeps it synchronised when online)
  ntp       ask internet time servers directly
  gps       read the time from a GPS receiver: its NMEA sentences on a serial port, or the
            gpsd service where that owns the receiver (setting `gps_source`)
  signals   line up with the stations being decoded (no internet or GPS needed)
  manual    nudge it by hand
"""

from __future__ import annotations

import calendar
import json
import math
import re
import socket
import statistics
import struct
import sys
import threading
import time
from dataclasses import dataclass

NTP_SERVERS = ("pool.ntp.org", "time.cloudflare.com", "time.google.com", "time.windows.com")
_NTP_EPOCH = 2208988800                     # seconds between 1900 and 1970
SOURCES = ("system", "ntp", "gps", "signals", "manual")


class Clock:
    """Corrected UTC. `offset` is added to the computer's clock."""

    def __init__(self):
        self.offset = 0.0
        self.source = "system"
        self.updated = 0.0                   # system time when the offset was last set

    def now(self) -> float:
        return time.time() + self.offset

    def set(self, offset: float, source: str) -> None:
        self.offset, self.source, self.updated = float(offset), source, time.time()


clock = Clock()                              # the one station clock


def now() -> float:
    return clock.now()


# ---- NTP -----------------------------------------------------------------------
class TimeSyncError(Exception):
    pass


def ntp_offset(server: str, port: int = 123, timeout: float = 3.0) -> float:
    """Seconds to add to the computer's clock, from one SNTP exchange."""
    packet = b"\x23" + bytes(47)             # version 4, client mode
    try:
        addr = socket.getaddrinfo(server, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            t0 = time.time()
            s.sendto(packet, addr)
            data, _ = s.recvfrom(512)
            t3 = time.time()
    except OSError as e:
        raise TimeSyncError(f"{server}: {e}") from e
    if len(data) < 48:
        raise TimeSyncError(f"{server}: short reply")
    mode, stratum = data[0] & 7, data[1]
    if mode != 4 or stratum == 0 or stratum > 15:
        raise TimeSyncError(f"{server}: not a usable time server reply")

    def stamp(at: int) -> float:
        sec, frac = struct.unpack_from(">II", data, at)
        return sec - _NTP_EPOCH + frac / 2 ** 32

    t1, t2 = stamp(32), stamp(40)            # server received / server replied
    return ((t1 - t0) + (t2 - t3)) / 2


def ntp_sync(servers=NTP_SERVERS, want: int = 3) -> tuple[float, int]:
    """Median offset over several servers. Returns (offset, servers that answered)."""
    offsets, problems = [], []
    for server in servers:
        try:
            offsets.append(ntp_offset(server))
        except TimeSyncError as e:
            problems.append(str(e))
        if len(offsets) >= want:
            break
    if not offsets:
        raise TimeSyncError("no time server answered (" + "; ".join(problems[:2]) + ")")
    return statistics.median(offsets), len(offsets)


# ---- GPS (NMEA 0183) ---------------------------------------------------------------
@dataclass
class GpsFix:
    utc: float | None = None                 # seconds since 1970, from the sentence
    lat: float | None = None
    lon: float | None = None
    valid: bool = False                      # receiver reports a position fix
    speed_kmh: float | None = None           # over the ground, from RMC (None: the sentence did not say)
    course: float | None = None              # degrees from true north; receivers leave it out when standing still
    # what only gpsd says (the serial reader leaves these as they are)
    mode: int = 0                            # 2 = 2D fix, 3 = 3D fix, 0 = none or not said
    alt_m: float | None = None               # above mean sea level
    sats_used: int | None = None
    sats_seen: int | None = None
    hdop: float | None = None
    sats: list | None = None                 # [{prn, el, az, ss, used}], when a list was sent


def _nmea_checksum_ok(line: str) -> bool:
    if not line.startswith("$") or "*" not in line:
        return False
    body, _, check = line[1:].partition("*")
    value = 0
    for ch in body:
        value ^= ord(ch)
    try:
        return value == int(check[:2], 16)
    except ValueError:
        return False


def _degrees(value: str, hemi: str) -> float | None:
    if not value or "." not in value:
        return None
    dot = value.index(".")
    deg = float(value[:dot - 2]) + float(value[dot - 2:]) / 60
    return -deg if hemi in ("S", "W") else deg


def parse_nmea(line: str) -> GpsFix | None:
    """Time (and position) from an RMC or ZDA sentence; None for anything else."""
    line = line.strip()
    if not _nmea_checksum_ok(line):
        return None
    f = line[1:line.index("*")].split(",")
    kind = f[0][2:]
    try:
        if kind == "RMC" and len(f) >= 10 and f[1] and f[9]:
            hms, dmy = f[1], f[9]
            yy = int(dmy[4:6])
            # an unlocked receiver reports its default date in 1980
            day, month, year = int(dmy[:2]), int(dmy[2:4]), (1900 if yy >= 80 else 2000) + yy
            fix = GpsFix(valid=f[2] == "A", lat=_degrees(f[3], f[4]), lon=_degrees(f[5], f[6]))
            fix.speed_kmh = float(f[7]) * 1.852 if f[7] else None          # the sentence gives knots
            fix.course = float(f[8]) % 360.0 if f[8] else None
        elif kind == "ZDA" and len(f) >= 5 and f[1] and f[4]:
            hms = f[1]
            day, month, year = int(f[2]), int(f[3]), int(f[4])
            fix = GpsFix(valid=False)             # ZDA carries time only; lock is known from RMC
        else:
            return None
        sec = float(hms[4:])
        fix.utc = calendar.timegm((year, month, day, int(hms[:2]), int(hms[2:4]), 0)) + sec
        return fix if year >= 2020 else None          # receivers send a default date before lock
    except (ValueError, IndexError):
        return None


class GpsReader:
    """Reads NMEA from a serial port on its own thread and reports the clock offset.

    The sentence that carries the time arrives a little after the second it
    describes, by an amount that varies; the best estimate over a short window
    is the one that arrived soonest, i.e. the largest (gps - computer) difference.
    """

    WINDOW = 8

    def __init__(self, open_transport, on_offset, on_status=lambda text: None):
        self._open, self._on_offset, self._on_status = open_transport, on_offset, on_status
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.fix = GpsFix()

    def start(self) -> None:
        self.stop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="gps", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def _run(self) -> None:
        try:
            t = self._open()
        except Exception as e:
            self._on_status(f"GPS: {e}")
            return
        diffs: list[float] = []
        last_report = 0.0
        locked = False                         # time is trusted only once a fix has been reported
        self._on_status("GPS: waiting for time...")
        try:
            buf = b""
            quiet_since = time.time()
            while not self._stop.is_set():
                data = t.read_some(0.5)
                if not data:
                    if time.time() - quiet_since > 6:
                        self._on_status("GPS: nothing received (wrong port or baud rate?)")
                        quiet_since = time.time()
                    continue
                arrival = time.time()
                quiet_since = arrival
                buf += data
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    fix = parse_nmea(raw.decode("ascii", "replace"))
                    if fix is None or fix.utc is None:
                        continue
                    if fix.valid:
                        locked = True
                        self.fix = fix
                    if not locked:
                        self._on_status("GPS: receiver has no fix yet; waiting...")
                        continue
                    diffs = (diffs + [fix.utc - arrival])[-self.WINDOW:]
                    if len(diffs) >= 3 and arrival - last_report > 2:
                        last_report = arrival
                        self._on_offset(max(diffs), self.fix)
                buf = buf[-400:]
        except Exception as e:
            self._on_status(f"GPS: {e}")
        finally:
            try:
                t.close()
            except Exception:
                pass


# ---- gpsd ---------------------------------------------------------------------------
# On a computer where the gpsd service owns the GPS receiver's port (so that it can set the
# system clock too), the position and the time are asked of gpsd over TCP instead. Its JSON
# protocol: one object a line, told apart by "class". Only the standard library is used.
GPSD_ADDR = "127.0.0.1:2947"
GPSD_PORT = 2947
GPSD_WATCH = b'?WATCH={"enable":true,"json":true};\n'
GPS_SOURCES = ("auto", "serial", "gpsd")


def default_gps_source(platform: str = "") -> str:
    """Automatic on Linux, where gpsd is common; the serial port everywhere else."""
    return "auto" if (platform or sys.platform).startswith("linux") else "serial"


def gps_source(value, platform: str = "") -> str:
    """The stored setting as one of GPS_SOURCES ('' or anything odd: this system's default)."""
    value = str(value or "").strip().lower()
    return value if value in GPS_SOURCES else default_gps_source(platform)


def gpsd_addr(text) -> tuple[str, int]:
    """'host:port' as (host, port); what is missing or unreadable is gpsd's usual."""
    text = str(text or "").strip()
    host, _, port = text.rpartition(":") if ":" in text else (text, "", "")
    try:
        number = int(port)
    except ValueError:
        number = GPSD_PORT
    if not 0 < number < 65536:
        number = GPSD_PORT
    return (host.strip() or "127.0.0.1"), number


def gpsd_answers(host: str, port: int, timeout: float = 1.5) -> bool:
    """Is a gpsd there? It greets every caller with a VERSION line; anything else that
    happens to listen on the port is not taken for one."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(timeout)
            data = b""
            end = time.time() + timeout
            while b"\n" not in data and len(data) < 4096 and time.time() < end:
                more = s.recv(1024)
                if not more:
                    break
                data += more
    except OSError:
        return False
    obj = parse_gpsd(data.split(b"\n", 1)[0].decode("utf-8", "replace"))
    return obj is not None and obj.get("class") == "VERSION"


def choose_gps_source(setting, host: str, port: int, answers=gpsd_answers) -> str:
    """'gpsd' or 'serial' for a setting of GPS_SOURCES: automatic asks whether a gpsd answers."""
    setting = gps_source(setting)
    if setting == "auto":
        return "gpsd" if answers(host, port) else "serial"
    return setting


def _number(value) -> float | None:
    """A number gpsd sent, or None: a missing field is unknown, never zero."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def parse_gpsd_time(text) -> float | None:
    """gpsd's time (ISO 8601, UTC, e.g. 2026-12-24T18:30:05.000Z) as seconds since 1970."""
    if not isinstance(text, str):
        return None
    m = re.fullmatch(r"\s*(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d(?:\.\d+)?)\s*(?:Z|\+00:?00)?\s*", text)
    if not m:
        return None
    year, month, day, hour, minute = (int(m.group(i)) for i in range(1, 6))
    try:
        utc = calendar.timegm((year, month, day, hour, minute, 0)) + float(m.group(6))
    except (ValueError, OverflowError):
        return None
    if not (1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60):
        return None
    return utc if year >= 2020 else None          # a receiver's default date before it has locked


def parse_gpsd(line) -> dict | None:
    """One line from gpsd as its object, or None (not JSON, not an object, no class)."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) and isinstance(obj.get("class"), str) else None


def tpv_fix(obj: dict) -> GpsFix:
    """A GpsFix from gpsd's TPV report. `valid` needs a 2D or 3D fix AND a position."""
    mode = _number(obj.get("mode"))
    mode = int(mode) if mode is not None and mode >= 2 else 0
    fix = GpsFix(utc=parse_gpsd_time(obj.get("time")), lat=_number(obj.get("lat")), lon=_number(obj.get("lon")))
    if fix.lat is not None and not -90.0 <= fix.lat <= 90.0:
        fix.lat = None
    if fix.lon is not None and not -180.0 <= fix.lon <= 180.0:
        fix.lon = None
    fix.mode = min(mode, 3)
    fix.valid = bool(fix.mode) and fix.lat is not None and fix.lon is not None
    speed = _number(obj.get("speed"))                       # metres a second
    fix.speed_kmh = speed * 3.6 if speed is not None and speed >= 0 else None
    track = _number(obj.get("track"))
    fix.course = track % 360.0 if track is not None else None
    alt = _number(obj.get("altMSL"))
    fix.alt_m = alt if alt is not None else _number(obj.get("alt"))      # older gpsd says only "alt"
    return fix


def sky_into(obj: dict, sky: dict) -> dict:
    """What gpsd's SKY report says, added to `sky` (keys used, seen, hdop, sats). A report
    may carry only part of it (newer gpsd sends the numbers and the list separately), so
    what it leaves out is kept as it was."""
    sats = obj.get("satellites")
    if isinstance(sats, list):
        seen = []
        for s in sats:
            if isinstance(s, dict):
                seen.append({"prn": s.get("PRN"), "el": _number(s.get("el")), "az": _number(s.get("az")),
                             "ss": _number(s.get("ss")), "used": s.get("used") is True})
        sky["sats"] = seen
        sky["seen"] = len(seen)
        sky["used"] = sum(1 for s in seen if s["used"])
    for key, field_name in (("uSat", "used"), ("nSat", "seen")):
        n = _number(obj.get(key))
        if n is not None and n >= 0:
            sky[field_name] = int(n)
    hdop = _number(obj.get("hdop"))
    if hdop is not None:
        sky["hdop"] = hdop
    return sky


def fix_words(fix: GpsFix) -> str:
    """'3D fix, 9 of 14 satellites, HDOP 0.9' from what a source said beyond the position
    ('' for a source that says none of it, as the serial reader)."""
    parts = []
    if fix.mode:
        parts.append(f"{fix.mode}D fix")
    if fix.sats_used is not None and fix.sats_seen is not None:
        parts.append(f"{fix.sats_used} of {fix.sats_seen} satellites")
    elif fix.sats_seen is not None:
        parts.append(f"{fix.sats_seen} satellites in view")
    elif fix.sats_used is not None:
        parts.append(f"{fix.sats_used} satellites used")
    if fix.hdop is not None:
        parts.append(f"HDOP {fix.hdop:.1f}")
    return ", ".join(parts)


class GpsdReader:
    """Follows a gpsd over TCP on its own thread. The same calls as GpsReader, so what uses
    the GPS need not know which it has: `on_offset(offset, fix)` with the clock offset and
    the fix, `on_status(text)`, `.fix`, `start()`, `stop()`. One more: `on_fix(fix)` for
    every report of the fix, and with an invalid one when it is lost.

    It never gives up and never raises: a gpsd that is not there, refuses, hangs up or says
    nothing for QUIET_S is "no fix", said once in the status, and tried again after a wait
    that doubles from RETRY_FIRST_S up to RETRY_MAX_S. No serial port is ever opened here."""

    WINDOW = 8
    QUIET_S = 10.0
    CONNECT_S = 2.0
    RETRY_FIRST_S = 1.0
    RETRY_MAX_S = 30.0
    LINE_MAX = 65536

    def __init__(self, host, port, on_offset, on_status=lambda text: None, on_fix=lambda fix: None):
        self.host, self.port = host, int(port)
        self._on_offset, self._on_status, self._on_fix = on_offset, on_status, on_fix
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.fix = GpsFix()
        self.sky: dict = {}
        self.connected = False
        self.waits: list[float] = []             # every wait before a new try (tests look at it)
        self._said = ""
        self._diffs: list[float] = []
        self._last_report = 0.0

    def start(self) -> None:
        self.stop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="gpsd", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    # ---- what the outside is told ------------------------------------------------------
    def _say(self, text: str) -> None:
        if text != self._said:
            self._said = text
            try:
                self._on_status(text)
            except Exception:
                pass

    def _with_sky(self, fix: GpsFix) -> GpsFix:
        fix.sats_used, fix.sats_seen = self.sky.get("used"), self.sky.get("seen")
        fix.hdop, fix.sats = self.sky.get("hdop"), self.sky.get("sats")
        return fix

    def _lost(self) -> None:
        """No fix any more: said to the listener once, with an invalid fix."""
        was = self.fix.valid
        self.fix = self._with_sky(GpsFix())
        if was:
            self._tell_fix()

    def _tell_fix(self) -> None:
        try:
            self._on_fix(self.fix)
        except Exception:
            pass

    # ---- the connection ---------------------------------------------------------------
    def _run(self) -> None:
        where = f"{self.host}:{self.port}"
        wait = self.RETRY_FIRST_S
        self._tell_fix()
        while not self._stop.is_set():
            self._say(f"GPS (gpsd): connecting to {where}...")
            why = ""
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.CONNECT_S)
            except OSError as e:
                sock = None
                why = f"no gpsd answers at {where} ({e.strerror or e})"
            heard = False
            if sock is not None:
                self.connected = True
                try:
                    heard, why = self._session(sock)
                except Exception as e:            # nothing gpsd sends may end the thread
                    why = f"trouble reading gpsd ({e})"
                finally:
                    self.connected = False
                    try:
                        sock.close()
                    except OSError:
                        pass
            if self._stop.is_set():
                return
            self._diffs = []
            self.sky = {}
            self._lost()
            if heard:
                wait = self.RETRY_FIRST_S         # it was working: look again soon
            self.waits.append(wait)
            self._say(f"GPS (gpsd): {why}. No fix; trying again in {wait:.0f} s.")
            if self._stop.wait(wait):
                return
            wait = min(wait * 2, self.RETRY_MAX_S)

    def _session(self, sock) -> tuple[bool, str]:
        """Read one connection until it ends. (did gpsd report anything, why it ended)."""
        sock.settimeout(0.5)
        sock.sendall(GPSD_WATCH)
        self._say("GPS (gpsd): connected; waiting for the receiver...")
        buf = b""
        heard = False
        last = time.time()
        while not self._stop.is_set():
            try:
                data = sock.recv(4096)
            except socket.timeout:
                data = None
            except OSError as e:
                return heard, f"the connection to gpsd broke ({e.strerror or e})"
            if data == b"":
                return heard, "gpsd closed the connection"
            arrival = time.time()
            if data is None:
                if arrival - last > self.QUIET_S:
                    return heard, f"gpsd has said nothing for {self.QUIET_S:.0f} s"
                continue
            buf += data
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                obj = parse_gpsd(raw)
                if obj is None:
                    continue                       # not JSON: passed over without a word
                last = arrival
                kind = obj["class"]
                if kind == "TPV":
                    heard = True
                    self._tpv(obj, arrival)
                elif kind == "SKY":
                    heard = True
                    sky_into(obj, self.sky)
                # VERSION, DEVICES, WATCH and anything unknown: nothing to do
            if len(buf) > self.LINE_MAX:
                buf = b""                          # a line that never ends is not gpsd's
        return heard, "stopped"

    def _tpv(self, obj: dict, arrival: float) -> None:
        fix = self._with_sky(tpv_fix(obj))
        if not fix.valid:
            self._lost()
            words = fix_words(self.fix)
            self._say("GPS (gpsd): the receiver has no fix yet" + (f" ({words})." if words else "."))
            return
        self.fix = fix
        self._tell_fix()
        if fix.utc is None:
            self._say("GPS (gpsd): position fix, no time yet.")
            return
        self._diffs = (self._diffs + [fix.utc - arrival])[-self.WINDOW:]
        if len(self._diffs) >= 3 and arrival - self._last_report > 2:
            self._last_report = arrival
            self._said = ""                        # the offset line replaces the status: say the next change
            try:
                self._on_offset(max(self._diffs), fix)
            except Exception:
                pass


def offset_from_dts(dts: list[float]) -> float | None:
    """How late the decoded stations look on our clock (median DT). A positive
    value means our clock is ahead by that much. Needs a few stations so that one
    badly-set station cannot drag the clock."""
    if len(dts) < 3:
        return None
    return statistics.median(dts)
