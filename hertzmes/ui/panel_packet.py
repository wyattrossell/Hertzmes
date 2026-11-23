"""PKT panel of the DIGI page: 1200 baud packet radio and APRS on an FM radio.

Everything heard is listed. BEACON sends this station's position (from the grid in SETUP),
and a message can be sent to a callsign. Like every other mode it transmits through the
DIGI page, so the radio is keyed by the rig manager and the TX watchdog applies; message
text goes through the armed protection (clear, signed or encrypted) first."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from .. import ax25, secure, timesync
from .widgets import TouchCombo, button, restyle

SEND_LABEL = {"clear": "SEND", "sign": "SEND SIGNED", "encrypt": "SEND ENCRYPTED"}
PATHS = [("WIDE1-1,WIDE2-1", "VIA DIGIPEATERS"), ("WIDE2-1", "ONE HOP"), ("", "DIRECT"), ("ARISS", "VIA THE ISS")]


class PacketPanel(QWidget):
    heard = Signal(object)                   # an ax25.Frame, from the audio thread

    bandwidth = 1000.0                       # the two tones, 1200 and 2200 Hz, as drawn on the waterfall

    def __init__(self, page):
        super().__init__()
        self.page, self.ctx = page, page.ctx
        self.dem = ax25.Demodulator()
        self._lock = threading.Lock()
        self.count = 0
        self._acked: dict[tuple[str, str], float] = {}

        self.rx_view = QPlainTextEdit()
        self.rx_view.setReadOnly(True)
        self.rx_view.setMaximumBlockCount(400)
        self.rx_view.setPlaceholderText("Packets heard appear here. Tune the FM radio to 144.390 MHz for APRS, "
                                        "or to 145.825 MHz for the space station's digipeater.")
        self.to = QLineEdit()
        self.to.setPlaceholderText("TO")
        self.to.setMaxLength(9)
        self.to.setFixedWidth(120)
        self.text = QLineEdit()
        self.text.setPlaceholderText("Message (67 characters at most)")
        self.text.setMaxLength(ax25.MESSAGE_MAX)
        self.text.returnPressed.connect(self.send)
        self.send_btn = button("SEND", "primary", on_click=self.send)
        self.send_btn.setMinimumWidth(150)
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(self.to)
        row1.addWidget(self.text, 1)
        row1.addWidget(self.send_btn)

        self.path = TouchCombo()
        for value, text in PATHS:
            self.path.addItem(text, value)
        if not self.path.select_data(self.ctx.settings.get("aprs_path")):
            self.path.select_data(PATHS[0][0])
        self.path.activated.connect(lambda _: self.ctx.settings.set("aprs_path", self.path.currentData()))
        self.beacon_btn = button("BEACON", on_click=self.beacon)
        self.ack_btn = button("AUTO ACK", checkable=True)       # answering is a transmission: off unless asked for
        self.ack_btn.setChecked(bool(self.ctx.settings.get("aprs_ack")))
        self.ack_btn.toggled.connect(lambda on: self.ctx.settings.set("aprs_ack", bool(on)))
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(self.beacon_btn)
        row2.addWidget(self.path, 1)
        row2.addWidget(self.ack_btn)
        row2.addWidget(button("CLEAR", on_click=self.rx_view.clear))
        row2.addWidget(button("STOP TX", "danger", on_click=page.stop_tx))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.rx_view, 1)
        lay.addLayout(row1)
        lay.addLayout(row2)

        self.heard.connect(self._heard)
        self.ctx.protectionChanged.connect(self._protection)
        self._protection()

    # ---- what the DIGI page asks of a panel ------------------------------------------------
    def activate(self, mode: str) -> None:
        with self._lock:
            self.dem = ax25.Demodulator()

    def deactivate(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def set_freq(self, hz: float) -> None:
        pass                                 # the tones are fixed

    def sink(self, block) -> None:           # audio thread
        with self._lock:
            frames = self.dem.feed(block)
        for f in frames:
            self.heard.emit(f)

    def status(self, peak_db: float) -> str:
        return f"IN {peak_db:+4.0f} dB   {self.count} packet{'s' if self.count != 1 else ''} heard"

    def tx_changed(self, active: bool) -> None:
        self.send_btn.setEnabled(not active)
        self.beacon_btn.setEnabled(not active)

    # ---- receive ---------------------------------------------------------------------------
    def _mycall(self) -> str:
        return (self.ctx.settings.get("callsign") or "").upper().strip()

    def write(self, line: str) -> None:
        self.rx_view.appendPlainText(line)
        self.rx_view.ensureCursorVisible()

    def _heard(self, frame) -> None:
        self.count += 1
        rep = ax25.parse_aprs(frame)
        if rep.lat is not None:                  # the map shows what the radio hears too
            self.ctx.positionHeard.emit("aprs", rep)
        stamp = time.strftime("%H:%M", time.gmtime(timesync.now()))
        via = f" via {','.join(frame.path)}" if frame.path else ""
        me = self._mycall()
        mine = frame.source.upper() == me and bool(me)
        text = rep.summary() if rep.kind != "other" else str(frame)
        self.write(f"{stamp} {'(my own) ' if mine else ''}{text}{via}")
        if rep.kind == "message" and me and (rep.addressee or "").upper().split("-")[0] == me.split("-")[0] and not mine:
            finding = self.ctx.inspect(rep.text or "")
            if finding and finding.opened:
                self.write(f"      >> {'DECRYPTED' if finding.kind == 'decrypted' else 'AUTHENTIC'}: {finding.text}")
            self.ctx.info(f"Packet message from {frame.source}: {rep.text}")
            if rep.msgid and self.ack_btn.isChecked():
                self._ack(frame.source, rep.msgid)

    def _ack(self, to: str, msgid: str) -> None:
        """Acknowledge a message once (the sender repeats it until it hears this)."""
        now = time.monotonic()
        if now - self._acked.get((to, msgid), -1e9) < 30.0:
            return
        self._acked[(to, msgid)] = now
        if self._send(ax25.ack_info(to, msgid)):
            self.write(f"      [TX] ack {msgid} to {to}")

    # ---- transmit --------------------------------------------------------------------------
    def _protection(self) -> None:
        mode = self.ctx.protect
        self.send_btn.setText(SEND_LABEL[mode])
        self.send_btn.setProperty("kind", "enc" if mode == "encrypt" else "primary")
        restyle(self.send_btn)

    def _send(self, info: bytes) -> bool:
        call = self._mycall()
        if not call:
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return False
        path = [p for p in (self.path.currentData() or "").split(",") if p]
        try:
            frame = ax25.aprs_frame(call, info, path)
            audio = ax25.modulate(frame, amplitude=self.page.amplitude())
        except ValueError as e:
            self.ctx.error(f"That cannot be sent as a packet: {e}")
            return False
        return self.page.transmit(audio)

    def beacon(self) -> None:
        """This station's position, from the grid locator in SETUP (the middle of the square)."""
        obs = self.ctx.observer()
        if obs is None:
            self.ctx.error("Set your grid locator in SETUP > STATION first: the beacon says where you are.")
            return
        if self._send(ax25.position_info(obs.lat, obs.lon, "/-", "Hertzmes")):
            self.write(f"[TX] position {abs(obs.lat):.3f}{'N' if obs.lat >= 0 else 'S'} "
                       f"{abs(obs.lon):.3f}{'E' if obs.lon >= 0 else 'W'}")

    def send(self) -> None:
        to, text = self.to.text().upper().strip(), self.text.text().strip()
        if not to or not text:
            self.ctx.error("A packet message needs a callsign to go to, and some text.")
            return
        try:
            payload = self.ctx.protect_text(text)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return
        if len(payload.encode("utf-8")) > ax25.MESSAGE_MAX:
            self.ctx.error(f"Too long for one packet message once protected ({len(payload)} characters; "
                           f"{ax25.MESSAGE_MAX} is the most). Shorten it.")
            return
        n = int(self.ctx.settings.get("aprs_msgid") or 0) % 999 + 1
        self.ctx.settings.set("aprs_msgid", n)
        try:
            info = ax25.message_info(to, payload, str(n))
        except ValueError as e:
            self.ctx.error(f"That cannot be sent as a packet: {e}")
            return
        if self._send(info):
            tag = {"encrypt": " ENCRYPTED", "sign": " SIGNED"}.get(self.ctx.protect, "")
            self.write(f"[TX{tag}] to {to}: {text}  (message {n})")
            self.text.clear()
