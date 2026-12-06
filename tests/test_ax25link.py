"""AX.25 connected mode: two stations of this program on a pretend channel, and one station
on the bench with every frame it sends compared with bytes put together by hand.

The link has only ever met itself here: no TNC, Dire Wolf or Winlink program was on the
other end. The clocks run fast (`speed`), so a second of link time is a few milliseconds.
"""

import random
import threading
import time

import numpy as np
import pytest

from hertzmes import ax25
from hertzmes.ax25 import Frame
from hertzmes.ax25link import Link, LinkError, airtime, callsign, describe, i_frame, s_frame, u_frame
from hertzmes.rig.base import RigError

SPEED = 400                     # the pretend channel and its stations: 1 s of link time is 2.5 ms
BENCH = 20                      # the station on the bench: slower, so that the test can keep up


# ----------------------------------------------------------------------------- stand-ins

class Channel:
    """One simplex radio channel. A transmission takes as long as it would at 1200 baud
    (divided by the speed), everybody else gets each frame as it ends, and two transmissions
    that overlap are both lost from the moment they do. `fate(who, frame, n)` may answer
    "drop", "dup" or "corrupt" for the n-th frame put on the air."""

    def __init__(self, speed: float = SPEED, detect: float = 0.0):
        self.speed, self.detect = speed, detect
        self.lock = threading.Lock()
        self.ports: list[Port] = []
        self.on_air: list[dict] = []
        self.log: list[tuple[str, Frame]] = []
        self.fate = lambda who, frame, n: "ok"
        self.collisions = 0

    def port(self, name: str) -> "Port":
        port = Port(self, name)
        self.ports.append(port)
        return port

    def kinds(self, who: str = "") -> list[str]:
        with self.lock:
            return [describe(f.control)[0] for name, f in self.log if not who or name == who]


class Port:
    """One station's radio on the channel: what a Link is given as its `air`."""

    def __init__(self, channel: Channel, name: str):
        self.channel, self.name = channel, name
        self.link: Link | None = None
        self.gone = False                       # switched off: neither heard nor hearing

    def busy(self) -> bool:
        ch = self.channel
        now = time.perf_counter()
        with ch.lock:                           # somebody else's carrier takes a moment to be noticed
            return any(tx["port"] is self or now - tx["at"] >= ch.detect / ch.speed for tx in ch.on_air)

    def send(self, frames: list[Frame]) -> None:
        ch = self.channel
        if self.gone:
            return
        tx = {"port": self, "at": time.perf_counter(), "hit": False}
        with ch.lock:
            for other in ch.on_air:
                other["hit"] = tx["hit"] = True
            ch.collisions += bool(ch.on_air)
            ch.on_air.append(tx)
        try:
            time.sleep(0.3 / ch.speed)
            for frame in frames:
                raw = frame.encode()
                with ch.lock:
                    n = len(ch.log)
                    ch.log.append((self.name, Frame.decode(raw)))
                time.sleep((len(raw) + 4) * 8 / 1200 / ch.speed)
                what = ch.fate(self.name, Frame.decode(raw), n)
                if tx["hit"] or what == "drop":
                    continue
                if what == "corrupt":           # one bit wrong on the air: the checksum fails, nothing is decoded
                    bad = bytes([raw[0] ^ 0x04]) + raw[1:]
                    assert ax25.fcs(bad) != ax25.fcs(raw)
                    continue
                for port in ch.ports:
                    if port is not self and port.link is not None and not port.gone:
                        for _ in range(2 if what == "dup" else 1):
                            port.link.heard(Frame.decode(raw))
        finally:
            with ch.lock:
                ch.on_air.remove(tx)


class Bench:
    """A radio on the bench: keeps every transmission as the bytes of its frames."""

    def __init__(self):
        self.cond = threading.Condition()
        self.bursts: list[list[bytes]] = []
        self.seen = 0
        self.is_busy = False
        self.fail = ""

    def busy(self) -> bool:
        return self.is_busy

    def send(self, frames: list[Frame]) -> None:
        if self.fail:
            raise RigError(self.fail)
        with self.cond:
            self.bursts.append([f.encode() for f in frames])
            self.cond.notify_all()

    def next(self, timeout: float = 5.0) -> list[bytes]:
        """The next transmission not yet looked at."""
        with self.cond:
            assert self.cond.wait_for(lambda: len(self.bursts) > self.seen, timeout), "nothing was transmitted"
            self.seen += 1
            return self.bursts[self.seen - 1]

    def quiet(self, seconds: float = 0.15) -> bool:
        time.sleep(seconds)
        with self.cond:
            return len(self.bursts) == self.seen


class Net:
    def __init__(self):
        self.channel = Channel()
        self.links: list[Link] = []

    def station(self, name: str, **kw) -> Link:
        port = self.channel.port(name)
        events: list[str] = []
        kw.setdefault("speed", self.channel.speed)
        link = Link(port, on_event=events.append, rng=random.Random(len(self.links) + 1), **kw)
        link.events, link.port, port.link = events, port, link
        self.links.append(link)
        link.open()
        return link

    def bench(self, **kw) -> tuple[Link, Bench]:
        bench = Bench()
        events: list[str] = []
        for key, value in {"speed": BENCH, "persist": 1.0, "t1": 100.0, "t2": 0.2, "linger": 1.0}.items():
            kw.setdefault(key, value)
        link = Link(bench, on_event=events.append, **kw)
        link.events = events
        self.links.append(link)
        link.open()
        return link, bench

    def close(self) -> None:
        for link in self.links:
            link.close()


def workers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "ax25link"]


@pytest.fixture
def net():
    n = Net()
    yield n
    n.close()
    assert not workers()


def call(a: Link, b: Link, mine: str = "KN4VFF", theirs: str = "K1ABC") -> None:
    b.listen(theirs)
    a.connect(mine, theirs, timeout=20)
    assert b.wait_call(5) == callsign(mine)
    assert a.peer == callsign(theirs) and b.peer == callsign(mine)


def exchange(a: Link, b: Link, to_b: bytes, to_a: bytes, timeout: float = 25.0) -> tuple[bytes, bytes]:
    """Send both ways at once, written in pieces of odd sizes. Returns what b and a received."""
    got, errors = {}, []

    def writer(link: Link, data: bytes) -> None:
        rnd, at = random.Random(len(data)), 0
        try:
            while at < len(data):
                n = rnd.randint(1, 700)
                link.write(data[at:at + n])
                at += n
        except Exception as e:
            errors.append(e)

    def reader(link: Link, key: str, want: int) -> None:
        buf, deadline = bytearray(), time.monotonic() + timeout
        try:
            while len(buf) < want and time.monotonic() < deadline:
                buf += link.read_some(0.2)
        except Exception as e:
            errors.append(e)
        got[key] = bytes(buf)

    threads = [threading.Thread(target=writer, args=(a, to_b)), threading.Thread(target=writer, args=(b, to_a)),
               threading.Thread(target=reader, args=(b, "b", len(to_b))),
               threading.Thread(target=reader, args=(a, "a", len(to_a)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 5)
    assert not errors, errors
    return got["b"], got["a"]


def read_all(link: Link, want: int, timeout: float = 15.0) -> bytes:
    buf, deadline = bytearray(), time.monotonic() + timeout
    while len(buf) < want and time.monotonic() < deadline:
        buf += link.read_some(0.2)
    return bytes(buf)


def until_error(action, timeout: float = 15.0) -> str:
    """Repeat action until it raises LinkError; the error's text."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            action()
        except LinkError as e:
            return str(e)
    raise AssertionError("no LinkError in time")


def last_said(link: Link, timeout: float = 3.0) -> str:
    """The link's latest progress message, once its worker has had a moment to hand it over."""
    deadline = time.monotonic() + timeout
    seen = None
    while time.monotonic() < deadline:
        now = list(link.events)
        if now == seen:
            break
        seen = now
        time.sleep(0.05)
    return seen[-1] if seen else ""


def wire(dest: str, source: str, control: int, response: bool = False, tail: bytes = b"") -> bytes:
    """A frame's bytes put together by hand, without using anything of the program's."""
    def address(text: str, top: int) -> bytes:
        name, _, ssid = text.partition("-")
        return bytes(ord(c) << 1 for c in name.ljust(6)) + bytes([top | int(ssid or 0) << 1])
    return (address(dest, 0x60 if response else 0xE0) + address(source, 0xE1 if response else 0x61)
            + bytes([control]) + tail)


ME, HIM = "KN4VFF", "K1ABC-7"


def hear(link: Link, raw: bytes) -> None:
    link.heard(Frame.decode(raw))


def answering(net: Net, **kw) -> tuple[Link, Bench]:
    """A station on the bench that K1ABC-7 has just connected to."""
    link, bench = net.bench(**kw)
    link.listen(ME)
    hear(link, wire(ME, HIM, 0x3F))
    assert bench.next() == [wire(HIM, ME, 0x73, response=True)]
    assert link.wait_call(2) == HIM
    return link, bench


# ----------------------------------------------------------------------------- two stations

def test_both_ways_at_once_and_a_clean_disconnect(net):
    net.channel.detect = 0.1                # one slot before the other station's carrier is noticed
    a, b = net.station("A"), net.station("B")
    call(a, b)
    rnd = random.Random(1)
    to_b, to_a = rnd.randbytes(20000), rnd.randbytes(20000)
    got_b, got_a = exchange(a, b, to_b, to_a)
    assert got_b == to_b and got_a == to_a
    assert a.events[0] == "Calling K1ABC..." and "Connected to K1ABC" in a.events
    assert b.events[:2] == ["Listening for calls to K1ABC via packet", "Connected to KN4VFF"]
    a.close()
    assert until_error(lambda: b.read_some(0.5)) == "Disconnected"
    assert last_said(a) == "Disconnected" and last_said(b) == "Disconnected"
    assert net.channel.kinds()[-2:] == ["DISC", "UA"]
    with pytest.raises(LinkError):
        b.write(b"too late")
    with pytest.raises(LinkError):
        a.read_some(0.1)


def test_both_stations_keying_up_together(net):
    net.channel.detect = 0.3                # the other carrier is noticed only after its lead-in: collisions
    a, b = net.station("A"), net.station("B")
    call(a, b)
    rnd = random.Random(10)
    for _ in range(25):
        to_b, to_a = rnd.randbytes(200), rnd.randbytes(200)
        go = threading.Barrier(2)
        threads = [threading.Thread(target=lambda link=link, data=data: (go.wait(), link.write(data)))
                   for link, data in ((a, to_b), (b, to_a))]
        for t in threads:
            t.start()
        assert read_all(b, 200) == to_b and read_all(a, 200) == to_a
        for t in threads:
            t.join(5)
    assert net.channel.collisions > 0       # and nothing was lost or repeated by them
    assert a.peer == "K1ABC" and b.peer == "KN4VFF"


def test_every_fifth_frame_lost(net):
    net.channel.fate = lambda who, frame, n: "drop" if n % 5 == 4 else "ok"
    a, b = net.station("A"), net.station("B")
    call(a, b)
    rnd = random.Random(2)
    to_b, to_a = rnd.randbytes(20000), rnd.randbytes(20000)
    got_b, got_a = exchange(a, b, to_b, to_a, timeout=40)
    assert got_b == to_b and got_a == to_a
    assert "REJ" in net.channel.kinds()


def test_one_frame_in_five_lost_at_random_whatever_it_is(net):
    dice, lock = random.Random(11), threading.Lock()

    def fate(who, frame, n):
        with lock:
            return "drop" if dice.random() < 0.2 else "ok"

    a, b = net.station("A", n2=25), net.station("B", n2=25)
    call(a, b)
    net.channel.fate = fate                 # polls, answers, REJ and acknowledgements go missing too
    rnd = random.Random(12)
    to_b, to_a = rnd.randbytes(8000), rnd.randbytes(8000)
    got_b, got_a = exchange(a, b, to_b, to_a, timeout=40)
    assert got_b == to_b and got_a == to_a
    kinds = net.channel.kinds()
    assert "REJ" in kinds and any(f.command and f.control & 0x11 == 0x11 for _, f in net.channel.log)


def test_frames_repeated_and_damaged_on_the_air(net):
    net.channel.fate = lambda who, frame, n: ("ok", "dup", "ok", "corrupt", "dup", "ok", "ok")[n % 7]
    a, b = net.station("A"), net.station("B")
    call(a, b)
    rnd = random.Random(3)
    to_b, to_a = rnd.randbytes(6000), rnd.randbytes(6000)
    got_b, got_a = exchange(a, b, to_b, to_a)
    assert got_b == to_b and got_a == to_a


def test_first_sabm_and_first_ua_lost(net):
    lost: list[str] = []

    def fate(who, frame, n):
        kind = describe(frame.control)[0]
        if kind in ("SABM", "UA") and kind not in lost:
            lost.append(kind)
            return "drop"
        return "ok"

    net.channel.fate = fate
    a, b = net.station("A"), net.station("B")
    b.listen("K1ABC")
    caller = threading.Thread(target=a.connect, args=("KN4VFF", "K1ABC"))
    caller.start()
    assert b.wait_call(10) == "KN4VFF"
    greeting = b"[the answering station speaks first]\r"
    b.write(greeting)                                       # while the caller still waits for its UA
    caller.join(10)
    assert not caller.is_alive() and lost == ["SABM", "UA"]
    assert read_all(a, len(greeting)) == greeting
    assert net.channel.kinds("A").count("SABM") >= 3
    assert "K1ABC is not answering (try 1 of 10)" in a.events
    rnd = random.Random(4)
    to_b, to_a = rnd.randbytes(3000), rnd.randbytes(3000)
    got_b, got_a = exchange(a, b, to_b, to_a)
    assert got_b == to_b and got_a == to_a


def test_sequence_numbers_wrap_on_the_air(net):
    a, b = net.station("A", paclen=16, window=7), net.station("B")
    call(a, b)
    data = random.Random(5).randbytes(16 * 40)
    a.write(data)
    assert read_all(b, len(data)) == data
    sent = [describe(f.control)[1] for who, f in net.channel.log if who == "A" and describe(f.control)[0] == "I"]
    assert len(sent) >= 40 and sent[:7] == [0, 1, 2, 3, 4, 5, 6] and (7, 0) in zip(sent, sent[1:])
    assert all(len(f.info) <= 16 for who, f in net.channel.log)


def test_one_frame_lost_in_the_middle_of_a_burst_is_asked_for_again(net):
    seen: list[int] = []

    def fate(who, frame, n):
        kind, ns, _, _ = describe(frame.control)
        if who == "A" and kind == "I":
            seen.append(ns)
            return "drop" if len(seen) == 2 else "ok"      # the second of the first four
        return "ok"

    net.channel.fate = fate
    a, b = net.station("A"), net.station("B")
    call(a, b)
    data = random.Random(6).randbytes(128 * 6)
    a.write(data)
    assert read_all(b, len(data)) == data
    kinds = net.channel.kinds("B")
    assert kinds.count("REJ") == 1                          # asked once, although two more frames followed
    rej = next(f for who, f in net.channel.log if who == "B" and describe(f.control)[0] == "REJ")
    assert describe(rej.control)[2] == 1 and not rej.command
    assert seen[:7] == [0, 1, 2, 3, 1, 2, 3]                # everything from the lost frame on goes again


def test_refused_when_the_other_station_is_not_listening(net):
    a, b = net.station("A"), net.station("B", mycall="K1ABC")
    with pytest.raises(LinkError, match="K1ABC is not accepting calls"):
        a.connect("KN4VFF", "K1ABC", timeout=10)
    kinds = net.channel.kinds()
    assert kinds[0] == "SABM" and kinds[-1] == "DM" and set(net.channel.kinds("B")) == {"DM"}
    assert last_said(a) == "K1ABC is not accepting calls"
    with pytest.raises(LinkError):
        a.write(b"x")
    b.listen("K1ABC")                                       # and once it listens the same call gets through
    a.connect("KN4VFF", "K1ABC", timeout=10)
    assert b.wait_call(5) == "KN4VFF"


def test_one_call_is_answered_for_each_listen(net):
    a, b, c = net.station("A"), net.station("B"), net.station("C")
    call(a, b)
    a.close()
    until_error(lambda: b.read_some(0.5))
    with pytest.raises(LinkError, match="not accepting calls"):
        c.connect("W9XYZ", "K1ABC", timeout=10)
    b.listen("K1ABC")
    assert b.wait_call(0.05) == ""
    c.connect("W9XYZ", "K1ABC", timeout=10)
    assert b.wait_call(5) == "W9XYZ"


def test_no_answer_at_all(net):
    a = net.station("A", n2=3)
    began = time.monotonic()
    with pytest.raises(LinkError, match="no answer from K1ABC"):
        a.connect("KN4VFF", "K1ABC", timeout=20)
    assert time.monotonic() - began < 5
    assert net.channel.kinds() == ["SABM"] * 4              # the call and three retries
    assert all(f.control == 0x3F and f.command for _, f in net.channel.log)
    assert last_said(a) and a.events == ["Calling K1ABC...", "K1ABC is not answering (try 1 of 3)",
                        "K1ABC is not answering (try 2 of 3)", "K1ABC is not answering (try 3 of 3)",
                        "no answer from K1ABC"]


def test_connect_gives_up_at_its_timeout(net):
    a = net.station("A", speed=1.0)                         # real time: T1 is six seconds
    with pytest.raises(LinkError, match="no answer from K1ABC"):
        a.connect("KN4VFF", "K1ABC", timeout=0.3)


def test_cancel_during_connect(net):
    net.channel.speed = 40                                  # T1 is 0.15 s
    a = net.station("A")
    with pytest.raises(LinkError, match="cancelled"):
        a.connect("KN4VFF", "K1ABC", timeout=20, cancel=lambda: len(net.channel.log) >= 2)
    time.sleep(0.05)
    count = len(net.channel.log)
    time.sleep(0.5)                                         # three T1s
    assert len(net.channel.log) == count <= 3               # nothing more went out
    assert last_said(a) == "cancelled"
    with pytest.raises(LinkError, match="own callsign"):
        a.connect("KN4VFF", "kn4vff-0")


def test_a_third_station_is_refused_and_the_link_survives(net):
    a, b, c = net.station("A"), net.station("B"), net.station("C")
    call(a, b)
    rnd = random.Random(7)
    to_b, to_a = rnd.randbytes(4000), rnd.randbytes(4000)
    result = {}
    busy = threading.Thread(target=lambda: result.update(got=exchange(a, b, to_b, to_a)))
    busy.start()
    with pytest.raises(LinkError, match="K1ABC is not accepting calls"):
        c.connect("W9XYZ", "K1ABC", timeout=20)
    with pytest.raises(LinkError, match="KN4VFF is not accepting calls"):
        c.connect("W9XYZ", "KN4VFF", timeout=20)
    busy.join(40)
    assert result["got"] == (to_b, to_a)
    assert a.peer == "K1ABC" and b.peer == "KN4VFF"


def test_other_ssids_are_other_stations(net):
    a, b, c = net.station("A"), net.station("B"), net.station("C", n2=2)
    b.listen("K1ABC-7")
    with pytest.raises(LinkError, match="no answer from K1ABC"):
        c.connect("W9XYZ", "K1ABC", timeout=10)             # K1ABC is not K1ABC-7: not even refused
    with pytest.raises(LinkError, match="no answer from K1ABC-8"):
        c.connect("W9XYZ", "K1ABC-8", timeout=10)
    assert net.channel.kinds("B") == [] and b.wait_call(0.05) == ""
    a.connect("KN4VFF-0", "k1abc-7", timeout=10)
    assert b.wait_call(5) == "KN4VFF"
    text = b"the same callsign at both ends works too, with another SSID"
    a.write(text)
    assert read_all(b, len(text)) == text


def test_the_other_station_vanishes_in_the_middle(net):
    a, b = net.station("A"), net.station("B")
    call(a, b)
    data = random.Random(8).randbytes(50000)
    outcome = {}

    def writer():
        try:
            a.write(data)
            outcome["wrote"] = True
        except LinkError as e:
            outcome["error"] = str(e)

    w = threading.Thread(target=writer)
    w.start()
    assert len(read_all(b, 1500)) >= 1500
    b.port.gone = True
    began = time.monotonic()
    w.join(10)
    assert outcome == {"error": "link lost: K1ABC stopped answering"}      # it never got 50,000 bytes queued
    assert until_error(lambda: a.read_some(0.5)) == "link lost: K1ABC stopped answering"
    assert time.monotonic() - began < 6
    assert "K1ABC is not answering (try 10 of 10)" in a.events
    assert last_said(a) == "link lost: K1ABC stopped answering"
    with pytest.raises(LinkError):
        a.write(b"x")
    last = [f for who, f in net.channel.log if who == "A"][-12:]
    assert [describe(f.control)[0] for f in last] == ["RR"] * 11 + ["DM"]   # eleven polls, then "no link"
    assert all(f.command and f.control & 0x10 for f in last[:11])


def test_a_slow_reader_holds_the_sender_back_with_rnr(net):
    a, b = net.station("A"), net.station("B", rx_limit=600)
    call(a, b)
    data = random.Random(9).randbytes(8000)
    w = threading.Thread(target=a.write, args=(data,))
    w.start()
    got = bytearray()
    deadline = time.monotonic() + 20
    while len(got) < len(data) and time.monotonic() < deadline:
        time.sleep(0.03)                                    # twelve seconds of link time between looks
        got += b.read_some(0.5)
    w.join(5)
    assert bytes(got) == data
    kinds = net.channel.kinds("B")
    assert "RNR" in kinds and "RR" in kinds
    assert a.peer == "K1ABC" and not any("lost" in text for text in a.events)


def test_an_idle_link_is_checked(net):
    a, b = net.station("A", t3=20.0), net.station("B")
    call(a, b)
    time.sleep(0.25)                                        # a hundred seconds of link time
    deadline = time.monotonic() + 3
    while True:
        log = list(net.channel.log)[2:]                     # after the SABM and the UA
        polls, answers = [f for who, f in log if who == "A"], [f for who, f in log if who == "B"]
        if len(answers) == len(polls) or time.monotonic() > deadline:
            break
    assert 2 <= len(polls) <= 8 and len(answers) == len(polls)
    assert all(f.command and f.control == 0x11 for f in polls)
    assert all(not f.command and f.control == 0x11 for f in answers)
    a.write(b"still here")
    assert read_all(b, 10) == b"still here"


def test_close_leaves_no_thread_and_the_link_opens_again(net):
    a, b = net.station("A"), net.station("B")
    call(a, b)
    assert len(workers()) == 2
    a.write(b"last words")
    a.close()                                               # what is queued goes out first
    a.close()
    assert read_all(b, 10) == b"last words"
    b.close()
    assert not workers()
    with pytest.raises(LinkError):
        a.connect("KN4VFF", "K1ABC")
    with pytest.raises(LinkError):
        b.read_some(0.05)
    with pytest.raises(LinkError):
        b.wait_call(0.05)
    a.open()
    b.open()
    call(a, b)
    b.write(b"again")
    assert read_all(a, 5) == b"again"


def test_at_the_real_speed_once(net):
    net.channel.speed = 1.0                                 # 1200 baud, T1 six seconds, slots of 100 ms
    a, b = net.station("A"), net.station("B")
    began = time.monotonic()
    call(a, b)
    a.close()
    took = time.monotonic() - began
    assert until_error(lambda: b.read_some(0.5)) == "Disconnected"
    assert net.channel.kinds() == ["SABM", "UA", "DISC", "UA"]
    assert 4 * 0.42 < took < 12                             # four transmissions of about 0.43 s and the waits between


def test_closing_while_the_other_station_is_gone_does_not_hang(net):
    a, b = net.station("A"), net.station("B")
    call(a, b)
    b.port.gone = True
    a.write(b"x" * 300)
    began = time.monotonic()
    a.close()
    assert time.monotonic() - began < 5 and not a._thread


# ----------------------------------------------------------------------------- byte for byte

def test_the_hand_made_frames_are_what_the_builders_make():
    assert wire(HIM, ME, 0x3F) == bytes.fromhex("966282848640EE 969C68AC8C8C61 3F")
    assert wire(ME, HIM, 0x73, response=True) == bytes.fromhex("969C68AC8C8C60 966282848640EF 73")
    assert u_frame(HIM, ME, 0x2F, True).encode() == wire(HIM, ME, 0x3F)                     # SABM, poll
    assert u_frame(ME, HIM, 0x63, True, command=False).encode() == wire(ME, HIM, 0x73, True)    # UA, final
    assert u_frame(HIM, ME, 0x43, True).encode() == wire(HIM, ME, 0x53)                     # DISC, poll
    assert u_frame(HIM, ME, 0x0F, False, command=False).encode() == wire(HIM, ME, 0x0F, True)   # DM
    assert s_frame(HIM, ME, 0x01, 3).encode() == wire(HIM, ME, 0x61, True)                  # RR 3
    assert s_frame(HIM, ME, 0x01, 3, True, command=True).encode() == wire(HIM, ME, 0x71)    # RR 3, poll
    assert s_frame(HIM, ME, 0x05, 7, True).encode() == wire(HIM, ME, 0xF5, True)            # RNR 7, final
    assert s_frame(HIM, ME, 0x09, 5).encode() == wire(HIM, ME, 0xA9, True)                  # REJ 5
    assert i_frame(HIM, ME, 2, 5, b"data").encode() == wire(HIM, ME, 0xA4, tail=b"\xF0data")
    assert i_frame(HIM, ME, 7, 0, b"", poll=True).encode() == wire(HIM, ME, 0x1E, tail=b"\xF0")
    for raw, kind, ns, nr, pf, command in (
            (wire(HIM, ME, 0x3F), "SABM", 0, 0, True, True),
            (wire(ME, HIM, 0x73, True), "UA", 0, 0, True, False),
            (wire(HIM, ME, 0x53), "DISC", 0, 0, True, True),
            (wire(HIM, ME, 0x1F, True), "DM", 0, 0, True, False),
            (wire(HIM, ME, 0x61, True), "RR", 0, 3, False, False),
            (wire(HIM, ME, 0xF5, True), "RNR", 0, 7, True, False),
            (wire(HIM, ME, 0xA9, True), "REJ", 0, 5, False, False),
            (wire(HIM, ME, 0x87, True), "FRMR", 0, 0, False, False),
            (wire(HIM, ME, 0xA4, tail=b"\xF0data"), "I", 2, 5, False, True),
            (wire(HIM, ME, 0x6F), "SABME", 0, 0, False, True)):
        frame = Frame.decode(raw)
        assert (*describe(frame.control), frame.command) == (kind, ns, nr, pf, command)
        assert (frame.dest, frame.source) in ((HIM, ME), (ME, HIM)) and frame.encode() == raw
    assert Frame.decode(wire(HIM, ME, 0xA4, tail=b"\xF0data")).info == b"data"
    # frames older than version 2.0 have both marks alike: read as commands, and what the program
    # has always written for APRS (a command) is unchanged
    old = bytearray(wire(HIM, ME, 0x3F))
    old[6] &= 0x7F
    assert Frame.decode(bytes(old)).command
    old[6] |= 0x80
    old[13] |= 0x80
    assert Frame.decode(bytes(old)).command
    assert Frame("APZHMZ", ME, ["WIDE1-1"], b">test").encode()[6] == 0xE0
    assert 1.2 < airtime([i_frame(HIM, ME, 0, 0, bytes(128))]) < 1.4


def test_calling_station_byte_for_byte(net):
    link, bench = net.bench()
    caller = threading.Thread(target=link.connect, args=(" kn4vff ", "k1abc-7"))
    caller.start()
    assert bench.next() == [wire(HIM, ME, 0x3F)]                        # SABM with the poll bit, a command
    hear(link, wire(ME, HIM, 0x73, response=True))                      # UA with the final bit
    caller.join(5)
    assert not caller.is_alive() and link.peer == HIM
    link.write(b"HELLO")
    assert bench.next() == [wire(HIM, ME, 0x00, tail=b"\xF0HELLO")]     # information frame 0, PID F0, no poll
    hear(link, wire(ME, HIM, 0x20, tail=b"\xF0HI"))                     # its frame 0, acknowledging mine
    assert bench.next() == [wire(HIM, ME, 0x21, response=True)]         # RR 1 after T2, a response
    assert link.read_some(1) == b"HI"
    hear(link, wire(ME, HIM, 0x24, tail=b"\xF0lost one before me"))     # its frame 2: frame 1 is missing
    assert bench.next() == [wire(HIM, ME, 0x29, response=True)]         # REJ 1
    hear(link, wire(ME, HIM, 0x26, tail=b"\xF0and me"))                 # frame 3: no second REJ
    assert bench.quiet()
    hear(link, wire(ME, HIM, 0x31))                                     # RR command with the poll bit
    assert bench.next() == [wire(HIM, ME, 0x31, response=True)]         # RR 1 with the final bit
    hear(link, wire(ME, HIM, 0x32, tail=b"\xF0 there"))                 # frame 1 at last, with the poll bit
    assert bench.next() == [wire(HIM, ME, 0x51, response=True)]         # RR 2, final, at once
    hear(link, wire(ME, HIM, 0x32, tail=b"\xF0 there"))                 # the same again: acknowledged, dropped
    assert bench.next() == [wire(HIM, ME, 0x51, response=True)]
    hear(link, wire(ME, HIM, 0x20, tail=b"\xF0HI"))                     # an old one without the poll bit
    assert bench.next() == [wire(HIM, ME, 0x41, response=True)]         # RR 2
    assert link.read_some(1) == b" there" and link.read_some(0.05) == b""
    closer = threading.Thread(target=link.close)
    closer.start()
    assert bench.next() == [wire(HIM, ME, 0x53)]                        # DISC with the poll bit
    hear(link, wire(ME, HIM, 0x73, response=True))
    closer.join(5)
    assert not closer.is_alive() and last_said(link) == "Disconnected"


def test_answering_station_byte_for_byte(net):
    link, bench = net.bench(rx_limit=8)
    link.listen(ME)
    assert link.wait_call(0.05) == ""
    hear(link, wire(ME, HIM, 0x2F))                                     # SABM without the poll bit
    assert bench.next() == [wire(HIM, ME, 0x63, response=True)]         # UA without the final bit
    assert link.wait_call(2) == HIM
    hear(link, wire(ME, HIM, 0x3F))                                     # it did not hear that: SABM again
    assert bench.next() == [wire(HIM, ME, 0x73, response=True)]
    hear(link, wire(ME, "W9XYZ-2", 0x3F))                               # somebody else calls meanwhile
    assert bench.next() == [wire("W9XYZ-2", ME, 0x1F, response=True)]   # DM with the final bit
    hear(link, wire(ME, "W9XYZ-2", 0x2F))
    assert bench.next() == [wire("W9XYZ-2", ME, 0x0F, response=True)]   # DM without
    hear(link, wire(ME, "W9XYZ-2", 0x11))                               # a poll from a station with no link here
    assert bench.next() == [wire("W9XYZ-2", ME, 0x1F, response=True)]
    hear(link, wire(ME, "W9XYZ-2", 0x53))                               # and its DISC
    assert bench.next() == [wire("W9XYZ-2", ME, 0x1F, response=True)]
    hear(link, wire(ME, HIM, 0x00, tail=b"\xF012345678"))               # eight bytes fill this station's buffer
    assert bench.next() == [wire(HIM, ME, 0x25, response=True)]         # RNR 1: taken, but no more for now
    hear(link, wire(ME, HIM, 0x02, tail=b"\xF0abcdefgh"))               # sent all the same: not taken
    assert bench.next() == [wire(HIM, ME, 0x25, response=True)]
    assert link.read_some(1) == b"12345678"
    assert bench.next() == [wire(HIM, ME, 0x21, response=True)]         # RR 1: there is room again
    hear(link, wire(ME, HIM, 0x02, tail=b"\xF0abcdefgh"))
    assert bench.next() == [wire(HIM, ME, 0x45, response=True)]         # RNR 2
    hear(link, wire(ME, HIM, 0x53))                                     # DISC
    assert bench.next() == [wire(HIM, ME, 0x73, response=True)]
    assert link.read_some(1) == b"abcdefgh"                             # what was received is still handed over
    with pytest.raises(LinkError, match="Disconnected"):
        link.read_some(1)
    hear(link, wire(ME, HIM, 0x3F))                                     # one call for each listen()
    assert bench.next() == [wire(HIM, ME, 0x1F, response=True)]


def test_window_slides_past_seven_and_a_partial_acknowledgement(net):
    link, bench = answering(net, window=7, paclen=4, t1=4.0)
    data = bytes(range(48))                                             # twelve frames
    link.write(data)

    def info(n: int, ns: int, nr: int = 0) -> bytes:
        return wire(HIM, ME, nr << 5 | ns << 1, tail=b"\xF0" + data[4 * n:4 * n + 4])

    assert bench.next() == [info(n, n) for n in range(7)]               # a full window in one transmission
    hear(link, wire(ME, HIM, 0x61, response=True))                      # RR 3: three of the seven
    assert bench.next() == [info(7, 7), info(8, 0), info(9, 1)]         # three more, the numbers wrap
    hear(link, wire(ME, HIM, 0x40, tail=b"\xF0ok"))                     # its frame 0, N(R) 2: all ten in
    assert bench.next() == [info(10, 2, 1), info(11, 3, 1)]             # the rest, acknowledging its frame
    assert bench.next() == [wire(HIM, ME, 0x31)]                        # T1: RR command with the poll bit
    hear(link, wire(ME, HIM, 0x71, response=True))                      # final: it has only up to frame 2
    assert bench.next() == [info(11, 3, 1)]                             # so frame 3 goes again
    hear(link, wire(ME, HIM, 0x29, response=True))                      # REJ 1: an N(R) of frames never sent
    assert until_error(lambda: link.read_some(0.2)) == "protocol error on the link with K1ABC-7"
    assert bench.next() == [wire(HIM, ME, 0x0F, response=True)]


def test_the_other_station_says_wait(net):
    link, bench = answering(net, paclen=4, t1=2.0)
    link.write(b"abcdefghij")
    assert bench.next() == [wire(HIM, ME, 0x00, tail=b"\xF0abcd"), wire(HIM, ME, 0x02, tail=b"\xF0efgh"),
                            wire(HIM, ME, 0x04, tail=b"\xF0ij")]
    hear(link, wire(ME, HIM, 0x25, response=True))                      # RNR 1: one taken, no room for more
    assert bench.next() == [wire(HIM, ME, 0x11)]                        # T1: only a poll, no data
    hear(link, wire(ME, HIM, 0x35, response=True))                      # RNR 1, final: still no room
    assert bench.next() == [wire(HIM, ME, 0x11)]
    hear(link, wire(ME, HIM, 0x31, response=True))                      # RR 1, final: go on
    assert bench.next() == [wire(HIM, ME, 0x02, tail=b"\xF0efgh"), wire(HIM, ME, 0x04, tail=b"\xF0ij")]
    hear(link, wire(ME, HIM, 0x61, response=True))
    assert bench.quiet()
    assert last_said(link) and link.events == ["Listening for calls to KN4VFF via packet", "Connected to K1ABC-7"]


def test_retries_run_out_on_the_bench(net):
    link, bench = answering(net, t1=1.0, n2=2)
    link.write(b"anyone?")
    assert bench.next() == [wire(HIM, ME, 0x00, tail=b"\xF0anyone?")]
    for _ in range(3):
        assert bench.next() == [wire(HIM, ME, 0x11)]                    # the poll, and two retries
    assert bench.next() == [wire(HIM, ME, 0x0F, response=True)]         # DM: this end has given up
    assert until_error(lambda: link.read_some(0.2)) == "link lost: K1ABC-7 stopped answering"
    assert last_said(link) and link.events[-3:] == ["K1ABC-7 is not answering (try 1 of 2)",
                                                    "K1ABC-7 is not answering (try 2 of 2)",
                                                    "link lost: K1ABC-7 stopped answering"]


def test_t1_stands_still_while_the_channel_is_busy_and_nothing_is_sent_into_it(net):
    link, bench = answering(net, t1=1.0)
    bench.is_busy = True
    link.write(b"wait for it")
    hear(link, wire(ME, HIM, 0x00, tail=b"\xF0hello"))
    assert bench.quiet(0.3)                                             # six T1s, six seconds of link time
    bench.is_busy = False
    assert bench.next() == [wire(HIM, ME, 0x20, tail=b"\xF0wait for it")]   # the acknowledgement rides along
    bench.is_busy = True
    assert bench.quiet(0.3)                                             # no poll while somebody is transmitting
    bench.is_busy = False
    assert bench.next() == [wire(HIM, ME, 0x31)]


def test_a_channel_that_never_clears(net):
    link, bench = net.bench()
    bench.is_busy = True
    with pytest.raises(LinkError, match="the channel was never clear to call K1ABC-7"):
        link.connect(ME, HIM, timeout=0.8)                              # sixteen seconds of link time
    assert bench.quiet(0.1) and not bench.bursts
    assert last_said(link) and link.events == ["Calling K1ABC-7...", "Waiting for a clear channel",
                                               "the channel was never clear to call K1ABC-7"]


def test_a_poll_not_yet_sent_is_dropped_when_the_acknowledgement_arrives(net):
    link, bench = answering(net, t1=1.0)
    link.write(b"late answer")
    assert bench.next() == [wire(HIM, ME, 0x00, tail=b"\xF0late answer")]
    link.persist = 0.0                                                  # T1 runs out, but no slot is ever taken
    time.sleep(0.25)
    hear(link, wire(ME, HIM, 0x21, response=True))                      # RR 1 after all
    link.persist = 1.0
    assert bench.quiet(0.3)                                             # so there is nothing left to ask
    link.write(b"next")
    assert bench.next() == [wire(HIM, ME, 0x02, tail=b"\xF0next")]


def test_frmr_dm_and_a_radio_that_will_not_transmit_end_the_link(net):
    link, bench = answering(net)
    hear(link, wire(ME, HIM, 0x87, response=True, tail=b"\x00\x00\x01"))
    assert until_error(lambda: link.read_some(0.2)) == "K1ABC-7 reported a protocol error"
    assert bench.next() == [wire(HIM, ME, 0x53)]
    assert last_said(link) == "K1ABC-7 reported a protocol error"

    link, bench = answering(net)
    hear(link, wire(ME, HIM, 0x0F, response=True))
    assert until_error(lambda: link.write(b"x")) == "K1ABC-7 dropped the link"

    link, bench = answering(net)
    bench.fail = "the radio is not connected"
    link.write(b"x")
    assert until_error(lambda: link.read_some(0.2)) == "cannot transmit: the radio is not connected"

    link, bench = net.bench()
    bench.fail = "PTT refused"
    with pytest.raises(LinkError, match="cannot transmit: PTT refused"):
        link.connect(ME, HIM, timeout=5)


def test_frames_that_are_not_for_this_link_change_nothing(net):
    link, bench = net.bench()
    hear(link, wire(ME, HIM, 0x3F))                                     # nobody has said who this station is
    link.listen(ME + "-7")
    for raw in (wire(ME, HIM, 0x3F), wire(ME + "-8", HIM, 0x3F), wire("W9XYZ-7", HIM, 0x3F),
                wire(ME + "-7", ME + "-7", 0x3F), wire(ME + "-7", HIM, 0x03, tail=b"\xF0>a status"),
                wire(ME + "-7", HIM, 0x73, response=True), wire(ME + "-7", HIM, 0x1F, response=True),
                wire(ME + "-7", HIM, 0x00, tail=b"\xF0data out of nowhere"), wire(ME + "-7", HIM, 0x01)):
        hear(link, raw)
    link.heard(Frame(ME + "-7", HIM, ["RELAY", "WIDE2-1"], b"", 0x3F))  # not repeated yet: not here yet
    link.heard(Frame(ME + "-7", HIM, ["RELAY*", "WIDE2-1"], b"", 0x3F))
    assert bench.quiet() and link.wait_call(0.05) == ""
    link.heard(Frame(ME + "-7", HIM, ["RELAY*", "WIDE2*"], b"", 0x3F))  # through digipeaters: refused the same way
    assert bench.next() == [Frame(HIM, ME + "-7", ["WIDE2", "RELAY"], b"", 0x1F, command=False).encode()]
    hear(link, wire(ME + "-7", HIM, 0x7F))                              # SABME: modulo 128 is not spoken here
    assert bench.next() == [wire(HIM, ME + "-7", 0x1F, response=True)]
    assert link.wait_call(0.05) == ""
    hear(link, wire(ME + "-7", HIM, 0x3F))
    assert bench.next() == [wire(HIM, ME + "-7", 0x73, response=True)]
    for raw in (wire(ME + "-7", HIM, 0x0D, response=True), wire(ME + "-7", HIM, 0xAF), wire(ME + "-7", HIM, 0xE3),
                wire(ME + "-7", HIM, 0xFF), wire(ME + "-7", HIM, 0x73, response=True),
                wire(ME + "-7", HIM, 0x03, tail=b"\xF0a UI frame"), wire(ME + "-7", "W9XYZ", 0x00, tail=b"\xF0x"),
                wire(ME + "-7", "W9XYZ", 0x73, response=True), wire(ME + "-7", "W9XYZ", 0x87, response=True)):
        hear(link, raw)
    assert bench.quiet() and link.read_some(0.05) == b""
    link.write(b"still up")
    assert bench.next() == [wire(HIM, ME + "-7", 0x00, tail=b"\xF0still up")]


def test_callsigns():
    assert callsign(" kn4vff-0 ") == "KN4VFF" and callsign("k1abc-07") == "K1ABC-7"
    for bad in ("", "KN4VFF/P", "TOOLONGCALL", "K1ABC-16", "K1ABC*"):
        with pytest.raises(LinkError):
            callsign(bad)
    with pytest.raises(ValueError):
        Link(Bench(), window=8)
    with pytest.raises(LinkError):
        Link(Bench()).listen("K1ABC")                                   # not open
    assert Link.name == "packet" and Link(Bench()).flush_input() is None


# ----------------------------------------------------------------------------- through the modem

def test_command_and_response_marks_survive_the_modem():
    frames = [u_frame("K1ABC-7", "KN4VFF", 0x2F, True),                             # SABM, poll
              u_frame("KN4VFF", "K1ABC-7", 0x63, True, command=False),              # UA, final
              i_frame("K1ABC-7", "KN4VFF", 3, 5, bytes(range(256))[:128], poll=True),
              s_frame("KN4VFF", "K1ABC-7", 0x01, 4, True),                          # RR 4, final, a response
              s_frame("KN4VFF", "K1ABC-7", 0x01, 4, True, command=True)]            # and as a poll
    gap = np.zeros(1200, dtype=np.float32)
    audio = np.concatenate([part for f in frames for part in (ax25.modulate(f), gap)])
    heard = ax25.Demodulator().feed(audio)
    assert heard == frames
    assert [f.command for f in heard] == [True, False, True, False, True]
    assert [describe(f.control) for f in heard] == [("SABM", 0, 0, True), ("UA", 0, 0, True), ("I", 3, 5, True),
                                                    ("RR", 0, 4, True), ("RR", 0, 4, True)]
    assert [f.encode()[6] & 0x80 for f in heard] == [0x80, 0, 0x80, 0, 0x80]
    assert [f.encode()[13] & 0x80 for f in heard] == [0, 0x80, 0, 0x80, 0]
