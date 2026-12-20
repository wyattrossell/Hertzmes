"""PKT panel of the DIGI page: 1200 baud packet radio and APRS on an FM radio.

Everything heard is listed. BEACON sends this station's position (from the grid in SETUP),
and a message can be sent to a callsign. Like every other mode it transmits through the
DIGI page, so the radio is keyed by the rig manager and the TX watchdog applies; message
text goes through the armed protection (clear, signed or encrypted) first."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from .. import ax25, g3ruh, sat, secure, timesync
from ..rig import Mode
from .widgets import TouchCombo, button, field, label, restyle

SEND_LABEL = {"clear": "SEND", "sign": "SEND SIGNED", "encrypt": "SEND ENCRYPTED"}
PATHS = [("WIDE1-1,WIDE2-1", "VIA DIGIPEATERS"), ("WIDE2-1", "ONE HOP"), ("", "DIRECT"), ("ARISS", "VIA THE ISS")]
ISS_PACKET_HZ = 145_825_000          # the space station's packet digipeater, up and down (from memory, long-standing)
DIGI_CHOICES = [(ax25.DIGI_OFF, "OFF"), (ax25.DIGI_FILL, "FILL-IN: REPEAT WIDE1-1"),
                (ax25.DIGI_WIDE, "FULL: REPEAT WIDEn-N TOO")]


class PacketTools(QDialog):
    """The packet screen's less-used switches: repeating what is heard (a digipeater), and
    setting up for the space station's digipeater."""

    def __init__(self, parent, panel):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.panel, self.ctx = panel, panel.ctx
        self.digi = TouchCombo()
        for value, text in DIGI_CHOICES:
            self.digi.addItem(text, value)
        self.digi.select_data(self.ctx.settings.get("aprs_digi") or "")
        self.digi.activated.connect(lambda _: self._digi())
        self.speed = TouchCombo()
        for baud, text in ((1200, "1200: ORDINARY PACKET AND APRS"), (9600, "9600: THE RADIO'S 9600 DATA PORT")):
            self.speed.addItem(text, baud)
        self.speed.select_data(int(self.ctx.settings.get("pkt_baud") or 1200))
        self.speed.activated.connect(lambda _: panel.set_baud(self.speed.currentData()))
        self.note = label("", "note")
        self.note.setWordWrap(True)
        self.iss = label("", "status")
        self.iss.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("PACKET TOOLS", "title"))
        lay.addLayout(field("DIGIPEATER: SEND AGAIN WHAT IS HEARD", self.digi))
        lay.addWidget(self.note)
        lay.addLayout(field("SPEED", self.speed))
        lay.addWidget(button("SET UP FOR THE SPACE STATION", on_click=self._iss))
        lay.addWidget(self.iss)
        row = QHBoxLayout()
        row.addWidget(button("CLEAR THE LIST", on_click=panel.rx_view.clear))
        row.addWidget(button("CLOSE", "primary", on_click=self.accept))
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(600, win.width() - 60) if win else 600)
        self._digi_note()
        self.iss.setText(panel.iss_pass_text())

    def _digi_note(self) -> None:
        mode = self.ctx.settings.get("aprs_digi") or ""
        self.note.setText("Off: nothing is sent unless you send it." if not mode else
                          "ON: this station transmits by itself whenever it hears a packet asking to be repeated. "
                          "Stay with the radio, and switch it off when the event is over. "
                          + ("FILL-IN is the kind to run where the permanent digipeaters cannot hear the mobiles."
                             if mode == ax25.DIGI_FILL else
                             "FULL acts as a wide-area digipeater: only where there is none, or you will double "
                             "every packet in range."))

    def _digi(self) -> None:
        mode = self.digi.currentData()
        if mode and not self.panel._mycall():
            self.ctx.error("Set your callsign in SETUP > STATION first: a digipeater signs what it repeats.")
            self.digi.select_data("")
            mode = ""
        self.ctx.settings.set("aprs_digi", mode)
        self.panel.show_digi()
        self._digi_note()

    def _iss(self) -> None:
        self.panel.iss_setup()
        self.iss.setText(self.panel.iss_pass_text())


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
        self.dupes = ax25.Dupes()                # what has been repeated lately (digipeater)
        self.repeated = 0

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
        # the digipeater, the speed and the space station's set-up; it says DIGI ON while repeating
        self.tools_btn = button("TOOLS", on_click=lambda: PacketTools(self.window(), self).exec())
        row2.addWidget(self.tools_btn)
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
        self.show_digi()

    def show_digi(self) -> None:
        on = bool(self.ctx.settings.get("aprs_digi"))
        self.tools_btn.setText("DIGI ON" if on else "TOOLS")
        self.tools_btn.setProperty("kind", "danger" if on else "")
        restyle(self.tools_btn)

    def set_baud(self, baud: int) -> None:
        self.ctx.settings.set("pkt_baud", int(baud))
        self.page.set_mode("PKT")                # the DIGI page starts the mode again at the new speed

    # ---- the space station ---------------------------------------------------------------------
    def iss_setup(self) -> None:
        """Everything for a pass of the space station's digipeater: its frequency, FM, and ARISS
        as the path, so that BEACON and SEND go by way of it."""
        self.path.select_data("ARISS")
        self.ctx.settings.set("aprs_path", "ARISS")
        rig = self.ctx.rig
        if rig.connected:
            rig.set_freq(ISS_PACKET_HZ)
            rig.set_mode(Mode.FM)
        self.ctx.info("Set for the space station: 145.825 MHz FM both ways, packets addressed by way of ARISS. "
                      + ("" if rig.connected and rig.cat else "Put the radio there yourself. ")
                      + "One beacon or message a pass is plenty; it is shared by everyone under it.")

    def iss_pass_text(self) -> str:
        obs = self.ctx.observer()
        name = next((n for n in sat.load_cached_tle() if "ISS" in n.upper().split() or n.upper().startswith("ISS")),
                    None)
        if obs is None:
            return "Set your grid locator in SETUP > STATION to see when the space station next passes."
        if name is None:
            return "No orbital elements stored: SAT > UPDATE ELEMENTS while online, to see the next pass here."
        try:
            p = next(iter(sat.next_passes(sat.load_cached_tle()[name], obs, hours=36, min_el=8, limit=1)), None)
        except ValueError as e:
            return str(e)
        if p is None:
            return "The space station does not pass above 8° here in the next day and a half."
        now = sat.utcnow()
        if p.aos <= now <= p.los:
            return f"The space station is UP NOW until {p.los:%H:%M} UTC (highest {p.max_el:.0f}°)."
        mins = (p.aos - now).total_seconds() / 60
        return (f"Next pass of the space station: {p.aos:%H:%M} to {p.los:%H:%M} UTC, up to {p.max_el:.0f}°, in "
                f"{mins:.0f} minutes. The SAT page tracks it with the rotator.")

    # ---- what the DIGI page asks of a panel ------------------------------------------------
    @property
    def baud(self) -> int:
        return 9600 if int(self.ctx.settings.get("pkt_baud") or 1200) == 9600 else 1200

    def activate(self, mode: str) -> None:
        with self._lock:
            self.dem = ax25.Demodulator()
            self.dem9 = g3ruh.Demodulator()
        # 9600 baud needs the sound card's audio as it comes (48 kHz), from a radio's flat DATA socket
        self.ctx.audio.fast_sink = self._fast_sink if self.baud == 9600 else None
        if self.baud == 9600:
            self.rx_view.setPlaceholderText("9600-baud packet. The radio's DATA socket has to be set to 9600 "
                                            "(a menu on the radio), and the sound interface wired to it.")

    def deactivate(self) -> None:
        if self.ctx.audio.fast_sink == self._fast_sink:
            self.ctx.audio.fast_sink = None

    def _fast_sink(self, block) -> None:     # audio thread, 48 kHz
        with self._lock:
            frames = self.dem9.feed(block)
        for f in frames:
            self.heard.emit(f)

    def resume(self) -> None:
        pass

    def set_freq(self, hz: float) -> None:
        pass                                 # the tones are fixed

    def sink(self, block) -> None:           # audio thread
        if self.baud == 9600:
            return                               # that speed is decoded from the 48 kHz audio instead
        with self._lock:
            frames = self.dem.feed(block)
        for f in frames:
            self.heard.emit(f)

    def status(self, peak_db: float) -> str:
        return (f"IN {peak_db:+4.0f} dB   {self.count} packet{'s' if self.count != 1 else ''} heard"
                + ("   9600 BAUD" if self.baud == 9600 else ""))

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
        if ax25.via_space_station(frame):
            self.write("      >> REPEATED BY THE SPACE STATION")
            if mine:
                self.ctx.info("Your packet went up to the space station and came back down: it was repeated.")
        self._digipeat(frame)
        if rep.kind == "message" and me and (rep.addressee or "").upper().split("-")[0] == me.split("-")[0] and not mine:
            finding = self.ctx.inspect(rep.text or "")
            if finding and finding.opened:
                self.write(f"      >> {'DECRYPTED' if finding.kind == 'decrypted' else 'AUTHENTIC'}: {finding.text}")
            self.ctx.aprs_heard(rep)             # the banner, the sound, and the MAP page's list of messages
            if rep.msgid and self.ack_btn.isChecked():
                self._ack(frame.source, rep.msgid)

    def _digipeat(self, frame) -> None:
        """With the digipeater on: send again a packet that asks for it, once."""
        mode = self.ctx.settings.get("aprs_digi") or ""
        me = self._mycall()
        if not mode or not me:
            return
        again = ax25.digipeat(frame, me, mode)
        if again is None or not self.dupes.fresh(frame, time.monotonic()):
            return
        if self._transmit_frame(again):
            self.repeated += 1
            self.write(f"      [DIGI] repeated for {frame.source} as {','.join(again.path)}")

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
        except ValueError as e:
            self.ctx.error(f"That cannot be sent as a packet: {e}")
            return False
        return self._transmit_frame(frame)

    def _transmit_frame(self, frame) -> bool:
        fast = self.baud == 9600
        try:
            audio = (g3ruh.modulate(frame, amplitude=self.page.amplitude()) if fast
                     else ax25.modulate(frame, amplitude=self.page.amplitude()))
        except ValueError as e:
            self.ctx.error(f"That cannot be sent as a packet: {e}")
            return False
        return self.page.transmit(audio, fast=fast, kind="PKT")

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
