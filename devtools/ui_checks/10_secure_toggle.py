"""Secured messaging is opt-in: off by default, a notice to accept, and the choice persists."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_secure_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import secure
from hertzmes.config import Settings
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.notify.connect(lambda t, l: print("NOTE", l, t, flush=True))
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def answer_dialog(button_text, shot=None, seen=None):
    """The notice is modal: press one of its buttons from a timer."""
    def act():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
        text = " ".join(lb.text() for lb in dlg.findChildren(QLabel))
        if seen is not None:
            seen.append((text, dlg.width(), dlg.height(),
                         [(b.text(), b.height()) for b in dlg.findChildren(QPushButton)]))
        if shot:
            dlg.grab().save(os.path.join(out, shot))
        QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text() == button_text), Qt.LeftButton)
    QTimer.singleShot(300, act)


nav_secure = win.nav.button(win.page_index["SECURE"])
tab = win.setup_page.security_tab
key = secure.derive_key("shared secret 123", "ALPHA NET")

# ---- a new installation: the feature is off -------------------------------------------------
assert ctx.settings.get("secure_enabled") is False and not ctx.secure_enabled
assert nav_secure.isHidden()
ctx.set_protection("encrypt", "ALPHA NET")
assert ctx.protect == "clear" and ctx.protect_text("hello") == "hello"
assert ctx.inspect(secure.encrypt(key, "move now")) is None       # received traffic is left alone
win.show_page("SETUP")
win.setup_page.tabs.setCurrentWidget(tab)
pump(0.3)
assert tab.toggle.text() == "SECURED MESSAGING: OFF" and not tab.toggle.isChecked()
assert "97.113" in tab.NOTICE and "$25,132" in tab.NOTICE and "AT YOUR OWN RISK" in tab.NOTICE
win.grab().save(os.path.join(out, "secure_off.png"))
m = int(ctx.settings.get("edge_margin"))
tl = tab.toggle.mapTo(win, QPoint(0, 0))
assert tab.toggle.height() >= 44 and tl.x() >= m and tl.x() + tab.toggle.width() <= win.width() - m

# ---- turning it on shows the notice; CANCEL leaves it off -------------------------------------
seen = []
answer_dialog("CANCEL", "secure_notice.png", seen)
QTest.mouseClick(tab.toggle, Qt.LeftButton)
text, w, h, buttons = seen[0]
print("notice dialog %dx%d, buttons %s" % (w, h, buttons), flush=True)
assert "does not allow encryption" in text and "$188,491" in text and "AT YOUR OWN RISK" in text
assert "ENABLE SECURED MESSAGING?" in text
assert w <= 853 - 2 * m and h <= 533 - 2 * m, "the notice does not fit the FZ-M1 screen"
assert all(bh >= 44 for _, bh in buttons)
assert not ctx.secure_enabled and not tab.toggle.isChecked() and nav_secure.isHidden()
assert Settings().get("secure_enabled") is False

# ---- accepting it enables the feature, and that is saved ----------------------------------------
answer_dialog("I UNDERSTAND - ENABLE")
QTest.mouseClick(tab.toggle, Qt.LeftButton)
pump(0.2)
assert ctx.secure_enabled and tab.toggle.isChecked() and tab.toggle.text() == "SECURED MESSAGING: ON"
assert not nav_secure.isHidden()          # it is a tile on the MORE page now
assert Settings().get("secure_enabled") is True                  # what the next start will read
win.grab().save(os.path.join(out, "secure_on.png"))

# the SECURE page works as before; encryption still starts in CLEAR and needs arming
assert ctx.protect == "clear"
ctx.keystore.create("test-passphrase")
ctx.keystore.add("ALPHA NET", key)
ctx.set_protection("encrypt", "ALPHA NET")
pump(0.2)
assert ctx.protect == "encrypt" and win.prot_lbl.isVisible() and "ENCRYPTION ON" in win.prot_lbl.text()
assert ctx.protect_text("hello").startswith("FDX")
assert ctx.inspect(secure.encrypt(key, "move now")).text == "move now"

# ---- switching it off needs no confirmation and drops everything ---------------------------------
win.show_page("SECURE")
pump(0.2)
ctx.set_secure_enabled(False)                    # e.g. from another screen: the page goes away
pump(0.2)
assert win.stack.currentIndex() == win.page_index["SETUP"] and nav_secure.isHidden()
assert ctx.protect == "clear" and not win.prot_lbl.isVisible() and not ctx.keystore.unlocked
assert ctx.protect_text("hello") == "hello" and not tab.toggle.isChecked()
assert Settings().get("secure_enabled") is False

# on again, then off with the switch itself
answer_dialog("I UNDERSTAND - ENABLE")
QTest.mouseClick(tab.toggle, Qt.LeftButton)
pump(0.2)
assert ctx.secure_enabled and ctx.protect == "clear" and not ctx.keystore.unlocked
QTest.mouseClick(tab.toggle, Qt.LeftButton)
pump(0.2)
assert not ctx.secure_enabled and nav_secure.isHidden() and tab.toggle.text() == "SECURED MESSAGING: OFF"

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
