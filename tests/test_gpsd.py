"""The gpsd GPS source, against a pretend gpsd on a local TCP socket. No real gpsd and no
GPS receiver is involved anywhere in this file."""
import json
import socket
import threading
import time

import pytest

from hertzmes import timesync
from hertzmes.timesync import GpsdReader

VERSION = {"class": "VERSION", "release": "3.25", "rev": "3.25", "proto_major": 3, "proto_minor": 15}


class FakeGpsd:
    """A stand-in for gpsd: greets with VERSION, notes what callers send, and sends what the
    test hands it. `banner=False` is a server that accepts and then never says a word."""

    def __init__(self, banner: bool = True, port: int = 0):
        self.banner = banner
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", port))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.clients: list[socket.socket] = []
        self.heard = b""
        self.calls = 0
        self.on_call = None                       # fn(server) called for every new caller
        self._lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            with self._lock:
                self.clients.append(c)
                self.calls += 1
            if self.banner:
                self.raw(json.dumps(VERSION).encode() + b"\n")
            threading.Thread(target=self._read, args=(c,), daemon=True).start()
            if self.on_call:
                self.on_call(self)

    def _read(self, c):
        while True:
            try:
                data = c.recv(1024)
            except OSError:
                return
            if not data:
                return
            self.heard += data

    def raw(self, data: bytes):
        with self._lock:
            for c in list(self.clients):
                try:
                    c.sendall(data)
                except OSError:
                    self.clients.remove(c)

    def say(self, *objects):
        for obj in objects:
            self.raw(json.dumps(obj).encode() + b"\n")

    def hang_up(self):
        with self._lock:
            for c in self.clients:
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                c.close()
            self.clients = []

    def close(self):
        self.hang_up()
        self.srv.close()


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait(fn, seconds: float = 4.0):
    end = time.time() + seconds
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return bool(fn())


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f"{t % 1:.3f}"[1:] + "Z"


def tpv(mode=3, ahead=0.0, **more):
    obj = {"class": "TPV", "device": "/dev/ttyS1", "mode": mode, "time": stamp(time.time() + ahead)}
    obj.update(more)
    return {k: v for k, v in obj.items() if v is not None}


class Station:
    """A reader on a pretend gpsd, with everything it reports kept."""

    def __init__(self, server=None, port=None, **changes):
        self.server = server
        self.offsets, self.said, self.fixes = [], [], []
        self.reader = GpsdReader("127.0.0.1", port or server.port,
                                 lambda off, fix: self.offsets.append((off, fix)),
                                 self.said.append, self.fixes.append)
        for name, value in changes.items():
            setattr(self.reader, name, value)
        self.reader.start()
        if server is not None and server.banner:
            assert wait(lambda: b"?WATCH" in server.heard)

    def close(self):
        self.reader.stop()
        if self.server is not None:
            self.server.close()


@pytest.fixture
def station():
    made = []

    def make(*args, **kw):
        made.append(Station(*args, **kw))
        return made[-1]

    yield make
    for s in made:
        s.close()


# ---- the words on the line --------------------------------------------------------------
def test_the_address_and_the_setting_are_read_forgivingly():
    assert timesync.gpsd_addr("") == ("127.0.0.1", 2947)
    assert timesync.gpsd_addr("handheld.local") == ("handheld.local", 2947)
    assert timesync.gpsd_addr(" 10.0.0.7:3000 ") == ("10.0.0.7", 3000)
    assert timesync.gpsd_addr("10.0.0.7:nonsense") == ("10.0.0.7", 2947)
    assert timesync.gpsd_addr(":2948") == ("127.0.0.1", 2948)
    # blank = this system's own default: automatic on Linux, the serial port elsewhere
    assert timesync.gps_source("", "linux") == "auto"
    assert timesync.gps_source("", "win32") == "serial" and timesync.gps_source("", "darwin") == "serial"
    assert timesync.gps_source("gpsd", "win32") == "gpsd" and timesync.gps_source("rubbish", "win32") == "serial"


def test_gpsd_s_time_is_read_and_a_receiver_s_default_date_is_not():
    assert timesync.parse_gpsd_time("2026-12-24T18:30:05.250Z") == pytest.approx(1798137005.25)
    assert timesync.parse_gpsd_time("2026-12-24T18:30:05Z") == pytest.approx(1798137005.0)
    assert timesync.parse_gpsd_time("1999-08-22T00:00:10.000Z") is None
    assert timesync.parse_gpsd_time("soon") is None and timesync.parse_gpsd_time(None) is None


# ---- a fix -------------------------------------------------------------------------------
def test_a_3d_fix_gives_position_height_speed_course_and_the_clock_offset(station):
    st = station(FakeGpsd())
    assert st.server.heard == b'?WATCH={"enable":true,"json":true};\n'
    st.server.say({"class": "DEVICES", "devices": []}, {"class": "WATCH", "enable": True, "json": True},
                  {"class": "SOMETHING-NEW", "x": 1})
    st.server.say({"class": "SKY", "hdop": 0.9, "uSat": 2, "nSat": 3, "satellites": [
        {"PRN": 5, "el": 61.0, "az": 120.0, "ss": 41.0, "used": True},
        {"PRN": 13, "el": 30.0, "az": 250.0, "ss": 33.5, "used": True},
        {"PRN": 21, "el": 8.0, "az": 10.0, "ss": 12.0, "used": False}]})
    for _ in range(3):
        st.server.say(tpv(3, ahead=2.5, lat=37.1289, lon=-84.0833, altMSL=377.2, alt=344.0, speed=10.0, track=271.5))
        time.sleep(0.05)
    assert wait(lambda: st.offsets)
    offset, fix = st.offsets[0]
    assert offset == pytest.approx(2.5, abs=0.3)
    assert fix.valid and fix.mode == 3 and (fix.lat, fix.lon) == (37.1289, -84.0833)
    assert fix.alt_m == 377.2                                  # above sea level, not the ellipsoid height
    assert fix.speed_kmh == pytest.approx(36.0) and fix.course == 271.5      # gpsd says metres a second
    assert (fix.sats_used, fix.sats_seen, fix.hdop) == (2, 3, 0.9)
    assert fix.sats[0] == {"prn": 5, "el": 61.0, "az": 120.0, "ss": 41.0, "used": True}
    assert timesync.fix_words(fix) == "3D fix, 2 of 3 satellites, HDOP 0.9"
    assert st.fixes[-1].valid and st.reader.fix.valid


def test_a_2d_fix_has_a_position_and_no_height(station):
    st = station(FakeGpsd())
    st.server.say(tpv(2, lat=37.5, lon=-85.0, alt=300.0))      # an older gpsd: "alt" only
    assert wait(lambda: st.fixes and st.fixes[-1].valid)
    fix = st.fixes[-1]
    assert fix.mode == 2 and fix.alt_m == 300.0 and (fix.lat, fix.lon) == (37.5, -85.0)
    assert timesync.fix_words(fix) == "2D fix"


@pytest.mark.parametrize("mode", [0, 1])
def test_no_fix_is_no_position_even_when_gpsd_sends_numbers(station, mode):
    st = station(FakeGpsd())
    st.server.say(tpv(mode, lat=0.0, lon=0.0))
    assert wait(lambda: any("no fix yet" in text for text in st.said))
    assert not st.reader.fix.valid and st.reader.fix.mode == 0
    assert not any(f.valid for f in st.fixes) and st.offsets == []
    # and a fix that goes away is told, once, as an invalid one
    st.server.say(tpv(3, lat=37.0, lon=-84.0))
    assert wait(lambda: st.fixes[-1].valid)
    st.server.say(tpv(mode), tpv(mode))
    assert wait(lambda: not st.fixes[-1].valid)
    time.sleep(0.2)
    assert [f.valid for f in st.fixes][-2:] == [True, False]


def test_a_missing_field_is_unknown_and_never_zero(station):
    st = station(FakeGpsd())
    st.server.say({"class": "TPV", "mode": 3, "lat": 37.0, "lon": -84.0})        # no time, height, speed, course
    assert wait(lambda: st.fixes and st.fixes[-1].valid)
    fix = st.fixes[-1]
    assert (fix.utc, fix.alt_m, fix.speed_kmh, fix.course, fix.hdop, fix.sats_used, fix.sats) == (None,) * 7
    assert wait(lambda: "no time yet" in st.said[-1]) and st.offsets == []
    # mode 3 without a position is not a position either, and wrong kinds of value are not numbers
    st.server.say({"class": "TPV", "mode": 3, "time": stamp(time.time())},
                  {"class": "TPV", "mode": 3, "lat": "37.0", "lon": None, "speed": True})
    assert wait(lambda: not st.fixes[-1].valid)
    assert st.fixes[-1].lat is None and st.fixes[-1].speed_kmh is None
    st.server.say({"class": "TPV"})                                              # no mode at all
    time.sleep(0.2)
    assert not st.reader.fix.valid


def test_a_sky_report_without_a_satellite_list_keeps_what_was_known(station):
    st = station(FakeGpsd())
    st.server.say({"class": "SKY", "satellites": [{"PRN": 7, "el": 50.0, "az": 90.0, "ss": 40.0, "used": True},
                                                  {"PRN": 9, "used": False}]})
    st.server.say({"class": "SKY", "hdop": 1.4})                                 # numbers only, no list
    st.server.say({"class": "SKY"})                                              # nothing at all
    st.server.say(tpv(3, lat=37.0, lon=-84.0))
    assert wait(lambda: st.fixes and st.fixes[-1].valid)
    fix = st.fixes[-1]
    assert (fix.sats_used, fix.sats_seen, fix.hdop) == (1, 2, 1.4) and len(fix.sats) == 2
    assert fix.sats[1] == {"prn": 9, "el": None, "az": None, "ss": None, "used": False}
    # a gpsd that only ever sends the counts
    assert timesync.sky_into({"class": "SKY", "uSat": 6, "nSat": 11}, {}) == {"used": 6, "seen": 11}
    assert timesync.sky_into({"class": "SKY", "satellites": "none"}, {}) == {}


def test_lines_that_are_not_json_are_passed_over_without_a_word(station):
    st = station(FakeGpsd())
    st.server.raw(b'{"class":"TPV","mode":3,"lat":37.0,\n')                      # cut short
    st.server.raw(b"$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47\n")
    st.server.raw(b"\xff\xfe\x00 not text\n[1, 2, 3]\n\"TPV\"\n{}\n\n{\"class\": 7}\n")
    st.server.say(tpv(3, lat=37.25, lon=-84.5))
    assert wait(lambda: st.fixes and st.fixes[-1].valid)
    assert st.fixes[-1].lat == 37.25 and st.reader.connected
    assert not any("JSON" in text or "Traceback" in text for text in st.said)
    assert st.reader.waits == []                                                 # and it never hung up over it


def test_a_line_split_across_two_reads_is_put_together(station):
    st = station(FakeGpsd())
    whole = json.dumps(tpv(3, lat=37.75, lon=-84.25, altMSL=250.0)).encode() + b"\n"
    st.server.raw(whole[:23])
    time.sleep(0.3)
    assert not any(f.valid for f in st.fixes)
    st.server.raw(whole[23:] + whole[:10])                                       # the end, and the start of the next
    assert wait(lambda: st.fixes and st.fixes[-1].valid)
    st.server.raw(whole[10:])
    assert wait(lambda: len([f for f in st.fixes if f.valid]) == 2)
    assert st.fixes[-1].lat == 37.75 and st.fixes[-1].alt_m == 250.0


# ---- a gpsd that goes away, is not there, or says nothing ------------------------------------
def test_when_gpsd_closes_the_fix_is_lost_and_it_connects_again(station):
    st = station(FakeGpsd(), RETRY_FIRST_S=0.2)
    st.server.say(tpv(3, lat=37.0, lon=-84.0))
    assert wait(lambda: st.fixes and st.fixes[-1].valid)
    st.server.hang_up()
    assert wait(lambda: not st.fixes[-1].valid)
    assert wait(lambda: any("gpsd closed the connection" in t and "No fix" in t for t in st.said))
    assert wait(lambda: st.server.calls == 2 and st.server.heard.count(b"?WATCH") == 2)      # back by itself
    st.server.say(tpv(3, lat=38.0, lon=-85.0))
    assert wait(lambda: st.fixes[-1].valid and st.fixes[-1].lat == 38.0)


def test_with_no_gpsd_it_tries_again_ever_more_slowly_and_never_raises(station):
    st = station(port=free_port(), RETRY_FIRST_S=0.05, RETRY_MAX_S=0.4, CONNECT_S=0.3)
    assert wait(lambda: len(st.reader.waits) >= 6, 12)
    assert st.reader.waits[:5] == [0.05, 0.1, 0.2, 0.4, 0.4]                      # doubling, up to the ceiling
    assert st.reader._thread.is_alive() and not st.reader.fix.valid
    assert any("no gpsd answers" in t and "trying again" in t for t in st.said)
    assert st.offsets == [] and not any(f.valid for f in st.fixes)
    # and when one appears on that port it is found without anybody doing anything
    server = FakeGpsd(port=st.reader.port)
    st.server = server
    assert wait(lambda: b"?WATCH" in server.heard, 3)
    server.say(tpv(3, lat=37.0, lon=-84.0))
    assert wait(lambda: st.fixes[-1].valid)


def test_a_server_that_never_answers_is_given_up_on_and_tried_again(station):
    st = station(FakeGpsd(banner=False), QUIET_S=0.6, RETRY_FIRST_S=0.2)
    assert wait(lambda: st.server.calls >= 2, 6)
    assert any("has said nothing" in t and "No fix" in t for t in st.said)
    assert not st.reader.fix.valid and st.offsets == []
    # a gpsd that goes quiet AFTER a fix loses the fix the same way
    st2 = station(FakeGpsd(), QUIET_S=0.6, RETRY_FIRST_S=5)
    st2.server.say(tpv(3, lat=37.0, lon=-84.0))
    assert wait(lambda: st2.fixes and st2.fixes[-1].valid)
    assert wait(lambda: not st2.fixes[-1].valid, 4)


def test_stopping_is_quick_whatever_it_was_doing(station):
    st = station(FakeGpsd(banner=False), QUIET_S=60)
    started = time.time()
    st.reader.stop()
    assert time.time() - started < 2 and st.reader._thread is None


# ---- automatic: gpsd when one answers, the serial port when not ---------------------------------
def test_automatic_picks_gpsd_when_one_is_up_and_serial_when_not():
    server = FakeGpsd()
    try:
        assert timesync.gpsd_answers("127.0.0.1", server.port)
        assert timesync.choose_gps_source("auto", "127.0.0.1", server.port) == "gpsd"
        assert timesync.choose_gps_source("serial", "127.0.0.1", server.port) == "serial"
    finally:
        server.close()
    nothing = free_port()
    assert not timesync.gpsd_answers("127.0.0.1", nothing, timeout=0.5)
    assert timesync.choose_gps_source("auto", "127.0.0.1", nothing) == "serial"
    assert timesync.choose_gps_source("gpsd", "127.0.0.1", nothing) == "gpsd"      # asked for by name: no looking
    # something else on the port (it says nothing, or not what gpsd says) is not taken for gpsd
    for other in (FakeGpsd(banner=False),):
        try:
            assert not timesync.gpsd_answers("127.0.0.1", other.port, timeout=0.4)
        finally:
            other.close()
    web = FakeGpsd(banner=False)
    web.on_call = lambda s: s.raw(b"HTTP/1.1 400 Bad Request\r\n\r\n")
    try:
        assert timesync.choose_gps_source("auto", "127.0.0.1", web.port) == "serial"
    finally:
        web.close()


# ---- the station's clock manager ----------------------------------------------------------------
class FakeCtx:
    def __init__(self, **values):
        self.values = {"grid": "EM77", "gps_baud": 9600}
        self.values.update(values)
        self.settings = self
        self.said = []

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def info(self, text):
        self.said.append(text)

    error = info


@pytest.fixture
def clock():
    was = (timesync.clock.offset, timesync.clock.source)
    yield timesync.clock
    timesync.clock.set(*was)


@pytest.fixture
def qt():
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.instance() or QCoreApplication([])


@pytest.fixture
def no_serial(monkeypatch):
    """Any GPS serial port opened is written down here, and none is really opened."""
    opened = []

    class Port:
        def __init__(self, port, baud, *a, **k):
            opened.append((port, baud))

        def read(self, *a, **k):
            time.sleep(0.05)
            return b""

        def read_until(self, *a, **k):
            time.sleep(0.05)
            return b""

        def write(self, data):
            pass

        def close(self):
            pass

    from hertzmes.ui import time_ui
    monkeypatch.setattr(time_ui, "SerialTransport", Port)
    return opened


def spin(qt, fn, seconds: float = 5.0):
    end = time.time() + seconds
    while time.time() < end:
        qt.processEvents()
        if fn():
            return True
        time.sleep(0.02)
    return bool(fn())


def test_with_gpsd_as_the_source_no_serial_port_is_opened(qt, clock, no_serial):
    from hertzmes.ui.time_ui import TimeManager
    server = FakeGpsd()
    ctx = FakeCtx(gps_source="gpsd", gpsd_addr=f"127.0.0.1:{server.port}", gps_port="COM7", gps_position=True)
    tm = TimeManager(ctx)
    try:
        tm.start_gps("COM7", 9600)
        assert tm.gps_kind == "gpsd"
        assert wait(lambda: b"?WATCH" in server.heard)
        for _ in range(3):
            server.say(tpv(3, ahead=1.5, lat=37.128912, lon=-84.083341, speed=2.0, track=90.0))
            time.sleep(0.05)
        assert spin(qt, lambda: clock.source == "gps" and tm.gps_fix is not None)
        assert tm.gps_fix == (37.128912, -84.083341) and tm.gps_speed == pytest.approx(7.2) and tm.gps_course == 90.0
        assert clock.offset == pytest.approx(1.5, abs=0.3)
        assert "From gpsd: 3D fix" in tm.status and ctx.values["grid"] == "EM77wd"
        server.hang_up()                                    # the fix is lost: nothing goes on using the old place
        assert spin(qt, lambda: tm.gps_fix is None)
        assert tm.gps_speed is None and "No fix" in tm.status
        assert ctx.said == ["Station position from the GPS receiver: EM77wd."]
    finally:
        tm.stop_gps()
        server.close()
    assert no_serial == []


def test_automatic_in_the_program_takes_gpsd_when_it_is_up_and_the_serial_port_when_not(qt, clock, no_serial):
    from hertzmes.ui.time_ui import TimeManager
    server = FakeGpsd()
    ctx = FakeCtx(gps_source="auto", gpsd_addr=f"127.0.0.1:{server.port}", gps_port="COM7")
    tm = TimeManager(ctx)
    try:
        tm.start_gps("COM7", 9600)
        assert spin(qt, lambda: tm.gps_kind == "gpsd") and no_serial == []
    finally:
        tm.stop_gps()
        server.close()
    # nothing answers: the serial port chosen is used, as before
    ctx.set("gpsd_addr", f"127.0.0.1:{free_port()}")
    try:
        tm.start_gps("COM7", 9600)
        assert spin(qt, lambda: tm.gps_kind == "serial")
        assert spin(qt, lambda: no_serial == [("COM7", 9600)])
    finally:
        tm.stop_gps()
    # nothing answers and no serial port is chosen: said in the status line, no error raised to the operator
    del no_serial[:]
    ctx.set("gps_port", "")
    ctx.said.clear()
    tm.start_gps("", 9600)
    assert spin(qt, lambda: "no gpsd answers" in tm.status)
    assert tm.gps_kind == "" and no_serial == [] and ctx.said == []
    tm.stop_gps()


def test_the_serial_source_is_started_exactly_as_before(qt, clock, no_serial):
    from hertzmes.ui.time_ui import TimeManager
    ctx = FakeCtx(gps_source="serial", gpsd_addr="127.0.0.1:1")
    tm = TimeManager(ctx)
    tm.start_gps("", 9600)
    assert ctx.said == ["Choose the GPS receiver's serial port first."] and tm.gps_kind == ""
    tm.start_gps("COM9", 4800)
    try:
        assert tm.gps_kind == "serial" and isinstance(tm._gps, timesync.GpsReader)
        assert spin(qt, lambda: no_serial == [("COM9", 4800)])
        assert (ctx.values["gps_port"], ctx.values["gps_baud"], ctx.values["time_source"]) == ("COM9", 4800, "gps")
    finally:
        tm.stop_gps()
