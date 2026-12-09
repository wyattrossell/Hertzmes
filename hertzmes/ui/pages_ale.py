"""ALE page (behind MORE): automatic link establishment, "2G ALE" (hertzmes/ale.py).

Stations share a list of channels on several bands and listen round it. A call on one channel
is heard as the other station comes past; it answers, the caller acknowledges, and the two
are linked on a channel that works right now. Everything heard is scored for each station and
channel, so the next call starts on the channel most likely to work.

What this page does with the radio:
* It reads the radio's receive sound for ALE words while it is showing, and also while SCAN
  is on or a call or link is in hand (it holds the sound-card engine as "ale" for that).
* SCAN, CALL, SOUND and the text box need a radio the computer can tune. With a receiver or a
  hand-tuned radio the page only listens, on whatever frequency that radio is on.
* Every transmission goes through the DIGI page's `transmit` (so `RigManager` keys the radio
  and the transmit watchdog applies), and only with the radio in upper sideband on a channel
  of the list. Before a call or a sounding the channel is listened to for a second.
* Answering a call is a transmission nobody pressed a button for: ANSWER CALLS is off at
  every start."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QListWidget, QSizePolicy, QStackedWidget, QVBoxLayout,
                               QWidget)

from .. import ale, secure, timesync
from ..rig import Mode
from .widgets import FormDialog, TouchCombo, button, confirm, label, touch_scroll

HOLDER = "ale"
LEAD_MS = 150                # keyed this long before the tones start
DWELL_MS = 1000              # on each channel while scanning, unless the setting ale_dwell_ms says otherwise
LINK_MIN = 10                # a link with nothing on it is let go after this, unless ale_link_min says otherwise
HOLD_S = 2.5                 # after a word was read on a channel the scan stays this long for the next
HOLD_TONES_S = 3.0           # tones but no word yet: the scan waits this much longer, then moves on
LISTEN_FIRST_S = 1.0         # a channel is listened to this long before a call or sounding goes out
ARRIVE_S = 4.0               # the radio is given this long to get to a channel
BUSY_GIVE_UP_S = 15.0
CHANNELS, HEARD, LOG = "channels", "heard", "log"
SIDEBAND = (Mode.USB, Mode.DATA_U)

ABOUT = ("ALE, automatic link establishment: stations share a list of channels on several bands and listen round "
         "it. A call is heard as the other station comes past, it answers, and you are linked on a channel that "
         "works right now. Every station heard is scored (0 to 100) so the next call starts on the best channel.")


def store(ctx) -> ale.Store:
    """The channel list and what was heard: one for the whole run of the program."""
    s = getattr(ctx, "ale_store", None)
    if s is None:
        s = ctx.ale_store = ale.Store()
    return s


def setting(ctx, key: str, default):
    value = ctx.settings.get(key)
    return default if value is None else value


def ago(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 90:
        return "NOW"
    if seconds < 5400:
        return f"{seconds / 60:.0f} MIN"
    if seconds < 36 * 3600:
        return f"{seconds / 3600:.0f} H"
    return f"{seconds / 86400:.0f} D"


class AlePage(QWidget):
    _words = Signal(object)              # words read from the sound (the sound engine's thread -> this one)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.store = store(ctx)
        self.demod = ale.Demodulator()
        self._lock = threading.Lock()
        self._listen = False             # the radio's sound is being read for ALE
        self._flush = True               # start afresh at the next block (the radio moved, or transmitted)
        self._sound_on = False
        self._sending = False            # a transmission of this page's is on its way out
        self._digi = None
        self._chan: ale.Channel | None = None        # where this page last sent the radio
        self._shown: ale.Channel | None = None       # the channel chosen on the list
        self._arrived = 0.0
        self._hold_until = 0.0
        self._pending: dict | None = None            # a call or sounding waiting for the radio and a clear channel
        self._outcome = ""
        self._reading = ""
        self._lines: list[str] = []                  # CALLS AND TEXTS
        self._last_text = ""
        self._explained = False          # a refused transmission has already been explained on screen
        self._ticks = 0
        if ctx.settings.get("ale_answer"):           # answering by itself is never on at a start
            ctx.settings.set("ale_answer", False)

        # ---- left: the lists
        self.view = TouchCombo()
        for text, value in (("CHANNELS", CHANNELS), ("STATIONS HEARD", HEARD), ("CALLS AND TEXTS", LOG)):
            self.view.addItem(text, value)
        self.view.setFixedWidth(190)
        self.view.activated.connect(lambda _: self._fill())
        self.rx = label("", "status")
        self.rx.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.view)
        top.addWidget(self.rx, 1)
        self.head = label("", "caption")
        self.head.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.list = QListWidget()
        self.list.setObjectName("decodes")           # one-width letters, so the columns line up
        self.list.setWordWrap(True)
        touch_scroll(self.list)
        self.list.itemClicked.connect(lambda _: self._tapped())
        self.text = QLineEdit()
        self.text.setMaxLength(ale.AMD_MOST)
        self.text.setPlaceholderText("TEXT FOR THE LINKED STATION: CAPITALS, 90 AT MOST")
        self.text.returnPressed.connect(self.send_text)
        self.text_btn = button("SEND TEXT", "primary", on_click=self.send_text)
        self.link_row = QWidget()
        lr = QHBoxLayout(self.link_row)
        lr.setContentsMargins(0, 0, 0, 0)
        lr.setSpacing(6)
        lr.addWidget(self.text, 1)
        lr.addWidget(self.text_btn)
        self.about = label(ABOUT, "note")
        self.about.setWordWrap(True)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(top)
        left.addWidget(self.head)
        left.addWidget(self.list, 1)
        left.addWidget(self.link_row)
        left.addWidget(self.about)

        # ---- right: what is going on, and the buttons
        self.step = label("", "title")
        self.step.setWordWrap(True)
        self.step.setMinimumHeight(40)
        self.step.setAlignment(Qt.AlignTop)
        self.status = label("", "status")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignTop)
        self.call = QLineEdit()
        self.call.setPlaceholderText("CALLSIGN")
        self.call.setMaxLength(ale.ADDRESS_MOST + 3)
        self.call.returnPressed.connect(self.call_station)
        self.call_btn = button("CALL", "primary", on_click=self.call_station)
        self.sound_btn = button("SOUND", on_click=self.sound)
        self.scan_btn = button("SCAN", checkable=True)
        self.scan_btn.clicked.connect(self._scan_pressed)
        self.end_btn = button("END LINK", "danger", on_click=self.end_link)
        self.answer_btn = button("ANSWER CALLS: OFF", checkable=True)
        self.answer_btn.clicked.connect(self._answer_pressed)
        self.add_btn = button("ADD", on_click=self.add_channel)
        self.change_btn = button("CHANGE", on_click=self.change_channel)
        self.del_btn = button("DELETE", on_click=self.delete_channel)

        free = QWidget()                             # nothing in hand: call, sound, scan
        fl = QVBoxLayout(free)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.call, 1)
        row.addWidget(self.call_btn)
        fl.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.sound_btn)
        row.addWidget(self.scan_btn)
        fl.addLayout(row)
        busy = QWidget()                             # a call or a link in hand: only the way out of it
        bl = QVBoxLayout(busy)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        bl.addStretch(1)
        bl.addWidget(self.end_btn)
        self.acts = QStackedWidget()
        self.acts.addWidget(free)
        self.acts.addWidget(busy)
        self.acts.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(6)
        side.addWidget(self.step)
        side.addWidget(self.status, 1)
        side.addWidget(self.acts)
        side.addWidget(self.answer_btn)
        row = QHBoxLayout()
        row.setSpacing(6)
        for b in (self.add_btn, self.change_btn, self.del_btn):
            row.addWidget(b)
        side.addLayout(row)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(270)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(sw)

        self.station = self._make_station()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._words.connect(self._on_words)
        ctx.audio.monitors.append(self._block)
        ctx.rig.connectionChanged.connect(lambda *_: self._sync())
        ctx.settingsChanged.connect(self._setting)
        self._fill()
        self._show()

    # ---- settings ----------------------------------------------------------------------------------
    def dwell_s(self) -> float:
        try:
            return min(10.0, max(0.3, float(setting(self.ctx, "ale_dwell_ms", DWELL_MS)) / 1000.0))
        except (TypeError, ValueError):
            return DWELL_MS / 1000.0

    def _make_station(self) -> ale.Station:
        try:
            me = ale.address(self.ctx.settings.get("callsign") or "")
        except ValueError:
            me = ""
        try:
            idle = max(0.0, float(setting(self.ctx, "ale_link_min", LINK_MIN))) * 60.0
        except (TypeError, ValueError):
            idle = LINK_MIN * 60.0
        return ale.Station(me, self._transmit, on_event=self._event, answer=self.answer_btn.isChecked(),
                           timing=ale.Timing(link_idle_s=idle))

    def _setting(self, key: str) -> None:
        if key in ("callsign", "ale_link_min") and self.station.state == ale.IDLE and not self._sending:
            self.station = self._make_station()
            self._show()

    # ---- the radio's sound ---------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._fill()
        QTimer.singleShot(0, self._sync)             # after the page being left has let go of the sound

    def hideEvent(self, e):
        QTimer.singleShot(0, self._sync)
        super().hideEvent(e)

    def in_hand(self) -> bool:
        """Something that goes on when the page is not showing: scanning, a call, a link."""
        return bool(self.scan_btn.isChecked() or self.station.state != ale.IDLE or self._pending or self._sending)

    def _sync(self) -> None:
        ctx, rig = self.ctx, self.ctx.rig
        p = rig.preset if rig.connected else None
        active = self.isVisible() or self.in_hand()
        want = active and p is not None and (p.model.protocol == "sim" or bool(p.rx_in))
        if want and (not self._sound_on or not ctx.audio.running):
            ctx.hold_audio(HOLDER)
            ctx.audio.scene = None
            ctx.audio.start(p.rx_in, p.audio_out, sim=p.model.protocol == "sim")
            self._arrived = time.monotonic()
            self._flush = True
        elif not want and self._sound_on:
            ctx.release_audio(HOLDER)
        self._sound_on = bool(want)
        self._listen = bool(want)
        if active and not self.timer.isActive():
            self.timer.start(100)
        elif not active:
            self.timer.stop()
        self._show()

    def _digi_page(self):
        if self._digi is None:
            self._digi = self.window().digi_page
        return self._digi

    def _tx_now(self) -> bool:
        d = self._digi
        return bool(self.ctx.audio.tx_active or (d is not None and d.tx_pending) or self.ctx.rig.state.ptt)

    def _tx_sound(self) -> bool:
        """Sound of ours is going out, or is about to."""
        d = self._digi
        return bool(self.ctx.audio.tx_active or (d is not None and d.tx_pending))

    def _block(self, block) -> None:                 # the sound engine's thread
        if not self._listen:
            return
        if self._tx_sound():                         # our own tones: that is not somebody else
            self._flush = True
            return
        with self._lock:
            if self._flush:
                self._flush = False
                self.demod.reset()
            heard = self.demod.feed(block)
        if heard:
            self._words.emit(heard)

    def _on_words(self, heard) -> None:
        for h in heard:
            if h.word is None:
                self._reading = ""
                self.station.frame_end()
            else:
                self._hold_until = time.monotonic() + HOLD_S
                self._reading = str(h.word)
                self.station.heard(h.word, h.errors, h.votes, h.snr)
        self._show_rx()

    # ---- where the radio is ---------------------------------------------------------------------------
    def radio_channel(self) -> ale.Channel | None:
        """The channel of the list the radio says it is on."""
        rig = self.ctx.rig
        return self.store.channel_at(rig.state.freq) if rig.connected else None

    def _here(self) -> tuple[int, str]:
        """(frequency, what to call it) of where a station was just heard."""
        rig = self.ctx.rig
        ch = self.radio_channel()
        if ch is not None:
            return ch.freq, ch.name
        hz = int(rig.state.freq) if rig.connected else 0
        return hz, (f"{hz / 1e3:.1f} kHz" if hz else "a frequency not noted")

    def _want_mode(self) -> Mode:
        model = self.ctx.rig.preset.model
        return Mode.DATA_U if model.data_mode and model.protocol not in ("sim", "sdr", "manual") else Mode.USB

    def _cannot_tune(self) -> str:
        rig = self.ctx.rig
        if not rig.connected:
            return "Connect a radio on the RIG page first."
        if rig.receive_only:
            return ("This is a receiver: with it this page only listens, on the frequency it is on. Put it in "
                    "upper sideband on an ALE frequency on the RIG page.")
        if not rig.cat:
            return ("This radio is tuned by hand: with it this page only listens, on the frequency it is on. "
                    "Scanning, calling and sounding need a radio the computer can tune.")
        return ""

    def cannot_send(self) -> str:
        """Why nothing can be transmitted now, in words for the operator; "" when it can."""
        ctx, rig = self.ctx, self.ctx.rig
        if not self.station.me:
            return "Set your callsign in SETUP > STATION first: it is your ALE address."
        why = self._cannot_tune()
        if why:
            return why
        st = rig.state
        if st.mode not in SIDEBAND:
            return f"ALE is sent in upper sideband, and the radio is in {st.mode.value if st.mode else 'another mode'}."
        if self.store.channel_at(st.freq) is None:
            return (f"The radio is on {st.freq / 1e3:.1f} kHz, which is not a channel of the list: nothing is "
                    "sent off the list.")
        if not ctx.audio.running:
            return "The radio's sound is not running: check its two sound devices in SETUP > RADIOS."
        return ""

    def _go(self, ch: ale.Channel) -> None:
        rig = self.ctx.rig
        rig.set_freq(ch.freq)
        if rig.state.mode not in SIDEBAND:
            rig.set_mode(self._want_mode())
        self._chan, self._arrived = ch, time.monotonic()
        self._flush = True
        self._hold_until = 0.0
        self._marks()

    # ---- transmitting -----------------------------------------------------------------------------------
    def _transmit(self, words, what: str) -> bool:
        """The station wants these words sent (a call, an answer, a text ...)."""
        why = self.cannot_send()
        if why:
            self._explained = True
            self.ctx.error(f"ALE: not sent. {why}")
            return False
        digi = self._digi_page()
        if not digi.transmit(ale.modulate(words, digi.amplitude()), lead_ms=LEAD_MS):
            self._explained = True                   # the DIGI page said why
            return False
        self._sending = True
        return True

    def _ask(self, kind: str, ch: ale.Channel, to: str = "") -> None:
        """A call or a sounding on a channel: the radio goes there, the channel is listened to,
        and then it goes out (see `_do_pending`)."""
        if self.radio_channel() is not ch or self.ctx.rig.state.mode not in SIDEBAND:
            self._go(ch)
        else:
            self._chan = ch
        self._pending = {"kind": kind, "to": to, "ch": ch, "since": time.monotonic()}
        self._outcome = ""
        self._sync()

    def _do_pending(self, now: float) -> None:
        p = self._pending
        if p is None:
            return
        ch = p["ch"]
        why = self.cannot_send()
        if why or self.radio_channel() is not ch:
            if now - p["since"] > ARRIVE_S:
                self._pending = None
                self._outcome = "NOT SENT"
                self.ctx.error("ALE: not sent. " + (why or f"The radio did not go to {ch.name}."))
                self._sync()
            return
        if now - self._arrived < LISTEN_FIRST_S:
            return
        if self.demod.busy or self.demod.reading or self._tx_now():
            if now - p["since"] > BUSY_GIVE_UP_S:
                self._pending = None
                self._outcome = "CHANNEL IN USE"
                self.ctx.error(f"ALE: not sent. {ch.name} is in use: somebody is transmitting there.")
                self._sync()
            return
        self._pending = None
        self.station.scan = (len(self.store.channels), self.dwell_s())
        self._explained = False
        why = self.station.call(p["to"]) if p["kind"] == "call" else self.station.sound(twas=True)
        if why:
            self._outcome = "NOT SENT"
            if not self._explained:
                self.ctx.error(f"ALE: not sent: {why}.")
        self._sync()

    def call_station(self) -> None:
        why = self._cannot_tune() or ("" if self.station.me else self.cannot_send())
        if why:
            self.ctx.error(why)
            return
        try:
            to = ale.address(self.call.text())
        except ValueError:
            self.ctx.error("Type the callsign to call (letters and digits) in the box beside CALL.")
            return
        if to == self.station.me:
            self.ctx.error("That is your own callsign.")
            return
        if self.station.state != ale.IDLE or self._pending or self._sending:
            self.ctx.error("One thing at a time: something is already in hand.")
            return
        best = self.store.best_channel(to, timesync.now())
        ch = best or self._shown or self.radio_channel()
        if ch is None or ch not in self.store.channels:
            self.ctx.error(f"{to} has not been heard on any channel yet: tap the channel to call on, then CALL.")
            return
        self.call.setText(to)
        if best is not None:
            self._note(f"CALLING {to} ON {ch.name}, WHERE IT WAS HEARD BEST")
        else:
            self._note(f"CALLING {to} ON {ch.name} (NOT HEARD BEFORE: THE CHANNEL SHOWN)")
        self._ask("call", ch, to)

    def sound(self) -> None:
        why = self._cannot_tune() or ("" if self.station.me else self.cannot_send())
        if why:
            self.ctx.error(why)
            return
        if self.station.state != ale.IDLE or self._pending or self._sending:
            self.ctx.error("One thing at a time: something is already in hand.")
            return
        ch = self._shown or self.radio_channel()
        if ch is None or ch not in self.store.channels:
            self.ctx.error("Tap the channel to sound on first.")
            return
        self._ask("sound", ch)

    def send_text(self) -> None:
        text = " ".join(self.text.text().upper().split())
        if not text:
            return
        if self.station.state != ale.LINKED:
            self.ctx.error("A text goes to the station you are linked with: there is no link now.")
            return
        try:
            out = self.ctx.protect_text(text)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return
        problem = ale.amd_problem(out)
        if problem:
            if out != text:
                self.ctx.error("Not sent: secured messaging is armed, and what it makes of the text cannot go as "
                               f"an ALE text ({problem}). Put protection to CLEAR on the SECURE page to send it "
                               "as it is.")
            else:
                self.ctx.error(f"Not sent: {problem}.")
            return
        if self.demod.reading:
            self.ctx.error("The other station is sending now: wait for it to finish.")
            return
        self._last_text = out
        self._explained = False
        why = self.station.message(out)
        if why:
            if not self._explained:
                self.ctx.error(f"Not sent: {why}.")
            return
        self.text.clear()
        self._show()

    def end_link(self) -> None:
        if self._pending is not None:
            self._pending = None
            self._outcome = "GIVEN UP"
        elif self.station.state != ale.IDLE:
            if self.station.state != ale.LINKED and self._sending:
                self.ctx.audio.abort_tx()            # a call still going out is cut short
            why = self.station.end_link()
            if why:
                self.ctx.error(f"Not yet: {why}.")
        self._sync()

    # ---- what the station says happened ------------------------------------------------------------------
    def _note(self, text: str) -> None:
        self._lines.append(time.strftime("%H:%M", time.gmtime(timesync.now())) + " " + text)
        del self._lines[:-200]
        if self.view.currentData() == LOG:
            self._fill()

    def _event(self, kind: str, info: dict) -> None:
        who = info.get("station", "")
        hz, where = self._here()
        if kind == "heard":
            self.store.note(who, hz, info["score"], timesync.now(), info["snr"])
            if info["sound"] or info["to"] != self.station.me:       # what is for this station is told below
                what = "SOUNDING" if info["sound"] else f"CALLING {info['to'] or '?'}"
                self._note(f"HEARD {who} {what} ON {where}, SCORE {info['score']}")
            self._fill()
        elif kind == "call":
            self.call.setText(who)
            if info["busy"]:
                self._note(f"{who} CALLED ON {where} WHILE SOMETHING ELSE WAS IN HAND")
            elif info["answering"]:
                self._note(f"{who} IS CALLING ON {where}: ANSWERING")
                self.ctx.info(f"ALE: {who} is calling you on {where}. Answering.")
            else:
                if self.scan_btn.isChecked():        # the scan stops where the call is
                    self.scan_btn.setChecked(False)
                self._shown = self.radio_channel() or self._shown
                self._outcome = f"{who} CALLED"
                self._note(f"{who} CALLED ON {where}: NOT ANSWERED (ANSWER CALLS IS OFF)")
                self.ctx.info(f"ALE: {who} is calling you on {where}. ANSWER CALLS is off, so nothing was sent: "
                              f"press CALL to call {who} back.")
            self.ctx.play_alert("message")
        elif kind == "answered":
            self._note(f"{who} ANSWERED")
        elif kind == "linked":
            self._outcome = ""
            self._shown = self.radio_channel() or self._shown
            self._note(f"LINKED WITH {who} ON {where}")
            self.ctx.info(f"ALE: linked with {who} on {where}. Scanning has stopped; the channel is yours to talk "
                          "or send texts on. END LINK when done.")
            self.view.select_data(LOG)
            self._fill()
        elif kind == "no-answer":
            self._outcome = f"NO ANSWER FROM {who}"
            self._note(f"NO ANSWER FROM {who} ON {where}")
            self.ctx.info(f"ALE: no answer from {who} on {where}. Try another channel, or later.")
        elif kind == "rejected":
            self._outcome = f"{who} DECLINED"
            self._note(f"{who} DECLINED THE CALL")
            self.ctx.info(f"ALE: {who} declined the call.")
        elif kind == "message":
            self._note(f"{who}: {info['text']}")
            self.ctx.info(f"ALE text from {who}: {info['text']}")
            self.ctx.play_alert("message")
        elif kind == "sent":
            if info["what"] == "text":
                self._note(f"YOU: {self._last_text}")
            elif info["what"] == "sound":
                self._outcome = "SOUNDING SENT"
                self._note(f"SOUNDING SENT ON {where}")
        elif kind == "ended":
            why = {"they": f"{who} ENDED THE LINK", "you": f"LINK WITH {who} ENDED",
                   "idle": f"LINK WITH {who} LET GO: NOTHING ON IT", "no-ack": f"{who} DID NOT COMPLETE THE CALL",
                   "declined": f"{who} DID NOT WANT THE LINK"}.get(info["why"], "LINK ENDED")
            self._outcome = why
            self._note(why)
            if info["why"] != "you":
                self.ctx.info(f"ALE: {why.lower().replace(who.lower(), who)}.")
        elif kind == "failed":
            self._outcome = "NOT SENT"
        self._sync()

    # ---- scanning ----------------------------------------------------------------------------------------
    def _scan_pressed(self) -> None:
        if self.scan_btn.isChecked():
            why = self._cannot_tune() or ("" if self.store.channels else "There is no channel on the list to scan.")
            if why:
                self.scan_btn.setChecked(False)
                self.ctx.error(why)
            else:
                self._outcome = ""
                self._arrived = 0.0                  # off to the next channel at once
        self._sync()

    def _answer_pressed(self) -> None:
        on = self.answer_btn.isChecked()
        self.ctx.set("ale_answer", on)
        self.station.answer = on
        if on:
            self.ctx.info("ANSWER CALLS is on: when a station calls you by ALE, this one transmits its answer by "
                          "itself (in upper sideband, on the channel the call came on). It is off again at the "
                          "next start.")
        self._show()

    def _scan(self, now: float) -> None:
        if not self.scan_btn.isChecked() or self.station.state != ale.IDLE or self._sending or self._pending:
            return
        chans = self.store.channels
        why = self._cannot_tune() or ("" if chans else "There is no channel on the list to scan.")
        if why:
            self.scan_btn.setChecked(False)
            self.ctx.error(f"Scanning has stopped. {why}")
            self._sync()
            return
        on_list = self._chan in chans
        if on_list:
            if now - self._arrived < self.dwell_s() or now < self._hold_until or self.demod.reading:
                return
            if self.demod.busy and now - self._arrived < self.dwell_s() + HOLD_TONES_S:
                return                               # tones, no word yet: a little longer here
        i = (chans.index(self._chan) + 1) % len(chans) if on_list else 0
        self._go(chans[i])

    def _tick(self) -> None:
        now = time.monotonic()
        st = self.station
        if self._sending and not self._tx_sound():   # our tones are out: the other station's turn
            self._sending = False
            st.transmitted()
            self._show()
        if st.state == ale.LINKED and not self._sending and self.ctx.rig.state.ptt:
            st.activity()                            # the operator is talking: the link is in use
        st.tick()
        self._do_pending(now)
        self._scan(now)
        self._ticks += 1
        if self._ticks % 2 == 0:
            self._show_rx()
        if self._ticks % 5 == 0:
            self._show()
        if self._ticks % 100 == 0 and self.isVisible():
            self._fill()                             # "5 MIN" becomes "6 MIN"

    # ---- the channel list --------------------------------------------------------------------------------
    def add_channel(self) -> None:
        rig = self.ctx.rig
        khz = f"{rig.state.freq / 1e3:.1f}" if rig.connected and rig.state.freq and not self.radio_channel() else ""
        v = FormDialog.ask(self.window(), "ADD A CHANNEL", [
            ("name", "A NAME FOR IT (SAY: NET 40M)", "", False),
            ("khz", "FREQUENCY, kHz: WHAT THE DIAL SHOWS IN UPPER SIDEBAND", khz, False)], "ADD",
            "Both stations need the same channels. Or type HFN (HFLINK's text and sounding channels) or HFL "
            "(their voice-calling channels) as the frequency to add that whole list.")
        if v is None:
            return
        net = v["khz"].strip().upper()
        if net in ("HFN", "HFL"):
            added = 0
            for name, hz in (ale.DEFAULT_CHANNELS if net == "HFN" else ale.HFL_CHANNELS):
                if self.store.channel_at(hz) is None:
                    self.store.add_channel(name, hz)
                    added += 1
            self.ctx.info(f"{added} channels of HFLINK's {net} list added (hflink.com/channels, their 2019 list).")
        else:
            try:
                ch = self.store.add_channel(v["name"], int(round(float(v["khz"].replace(",", ".")) * 1000)))
            except ValueError as e:
                self.ctx.error("Not added: " + (str(e) if "list" in str(e) or "radio" in str(e)
                                                else "type the frequency in kHz, as in 7102.0") + ".")
                return
            self._shown = ch
        self.view.select_data(CHANNELS)
        self._fill()

    def _chosen(self) -> ale.Channel | None:
        if self.view.currentData() != CHANNELS:
            self.ctx.error("Choose CHANNELS above the list, then tap the channel.")
            return None
        if self._shown is None or self._shown not in self.store.channels:
            self.ctx.error("Tap a channel on the list first.")
            return None
        return self._shown

    def change_channel(self) -> None:
        ch = self._chosen()
        if ch is None:
            return
        v = FormDialog.ask(self.window(), "CHANGE A CHANNEL", [
            ("name", "NAME", ch.name, False),
            ("khz", "FREQUENCY, kHz: WHAT THE DIAL SHOWS IN UPPER SIDEBAND", f"{ch.freq / 1e3:.1f}", False)], "SAVE")
        if v is None:
            return
        try:
            self.store.change_channel(ch, v["name"], int(round(float(v["khz"].replace(",", ".")) * 1000)))
        except ValueError as e:
            self.ctx.error("Not changed: " + (str(e) if "list" in str(e) or "radio" in str(e)
                                              else "type the frequency in kHz, as in 7102.0") + ".")
            return
        self._fill()

    def delete_channel(self) -> None:
        ch = self._chosen()
        if ch is None:
            return
        if confirm(self.window(), f"Take {ch.name} ({ch.freq / 1e3:.1f} kHz) off the list? What was heard there "
                   "is kept.", "DELETE"):
            self.store.delete_channel(ch)
            self._shown = None
            if self._chan is ch:
                self._chan = None
            self._fill()

    def _tapped(self) -> None:
        """A row tapped: on the channel list that chooses the channel, and tunes a radio that can
        be tuned when nothing is in hand; on the list of stations it puts the callsign in the box."""
        row = self.list.currentRow()
        what = self.view.currentData()
        if what == CHANNELS and 0 <= row < len(self.store.channels):
            self._shown = self.store.channels[row]
            if not self._cannot_tune() and not self.in_hand():
                self._go(self._shown)
            self._show()
        elif what == HEARD and 0 <= row < len(self._heard_rows):
            self.call.setText(self._heard_rows[row][0])

    def _channel_line(self, ch: ale.Channel, now: float) -> str:
        here = self._chan if self.scan_btn.isChecked() and self.station.state == ale.IDLE else self.radio_channel()
        seen = self.store.on_channel(ch.freq, now)
        tail = f"{ago(now - seen[0]):<7} {seen[1]} {seen[2]}" if seen else "-"
        return f"{'>' if ch is here else ' '}{ch.name:<11.11}{ch.freq / 1e3:>9.1f}  {tail}"

    def _marks(self) -> None:
        """The > beside the channel the radio is on, without rebuilding the list."""
        if self.view.currentData() != CHANNELS or self.list.count() != len(self.store.channels):
            return
        now = timesync.now()
        for i, ch in enumerate(self.store.channels):
            text = self._channel_line(ch, now)
            if self.list.item(i).text() != text:
                self.list.item(i).setText(text)

    def _fill(self) -> None:
        what = self.view.currentData()
        now = timesync.now()
        self._heard_rows = []
        if what == CHANNELS:
            self.head.setText("CHANNEL, kHz (UPPER SIDEBAND), LAST HEARD, BEST STATION THERE AND ITS SCORE")
            rows = [self._channel_line(ch, now) for ch in self.store.channels]
        elif what == HEARD:
            self.head.setText("STATION, CHANNEL, kHz, SCORE 0 TO 100, HOW LONG AGO. TAP ONE TO CALL IT")
            self._heard_rows = self.store.heard_list()[:300]
            rows = []
            for station, hz, r in self._heard_rows:
                ch = self.store.channel_at(hz, 0)
                name = ch.name if ch else ("NOT NOTED" if not hz else "OFF LIST")
                rows.append(f"{station:<9.9} {name:<11.11}{hz / 1e3:>9.1f} {r.score:>4}  {ago(now - r.when)}")
        else:
            self.head.setText("CALLS, LINKS AND TEXTS SINCE THE PROGRAM STARTED (TIMES IN UTC), NEWEST LAST")
            rows = list(self._lines)
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems(rows)
        if what == CHANNELS and self._shown in self.store.channels:
            self.list.setCurrentRow(self.store.channels.index(self._shown))
        elif what == LOG and rows:
            self.list.scrollToBottom()
        self.list.blockSignals(False)
        for b in (self.change_btn, self.del_btn):
            b.setEnabled(what == CHANNELS)

    # ---- what the operator sees ------------------------------------------------------------------------
    def _show_rx(self) -> None:
        if not self._listen:
            text = ""
        elif self._tx_now():
            text = "TRANSMITTING"
        elif self._reading:
            text = f"READING: {self._reading}"
        elif self.demod.busy:
            text = "ALE TONES..."
        else:
            text = "LISTENING"
        if self.rx.text() != text:
            self.rx.setText(text)

    def _show(self) -> None:
        st, rig = self.station, self.ctx.rig
        ch = self.radio_channel()
        where = ch.name if ch else ""
        p = self._pending
        linked = st.state == ale.LINKED
        if p is not None:
            step = f"LISTENING FIRST ON {p['ch'].name}"
        elif st.sending == "sound":
            step = f"SOUNDING ON {where}"
        elif st.state == ale.CALLING:
            step = f"CALLING {st.peer} ON {where}" if st.sending else f"CALLED {st.peer}: WAITING FOR ITS ANSWER"
        elif st.state == ale.ANSWERING:
            step = f"ANSWERING {st.peer} ON {where}"
        elif linked:
            step = f"LINKED WITH {st.peer} ON {where}"
        elif self.scan_btn.isChecked():
            step = f"SCANNING {len(self.store.channels)} CHANNELS"
        else:
            step = self._outcome or ("LISTENING" if self._listen else "ALE")
        if self.step.text() != step:
            self.step.setText(step)

        n, dwell = len(self.store.channels), self.dwell_s()
        call_s = (ale.scanning_words(n, dwell) + 6) * ale.TRW
        cannot = self._cannot_tune()
        if not st.me and not cannot:
            status = "Set your callsign in SETUP > STATION: it is your ALE address. Until then this page listens."
        elif cannot:
            status = cannot
        elif linked:
            status = (f"The radio stays on {where}. Talk, or send a text in the box under the list. END LINK tells "
                      f"{st.peer} and goes back to listening.")
        elif st.state != ale.IDLE or p is not None:
            status = ("A call: your station calls, the other answers, yours acknowledges. Three short "
                      "transmissions by themselves.")
        else:
            freq = f"{rig.state.freq / 1e3:.1f} kHz {rig.state.mode.value if rig.state.mode else ''}".strip()
            on = f"on {where}" if ch else "not on a channel of the list"
            status = (f"Radio: {freq}, {on}. SCAN stays {dwell:g} s on each of {n} channels; a call lasts "
                      f"{call_s:.0f} s so that a scanning station comes past while it is going out.")
        if self.status.text() != status:
            self.status.setText(status)

        self.acts.setCurrentIndex(0 if st.state == ale.IDLE and p is None else 1)
        self.end_btn.setText("END LINK" if linked else "GIVE UP THE CALL")
        self.link_row.setVisible(linked)
        self.about.setVisible(not linked)
        self.scan_btn.setText("SCANNING: STOP" if self.scan_btn.isChecked() else "SCAN")
        self.answer_btn.setText("ANSWER CALLS: ON" if self.answer_btn.isChecked() else "ANSWER CALLS: OFF")
        self._marks()
