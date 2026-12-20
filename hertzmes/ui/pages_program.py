"""PROGRAM page: radio memory channels, the way the CHIRP programming software works. A table of channels
that can be opened from and saved to CHIRP CSV files (RepeaterBook's CHIRP exports too), edited here, and, for
a Kenwood TM-V71A on its PC cable, read from the radio and written back. Nothing here keys a radio or changes
its frequency: it only reads and writes the radio's memory channels."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QFileDialog,
                               QLineEdit, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import codeplug, repeaters
from ..rig.kenwood_tmv71 import DCS_CODES, TONES
from .widgets import FormDialog, TouchCombo, button, confirm, field, label, touch_scroll

COLS = ("!", "CH", "NAME", "MHZ", "DUPLEX", "TONE", "MODE")
WIDTHS = {0: 26, 1: 40, 3: 82, 4: 74, 5: 76, 6: 46}      # the name column takes what is left


def _mhz_text(hz: int) -> str:
    t = f"{hz / 1e6:.5f}".rstrip("0")
    return t + "0" * (3 - len(t.split(".")[1])) if "." in t else t


def _mhz(text: str, what: str) -> int:
    try:
        v = float(text.strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"{what}: type a number in MHz, such as 146.940") from None
    if v <= 0:
        raise ValueError(f"{what}: it must be above zero")
    return int(round(v * 1e6))


class ChannelDialog(QDialog):
    """Add or change one channel. Touch-sized fields; ENTER accepts, ESC cancels."""

    def __init__(self, parent, ch: codeplug.Channel, taken: set, title: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.original, self.taken = ch, set(taken)
        self.result_channel: codeplug.Channel | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label(title, "title"))
        self.number = QLineEdit(str(ch.number))
        self.name = QLineEdit(ch.name)
        self.freq = QLineEdit(f"{ch.freq / 1e6:.5f}".rstrip("0").rstrip(".") if ch.freq else "")
        self.offset = QLineEdit(self._offset_text(ch))
        for e in (self.number, self.name, self.freq, self.offset):
            e.returnPressed.connect(self.try_accept)
        self.duplex = TouchCombo()
        for text, v in (("SIMPLEX", ""), ("+ (UP)", "+"), ("- (DOWN)", "-"), ("SPLIT", "split"), ("OFF", "off")):
            self.duplex.addItem(text, v)
        self.duplex.select_data(ch.duplex)
        self.tone_mode = TouchCombo()
        for text, v in (("NO TONE", ""), ("TONE (SEND)", "Tone"), ("TSQL (SEND + NEED)", "TSQL"), ("DCS", "DTCS"),
                        ("CROSS", "Cross")):
            self.tone_mode.addItem(text, v)
        self.tone_mode.select_data(ch.tone_mode)
        self.tone = TouchCombo()
        tones = list(TONES)
        want = ch.ctone if ch.tone_mode == "TSQL" else ch.rtone
        if not any(abs(t - want) < 0.05 for t in tones):
            tones.append(want)
        for t in sorted(tones):
            self.tone.addItem(f"{t:g} Hz", t)
        self.tone.select_data(min(sorted(tones), key=lambda t: abs(t - want)))
        self.dcs = TouchCombo()
        codes = sorted(set(DCS_CODES) | {ch.dtcs})
        for c in codes:
            self.dcs.addItem(f"{c:03d}", c)
        self.dcs.select_data(ch.dtcs)
        self.mode = TouchCombo()
        modes = list(codeplug.MODES) + ([ch.mode] if ch.mode not in codeplug.MODES else [])
        for m in modes:
            self.mode.addItem(m, m)
        self.mode.select_data(ch.mode)
        self.skip = TouchCombo()
        self.skip.addItem("SCAN IT", "")
        self.skip.addItem("SKIP WHEN SCANNING", "S")
        self.skip.select_data(ch.skip if ch.skip in ("", "S") else "")
        self.note = label("", "note")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        grid = QGridLayout()
        grid.setSpacing(6)
        cells = ((("CHANNEL NUMBER", self.number), ("NAME (THE RADIO SHOWS 6 LETTERS)", self.name)),
                 (("FREQUENCY MHZ", self.freq), ("DUPLEX", self.duplex)),
                 (("OFFSET MHZ (SPLIT: TRANSMIT MHZ)", self.offset), ("TONE MODE", self.tone_mode)),
                 (("TONE", self.tone), ("DCS CODE", self.dcs)),
                 (("MODE", self.mode), ("SCANNING", self.skip)))
        for r, row in enumerate(cells):
            for c, (cap, w) in enumerate(row):
                grid.addLayout(field(cap, w), r, c)
        lay.addLayout(grid)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.ok = button("OK", "primary", on_click=self.try_accept)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.setMinimumWidth(min(520, parent.window().width() - 40) if parent else 520)

    @staticmethod
    def _offset_text(ch: codeplug.Channel) -> str:
        if ch.duplex == "split":
            return f"{ch.offset / 1e6:.5f}".rstrip("0").rstrip(".")
        return f"{ch.offset / 1e6:g}" if ch.offset else "0"

    def build(self) -> codeplug.Channel:
        """The channel the fields describe, or ValueError with words for the operator."""
        try:
            number = int(self.number.text().strip())
        except ValueError:
            raise ValueError("Channel number: type a whole number") from None
        if number < 0:
            raise ValueError("Channel number: it cannot be below zero")
        if number in self.taken:
            raise ValueError(f"Channel {number} is already on the list: choose another number")
        freq = _mhz(self.freq.text(), "Frequency")
        duplex = self.duplex.currentData()
        offset = self.original.offset
        if duplex in ("+", "-", "split"):
            offset = _mhz(self.offset.text(), "Offset" if duplex != "split" else "Transmit frequency")
        elif self.offset.text().strip():
            try:
                offset = int(round(float(self.offset.text().replace(",", ".")) * 1e6))
            except ValueError:
                raise ValueError("Offset: type a number in MHz, such as 0.6") from None
        mode = self.mode.currentData()
        tone = self.tone.currentData()
        return dataclasses.replace(
            self.original, number=number, name=self.name.text().strip(), freq=freq, duplex=duplex, offset=offset,
            tone_mode=self.tone_mode.currentData(), rtone=tone, ctone=tone, dtcs=self.dcs.currentData(),
            rx_dtcs=self.dcs.currentData(), mode=mode, skip=self.skip.currentData(),
            step_khz=6.25 if freq % 5000 else 5.0)

    def try_accept(self) -> None:
        try:
            self.result_channel = self.build()
        except ValueError as e:
            self.note.setText(str(e))
            return
        self.accept()


class HowDialog(QDialog):
    """REPLACE the list, ADD to it, or CANCEL."""

    def __init__(self, parent, text: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.choice = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        msg = label(text)
        msg.setWordWrap(True)
        lay.addWidget(msg)
        row = QHBoxLayout()
        self.cancel_btn = button("CANCEL", on_click=self.reject)
        self.add_btn = button("ADD TO THE LIST", on_click=lambda: self._pick("add"))
        self.replace_btn = button("REPLACE THE LIST", "danger", on_click=lambda: self._pick("replace"))
        for b in (self.cancel_btn, self.add_btn, self.replace_btn):
            row.addWidget(b)
        lay.addLayout(row)
        self.setMinimumWidth(min(480, parent.window().width() - 40) if parent else 480)

    def _pick(self, how: str) -> None:
        self.choice = how
        self.accept()


class ProgramPage(QWidget):
    progressed = Signal(str)                 # from the rig thread: a line for the status
    finished = Signal(str, object, str)      # from the rig thread: kind, what came back, error

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.plug = codeplug.Plug()
        self.folder = Path.home() / "Documents" / "Hertzmes"
        self.file_name = "channels"
        self.problems: dict[int, str] = {}
        self._busy = ""                      # "", "read" or "write"
        self._stop = False
        self._queue: list[codeplug.Channel] = []
        self._written = 0
        self._refused: list[tuple[int, str]] = []
        self._pending = None                 # something that finished while the page was not showing
        self._status_text = ""

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setMinimumWidth(200)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setMinimumSectionSize(20)
        for c, w in WIDTHS.items():
            self.table.setColumnWidth(c, w)
        touch_scroll(self.table)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit())

        self.profile = TouchCombo()
        for p in codeplug.PROFILES:
            self.profile.addItem(p.short or p.label, p.key)
        self.profile.activated.connect(lambda _: self._refresh())
        self.status = label("", "status")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignTop)
        self.status.setMinimumHeight(44)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        self.open_btn = button("OPEN FILE", on_click=self._open_dialog)
        self.save_btn = button("SAVE FILE", on_click=self._save_dialog)
        self.read_btn = button("READ FROM RADIO", on_click=self.read_from_radio)
        self.write_btn = button("WRITE TO RADIO", "primary", on_click=self.write_to_radio)
        self.add_btn = button("ADD", on_click=self.add)
        self.edit_btn = button("EDIT", on_click=self.edit)
        self.del_btn = button("DELETE", on_click=self.delete)
        self.rep_btn = button("FROM REPEATERS", on_click=self.from_repeaters)
        self.up_btn = button("UP", on_click=lambda: self.move(-1))
        self.down_btn = button("DOWN", on_click=lambda: self.move(1))
        self.empty_btn = button("EMPTY THE LIST", "danger", on_click=self.empty)
        grid = QGridLayout()
        grid.setSpacing(6)
        grid.setContentsMargins(0, 0, 0, 0)
        for i, b in enumerate((self.open_btn, self.save_btn, self.read_btn, self.write_btn, self.add_btn,
                               self.edit_btn, self.del_btn, self.rep_btn, self.up_btn, self.down_btn)):
            grid.addWidget(b, i // 2, i % 2)
        grid.addWidget(self.empty_btn, 5, 0, 1, 2)
        side = QVBoxLayout()
        side.setSpacing(6)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self.profile)
        side.addLayout(grid)
        side.addStretch(1)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(284)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.setContentsMargins(0, 0, 0, 0)
        left.addWidget(self.table, 1)
        left.addWidget(self.status)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(sw)

        self.progressed.connect(self._progress)
        self.finished.connect(self._done)
        ctx.settingsChanged.connect(lambda k: self._fill() if k == "theme" else None)
        self._auto_profile()
        self._fill()
        self._say("Open a CHIRP file (or one exported from RepeaterBook in CHIRP layout), or READ FROM RADIO. "
                  "Nothing is sent to a radio until WRITE TO RADIO.")

    # ---- what is chosen ------------------------------------------------------------------------------------
    @property
    def prof(self) -> codeplug.Profile:
        return codeplug.profile_of(self.profile.currentData())

    def _auto_profile(self) -> None:
        if self._radio_ok():
            self.profile.select_data(codeplug.TMV71.key)

    def _radio_ok(self) -> bool:
        rig = self.ctx.rig
        p = rig.preset if rig.connected else None
        return bool(p is not None and p.model.protocol == "tmv71")

    def _say(self, text: str) -> None:
        self._status_text = text
        self.status.setText(text)

    def current(self) -> codeplug.Channel | None:
        row = self.table.currentRow()
        it = self.table.item(row, 1) if row >= 0 else None
        return self.plug.get(it.data(Qt.UserRole)) if it is not None else None

    # ---- the table -----------------------------------------------------------------------------------------
    def _fill(self, keep: int | None = None) -> None:
        if keep is None:
            c = self.current()
            keep = c.number if c else None
        prof = self.prof
        bad = QBrush(QColor(self.ctx.colors.get("tx", "#ff3b30")))
        self.problems = {c.number: prof.problem(c) for c in self.plug.items}
        self.table.setRowCount(len(self.plug.items))
        row_keep = -1
        for r, c in enumerate(self.plug.items):
            why = self.problems[c.number]
            cells = ("!" if why else "", str(c.number), c.name, _mhz_text(c.freq),
                     c.duplex_text(), c.tone_text(), c.mode)
            for k, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if k == 1:
                    it.setData(Qt.UserRole, c.number)
                if why:
                    it.setForeground(bad)
                    it.setToolTip(why)
                self.table.setItem(r, k, it)
            if c.number == keep:
                row_keep = r
        if row_keep >= 0:
            self.table.selectRow(row_keep)

    def _refresh(self) -> None:
        self._fill()
        n = sum(1 for w in self.problems.values() if w)
        self._say(f"{len(self.plug.items)} channels on the list" +
                  (f", {n} that {self.prof.label.split(',')[0]} cannot take (marked !)." if n else "."))

    def _selected(self) -> None:
        c = self.current()
        if c is None:
            return
        why = self.problems.get(c.number, "")
        if why:
            self._say(f"! Channel {c.number}, {c.name or c.freq / 1e6}: {why}.")
        elif not self._busy:
            self._say(f"Channel {c.number} {c.name}: {c.freq / 1e6:.4f} MHz can be written to this radio."
                      if self.prof.can_transfer else f"Channel {c.number} {c.name}.")

    # ---- files ---------------------------------------------------------------------------------------------
    def _open_dialog(self) -> None:
        start = str(self.folder if self.folder.exists() else Path.home())
        path, _ = QFileDialog.getOpenFileName(self.window(), "OPEN A CHIRP FILE", start, "CHIRP files (*.csv)")
        if not path:
            return
        how = "replace"
        if self.plug.items:
            how = self.ask_how(f"The list holds {len(self.plug.items)} channels. Replace them with the ones in "
                               "the file, or add the file's channels to them?")
            if how is None:
                return
        self.open_file(path, how == "replace")

    def ask_how(self, text: str) -> str | None:
        dlg = HowDialog(self.window(), text)
        dlg.exec()
        return dlg.choice

    def open_file(self, path, replace: bool) -> int:
        """Read a CHIRP CSV into the list. Returns how many channels came in."""
        try:
            got = codeplug.read_csv(path)
        except OSError as e:
            self.ctx.error(f"Could not read {Path(path).name}: {e.strerror or e}")
            return 0
        if not got:
            why = got.skipped[0][1] if got.skipped else "it holds no channels"
            self._say(f"Nothing read from {Path(path).name}: {why}.")
            self.ctx.error(f"Nothing read from {Path(path).name}: {why}.")
            return 0
        if replace:
            self.plug.replace_all(got)
        else:
            self.plug.merge(got)
        self._fill(keep=None)
        text = f"{len(got)} channels read from {Path(path).name}."
        if got.skipped:
            text += (f" {len(got.skipped)} rows could not be read (line {got.skipped[0][0]}: "
                     f"{got.skipped[0][1]}).")
        n = sum(1 for w in self.problems.values() if w)
        if n and self.prof.can_transfer:
            text += f" {n} cannot be written to this radio: marked !, tap one for the reason."
        self._say(text)
        return len(got)

    def _save_dialog(self) -> None:
        if not self.plug.items:
            self.ctx.error("The list is empty: nothing to save.")
            return
        v = FormDialog.ask(self.window(), "SAVE FILE", [("name", "FILE NAME", self.file_name, False)], "SAVE",
                           f"A CHIRP file, saved in {self.folder}.")
        if v is not None:
            self.save_file(v["name"])

    def save_file(self, name: str) -> Path | None:
        """Write the list as `<folder>/<name>.csv`."""
        name = re.sub(r'[\\/:*?"<>|]+', "", name.strip()).strip(". ")
        if name.lower().endswith(".csv"):
            name = name[:-4]
        if not name:
            self.ctx.error("Type a name for the file.")
            return None
        path = self.folder / f"{name}.csv"
        try:
            n = codeplug.write_csv(path, self.plug.items)
        except OSError as e:
            self.ctx.error(f"Could not save {path.name}: {e.strerror or e}")
            return None
        self.file_name = name
        self._say(f"{n} channels saved to {path}.")
        self.ctx.info(f"{n} channels saved to {path}.")
        return path

    # ---- editing -------------------------------------------------------------------------------------------
    def _edit_dialog(self, ch: codeplug.Channel, taken: set, title: str) -> codeplug.Channel | None:
        dlg = ChannelDialog(self.window(), ch, taken, title)
        return dlg.result_channel if dlg.exec() == QDialog.Accepted else None

    def add(self) -> None:
        if self._busy:
            return self._wait_for_it()
        new = codeplug.Channel(self.plug.next_free(), mode="FM")
        got = self._edit_dialog(new, {c.number for c in self.plug.items}, "ADD A CHANNEL")
        if got is not None:
            self.plug.add(got)
            self._fill(keep=got.number)
            self._after_change(got)

    def edit(self) -> None:
        if self._busy:
            return self._wait_for_it()
        ch = self.current()
        if ch is None:
            self.ctx.error("Tap a channel in the list first.")
            return
        got = self._edit_dialog(ch, {c.number for c in self.plug.items} - {ch.number}, f"CHANNEL {ch.number}")
        if got is not None:
            self.plug.replace(ch.number, got)
            self._fill(keep=got.number)
            self._after_change(got)

    def _after_change(self, ch: codeplug.Channel) -> None:
        why = self.problems.get(ch.number, "")
        self._say(f"Channel {ch.number} kept." + (f" ! This radio cannot take it: {why}." if why else ""))

    def delete(self) -> None:
        if self._busy:
            return self._wait_for_it()
        ch = self.current()
        if ch is None:
            self.ctx.error("Tap a channel in the list first.")
            return
        row = self.table.currentRow()
        self.plug.remove(ch.number)
        self._fill(keep=-1)
        if self.table.rowCount():
            self.table.selectRow(min(row, self.table.rowCount() - 1))
        self._say(f"Channel {ch.number} taken off the list. The radio is not changed.")

    def move(self, direction: int) -> None:
        if self._busy:
            return self._wait_for_it()
        ch = self.current()
        if ch is None:
            self.ctx.error("Tap a channel in the list first.")
            return
        if not self.plug.move(ch.number, direction):
            self._say("It is already " + ("first." if direction < 0 else "last."))
            return
        self._fill(keep=ch.number)
        self._say(f"Moved: it is channel {ch.number} now, and the one it swapped with took its old number.")

    def empty(self) -> None:
        if self._busy:
            return self._wait_for_it()
        if not self.plug.items:
            self._say("The list is already empty.")
            return
        if confirm(self.window(), f"Take all {len(self.plug.items)} channels off the list? The radio is not "
                   "changed, and a saved file stays as it is.", "EMPTY IT"):
            self.plug.clear()
            self._fill(keep=-1)
            self._say("The list is empty.")

    def from_repeaters(self) -> None:
        if self._busy:
            return self._wait_for_it()
        found = codeplug.from_repeaters(repeaters.Book(), self.plug.next_free())
        if not found:
            self.ctx.error("The REPEATERS page has found nothing yet. Open its MY LIST first, or open a file here.")
            return
        for c in found:
            self.plug.add(c)
        self._fill(keep=None)
        self._say(f"{len(found)} repeaters from the REPEATERS page added to the list.")

    def _wait_for_it(self) -> None:
        self._say(f"The radio is being {'read' if self._busy == 'read' else 'written'}: wait for it, or press STOP.")

    # ---- the radio -----------------------------------------------------------------------------------------
    def _need_radio(self, what: str) -> bool:
        if not self._radio_ok():
            self.ctx.error(f"{what} works with a Kenwood TM-V71A (or TM-D710) on its PC cable: connect it on the "
                           "RIG page. For other radios use OPEN FILE and SAVE FILE, and load the file in CHIRP.")
            return False
        return True

    def _set_busy(self, kind: str) -> None:
        self._busy = kind
        self._stop = False
        self.read_btn.setText("STOP" if kind else "READ FROM RADIO")
        self.write_btn.setEnabled(not kind)
        self.read_btn.setProperty("kind", "danger" if kind else "")
        from .widgets import restyle
        restyle(self.read_btn)

    def read_from_radio(self) -> None:
        if self._busy:
            self._stop = True
            self._say("Stopping after the channel being read...")
            return
        if not self._need_radio("Reading the radio"):
            return
        v = FormDialog.ask(self.window(), "READ FROM THE RADIO", [
            ("first", "FIRST CHANNEL (0 TO 999)", "0", False), ("last", "LAST CHANNEL (0 TO 999)", "199", False)],
            "READ", "Each channel takes about a tenth of a second. Empty channels are left out.")
        if v is None:
            return
        try:
            first, last = int(v["first"]), int(v["last"])
            if not (0 <= first <= last <= 999):
                raise ValueError
        except ValueError:
            self.ctx.error("Channel numbers from 0 to 999, the first not above the last.")
            return
        self.start_read(first, last)

    def start_read(self, first: int, last: int) -> None:
        self._set_busy("read")
        self._say(f"Reading channel {first} of {first}-{last}...")

        def progress(ch):
            self.progressed.emit(f"Reading channel {ch} of {first}-{last}...")
            return self._stop

        self.ctx.rig.ask("read_memories", first, last, progress=progress,
                         done=lambda res, err: self.finished.emit("read", res, err))

    def write_to_radio(self) -> None:
        if self._busy:
            return self._wait_for_it()
        if not self._need_radio("Writing the radio"):
            return
        if self.ctx.rig.state.ptt:
            self.ctx.error("The radio is transmitting: wait until it has stopped, then write.")
            return
        good = [c for c in self.plug.items if not codeplug.TMV71.problem(c)]
        bad = [c for c in self.plug.items if codeplug.TMV71.problem(c)]
        if not good:
            self.ctx.error("There is nothing on the list that this radio can take." +
                           (f" Channel {bad[0].number}: {codeplug.TMV71.problem(bad[0])}." if bad else ""))
            return
        nums = [c.number for c in good]
        text = (f"{len(good)} channels will be written to memories {min(nums)} to {max(nums)} of the TM-V71A, "
                "each replacing whatever is in the memory with its number. Memories that are not on the list are "
                "left alone, not erased.")
        if bad:
            text += f"\n\n{len(bad)} cannot be written and will be skipped:"
            for c in bad[:3]:
                text += f"\n  {c.number}: {codeplug.TMV71.problem(c)}"
            if len(bad) > 3:
                text += f"\n  ... and {len(bad) - 3} more (marked !)"
        if not confirm(self.window(), text, "WRITE THEM", danger=False, title="WRITE TO THE RADIO", width=440):
            return
        self.start_write(good)

    def start_write(self, channels) -> None:
        self._queue = list(channels)
        self._written = 0
        self._refused = []
        self._total = len(self._queue)
        self._set_busy("write")
        self._next_write()

    def _next_write(self) -> None:
        if not self._queue or self._stop:
            return self._write_over()
        ch = self._queue.pop(0)
        fo, name, lock = codeplug.to_radio(ch)
        self._say(f"Writing channel {ch.number} ({self._written + len(self._refused) + 1} of {self._total})...")
        self.ctx.rig.ask("store_memory", ch.number, fo, name, lock,
                         done=lambda res, err, n=ch.number: self.finished.emit("write", n, err))

    def _write_over(self) -> None:
        stopped = self._stop
        self._set_busy("")
        text = f"{self._written} channels written to the radio."
        if stopped:
            text = f"Stopped: {self._written} channels written, {len(self._queue)} not tried."
        if self._refused:
            text += f" The radio refused {len(self._refused)}: " + "; ".join(
                f"{n}: {why}" for n, why in self._refused[:3]) + ("..." if len(self._refused) > 3 else "")
        self._say(text)
        (self.ctx.error if self._refused else self.ctx.info)(text)

    # ---- answers from the rig thread (arrive here through signals) ---------------------------------------
    def _progress(self, text: str) -> None:
        if self._busy:
            self._say(text)

    def _done(self, kind: str, result, error: str) -> None:
        if kind == "write":
            if error:
                self._refused.append((result, error))
            else:
                self._written += 1
            return self._next_write()
        self._set_busy("")
        if not self.isVisible():
            self._pending = (result, error)
            return
        self._finish_read(result, error)

    def _finish_read(self, result, error: str) -> None:
        if error and not result:
            self._say(f"Reading stopped: {error}")
            self.ctx.error(f"Reading the radio failed: {error}")
            return
        chans = [codeplug.from_radio(n, fo, lock, name) for n, (fo, lock, name) in sorted((result or {}).items())]
        if not chans:
            self._say("Those channels are all empty in the radio.")
            return
        how = "replace"
        if self.plug.items:
            how = self.ask_how(f"{len(chans)} channels were read from the radio. The list holds "
                               f"{len(self.plug.items)}. Replace them, or add the radio's channels to them?")
            if how is None:
                self._say(f"{len(chans)} channels were read but not kept.")
                return
        if how == "replace":
            self.plug.replace_all(chans)
        else:
            self.plug.merge(chans)
        self._fill(keep=None)
        self._say(f"{len(chans)} channels read from the radio." + (f" ({error})" if error else ""))

    def showEvent(self, e):
        super().showEvent(e)
        self._auto_profile()
        self._fill()
        if self._pending is not None:
            res, err = self._pending
            self._pending = None
            QTimer.singleShot(0, lambda: self._finish_read(res, err))
        elif self._busy:
            self._say(f"Still {'reading' if self._busy == 'read' else 'writing'} the radio. " + self._status_text)
