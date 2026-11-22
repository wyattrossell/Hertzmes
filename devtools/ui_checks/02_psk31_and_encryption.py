"""Drive the DIGI page, encryption arming and the on-screen keyboard off-screen."""
import tempfile
import os, sys, time, traceback, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home3_%d" % os.getpid())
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
if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
    for w in (win, win.osk):
        w.setAttribute(Qt.WA_DontShowOnScreen)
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
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")

# ---------------- DIGI: decode the simulated band -------------------------
win.show_page("DIGI")
dp = win.digi_page
dp.set_mode("PSK31")
until(lambda: ctx.audio.running, 3, "audio start")
until(lambda: "CQ CQ CQ de K1ABC K1ABC K1ABC pse k" in dp.kb.rx_view.toPlainText(), 40, "decode station A")
shot("digi_rx")
# tap near (not on) the weak station at 1750 Hz: snap should centre it
x = int(1765 / 3000 * dp.wf.width())
until(lambda: dp.wf._avg[int(1750 / 3000 * 1024)] > (dp.wf._floor or 0) + 10, 40, "station B on air")
pump(2.0)   # let the signal settle on screen, as an operator would
QTest.mouseClick(dp.wf, Qt.LeftButton, pos=QPoint(x, 60))
pump(0.2)
assert abs(dp.freq - 1750) <= 6, dp.freq
print("snap tuned to", dp.freq)
dp.kb.rx_view.clear()
until(lambda: "N4DEF ur rst 599" in dp.kb.rx_view.toPlainText() or "name Pat qth Ohio" in dp.kb.rx_view.toPlainText(),
      60, "decode station B after retune")

# ---------------- transmit in clear (sim loopback) ---------------------------
dp.set_freq(2300)
dp.kb.tx_edit.setText("test one two")
dp.kb.send()
until(lambda: ctx.rig.state.ptt, 2, "PTT keyed for digital TX")
until(lambda: ctx.audio.tx_active, 2, "tx audio started")
shot("digi_tx")
until(lambda: not ctx.audio.tx_active, 30, "tx audio finished")
until(lambda: not ctx.rig.state.ptt, 2, "PTT released after TX")
assert "[TX] test one two" in dp.kb.rx_view.toPlainText()
# STOP TX aborts and unkeys
dp.kb.tune()
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 3, "tune started")
QTest.mouseClick(dp.kb.stop_btn, Qt.LeftButton)
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 3, "STOP TX unkeys")
# leaving the page during TX also unkeys
dp.kb.tune()
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 3, "tune started again")
win.show_page("SECURE")
until(lambda: not ctx.rig.state.ptt and not ctx.audio.running, 3, "leaving DIGI unkeys and stops audio")

# ---------------- SECURE: arming encryption ---------------------------------------
sp = win.stack.currentWidget()
sp.passphrase.setText("test-passphrase")
sp._unlock()
ctx.keystore.add("ALPHA NET", secure.derive_key("shared secret 123", "ALPHA NET"))
sp._refresh()
assert ctx.protect == "clear" and not win.prot_lbl.isVisible()

# cancel the warning -> stays clear
in_dialog(lambda d: (shot("enc_warning"), QTest.mouseClick(find_button(d, "CANCEL"), Qt.LeftButton)))
QTest.mouseClick(sp.prot_btns["encrypt"], Qt.LeftButton)
assert ctx.protect == "clear" and not sp.prot_btns["encrypt"].isChecked() and sp.prot_btns["clear"].isChecked()
assert not win.prot_lbl.isVisible()
# the one-off ENCRYPT tool also goes through the warning
sp.input.setPlainText("Rally at 0600Z")
in_dialog(lambda d: QTest.mouseClick(find_button(d, "CANCEL"), Qt.LeftButton))
sp._encrypt()
assert sp.output.toPlainText() == "" and ctx.protect == "clear"
# confirm -> armed, indicator on every page
in_dialog(lambda d: QTest.mouseClick(find_button(d, "ENABLE ENCRYPTION"), Qt.LeftButton))
QTest.mouseClick(sp.prot_btns["encrypt"], Qt.LeftButton)
assert ctx.protect == "encrypt" and ctx.protect_key == "ALPHA NET"
assert win.prot_lbl.isVisible() and win.prot_lbl.text() == "ENCRYPTION ON: ALPHA NET"
sp._encrypt()                      # no second warning while already armed
assert sp.output.toPlainText().startswith("FDX")
shot("secure_armed")
win.show_page("RIG")
assert win.prot_lbl.isVisible()
shot("rig_enc_indicator")

# ---------------- DIGI with encryption armed -----------------------------------------
win.show_page("DIGI")
until(lambda: ctx.audio.running, 3, "audio restart")
assert dp.kb.send_btn.text() == "SEND ENCRYPTED"
dp.set_freq(2300)
dp.kb.tx_edit.setText("Rally at grid FN31")
sent = []
orig = psk31.modulate
def spy(text, freq, amp=0.5, *a, **k):
    sent.append(text)
    return orig(text, freq, amp, *a, **k)
dp.kb._modulate = spy
dp.kb.send()
dp.kb._modulate = orig
assert any(t.strip().startswith("fdx") for t in sent) and not any("Rally" in t for t in sent), sent
until(lambda: ctx.audio.tx_active, 2, "enc tx started")
shot("digi_enc_tx")
dp.stop_tx()
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 3, "enc tx stopped")
# CQ macro stays in clear even when armed
dp.kb._modulate = spy
dp.kb.macro("CQ CQ CQ de {call} {call} {call} pse k")
dp.kb._modulate = orig
assert any("CQ CQ CQ de N0CALL" in t for t in sent), sent
dp.stop_tx()
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 3, "macro stopped")

# receive path: an encrypted and a signed PSK31 signal with noise -> shown decrypted / verified
ctx.audio.sink = None
ctx.audio.stop()
pump(0.3)
key = ctx.keystore.keys["ALPHA NET"]
rng = np.random.default_rng(3)
dp.kb.rx_view.clear()
for payload in (secure.encrypt(key, "Rally at grid FN31").lower(),
                secure.sign(key, "net control is N0CALL"),
                secure.sign(key, "net control is N0CALL").replace("N0CALL", "N0EVIL")):
    sig = psk31.modulate("\n" + payload + "\n", 2300, 0.1)
    sig = np.concatenate([np.zeros(2000, np.float32), sig, np.zeros(6000, np.float32)])
    sig = sig + 0.05 * rng.standard_normal(len(sig)).astype(np.float32)
    for i in range(0, len(sig), 1024):
        dp.kb.sink(sig[i:i + 1024])
    pump(0.2)
text = dp.kb.rx_view.toPlainText()
assert ">> DECRYPTED [ALPHA NET" in text and "Rally at grid FN31" in text, text
assert ">> AUTHENTIC [ALPHA NET" in text, text
assert "AUTH FAILED" in text, text
shot("digi_secure_rx")

# locking the keystore disarms and clears the indicator
win.show_page("SECURE")
sp._lock()
assert ctx.protect == "clear" and not win.prot_lbl.isVisible()
win.show_page("DIGI")
assert dp.kb.send_btn.text() == "SEND"

ctx.shutdown()
print("NOTES", notes)
print("ERRORS", len(errors))
print("OK" if not errors else "FAILED")
