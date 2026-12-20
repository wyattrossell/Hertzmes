"""CW panel of the DIGI page: Morse decoded as it is heard and sent from the keyboard.

The waterfall above picks the signal (a tap puts the decoder on it). Underneath, the running
copy; then one-tap phrases; then a line for anything else with SEND beside it. The contact
in progress (callsign, reports sent and received) sits on the right and goes to the log
through the usual check-and-save window.

Sending is the tone on the sound card into a radio in USB or DATA mode, keyed through the
rig manager like every other mode, so the TX watchdog applies; free text goes through the
armed protection first, and the station's own identification always goes in clear. The
received audio goes to the decoder untouched, and, with HEAR on, to the computer's speaker
as well (where the NR switch may take the noise out of it)."""

from __future__ import annotations

import re
import threading

from PySide6.QtCore import Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from .. import cw, secure
from ..dsp import FS
from ..logbook import Qso
from ..rig import Mode
from .widgets import TouchCombo, button, label, restyle

SPEEDS = (10, 13, 15, 18, 20, 22, 25, 28, 30, 35)
SEND_LABEL = {"clear": "SEND", "sign": "SEND SIGNED", "encrypt": "SEND ENCRYPTED"}
# the phrases on the buttons: {call} the other station, {me} this station, {rst} the report sent
PHRASES = [("CQ", "CQ CQ CQ DE {me} {me} {me} K"),
           ("ANSWER", "{call} DE {me} {me} K"),
           ("REPORT", "{call} DE {me} TNX FER CALL UR RST {rst} {rst} <BK>"),
           ("TU 73", "{call} TU 73 DE {me} <SK>"),
           ("QRZ?", "QRZ? DE {me} K"),
           ("AGN?", "AGN? AGN?"),
           ("MY CALL", "{me}"),
           ("QRL?", "QRL?")]
CALLSIGN = re.compile(r"^(?=.*\d)(?=.*[A-Z])[A-Z0-9]{1,3}\d[A-Z0-9]{0,4}[A-Z](/[A-Z0-9]{1,4})?$")


def looks_like_call(word: str) -> bool:
    w = word.strip().upper()
    return 3 <= len(w) <= 12 and bool(CALLSIGN.match(w)) and w not in ("5NN", "599", "73", "88")


class CwPanel(QWidget):
    heard = Signal(str)                      # newly decoded text, from the audio thread

    bandwidth = 120.0                        # what the waterfall's marker spans

    def __init__(self, page):
        super().__init__()
        self.page, self.ctx = page, page.ctx
        self._lock = threading.Lock()
        self.dec = cw.Decoder(tone_hz=page.freq)
        self._tail = ""                      # the last words heard, for spotting "DE <callsign>"

        self.rx_view = QPlainTextEdit()
        self.rx_view.setReadOnly(True)
        self.rx_view.setMaximumBlockCount(400)
        self.rx_view.setPlaceholderText("Morse heard appears here. Tap a signal on the waterfall to put the "
                                        "decoder on it; double-tap a callsign here to take it for the contact.")
        self.rx_view.mouseDoubleClickEvent = self._take_word

        # the contact in progress
        self.call = QLineEdit()
        self.call.setPlaceholderText("CALL")
        self.call.setMaxLength(12)
        self.rst_s = QLineEdit("599")
        self.rst_s.setMaxLength(3)
        self.rst_r = QLineEdit("599")
        self.rst_r.setMaxLength(3)
        self.log_btn = button("LOG", "primary", on_click=self.log_contact)
        side = QGridLayout()
        side.setSpacing(4)
        side.addWidget(label("CALL", "caption"), 0, 0, 1, 2)
        side.addWidget(self.call, 1, 0, 1, 2)
        side.addWidget(label("SENT", "caption"), 2, 0)
        side.addWidget(label("RCVD", "caption"), 2, 1)
        side.addWidget(self.rst_s, 3, 0)
        side.addWidget(self.rst_r, 3, 1)
        side.addWidget(self.log_btn, 4, 0, 1, 2)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(150)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(self.rx_view, 1)
        top.addWidget(sw)

        # one-tap phrases
        phrases = QHBoxLayout()
        phrases.setSpacing(4)
        self.phrase_btns = {}
        for name, text in PHRASES:
            b = button(name, "seg", on_click=lambda _=False, t=text: self.phrase(t))
            phrases.addWidget(b)
            self.phrase_btns[name] = b

        # anything else, with SEND to the right of it
        self.text = QLineEdit()
        self.text.setPlaceholderText("Text to send in Morse")
        self.text.returnPressed.connect(self.send)
        self.send_btn = button("SEND", "primary", on_click=self.send)
        self.send_btn.setMinimumWidth(120)
        self.speed = TouchCombo()
        for w in SPEEDS:
            self.speed.addItem(f"{w} WPM", w)
        if not self.speed.select_data(int(self.ctx.settings.get("cw_wpm") or 20)):
            self.speed.select_data(20)
        self.speed.setFixedWidth(96)
        self.speed.activated.connect(lambda _: self.ctx.settings.set("cw_wpm", int(self.speed.currentData())))
        self.hear_btn = button("HEAR", checkable=True)
        self.hear_btn.setFixedWidth(70)
        self.hear_btn.toggled.connect(self._hear)
        self.nr_btn = self.ctx.nr_button()
        self.nr_btn.setFixedWidth(52)
        self.stop_btn = button("STOP", "danger", on_click=page.stop_tx)
        self.stop_btn.setFixedWidth(70)
        txrow = QHBoxLayout()
        txrow.setSpacing(4)
        txrow.addWidget(self.text, 1)
        txrow.addWidget(self.send_btn)
        txrow.addWidget(self.speed)
        txrow.addWidget(self.hear_btn)
        txrow.addWidget(self.nr_btn)
        txrow.addWidget(self.stop_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(top, 1)
        lay.addLayout(phrases)
        lay.addLayout(txrow)

        self.heard.connect(self._heard)
        self.ctx.protectionChanged.connect(self._protection)
        self.ctx.voice.error.connect(lambda _t: self.hear_btn.setChecked(False))
        self._protection()

    # ---- what the DIGI page asks of a panel ------------------------------------------------
    def activate(self, mode: str) -> None:
        self.set_freq(self.page.freq)
        if self.ctx.settings.get("cw_hear"):
            self.hear_btn.setChecked(True)

    def deactivate(self) -> None:
        self.hear_btn.blockSignals(True)
        self.hear_btn.setChecked(False)
        self.hear_btn.blockSignals(False)
        self.ctx.voice.monitor(self.ctx.audio, False)

    def resume(self) -> None:
        if self.ctx.settings.get("cw_hear") and not self.ctx.voice.monitoring:
            self._hear(True)

    def set_freq(self, hz: float) -> None:
        """A new signal: the decoder starts again on its tone."""
        with self._lock:
            self.dec = cw.Decoder(tone_hz=float(hz))

    def sink(self, block) -> None:           # audio thread: the audio exactly as it came
        with self._lock:
            text = self.dec.feed(block)
        if text:
            self.heard.emit(text)

    def status(self, peak_db: float) -> str:
        d = self.dec
        locked = f"{d.wpm:.0f} WPM" if getattr(d, "locked", False) and d.wpm else "------"
        return f"{locked}  IN {peak_db:+4.0f} dB"

    def tx_changed(self, active: bool) -> None:
        self.send_btn.setEnabled(not active)
        for b in self.phrase_btns.values():
            b.setEnabled(not active)

    # ---- hearing ------------------------------------------------------------------------------
    def _hear(self, on: bool) -> None:
        if self.page.isVisible() or not on:
            self.ctx.settings.set("cw_hear", bool(on))
        p = self.ctx.rig.preset if self.ctx.rig.connected else None
        ok = self.ctx.voice.monitor(self.ctx.audio, on, radio_out=p.audio_out if p else "",
                                    speaker=self.ctx.own_sound("out"))
        if on and not ok:
            self.hear_btn.setChecked(False)

    # ---- receive -------------------------------------------------------------------------------
    def write(self, text: str) -> None:
        cur = self.rx_view.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertText(text)
        self.rx_view.setTextCursor(cur)
        self.rx_view.ensureCursorVisible()

    def write_line(self, text: str) -> None:
        body = self.rx_view.toPlainText()
        self.write(("" if not body or body.endswith("\n") else "\n") + text + "\n")

    def _heard(self, text: str) -> None:
        self.write(text)
        # "DE K1ABC": a station saying who it is. Offered for the contact if none is set yet.
        self._tail = (self._tail + text)[-80:]
        m = re.search(r"\bDE\s+([A-Z0-9/]{3,12})\s", self._tail.upper())
        if m and looks_like_call(m.group(1)) and not self.call.text().strip():
            mine = (self.ctx.settings.get("callsign") or "").upper()
            if m.group(1) != mine:
                self.call.setText(m.group(1))

    def _take_word(self, event) -> None:
        cur = self.rx_view.cursorForPosition(event.position().toPoint())
        cur.select(QTextCursor.WordUnderCursor)
        word = cur.selectedText().strip().upper()
        if looks_like_call(word):
            self.call.setText(word)

    # ---- transmit ------------------------------------------------------------------------------
    def _protection(self) -> None:
        mode = self.ctx.protect
        self.send_btn.setText(SEND_LABEL[mode])
        self.send_btn.setProperty("kind", "enc" if mode == "encrypt" else "primary")
        restyle(self.send_btn)

    def _key(self, text: str) -> bool:
        wpm = int(self.speed.currentData())
        audio = cw.encode(text, wpm=wpm, tone_hz=float(self.page.freq), amplitude=self.page.amplitude())
        rig = self.ctx.rig
        if rig.connected and rig.keys_cw and rig.state.mode in (Mode.CW, Mode.CWR):
            # the radio is in CW mode and has a keyer of its own: real Morse, keyed by the radio
            # itself, not a tone through the sound card (which needs USB or a data mode)
            rig.send_cw(text, wpm, len(audio) / FS)
            return True
        if self.page.keyer_only():
            self.ctx.error("This radio sends Morse only from its own CW mode: as a tone it puts out the first "
                           "element and nothing more. Tap CW again and choose a band (or put the radio in CW "
                           "mode on the RIG page), then send.")
            return False
        return self.page.transmit(audio)

    def phrase(self, template: str) -> None:
        """A phrase: callsigns and reports filled in, always sent in clear (it identifies the station)."""
        me = (self.ctx.settings.get("callsign") or "").upper()
        if not me:
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return
        call = self.call.text().strip().upper()
        if "{call}" in template and not call:
            self.ctx.error("Fill in the other station's callsign first (or double-tap it in the copy).")
            return
        text = template.format(me=me, call=call, rst=(self.rst_s.text().strip() or "599").replace("9", "N"))
        if self._key(text):
            self.write_line(f"[TX] {text}")

    def send(self) -> None:
        text = self.text.text().strip().upper()
        if not text:
            return
        try:
            payload = self.ctx.protect_text(text)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return
        tag = {"encrypt": " ENCRYPTED", "sign": " SIGNED"}.get(self.ctx.protect, "")
        if self._key(payload.upper()):
            self.write_line(f"[TX{tag}] {text}")
            self.text.clear()

    # ---- the contact -----------------------------------------------------------------------------
    def log_contact(self) -> None:
        """To the log through the check-and-save window: nothing is logged without it."""
        call = self.call.text().strip().upper()
        rig = self.ctx.rig.state.freq
        freq = rig + int(self.page.freq) if rig else 0
        self.ctx.logger.propose(Qso(call, freq, "CW", self.rst_s.text().strip() or "599",
                                    self.rst_r.text().strip() or "599"), "LOG CW CONTACT")
        self.call.clear()
        self._tail = ""
