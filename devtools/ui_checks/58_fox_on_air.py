"""COLLABORATE over the air, and the fox hunt spoken aloud, in the real UI. A bearing of one's own;
SEND MINE (the simulated radio goes to the talk frequency, keys, and comes back: the sound that went
to it is decoded again here and the report read back); other hunters' reports handed in as a decoder
or the internet feed would hand them, appearing as pins and cones and in the COLLABORATE list; a newer
one from the same spot replacing the older; the switch off ignoring one; SEND EACH BEARING I TAKE;
signed and encrypted reports; and SPEAK with a stand-in voice that collects the sentences. Simulated
radio, no sound device, nothing transmitted, nothing said out loud."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_foxair_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import alertsound, ax25, foxhunt, foxtone, secure, speak, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.ui import pages_fox
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_fox import CollabDialog, HandHeldDialog
from hertzmes.ui.widgets import FormDialog

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
played = []                                         # what would have gone to the computer's speaker
alertsound.player = lambda samples, rate, speaker: played.append((len(samples), rate))
alertsound.stopper = lambda: None
QApplication.beep = staticmethod(lambda: None)


class Silent:                                       # the hand-held tone's speaker
    def stop(self): pass
    def close(self): pass


foxtone.opener = lambda speaker, fill: Silent()


class Voice:
    """In place of Windows' voice: keeps each sentence, and makes a twentieth of a second of sound."""
    said = []

    def render(self, text):
        self.said.append(text)
        return np.full(400, 0.1, dtype=np.float32), 8000


speak.backend = Voice()

FOX = (37.1500, -84.0600)                            # the hidden transmitter, near London, Kentucky
ME = (37.1290, -84.0830)
ME2 = (37.1700, -84.0900)
XYZ = (37.1000, -84.0300)
BOB = (37.1700, -84.0000)
FOX_HZ, TALK_HZ = 146_565_000, 146_520_000

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("aprs_ssid", "-9")
ctx.set("grid", "EM77")
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))

sent = []                                            # (sound, where the radio was) of every packet that went to the radio
digi = win.digi_page
really = digi.transmit


def transmit(samples, *a, **k):
    ok = really(samples, *a, **k)
    if ok:
        sent.append((np.array(samples, dtype=np.float32), int(ctx.rig.state.freq), ctx.rig.state.mode))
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
    assert w.height() >= least and w.width() >= least, f"{what} is {w.width()}x{w.height()} px"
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


def collab(body):
    in_dialog(CollabDialog, body)
    fp.collab_btn.click()


def last_packet(n):
    """Packet number n that went to the radio, decoded from its sound, once it is out and done with."""
    until(lambda: len(sent) >= n and fp._sending is None and not ctx.audio.tx_active and not digi.tx_pending
          and not ctx.rig.state.ptt, 25, lambda: f"packet {n} went out and the radio is receiving again ({len(sent)} sent)")
    assert len(sent) == n, len(sent)
    frames = ax25.Demodulator().feed(np.concatenate([sent[-1][0], np.zeros(2400, dtype=np.float32)]))
    assert len(frames) == 1, len(frames)
    return frames[0], ax25.parse_aprs(frames[0])


def packet(line):
    """A packet as a decoder hands it on."""
    return ax25.parse_aprs(ax25.parse_tnc2(line))


def quiet():
    until(fp.speaker.idle, 5, "the voice has finished")


win.show_page("FOX")
fp = win.stack.currentWidget()
pump(0.4)
fp.map.view(37.140, -84.040, 11)
pump(0.3)

# ---- the page: SPEAK and COLLABORATE fit beside the map buttons, and the window has not grown ----------------------------
for w, what in ((fp.speak_btn, "SPEAK"), (fp.collab_btn, "COLLABORATE"), (fp.sweep_btn, "SWEEP"), (fp.new_btn, "NEW HUNT")):
    inside(w, what)
assert not fp.speak_btn.isChecked() and not fp.auto_send and fp.collab_btn.text() == "COLLABORATE"
assert fp.map.height() >= 300 and (win.width(), win.height()) == (853, 533)
win.grab().save(os.path.join(out, "fox_air_page.png"))

# ---- with no radio nothing is sent, and it says why ---------------------------------------------------------------------------
assert not fp.send_mine() and told("Connect a radio that can transmit", "error") and not sent

# ---- the simulated radio on the fox, and a bearing of one's own ---------------------------------------------------------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
win.show_page("FOX")
fp.tune(FOX_HZ)
until(lambda: ctx.rig.state.freq == FOX_HZ and ctx.rig.state.mode == Mode.FM, 5, "on the fox")
until(lambda: ctx.audio.running and "fox" in ctx._audio_holders, 6, "the radio's sound runs for this page")
assert fp.fox_hz() == FOX_HZ
assert not fp.send_mine() and told("You have no bearing of your own yet", "error") and not sent
true_me = foxhunt.distance_bearing(*ME, *FOX)[1]
fp.spot = ME
in_dialog(FormDialog, lambda f: (f.edits["bearing"].setText(f"{true_me:.1f}"), f.accept()))
fp.hand_btn.click()
assert len(fp.hunt.mine()) == 1 and not sent             # SEND EACH BEARING is off: nothing went out by itself
seen = {}


# ---- COLLABORATE: the talk frequency typed in, and SEND MINE ---------------------------------------------------------------------
def first(dlg):
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    for w in (dlg.send_btn, dlg.go_btn, dlg.take_btn, dlg.auto_btn, dlg.add_btn, dlg.talk):
        assert w.isVisible() and w.height() >= 44 and w.width() >= 44, (w.width(), w.height())
    assert dlg.take_btn.isChecked() and not dlg.auto_btn.isChecked() and dlg.talk.text() == ""
    assert dlg.go_btn.text() == "GO TO THE TALK FREQUENCY" and "YOURS TO PASS ON" in dlg.mine.text()
    dlg.go_btn.click()                                   # no talk frequency yet
    assert told("No talk frequency is set", "error")
    dlg.talk.setText("nonsense")
    dlg._talk_typed()
    assert told("The frequency the hunters talk on", "error") and dlg.talk.text() == ""
    dlg.talk.setText("146.52")
    dlg._talk_typed()
    assert ctx.settings.get("fox_talk_hz") == TALK_HZ and dlg.talk.text() == "146.5200"
    dlg.grab().save(os.path.join(out, "fox_air_collab_empty.png"))
    dlg.send_btn.click()
    dlg.accept()


collab(first)
assert seen["fits"]
frame, rep = last_packet(1)
print("sent:", frame, flush=True)
assert sent[0][1] == TALK_HZ and sent[0][2] == Mode.FM   # it went out on the talk frequency
assert frame.source == "N0ABC-9" and frame.dest == ax25.TOCALL and frame.path == []      # nothing repeats it
assert rep.kind == "message" and rep.addressee == foxhunt.REPORT_GROUP and not rep.msgid
assert len(rep.text) <= foxhunt.REPORT_MAX
got = foxhunt.parse_report(rep.text)
mine = fp.hunt.mine()[-1]
assert got == foxhunt.Report(round(ME[0], 5), round(ME[1], 5), round(true_me, 1), 10.0, FOX_HZ), got
assert abs(got.bearing - mine.bearing) < 0.06
until(lambda: ctx.rig.state.freq == FOX_HZ and ctx.rig.state.mode == Mode.FM, 5, "the radio came back to the fox")
assert told("was sent as N0ABC-9, and the radio is back on the fox")
assert fp.report_heard("N0ABC-9", rep.text) == "own" and len(fp.hunt.bearings) == 1      # one's own, heard back

# ---- reports from the other hunters: pins and cones by themselves -----------------------------------------------------------------
true_xyz = foxhunt.distance_bearing(*XYZ, *FOX)[1]
line = foxhunt.report_line(foxhunt.Bearing(*XYZ, true_xyz), FOX_HZ)
assert fp.report_heard("W4XYZ-7", line) == "new"
b = fp.hunt.bearings[1]
assert (b.who, b.heard) == ("W4XYZ-7", "radio") and abs(b.bearing - true_xyz) < 0.06 and abs(b.lat - XYZ[0]) < 1e-6
assert told("W4XYZ-7 reports the fox toward") and fp.collab_btn.text() == "COLLABORATE: 1"
assert fp.list.count() == 2 and "W4XYZ-7" in fp.list.item(1).text()
fp.map.view(37.140, -84.040, 11)
pump(0.3)
assert fp.map.agree == 2 and fp.map.clear is not None and fp.map.clear.contains(fp.map.xy(*FOX))
assert "THE BEARINGS CROSS AT" in fp.answer.text()
assert fp.report_heard("W4XYZ-7", line) == "repeat" and len(fp.hunt.bearings) == 2
# a newer bearing from the same spot takes the older one's place; junk and another fox's reports are left out
newer = foxhunt.report_line(foxhunt.Bearing(*XYZ, (true_xyz + 3) % 360), FOX_HZ)
assert fp.report_heard("W4XYZ-7", newer) == "replaced" and len(fp.hunt.bearings) == 2
assert abs(fp.hunt.bearings[1].bearing - (true_xyz + 3) % 360) < 0.06 and told("a newer bearing from the same spot")
assert fp.report_heard("W4XYZ-7", line) == "replaced"    # and corrected back
assert fp.report_heard("K4JNK", "FOX1 meet at the gate") == "junk"
assert fp.report_heard("K4OTH", foxhunt.report_line(foxhunt.Bearing(*BOB, 200.0), 147_555_000)) == "other fox"
assert len(fp.hunt.bearings) == 2
# as the decoders hand a packet on, from whatever page is decoding; and as the internet feed does
true_bob = foxhunt.distance_bearing(*BOB, *FOX)[1]
bob_line = foxhunt.report_line(foxhunt.Bearing(*BOB, true_bob, width=6.0), FOX_HZ)
ctx.positionHeard.emit("aprs-msg", packet(f"K4BOB>APZHMZ::FOXHUNT  :{bob_line}"))
until(lambda: len(fp.hunt.bearings) == 3, 3, "the packet became a pin")
assert fp.hunt.bearings[2].who == "K4BOB" and fp.hunt.bearings[2].width == 6.0 and fp.hunt.bearings[2].heard == "radio"
ctx.positionHeard.emit("aprs-msg", packet(f"K4BOB>APZHMZ::K9ZZZ    :{bob_line}"))        # not to the hunt: not a report
ctx.aprsNet.emit(packet("KY4NET>APZHMZ,TCPIP*,qAC,T2TEST::FOXHUNT  :"
                        + foxhunt.report_line(foxhunt.Bearing(37.20, -84.05, 185.0))), "")
until(lambda: len(fp.hunt.bearings) == 4, 3, "the internet feed's report became a pin")
assert fp.hunt.bearings[3].heard == "internet" and told("by the internet feed") and len(ctx.aprs_mail) == 0
fix, _ = fp.hunt.fix()
assert fix is not None and fix.used == 4
fp.map.view(37.140, -84.040, 11)
pump(0.4)
assert len({fp.map.colour_of(i) for i in range(4)}) == 4
win.grab().save(os.path.join(out, "fox_air_pins.png"))
assert (win.width(), win.height()) == (853, 533)


# ---- the list says which were heard; the switch off takes nothing in; listening on the talk frequency ------------------------------
def second(dlg):
    rows = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    seen["rows"] = rows
    assert dlg.talk.text() == "146.5200"
    dlg.take_btn.click()
    assert ctx.settings.get("fox_take_reports") is False
    assert fp.report_heard("K4NEW", foxhunt.report_line(foxhunt.Bearing(37.2, -84.2, 90.0))) == "off"
    dlg.take_btn.click()
    assert ctx.settings.get("fox_take_reports") is True
    # one that arrives while the window is open shows in it
    assert fp.report_heard("K4NEW", foxhunt.report_line(foxhunt.Bearing(37.2, -84.2, 90.0))) == "new"
    until(lambda: dlg.list.count() == 4, 3, "the window follows what comes in")
    dlg.list.setCurrentRow(3)
    dlg.del_btn.click()                                  # and it can be thrown out like a typed one
    assert dlg.list.count() == 3
    dlg.go_btn.click()
    until(lambda: ctx.rig.state.freq == TALK_HZ, 5, "listening on the talk frequency")
    assert dlg.go_btn.text() == "BACK TO THE FOX" and fp.freq_btn.text() == "1  ON THE TALK FREQUENCY"
    assert fp.fox_hz() == FOX_HZ                         # the fox's frequency is not forgotten meanwhile
    dlg.grab().save(os.path.join(out, "fox_air_collab.png"))
    dlg.go_btn.click()
    until(lambda: ctx.rig.state.freq == FOX_HZ, 5, "back on the fox")
    assert dlg.go_btn.text() == "GO TO THE TALK FREQUENCY" and told("Back on the fox")
    dlg.auto_btn.click()                                 # SEND EACH BEARING I TAKE
    assert fp.auto_send and told("is now TRANSMITTED as soon as it is kept")
    dlg.accept()


collab(second)
print("\n".join(seen["rows"]), flush=True)
assert len(seen["rows"]) == 3 and "W4XYZ-7" in seen["rows"][0] and seen["rows"][0].endswith("ON AIR")
assert "±3°" in seen["rows"][1] and seen["rows"][2].endswith("INTERNET")
assert len(fp.hunt.bearings) == 4 and len(sent) == 1

# ---- SEND EACH BEARING I TAKE: the next one goes out by itself ----------------------------------------------------------------------
true_me2 = foxhunt.distance_bearing(*ME2, *FOX)[1]
fp.spot = ME2
in_dialog(FormDialog, lambda f: (f.edits["bearing"].setText(f"{true_me2:.1f}"), f.accept()))
fp.hand_btn.click()
frame, rep = last_packet(2)
got = foxhunt.parse_report(rep.text)
assert sent[1][1] == TALK_HZ and abs(got.lat - ME2[0]) < 1e-5 and abs(got.bearing - round(true_me2, 1)) < 0.06
until(lambda: ctx.rig.state.freq == FOX_HZ, 5, "back on the fox again")
collab(lambda dlg: (dlg.auto_btn.click(), dlg.accept()))
assert not fp.auto_send and ctx.settings.get("fox_auto_send") is False

# ---- SPEAK: a report taken in, the distance to the fox, the hand-held levels ---------------------------------------------------------
fp.speak_btn.click()
assert ctx.settings.get("fox_speak") is True and told("SPEAK is on")
quiet()
assert Voice.said == ["Speaking is on."] and len(played) == 1 and played[0] == (400, 8000)
for i in (4, 3, 2, 1):                                   # all but one's own first bearing away: no crossing any more
    fp.hunt.remove(i)
fp._refresh()
quiet()
here = fp.here()[0]
fix = fp.hunt.fix()[0]
print("said:", Voice.said, flush=True)
assert fix is None and Voice.said == ["Speaking is on."]         # a crossing that has gone is not announced
n = len(Voice.said)
assert fp.report_heard("W4XYZ-7", line) == "new"
quiet()
fix = fp.hunt.fix()[0]
metres, toward = foxhunt.distance_bearing(*here, fix.lat, fix.lon)
assert len(Voice.said) == n + 1, Voice.said               # who reported, and where that puts the fox, in one go
assert Voice.said[-1] == (f"W 4 X Y Z dash 7 reports {speak.bearing_words(true_xyz)}. The fox is "
                          f"{speak.distance_words(metres)} away, toward {speak.bearing_words(toward)}."), Voice.said
fp._refresh()
quiet()
assert len(Voice.said) == n + 1                          # nothing has changed: nothing more is said
held = {}


def swing(dlg):
    held["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height()
    level = {"db": 12.0}
    fp._level = lambda: level["db"]
    dlg._again()
    dlg.talk.gap = 0.0                                   # (in use: not more often than every three seconds)
    k = len(Voice.said)
    for db in (12.0, 13.0, 25.0, 26.0, 40.0, 20.0):
        level["db"] = db
        dlg.tick()
        quiet()
    held["said"] = Voice.said[k:]
    dlg.reject()


real_level = fp._level
in_dialog(HandHeldDialog, swing)
fp.held_btn.click()
fp._level = real_level
print("hand-held:", held["said"], flush=True)
assert held["fits"] and held["said"] == ["Signal 12", "25, strongest", "40, strongest", "20"], held["said"]
fp.speak_btn.click()                                     # off: silence
k = len(Voice.said)
assert fp.report_heard("K4BOB", bob_line) == "new"
pump(0.4)
assert len(Voice.said) == k and ctx.settings.get("fox_speak") is False

# ---- protection armed on the SECURE page: a signed report still fits; an encrypted one does not, and is not sent in clear ---------
ctx.settings.set("secure_enabled", True)
ctx.keystore.create("test-passphrase")
ctx.keystore.add("ALPHA NET", secure.derive_key("shared secret 123", "ALPHA NET"))
ctx.set_protection("sign", "ALPHA NET")
assert fp.send_mine()
frame, rep = last_packet(3)
print("signed:", rep.text, flush=True)
assert " FDA" in rep.text and len(rep.text) <= foxhunt.REPORT_MAX
assert fp.report_heard("K4SGN", rep.text) == "new" and abs(fp.hunt.bearings[-1].lat - ME[0]) < 1e-5      # opened, then read
assert fp.report_heard("K4BAD", rep.text[:-3] + "AAA") == "unread"                                       # tampered with
until(lambda: ctx.rig.state.freq == FOX_HZ, 5, "back on the fox")
ctx.set_protection("encrypt", "ALPHA NET")
assert not fp.send_mine() and told("NOTHING WAS SENT", "error")
pump(1.0)
assert len(sent) == 3 and fp._sending is None and ctx.rig.state.freq == FOX_HZ
ctx.set_protection("clear")

# ---- a receiver cannot send; leaving the page lets the sound go; a new hunt forgets it all --------------------------------------------
win.show_page("LOG")
pump(0.6)
assert "fox" not in ctx._audio_holders and not ctx.audio.running
win.show_page("FOX")
until(lambda: ctx.audio.running, 6, "and it runs again on coming back")
pages_fox.confirm = lambda *a, **k: True
fp.new_btn.click()
pump(0.3)
assert not fp.hunt.bearings and fp.collab_btn.text() == "COLLABORATE" and fp._fox_hz == 0
assert (win.width(), win.height()) == (853, 533)

fp.speaker.close()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
