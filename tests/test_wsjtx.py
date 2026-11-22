"""The WSJT-X feed. Datagrams are built here field by field, following WSJT-X's NetworkMessage.hpp;
they have not been compared with a running WSJT-X."""

import socket
import struct
import time

import pytest
from PySide6.QtCore import QCoreApplication

from hertzmes import prop, wsjtx

app = QCoreApplication.instance() or QCoreApplication([])


def text(s):
    if s is None:
        return struct.pack(">I", 0xFFFFFFFF)
    raw = s.encode("utf-8")
    return struct.pack(">I", len(raw)) + raw


def head(kind, ident="WSJT-X", schema=2):
    return struct.pack(">III", wsjtx.MAGIC, schema, kind) + text(ident)


def heartbeat(version="2.7.0"):
    return head(0) + struct.pack(">I", 3) + text(version) + text("abc123")


def status(dial=14_074_000, mode="FT8", ident="WSJT-X", short=False):
    body = (head(1, ident) + struct.pack(">Q", dial) + text(mode) + text("K1ABC") + text("-07") + text("FT8")
            + struct.pack(">BB", 0, 0))
    if short:
        return body
    return body + struct.pack(">BII", 1, 1500, 1500) + text("N0ABC") + text("FN31") + text("FN42") \
        + struct.pack(">B", 0) + text(None) + struct.pack(">BBII", 0, 0, 0xFFFFFFFF, 15) + text("Default")


def decode(message, snr=-12, new=True, mark="~", low=False, off_air=False, ident="WSJT-X", tail=True):
    body = (head(2, ident) + struct.pack(">B", 1 if new else 0) + struct.pack(">I", 43_215_000)
            + struct.pack(">i", snr) + struct.pack(">d", 0.3) + struct.pack(">I", 1234) + text(mark) + text(message))
    return body + struct.pack(">BB", 1 if low else 0, 1 if off_air else 0) if tail else body


def test_messages_are_read():
    hb = wsjtx.parse(heartbeat())
    assert isinstance(hb, wsjtx.Heartbeat) and (hb.id, hb.version) == ("WSJT-X", "2.7.0")
    st = wsjtx.parse(status())
    assert (st.dial_hz, st.mode, st.dx_call, st.transmitting, st.de_call, st.de_grid) == \
        (14_074_000, "FT8", "K1ABC", False, "N0ABC", "FN31")
    old = wsjtx.parse(status(short=True))                    # an early version that stops after "transmitting"
    assert (old.dial_hz, old.mode, old.de_grid) == (14_074_000, "FT8", "")
    d = wsjtx.parse(decode("CQ K1ABC FN42", snr=-7))
    assert (d.new, d.ms, d.snr, d.dt, d.df, d.mode, d.message) == (True, 43_215_000, -7, 0.3, 1234, "~", "CQ K1ABC FN42")
    assert not d.low_confidence and not d.off_air
    assert wsjtx.parse(decode("CQ K1ABC FN42", tail=False)).message == "CQ K1ABC FN42"
    assert isinstance(wsjtx.parse(head(6)), wsjtx.Close)
    assert wsjtx.parse(head(3) + b"\x00") is None                                   # a type that is not read
    assert wsjtx.parse(head(2, None) + decode("CQ K1ABC FN42")[len(head(2)):]).id == ""  # Qt's null string


def qdatetime(unix, spec=1, offset=None):
    day, ms = divmod(int(unix * 1000), 86_400_000)
    raw = struct.pack(">qIB", day + 2_440_588, ms, spec)
    return raw + (struct.pack(">i", offset) if offset is not None else b"")


def logged(call="K1ABC", grid="FN42", freq=14_075_500, mode="FT8", sent="-07", rcvd="-11", started=1_795_000_000,
           ended=1_795_000_090, full=True, spec=1, offset=None):
    body = (head(5) + qdatetime(ended, spec, offset) + text(call) + text(grid) + struct.pack(">Q", freq) + text(mode)
            + text(sent) + text(rcvd))
    if full:
        body += (text("5") + text("FT8 Sent: -07  Rcvd: -11") + text("Bob") + qdatetime(started, spec, offset)
                 + text("") + text("N0ABC") + text("FN31") + text("") + text("") + text(""))
    return body


def test_a_contact_logged_in_wsjtx_is_read():
    q = wsjtx.parse(logged())
    assert isinstance(q, wsjtx.QsoLogged)
    assert (q.call, q.grid, q.freq, q.mode, q.sent, q.rcvd, q.name) == ("K1ABC", "FN42", 14_075_500, "FT8", "-07", "-11", "Bob")
    assert q.ts == 1_795_000_000 and q.comments == "FT8 Sent: -07  Rcvd: -11"       # the start, when it is given
    short = wsjtx.parse(logged(full=False))                    # an older version stops after the reports
    assert (short.call, short.ts, short.name) == ("K1ABC", 1_795_000_090, "")
    # a time given with an offset from UTC is brought back to UTC
    east = wsjtx.parse(logged(started=1_795_000_000 + 7200, ended=1_795_000_090 + 7200, spec=2, offset=7200))
    assert east.ts == 1_795_000_000
    with pytest.raises(wsjtx.FormatError):                     # a named time zone: refused, not guessed at
        wsjtx.parse(logged(spec=3))
    with pytest.raises(wsjtx.FormatError):
        wsjtx.parse(logged()[:40])


def test_listener_passes_on_logged_contacts():
    listener = wsjtx.Listener()
    got = []
    listener.logged.connect(got.append)
    assert listener.start("127.0.0.1:0")
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        out.sendto(logged("JA1XYZ", "PM95", 21_074_800), ("127.0.0.1", listener.port))
        out.sendto(logged("", "PM95"), ("127.0.0.1", listener.port))           # no callsign: nothing to log
        out.sendto(logged("W9XYZ", "", 7_074_300), ("127.0.0.1", listener.port))
        assert wait(lambda: len(got) == 2)
        assert [(q.call, q.grid, q.freq) for q in got] == [("JA1XYZ", "PM95", 21_074_800), ("W9XYZ", "", 7_074_300)]
    finally:
        out.close()
        listener.stop()


def test_anything_else_on_the_port_is_refused_not_misread():
    for junk in (b"", b"hello", struct.pack(">III", 0x12345678, 2, 2), struct.pack(">III", wsjtx.MAGIC, 9, 2),
                 decode("CQ K1ABC FN42")[:-20], head(1)[:-2]):
        with pytest.raises(wsjtx.FormatError):
            wsjtx.parse(junk)


def test_which_station_a_decode_is_from():
    st = wsjtx.parse(status(7_074_000, "FT8"))
    h = wsjtx.heard_from(wsjtx.parse(decode("CQ K1ABC FN42", snr=-7)), st)
    assert (h.call, h.grid, h.snr, h.freq, h.mode) == ("K1ABC", "FN42", -7, 7_074_000, "FT8")
    for message, call, extra in (("CQ DX JA1XYZ PM95", "JA1XYZ", "PM95"), ("N0ABC W9XYZ EN37", "W9XYZ", "EN37"),
                                 ("N0ABC W9XYZ -11", "W9XYZ", "-11"), ("K1ABC G4AAA RR73", "G4AAA", "RR73"),
                                 ("<PJ4/K1ABC> W9XYZ 73", "W9XYZ", "73"), ("CQ K1ABC FN42  ? a2", "K1ABC", "FN42")):
        h = wsjtx.heard_from(wsjtx.parse(decode(message)), st)
        assert (h.call, h.grid) == (call, extra), message
    # no status yet: the mode comes from WSJT-X's mark, the band is unknown
    h = wsjtx.heard_from(wsjtx.parse(decode("CQ K1ABC FN42", mark="+")))
    assert (h.mode, h.freq) == ("FT4", 0)
    # not stations heard now: free text, a replay, a recording, a decode WSJT-X doubts
    for d in (decode("TNX BOB 73 GL"), decode("CQ K1ABC FN42", new=False), decode("CQ K1ABC FN42", off_air=True),
              decode("CQ K1ABC FN42", low=True)):
        assert wsjtx.heard_from(wsjtx.parse(d), st) is None


def test_addresses():
    assert wsjtx.split_address("127.0.0.1:2237") == ("127.0.0.1", 2237)
    assert wsjtx.split_address("") == ("127.0.0.1", 2237) and wsjtx.split_address("224.0.0.1") == ("224.0.0.1", 2237)
    for bad in ("localhost:2237", "127.0.0.1:abc", "127.0.0.1:70000", "300.1.1.1:2237"):
        with pytest.raises(ValueError):
            wsjtx.split_address(bad)


def wait(cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_listener_end_to_end_over_real_udp():
    listener = wsjtx.Listener()
    got, states = [], []
    listener.heard.connect(got.append)
    listener.stateChanged.connect(states.append)
    assert listener.start("127.0.0.1:0") and listener.running and listener.port      # any free port
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    send = lambda data: out.sendto(data, ("127.0.0.1", listener.port))
    try:
        assert "nothing received yet" in listener.state
        send(b"not wsjt-x at all")
        send(heartbeat("2.7.0"))
        send(status(14_074_000, "FT8"))
        send(decode("CQ K1ABC FN42", snr=-7))
        send(decode("N0ABC W9XYZ -11", snr=-15))
        send(decode("TNX BOB 73 GL"))
        assert wait(lambda: len(got) == 2), (got, states)
        assert [(h.call, h.grid, h.snr, h.freq, h.mode) for h in got] == \
            [("K1ABC", "FN42", -7, 14_074_000, "FT8"), ("W9XYZ", "-11", -15, 14_074_000, "FT8")]
        assert wait(lambda: "WSJT-X 2.7.0: FT8 on 14.074 MHz, 2 station reports received." in listener.state), listener.state
        # a second program on the same computer (JTDX on another band) is kept apart
        send(status(7_074_000, "FT8", ident="JTDX"))
        send(decode("CQ G4AAA IO91", ident="JTDX"))
        assert wait(lambda: len(got) == 3) and (got[2].call, got[2].freq) == ("G4AAA", 7_074_000)
        send(head(6))
        assert wait(lambda: "has closed" in listener.state)

        # the same port cannot be listened on twice: said plainly, nothing left half open
        second = wsjtx.Listener()
        assert not second.start(f"127.0.0.1:{listener.port}") and not second.running
        assert "Another program may already be using that port" in second.state
        assert not second.start("nonsense") and "not an address" in second.state
    finally:
        out.close()
        listener.stop()
    assert not listener.running and listener.state == "The WSJT-X feed is off."
    again = wsjtx.Listener()                                 # the port is free again straight away
    assert again.start(f"127.0.0.1:{listener.port}")
    again.stop()


def test_heard_log_takes_every_station_and_remembers_where_it_was():
    log = prop.HeardLog()
    now = 1_800_000_000.0
    a = log.add("K1ABC", "FN42", -7, 14_074_000, "FT8", now - 300)
    assert (a.square, a.source) == ("FN42", "")
    b = log.add("K1ABC", "-11", -9, 14_074_000, "FT8", now - 200, "WSJT-X")     # a report this time, not a locator
    assert (b.grid, b.snr, b.source) == ("FN42", -9, "WSJT-X")                  # still placed where it said it was
    c = log.add("W9XYZ", "RR73", -3, 14_074_000, "FT8", now - 100)              # never sent a locator
    assert c.grid == "" and c.square == ""
    assert [s.call for s in log.recent(now)] == ["K1ABC"]                        # the maps want a place
    assert sorted(s.call for s in log.recent(now, located=False)) == ["K1ABC", "W9XYZ"]
    log.add("W9XYZ", "EN37", -3, 14_074_000, "FT8", now - 50)                   # now it has
    assert sorted(s.call for s in log.recent(now)) == ["K1ABC", "W9XYZ"]
    # a six-character locator is not replaced by the same square in four; a move to another square is
    log.add("G4AAA", "IO91wm", -12, 7_074_000, "JS8", now)
    assert log.add("G4AAA", "IO91", -12, 7_074_000, "JS8", now).grid == "IO91wm"
    assert log.add("G4AAA", "JO01", -12, 7_074_000, "JS8", now).grid == "JO01"
    # the logbook can supply a place, but never overrides what the station itself sent
    log.learn("JA1XYZ", "PM95")
    log.learn("K1ABC", "EM00")
    assert log.add("JA1XYZ", "", -18, 21_074_000, "FT8", now).grid == "PM95"
    assert log.add("K1ABC", "73", -7, 14_074_000, "FT8", now).grid == "FN42"
    # things that are not callsigns never get in
    for junk in ("<...>", "...", "TNX", "73", "", "CQ", "A", "K1ABC/VERY/LONG/CALL"):
        assert log.add(junk, "FN42", 0, 14_074_000, "FT8", now) is None
    assert prop.clean_grid("fn42AB") == "FN42ab" and prop.clean_grid("RR73") == "" and prop.clean_grid("-11") == ""
