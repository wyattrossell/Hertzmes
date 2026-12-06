"""Custom touch widgets and small dialog helpers."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListView, QPushButton, QScroller, QVBoxLayout,
                               QWidget)


def button(text: str, kind: str = "", checkable: bool = False, on_click=None) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.NoFocus)
    if on_click:
        b.clicked.connect(on_click)
    return b


def label(text: str = "", kind: str = "") -> QLabel:
    lb = QLabel(text)
    if kind:
        lb.setProperty("kind", kind)
    return lb


def restyle(w: QWidget) -> None:
    """Re-evaluate property-based stylesheet rules after a dynamic property change."""
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def touch_scroll(view) -> None:
    QScroller.grabGesture(view.viewport(), QScroller.TouchGesture)


class TouchCombo(QComboBox):
    """Combo box whose drop-down rows are finger sized."""

    def __init__(self, items=(), parent=None):
        super().__init__(parent)
        self.setView(QListView())
        self.setMaxVisibleItems(7)
        # the box may be narrower than its longest entry (small screens); the list that drops
        # down is then made wide enough to read
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(6)
        for it in items:
            self.addItem(str(it), it)

    def showPopup(self):
        view = self.view()
        view.setMinimumWidth(min(view.sizeHintForColumn(0) + 36, max(self.width(), self.window().width() - 40)))
        super().showPopup()

    def select_data(self, data) -> bool:
        i = self.findData(data)
        if i >= 0:
            self.setCurrentIndex(i)
        return i >= 0


def field(caption: str, widget: QWidget) -> QVBoxLayout:
    box = QVBoxLayout()
    box.setSpacing(2)
    box.addWidget(label(caption, "caption"))
    box.addWidget(widget)
    return box


# --------------------------------------------------------------------------
class FreqDisplay(QWidget):
    """Large frequency readout. Tap the top half of a digit to step up, the bottom
    half to step down; hold to repeat. Mouse wheel works too."""

    freqRequested = Signal(int)

    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.colors = colors
        self._freq = 0
        self._active = False
        self._cells: list[tuple[QRectF, int]] = []
        self._hold_until = 0.0
        self._step = 0
        self._repeat = QTimer(self)
        self._repeat.timeout.connect(self._do_repeat)
        self.setMinimumHeight(84)

    def set_colors(self, colors: dict) -> None:
        self.colors = colors
        self.update()

    def set_active(self, active: bool) -> None:
        self._active = active
        self.update()

    def set_freq(self, hz: int) -> None:
        """Value from the radio. Ignored briefly after a local edit so the display
        does not snap back before the radio has accepted the new frequency."""
        if time.monotonic() < self._hold_until or hz == self._freq:
            return
        self._freq = hz
        self.update()

    def freq(self) -> int:
        return self._freq

    def _ndigits(self) -> int:
        return 10 if self._freq >= 1_000_000_000 else 9

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(c["panel"]))
        p.setPen(QPen(QColor(c["line"]), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        n = self._ndigits()
        nsep = (n - 1) // 3
        sep_w = 0.38
        w, h = self.width() - 16, self.height()
        cell = w / (n + nsep * sep_w)
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        font.setPixelSize(int(max(12, min(h * 0.66, cell * 1.55))))
        font.setBold(True)
        p.setFont(font)
        text = f"{self._freq:0{n}d}"
        self._cells = []
        x = 8.0
        leading = True
        for i, ch in enumerate(text):
            power = n - 1 - i
            if ch != "0" or power <= 6:       # always light the MHz units digit downwards
                leading = False
            rect = QRectF(x, 0, cell, h)
            self._cells.append((rect, power))
            if not self._active:
                color, ch = c["dim"], "-"
            elif leading:
                color = c["line"]
            else:
                color = c["accent"] if power >= 3 else c["text"]
            p.setPen(QColor(color))
            p.drawText(rect, Qt.AlignCenter, ch)
            if self._active:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(c["line"]))
                cx, t = rect.center().x(), 5.0
                p.drawPolygon(QPolygonF([QPointF(cx - t, 4 + t), QPointF(cx + t, 4 + t), QPointF(cx, 4)]))
                p.drawPolygon(QPolygonF([QPointF(cx - t, h - 4 - t), QPointF(cx + t, h - 4 - t),
                                         QPointF(cx, h - 4)]))
            x += cell
            if power and power % 3 == 0:
                p.setPen(QColor(c["dim"]))
                p.drawText(QRectF(x, 0, cell * sep_w, h), Qt.AlignCenter, ".")
                x += cell * sep_w

    def _power_at(self, pos) -> int | None:
        for rect, power in self._cells:
            if rect.contains(pos):
                return power
        return None

    def _apply(self, step: int) -> None:
        new = self._freq + step
        if new < 0 or new > 9_999_999_999:
            return
        self._freq = new
        self._hold_until = time.monotonic() + 0.9
        self.update()
        self.freqRequested.emit(new)

    def step_by(self, hz: int) -> None:
        """Tune by `hz` from what is shown (the waterfall's wheel): several notches in a row add up
        even before the radio has answered the first."""
        if self._active:
            self._apply(hz)

    def go(self, hz: int) -> None:
        """Tune to a frequency (a tap on the waterfall)."""
        if self._active and 0 <= hz <= 9_999_999_999:
            self._apply(int(hz) - self._freq)

    def mousePressEvent(self, e):
        if not self._active:
            return
        power = self._power_at(e.position())
        if power is None:
            return
        self._step = 10 ** power * (1 if e.position().y() < self.height() / 2 else -1)
        self._apply(self._step)
        self._repeat.start(420)

    def _do_repeat(self):
        self._repeat.setInterval(90)
        self._apply(self._step)

    def mouseReleaseEvent(self, _):
        self._repeat.stop()

    def hideEvent(self, _):
        self._repeat.stop()

    def wheelEvent(self, e):
        if not self._active:
            return
        power = self._power_at(e.position())
        if power is not None and e.angleDelta().y():
            self._apply(10 ** power * (1 if e.angleDelta().y() > 0 else -1))


# --------------------------------------------------------------------------
class SMeter(QWidget):
    """Signal bar: S0-S9 then +20/+40/+60 dB. Shows a solid TX bar when transmitting."""

    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.colors = colors
        self._s: float | None = None
        self._tx = False
        self.setFixedHeight(30)

    def set_colors(self, colors: dict) -> None:
        self.colors = colors
        self.update()

    def set_value(self, s: float | None, tx: bool) -> None:
        if (s, tx) != (self._s, self._tx):
            self._s, self._tx = s, tx
            self.update()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(c["panel"]))
        bar_h = h - 13
        if self._tx:
            p.fillRect(QRectF(0, 0, w, bar_h), QColor(c["tx"]))
        elif self._s is not None:
            frac = max(0.0, min(1.0, self._s / 15.0))
            p.fillRect(QRectF(0, 0, w * 9 / 15 * min(1.0, self._s / 9.0), bar_h), QColor(c["ok"]))
            if self._s > 9:
                p.fillRect(QRectF(w * 9 / 15, 0, w * (frac - 9 / 15), bar_h), QColor(c["tx"]))
        f = QFont("Consolas")
        f.setPixelSize(10)
        p.setFont(f)
        for s, text in ((1, "1"), (3, "3"), (5, "5"), (7, "7"), (9, "9"), (11, "+20"),
                        (13, "+40"), (15, "+60")):
            x = w * s / 15
            p.setPen(QPen(QColor(c["bg"]), 1))
            p.drawLine(QPointF(x, 0), QPointF(x, bar_h))
            p.setPen(QColor(c["dim"]))
            p.drawText(QRectF(x - 30, bar_h, 60 if s < 15 else 30, 13),
                       Qt.AlignCenter if s < 15 else Qt.AlignRight | Qt.AlignVCenter, text)
        if self._tx:
            f.setPixelSize(12)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#000000"))
            p.drawText(QRectF(0, 0, w, bar_h), Qt.AlignCenter, "TRANSMIT")


# --------------------------------------------------------------------------
class PolarView(QWidget):
    """Sky / compass plot. Centre is straight up, edge is the horizon, north at top.
    Shows the antenna heading and optionally a satellite. Tap to request a heading."""

    pointRequested = Signal(float, float)       # az, el

    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.colors = colors
        self.heading: tuple[float, float | None] | None = None
        self.target: tuple[float, float] | None = None
        self.track: list[tuple[float, float]] = []
        self.setMinimumSize(180, 180)

    def set_colors(self, colors: dict) -> None:
        self.colors = colors
        self.update()

    def _geom(self):
        r = min(self.width(), self.height()) / 2 - 16
        return QPointF(self.width() / 2, self.height() / 2), r

    def _pt(self, az: float, el: float) -> QPointF:
        centre, r = self._geom()
        d = r * (90 - max(0.0, min(90.0, el))) / 90
        a = math.radians(az)
        return QPointF(centre.x() + d * math.sin(a), centre.y() - d * math.cos(a))

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        centre, r = self._geom()
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(QColor(c["panel"]))
        p.drawEllipse(centre, r, r)
        p.setBrush(Qt.NoBrush)
        for frac in (2 / 3, 1 / 3):
            p.drawEllipse(centre, r * frac, r * frac)
        for az in range(0, 360, 30):
            p.drawLine(self._pt(az, 90 if az % 90 == 0 else 12), self._pt(az, 0))
        f = QFont("Consolas")
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(c["dim"]))
        for az, t in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            pt = self._pt(az, 0)
            a = math.radians(az)
            pt += QPointF(9 * math.sin(a), -9 * math.cos(a))
            p.drawText(QRectF(pt.x() - 8, pt.y() - 8, 16, 16), Qt.AlignCenter, t)
        if len(self.track) > 1:
            p.setPen(QPen(QColor(c["dim"]), 2, Qt.DashLine))
            p.drawPolyline(QPolygonF([self._pt(a, e) for a, e in self.track]))
        if self.heading is not None:
            az, el = self.heading
            p.setPen(QPen(QColor(c["accent"]), 3))
            p.drawLine(centre, self._pt(az, 0))
            if el is not None:
                p.setBrush(QColor(c["accent"]))
                p.drawEllipse(self._pt(az, el), 5, 5)
                p.setBrush(Qt.NoBrush)
        if self.target is not None:
            az, el = self.target
            col = QColor(c["ok"] if el > 0 else c["dim"])
            p.setPen(QPen(col, 2))
            p.setBrush(col if el > 0 else Qt.NoBrush)
            p.drawEllipse(self._pt(az, el), 7, 7)

    def mousePressEvent(self, e):
        centre, r = self._geom()
        dx, dy = e.position().x() - centre.x(), e.position().y() - centre.y()
        d = math.hypot(dx, dy)
        if d < 6 or d > r + 16:
            return
        az = math.degrees(math.atan2(dx, -dy)) % 360
        self.pointRequested.emit(round(az), round(max(0.0, 90 - 90 * d / r)))


# --------------------------------------------------------------------------
class FormDialog(QDialog):
    """Modal form with finger-sized fields. fields: (key, caption, default, secret)."""

    def __init__(self, parent, title: str, fields, ok_text: str = "OK", note: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)   # keyboard window stays usable
        self.edits: dict[str, QLineEdit] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(label(title, "title"))
        if note:
            n = label(note, "note")
            n.setWordWrap(True)
            lay.addWidget(n)
        for key, caption, default, secret in fields:
            e = QLineEdit(default)
            if secret:
                e.setEchoMode(QLineEdit.Password)
            self.edits[key] = e
            e.returnPressed.connect(self.accept)     # ENTER submits, also from the on-screen keyboard
            lay.addLayout(field(caption, e))
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        ok = button(ok_text, "primary", on_click=self.accept)
        row.addWidget(ok)
        lay.addLayout(row)
        self.setMinimumWidth(min(460, parent.window().width() - 60) if parent else 460)

    @staticmethod
    def ask(parent, title, fields, ok_text="OK", note="") -> dict | None:
        dlg = FormDialog(parent, title, fields, ok_text, note)
        if dlg.exec() != QDialog.Accepted:
            return None
        return {k: e.text() for k, e in dlg.edits.items()}


def confirm(parent, text: str, yes: str = "YES", danger: bool = True, title: str = "",
            width: int = 380) -> bool:
    dlg = QDialog(parent, Qt.Dialog | Qt.FramelessWindowHint)
    dlg.setWindowModality(Qt.WindowModal)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(16, 14, 16, 14)
    if title:
        lay.addWidget(label(title, "title"))
    msg = label(text)
    msg.setWordWrap(True)
    lay.addWidget(msg)
    row = QHBoxLayout()
    row.addWidget(button("CANCEL", on_click=dlg.reject))
    row.addWidget(button(yes, "danger" if danger else "primary", on_click=dlg.accept))
    lay.addLayout(row)
    dlg.setMinimumWidth(width)
    return dlg.exec() == QDialog.Accepted


def show_text(parent, title: str, text: str, note: str = "") -> None:
    dlg = QDialog(parent, Qt.Dialog | Qt.FramelessWindowHint)
    dlg.setWindowModality(Qt.WindowModal)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.addWidget(label(title, "title"))
    body = label(text, "value")
    body.setWordWrap(True)
    body.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lay.addWidget(body)
    if note:
        n = label(note, "note")
        n.setWordWrap(True)
        lay.addWidget(n)
    lay.addWidget(button("CLOSE", on_click=dlg.accept))
    dlg.setMinimumWidth(420)
    dlg.exec()


def grid_of(widgets, columns: int, spacing: int = 6) -> QGridLayout:
    g = QGridLayout()
    g.setSpacing(spacing)
    for i, w in enumerate(widgets):
        g.addWidget(w, i // columns, i % columns)
    return g
