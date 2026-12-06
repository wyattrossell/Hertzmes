import calendar
import socket
import struct
import threading
import time

import pytest

from hertzmes import timesync
from hertzmes.geo import grid_to_latlon, latlon_to_grid
from hertzmes.timesync import Clock, GpsReader, parse_nmea

from .emulators import EmuTransport


# ---- clock ----------------------------------------------------------------------
def test_clock_offset():
    c = Clock()
    assert c.source == "system" and abs(c.now() - time.time()) < 0.05
    c.set(2.5, "ntp")
    assert abs(c.now() - time.time() - 2.5) < 0.05 and c.source == "ntp" and c.updated > 0


# ---- NTP against a local stand-in server ------------------------------------------
class FakeNtp:
    def __init__(self, ahead: float = 0.0, stratum: int = 2, reply: bool = True):
        self.ahead, self.stratum, self.reply = ahead, stratum, reply
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _stamp(self, t: float) -> bytes:
        t += 2208988800
        return struct.pack(">II", int(t), int((t % 1) * 2 ** 32))

    def _run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(512)
            except OSError:
                return
            if not self.reply:
                continue
            now = time.time() + self.ahead
            pkt = bytearray(48)
            pkt[0] = 0x24                    # version 4, server mode
            pkt[1] = self.stratum
            pkt[32:40] = self._stamp(now)
            pkt[40:48] = self._stamp(now)
            self.sock.sendto(bytes(pkt), addr)

    def close(self):
        self.sock.close()


@pytest.mark.parametrize("ahead", [0.0, 2.75, -1.3])
def test_ntp_offset(ahead):
    srv = FakeNtp(ahead)
    try:
        assert timesync.ntp_offset("127.0.0.1", srv.port) == pytest.approx(ahead, abs=0.05)
    finally:
        srv.close()


def test_ntp_rejects_bad_servers_and_reports_failure():
    unsync = FakeNtp(stratum=0)              # "kiss of death" / unsynchronised server
    silent = FakeNtp(reply=False)
    try:
        with pytest.raises(timesync.TimeSyncError):
            timesync.ntp_offset("127.0.0.1", unsync.port)
        with pytest.raises(timesync.TimeSyncError):
            timesync.ntp_offset("127.0.0.1", silent.port, timeout=0.3)
    finally:
        unsync.close()
        silent.close()
    with pytest.raises(timesync.TimeSyncError, match="no time server answered"):
        timesync.ntp_sync(servers=("invalid.invalid",))


# ---- GPS ---------------------------------------------------------------------------------
def nmea(body: str) -> str:
    c = 0
    for ch in body:
        c ^= ord(ch)
    return f"${body}*{c:02X}"


def test_parse_nmea():
    # the classic example sentence, with a current-century date
    f = parse_nmea(nmea("GPRMC,123519.00,A,4807.038,N,01131.000,E,022.4,084.4,230326,003.1,W"))
    assert f.valid and f.utc == calendar.timegm((2026, 3, 23, 12, 35, 19))
    assert f.lat == pytest.approx(48.1173, abs=1e-4) and f.lon == pytest.approx(11.5167, abs=1e-4)
    south_west = parse_nmea(nmea("GNRMC,000001.50,A,3351.000,S,15112.000,W,0.0,0.0,010126,,"))
    assert south_west.lat == pytest.approx(-33.85) and south_west.lon == pytest.approx(-151.2)
    assert south_west.utc == calendar.timegm((2026, 1, 1, 0, 0, 1)) + 0.5
    no_fix = parse_nmea(nmea("GPRMC,123519,V,,,,,,,230326,,"))
    assert no_fix.utc and not no_fix.valid and no_fix.lat is None
    zda = parse_nmea(nmea("GPZDA,160012.71,11,03,2026,-1,00"))
    assert zda.utc == pytest.approx(calendar.timegm((2026, 3, 11, 16, 0, 12)) + 0.71)
    assert zda.valid is False                # time only: lock is taken from RMC
    assert parse_nmea("$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230326,003.1,W*00") is None
    assert parse_nmea(nmea("GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,")) is None
    assert parse_nmea(nmea("GPRMC,000012,V,,,,,,,060180,,")) is None       # default date before lock
    assert parse_nmea("garbage") is None and parse_nmea("") is None


def test_gps_reader_reports_offset_and_position():
    class Receiver:
        """Sends one RMC sentence per read, for a clock 3.2 s ahead of the computer."""
        baud = 9600

        def feed(self, data):
            return b""

    class Port(EmuTransport):
        def read_some(self, timeout):
            time.sleep(0.02)
            t = time.time() + 3.2
            g = time.gmtime(t)
            body = (f"GPRMC,{time.strftime('%H%M%S', g)}.{int(t % 1 * 100):02d},A,4143.740,N,"
                    f"07242.480,W,0.0,0.0,{time.strftime('%d%m%y', g)},,")
            return (nmea(body) + "\r\n").encode()

    got, status = [], []
    reader = GpsReader(lambda: Port(Receiver()), lambda off, fix: got.append((off, fix)), status.append)
    reader.start()
    end = time.time() + 4
    while time.time() < end and not got:
        time.sleep(0.05)
    reader.stop()
    assert got, status
    offset, fix = got[0]
    assert offset == pytest.approx(3.2, abs=0.1)
    assert latlon_to_grid(fix.lat, fix.lon) == "FN31pr"


def test_gps_reader_reports_a_port_that_will_not_open():
    status = []

    def broken():
        raise OSError("cannot open COM99")

    r = GpsReader(broken, lambda *a: None, status.append)
    r.start()
    time.sleep(0.2)
    r.stop()
    assert status and "COM99" in status[0]


# ---- signals and grids -----------------------------------------------------------------------
def test_offset_from_dts():
    assert timesync.offset_from_dts([0.8, 0.9]) is None                    # too few stations
    assert timesync.offset_from_dts([0.8, 0.9, 0.7, 2.4, 0.8]) == pytest.approx(0.8)   # outlier ignored


@pytest.mark.parametrize("grid", ["FN31pr", "JO62qm", "PM95vq", "AA00aa", "RR99xx", "EM73tv", "QF56od"])
def test_latlon_to_grid_round_trip(grid):
    lat, lon = grid_to_latlon(grid)
    assert latlon_to_grid(lat, lon) == grid


def test_a_gps_sentence_also_says_how_fast_and_which_way():
    """The MAP page's beacon paces itself by these: knots become km/h; a receiver that is
    standing still leaves the course out, and that is None, not north."""
    moving = parse_nmea(nmea("GPRMC,123519.00,A,4807.038,N,01131.000,E,022.4,084.4,230326,003.1,W"))
    assert abs(moving.speed_kmh - 22.4 * 1.852) < 1e-6 and moving.course == 84.4
    parked = parse_nmea(nmea("GNRMC,000001.50,A,3351.000,S,15112.000,W,0.0,,010126,,"))
    assert parked.speed_kmh == 0.0 and parked.course is None
    silent = parse_nmea(nmea("GPRMC,123519,A,4807.038,N,01131.000,E,,,230326,,"))
    assert silent.speed_kmh is None and silent.course is None and silent.valid
