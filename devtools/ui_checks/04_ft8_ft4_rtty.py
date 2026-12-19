"""FT8/FT4/RTTY in the real UI against the simulated band (hidden window)."""
import tempfile
import os, sys, time, traceback, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home6_%d" % os.getpid())
shutil.rmtree(home, ignore_errors=True)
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
    os._exit(1)      # a failed check must end the run, not leave it hanging
sys.excepthook = _hook

from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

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
        confirm_log_dialog()
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out: " + what)


def confirm_log_dialog():
    """A completed contact is offered for confirmation; accept it as an operator would."""
    from hertzmes.ui.logging_ui import QsoDialog
    for w in app.topLevelWidgets():
        if isinstance(w, QsoDialog) and w.isVisible():
            w._save()


def shot(name):
    pump(0.2)
    win.grab().save(os.path.join(out, f"{name}.png"))


def rows(panel):
    return [panel.list.item(i).text() for i in range(panel.list.count())]


def find_row(panel, needle):
    for i in range(panel.list.count() - 1, -1, -1):
        if needle in panel.list.item(i).text() and panel.list.item(i).data(Qt.UserRole):
            return i
    return -1


ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected, 3, "sim connect")
win.show_page("DIGI")
dp = win.digi_page
sl = dp.slot
assert dp.mode == "FT8" and dp.panel is sl
until(lambda: ctx.audio.running, 3, "audio start")

# ---------------- FT8: answer a CQ and complete the contact -------------------
t0 = time.time()
until(lambda: find_row(sl, "CQ K1ABC FN42") >= 0, 50, "decode K1ABC's CQ")
print("first CQ decoded after %.0f s; rows:" % (time.time() - t0), rows(sl)[-6:], flush=True)
# a double tap on a slot heading does nothing; on the station it answers it (no ANSWER button needed)
head = next(i for i in range(sl.list.count()) if sl.list.item(i).text().startswith("----"))
sl.list.scrollToItem(sl.list.item(head)); pump(0.1)
QTest.mouseClick(sl.list.viewport(), Qt.LeftButton, pos=sl.list.visualItemRect(sl.list.item(head)).center())      # a real double click begins with a click
QTest.mouseDClick(sl.list.viewport(), Qt.LeftButton, pos=sl.list.visualItemRect(sl.list.item(head)).center())
assert not sl.seq.active and not sl.tx_btn.isChecked() and not notes, notes
row = sl.list.item(find_row(sl, "CQ K1ABC FN42"))
sl.list.scrollToItem(row); pump(0.1)
QTest.mouseClick(sl.list.viewport(), Qt.LeftButton, pos=sl.list.visualItemRect(row).center())      # a real double click begins with a click
QTest.mouseDClick(sl.list.viewport(), Qt.LeftButton, pos=sl.list.visualItemRect(row).center())
assert sl.seq.dx_call == "K1ABC" and sl.tx_btn.isChecked()
assert abs(dp.freq - 1000) < 4, dp.freq
print("answering, tx parity", sl.tx_parity, "next:", sl.seq.next_tx(), flush=True)
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 40, "first FT8 transmission keyed")
shot("ft8_tx")
until(lambda: ctx.log.count() == 1, 150, "FT8 contact logged")
shot("ft8_done")
until(lambda: not sl.seq.active, 40, "sequence finished")
until(lambda: not ctx.rig.state.ptt and not ctx.audio.tx_active, 20, "unkeyed after contact")
assert not sl.tx_btn.isChecked(), "TX stayed enabled after the contact"
q = ctx.log.recent()[0]
print("LOGGED", q, flush=True)
assert q[2] == "K1ABC" and q[4] == "FT8" and q[7] == "FN42" and q[5] and q[6]
print("FT8 rows:\n  " + "\n  ".join(rows(sl)[-16:]), flush=True)
print("FT8 contact took %.0f s" % (time.time() - t0), flush=True)

# ---------------- FT4: call CQ, get answered, complete ---------------------------
QTest.mouseClick(dp.mode_btns["FT4"], Qt.LeftButton)
pump(0.3)
assert dp.mode == "FT4" and sl.proto.name == "FT4" and sl.list.count() == 0
t0 = time.time()
until(lambda: any("decoded" in r for r in rows(sl)), 20, "first FT4 decode pass")
QTest.mouseClick(sl.cq_btn, Qt.LeftButton)
assert sl.tx_btn.isChecked() and sl.seq.next_tx() == "CQ N0ABC FN31"
until(lambda: ctx.log.count() == 2, 120, "FT4 contact logged")
shot("ft4_done")
q = ctx.log.recent()[0]
print("LOGGED", q, flush=True)
assert q[2] == "W9XYZ" and q[4] == "FT4"
print("FT4 rows:\n  " + "\n  ".join(rows(sl)[-14:]), flush=True)
print("FT4 contact took %.0f s" % (time.time() - t0), flush=True)
QTest.mouseClick(sl.halt_btn, Qt.LeftButton)
until(lambda: not ctx.rig.state.ptt and not ctx.audio.tx_active, 5, "HALT unkeys")

# ---------------- RTTY keyboard mode ------------------------------------------------
QTest.mouseClick(dp.mode_btns["RTTY"], Qt.LeftButton)
pump(0.3)
kb = dp.kb
assert dp.panel is kb and kb.mode == "RTTY" and kb.rev.isVisible() and not kb.afc.isVisible()
dp.set_freq(1500)
until(lambda: "CQ CQ CQ DE K1ABC K1ABC K1ABC PSE K" in kb.rx_view.toPlainText(), 60, "RTTY decode")
shot("rtty_rx")
kb.tx_edit.setText("test 123")
kb.send()
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 3, "RTTY tx keyed")
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 30, "RTTY tx finished")
assert "[TX] test 123" in kb.rx_view.toPlainText()

# ---------------- PSK31 still works after the restructure --------------------------------
QTest.mouseClick(dp.mode_btns["PSK31"], Qt.LeftButton)
pump(0.3)
dp.set_freq(1000)
until(lambda: "CQ CQ CQ de K1ABC K1ABC K1ABC pse k" in kb.rx_view.toPlainText(), 60, "PSK31 decode")
QTest.mouseClick(dp.mode_btns["FT8"], Qt.LeftButton)
pump(0.3)
shot("ft8_idle")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK" if not errors else "FAILED", flush=True)
