"""SIGNALS page: what is this signal? The Artemis signal identification database (sigid.py),
searched by the frequency and width of a signal found on the SCAN page, or by words."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QVBoxLayout, QWidget

from .. import sigid
from .widgets import button, confirm, field, label, touch_scroll


class SignalsPage(QWidget):
    progress = Signal(int, int)                  # from the download thread
    finished = Signal(object)                    # the number fetched, or the exception
    pictureReady = Signal(str, str)              # pageid, path ("" = none)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.db = sigid.Database()
        self.scan_choice = lambda: None          # set by the main window: the signal chosen on the SCAN page
        self.fetch = sigid._fetch                # how files are fetched (a stand-in in checks)
        self._busy = False
        self._rows: list = []

        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(150)
        touch_scroll(self.detail)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.list, 1)
        left.addWidget(self.detail)

        self.freq = QLineEdit()
        self.freq.setPlaceholderText("MHz")
        self.width = QLineEdit()
        self.width.setPlaceholderText("kHz")
        self.words = QLineEdit()
        self.words.setPlaceholderText("e.g. radar, FSK, time signal")
        for w in (self.freq, self.width, self.words):
            w.returnPressed.connect(self.search)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addLayout(field("FREQUENCY, MHz", self.freq))
        row.addLayout(field("WIDTH, kHz", self.width))
        pick = QHBoxLayout()
        pick.setSpacing(6)
        pick.addWidget(button("FROM SCAN", on_click=self.from_scan))
        pick.addWidget(button("FROM RADIO", on_click=self.from_radio))
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setMinimumHeight(60)
        self.picture.setWordWrap(True)
        self.get_btn = button("GET THE DATABASE", on_click=self.get)
        self.status = label("", "note")
        self.status.setWordWrap(True)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addLayout(row)
        right.addLayout(pick)
        right.addLayout(field("OR WORDS", self.words))
        right.addWidget(button("SEARCH", "primary", on_click=self.search))
        right.addWidget(self.picture, 1)
        right.addWidget(self.get_btn)
        right.addWidget(self.status)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(280)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)

        self.progress.connect(lambda done, total: self.status.setText(f"Fetching the database: {done} of {total}..."))
        self.finished.connect(self._fetched)
        self.pictureReady.connect(self._picture)
        self._say()

    # ---- the database itself ---------------------------------------------------------------------
    def _say(self) -> None:
        n = len(self.db.signals)
        self.get_btn.setText("UPDATE THE DATABASE" if n else "GET THE DATABASE")
        if n:
            self.status.setText(f"{n} kinds of signal, fetched {self.db.version or 'earlier'}. {sigid.CREDIT}.")
        else:
            self.status.setText("The signal database is not on this computer yet. GET THE DATABASE fetches it once "
                                "from the internet (about five hundred small files); after that this page needs no "
                                f"internet. {sigid.CREDIT}.")
            self.detail.setPlainText("")

    def get(self) -> None:
        if self._busy:
            return
        if not confirm(self.window(), "Fetch the signal identification database from the internet now? It is a few "
                       "hundred small public files from GitHub; nothing about you or this station is sent.",
                       "FETCH", danger=False, title="SIGNAL DATABASE"):
            return
        self._busy = True
        self.get_btn.setEnabled(False)
        stamp = time.strftime("%Y-%m-%d", time.gmtime())

        def work():
            try:
                self.finished.emit(self.db.download(self.progress.emit, self.fetch, stamp=stamp))
            except Exception as e:
                self.finished.emit(e)

        threading.Thread(target=work, name="sigid", daemon=True).start()

    def _fetched(self, result) -> None:
        self._busy = False
        self.get_btn.setEnabled(True)
        if isinstance(result, Exception):
            self.ctx.error(f"The signal database could not be fetched: {result}")
        else:
            self.ctx.info(f"Signal database fetched: {result} kinds of signal. This page now works with no internet.")
        self._say()
        self.search()

    # ---- searching ------------------------------------------------------------------------------------
    def from_scan(self) -> None:
        s = self.scan_choice()
        if s is None:
            self.ctx.error("Nothing is chosen on the SCAN page: tap a signal there first.")
            return
        self.freq.setText(f"{s.freq / 1e6:.4f}")
        self.width.setText(f"{s.width / 1e3:.1f}" if s.width else "")
        self.search()

    def from_radio(self) -> None:
        if not self.ctx.rig.connected:
            self.ctx.error("No radio is connected.")
            return
        self.freq.setText(f"{self.ctx.rig.state.freq / 1e6:.4f}")
        self.search()

    def search(self) -> None:
        try:
            f = float(self.freq.text().replace(",", ".")) * 1e6 if self.freq.text().strip() else 0.0
            w = float(self.width.text().replace(",", ".")) * 1e3 if self.width.text().strip() else 0.0
        except ValueError:
            self.ctx.error("The frequency in MHz and the width in kHz, as numbers.")
            return
        if not self.db.signals:
            return
        self._rows = self.db.match(f, w, self.words.text())
        self.list.clear()
        self.list.addItems([sig.line() for sig, _score in self._rows])
        if self._rows:
            self.list.setCurrentRow(0)
        else:
            self.detail.setPlainText("Nothing in the database fits that. Try without the width, or with other words.")
            self.picture.clear()

    def _row(self, row: int) -> None:
        if not 0 <= row < len(self._rows):
            return
        sig = self._rows[row][0]
        lines = [sig.title, f"Found on: {sig.freq_text()}"]
        if sig.bandwidth:
            lines.append(f"Width: {sig.width_text()}")
        for name, values in (("Modulation", sig.modulation), ("Mode", sig.mode), ("Kind", sig.category),
                             ("Where", sig.location)):
            if values:
                lines.append(f"{name}: {', '.join(values)}")
        self.detail.setPlainText("\n".join(lines) + "\n\n" + (sig.description or sig.short))
        self.picture.setText("" if sig.picture else "No picture of this one.")
        if sig.picture:
            threading.Thread(target=lambda: self.pictureReady.emit(sig.pageid, str(self.db.picture(sig, self.fetch) or "")),
                             name="sigid-picture", daemon=True).start()

    def _picture(self, pageid: str, path: str) -> None:
        row = self.list.currentRow()
        if not (0 <= row < len(self._rows)) or self._rows[row][0].pageid != pageid:
            return                               # another was chosen meanwhile
        pix = QPixmap(path) if path else QPixmap()
        if pix.isNull():
            self.picture.setText("Its waterfall picture is not on this computer and could not be fetched now.")
        else:
            self.picture.setPixmap(pix.scaled(self.picture.width(), max(60, self.picture.height()),
                                              Qt.KeepAspectRatio, Qt.SmoothTransformation))
