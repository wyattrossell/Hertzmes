"""The MAP page's APRS windows (MY APRS, MESSAGES) and the little pictures stations are drawn with."""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QPlainTextEdit,
                               QVBoxLayout, QWidget)

from .. import aprs_sms, aprs_symbols, ax25
from .widgets import FormDialog, TouchCombo, button, confirm, field, label, touch_scroll

SSIDS = (("", "NONE (A STATION AT HOME)"), ("-9", "-9  A CAR OR TRUCK"), ("-7", "-7  A HANDHELD"),
         ("-5", "-5  A PHONE OR TABLET"), ("-8", "-8  A BOAT OR CAMPER"), ("-1", "-1  A SECOND STATION"))
PATHS = (("WIDE1-1,WIDE2-1", "WIDE1-1,WIDE2-1  (MOBILE, USUAL)"), ("WIDE2-1", "WIDE2-1  (A STATION AT HOME)"),
         ("WIDE1-1", "WIDE1-1  (ONE HOP)"), ("", "NONE  (DIRECT ONLY)"), ("ARISS", "ARISS  (THE SPACE STATION)"))
DIGI_CHOICES = [(ax25.DIGI_OFF, "OFF"), (ax25.DIGI_FILL, "FILL-IN: REPEAT WIDE1-1"),
                (ax25.DIGI_WIDE, "FULL: REPEAT WIDEn-N TOO")]
FEED_NOTE = ("The internet feed logs in to the APRS network's servers with your callsign and asks for the stations "
             "round your place, rounded to about ten kilometres. It only receives: nothing you do here is sent to "
             "it. Switch it on?")


def draw_symbol(p: QPainter, mid: QPointF, shape: str, colour: QColor, ring: QPen) -> None:
    """A station on the map, as the kind of thing its APRS symbol says it is."""
    x, y = mid.x(), mid.y()
    p.setPen(ring)
    p.setBrush(colour)
    if shape == "car":
        p.drawRoundedRect(QRectF(x - 8, y - 4, 16, 8), 3, 3)
        p.setBrush(QColor(ring.color()))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(x - 4.5, y + 4.5), 2.2, 2.2)
        p.drawEllipse(QPointF(x + 4.5, y + 4.5), 2.2, 2.2)
    elif shape == "house":
        p.drawPolygon(QPolygonF([QPointF(x - 7, y - 1), QPointF(x, y - 8), QPointF(x + 7, y - 1), QPointF(x + 5, y - 1),
                                 QPointF(x + 5, y + 6), QPointF(x - 5, y + 6), QPointF(x - 5, y - 1)]))
    elif shape == "person":
        p.drawEllipse(QPointF(x, y - 5), 3.2, 3.2)
        p.drawPolygon(QPolygonF([QPointF(x - 4, y - 1), QPointF(x + 4, y - 1), QPointF(x + 2.5, y + 8),
                                 QPointF(x - 2.5, y + 8)]))
    elif shape == "digi":                        # a star: it passes others on
        p.drawPolygon(QPolygonF([QPointF(x, y - 8), QPointF(x + 2.4, y - 2.4), QPointF(x + 8, y), QPointF(x + 2.4, y + 2.4),
                                 QPointF(x, y + 8), QPointF(x - 2.4, y + 2.4), QPointF(x - 8, y),
                                 QPointF(x - 2.4, y - 2.4)]))
    elif shape == "weather":
        p.drawEllipse(mid, 6.0, 6.0)
        p.setPen(QPen(ring.color(), 1.6))
        p.drawLine(QPointF(x, y - 6), QPointF(x, y + 6))
        p.drawLine(QPointF(x - 6, y), QPointF(x + 6, y))
    elif shape == "boat":
        p.drawPolygon(QPolygonF([QPointF(x - 8, y), QPointF(x + 8, y), QPointF(x + 5, y + 6), QPointF(x - 5, y + 6)]))
        p.drawPolygon(QPolygonF([QPointF(x, y - 9), QPointF(x + 6, y - 1), QPointF(x, y - 1)]))
    elif shape == "air":
        p.drawPolygon(QPolygonF([QPointF(x, y - 9), QPointF(x + 2, y - 2), QPointF(x + 9, y + 2), QPointF(x + 2, y + 2),
                                 QPointF(x + 3, y + 8), QPointF(x - 3, y + 8), QPointF(x - 2, y + 2),
                                 QPointF(x - 9, y + 2), QPointF(x - 2, y - 2)]))
    elif shape == "balloon":
        p.drawEllipse(QPointF(x, y - 3), 5.5, 6.5)
        p.setPen(QPen(ring.color(), 1.4))
        p.drawLine(QPointF(x, y + 3.5), QPointF(x, y + 9))
    else:
        p.drawEllipse(mid, 5.5, 5.5)


class AprsDialog(QDialog):
    """MY APRS: how this station appears on other people's maps, where its packets go, and the
    internet feed. Two of its buttons close it and wait for a tap on the map."""

    def __init__(self, parent, page):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx = page, page.ctx
        self.arm = ""                            # "spot" or "object": what the next tap on the map is for
        s = self.ctx.settings
        self.ssid = TouchCombo()
        for value, text in SSIDS:
            self.ssid.addItem(text, value)
        self.ssid.select_data(s.get("aprs_ssid") or "")
        self.symbol = TouchCombo()
        for sym, name in aprs_symbols.CHOICES:
            self.symbol.addItem(name.upper(), sym)
        if not self.symbol.select_data(s.get("aprs_symbol") or "/-"):
            self.symbol.addItem(aprs_symbols.describe(s.get("aprs_symbol")) or str(s.get("aprs_symbol")),
                                s.get("aprs_symbol"))
            self.symbol.select_data(s.get("aprs_symbol"))
        self.path = TouchCombo()
        for value, text in PATHS:
            self.path.addItem(text, value)
        if not self.path.select_data(s.get("aprs_path")):
            self.path.addItem(str(s.get("aprs_path")), s.get("aprs_path"))
            self.path.select_data(s.get("aprs_path"))
        self.comment = QLineEdit(s.get("aprs_comment") or "")
        self.comment.setMaxLength(43)
        self.every = TouchCombo()
        for minutes in (2, 5, 10, 30):
            self.every.addItem(f"{minutes} MINUTES", minutes)
        self.every.select_data(int(s.get("aprs_beacon_min") or 10))
        self.freq = QLineEdit(f"{int(s.get('aprs_freq') or 144_390_000) / 1e6:.3f}")
        self.tune_btn = button("TUNE THE RADIO TO IT", on_click=self._tune)
        self.spot_btn = button("MY SPOT: TAP THE MAP", on_click=lambda: self._arm("spot"))
        self.object_btn = button("PUT AN OBJECT ON THE MAP", on_click=lambda: self._arm("object"))
        self.feed = button("INTERNET FEED", checkable=True)
        self.feed.setChecked(bool(s.get("aprsis")))
        self.feed.clicked.connect(self._feed)
        self.km = TouchCombo()
        for km in (50, 100, 150, 300, 500):
            self.km.addItem(f"{km} km ROUND ME", km)
        self.km.select_data(int(s.get("aprsis_km") or 150))
        self.ack = button("", checkable=True)    # answering is a transmission: off unless asked for
        self.ack.setChecked(bool(s.get("aprs_ack")))
        self.ack.toggled.connect(self._ack)
        self._ack(self.ack.isChecked())
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(8)
        g.addLayout(field(f"SENT AS {self.ctx.settings.get('callsign') or '(NO CALLSIGN)'} +", self.ssid), 0, 0)
        g.addLayout(field("MY SYMBOL ON THE MAP", self.symbol), 0, 1)
        g.addLayout(field("PATH (WHO REPEATS IT)", self.path), 0, 2)
        g.addLayout(field("WORDS SENT WITH MY POSITION", self.comment), 1, 0, 1, 2)
        g.addLayout(field("BEACON WITHOUT GPS: EVERY", self.every), 1, 2)
        g.addLayout(field("APRS FREQUENCY, MHz", self.freq), 2, 0)
        g.addLayout(field("THE RADIO", self.tune_btn), 2, 1)
        g.addLayout(field("WHERE I AM, WITHOUT GPS", self.spot_btn), 2, 2)
        g.addLayout(field("STATIONS BEYOND RADIO RANGE", self.feed), 3, 0)
        g.addLayout(field("HOW FAR", self.km), 3, 1)
        g.addLayout(field("FOR AN EVENT (CHECKPOINT, AID STATION)", self.object_btn), 3, 2)
        self.tools_btn = button("PACKET TOOLS", on_click=lambda: PacketTools(self, self.page).exec())
        self.heard_btn = button("PACKETS HEARD", on_click=lambda: PacketsHeard(self, self.page).exec())
        g.addLayout(field("A MESSAGE FOR ME ARRIVES", self.ack), 4, 0)
        g.addLayout(field("DIGIPEATER, 9600 BAUD, SPACE STATION", self.tools_btn), 4, 1)
        g.addLayout(field("EVERYTHING THE RADIO HEARS", self.heard_btn), 4, 2)
        for col in range(3):                     # three equal columns, whatever the longest entry of a box is
            g.setColumnStretch(col, 1)
            g.setColumnMinimumWidth(col, 150)
        self.note = label("", "note")
        self.note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("MY APRS", "title"))
        lay.addLayout(g)
        lay.addWidget(self.note)
        lay.addWidget(button("CLOSE", "primary", on_click=self.accept))
        win = parent.window() if parent else None
        self.setMinimumWidth(min(820, win.width() - 30) if win else 820)
        self._say()

    def _say(self) -> None:
        place = self.page.my_place()
        where = f"Your position is taken from {place[2]}." if place else \
            "Where you are is not known: set your grid in SETUP > STATION, or tap MY SPOT."
        self.note.setText(f"{where} Internet feed: {self.ctx.aprs_feed_state}. APRS is 144.390 MHz in North America "
                          "and 144.800 MHz in Europe.")

    def keep(self) -> bool:
        """Store what the boxes say. False (with a banner) if the frequency is not one."""
        s = self.ctx.settings
        try:
            hz = int(round(float(self.freq.text().replace(",", ".")) * 1e6))
            if not 28_000_000 <= hz <= 1_300_000_000:
                raise ValueError
        except ValueError:
            self.ctx.error("The APRS frequency in megahertz, such as 144.390.")
            return False
        s.set("aprs_freq", hz)
        s.set("aprs_ssid", self.ssid.currentData() or "")
        s.set("aprs_symbol", self.symbol.currentData() or "/-")
        s.set("aprs_path", self.path.currentData() or "")
        s.set("aprs_comment", self.comment.text().strip())
        s.set("aprs_beacon_min", int(self.every.currentData() or 10))
        if int(self.km.currentData() or 150) != int(s.get("aprsis_km") or 150):
            s.set("aprsis_km", int(self.km.currentData()))
            if s.get("aprsis"):
                self.ctx.apply_aprsis()
        return True

    def accept(self) -> None:
        if self.keep():
            super().accept()

    def _arm(self, what: str) -> None:
        if self.keep():
            self.arm = what
            super().accept()

    def _tune(self) -> None:
        if self.keep():
            self.page.tune_aprs()

    def _ack(self, on: bool) -> None:
        self.ack.setText("AUTO ACK: ON" if on else "AUTO ACK: OFF")
        self.ctx.settings.set("aprs_ack", bool(on))

    def _feed(self) -> None:
        on = self.feed.isChecked()
        if on and not confirm(self, FEED_NOTE, "SWITCH ON", danger=False):
            self.feed.setChecked(False)
            return
        self.ctx.settings.set("aprsis", bool(on))
        self.ctx.apply_aprsis()
        self._say()


class PacketTools(QDialog):
    """The less-used packet switches: repeating what is heard (a digipeater), the speed, and
    setting up for the space station's digipeater."""

    def __init__(self, parent, page):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx = page, page.ctx
        self.digi = TouchCombo()
        for value, text in DIGI_CHOICES:
            self.digi.addItem(text, value)
        self.digi.select_data(self.ctx.settings.get("aprs_digi") or "")
        self.digi.activated.connect(lambda _: self._digi())
        self.speed = TouchCombo()
        for baud, text in ((1200, "1200: ORDINARY PACKET AND APRS"), (9600, "9600: THE RADIO'S 9600 DATA PORT")):
            self.speed.addItem(text, baud)
        self.speed.select_data(page.baud)
        self.speed.activated.connect(lambda _: page.set_baud(self.speed.currentData()))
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
        lay.addWidget(button("CLOSE", "primary", on_click=self.accept))
        win = page.window()
        self.setMinimumWidth(min(600, win.width() - 60) if win else 600)
        self._digi_note()
        self.iss.setText(page.iss_pass_text())

    def _digi_note(self) -> None:
        mode = self.ctx.settings.get("aprs_digi") or ""
        self.note.setText("Off: nothing is sent unless you send it." if not mode else
                          "ON while the MAP page is showing: this station transmits by itself whenever it hears a "
                          "packet asking to be repeated. Stay with the radio, and switch it off when the event is "
                          "over. " + ("FILL-IN is the kind to run where the permanent digipeaters cannot hear the "
                                      "mobiles." if mode == ax25.DIGI_FILL else
                                      "FULL acts as a wide-area digipeater: only where there is none, or you will "
                                      "double every packet in range."))

    def _digi(self) -> None:
        mode = self.digi.currentData()
        if mode and not (self.ctx.settings.get("callsign") or "").strip():
            self.ctx.error("Set your callsign in SETUP > STATION first: a digipeater signs what it repeats.")
            self.digi.select_data("")
            mode = ""
        self.ctx.settings.set("aprs_digi", mode)
        self.page.show_digi()
        self._digi_note()

    def _iss(self) -> None:
        self.page.iss_setup()
        self.iss.setText(self.page.iss_pass_text())


class PacketsHeard(QDialog):
    """Every packet the radio has heard while the MAP page was showing, whatever it was."""

    def __init__(self, parent, page):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page = page
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(400)
        self.view.setPlaceholderText("Packets heard appear here while the MAP page is showing. APRS is on "
                                     "144.390 MHz; the space station's digipeater is on 145.825 MHz.")
        self.view.setMinimumHeight(240)
        touch_scroll(self.view)
        if page.packets:
            self.view.setPlainText("\n".join(page.packets))
        self.count = label("", "note")
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CLEAR THE LIST", on_click=self._clear))
        row.addWidget(button("CLOSE", "primary", on_click=self.accept))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("PACKETS HEARD", "title"))
        lay.addWidget(self.view, 1)
        lay.addWidget(self.count)
        lay.addLayout(row)
        win = page.window()
        self.setMinimumWidth(min(780, win.width() - 40) if win else 780)
        page.packetLine.connect(self._line)
        self._say()
        self.view.moveCursor(self.view.textCursor().MoveOperation.End)

    def _say(self) -> None:
        n = self.page.packet_count
        self.count.setText(f"{n} packet{'s' if n != 1 else ''} heard" + (f", {self.page.repeated} repeated"
                           if self.page.repeated else "") + ("   9600 BAUD" if self.page.baud == 9600 else ""))

    def _line(self, line: str) -> None:
        try:
            self.view.appendPlainText(line)
            self.view.ensureCursorVisible()
            self._say()
        except RuntimeError:                     # the window has gone
            pass

    def _clear(self) -> None:
        self.page.packets.clear()
        self.view.clear()


class AprsMessages(QDialog):
    """Messages to and from this station by APRS."""

    def __init__(self, parent, page, to: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx, self.to = page, page.ctx, to
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)
        lay.addWidget(label("APRS MESSAGES", "title"))
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.setMinimumHeight(180)
        lay.addWidget(self.list, 1)
        note = label("Sent through the radio on the RIG page, on the APRS frequency: anyone can read them. A "
                     "message is sent again (after 30 s, then 1, 2 and 4 minutes, when the channel is free and "
                     "the MAP page is showing) until the other station says it has it.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CLOSE", on_click=self.accept))
        self.reply_btn = button("REPLY", on_click=self._reply)
        self.new_btn = button(f"MESSAGE TO {to}" if to else "NEW MESSAGE", "primary", on_click=self._new)
        self.text_btn = button("TEXT A PHONE", on_click=lambda: self._text(""))
        row.addWidget(self.reply_btn)
        row.addWidget(self.text_btn)
        row.addWidget(self.new_btn)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 60) if win else 700)
        self.ctx.aprsInbox.connect(self._fill)
        self._fill()

    def _fill(self) -> None:
        try:
            self.list.clear()
        except RuntimeError:                     # the window has gone
            return
        self.rows = list(reversed(self.ctx.aprs_mail))
        for m in self.rows:
            when = time.strftime("%H:%M", time.gmtime(m["when"]))
            phone = aprs_sms.parse(m["text"]) if aprs_sms.is_gateway(m["call"]) else None
            m["phone"] = phone[0] if phone else ""
            who = aprs_sms.Phones(self.ctx.settings).named(phone[0]) if phone else ""
            if m["dir"] == "in" and phone:
                text = f"{when}  TEXT FROM {who}: {phone[1]}"
            elif m["dir"] == "in":
                text = f"{when}  FROM {m['call']}: {m['text']}" + ("  (internet)" if m["via"] != "radio" else "")
            elif phone:                          # "they have it" here is the gateway, not the telephone
                text = f"{when}  TEXT TO {who}: {phone[1]}  " + ("(THE GATEWAY HAS IT)" if m["acked"] else
                                                                 self._waiting(m, "not at the gateway yet"))
            else:
                text = f"{when}  TO {m['call']}: {m['text']}  " + ("(THEY HAVE IT)" if m["acked"] else
                                                                   self._waiting(m, "not acknowledged yet"))
            self.list.addItem(text)
        self.reply_btn.setEnabled(any(m["dir"] == "in" for m in self.rows))

    @staticmethod
    def _waiting(m, words: str) -> str:
        tries = int(m.get("tries") or 1)
        if m.get("gave_up"):
            return f"(NO ANSWER AFTER {tries} TRIES)"
        return f"({words}, sent {tries} times)" if tries > 1 else f"({words})"

    def _ask(self, to: str) -> None:
        fields = [("to", "TO (CALLSIGN)", to, False), ("text", "MESSAGE (67 LETTERS AT MOST)", "", False)]
        v = FormDialog.ask(self.window(), "AN APRS MESSAGE", fields, "SEND")
        if v is not None and self.page.send_message(v["to"], v["text"]):
            self._fill()

    def _new(self) -> None:
        self._ask(self.to)

    def _reply(self) -> None:
        row = self.list.currentRow()
        m = self.rows[row] if 0 <= row < len(self.rows) else next((m for m in self.rows if m["dir"] == "in"), None)
        if m is not None and m.get("phone"):     # a text from a telephone is answered as a text
            self._text(m["phone"])
        elif m is not None:
            self._ask(m["call"])

    def _text(self, to: str) -> None:
        if TextDialog(self.window(), self.page, to).exec() == QDialog.Accepted:
            self._fill()


class TextDialog(QDialog):
    """A text to a mobile telephone through the APRS text gateway: the number is put in the form the
    gateway takes, the room left is counted, and what will really go out is shown."""

    def __init__(self, parent, page, to: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx = page, page.ctx
        self.phones = aprs_sms.Phones(self.ctx.settings)
        self.to = QLineEdit(to)
        self.name = QLineEdit(self.phones.name(to) if to else "")
        self.name.setMaxLength(20)
        self.text = QLineEdit()
        self.goes = label("", "note")
        self.goes.setWordWrap(True)
        me = self.ctx.aprs_call() or "your callsign"
        note = label(f"The telephone's number has to be signed up first at {aprs_sms.OPT_IN} (its owner does that "
                     "once; so should yours). It goes by radio to the gateway station SMS, in clear, for anyone to "
                     f"read. To write back, the telephone answers that text beginning @{me} and a space. Switch "
                     "MY APRS > AUTO ACK on, or the gateway sends each answer three times. Not for emergencies.",
                     "note")
        note.setWordWrap(True)
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        self.contacts_btn = button("CONTACTS", on_click=self._contacts)
        self.contacts_btn.setMinimumWidth(110)
        to_row = QWidget()
        h = QHBoxLayout(to_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(self.to, 1)
        h.addWidget(self.contacts_btn)
        g.addLayout(field("TELEPHONE NUMBER (AREA CODE FIRST) OR A NAME FROM THE ADDRESS BOOK", to_row), 0, 0)
        g.addLayout(field("NAME FOR IT (KEPT HERE, NOT SENT)", self.name), 0, 1)
        self.cap = label("THE TEXT", "caption")
        g.addWidget(self.cap, 1, 0, 1, 2)
        g.addWidget(self.text, 2, 0, 1, 2)
        g.setColumnStretch(0, 3)
        g.setColumnStretch(1, 2)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.missed_btn = button("GET TEXTS I MISSED", on_click=self._missed)
        self.send_btn = button("SEND TEXT", "primary", on_click=self._send)
        row.addWidget(self.missed_btn)
        row.addWidget(self.send_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("TEXT A PHONE BY APRS", "title"))
        lay.addLayout(g)
        lay.addWidget(self.goes)
        lay.addWidget(note)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(760, win.width() - 40) if win else 760)
        self._group = None                      # (the words shown in the box, [(digits, name)]) once a group is chosen
        self.to.textChanged.connect(self._to_edited)
        self.text.textChanged.connect(self._look)
        self._look()

    def _number(self) -> str:
        return self.phones.find(self.to.text())

    def _to_edited(self) -> None:
        if self._group and self.to.text() != self._group[0]:
            self._group = None                  # typed over: back to one telephone
            self.name.setEnabled(True)
        self._look()

    def _contacts(self) -> None:
        """Fill the number (and name) from the address book: one person, or everyone in a group."""
        from . import contacts_ui

        got = contacts_ui.pick(self, self.ctx, "phone")
        if got is None or not got.contacts:
            return
        if got.group:
            shown = f"EVERYONE IN {got.group} ({len(got.contacts)})"
            self._group = (shown, [(c.phone, c.name) for c in got.contacts])
            self.to.setText(shown)
            self.name.clear()
            self.name.setEnabled(False)
        else:
            c = got.contacts[0]
            self._group = None
            self.name.setEnabled(True)
            self.to.setText(aprs_sms.pretty(c.phone))
            self.name.setText(c.name)
        self._look()

    def _look(self) -> None:
        """Say what will go out, or what is wrong, as it is typed."""
        if self._group:
            names = ", ".join(n for _, n in self._group[1][:6]) + (" ..." if len(self._group[1]) > 6 else "")
            room = min(aprs_sms.room(d) for d, _ in self._group[1])
            words = aprs_sms.plain(self.text.text())
            self.text.setMaxLength(room + 40)
            self.cap.setText(f"THE TEXT ({len(words)} OF {room} LETTERS)")
            self.goes.setText(f"Too long by {len(words) - room}. Shorten it." if len(words) > room else
                              f"The same text goes to each, one after another: {names}.")
            return
        try:
            digits = self._number()
        except ValueError as e:
            self.cap.setText("THE TEXT")
            self.goes.setText(str(e) if self.to.text().strip() else "Type the number: 6065550123 or 606-555-0123.")
            return
        room = aprs_sms.room(digits)
        words = aprs_sms.plain(self.text.text())
        self.text.setMaxLength(room + 40)
        self.cap.setText(f"THE TEXT ({len(words)} OF {room} LETTERS)")
        gone = aprs_sms.lost_in(self.text.text())
        if len(words) > room:
            self.goes.setText(f"Too long by {len(words) - room}. Shorten it, or send it as two texts.")
        elif not words:
            self.goes.setText(f"To {self.phones.named(digits)}.")
        else:
            self.goes.setText(f"Goes out as:  @{digits} {words}"
                              + (f"   (left out, a packet cannot carry them: {gone})" if gone else ""))

    def _send(self) -> None:
        if self._group:                          # each member is a transmission of its own; the page queues them
            members = self._group[1]
            sent = sum(1 for digits, _ in members if self.page.send_text(digits, self.text.text()))
            if sent:
                self.ctx.info(f"{sent} of {len(members)} texts queued to go out, one after another.")
                self.accept()
            return
        try:
            digits = self._number()
        except ValueError as e:
            self.ctx.error(str(e))
            return
        if self.page.send_text(digits, self.text.text()):
            if self.name.text().strip() or self.phones.name(digits):
                try:
                    self.phones.keep(digits, self.name.text())
                except ValueError as e:          # the address book would not take it: the text went anyway
                    self.ctx.error(str(e))
            self.accept()

    def _missed(self) -> None:
        if self.page.ask_texts():
            self.accept()
