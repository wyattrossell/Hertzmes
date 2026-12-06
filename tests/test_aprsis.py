"""The receive-only APRS-IS feed against the stand-in server in aprsis_server.py. Nothing
here goes further than 127.0.0.1."""

import calendar
import socket
import time

import pytest

from hertzmes import aprsis, ax25
from .aprsis_server import FakeAprsIs

LOGIN = "user N0ABC pass -1 vers Hertzmes 0.1.0 filter r/37.1/-84.1/150"
WHEN = calendar.timegm((2026, 12, 9, 23, 45, 0))


class Heard:
    """What a feed told its listeners."""

    def __init__(self):
        self.reports: list = []
        self.lines: list[str] = []
        self.states: list[str] = []

    def report(self, rep, line):
        self.reports.append(rep)
        self.lines.append(line)

    def state(self, text):
        self.states.append(text)


@pytest.fixture
def server():
    s = FakeAprsIs()
    yield s
    s.close()


@pytest.fixture
def station(server):
    """A feed pointed at the stand-in, with short waits, and what it heard. Not started."""
    heard = Heard()
    feed = aprsis.Feed("N0ABC", 37.1289, -84.0833, host=server.host, port=server.port,
                       on_report=heard.report, on_state=heard.state)
    feed.retry_s, feed.retry_max_s = 0.1, 0.4
    yield feed, heard
    feed.stop()
    assert server.others() == []                    # whatever the test did: only logins and filters were sent


def _up(feed, server) -> None:
    feed.start()
    assert server.wait(lambda: feed.connected), feed.state


# ----------------------------------------------------------------------------- the lines themselves

def test_the_login_line():
    assert aprsis.login_line("n0abc", 37.1289, -84.0833) == LOGIN
    assert aprsis.login_line("N0ABC-7", 37.1289, -84.0833, 20, "1.2 beta") == \
        "user N0ABC-7 pass -1 vers Hertzmes 1.2_beta filter r/37.13/-84.08/20"
    assert aprsis.login_line("N0ABC/P", -33.86, 151.21, 5000, "") == \
        "user N0ABC pass -1 vers Hertzmes 0 filter r/-33.9/151.2/1000"


def test_the_place_is_rounded_before_it_is_sent():
    assert aprsis.filter_spec(37.1289, -84.0833) == "r/37.1/-84.1/150"         # 50 km and more: a tenth of a degree
    assert aprsis.filter_spec(37.1289, -84.0833, 49) == "r/37.13/-84.08/49"    # a small circle: a hundredth
    assert aprsis.filter_spec(-0.01, 0.04, 100) == "r/0.0/0.0/100"             # never "-0.0"
    assert aprsis.filter_spec(10, 20, 0) == "r/10.00/20.00/1" and aprsis.filter_spec(10, 20, 149.6) == "r/10.0/20.0/150"
    for lat, lon in ((91, 0), (0, 181), (None, 0), (0, None)):
        with pytest.raises(ValueError):
            aprsis.filter_spec(lat, lon)
    with pytest.raises(ValueError):
        aprsis.Feed("N0ABC", 95.0, 0.0)


def test_no_callsign_no_start():
    for call in ("", "   ", None, "/", "NOCALLSIGNHERE", "N0 ABC", "12345", "N0ABC-123"):
        feed = aprsis.Feed(call, 37.0, -84.0, host="127.0.0.1", port=1)
        with pytest.raises(ValueError):
            feed.start()
        assert not feed.running and feed.state == "stopped"
    assert aprsis.login_callsign(" kn4vff-9 ") == "KN4VFF-9" and aprsis.login_callsign("DL/K1ABC/P") == "K1ABC"


def test_how_a_packet_came_in():
    assert aprsis.q_construct("N0ABC-9>APRS,WIDE1-1,qAR,N0GATE:>qAC,not this") == ("qAR", "N0GATE")
    assert aprsis.q_construct("K1ABC>APRS,TCPIP*,qAC,T2TEST:>x") == ("qAC", "T2TEST")
    assert aprsis.q_construct("K1ABC>APRS,qAZ:>x") == ("qAZ", "")
    assert aprsis.q_construct("K1ABC>APRS,WIDE1-1:>x") == ("", "") and aprsis.q_construct("# comment") == ("", "")


def test_lines_are_cut_out_of_whatever_pieces_arrive():
    cut = aprsis._Lines(20)
    assert cut.feed(b"one\r\ntwo\nthr") == [b"one", b"two"]
    assert cut.feed(b"ee\r\n") == [b"three"]
    assert cut.feed(b"x" * 21 + b"\r\nok\r\n") == [b"ok"]               # too long, all in one piece
    assert cut.feed(b"y" * 15) == [] and cut.feed(b"y" * 15) == [] and cut.feed(b"y" * 5) == []
    assert cut.feed(b"tail\r\nfine\r\n") == [b"fine"]                   # too long, in many pieces
    assert cut.feed(b"z" * 20 + b"\r\n") == [b"z" * 20] and cut.dropped == 2


# ----------------------------------------------------------------------------- against the stand-in

def test_logging_in(server, station):
    feed, heard = station
    assert not feed.running and not feed.connected
    _up(feed, server)
    assert feed.running and feed.server == "T2TEST"
    assert server.logins == [LOGIN] and server.lines == [LOGIN]
    assert server.raw == LOGIN.encode("ascii") + b"\r\n"
    assert heard.states == ["connecting", "connected to T2TEST"] and feed.state == "connected to T2TEST"
    feed.start()                                    # a second start changes nothing
    time.sleep(0.3)
    assert server.connections == 1 and server.lines == [LOGIN]
    feed.stop()
    assert heard.states[-1] == "stopped" and not feed.running and not feed.connected


def test_reports_are_parsed_and_handed_on(server, station):
    feed, heard = station
    _up(feed, server)
    thing = ax25.object_info("Check 3", 37.2, -84.2, "/A", "water", when=WHEN).decode("ascii")
    sent = ["N0ABC-9>APZHMZ,WIDE1-1,KY4DIG*,qAR,N0GATE:!3707.73N/08405.00W>on the road",
            "K1ABC>APZHMZ,TCPIP*,qAC,T2TEST:" + thing,
            "K1ABC-7>APRS,qAR,N0GATE::N0ABC    :Are you on tonight?{42",
            "OH7LZB-2>TQ4W2V,WIDE2-1,qAo,OH7LZB:`c51!f?>/]\"3x}=",
            "W1XYZ>APRS,TCPIP*,qAC,T2TEST:>café open",
            "W1XYZ>APRS,TCPIP*,qAC,T2TEST:?what is this"]
    for line in sent:
        server.send(line)
    assert server.wait(lambda: len(heard.reports) == len(sent))
    assert heard.lines == sent and feed.count == len(sent)
    pos, obj, msg, mice, status, other = heard.reports
    assert (pos.kind, pos.source, pos.symbol, pos.text) == ("position", "N0ABC-9", "/>", "on the road")
    assert pos.lat == pytest.approx(37.1288, abs=1e-4) and pos.lon == pytest.approx(-84.0833, abs=1e-4)
    assert (obj.kind, obj.source, obj.name, obj.alive, obj.symbol, obj.text) == \
        ("object", "K1ABC", "Check 3", True, "/A", "water")
    assert obj.lat == pytest.approx(37.2) and obj.lon == pytest.approx(-84.2)
    assert (msg.kind, msg.source, msg.addressee, msg.text, msg.msgid) == \
        ("message", "K1ABC-7", "N0ABC", "Are you on tonight?", "42")
    assert (mice.kind, mice.source, mice.symbol, mice.course, mice.mice) == ("position", "OH7LZB-2", "/>", 35, "En Route")
    assert mice.lat == pytest.approx(41.7877, abs=5e-5) and mice.lon == pytest.approx(-71.4202, abs=5e-5)
    assert (status.kind, status.text) == ("status", "café open")
    assert (other.kind, other.text) == ("other", "?what is this")
    assert aprsis.q_construct(heard.lines[0]) == ("qAR", "N0GATE")


def test_comment_lines_are_not_packets(server, station):
    feed, heard = station
    _up(feed, server)
    server.send("# aprsc 2.1.19 9 Dec 2026 23:45:00 GMT T2TEST 127.0.0.1:14580")
    server.send("#N0ABC>APRS:>a packet behind a comment mark is a comment")
    server.send("# logresp N0ABC unverified, server T2OTHER")
    server.send("")
    server.send("K1ABC>APRS,qAR,N0GATE:>the only packet")
    assert server.wait(lambda: heard.reports)
    time.sleep(0.1)
    assert [r.text for r in heard.reports] == ["the only packet"]
    assert heard.states == ["connecting", "connected to T2TEST"] and feed.server == "T2TEST"


def test_long_lines_and_rubbish_do_not_stop_it(server, station):
    feed, heard = station
    _up(feed, server)
    server.send("K1ABC>APRS,qAR,N0GATE:>" + "x" * 700)                  # longer than any packet may be
    server.send(b"\x00\xff\xfe rubbish without any shape \x80\r\n")
    server.send(b"N0ABC>APRS no colon\r\n:>\r\n>>>:::\r\n\r\n\r\r\n")
    server.send(bytes(range(1, 256)).replace(b"\n", b"") + b"\r\n")
    server.send(b"K1ABC>APRS,qAR,N0GATE:>half a li")                    # a packet in two pieces
    server.send(b"ne, then the rest\r\n")
    server.send(b"W1XYZ>APRS,qAR,N0GATE:>bytes that are not UTF-8: \xe9\xff\r\n")
    server.send("K1ABC>APRS,qAR,N0GATE:>" + "y" * 500)                  # long, but within the limit
    server.send("K1ABC>APRS,qAR,N0GATE:>still here")
    assert server.wait(lambda: heard.reports and heard.reports[-1].text == "still here")
    texts = [r.text for r in heard.reports]
    assert texts[-4:] == ["half a line, then the rest", "bytes that are not UTF-8: éÿ", "y" * 500, "still here"]
    assert all(r.kind in ("status", "other") for r in heard.reports) and "x" * 700 not in "".join(texts)
    assert feed.connected and feed._thread.is_alive()


def test_a_listener_that_fails_does_not_stop_it(server):
    seen = []

    def report(rep, line):
        seen.append(rep.text)
        raise RuntimeError("the listener broke")

    def state(text):
        raise RuntimeError("so did this one")

    feed = aprsis.Feed("N0ABC", 37.1289, -84.0833, host=server.host, port=server.port, on_report=report, on_state=state)
    try:
        _up(feed, server)
        server.send("K1ABC>APRS,qAR,N0GATE:>one")
        server.send("K1ABC>APRS,qAR,N0GATE:>two")
        assert server.wait(lambda: seen == ["one", "two"])
        assert feed.connected and feed._thread.is_alive() and feed.state == "connected to T2TEST"
    finally:
        feed.stop()
    assert feed.state == "stopped" and server.others() == []


def test_it_comes_back_after_the_server_hangs_up(server, station):
    feed, heard = station
    _up(feed, server)
    server.send("K1ABC>APRS,qAR,N0GATE:>before")
    assert server.wait(lambda: heard.reports)
    server.drop()
    assert server.wait(lambda: any(s.startswith("lost: ") for s in heard.states)), heard.states
    server.send("K1ABC>APRS,qAR,N0GATE:>after")         # waits for the next login
    assert server.wait(lambda: len(heard.reports) == 2), heard.states
    assert [r.text for r in heard.reports] == ["before", "after"]
    assert server.connections == 2 and server.logins == [LOGIN, LOGIN] and feed.connected and feed.running
    assert heard.states[:2] == ["connecting", "connected to T2TEST"] and heard.states[2].startswith("lost: ")
    assert heard.states[3:] == ["connecting", "connected to T2TEST"]


def test_it_goes_on_trying_while_there_is_no_server_and_waits_longer_each_time():
    spare = socket.socket()
    spare.bind(("127.0.0.1", 0))                        # a port nothing listens on
    heard = Heard()
    feed = aprsis.Feed("N0ABC", 37.0, -84.0, host="127.0.0.1", port=spare.getsockname()[1], on_state=heard.state)
    feed.retry_s, feed.retry_max_s, feed.connect_s = 0.05, 0.2, 3.0
    waits = []
    try:
        feed.start()
        until = time.monotonic() + 20
        while heard.states.count("connecting") < 3 and time.monotonic() < until:
            time.sleep(0.02)
        assert heard.states.count("connecting") >= 3, heard.states
        assert heard.states[1].startswith("lost: ") and not feed.connected and feed.running
        began = time.monotonic()
        feed.stop()
        waits.append(time.monotonic() - began)
    finally:
        feed.stop()
        spare.close()
    assert waits[0] < 1.5 and heard.states[-1] == "stopped" and heard.states.count("stopped") == 1


def test_the_wait_between_tries_doubles_up_to_its_cap(monkeypatch):
    feed = aprsis.Feed("N0ABC", 37.0, -84.0, host="127.0.0.1", port=1)
    waits = []

    class Stop:
        def is_set(self):
            return len(waits) >= 8

        def wait(self, seconds):
            waits.append(seconds)

    def no_server(stop):
        raise OSError("nobody home")

    monkeypatch.setattr(feed, "_connect", no_server)
    feed._run(Stop(), "N0ABC")
    assert waits == [5.0, 10.0, 20.0, 40.0, 80.0, 120.0, 120.0, 120.0]
    assert feed.state == "lost: nobody home"


def test_a_new_place_is_a_filter_line(server, station):
    feed, heard = station
    feed.set_place(36.0, -83.0, 100)                    # before it is connected: the login carries it
    _up(feed, server)
    assert server.lines == ["user N0ABC pass -1 vers Hertzmes 0.1.0 filter r/36.0/-83.0/100"]
    feed.set_place(38.2542, -85.7594, 100)
    assert server.wait(lambda: len(server.lines) == 2)
    assert server.lines[1] == "#filter r/38.3/-85.8/100" and server.raw.endswith(b"#filter r/38.3/-85.8/100\r\n")
    feed.set_place(38.26, -85.76, 100)                  # the same circle once rounded: nothing is sent
    feed.set_place(38.2542, -85.7594, 100)
    feed.set_place(38.2542, -85.7594, 30)
    assert server.wait(lambda: len(server.lines) == 3)
    time.sleep(0.2)
    assert server.lines[2:] == ["#filter r/38.25/-85.76/30"]
    with pytest.raises(ValueError):
        feed.set_place(99.0, 0.0, 30)
    server.drop()                                       # and the next login asks for the newest circle
    assert server.wait(lambda: len(server.logins) == 2)
    assert server.logins[1] == "user N0ABC pass -1 vers Hertzmes 0.1.0 filter r/38.25/-85.76/30"
    assert feed.place == (38.2542, -85.7594, 30)


def test_nothing_but_a_login_and_filters_can_be_sent(server, station):
    feed, heard = station
    _up(feed, server)
    for line in ("N0ABC>APZHMZ,TCPIP*:>a packet", "N0ABC>APRS:!3707.73N/08405.00W-", "user N0ABC pass 12345 vers Hertzmes 0.1.0",
                 "user N0ABC pass 12345 vers Hertzmes 0.1.0 filter r/37.1/-84.1/150", LOGIN + "\r\nN0ABC>APRS:>x",
                 "#filter r/37.1/-84.1/150\r\nN0ABC>APRS:>x", "# a comment", "filter r/37.1/-84.1/150",
                 "#filter r/37.1/-84.1/150 N0ABC>APRS:>x", "", "user N0ABC pass -1 pass 12345 vers a b filter r/1.0/1.0/1"):
        with pytest.raises(ValueError):
            feed._send(line)
    assert feed._send("#filter r/37.1/-84.1/150") is True
    assert server.wait(lambda: len(server.lines) == 2)
    time.sleep(0.2)
    assert server.lines == [LOGIN, "#filter r/37.1/-84.1/150"] and server.others() == []
    assert b"pass -1 " in server.raw and server.raw.count(b"pass") == 1


def test_stop_is_prompt(server, station):
    feed, heard = station
    _up(feed, server)
    began = time.monotonic()
    feed.stop()
    assert time.monotonic() - began < 1.5
    assert not feed.running and not feed.connected and feed._thread is None
    assert heard.states == ["connecting", "connected to T2TEST", "stopped"]
    feed.stop()                                         # twice is once
    assert heard.states.count("stopped") == 1
    assert server.wait(lambda: not server.online)       # the connection really was closed
    server.send("K1ABC>APRS,qAR,N0GATE:>to nobody")
    time.sleep(0.3)
    assert heard.reports == []
    _up(feed, server)                                   # and it can be started again
    assert server.wait(lambda: heard.reports) and heard.reports[0].text == "to nobody"
    assert server.connections == 2 and feed.count == 1


def test_a_server_that_never_greets_is_told_nothing():
    server = FakeAprsIs(greeting=None)
    heard = Heard()
    feed = aprsis.Feed("N0ABC", 37.0, -84.0, host=server.host, port=server.port, on_state=heard.state)
    feed.greeting_s, feed.retry_s = 0.4, 0.1
    try:
        feed.start()
        assert server.wait(lambda: "lost: the server did not greet" in heard.states), heard.states
        assert not feed.connected
        began = time.monotonic()
        feed.stop()
        assert time.monotonic() - began < 1.5
    finally:
        feed.stop()
        server.close()
    assert server.connections >= 1 and server.raw == b"" and server.lines == []


def test_something_that_is_not_an_aprs_server_is_told_nothing():
    server = FakeAprsIs(greeting="220 mail.example.com ESMTP ready")
    heard = Heard()
    feed = aprsis.Feed("N0ABC", 37.0, -84.0, host=server.host, port=server.port, on_state=heard.state)
    feed.retry_s = 0.1
    try:
        feed.start()
        assert server.wait(lambda: "lost: what answered is not an APRS-IS server" in heard.states), heard.states
    finally:
        feed.stop()
        server.close()
    assert server.raw == b"" and not feed.connected


def test_a_server_that_falls_silent_is_given_up(server, station):
    feed, heard = station
    feed.idle_s = 0.6
    _up(feed, server)
    assert server.wait(lambda: "lost: nothing heard from the server for 1 seconds" in heard.states, 4), heard.states
    assert server.wait(lambda: server.connections >= 2 and feed.connected)


def test_a_server_that_acknowledges_in_other_words(server, station):
    feed, heard = station
    server.answer = False                               # the login is taken, and nothing is said about it
    feed.start()
    assert server.wait(lambda: server.online)
    assert not feed.connected and heard.states == ["connecting"]
    server.send("# some other kind of welcome")
    server.send("K1ABC>APRS,qAR,N0GATE:>a packet all the same")
    assert server.wait(lambda: heard.reports)
    assert feed.connected and heard.states == ["connecting", f"connected to {server.host}"]
