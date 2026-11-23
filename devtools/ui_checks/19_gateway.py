"""The mail gateway in the real UI: SETUP > GATEWAY, a message sent from the MSG page through
the gateway (in this same program, over the internet link) to a stand-in mail account and the
answer collected again, then e-mail by JS8 at both ends. The mail servers are the stand-ins in
tests/mail_server.py on 127.0.0.1: nothing reaches a real mail provider."""
import tempfile
import email, os, socket, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_gateway_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.js8 import codec
from hertzmes.js8 import inbox as box
from hertzmes.js8.station import Js8Station
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.panel_js8 import InboxDialog
from hertzmes.ui.widgets import FormDialog
from hertzmes.winlink import new_message
from hertzmes.winlink.mailbox import INBOX, OUTBOX
from tests.mail_server import ImapStandIn, SmtpStandIn

ADDRESS, MAIL_PW, STATION_PW = "gateway@example.org", "app-password", "sesame"
smtp, imap = SmtpStandIn(ADDRESS, MAIL_PW), ImapStandIn(ADDRESS, MAIL_PW)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.settings.set("callsign", "N0ABC")
ctx.settings.set("grid", "FN31pr")
# The stand-ins' addresses are stored before any button is pressed, and the port is a spare one.
ctx.settings.set("gateway_mail", {"address": "", "smtp": smtp.address, "imap": imap.address, "user": ""})
ctx.settings.set("gateway_port", port)
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))
gw = ctx.gateway


def pump(sec=0.2):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def until(cond, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out: " + what + "\n" + "\n".join(gw.log))


def said(text):
    return any(text in t for _, t in notes)


def click(root, text):
    QTest.mouseClick(next(b for b in root.findChildren(QPushButton) if b.text() == text and b.isVisible()), Qt.LeftButton)


def top(kind):
    return next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())


def fits(dlg):
    assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533 - 2 * m, (dlg.width(), dlg.height())
    assert all(b.height() >= 44 for b in dlg.findChildren(QPushButton) if b.isVisible())
    assert all(e.height() >= 42 for e in dlg.findChildren(QLineEdit) if e.isVisible())


ran = {}


def form(values, button="SAVE", delay=300):
    """Fill in the next FormDialog that opens and press a button."""
    def act():
        dlg = top(FormDialog)
        ran["defaults"] = {k: e.text() for k, e in dlg.edits.items()}
        fits(dlg)
        for k, v in values.items():
            dlg.edits[k].setText(v)
        dlg.grab().save(os.path.join(out, f"gateway_form_{'_'.join(sorted(values))[:30]}.png"))
        click(dlg, button)
    QTimer.singleShot(delay, act)


# ---- SETUP > GATEWAY: everything is finger sized and inside the touch margin -----------------------------
win.show_page("SETUP")
sp = win.setup_page
sp.tabs.setCurrentWidget(sp.gateway_tab)
gt = sp.gateway_tab
pump(0.3)
for w in gt.findChildren(QPushButton) + gt.findChildren(QComboBox):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44 and tl.x() >= m and tl.x() + w.width() <= win.width() - m \
        and tl.y() + w.height() <= win.height() - m, (w, tl, w.size(), win.size())
assert gt.log.height() >= 60, gt.log.height()
assert gt.toggle.text() == "MAIL GATEWAY: OFF" and gt.state.text().startswith("Off.")
assert not gw.running and gt.js8.isChecked() and gt.net.currentData() == "local"

# switched on before it has what it needs: it says what is missing and opens no port
QTest.mouseClick(gt.toggle, Qt.LeftButton)
pump(0.2)
assert gt.toggle.text() == "MAIL GATEWAY: ON" and not gw.running
assert said("cannot run yet") and "no station is allowed to use it yet" in gt.state.text()
assert "station password is not set" in gt.state.text() and "e-mail address is not filled in" in gt.state.text()

form({"stations": "n0abc, k1abc/p", "password": STATION_PW, "senders": "Boss@Example.com"})
click(gt, "STATIONS")
pump(0.2)
assert ctx.settings.get("gateway_stations") == "N0ABC K1ABC" and ctx.settings.get("gateway_senders") == "boss@example.com"
assert ctx.secrets.get("gateway_password") == STATION_PW and not gw.running
assert STATION_PW not in open(os.path.join(home, "settings.json")).read()

form({"address": ADDRESS, "password": MAIL_PW})
click(gt, "MAIL ACCOUNT")
assert ran["defaults"]["smtp"] == smtp.address and ran["defaults"]["imap"] == imap.address
until(lambda: gw.running, 3, "gateway running")
until(lambda: any("Watching the mail account" in ln for ln in gw.log), 5, "first look at the mailbox")
pump(0.2)
assert gt.state.text().startswith(f"Running. It answers internet links on port {port}; JS8 messages"), gt.state.text()
assert "Gateway is on." in gt.log.toPlainText() and MAIL_PW not in open(os.path.join(home, "settings.json")).read()
assert gt.toggle.property("kind") == "primary"
win.grab().save(os.path.join(out, "gateway_tab.png"))

# the saved passwords are not shown again, and leaving the box empty keeps them
form({})
click(gt, "MAIL ACCOUNT")
pump(0.2)
assert ran["defaults"]["password"] == "" and ran["defaults"]["address"] == ADDRESS
assert ctx.secrets.get("gateway_mail_password") == MAIL_PW and gw.running

click(gt, "TEST ACCOUNT")
until(lambda: said("Sending works. Receiving works"), 5, "account test")
assert gt.test_btn.isEnabled()

# ---- MSG page: this same program is the field station, over the internet link ------------------------------
win.show_page("MSG")
mp = win.stack.currentWidget()
pump(0.2)
mp.box.save(OUTBOX, new_message("N0ABC", ["bob@example.com"], "Running late", "Back at five.\n"))
mp.show_folder(OUTBOX)
mp.target.setText(f"127.0.0.1:{port}")
mp.target.setModified(True)
form({"pw": STATION_PW}, "CONNECT")
click(mp, "SEND / RECEIVE")
until(lambda: not mp._busy and said("Sent 1, received 0."), 10, "first exchange")
until(lambda: smtp.sent, 5, "the e-mail at the mail server")
assert smtp.sent[0][1] == ["bob@example.com"] and b"N0ABC via radio" in smtp.sent[0][2]
assert b"Back at five." in smtp.sent[0][2] and not mp.box.list(OUTBOX)

# the answer arrives in the mail account; CHECK MAIL fetches it, the next exchange delivers it
def msgid(n):
    return str(email.message_from_bytes(smtp.sent[n][2])["Message-ID"])


imap.add("From: Bob <bob@example.com>\nTo: gateway@example.org\nSubject: Re: Running late\n"
         f"Date: Sun, 22 Nov 2026 14:05:00 +0000\nMessage-ID: <1@example.com>\nIn-Reply-To: {msgid(0)}\n\n"
         "No problem.\n\n> Back at five.\n")
imap.add("From: Spam <spam@example.net>\nSubject: Win big\nMessage-ID: <2@example.net>\n\nClick.\n")
win.show_page("SETUP")
click(gt, "CHECK MAIL")
until(lambda: "Held for N0ABC (1)" in gt.state.text(), 5, "the answer held for the station")
until(lambda: "spam@example.net left off the air" in gt.log.toPlainText(), 5, "the stranger's mail refused")
win.show_page("MSG")
click(mp, "SEND / RECEIVE")                        # the password is remembered after a completed session
until(lambda: not mp._busy and said("Sent 0, received 1."), 10, "second exchange")
(got,) = mp.box.list(INBOX)
assert got.sender == "SMTP:bob@example.com" and got.subject == "Re: Running late"
assert mp.box.read(INBOX, got.mid).text.strip() == "No problem."
pump(0.2)
win.grab().save(os.path.join(out, "gateway_msg_inbox.png"))

# ---- JS8, the gateway's end: "MSG EMAIL address text" from a listed station ----------------------------------
win.show_page("DIGI")
dp = win.digi_page
QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)
pump(0.3)
jp = dp.js8
jp.timer.stop()                                  # no radio here: nothing is keyed, the queue just fills
k1, w1 = Js8Station("K1ABC/P", "FN42"), Js8Station("W1AW", "FN31")
slot = [100000]


def hear(station, text, snr=-8, freq=1200.0):
    frames, _ = station.frames_for(text)
    for f, flags in frames:
        slot[0] += 1
        jp._on_decoded([codec.Decoded(f, flags, snr, 0.1, freq, codec.NORMAL)], codec.NORMAL, slot[0])
    slot[0] += 2
    pump(0.05)


def rows():
    return [jp.list.item(i).text() for i in range(jp.list.count())]


def sent():
    """What is waiting in the transmit queue, as others would read it; then "transmission complete"."""
    if not jp.queue:
        return None
    rx = Js8Station("K9ZZZ", "EN50")
    msg = None
    for i, (f, flags) in enumerate(jp.queue):
        _, msg_ = rx.on_frame(codec.Decoded(f, flags, 0, 0.0, 1500.0, codec.NORMAL), 5000.0 + 15 * i)
        msg = msg_ or msg
    jp.queue.clear()
    jp.tx_changed(False)
    return msg.text.strip()


QTest.mouseClick(jp.auto_btn, Qt.LeftButton)
assert jp.auto_btn.isChecked()
hear(k1, "N0ABC MSG EMAIL AMY@EXAMPLE.COM ALL OK HERE")
assert any("GATEWAY: e-mail for amy@example.com from K1ABC is queued" in r for r in rows()), rows()[-3:]
assert sent() == "N0ABC: K1ABC/P ACK" and jp.inbox_btn.text() == "INBOX"       # not the operator's unread mail
until(lambda: len(smtp.sent) == 2, 5, "the JS8 e-mail at the mail server")
assert smtp.sent[1][1] == ["amy@example.com"] and b"ALL OK HERE" in smtp.sent[1][2]
# an ordinary message still lands in the inbox as before
hear(k1, "N0ABC MSG MEET AT THE BRIDGE")
assert sent() == "N0ABC: K1ABC/P ACK" and jp.inbox_btn.text() == "INBOX  1 NEW"

imap.add("From: amy@example.com\nSubject: Re: Radio message from K1ABC\nMessage-ID: <3@example.com>\n"
         f"References: {msgid(1)}\n\nGood. Stay safe.\n")
gw.check_now()
until(lambda: jp.station.inbox.next_for("K1ABC/P") != -1, 5, "the answer held the JS8 way")
hear(k1, "N0ABC QUERY MSGS")
offer = sent()
assert offer.startswith("N0ABC: K1ABC/P YES MSG ID "), offer
hear(k1, f"N0ABC QUERY MSG {offer.split()[-1]}")
told = sent()
assert told.startswith("N0ABC: K1ABC/P MSG EMAIL FROM AMY@EXAMPLE.COM: GOOD. STAY SAFE. FROM N0ABC "), told   # + checksum
assert jp.station.inbox.next_for("K1ABC/P") == -1

# ---- JS8, the field end: E-MAIL and GET MAIL in the INBOX window ---------------------------------------------
def inbox_window(fn):
    def act():
        dlg = top(InboxDialog)
        fits(dlg)
        dlg.grab().save(os.path.join(out, "gateway_js8_inbox.png"))
        fn(dlg)
    QTimer.singleShot(300, act)
    QTest.mouseClick(jp.inbox_btn, Qt.LeftButton)
    pump(0.2)


def write_email(dlg):
    form({"gw": "n0abc", "to": "bob@example.com", "text": "x"}, "SEND")       # own callsign: refused, asked again
    form({"gw": "w1aw", "to": "bob@example.com", "text": "running late  back at 5"}, "SEND", delay=900)
    click(dlg, "E-MAIL")


inbox_window(write_email)
assert said("Enter the callsign of the gateway station")
assert sent().startswith("N0ABC: W1AW MSG EMAIL BOB@EXAMPLE.COM RUNNING LATE BACK AT 5 "), jp.queue           # + checksum
assert ctx.settings.get("js8_gateway") == "W1AW"

inbox_window(lambda dlg: (form({}, "ASK"), click(dlg, "GET MAIL")))
assert ran["defaults"] == {"gw": "W1AW"}                                         # remembered
assert sent() == "N0ABC: W1AW QUERY MSGS"
hear(w1, "N0ABC YES MSG ID 7")
assert sent().startswith("N0ABC: W1AW QUERY MSG 7 ")                             # asked for without being told to (+ checksum)
before = len(jp.station.inbox.entries)
hear(w1, "N0ABC MSG EMAIL FROM BOB@EXAMPLE.COM: SEE YOU THEN FROM W1AW")
assert len(jp.station.inbox.entries) == before + 1
assert jp.station.inbox.entries[-1].text == "EMAIL FROM BOB@EXAMPLE.COM: SEE YOU THEN"
assert sent() == "N0ABC: W1AW ACK"
assert sent() == "N0ABC: W1AW QUERY MSGS"                                        # ... and then for the next one
hear(w1, "N0ABC NO")
assert said("No more mail is waiting at W1AW.") and not jp.queue
hear(w1, "N0ABC YES MSG ID 9")                                                  # no longer collecting: nothing sent
assert not jp.queue

# ---- switching it off closes the port ---------------------------------------------------------------------------
win.show_page("SETUP")
QTest.mouseClick(gt.toggle, Qt.LeftButton)
pump(0.3)
assert not gw.running and gt.toggle.text() == "MAIL GATEWAY: OFF"
try:
    socket.create_connection(("127.0.0.1", port), timeout=1).close()
    raise AssertionError("the gateway's port is still open")
except OSError:
    pass
assert not errors
ctx.shutdown()
smtp.close()
imap.close()
print("OK", flush=True)
os._exit(0)
