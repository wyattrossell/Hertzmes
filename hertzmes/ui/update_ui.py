"""The window that says a newer Hertzmes has been published, and asks: install it now, or be
reminded tomorrow or in a week.

`install(ctx, win)` (from app.main) joins it to `Ctx.updateFound`. It waits for a quiet moment:
never over another window and never during a transmission. INSTALL NOW fetches this system's
installer from the release (hertzmes/updates.py checks where it comes from, its size and its
checksum), then on Windows starts it and closes Hertzmes, because Setup replaces the program's
files; on Linux and on a Mac it says where the package is and what to do with it. Nothing is
fetched or installed without that button.
"""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QProgressBar, QVBoxLayout

from .. import config, updates
from .widgets import button, label

WAIT_MS = 3000                   # looked at again this often while the moment is not a quiet one
starter = updates.start_installer        # replaceable: a check puts a stand-in here


def folder():
    return config.data_dir() / "updates"


class UpdateDialog(QDialog):
    progressed = Signal(int, int)
    fetched = Signal(object, str)        # path or None, what went wrong

    def __init__(self, parent, ctx, release):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx, self.release = ctx, release
        self.asset = updates.asset_for(release)
        self.packaged = updates.installed()
        self.started = False             # the installer was started: Hertzmes is to close
        self._stop = False
        self._busy = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("A NEWER HERTZMES IS READY", "title"))
        self.note = label(self._words(), "note")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(14)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.status = label("", "status")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        lay.addStretch(1)
        row = QHBoxLayout()
        self.tomorrow = button("REMIND ME\nTOMORROW", on_click=lambda: self._later("tomorrow"))
        self.week = button("REMIND ME\nIN A WEEK", on_click=lambda: self._later("week"))
        self.go = button("INSTALL\nNOW", "primary", on_click=self._install)
        self.stop = button("STOP", "danger", on_click=self._cancel)
        self.close_btn = button("CLOSE", on_click=self.reject)
        for b in (self.tomorrow, self.week, self.go, self.stop, self.close_btn):
            row.addWidget(b)
        self.stop.hide()
        self.close_btn.hide()
        self.go.setVisible(self.can_install())
        lay.addLayout(row)
        self.progressed.connect(self._progress)
        self.fetched.connect(self._fetched)
        width = parent.window().width() - 60 if parent else 520
        self.setMinimumSize(min(560, width), 280)

    # -- words

    def can_install(self) -> bool:
        return self.packaged and self.asset is not None

    def _words(self) -> str:
        text = f"Hertzmes {self.release.version} has been published. This is {updates.__version__}. "
        if not self.packaged:
            return (text + "This copy runs from its project folder, so there is nothing to install: bring the "
                    f"folder up to date there (git pull). The release: {self.release.url}")
        if self.asset is None:
            return (text + "That release holds no installer for this kind of computer. Its page: "
                    f"{self.release.url}")
        size = f" ({self.asset.size / 1e6:.0f} MB)" if self.asset.size else ""
        return (text + f"INSTALL NOW fetches the installer{size} from the project's page on GitHub and starts it. "
                "Hertzmes closes while it installs; your log, settings and keys are not touched.")

    # -- later

    def _later(self, how: str) -> None:
        self.ctx.settings.set("update_snooze_until", int(time.time()) + updates.SNOOZE[how])
        self.reject()

    # -- now

    def _install(self) -> None:
        if self._busy or not self.can_install():
            return
        if self.ctx.rig.state.ptt:
            self.status.setText("The radio is transmitting. Install when the transmission is over.")
            return
        self._busy, self._stop = True, False
        for b in (self.tomorrow, self.week, self.go, self.close_btn):
            b.hide()
        self.stop.show()
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText("Fetching the installer ...")
        trusted = self.ctx.settings.get("update_files") or ""
        try:                                     # an installer fetched for an earlier version is not kept
            for old in folder().iterdir():
                if old.is_file() and old.name != self.asset.name:
                    old.unlink()
        except OSError:
            pass

        def work():
            try:
                path = updates.download(self.asset, folder(), self.progressed.emit, lambda: self._stop, trusted)
            except updates.UpdateError as e:
                self.fetched.emit(None, str(e))
                return
            self.fetched.emit(path, "")

        threading.Thread(target=work, name="update-download", daemon=True).start()

    def _cancel(self) -> None:
        self._stop = True

    def _progress(self, done: int, total: int) -> None:
        if total > 0:
            self.bar.setValue(min(1000, done * 1000 // total))
            self.status.setText(f"Fetching the installer: {done / 1e6:.0f} of {total / 1e6:.0f} MB")
        else:
            self.status.setText(f"Fetching the installer: {done / 1e6:.0f} MB")

    def _fetched(self, path, wrong: str) -> None:
        self._busy = False
        self.stop.hide()
        self.bar.hide()
        if path is None:
            self.status.setText("Stopped. Nothing was installed." if wrong == "stopped"
                                else f"Not installed: {wrong}.")
            for b in (self.tomorrow, self.week, self.go):
                b.show()
            return
        if self.ctx.rig.state.ptt:               # a transmission began meanwhile: never cut it off
            self.status.setText(f"The installer is in {path}. The radio is transmitting: press INSTALL NOW "
                                "again when it is over.")
            for b in (self.tomorrow, self.week, self.go):
                b.show()
            return
        try:
            self.started = bool(starter(path))
        except updates.UpdateError as e:
            self.status.setText(f"{e}. The installer is in {path}.")
            self.close_btn.show()
            return
        if self.started:
            self.accept()
            return
        self.status.setText(updates.next_steps(path))
        self.close_btn.show()

    def reject(self) -> None:
        if self._busy:                           # Esc while fetching: stop first
            self._stop = True
            return
        super().reject()


def ask(win, ctx, release) -> bool:
    """Show the window. True when the installer was started and Hertzmes is closing."""
    dlg = UpdateDialog(win, ctx, release)
    dlg.exec()
    if dlg.started:
        QTimer.singleShot(0, win.close)          # the ordinary way out: everything is stopped and saved
    return dlg.started


def install(ctx, win) -> None:
    """Join the window to the look for a newer version (app.main does this once)."""

    def found(release) -> None:
        def when_quiet():
            if ctx.rig.state.ptt or QApplication.activeModalWidget() is not None or not win.isVisible():
                QTimer.singleShot(WAIT_MS, when_quiet)
                return
            ask(win, ctx, release)
        QTimer.singleShot(0, when_quiet)

    ctx.updateFound.connect(found)
    win._update_found = found                    # kept, so the connection lives as long as the window
