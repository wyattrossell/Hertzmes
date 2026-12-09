"""MORE > NET in the real UI: net control. A net made by its form, START NET taking the frequency from the
simulated radio, stations checked in by typing and ENTER (a callsign, a nickname, with MOBILE and TRAFFIC
PRIORITY and a remark) and by tapping the roll-call list, a log line, CHANGE, CHECK OUT and back in, the
count, END NET, and the ICS-309: shown, with mail from both mailboxes and APRS messages of that time in it
(the mailboxes only read), written as three files into a scratch folder, and handed to the MSG page's
compose window. Nothing is transmitted and nothing leaves this computer. A few seconds."""
import tempfile
import os, sys, time, traceback
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_net_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import alertsound, netcontrol, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_msg import ComposeDialog
from hertzmes.ui.pages_net import CheckInDialog, Ics309Dialog, NetDialog, NetPage
from hertzmes.ui.widgets import FormDialog
from hertzmes.winlink import Mailbox, new_message
from hertzmes.winlink.mailbox import INBOX, SENT

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
alertsound.player = lambda samples, rate, speaker: None
QApplication.beep = staticmethod(lambda: None)


def at(text):
    fmt = "%Y-%m-%d %H:%M:%S" if text.count(":") == 2 else "%Y-%m-%d %H:%M"
    return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp()


ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("grid", "EM77")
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


def size_ok():
    assert win.width() == 853 and win.height() == 533, win.size()


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()}x{w.height()}"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def in_dialog(kind, body, after=300):
    """Run body(dialog) once a window of that kind has opened (it blocks until answered)."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def fits(dlg):
    assert dlg.width() <= 853 and dlg.height() <= 533, dlg.size()
    for w in dlg.findChildren(QPushButton) + dlg.findChildren(QLineEdit) + dlg.findChildren(QComboBox):
        if w.isVisible() and w.parent().metaObject().className() != "QComboBoxPrivateContainer":
            assert w.height() >= 44 and w.width() >= 44, (w.metaObject().className(), w.size())


def type_line(text):
    """Typed on a hardware keyboard into the quick line, then ENTER."""
    np.quick.setFocus()
    QTest.keyClicks(np.quick, text)
    QTest.keyClick(np.quick, Qt.Key_Return)
    pump(0.05)


def tap_row(listw, row):
    """A finger on a row of a list."""
    rect = listw.visualItemRect(listw.item(row))
    assert rect.height() >= 44, rect
    QTest.mouseClick(listw.viewport(), Qt.LeftButton, pos=rect.center())
    pump(0.05)


def roster():
    return [np.roster.item(i).text() for i in range(np.roster.count())]


def roll():
    return [np.members.item(i).text() for i in range(np.members.count())]


# ---- the tile behind MORE, and the page before anything is made --------------------------------------------------
size_ok()
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["NET"])
inside(tile, "the NET tile")
tile.click()
pump(0.4)
np = win.extra["NET"]
assert isinstance(np, NetPage) and win.stack.currentWidget() is np
clock = [at("2026-12-08 19:00")]
np.clock = lambda: clock[0]
np.folder = Path(out) / "exports"                    # never the real Documents folder
size_ok()
for w in np.findChildren(QPushButton) + np.findChildren(QLineEdit) + np.findChildren(QComboBox):
    inside(w, w.metaObject().className() + " " + getattr(w, "text", lambda: "")()[:20])
assert np.net_box.currentText() == "NO NET YET: TAP NEW" and np.run_btn.text() == "START NET"
assert "NO SESSION YET" in np.state.text()
win.grab().save(os.path.join(out, "net_empty.png"))
np.run_btn.click()
assert told("Make a net first: tap NEW", "error")
type_line("w1aw")
assert told("No net is running: START NET first", "error") and np.quick.text() == "w1aw"
np.quick.clear()

# ---- a net made by its form ---------------------------------------------------------------------------------------
seen = {}


def make(dlg):
    fits(dlg)
    dlg.ok.click()
    assert "Give the net a name" in dlg.problem.text() and dlg.isVisible()
    dlg.name.setText("tuesday net")
    dlg.freq.setText("vhf")
    dlg.ok.click()
    assert "usual frequency in megahertz" in dlg.problem.text()
    dlg.freq.setText("146.520")
    dlg.mode.select_data("FM")
    dlg.members.setPlainText("W1AW Hiram\nK1ABC Bob\nn0xyz")
    dlg.grab().save(os.path.join(out, "net_form.png"))
    seen["net"] = True
    QTest.keyClick(dlg.name, Qt.Key_Return)          # ENTER keeps it


in_dialog(NetDialog, make)
np.new_btn.click()
pump(0.3)
assert seen.get("net") and [n.name for n in np.book.nets] == ["TUESDAY NET"]
assert np.net_box.currentText() == "TUESDAY NET   146.5200 MHz FM"
assert roll() == ["W1AW  Hiram", "K1ABC  Bob", "N0XYZ"]
assert os.path.exists(os.path.join(home, "nets.json"))
tap_row(np.members, 0)
assert told("No net is running: START NET first", "error") and len(told("START NET first", "error")) == 2

# ---- START NET: it needs the station's callsign, and takes the frequency from the radio ------------------------------
np.run_btn.click()
assert told("set your callsign in SETUP > STATION first", "error") and np.book.active() is None
ctx.set("callsign", "N0ABC")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
ctx.rig.set_freq(147_000_000)
ctx.rig.set_mode(Mode.FM)
until(lambda: ctx.rig.state.freq == 147_000_000 and ctx.rig.state.mode == Mode.FM, 5, "the radio on 147.000 FM")
np.run_btn.click()
s = np.book.active()
assert s is not None and (s.control, s.freq, s.mode, s.started) == ("N0ABC", 147_000_000, "FM", clock[0])
assert told("TUESDAY NET started at 1900Z on 147.0000 MHz FM (where the radio is). Net control: N0ABC.")
assert np.run_btn.text() == "END NET" and not np.net_box.isEnabled() and not np.new_btn.isEnabled()
assert np.state.text() == "TUESDAY NET  08 DEC 1900Z  RUNNING  147.0000 MHz FM  NET CONTROL N0ABC"
assert not ctx.rig.state.ptt                         # running a net keys nothing

# ---- checked in by typing: a callsign and ENTER; a nickname fills in the name ------------------------------------------
ctx.nicknames.set("N9ZZZ", "Zed")
clock[0] = at("2026-12-08 19:02")
type_line("n9zzz")
assert np.quick.text() == "" and roster() == ["1902Z  N9ZZZ  Zed\n "]
assert "N9ZZZ (Zed) checked in at 1902Z." in np.count.text() and np.count.text().startswith("1 CHECKED IN")
clock[0] = at("2026-12-08 19:03")
type_line("k4abc mobile traffic priority northbound on I-75")
assert roster()[0] == "1903Z  K4ABC   MOBILE, WITH PRIORITY TRAFFIC\nnorthbound on I-75"      # the newest at the top
type_line("Zed")                                     # the nickname typed in place of the callsign
assert len(s.checkins) == 2 and "N9ZZZ (Zed) was already checked in at 1902Z." in np.count.text()
type_line("bob")
assert told("BOB does not look like a callsign", "error") and np.quick.text() == "bob" and len(s.checkins) == 2
np.quick.clear()
assert not told("checked in")                        # check-ins are said on the page, not in a banner each time

# ---- checked in from the roll call --------------------------------------------------------------------------------------
clock[0] = at("2026-12-08 19:04")
tap_row(np.members, 0)
assert roster()[0] == "1904Z  W1AW  Hiram\n " and roll()[0] == "W1AW  Hiram   IN"
clock[0] = at("2026-12-08 19:05")
tap_row(np.members, 1)
assert [c.call for c in s.checkins] == ["N9ZZZ", "K4ABC", "W1AW", "K1ABC"] and s.find("K1ABC").name == "Bob"
tap_row(np.members, 0)
assert len(s.checkins) == 4 and "W1AW (Hiram) was already checked in at 1904Z." in np.count.text()
assert roll() == ["W1AW  Hiram   IN", "K1ABC  Bob   IN", "N0XYZ"]
size_ok()

# ---- a log line, CHANGE, CHECK OUT and back in ---------------------------------------------------------------------------
def line(dlg):
    fits(dlg)
    assert dlg.edits["frm"].text() == "K4ABC" and dlg.edits["to"].text() == "N0ABC"
    dlg.edits["to"].setText("w1aw")
    dlg.edits["text"].setText("Passed one PRIORITY message for the EOC")
    QTest.keyClick(dlg.edits["text"], Qt.Key_Return)


np.roster.setCurrentRow(roster().index(next(r for r in roster() if "K4ABC" in r)))
clock[0] = at("2026-12-08 19:10")
in_dialog(FormDialog, line)
np.line_btn.click()
pump(0.3)
assert [(x.frm, x.to, x.text) for x in s.lines] == [("K4ABC", "W1AW", "Passed one PRIORITY message for the EOC")]
assert "Logged at 1910Z: K4ABC to W1AW" in np.count.text()


def change(dlg):
    fits(dlg)
    assert dlg.name.text() == "Zed" and dlg.kind.currentData() == "regular" and dlg.traffic.currentData() == ""
    dlg.kind.select_data("short")
    dlg.traffic.select_data("routine")
    dlg.remarks.setText("leaving at half past")
    dlg.grab().save(os.path.join(out, "net_checkin.png"))
    QTest.keyClick(dlg.remarks, Qt.Key_Return)


np.roster.setCurrentRow(len(roster()) - 1)           # N9ZZZ, the first to check in
in_dialog(CheckInDialog, change)
np.change_btn.click()
pump(0.3)
z = s.find("N9ZZZ")
assert (z.kind, z.traffic, z.remarks) == ("short", "routine", "leaving at half past")
assert roster()[-1] == "1902Z  N9ZZZ  Zed   SHORT TIME, WITH ROUTINE TRAFFIC\nleaving at half past"

np.roster.setCurrentRow(1)                           # W1AW
assert "W1AW" in roster()[1] and np.out_btn.text() == "CHECK OUT"
clock[0] = at("2026-12-08 19:30")
np.out_btn.click()
assert s.find("W1AW").out == clock[0] and roster()[1] == "1904Z  W1AW  Hiram\nCHECKED OUT 1930Z"
assert roll()[0] == "W1AW  Hiram   OUT" and np.out_btn.text() == "CHECK BACK IN"
assert np.count.text().startswith("4 CHECKED IN, 3 STILL HERE, 2 WITH TRAFFIC")
clock[0] = at("2026-12-08 19:40")
np.out_btn.click()
assert s.find("W1AW").out == 0 and "W1AW (Hiram) is back" in np.count.text() and np.out_btn.text() == "CHECK OUT"
clock[0] = at("2026-12-08 19:45")
np.out_btn.click()
assert s.find("W1AW").out == clock[0]
size_ok()
win.grab().save(os.path.join(out, "net_running.png"))

# a callsign typed by mistake is taken off again
type_line("w9oops")
assert len(s.checkins) == 5


def remove(dlg):
    QTimer.singleShot(200, lambda: next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()
                                        and w is not dlg).accept())
    next(b for b in dlg.findChildren(QPushButton) if b.text() == "REMOVE").click()


in_dialog(CheckInDialog, remove)
np.change_btn.click()
pump(0.4)
assert len(s.checkins) == 4 and s.find("W9OOPS") is None and "W9OOPS is off the roster." in np.count.text()

# ---- the day's other traffic: mail in both mailboxes and APRS messages (made up, on this computer) ------------------------
def stored(box, folder, sender, to, subject, when, unread=False):
    msg = new_message(sender, to, subject, "text of the message")
    msg.date = datetime.fromtimestamp(when, timezone.utc)
    box.save(folder, msg, unread=unread)


stored(Mailbox(), SENT, "N0ABC", ["W4XYZ"], "Shelter status", at("2026-12-08 19:20"))
stored(Mailbox(), INBOX, "W4XYZ", ["N0ABC"], "From the day before", at("2026-12-07 19:20"), unread=True)
stored(ctx.direct.box, INBOX, "K1ABC", ["N0ABC"], "Road closures", at("2026-12-08 19:25"), unread=True)
stored(ctx.direct.box, INBOX, "K1ABC", ["N0ABC"], "This morning", at("2026-12-08 09:00"), unread=True)
ctx.aprs_mail.append({"when": at("2026-12-08 19:15"), "dir": "in", "call": "K4ABC-9", "text": "At the bridge",
                      "msgid": "1", "via": "radio", "acked": False})
ctx.aprs_mail.append({"when": at("2026-12-08 19:16"), "dir": "out", "call": "K4ABC-9", "text": "Copy",
                      "msgid": "7", "via": "radio", "acked": True})

# ---- END NET ---------------------------------------------------------------------------------------------------------
clock[0] = at("2026-12-08 20:05")
in_dialog(QDialog, lambda dlg: dlg.reject())
np.run_btn.click()
pump(0.3)
assert s.running                                     # CANCEL: it goes on
in_dialog(QDialog, lambda dlg: dlg.accept())
np.run_btn.click()
pump(0.3)
assert not s.running and s.ended == clock[0] and np.book.active() is None
assert told("TUESDAY NET ended at 2005Z") and np.run_btn.text() == "START NET" and np.net_box.isEnabled()
assert np.state.text() == "TUESDAY NET  08 DEC 1900Z TO 2005Z (ENDED)  147.0000 MHz FM  NET CONTROL N0ABC"
assert len(roster()) == 4                            # the roster of the session that ended stays to be read
type_line("w1aw")
assert told("No net is running: START NET first", "error")
np.quick.clear()
size_ok()

# ---- the ICS-309: shown, written as three files, handed to the MSG page ----------------------------------------------------
clock[0] = at("2026-12-08 20:06")
WANT = ["1900  N0ABC       NET         TUESDAY NET opened on 147.0000 MHz FM. Net control:",
        "1902  N9ZZZ       N0ABC       Checked in (Zed), short time, with ROUTINE traffic.",
        "1903  K4ABC       N0ABC       Checked in, mobile, with PRIORITY traffic. northbound",
        "1904  W1AW        N0ABC       Checked in (Hiram)",
        "1905  K1ABC       N0ABC       Checked in (Bob)",
        "1910  K4ABC       W1AW        Passed one PRIORITY message for the EOC",
        "1915  K4ABC-9     N0ABC       APRS message: At the bridge",
        "1916  N0ABC       K4ABC-9     APRS message: Copy",
        "1920  N0ABC       W4XYZ       Winlink mail sent: Shelter status",
        "1925  K1ABC       N0ABC       Direct mail received: Road closures",
        "1930  W1AW        N0ABC       Checked out",
        "1940  W1AW        N0ABC       Checked back in",
        "1945  W1AW        N0ABC       Checked out",
        "2005  N0ABC       NET         TUESDAY NET closed. 4 checked in, 2 with traffic."]


def form(dlg):
    fits(dlg)
    assert dlg.what.count() == 2 and dlg.what.currentData() == "session"
    assert dlg.what.currentText() == "THIS SESSION: TUESDAY NET, 08 DEC 1900Z" and dlg.incident.text() == "TUESDAY NET"
    text = dlg.view.toPlainText()
    rows = [ln for ln in text.splitlines() if ln[:4].isdigit() and ln[4:6] == "  "]
    assert rows == WANT, rows
    assert "2. Operational period:  2026-12-08 19:00 to 2026-12-08 20:05 UTC" in text
    assert "From the day before" not in text and "This morning" not in text
    dlg.incident.setText("Winter storm drill")
    dlg.operator.setText("Pat Operator")
    dlg.incident.editingFinished.emit()
    text = dlg.view.toPlainText()
    assert "1. Incident name:       Winter storm drill" in text and "4. Radio operator:      Pat Operator, N0ABC" in text
    dlg.grab().save(os.path.join(out, "net_ics309.png"))
    dlg.write_btn.click()
    assert sorted(dlg.files) == ["csv", "html", "txt"] and str(np.folder) in dlg.where.text()
    seen["text"] = text
    seen["files"] = dict(dlg.files)
    # today: everything of the UTC day, the morning's mail too
    dlg.what.setCurrentIndex(1)
    dlg.what.activated.emit(1)
    today = dlg.view.toPlainText()
    assert "2. Operational period:  2026-12-08 00:00 to 2026-12-09 00:00 UTC" in today
    assert "0900  K1ABC       N0ABC       Direct mail received: This morning" in today
    assert "From the day before" not in today and WANT[-1] in today
    # the same on this computer's own clock: it says so (the hours depend on where the computer is)
    dlg.zone.setCurrentIndex(1)
    dlg.zone.activated.emit(1)
    assert "local time" in dlg.view.toPlainText() and ctx.settings.get("net_309_local") is True
    dlg.zone.setCurrentIndex(0)
    dlg.zone.activated.emit(0)
    dlg.what.setCurrentIndex(0)
    dlg.what.activated.emit(0)
    assert dlg.view.toPlainText() == text
    in_dialog(ComposeDialog, compose, after=700)     # the MSG page's window opens once this one has closed
    dlg.mail_btn.click()


def compose(dlg):
    fits(dlg)
    assert dlg.subject.text() == "ICS-309 TUESDAY NET 2026-12-08" and dlg.to.text() == ""
    assert dlg.body.toPlainText().strip() == seen["text"].strip()
    dlg.grab().save(os.path.join(out, "net_as_mail.png"))
    seen["compose"] = True
    dlg.reject()


in_dialog(Ics309Dialog, form)
np.form_btn.click()
until(lambda: seen.get("compose"), 10, "the compose window of the MSG page")
pump(0.3)
assert win.stack.currentIndex() == win.page_index["MSG"]
size_ok()
assert ctx.settings.get("net_operator_name") == "Pat Operator"

# the three files, read back
files = seen["files"]
assert all(p.parent == np.folder for p in files.values()) and np.last_files == files
assert files["txt"].name == "ICS-309-TUESDAY-NET-20261208-200600.txt"
assert files["txt"].read_text(encoding="utf-8") == seen["text"]
table = files["csv"].read_bytes().decode("utf-8").split("\r\n")
assert table[0] == "date,time (UTC),from,to,message,source" and len(table) == 1 + len(WANT) + 1
assert table[1] == "2026-12-08,19:00,N0ABC,NET,TUESDAY NET opened on 147.0000 MHz FM. Net control: N0ABC.,net"
assert "2026-12-08,19:20,N0ABC,W4XYZ,Winlink mail sent: Shelter status,mail" in table
assert "2026-12-08,19:15,K4ABC-9,N0ABC,APRS message: At the bridge,aprs" in table
page = files["html"].read_text(encoding="utf-8")
assert page.startswith("<!DOCTYPE html>") and "1. Incident Name</small>Winter storm drill" in page
assert "4. Radio Operator (Name, Call Sign)</small>Pat Operator, N0ABC" in page
assert "<td>1910</td><td>K4ABC</td><td>W1AW</td><td>Passed one PRIORITY message for the EOC</td>" in page
assert page.split("<tbody>")[1].split("</tbody>")[0].count("<tr><td>") == len(WANT)
# making the log read the mail and changed nothing: what was unread still is, nothing new in any folder
assert Mailbox().unread_count(INBOX) == 1 and ctx.direct.box.unread_count(INBOX) == 2
assert len(Mailbox().list(SENT)) == 1 and len(Mailbox().list("outbox")) == 0
# check-ins are not contacts
assert ctx.log.count() == 0

# ---- the net again another day: the roll call starts afresh, last time's stations can be added to its members ----------------
win.show_page("NET")
pump(0.3)


def learn(dlg):
    assert dlg.members.toPlainText() == "W1AW Hiram\nK1ABC Bob\nN0XYZ"
    dlg.learn_btn.click()
    assert dlg.members.toPlainText() == "W1AW Hiram\nK1ABC Bob\nN0XYZ\nN9ZZZ Zed\nK4ABC"
    assert "2 added from the session of 08 Dec" in dlg.problem.text()
    dlg.ok.click()


in_dialog(NetDialog, learn)
np.edit_btn.click()
pump(0.3)
assert [x.call for x in np.book.nets[0].members] == ["W1AW", "K1ABC", "N0XYZ", "N9ZZZ", "K4ABC"]
assert roll()[3] == "N9ZZZ  Zed"
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 5, "radio disconnected")
clock[0] = at("2026-12-15 19:00")
np.run_btn.click()
s2 = np.book.active()
assert s2 is not None and s2 is not s and (s2.freq, s2.mode) == (146_520_000, "FM")       # no radio: its usual frequency
assert told("TUESDAY NET started at 1900Z on 146.5200 MHz FM (its usual frequency)")
assert roster() == [] and all(not r.endswith("IN") for r in roll())
tap_row(np.members, 3)
assert roster() == ["1900Z  N9ZZZ  Zed\n "]
size_ok()
ctx.set("theme", "night")
pump(0.4)
size_ok()
win.grab().save(os.path.join(out, "net_night.png"))
ctx.set("theme", "tactical")
pump(0.3)

# what is on the screen is what a new start of the program reads: the net still running
again = netcontrol.Book()
assert [x.uid for x in again.sessions] == [s.uid, s2.uid] and again.active().uid == s2.uid
assert [c.call for c in again.sessions[0].checkins] == ["N9ZZZ", "K4ABC", "W1AW", "K1ABC"]
in_dialog(QDialog, lambda dlg: dlg.accept())
np.run_btn.click()
pump(0.3)
assert np.book.active() is None
size_ok()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
