"""Direct mail on the MSG page: this station (N0ABC, the real UI) and a second Hertzmes station
(W1AW, the program's own direct-mail code in a folder of its own) on 127.0.0.1. A first contact
that exchanges the keys, mail both ways, the KEYS window, a message sealed for W1AW once secured
messaging is on, and W1AW calling in while this station answers. Hidden window, no real network,
no radio."""
import tempfile
import os, sys, time, traceback, socket, threading

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_direct_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook
threading.excepthook = lambda args: _hook(args.exc_type, args.exc_value, args.exc_traceback)

from hertzmes import direct, secure
from hertzmes.config import Settings
from hertzmes.secretstore import SecretStore
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_msg import DirectDialog
from hertzmes.winlink import new_message
from hertzmes.winlink.mailbox import INBOX, OUTBOX, SENT

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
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


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def said(level, text):
    return any(l == level and text in t for l, t in notes)


# ---- the other station: W1AW, answering on this computer ------------------------------------
far_home = Path(out) / "w1aw"
far_home.mkdir()
far_settings = Settings(far_home / "settings.json")
for key, value in {"callsign": "W1AW", "grid": "FN31", "direct_answer": True, "direct_net": "local",
                   "direct_port": free_port()}.items():
    far_settings.set(key, value)
far_events = []
far = direct.Direct(far_settings, SecretStore(far_home / "secrets.json"), root=far_home / "direct",
                    on_event=far_events.append)
far.apply()
assert far.running and far.port
far.box.save(OUTBOX, new_message("W1AW", ["N0ABC"], "Net tonight", "The net meets at 0100Z on 3.940.\n"))

ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
win.show_page("MSG")
mp = win.stack.currentWidget()

# ---- the DIRECT links have a mailbox of their own, and a KEYS button ---------------------------
assert not mp.direct_mode and not mp.keys_btn.isVisible()
mp._winlink_box.save(INBOX, new_message("K9ZZZ", ["N0ABC"], "A Winlink message", "x\n"))
mp.show_folder(INBOX)
assert mp.list.count() == 1
mp.link.select_data("d-net")
mp._link_changed()
assert mp.direct_mode and mp.keys_btn.isVisible() and mp.list.count() == 0       # the direct inbox is empty
assert "go straight to another station: no internet, no gateway" in mp.view.placeholderText()
assert mp.target.placeholderText() == "CALLSIGN@host:port"
for w, what in ((mp.link, "link"), (mp.target, "station box"), (mp.keys_btn, "KEYS"), (mp.go_btn, "SEND / RECEIVE")):
    r = w.geometry()
    assert r.height() >= 44 and w.mapTo(win, r.bottomRight() - r.topLeft()).x() <= 853 - ctx.settings.get("edge_margin"), what
shot("direct_empty")

# ---- nothing can be called until a station is named, with its address for the internet link ---
mp.toggle_session()
assert said("error", "Enter the callsign of the station to call")
mp.target.setText("w1aw")
mp.target.setModified(True)
mp.toggle_session()
assert said("error", "Enter W1AW's internet address after its callsign")
mp.target.setText(f"w1aw@127.0.0.1:{far.port}")
mp.target.setModified(True)
mp._box_edited()
assert ctx.settings.get("direct_target") == "W1AW" and ctx.direct.host_for("W1AW") == f"127.0.0.1:{far.port}"

# ---- write to W1AW: in clear, secured messaging being off, with no ENCRYPT button at all --------
def fill(dlg):
    assert dlg.seal_btn is None and not dlg.sealed
    assert find_button(dlg, "PUT IN OUTBOX").property("kind") == "primary"
    dlg.to.setText("someone@example.org")
    dlg.subject.setText("Check-in")
    dlg.body.setPlainText("N0ABC checking in from EM77.")
    in_dialog(fill_again)                      # the window comes back with what was typed
    QTest.mouseClick(find_button(dlg, "PUT IN OUTBOX"), Qt.LeftButton)
def fill_again(dlg):
    assert said("error", "Direct mail goes to a station, by its callsign")     # e-mail belongs to Winlink
    dlg.to.setText("w1aw")
    dlg.grab().save(os.path.join(out, "direct_compose.png"))
    QTest.mouseClick(find_button(dlg, "PUT IN OUTBOX"), Qt.LeftButton)
in_dialog(fill)
mp.compose()
assert [e.subject for e in ctx.direct.box.list(OUTBOX)] == ["Check-in"] and mp.folder == OUTBOX
assert len(mp._winlink_box.list(OUTBOX)) == 0                                  # not in the Winlink outbox
assert "N0ABC checking in" in ctx.direct.box.read(OUTBOX, ctx.direct.box.list(OUTBOX)[0].mid).text

# ---- the first contact: keys exchanged, mail both ways, no password asked ----------------------
mp.toggle_session()
until(lambda: not mp._busy, 10, "first contact")
assert said("info", "Sent 1, received 1."), notes
assert ctx.direct.book.get("W1AW").public == far.identity().public
assert far.book.get("N0ABC").public == ctx.direct.identity().public
assert said("info", "Direct mail from W1AW: Net tonight")
assert [e.subject for e in ctx.direct.box.list(INBOX)] == ["Net tonight"] and mp.folder == INBOX
assert [e.subject for e in ctx.direct.box.list(SENT)] == ["Check-in"]
assert [(e.sender, e.subject) for e in far.box.list(INBOX)] == [("N0ABC", "Check-in")]
log = mp.view.toPlainText()
assert "> ;PK: " in log and "< ;PK: " in log and "First contact with W1AW" in log
assert (Path(home) / "direct" / "last_call.txt").exists()
shot("direct_first_contact")
mp.list.setCurrentRow(0)
pump(0.2)
assert "The net meets at 0100Z" in mp.view.toPlainText()

# ---- KEYS: this station's fingerprint, the station met, CHECKED, answering ----------------------
def keys(dlg):
    assert isinstance(dlg, DirectDialog)
    assert direct.spaced(ctx.direct.identity().fingerprint) in dlg.mine.text()
    assert dlg.rows.count() == 1
    row = dlg.rows.item(0).text()
    assert "W1AW" in row and direct.spaced(far.identity().fingerprint) in row and "not checked" in row
    for b in dlg.findChildren(QPushButton):
        assert b.height() >= 44, b.text()
    QTest.mouseClick(find_button(dlg, "CHECKED"), Qt.LeftButton)
    assert said("error", "Select a station first")
    dlg.rows.setCurrentRow(0)
    QTest.mouseClick(find_button(dlg, "CHECKED"), Qt.LeftButton)
    assert "CHECKED" in dlg.rows.item(0).text() and "not checked" not in dlg.rows.item(0).text()
    assert ctx.direct.book.get("W1AW").checked
    # answering: off until asked for, then on this computer only
    assert dlg.answer_btn.text() == "ANSWERING: OFF" and not ctx.direct.running
    dlg.port.setText(str(free_port()))
    dlg.answer_btn.click()
    pump(0.3)
    assert dlg.answer_btn.text() == "ANSWERING: ON" and ctx.direct.running and ctx.direct.port
    assert ctx.settings.get("direct_answer") is True and ctx.settings.get("direct_net") == "local"
    dlg.grab().save(os.path.join(out, "direct_keys.png"))
    QTest.mouseClick(find_button(dlg, "CLOSE"), Qt.LeftButton)
in_dialog(keys)
mp.keys_btn.click()

# ---- W1AW calls in while this station answers: the caller proves its key, the mail arrives ------
far.remember_host("N0ABC", f"127.0.0.1:{ctx.direct.port}")
far.box.save(OUTBOX, new_message("W1AW", ["N0ABC"], "Second message", "Called in by W1AW.\n"))
result = []
threading.Thread(target=lambda: result.append(
    far.call(far.connect_net("N0ABC", far.host_for("N0ABC")), "N0ABC", timeout=5)), daemon=True).start()
until(lambda: result, 10, "W1AW's call")
assert result[0].ok, result[0].errors
until(lambda: said("info", "Direct mail from W1AW: Second message"), 3, "mail announced")
until(lambda: mp.list.count() == 2, 3, "inbox refreshed by itself")
assert any("W1AW (key proved)" in line for line in ctx.direct.log), list(ctx.direct.log)

# ---- secured messaging on: a direct message is sealed for its station, and says so --------------
ctx.settings.set("secure_enabled", True)       # (the switch and its notice are checked in 10_secure_toggle.py)
def fill2(dlg):
    assert dlg.seal_btn is not None and dlg.sealed and dlg.seal_btn.text() == "ENCRYPT: ON"
    assert find_button(dlg, "PUT IN OUTBOX").property("kind") == "enc"
    dlg.to.setText("K9ZZZ")
    dlg.subject.setText("Rally point")
    dlg.body.setPlainText("Rally at the north gate at 0600Z.")
    in_dialog(fill2_again)
    QTest.mouseClick(find_button(dlg, "PUT IN OUTBOX"), Qt.LeftButton)
def fill2_again(dlg):
    assert said("error", "No key is held for K9ZZZ yet")      # a station never met: nothing is sent in clear by mistake
    assert not ctx.direct.box.list(OUTBOX)
    dlg.to.setText("W1AW")
    dlg.grab().save(os.path.join(out, "direct_compose_sealed.png"))
    QTest.mouseClick(find_button(dlg, "PUT IN OUTBOX"), Qt.LeftButton)
in_dialog(fill2)
mp.compose()
assert said("info", "ENCRYPTED and in the outbox")
stored = ctx.direct.box.read(OUTBOX, ctx.direct.box.list(OUTBOX)[0].mid)
assert stored.text.strip().startswith("FDX") and "north gate" not in stored.text
assert stored.subject == "Rally point" and stored.to == ["W1AW"]             # addresses and subject in clear
mp.show_folder(OUTBOX)
mp.list.setCurrentRow(0)
pump(0.2)
assert "DECRYPTED with key DIRECT W1AW" in mp.view.toPlainText() and "north gate" in mp.view.toPlainText()
shot("direct_sealed")

# ENCRYPT can be put off for one message
def fill3(dlg):
    dlg.seal_btn.click()
    assert not dlg.sealed and dlg.seal_btn.text() == "ENCRYPT: OFF"
    assert find_button(dlg, "PUT IN OUTBOX").property("kind") == "primary"
    dlg.to.setText("W1AW")
    dlg.subject.setText("In clear")
    dlg.body.setPlainText("Nothing to hide here.")
    QTest.mouseClick(find_button(dlg, "PUT IN OUTBOX"), Qt.LeftButton)
in_dialog(fill3)
mp.compose()
texts = {e.subject: ctx.direct.box.read(OUTBOX, e.mid).text for e in ctx.direct.box.list(OUTBOX)}
assert "Nothing to hide here." in texts["In clear"]

# ---- the second call: no keys sent this time, proof instead; W1AW can read the sealed one -------
mp.show_folder(INBOX)
mp.toggle_session()
until(lambda: not mp._busy, 10, "second contact")
assert said("info", "Sent 2, received 0."), notes
log = mp.view.toPlainText()
assert ";PK:" not in log and "> ;HP: " in log
got = {e.subject: far.box.read(INBOX, e.mid).text for e in far.box.list(INBOX)}
assert "north gate" not in got["Rally point"]
found = secure.inspect_line(far.reading_keys(), got["Rally point"])
assert found.kind == "decrypted" and found.text == "Rally at the north gate at 0600Z."

# with secured messaging switched off again, a sealed message is shown as it came, and says why
ctx.settings.set("secure_enabled", False)
mp.show_folder(SENT)
row = next(i for i in range(mp.list.count()) if "Rally point" in mp.list.item(i).text())
mp.list.setCurrentRow(row)
pump(0.2)
assert "north gate" not in mp.view.toPlainText() and ">> ENCRYPTED. Switch on secured messaging" in mp.view.toPlainText()

# ---- back on a Winlink link: the Winlink mailbox, untouched, and no KEYS button -------------------
mp.link.select_data("telnet")
mp._link_changed()
assert not mp.direct_mode and not mp.keys_btn.isVisible()
mp.show_folder(INBOX)
assert mp.list.count() == 1 and "A Winlink message" in mp.list.item(0).text()

far.stop()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
