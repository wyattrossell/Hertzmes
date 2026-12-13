"""MORE > ALE (automatic link establishment) with the simulated radio and a second station.

N0ABC is the real window. W1AW is the program's own ALE rules (`ale.Station`) in this script: what it
sends is made into sound and played into the simulated radio's receive sound (the simulator's "band"),
a little off tune, so the page hears it as it would a real station; what the page sends is taken where
it goes into the sound engine, demodulated again, and given to W1AW. So every word both ways goes
through the modulator and the demodulator in real time.

Looked at: the channel list (HFLINK's), ADD / CHANGE / DELETE, the refusals with no radio, a sounding
sent, a station heard, SCAN stepping the radio and stopping for a call, ANSWER CALLS off (nothing is
sent) and on (answered, linked), texts both ways, the refusals (characters ALE cannot carry, lower
sideband, off the list), END LINK, a call of our own on the channel the station was heard best on, a
radio tuned by hand (listen only), leaving the page, every state at 853 x 533. About two minutes; run
it by itself.

Only the ALE page of the new MORE pages is loaded: the others are being written at the same time and
this check is about this one."""
import tempfile
import os, sys, threading, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_ale_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

import numpy as np

from hertzmes import ale, winsound
from hertzmes.rig import Mode, cm108

cm108.backend = cm108._Nowhere()                    # an interface left plugged in is never seen or keyed
winsound.backend = winsound._Nowhere()

from hertzmes.ui import main_window
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

main_window.EXTRA_PAGES = tuple(e for e in main_window.EXTRA_PAGES if e[0] == "ALE")

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t[:150], flush=True)))
alerts = []
ctx.play_alert = lambda kind: alerts.append(kind)   # no beep from this computer
ctx.settings.set("prop_auto", False)
ctx.settings.set("ale_dwell_ms", 400)               # a quick scan, so that the check is not long
ctx.settings.set("ale_answer", True)                # left on by an earlier run: it must not survive a start
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))


# ---- the other station, W1AW ---------------------------------------------------------------------------------------
class Band:
    """What the simulated radio hears besides its own noise: W1AW's transmissions."""

    def __init__(self):
        self.buf = np.zeros(0, np.float32)
        self.lock = threading.Lock()

    def play(self, samples):
        with self.lock:
            self.buf = np.concatenate([self.buf, np.asarray(samples, np.float32)])

    def render(self, n):                            # the sound engine's thread
        with self.lock:
            chunk, self.buf = self.buf[:n], self.buf[n:]
        block = np.zeros(n, np.float32)
        block[:len(chunk)] = chunk
        return block

    @property
    def playing(self):
        return len(self.buf) > 0


def off_tune(x, hz):
    spec = np.fft.fft(x)
    spec[len(x) // 2:] = 0
    return (2 * np.fft.ifft(spec) * np.exp(2j * np.pi * hz * np.arange(len(x)) / ale.FS)).real.astype(np.float32)


band = Band()
w1aw_events = []
w1aw_sent = []                                      # (what, the words)
w1aw_on_air = [False]


def w1aw_send(words, what):
    w1aw_sent.append((what, [str(w) for w in words]))
    sound = off_tune(ale.modulate(words, 0.05), 35.0)           # 35 Hz high, about 20 dB over the simulator's noise
    band.play(np.concatenate([np.zeros(1800, np.float32), sound]))
    w1aw_on_air[0] = True
    return True


w1aw = ale.Station("W1AW", w1aw_send, on_event=lambda kind, info: w1aw_events.append((kind, info)), answer=True)
w1aw.scan = (3, 0.4)

sent = []                                           # the sound of each of the page's transmissions
relayed = [0]
real_transmit = ctx.audio.transmit
ctx.audio.transmit = lambda samples: (sent.append(np.array(samples, dtype=np.float32)), real_transmit(samples))[1]
keyed = []                                          # (frequency, mode) the radio was on each time it was keyed
real_ptt = ctx.rig.set_ptt
ctx.rig.set_ptt = lambda on: (keyed.append((int(ctx.rig.state.freq), ctx.rig.state.mode)) if on else None,
                              real_ptt(on))[1]


def step():
    """One turn of the world: the window, W1AW's clock, and the sound between the two."""
    app.processEvents()
    if ctx.audio.running and ctx.audio.scene is not band:
        ctx.audio.scene = band
    if w1aw_on_air[0] and not band.playing:
        w1aw_on_air[0] = False
        w1aw.transmitted()
    if len(sent) > relayed[0] and not ctx.audio.tx_active:      # the page's transmission is out: W1AW hears it
        sound = sent[relayed[0]]
        relayed[0] += 1
        for h in ale.demodulate(sound):
            if h.word is None:
                w1aw.frame_end()
            else:
                w1aw.heard(h.word, h.errors, h.votes, h.snr)
    w1aw.tick()


def pump(sec=0.2):
    end = time.time() + sec
    while time.time() < end:
        step()
        time.sleep(0.01)


def until(cond, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        step()
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out: " + what)


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def in_dialog(action, values=None, accept=True):
    """Press something that opens a window; fill it in and close it from a timer."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
        assert dlg.width() <= 853 and dlg.height() <= 533, dlg.size()
        for key, text in (values or {}).items():
            dlg.edits[key].setText(text)
        dlg.accept() if accept else dlg.reject()
    QTimer.singleShot(300, run)
    action()


def fits(what):
    assert win.size().toTuple() == (853, 533), (what, win.size())
    for w in page.findChildren(QPushButton) + page.findChildren(QLineEdit) + page.findChildren(QComboBox):
        if not w.isVisible():
            continue
        p = w.mapTo(win, QPoint(0, 0))
        name = w.text() if hasattr(w, "text") else type(w).__name__
        assert w.height() >= 44 and w.width() >= 44, (what, name, w.size())
        assert p.x() >= m and p.x() + w.width() <= win.width() - m and p.y() + w.height() <= win.height() - m, \
            (what, name, p, w.size())
    for b in page.findChildren(QPushButton):
        if b.isVisible():
            assert b.fontMetrics().horizontalAdvance(b.text()) <= b.width() - 8, (what, "cut off", b.text())
    win.grab().save(os.path.join(out, f"ale_{what}.png"))


def rows():
    return [page.list.item(i).text() for i in range(page.list.count())]


def view(which):
    page.view.select_data(which)
    page.view.activated.emit(page.view.currentIndex())


def tap(row):
    page.list.setCurrentRow(row)
    page.list.itemClicked.emit(page.list.item(row))


def last(events, kind):
    return next(info for k, info in reversed(events) if k == kind)


def page_transmits(what, seconds=60, n=None):
    """Wait for the page's next transmission (the one after the first `n`) to go out and end; its
    words, as demodulated again."""
    n = len(sent) if n is None else n
    until(lambda: len(sent) == n + 1 and ctx.audio.tx_active and ctx.rig.state.ptt, seconds, what + ": transmitting")
    until(lambda: not ctx.audio.tx_active and not ctx.rig.state.ptt, 60, what + ": finished")
    return [str(h.word) for h in ale.demodulate(sent[n]) if h.word]


# ---- ALE's button on the rail (third, where SCAN was; SCAN is the tile behind MORE), and the page with no radio ----------
assert win.size().toTuple() == (853, 533)
tile = win.nav.button(win.page_index["ALE"])
assert win.rail_buttons[2] is tile and tile.text() == "ALE"
win.more_btn.click()
pump(0.3)
scan = win.nav.button(win.page_index["SCAN"])
assert scan.isVisible() and scan.text().splitlines()[0] == "SCAN" and scan not in win.rail_buttons and scan.height() >= 44
p = tile.mapTo(win, QPoint(0, 0))
assert tile.isVisible() and tile.height() >= 44
assert p.y() + tile.height() <= win.height() - m and p.x() + tile.width() <= win.width() - m
tile.click()
pump(0.4)
page = win.extra["ALE"]
assert win.stack.currentWidget() is page and page.store.path == ale.Store().path
assert os.path.dirname(str(page.store.path)) == home
fits("no_radio")
assert "automatic link establishment" in page.about.text() and "channel that works right now" in page.about.text()
assert not page.answer_btn.isChecked() and ctx.settings.get("ale_answer") is False      # off at every start
assert page.answer_btn.text() == "ANSWER CALLS: OFF"
assert len(rows()) == 9 and rows()[2].split() == ["HFN", "40M", "7102.0", "-"] and rows()[3].split()[2] == "10145.5"
assert "Connect a radio" in page.status.text() and not ctx.audio.running
page.scan_btn.click()
assert told("Connect a radio", "error") and not page.scan_btn.isChecked()
page.call.setText("W1AW")
page.call_btn.click()
page.sound_btn.click()
assert len(told("Connect a radio", "error")) == 3 and not sent

# ---- the channel list: add, change, delete -----------------------------------------------------------------------------------
in_dialog(page.add_btn.click, {"name": "night net", "khz": "5357"})
assert len(rows()) == 10 and rows()[2].split()[:3] == ["NIGHT", "NET", "5357.0"]
in_dialog(page.add_btn.click, {"name": "again", "khz": "5357.0"})
assert told("on the list already", "error") and len(rows()) == 10
in_dialog(page.add_btn.click, {"name": "x", "khz": "seven"})
assert told("type the frequency in kHz", "error")
in_dialog(page.add_btn.click, {"name": "", "khz": "hfl"})
assert told("channels of HFLINK's HFL list added") and len(rows()) == 20          # 5357.0 was there already
night = next(i for i, r in enumerate(rows()) if "NIGHT NET" in r)
assert page.list.currentRow() == night              # the channel just added is the one chosen
in_dialog(page.change_btn.click, {"name": "NIGHT", "khz": "5371,5"})
assert told("on the list already", "error")[1:]                                    # HFL's 5371.5 is in the way
tap(night)
in_dialog(page.change_btn.click, {"name": "NIGHT", "khz": "5403.5"})
night = next(i for i, r in enumerate(rows()) if "NIGHT" in r)
assert rows()[night].split()[:2] == ["NIGHT", "5403.5"] and page.list.currentRow() == night
assert "5371.5" in rows()[night - 1]                   # the list is in order of frequency
in_dialog(page.del_btn.click, accept=False)
assert len(rows()) == 20
in_dialog(page.del_btn.click)
assert len(rows()) == 19 and "NIGHT" not in "".join(rows())
view("heard")
assert rows() == [] and not page.del_btn.isEnabled() and "TAP ONE TO CALL IT" in page.head.text()
view("channels")
for ch in list(page.store.channels):                # three channels are enough to scan in a check
    if ch.freq not in (7_102_000, 10_145_500, 14_109_000):
        page.store.delete_channel(ch)
page._fill()
assert [r.split()[2] for r in rows()] == ["7102.0", "10145.5", "14109.0"]
assert [c.freq for c in ale.Store().channels] == [7_102_000, 10_145_500, 14_109_000]      # kept in ale.json

# ---- a radio: the page listens; nothing goes out without a callsign, off the list, or in the wrong sideband ----------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0 and ctx.audio.running, 5, "simulated radio and its sound")
pump(0.6)
assert "ale" in ctx._audio_holders and page.rx.text() == "LISTENING" and page.step.text() == "LISTENING"
assert "Set your callsign" in page.status.text()
tap(1)
until(lambda: ctx.rig.state.freq == 10_145_500 and ctx.rig.state.mode == Mode.USB, 3, "a tapped channel tunes the radio")
until(lambda: rows()[1].startswith(">"), 2, "the mark beside the channel the radio is on")
page.sound_btn.click()
assert told("Set your callsign", "error") and page._pending is None
ctx.set("callsign", "n0abc")
pump(0.2)
assert page.station.me == "N0ABC" and "Radio: 10145.5 kHz USB, on HFN 30M" in page.status.text()
assert "0.4 s on each of 3 channels" in page.status.text()
fits("listening")

# ---- SOUND: one sounding on the channel shown, after listening there ------------------------------------------------------------
tap(0)
until(lambda: ctx.rig.state.freq == 7_102_000, 3, "radio on 40 m")
t0 = time.time()
page.sound_btn.click()
assert page.step.text() == "LISTENING FIRST ON HFN 40M" and not ctx.audio.tx_active
words = page_transmits("sounding")
assert time.time() - t0 > 0.7                                                  # it listened first
mine = ["TWAS N0A", "DATA BC@"]
assert words == mine * (len(words) // 2) and len(words) == 2 * (-(-ale.scanning_words(3, 0.4) // 2) + 2), words
assert keyed[-1] == (7_102_000, Mode.USB)
until(lambda: any(k == "heard" for k, _ in w1aw_events), 5, "W1AW heard the sounding")
heard = last(w1aw_events, "heard")
assert heard["station"] == "N0ABC" and heard["sound"] and heard["twas"]
until(lambda: page.step.text() == "SOUNDING SENT", 3, "the sounding is reported")
assert w1aw.state == ale.IDLE and len(sent) == 1

# ---- a station heard: W1AW sounds, and is remembered with its channel and score ---------------------------------------------------
assert w1aw.sound() == ""
until(lambda: page.rx.text().startswith("READING: TWAS W1A") or page.rx.text().startswith("READING: DATA W@@"), 8,
      "the page reads W1AW's sounding")
until(lambda: "W1AW" in page.store.heard, 12, "W1AW is on the heard list")
report = page.store.heard["W1AW"][7_102_000]
assert 60 <= report.score <= 100 and report.snr > 8, report
assert rows()[0].split()[-2:] == ["W1AW", str(report.score)] and rows()[0].split()[3] == "NOW"
view("heard")
assert rows()[0].split()[:5] == ["W1AW", "HFN", "40M", "7102.0", str(report.score)]
tap(0)
assert page.call.text() == "W1AW"
fits("heard")
view("log")
assert any("HEARD W1AW SOUNDING ON HFN 40M, SCORE" in r for r in rows())
view("channels")
assert not sent[1:] and not alerts                                             # hearing a sounding sends nothing

# ---- SCAN steps the radio; a call for this station stops it; with ANSWER CALLS off nothing is sent ---------------------------------
visited = set()
ctx.rig.stateChanged.connect(lambda st: visited.add(int(st.freq)))
page.scan_btn.click()
assert page.scan_btn.isChecked() and page.scan_btn.text() == "SCANNING: STOP" and page.step.text() == "SCANNING 3 CHANNELS"
until(lambda: visited >= {7_102_000, 10_145_500, 14_109_000}, 6, "the scan goes round the three channels")
fits("scanning")
until(lambda: not w1aw.sending, 10, "W1AW is free")
assert w1aw.call("N0ABC") == ""
call = w1aw_sent[-1][1]
assert call[:ale.scanning_words(3, 0.4)] == ["TO N0A"] * ale.scanning_words(3, 0.4)        # long enough for the scan
until(lambda: told("W1AW is calling you on HFN"), 15, "the call is noticed")
note = told("W1AW is calling you on HFN")[-1]
assert "ANSWER CALLS is off, so nothing was sent" in note and "press CALL to call W1AW back" in note
assert not page.scan_btn.isChecked() and alerts == ["message"] and page.call.text() == "W1AW"
stopped_on = ctx.rig.state.freq
assert page.store.channel_at(stopped_on).name in note and page.step.text() == "W1AW CALLED"
pump(1.5)
assert ctx.rig.state.freq == stopped_on and len(sent) == 1 and page.station.state == ale.IDLE     # it stayed, silent
until(lambda: w1aw.state == ale.IDLE, 20, "W1AW gives up")
assert last(w1aw_events, "no-answer") == {"station": "N0ABC"}

# ---- ANSWER CALLS on: the call is answered by itself, and the two are linked ---------------------------------------------------------
page.answer_btn.click()
assert page.answer_btn.text() == "ANSWER CALLS: ON" and ctx.settings.get("ale_answer") is True
assert told("this one transmits its answer by itself")
page.scan_btn.click()
visited.clear()
until(lambda: len(visited) >= 2, 4, "scanning again")
assert w1aw.call("N0ABC") == ""
words = page_transmits("the answer")
assert words == ["TO W1A", "DATA W@@"] * 2 + ["TIS N0A", "DATA BC@"], words
linked_on = keyed[-1][0]
assert keyed[-1][1] == Mode.USB and page.store.channel_at(linked_on) is not None
assert told("W1AW is calling you on " + page.store.channel_at(linked_on).name + ". Answering.")
until(lambda: page.station.state == ale.LINKED and w1aw.state == ale.LINKED, 15, "linked")
name = page.store.channel_at(linked_on).name
assert page.step.text() == f"LINKED WITH W1AW ON {name}" and told(f"ALE: linked with W1AW on {name}")
assert [w for w, _ in w1aw_sent[-2:]] == ["call", "ack"]
assert page.link_row.isVisible() and page.end_btn.isVisible() and page.end_btn.text() == "END LINK"
assert not page.call_btn.isVisible() and page.view.currentData() == "log"
assert any(f"LINKED WITH W1AW ON {name}" in r for r in rows())
pump(1.5)
assert ctx.rig.state.freq == linked_on and page.scan_btn.isChecked()           # the scan waits while linked
fits("linked")

# ---- texts both ways ------------------------------------------------------------------------------------------------------------------
assert w1aw.message("GOOD MORNING FROM NEWINGTON") == ""
until(lambda: told("ALE text from W1AW: GOOD MORNING FROM NEWINGTON"), 15, "W1AW's text is shown")
assert rows()[-1].endswith("W1AW: GOOD MORNING FROM NEWINGTON") and alerts[-1] == "message"
until(lambda: not w1aw.sending and page.rx.text() == "LISTENING", 5, "the channel is quiet")
n_sent = len(sent)
page.text.setText("antenna ~ dipole")
page.text_btn.click()
assert told("it cannot carry: ~", "error") and len(sent) == n_sent and page.text.text()     # refused, and still there
ctx.rig.set_mode(Mode.LSB)
until(lambda: ctx.rig.state.mode == Mode.LSB, 3, "radio in lower sideband")
page.text.setText("thanks. 5 w and a dipole here")
page.text_btn.click()
assert told("ALE is sent in upper sideband, and the radio is in LSB", "error") and len(sent) == n_sent
ctx.rig.set_mode(Mode.USB)
ctx.rig.set_freq(linked_on + 3000)
until(lambda: ctx.rig.state.mode == Mode.USB and ctx.rig.state.freq == linked_on + 3000, 3, "radio off the list")
page.text_btn.click()
assert told("which is not a channel of the list", "error") and len(sent) == n_sent
ctx.rig.set_freq(linked_on)
until(lambda: ctx.rig.state.freq == linked_on, 3, "radio back on the channel")
page.text_btn.click()
words = page_transmits("a text")
assert words == ["TO W1A", "DATA W@@"] * 2 + ["CMD THA", "DATA NKS", "REP . 5", "DATA  W ", "REP AND", "DATA  A ",
                                               "REP DIP", "DATA OLE", "REP  HE", "DATA RE "] + ["TIS N0A", "DATA BC@"]
until(lambda: any(k == "message" for k, _ in w1aw_events), 5, "W1AW has the text")
assert last(w1aw_events, "message") == {"station": "N0ABC", "text": "THANKS. 5 W AND A DIPOLE HERE"}
until(lambda: rows()[-1].endswith("YOU: THANKS. 5 W AND A DIPOLE HERE"), 3, "our own text in the list")
assert page.text.text() == "" and page.station.state == w1aw.state == ale.LINKED
fits("texts")

# ---- END LINK: the other station is told, and the scan goes on ----------------------------------------------------------------------
page.end_btn.click()
words = page_transmits("ending the link")
assert words == ["TO W1A", "DATA W@@"] * 2 + ["TWAS N0A", "DATA BC@"]
until(lambda: w1aw.state == ale.IDLE, 5, "W1AW is free again")
assert last(w1aw_events, "ended") == {"station": "N0ABC", "why": "they"}
assert page.station.state == ale.IDLE and page.call_btn.isVisible() and not page.link_row.isVisible()
visited.clear()
until(lambda: len(visited) >= 3, 6, "scanning resumed after the link")
page.scan_btn.click()
assert not page.scan_btn.isChecked() and page.scan_btn.text() == "SCAN"
page.answer_btn.click()
assert ctx.settings.get("ale_answer") is False

# ---- CALL: on the channel the station was heard best on; answered; linked; the other side ends it ------------------------------------
for hz in list(page.store.heard["W1AW"]):           # make 20 m the channel W1AW was heard best on
    page.store.heard["W1AW"][hz].score = 30
page.store.note("W1AW", 14_109_000, 95, time.time())
ctx.rig.set_freq(7_102_000)
until(lambda: ctx.rig.state.freq == 7_102_000, 3, "radio on 40 m")
view("channels")
tap(0)
page.call.setText("w1aw")
n_sent = len(sent)
page.call_btn.click()
until(lambda: ctx.rig.state.freq == 14_109_000, 3, "the radio goes to the best channel for W1AW")
assert page.step.text() == "LISTENING FIRST ON HFN 20M" and page.end_btn.text() == "GIVE UP THE CALL"
until(lambda: page.station.state == ale.CALLING, 5, "the call starts")
assert page.step.text() == "CALLING W1AW ON HFN 20M"
fits("calling")
words = page_transmits("the call", n=n_sent)
scan = ale.scanning_words(3, 0.4)
assert words == ["TO W1A"] * scan + ["TO W1A", "DATA W@@"] * 2 + ["TIS N0A", "DATA BC@"], words
assert keyed[-1] == (14_109_000, Mode.USB)
words = page_transmits("the acknowledgment")
assert words == ["TO W1A", "DATA W@@"] * 2 + ["TIS N0A", "DATA BC@"]
assert w1aw_sent[-1][0] == "response"
until(lambda: page.station.state == ale.LINKED and w1aw.state == ale.LINKED, 10, "linked, this time as the caller")
assert page.step.text() == "LINKED WITH W1AW ON HFN 20M"
assert any("W1AW ANSWERED" in r for r in rows()) and any("WHERE IT WAS HEARD BEST" in r for r in rows())
assert w1aw.end_link() == ""
until(lambda: page.station.state == ale.IDLE, 15, "W1AW ended the link")
assert page.step.text() == "W1AW ENDED THE LINK" and told("W1AW ended the link")
assert len(sent) == n_sent + 2

# ---- a call nobody answers ---------------------------------------------------------------------------------------------------------
until(lambda: not w1aw.sending and page.rx.text() == "LISTENING", 5, "quiet again")
calls = sum(1 for k, _ in w1aw_events if k == "call")
view("channels")
tap(0)
page.call.setText("K9XYZ")
page.call_btn.click()                               # never heard: the channel shown (40 m, just tapped)
until(lambda: ctx.rig.state.freq == 7_102_000, 3, "the radio goes to the channel shown")
words = page_transmits("a call to nobody")
assert words[-4:] == ["TO K9X", "DATA YZ@", "TIS N0A", "DATA BC@"]
assert page.step.text() == "CALLED K9XYZ: WAITING FOR ITS ANSWER"
until(lambda: page.station.state == ale.IDLE, 20, "no answer")
assert page.step.text() == "NO ANSWER FROM K9XYZ" and told("no answer from K9XYZ on HFN 40M")
assert sum(1 for k, _ in w1aw_events if k == "call") == calls   # W1AW took no notice of a call to somebody else

# ---- a radio tuned by hand: the page only listens ------------------------------------------------------------------------------------
n_sent = len(sent)
ctx.rig._rig.cat = False                            # the simulated radio pretends to have no CAT
freq_before = ctx.rig.state.freq
page.scan_btn.click()
assert not page.scan_btn.isChecked() and told("tuned by hand", "error")
page.call.setText("W1AW")
page.call_btn.click()
page.sound_btn.click()
tap(2)
until(lambda: "tuned by hand" in page.status.text(), 3, "the page says it only listens")
assert len(told("tuned by hand", "error")) == 3 and len(sent) == n_sent and ctx.rig.state.freq == freq_before
page.store.forget()
assert w1aw.sound() == ""
until(lambda: "W1AW" in page.store.heard, 15, "a hand-tuned radio still hears")
del ctx.rig._rig.cat
pump(0.3)

# ---- every theme, and leaving the page -----------------------------------------------------------------------------------------------
until(lambda: not w1aw.sending and page.rx.text() == "LISTENING", 8, "quiet")
for theme_name in ("night", list(main_window.theme.THEMES)[-1]):
    ctx.set("theme", theme_name)
    pump(0.3)
    fits("theme_" + theme_name)
ctx.set("theme", "tactical")
win.show_page("LOG")
until(lambda: not ctx.audio.running, 3, "nothing in hand: the sound is let go on leaving")
assert "ale" not in ctx._audio_holders and not page.timer.isActive()
win.show_page("ALE")
until(lambda: ctx.audio.running, 3, "and taken again on coming back")
page.scan_btn.click()
win.show_page("LOG")
visited.clear()
until(lambda: len(visited) >= 3, 6, "the scan goes on behind another page")
assert ctx.audio.running and "ale" in ctx._audio_holders
assert win.size().toTuple() == (853, 533)
win.show_page("ALE")
page.scan_btn.click()
pump(0.3)
assert all(mode == Mode.USB and page.store.channel_at(hz) is not None for hz, mode in keyed), keyed
assert len(keyed) == len(sent) == 7                 # sounding, answer, text, end, call, acknowledgment, call

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
