"""JS8 panel of the DIGI page: activity list, directed messaging, heartbeat."""

from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QVBoxLayout, QWidget)

from .. import secure, timesync
from ..js8 import codec, jsc
from ..js8 import inbox as box
from ..js8.station import Js8Station, parse_groups
from ..js8.varicode import format_snr
from ..logbook import Qso
from .pages_digi import SEND_LABEL, SlotClock
from .widgets import TouchCombo, button, confirm, label, restyle, touch_scroll

SPEEDS = ["SLOW", "NORMAL", "FAST", "TURBO"]


class Js8Panel(QWidget):
    decoded = Signal(object, object, int)        # list[Decoded], Submode, slot index

    def __init__(self, page):
        super().__init__()
        self.page, self.ctx = page, page.ctx
        self.station = Js8Station()
        self.station.inbox = box.Inbox()
        self.station.relay = bool(self.ctx.settings.get("js8_relay"))
        self.station.hb_ack = bool(self.ctx.settings.get("js8_hb_ack"))
        self._after_sent = None                  # runs when the automatic reply in the queue has gone out
        name = self.ctx.settings.get("js8_speed")
        self.mode = codec.SUBMODES.get(name, codec.NORMAL)
        self.bandwidth = self.mode.bandwidth
        self.selected = ""
        self.queue: list[tuple[str, int]] = []
        self._queue_shown = ""                   # text of the message being sent
        self._queue_total = 0
        self._tx_idx = -1
        self._tx_spans: list[tuple[float, float]] = []
        self._done: dict[str, int] = {}
        self._lock = threading.Lock()
        self._row_sender: dict[tuple[str, int], str] = {}

        self.list = QListWidget()
        self.list.setObjectName("decodes")
        touch_scroll(self.list)
        self.list.itemClicked.connect(self._row_tapped)

        self.clock = SlotClock(self.ctx.colors)
        self.auto_btn = button("AUTO REPLY", checkable=True)
        self.auto_btn.setChecked(bool(self.ctx.settings.get("js8_auto")))
        self.auto_btn.toggled.connect(lambda on: self.ctx.settings.set("js8_auto", on))
        side = QVBoxLayout()
        side.setSpacing(6)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self.clock)
        for pair in ((("HEARTBEAT", self.send_hb), ("CQ", self.send_cq)),
                     (("SNR?", lambda: self.query("SNR?")), ("GRID?", lambda: self.query("GRID?")),
                      ("LOG", self.log_selected))):
            row = QHBoxLayout()
            row.setSpacing(6)
            for text, slot in pair:
                row.addWidget(button(text, on_click=slot))
            side.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.auto_btn)
        row.addWidget(button("HALT", "danger", on_click=self.halt))
        side.addLayout(row)
        self.inbox_btn = button("INBOX", on_click=self.open_inbox)
        side.addWidget(self.inbox_btn)
        self._show_inbox_count()
        side.addStretch(1)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(236)

        self.speed = TouchCombo(SPEEDS)
        self.speed.select_data(self.mode.name)
        self.speed.setFixedWidth(108)
        self.speed.activated.connect(lambda _: self._speed_changed())
        self.to_btn = button("TO: ALL", on_click=lambda: self.select(""))
        self.to_btn.setFixedWidth(132)
        self.tx_edit = QLineEdit()
        self.tx_edit.setPlaceholderText("Message (tap a station above to address it)")
        self.tx_edit.returnPressed.connect(self.send)
        self.send_btn = button("SEND", "primary", on_click=self.send)
        self.send_btn.setMinimumWidth(150)
        txrow = QHBoxLayout()
        txrow.setSpacing(6)
        txrow.addWidget(self.speed)
        txrow.addWidget(self.to_btn)
        txrow.addWidget(self.tx_edit, 1)
        txrow.addWidget(self.send_btn)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.list, 1)
        top.addWidget(sw)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(top, 1)
        lay.addLayout(txrow)

        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        self.decoded.connect(self._on_decoded)
        self.ctx.protectionChanged.connect(self._protection)
        self._protection()

    # ---- panel interface used by the DIGI page ----------------------------------
    def activate(self, mode: str) -> None:
        self._identity()
        self.timer.start()
        threading.Thread(target=jsc.dictionary, daemon=True).start()     # warm the dictionary

    def resume(self) -> None:
        self.timer.start()

    def deactivate(self) -> None:
        self.timer.stop()
        self.queue.clear()

    def set_freq(self, hz: float) -> None:
        pass

    def sink(self, block) -> None:
        pass

    def status(self, peak_db: float) -> str:
        q = f"   SENDING {self._queue_total - len(self.queue)}/{self._queue_total}" \
            if self._queue_total else ""
        return f"IN {peak_db:+4.0f} dB   TX {self.page.freq:.0f} Hz{q}"

    def tx_changed(self, active: bool) -> None:
        if not active and not self.queue and self._queue_total:
            self._queue_total = 0
            self._add_row("    TX complete", self.ctx.colors["dim"])
            done, self._after_sent = self._after_sent, None
            if done:
                done()
            scene = self.ctx.audio.scene
            if self.ctx.audio.sim and hasattr(scene, "user_sent"):
                scene.user_sent(self._queue_shown)       # simulated stations have now heard it all

    def _identity(self) -> None:
        s = self.ctx.settings
        self.station.mycall = (s.get("callsign") or "").upper()
        self.station.mygrid = s.get("grid") or ""
        self.station.info = s.get("js8_info") or ""
        self.station.status = s.get("js8_status") or ""
        self.station.groups = parse_groups(s.get("js8_groups"))

    def _speed_changed(self) -> None:
        self.mode = codec.SUBMODES[self.speed.currentData()]
        self.bandwidth = self.mode.bandwidth
        self.ctx.settings.set("js8_speed", self.mode.name)
        self.page.set_freq(self.page.freq)           # redraw the transmit marker width

    def _protection(self) -> None:
        mode = self.ctx.protect
        self.send_btn.setText(SEND_LABEL[mode])
        self.send_btn.setProperty("kind", "enc" if mode == "encrypt" else "primary")
        restyle(self.send_btn)

    # ---- operator actions ----------------------------------------------------------
    def select(self, call: str) -> None:
        self.selected = call
        self.to_btn.setText(f"TO: {call}" if call else "TO: ALL")

    def _row_tapped(self, item) -> None:
        call = item.data(Qt.UserRole)
        if call:
            self.select(call)

    def _ready(self) -> bool:
        self._identity()
        if not self.station.mycall:
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return False
        if self.queue:
            self.ctx.error("Still sending the previous message. HALT cancels it.")
            return False
        return True

    def _enqueue(self, text: str, selected: str = "") -> bool:
        frames, shown = self.station.frames_for(text, selected, self.mode is codec.NORMAL)
        if not frames:
            self.ctx.error("Nothing in that message can be sent on JS8.")
            return False
        seconds = len(frames) * self.mode.slot
        self.queue = list(frames)
        self._queue_total, self._queue_shown = len(frames), shown
        self._add_row(f"    TX ({len(frames)} frame{'s' if len(frames) > 1 else ''}, "
                      f"{seconds:.0f} s)  {shown}", self.ctx.colors["tx"])
        return True

    def send(self) -> None:
        text = self.tx_edit.text().strip()
        if not text or not self._ready():
            return
        try:
            payload = self.ctx.protect_text(text)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return
        if self._enqueue(payload, self.selected):
            self.tx_edit.clear()

    def send_hb(self) -> None:
        if self._ready():
            self._enqueue(f"HB {self.station.mygrid[:4].upper()}".strip())

    def send_cq(self) -> None:
        if self._ready():
            self._enqueue(f"CQ CQ CQ {self.station.mygrid[:4].upper()}".strip())

    def query(self, what: str) -> None:
        if not self.selected:
            self.ctx.error("Tap a station in the list first.")
        elif self._ready():
            self._enqueue(f"{self.selected} {what}")

    def log_selected(self) -> None:
        """Open the log form for the selected station, filled in from what was heard."""
        if not self.selected:
            self.ctx.error("Tap a station in the list first.")
            return
        h = self.station.heard.get(self.selected)
        rig = self.ctx.rig.state.freq
        self.ctx.logger.propose(Qso(self.selected, rig + int(self.page.freq) if rig else 0, "JS8",
                                    format_snr(h.snr) if h else "", "", h.grid if h else ""),
                                "LOG JS8 CONTACT")

    def _show_inbox_count(self) -> None:
        n = len(self.station.inbox.unread())
        self.inbox_btn.setText(f"INBOX  {n} NEW" if n else "INBOX")
        kind = "primary" if n else ""
        if self.inbox_btn.property("kind") != kind:
            self.inbox_btn.setProperty("kind", kind)
            restyle(self.inbox_btn)

    def open_inbox(self) -> None:
        dlg = InboxDialog(self.window(), self)
        dlg.exec()
        self.station.inbox.mark_all_read()
        self._show_inbox_count()
        if dlg.reply_to:
            self.select(dlg.reply_to)
            self.tx_edit.setFocus()

    def halt(self) -> None:
        self._after_sent = None
        self.queue.clear()
        self._queue_total = 0
        self.page.stop_tx()

    # ---- timing ------------------------------------------------------------------------
    @staticmethod
    def _slot(mode: codec.Submode, now: float) -> tuple[int, float]:
        idx = math.floor(now / mode.slot)
        return idx, now - idx * mode.slot

    def tick(self) -> None:
        audio = self.ctx.audio
        now = timesync.now()
        idx, t_in = self._slot(self.mode, now)
        txing = audio.tx_active or self.page.tx_pending
        self.clock.set(t_in / self.mode.slot, txing,
                       f"{'TX' if txing else 'RX'}  {t_in:4.1f} / {self.mode.slot:g} s")
        if not audio.running:
            return
        # receive: decode each speed as its period ends
        rx_modes = codec.SUBMODES.values()
        for m in rx_modes:
            i, t = self._slot(m, now)
            ready = min(m.slot - 0.25, m.tx_delay + m.duration + 0.9)
            if t >= ready and self._done.get(m.name) != i:
                self._done[m.name] = i
                start = i * m.slot
                self._tx_spans = [s for s in self._tx_spans if s[1] > now - 40]
                if any(a < start + m.slot and b > start for a, b in self._tx_spans):
                    continue                      # we were transmitting: nothing to hear
                samples = audio.capture(start - timesync.clock.offset, m.slot)
                threading.Thread(target=self._decode, args=(samples, m, i), daemon=True).start()
        # transmit: one frame per period, starting on the period boundary
        if self.queue and not txing:
            remaining = self.mode.slot - t_in
            if remaining <= 0.35 and self._tx_idx != idx + 1:
                self._send_frame(idx + 1, remaining + self.mode.tx_delay)
            elif (self._queue_total == len(self.queue) and self.mode.slot >= 10 and t_in < 1.0
                  and self._tx_idx != idx):
                self._send_frame(idx, max(0.25, self.mode.tx_delay - t_in))   # just in time

    def _send_frame(self, idx: int, lead: float) -> None:
        frame, flags = self.queue[0]
        wave = codec.modulate(frame, flags, self.page.freq, self.mode, self.page.amplitude())
        if not self.page.transmit(wave, lead_ms=int(lead * 1000)):
            self.queue.clear()
            self._queue_total = 0
            return
        self.queue.pop(0)
        self._tx_idx = idx
        t0 = timesync.now()
        self._tx_spans.append((t0, t0 + lead + self.mode.duration + 0.3))

    def _decode(self, samples, mode, idx) -> None:           # worker thread
        with self._lock:
            try:
                result = codec.decode(samples, mode)
            except Exception as e:
                self.ctx.audio.error.emit(f"JS8 decoder error: {e!r}")
                result = []
        if result:
            self.decoded.emit(result, mode, idx)

    # ---- received frames ---------------------------------------------------------------
    def _add_row(self, text: str, color: str | None = None, call: str = "", bold: bool = False):
        item = QListWidgetItem(text)
        if color:
            item.setForeground(QColor(color))
        if bold:
            f = item.font()
            f.setBold(True)
            item.setFont(f)
        if call:
            item.setData(Qt.UserRole, call)
        self.list.addItem(item)
        while self.list.count() > 400:
            self.list.takeItem(0)
        self.list.scrollToBottom()

    def _on_decoded(self, decodes, mode, idx: int) -> None:
        c = self.ctx.colors
        self._identity()
        when = idx * mode.slot
        stamp = time.strftime("%H:%M:%S", time.gmtime(when))
        for d in decodes:
            frame, msg = self.station.on_frame(d, when)
            key = (mode.name, int(round(d.freq / 10)))
            sender = frame.compound or (frame.directed[0] if frame.directed else "")
            if sender and sender != "<....>":
                self._row_sender[key] = sender
            sender = self._row_sender.get(key, "")
            dim = frame.is_heartbeat and not frame.is_alt
            self._add_row(f"{stamp} {d.snr:+03d} {d.freq:4.0f} {mode.letter}  {frame.message}",
                          c["dim"] if dim else (c["accent"] if frame.is_alt else None), sender)
            if msg is None:
                continue
            if msg.sender:
                self._row_sender[key] = msg.sender
                # for the PROP and GRID maps (placed by its locator, or the last one it sent)
                self.ctx.heard.add(msg.sender, msg.grid, msg.snr, self.ctx.rig.state.freq, "JS8",
                                   timesync.now())
            # a one-frame group call (CQ, heartbeat) is already on screen as its frame
            mine = ("@ALLCALL", *self.station.groups)
            if msg.to == self.station.mycall or (msg.frames > 1 and msg.is_for(self.station.mycall, mine)):
                note = "" if msg.checksum_ok is not False else "  (CHECKSUM FAILED)"
                self._add_row(f" >> {msg.text}{note}", c["ok"], msg.sender, bold=True)
            self._check_protected(msg)
            entry = self.station.receive(msg)
            if entry:                            # a MSG for this station or its group: kept whatever else happens
                via = f" via {entry.path.split('>')[0]}" if entry.path else ""
                group = f" to {entry.to}" if entry.to.startswith("@") else ""
                self._add_row(f" >> INBOX: message from {entry.sender}{group}{via}", c["ok"], entry.sender, bold=True)
                self.ctx.info(f"JS8 message from {entry.sender}{group} is in the INBOX.")
                self._show_inbox_count()
            if self.auto_btn.isChecked() and not self.queue:
                reply = self.station.reply_for(msg, when)
                if reply and self._enqueue(reply):
                    self._after_sent = self.station.after_sent

    def _check_protected(self, msg) -> None:
        """Show decrypted or verified text for protected traffic."""
        candidates = [msg.body, msg.text]
        finding = None
        for text in candidates:
            f = self.ctx.inspect(text)
            if f and (finding is None or f.opened):
                finding = f
            if f and f.opened:
                break
        if finding is None:
            return
        c = self.ctx.colors
        if finding.opened:
            when = time.strftime("%H:%MZ", time.gmtime(finding.opened.timestamp))
            tag = "DECRYPTED" if finding.kind == "decrypted" else "AUTHENTIC"
            stale = "  ** POSSIBLE REPLAY **" if finding.opened.stale else ""
            self._add_row(f" >> {tag} [{finding.opened.key_name} {when}]{stale}: {finding.text}",
                          c["ok"], msg.sender, bold=True)
        else:
            self._add_row(f" >> {finding.text.upper() if finding.kind == 'failed' else finding.text}",
                          c["tx"], msg.sender)


class InboxDialog(QDialog):
    """Messages sent to this station, messages it is holding for others, and the two
    automatic services that go with them."""

    def __init__(self, parent, panel: Js8Panel):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.panel, self.inbox = panel, panel.station.inbox
        self.reply_to = ""
        ctx = panel.ctx
        self.list = QListWidget()
        self.list.setObjectName("decodes")
        self.list.setWordWrap(True)
        touch_scroll(self.list)
        self.relay = button("RELAY + HOLD MAIL", checkable=True)
        self.relay.setChecked(panel.station.relay)
        self.relay.toggled.connect(lambda on: (ctx.settings.set("js8_relay", on), setattr(panel.station, "relay", on)))
        self.hb = button("ACK HEARTBEATS", checkable=True)
        self.hb.setChecked(panel.station.hb_ack)
        self.hb.toggled.connect(lambda on: (ctx.settings.set("js8_hb_ack", on), setattr(panel.station, "hb_ack", on)))
        self.groups = QLineEdit(ctx.settings.get("js8_groups") or "")
        self.groups.setPlaceholderText("MY GROUPS, e.g. @NET1 @ARES")
        self.groups.setMaxLength(60)
        self.groups.editingFinished.connect(self._groups_edited)
        note = label("The two switches act only while AUTO REPLY is on. RELAY + HOLD MAIL passes on "
                     "messages sent as YOU>THEM and keeps messages sent to you as MSG TO:THEM (or "
                     "MSG TO:@GROUP) until asked for. To collect mail held elsewhere, send a station "
                     "QUERY MSGS (or your group: @NET1 QUERY MSGS), then QUERY MSG and the number "
                     "it gives. A MSG sent to one of MY GROUPS lands here too.", "note")
        note.setWordWrap(True)
        opts = QHBoxLayout()
        opts.setSpacing(6)
        opts.addWidget(self.relay)
        opts.addWidget(self.hb)
        opts.addWidget(self.groups, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("REPLY", "primary", on_click=self._reply))
        row.addWidget(button("DELETE", "danger", on_click=self._delete))
        row.addWidget(button("CLOSE", on_click=self.accept))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("JS8 INBOX", "title"))
        lay.addWidget(self.list, 1)
        lay.addLayout(row)
        lay.addLayout(opts)
        lay.addWidget(note)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(680, win.width() - 60) if win else 680)
        self.setMinimumHeight(min(440, win.height() - 50) if win else 440)
        self._fill()

    def _groups_edited(self) -> None:
        """Keep the groups as typed, tidied: "net1, ares" becomes "@ARES @NET1"."""
        tidy = " ".join(sorted(parse_groups(self.groups.text())))
        self.groups.setText(tidy)
        self.panel.ctx.settings.set("js8_groups", tidy)
        self.panel.station.groups = parse_groups(tidy)

    def _fill(self) -> None:
        self.list.clear()
        c = self.panel.ctx.colors
        for e in sorted(self.inbox.entries, key=lambda e: -e.when):
            stamp = time.strftime("%d %b %H:%MZ", time.gmtime(e.when)).upper()
            if e.type in (box.UNREAD, box.READ):
                via = f"  (via {e.path})" if e.path else ""
                group = f" TO {e.to}" if e.to.startswith("@") else ""
                text = f"{'NEW  ' if e.type == box.UNREAD else ''}{stamp}  FROM {e.sender}{group}{via}\n{e.text}"
                color = c["ok"] if e.type == box.UNREAD else None
            else:
                state = "HOLDING" if e.type == box.STORE else "DELIVERED"
                got = f"  (collected by {' '.join(e.delivered_to)})" if e.delivered_to else ""
                text = f"{state} #{e.id}  {stamp}  FOR {e.to}  FROM {e.sender}{got}\n{e.text}"
                color = c["accent"] if e.type == box.STORE else c["dim"]
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, e.id)
            if color:
                item.setForeground(QColor(color))
            self.list.addItem(item)
        if not self.inbox.entries:
            item = QListWidgetItem("No messages.")
            item.setForeground(QColor(c["dim"]))
            self.list.addItem(item)

    def _entry(self):
        item = self.list.currentItem()
        mid = item.data(Qt.UserRole) if item else None
        return self.inbox.get(mid) if mid is not None else None

    def _reply(self) -> None:
        e = self._entry()
        if e is None:
            self.panel.ctx.error("Tap a message first.")
            return
        self.reply_to = e.sender
        self.accept()

    def _delete(self) -> None:
        e = self._entry()
        if e is None:
            self.panel.ctx.error("Tap a message first.")
            return
        if e.type == box.STORE and not confirm(self, f"This message is still waiting for {e.to}. Delete it "
                                               "without delivering it?", "DELETE"):
            return
        self.inbox.delete(e.id)
        self._fill()
