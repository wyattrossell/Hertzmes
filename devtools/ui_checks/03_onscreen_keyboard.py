"""Drive the DIGI page, encryption arming and the on-screen keyboard off-screen."""
import tempfile
import os, sys, time, traceback, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home4_%d" % os.getpid())
shutil.rmtree(home, ignore_errors=True)
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QLineEdit

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes import secure
from hertzmes.modem import psk31

W, H = 853, 533
app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("secure_enabled", True)      # secured messaging is opt-in (see 10_secure_toggle.py)
notes = []
ctx.notify.connect(lambda t, l: notes.append((l, t)))
win = MainWindow(ctx)
win.resize(W, H)
win.show()
QApplication.setActiveWindow(win)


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


def shot(name, widget=None):
    pump(0.2)
    (widget or win).grab().save(os.path.join(out, f"{name}.png"))


def find_button(root, text):
    for b in root.findChildren(QPushButton):
        if b.text() == text and b.isVisible():
            return b
    raise AssertionError(f"no button {text!r}")


def in_dialog(fn, delay=300):
    """Run fn(dialog) once a modal dialog is up."""
    def go():
        dlg = next((w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()), None)
        assert dlg is not None, "dialog did not open"
        fn(dlg)
    QTimer.singleShot(delay, go)


ctx.set("callsign", "N0CALL")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
win.raise_()
win.activateWindow()
until(lambda: app.activeWindow() is win, 5, "window activation (needed for real focus)")
dp = win.digi_page
dp.set_mode("PSK31")
win.show_page("DIGI")
sp = win.stack.widget(win.page_index["SECURE"])
host_top = win.mapToGlobal(QPoint(0, 0)).y()
# ---------------- on-screen keyboard ----------------------------------------------------
osk = win.osk
assert not osk.enabled and win.kbd_btn.text() == "KBD OFF"
dp.kb.tx_edit.setFocus()
pump(0.2)
assert not osk.isVisible(), "keyboard appeared while switched off"
QTest.mouseClick(win.kbd_btn, Qt.LeftButton)
pump(0.2)
assert osk.enabled and ctx.settings.get("osk") is True and win.kbd_btn.text() == "KBD ON"
assert app.focusWidget() is dp.kb.tx_edit, app.focusWidget()
assert osk.isVisible(), "keyboard did not appear for focused field"


def key(text):
    QTest.mouseClick(find_button(osk, text), Qt.LeftButton)


for k in ("h", "i"):
    key(k)
key("SPACE")
key("SHIFT"); key("K")            # one-shot shift
key("a")
key("#+="); key("?"); key("ABC")
key("1"); key("DEL")
assert dp.kb.tx_edit.text() == "hi Ka?", repr(dp.kb.tx_edit.text())
assert app.focusWidget() is dp.kb.tx_edit
field_y = dp.kb.tx_edit.mapToGlobal(QPoint(0, 0)).y()
kb = osk.geometry()
print("field y", field_y - host_top, "keyboard", kb.top() - host_top, "to", kb.bottom() - host_top)
assert kb.bottom() < field_y or kb.top() > field_y + dp.kb.tx_edit.height(), "keyboard covers the field"
assert kb.left() - win.mapToGlobal(QPoint(0, 0)).x() >= 16, "keyboard inside dead border"
shot("osk_digi_main")
shot("osk_digi_kbd", osk)
key("HIDE")
assert not osk.isVisible()
QTest.mouseClick(dp.kb.tx_edit, Qt.LeftButton)
pump(0.3)
assert osk.isVisible(), "tapping the field did not bring the keyboard back"

# field near the top -> keyboard docks at the bottom
win.show_page("LOG")
lp = win.stack.currentWidget()
lp.call.setFocus()
pump(0.3)
kb = osk.geometry()
assert osk.isVisible() and kb.top() > lp.call.mapToGlobal(QPoint(0, 0)).y() + lp.call.height()
key("w"); key("1"); key("a"); key("w")
key("NEXT FIELD")
pump(0.2)
assert app.focusWidget() is lp.sent, app.focusWidget()
assert lp.call.text() == "w1aw"
shot("osk_log_main")

# works inside a modal dialog (new key form)
win.show_page("SECURE")
sp.passphrase.setFocus()
pump(0.2)
for ch in "test-passphrase":
    if ch == "-":
        key("#+="); key("-"); key("ABC")
    else:
        key(ch)
assert sp.passphrase.text() == "test-passphrase"
assert "test" not in osk.echo.text(), "password echoed in clear: " + osk.echo.text()
key("ENTER")
pump(0.3)
assert ctx.keystore.unlocked, "ENTER on the keyboard did not submit the passphrase"


def fill(dlg):
    dlg.activateWindow()
    app.processEvents()
    edits = dlg.findChildren(QLineEdit)
    edits[0].setFocus()
    app.processEvents()
    assert osk.isVisible(), "no keyboard in dialog"
    for ch in "bravo":
        key(ch)
    assert edits[0].text() == "bravo", edits[0].text()
    win.grab().save(os.path.join(out, "osk_dialog_main.png"))
    dlg.grab().save(os.path.join(out, "osk_dialog_dlg.png"))
    g, k = dlg.geometry(), osk.geometry()
    print("dialog", g.top() - host_top, g.bottom() - host_top, "kbd", k.top() - host_top)
    QTest.mouseClick(find_button(dlg, "ADD KEY"), Qt.LeftButton)


in_dialog(fill)
sp._new_key()
assert "BRAVO" in ctx.keystore.keys, list(ctx.keystore.keys)

# switching the keyboard off hides it and keeps it away
QTest.mouseClick(win.kbd_btn, Qt.LeftButton)
pump(0.2)
assert not osk.isVisible() and ctx.settings.get("osk") is False
sp.input.setFocus()
pump(0.2)
assert not osk.isVisible()

ctx.shutdown()
print("NOTES", notes)
print("ERRORS", len(errors))
print("OK" if not errors else "FAILED")
