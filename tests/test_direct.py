"""Direct mail: two Hertzmes stations exchanging stored messages with no gateway between them,
their Diffie-Hellman keys, and what the keys are used for.

Every station here is the program's own code, talking over 127.0.0.1 or a pretend modem.
"""

import socket
import time

import pytest

from hertzmes import direct, secure
from hertzmes.config import Settings
from hertzmes.direct import Direct, DirectError, Identity
from hertzmes.secretstore import SecretStore
from hertzmes.winlink import new_message, telnet
from hertzmes.winlink.b2f import Session
from hertzmes.winlink.telnet import SocketTransport

from .test_tnc import FakeModem


def wait(cond, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Station:
    """One station: its settings, secrets, mail and keys in a folder of its own."""

    def __init__(self, tmp_path, call, **settings):
        self.home = tmp_path / call
        self.home.mkdir(exist_ok=True)
        self.settings = Settings(self.home / "settings.json")
        self.secrets = SecretStore(self.home / "secrets.json")
        for key, value in {"callsign": call, "grid": "EM77", "direct_net": "local",
                           "direct_port": free_port(), **settings}.items():
            self.settings.set(key, value)
        self.events, self.ptt, self.mail, self.lines = [], [], [], []
        self.d = Direct(self.settings, self.secrets, root=self.home / "direct",
                        on_event=self.events.append, key_radio=self.ptt.append)
        self.d.on_mail = self.mail.append
        self.call = call

    def answer(self):
        self.settings.set("direct_answer", True)
        self.d.apply()
        assert self.d.running and (self.d.port or self.settings.get("direct_net") == "off"), self.events
        return self

    def write(self, to, subject="Hello", text="Line one\n"):
        m = new_message(self.call, [to], subject, text)
        self.d.box.save("outbox", m)
        return m

    def ring(self, other, as_call=None):
        """Call `other` over the internet link and run one contact."""
        self.lines = []
        t = self.d.connect_net(as_call or other.call, f"127.0.0.1:{other.d.port}")
        return self.d.call(t, as_call or other.call, on_event=lambda kind, text: self.lines.append((kind, text)),
                           timeout=5)

    def sent_lines(self, head):
        return [text for kind, text in self.lines if kind == "tx" and text.startswith(head)]

    def got_lines(self, head):
        return [text for kind, text in self.lines if kind == "rx" and text.startswith(head)]

    def folder(self, name):
        return [(e.sender, e.subject) for e in self.d.box.list(name)]

    def said(self, text):
        # (the answering side writes its summary a moment after the caller's session has ended)
        return wait(lambda: any(text in e for e in self.events), 3.0)

    def close(self):
        self.d.stop()


@pytest.fixture
def pair(tmp_path):
    a, b = Station(tmp_path, "W1AW"), Station(tmp_path, "N0ABC")
    a.answer()
    yield a, b
    a.close()
    b.close()


# ---- the keys themselves ----------------------------------------------------------------------
def test_two_stations_work_out_the_same_secret_and_a_third_cannot(tmp_path):
    a, b, c = (Identity.load(SecretStore(tmp_path / f"{n}.json")) for n in "abc")
    assert len(a.public) == 32 and a.public != b.public
    assert a.message_key(b.public) == b.message_key(a.public)
    assert a.message_key(b.public) != a.message_key(c.public) != c.message_key(b.public)
    # the proof a caller gives fits only that challenge, that pair and those callsigns
    proof = b.proof(a.public, "AB12", "N0ABC", "W1AW")
    assert proof == a.proof(b.public, "AB12", "N0ABC/P", "W1AW-5")       # the same station, written otherwise
    assert proof != a.proof(b.public, "AB13", "N0ABC", "W1AW")
    assert proof != a.proof(b.public, "AB12", "N0XYZ", "W1AW")
    assert proof != c.proof(a.public, "AB12", "N0ABC", "W1AW")
    # a fingerprint is sixteen characters, the same wherever it is worked out
    assert direct.fingerprint(a.public) == a.fingerprint and len(a.fingerprint) == 16
    assert direct.spaced("0123456789ABCDEF") == "0123 4567 89AB CDEF"
    # sealed for one pair, in the form the SECURE page uses; nobody else's key opens it
    sealed = secure.encrypt(a.message_key(b.public), "meet at the north gate")
    assert sealed.startswith("FDX") and "north" not in sealed
    assert secure.decrypt({"x": b.message_key(a.public)}, sealed).text == "meet at the north gate"
    with pytest.raises(secure.SecureError):
        secure.decrypt({"x": c.message_key(a.public)}, sealed)


def test_the_private_key_is_made_once_and_kept(tmp_path):
    store = SecretStore(tmp_path / "s.json")
    assert Identity.load(store, create=False) is None
    first = Identity.load(store)
    assert Identity.load(SecretStore(tmp_path / "s.json")).public == first.public
    assert first.fingerprint not in (tmp_path / "s.json").read_text()
    assert secure.b32(first.public) not in (tmp_path / "s.json").read_text()      # nor is anything else of it in clear
    store._d[direct.SECRET_NAME] = "bm90IHdoYXQgV2luZG93cyB3cm90ZQ=="
    assert Identity.load(store, create=False) is None        # unreadable (another login's file): not a crash


def test_a_kept_key_is_never_replaced(tmp_path):
    book = direct.KeyBook(tmp_path / "keys.json")
    one, two = (Identity.load(SecretStore(tmp_path / f"{n}.json")).public for n in "12")
    book.add("N0ABC/P", one)
    assert book.get("n0abc-7").public == one and book.get("N0ABC").call == "N0ABC"
    book.add("N0ABC", one)                                   # the same key again: nothing to do
    with pytest.raises(DirectError, match="different key"):
        book.add("N0ABC", two)
    book.set_checked("N0ABC", True)
    again = direct.KeyBook(tmp_path / "keys.json")           # as after a restart
    assert again.get("N0ABC").public == one and again.get("N0ABC").checked
    again.forget("N0ABC")
    again.add("N0ABC", two)
    assert direct.KeyBook(tmp_path / "keys.json").get("N0ABC").public == two


# ---- a first contact ----------------------------------------------------------------------------
def test_first_contact_exchanges_keys_and_mail_both_ways(pair):
    a, b = pair
    a.write("N0ABC", "From the answering station", "held until N0ABC calls\n")
    b.write("W1AW", "From the caller", "carried by the call\n")
    b.write("K9ZZZ", "For somebody else", "stays where it is\n")
    res = b.ring(a)
    assert res.ok, (res.errors, a.events)
    # each now holds the other's key, and both said so with the fingerprint to compare
    assert a.d.book.get("N0ABC").public == b.d.identity().public
    assert b.d.book.get("W1AW").public == a.d.identity().public
    assert a.said("First contact with N0ABC") and b.said("First contact with W1AW")
    assert a.said("A direct-mail key was made for this station") and b.said("A direct-mail key was made")
    assert direct.spaced(b.d.identity().fingerprint) in "".join(a.events)
    # both keys travelled, and no proof was asked: there was nothing to check it against
    assert len(b.sent_lines(";PK:")) == 1 and len(b.got_lines(";PK:")) == 1 and not b.sent_lines(";HP:")
    # the mail went both ways; the message for a third station did not move
    assert a.folder("inbox") == [("N0ABC", "From the caller")] and wait(lambda: a.mail)
    assert b.folder("inbox") == [("W1AW", "From the answering station")]
    assert a.folder("sent") == [("W1AW", "From the answering station")] and not a.folder("outbox")
    assert b.folder("outbox") == [("N0ABC", "For somebody else")]
    assert b.d.box.list("inbox")[0].unread
    assert a.said("N0ABC: took 1, gave 1.")
    path = a.home / "direct" / "last_session.txt"
    assert wait(lambda: path.exists() and "outcome: no errors" in path.read_text())
    assert "station: N0ABC" in path.read_text()


def test_later_contacts_send_no_keys_and_the_caller_proves_itself(pair):
    a, b = pair
    assert b.ring(a).ok
    a.write("N0ABC", "Second", "x\n")
    res = b.ring(a)
    assert res.ok, res.errors
    assert not b.sent_lines(";PK:") and not b.got_lines(";PK:")              # the keys are held: not sent again
    assert len(b.sent_lines(";HP:")) == 1                                    # the proof
    hk = b.got_lines(";HK:")[0].split()
    assert hk[1:4] == ["W1AW", a.d.identity().fingerprint, b.d.identity().fingerprint] and len(hk) == 5
    assert a.said("N0ABC (key proved): took 0, gave 1.")
    assert b.folder("inbox") == [("W1AW", "Second")]
    # and the other way round: the station that answered before now calls
    b.answer()
    b.write("W1AW", "Third", "x\n")
    assert a.ring(b).ok and a.folder("inbox") == [("N0ABC", "Third")]
    assert b.said("W1AW (key proved)")


# ---- who gets the mail ---------------------------------------------------------------------------
def test_an_impostor_under_a_known_callsign_gets_nothing(pair, tmp_path):
    a, b = pair
    assert b.ring(a).ok
    a.write("N0ABC", "For the real one", "x\n")
    fake = Station(tmp_path / "x", "N0ABC") if (tmp_path / "x").mkdir() is None else None
    try:
        # it does not know W1AW's key: its own program refuses to go on
        res = fake.ring(a)
        assert not res.ok and "wants proof" in res.errors[0]
        # it has copied W1AW's public key off the air, and tries with a key pair of its own
        fake.d.book.add("W1AW", a.d.identity().public)
        res = fake.ring(a)
        assert not res.ok and "holds a different key for N0ABC" in res.errors[0]
        # ... and with a program that says whatever is needed, short of the private key
        t = fake.d.connect_net("W1AW", f"127.0.0.1:{a.d.port}")
        mine = b.d.identity().fingerprint
        forged = Session(t, "N0ABC", "W1AW", "EM77", timeout=5,
                         hello=lambda: [f";HK: N0ABC {mine} {a.d.identity().fingerprint}", ";HP: AAAAAAAAAAAAAAAAAAAAAAAAAA"])
        res = forged.run()
        t.close()
        assert not res.ok and "proof of N0ABC's key failed" in res.errors[0]
        assert a.folder("outbox") == [("W1AW", "For the real one")] and not fake.folder("inbox")
        assert a.d.book.get("N0ABC").public == b.d.identity().public       # and the kept key is untouched
    finally:
        fake.close()
    assert b.ring(a).ok and b.folder("inbox") == [("W1AW", "For the real one")]


def test_a_station_that_answers_with_another_key_is_not_trusted(pair, tmp_path):
    a, b = pair
    assert b.ring(a).ok
    kept = b.d.book.get("W1AW").public
    b.write("W1AW", "Not for an impostor", "x\n")
    (tmp_path / "y").mkdir()
    other = Station(tmp_path / "y", "W1AW").answer()                         # somebody else answering as W1AW
    try:
        res = b.ring(other)
        assert not res.ok and "answered with a different key" in res.errors[0]
        assert b.folder("outbox") == [("N0ABC", "Not for an impostor")]
        assert b.d.book.get("W1AW").public == kept and not other.folder("inbox")
        # the operator, having checked by voice, removes the old key: then it is a first contact again
        b.d.book.forget("W1AW")
        assert b.ring(other).ok and b.d.book.get("W1AW").public == other.d.identity().public
    finally:
        other.close()


def test_only_mail_written_by_the_caller_for_this_station_is_taken(pair):
    a, b = pair
    forged = new_message("K9ZZZ", ["W1AW"], "Not from the caller", "x\n")
    b.d.box.save("outbox", forged)
    res = b.ring(a)
    assert not res.ok and "only taken from the station that wrote it" in " ".join(res.errors)
    assert not a.folder("inbox")
    b.d.box.delete("outbox", forged.mid)
    b.d.box.save("outbox", new_message("N0ABC", ["W1AW", "K9ZZZ"], "To two", "x\n"))
    assert b.ring(a).ok and not a.folder("inbox")            # addressed to two: it is not offered at all


def test_a_caller_with_no_callsign_or_this_station_s_own_is_turned_away(pair):
    a, _b = pair
    for name in ("W1AW", ""):
        sock = socket.create_connection(("127.0.0.1", a.d.port), timeout=5)
        t = SocketTransport(sock)
        sock.sendall(name.encode() + b"\rDIRECT\r")
        got = b""
        while b"Disconnecting" not in got:
            got += t.read_some(3.0)
        t.close()
        assert b"A callsign other than this station's own" in got
    assert a.said("was turned away")


def test_another_winlink_program_is_worked_in_clear_but_never_in_place_of_a_station_whose_key_is_kept(pair):
    a, b = pair
    t = telnet.connect_cms("N0ABC", "", "127.0.0.1", a.d.port, 5, telnet_password="x")
    res = Session(t, "N0ABC", "W1AW", "EM77", timeout=5).run()             # it sends no key lines at all
    t.close()
    assert res.ok and a.d.book.get("N0ABC") is None                         # served as a stranger, no key kept
    assert a.said("N0ABC is not a Hertzmes station")

    # calling a station that runs another Winlink program: plain peer-to-peer, the mail goes in clear
    b.write("W1AW", "Hello", "x\n")
    got = []

    def plain_station(srv):
        sock, _ = srv.accept()
        sock.sendall(b"\rCallsign :\r")
        st = SocketTransport(sock)
        st.read_some(2.0)
        sock.sendall(b"Password :\r")
        Session(st, "W1AW", "N0ABC", "FN31", master=True, timeout=5, on_received=got.append).run()
        sock.close()

    import threading
    srv = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=plain_station, args=(srv,), daemon=True).start()
    t = b.d.connect_net("W1AW", f"127.0.0.1:{srv.getsockname()[1]}")
    res = b.d.call(t, "W1AW", timeout=5)
    srv.close()
    assert res.ok and res.plain and not res.proved, res.errors
    assert [m.subject for m in got] == ["Hello"] and b.folder("outbox") == [] and b.folder("sent") == [("N0ABC", "Hello")]
    assert b.said("W1AW is not a Hertzmes station") and b.d.book.get("W1AW") is None

    # but once a key is kept for W1AW, something answering as W1AW without it gets nothing
    b.ring(a)                                                               # the real W1AW: keys exchanged
    assert b.d.book.get("W1AW") is not None
    b.write("W1AW", "Private", "y\n")
    got.clear()
    srv = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=plain_station, args=(srv,), daemon=True).start()
    t = b.d.connect_net("W1AW", f"127.0.0.1:{srv.getsockname()[1]}")
    res = b.d.call(t, "W1AW", timeout=5)
    srv.close()
    assert not res.ok and "answered without naming its key" in res.errors[0] and got == []
    assert b.folder("outbox") == [("N0ABC", "Private")]
    # and the same the other way: a caller under N0ABC's callsign with no key is turned away by W1AW
    t = telnet.connect_cms("N0ABC", "", "127.0.0.1", a.d.port, 5, telnet_password="x")
    res = Session(t, "N0ABC", "W1AW", "EM77", timeout=5).run()
    t.close()
    assert not res.ok and "proof of N0ABC's key failed" in " ".join(res.errors)


# ---- encryption ------------------------------------------------------------------------------------
def test_sealing_needs_the_other_station_s_key_and_only_the_pair_can_read_it(pair, tmp_path):
    a, b = pair
    with pytest.raises(DirectError, match="no key is held for W1AW yet"):
        b.d.encrypt_for("W1AW", "secret")
    assert b.d.reading_keys() == {} and b.d.message_key("W1AW") is None
    assert b.ring(a).ok
    sealed = b.d.encrypt_for("w1aw-5", "the bridge is out")
    assert sealed.startswith("FDX") and "bridge" not in sealed
    b.write("W1AW", "Road report", sealed + "\n")
    assert b.ring(a).ok
    got = a.d.box.read("inbox", a.d.box.list("inbox")[0].mid)
    assert "bridge" not in got.text
    found = secure.inspect_line(a.d.reading_keys(), got.text)
    assert found.kind == "decrypted" and found.text == "the bridge is out"
    assert found.opened.key_name == "DIRECT N0ABC"
    (tmp_path / "z").mkdir()
    eve = Station(tmp_path / "z", "K9ZZZ").answer()
    try:
        assert b.ring(eve).ok                                # a third station that both have met
        assert secure.inspect_line(eve.d.reading_keys(), got.text).kind == "failed"
    finally:
        eve.close()


# ---- answering through a modem ---------------------------------------------------------------------
class QuietModem(FakeModem):
    def _data_loop(self):
        pass                                                 # the test reads the data stream itself


def test_a_station_calling_through_the_modem_is_served(tmp_path):
    modem = QuietModem("vara")
    a = Station(tmp_path, "W1AW", direct_net="off", direct_modem="vara",
                vara_ports=[modem.cmd_port, modem.data_port]).answer()
    b = Station(tmp_path, "N0ABC")
    try:
        assert wait(lambda: "LISTEN ON" in modem.commands), modem.commands
        assert modem.commands[0] == "MYCALL W1AW"            # it answers to the station's own callsign
        a.write("N0ABC", "By radio", "x\n")
        modem.say("PTT ON")
        modem.say("CONNECTED N0ABC W1AW 2300")
        res = b.d.call(SocketTransport(modem.data.dup()), "W1AW", timeout=5)
        assert res.ok, (res.errors, a.events)
        assert b.folder("inbox") == [("W1AW", "By radio")] and a.said("N0ABC called over VARA")
        assert wait(lambda: "DISCONNECT" in modem.commands)
        assert a.ptt[0] is True and wait(lambda: a.ptt[-1] is False)        # never left keyed
        # an outgoing call needs the modem: answering lets go of it, and takes it up again afterwards
        a.d.hold_modem(True)
        assert a.d._modem is None
        a.d.hold_modem(False)
    finally:
        a.close()
        b.close()


def test_the_mail_gateway_keeps_the_modem_if_it_has_it(tmp_path):
    a = Station(tmp_path, "W1AW", direct_modem="vara", gateway_enabled=True, gateway_modem="vara").answer()
    try:
        assert a.said("The mail gateway is using the VARA modem") and a.d.port
        assert not [t for t in a.d._threads if t.name == "direct-modem"]
    finally:
        a.close()


def test_nothing_is_answered_until_switched_on_and_a_callsign_is_needed(tmp_path):
    a = Station(tmp_path, "W1AW")
    a.d.apply()
    assert not a.d.running and not a.events
    a.settings.set("callsign", "")
    a.settings.set("direct_answer", True)
    a.d.apply()
    assert not a.d.running and a.said("no callsign is set")
    a.settings.set("callsign", "W1AW")
    a.d.apply()
    assert a.d.running
    a.d.stop()
    assert not a.d.running and a.said("stopped answering")
