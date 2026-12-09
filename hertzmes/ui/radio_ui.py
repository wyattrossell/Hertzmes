"""Two windows for SETUP > RADIOS: finding a radio in the library, and the settings an old or
unusual radio needs that the ordinary form has no room for."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QSizePolicy, QVBoxLayout)

from ..rig import hamlib_run, models
from .widgets import TouchCombo, button, field, label, touch_scroll

STAR = "★ "
KINDS = {"icom": "Icom CI-V", "yaesu": "Yaesu CAT", "yaesu_legacy": "Yaesu 5-byte CAT", "kenwood": "Kenwood CAT",
         "elecraft": "Elecraft CAT", "qrplabs": "QRP Labs CAT", "tmv71": "Kenwood TM-V71 CAT", "hamlib": "through Hamlib",
         "manual": "no CAT: sound and keying", "sdr": "receiver", "sim": "pretend radio"}


def how(model) -> str:
    """How the program reaches a radio, in two or three words."""
    return KINDS.get(model.protocol, model.protocol)


class RadioPicker(QDialog):
    """Every radio in the library, searched by typing: favourites first and marked."""

    SHOWN = 250

    def __init__(self, parent, ctx, favorite_ids=(), current: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.favorites = list(dict.fromkeys(favorite_ids))
        self.chosen = ""
        self._count = ""
        self.search = QLineEdit()
        self.search.setPlaceholderText("type part of the name: ic 7300, ft817, ts 440, orion, baofeng ...")
        self.search.textChanged.connect(self._fill)
        self.maker = TouchCombo()
        self.maker.addItem("ALL MAKERS", "")
        for name in models.makers():
            self.maker.addItem(name.upper()[:26], name)
        self.maker.activated.connect(lambda _: self._fill())
        self.list = QListWidget()
        self.list.setObjectName("decodes")
        touch_scroll(self.list)
        self.list.itemDoubleClicked.connect(lambda _item: self._use())
        self.list.currentItemChanged.connect(self._about)
        self.info = label("", "note")
        self.info.setWordWrap(True)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.info.setMinimumHeight(48)
        self.info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.use_btn = button("USE THIS RADIO", "primary", on_click=self._use)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("FIND A RADIO", self.search), 3)
        top.addLayout(field("MAKER", self.maker), 2)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject), 1)
        row.addWidget(self.use_btn, 2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addLayout(top)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.info)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(760, win.width() - 40) if win else 760)
        self.setMinimumHeight(min(470, win.height() - 40) if win else 470)
        self._fill()
        if current:
            for i in range(self.list.count()):
                if self.list.item(i).data(Qt.UserRole) == current:
                    self.list.setCurrentRow(i)
                    break
        self.search.setFocus()

    def matches(self) -> list:
        found = models.search(self.search.text())
        maker = self.maker.currentData()
        if maker:
            found = [m for m in found if m.maker == maker]
        favs = [m for fid in self.favorites for m in found if m.id == fid]
        return favs + [m for m in found if m.id not in self.favorites]

    def _fill(self, _text=None) -> None:
        found = self.matches()
        more = f"   Showing the first {self.SHOWN}: type more of the name." if len(found) > self.SHOWN else ""
        self._count = f"{len(found)} of {len(models.MODELS)} radios.{more}"
        self.list.blockSignals(True)
        self.list.clear()
        accent = QColor(self.ctx.colors.get("accent", "#ffb000"))
        for m in found[:self.SHOWN]:
            fav = m.id in self.favorites
            item = QListWidgetItem(f"{STAR if fav else ''}{m.label}      [{how(m)}]")
            item.setData(Qt.UserRole, m.id)
            if fav:
                item.setForeground(accent)
            self.list.addItem(item)
        if found:
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self._about(self.list.currentItem())
        self.use_btn.setEnabled(bool(found))

    def _about(self, item, _old=None) -> None:
        if item is None:
            self.info.setText(self._count + "  Nothing matches: a radio that is not listed can still be set up "
                              "under GENERIC, with ADVANCED for anything unusual about it.")
            return
        m = models.get(item.data(Qt.UserRole))
        self.info.setText(self._count + "  " + (m.note or f"{m.label}: {how(m)}, {m.coverage}."))

    def _use(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            self.chosen = item.data(Qt.UserRole)
            self.accept()


class AdvancedDialog(QDialog):
    """What an old or home-made radio may need: how the serial port is framed, a line held on
    to power the interface, more patience, and for a radio only Hamlib knows, its number.
    Everything left at "usual" changes nothing."""

    ABOUT = ("Leave everything at USUAL unless the radio's manual says otherwise. Older radios often want 4800 "
             "baud with TWO STOP BITS (older Kenwoods, most older Yaesus); some Kenwoods need RTS/CTS handshake; "
             "a level converter that has no power supply of its own takes it from DTR or RTS, which must then be "
             "HELD ON (never the line that keys the transmitter); and a slow radio may need a longer wait or a "
             "pause between commands.")
    _tested = Signal(str)

    def __init__(self, parent, ctx, values: dict, model):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.values = dict(values)

        def combo(pairs, key):
            c = TouchCombo()
            for text, data in pairs:
                c.addItem(text, data)
            c.select_data(self.values.get(key) or pairs[0][1])
            return c

        usual_stop = f"USUAL ({model.stopbits})"
        self.databits = combo((("USUAL (8)", 0), ("8", 8), ("7", 7)), "databits")
        self.parity = combo((("USUAL (NONE)", ""), ("NONE", "N"), ("EVEN", "E"), ("ODD", "O")), "parity")
        self.stopbits = combo(((usual_stop, 0), ("1", 1), ("2", 2)), "stopbits")
        self.handshake = combo((("NONE", ""), ("RTS / CTS", "rtscts"), ("XON / XOFF", "xonxoff")), "handshake")
        self.dtr = combo((("OFF", ""), ("HELD ON", "high")), "dtr")
        self.rts = combo((("OFF", ""), ("HELD ON", "high")), "rts")
        self.timeout = combo((("USUAL", 0), ("0.3 s", 300), ("1 s", 1000), ("2 s", 2000), ("3 s", 3000),
                              ("5 s", 5000)), "timeout_ms")
        self.pace = combo((("NONE", 0), ("20 ms", 20), ("50 ms", 50), ("100 ms", 100), ("200 ms", 200),
                           ("500 ms", 500)), "pace_ms")
        self.hamlib_id = QLineEdit(str(self.values.get("hamlib_id") or ""))
        self.hamlib_id.setMaxLength(6)
        self.hamlib_id.setPlaceholderText(f"{model.hamlib_id}" if model.hamlib_id > 0 else "e.g. 1021")
        self.hamlib_args = QLineEdit(self.values.get("hamlib_args") or "")
        self.hamlib_args.setPlaceholderText("--set-conf=...")
        self.hamlib_dir = QLineEdit(ctx.settings.get("hamlib_dir") or "")
        self.hamlib_dir.setPlaceholderText("found by itself if Hamlib or WSJT-X is installed")
        self.status = label("", "note")
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setMinimumHeight(34)
        self.status.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(4)
        g.addLayout(field("DATA BITS", self.databits), 0, 0)
        g.addLayout(field("PARITY", self.parity), 0, 1)
        g.addLayout(field("STOP BITS", self.stopbits), 0, 2)
        g.addLayout(field("HANDSHAKE", self.handshake), 0, 3)
        g.addLayout(field("DTR LINE", self.dtr), 1, 0)
        g.addLayout(field("RTS LINE", self.rts), 1, 1)
        g.addLayout(field("WAIT FOR AN ANSWER", self.timeout), 1, 2)
        g.addLayout(field("PAUSE AFTER A COMMAND", self.pace), 1, 3)
        g.addLayout(field("HAMLIB RIG NUMBER", self.hamlib_id), 2, 0)
        g.addLayout(field("EXTRA OPTIONS FOR RIGCTLD", self.hamlib_args), 2, 1)
        g.addLayout(field("HAMLIB'S FOLDER (ALL RADIOS)", self.hamlib_dir), 2, 2, 1, 2)
        for col in range(4):
            g.setColumnStretch(col, 1)
        about = label(self.ABOUT, "note")
        about.setWordWrap(True)
        about.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject), 1)
        self.find_btn = button("FIND HAMLIB", on_click=self._find)
        row.addWidget(self.find_btn, 1)
        row.addWidget(button("USUAL FOR ALL", on_click=self._usual), 1)
        row.addWidget(button("OK", "primary", on_click=self._ok), 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("ADVANCED: FOR OLD AND UNUSUAL RADIOS", "caption"))
        lay.addWidget(about)
        lay.addLayout(g)
        lay.addWidget(self.status)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(790, win.width() - 40) if win else 790)
        self._tested.connect(self._found)

    def result_values(self) -> dict:
        return dict(self.values)

    def _usual(self) -> None:
        for c in (self.databits, self.parity, self.stopbits, self.handshake, self.dtr, self.rts, self.timeout,
                  self.pace):
            c.setCurrentIndex(0)
        self.hamlib_id.clear()
        self.hamlib_args.clear()
        self.status.setText("Everything is back to the usual. OK keeps that.")

    def _find(self) -> None:
        folder = self.hamlib_dir.text().strip()
        self.find_btn.setEnabled(False)
        self.status.setText("Looking for Hamlib's rigctld...")

        def work():
            text = hamlib_run.version(folder)
            self._tested.emit(text or ("Not found in that folder." if folder else hamlib_run.MISSING))

        threading.Thread(target=work, name="find-hamlib", daemon=True).start()

    def _found(self, text: str) -> None:
        self.find_btn.setEnabled(True)
        self.status.setText(text)

    def _ok(self) -> None:
        text = self.hamlib_id.text().strip()
        try:
            number = int(text) if text else 0
            if number < 0:
                raise ValueError
        except ValueError:
            self.status.setText("The Hamlib rig number is a whole number, such as 1021 (rigctl -l lists them).")
            return
        if self.rts.currentData() and self.handshake.currentData() == "rtscts":
            self.status.setText("With RTS / CTS handshake the RTS line is the port's own to work: it cannot also "
                                "be held on.")
            return
        self.values = {"databits": self.databits.currentData(), "parity": self.parity.currentData(),
                       "stopbits": self.stopbits.currentData(), "handshake": self.handshake.currentData(),
                       "dtr": self.dtr.currentData(), "rts": self.rts.currentData(),
                       "timeout_ms": self.timeout.currentData(), "pace_ms": self.pace.currentData(),
                       "hamlib_id": number, "hamlib_args": self.hamlib_args.text().strip()}
        folder = self.hamlib_dir.text().strip()
        if folder != (self.ctx.settings.get("hamlib_dir") or ""):
            self.ctx.settings.set("hamlib_dir", folder)
            hamlib_run.where = folder
        self.accept()


ADVANCED_KEYS = ("databits", "parity", "stopbits", "handshake", "dtr", "rts", "timeout_ms", "pace_ms", "hamlib_id",
                 "hamlib_args")


def advanced_of(preset) -> dict:
    return {k: getattr(preset, k) for k in ADVANCED_KEYS}


def advanced_words(values: dict) -> str:
    """What has been changed from the usual, in a few words ("" when nothing has)."""
    parts = []
    if values.get("databits"):
        parts.append(f"{values['databits']} data bits")
    if values.get("parity"):
        parts.append({"N": "no parity", "E": "even parity", "O": "odd parity"}[values["parity"]])
    if values.get("stopbits"):
        parts.append(f"{values['stopbits']} stop bit" + ("s" if values["stopbits"] == 2 else ""))
    if values.get("handshake"):
        parts.append({"rtscts": "RTS/CTS", "xonxoff": "XON/XOFF"}[values["handshake"]])
    for line in ("dtr", "rts"):
        if values.get(line) == "high":
            parts.append(f"{line.upper()} held on")
    if values.get("timeout_ms"):
        parts.append(f"waits {values['timeout_ms'] / 1000:g} s")
    if values.get("pace_ms"):
        parts.append(f"{values['pace_ms']} ms between commands")
    if values.get("hamlib_id"):
        parts.append(f"Hamlib rig {values['hamlib_id']}")
    if values.get("hamlib_args"):
        parts.append("extra rigctld options")
    return ", ".join(parts)
