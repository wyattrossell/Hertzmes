"""Nicknames in the real UI: the NICKNAMES window on the LOG page, a nickname given from a station
card (with no callbook account), and nicknames shown or accepted on the LOG, FT8, JS8, GRID and MSG
screens. Nothing here talks to any server."""
import tempfile
import json, os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_nick_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import timesync
from hertzmes.ft8.decoder import Decode
from hertzmes.js8 import codec as js8codec
from hertzmes.js8.station import Js8Station
from hertzmes.logbook import Qso
from hertzmes.ui.callbook import NicknamesDialog, StationCard
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import QsoDialog
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_msg import ComposeDialog
from hertzmes.ui.widgets import FormDialog
from hertzmes.winlink.mailbox import OUTBOX

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.settings.set("callsign", "N0ABC")
ctx.settings.set("grid", "FN31pr")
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


def said(text):
    return any(text in t for _, t in notes)


def click(root, text):
    QTest.mouseClick(next(b for b in root.findChildren(QPushButton) if b.text() == text and b.isVisible()), Qt.LeftButton)


def top(kind):
    return next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())


def fits(dlg):
    assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533 - 2 * m, (dlg.width(), dlg.height())
    assert all(b.height() >= 44 for b in dlg.findChildren(QPushButton) if b.isVisible())
    assert all(e.height() >= 42 for e in dlg.findChildren(QLineEdit) if e.isVisible())


ran = {}


def in_dialog(kind, opener, fn, close="CLOSE"):
    """Open a modal window with `opener`, run fn(window) inside it, close it."""
    def act():
        dlg = top(kind)
        fn(dlg)
        fits(dlg)
        ran["ok"] = True
        if close:
            click(dlg, close)
    ran["ok"] = False
    QTimer.singleShot(300, act)
    opener()
    pump(0.1)
    assert ran["ok"], "the window's script did not finish"


def form(values, button="SAVE", delay=300):
    """Fill in the next FormDialog that opens and press a button."""
    def act():
        dlg = top(FormDialog)
        ran["form_fields"] = sorted(dlg.edits)
        ran["form_defaults"] = {k: e.text() for k, e in dlg.edits.items()}
        fits(dlg)
        for k, v in values.items():
            dlg.edits[k].setText(v)
        click(dlg, button)
    QTimer.singleShot(delay, act)


def tap_row(listw, startswith):
    i = next(i for i in range(listw.count()) if listw.item(i).text().strip().startswith(startswith))
    listw.scrollToItem(listw.item(i))
    pump(0.05)
    QTest.mouseClick(listw.viewport(), Qt.LeftButton, pos=listw.visualItemRect(listw.item(i)).center())
    pump(0.1)


stored = lambda: json.load(open(os.path.join(home, "nicknames.json"), encoding="utf-8"))

# ---- LOG page: the NICKNAMES button sits inside the touch margin ---------------------------------------------
win.show_page("LOG")
lp = win.stack.currentWidget()
pump(0.3)
for w in lp.findChildren(QPushButton) + lp.findChildren(QLineEdit):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44 and tl.x() >= m and tl.x() + w.width() <= win.width() - m, (w.text(), tl, w.size())
ctx.log.save(Qso("K1ABC", 14_074_000, "FT8", "-07", "-09", "FN42", "Robert", ts=int(timesync.now()) - 600))
ctx.log.save(Qso("G4AAA", 7_078_000, "JS8", "+01", "", "IO91", ts=int(timesync.now()) - 300))
ctx.logger.changed.emit()
pump(0.2)


# ---- the NICKNAMES window: add, refuse, change, remove ---------------------------------------------------------
def nick_window(dlg):
    rows = lambda: [dlg.list.item(i).text() for i in range(dlg.list.count())]
    assert "No nicknames yet" in rows()[0]
    form({"call": "k1abc", "nick": "Bob"})
    click(dlg, "ADD")
    assert ran["form_fields"] == ["call", "nick"]
    assert len(rows()) == 1 and rows()[0].startswith("Bob") and rows()[0].endswith("K1ABC"), rows()
    # the same nickname for somebody else is refused and asked again; the second try is accepted
    form({"call": "G4AAA", "nick": "bob"}, delay=300)
    def again():
        f = top(FormDialog)
        ran["kept"] = (f.edits["call"].text(), f.edits["nick"].text())     # what was typed is still there
        f.edits["nick"].setText("Big Mike")
        click(f, "SAVE")
    QTimer.singleShot(900, again)
    click(dlg, "ADD")
    assert said("Bob is already the nickname of K1ABC") and ran["kept"] == ("G4AAA", "bob"), ran.get("kept")
    assert [r.split()[-1] for r in rows()] == ["G4AAA", "K1ABC"], rows()         # in order of nickname
    # a nickname that looks like a callsign is refused
    form({"call": "W9XYZ", "nick": "N1ZZZ"}, delay=300)
    QTimer.singleShot(900, lambda: click(top(FormDialog), "CANCEL"))
    click(dlg, "ADD")
    assert said("looks like a callsign") and len(rows()) == 2
    click(dlg, "CHANGE")
    assert said("Tap a nickname first")
    dlg.list.setCurrentRow(0)
    form({"nick": "Mike"})
    click(dlg, "CHANGE")
    assert ran["form_fields"] == ["nick"] and ran["form_defaults"] == {"nick": "Big Mike"}
    assert rows()[1].startswith("Mike") and dlg.list.currentRow() == 1, rows()
    dlg.grab().save(os.path.join(out, "nicknames_window.png"))


in_dialog(NicknamesDialog, lambda: click(lp, "NICKNAMES"), nick_window)
assert stored() == {"G4AAA": "Mike", "K1ABC": "Bob"}
pump(0.2)

# ---- LOG: the table shows them; a nickname typed as the callsign is understood ------------------------------------
calls = [lp.table.item(r, 1).text() for r in range(lp.table.rowCount())]
assert calls == ["G4AAA (Mike)", "K1ABC (Bob)"], calls
lp.table.selectRow(1)
assert lp._selected().call == "K1ABC"
lp.call.setText("mike")
click(lp, "LOG QSO")
until(lambda: any(isinstance(w, QsoDialog) and w.isVisible() for w in app.topLevelWidgets()), 5, "check-and-save window")
qd = top(QsoDialog)
assert qd.call.text() == "G4AAA" and "Nickname: Mike" in qd.found.text(), (qd.call.text(), qd.found.text())
qd.call.setText("Bob")                              # typed in the window itself
qd.mhz.setText("14.074")
qd.grab().save(os.path.join(out, "nicknames_qso.png"))
click(qd, "SAVE TO LOG")
pump(0.4)
assert ctx.log.count() == 3 and ctx.log.entries(limit=1, newest_first=True)[0].call == "K1ABC"   # the callsign is what is logged
win.grab().save(os.path.join(out, "nicknames_log.png"))


# ---- a station card with no callbook account: it opens, and gives a nickname ---------------------------------------
def card(dlg):
    assert dlg.title.text() == "W9XYZ" and "Lookups need your HamQTH.com login" in dlg.body.text()
    form({"nick": "Net control"})
    click(dlg, "NICKNAME")
    assert dlg.title.text() == "W9XYZ (Net control)"
    dlg.grab().save(os.path.join(out, "nicknames_card.png"))


lp.call.setText("w9xyz")
in_dialog(StationCard, lambda: click(lp, "LOOK UP"), card)
assert stored()["W9XYZ"] == "Net control"
lp.call.setText("net CONTROL")                      # and the nickname finds the card again
in_dialog(StationCard, lambda: click(lp, "LOOK UP"), lambda dlg: ran.update(title=dlg.title.text()))
assert ran["title"] == "W9XYZ (Net control)"
lp.call.clear()

# ---- GRID: listed by nickname, the callsign in the detail line ----------------------------------------------------
now = timesync.now()
ctx.heard.add("K1ABC", "FN42", -7, 14_074_000, "FT8", now - 60)
ctx.heard.add("W1AW", "FN31", -12, 14_074_000, "FT8", now - 90)
win.show_page("GRID")
gp = win.grid_page
gp.refresh()
pump(0.2)
names = [gp.roster.item(i).text().split()[0] for i in range(gp.roster.count())]
assert sorted(names) == ["Bob", "W1AW"], names
tap_row(gp.roster, "Bob")
assert gp.detail.text().startswith("K1ABC (Bob)  FN42") and "station card" in gp.detail.text(), gp.detail.text()
tl = gp.detail.mapTo(win, QPoint(0, 0))
assert tl.y() + gp.detail.height() <= win.height() - m


def rename(dlg):
    form({"nick": ""})                              # emptied: the nickname is removed
    click(dlg, "NICKNAME")
    assert dlg.title.text() == "K1ABC"


in_dialog(StationCard, lambda: QTest.mouseClick(gp.detail, Qt.LeftButton), rename)
pump(0.2)
names = [gp.roster.item(i).text().split()[0] for i in range(gp.roster.count())]
assert sorted(names) == ["K1ABC", "W1AW"], names     # the page followed the change
ctx.nicknames.set("K1ABC", "Bob")
pump(0.1)
win.grab().save(os.path.join(out, "nicknames_grid.png"))

# ---- FT8: the nickname follows the decode, and the decode itself is untouched ------------------------------------------
win.show_page("DIGI")
dp = win.digi_page
dp.set_mode("FT8")                 # (a tap on the mode already showing opens the tuning window)
pump(0.3)
sp = dp.slot
sp.timer.stop()
idx = int(timesync.now() // 15)
sp._decoded_idx = idx
sp._on_decoded([Decode("CQ K1ABC FN42", -9, 0.2, 1200.0), Decode("K1ABC W1AW -11", -14, 0.1, 1700.0)], idx)
rows = [sp.list.item(i).text() for i in range(sp.list.count())]
assert any(r.endswith("CQ K1ABC FN42  [Bob]") for r in rows), rows
assert any(r.endswith("K1ABC W1AW -11") for r in rows), rows          # W1AW sent that one: no nickname
tap_row(sp.list, "-09")
assert sp._selected_call() == "K1ABC" and sp.next_lbl.text().startswith("K1ABC (Bob)"), sp.next_lbl.text()
assert sp.answer_btn.isEnabled()
# what an answer is built from is the decode itself, not the line on the screen
assert sp.list.currentItem().data(Qt.UserRole)[0].text == "CQ K1ABC FN42"
win.grab().save(os.path.join(out, "nicknames_ft8.png"))

# ---- JS8: tag on the frame, TO shows the nickname, the frames sent carry the callsign -------------------------------------
QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)
pump(0.3)
jp = dp.js8
jp.timer.stop()
frames, _ = Js8Station("K1ABC", "FN42").frames_for("CQ CQ CQ FN42")
for i, (f, flags) in enumerate(frames):
    jp._on_decoded([js8codec.Decoded(f, flags, -8, 0.1, 1200.0, js8codec.NORMAL)], js8codec.NORMAL, 100000 + i)
pump(0.1)
rows = lambda: [jp.list.item(i).text() for i in range(jp.list.count())]
assert any("K1ABC" in r and r.endswith("[Bob]") for r in rows()), rows()
n = len(rows())
tap_row(jp.list, next(r.strip() for r in rows() if "K1ABC" in r)[:12])
assert jp.selected == "K1ABC" and jp.to_btn.text() == "TO: Bob", jp.to_btn.text()
assert len(rows()) == n + 1 and "K1ABC (Bob): tap here for the station card" in rows()[-1], rows()[-1]
in_dialog(StationCard, lambda: tap_row(jp.list, "K1ABC (Bob): tap"), lambda dlg: ran.update(title=dlg.title.text()))
assert ran["title"] == "K1ABC (Bob)"
jp.tx_edit.setText("HELLO")
jp.send()
pump(0.1)
assert jp.queue, "nothing was queued"
sent = jp._queue_shown
assert "K1ABC" in sent and "BOB" not in sent.upper().replace("K1ABC", ""), sent
jp.halt()
win.grab().save(os.path.join(out, "nicknames_js8.png"))

# ---- MSG: a nickname as the address is stored as the callsign ------------------------------------------------------------
win.show_page("MSG")
mp = win.stack.currentWidget()
pump(0.2)


def write(dlg):
    assert "nickname" in dlg.to.placeholderText()
    dlg.to.setText("bob; someone@example.org")
    dlg.subject.setText("Net tonight")
    dlg.body.setPlainText("See you at 0100Z.")


in_dialog(ComposeDialog, lambda: click(mp, "NEW"), write, close="PUT IN OUTBOX")
(entry,) = mp.box.list(OUTBOX)
msg = mp.box.read(OUTBOX, entry.mid, mark_read=False)
assert [a.upper() for a in msg.to] == ["K1ABC", "SMTP:SOMEONE@EXAMPLE.ORG"] or \
    [a.upper() for a in msg.to] == ["K1ABC", "SOMEONE@EXAMPLE.ORG"], msg.to
assert mp.list.item(0).text().startswith("Bob"), mp.list.item(0).text()
mp.list.setCurrentRow(0)
pump(0.1)
assert "To:      K1ABC (Bob)" in mp.view.toPlainText(), mp.view.toPlainText()
win.grab().save(os.path.join(out, "nicknames_msg.png"))

assert not errors
print("OK", flush=True)
