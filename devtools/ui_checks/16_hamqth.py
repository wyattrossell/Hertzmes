"""HamQTH in the real UI, against the stand-in server in tests/hamqth_server.py (never hamqth.com itself):
the account, LOOK UP, the check-and-save window filling itself in, the upload once saved, a corrected
contact, and tapping stations on the FT8, JS8 and GRID screens."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_hamqth_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import timesync
from hertzmes.config import Settings
from hertzmes.ft8.decoder import Decode
from hertzmes.js8 import codec as js8codec
from hertzmes.js8.station import Js8Station
from hertzmes.logbook import Qso
from hertzmes.ui.callbook import StationCard
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import AccountsDialog, QsoDialog
from hertzmes.ui.main_window import MainWindow
from tests.hamqth_server import FakeHamQth

server = FakeHamQth("N0ABC", "secret")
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


def lookups(call):
    return len([p for p in server.paths("GET") if p.startswith("/api/v2/callbook/" + call)])


seen = {}


def in_dialog(kind, opener, fn, close="CLOSE"):
    """Open a modal window with `opener`, run fn(window) inside it, close it."""
    def act():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        fn(dlg)
        seen[kind.__name__] = (dlg.width(), dlg.height(), [(b.text(), b.height()) for b in dlg.findChildren(QPushButton)
                                                            if b.isVisible()])
        assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533 - 2 * m, (dlg.width(), dlg.height())
        assert all(h >= 44 for _, h in seen[kind.__name__][2])
        seen["ran"] = True
        click(dlg, close)
    seen["ran"] = False
    QTimer.singleShot(300, act)
    opener()
    pump(0.1)
    assert seen["ran"], "the window's script did not finish"


def card_script(expect):
    def fn(dlg):
        until(lambda: "Looking up" not in dlg.body.text(), 5, "the lookup answer")
        seen["card"] = dlg.body.text()
        seen["card_all"] = " ".join(lb.text() for lb in dlg.findChildren(QLabel))
        for part in expect:
            assert part in seen["card"], (part, seen["card"])
    return fn


def qso_window():
    until(lambda: any(isinstance(w, QsoDialog) and w.isVisible() for w in app.topLevelWidgets()), 5, "check-and-save window")
    return next(w for w in app.topLevelWidgets() if isinstance(w, QsoDialog) and w.isVisible())


# ---- no account yet: lookups say what they need, nothing is asked ---------------------------------------
win.show_page("LOG")
lp = win.stack.currentWidget()
pump(0.3)
for w in lp.findChildren(QPushButton) + lp.findChildren(QLineEdit):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.height() >= 44 and tl.x() >= m and tl.x() + w.width() <= win.width() - m, (w, tl, w.size())
assert not ctx.callbook.available()
lp.call.setText("ok2cqr")
def card_without_account(dlg):                     # the card opens (a nickname can be given there) and says what lookups need
    assert "Lookups need your HamQTH.com login" in dlg.body.text() and dlg.title.text() == "OK2CQR"


in_dialog(StationCard, lambda: click(lp, "LOOK UP"), card_without_account)
assert not server.requests
click(lp, "LOG QSO")                             # logging works as it always did, with nothing filled in
qd = qso_window()
assert qd.name.text() == "" and qd.found.text() == "" and not server.requests
click(qd, "LOOK UP")
assert "Lookups need your HamQTH.com login" in qd.found.text()
click(qd, "DISCARD")
pump(0.2)

# ---- the account ----------------------------------------------------------------------------------------
def accounts_first(dlg):
    assert dlg.keys[0] == "hamqth" and dlg.title.text() == "HAMQTH.COM"
    assert "Data provided by HamQTH.com" in dlg.help.text() and "keep your own entry up to date" in dlg.help.text()
    # offered as on until saved once; the lookup switch is there
    assert dlg.enabled.isChecked() and dlg.auto.isChecked() and dlg.lookup.isVisible() and dlg.lookup.isChecked()
    dlg.edits["callsign"].setText("n0abc")
    click(dlg, "SAVE")                             # uploads on with no password: refused
    assert "Fill in every field" in dlg.result.text() and "hamqth" not in (ctx.settings.get("log_services") or {})
    dlg.grab().save(os.path.join(out, "hamqth_account.png"))


in_dialog(AccountsDialog, lambda: click(lp, "ACCOUNTS"), accounts_first)
print("accounts window", seen["AccountsDialog"], flush=True)
ctx.settings.set("log_services", {"hamqth": {"url": server.url}})      # send it to the stand-in, not to hamqth.com


def accounts_wrong_then_right(dlg):
    QTest.mouseClick(dlg.enabled, Qt.LeftButton)
    QTest.mouseClick(dlg.auto, Qt.LeftButton)
    dlg.edits["callsign"].setText("n0abc")
    dlg.edits["password"].setText("wrong")
    for _ in range(3):                             # an impatient operator presses TEST three times
        click(dlg, "TEST")
        until(lambda: dlg.result.text().startswith(("OK:", "PROBLEM:")), 5, "test result")
        assert dlg.result.text().startswith("PROBLEM: HamQTH did not accept that callsign and password"), dlg.result.text()
    assert server.wrong == 1 and not server.locked  # one wrong password went out, not three
    dlg.edits["password"].setText("secret")
    click(dlg, "TEST")
    until(lambda: dlg.result.text().startswith("OK:"), 5, "test result")
    assert "HamQTH accepted the login" in dlg.result.text()
    click(dlg, "SAVE")
    assert dlg.list.item(0).text().startswith("ON") and "Saved." in dlg.result.text()


in_dialog(AccountsDialog, lambda: click(lp, "ACCOUNTS"), accounts_wrong_then_right)
saved = Settings().get("log_services")["hamqth"]
assert saved["callsign"] == "n0abc" and saved["enabled"] and saved["auto"] and saved["lookup"] and saved["url"] == server.url
assert "password" not in saved and "secret" not in open(os.path.join(home, "settings.json")).read()
assert ctx.callbook.available()

# ---- LOOK UP on the LOG page: the card -----------------------------------------------------------------------
lp.call.setText("ok2cqr")
in_dialog(StationCard, lambda: click(lp, "LOOK UP"),
          card_script(["Petr / Petr Hlozek", "Neratovice, Czech Republic", "CQ 15  ITU 28  EU  DXCC 503",
                       "Locator JO70GG", " km at ", "QSL: LoTW, eQSL, bureau, direct", "Licensed since 1998",
                       "17. listopadu 1065"]))
print(seen["card"].replace("\n", " | "), flush=True)
print("card window", seen["StationCard"], flush=True)
assert "Data provided by HamQTH.com" in seen["card_all"] and "petr@example.com" not in seen["card_all"]
assert lookups("OK2CQR") == 1

# ---- logging: the window fills itself in, nothing is stored until SAVE, then it goes to HamQTH ---------------------
click(lp, "LOG QSO")
qd = qso_window()
until(lambda: qd.found.text().startswith("HamQTH:"), 5, "filled in")
print(qd.found.text(), flush=True)
assert (qd.call.text(), qd.name.text(), qd.grid.text(), qd.qth.text(), qd.country.text()) == \
    ("ok2cqr", "Petr", "JO70gg", "Neratovice", "Czech Republic")
assert "CQ 15  ITU 28  EU" in qd.found.text() and "QSL: LoTW" in qd.found.text()
assert lookups("OK2CQR") == 1 and ctx.log.count() == 0 and not server.log      # remembered, not asked twice; nothing saved yet
assert qd.width() <= 853 - 2 * m and qd.height() <= 533 - 2 * m
assert all(e.height() >= 42 for e in qd.findChildren(QLineEdit))
qd.grab().save(os.path.join(out, "hamqth_qso_filled.png"))
qd.mhz.setText("14.0745")
click(qd, "SAVE TO LOG")
until(lambda: len(server.log) == 1, 5, "upload after the operator saved")
pump(0.4)
(q,) = ctx.log.entries()
assert (q.call, q.name, q.grid) == ("OK2CQR", "Petr", "JO70GG")
assert q.extra == {"qth": "Neratovice", "country": "Czech Republic", "dxcc": "503", "cqz": "15", "ituz": "28", "cont": "EU"}
(stored,) = server.log.values()
assert (stored["call"], stored["band"], stored["name"], stored["qth"], stored["cqz"], stored["my_gridsquare"]) == \
    ("OK2CQR", "20M", "Petr", "Neratovice", "15", "FN31PR")
until(lambda: lp.table.item(0, 8) is not None and lp.table.item(0, 8).text() == "HQ", 3, "upload mark in the log table")
win.grab().save(os.path.join(out, "hamqth_log_page.png"))

# what was heard on the air is kept; the callbook only fills gaps or adds precision; typing wins
ctx.logger.propose(Qso("K1ABC", 14_074_000, "FT8", "-07", "-09", "FN42"))
qd = qso_window()
until(lambda: qd.found.text().startswith("HamQTH:"), 5, "filled in")
assert (qd.grid.text(), qd.name.text(), qd.qth.text()) == ("FN42hi", "Bob", "Boston") and "MA" in qd.found.text()
assert "IOTA NA-046" in qd.found.text() and "via W1XYZ" in qd.found.text()
click(qd, "DISCARD")
pump(0.2)
ctx.logger.propose(Qso("K1ABC", 14_074_000, "FT8", "-07", "-09", "EM00", "Robert"))
qd = qso_window()
until(lambda: qd.found.text().startswith("HamQTH:"), 5, "filled in")
assert (qd.grid.text(), qd.name.text(), qd.qth.text()) == ("EM00", "Robert", "Boston")       # heard and typed are left alone
# the operator corrects the callsign: LOOK UP replaces what the first lookup filled in, not what was typed
qd.call.setText("OK2CQR")
click(qd, "LOOK UP")
until(lambda: "CQ 15" in qd.found.text(), 5, "second lookup")
assert (qd.grid.text(), qd.name.text(), qd.qth.text(), qd.country.text()) == ("EM00", "Robert", "Neratovice", "Czech Republic")
assert "MA" not in qd.found.text() and qd.extra.get("state") is None and qd.extra.get("cqz") == "15"
click(qd, "DISCARD")
pump(0.2)
# a station HamQTH does not know: said so, and the contact can still be logged
ctx.logger.propose(Qso("ZZ9ZZZ", 7_074_000, "FT8", "-12", "-15", "AA00"))
qd = qso_window()
until(lambda: "no entry" in qd.found.text(), 5, "unknown callsign")
assert qd.name.text() == "" and qd.grid.text() == "AA00"
click(qd, "SAVE TO LOG")
until(lambda: len(server.log) == 2, 5, "second upload")
assert ctx.log.count() == 2

# ---- a contact corrected here replaces the one on HamQTH -------------------------------------------------------
pump(0.4)
row = next(r for r in range(lp.table.rowCount()) if lp.table.item(r, 1).text() == "OK2CQR")
lp.table.selectRow(row)
asked_before = lookups("OK2CQR")                   # 2: the first, and the LOOK UP button, which always asks afresh
assert asked_before == 2
click(lp, "EDIT")
qd = qso_window()
pump(0.3)
assert qd.found.text() == "" and lookups("OK2CQR") == asked_before      # an edit is left as saved: no lookup until asked
assert (qd.qth.text(), qd.country.text()) == ("Neratovice", "Czech Republic")
qd.mhz.setText("7.0745")
qd.sent.setText("-05")
click(qd, "SAVE CHANGES")
until(lambda: any(k[3] == "40M" and k[0] == "OK2CQR" for k in server.log), 5, "the correction on HamQTH")
pump(0.3)
assert len(server.log) == 2 and not any(k[3] == "20M" for k in server.log)             # replaced, not added beside
assert [mth for mth, p, _, _ in server.requests if p.endswith("/log/qso")] == ["POST", "POST", "PUT"]
assert next(v for k, v in server.log.items() if k[0] == "OK2CQR")["rst_sent"] == "-05"

# ---- GRID: tap a station heard ---------------------------------------------------------------------------------------
now = timesync.now()
ctx.heard.add("K1ABC", "FN42", -7, 14_074_000, "FT8", now - 60)
ctx.heard.add("W9XYZ", "EN37", -12, 14_074_000, "FT8", now - 90)
win.show_page("GRID")
gp = win.grid_page
gp.refresh()
pump(0.2)


def tap_row(listw, startswith):
    i = next(i for i in range(listw.count()) if listw.item(i).text().strip().startswith(startswith))
    listw.scrollToItem(listw.item(i))
    pump(0.05)
    QTest.mouseClick(listw.viewport(), Qt.LeftButton, pos=listw.visualItemRect(listw.item(i)).center())
    pump(0.1)


before = lookups("K1ABC")
tap_row(gp.roster, "K1ABC")
until(lambda: "Bob, Boston, United States" in gp.detail.text(), 5, "who it is, on the GRID page")
print(gp.detail.text().replace("\n", " | "), flush=True)
assert "tap for the full entry" in gp.detail.text() and lookups("K1ABC") == before          # known already: not asked again
tl = gp.detail.mapTo(win, QPoint(0, 0))
assert tl.y() + gp.detail.height() <= win.height() - m
win.grab().save(os.path.join(out, "hamqth_grid.png"))
in_dialog(StationCard, lambda: QTest.mouseClick(gp.detail, Qt.LeftButton), card_script(["Bob", "Boston, United States", "MA, Suffolk", "IOTA NA-046"]))
tap_row(gp.roster, "W9XYZ")
until(lambda: "not in the HamQTH callbook" in gp.detail.text(), 5, "unknown station")
assert lookups("W9XYZ") == 1
tap_row(gp.roster, "K1ABC")
tap_row(gp.roster, "W9XYZ")
pump(0.3)
assert lookups("W9XYZ") == 1                               # "no entry" is remembered too

# ---- FT8: tap a decode ----------------------------------------------------------------------------------------------------
win.show_page("DIGI")
dp = win.digi_page
dp.set_mode("FT8")                 # (a tap on the mode already showing opens the tuning window)
pump(0.3)
sp = dp.slot
sp.timer.stop()
idx = int(timesync.now() // 15)
sp._decoded_idx = idx
sp._on_decoded([Decode("CQ OK2CQR JO70", -9, 0.2, 1200.0), Decode("K1ABC W9XYZ -11", -14, 0.1, 1700.0),
                Decode("TNX BOB 73 GL", -3, 0.0, 900.0)], idx)
assert "Select a station" in sp.next_lbl.text()
tap_row(sp.list, "-09")
until(lambda: "OK2CQR: Petr, Neratovice, Czech Republic" in sp.next_lbl.text(), 5, "who it is, on the FT8 screen")
print(sp.next_lbl.text().replace("\n", " | "), flush=True)
assert "Tap here for the full entry" in sp.next_lbl.text() and sp.answer_btn.isEnabled()
assert lookups("OK2CQR") == asked_before                   # remembered from the LOG page: not asked again
win.grab().save(os.path.join(out, "hamqth_ft8.png"))
in_dialog(StationCard, lambda: QTest.mouseClick(sp.next_lbl, Qt.LeftButton), card_script(["Neratovice"]))
tap_row(sp.list, "-03")                                    # free text: nobody to look up
pump(0.2)
assert "Select a station" in sp.next_lbl.text()

# ---- JS8: tap a station -----------------------------------------------------------------------------------------------------
QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)
pump(0.3)
jp = dp.js8
jp.timer.stop()
frames, _ = Js8Station("K1ABC", "FN42").frames_for("CQ CQ CQ FN42")
for i, (f, flags) in enumerate(frames):
    jp._on_decoded([js8codec.Decoded(f, flags, -8, 0.1, 1200.0, js8codec.NORMAL)], js8codec.NORMAL, 100000 + i)
pump(0.1)
rows = lambda: [jp.list.item(i).text() for i in range(jp.list.count())]
n = len(rows())
tap_row(jp.list, next(r.strip() for r in rows() if "K1ABC" in r)[:12])
until(lambda: any("K1ABC: Bob, Boston, United States" in r for r in rows()), 5, "who it is, in the JS8 list")
assert jp.selected == "K1ABC" and jp.to_btn.text() == "TO: K1ABC" and len(rows()) == n + 1
tap_row(jp.list, next(r.strip() for r in rows() if "CQ" in r)[:12])     # the station again: no second line
pump(0.2)
assert len(rows()) == n + 1
win.grab().save(os.path.join(out, "hamqth_js8.png"))
in_dialog(StationCard, lambda: tap_row(jp.list, "K1ABC: Bob"), card_script(["Bob", "QSL: LoTW, via W1XYZ"]))
assert lookups("K1ABC") == 1                               # one question to HamQTH for all of that

# ---- lookups switched off: nothing is asked, uploads carry on ---------------------------------------------------------------------
stored = dict(ctx.settings.get("log_services"))
stored["hamqth"] = dict(stored["hamqth"], lookup=False)
ctx.settings.set("log_services", stored)
asked = len(server.paths("GET"))
notes.clear()
win.show_page("LOG")
lp.call.setText("G4AAA")
in_dialog(StationCard, lambda: click(lp, "LOOK UP"), lambda dlg: seen.update(off=dlg.body.text()))
assert "switched off" in seen["off"] and len(server.paths("GET")) == asked
click(lp, "LOG QSO")
qd = qso_window()
pump(0.3)
assert qd.found.text() == "" and len(server.paths("GET")) == asked
qd.mhz.setText("14.2")
click(qd, "SAVE TO LOG")
until(lambda: len(server.log) == 3, 5, "upload with lookups off")

# ---- HamQTH out of reach: said, the contact stays in the log and waits ------------------------------------------------------------
server.down = True
notes.clear()
ctx.logger.propose(Qso("W1AW", 14_074_000, "FT8", "-01", "-02", "FN31"))
qd = qso_window()
click(qd, "SAVE TO LOG")
until(lambda: any(l == "error" and "HamQTH" in t for l, t in notes), 6, "upload failure reported")
assert ctx.log.count() == 4 and len(server.log) == 3
assert "1 for HQ" in lp.info.text(), lp.info.text()
server.down = False
click(lp, "UPLOAD")
until(lambda: len(server.log) == 4, 6, "sent once HamQTH is back")

server.close()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
