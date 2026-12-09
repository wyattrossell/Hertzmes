"""MORE > CONTEST in the real UI with the simulated radio: a general contest started from the EVENT window,
contacts typed and logged with Enter (no check-and-save window: on this page the row is that form and Enter
is the confirmation), a duplicate held back until LOG IT is pressed a second time, serial numbers, score and
the LOG page following; messages on F1 to F8 sent as Morse and decoded again from the sound that went to
the radio, greyed in a voice mode; a park activation with a park-to-park contact; both written out
(Cabrillo, ADIF, the park's file named as Parks on the Air asks) into a scratch folder and read back.
Nothing is transmitted and nothing leaves this computer."""
import tempfile
import os, re, sys, time, traceback
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_contest_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import alertsound, contest, cw, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.ui import pages_contest
from hertzmes.ui.context import Ctx
from hertzmes.ui.logging_ui import QsoDialog
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_contest import ContestExport, EventDialog, MessagesDialog, SessionDialog

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
alertsound.player = lambda samples, rate, speaker: None
exports = Path(out) / "export"                      # never the real Documents\Hertzmes
pages_contest.export_folder = lambda: exports

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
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


def in_dialog(kind, body, tries=100):
    """Run body(dialog) once a window of that kind has opened (it blocks until answered)."""
    def run(left=tries):
        dlg = next((w for w in app.topLevelWidgets() if type(w) is kind and w.isVisible()), None)
        if dlg is None:
            assert left > 0, f"no {kind.__name__} opened"
            QTimer.singleShot(100, lambda: run(left - 1))
            return
        body(dlg)
    QTimer.singleShot(200, run)


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()} x {w.height()} px"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def page_fits(state):
    assert (win.width(), win.height()) == (853, 533), (state, win.size())
    for w in cp.findChildren(QPushButton) + cp.findChildren(QLineEdit) + cp.findChildren(QComboBox):
        if w.isVisible():
            inside(w, f"{state}: {w.text() if hasattr(w, 'text') else 'the mode box'!r}")
    for b in cp.msg_btns + [cp.log_btn, cp.wipe_btn, cp.event_btn, cp.export_btn]:
        for line in b.text().split("\n"):
            assert b.fontMetrics().horizontalAdvance(line) <= b.width() - 4, f"{state}: '{line}' is cut off"


def dialog_fits(dlg, what):
    assert dlg.width() <= win.width() and dlg.height() <= win.height(), (what, dlg.size())
    for b in dlg.findChildren(QPushButton):
        if b.isVisible():
            assert b.height() >= 44 and b.width() >= 44, (what, b.text(), b.size())
    seen[what] = True


def no_popup():
    return not [w for w in app.topLevelWidgets() if isinstance(w, QsoDialog) and w.isVisible()]


def type_in(box, text):
    QTest.keyClicks(box, text)


seen = {}
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
assert "CONTEST" in win.extra, "the CONTEST tile is not there"
win.show_page("CONTEST")
cp = win.extra["CONTEST"]
log_page = win.stack.widget(win.page_index["LOG"])
pump(0.4)

# ---- before any event: the page says so, and nothing can be logged or sent --------------------------------------------
assert cp.verdict.text() == "NO EVENT RUNNING: TAP EVENT TO START ONE"
assert not any(b.isEnabled() for b in cp.msg_btns) and "tap EVENT" in cp.note.text()
type_in(cp.call, "k1abc")
assert cp.call.text() == "K1ABC"                         # capitals as it is typed
QTest.keyClick(cp.call, Qt.Key_Return)
assert ctx.log.count() == 0 and cp.verdict.text().startswith("NO EVENT RUNNING")
QTest.keyClick(cp.call, Qt.Key_Escape)                   # Esc wipes
assert cp.call.text() == ""
page_fits("no event")
win.grab().save(os.path.join(out, "contest_0_empty.png"))

# ---- EVENT > NEW EVENT: a general contest ------------------------------------------------------------------------------
def new_general(dlg):
    dialog_fits(dlg, "new event")
    assert dlg.kind.currentData() == "general" and dlg.name.text() == "CONTEST" and dlg.first_cell.isVisible()
    assert not dlg.cells[0].isVisible() and not dlg.cells[1].isVisible()         # nothing of this station's to set
    dlg.kind.select_data("fieldday")
    assert dlg.cells[0].isVisible() and dlg.caps[0].text() == "MY CLASS" and dlg.caps[1].text() == "MY SECTION"
    assert dlg.name.text() == "ARRL-FD" and not dlg.first_cell.isVisible()
    dlg.ok.click()                                       # the class is missing
    assert dlg.isVisible() and "Fill in MY CLASS" in dlg.problem.text()
    dlg.kind.select_data("dx")
    assert dlg.edits[0].text() == "5", dlg.edits[0].text()   # the country file's zone for N0ABC, offered
    dlg.grab().save(os.path.join(out, "contest_1_new_event.png"))
    dlg.kind.select_data("general")
    dlg.name.setText("test cw")
    QTest.keyClick(dlg.name, Qt.Key_Return)              # Enter starts it


def first_events(dlg):
    dialog_fits(dlg, "events")
    assert "No event yet" in dlg.list.item(0).text() and not dlg.use_btn.isEnabled() and not dlg.exp_btn.isEnabled()
    in_dialog(SessionDialog, new_general)
    dlg.new_btn.click()


in_dialog(EventDialog, first_events)
cp.event_btn.click()
pump(0.3)
assert seen == {"events": True, "new event": True}
s = cp.session()
assert s is not None and (s.event, s.name, s.serial) == ("general", "TEST-CW", 1)
assert cp.verdict.text() == "GENERAL CONTEST: TEST-CW" and list(cp.boxes) == ["nr"]
assert [b.text() for b in cp.msg_btns][:3] == ["F1\nCQ", "F2\nEXCH", "F3\nTU"]

# the radio's frequency and mode are taken as they are
assert cp.mhz.text() == "14.07400" and cp.mhz.isReadOnly() and cp.band_lbl.text() == "20m"
assert cp.mode.currentData() == "SSB" and cp.send_lbl.text() == "59 001"
assert not any(b.isEnabled() for b in cp.msg_btns) and "voice mode (SSB)" in cp.note.text() and "no voice keyer" in cp.note.text()
QTest.keyClick(cp.call, Qt.Key_F1)                       # the key says the same as the greyed button
assert told("voice mode", "error") and not ctx.rig.state.ptt
ctx.rig.set_mode(Mode.CW)
ctx.rig.set_freq(14_030_000)
until(lambda: cp.mode.currentData() == "CW" and cp.mhz.text() == "14.03000", 5, "the page follows the radio")
assert cp.send_lbl.text() == "599 001" and (cp.sent.text(), cp.rcvd.text()) == ("599", "599")
page_fits("general contest")

# ---- three contacts by typed text and Enter, one of them a duplicate -----------------------------------------------------
QTest.keyClick(cp.call, Qt.Key_Return)                   # nothing typed
assert "TYPE THE OTHER STATION'S CALLSIGN" in cp.verdict.text() and ctx.log.count() == 0
type_in(cp.call, "k1abc")
assert cp.verdict.text() == "NEW STATION   NEW: United States ON 20m" and cp._state == "new"
QTest.keyClick(cp.call, Qt.Key_Return)                   # the number is missing
assert cp.verdict.text() == "Fill in NR RCVD." and ctx.log.count() == 0 and win.focusWidget() is cp.boxes["nr"]
cp.call.setFocus()
QTest.keyClick(cp.call, Qt.Key_Space)                    # the space bar goes to the next box
assert win.focusWidget() is cp.boxes["nr"] and cp.call.text() == "K1ABC"
type_in(cp.boxes["nr"], "12")
win.grab().save(os.path.join(out, "contest_2_typing.png"))
QTest.keyClick(cp.boxes["nr"], Qt.Key_Return)            # Enter logs: that is the confirmation
pump(0.2)
assert ctx.log.count() == 1 and no_popup()
assert cp.verdict.text() == "LOGGED K1ABC  NR 001   NEW: United States ON 20m" and cp._state == "logged"
assert cp.call.text() == "" and cp.boxes["nr"].text() == "" and cp.send_lbl.text() == "599 002"
assert not win.banner.isVisible()                        # the row said it: nothing lies over the message buttons
q1 = ctx.log.entries()[0]
assert (q1.call, q1.freq, q1.mode, q1.rst_sent, q1.rst_rcvd) == ("K1ABC", 14_030_000, "CW", "599", "599")
assert q1.extra == {"contest_id": "TEST-CW", "stx": "1", "srx": "12"} and q1.notes == "NR 001 / 012"

type_in(cp.call, "dl1abc")
QTest.keyClick(cp.call, Qt.Key_Tab)                      # Tab moves on as well
assert win.focusWidget() is cp.boxes["nr"]
QTest.keyClick(cp.boxes["nr"], Qt.Key_Backtab)
assert win.focusWidget() is cp.call
type_in(cp.boxes["nr"], "3")
QTest.keyClick(cp.boxes["nr"], Qt.Key_Return)
pump(0.2)
assert ctx.log.count() == 2 and cp.verdict.text() == "LOGGED DL1ABC  NR 002   NEW: Fed. Rep. of Germany ON 20m"

type_in(cp.call, "k1abc")                                # worked already on this band in this mode
assert cp._state == "dupe" and re.fullmatch(r"DUPE: K1ABC WORKED \d\d:\d\d ON 20m CW", cp.verdict.text()), cp.verdict.text()
type_in(cp.boxes["nr"], "13")
win.grab().save(os.path.join(out, "contest_3_dupe.png"))
cp.log_btn.click()                                       # the first press does not save it
pump(0.2)
assert ctx.log.count() == 2 and cp.verdict.text() == "DUPE: PRESS LOG IT AGAIN TO SAVE K1ABC ANYWAY"
assert cp.call.text() == "K1ABC" and cp.send_lbl.text() == "599 003"
cp.log_btn.click()                                       # the second does
pump(0.2)
assert ctx.log.count() == 3 and no_popup() and cp.verdict.text() == "LOGGED K1ABC  NR 003"
assert cp.send_lbl.text() == "599 004" and cp.session().serial == 4 and len(cp.session().ids) == 3

# what the page shows of the session: the newest first, the duplicate marked, the score and the rate
rows = [[cp.table.item(r, c).text() for c in range(1, 7)] for r in range(cp.table.rowCount())]
print(rows, "|", cp.score.text(), "|", cp.score2.text(), "|", cp.rate.text(), flush=True)
assert rows == [["K1ABC", "20m", "CW", "599 003", "599 013", "DUPE"],
                ["DL1ABC", "20m", "CW", "599 002", "599 003", "1 PT NEW: Fed. Rep. of Germany ON 20m"],
                ["K1ABC", "20m", "CW", "599 001", "599 012", "1 PT NEW: United States ON 20m"]]
assert cp.score.text() == "4" and cp.score2.text() == "2 QSOs  2 PTS x 2 = 4  (1 DUPE)"
assert cp.rate.text() == "RATE  10 MIN: 3   60 MIN: 3"
win.grab().save(os.path.join(out, "contest_4_three.png"))
page_fits("three contacts")

# the LOG page has them like any other contact
win.show_page("LOG")
pump(0.3)
assert log_page.info.text().startswith("3 QSOs") and log_page.table.rowCount() == 3
assert log_page.table.item(0, 1).text() == "K1ABC" and "NR 003 / 013" in log_page.table.item(0, 7).text()
win.show_page("CONTEST")
pump(0.3)

# on another band the same station is good again, and the line says where it was worked
ctx.rig.set_freq(7_030_000)
until(lambda: cp.band_lbl.text() == "40m", 5, "the radio on 40 m")
type_in(cp.call, "k1abc")
assert cp._state == "other" and cp.verdict.text() == "WORKED ON 20m CW: GOOD AGAIN HERE   NEW: United States ON 40m"
ctx.rig.set_freq(14_030_000)
until(lambda: cp.band_lbl.text() == "20m", 5, "the radio back on 20 m")
assert cp._state == "dupe"                               # the band changed under the callsign: the line follows
cp.wipe_btn.click()
assert cp.call.text() == "" and cp.verdict.text() == "GENERAL CONTEST: TEST-CW"

# ---- a message button in CW: Morse through the simulated radio, decoded again from what went out ---------------------------
sent = []
real_transmit = ctx.audio.transmit
ctx.audio.transmit = lambda samples: (sent.append(np.array(samples, dtype=np.float32)), real_transmit(samples))[1]
dp = win.digi_page
dp.cw.speed.select_data(25)
until(lambda: ctx.audio.running and "contest" in ctx._audio_holders, 6, "the radio's sound running for the tone")
cp._message_state()
assert all(b.isEnabled() for b in cp.msg_btns), cp.note.text()
assert "send Morse as a tone through the sound card, 25 WPM" in cp.note.text() and "ESC stops" in cp.note.text()


def heard():
    d = cw.Decoder(tone_hz=dp.freq)
    return d.feed(np.concatenate([np.zeros(6000, np.float32), sent[-1], np.zeros(24000, np.float32)])) + d.flush()


QTest.keyClick(cp.call, Qt.Key_F1)                       # the hardware key
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 6, "F1 being sent, keyed through the rig manager")
assert not any(b.isEnabled() for b in cp.msg_btns)       # one at a time
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 40, "F1 sent")
assert cp.last_sent == "CQ TEST N0ABC N0ABC" and "CQ TEST N0ABC N0ABC" in heard(), heard()
until(lambda: all(b.isEnabled() for b in cp.msg_btns), 5, "the buttons back")
cp.msg_btns[1].click()                                   # EXCH names the other station: none typed yet
assert told("type its callsign first", "error") and len(sent) == 1
type_in(cp.call, "w9xyz")
cp.msg_btns[1].click()                                   # the button: callsign, report the short way, the next number
until(lambda: ctx.audio.tx_active, 6, "F2 being sent")
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 40, "F2 sent")
assert cp.last_sent == "W9XYZ 5NN 004" and "W9XYZ 5NN 004" in heard(), heard()
until(lambda: all(b.isEnabled() for b in cp.msg_btns), 5, "the buttons back again")
cp.msg_btns[0].click()                                   # and Esc stops one that is going out
until(lambda: ctx.audio.tx_active and ctx.rig.state.ptt, 6, "F1 again")
QTest.keyClick(cp.call, Qt.Key_Escape)
until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 5, "stopped by Esc")
assert cp.call.text() == "W9XYZ"                         # Esc stopped the sending; it did not wipe the row
QTest.keyClick(cp.call, Qt.Key_Escape)
assert cp.call.text() == ""
ctx.audio.transmit = real_transmit

# in a voice mode the buttons are greyed, with a line saying why, and the sound is let go
ctx.rig.set_mode(Mode.USB)
until(lambda: cp.mode.currentData() == "SSB", 5, "the radio in a voice mode")
until(lambda: "contest" not in ctx._audio_holders and not ctx.audio.running, 5, "the sound let go")
assert not any(b.isEnabled() for b in cp.msg_btns) and "voice mode (SSB)" in cp.note.text()
assert (cp.sent.text(), cp.rcvd.text()) == ("59", "59")
ctx.rig.set_mode(Mode.CW)
until(lambda: cp.mode.currentData() == "CW" and all(b.isEnabled() for b in cp.msg_btns), 6, "CW again")

# ---- EXPORT: Cabrillo and ADIF, into the scratch folder, and read back ------------------------------------------------------
def export_general(dlg):
    dialog_fits(dlg, "export contest")
    assert dlg.folder == exports and dlg.cab_btn.isVisible() and dlg.adif_btn.text() == "ADIF FILE"
    assert not dlg.open_btn.isEnabled()
    dlg.cab_btn.click()
    seen["cabrillo"] = dlg.result.text()
    dlg.adif_btn.click()
    seen["adif"] = dlg.result.text()
    assert dlg.open_btn.isEnabled()
    dlg.grab().save(os.path.join(out, "contest_5_export.png"))
    dlg.close_btn.click()


in_dialog(ContestExport, export_general)
cp.export_btn.click()
print(seen["cabrillo"].replace("\n", " | "), flush=True)
assert "Wrote 1 file to" in seen["cabrillo"] and "N0ABC-TEST-CW.log" in seen["cabrillo"]
logged = ctx.log.entries()
day = contest.day(logged[0].ts)
when = [time.strftime("%Y-%m-%d %H%M", time.gmtime(q.ts)) for q in logged]
cab = (exports / "N0ABC-TEST-CW.log").read_text(encoding="utf-8").split("\n")
assert cab == ["START-OF-LOG: 3.0", "CREATED-BY: Hertzmes 0.1.0", "CONTEST: TEST-CW", "CALLSIGN: N0ABC",
               "CATEGORY-OPERATOR: SINGLE-OP", "CATEGORY-BAND: 20M", "CATEGORY-MODE: CW", "CLAIMED-SCORE: 4",
               "GRID-LOCATOR: EM77", "OPERATORS: N0ABC",
               f"QSO: 14030 CW {when[0]} N0ABC         599    1      K1ABC         599    12",
               f"QSO: 14030 CW {when[1]} N0ABC         599    2      DL1ABC        599    3",
               f"QSO: 14030 CW {when[2]} N0ABC         599    3      K1ABC         599    13",
               "END-OF-LOG:", ""], cab
adi = (exports / f"N0ABC-TEST-CW-{day}.adi").read_text(encoding="utf-8")
assert adi.count("<EOR>") == 3 and "<CONTEST_ID:7>TEST-CW <STX:1>2 <SRX:1>3 " in adi and "<STATION_CALLSIGN:5>N0ABC" in adi

# ---- a park activation, with a park-to-park contact ----------------------------------------------------------------------------
def new_park(dlg):
    dlg.kind.select_data("pota")
    assert dlg.caps[0].text() == "MY PARK (SEVERAL: COMMAS)" and not dlg.cells[1].isVisible() and not dlg.first_cell.isVisible()
    dlg.edits[0].setText("us-12")
    dlg.ok.click()
    assert dlg.isVisible() and "US-12 is not a park reference: they look like US-1234" in dlg.problem.text()
    dlg.edits[0].setText("us-1234")
    dlg.grab().save(os.path.join(out, "contest_6_new_park.png"))
    dlg.ok.click()


def second_events(dlg):
    assert dlg.list.count() == 1 and dlg.list.item(0).text().startswith("NOW    GENERAL CONTEST: TEST-CW   3 contacts")
    assert "You send: 599 004." in dlg.about.text() and not dlg.use_btn.isEnabled() and dlg.end_btn.isEnabled()
    dlg.grab().save(os.path.join(out, "contest_7_events.png"))
    in_dialog(SessionDialog, new_park)
    dlg.new_btn.click()


in_dialog(EventDialog, second_events)
cp.event_btn.click()
pump(0.3)
s = cp.session()
assert (s.event, s.name, s.mine) == ("pota", "POTA", {"park": "US-1234"})
assert cp.verdict.text() == "POTA ACTIVATION: POTA  US-1234" and list(cp.boxes) == ["park"]
assert cp.table.rowCount() == 0 and cp.score.text() == "0" and cp.progress.text() == "0 OF 10 CONTACTS TODAY (UTC)"
assert cp.send_lbl.text() == "599" and cp.msg_btns[6].text() == "F7\nPARK"
page_fits("park activation")

type_in(cp.call, "k4swl")                                # an ordinary hunter: no park of their own
QTest.keyClick(cp.call, Qt.Key_Space)
assert win.focusWidget() is cp.rcvd                      # real reports are given from a park: the box is on the way
cp.rcvd.selectAll()
type_in(cp.rcvd, "579")
QTest.keyClick(cp.rcvd, Qt.Key_Return)
pump(0.2)
assert ctx.log.count() == 4 and cp.verdict.text() == "LOGGED K4SWL" and no_popup()
type_in(cp.call, "w9xyz")                                # this one is in a park too
QTest.keyClick(cp.call, Qt.Key_Space)
QTest.keyClick(cp.rcvd, Qt.Key_Space)
assert win.focusWidget() is cp.boxes["park"]
type_in(cp.boxes["park"], "us-1")
QTest.keyClick(cp.boxes["park"], Qt.Key_Return)          # not a whole reference yet
assert ctx.log.count() == 4 and "US-1 is not a park reference" in cp.verdict.text() and cp._state == "problem"
type_in(cp.boxes["park"], "us-0001")                     # the box was selected: this replaces it
assert cp.boxes["park"].text() == "US-0001" and cp.verdict.text() == "NEW STATION   NEW: US-0001"
QTest.keyClick(cp.boxes["park"], Qt.Key_Return)
pump(0.2)
assert ctx.log.count() == 5 and cp.verdict.text() == "LOGGED W9XYZ   NEW: US-0001"
hunter, p2p = ctx.log.entries()[3:]
assert hunter.extra == {"my_sig": "POTA", "my_sig_info": "US-1234", "my_pota_ref": "US-1234"} and hunter.rst_rcvd == "579"
assert p2p.extra == {"my_sig": "POTA", "my_sig_info": "US-1234", "my_pota_ref": "US-1234", "sig": "POTA",
                     "sig_info": "US-0001", "pota_ref": "US-0001"} and p2p.notes == "POTA US-1234 P2P US-0001"
assert cp.score.text() == "2" and cp.score2.text() == "2 QSOs  1 PARK TO PARK"
assert cp.progress.text() == "2 OF 10 CONTACTS TODAY (UTC)"
assert [cp.table.item(0, c).text() for c in (1, 5, 6)] == ["W9XYZ", "599 US-0001", "NEW: US-0001"]
type_in(cp.call, "w9xyz")                                # the same station without its park would repeat nothing...
assert cp._state == "other"
type_in(cp.boxes["park"], "us-0001")                     # ...but from the same park again it is a duplicate
assert cp._state == "dupe"
cp.wipe_btn.click()
win.grab().save(os.path.join(out, "contest_8_park.png"))
win.show_page("LOG")
pump(0.3)
assert log_page.info.text().startswith("5 QSOs")
win.show_page("CONTEST")
pump(0.3)


def export_park(dlg):
    dialog_fits(dlg, "export park")
    assert not dlg.cab_btn.isVisible() and dlg.adif_btn.text() == "ADIF FILES" and "one ADIF file for each park" in \
        dlg.findChildren(type(dlg.result))[1].text()
    dlg.adif_btn.click()
    seen["park files"] = dlg.result.text()
    dlg.close_btn.click()


in_dialog(ContestExport, export_park)
cp.export_btn.click()
name = f"N0ABC@US-1234-{contest.day(p2p.ts)}.adi"       # named as Parks on the Air asks
assert name in seen["park files"], seen["park files"]
records = (exports / name).read_text(encoding="utf-8").split("\n")[2:-1]
assert len(records) == 2 and "<CALL:5>K4SWL " in records[0] and "<MY_SIG:4>POTA <MY_SIG_INFO:7>US-1234 <MY_POTA_REF:7>US-1234 " in records[0]
assert "<SIG:4>POTA <SIG_INFO:7>US-0001 <POTA_REF:7>US-0001 <MY_SIG:4>POTA <MY_SIG_INFO:7>US-1234 " in records[1]
assert sorted(p.name for p in exports.iterdir()) == sorted(["N0ABC-TEST-CW.log", f"N0ABC-TEST-CW-{day}.adi", name])

# ---- MESSAGES: the words on a button changed; the events taken up again, ended, exported, forgotten -----------------------------
def edit_messages(dlg):
    dialog_fits(dlg, "messages")
    assert dlg.list.count() == 8 and dlg.list.item(0).text() == "F1   CQ:   CQ POTA DE {MYCALL} {MYCALL} K"
    assert dlg.caption.text() == "CQ"
    dlg.list.setCurrentRow(6)
    assert dlg.text.text() == "PARK {PARK}"
    dlg.caption.selectAll()
    type_in(dlg.caption, "my park")
    dlg.text.selectAll()
    type_in(dlg.text, "ref {park} {park}")               # capitals as it is typed, here too
    assert dlg.text.text() == "REF {PARK} {PARK}"
    dlg.grab().save(os.path.join(out, "contest_9_messages.png"))
    dlg.done_btn.click()


def third_events(dlg):
    assert dlg.list.count() == 2 and dlg.list.item(0).text().startswith("NOW    POTA ACTIVATION: POTA  US-1234   2 contacts")
    assert "Your park: US-1234." in dlg.about.text()
    in_dialog(MessagesDialog, edit_messages)
    dlg.msg_btn.click()
    dlg.list.setCurrentRow(1)                            # the contest again
    assert dlg.use_btn.isEnabled()
    dlg.use_btn.click()


in_dialog(EventDialog, third_events)
cp.event_btn.click()
pump(0.3)
assert seen.get("messages") and cp.store.messages("pota")[6] == ("MY PARK", "REF {PARK} {PARK}")
assert contest.fill(cp.store.messages("pota")[6][1], park="US-1234") == "REF US-1234 US-1234"
s = cp.session()
assert (s.event, s.serial, len(s.ids)) == ("general", 4, 3) and cp.send_lbl.text() == "599 004"
assert cp.table.rowCount() == 3 and cp.score.text() == "4" and cp.msg_btns[6].text() == "F7\nNR?"
again = contest.Store()                                  # as the program would find it after a restart
assert again.current().serial == 4 and again.current().ids == s.ids and len(again.sessions) == 2
assert again.messages("pota")[6] == ("MY PARK", "REF {PARK} {PARK}")

# a contact deleted on the LOG page is gone from the session's count as well
ctx.log.delete(s.ids[-1])
ctx.logger.changed.emit()
pump(0.2)
assert cp.table.rowCount() == 2 and len(cp.session().ids) == 2 and cp.score2.text() == "2 QSOs  2 PTS x 2 = 4"


def end_it(dlg):
    dlg.end_btn.click()                                  # the current one, selected as the window opens
    assert dlg.list.item(1).text().startswith("ENDED  GENERAL CONTEST: TEST-CW") and not dlg.end_btn.isEnabled()
    assert dlg.exp_btn.isEnabled()                       # an ended event can still be written out
    in_dialog(ContestExport, lambda e: (e.cab_btn.click(), seen.update(ended=e.result.text()), e.close_btn.click()))
    dlg.exp_btn.click()
    dlg.list.setCurrentRow(0)
    pages_contest.confirm = lambda *a, **k: True
    dlg.del_btn.click()                                  # the park activation is forgotten; its contacts stay in the log
    assert dlg.list.count() == 1
    dlg.close_btn.click()


in_dialog(EventDialog, end_it)
cp.event_btn.click()
pump(0.3)
assert "N0ABC-TEST-CW.log" in seen["ended"]
assert (exports / "N0ABC-TEST-CW.log").read_text(encoding="utf-8").count("QSO: ") == 2
assert cp.session() is None and cp.verdict.text() == "NO EVENT RUNNING: TAP EVENT TO START ONE"
assert ctx.log.count() == 4 and len(cp.store.sessions) == 1 and cp.table.rowCount() == 0
assert not any(b.isEnabled() for b in cp.msg_btns) and cp.export_btn.isEnabled()
until(lambda: "contest" not in ctx._audio_holders, 5, "no event: the sound is left alone")

# ---- Field Day's boxes, and every theme at 853 x 533 ------------------------------------------------------------------------------
cp.store.start("fieldday", "", {"class": "3a", "section": "ky"}, time.time())
cp._reload()
pump(0.3)
assert list(cp.boxes) == ["class", "section"] and not cp.sent_cell.isVisible() and cp.send_lbl.text() == "3A KY"
type_in(cp.call, "w1aw")
QTest.keyClick(cp.call, Qt.Key_Space)
type_in(cp.boxes["class"], "2a")
QTest.keyClick(cp.boxes["class"], Qt.Key_Space)
assert win.focusWidget() is cp.boxes["section"]
type_in(cp.boxes["section"], "ct")
QTest.keyClick(cp.boxes["section"], Qt.Key_Return)
pump(0.2)
assert ctx.log.count() == 5 and cp.verdict.text() == "LOGGED W1AW   NEW: SECTION CT"
assert ctx.log.entries()[-1].extra["arrl_sect"] == "CT" and cp.score2.text() == "1 QSO  2 PTS  1 SECTIONS"
page_fits("field day")
type_in(cp.call, "w1aw")
for theme in ("night", "day", "contrast", "tactical"):
    ctx.set("theme", theme)
    pump(0.3)
    assert (win.width(), win.height()) == (853, 533), (theme, win.size())
    assert cp._state == "dupe" and ctx.colors["tx"] in cp.verdict.styleSheet()
    win.grab().save(os.path.join(out, f"contest_theme_{theme}.png"))
page_fits("after the themes")

win.show_page("LOG")
until(lambda: "contest" not in ctx._audio_holders, 5, "the sound let go on leaving the page")
assert (win.width(), win.height()) == (853, 533)

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
