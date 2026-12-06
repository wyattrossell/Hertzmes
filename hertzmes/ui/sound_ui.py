"""The window that asks which sound device is the computer's own, and the one for alert sounds."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QGridLayout, QHBoxLayout, QListWidget, QVBoxLayout

from .. import alertsound, winsound
from .widgets import button, label, touch_scroll

WHAT = {winsound.OUT: "SPEAKER", winsound.IN: "MICROPHONE"}


class OwnSoundDialog(QDialog):
    """Windows is using a radio's sound interface as its own speaker or microphone, and the
    program does not know yet which device to give it instead."""

    def __init__(self, parent, flow: str, was, choices):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        what = WHAT[flow].lower()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(label(f"WHICH IS THIS COMPUTER'S OWN {WHAT[flow]}?", "title"))
        why = ("every sound the computer makes goes to the radio" if flow == winsound.OUT
               else "the radio's receive sound is taken for your voice")
        note = label(f"Windows has made the radio's sound interface ({was.name}) its default {what}, so {why}. "
                     f"Choose the computer's own {what}: Hertzmes makes it Windows' default again now, and puts "
                     "it back whenever Windows changes it to a radio's interface.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.list = QListWidget()
        touch_scroll(self.list)
        for e in choices:
            self.list.addItem(e.name)
        self.list.setCurrentRow(0)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(button("NOT NOW", on_click=self.reject))
        self.ok = button("USE THIS ONE", "primary", on_click=self.accept)
        row.addWidget(self.ok)
        lay.addLayout(row)
        width = parent.window().width() - 60 if parent else 520
        self.setMinimumSize(min(560, width), 300)

    def chosen(self) -> str:
        item = self.list.currentItem()
        return item.text() if item else ""


def ask(parent, ctx, flow: str, was, choices) -> None:
    dlg = OwnSoundDialog(parent, flow, was, choices)
    if dlg.exec() == QDialog.Accepted and dlg.chosen():
        ctx.choose_own_sound(flow, dlg.chosen())


class AlertSoundsDialog(QDialog):
    """A sound of the operator's own for each alert: choose a WAV file, try it, or go back to
    the plain beep. Opened from SETUP > STATION and from the GRID page's OPTIONS."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("ALERT SOUNDS", "title"))
        g = QGridLayout()
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(6)
        self.names, self.choose, self.test, self.beep = {}, {}, {}, {}
        for row, (kind, text) in enumerate(alertsound.KINDS.items()):
            g.addWidget(label(text, "caption"), row, 0)
            self.names[kind] = label("", "status")
            self.names[kind].setMinimumWidth(120)
            g.addWidget(self.names[kind], row, 1)
            self.choose[kind] = button("CHOOSE FILE", on_click=lambda _=False, k=kind: self._choose(k))
            self.test[kind] = button("TEST", on_click=lambda _=False, k=kind: ctx.play_alert(k))
            self.beep[kind] = button("BEEP", on_click=lambda _=False, k=kind: self._set(k, ""))
            for col, b in enumerate((self.choose[kind], self.test[kind], self.beep[kind]), 2):
                g.addWidget(b, row, col)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)
        self.note = label("A sound is a WAV file, a few seconds long (at most 8 are played). Hertzmes keeps its own "
                          "copy, and plays it on this computer's speaker, never through a radio. BEEP goes back to "
                          "the ordinary Windows sound. The GRID alerts sound only while ALERT SOUND is on in "
                          "GRID > OPTIONS.", "note")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        lay.addWidget(button("CLOSE", on_click=self.accept))
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 60) if win else 700)
        self._show()

    def _show(self) -> None:
        sounds = self.ctx.settings.get("alert_sounds") or {}
        for kind in alertsound.KINDS:
            name = alertsound.name_of(sounds, kind)
            self.names[kind].setText(name[:34] if name else "Windows beep")
            self.beep[kind].setEnabled(bool(name))

    def _choose(self, kind: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self.window(), f"A sound for {alertsound.KINDS[kind]}", "",
                                              "WAV sounds (*.wav);;All files (*)")
        if path:
            self._set(kind, path)

    def _set(self, kind: str, path: str) -> None:
        why = self.ctx.set_alert_sound(kind, path)
        if why:
            self.ctx.error(f"Not used: {why}.")
        elif path:
            self.ctx.play_alert(kind)                # heard at once, so the operator knows what was chosen
        self._show()
