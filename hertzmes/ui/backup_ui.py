"""The BACKUP window: everything the operator has made here, in one file, and back again.

BACK UP NOW writes a zip of the data folder (log, radios, settings, keys, nicknames, mail, forms and
the rest) to a folder of the operator's choosing; the stored passwords go in only when a passphrase is
given, locked with it. RESTORE FROM A BACKUP checks a file, says what it holds and what it would
replace, and stages it: it is put in place at the next start, never while the program is running.
hertzmes/backup.py does the work; here it runs off the screen's thread."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLineEdit, QListWidget, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import backup
from .widgets import button, confirm, label, touch_scroll

FOLDER_KEY = "backup_folder"             # the folder last chosen ("" = Documents\Hertzmes\backups)
LAST_KEY = "backup_last_ts"              # when the last backup was made here (0 = never)

CLEAR = ("Only the passwords are locked. The log, the settings and everything else in the file can be read "
         "by anyone who has it: keep it somewhere safe.")


def choose_folder(parent, start: str) -> str:
    return QFileDialog.getExistingDirectory(parent, "Where to keep the backup (a USB stick, for example)", start)


def choose_file(parent, start: str) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "A Hertzmes backup", start, "Hertzmes backups (*.zip);;All files (*)")
    return path


def close_program(window) -> None:
    window.close()


# Screen checks put their own functions here, so that no file window opens and nothing closes.
folder_chooser = choose_folder
file_chooser = choose_file
default_folder = backup.default_folder
closer = close_program


def folder_of(ctx) -> Path:
    stored = ctx.settings.get(FOLDER_KEY) or ""
    return Path(stored) if stored else default_folder()


def _lines() -> QListWidget:
    w = QListWidget()
    w.setObjectName("decodes")           # text to read, not to tap
    w.setWordWrap(True)
    w.setSelectionMode(QListWidget.NoSelection)
    w.setFocusPolicy(Qt.NoFocus)
    w.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    touch_scroll(w)
    return w


def _secret(placeholder: str) -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.Password)
    e.setPlaceholderText(placeholder)
    e.setMinimumHeight(44)
    return e


class BackupDialog(QDialog):
    _progress = Signal(str, int, int)        # "make" or "restore", files done, files in all
    _made = Signal(object, str)              # backup.Made or None, the problem
    _looked = Signal(object, str, int)       # backup.Info or None, the problem, which look it was
    _staged = Signal(object, str, str)       # backup.Info or None, the problem, its kind ("" / "passphrase")

    def __init__(self, parent, ctx, restore: bool = False):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.made = None                     # backup.Made once a backup is written
        self.info = None                     # backup.Info of the file chosen for a restore
        self.staged = None                   # ... once it waits for the next start
        self.path = ""                       # the file chosen for a restore
        self._busy = False
        self._look = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(label("BACKUP", "title"))
        top.addStretch(1)
        self.tab_make = button("BACK UP", checkable=True, on_click=lambda: self.show_tab(0))
        self.tab_restore = button("RESTORE FROM A BACKUP", checkable=True, on_click=lambda: self.show_tab(1))
        top.addWidget(self.tab_make)
        top.addWidget(self.tab_restore)
        lay.addLayout(top)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._make_page())
        self.stack.addWidget(self._restore_page())
        lay.addWidget(self.stack, 1)
        self.status = label("", "status")
        self.status.setMinimumWidth(10)
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.close_btn = button("CLOSE", on_click=self.reject)
        row.addWidget(self.close_btn)
        self.cancel_btn = button("CANCEL THE RESTORE", on_click=self._cancel_pending)
        row.addWidget(self.cancel_btn)
        self.quit_btn = button("CLOSE HERTZMES NOW", "danger", on_click=self._quit)
        row.addWidget(self.quit_btn)
        self.go = button("BACK UP NOW", "primary", on_click=self._go)
        row.addWidget(self.go, 1)
        lay.addLayout(row)
        for b in (self.tab_make, self.tab_restore, self.close_btn, self.cancel_btn, self.quit_btn, self.folder_btn,
                  self.media, self.file_btn, self.without):
            b.setAutoDefault(False)          # ENTER is for the big button alone
        self.go.setDefault(True)
        host = parent.window() if parent else None
        self.resize(min(790, host.width() - 30) if host else 790, min(495, host.height() - 30) if host else 495)
        self._progress.connect(self._show_progress)
        self._made.connect(self._was_made)
        self._looked.connect(self._was_looked)
        self._staged.connect(self._was_staged)
        self._survey()
        self.show_tab(1 if restore or backup.pending() else 0)

    # ---- the two pages -----------------------------------------------------------------------------
    def _make_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.holds = _lines()
        lay.addWidget(self.holds, 1)
        where = QHBoxLayout()
        self.folder_btn = button("CHOOSE FOLDER", on_click=self._choose_folder)
        where.addWidget(self.folder_btn)
        self.folder = label("", "status")
        self.folder.setMinimumWidth(10)
        self.folder.setWordWrap(True)
        where.addWidget(self.folder, 1)
        lay.addLayout(where)
        row = QHBoxLayout()
        self.passphrase = _secret("Passphrase (empty = passwords left out)")
        self.again = _secret("The passphrase again")
        self.passphrase.textChanged.connect(self._survey)
        self.passphrase.returnPressed.connect(self.again.setFocus)
        self.again.returnPressed.connect(self._go)
        row.addWidget(self.passphrase, 1)
        row.addWidget(self.again, 1)
        self.media = button("INCLUDE RECORDINGS\nAND PICTURES", checkable=True)
        self.media.toggled.connect(self._survey)
        row.addWidget(self.media)
        lay.addLayout(row)
        return page

    def _restore_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.file_btn = button("CHOOSE BACKUP FILE", on_click=self._choose_file)
        top.addWidget(self.file_btn)
        self.file = label("No file chosen yet.", "status")
        self.file.setMinimumWidth(10)
        top.addWidget(self.file, 1)
        lay.addLayout(top)
        self.lines = _lines()
        lay.addWidget(self.lines, 1)
        row = QHBoxLayout()
        self.unlock = _secret("The passphrase this backup was made with")
        self.unlock.returnPressed.connect(self._go)
        row.addWidget(self.unlock, 1)
        self.without = button("WITHOUT PASSWORDS", checkable=True)
        self.without.toggled.connect(self._restore_state)
        row.addWidget(self.without)
        lay.addLayout(row)
        return page

    def show_tab(self, index: int) -> None:
        if self._busy:
            index = self.stack.currentIndex()
        self.stack.setCurrentIndex(index)
        self.tab_make.setChecked(index == 0)
        self.tab_restore.setChecked(index == 1)
        if index == 0:
            self.cancel_btn.hide()
            self.quit_btn.hide()
            self.go.show()
            self.go.setText("BACK UP NOW")
            self.go.setEnabled(not self._busy)
            self.status.setText(self._last_words())
        else:
            self._restore_state()

    # ---- BACK UP ---------------------------------------------------------------------------------
    def _last_words(self) -> str:
        if self.made is not None:
            return f"Backup written: {self.made.path.name} ({backup.size_text(self.made.size)})."
        ts = self.ctx.settings.get(LAST_KEY) or 0
        return ("The last backup from here was made on " + time.strftime("%d %b %Y", time.gmtime(ts)) + "."
                if ts else "No backup has been made from here yet.")

    def _survey(self, *_a) -> None:
        """What a backup made now would hold, and what it would leave out."""
        self.folder.setText(f"It goes to {folder_of(self.ctx)} as {backup.default_name()[:26]}... "
                            "(a USB stick is the better place: CHOOSE FOLDER).")
        self.holds.clear()
        try:
            files, left = backup.survey(None, self.media.isChecked())
            found = backup.counts()
            secrets, unreadable = backup.read_secrets()
        except OSError as e:
            self.holds.addItem(f"The data folder could not be read ({e}).")
            return
        self.holds.addItem(f"The backup will hold: {backup.counts_text(found)}, the settings and everything else "
                           f"you have made here ({len(files):,} files).")
        if left:
            self.holds.addItem("Left out: " + "; ".join(f"{what} ({backup.size_text(size)})" for _n, what, size in left)
                               + ". Downloads can be fetched again"
                               + ("." if self.media.isChecked() else "; recordings and pictures go in with the "
                                                                     "button below."))
        names = sorted(secrets)
        if not names and not unreadable:
            self.holds.addItem("Passwords: none are stored here, so no passphrase is needed.")
        elif self.passphrase.text():
            self.holds.addItem(f"Passwords: {len(names)} will be in the backup, locked with your passphrase "
                               f"({backup.missing_words(names)}). Without the passphrase nobody can open them, "
                               "you included: there is no way to recover it.")
        else:
            self.holds.addItem("NO PASSPHRASE: the passwords are left out, and after a restore these have to be "
                               "typed in again: " + backup.missing_words(names + list(unreadable)) + ".")
        if unreadable and self.passphrase.text():
            self.holds.addItem("Cannot be read by this Windows login and so left out: "
                               + backup.missing_words(unreadable) + ".")
        self.holds.addItem(CLEAR)

    def _choose_folder(self) -> None:
        path = folder_chooser(self.window(), str(folder_of(self.ctx)))
        if path:
            self.ctx.settings.set(FOLDER_KEY, str(path))
            self._survey()

    def _backup(self) -> None:
        problem = backup.check_passphrase(self.passphrase.text(), self.again.text())
        if problem:
            self.status.setText(problem)
            (self.again if self.passphrase.text() and len(self.passphrase.text()) >= backup.MIN_PASSPHRASE
             else self.passphrase).setFocus()
            return
        dest = folder_of(self.ctx) / backup.default_name()
        passphrase, media = self.passphrase.text(), self.media.isChecked()
        self._set_busy(True)
        self.status.setText("Writing the backup...")

        def work():
            try:
                try:
                    made, problem = backup.make(dest, passphrase, media,
                                                progress=lambda n, total: self._progress.emit("make", n, total)), ""
                except backup.BackupError as e:
                    made, problem = None, str(e)
                except OSError as e:
                    made, problem = None, f"The backup could not be written to {dest.parent}: {e.strerror or e}."
                except Exception as e:
                    made, problem = None, f"The backup could not be written ({e!r})."
                self._made.emit(made, problem)
            except RuntimeError:                         # the window was closed meanwhile
                pass

        threading.Thread(target=work, name="backup-make", daemon=True).start()

    def _was_made(self, made, problem: str) -> None:
        self._set_busy(False)
        if made is None:
            self.status.setText("No backup was made. " + problem)
            self.ctx.error("No backup was made. " + problem)
            return
        self.made = made
        self.ctx.settings.set(LAST_KEY, int(made.manifest.get("made_ts") or time.time()))
        self.passphrase.clear()
        self.again.clear()
        secrets = made.manifest.get("secrets") or {}
        text = (f"Backup written: {made.path} ({backup.size_text(made.size)}). "
                + ("Passwords are in it, locked with your passphrase." if secrets.get("included")
                   else "NO passwords are in it." if secrets.get("names") else ""))
        self.status.setText(text)
        self.ctx.info(text)

    # ---- RESTORE ---------------------------------------------------------------------------------
    def _choose_file(self) -> None:
        path = file_chooser(self.window(), str(folder_of(self.ctx)))
        if path:
            self.load(path)

    def load(self, path: str) -> None:
        """Look at a backup file and say what it holds. The answer arrives a moment later."""
        self._look += 1
        mine = self._look
        self.info, self.path = None, str(path)
        self.file.setText(Path(path).name)
        self.lines.clear()
        self.status.setText("Looking at the file...")
        self._restore_state()

        def work():
            try:
                try:
                    info, problem = backup.inspect(path), ""
                except backup.BackupError as e:
                    info, problem = None, str(e)
                except Exception as e:
                    info, problem = None, f"The file could not be read ({e!r})."
                self._looked.emit(info, problem, mine)
            except RuntimeError:
                pass

        threading.Thread(target=work, name="backup-look", daemon=True).start()

    def _was_looked(self, info, problem: str, which: int) -> None:
        if which != self._look:
            return
        if info is None:
            self.lines.addItem(problem)
            self.status.setText("Not a backup that can be restored.")
            return
        self.info = info
        for line in backup.contents(info):
            self.lines.addItem(line)
        self.lines.addItem(f"RESTORING REPLACES what this computer holds now ({backup.replaced_words()}). That is "
                           "not deleted: it is moved to a folder beside it, named before-restore and the date.")
        self.lines.addItem("Downloads (the signal database, terrain, streets) stay as they are.")
        self.lines.addItem("Nothing changes while Hertzmes is running: the backup is put in place at the next start.")
        self.status.setText("Nothing has been changed yet.")
        self._restore_state()
        if info.has_secrets:
            self.unlock.setFocus()

    def _restore_state(self, *_a) -> None:
        """Which buttons the RESTORE page shows: a restore that waits, or a file to choose."""
        if self.stack.currentIndex() != 1:
            return
        waiting = backup.pending()
        self.cancel_btn.setVisible(bool(waiting))
        self.quit_btn.setVisible(bool(waiting))
        self.go.setVisible(not waiting)
        locked = bool(self.info and self.info.has_secrets)
        for w in (self.unlock, self.without):
            w.setVisible(locked and not waiting)
        self.unlock.setEnabled(not self.without.isChecked())
        self.file_btn.setEnabled(not waiting and not self._busy)
        self.go.setText("RESTORE THIS BACKUP")
        self.go.setEnabled(self.info is not None and not self._busy)
        if waiting:
            m = waiting.get("manifest") or {}
            day = time.strftime("%d %b %Y", time.gmtime(int(m.get("made_ts") or 0)))
            self.file.setText(str(waiting.get("from") or ""))
            self.lines.clear()
            self.lines.addItem(f"THE BACKUP OF {day.upper()} IS READY. Close Hertzmes and start it again: it is put "
                               "in place at that start, before anything else is opened.")
            self.lines.addItem("What this computer holds now is moved to a folder named before-restore and the date, "
                               "inside the data folder. Nothing is deleted.")
            for note in waiting.get("notes") or []:
                self.lines.addItem(note)
            self.lines.addItem("Changed your mind? CANCEL THE RESTORE: nothing has been changed so far.")
            self.status.setText("A restore is waiting for the next start.")

    def _restore(self) -> None:
        info = self.info
        if info is None:
            return
        without = self.without.isChecked() or not info.has_secrets
        if info.has_secrets and not without and not self.unlock.text():
            self.status.setText("Type the passphrase this backup was made with, or press WITHOUT PASSWORDS.")
            self.unlock.setFocus()
            return
        day = time.strftime("%d %b %Y", time.gmtime(int(info.manifest.get("made_ts") or 0)))
        if not confirm(self, f"Replace what this computer holds now ({backup.replaced_words()}) with the backup of "
                             f"{day} ({backup.counts_text(info.manifest.get('counts') or {})})?\n\nWhat is here now "
                             "is kept in a folder beside it. It happens when Hertzmes is next started.",
                       yes="RESTORE", title="RESTORE THIS BACKUP", width=460):
            return
        path, passphrase = self.path, "" if without else self.unlock.text()
        self._set_busy(True)
        self.status.setText("Checking and unpacking the backup...")

        def work():
            try:
                kind = ""
                try:
                    done, problem = backup.restore(path, passphrase, without_passwords=without,
                                                   progress=lambda n, total: self._progress.emit("restore", n, total)), ""
                except (backup.WrongPassphrase, backup.NeedPassphrase) as e:
                    done, problem, kind = None, str(e), "passphrase"
                except backup.BackupError as e:
                    done, problem = None, str(e)
                except Exception as e:
                    done, problem = None, f"The backup could not be unpacked ({e!r}). Nothing was changed."
                self._staged.emit(done, problem, kind)
            except RuntimeError:
                pass

        threading.Thread(target=work, name="backup-restore", daemon=True).start()

    def _was_staged(self, done, problem: str, kind: str) -> None:
        self._set_busy(False)
        self.unlock.clear()
        if done is None:
            self._restore_state()
            self.status.setText(problem + ("" if kind else " Nothing was changed."))
            if kind:
                self.unlock.setFocus()
            else:
                self.ctx.error("The backup was not restored: " + problem)
            return
        self.staged = done
        self._restore_state()
        self.ctx.info("The backup is ready: close Hertzmes and start it again to put it in place.")

    def _cancel_pending(self) -> None:
        backup.cancel_pending()
        self.staged = None
        self.lines.clear()
        self.file.setText("No file chosen yet.")
        self.info, self.path = None, ""
        self._restore_state()
        self.status.setText("The restore was cancelled. Nothing was changed.")

    def _quit(self) -> None:
        host = self.parent().window() if self.parent() else None
        self.accept()
        closer(host)

    # ---- both ------------------------------------------------------------------------------------
    def _go(self) -> None:
        if self._busy or not self.go.isVisible() or not self.go.isEnabled():
            return
        if self.stack.currentIndex() == 0:
            self._backup()
        else:
            self._restore()

    def _set_busy(self, on: bool) -> None:
        self._busy = on
        for w in (self.go, self.folder_btn, self.file_btn, self.media, self.without, self.passphrase, self.again,
                  self.unlock, self.tab_make, self.tab_restore):
            w.setEnabled(not on)
        self.close_btn.setEnabled(not on)    # a backup half written is not left behind by closing

    def _show_progress(self, what: str, done: int, total: int) -> None:
        if self._busy:
            self.status.setText(("Writing the backup... " if what == "make" else "Checking and unpacking... ")
                                + f"{done:,} of {total:,} files")

    def reject(self) -> None:
        if not self._busy:
            super().reject()
