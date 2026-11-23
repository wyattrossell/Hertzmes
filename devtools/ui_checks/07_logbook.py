"""Logging in the real UI: confirmation dialog, edit, export, online logbook upload
(stand-in servers on 127.0.0.1 only, scratch settings)."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_log_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.ft8.qso import Completed
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import AccountsDialog, ExportDialog, QsoDialog
from hertzmes.ui.main_window import MainWindow
from tests.test_logging import FakeWeb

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


def dialog(kind=QDialog):
    return next((w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible()), None)


def btn(root, text):
    return next(b for b in root.findChildren(QPushButton) if b.text() == text)


def in_dialog(fn, delay=300):
    QTimer.singleShot(delay, lambda: fn(dialog()))


ctx.set("callsign", "N0ABC")
ctx.set("grid", "FN31pr")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "sim connect")

# ---------------- a completed FT8 contact asks before it is stored -----------------
win.show_page("DIGI")
dp = win.digi_page
sl = dp.slot
sl.seq.completed.append(Completed("K1ABC", "FN42", "-07", "-12"))
sl._after_change()
until(lambda: dialog(QsoDialog) is not None, 2, "confirmation dialog")
d = dialog(QsoDialog)
assert ctx.log.count() == 0, "stored before the operator confirmed"
assert (d.call.text(), d.sent.text(), d.rcvd.text(), d.grid.text()) == ("K1ABC", "-07", "-12", "FN42")
assert d.mode.currentData() == "FT8" and d.mhz.text() == "14.075500", d.mhz.text()
# the dialog does not freeze the program: the slot clock keeps running behind it
t0 = sl.clock.text
pump(1.2)
assert sl.clock.text != t0, "main window stopped updating while the dialog was open"
d.name.setText("Joe")
d.notes.setText("first FT8 contact")
d.grab().save(os.path.join(out, "log_confirm.png"))
QTest.mouseClick(btn(d, "SAVE TO LOG"), Qt.LeftButton)
until(lambda: ctx.log.count() == 1 and dialog(QsoDialog) is None, 2, "saved")
q = ctx.log.entries()[0]
assert (q.call, q.mode, q.name, q.notes, q.freq) == ("K1ABC", "FT8", "Joe", "first FT8 contact", 14_075_500)
assert any("COMPLETE    K1ABC" in sl.list.item(i).text() for i in range(sl.list.count()))

# discard leaves the log alone; a bad entry is refused with an explanation; two proposals queue
sl.seq.completed.append(Completed("W9XYZ", "EN37", "+01", "-09"))
sl.seq.completed.append(Completed("G4AAA", "IO91", "-03", "-15"))
sl._after_change()
until(lambda: dialog(QsoDialog) is not None, 2, "second dialog")
d = dialog(QsoDialog)
assert d.call.text() == "W9XYZ"
QTest.mouseClick(btn(d, "DISCARD"), Qt.LeftButton)
until(lambda: dialog(QsoDialog) is not None and dialog(QsoDialog).call.text() == "G4AAA", 2, "queued dialog")
d = dialog(QsoDialog)
assert ctx.log.count() == 1
d.when.setText("tomorrow")
QTest.mouseClick(btn(d, "SAVE TO LOG"), Qt.LeftButton)
pump(0.2)
assert dialog(QsoDialog) is d and "Date and time" in d.problem.text() and ctx.log.count() == 1
d.when.setText("2026-11-20 18:30")
d.mhz.setText("7.074")
QTest.mouseClick(btn(d, "SAVE TO LOG"), Qt.LeftButton)
until(lambda: ctx.log.count() == 2 and dialog(QsoDialog) is None, 2, "saved after correction")
g4 = next(q for q in ctx.log.entries() if q.call == "G4AAA")
assert g4.freq == 7_074_000 and time.strftime("%Y-%m-%d %H:%M", time.gmtime(g4.ts)) == "2026-11-20 18:30"

# ---------------- JS8 and keyboard modes offer the same form ----------------------------
dp.set_mode("JS8")
dp.js8.select("KN4CRD")
from hertzmes.js8.station import Heard
dp.js8.station.heard["KN4CRD"] = Heard("KN4CRD", time.time(), -11, 1200.0, "EM73")
QTest.mouseClick(btn(dp.js8, "LOG"), Qt.LeftButton)
until(lambda: dialog(QsoDialog) is not None, 2, "JS8 log form")
d = dialog(QsoDialog)
assert (d.call.text(), d.mode.currentData(), d.sent.text(), d.grid.text()) == ("KN4CRD", "JS8", "-11", "EM73")
QTest.mouseClick(btn(d, "SAVE TO LOG"), Qt.LeftButton)
until(lambda: ctx.log.count() == 3, 2, "JS8 contact saved")
dp.set_mode("RTTY")
QTest.mouseClick(btn(dp.kb, "LOG"), Qt.LeftButton)
until(lambda: dialog(QsoDialog) is not None, 2, "RTTY log form")
d = dialog(QsoDialog)
assert d.mode.currentData() == "RTTY" and d.call.text() == ""
QTest.mouseClick(btn(d, "SAVE TO LOG"), Qt.LeftButton)          # no callsign yet
pump(0.2)
assert "callsign" in d.problem.text().lower() and ctx.log.count() == 3
QTest.mouseClick(btn(d, "DISCARD"), Qt.LeftButton)
pump(0.2)

# ---------------- LOG page: manual entry, edit, table ---------------------------------------
win.show_page("LOG")
lp = win.stack.currentWidget()
assert lp.table.rowCount() == 3
lp.call.setText("dl1bbb")
lp.notes.setText("manual")
QTest.mouseClick(btn(lp, "LOG QSO"), Qt.LeftButton)
until(lambda: dialog(QsoDialog) is not None, 2, "manual entry form")
QTest.mouseClick(btn(dialog(QsoDialog), "SAVE TO LOG"), Qt.LeftButton)
until(lambda: ctx.log.count() == 4 and lp.table.rowCount() == 4, 2, "manual entry saved")
row = next(r for r in range(lp.table.rowCount()) if lp.table.item(r, 1).text() == "K1ABC")
lp.table.selectRow(row)
QTest.mouseClick(btn(lp, "EDIT"), Qt.LeftButton)
until(lambda: dialog(QsoDialog) is not None, 2, "edit form")
d = dialog(QsoDialog)
assert d.name.text() == "Joe" and btn(d, "SAVE CHANGES")
d.rcvd.setText("-14")
QTest.mouseClick(btn(d, "SAVE CHANGES"), Qt.LeftButton)
until(lambda: ctx.log.get(q.id).rst_rcvd == "-14", 2, "edit stored")
assert ctx.log.count() == 4

# ---------------- online logbooks: accounts, auto upload, manual upload, failures ---------------
def wavelog(path, p):
    if path.endswith("/api/version"):
        return 200, '{"status":"ok","version":"2.0"}'
    return (201, '{"status":"created"}') if p["key"] == "wl-key" else (401, '{"status":"failed"}')
wl = FakeWeb(wavelog)
qrz_mode = {"auth": False}
def qrz(path, p):
    if qrz_mode["auth"]:
        return 200, "RESULT=AUTH&REASON=invalid api key"
    return 200, "RESULT=OK&LOGID=1&COUNT=1"
qz = FakeWeb(qrz)

def setup_accounts(dlg):
    assert isinstance(dlg, AccountsDialog)
    names = [dlg.list.item(i).text().strip() for i in range(dlg.list.count())]
    assert names == ["HamQTH.com", "QRZ.com Logbook", "Club Log", "eQSL.cc", "Wavelog / Cloudlog", "LoTW (via TQSL)"], names
    wl_row, qrz_row = dlg.keys.index("wavelog"), dlg.keys.index("qrz")
    dlg.list.setCurrentRow(wl_row)
    app.processEvents()
    assert not dlg.lookup.isVisible() and not dlg.enabled.isChecked()       # the lookup switch is HamQTH's alone
    dlg.edits["url"].setText(wl.url)
    dlg.edits["key"].setText("wl-key")
    dlg.edits["station"].setText("1")
    QTest.mouseClick(dlg.enabled, Qt.LeftButton)
    QTest.mouseClick(dlg.auto, Qt.LeftButton)
    dlg.grab().save(os.path.join(out, "log_accounts.png"))
    QTest.mouseClick(btn(dlg, "TEST"), Qt.LeftButton)
    end = time.time() + 5
    while time.time() < end and "OK:" not in dlg.result.text():
        app.processEvents()
        time.sleep(0.02)
    assert "OK: Server accepted the key" in dlg.result.text(), dlg.result.text()
    QTest.mouseClick(btn(dlg, "SAVE"), Qt.LeftButton)
    assert dlg.list.item(wl_row).text().startswith("ON")
    dlg.list.setCurrentRow(qrz_row)                 # QRZ: switching on with no key is refused
    app.processEvents()
    QTest.mouseClick(dlg.enabled, Qt.LeftButton)
    QTest.mouseClick(btn(dlg, "SAVE"), Qt.LeftButton)
    assert "Fill in every field" in dlg.result.text()
    dlg.edits["key"].setText("QRZ-KEY")
    QTest.mouseClick(btn(dlg, "SAVE"), Qt.LeftButton)
    assert dlg.list.item(qrz_row).text().startswith("ON")
    QTest.mouseClick(btn(dlg, "CLOSE"), Qt.LeftButton)

in_dialog(setup_accounts)
QTest.mouseClick(btn(lp, "ACCOUNTS"), Qt.LeftButton)
cfgs = ctx.logger.services()
assert cfgs["wavelog"]["enabled"] and cfgs["wavelog"]["auto"] and cfgs["qrz"]["enabled"]
assert not cfgs["clublog"]["enabled"]
raw = open(os.path.join(home, "settings.json")).read() + open(os.path.join(home, "secrets.json")).read()
assert "wl-key" not in raw and "QRZ-KEY" not in raw, "an API key was written to disk in clear"
assert "waiting to upload: 4 for QRZ, 4 for WL" in lp.info.text(), lp.info.text()
# point QRZ at the stand-in (the address is a test hook, not something the dialog offers)
stored = dict(ctx.settings.get("log_services")); stored["qrz"] = dict(stored["qrz"], url=qz.url)
ctx.settings.set("log_services", stored)

QTest.mouseClick(btn(lp, "UPLOAD"), Qt.LeftButton)
until(lambda: not ctx.logger.pending_counts()["qrz"] and not ctx.logger.pending_counts()["wavelog"], 10, "upload")
until(lambda: "4 sent" in notes[-1][1], 2, "upload summary")
assert all("QRZ" in lp.table.item(r, 8).text() and "WL" in lp.table.item(r, 8).text() for r in range(4))
assert len(qz.requests) == 4 and len([r for r in wl.requests if r[1].endswith("/api/qso")]) == 4
win.grab().save(os.path.join(out, "log_page.png"))
n_note = len(notes)
QTest.mouseClick(btn(lp, "UPLOAD"), Qt.LeftButton)
assert "Nothing to upload" in notes[-1][1]

# a newly logged QSO goes to the auto-upload service by itself; an edit is sent again
lp.call.setText("JA1XYZ")
QTest.mouseClick(btn(lp, "LOG QSO"), Qt.LeftButton)
until(lambda: dialog(QsoDialog) is not None, 2, "form")
QTest.mouseClick(btn(dialog(QsoDialog), "SAVE TO LOG"), Qt.LeftButton)
until(lambda: ctx.logger.pending_counts()["wavelog"] == 0 and ctx.log.count() == 5, 5, "auto upload")
assert ctx.logger.pending_counts()["qrz"] == 1            # QRZ is manual in this setup
# QRZ now refuses the key: reported, QSO stays pending, marked with "!"
qrz_mode["auth"] = True
QTest.mouseClick(btn(lp, "UPLOAD"), Qt.LeftButton)
until(lambda: notes[-1][0] == "error" and "QRZ does not know this key" in notes[-1][1], 5, "auth failure reported")
assert ctx.logger.pending_counts()["qrz"] == 1
ja = next(r for r in range(lp.table.rowCount()) if lp.table.item(r, 1).text() == "JA1XYZ")
assert "QRZ!" in lp.table.item(ja, 8).text(), lp.table.item(ja, 8).text()

# ---------------- export -----------------------------------------------------------------------------
ex = ExportDialog(lp, ctx)
ex.folder = __import__("pathlib").Path(home) / "export"
ex._export(0)
assert "Wrote 5 QSOs" in ex.result.text(), ex.result.text()
files = list(ex.folder.glob("*.adi"))
text = files[0].read_text()
assert text.count("<EOR>") == 5 and "<SUBMODE:3>JS8" in text and "<STATION_CALLSIGN:5>N0ABC" in text
ex2 = ExportDialog(lp, ctx)
ex2.folder = ex.folder
ex2.grab().save(os.path.join(out, "log_export.png"))
ex2._export(float(ctx.settings.get("last_export_ts")))
assert "No QSOs in that selection" in ex2.result.text()

wl.close(); qz.close()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
