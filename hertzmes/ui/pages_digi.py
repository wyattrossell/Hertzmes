"""DIGI page: waterfall plus FT8/FT4, JS8 and the PSK31/RTTY keyboard modes."""

from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QTextCursor
from PySide6.QtWidgets import (QButtonGroup, QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QSizePolicy, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import digifreq, secure, simband, timesync, txlevel
from ..rig import Mode
from ..dsp import FS, vox_lead
from ..ft8 import codec, decoder
from ..logbook import Qso
from ..ft8.qso import STATE_NAMES, Sequencer, base_call, parse
from ..modem import psk31, rtty
from .waterfall import Waterfall
from .widgets import TouchCombo, button, label, restyle, touch_scroll

MODES = ["FT8", "FT4", "JS8", "CW", "PSK31", "RTTY", "SSTV", "PKT"]
FIXED_TONE_MODES = ("SSTV", "PKT")          # nothing to tune on the waterfall
LOW_TONE_MODES = ("FT8", "FT4", "JS8")     # frequency names the lowest tone, not the centre
SEND_LABEL = {"clear": "SEND", "sign": "SEND SIGNED", "encrypt": "SEND ENCRYPTED"}
KEYBOARD = {
    "PSK31": (psk31.Psk31Rx, psk31.modulate, psk31.BANDWIDTH),
    "RTTY": (rtty.RttyRx, rtty.modulate, rtty.BANDWIDTH),
}


# ==========================================================================
class KeyboardPanel(QWidget):
    """Type-and-read operation for PSK31 and RTTY."""

    rxText = Signal(str)             # emitted from the audio thread

    def __init__(self, page):
        super().__init__()
        self.page, self.ctx = page, page.ctx
        self.mode = "PSK31"
        self.rx = psk31.Psk31Rx(page.freq)
        self._lock = threading.Lock()
        self._line = ""

        self.afc = button("AFC", checkable=True)
        self.afc.setChecked(True)
        self.afc.toggled.connect(lambda on: setattr(self.rx, "afc", on))
        self.sql = button("SQUELCH", checkable=True)
        self.sql.setChecked(True)
        self.sql.toggled.connect(lambda on: setattr(self.rx, "squelch", on))
        self.rev = button("REVERSE", checkable=True)
        self.rev.toggled.connect(lambda on: setattr(self.rx, "reverse", on))

        self.rx_view = QPlainTextEdit()
        self.rx_view.setReadOnly(True)
        self.rx_view.setMaximumBlockCount(600)
        self.rx_view.setPlaceholderText("Received text appears here. Tap a signal on the "
                                        "waterfall to tune it.")
        self.tx_edit = QLineEdit()
        self.tx_edit.setPlaceholderText("Message to send")
        self.tx_edit.returnPressed.connect(self.send)
        self.send_btn = button("SEND", "primary", on_click=self.send)
        self.send_btn.setMinimumWidth(170)
        txrow = QHBoxLayout()
        txrow.setSpacing(6)
        txrow.addWidget(self.tx_edit, 1)
        txrow.addWidget(self.send_btn)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CQ", on_click=lambda: self.macro(
            "CQ CQ CQ de {call} {call} {call} pse k")))
        row.addWidget(button("ID", on_click=lambda: self.macro("de {call} {grid}")))
        row.addWidget(button("73", on_click=lambda: self.macro("73 de {call} sk")))
        row.addWidget(button("LOG", on_click=self.log_contact))
        row.addWidget(button("TUNE", on_click=self.tune))
        row.addWidget(self.afc)
        row.addWidget(self.sql)
        row.addWidget(self.rev)
        row.addWidget(button("CLEAR", on_click=self.rx_view.clear))
        self.stop_btn = button("STOP TX", "danger", on_click=page.stop_tx)
        row.addWidget(self.stop_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.rx_view, 1)
        lay.addLayout(txrow)
        lay.addLayout(row)

        self.rxText.connect(self._append_rx)
        self.ctx.protectionChanged.connect(self._protection)
        self._protection()

    # ---- mode ----------------------------------------------------------------
    def activate(self, mode: str) -> None:
        self.mode = mode
        rx_cls, self._modulate, self.bandwidth = KEYBOARD[mode]
        with self._lock:
            self.rx = rx_cls(self.page.freq)
            self.rx.afc = self.afc.isChecked()
            self.rx.squelch = self.sql.isChecked()
            self.rx.reverse = self.rev.isChecked()
        self.afc.setVisible(mode == "PSK31")
        self.rev.setVisible(mode == "RTTY")
        self._line = ""

    def deactivate(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def set_freq(self, hz: float) -> None:
        with self._lock:
            self.rx.set_freq(hz)

    def sink(self, block) -> None:               # audio thread
        with self._lock:
            text = self.rx.feed(block)
        if text:
            self.rxText.emit(text)

    def status(self, peak_db: float) -> str:
        state = "SIGNAL" if self.rx.dcd else "------"
        afc = f"  AFC {self.rx.offset:+.1f}" if self.mode == "PSK31" else ""
        return f"{state}  IN {peak_db:+4.0f} dB{afc}"

    # ---- receive --------------------------------------------------------------
    def write(self, text: str) -> None:
        cur = self.rx_view.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertText(text)
        self.rx_view.setTextCursor(cur)
        self.rx_view.ensureCursorVisible()

    def write_line(self, text: str) -> None:
        body = self.rx_view.toPlainText()
        self.write(("" if not body or body.endswith("\n") else "\n") + text + "\n")

    def _append_rx(self, text: str) -> None:
        self.write(text)
        self._line += text
        while "\n" in self._line:
            line, self._line = self._line.split("\n", 1)
            finding = self.ctx.inspect(line)
            if finding:
                self._report(finding)
        self._line = self._line[-2000:]

    def _report(self, f: secure.Finding) -> None:
        if f.opened:
            when = time.strftime("%H:%MZ", time.gmtime(f.opened.timestamp))
            tag = "DECRYPTED" if f.kind == "decrypted" else "AUTHENTIC"
            stale = "  ** OUTSIDE 15 MIN WINDOW: POSSIBLE REPLAY **" if f.opened.stale else ""
            self.write(f">> {tag} [{f.opened.key_name} {when}]{stale}: {f.text}\n")
        else:
            self.write(f">> {f.text.upper() if f.kind == 'failed' else f.text}\n")

    # ---- transmit ---------------------------------------------------------------
    def _protection(self) -> None:
        mode = self.ctx.protect
        self.send_btn.setText(SEND_LABEL[mode])
        self.send_btn.setProperty("kind", "enc" if mode == "encrypt" else "primary")
        restyle(self.send_btn)

    def _wave(self, text: str):
        kw = {"reverse": self.rev.isChecked()} if self.mode == "RTTY" else {}
        return self._modulate("\n" + text + "\n", self.page.freq, self.page.amplitude(), **kw)

    def send(self) -> None:
        text = self.tx_edit.text().strip()
        if not text:
            return
        try:
            payload = self.ctx.protect_text(text)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return
        mode, key = self.ctx.protect, self.ctx.protect_key
        if mode == "encrypt":
            # lower case is far shorter in Varicode; RTTY is upper case only anyway
            payload = payload.lower()
            shown = f"[TX ENCRYPTED {key}] {text}"
        elif mode == "sign":
            shown = f"[TX SIGNED {key}] {text}"
        else:
            shown = f"[TX] {text}"
        if self.page.transmit(self._wave(payload), kind=self.mode):
            self.write_line(shown)
            self.tx_edit.clear()

    def macro(self, template: str) -> None:
        """Station identification is always sent in clear, whatever protection is armed."""
        call = self.ctx.settings.get("callsign")
        if not call:
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return
        text = template.format(call=call, grid=self.ctx.settings.get("grid")).strip()
        if self.page.transmit(self._wave(text), kind=self.mode):
            self.write_line(f"[TX] {text}")

    def log_contact(self) -> None:
        """Open the log form for the contact in progress (the operator fills in the call)."""
        freq = self.ctx.rig.state.freq + (int(self.page.freq) if self.ctx.rig.state.freq else 0)
        self.ctx.logger.propose(Qso("", freq, self.mode, "599", "599"), f"LOG {self.mode} CONTACT")

    def tune(self) -> None:
        if self.page.transmit(psk31.tone(self.page.freq, 5.0, self.page.amplitude())):      # a plain tone: any radio
            self.write_line("[TUNE 5 s]")

    def tx_changed(self, active: bool) -> None:
        self.send_btn.setEnabled(not active)


# ==========================================================================
TX_LEVELS = (2, 5, 10, 15, 20, 25, 30, 35, 40, 50, 60, 70, 80, 90, 100)   # the auto level moves in txlevel.LEVELS
FOLLOW_AFTER_S = 20.0        # a decode list goes back to following its newest line this long after a press


class SlotClock(QWidget):
    """Thin bar showing progress through the current transmit/receive period."""

    def __init__(self, colors: dict):
        super().__init__()
        self.colors = colors
        self.frac, self.tx, self.text = 0.0, False, ""
        self.setFixedHeight(20)

    def set(self, frac: float, tx: bool, text: str) -> None:
        self.frac, self.tx, self.text = frac, tx, text
        self.update()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(c["panel2"]))
        p.fillRect(QRectF(0, 0, self.width() * self.frac, self.height()),
                   QColor(c["tx"] if self.tx else c["sel"]))
        f = QFont("Consolas")
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#000000" if self.tx and self.frac > 0.5 else c["text"]))
        p.drawText(self.rect(), Qt.AlignCenter, self.text)


class SlotPanel(QWidget):
    """FT8 / FT4: timed periods, a list of decodes, and automatic contact sequencing."""

    decoded = Signal(object, int)            # list[Decode], slot index (from worker thread)

    DECODE_LEAD = {"FT8": 1.4, "FT4": 1.3}   # start decoding this long before the period ends
    TX_LATEST = {"FT8": 1.2, "FT4": 0.7}     # latest start that the far end can still decode

    def __init__(self, page):
        super().__init__()
        self.page, self.ctx = page, page.ctx
        self.proto = codec.FT8
        self.hashes = codec.CallHash()
        self.seq = Sequencer("", "")
        self.tx_parity = 0
        self._decoded_idx = -1
        self._tx_idx = -1
        self._decoding = False
        self._logged = 0
        self._pending_sent = False

        self.list = QListWidget()
        self.list.setObjectName("decodes")       # compact monospace rows (see theme.py)
        touch_scroll(self.list)
        self.list.currentItemChanged.connect(lambda *_: self._row_changed())
        self._list_touched = 0.0                 # when the operator last pressed in the list
        self.list.pressed.connect(lambda *_: setattr(self, "_list_touched", time.monotonic()))
        self.list.itemDoubleClicked.connect(self._row_double)

        self.dx_lbl = label("--", "value")
        self.state_lbl = label("", "status")
        self.next_lbl = label("", "note")
        self.next_lbl.setWordWrap(True)
        # with a station selected this line says who it is; a tap on it opens the full entry
        self.next_lbl.mousePressEvent = lambda _e: self._open_card()
        self.ctx.callbook.result.connect(lambda *_: self._update())
        self.ctx.nicknamesChanged.connect(self._update)
        self.clock = SlotClock(self.ctx.colors)
        self.answer_btn = button("ANSWER", "primary", on_click=self.answer_selected)
        self.cq_btn = button("CALL CQ", on_click=self.call_cq)
        self.tx_btn = button("TX OFF", checkable=True)
        self.tx_btn.toggled.connect(self._tx_toggled)
        self.halt_btn = button("HALT", "danger", on_click=self.halt)
        side = QVBoxLayout()
        side.setSpacing(6)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self.clock)
        side.addWidget(self.dx_lbl)
        side.addWidget(self.state_lbl)
        side.addWidget(self.next_lbl, 1)
        r1 = QHBoxLayout()
        r1.setSpacing(6)
        r1.addWidget(self.answer_btn)
        r1.addWidget(self.cq_btn)
        side.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(6)
        r2.addWidget(self.tx_btn)
        r2.addWidget(self.halt_btn)
        side.addLayout(r2)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(236)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(self.list, 1)
        lay.addWidget(sw)

        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        self.decoded.connect(self._on_decoded)

    # ---- mode -----------------------------------------------------------------
    def activate(self, mode: str) -> None:
        self.proto = codec.PROTOCOLS[mode]
        self.bandwidth = self.proto.bandwidth
        self.seq = Sequencer(self._mycall(), self.ctx.settings.get("grid"))
        self._logged = 0
        self.list.clear()
        self._decoded_idx = self._tx_idx = -1
        self.tx_btn.setChecked(False)
        self.timer.start()
        self._update()

    def deactivate(self) -> None:
        self.timer.stop()
        self.tx_btn.setChecked(False)
        self.seq.halt()

    def resume(self) -> None:
        self.timer.start()

    def set_freq(self, hz: float) -> None:
        pass

    def sink(self, block) -> None:
        pass                                     # slot modes decode from the engine's capture buffer

    def status(self, peak_db: float) -> str:
        return f"IN {peak_db:+4.0f} dB   TX {self.page.freq:.0f} Hz"

    def tx_changed(self, active: bool) -> None:
        if not active and self._pending_sent:
            self._pending_sent = False
            self.seq.sent()
            self._after_change()

    def _mycall(self) -> str:
        return (self.ctx.settings.get("callsign") or "").upper()

    # ---- operator actions -------------------------------------------------------
    def _ready(self) -> bool:
        if not self._mycall():
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return False
        self.seq.mycall, self.seq.mygrid = self._mycall(), self.ctx.settings.get("grid")
        return True

    def _slot_now(self) -> tuple[int, float]:
        now = timesync.now()
        idx = math.floor(now / self.proto.slot)
        return idx, now - idx * self.proto.slot

    def call_cq(self) -> None:
        if not self._ready():
            return
        self.seq.call_cq()
        self.tx_parity = (self._slot_now()[0] + 1) % 2
        self.tx_btn.setChecked(True)
        self._update()

    def answer_selected(self) -> None:
        item = self.list.currentItem()
        data = item.data(Qt.UserRole) if item else None
        if not data:
            self.ctx.error("Select a decoded station first.")
            return
        if not self._ready():
            return
        d, idx = data
        p = parse(d.text)
        if p is None or base_call(p.de) == base_call(self._mycall()):
            self.ctx.error("That message has no callsign to answer.")
            return
        grid = p.extra if len(p.extra) == 4 and p.extra[:2].isalpha() and p.extra != "RR73" else ""
        self.seq.answer(p.de, grid, d.snr)
        self.seq.heard(d.text, d.snr)            # if they were already calling us, skip ahead
        self.tx_parity = (idx + 1) % 2           # transmit in the periods they listen
        self.page.set_freq(d.freq)
        self.tx_btn.setChecked(True)
        self._update()

    def _row_double(self, item) -> None:
        """A double tap or double click on a decoded station answers it: the same as selecting it and
        pressing ANSWER, so transmitting starts in the next period that station listens in. A line that
        is not a decode (a slot heading, our own transmissions) does nothing."""
        if item is not None and item.data(Qt.UserRole):
            self.list.setCurrentItem(item)
            self.answer_selected()

    def halt(self) -> None:
        self.tx_btn.setChecked(False)
        self.seq.halt()
        self._pending_sent = False
        self.page.stop_tx()
        self._update()

    def _tx_toggled(self, on: bool) -> None:
        self.tx_btn.setText("TX ENABLED" if on else "TX OFF")
        self._update()

    # ---- timing --------------------------------------------------------------------
    def tick(self) -> None:
        audio = self.ctx.audio
        idx, t_in = self._slot_now()
        slot, name = self.proto.slot, self.proto.name
        txing = audio.tx_active or self.page.tx_pending
        self.clock.set(t_in / slot, txing, f"{'TX' if txing else 'RX'}  {t_in:4.1f} / {slot:g} s")
        if not audio.running:
            return
        if (idx != self._decoded_idx and t_in >= slot - self.DECODE_LEAD[name]
                and not self._decoding):
            self._decoded_idx = idx
            if idx != self._tx_idx:              # nothing to hear in our own transmit period
                # the capture buffer is stamped with the computer's clock
                samples = audio.capture(idx * slot - timesync.clock.offset, slot)
                self._decoding = True
                threading.Thread(target=self._decode, args=(samples, idx, self.proto),
                                 daemon=True).start()
        if (self.tx_btn.isChecked() and self.seq.active and idx % 2 == self.tx_parity
                and idx != self._tx_idx and not self._decoding and not txing
                and t_in < self.TX_LATEST[name]):
            text = self.seq.next_tx()
            if text:
                self._transmit(text, idx, t_in)

    def _decode(self, samples, idx, proto) -> None:      # worker thread
        try:
            result = decoder.decode(samples, proto, self.hashes)
        except Exception as e:
            self.ctx.audio.error.emit(f"decoder error: {e!r}")
            result = []
        self.decoded.emit(result, idx)

    def _transmit(self, text: str, idx: int, t_in: float) -> None:
        try:
            try:
                wave = codec.modulate(text, self.page.freq, self.proto, self.page.amplitude(),
                                      self.hashes)
            except codec.MessageError:
                # A callsign that does not fit the standard format (special-event calls,
                # long suffixes) leaves no room for the grid: send the message without it.
                words = text.split()
                if len(words) != 3 or not (len(words[2]) == 4 and words[2][:2].isalpha()
                                           and words[2][2:].isdigit()):
                    raise
                text = " ".join(words[:2])
                wave = codec.modulate(text, self.page.freq, self.proto, self.page.amplitude(),
                                      self.hashes)
        except codec.MessageError as e:
            self.ctx.error(f"Cannot send '{text}': {e}")
            self.halt()
            return
        lead = max(250, int((self.proto.tx_delay - t_in) * 1000))
        self._tx_idx = idx
        if not self.page.transmit(wave, lead_ms=lead):
            self.tx_btn.setChecked(False)
            return
        self._pending_sent = True
        if self.ctx.audio.sim and hasattr(self.ctx.audio.scene, "user_sent"):
            self.ctx.audio.scene.user_sent(text)
        self._add_row(f" TX          {text}", self.ctx.colors["tx"])
        self._update()

    # ---- decodes ---------------------------------------------------------------------
    def _add_row(self, text: str, color: str | None = None, data=None, bold: bool = False):
        item = QListWidgetItem(text)
        if color:
            item.setForeground(QColor(color))
        if bold:
            f = item.font()
            f.setBold(True)
            item.setFont(f)
        if data is not None:
            item.setData(Qt.UserRole, data)
        else:
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        # The list follows the newest line. It holds still only while the operator is reading further up:
        # scrolled away from the end AND a press in the list within the last FOLLOW_AFTER_S. (It used to stop
        # for good once any station had been tapped.)
        bar = self.list.verticalScrollBar()
        at_end = (bar.value() >= bar.maximum() - 2
                  or time.monotonic() - self._list_touched > FOLLOW_AFTER_S)
        self.list.addItem(item)
        while self.list.count() > 400:
            self.list.takeItem(0)
        if at_end:
            self.list.scrollToBottom()

    def _on_decoded(self, decodes, idx: int) -> None:
        self._decoding = False
        if idx != self._decoded_idx and not decodes:
            return
        self.ctx.time.note_dts([d.dt for d in decodes])
        c = self.ctx.colors
        stamp = time.strftime("%H:%M:%S", time.gmtime(idx * self.proto.slot))
        self._add_row(f"---- {stamp}  {len(decodes)} decoded ----", c["dim"])
        me = base_call(self._mycall())
        for d in decodes:
            p = parse(d.text)
            to_me = bool(p and me and base_call(p.to) == me)
            color = c["ok"] if to_me else (c["accent"] if p and p.is_cq else None)
            # the operator's nickname for the sender follows the decode (it is not part of it)
            who = self.ctx.nicknames.tag(p.de) if p and p.de else ""
            self._add_row(f"{d.snr:+03d} {d.dt:+4.1f} {d.freq:4.0f}  {d.text}{who}", color, (d, idx),
                          bold=to_me)
            self.seq.heard(d.text, d.snr)
            if p and p.de:                       # every station heard goes to the PROP and GRID maps;
                # a locator in the message places it, otherwise the last one it was heard with does
                self.ctx.heard.add(p.de, p.extra, d.snr, self.ctx.rig.state.freq, self.proto.name,
                                   timesync.now())
        self._after_change()

    def _after_change(self) -> None:
        while self._logged < len(self.seq.completed):
            q = self.seq.completed[self._logged]
            self._logged += 1
            freq = self.ctx.rig.state.freq + int(self.page.freq)
            self._add_row(f" COMPLETE    {q.call} {q.grid}  sent {q.sent}  rcvd {q.rcvd}",
                          self.ctx.colors["ok"], bold=True)
            # nothing is stored until the operator has checked it
            self.ctx.logger.propose(Qso(q.call, freq, self.proto.name, q.sent, q.rcvd, q.grid))
        if not self.seq.active and self.tx_btn.isChecked():
            self.tx_btn.setChecked(False)
        self._update()

    def _selected_call(self) -> str:
        """The station that sent the decode selected in the list ("" if none)."""
        item = self.list.currentItem()
        data = item.data(Qt.UserRole) if item else None
        p = parse(data[0].text) if data else None
        call = p.de.strip("<>") if p and p.de else ""
        return call if any(ch.isdigit() for ch in call) else ""

    def _row_changed(self) -> None:
        call = self._selected_call()
        if call:                                 # tapping a station looks it up (if a callbook is set up)
            self.ctx.callbook.request(call)
        self._update()

    def _open_card(self) -> None:
        call = self._selected_call()
        if call:                                 # the card is also where a nickname is given
            self.ctx.callbook.show(self.window(), call)

    def _update(self) -> None:
        self.dx_lbl.setText(self.seq.dx_call or "--")
        self.state_lbl.setText(STATE_NAMES[self.seq.state])
        nxt = self.seq.next_tx()
        call = self._selected_call()
        who = self.ctx.callbook.summary(call) if call else ""
        uses = self.ctx.lotw_text(call) if call else ""
        named = self.ctx.nicknames.named(call) if call else ""
        if nxt and self.tx_btn.isChecked():
            self.next_lbl.setText(f"NEXT TX ({'even' if self.tx_parity == 0 else 'odd'}):\n{nxt}")
        elif nxt:
            self.next_lbl.setText(f"READY (TX is off):\n{nxt}")
        elif who:
            self.next_lbl.setText(f"{named}: {who}" + (f"\n{uses[:1].upper()}{uses[1:]}." if uses else "")
                                  + "\nTap here for the full entry.")
        elif uses:                               # no callbook set up, but ARRL's list says this much
            self.next_lbl.setText(f"{named}: {uses}.\nTap here to give a nickname.")
        elif call:
            self.next_lbl.setText(f"{named}\nTap here for the station card and its nickname.")
        else:
            self.next_lbl.setText("Select a station and tap ANSWER, or CALL CQ.")
        self.answer_btn.setEnabled(bool(self.list.currentItem()
                                        and self.list.currentItem().data(Qt.UserRole)))


# ==========================================================================
class DigiTune(QDialog):
    """The usual frequency of the mode showing, band by band. Tapping one tunes the radio and closes the
    window. Opened by tapping the mode's own button a second time."""

    def __init__(self, page):
        super().__init__(page, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, mode = page, page.mode
        rig = page.ctx.rig
        here = digifreq.nearest_band(mode, rig.state.freq if rig.connected else 0)
        self.band_btns = {}
        g = QGridLayout()
        g.setSpacing(6)
        for i, band in enumerate(digifreq.bands(mode)):
            hz = digifreq.dial(mode, band, page._pitch(mode))
            b = button(f"{band}   {hz / 1e6:.4f}", "primary" if band == here else "",
                       on_click=lambda _=False, band=band: self._go(band))
            self.band_btns[band] = b
            g.addWidget(b, i // 3, i % 3)
        words = ("These are the usual dial frequencies (upper sideband; the radio's data mode is chosen when it "
                 "has one). The band the radio is on, or the nearest, is marked.")
        if mode in digifreq.TONE_MODES and page.keyer_only():
            words = ("These are the usual calling frequencies. This radio keys Morse itself, so it is put in its "
                     "CW mode. The band the radio is on, or the nearest, is marked.")
        elif mode in digifreq.TONE_MODES:
            words += (f" Morse goes out here as a {page.freq:.0f} Hz tone, so the dial is set that much below "
                      "the calling frequency.")
        note = label(words, "note")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label(f"TUNE THE RADIO FOR {mode}", "title"))
        lay.addLayout(g)
        lay.addWidget(note)
        lay.addWidget(button("CLOSE", on_click=self.reject))
        win = page.window()
        self.setMinimumWidth(min(560, win.width() - 60) if win else 560)

    def _go(self, band: str) -> None:
        if self.page.tune_band(band):
            self.accept()


# ==========================================================================
class DigiPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        mode = ctx.settings.get("digi_mode")
        self.mode = mode if mode in MODES else "FT8"
        self.freq = 1000.0
        self._keyed = False
        self.tx_pending = False
        self._rows = 0
        self._tx_t0 = 0.0
        self._split_told = -1e9
        self._reminded = ""                      # the radio whose notes have been shown this connection
        self._doubt_told = set()                 # kinds of signal this radio was cautioned about, this connection

        self.wf = Waterfall(ctx.colors, ctx.settings.get("theme"))
        self.wf.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.wf.freqPicked.connect(self._picked)

        self.mode_btns = {}
        group = QButtonGroup(self)
        ctl = QHBoxLayout()
        ctl.setSpacing(6)
        for m in MODES:
            b = button(m, "seg", checkable=True)
            b.setFixedWidth(46)                  # eight of them have to fit a 7-inch screen
            b.clicked.connect(lambda _=False, m=m: self._mode_tapped(m))
            group.addButton(b)
            self.mode_btns[m] = b
            ctl.addWidget(b)
        self.freq_lbl = label("", "value")
        self.freq_lbl.setMinimumWidth(84)
        ctl.addWidget(self.freq_lbl)
        self.freq_widgets = [self.freq_lbl]      # hidden in modes with fixed tones (SSTV)
        for text, step in (("-", -1), ("+", 1)):
            b = button(text, on_click=lambda _=False, s=step: self.set_freq(self.freq + s * self._step()))
            b.setFixedWidth(46)
            ctl.addWidget(b)
            self.freq_widgets.append(b)
        # input level and transmit tone. It sits in the bottom line, beside the audio devices: in the
        # row of mode buttons it made the page 877 px wide as soon as audio was running, which a
        # 7-inch screen does not have (found 2026-12-03; it had been so since the eighth mode button)
        self.sig_lbl = label("", "status")
        self.sig_lbl.setFixedWidth(190)
        ctl.addStretch(1)
        self.level = TouchCombo()
        for pct in TX_LEVELS:
            self.level.addItem(f"TX {pct}%", pct)
        self.level.setFixedWidth(96)
        self.level.setToolTip("Transmit sound level. It is kept with the radio that is connected.")
        self._show_level()
        self.level.activated.connect(lambda _: ctx.set_tx_level(self.level.currentData()))
        ctl.addWidget(self.level)

        from .panel_js8 import Js8Panel          # imported here: it needs SlotClock from this module
        from .panel_cw import CwPanel
        from .panel_packet import PacketPanel
        from .panel_sstv import SstvPanel

        self.kb = KeyboardPanel(self)
        self.slot = SlotPanel(self)
        self.js8 = Js8Panel(self)
        self.sstv = SstvPanel(self)
        self.pkt = PacketPanel(self)
        self.cw = CwPanel(self)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.slot)
        self.stack.addWidget(self.js8)
        self.stack.addWidget(self.kb)
        self.stack.addWidget(self.sstv)
        self.stack.addWidget(self.pkt)
        self.stack.addWidget(self.cw)
        self.panel = self.slot

        self.status = label("", "note")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)    # long device names never widen the page
        foot = QHBoxLayout()
        foot.setSpacing(8)
        foot.addWidget(self.sig_lbl)
        foot.addWidget(self.status, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.wf, 2)
        lay.addLayout(ctl)
        lay.addWidget(self.stack, 3)
        lay.addLayout(foot)

        ctx.audio.spectrum.connect(self._row)
        self.auto_level = txlevel.AutoLevel()
        self._swr_told = False
        ctx.rig.stateChanged.connect(self._meters)
        ctx.rig.connectionChanged.connect(lambda *_: (self.auto_level.reset(), self._doubt_told.clear(),
                                                      self._show_level()))
        ctx.audio.txChanged.connect(self._tx_changed)
        ctx.audio.runningChanged.connect(self._audio_state)
        # the reminder is given again after the radio has been disconnected (not on the "connected"
        # message, which can arrive after the page has already shown it)
        ctx.rig.connectionChanged.connect(lambda on, *_: (on or setattr(self, "_reminded", ""), self._sync_audio()))
        ctx.settingsChanged.connect(self._setting)
        self.set_mode(self.mode)
        self._audio_state(False, "")

    # ---- mode / frequency -------------------------------------------------------
    def _is_slot(self) -> bool:
        return self.mode in LOW_TONE_MODES

    def _step(self) -> float:
        return 50.0 if self._is_slot() else 5.0

    def _panel_for(self, mode: str):
        if mode == "SSTV":
            return self.sstv
        if mode == "PKT":
            return self.pkt
        if mode == "CW":
            return self.cw
        return self.js8 if mode == "JS8" else (self.slot if mode in codec.PROTOCOLS else self.kb)

    def _scene(self):
        if self.mode == "PKT":
            return None                          # the simulated band has no packet stations: only what is sent comes back
        return simband.scene_for(self.mode, self.ctx.settings.get("callsign") or "")

    # ---- the radio's frequency for a mode ------------------------------------------
    def _mode_tapped(self, mode: str) -> None:
        """A mode button. Tapped while it is already the mode: the window that tunes the radio to that
        mode's usual frequency on a band. Otherwise the mode is changed; the radio is NOT moved by that
        (it may have been tuned by hand for a reason), but the operator is told when it is somewhere the
        mode is not usually worked, and how to get there."""
        if mode == self.mode:
            self.mode_btns[mode].setChecked(True)
            self.tune_window()
            return
        self.set_mode(mode)
        rig = self.ctx.rig
        why = self.radio_cannot(mode)
        if why:                                  # said when the mode is chosen, not only when SEND is pressed
            self.ctx.error(why)
            return
        if (digifreq.bands(mode) and rig.connected and rig.cat and rig.state.freq > 0
                and not digifreq.on_frequency(mode, rig.state.freq, self._pitch(mode))):
            self.ctx.info(f"{mode}: the radio is on {rig.state.freq / 1e6:.4f} MHz. Tap {mode} again to "
                          f"choose a band and go to the usual {mode} frequency.")

    def _pitch(self, mode: str) -> float:
        """The tone Morse is sent on here (the waterfall marker), which the dial has to allow for. None
        on a radio that keys Morse itself (see `keyer_only`)."""
        return self.freq if mode in digifreq.TONE_MODES and not self.keyer_only() else 0.0

    def keyer_only(self) -> bool:
        """The radio connected can send Morse only with its own keyer, in its CW mode. A QMX is one: sent
        Morse as a tone in its digital mode it put out the first element and then nothing (it leaves
        transmit at the first gap in the sound; seen with a second receiver on 2026-12-19), while its
        keyer sent the same text perfectly."""
        rig = self.ctx.rig
        return bool(rig.connected and rig.preset is not None and rig.preset.model.full_audio and rig.keys_cw)

    def tune_window(self) -> None:
        if not digifreq.bands(self.mode):
            return                               # SSTV and packet have tuning of their own on their panels
        dlg = DigiTune(self)
        dlg.exec()
        dlg.deleteLater()

    def tune_band(self, band: str) -> bool:
        """Put the radio on the usual frequency of the mode showing, on `band`, in upper sideband (the
        radio's data mode if it has one, so that it is the sound card it transmits)."""
        rig, mode = self.ctx.rig, self.mode
        hz = digifreq.dial(mode, band, self._pitch(mode))
        if not hz:
            return False
        if not rig.connected or rig.preset is None:
            self.ctx.error("Connect a radio first (RIG page).")
            return False
        if self.ctx.audio.tx_active or self.tx_pending or rig.state.ptt:
            self.ctx.error("Transmitting: the radio is not moved until that is over.")
            return False
        want = Mode.DATA_U if rig.preset.model.data_modes else Mode.USB
        by_keyer = mode in digifreq.TONE_MODES and self.keyer_only()
        if by_keyer:
            want = Mode.CW                       # real Morse from the radio's keyer, on the frequency itself
        rig.set_freq(hz)
        rig.set_mode(want)
        self.ctx.settings.set("digi_band", band)
        text = f"{mode}, {band}: {hz / 1e6:.4f} MHz {want.value}."
        if by_keyer:
            text += " This radio keys Morse itself, in its CW mode."
        elif mode in digifreq.TONE_MODES:
            text += f" Your {self.freq:.0f} Hz tone is then on {(hz + self.freq) / 1e6:.4f} MHz."
        if not rig.cat:
            text += " This radio is tuned by hand: set it there yourself."
        self.ctx.info(text)
        return True

    def set_mode(self, mode: str) -> None:
        self.stop_tx()
        self.panel.deactivate()
        self.mode = mode
        self.ctx.settings.set("digi_mode", mode)
        self.mode_btns[mode].setChecked(True)
        self.panel = self._panel_for(mode)
        self.freq = float(self.ctx.settings.get("slot_freq" if self._is_slot() else "digi_freq"))
        self.panel.activate(mode)
        self.stack.setCurrentWidget(self.panel)
        tunable = mode not in FIXED_TONE_MODES
        self.wf.setVisible(mode != "SSTV")       # SSTV's picture needs the room
        if mode == "PKT":
            self.freq = 1700.0                   # the waterfall's marker spans the two packet tones
        for w in self.freq_widgets:
            w.setVisible(tunable)
        self.wf.snap_enabled = not self._is_slot()
        self._show_freq()
        if self.ctx.audio.running and self.ctx.audio.sim:
            self.ctx.audio.scene = self._scene()

    def _picked(self, hz: float) -> None:
        """Waterfall tap: keyboard modes centre on the signal, slot modes put the
        lowest transmit tone so the signal is centred under the finger."""
        if self.mode in FIXED_TONE_MODES:
            return
        self.set_freq(hz - self.panel.bandwidth / 2 if self._is_slot() else hz)

    def set_freq(self, hz: float) -> None:
        self.freq = float(min(2900, max(100, round(hz))))
        self.panel.set_freq(self.freq)
        self.ctx.settings.set("slot_freq" if self._is_slot() else "digi_freq", int(self.freq))
        self._show_freq()

    def _show_freq(self) -> None:
        self.freq_lbl.setText(f"{self.freq:.0f} Hz")
        bw = self.panel.bandwidth
        self.wf.bandwidth = bw
        self.wf.set_freq(self.freq + bw / 2 if self._is_slot() else self.freq)

    def amplitude(self) -> float:
        preset = self.ctx.rig.preset if self.ctx.rig.connected else None
        if preset is not None and preset.model.full_audio:
            return 1.0                           # a QMX makes no power from anything quieter (see RadioModel.full_audio)
        return 0.9 * self.ctx.tx_level() / 100

    def _show_level(self) -> None:
        """The level box shows the connected radio's own level (the nearest step it has)."""
        want = self.ctx.tx_level()
        self.level.select_data(min(TX_LEVELS, key=lambda v: abs(v - want)))

    # ---- audio lifecycle: only runs while this page is on screen -------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._sync_audio()
        self.panel.resume()

    def hideEvent(self, e):
        keep = self.ctx.audio.keeping_tx()       # another page's long transmission (a WSPR beacon) goes on
        if not keep:
            self.stop_tx()
        self.panel.deactivate()
        self.ctx.audio.sink = None
        self.ctx.release_audio("digi")           # stops the engine unless the page taking over wants it
        if not keep:
            self._unkey()
        super().hideEvent(e)

    def _sync_audio(self):
        if not self.isVisible():
            return
        rig, audio = self.ctx.rig, self.ctx.audio
        if rig.connected and rig.preset:
            p = rig.preset
            if p.notes and self._reminded != p.name:  # the operator's own reminders, once per connection
                self._reminded = p.name
                self.ctx.info(f"Before digital modes on {p.name}: {p.notes}")
            sim = p.model.protocol == "sim"
            self.ctx.hold_audio("digi")
            audio.sink = self._sink
            audio.scene = self._scene() if sim else None
            audio.start(p.rx_in, p.audio_out, sim=sim)
        else:
            audio.sink = None
            self.ctx.release_audio("digi")
            audio.stop()
            self._audio_state(False, "")

    def _sink(self, block):                      # audio thread
        self.panel.sink(block)

    def _audio_state(self, running, desc):
        if running:
            self.status.setText(f"Audio: {desc}")
        elif self.ctx.rig.connected:
            self.status.setText("Audio is not running. Check the audio devices for this "
                                "radio in SETUP > RADIOS.")
        else:
            self.status.setText("Connect a radio on the RIG page to start audio.")
            self.wf.clear()

    def _setting(self, key):
        if key == "theme":
            self.wf.set_theme(self.ctx.colors, self.ctx.settings.get("theme"))
            self.slot.clock.colors = self.ctx.colors
            self.js8.clock.colors = self.ctx.colors

    def _row(self, db, peak_db):
        self.wf.add_row(db)
        self._rows += 1
        if (self._keyed and self.ctx.audio.tx_active and not self.ctx.rig.state.ptt
                and time.monotonic() - self._tx_t0 > 1.5):
            self._keyed = False                  # radio was unkeyed elsewhere (watchdog, link loss)
            self.ctx.audio.abort_tx()
        if self._rows % 4 == 0:
            self.sig_lbl.setText(self.panel.status(peak_db))

    # ---- transmit (shared by every mode) ----------------------------------------------
    def radio_cannot(self, kind: str) -> str:
        """Why the radio connected cannot SEND this kind of signal ("" when it can, or when nothing says it
        cannot). A QMX or QDX does not pass sound through: it measures the pitch of one tone and makes that
        itself, at full power. So it cannot send a signal made by shaping loudness or phase (PSK31), nor
        1200-baud packet (too quick for it, and it has no FM)."""
        rig = self.ctx.rig
        if not (rig.connected and rig.preset is not None and rig.preset.model.full_audio):
            return ""
        name = rig.preset.model.label
        if kind == "PSK31":
            return (f"The {name} cannot send PSK31: it makes one steady tone at a time and cannot shape its loudness "
                    "or phase, which is what PSK31 is. Receiving PSK31 works. FT8, FT4, JS8, WSPR and Morse are "
                    "the modes this radio sends.")
        if kind == "PKT":
            return (f"The {name} cannot send packet or APRS: 1200-baud packet changes tone too quickly for it and is "
                    "sent in FM, which this radio does not have. Use a VHF / UHF FM radio for packet.")
        return ""

    def radio_may_not(self, kind: str) -> str:
        """A caution for a kind of signal that this radio may not send properly and that has NOT been tried
        on it. It is said once for each connection; the transmission still goes out."""
        rig = self.ctx.rig
        if not (rig.connected and rig.preset is not None and rig.preset.model.full_audio):
            return ""
        if kind in ("RTTY", "SSTV", "ALE"):
            return (f"{kind} on the {rig.preset.model.label} has not been tried: this radio makes one tone at a time "
                    "from the pitch it measures, and may not follow a signal that changes this quickly. If nobody "
                    "copies you, that is the likely reason.")
        return ""

    def transmit(self, samples, lead_ms: int = 250, fast: bool = False, kind: str = "") -> bool:
        """Key the radio, wait lead_ms, play samples, unkey. False if it cannot start. `fast`:
        the samples are at the sound card's own 48 kHz (9600-baud packet), not 12 kHz. `kind`: what is
        being sent ("PSK31", "RTTY", "SSTV", "PKT", "ALE"), for radios that cannot send some of them."""
        rig, audio = self.ctx.rig, self.ctx.audio
        why = self.radio_cannot(kind)
        if why:
            self.ctx.error(why)
            return False
        doubt = self.radio_may_not(kind)
        if doubt and kind not in self._doubt_told:
            self._doubt_told.add(kind)
            self.ctx.info(doubt)
        if not rig.connected or not audio.running:
            self.ctx.error("Cannot transmit: connect a radio and wait for audio to start.")
            return False
        if rig.receive_only:
            self.ctx.error("This is a receiver: nothing can be sent with it. Connect a transceiver to transmit.")
            return False
        if audio.tx_active or self.tx_pending:
            self.ctx.error("Already transmitting.")
            return False
        if rig.preset.ptt == "none" and rig.preset.model.protocol == "manual":
            # a handheld keyed by its own VOX (a phone-style cable): sound first, so that the VOX
            # has keyed before the message begins. Not for other radios: an HF set on VOX would
            # put the tone on the air and start a timed mode late.
            samples = vox_lead(samples, float(self.ctx.settings.get("vox_lead_ms") or 0), 48_000 if fast else FS)
        seconds = len(samples) / (48_000 if fast else FS)
        if seconds > float(self.ctx.settings.get("tx_timeout_s")) - 2:
            self.ctx.error(f"Message needs {seconds:.0f} s on air, longer than the TX "
                           "watchdog allows. Shorten it or raise the watchdog in SETUP.")
            return False
        st = rig.state
        if st.split and time.monotonic() - self._split_told > 60.0:
            # Sound-card modes assume the radio sends where it listens. In split it does not:
            # say so as the transmission starts (it still goes out; working split may be meant).
            self._split_told = time.monotonic()
            where = f"on {st.tx_freq / 1e6:.6f} MHz" if st.tx_freq else "on its other VFO"
            self.ctx.error(f"The radio is in SPLIT: this is going out {where}, not on {st.freq / 1e6:.6f} MHz "
                           "where you are listening. SPLIT OFF is on the RIG page.")
        self.tx_pending = True
        self._keyed = rig.preset.ptt != "none"          # VOX presets key from audio alone
        if self._keyed:
            rig.set_ptt(True)
        QTimer.singleShot(lead_ms if self._keyed else 0, lambda: self._start_audio(samples, fast))
        return True

    def _start_audio(self, samples, fast: bool = False):
        if not self.tx_pending:                  # stopped before audio began
            self._unkey()
            return
        self.tx_pending = False
        audio = self.ctx.audio
        if not (audio.transmit_fast(samples) if fast else audio.transmit(samples)):
            self._unkey()

    def _meters(self, st) -> None:
        """While a sound-card transmission is going out: what the radio's ALC and SWR meters say."""
        if st.extra and "alc" in st.extra and self.ctx.audio.tx_active:
            self.auto_level.reading(st.extra.get("alc"), st.extra.get("swr"))
            if (st.extra.get("swr") or 0) >= txlevel.SWR_HIGH and not self._swr_told:
                self._swr_told = True
                self.ctx.error("The radio's SWR meter is reading high on this transmission: check the antenna and "
                               "tuner. (The meter's scale has not been checked on this radio: read its own screen.)")

    def _tx_changed(self, active):
        self._tx_t0 = time.monotonic()
        self.panel.tx_changed(active)
        if active:
            self.auto_level.start()
            self._swr_told = False
        elif self.ctx.settings.get("tx_auto_level"):
            # the radio said how its ALC took that one: set the audio for the next accordingly
            change = self.auto_level.finish(self.ctx.tx_level())
            if change is not None:
                self.ctx.set_tx_level(change[0])
                self._show_level()
                self.ctx.info(change[1])
        if not active:
            QTimer.singleShot(150, self._unkey)   # let the audio tail clear the transmitter

    def _unkey(self):
        if self._keyed and not self.ctx.audio.tx_active and not self.tx_pending:
            self._keyed = False
            if self.ctx.rig.connected:           # (a radio that has gone was unkeyed as it went: nothing to say)
                self.ctx.rig.set_ptt(False)

    def stop_tx(self):
        self.tx_pending = False
        if self.ctx.rig.connected and self.ctx.rig.keys_cw and self.mode == "CW":
            self.ctx.rig.stop_tx()               # Morse being keyed by the radio itself stops too
        self.ctx.audio.abort_tx()
        if not self.ctx.audio.tx_active:
            self._unkey()
