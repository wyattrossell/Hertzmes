"""Built-in on-screen keyboard.

Optional: operators with a hardware or Bluetooth keyboard switch it off with the
KBD button. When on, it appears whenever a text field has focus, docks on the
half of the window away from that field, and echoes what is being typed so a
field hidden behind it can still be read.

It is a separate window that never takes focus, so it also serves fields inside
dialogs.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLineEdit, QPlainTextEdit,
                               QVBoxLayout, QWidget)

from .widgets import button, label

LETTERS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm,./"]
SYMBOLS = ["1234567890", "!@#$%^&*()", "-_=+[]{}\\", ";:'\"<>?|~`"]


def is_text_input(w) -> bool:
    if isinstance(w, (QLineEdit, QPlainTextEdit)):
        return w.isEnabled() and not w.isReadOnly()
    return False


class OnScreenKeyboard(QWidget):
    def __init__(self, ctx, host: QWidget):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("osk")
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.ctx, self.host = ctx, host
        self.enabled = bool(ctx.settings.get("osk"))
        self._target: QWidget | None = None
        self._shift = 0            # 0 off, 1 next letter only, 2 locked
        self._symbols = False
        self._geom = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(5)
        self.echo = label("", "echo")
        self.echo.setFixedHeight(26)
        lay.addWidget(self.echo)

        self.char_keys: list[list] = []
        for r in range(4):
            row = QHBoxLayout()
            row.setSpacing(5)
            keys = []
            if r == 3:
                self.shift_btn = self._special("SHIFT", self._cycle_shift, 3)
                row.addWidget(self.shift_btn, 3)
            for c in range(len(LETTERS[r])):
                b = button("", "key")
                b.clicked.connect(lambda _=False, r=r, c=c: self._char(r, c))
                keys.append(b)
                row.addWidget(b, 2)
            if r == 0:
                bs = self._special("DEL", lambda: self._key(Qt.Key_Backspace), 3)
                bs.setAutoRepeat(True)
                bs.setAutoRepeatDelay(400)
                bs.setAutoRepeatInterval(80)
                row.addWidget(bs, 3)
            elif r == 2:
                row.addWidget(self._special("ENTER", lambda: self._key(Qt.Key_Return, "\r"), 4), 4)
            self.char_keys.append(keys)
            lay.addLayout(row, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(5)
        bottom.addWidget(self._special("HIDE", self.hide, 3), 3)
        self.sym_btn = self._special("#+=", self._toggle_symbols, 3)
        bottom.addWidget(self.sym_btn, 3)
        bottom.addWidget(self._special("SPACE", lambda: self._key(Qt.Key_Space, " "), 10), 10)
        bottom.addWidget(self._special("NEXT FIELD", self._next_field, 4), 4)
        lay.addLayout(bottom, 1)
        self._relabel()

        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._refresh)
        app = QApplication.instance()
        app.focusChanged.connect(self._focus_changed)
        app.installEventFilter(self)

    def _special(self, text, slot, _weight):
        b = button(text, "key", on_click=slot)
        b.setStyleSheet("font-size: 13px;")
        return b

    # ---- enable / show / hide ---------------------------------------------
    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        if not on:
            self.hide()
        elif is_text_input(QApplication.focusWidget()):
            self.show_for(QApplication.focusWidget())

    def _focus_changed(self, _old, new):
        if not self.enabled:
            return
        if is_text_input(new):
            self.show_for(new)
        else:
            self.hide()

    def eventFilter(self, obj, event):
        # tapping the field again brings a hidden keyboard back
        if (self.enabled and not self.isVisible() and event.type() == QEvent.MouseButtonRelease
                and isinstance(obj, QWidget)):
            w = obj if is_text_input(obj) else obj.parentWidget()
            if is_text_input(w) and w.hasFocus():
                QTimer.singleShot(0, lambda: self.enabled and is_text_input(w)
                                  and self.show_for(w))
        return False

    def show_for(self, w: QWidget) -> None:
        self._target = w
        self._place()
        self.show()
        self.raise_()
        self._refresh()
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _place(self) -> None:
        w, host = self._target, self.host
        if w is None:
            return
        hg = QRect(host.mapToGlobal(QPoint(0, 0)), host.size())
        m = int(self.ctx.settings.get("edge_margin"))
        height = max(220, min(340, int(hg.height() * 0.5)))
        bottom_y = hg.bottom() - m - height + 1
        win = w.window()
        if isinstance(win, QDialog) and win is not host:
            # lift the dialog so its fields sit above the keyboard where possible
            win.move(win.x(), hg.top() + max(4, m // 2))
        top = w.mapToGlobal(QPoint(0, 0)).y()
        if top + w.height() <= bottom_y - 4 or top < hg.top() + max(4, m // 2) + height + 4:
            y = bottom_y
        else:
            y = hg.top() + max(4, m // 2)
        geom = QRect(hg.left() + m, y, hg.width() - 2 * m, height)
        if geom != self._geom:
            self._geom = geom
            self.setGeometry(geom)

    def _refresh(self) -> None:
        w = self._target
        if w is None or not is_text_input(w) or not w.isVisible():
            self.hide()
            return
        self._place()
        if isinstance(w, QLineEdit):
            text, pos = w.displayText(), w.cursorPosition()      # displayText masks passwords
        else:
            cur = w.textCursor()
            text, pos = cur.block().text(), cur.positionInBlock()
        before = text[:pos][-70:]
        self.echo.setText(f"{before}▏{text[pos:][:20]}")

    # ---- keys ----------------------------------------------------------------
    def _relabel(self) -> None:
        layer = SYMBOLS if self._symbols else LETTERS
        for r, keys in enumerate(self.char_keys):
            for c, b in enumerate(keys):
                ch = layer[r][c]
                if self._shift and not self._symbols:
                    ch = ch.upper()
                b.setProperty("ch", ch)
                b.setText("&&" if ch == "&" else ch)
        self.shift_btn.setText(("SHIFT", "SHIFT •", "CAPS")[self._shift])
        self.shift_btn.setEnabled(not self._symbols)
        self.sym_btn.setText("ABC" if self._symbols else "#+=")

    def _cycle_shift(self):
        self._shift = (self._shift + 1) % 3
        self._relabel()

    def _toggle_symbols(self):
        self._symbols = not self._symbols
        self._relabel()

    def _post(self, key, text=""):
        w = self._target
        if w is None or not is_text_input(w):
            return
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            QApplication.sendEvent(w, QKeyEvent(kind, key, Qt.NoModifier, text))
        self._refresh()

    def _char(self, r, c):
        ch = self.char_keys[r][c].property("ch")
        self._post(0, ch)
        if self._shift == 1:
            self._shift = 0
            self._relabel()

    def _key(self, key, text=""):
        self._post(key, text)

    def _next_field(self):
        w = self._target
        if w is None:
            return
        nxt = w.nextInFocusChain()
        for _ in range(400):
            if nxt is w or nxt is None:
                return
            if is_text_input(nxt) and nxt.isVisible() and nxt.window() is w.window():
                nxt.setFocus(Qt.TabFocusReason)
                return
            nxt = nxt.nextInFocusChain()
