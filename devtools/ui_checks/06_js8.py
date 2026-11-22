"""JS8 in the real UI against the simulated band (hidden window, real time)."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_js8_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import secure
from hertzmes.js8 import codec
from hertzmes.js8.station import Js8Station
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
ctx.settings.set("secure_enabled", True)      # secured messaging is opt-in (see 10_secure_toggle.py)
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


def until(cond, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out: " + what + "\n  " + "\n  ".join(rows()[-14:]))


def shot(name):
    pump(0.2)
    win.grab().save(os.path.join(out, f"{name}.png"))


ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
win.show_page("DIGI")
dp = win.digi_page
jp = dp.js8


def rows():
    return [jp.list.item(i).text() for i in range(jp.list.count())]


def has(needle):
    return any(needle in r for r in rows())


QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)
pump(0.3)
assert dp.mode == "JS8" and dp.panel is jp and jp.mode is codec.NORMAL
until(lambda: ctx.audio.running, 3, "audio start")
t0 = time.time()

# ---------------- receive: heartbeat, FAST CQ, multi-frame bulletin ----------------
until(lambda: has("K1ABC: @HB HEARTBEAT FN42"), 80, "K1ABC heartbeat decoded")
print("heartbeat after %.0f s" % (time.time() - t0), flush=True)
until(lambda: has("G4AAA: @ALLCALL CQ CQ CQ IO91"), 60, "FAST-speed CQ decoded")
until(lambda: has(" >> W9XYZ: @ALLCALL  WX REPORT RAIN AND 12C IN CHICAGO"), 150, "bulletin assembled")
assert "K1ABC" in jp.station.heard and "W9XYZ" in jp.station.heard and "G4AAA" in jp.station.heard
assert jp.station.heard["K1ABC"].grid == "FN42" and jp.station.heard["G4AAA"].mode == "FAST"
shot("js8_rx")
print("rows so far:\n  " + "\n  ".join(rows()[-10:]), flush=True)

# ---------------- directed query to a tapped station ---------------------------------------
i = next(k for k in range(jp.list.count()) if "K1ABC: @HB" in jp.list.item(k).text())
rect = jp.list.visualItemRect(jp.list.item(i))
jp.list.scrollToItem(jp.list.item(i))
pump(0.2)
QTest.mouseClick(jp.list.viewport(), Qt.LeftButton, pos=jp.list.visualItemRect(jp.list.item(i)).center())
assert jp.selected == "K1ABC" and jp.to_btn.text() == "TO: K1ABC", jp.selected
jp.query("SNR?")
assert len(jp.queue) == 1 and has("TX (1 frame, 15 s)  N0ABC: K1ABC SNR?")
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 20, "JS8 frame keyed")
shot("js8_tx")
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 20, "unkeyed after the frame")
until(lambda: has(" >> K1ABC: N0ABC SNR -07"), 45, "SNR reply received")
print("query/reply ok at %.0f s" % (time.time() - t0), flush=True)

# ---------------- multi-frame free text, one frame per period ----------------------------------
jp.tx_edit.setText("hello from hertzmes this is a longer test message")
jp.send()
n = jp._queue_total
assert n >= 3 and has(f"TX ({n} frames"), rows()[-3:]
sent_at = []
last = [False]
def watch():
    now = ctx.audio.tx_active
    if now and not last[0]:
        sent_at.append(time.time())
    last[0] = now
    return not jp.queue and not ctx.audio.tx_active and len(sent_at) == n
until(watch, 15 * n + 30, "all frames sent")
gaps = [round(b - a, 1) for a, b in zip(sent_at, sent_at[1:])]
print("frame start gaps (s):", gaps, flush=True)
assert all(14.0 <= g <= 16.0 for g in gaps), gaps
phase = [round((t - 0.5) % 15, 2) for t in sent_at]
print("audio start within the period (s after boundary + 0.5):", phase, flush=True)
assert all(p < 0.4 or p > 14.6 for p in phase), phase
until(lambda: has(" >> K1ABC: N0ABC ACK"), 45, "ACK received")
until(lambda: not ctx.rig.state.ptt, 5, "unkeyed")

# ---------------- auto reply to a query addressed to us ------------------------------------------
QTest.mouseClick(jp.auto_btn, Qt.LeftButton)
assert jp.auto_btn.isChecked() and ctx.settings.get("js8_auto") is True
until(lambda: has(" >> W9XYZ: N0ABC SNR?"), 200, "W9XYZ asks for our SNR")
until(lambda: any("TX (1 frame" in r and "N0ABC: W9XYZ SNR" in r for r in rows()), 5, "auto reply queued")
until(lambda: ctx.audio.tx_active, 20, "auto reply sent")
QTest.mouseClick(jp.auto_btn, Qt.LeftButton)
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 20, "unkeyed after auto reply")
print("auto reply ok at %.0f s" % (time.time() - t0), flush=True)

# ---------------- HALT, speed change, encryption ---------------------------------------------------
jp.tx_edit.setText("one two three four five six seven eight nine ten eleven twelve")
jp.send()
assert jp.queue
jp.halt()
assert not jp.queue
jp.speed.select_data("TURBO")
jp._speed_changed()
assert jp.mode is codec.TURBO and dp.wf.bandwidth == 160
jp.send_hb()
until(lambda: ctx.audio.tx_active, 9, "turbo heartbeat keyed")
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 8, "turbo frame finished")
jp.speed.select_data("NORMAL")
jp._speed_changed()

ctx.keystore.create("test-passphrase")
key = secure.generate_key()
ctx.keystore.add("ALPHA NET", key)
ctx.set_protection("encrypt", "ALPHA NET")
assert jp.send_btn.text() == "SEND ENCRYPTED"
jp.select("")
jp.tx_edit.setText("Rally at 0600Z")
jp.send()
assert jp.queue and "FDX" in jp._queue_shown and "RALLY" not in jp._queue_shown, jp._queue_shown
print("encrypted message needs", jp._queue_total, "frames =", jp._queue_total * 15, "s", flush=True)
jp.halt()
ctx.set_protection("clear")

# a protected message from another station: frames -> decoder objects -> panel
other = Js8Station("K9ZZZ", "EN52")
for label, payload in (("DECRYPTED", secure.encrypt(key, "Rally at 0600Z")),
                       ("AUTHENTIC", secure.sign(key, "net control is K9ZZZ"))):
    frames, shown = other.frames_for(f"N0ABC {payload}")
    ds = [codec.Decoded(f, fl, -3, 0.1, 2000.0, codec.NORMAL) for f, fl in frames]
    for k, d in enumerate(ds):
        jp._on_decoded([d], codec.NORMAL, int(time.time() // 15) + k)
    assert any(f">> {label} [ALPHA NET" in r for r in rows()), rows()[-4:]
assert has("Rally at 0600Z") and has("NET CONTROL IS K9ZZZ")
shot("js8_secure")

ctx.shutdown()
print("total %.0f s" % (time.time() - t0))
print("ERRORS", len(errors))
print("OK", flush=True)
