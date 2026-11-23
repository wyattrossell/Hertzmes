"""The PKT mode of the DIGI page (packet radio / APRS) with the simulated radio. The audio of each
transmission is kept and then played to the panel as a receiver would hear it (decoders are not fed while
transmitting), so beacons, messages and acknowledgements are checked as what actually went out."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_pkt_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

import numpy as np

from hertzmes import ax25
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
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


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def lines():
    return dp.pkt.rx_view.toPlainText().splitlines()


def sent_and_done(what):
    """Wait for a transmission to go out and finish, then let the panel hear what was sent."""
    n = len(sent)
    until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 4, what + ": transmitting")
    until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 15, what + ": finished")
    assert len(sent) == n + 1, what + ": not exactly one transmission"
    audio = np.concatenate([np.zeros(1200, np.float32), 0.3 * sent[-1], np.zeros(2400, np.float32)])
    for i in range(0, len(audio), 1024):
        dp.pkt.sink(audio[i:i + 1024])


assert win.size().toTuple() == (853, 533)
sent = []
real_transmit = ctx.audio.transmit
ctx.audio.transmit = lambda samples: (sent.append(np.array(samples, dtype=np.float32)), real_transmit(samples))[1]
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
win.show_page("DIGI")
dp = win.digi_page
dp.mode_btns["PKT"].click()
until(lambda: ctx.audio.running, 4, "audio running")
pump(0.3)
assert dp.mode == "PKT" and dp.stack.currentWidget() is dp.pkt and dp.wf.isVisible()
assert not any(w.isVisible() for w in dp.freq_widgets)           # the tones are fixed: nothing to tune
for w in dp.pkt.findChildren(QPushButton) + dp.pkt.findChildren(QComboBox) + list(dp.mode_btns.values()):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44, (w.text() if hasattr(w, "text") else w, w.height())
    assert tl.x() >= m and tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        (w.text() if hasattr(w, "text") else w, tl, w.size())
assert all(b.fontMetrics().horizontalAdvance(b.text()) <= b.width() - 2 for b in dp.mode_btns.values()), "a mode name is cut off"

# ---- nothing goes out until the station knows who and where it is ---------------------------------------------------
dp.pkt.beacon_btn.click()
assert told("grid locator", "error") and not ctx.audio.tx_active
ctx.set("grid", "EM77at")
dp.pkt.beacon_btn.click()
assert told("callsign", "error") and not ctx.audio.tx_active
ctx.set("callsign", "N0ABC")

# ---- a beacon: sent through the radio, heard back, decoded ------------------------------------------------------------
dp.pkt.beacon_btn.click()
sent_and_done("beacon")
until(lambda: dp.pkt.count == 1, 5, "own beacon decoded")
print("\n".join(lines()), flush=True)
assert lines()[0].startswith("[TX] position 37.8") and "(my own) N0ABC: position" in lines()[1]
assert "via WIDE1-1,WIDE2-1" in lines()[1] and "1 packet heard" in dp.sig_lbl.text() + dp.pkt.status(0.0)

# ---- a message --------------------------------------------------------------------------------------------------------
dp.pkt.send_btn.click()
assert told("needs a callsign to go to", "error")
dp.pkt.to.setText("w1aw")
dp.pkt.text.setText("Hello from the field")
dp.pkt.path.select_data("")
dp.pkt.path.activated.emit(dp.pkt.path.currentIndex())
dp.pkt.send_btn.click()
sent_and_done("message")
until(lambda: dp.pkt.count == 2, 5, "own message decoded")
assert lines()[2] == "[TX] to W1AW: Hello from the field  (message 1)" and dp.pkt.text.text() == ""
assert "(my own)" in lines()[3] and "W1AW" in lines()[3] and "Hello from the field" in lines()[3] and "via" not in lines()[3]
assert ctx.settings.get("aprs_path") == "" and ctx.settings.get("aprs_msgid") == 1

# ---- a message for this station: shown, and acknowledged only when asked ---------------------------------------------
incoming = ax25.aprs_frame("W1AW", ax25.message_info("N0ABC", "Got you fine", "7"), [])
notes.clear()
dp.pkt.heard.emit(incoming)
pump(0.5)
assert told("Packet message from W1AW: Got you fine") and not ctx.audio.tx_active       # AUTO ACK is off
assert not dp.pkt.ack_btn.isChecked()
dp.pkt.ack_btn.click()
dp.pkt.heard.emit(incoming)                          # the sender repeats it until it is acknowledged
sent_and_done("acknowledgement")
assert any(l.strip() == "[TX] ack 7 to W1AW" for l in lines()), lines()
until(lambda: any("(my own)" in l and "ack" in l.lower() for l in lines()), 5, "own ack heard back")
dp.pkt.heard.emit(incoming)                          # heard again straight away: not acknowledged twice
pump(0.6)
assert not ctx.audio.tx_active and sum(1 for l in lines() if l.strip() == "[TX] ack 7 to W1AW") == 1
somebody_else = ax25.aprs_frame("W1AW", ax25.message_info("K9XYZ", "Not for you", "8"), [])
n = len(notes)
dp.pkt.heard.emit(somebody_else)
pump(0.5)
assert len(notes) == n and not ctx.audio.tx_active and "Not for you" in lines()[-1]
win.grab().save(os.path.join(out, "packet.png"))

# ---- too long once protected, and leaving the mode ------------------------------------------------------------------
dp.pkt.to.setText("W1AW")
dp.pkt.text.setText("x" * 67)
dp.pkt.send_btn.click()
sent_and_done("longest message")
dp.set_mode("PSK31")
pump(0.3)
assert dp.stack.currentWidget() is dp.kb and all(w.isVisible() for w in dp.freq_widgets)
assert ctx.settings.get("digi_freq") != 1700                     # the packet tones did not overwrite the tuning

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
