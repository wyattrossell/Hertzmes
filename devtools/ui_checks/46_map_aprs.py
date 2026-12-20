"""This station's own APRS on the MAP page, in the real UI: SEND POSITION through the radio on the RIG
page (refused, in words, until the radio is on the APRS frequency in FM), the settings in MY APRS, a spot
tapped on the map as this station's place, the BEACON pacing itself, messages to and from a station on
the map, an object for an event put on the map and taken off it, the symbols, and the internet feed.
Every packet sent is decoded again here from the sound that went to the radio. Simulated radio, and a
stand-in for the APRS internet servers on this computer: nothing is transmitted and nothing leaves it."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_aprs_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import alertsound, ax25, timesync, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.ui import aprs_ui
from hertzmes.ui.aprs_ui import AprsDialog, AprsMessages
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.widgets import FormDialog
from tests.aprsis_server import FakeAprsIs

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
played = []
alertsound.player = lambda samples, rate, speaker: played.append(len(samples))
beeps = []
QApplication.beep = staticmethod(lambda: beeps.append(1))
server = FakeAprsIs()

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.settings.set("aprsis_addr", f"{server.host}:{server.port}")     # before anything can reach for the real servers
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))

# every packet that goes to the radio is kept, to be decoded again below
sent = []
digi = win.digi_page
really = digi.transmit


def transmit(samples, *a, **k):
    ok = really(samples, *a, **k)
    if ok:
        sent.append(np.array(samples, dtype=np.float32))
    return ok


digi.transmit = transmit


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
    raise AssertionError("timed out: " + (what() if callable(what) else what))


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def in_dialog(kind, body, after=300):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def tap(w, x, y):
    pos = QPoint(int(x), int(y))
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pos), QPointF(w.mapToGlobal(pos)), Qt.LeftButton,
                                              Qt.LeftButton if kind == QEvent.MouseButtonPress else Qt.NoButton,
                                              Qt.NoModifier))


def last_packet():
    """The newest packet that went to the radio, decoded from its sound, once it has gone out."""
    until(lambda: sent and not ctx.audio.tx_active and not digi.tx_pending and not ctx.rig.state.ptt, 8,
          "the packet went out and the radio is receiving again")
    frames = ax25.Demodulator().feed(np.concatenate([sent[-1], np.zeros(2400, dtype=np.float32)]))
    assert len(frames) == 1, len(frames)
    return frames[0], ax25.parse_aprs(frames[0])


def heard(line):
    """A packet as if the radio had heard it."""
    rep = ax25.parse_aprs(ax25.parse_tnc2(line))
    if rep.lat is not None:
        ctx.tracks.aprs(rep, timesync.now())
        ctx.tracksChanged.emit()
    else:
        ctx.aprs_heard(rep)
    return rep


win.show_page("MAP")
mp = win.stack.currentWidget()
pump(0.4)

# ---- the buttons are there, and fit; with no radio nothing is sent, and it says why -------------------------------------
for w, what in ((mp.send_btn, "SEND POSITION"), (mp.beacon_btn, "BEACON"), (mp.msg_btn, "MESSAGES"),
                (mp.aprs_btn, "MY APRS"), (mp.point_btn, "POINT ANTENNA"), (mp.air_btn, "LISTEN 1090")):
    inside(w, what)
assert mp.list.height() >= 44 and mp.map.height() >= 300 and (win.width(), win.height()) == (853, 533)
mp.send_btn.click()
assert told("Connect the mobile or handheld on the RIG page first", "error") and not sent
mp.beacon_btn.click()
assert not mp.beacon_btn.isChecked()

# ---- the radio connected, but on 20 metres: refused until it is on the APRS frequency in FM -----------------------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
until(lambda: ctx.audio.running and ctx._audio_holders == {"map"}, 4, "the radio's sound runs for this page")
ctx.rig.set_freq(14_074_000)
ctx.rig.set_mode(Mode.USB)
until(lambda: ctx.rig.state.freq == 14_074_000 and ctx.rig.state.mode == Mode.USB, 3, "on 20 m")
mp.send_btn.click()
assert told("APRS is sent in FM", "error") and not sent
seen = {}


def my_aprs(dlg):
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    seen["symbols"] = [dlg.symbol.itemText(i) for i in range(dlg.symbol.count())][:3]
    seen["note"] = dlg.note.text()
    dlg.grab().save(os.path.join(out, "my_aprs.png"))
    for b in (dlg.tune_btn, dlg.spot_btn, dlg.object_btn, dlg.feed):
        assert b.height() >= 44
    dlg.tune_btn.click()
    dlg.accept()


in_dialog(AprsDialog, my_aprs)
mp.aprs_btn.click()
assert seen["fits"] and seen["symbols"][0] == "HOUSE" and "middle of your grid square" in seen["note"], seen
until(lambda: ctx.rig.state.freq == 144_390_000 and ctx.rig.state.mode == Mode.FM, 3, "tuned to the APRS frequency")
ctx.rig.set_freq(144_800_000)                            # FM, but not the frequency
until(lambda: ctx.rig.state.freq == 144_800_000, 3, "off frequency")
mp.send_btn.click()
assert told("not on the APRS frequency 144.390", "error") and not sent
ctx.rig.set_freq(144_390_000)
until(lambda: ctx.rig.state.freq == 144_390_000, 3, "back")

# ---- SEND POSITION: the packet that goes out says who and where -----------------------------------------------------------
mp.send_btn.click()
frame, rep = last_packet()
print("sent:", frame, flush=True)
assert frame.source == "N0ABC" and frame.dest == ax25.TOCALL and frame.path == ["WIDE1-1", "WIDE2-1"]
assert rep.kind == "position" and rep.symbol == "/-" and rep.text == "Hertzmes" and rep.messaging
assert abs(rep.lat - 37.5) < 0.01 and abs(rep.lon + 85.0) < 0.01          # the middle of EM77
assert told("Position sent as N0ABC") and told("middle of your grid square")

# ---- MY APRS: a car, its own words, and a spot tapped on the map ------------------------------------------------------------
def as_car(dlg):
    dlg.ssid.select_data("-9")
    dlg.symbol.select_data("/>")
    dlg.comment.setText("Field day truck")
    dlg.every.select_data(2)
    dlg.spot_btn.click()                                 # closes the window: the next tap on the map is the spot


in_dialog(AprsDialog, as_car)
mp.aprs_btn.click()
assert told("Now tap the map where you are")
mp.map.view(37.1290, -84.0830, 12)
pump(0.3)
tap(mp.map, mp.map.width() / 2, mp.map.height() / 2)
spot = ctx.settings.get("aprs_spot")
assert spot and abs(spot[0] - 37.129) < 0.002 and abs(spot[1] + 84.083) < 0.002, spot
assert abs(mp.map.home[0] - spot[0]) < 1e-6 and ctx.aprs_call() == "N0ABC-9"
tap(mp.map, 40, 40)                                      # an ordinary tap again: it sets nothing
assert ctx.settings.get("aprs_spot") == spot
mp.send_btn.click()
frame, rep = last_packet()
assert frame.source == "N0ABC-9" and rep.symbol == "/>" and rep.text == "Field day truck"
assert abs(rep.lat - spot[0]) < 0.0002 and abs(rep.lon - spot[1]) < 0.0002
assert told("from the spot you tapped on the map")

# ---- BEACON: at once, then by the clock (two minutes was chosen; shortened here), and off when the page is left ---------------
n = len(sent)
mp.beacon_btn.click()
assert mp.beacon_btn.isChecked() and told("BEACON is on") and told("every 2 minutes")
assert mp.sb.plain_s == 120.0
until(lambda: len(sent) == n + 1, 5, "the first beacon went out at once")
last_packet()
mp.sb.plain_s = 3.0
until(lambda: len(sent) == n + 2, 8, "and again when it was due")
last_packet()
# with a GPS receiver the position is its own, and speed and course pace the beacon
ctx.time.gps_fix, ctx.time.gps_speed, ctx.time.gps_course = (37.2000, -84.1000), 100.0, 90.0
mp.sb.fast_rate_s, mp.sb.plain_s = 2.0, 9999.0
until(lambda: len(sent) >= n + 3, 8, "a beacon at the rate for that speed")
frame, rep = last_packet()
assert abs(rep.lat - 37.2) < 0.0002 and abs(rep.lon + 84.1) < 0.0002 and mp.my_place()[2] == "the GPS receiver"
ctx.time.gps_fix = ctx.time.gps_speed = ctx.time.gps_course = None
mp.beacon_btn.click()
assert not mp.beacon_btn.isChecked()
n = len(sent)
pump(3.5)
assert len(sent) == n                                    # off is off

# ---- a station heard: drawn as what its symbol says, and a message to it -------------------------------------------------
heard("W4ABC-9>APRS,WIDE1-1:!3708.50N/08406.00W>on the way")
heard("K4DIG>APRS:!3710.00N/08402.00W#digipeater")
until(lambda: any(t.key == "aprs:W4ABC-9" for t in mp.map.tracks), 3, "the station is on the map")
row = mp._rows.index("aprs:W4ABC-9")
mp.list.setCurrentRow(row)
assert "Symbol: Car." in mp.info.text() and mp._chosen_call() == "W4ABC-9", mp.info.text()
pump(0.3)
win.grab().save(os.path.join(out, "map_aprs.png"))


def write_it(dlg):
    assert dlg.new_btn.text() == "MESSAGE TO W4ABC-9"
    in_dialog(FormDialog, lambda f: (seen.__setitem__("to", f.edits["to"].text()),
                                     f.edits["text"].setText("Meet at the gate at 3"), f.accept()), 200)
    dlg.new_btn.click()
    seen["rows"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    dlg.accept()


in_dialog(AprsMessages, write_it)
mp.msg_btn.click()
frame, rep = last_packet()
print("sent:", frame, "|", seen["rows"], flush=True)
assert seen["to"] == "W4ABC-9" and rep.kind == "message" and rep.addressee == "W4ABC-9"
assert rep.text == "Meet at the gate at 3" and rep.msgid == "1"
assert len(seen["rows"]) == 1 and "TO W4ABC-9: Meet at the gate at 3  (not acknowledged yet)" in seen["rows"][0]
heard("W4ABC-9>APRS::N0ABC-9  :ack1")                    # they have it
assert ctx.aprs_mail[-1]["acked"] and told("W4ABC-9 has your message 1")
# one comes back: a banner, the sound chosen for messages (none: the beep), and the count on the button
beeps.clear()
heard("W4ABC-9>APRS::N0ABC-9  :On my way{7")
assert told("APRS message from W4ABC-9: On my way") and len(beeps) == 1 and mp.msg_btn.text() == "MESSAGES (1)"
heard("W4ABC-9>APRS::N0ABC-9  :On my way{7")             # sent again until acknowledged: not a second message
assert len([x for x in ctx.aprs_mail if x["dir"] == "in"]) == 1 and len(beeps) == 1
heard("W4ABC-9>APRS::K9ZZZ    :not for us{8")
assert len(ctx.aprs_mail) == 2
# AUTO ACK in MY APRS: off until asked for; on, a numbered message is answered by radio, also one that came
# by the internet feed, and a copy moments later gets no second answer
n = len(sent)
time.sleep(0.1)
pump(1.8)
assert len(sent) == n and not ctx.settings.get("aprs_ack"), "nothing was acknowledged while it was off"


def ack_on(dlg):
    seen["ack"] = (dlg.ack.text(), dlg.ack.height(), dlg.height() <= win.height())
    dlg.ack.click()
    seen["ack_on"] = dlg.ack.text()
    dlg.accept()


in_dialog(AprsDialog, ack_on)
mp.aprs_btn.click()
assert seen["ack"] == ("AUTO ACK: OFF", seen["ack"][1], True) and seen["ack"][1] >= 44, seen["ack"]
assert seen["ack_on"] == "AUTO ACK: ON" and ctx.settings.get("aprs_ack") is True
ctx.aprs_heard(ax25.parse_aprs(ax25.parse_tnc2("W4ABC-9>APRS::N0ABC-9  :Are you there{9")), via="internet")
ctx.aprs_heard(ax25.parse_aprs(ax25.parse_tnc2("W4ABC-9>APRS::N0ABC-9  :Are you there{9")))
until(lambda: len(sent) == n + 1, 5, "the acknowledgement goes out")
frame, rep = last_packet()
assert rep.kind == "ack" and rep.addressee == "W4ABC-9" and rep.msgid == "9", rep
pump(1.8)
assert len(sent) == n + 1, "one answer for the two copies"
ctx.settings.set("aprs_ack", False)

# ---- TEXT A PHONE: the number is put right, the room is counted, and the answer is shown as a text -------------------------
from hertzmes.ui.aprs_ui import TextDialog


def write_text(t):
    seen["text_fits"] = t.width() <= win.width() and t.height() <= win.height()
    for b in (t.send_btn, t.missed_btn):
        assert b.height() >= 44
    t.to.setText("555-0123")
    seen["short"] = t.goes.text()
    t.to.setText("+1 (606) 555-0123")
    t.name.setText("Dana")
    t.text.setText("x" * 60)
    seen["long"] = (t.cap.text(), t.goes.text())
    t.text.setText("I\u2019m late \u2014 back at 5")
    seen["goes"] = (t.cap.text(), t.goes.text())
    t.grab().save(os.path.join(out, "text_a_phone.png"))
    t.send_btn.click()


def text_it(dlg):
    in_dialog(TextDialog, write_text, 200)
    dlg.text_btn.click()
    seen["rows"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    dlg.accept()


in_dialog(AprsMessages, text_it)
mp.msg_btn.click()
frame, rep = last_packet()
print("sent:", frame, flush=True)
assert seen["text_fits"] and "That is 7 digits" in seen["short"], seen
assert seen["long"] == ("THE TEXT (60 OF 55 LETTERS)", "Too long by 5. Shorten it, or send it as two texts."), seen["long"]
assert seen["goes"] == ("THE TEXT (20 OF 55 LETTERS)", "Goes out as:  @6065550123 I'm late - back at 5"), seen["goes"]
assert rep.kind == "message" and rep.addressee == "SMS" and rep.text == "@6065550123 I'm late - back at 5" and rep.msgid
assert "TEXT TO Dana (606-555-0123): I'm late - back at 5  (not at the gateway yet)" in seen["rows"][0], seen["rows"]
# not acknowledged: it goes out again by itself, waits while a packet is heard, and stops at the acknowledgement
n = len(sent)
job = mp._out[-1]
assert job["to"] == "SMS" and job["tries"] == 1 and len(mp._out) == 1, mp._out
mp.carrier._until = time.monotonic() + 2.5                # somebody is sending
job["next"] = 0.0
pump(1.8)
assert len(sent) == n, "it waited for the channel"
until(lambda: len(sent) == n + 1, 5, "the text goes out a second time")
frame2, rep2 = last_packet()
assert rep2.text == rep.text and rep2.msgid == rep.msgid and job["tries"] == 2
assert "sent 2 times" in AprsMessages._waiting(ctx.aprs_mail[-1], "not at the gateway yet")
heard(f"SMS>APRS::N0ABC-9  :ack{rep.msgid}")
job["next"] = 0.0
pump(1.6)
assert len(sent) == n + 1 and not mp._out and ctx.aprs_mail[-1]["acked"], "acknowledged: nothing more goes out"
heard("SMS>APRS::N0ABC-9  :@6065550123 Ok see you then{41")
assert told("Text from the telephone Dana (606-555-0123): Ok see you then")


def answer_it(dlg):
    seen["rows"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    dlg.list.setCurrentRow(0)
    in_dialog(TextDialog, lambda t: (seen.__setitem__("reply", (t.to.text(), t.name.text())), t.missed_btn.click()), 200)
    dlg.reply_btn.click()
    dlg.accept()


in_dialog(AprsMessages, answer_it)
mp.msg_btn.click()
frame, rep = last_packet()
assert "TEXT FROM Dana (606-555-0123): Ok see you then" in seen["rows"][0], seen["rows"]
assert seen["reply"] == ("6065550123", "Dana") and rep.addressee == "SMS" and rep.text == "APRSM", (seen["reply"], rep)
# never answered: after the last try it is given up, and says so
job = mp._out[-1]
job["tries"], job["next"] = len(mp.AGAIN_S) + 1, 0.0
until(lambda: not mp._out, 3, "given up")
assert told("No answer from SMS to message", "error") and ctx.aprs_mail[-1].get("gave_up")

# ---- an object for an event: put on the map with a tap, sent, and taken off again -------------------------------------------
in_dialog(AprsDialog, lambda dlg: dlg.object_btn.click())
mp.aprs_btn.click()
assert told("Now tap the map where the object goes")
in_dialog(FormDialog, lambda f: (f.edits["name"].setText("CHECKPT 1"), f.edits["text"].setText("water and first aid"),
                                 f.accept()))
tap(mp.map, mp.map.width() * 0.3, mp.map.height() * 0.3)
frame, rep = last_packet()
print("sent:", frame, flush=True)
assert rep.kind == "object" and rep.name == "CHECKPT 1" and rep.alive and rep.text == "water and first aid"
until(lambda: any(t.key == "aprs:CHECKPT 1" for t in mp.map.tracks), 3, "the object is on this map at once")
mp.list.setCurrentRow(mp._rows.index("aprs:CHECKPT 1"))
assert mp.msg_btn.text() == "REMOVE OBJECT"
mp.msg_btn.click()
frame, rep = last_packet()
assert rep.kind == "object" and rep.name == "CHECKPT 1" and not rep.alive
until(lambda: not any(t.key == "aprs:CHECKPT 1" for t in mp.map.tracks), 3, "and off it")
assert mp.msg_btn.text().startswith("MESSAGES") and not mp._objects

# ---- the internet feed: off until switched on, receive only --------------------------------------------------------------
assert ctx.aprs_feed is None and server.connections == 0      # nothing has gone near a server so far
asked = []
aprs_ui.confirm = lambda parent, text, *a, **k: (asked.append(text), True)[1]
in_dialog(AprsDialog, lambda dlg: (dlg.feed.click(), dlg.accept()))
mp.aprs_btn.click()
assert asked and "with your callsign" in asked[0] and "only receives" in asked[0]
until(lambda: server.online and ctx.aprs_feed is not None and ctx.aprs_feed.connected, 8, "the feed logged in")
print("login:", server.logins[-1], flush=True)
assert server.logins[-1].startswith("user N0ABC pass -1 vers Hertzmes ") and " filter r/37.5/-85.0/150" in server.logins[-1]
server.send("KY4NET>APRS,TCPIP*,qAC,T2TEST:!3712.00N/08410.00W_weather station")
until(lambda: any(t.key == "aprs:KY4NET" for t in mp.map.tracks), 5, "a station from the internet is on the map")
assert "Internet feed: connected to T2TEST" in mp.counts.text(), mp.counts.text()
assert server.others() == []                             # nothing but the login was ever sent to it
in_dialog(AprsDialog, lambda dlg: (dlg.feed.click(), dlg.accept()))
mp.aprs_btn.click()
until(lambda: not server.online, 5, "the feed is off again")
assert ctx.aprs_feed is None and not ctx.settings.get("aprsis") and len(asked) == 1

# ---- leaving the page: the beacon stops and the radio's sound is let go ------------------------------------------------------
mp.beacon_btn.click()
until(lambda: mp.beacon_btn.isChecked(), 2, "beacon on")
last_packet()
win.show_page("LOG")
pump(0.6)
assert not mp.beacon_btn.isChecked() and told("runs only while the MAP page is showing")
assert not ctx.audio.running and not ctx._audio_holders

server.close()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
