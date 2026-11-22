"""Scrolling waterfall display with tap-to-tune."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..audio import SPAN_BINS, SPAN_HZ

ROWS = 200
SCALE_H = 16
RANGE_DB = 50.0

_GRADIENTS = {
    "tactical": [(0.0, "#020403"), (0.3, "#0b3d22"), (0.6, "#3fae4a"), (0.82, "#ffb000"),
                 (1.0, "#ffffff")],
    "night": [(0.0, "#000000"), (0.5, "#6a0b07"), (0.85, "#ff3b30"), (1.0, "#ffc7c0")],
}


def _lut(theme: str) -> list[int]:
    stops = _GRADIENTS.get(theme, _GRADIENTS["tactical"])
    table = []
    for i in range(256):
        t = i / 255
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t <= t1:
                a, b, f = QColor(c0), QColor(c1), (t - t0) / (t1 - t0)
                table.append(QColor(int(a.red() + (b.red() - a.red()) * f),
                                    int(a.green() + (b.green() - a.green()) * f),
                                    int(a.blue() + (b.blue() - a.blue()) * f)).rgb())
                break
    return table


class Waterfall(QWidget):
    freqPicked = Signal(float)

    def __init__(self, colors: dict, theme: str, parent=None):
        super().__init__(parent)
        self.colors = colors
        self._table = _lut(theme)
        self._data = np.zeros((ROWS, SPAN_BINS), dtype=np.uint8)
        self._avg = np.full(SPAN_BINS, -120.0, dtype=np.float32)
        self._floor: float | None = None
        self.rx_freq = 1000.0
        self.bandwidth = 62.5
        self.snap_enabled = True
        self.setMinimumHeight(90)

    def set_theme(self, colors: dict, theme: str) -> None:
        self.colors, self._table = colors, _lut(theme)
        self.update()

    def clear(self) -> None:
        self._data[:] = 0
        self._floor = None
        self.update()

    def add_row(self, db: np.ndarray) -> None:
        self._avg += 0.25 * (db - self._avg)
        med = float(np.median(db))
        self._floor = med if self._floor is None else self._floor + 0.05 * (med - self._floor)
        row = np.clip((db - self._floor + 3.0) * (255.0 / RANGE_DB), 0, 255).astype(np.uint8)
        self._data[1:] = self._data[:-1]
        self._data[0] = row
        self.update()

    def set_freq(self, hz: float) -> None:
        self.rx_freq = hz
        self.update()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, SCALE_H, QColor(c["panel2"]))
        img = QImage(self._data.data, SPAN_BINS, ROWS, SPAN_BINS, QImage.Format_Indexed8)
        img.setColorTable(self._table)
        p.drawImage(QRectF(0, SCALE_H, w, h - SCALE_H), img)
        f = QFont("Consolas")
        f.setPixelSize(10)
        p.setFont(f)
        for hz in range(500, SPAN_HZ, 500):
            x = hz / SPAN_HZ * w
            p.setPen(QColor(c["dim"]))
            p.drawLine(QPointF(x, SCALE_H - 4), QPointF(x, SCALE_H))
            p.drawText(QRectF(x - 30, 0, 60, SCALE_H - 3), Qt.AlignCenter, str(hz))
        x0 = (self.rx_freq - self.bandwidth / 2) / SPAN_HZ * w
        x1 = (self.rx_freq + self.bandwidth / 2) / SPAN_HZ * w
        p.setPen(QPen(QColor(c["tx"]), 1))
        p.drawLine(QPointF(x0, SCALE_H), QPointF(x0, h))
        p.drawLine(QPointF(x1, SCALE_H), QPointF(x1, h))
        xc = (x0 + x1) / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["tx"]))
        p.drawPolygon(QPolygonF([QPointF(xc - 6, 0), QPointF(xc + 6, 0), QPointF(xc, SCALE_H - 2)]))
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(0, 0, w - 1, h - 1)

    def snap(self, hz: float, reach: float = 45.0) -> float:
        """Centre of the signal nearest hz, so a fingertip tap lands on it."""
        per_bin = SPAN_HZ / SPAN_BINS
        lo = max(0, int((hz - reach) / per_bin))
        hi = min(SPAN_BINS, int((hz + reach) / per_bin) + 1)
        seg = self._avg[lo:hi]
        if self._floor is None or not len(seg) or seg.max() < self._floor + 10:
            return hz
        k = int(np.argmax(seg))
        a, b = max(0, k - 8), min(len(seg), k + 9)       # +/- 23 Hz around the strongest bin
        power = 10 ** (seg[a:b] / 10)
        return float((np.arange(lo + a, lo + b) * power).sum() / power.sum() * per_bin)

    def mousePressEvent(self, e):
        hz = e.position().x() / max(1, self.width()) * SPAN_HZ
        if self.snap_enabled:
            hz = self.snap(hz)
        hz = min(SPAN_HZ - 100.0, max(100.0, hz))
        self.freqPicked.emit(round(hz))
