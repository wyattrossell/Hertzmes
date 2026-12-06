"""Station clock: one corrected UTC time for everything that depends on timing.

FT8, FT4 and JS8 only work if the clock is within about a second of UTC. The
program never changes the computer's clock (that needs administrator rights);
it keeps an offset and applies it wherever time matters. Ways to set the offset:

  system    trust the computer's clock (Windows keeps it synchronised when online)
  ntp       ask internet time servers directly
  gps       read the time from a GPS receiver's NMEA sentences on a serial port
  signals   line up with the stations being decoded (no internet or GPS needed)
  manual    nudge it by hand
"""

from __future__ import annotations

import calendar
import socket
import statistics
import struct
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


def offset_from_dts(dts: list[float]) -> float | None:
    """How late the decoded stations look on our clock (median DT). A positive
    value means our clock is ahead by that much. Needs a few stations so that one
    badly-set station cannot drag the clock."""
    if len(dts) < 3:
        return None
    return statistics.median(dts)
