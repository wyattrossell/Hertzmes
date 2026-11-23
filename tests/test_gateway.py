"""The mail gateway: radio to e-mail and back, against stand-in mail servers on 127.0.0.1.

Nothing here reaches a real mail provider. The field station's side is the program's own
Winlink client code, so both ends of every exchange are exercised.
"""

import email
import email.policy
import socket
import threading
import time

import pytest

from hertzmes import gateway
from hertzmes.config import Settings
from hertzmes.gateway import Gateway, GatewayError
from hertzmes.js8 import codec
from hertzmes.js8 import inbox as js8box
from hertzmes.js8.station import Js8Station
from hertzmes.secretstore import SecretStore
from hertzmes.winlink import Mailbox, new_message, telnet
from hertzmes.winlink.telnet import SocketTransport

from .mail_server import ImapStandIn, SmtpStandIn
from .test_tnc import FakeModem

ADDRESS, MAIL_PW, STATION_PW = "gateway@example.org", "app-password", "sesame"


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


class Rig:
    """A gateway (W1AW) with its two stand-in mail servers, and what a field station needs."""

    def __init__(self, tmp_path, **settings):
        self.tmp = tmp_path
        self.smtp = SmtpStandIn(ADDRESS, MAIL_PW)
        self.imap = ImapStandIn(ADDRESS, MAIL_PW)
        self.settings = Settings(tmp_path / "settings.json")
        self.secrets = SecretStore(tmp_path / "secrets.json")
        for key, value in {"callsign": "W1AW", "grid": "FN31", "gateway_enabled": True,
                           "gateway_stations": "N0ABC", "gateway_net": "local",
                           "gateway_port": free_port(), "gateway_js8": True,
                           "gateway_mail": {"address": ADDRESS, "smtp": self.smtp.address,
                                            "imap": self.imap.address}, **settings}.items():
            self.settings.set(key, value)
        self.secrets.set("gateway_password", STATION_PW)
        self.secrets.set("gateway_mail_password", MAIL_PW)
        self.events = []
        self.ptt = []
        self.gw = Gateway(self.settings, self.secrets, root=tmp_path / "gateway",
                          on_event=self.events.append, key_radio=self.ptt.append)
        self.field = Mailbox(tmp_path / "field")

    def start(self):
        self.gw.apply()
        assert self.gw.running, self.events
        assert wait(lambda: any("Watching the mail account" in e for e in self.events)), self.events
        return self

    def call(self, mycall="N0ABC", password=STATION_PW, box=None):
        t = telnet.connect_cms(mycall, password, "127.0.0.1", self.gw.port, timeout=5)
        return telnet.exchange(t, box or self.field, mycall, "FN20", password, timeout=5)

    def said(self, text) -> bool:
        return any(text in e for e in self.events)

    def close(self):
        self.gw.stop()
        self.smtp.close()
        self.imap.close()


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    yield r
    r.close()


def reply_from(sender, subject, body, **headers) -> str:
    extra = "".join(f"{k.replace('_', '-')}: {v}\n" for k, v in headers.items())
    return (f"From: Bob Example <{sender}>\nTo: {ADDRESS}\nSubject: {subject}\n"
            f"Date: Sun, 22 Nov 2026 14:05:00 +0000\nMessage-ID: <{time.time_ns()}@example.com>\n"
            f"{extra}Content-Type: text/plain; charset=utf-8\n\n{body}")


# ---- the whole way round -----------------------------------------------------------------------
def test_mail_from_the_field_goes_out_as_email_and_the_reply_comes_back(rig):
    rig.imap.add(reply_from("bob@example.com", "Old news", "This was here before the gateway."))
    rig.start()
    out = new_message("N0ABC", ["bob@example.com"], "Running late", "Back at five.\nAll well.\n",
                      [("track.gpx", b"<gpx/>")])
    rig.field.save("outbox", out)

    res = rig.call()
    assert res.ok, res.errors
    assert res.sent == [out.mid] and [e.subject for e in rig.field.list("sent")] == ["Running late"]
    assert wait(lambda: rig.smtp.sent), rig.events
    sender, to, raw = rig.smtp.sent[0]
    em = email.message_from_bytes(raw, policy=email.policy.default)
    assert (sender, to) == (ADDRESS, ["bob@example.com"])
    assert str(em["From"]) == f"N0ABC via radio <{ADDRESS}>" and str(em["Subject"]) == "Running late"
    body = em.get_body(("plain",)).get_content().replace("\r\n", "\n")
    assert body.startswith("Back at five.\nAll well.\n") and "amateur radio from N0ABC through the W1AW" in body
    assert [(p.get_filename(), p.get_content()) for p in em.iter_attachments()] == [("track.gpx", b"<gpx/>")]
    assert rig.smtp.hello == "[127.0.0.1]"                # not this computer's name
    assert wait(lambda: rig.gw.waiting() == (0, {}))

    # the answer to it needs no approval; other mail from the same person stays off the air,
    # because the account may also be used for ordinary mail
    rig.imap.add(reply_from("bob@example.com", "Re: Running late",
                            "Fine, see you then.\n\nOn Sun, 22 Nov 2026 at 14:00, N0ABC via radio\n"
                            f"<{ADDRESS}> wrote:\n> Back at five.\n> All well.\n",
                            In_Reply_To=str(em["Message-ID"])))
    rig.imap.add(reply_from("bob@example.com", "Holiday photos", "Not meant for the radio."))
    rig.imap.add(reply_from("stranger@example.net", "You have won", "Click here.",
                            References=str(em["Message-ID"])))
    rig.imap.add(raw)                                     # the gateway's own mail, seen in its inbox
    rig.gw.check_now()
    assert wait(lambda: rig.gw.waiting() == (0, {"N0ABC": 1})), rig.events
    assert wait(lambda: rig.said("stranger@example.net left off the air: not an approved sender"))
    assert rig.said("bob@example.com left off the air: not an answer to a message sent through the gateway")
    assert not rig.said("Old news")                       # mail from before the gateway was never read

    res = rig.call()
    assert res.ok and len(res.received) == 1, res.errors
    (got,) = rig.field.list("inbox")
    msg = rig.field.read("inbox", got.mid)
    assert (msg.sender, msg.to, msg.subject) == ("SMTP:bob@example.com", ["N0ABC"], "Re: Running late")
    assert msg.text.strip() == "Fine, see you then."       # the quoted copy stayed off the air
    assert got.unread and rig.gw.waiting() == (0, {})
    assert rig.call().received == []                      # collected once, not offered again

    # a provider that renumbers outgoing mail breaks In-Reply-To: the subject still marks an answer
    rig.imap.add(reply_from("bob@example.com", "RE: Re: running late", "PS: bring bread.",
                            In_Reply_To="<renumbered@mail.example>"))
    rig.gw.check_now()
    assert wait(lambda: rig.gw.waiting() == (0, {"N0ABC": 1})), rig.events
    assert len(rig.call().received) == 1

    # an address the operator has listed may write at any time; it goes to the first station
    rig.settings.set("gateway_senders", "boss@example.com @example.net")
    rig.imap.add(reply_from("boss@example.com", "Come home", "Now."))
    rig.imap.add(reply_from("anyone@example.net", "Whole domain", "Listed as @example.net."))
    rig.imap.add(reply_from("boss@example.com", "Out of office", "Away.", Auto_Submitted="auto-replied"))
    rig.gw.check_now()
    assert wait(lambda: rig.gw.waiting() == (0, {"N0ABC": 2})), rig.events
    assert wait(lambda: rig.said("Automatic reply from boss@example.com left off the air"))

    # the account's inbox was only ever read
    verbs = {c.split()[0].upper() for c in rig.imap.commands}
    assert verbs <= {"CAPABILITY", "EXAMINE", "UID", "LOGOUT"} and "EXAMINE" in verbs
    assert not any("STORE" in c.upper() for c in rig.imap.commands)
    log = (rig.tmp / "gateway" / "last_session.txt").read_text()
    assert "station: N0ABC" in log and "(not kept)" in log and STATION_PW not in log


def test_only_listed_stations_with_the_password_get_in(rig):
    rig.start()
    mine = new_message("N0ABC", ["bob@example.com"], "Hello", "x\n")
    rig.field.save("outbox", mine)
    res = rig.call(password="guess")
    assert res.login_failed and not res.sent
    other = Mailbox(rig.tmp / "other")
    other.save("outbox", new_message("K1XYZ", ["bob@example.com"], "Let me in", "x\n"))
    res = rig.call("K1XYZ", box=other)
    assert not res.ok and "Not authorised" in res.errors[0]
    assert wait(lambda: rig.said("K1XYZ connected over internet (127.0.0.1) and was turned away"))
    # a listed station cannot hand over mail written in another station's name
    forged = Mailbox(rig.tmp / "forged")
    forged.save("outbox", new_message("K1XYZ", ["bob@example.com"], "Not mine", "x\n"))
    res = rig.call(box=forged)
    assert not res.ok and "only takes mail written by the station" in res.errors[0]
    time.sleep(0.3)
    assert rig.smtp.sent == [] and rig.gw.waiting() == (0, {})
    # a portable suffix or an SSID is still the same station
    assert rig.gw.allowed("N0ABC/P") and rig.gw.allowed("n0abc-7") and not rig.gw.allowed("N0ABD")
    assert rig.call().sent == [mine.mid]


def test_a_refused_mail_login_is_not_repeated_and_the_mail_waits(rig):
    rig.secrets.set("gateway_mail_password", "wrong")
    rig.gw.apply()
    assert wait(lambda: rig.said("refused the login"))
    rig.field.save("outbox", new_message("N0ABC", ["bob@example.com"], "Waiting", "x\n"))
    assert rig.call().ok
    assert wait(lambda: rig.said("not tried again until the account is changed"))
    tried = rig.smtp.logins + rig.imap.logins
    rig.gw.check_now()
    time.sleep(0.5)
    assert rig.smtp.logins + rig.imap.logins == tried and rig.smtp.sent == []
    assert rig.gw.waiting()[0] == 1                       # still held, not lost
    with pytest.raises(GatewayError, match="refused the login"):
        rig.gw.test_account()
    rig.secrets.set("gateway_mail_password", MAIL_PW)
    assert "Sending works. Receiving works" in rig.gw.test_account()
    rig.gw.check_now()
    assert wait(lambda: len(rig.smtp.sent) == 1)


def test_undeliverable_mail_is_reported_back_to_the_station(rig):
    rig.start()
    rig.smtp.refuse.add("nobody@example.com")
    rig.field.save("outbox", new_message("N0ABC", ["nobody@example.com"], "Anyone there", "x\n"))
    rig.field.save("outbox", new_message("N0ABC", ["K9ZZZ"], "To a stranger", "x\n"))
    assert rig.call().ok
    assert wait(lambda: rig.gw.waiting() == (0, {"N0ABC": 2})), rig.events
    assert rig.call().ok
    notes = {e.subject: rig.field.read("inbox", e.mid).text for e in rig.field.list("inbox")}
    assert "would not take it" in notes["Not delivered: Anyone there"]
    assert "not a station of this gateway" in notes["Not delivered: To a stranger"]


def test_it_does_not_run_until_everything_it_needs_is_set(tmp_path):
    r = Rig(tmp_path, gateway_stations="")
    try:
        r.gw.apply()
        assert not r.gw.running and r.said("no station is allowed to use it yet")
        r.settings.set("gateway_stations", "n0abc, K1XYZ/P")
        r.secrets.set("gateway_password", "")
        assert r.gw.problems() == ["the station password is not set"]
        r.secrets.set("gateway_password", STATION_PW)
        r.settings.set("gateway_enabled", False)
        r.gw.apply()
        assert not r.gw.running and r.gw.stations() == ["N0ABC", "K1XYZ"]
        r.settings.set("gateway_enabled", True)
        r.gw.apply()
        assert r.gw.running and r.gw.port
        r.settings.set("gateway_net", "off")
        r.gw.apply()
        assert r.gw.running and not r.gw.port
    finally:
        r.close()


# ---- JS8: the slow way that needs no modem ---------------------------------------------------------
def js8_send(sender: Js8Station, text: str, to: Js8Station, t: float = 1000.0):
    frames, _ = sender.frames_for(text)
    msg = None
    for i, (f, flags) in enumerate(frames):
        _, m = to.on_frame(codec.Decoded(f, flags, -9, 0.1, 1000.0, codec.NORMAL), t + 15 * i)
        msg = m or msg
    assert msg is not None, text
    return msg


def test_js8_message_becomes_an_email_and_the_answer_is_held_the_js8_way(rig):
    rig.start()
    home, field = Js8Station("W1AW", "FN31"), Js8Station("N0ABC/P", "FN20")
    home.inbox = js8box.Inbox(rig.tmp / "home.json")
    field.inbox = js8box.Inbox(rig.tmp / "field.json")
    rig.gw.js8_inbox = home.inbox

    msg = js8_send(field, "W1AW MSG EMAIL BOB@EXAMPLE.COM RUNNING LATE BACK AT 5", home)
    entry = home.receive(msg)
    assert home.reply_for(msg, 1100.0) == "N0ABC/P ACK"
    note = rig.gw.js8_message(entry.sender, entry.text)
    assert note == "GATEWAY: e-mail for bob@example.com from N0ABC is queued"
    assert wait(lambda: rig.smtp.sent), rig.events
    em = email.message_from_bytes(rig.smtp.sent[0][2], policy=email.policy.default)
    assert rig.smtp.sent[0][1] == ["bob@example.com"] and str(em["Subject"]) == "Radio message from N0ABC"
    assert em.get_body(("plain",)).get_content().startswith("RUNNING LATE BACK AT 5\r\n")
    # an ordinary message, and one from a station that is not on the list, are not the gateway's
    assert rig.gw.js8_message("N0ABC/P", "MEET AT THE BRIDGE") is None
    assert "not on the list" in rig.gw.js8_message("K1XYZ", "EMAIL BOB@EXAMPLE.COM HI")
    assert "not an e-mail address" in rig.gw.js8_message("N0ABC", "EMAIL BOB@@X HI")

    rig.imap.add(reply_from("bob@example.com", "Re: Radio message from N0ABC", "OK. Dinner is at 6.\n" + "x" * 400,
                            In_Reply_To=str(em["Message-ID"])))
    rig.gw.check_now()
    assert wait(lambda: home.inbox.next_for("N0ABC/P") != -1), rig.events
    ask = js8_send(field, "W1AW QUERY MSGS", home, 2000.0)
    offer = home.reply_for(ask, 2100.0)
    assert offer.startswith("N0ABC/P YES MSG ID ")
    ask = js8_send(field, f"W1AW QUERY MSG {offer.split()[-1]}", home, 2200.0)
    answer = home.reply_for(ask, 2300.0)
    home.after_sent()
    got = field.receive(js8_send(home, answer, field, 2400.0))
    assert got.sender == "W1AW" and got.text.startswith("EMAIL FROM BOB@EXAMPLE.COM: OK. DINNER IS AT 6.")
    assert got.text.endswith("(MORE)") and len(got.text) < 200
    assert home.inbox.next_for("N0ABC/P") == -1            # collected
    assert rig.gw.waiting() == (0, {"N0ABC": 1})          # the whole of it still waits for a faster link


# ---- a modem that answers ----------------------------------------------------------------------------
class QuietModem(FakeModem):
    def _data_loop(self):
        pass                                              # the test reads the data stream itself


def test_a_station_calling_through_the_modem_is_served(tmp_path):
    modem = QuietModem("vara")
    r = Rig(tmp_path, gateway_net="off", gateway_modem="vara",
            vara_ports=[modem.cmd_port, modem.data_port])
    try:
        r.start()
        assert wait(lambda: "LISTEN ON" in modem.commands), modem.commands
        assert modem.commands[0] == "MYCALL W1AW-10"      # the gateway's own callsign on the air
        r.field.save("outbox", new_message("N0ABC", ["bob@example.com"], "By radio", "x\n"))
        modem.say("PTT ON")
        modem.say("CONNECTED N0ABC W1AW-10 2300")
        res = telnet.exchange(SocketTransport(modem.data.dup()), r.field, "N0ABC", "FN20", STATION_PW,
                              target="W1AW-10", timeout=5)
        assert res.ok, (res.errors, r.events)
        assert wait(lambda: r.smtp.sent) and r.said("N0ABC connected over VARA")
        assert wait(lambda: "DISCONNECT" in modem.commands)
        assert r.ptt[0] is True and wait(lambda: r.ptt[-1] is False)      # never left keyed
    finally:
        r.close()
        modem.close()


# ---- the pieces ----------------------------------------------------------------------------------------
def test_replies_are_cut_down_to_what_was_written():
    text = ("Thanks!\r\n\r\nSee you.\r\n\r\n-----Original Message-----\r\nFrom: someone\r\nold text\r\n")
    assert gateway.trim_reply(text) == "Thanks!\n\nSee you."
    assert gateway.trim_reply("> you asked\nYes.\n> and this\nNo.\n") == "Yes.\nNo."
    assert gateway.trim_reply("Hello\n-- \nBob\nExample Corp") == "Hello"


def test_an_email_is_turned_into_something_fit_for_the_air():
    raw = ("From: =?utf-8?q?Zo=C3=AB?= <zoe@example.com>\nTo: x@example.org\nSubject: Photos\n"
           "MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=\"b\"\n\n"
           "--b\nContent-Type: text/html; charset=utf-8\n\n<html><style>p{}</style><body><p>Hi &amp; hello</p>"
           "<br>Second line</body></html>\n"
           "--b\nContent-Type: image/jpeg\nContent-Disposition: attachment; filename=\"big.jpg\"\n"
           "Content-Transfer-Encoding: base64\n\n/9j/4AAQ\n--b--\n")
    em = email.message_from_bytes(raw.encode(), policy=email.policy.default)
    msg = gateway.from_email(em, "N0ABC", "W1AW")
    assert (msg.sender, msg.to, msg.subject, msg.mbo) == ("SMTP:zoe@example.com", ["N0ABC"], "Photos", "W1AW")
    assert msg.text.split("\r\n")[:2] == ["Hi & hello", ""] and "Second line" in msg.text
    assert "[attachment not carried: big.jpg]" in msg.text and not msg.files
    msg.validate()
    long = email.message_from_string("From: a@example.com\nSubject: " + "Ünïcödé " * 30 + "\n\n" + "word " * 3000,
                                     policy=email.policy.default)
    msg = gateway.from_email(long, "N0ABC", "W1AW")
    msg.validate()
    assert "cut here by the gateway" in msg.text and len(msg.text) < gateway.MAX_AIR_CHARS + 200
    assert gateway.looks_forged(email.message_from_string(
        "Authentication-Results: mx.example; spf=pass; dmarc=fail\n\nx", policy=email.policy.default))


def test_what_goes_out_cannot_carry_extra_headers():
    acc = gateway.Account("gw@example.org", "", "pw", "127.0.0.1:1", "127.0.0.1:2")
    msg = new_message("N0ABC/P", ["bob@example.com"], "Hello", "text\n", cc=["amy@example.com"])
    em, to = gateway.to_email(msg, acc, "W1AW")
    assert to == ["bob@example.com", "amy@example.com"] and str(em["Cc"]) == "amy@example.com"
    assert str(em["Message-ID"]).endswith("@example.org>") and "N0ABC via radio" in str(em["From"])
    bad = new_message("N0ABC", ["bob@example.com>,<evil@example.net"], "Hello", "x\n")
    with pytest.raises(GatewayError, match="not an e-mail address"):
        gateway.to_email(bad, acc, "W1AW")
    assert gateway.Account("someone@gmail.com").with_known_servers().imap == "imap.gmail.com:993"
    assert gateway.base_call("ve3/k1abc") == "K1ABC" and gateway.base_call("K1ABC-10") == "K1ABC"
