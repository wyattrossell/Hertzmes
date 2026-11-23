"""Winlink MSG page against a local stand-in server (hidden window, no real network)."""
import tempfile
import os, sys, time, traceback, socket, threading

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_msg_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook
threading.excepthook = lambda args: _hook(args.exc_type, args.exc_value, args.exc_traceback)

from hertzmes import secure
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.winlink import Session, new_message
from hertzmes.winlink.mailbox import INBOX, OUTBOX, SENT
from hertzmes.winlink.telnet import SocketTransport
from tests.test_tnc import FakeModem

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("secure_enabled", True)      # secured messaging is opt-in (see 10_secure_toggle.py)
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


def pump(sec=0.3):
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
    raise AssertionError("timed out: " + what)


def shot(name, w=None):
    pump(0.2)
    (w or win).grab().save(os.path.join(out, f"{name}.png"))


def in_dialog(fn, delay=300):
    def go():
        dlg = next((w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()), None)
        assert dlg is not None, "dialog did not open"
        fn(dlg)
    QTimer.singleShot(delay, go)


def find_button(root, text):
    return next(b for b in root.findChildren(QPushButton) if b.text() == text)


# ---- stand-in Winlink server ------------------------------------------------------
class FakeCms:
    """Telnet login prompts, then the answering side of a B2F session."""

    def __init__(self, password, outbound):
        self.password, self.outbound = password, outbound
        self.mail, self.result = [], None
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        sock, _ = self.srv.accept()
        t = SocketTransport(sock)
        buf = b""
        def line():
            nonlocal buf
            while b"\r" not in buf:
                buf += t.read_some(5)
            ln, _, buf = buf.partition(b"\r")
            return ln.decode()
        t.write(b"Callsign :\r")
        self.call = line()
        t.write(b"Password :\r")
        self.telnet_pw = line()
        serve(self, SocketTransport(sock, pending=buf) if buf else t)


class NoFw:
    """A real CMS does not announce ';FW:' (that is what a peer-to-peer station does,
    and it makes the caller hold back mail for anyone else). Drop it from the stand-in."""
    def __init__(self, t): self.t = t
    def write(self, data):
        if not data.startswith(b";FW:"):
            self.t.write(data)
    def read_some(self, timeout): return self.t.read_some(timeout)
    def close(self): self.t.close()


def serve(owner, transport):
    transport = NoFw(transport)
    s = Session(transport, "WL2K", owner.call, master=True, password=owner.password,
                outbound=owner.outbound, on_received=owner.mail.append, timeout=10)
    owner.result = s.run()
    transport.close()


ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
win.show_page("MSG")
mp = win.stack.currentWidget()
shot("msg_empty")

# ---------------- compose through the dialog ---------------------------------------
def fill(dlg):
    dlg.to.setText("W1AW; someone@example.org")
    dlg.subject.setText("Status report")
    dlg.body.setPlainText("All stations operational.\nNext check-in 1800Z.")
    dlg.grab().save(os.path.join(out, "msg_compose.png"))
    QTest.mouseClick(find_button(dlg, "PUT IN OUTBOX"), Qt.LeftButton)
in_dialog(fill)
mp.compose()
assert len(mp.box.list(OUTBOX)) == 1 and mp.folder == OUTBOX
assert mp.folder_btns[OUTBOX].text() == "OUTBOX (1)"

# ---------------- send / receive over "telnet" ----------------------------------------
bulletin = new_message("W1AW", ["N0ABC"], "Test bulletin", "Propagation is fair.\n73",
                       attachments=[("report.txt", b"line one\r\nline two\r\n")])
cms = FakeCms("secret", [bulletin])
ctx.set("winlink_host", f"127.0.0.1:{cms.port}")
mp._password = "secret"
QTest.mouseClick(mp.go_btn, Qt.LeftButton)
assert mp.go_btn.text() == "CANCEL"
until(lambda: not mp._busy, 20, "telnet session finished")
print("session log:", mp._log, flush=True); print("server result", cms.result.__dict__ if cms.result else None, flush=True)
assert cms.call == "N0ABC" and cms.telnet_pw == "CMSTelnet"
assert cms.result is not None and cms.result.ok, cms.result and cms.result.errors
assert len(cms.mail) == 1 and "All stations operational." in cms.mail[0].text
assert cms.mail[0].to == ["W1AW", "SMTP:someone@example.org"], cms.mail[0].to
assert len(mp.box.list(OUTBOX)) == 0 and len(mp.box.list(SENT)) == 1
inbox = mp.box.list(INBOX)
assert len(inbox) == 1 and inbox[0].unread and inbox[0].subject == "Test bulletin"
assert mp.folder == INBOX and mp.folder_btns[INBOX].text() == "INBOX (1)"
assert mp.go_btn.text() == "SEND / RECEIVE"
mp.list.setCurrentRow(0)
pump(0.2)
shown = mp.view.toPlainText()
assert "Propagation is fair." in shown and "report.txt" in shown and "From:    W1AW" in shown, shown
assert mp.box.unread_count(INBOX) == 0
shot("msg_inbox")

# ---------------- wrong password is reported and forgotten ---------------------------------
mp.box.save(OUTBOX, new_message("N0ABC", ["W1AW"], "second", "body two"))
cms2 = FakeCms("secret", [])
ctx.set("winlink_host", f"127.0.0.1:{cms2.port}")
mp._password = "wrong-one"
mp.toggle_session()
until(lambda: not mp._busy, 20, "bad-password session finished")
assert mp._password == "", "a rejected password must not be kept"
assert any(l == "error" for l, _ in notes[-2:]), notes[-3:]
assert len(mp.box.list(OUTBOX)) == 1, "message must stay in the outbox when login fails"

# ---------------- server unreachable -----------------------------------------------------------
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); dead = s.getsockname()[1]
ctx.set("winlink_host", f"127.0.0.1:{dead}")
mp._password = "secret"
mp.toggle_session()
until(lambda: not mp._busy, 40, "unreachable-server session finished")
assert "Session failed" in notes[-1][1], notes[-1]
assert len(mp.box.list(OUTBOX)) == 1

# ---------------- a server that turns unknown programs away, as Winlink's main one did -----------
class Bouncer:
    """What cms.winlink.org answered on 2026-11-22 (the address at the end is a made-up one)."""
    def __init__(self):
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        self.lines = []
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        sock, _ = self.srv.accept()
        f = sock.makefile("rb")
        def line():
            out = b""
            while not out.endswith(b"\r"):
                out += f.read(1)
            return out[:-1].decode()
        sock.sendall(b"\rCallsign :\r")
        line()
        sock.sendall(b"Password :\r")
        line()
        sock.sendall(b"[WL2K-5.0-B2FWIHJM$]\r;PQ: 91798606\rCMS>\r")
        self.lines = [line() for _ in range(4)]
        sock.sendall(b"*** Unknown client types are not allowed on production servers -- use "
                     b"cms-z.winlink.org - Disconnecting (192.0.2.1)\r")
        sock.shutdown(socket.SHUT_WR)
        time.sleep(0.5)
        sock.close()


bouncer = Bouncer()
assert mp.target.isEnabled() and mp.target.placeholderText() == "Server (host:port)"
tl = mp.target.mapTo(win, QPoint(0, 0))
assert mp.target.height() >= 44 and tl.y() + mp.target.height() <= win.height() - int(ctx.settings.get("edge_margin"))
mp.target.setFocus()
mp.target.selectAll()
QTest.keyClicks(mp.target, f"127.0.0.1:{bouncer.port}")        # the operator types the server's address
mp._password = "secret"
QTest.mouseClick(mp.go_btn, Qt.LeftButton)
assert ctx.settings.get("winlink_host") == f"127.0.0.1:{bouncer.port}"
until(lambda: not mp._busy, 20, "turned-away session finished")
assert bouncer.lines[1] == "[Hertzmes-" + bouncer.lines[1][10:] and bouncer.lines[2].startswith(";PR: ")
assert notes[-1][0] == "error" and "only admits programs its developers have registered" in notes[-1][1], notes[-1]
assert "cms-z.winlink.org:8772" in notes[-1][1]
assert "Unknown client types are not allowed" in mp.view.toPlainText()      # the server's own words are in the log
assert mp._password == "" and len(mp.box.list(OUTBOX)) == 1
kept = open(os.path.join(str(mp.box.root), "last_session.txt"), encoding="utf-8").read()
print(kept, flush=True)
assert "> ;PR: (not kept)" in kept and bouncer.lines[2][5:] not in kept     # the login answer is not written down
assert "Unknown client types" in kept and "link: telnet" in kept
shot("msg_turned_away")
mp.target.setFocus()
mp.target.selectAll()
QTest.keyClick(mp.target, Qt.Key_Delete)                       # emptied: back to the usual server
mp._box_edited()
assert mp.target.text() == "cms.winlink.org:8772" == ctx.settings.get("winlink_host")
ctx.set("winlink_host", f"127.0.0.1:{dead}")                   # and away from it again: nothing here may reach it

# ---------------- over a (stand-in) VARA modem, radio keyed by the modem -----------------------
class Modem(FakeModem):
    def __init__(self, password, outbound):
        self.password, self.outbound, self.mail, self.result = password, outbound, [], None
        super().__init__("vara")
    def _data_loop(self):
        pass                                   # the B2F session below owns the data socket
    def _react(self, text):
        if text.startswith("CONNECT "):
            self.say("PTT ON")
            time.sleep(0.6)
            self.say("PTT OFF")
            w = text.split()
            self.call = w[1]
            self.say(f"CONNECTED {w[1]} {w[2]} 2300")
            threading.Thread(target=serve, args=(self, SocketTransport(self.data)), daemon=True).start()
        elif text == "DISCONNECT":
            self.say("DISCONNECTED")
        else:
            self.say("OK")

modem = Modem("secret", [new_message("K1XYZ", ["N0ABC"], "Via radio", "This came over VARA.")])
ctx.set("vara_ports", [modem.cmd_port, modem.data_port])
mp.link.select_data("vara")
mp._link_changed()
assert mp.target.isEnabled()
mp.target.setText("w1aw-10")
mp._password = "secret"
keyed = []
ctx.rig.stateChanged.connect(lambda st: keyed.append(st.ptt))
mp.toggle_session()
until(lambda: not mp._busy, 30, "VARA session finished")
print("vara log tail:", mp._log[-5:], flush=True)
assert "MYCALL N0ABC" in modem.commands and "CONNECT N0ABC W1AW-10" in modem.commands
assert "BW2300" in modem.commands
assert True in keyed, "radio was never keyed for the modem"
until(lambda: not ctx.rig.state.ptt, 3, "radio unkeyed after the session")
assert modem.result is not None and modem.result.ok, modem.result and modem.result.errors
assert [m.subject for m in modem.mail] == ["second"]
assert len(mp.box.list(OUTBOX)) == 0 and len(mp.box.list(SENT)) == 2
assert sorted(e.subject for e in mp.box.list(INBOX)) == ["Test bulletin", "Via radio"]

# ---------------- encrypted mail ------------------------------------------------------------------
ctx.keystore.create("test-passphrase")
ctx.keystore.add("ALPHA NET", secure.generate_key())
ctx.set_protection("encrypt", "ALPHA NET")
def fill2(dlg):
    dlg.to.setText("W1AW")
    dlg.subject.setText("Sealed")
    dlg.body.setPlainText("Rally at grid FN31 at 0600Z.")
    dlg.grab().save(os.path.join(out, "msg_compose_enc.png"))
    QTest.mouseClick(find_button(dlg, "PUT IN OUTBOX"), Qt.LeftButton)
in_dialog(fill2)
mp.compose()
entry = mp.box.list(OUTBOX)[0]
stored = mp.box.read(OUTBOX, entry.mid)
assert stored.text.strip().startswith("FDX") and "Rally" not in stored.text, stored.text
mp.show_folder(OUTBOX)
mp.list.setCurrentRow(0)
pump(0.2)
assert "DECRYPTED with key ALPHA NET" in mp.view.toPlainText() and "Rally at grid FN31" in mp.view.toPlainText()
shot("msg_encrypted")
ctx.keystore.lock()
mp._show_message()
assert "Rally" not in mp.view.toPlainText() and "unlock the keystore" in mp.view.toPlainText()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
