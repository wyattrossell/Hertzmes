"""Packet work on the MAP page (it used to be the PKT mode of the DIGI page) with the simulated radio: the
DIGI page has no PKT button, MY APRS has PACKET TOOLS and PACKETS HEARD, every packet in the radio's sound is
listed, and at 9600 baud a position goes out by the fast path and is decoded again from what was sent."""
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


def play(audio):
    """Sound into the page as the radio's sound engine hands it over."""
    audio = np.concatenate([np.zeros(1200, np.float32), audio, np.zeros(2400, np.float32)])
    for i in range(0, len(audio), 1024):
        mp._listen(audio[i:i + 1024])


assert win.size().toTuple() == (853, 533)
from hertzmes import g3ruh
from hertzmes.rig import Mode
from hertzmes.ui.aprs_ui import AprsDialog, PacketsHeard, PacketTools
from PySide6.QtCore import QTimer

ctx.set("grid", "EM77at")
ctx.set("callsign", "N0ABC")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
dp = win.digi_page
win.show_page("DIGI")
pump(0.3)
assert "PKT" not in dp.mode_btns and len(dp.mode_btns) == 7 and not hasattr(dp, "pkt")
win.show_page("MAP")
mp = win.map_page
until(lambda: ctx.audio.running and mp._sound_on, 4, "the radio's sound runs for the MAP page")
mp.tune_aprs()
until(lambda: (ctx.rig.state.freq, ctx.rig.state.mode) == (144_390_000, Mode.FM), 3, "on the APRS frequency")

# ---- every packet in the radio's sound is listed, whatever it is ----------------------------------------------------
play(0.3 * ax25.modulate(ax25.aprs_frame("W1AW-9", ax25.position_info(37.2, -84.1, "/>", "mobile"), ["WIDE1-1"])))
play(0.3 * ax25.modulate(ax25.Frame("CQ", "K9XYZ", [], b"not APRS at all, just text")))
play(0.3 * ax25.modulate(ax25.aprs_frame("W1AW", ax25.message_info("K9XYZ", "Not for you", "8"), [])))
until(lambda: mp.packet_count == 3, 5, "three packets heard")
print("\n".join(mp.packets), flush=True)
assert "W1AW-9: position" in mp.packets[0] and "via WIDE1-1" in mp.packets[0]
assert "K9XYZ" in mp.packets[1] and "Not for you" in mp.packets[2]
seen = {}


def in_dialog(kind, body, after=300):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def heard_window(dlg):
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    seen["text"] = dlg.view.toPlainText().splitlines()
    seen["count"] = dlg.count.text()
    mp.heard.emit(ax25.Frame("CQ", "K9XYZ", [], b"one more while it is open"), False)
    pump(0.2)
    seen["live"] = dlg.view.toPlainText().splitlines()[-1]
    dlg.grab().save(os.path.join(out, "packets_heard.png"))
    dlg.accept()


def my_aprs(dlg):
    for b in (dlg.ack, dlg.tools_btn, dlg.heard_btn):
        assert b.height() >= 44, b.text()
    seen["aprs_fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    in_dialog(PacketsHeard, heard_window, 200)
    dlg.heard_btn.click()

    def tools(t):
        seen["tools_fits"] = t.width() <= win.width() and t.height() <= win.height()
        t.speed.select_data(9600)
        t.speed.activated.emit(t.speed.currentIndex())
        t.accept()
    in_dialog(PacketTools, tools, 200)
    dlg.tools_btn.click()
    dlg.accept()


in_dialog(AprsDialog, my_aprs)
mp.aprs_btn.click()
assert seen["fits"] and seen["aprs_fits"] and seen["tools_fits"], seen
assert len(seen["text"]) == 3 and seen["count"] == "3 packets heard" and "one more while it is open" in seen["live"]

# ---- 9600 baud: chosen in PACKET TOOLS, sent by the fast path, decoded again from what went out ----------------------
assert ctx.settings.get("pkt_baud") == 9600 and mp.baud == 9600 and told("9600-baud packet")
assert ctx.audio.fast_sink == mp._fast_sink
fast = []
real_fast = ctx.audio.transmit_fast
ctx.audio.transmit_fast = lambda samples, *a, **k: (fast.append(np.array(samples, dtype=np.float32)),
                                                     real_fast(samples, *a, **k))[1]
mp.send_btn.click()
until(lambda: len(fast) == 1, 4, "the position went out by the fast path")
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 15, "finished")
dem = g3ruh.Demodulator()
frames = dem.feed(np.concatenate([fast[0], np.zeros(4800, np.float32)]))
assert len(frames) == 1 and frames[0].source == "N0ABC" and ax25.parse_aprs(frames[0]).kind == "position", frames
n = mp.packet_count
for i in range(0, len(fast[0]), 4096):               # the radio's own 48 kHz sound, as its 9600 port gives it
    mp._fast_sink(0.5 * fast[0][i:i + 4096])
mp._fast_sink(np.zeros(4800, np.float32))
until(lambda: mp.packet_count == n + 1, 4, "the 9600-baud packet is listed")
assert "(my own)" in mp.packets[-1] and mp.packets[-1].endswith("(9600)"), mp.packets[-1]
mp.set_baud(1200)
assert ctx.audio.fast_sink is None and mp.baud == 1200
win.show_page("LOG")
pump(0.4)
assert not mp._sound_on
win.grab().save(os.path.join(out, "packet.png"))

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
