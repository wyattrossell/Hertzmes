"""LoTW in the real UI, against the stand-in in tests/lotw_server.py (never lotw.arrl.org itself): the
account, the user list, confirmations fetched by the button and by the daily check, the QSL mark in the
log, the confirmed award counts, and "uses LoTW" on the log window, the FT8 screen and the GRID page."""
import tempfile
import os, sys, time, traceback, calendar

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_lotw_%d" % os.getpid())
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
from hertzmes.logbook import Qso
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import AccountsDialog, QsoDialog
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_grid import AwardsDialog
from tests.lotw_server import FakeLotw

server = FakeLotw("n0abc", "webpass")
app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.settings.set("callsign", "N0ABC")
ctx.settings.set("grid", "FN31pr")
# every LoTW address points at the stand-in BEFORE any button is pressed
ctx.settings.set("log_services", {"lotw": {"report_url": server.report_url, "users_url": server.users_url}})
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))
now = int(timesync.now())
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))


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


seen = {}


def in_dialog(kind, opener, fn, close="CLOSE"):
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


def qso_window():
    until(lambda: any(isinstance(w, QsoDialog) and w.isVisible() for w in app.topLevelWidgets()), 5, "check-and-save window")
    return next(w for w in app.topLevelWidgets() if isinstance(w, QsoDialog) and w.isVisible())


# ---- a log with a few contacts, none confirmed --------------------------------------------------------
t0 = now - 3 * 86400
ids = {"k1": ctx.log.save(Qso("K1ABC", 14_074_000, "FT8", "-07", "-09", "FN42", ts=t0)),
       "ja": ctx.log.save(Qso("JA1XYZ", 21_074_000, "FT8", "-18", "-20", "", ts=t0 + 3600)),
       "w1": ctx.log.save(Qso("W1AW", 14_030_000, "CW", "599", "599", "", ts=t0 + 7200)),
       "g4": ctx.log.save(Qso("G4AAA", 7_078_000, "JS8", "", "", "IO91", ts=t0 + 9000))}
ctx.logger.changed.emit()
win.show_page("LOG")
lp = win.stack.currentWidget()
pump(0.4)
assert not server.hits                               # no LoTW login saved: nothing is asked, daily check or not
assert not ctx.logger.lotw_ready() and ctx.lotw_text("K1ABC") == ""

# ---- the account window -----------------------------------------------------------------------------------
server.users = ("K1ABC,%s,03:10:00\nJA1XYZ,%s,11:00:00\nW9XYZ,2019-05-02,23:59:59\nOK2CQR,%s,08:00:00\n"
                % (day(now - 2 * 86400), day(now - 100 * 86400), day(now)))


def account(dlg):
    row = dlg.keys.index("lotw")
    dlg.list.setCurrentRow(row)
    app.processEvents()
    assert dlg.title.text() == "LOTW (VIA TQSL)" and dlg.qsl_btn.isVisible() and dlg.users_btn.isVisible()
    assert not dlg.lookup.isVisible()
    assert set(dlg.edits) == {"location", "password", "user", "web_password"}
    assert "0 contacts confirmed by LoTW, never asked yet" in dlg.result.text() and "No LoTW user list yet" in dlg.result.text()
    click(dlg, "GET CONFIRMATIONS")                    # nothing saved yet: says what is needed, asks nobody
    assert "Save your LoTW user name and website password first" in dlg.result.text() and not server.hits
    dlg.edits["user"].setText("n0abc")
    dlg.edits["web_password"].setText("wrongpass")
    click(dlg, "SAVE")                                 # uploads stay off (no TQSL location): the login is still kept
    assert "Saved." in dlg.result.text()
    click(dlg, "GET CONFIRMATIONS")
    until(lambda: "did not accept the query" in dlg.result.text(), 5, "wrong password reported")
    assert "Username/password incorrect" in dlg.result.text() and "wrongpass" not in dlg.result.text()
    dlg.edits["web_password"].setText("webpass")
    click(dlg, "SAVE")
    click(dlg, "GET LoTW USER LIST")
    until(lambda: "user list updated: 4 stations" in dlg.result.text(), 5, "user list fetched")
    dlg.grab().save(os.path.join(out, "lotw_account.png"))
    for e in dlg.findChildren(QLineEdit):
        assert e.height() >= 42
    assert dlg.result.height() >= 16                   # the answer line still has room


in_dialog(AccountsDialog, lambda: click(lp, "ACCOUNTS"), account)
print("accounts window", seen["AccountsDialog"], flush=True)
saved = Settings().get("log_services")["lotw"]
assert saved["user"] == "n0abc" and "web_password" not in saved and "webpass" not in open(os.path.join(home, "settings.json")).read()
assert saved["report_url"] == server.report_url and saved["enabled"] is False
assert ctx.logger.lotw_ready() and os.path.exists(os.path.join(home, "lotw_users.csv"))
assert any(l == "error" and "did not accept" in t for l, t in notes)

# ---- confirmations --------------------------------------------------------------------------------------------
stamp = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))
server.confirm("K1ABC", "20M", "FT8", t0 + 300, stamp(now - 7200), DXCC="291", COUNTRY="UNITED STATES OF AMERICA",
               STATE="MA", CQZ="05", ITUZ="08", GRIDSQUARE="FN42hi")
server.confirm("JA1XYZ", "15M", "FT8", t0 + 3600, stamp(now - 3600), GRIDSQUARE="PM95", CQZ="25", ITUZ="45",
               DXCC="339", COUNTRY="JAPAN")
server.confirm("ZL1AAA", "10M", "FT8", t0, stamp(now - 1800))          # not in this log
notes.clear()


def get_them(dlg):
    dlg.list.setCurrentRow(dlg.keys.index("lotw"))
    app.processEvents()
    click(dlg, "GET CONFIRMATIONS")
    until(lambda: "LoTW has confirmed 2 contacts" in dlg.result.text(), 5, "confirmations fetched")
    assert "K1ABC 20m" in dlg.result.text() and "JA1XYZ 15m" in dlg.result.text()
    assert "1 confirmation is for contacts that are not in this log" in dlg.result.text()


in_dialog(AccountsDialog, lambda: click(lp, "ACCOUNTS"), get_them)
assert said("LoTW has confirmed 2 contacts")
assert server.queries[-1]["login"] == "n0abc" and server.queries[-1]["qso_qslsince"] == "1900-01-01"
assert set(ctx.log.confirmations()) == {ids["k1"], ids["ja"]}
assert ctx.settings.get("lotw_last_qsl") == stamp(now - 1800) and ctx.settings.get("lotw_checked") > now - 60
ja = ctx.log.get(ids["ja"])
assert ja.grid == "PM95" and ja.extra["cqz"] == "25" and ja.extra["country"] == "JAPAN"      # gaps filled from LoTW
assert ctx.log.get(ids["k1"]).grid == "FN42" and ctx.log.get(ids["k1"]).extra["state"] == "MA"
pump(0.3)
marks = {lp.table.item(r, 1).text(): lp.table.item(r, 8).text() for r in range(lp.table.rowCount())}
print("log marks:", marks, flush=True)
assert marks["K1ABC"] == "LoTW=QSL" and marks["JA1XYZ"] == "LoTW=QSL" and marks["W1AW"] == "" and marks["G4AAA"] == ""
assert lp.table.item(next(r for r in range(lp.table.rowCount()) if lp.table.item(r, 1).text() == "JA1XYZ"), 6).text() == "PM95"
win.grab().save(os.path.join(out, "lotw_log_page.png"))

# the daily check: asked once on opening the LOG page when a day has gone by, quietly unless there is news
asked = len(server.queries)
win.show_page("RIG")
win.show_page("LOG")
pump(0.5)
assert len(server.queries) == asked                    # asked today already
ctx.settings.set("lotw_checked", timesync.now() - 90000)
server.confirm("W1AW", "20M", "CW", t0 + 7200, stamp(now - 60), group="CW", STATE="CT")
notes.clear()
win.show_page("RIG")
win.show_page("LOG")
until(lambda: ids["w1"] in ctx.log.confirmations(), 5, "daily check found the new confirmation")
assert said("LoTW has confirmed 1 contact: W1AW 20m.") and len(server.queries) == asked + 1
assert server.queries[-1]["qso_qslsince"] == stamp(now - 1800)          # only what came after the last answer
ctx.settings.set("lotw_checked", timesync.now() - 90000)
notes.clear()
win.show_page("RIG")
win.show_page("LOG")
until(lambda: len(server.queries) == asked + 2, 5, "asked again a day later")
pump(0.5)
assert not notes                                       # nothing new: nothing said

# ---- AWARDS: worked and confirmed ---------------------------------------------------------------------------------
win.show_page("GRID")
gp = win.grid_page


def awards(dlg):
    labels = [lb.text() for lb in dlg.findChildren(QLabel)]
    tables = [t for t in labels if "GRID SQUARES" in t]
    seen["awards"] = (tables, " ".join(labels))
    for t in tables:
        print(t, flush=True)
    dlg.grab().save(os.path.join(out, "lotw_awards.png"))


in_dialog(AwardsDialog, lambda: QTest.mouseClick(gp.awards_btn, Qt.LeftButton), awards)
tables, everything = seen["awards"]
row = lambda table, title: next(l for l in table.splitlines() if l.startswith(title)).split()
assert len(tables) == 2 and "CONFIRMED BY LoTW" in everything
assert row(tables[0], "DXCC ENTITIES")[2] == "3" and row(tables[1], "DXCC ENTITIES")[2] == "2"
assert row(tables[0], "US STATES")[3] == "2" and row(tables[1], "US STATES")[3] == "2"        # MA and CT, both confirmed
assert row(tables[0], "GRID SQUARES")[2] == "3" and row(tables[1], "GRID SQUARES")[2] == "2"
assert "the 3 of them that LoTW has matched" in everything
print("awards window", seen["AwardsDialog"], flush=True)

# ---- does this station use LoTW? ------------------------------------------------------------------------------------
assert ctx.lotw_text("K1ABC") == "LoTW user, uploaded 2 days ago" and ctx.lotw_text("ZL1AAA") == "not a LoTW user"
ctx.logger.propose(Qso("W9XYZ", 14_074_000, "FT8", "-07", "-09", "EN37"))
qd = qso_window()
assert qd.found.text() == "LoTW user, but no upload since 2019", qd.found.text()
qd.grab().save(os.path.join(out, "lotw_qso_window.png"))
click(qd, "DISCARD")
pump(0.2)
ctx.logger.propose(Qso("ZL1AAA", 28_074_000, "FT8", "-16", "-09", "RF72"))
qd = qso_window()
assert qd.found.text() == "Not a LoTW user"
click(qd, "DISCARD")
pump(0.2)
ctx.heard.add("K1ABC", "FN42", -7, 14_074_000, "FT8", timesync.now() - 60)
gp.refresh()
i = next(i for i in range(gp.roster.count()) if gp.roster.item(i).text().startswith("K1ABC"))
QTest.mouseClick(gp.roster.viewport(), Qt.LeftButton, pos=gp.roster.visualItemRect(gp.roster.item(i)).center())
pump(0.2)
print(gp.detail.text().replace("\n", " | "), flush=True)
assert "LoTW user, uploaded 2 days ago" in gp.detail.text() and "grid worked before" in gp.detail.text()
win.show_page("DIGI")
dp = win.digi_page
dp.set_mode("FT8")                 # (a tap on the mode already showing opens the tuning window)
pump(0.3)
sp = dp.slot
sp.timer.stop()
idx = int(timesync.now() // 15)
sp._decoded_idx = idx
sp._on_decoded([Decode("CQ JA1XYZ PM95", -15, 0.2, 1200.0)], idx)
j = next(i for i in range(sp.list.count()) if "JA1XYZ" in sp.list.item(i).text())
QTest.mouseClick(sp.list.viewport(), Qt.LeftButton, pos=sp.list.visualItemRect(sp.list.item(j)).center())
pump(0.2)
print(sp.next_lbl.text(), flush=True)
assert sp.next_lbl.text().startswith("JA1XYZ: LoTW user, uploaded 3 months ago.")

# ---- LoTW out of reach: said once, nothing lost -----------------------------------------------------------------------
server.down = True
notes.clear()
ctx.logger.fetch_confirmations(quiet=False)
until(lambda: any(l == "error" and "LoTW answered 503" in t for l, t in notes), 6, "failure reported")
assert len(ctx.log.confirmations()) == 3

server.close()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
