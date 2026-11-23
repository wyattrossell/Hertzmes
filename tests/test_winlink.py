"""Winlink core: wl2k-go test vectors, and B2F sessions run against each other in-process.

Nothing here leaves 127.0.0.1. Vectors marked "reference" are copied from
wl2k-go's own tests/testdata; everything else only proves the two ends of this
implementation agree with each other.
"""

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hertzmes import __version__
from hertzmes.winlink import WinlinkError, b2f, lzhuf, telnet
from hertzmes.winlink.b2f import Session, secure_login_response
from hertzmes.winlink.mailbox import Mailbox
from hertzmes.winlink.message import (ACCEPT, DEFER, REJECT, Address, Message, decode_header,
                                       generate_mid, new_message, parse_date)
from hertzmes.winlink.telnet import SocketTransport

DATA = Path(__file__).parent / "data" / "winlink"
# Binary attachment: every byte value, then a stretch that does not compress.
BLOB = bytes(range(256)) * 4 + bytes((i * 197 + (i >> 3) * 31) & 0xFF for i in range(1500))
SID = f"[Hertzmes-{__version__}-B2FHM$]"


# ---- lzhuf ----------------------------------------------------------------------
# reference: samples from wl2k-go lzhuf/lzhuf_test.go
LZHUF_SAMPLES = [
    (b"\n", "0e8f01000000cb00"),
    (b"foo", "b64703000000f97ef100"),
    (b"The quick brown fox jumps over the lazy dog\r\nThe quick brown fox jumps over the lazy dog",
     "762558000000f07d3e3acfe80fd7dff7c2f77fbf607fab7f2ba04b7f6c0fcff3ff55602c3bba802303df8f"
     "68302d3f0aff3cce5bf22c"),
    (b"bar", "c7ef03000000f77b7fc0"),
]


@pytest.mark.parametrize("plain,packed", LZHUF_SAMPLES)
def test_lzhuf_reference_samples(plain, packed):
    assert lzhuf.compress(plain).hex() == packed
    assert lzhuf.decompress(bytes.fromhex(packed)) == plain


@pytest.mark.parametrize("name", ["gettysburg.txt", "LPE5NXDVLVSQ.b2f"])
def test_lzhuf_reference_testdata(name):
    plain = (DATA / name).read_bytes()
    packed = (DATA / (name + ".lzh")).read_bytes()
    assert lzhuf.decompress(packed) == plain
    assert lzhuf.compress(plain) == packed          # the reference encoder is deterministic


def test_lzhuf_roundtrip_and_errors():
    assert len(lzhuf.compress(b"")) == 6 and lzhuf.decompress(lzhuf.compress(b"")) == b""
    for data in (BLOB, b"A" * 5000, b"abc" * 3000 + BLOB + b" " * 4000):
        assert lzhuf.decompress(lzhuf.compress(data)) == data
    packed = bytearray(lzhuf.compress(b"some text that is long enough to matter" * 4))
    with pytest.raises(WinlinkError, match="too short"):
        lzhuf.decompress(packed[:5])
    with pytest.raises(WinlinkError, match="checksum"):
        lzhuf.decompress(bytes([packed[0] ^ 1]) + packed[1:])
    with pytest.raises(WinlinkError, match="checksum"):
        lzhuf.decompress(packed[:-1])
    # a valid checksum over a stream that stops early
    short = bytes(packed[2:-3])
    with pytest.raises(WinlinkError, match="ends too early"):
        lzhuf.decompress(lzhuf.crc16(short).to_bytes(2, "little") + short)


# ---- secure login ------------------------------------------------------------------
def test_secure_login_reference_vectors():
    # reference: wl2k-go fbb/secure_test.go
    assert secure_login_response("23753528", "FOOBAR") == "72768415"
    assert secure_login_response("23753528", "FooBar") == "95074758"
    assert b2f.is_login_failure("[1] Secure login failed - account password does not match."
                                " - Disconnecting (88.90.2.192)")
    assert not b2f.is_login_failure("connection lost")


# ---- message format --------------------------------------------------------------------
def test_message_reference_file_parses_and_reserialises():
    raw = (DATA / "LPE5NXDVLVSQ.b2f").read_bytes()
    m = Message.from_bytes(raw)
    assert (m.mid, m.sender, m.to, m.cc, m.mbo, m.type) == (
        "LPE5NXDVLVSQ", "LA5NTA", ["LA4TTA"], [], "LA5NTA", "Private")
    assert m.subject == "73 fra Brekke"
    assert m.date == datetime(2016, 7, 20, 19, 21, tzinfo=timezone.utc)
    assert m.body_size == len(m.body) == 104 and m.charset == "ISO-8859-1"
    assert m.text.startswith("Hei!\r\n") and "prøver meg på å sende" in m.text
    assert [(f.name, f.size) for f in m.files] == [("1469042410710.jpg", 31028)]
    assert m.files[0].data[:3] == b"\xff\xd8\xff"            # a JPEG
    assert m.to_bytes() == raw
    m.validate()
    p = m.proposal()
    assert (p.code, p.msg_type, p.mid, p.title) == ("C", "EM", "LPE5NXDVLVSQ", "73 fra Brekke")
    assert p.size == len(raw) and p.complete
    assert p.data == (DATA / "LPE5NXDVLVSQ.b2f.lzh").read_bytes()
    assert p.compressed_size == len(p.data)
    assert p.message().to_bytes() == raw


def test_new_message_roundtrip():
    m = new_message("la5nta", ["n0call", "N0CALL@winlink.org", "Someone@Example.com"],
                    "Hello æøå", "First line\nSecond line with æøå\n" + "x" * 2500,
                    [("data.bin", BLOB), ("blåbær.txt", b"")], cc=["W1AW"])
    assert len(m.mid) == 12 and m.mid.isalnum() and m.mid == m.mid.upper()
    assert m.sender == "LA5NTA" and m.mbo == "la5nta" and m.type == "Private"
    assert m.to == ["N0CALL", "N0CALL", "SMTP:Someone@Example.com"] and m.cc == ["W1AW"]
    assert m.receivers == m.to + m.cc
    assert abs((datetime.now(timezone.utc) - m.date).total_seconds()) < 120
    assert m.get("Content-Type") == "text/plain; charset=ISO-8859-1"
    lines = m.body.split(b"\r\n")
    assert lines[-1] == b"" and max(map(len, lines)) == 998    # at most 1000 with CRLF
    assert int(m.get("Body")) == len(m.body)
    wire = m.to_bytes()
    assert wire.startswith(b"Mid: " + m.mid.encode() + b"\r\nBody: ")
    assert all(b < 0x7F for b in wire[:wire.index(b"\r\n\r\n")])    # header is ASCII only
    back = Message.from_bytes(wire)
    assert back.header == m.header and back.body == m.body
    assert back.subject == "Hello æøå"
    assert back.text.startswith("First line\r\nSecond line with æøå\r\n")
    assert [(f.name, f.data) for f in back.files] == [("data.bin", BLOB), ("blåbær.txt", b"")]
    assert back.to_bytes() == wire
    assert len({generate_mid("N0CALL") for _ in range(200)}) == 200
    assert new_message("N0CALL", "W1AW", "s", "b").to == ["W1AW"]     # a bare string is one address


def test_message_header_vectors():
    # reference: wl2k-go fbb/header_test.go and message_test.go
    m = Message()
    m.subject = "Test æøå abc"
    assert m.get("Subject") == "=?ISO-8859-1?q?Test_=E6=F8=E5_abc?="
    assert m.subject == "Test æøå abc"
    m.subject = "Test 123 foo bar"
    assert m.get("Subject") == "Test 123 foo bar"
    m.set("Subject", b"test \xe6\xf8\xe5".decode("latin-1"))      # RMS Express: raw ISO-8859-1
    assert m.subject == "test æøå"
    m.set("Subject", "=?utf-8?q?=C2=A1Hola,_se=C3=B1or!?=")
    assert m.subject == "¡Hola, señor!"
    assert decode_header("æøå.txt".encode("utf-8").decode("latin-1")) == "æøå.txt"   # raw UTF-8
    assert decode_header("=?UTF-8?B?w6bDuMOl?= =?utf-8?q?_abc?=") == "æøå abc"

    when = datetime(2016, 12, 30, 1, 0, tzinfo=timezone.utc)
    for text in ("2016/12/30 01:00", "2016.12.30 01:00", "2016-12-30 01:00", "20161230010000",
                 "Fri, 30 Dec 2016 01:00:00 -0000", "Fri, 30 Dec 2016 01:00:00 GMT"):
        assert parse_date(text) == when, text
    assert parse_date("") is None

    for text, expect in {"LA5NTA": ("", "LA5NTA"), "la5nta": ("", "LA5NTA"),
                         "LA5NTA@winlink.org": ("", "LA5NTA"), "la5nta@WINLINK.org": ("", "LA5NTA"),
                         "foo@bar.baz": ("SMTP", "foo@bar.baz")}.items():
        a = Address.parse(text)
        assert (a.proto, a.addr) == expect
    assert str(Address.parse("foo@bar.baz")) == "SMTP:foo@bar.baz"


def test_message_parsing_edge_cases():
    m = new_message("LA5NTA", ["N0CALL"], "Subject", "Hello world")
    assert Message.from_bytes(b"\r\n\r\n\t " + m.to_bytes()).header == m.header
    for bad in (b"", b"\r\n\r\nfoobar", b"Mid: X\r\nBody: 5\r\n\r\nabc",
                b"Mid: X\r\nBody: 3\r\n\r\nabcdef\r\n", b"Mid: X\r\nDate: yesterday\r\nBody: 0\r\n\r\n",
                b"Mid: X\r\nBody: 1\r\nFile: 9 a.bin\r\n\r\nx\r\nshort\r\n"):
        with pytest.raises(WinlinkError):
            Message.from_bytes(bad)
    # names as Winlink Express may send them: word-encoded, raw UTF-8, raw ISO-8859-1
    for name in (b"=?ISO-8859-1?q?=E6=F8=E5.txt?=", "æøå.txt".encode("utf-8"), b"\xe6\xf8\xe5.txt"):
        got = Message.from_bytes(b"Mid: X\r\nBody: 2\r\nFile: 3 " + name + b"\r\n\r\nhi\r\nabc\r\n")
        assert (got.files[0].name, got.files[0].data, got.body) == ("æøå.txt", b"abc", b"hi")
    empty = new_message("N0CALL", ["W1AW"], "s", "b", [("foo.txt", b"")])
    assert b"File: 0 foo.txt\r\n" in empty.to_bytes()
    assert Message.from_bytes(empty.to_bytes()).files[0].size == 0


def test_message_validation():
    def broken(change):
        m = new_message("N0CALL", ["W1AW"], "Subject", "Body")
        change(m)
        with pytest.raises(WinlinkError):
            m.proposal()

    new_message("N0CALL", ["W1AW"], "Subject", "Body").validate()
    broken(lambda m: m.remove("To"))
    broken(lambda m: m.remove("From"))
    broken(lambda m: m.remove("Subject"))
    broken(lambda m: m.set("Subject", "x" * 129))
    broken(lambda m: m.set("Mid", "X" * 13))
    broken(lambda m: setattr(m, "text", ""))
    broken(lambda m: m.add_file("n" * 256, b"x"))
    broken(lambda m: m.set("Date", "soon"))


# ---- protocol lines ------------------------------------------------------------------------
def test_protocol_line_vectors():
    # reference: wl2k-go fbb/proposal_test.go, b2f_test.go, handshake_test.go, helpers_test.go
    p = b2f.parse_proposal("FC EM TJKYEIMMHSRB 527 123 0")
    assert (p.code, p.msg_type, p.mid, p.size, p.compressed_size, p.offset) == (
        "C", "EM", "TJKYEIMMHSRB", 527, 123, 0)
    # wl2k_test.go sends this proposal followed by "F> 3b"
    assert -b2f._line_sum("FC EM TJKYEIMMHSRB 527 123 0") & 0xFF == 0x3B
    for bad in ("FC EM X 1", "FC XX MID 1 2 0", "FC EM MID 1 2 0 9", "FZ EM MID 1 2 0"):
        with pytest.raises(WinlinkError):
            b2f.parse_proposal(bad)

    for line, expect in (("FS YLA3350RH", [ACCEPT, DEFER, ACCEPT, REJECT, DEFER]),
                         ("FS +=!3350-+", [ACCEPT, DEFER, ACCEPT, REJECT, ACCEPT])):
        props = [b2f.Proposal() for _ in range(5)]
        b2f.parse_proposal_answer(line, props)
        assert [p.answer for p in props] == expect
        assert [p.offset for p in props] == [0, 0, 3350, 0, 0]
    with pytest.raises(WinlinkError):
        b2f.parse_proposal_answer("FS ++", [b2f.Proposal()])
    with pytest.raises(WinlinkError):
        b2f.parse_proposal_answer("FS ?", [b2f.Proposal()])

    assert b2f._parse_fw(";FW: LE1OF la4tta|12345678") == ["LE1OF", "LA4TTA"]
    pm = b2f._parse_pm(";PM: LA5NTA FOOBARBAZ 869 SERVICE@winlink.org Your new Winlink Account")
    assert (pm.to, pm.mid, pm.size, pm.sender, pm.subject) == (
        "LA5NTA", "FOOBARBAZ", 869, "SERVICE", "Your new Winlink Account")
    assert b2f.parse_sid("[WL2K-2.8.4.8-B2FWIHJM$]") == "B2FWIHJM$"

    assert b2f._remote_error("*** Unable to decompress received binary compressed message"
                             " - Disconnecting (88.89.220.254)").startswith("Unable to decompress")
    assert b2f._remote_error("* foobar") == "foobar"
    assert b2f._remote_error("FF ***") == "" and b2f._remote_error("*") == ""


# ---- session plumbing for the tests ------------------------------------------------------------
def link():
    a, b = socket.socketpair()
    return SocketTransport(a), SocketTransport(b)


def run_both(*sessions):
    with ThreadPoolExecutor(len(sessions)) as ex:
        futures = [ex.submit(s.run) for s in sessions]
        return [f.result(timeout=10) for f in futures]


class Peer:
    """A remote station driven by hand, with its own framing code, so the
    session's block format is checked against something it did not write."""

    def __init__(self, sock):
        self.sock = sock
        sock.settimeout(5)
        self.seen = b""

    def read(self, n):
        out = b""
        while len(out) < n:
            got = self.sock.recv(n - len(out))
            assert got, "connection closed"
            out += got
        self.seen += out
        return out

    def line(self):
        out = b""
        while not out.endswith(b"\r"):
            out += self.read(1)
        return out[:-1].decode("latin-1")

    def lines(self, n):
        return [self.line() for _ in range(n)]

    def send(self, *lines):
        self.sock.sendall(b"".join(s.encode("latin-1") + b"\r" for s in lines))

    def propose(self, mid, raw, packed):
        line = f"FC EM {mid} {len(raw)} {len(packed)} 0"
        self.send(line, "F> %02X" % (-(sum(line.encode()) + 13) & 0xFF))

    def block(self):
        """Receive one message block: (title, offset, compressed data)."""
        assert self.read(1) == b"\x01"
        header = self.read(self.read(1)[0])
        title, offset, rest = header.split(b"\x00")
        assert rest == b""
        data = b""
        while True:
            kind = self.read(1)[0]
            if kind == 4:
                assert (sum(data) + self.read(1)[0]) & 0xFF == 0
                return title, offset, data
            assert kind == 2
            n = self.read(1)[0]
            assert 0 < n <= 125                      # fits an AX.25 frame of paclen 128
            data += self.read(n)

    def send_block(self, title, data, chunk=250, checksum_error=0):
        out = bytes([1, len(title) + 3]) + title + b"\x000\x00"
        for i in range(0, len(data), chunk):
            part = data[i:i + chunk]
            out += bytes([2, len(part) & 0xFF]) + part        # 256 bytes go as length 0
        self.sock.sendall(out + bytes([4, (-sum(data) + checksum_error) & 0xFF]))


def scripted(session):
    """Run a session in the background; returns (future, executor)."""
    ex = ThreadPoolExecutor(1)
    return ex.submit(session.run), ex


# ---- client against scripted CMS transcripts ---------------------------------------------------
def test_client_handshake_transcript():
    # reference: the exchange of wl2k-go fbb/wl2k_test.go TestSessionCMS / TestSessionCMSv4
    a, b = socket.socketpair()
    seen = []
    s = Session(SocketTransport(a), "la5nta", "la1b-10", "JO39EQ", answer=lambda p: DEFER,
                on_event=lambda k, t: seen.append((k, t)), timeout=5)
    fut, ex = scripted(s)
    peer = Peer(b)
    peer.send("[WL2K-4.0-B2FWIHJM$]", "Foobar should be ignored",
              "*** MTD Stats Total connects = 2580 Total messages = 3900", "Test CMS >")
    assert peer.lines(4) == [";FW: LA5NTA", SID, "; LA1B-10 DE LA5NTA (JO39EQ)", "FF"]
    peer.send(";PM: LA5NTA TJKYEIMMHSRB 123 someone@example.com", ";WARNING: Foo bar baz",
              "FC EM TJKYEIMMHSRB 527 123 0", "F> 3b")
    assert peer.line() == "FS ="
    assert peer.line() == "FF"
    peer.send(";WARNING: Foo bar baz", "FQ")
    res = fut.result(10)
    ex.shutdown()
    assert res.ok and res.completed and res.remote_sid == "B2FWIHJM$"
    assert not (res.sent or res.received or res.errors)
    assert ("rx", "Test CMS >") in seen and ("tx", "FF") in seen
    assert s.run() is res                                   # a session is used once


def test_client_sends_to_scripted_cms():
    a, b = socket.socketpair()
    msg = new_message("LA5NTA", ["someone@example.com"], "Høy prioritet", "Body text\n",
                      [("data.bin", BLOB)])
    raw = msg.to_bytes()
    packed = lzhuf.compress(raw)
    seen, sent = [], []
    s = Session(SocketTransport(a), "LA5NTA", "wl2k", "JO39EQ", password="FOOBAR", outbound=[msg],
                on_event=lambda k, t: seen.append((k, t)),
                on_sent=lambda mid, had: sent.append((mid, had)), timeout=5)
    fut, ex = scripted(s)
    peer = Peer(b)
    peer.send("[WL2K-5.0-B2FWIHJM$]", ";PQ: 23753528", "CMS via TEST >")
    assert peer.lines(4) == [";FW: LA5NTA", SID, ";PR: 72768415", "; WL2K DE LA5NTA (JO39EQ)"]
    prop = peer.line()
    assert prop == f"FC EM {msg.mid} {len(raw)} {len(packed)} 0"
    assert peer.line() == "F> %02X" % (-(sum(prop.encode()) + 13) & 0xFF)
    peer.send("FS +")
    title, offset, data = peer.block()
    assert (title, offset) == (b"=?utf-8?q?H=C3=B8y_prioritet?=", b"0")
    assert data == packed and lzhuf.decompress(data) == raw
    assert not sent                                         # not "sent" until confirmed
    peer.send("FF")
    assert peer.line() == "FQ"
    res = fut.result(10)
    ex.shutdown()
    assert res.ok and res.sent == [msg.mid] and sent == [(msg.mid, False)]
    kinds = {k for k, _ in seen}
    assert {"rx", "tx", "status", "progress"} <= kinds and "error" not in kinds
    assert b"FOOBAR" not in peer.seen                       # only the hash goes on the air


def test_client_receives_reference_message_from_scripted_cms():
    raw = (DATA / "LPE5NXDVLVSQ.b2f").read_bytes()
    packed = (DATA / "LPE5NXDVLVSQ.b2f.lzh").read_bytes()   # compressed by the reference
    a, b = socket.socketpair()
    stored = []
    s = Session(SocketTransport(a), "LA4TTA", "WL2K", "JP50", on_received=stored.append, timeout=5)
    fut, ex = scripted(s)
    peer = Peer(b)
    peer.send("[WL2K-5.0-B2FWIHJM$]", "CMS via TEST >")
    assert peer.lines(4)[3] == "FF"
    peer.send(";PM: LA4TTA LPE5NXDVLVSQ 31380 LA5NTA 73 fra Brekke")
    peer.propose("LPE5NXDVLVSQ", raw, packed)
    assert peer.line() == "FS +"
    peer.send_block(b"73 fra Brekke", packed, chunk=256)
    assert peer.line() == "FF"
    peer.send("FQ")
    res = fut.result(10)
    ex.shutdown()
    assert res.ok and len(res.received) == 1 and stored == res.received
    assert res.received[0].to_bytes() == raw


def test_bad_block_checksum_is_refused():
    msg = new_message("SERVICE", ["LA5NTA"], "Hello", "Body\n", [("data.bin", BLOB)])
    raw = msg.to_bytes()
    packed = lzhuf.compress(raw)
    a, b = socket.socketpair()
    s = Session(SocketTransport(a), "LA5NTA", "WL2K", "JO39EQ", timeout=5)
    fut, ex = scripted(s)
    peer = Peer(b)
    peer.send("[WL2K-5.0-B2FWIHJM$]", "CMS via TEST >")
    peer.lines(4)
    peer.propose(msg.mid, raw, packed)
    assert peer.line() == "FS +"
    peer.send_block(b"Hello", packed, checksum_error=1)
    assert peer.line() == "*** bad checksum"                # so the CMS keeps the message
    res = fut.result(10)
    ex.shutdown()
    assert res.errors == ["bad checksum"] and not res.received and not res.ok


def test_session_failures():
    # the remote never speaks B2
    a, b = socket.socketpair()
    fut, ex = scripted(Session(SocketTransport(a), "LA5NTA", "X", timeout=5))
    Peer(b).send("[OLDBBS-1.0-FHM$]", "x >")
    assert "B2" in fut.result(10).errors[0]
    # a challenge but no password to answer it with
    a, b = socket.socketpair()
    fut2, ex2 = scripted(Session(SocketTransport(a), "LA5NTA", "X", timeout=5))
    Peer(b).send("[WL2K-5.0-B2FWIHJM$]", ";PQ: 12345678", "CMS >")
    assert "password" in fut2.result(10).errors[0]
    # the link goes away in the middle of the session
    a, b = socket.socketpair()
    s3 = Session(SocketTransport(a), "LA5NTA", "X", timeout=5)
    fut3, ex3 = scripted(s3)
    peer = Peer(b)
    peer.send("[WL2K-5.0-B2FWIHJM$]", "CMS >")
    peer.lines(4)
    b.close()
    res = fut3.result(10)
    assert res.errors and not res.completed and not res.ok
    # silence: the idle timeout ends the session, and so does abort()
    a, b = socket.socketpair()
    t0 = time.monotonic()
    res = Session(SocketTransport(a), "LA5NTA", "X", timeout=0.2).run()
    assert "timed out" in res.errors[0] and time.monotonic() - t0 < 2
    a2, b2 = socket.socketpair()
    s5 = Session(SocketTransport(a2), "LA5NTA", "X", timeout=30)
    threading.Timer(0.1, s5.abort).start()
    assert s5.run().errors == ["session aborted"]
    for e in (ex, ex2, ex3):
        e.shutdown()


# ---- two sessions against each other (own implementation at both ends) -----------------------
def test_two_stations_exchange_both_ways():
    ta, tb = link()
    to_master = new_message("LA5NTA", ["N0CALL"], "Hello from the field",
                            "Line one\nLine two\n", [("photo.bin", BLOB)])
    to_client = new_message("N0CALL", ["LA5NTA"], "Svar æøå", "Text with æøå\n",
                            [("a.txt", b"hi"), ("b.bin", BLOB[::-1])])
    elsewhere = new_message("LA5NTA", ["W1AW"], "Not for this station", "x\n")
    client = Session(ta, "la5nta", "n0call", "JO39EQ", password="s3cret",
                     outbound=[to_master, elsewhere], timeout=5)
    master = Session(tb, "N0CALL", "LA5NTA", "FN20", password="s3cret", outbound=[to_client],
                     master=True, motd=["Welcome to N0CALL"], timeout=5)
    rc, rm = run_both(client, master)
    assert rc.ok and rm.ok, (rc.errors, rm.errors)
    assert rc.remote_sid == rm.remote_sid == "B2FHM$"
    # a station that collects for N0CALL only is not given mail for anyone else
    assert rc.sent == [to_master.mid] and rm.sent == [to_client.mid]
    assert client.remote_fw == ["N0CALL"] and master.remote_fw == ["LA5NTA"]

    (got,) = rm.received
    assert got.to_bytes() == to_master.to_bytes()
    assert (got.subject, got.sender, got.to) == ("Hello from the field", "LA5NTA", ["N0CALL"])
    assert got.text == "Line one\r\nLine two\r\n"
    assert [(f.name, f.data) for f in got.files] == [("photo.bin", BLOB)]

    (got,) = rc.received
    assert got.to_bytes() == to_client.to_bytes()
    assert (got.subject, got.text) == ("Svar æøå", "Text with æøå\r\n")
    assert [(f.name, f.data) for f in got.files] == [("a.txt", b"hi"), ("b.bin", BLOB[::-1])]


def test_wrong_secure_login_password_is_rejected():
    ta, tb = link()
    msg = new_message("LA5NTA", ["N0CALL"], "Secret", "x\n")
    waiting = new_message("N0CALL", ["LA5NTA"], "Waiting", "y\n")
    client = Session(ta, "LA5NTA", "N0CALL", "JO39EQ", password="wrong", outbound=[msg], timeout=5)
    master = Session(tb, "N0CALL", "LA5NTA", "FN20", password="right", outbound=[waiting],
                     master=True, timeout=5)
    rc, rm = run_both(client, master)
    assert rc.login_failed and not rc.ok and not rc.completed
    assert "Secure login failed" in rm.errors[0]
    assert not (rc.sent or rc.received or rm.sent or rm.received)
    # no answer at all is no better
    ta, tb = link()
    client = Session(ta, "LA5NTA", "N0CALL", "JO39EQ", outbound=[msg], timeout=5)
    master = Session(tb, "N0CALL", "LA5NTA", "FN20", password="right", master=True, timeout=5)
    rc, rm = run_both(client, master)
    assert rc.errors and rm.errors and not rm.received


def test_rejected_and_deferred_proposals():
    ta, tb = link()
    msgs = [new_message("LA5NTA", ["N0CALL"], f"Message {i}", "x\n" * (i + 1)) for i in range(3)]
    back = new_message("N0CALL", ["LA5NTA"], "Too big for now", "y\n")
    verdict = {msgs[0].mid: REJECT, msgs[1].mid: DEFER, msgs[2].mid: ACCEPT}
    offered, reported = [], []
    client = Session(ta, "LA5NTA", "N0CALL", "JO39EQ", outbound=msgs,
                     answer=lambda p: offered.append((p.mid, p.size)) or DEFER,
                     on_sent=lambda mid, had: reported.append((mid, had)), timeout=5)
    master = Session(tb, "N0CALL", "LA5NTA", "FN20", outbound=[back], master=True,
                     answer=lambda p: verdict[p.mid], timeout=5)
    rc, rm = run_both(client, master)
    assert rc.ok and rm.ok, (rc.errors, rm.errors)
    assert rc.rejected == [msgs[0].mid] and rc.deferred == [msgs[1].mid] and rc.sent == [msgs[2].mid]
    assert sorted(reported) == sorted([(msgs[0].mid, True), (msgs[2].mid, False)])
    assert [m.mid for m in rm.received] == [msgs[2].mid]
    # the other direction: we deferred what the master offered
    assert offered == [(back.mid, len(back.to_bytes()))]
    assert rm.deferred == [back.mid] and not rm.sent and not rc.received


def test_blocks_of_five_and_precedence_order():
    ta, tb = link()
    subjects = ["Just a test", "Re://WL2K O/Very important", "//WL2K R/Read this sometime, or don't",
                "//WL2K P/ Pretty important", "//WL2K Z/The world is on fire!", "Sixth", "Seventh"]
    msgs = [new_message("LA5NTA", ["N0CALL"], s, "Satisfies validation") for s in subjects]
    lines = []
    client = Session(ta, "LA5NTA", "N0CALL", outbound=msgs, timeout=5,
                     on_event=lambda k, t: lines.append(t) if k == "tx" else None)
    master = Session(tb, "N0CALL", "LA5NTA", master=True, timeout=5)
    rc, rm = run_both(client, master)
    assert rc.ok and rm.ok, (rc.errors, rm.errors)
    assert sorted(rc.sent) == sorted(m.mid for m in msgs)
    got = [m.subject for m in rm.received]
    # flash, immediate, priority first; routine traffic follows smallest first
    assert got[:3] == ["//WL2K Z/The world is on fire!", "Re://WL2K O/Very important",
                       "//WL2K P/ Pretty important"]
    assert sorted(got) == sorted(subjects)
    proposals = [i for i, t in enumerate(lines) if t.startswith("FC ")]
    prompts = [i for i, t in enumerate(lines) if t.startswith("F> ")]
    assert len(proposals) == 7 and len(prompts) == 2
    assert sum(1 for i in proposals if i < prompts[0]) == 5          # five to a block


# ---- mailbox ----------------------------------------------------------------------------------
def test_mailbox(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path))
    box = Mailbox()
    assert box.root == tmp_path / "winlink"
    assert all((box.root / f).is_dir() for f in ("inbox", "outbox", "sent"))

    out = new_message("N0CALL", ["W1AW", "x@example.com"], "Outbound æ", "Body\n", [("f.bin", BLOB)])
    path = box.save("outbox", out)
    assert path == box.root / "outbox" / f"{out.mid}.b2f" and path.read_bytes() == out.to_bytes()
    (e,) = box.list("outbox")
    assert (e.mid, e.folder, e.subject, e.sender, e.to, e.unread, e.attachments) == (
        out.mid, "outbox", "Outbound æ", "N0CALL", ["W1AW", "SMTP:x@example.com"], False, ["f.bin"])
    assert e.size == len(out.to_bytes()) and e.date == out.date
    box.move(out.mid, "outbox", "sent")
    assert box.list("outbox") == [] and box.exists("sent", out.mid) and not box.exists("outbox", out.mid)
    assert box.read("sent", out.mid).to_bytes() == out.to_bytes()

    old = new_message("W1AW", ["N0CALL"], "Older", "1\n")
    old.date = datetime(2020, 1, 1, tzinfo=timezone.utc)
    new = new_message("W1AW", ["N0CALL"], "Newer", "2\n")
    box.save("inbox", old, unread=True)
    box.save("inbox", new, unread=True)
    assert old.get("X-Unread") == ""                         # the caller's object is not marked
    assert [e.subject for e in box.list("inbox")] == ["Newer", "Older"]
    assert box.unread_count() == 2
    assert box.read("inbox", old.mid, mark_read=False).to_bytes() == old.to_bytes()
    assert box.unread_count() == 2
    assert box.read("inbox", old.mid).to_bytes() == old.to_bytes()     # reading marks it read
    assert box.unread_count() == 1
    assert [e.unread for e in box.list("inbox")] == [True, False]
    box.set_unread("inbox", old.mid, True)
    assert box.unread_count() == 2
    box.set_unread("inbox", old.mid, False)
    assert (box.root / "inbox" / f"{old.mid}.b2f").read_bytes() == old.to_bytes()

    box.delete("inbox", old.mid)
    assert [e.mid for e in box.list("inbox")] == [new.mid]
    for call in (lambda: box.read("inbox", old.mid), lambda: box.delete("inbox", old.mid),
                 lambda: box.move(old.mid, "inbox", "sent"), lambda: box.list("drafts"),
                 lambda: box.save("../outside", new)):
        with pytest.raises(WinlinkError):
            call()

    # a damaged file does not break the list; a file not named after its MID is still found
    (box.root / "inbox" / "junk.b2f").write_bytes(b"not a message")
    (box.root / "inbox" / "renamed.b2f").write_bytes(old.to_bytes())
    assert sorted(e.mid for e in box.list("inbox")) == sorted([new.mid, old.mid])
    assert box.read("inbox", old.mid).subject == "Older"
    assert Mailbox(tmp_path / "elsewhere").root == tmp_path / "elsewhere"


def test_mailbox_hostile_mid_stays_inside(tmp_path):
    box = Mailbox(tmp_path / "box")
    for mid in ("..\\..\\evil", "../../evil", "NUL", "a:b", "C:\\x"):
        m = new_message("W1AW", ["N0CALL"], "s", "b\n")
        m.set("Mid", mid)
        path = box.save("inbox", m, unread=True)
        assert path.parent == box.root / "inbox" and path.is_file()
        assert box.read("inbox", mid).mid == mid
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == sorted(
        p.name for p in (box.root / "inbox").iterdir())


# ---- telnet login and the exchange helper --------------------------------------------------------
def test_telnet_login_and_full_exchange(tmp_path):
    box = Mailbox(tmp_path / "box")
    out = new_message("LA5NTA", ["someone@example.com"], "Outbound", "Hello\n", [("blob.bin", BLOB)])
    box.save("outbox", out)
    waiting = new_message("SERVICE", ["LA5NTA"], "Welcome", "Your account\n", [("info.bin", BLOB)])
    w_raw = waiting.to_bytes()
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    log = {}

    def cms():
        conn, _ = srv.accept()
        peer = log["peer"] = Peer(conn)
        conn.sendall(b"Callsign :\r")
        log["call"] = peer.line()
        conn.sendall(b"Password :\r")
        log["telnet password"] = peer.line()
        peer.send("[WL2K-5.0-B2FWIHJM$]", ";PQ: 23753528", "CMS via TEST >")
        log["handshake"] = peer.lines(4)
        log["proposal"] = peer.line()
        peer.line()
        peer.send("FS +")
        log["block"] = peer.block()
        peer.propose(waiting.mid, w_raw, lzhuf.compress(w_raw))
        log["answer"] = peer.line()
        peer.send_block(b"Welcome", lzhuf.compress(w_raw))
        log["turn"] = peer.line()
        peer.send("FQ")

    with ThreadPoolExecutor(1) as ex:
        server = ex.submit(cms)
        t = telnet.connect_cms("la5nta", "FOOBAR", host="127.0.0.1", port=srv.getsockname()[1],
                               timeout=5)
        assert t.target == "WL2K"
        events = []
        res = telnet.exchange(t, box, "LA5NTA", "JO39EQ", "FOOBAR",
                              on_event=lambda k, s: events.append((k, s)), timeout=5)
        server.result(10)
    srv.close()
    assert res.ok, res.errors
    assert (log["call"], log["telnet password"]) == ("LA5NTA", "CMSTelnet")
    assert log["handshake"] == [";FW: LA5NTA", SID, ";PR: 72768415", "; WL2K DE LA5NTA (JO39EQ)"]
    assert b"FOOBAR" not in log["peer"].seen                 # the account password stays home
    assert lzhuf.decompress(log["block"][2]) == out.to_bytes()
    assert (log["answer"], log["turn"]) == ("FS +", "FF")

    assert res.sent == [out.mid] and [m.mid for m in res.received] == [waiting.mid]
    assert box.list("outbox") == [] and [e.mid for e in box.list("sent")] == [out.mid]
    (e,) = box.list("inbox")
    assert (e.mid, e.unread, e.subject, e.attachments) == (waiting.mid, True, "Welcome", ["info.bin"])
    got = box.read("inbox", waiting.mid)
    assert got.to_bytes() == w_raw and got.files[0].data == BLOB
    assert ("status", "session complete") in events
    with pytest.raises(Exception):
        t.write(b"x")                                        # exchange closed the transport


def test_telnet_refused_login_is_reported_in_the_servers_words(tmp_path):
    """A server that refuses the password says so and drops the connection at once. Mail offered
    after that would make the network throw its words away (a reset): the session waits for the
    refusal before it offers anything, so the operator is told what was wrong."""
    import struct
    box = Mailbox(tmp_path / "box")
    box.save("outbox", new_message("LA5NTA", ["someone@example.com"], "Outbound", "Hello\n"))
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    log = {}

    def cms():
        conn, _ = srv.accept()
        peer = log["peer"] = Peer(conn)
        conn.sendall(b"Callsign :\r")
        peer.line()
        conn.sendall(b"Password :\r")
        peer.line()
        peer.send("[WL2K-5.0-B2FWIHJM$]", ";PQ: 23753528", "CMS via TEST >")
        log["handshake"] = peer.lines(4)
        time.sleep(0.2)                                      # it looks the account up
        peer.send("*** [1] Secure login failed - account password does not match. - Disconnecting")
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
        time.sleep(0.3)
        conn.close()                                         # abruptly: a reset, as a busy server does

    with ThreadPoolExecutor(1) as ex:
        server = ex.submit(cms)
        t = telnet.connect_cms("la5nta", "WRONG", host="127.0.0.1", port=srv.getsockname()[1], timeout=5)
        events = []
        res = telnet.exchange(t, box, "LA5NTA", "JO39EQ", "WRONG",
                              on_event=lambda k, s: events.append((k, s)), timeout=5)
        server.result(10)
    srv.close()
    assert res.login_failed, res.errors
    assert "account password does not match" in res.errors[0]
    assert not any(k == "tx" and s.startswith("F") for k, s in events)      # no mail was offered
    assert len(box.list("outbox")) == 1 and box.list("sent") == []          # and it is still waiting


def test_telnet_server_that_hangs_up_after_the_login_without_a_word(tmp_path):
    """Nothing at all after the login answer, then the connection is gone: the operator is told
    what that usually means, instead of only "connection lost"."""
    box = Mailbox(tmp_path / "box")
    box.save("outbox", new_message("LA5NTA", ["someone@example.com"], "Outbound", "Hello\n"))
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def cms():
        conn, _ = srv.accept()
        peer = Peer(conn)
        conn.sendall(b"Callsign :\r")
        peer.line()
        conn.sendall(b"Password :\r")
        peer.line()
        peer.send("[WL2K-5.0-B2FWIHJM$]", ";PQ: 23753528", "CMS via TEST >")
        peer.lines(4)
        conn.close()

    with ThreadPoolExecutor(1) as ex:
        server = ex.submit(cms)
        t = telnet.connect_cms("la5nta", "WRONG", host="127.0.0.1", port=srv.getsockname()[1], timeout=5)
        res = telnet.exchange(t, box, "LA5NTA", "JO39EQ", "WRONG", timeout=5)
        server.result(10)
    srv.close()
    assert not res.completed and not res.login_failed
    assert "connection" in res.errors[0] and "did not accept the password" in res.errors[0], res.errors
    assert len(box.list("outbox")) == 1


def test_exchange_refuses_what_the_inbox_already_holds(tmp_path):
    box = Mailbox(tmp_path / "box")
    have = new_message("N0CALL", ["LA5NTA"], "Seen before", "x\n")
    fresh = new_message("N0CALL", ["LA5NTA"], "New", "y\n")
    box.save("inbox", have)
    box.save("outbox", new_message("LA5NTA", ["N0CALL"], "Report", "z\n"))
    (box.root / "outbox" / "junk.b2f").write_bytes(b"garbage")      # ignored, left in place
    ta, tb = link()
    master = Session(tb, "N0CALL", "LA5NTA", "FN20", outbound=[have, fresh], master=True, timeout=5)
    with ThreadPoolExecutor(1) as ex:
        fut = ex.submit(master.run)
        res = telnet.exchange(ta, box, "LA5NTA", "JO39EQ", target="N0CALL", timeout=5)
        rm = fut.result(10)
    assert res.ok and rm.ok, (res.errors, rm.errors)
    assert rm.rejected == [have.mid] and rm.sent == [fresh.mid]
    assert [m.subject for m in rm.received] == ["Report"]
    assert sorted(e.subject for e in box.list("inbox")) == ["New", "Seen before"]
    assert [e.unread for e in box.list("inbox") if e.subject == "New"] == [True]
    assert [e.subject for e in box.list("sent")] == ["Report"]
    assert [p.name for p in (box.root / "outbox").iterdir()] == ["junk.b2f"]


def test_telnet_login_failures(tmp_path):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    t0 = time.monotonic()
    with pytest.raises(WinlinkError, match="logging in"):    # connects, but no prompt ever comes
        telnet.connect_cms("N0CALL", host="127.0.0.1", port=port, timeout=0.3)
    srv.close()
    with pytest.raises(WinlinkError, match="cannot connect"):
        telnet.connect_cms("N0CALL", host="127.0.0.1", port=port, timeout=0.3)
    assert time.monotonic() - t0 < 3
    # exchange reports a dead link in the result instead of raising
    a, b = socket.socketpair()
    b.close()
    res = telnet.exchange(SocketTransport(a), Mailbox(tmp_path), "N0CALL", "FN20", timeout=1)
    assert res.errors and not res.ok
