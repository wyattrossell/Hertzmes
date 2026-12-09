"""The window that brings an old log in from an ADIF file (LOG page > IMPORT / EXPORT).

Choose a file, read what would happen, then IMPORT n CONTACTS. That press is the operator's
confirmation for all of them, so they do not go one by one through the check-and-save window.
The reading is done off the screen's thread (hertzmes/adif_import.py does the work)."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QListWidget, QVBoxLayout

from .. import adif_import, timesync
from .widgets import button, label, touch_scroll

HOW = ("Bring your old log in from Ham Radio Deluxe, WSJT-X, QRZ.com, LoTW or any other logging program: "
       "export it there as ADIF (a file ending in .adi or .adif) and choose that file here. Nothing is saved "
       "until you press IMPORT.")
UPLOAD_OFF = ("Imported contacts are marked as already dealt with for every online logbook: nothing is "
              "uploaded. (A contact you later correct with EDIT is sent again, like any other.)")
UPLOAD_ON = ("Imported contacts will wait for the UPLOAD button, for every online logbook you have switched "
             "on, like contacts made here.")


def choose_file(parent) -> str:
    """Ask for the file. Screen checks put their own function here (chooser), so no file window opens."""
    start = Path.home() / "Documents"
    path, _ = QFileDialog.getOpenFileName(parent, "A log exported as ADIF", str(start if start.is_dir() else Path.home()),
                                          "ADIF logs (*.adi *.adif *.txt);;All files (*)")
    return path


chooser = choose_file


class ImportDialog(QDialog):
    _progress = Signal(int, int)             # records read, records in the file (from the reading thread)
    _read = Signal(object, str, int)         # adif_import.Parsed or None, the problem, which reading it was

    def __init__(self, parent, ctx, path: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.parsed = None                   # what the file holds
        self.plan = None                     # ... compared with the log
        self.stored = None                     # adif_import.Stored once imported
        self._reading = 0                    # counts readings, so that the answer of an older one is ignored
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("IMPORT A LOG FROM AN ADIF FILE", "title"))
        how = label(HOW, "note")
        how.setWordWrap(True)
        lay.addWidget(how)
        top = QHBoxLayout()
        self.choose_btn = button("CHOOSE FILE", on_click=self._choose)
        top.addWidget(self.choose_btn)
        self.file = label("No file chosen yet.", "status")
        self.file.setMinimumWidth(10)        # a long path must not widen the window
        top.addWidget(self.file, 1)
        lay.addLayout(top)
        self.lines = QListWidget()           # the summary, line by line; it scrolls under a finger
        self.lines.setObjectName("decodes")  # the theme's closer-set list rows: this is text to read, not to tap
        self.lines.setWordWrap(True)
        self.lines.setSelectionMode(QListWidget.NoSelection)
        self.lines.setFocusPolicy(Qt.NoFocus)
        self.lines.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        touch_scroll(self.lines)
        lay.addWidget(self.lines, 1)
        offer = QHBoxLayout()
        self.offer = button("OFFER THESE FOR UPLOAD", checkable=True)
        self.offer.toggled.connect(self._offer_changed)
        offer.addWidget(self.offer)
        self.offer_note = label(UPLOAD_OFF, "note")
        self.offer_note.setWordWrap(True)
        offer.addWidget(self.offer_note, 1)
        lay.addLayout(offer)
        self.status = label("", "status")
        self.status.setMinimumWidth(10)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.close_btn = button("CLOSE", on_click=self.reject)
        row.addWidget(self.close_btn)
        self.go = button("IMPORT", "primary", on_click=self._import)
        self.go.setEnabled(False)
        row.addWidget(self.go, 1)
        lay.addLayout(row)
        for b in (self.choose_btn, self.offer, self.close_btn):
            b.setAutoDefault(False)          # ENTER is for IMPORT alone
        self.go.setDefault(True)
        host = parent.window() if parent else None
        self.resize(min(780, host.width() - 30) if host else 780, min(490, host.height() - 30) if host else 490)
        self._progress.connect(self._show_progress)
        self._read.connect(self._was_read)
        if path:
            self.load(path)

    # ---- the file -------------------------------------------------------------------------------
    def _choose(self) -> None:
        path = chooser(self.window())
        if path:
            self.load(path)

    def load(self, path: str) -> None:
        """Read a file and show what importing it would do. The answer arrives a moment later."""
        self._reading += 1
        mine = self._reading
        self.parsed = self.plan = self.stored = None
        self.go.setEnabled(False)
        self.go.setText("IMPORT")
        self.lines.clear()
        self.file.setText(Path(path).name)
        self.status.setText("Reading the file...")
        now = timesync.now()

        def work():
            try:
                try:
                    parsed, problem = adif_import.read(path, lambda n, total: self._progress.emit(n, total), now), ""
                except adif_import.AdifError as e:
                    parsed, problem = None, str(e)
                except Exception as e:                   # a surprise in a strange file must not hang the window
                    parsed, problem = None, f"The file could not be read ({e!r})."
                self._read.emit(parsed, problem, mine)
            except RuntimeError:                         # the window was closed meanwhile
                pass

        threading.Thread(target=work, name="adif-import", daemon=True).start()

    def _show_progress(self, done: int, total: int) -> None:
        if self.parsed is None and self.stored is None:
            self.status.setText(f"Reading the file... {done:,} of {total:,} records")

    def _was_read(self, parsed, problem: str, which: int) -> None:
        if which != self._reading:
            return                                       # another file was chosen meanwhile
        if parsed is None:
            self.status.setText("Not imported.")
            self.lines.addItem(problem)
            return
        self.parsed = parsed
        self._compare()
        self.status.setText("Nothing has been saved yet." if self.go.isEnabled()
                            else "There is nothing in this file that the log does not have already.")

    def _compare(self) -> None:
        """What the file would add to the log as it is now."""
        log = self.ctx.log
        self.plan = plan = adif_import.plan_import(self.parsed, log.entries(), log.confirmations())
        self.lines.clear()
        for line in adif_import.summary(plan, self.ctx.settings.get("callsign") or ""):
            self.lines.addItem(line)
        n = len(plan.new)
        if n:
            self.go.setText(f"IMPORT {n:,} CONTACT{'' if n == 1 else 'S'}")
        elif plan.updates:
            self.go.setText("TAKE OVER THE DETAILS AND CONFIRMATIONS")
        else:
            self.go.setText("NOTHING TO IMPORT")
        self.go.setEnabled(bool(n or plan.updates))

    def _offer_changed(self, on: bool) -> None:
        self.offer_note.setText(UPLOAD_ON if on else UPLOAD_OFF)

    # ---- saving ----------------------------------------------------------------------------------
    def _import(self) -> None:
        if self.parsed is None or not self.go.isEnabled():
            return
        self.go.setEnabled(False)
        self.status.setText("Saving...")
        self.status.repaint()
        self._compare()                                  # against the log as it is at this moment
        plan = self.plan
        self.go.setEnabled(False)
        try:
            done = adif_import.store(self.ctx.log, plan, self.offer.isChecked())
        except Exception as e:                           # nothing was saved: the log's one transaction was undone
            self.status.setText("Not imported: nothing was saved.")
            self.lines.addItem(f"Saving failed ({e}). The log is as it was.")
            self.ctx.error(f"The import failed and nothing was saved: {e}")
            return
        self.stored = done
        for item in plan.new:                            # a station worked before is placed by its logged locator
            if item.qso.grid:
                self.ctx.heard.learn(item.qso.call, item.qso.grid)
        self.ctx.logger.changed.emit()                   # the LOG page, the worked tables and the awards follow
        parts = [f"{done.added:,} contact{'' if done.added == 1 else 's'} imported"]
        if done.filled:
            parts.append(f"{done.filled:,} already in the log gained details")
        if done.confirmations:
            parts.append(f"{done.confirmations:,} confirmation{'' if done.confirmations == 1 else 's'} taken over")
        text = ", ".join(parts) + "." + (" They are waiting for UPLOAD." if done.offered
                                          else " None of them will be uploaded." if done.added else "")
        self.status.setText(text)
        self.go.setText("DONE")
        self.offer.setEnabled(False)
        self.ctx.info(text)
