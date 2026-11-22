"""JS8 inbox, relay and heartbeat acknowledgement in the real UI. Frames are handed to the
panel as if just decoded, so this takes seconds rather than the minutes real JS8 timing needs."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_js8box_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.config import Settings
from hertzmes.js8 import codec
from hertzmes.js8 import inbox as box
from hertzmes.js8.station import Js8Station
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.panel_js8 import InboxDialog

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append(t), print("NOTE", l, t, flush=True)))
ctx.settings.set("callsign", "N0ABC")
ctx.settings.set("grid", "FN31pr")
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


def pump(sec=0.2):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


win.show_page("DIGI")
dp = win.digi_page
QTest.mouseClick(dp.mode_btns["JS8"], Qt.LeftButton)
pump(0.3)
jp = dp.js8
jp.timer.stop()                                  # no radio here: nothing is keyed, the queue just fills
k1, w1 = Js8Station("K1ABC", "FN42"), Js8Station("W1AW", "FN31")
slot = [100000]


def hear(station, text, snr=-8, freq=1200.0):
    """Hand the panel every frame of a transmission, one period apart."""
    frames, _ = station.frames_for(text)
    for f, flags in frames:
        slot[0] += 1
        jp._on_decoded([codec.Decoded(f, flags, snr, 0.1, freq, codec.NORMAL)], codec.NORMAL, slot[0])
    slot[0] += 2
    pump(0.05)


def rows():
    return [jp.list.item(i).text() for i in range(jp.list.count())]


def sent():
    """The message waiting in the transmit queue, as other stations would read it; then clear it
    the way a finished transmission does."""
    if not jp.queue:
        return None
    rx = Js8Station("K9ZZZ", "EN50")
    msg = None
    for i, (f, flags) in enumerate(jp.queue):
        _, m = rx.on_frame(codec.Decoded(f, flags, 0, 0.0, 1500.0, codec.NORMAL), 5000.0 + 15 * i)
        msg = m or msg
    jp.queue.clear()
    jp.tx_changed(False)                         # "transmission complete"
    return msg.text.strip()


# ---- layout: the new button fits and is finger sized --------------------------------------------
m = int(ctx.settings.get("edge_margin"))
tl = jp.inbox_btn.mapTo(win, QPoint(0, 0))
assert jp.inbox_btn.isVisible() and jp.inbox_btn.text() == "INBOX" and jp.inbox_btn.height() >= 44
assert tl.y() + jp.inbox_btn.height() <= win.height() - m and tl.x() + jp.inbox_btn.width() <= win.width() - m
for b in jp.findChildren(QPushButton):
    assert b.height() >= 44, (b.text(), b.height())
win.grab().save(os.path.join(out, "js8_inbox_button.png"))

# ---- a message for me, automatic replies off: kept, not acknowledged ----------------------------------
assert not jp.auto_btn.isChecked()
hear(k1, "N0ABC MSG MEET AT THE BRIDGE AT 0600Z")
assert any("INBOX: message from K1ABC" in r for r in rows()), rows()[-4:]
assert jp.inbox_btn.text() == "INBOX  1 NEW" and not jp.queue
assert any("INBOX" in n for n in notes)
(e,) = jp.station.inbox.entries
assert (e.type, e.sender, e.text) == (box.UNREAD, "K1ABC", "MEET AT THE BRIDGE AT 0600Z")

# ---- automatic replies on -----------------------------------------------------------------------------
QTest.mouseClick(jp.auto_btn, Qt.LeftButton)
hear(k1, "N0ABC MSG SECOND MESSAGE")
assert sent() == "N0ABC: K1ABC ACK" and jp.inbox_btn.text() == "INBOX  2 NEW"

# relay: pass on, and take delivery of something relayed to me
assert jp.station.relay
hear(k1, "N0ABC>W1AW MSG PLEASE CALL ME")
assert sent().startswith("N0ABC: W1AW> MSG PLEASE CALL ME *DE* K1ABC"), jp.queue
hear(w1, "N0ABC>MSG GENERATOR IS FIXED *DE* K1ABC")
back = sent()
assert back.startswith("N0ABC: W1AW> K1ABC ACK"), back      # acknowledged back along the path (a checksum follows)
last = jp.station.inbox.entries[-1]
assert (last.sender, last.text, last.path) == ("K1ABC", "GENERATOR IS FIXED", "W1AW>K1ABC")

# hold mail for another station, announce it on their heartbeat, hand it over once
hear(k1, "N0ABC MSG TO:W1AW ANTENNA PARTY SATURDAY")
assert sent() == "N0ABC: K1ABC ACK"
held = jp.station.inbox.entries[-1]
assert (held.type, held.to, held.sender) == (box.STORE, "W1AW", "K1ABC")
hear(w1, "HB FN31")
assert sent() is None                            # heartbeat acknowledgements are off by default
hear(w1, "N0ABC QUERY MSGS")
assert sent() == f"N0ABC: W1AW YES MSG ID {held.id}"
hear(w1, f"N0ABC QUERY MSG {held.id}")
assert jp.queue and jp.station.inbox.get(held.id).type == box.STORE          # not delivered until it has gone out
got = sent()
assert got.startswith("N0ABC: W1AW MSG ANTENNA PARTY SATURDAY FROM K1ABC"), got
assert jp.station.inbox.get(held.id).type == box.DELIVERED
hear(w1, "N0ABC QUERY MSGS")
assert sent() == "N0ABC: W1AW NO"

# a halted reply never counts as delivered
hear(k1, "N0ABC MSG TO:W1AW ONE MORE")
sent()
held2 = jp.station.inbox.entries[-1]
hear(w1, f"N0ABC QUERY MSG {held2.id}")
assert jp.queue
jp.halt()
assert jp.station.inbox.get(held2.id).type == box.STORE

# ---- the inbox window -------------------------------------------------------------------------------------
seen = {}

def in_dialog():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, InboxDialog) and w.isVisible())
    seen["size"] = (dlg.width(), dlg.height())
    seen["rows"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    seen["buttons"] = [(b.text(), b.height()) for b in dlg.findChildren(QPushButton)]
    dlg.grab().save(os.path.join(out, "js8_inbox.png"))
    assert not dlg.hb.isChecked() and dlg.relay.isChecked()
    QTest.mouseClick(dlg.hb, Qt.LeftButton)       # switch heartbeat acknowledgements on
    dlg.groups.setText("net1, ares")              # join two groups, typed loosely
    dlg.groups.editingFinished.emit()
    seen["groups"] = (dlg.groups.text(), dlg.groups.height())
    # delete a delivered entry, then reply to the first message from K1ABC
    for i in range(dlg.list.count()):
        if dlg.list.item(i).text().startswith("DELIVERED"):
            dlg.list.setCurrentRow(i)
            break
    QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text() == "DELETE"), Qt.LeftButton)
    seen["after_delete"] = dlg.list.count()
    for i in range(dlg.list.count()):
        if "FROM K1ABC" in dlg.list.item(i).text() and dlg.list.item(i).text().startswith("NEW"):
            dlg.list.setCurrentRow(i)
            break
    QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text() == "REPLY"), Qt.LeftButton)

QTimer.singleShot(300, in_dialog)
before = len(jp.station.inbox.entries)
QTest.mouseClick(jp.inbox_btn, Qt.LeftButton)
pump(0.2)
print("inbox dialog", seen["size"], seen["buttons"], flush=True)
print("\n".join("   " + r.replace("\n", " / ") for r in seen["rows"]), flush=True)
assert seen["size"][0] <= 853 - 2 * m and seen["size"][1] <= 533 - 2 * m
assert all(h >= 44 for _, h in seen["buttons"])
assert sum(r.startswith("NEW") for r in seen["rows"]) == 3 and any(r.startswith("HOLDING") for r in seen["rows"])
assert any("(via W1AW>K1ABC)" in r for r in seen["rows"])
assert seen["after_delete"] == len(seen["rows"]) - 1 and len(jp.station.inbox.entries) == before - 1
assert jp.selected == "K1ABC" and jp.to_btn.text() == "TO: K1ABC"            # REPLY addressed the next message
assert jp.inbox_btn.text() == "INBOX" and not jp.station.inbox.unread()      # looked at: no longer new
assert jp.station.hb_ack and ctx.settings.get("js8_hb_ack") is True and Settings().get("js8_hb_ack") is True
assert seen["groups"][0] == "@ARES @NET1" and seen["groups"][1] >= 44
assert Settings().get("js8_groups") == "@ARES @NET1" and jp.station.groups == {"@ARES", "@NET1"}

# heartbeat acknowledgements now on: answered, with the number of the waiting message, once
hear(w1, "HB FN31", snr=-14)
assert sent() == f"N0ABC: W1AW HEARTBEAT SNR -14 MSG ID {held2.id}"
hear(w1, "HB FN31")
assert sent() is None
win.grab().save(os.path.join(out, "js8_after.png"))

# ---- a message to one of my groups, and "can you hear W1AW?" ---------------------------------------------
hear(k1, "@NET1 MSG NET TONIGHT AT 1900Z")
assert sent() == "N0ABC: K1ABC ACK"
g = jp.station.inbox.entries[-1]
assert (g.type, g.to, g.sender, g.text) == (box.UNREAD, "@NET1", "K1ABC", "NET TONIGHT AT 1900Z")
assert any("INBOX: message from K1ABC to @NET1" in r for r in rows()) and jp.inbox_btn.text() == "INBOX  1 NEW"
hear(k1, "@OTHER MSG NOT MY GROUP")
assert sent() is None and jp.station.inbox.entries[-1] is g
hear(k1, "N0ABC QUERY CALL W1AW?")
heard = sent()
print("QUERY CALL answered:", heard, flush=True)
assert heard.startswith("N0ABC: K1ABC YES -08 (") and heard.rstrip().endswith(")")
hear(k1, "N0ABC QUERY CALL JA1XYZ?")
assert sent() is None                            # not heard: no answer

# everything is on disk for the next start
again = box.Inbox()
assert [(x.type, x.to) for x in again.entries if x.type == box.STORE] == [(box.STORE, "W1AW")]
assert len(again.entries) == len(jp.station.inbox.entries)

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
