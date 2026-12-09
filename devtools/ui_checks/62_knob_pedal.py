"""A USB tuning knob and a foot switch, in the real window with the simulated radio: the four keys are
learned in SETUP's window, a click tunes by the step from any page, a press changes the step, the pedal
transmits for as long as it is held and is let go when the window loses the keyboard, and a learned
letter key is kept out of a text box while the feature is on (and types as usual when it is off).
Every key here is a made-up Qt key event or a made-up Windows message handed straight to the knob's own
filter: no key press is injected into Windows, the computer's volume is not touched, nothing real is keyed."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_knob_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import winsound
from hertzmes.rig import cm108
from hertzmes.ui import knob
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM76")

win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))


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
    raise AssertionError("timed out: " + what)


def same_size(where):
    assert win.width() == 853 and win.height() == 533, f"{where}: the window is {win.width()}x{win.height()}"


pump(0.4)
same_size("at the start")
win.show_page("RIG")
pump(0.3)
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
assert not ctx.rig.receive_only

# ---- what the coordinator will wire in: one call after the main window is made -------------------------------------
k = knob.install(ctx, win)
assert knob.install(ctx, win) is k and knob.of(ctx) is k             # once only
assert not k.enabled and k.keys() == {} and k.step() == 100          # off, nothing learned, 100 Hz a click
seen = []
k.seen.connect(seen.append)

# ---- SETUP's window ----------------------------------------------------------------------------------------------------
dlg = knob.KnobDialog(win, ctx)
dlg.setAttribute(Qt.WA_DontShowOnScreen)
dlg.show()
pump(0.3)
assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533, (dlg.width(), dlg.height())
assert dlg.on_btn.text().endswith("OFF") and not dlg.on_btn.isChecked()
for b in dlg.findChildren(QPushButton):
    if b.isVisible():
        assert b.height() >= 44 and b.width() >= 44, (b.text(), b.width(), b.height())
        tl = b.mapTo(dlg, QPoint(0, 0))
        assert tl.x() >= m - 4 and tl.x() + b.width() <= dlg.width() - (m - 4), (b.text(), tl.x(), b.width())
assert dlg.step.height() >= 44
for lbl in (dlg.warn, dlg.sees):
    assert lbl.heightForWidth(lbl.width()) <= lbl.height(), lbl.text()
assert any("PowerMate" in w.text() and "not covered" in w.text() for w in dlg.findChildren(type(dlg.warn)))
assert all(dlg.names[r].text() == "not learned" for r in knob.ROLES)
dlg.grab().save(os.path.join(out, "knob_empty.png"))

# learn the four keys, each by its own LEARN button and one made-up key
LEARNED = ((knob.RIGHT, Qt.Key_F14, "F14"), (knob.LEFT, Qt.Key_F15, "F15"),
           (knob.PRESS, Qt.Key_F16, "F16"), (knob.PEDAL, Qt.Key_F13, "F13"))
start = ctx.rig.state.freq
for role, key, name in LEARNED:
    QTest.mouseClick(dlg.learn_btns[role], Qt.LeftButton)
    pump(0.05)
    assert k.learning == role and dlg.learn_btns[role].text().endswith("NOW") and dlg.names[role].text() == "..."
    others = [r for r in knob.ROLES if r != role]
    assert not any(dlg.learn_btns[r].isEnabled() for r in others)    # one at a time
    QTest.keyClick(dlg, key)
    pump(0.05)
    assert k.learning is None and dlg.names[role].text() == name, (role, dlg.names[role].text())
    assert k.keys()[role]["name"] == name
    assert dlg.forget_btns[role].isEnabled()
assert set(k.keys()) == set(knob.ROLES)
assert ctx.settings.get("knob_keys") == k.keys()                     # kept in the settings
assert dlg.isVisible(), "learning a key did not close the window"
pump(0.3)
assert ctx.rig.state.freq == start and not ctx.rig.state.ptt         # learning does nothing to the radio

# off: the keys are seen and said, and nothing is done
seen.clear()
QTest.keyClick(win, Qt.Key_F14)
QTest.keyClick(win, Qt.Key_F13)
pump(0.4)
assert ctx.rig.state.freq == start and not ctx.rig.state.ptt and not k.pedal_down
assert any("OFF" in s for s in seen) and "OFF" in dlg.sees.text(), seen
assert dlg.warn.text().startswith("OFF")

# ---- on ----------------------------------------------------------------------------------------------------------------
QTest.mouseClick(dlg.on_btn, Qt.LeftButton)
pump(0.1)
assert k.enabled and ctx.settings.get("knob_enabled") is True and dlg.on_btn.text().endswith("ON")
assert dlg.warn.text().startswith("ON")
for lbl in (dlg.warn, dlg.sees):
    assert lbl.heightForWidth(lbl.width()) <= lbl.height(), lbl.text()

# one click right, then two left
QTest.keyClick(win, Qt.Key_F14)
until(lambda: ctx.rig.state.freq == start + 100, 3, "one click up tunes 100 Hz up")
assert "click" in dlg.sees.text() and "MHz" in dlg.sees.text(), dlg.sees.text()
QTest.keyClick(win, Qt.Key_F15)
QTest.keyClick(win, Qt.Key_F15)
until(lambda: ctx.rig.state.freq == start - 100, 3, "two clicks down tune 200 Hz down")
until(lambda: not k._pace.isActive(), 2, "the pace timer rests")

# a quick spin is added up, none lost
for _ in range(20):
    QTest.keyClick(win, Qt.Key_F14)
until(lambda: ctx.rig.state.freq == start + 1900, 4, "twenty quick clicks are all counted")
until(lambda: not k._pace.isActive(), 2, "the pace timer rests")

# the press: the next step size, said in a banner and kept
notes.clear()
QTest.keyClick(win, Qt.Key_F16)
pump(0.1)
assert ctx.settings.get("knob_step") == 1000 and k.step() == 1000, ctx.settings.get("knob_step")
assert any(l == "info" and "KNOB STEP" in t and "1 kHz" in t for l, t in notes), notes
assert dlg.step.currentData() == 1000
at = ctx.rig.state.freq
QTest.keyClick(win, Qt.Key_F14)
until(lambda: ctx.rig.state.freq == at + 1000, 3, "a click is now 1 kHz")
until(lambda: not k._pace.isActive(), 2, "the pace timer rests")
dlg.grab().save(os.path.join(out, "knob_on.png"))
same_size("with the knob's window open")

# the step chosen in the window
dlg.step.select_data(100)
dlg.step.activated.emit(dlg.step.currentIndex())
assert ctx.settings.get("knob_step") == 100

# ---- the pedal: transmit while held, by the rig manager ----------------------------------------------------------------
dlg.accept()
pump(0.2)
assert not dlg.isVisible() and k.enabled                             # closing the window leaves it on
QTest.keyPress(win, Qt.Key_F13)
until(lambda: ctx.rig.state.ptt, 3, "pedal down: transmitting")
assert k.pedal_down
pump(0.5)
assert ctx.rig.state.ptt, "still transmitting while the pedal is held"
at = ctx.rig.state.freq
QTest.keyClick(win, Qt.Key_F14)                                      # tuning while transmitting, as the RIG page allows
until(lambda: ctx.rig.state.freq == at + 100, 3, "a click during a transmission")
QTest.keyRelease(win, Qt.Key_F13)
until(lambda: not ctx.rig.state.ptt, 3, "pedal up: receiving")
assert not k.pedal_down

# from another page it is the same
win.show_page("LOG")
pump(0.4)
same_size("LOG page")
at = ctx.rig.state.freq
QTest.keyClick(win, Qt.Key_F15)
until(lambda: ctx.rig.state.freq == at - 100, 3, "a click on the LOG page")
QTest.keyPress(win, Qt.Key_F13)
until(lambda: ctx.rig.state.ptt, 3, "pedal down on the LOG page")

# the window loses the keyboard with the pedal down: the release would never be seen, so let go now
seen.clear()
QApplication.sendEvent(win, QEvent(QEvent.WindowDeactivate))
until(lambda: not ctx.rig.state.ptt, 3, "transmitter let go when the window lost the keyboard")
assert not k.pedal_down and any("let go" in s for s in seen), seen
QTest.keyRelease(win, Qt.Key_F13)                                    # the late release does nothing
pump(0.3)
assert not ctx.rig.state.ptt

# another program comes to the front
QTest.keyPress(win, Qt.Key_F13)
until(lambda: ctx.rig.state.ptt, 3, "pedal down again")
k._app_state(Qt.ApplicationInactive)
until(lambda: not ctx.rig.state.ptt, 3, "let go when another program came to the front")
QTest.keyRelease(win, Qt.Key_F13)

# switched off with the pedal down
QTest.keyPress(win, Qt.Key_F13)
until(lambda: ctx.rig.state.ptt, 3, "pedal down a third time")
k.set_enabled(False)
until(lambda: not ctx.rig.state.ptt, 3, "let go when the feature is switched off")
QTest.keyRelease(win, Qt.Key_F13)
k.set_enabled(True)

# the same pedal through Windows' door: made-up messages handed to the knob's own filter, nothing injected
assert k.native(0x0100, 0x7C, 0) is True                             # WM_KEYDOWN, F13
until(lambda: ctx.rig.state.ptt, 3, "pedal down by a Windows message")
assert k.native(0x0100, 0x7C, 1 << 30) is True                       # the key repeating while held: ignored
assert k.native(0x0101, 0x7C, 0) is True                             # WM_KEYUP
until(lambda: not ctx.rig.state.ptt, 3, "pedal up by a Windows message")

# the radio is disconnected with the pedal down
k.native(0x0100, 0x7C, 0)
until(lambda: ctx.rig.state.ptt, 3, "pedal down before the disconnect")
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 5, "radio disconnected")
pump(0.3)
assert not k.pedal_down
k.native(0x0101, 0x7C, 0)
seen.clear()
QTest.keyClick(win, Qt.Key_F14)                                      # no radio: said, nothing else
QTest.keyClick(win, Qt.Key_F13)
pump(0.2)
assert not k.pedal_down and any("no radio" in s for s in seen), seen
win.show_page("RIG")
pump(0.3)
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected again")

# ---- a learned letter key and a text box ---------------------------------------------------------------------------------
edit = QLineEdit(win)
edit.setGeometry(100, 100, 300, 48)
edit.show()
QTest.keyClicks(edit, "abq")
assert edit.text() == "abq"                                          # nothing learned yet: Q is a letter
edit.clear()
dlg = knob.KnobDialog(win, ctx)
dlg.setAttribute(Qt.WA_DontShowOnScreen)
dlg.show()
pump(0.2)
QTest.mouseClick(dlg.learn_btns[knob.PRESS], Qt.LeftButton)
QTest.keyClick(dlg, Qt.Key_Q)
pump(0.1)
assert k.keys()[knob.PRESS]["name"] == "Q", k.keys()[knob.PRESS]
warn = dlg.warn.text()
print(warn, flush=True)
assert "F13 to F24" in warn and "Q" in warn, warn                    # the warning, and what to choose instead
assert dlg.warn.heightForWidth(dlg.warn.width()) <= dlg.warn.height(), "the warning is cut off"
assert dlg.height() <= 533 and dlg.width() <= 853 - 2 * m
dlg.grab().save(os.path.join(out, "knob_letter_warning.png"))
dlg.accept()
pump(0.1)

assert k.enabled
step = k.step()
notes.clear()
QTest.keyClicks(edit, "abq")
pump(0.1)
assert edit.text() == "ab", edit.text()                              # on: the learned Q never reaches the box ...
assert k.step() != step and any("KNOB STEP" in t for _, t in notes)  # ... it did the dial's press instead
# the on-screen keyboard's own typing is not a key from a device: its Q is still a letter
for kind in (QEvent.KeyPress, QEvent.KeyRelease):
    QApplication.sendEvent(edit, QKeyEvent(kind, Qt.Key_Q, Qt.NoModifier, "q"))
assert edit.text() == "abq", edit.text()
step = k.step()
k.set_enabled(False)
edit.clear()
QTest.keyClicks(edit, "abq")
pump(0.1)
assert edit.text() == "abq" and k.step() == step                     # off: an ordinary key again
edit.hide()
edit.deleteLater()

# FORGET
dlg = knob.KnobDialog(win, ctx)
dlg.setAttribute(Qt.WA_DontShowOnScreen)
dlg.show()
pump(0.2)
QTest.mouseClick(dlg.forget_btns[knob.PRESS], Qt.LeftButton)
pump(0.1)
assert knob.PRESS not in k.keys() and dlg.names[knob.PRESS].text() == "not learned"
assert not dlg.forget_btns[knob.PRESS].isEnabled()
# Esc stops waiting for a key and learns nothing
QTest.mouseClick(dlg.learn_btns[knob.PRESS], Qt.LeftButton)
assert k.learning == knob.PRESS
QTest.keyClick(dlg, Qt.Key_Escape)
pump(0.1)
assert k.learning is None and knob.PRESS not in k.keys() and dlg.isVisible()
dlg.accept()

# ---- the night theme: the window can be read ---------------------------------------------------------------------------
ctx.set("theme", "night")
pump(0.4)
dlg = knob.KnobDialog(win, ctx)
dlg.setAttribute(Qt.WA_DontShowOnScreen)
dlg.show()
pump(0.3)
assert dlg.height() <= 533 and dlg.width() <= 853 - 2 * m
dlg.grab().save(os.path.join(out, "knob_night.png"))
dlg.accept()
same_size("at the end")

assert not ctx.rig.state.ptt
k.close()
ctx.rig.disconnect_rig()
pump(0.5)
win.close()
ctx.shutdown()
print("OK")
