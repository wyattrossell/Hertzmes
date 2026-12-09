"""The RIG page's waterfall: a spectrum line over a waterfall, drawn against the real frequency
(not against the pitch of the sound), which can be made wider or narrower and tapped to tune.

What it can show depends on what delivers the picture:
- an SDR receiver delivers a wide piece of the band at once (240 kHz, or 2.4 MHz with a HackRF);
- a radio heard through a sound card delivers only what its own filter passes, about 3 kHz. In
  SSB and CW that sound IS the band (a pitch of 1000 Hz in upper sideband is 1 kHz above the
  dial), so it is drawn where it belongs. Tuning across a band paints the picture as it goes:
  a view wider than 3 kHz shows where the radio has been, and nothing where it has not.
- in FM and AM the sound is speech, not a piece of the band: the picture then shows the pitch
  of the sound, and a tap cannot tune.

The band map: stations other operators have reported (DX cluster spots, `Mark`) are named at
their frequency in small labels above the spectrum line, and a tap on a label says which one
was tapped. With no marks nothing is drawn and a tap does what it always did.

No radio is touched from here: the page that owns the widget does the tuning."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .theme import ink
from .waterfall import _lut

COLS, ROWS = 1024, 120
SCALE_H = 16
RANGE_DB = 48.0
# how wide the view may be, Hz: the steps the zoom buttons go through
SPANS = (500, 1_000, 3_000, 6_000, 12_000, 24_000, 48_000, 96_000, 240_000, 480_000, 1_200_000, 2_400_000)
CW_PITCH = 700.0             # Hz a station on the dial frequency is heard at in CW (most radios' sidetone)

BAND, SOUND = "band", "sound"       # what the picture is drawn against
MARK_H = 13                  # px one row of spot labels is high
MARK_ROWS = 4                # at most this many rows of them, however much is in view
MARK_FADE = 0.55             # how faintly the oldest are drawn (1 = as the newest)
MARK_REACH = 44              # px: a finger within a box this size round a label has tapped it


@dataclass(frozen=True)
class Mark:
    """A station reported on a frequency, to be named in the picture."""
    key: object                 # whatever its owner knows it by: handed back when it is tapped
    hz: float
    text: str                   # the callsign
    level: int = 0              # 0 ordinary, 1 wanted on this band, 2 a country never worked
    when: float = 0.0           # UTC seconds it was reported: old ones fade


def mark_colors(c: dict, level: int) -> tuple[str, str, str]:
    """(background, lettering, edge) of a label, from the theme: a country never worked is the
    theme's accent filled in, one wanted on this band is lettered and edged in it."""
    if level >= 2:
        return c["accent"], ink(c["accent"]), c["accent"]
    if level == 1:
        return c["panel"], c["accent"], c["accent"]
    return c["panel"], c["text"], c["line"]


def nice_step(span_hz: float, most: int = 7) -> float:
    """The distance between marks on a frequency scale, so that at most `most` fit."""
    for exp in range(0, 10):
        for m in (1, 2, 5):
            step = m * 10 ** exp
            if span_hz / step <= most:
                return float(step)
    return span_hz


def span_text(hz: float) -> str:
    return f"{hz / 1e6:g} MHz" if hz >= 1e6 else f"{hz / 1e3:g} kHz" if hz >= 1000 else f"{hz:g} Hz"


def sound_to_band(mode: str, dial: float, sound_hz: float, cw_pitch: float = CW_PITCH) -> float | None:
    """The real frequency of something heard at `sound_hz` in the radio's audio, or None when
    the mode's sound is not a piece of the band (FM, AM, and RTTY, whose pitch each radio
    places differently)."""
    if mode in ("USB", "DATA-U"):
        return dial + sound_hz
    if mode in ("LSB", "DATA-L"):
        return dial - sound_hz
    if mode == "CW":
        return dial + (sound_hz - cw_pitch)
    if mode == "CW-R":
        return dial - (sound_hz - cw_pitch)
    return None


def sound_row(mode: str, dial: float, db, bin_hz: float, cw_pitch: float = CW_PITCH):
    """A spectrum of a radio's sound (lowest pitch first) as (dB with the lowest FREQUENCY first,
    that lowest frequency in Hz, Hz per point), or None when the mode's sound is not a piece of
    the band."""
    low = sound_to_band(mode, dial, 0.0, cw_pitch)
    if low is None:
        return None
    if sound_to_band(mode, dial, 1000.0, cw_pitch) > low:
        return db, low, bin_hz
    return db[::-1], low - (len(db) - 1) * bin_hz, bin_hz    # lower sideband: a higher pitch is a lower frequency


def fine_step(mode: str, radio_step: int = 0) -> int:
    """Hz one notch of the mouse wheel moves the radio."""
    if radio_step:
        return int(radio_step)                   # a radio that only tunes onto channels
    return {"FM": 2500, "DATA-FM": 2500, "NFM": 2500, "WFM": 50_000, "AM": 100}.get(mode, 10)


def tap_round(mode: str, hz: float, radio_step: int = 0) -> int:
    """Where a tap at `hz` tunes to: speech channels sit on a raster, the rest goes to 10 Hz."""
    step = radio_step or {"FM": 1250, "DATA-FM": 1250, "NFM": 1250, "WFM": 50_000, "AM": 500}.get(mode, 10)
    return int(round(hz / step) * step)


def snaps(mode: str) -> bool:
    """Does a tap go to the strongest point near it? Yes for a carrier (Morse, FM, AM), where
    the middle of the signal is the place to be; no for SSB, where the place to be is the
    edge of the speech, which only the operator can judge."""
    return mode in ("CW", "CW-R", "FM", "DATA-FM", "NFM", "WFM", "AM")


class RigFall(QWidget):
    picked = Signal(float)          # a tap: the frequency under it, Hz (only when the picture is the band)
    wheeled = Signal(int)           # the mouse wheel: +1 or -1 notch
    refused = Signal()              # a tap that cannot tune (the picture is the sound)
    spotPicked = Signal(object)     # a tap on a spot's label: that Mark's key

    def __init__(self, colors: dict, theme: str, parent=None):
        super().__init__(parent)
        self.colors = colors
        self._table = _lut(theme)
        self.marks: dict = {}                    # key -> Mark: the band map (empty = nothing is drawn)
        self.mark_life = 3600.0                  # seconds after which a mark is no longer drawn
        self.clock = time.time                   # what "now" is, for the fading
        self._mark_font = QFont("Consolas")
        self._mark_font.setPixelSize(10)
        self._mark_font.setBold(True)
        self._laid: tuple = (None, [], 0)        # what the labels were worked out for, the labels, how many had no room
        self.kind = BAND
        self.centre, self.span = 14_074_000.0, 3_000.0
        self.dial = 0.0                          # where the radio is tuned (the marker)
        self.passband = (0.0, 0.0)               # what it hears, Hz either side of the dial (low, high)
        self.hover: float | None = None          # the pointer's frequency, shown while it is over the picture
        self.live = False
        self.note = ""                           # said in the picture when there is nothing to draw
        self._data = np.zeros((ROWS, COLS), dtype=np.uint8)
        self._avg = np.full(COLS, np.nan)
        self._floor: float | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(72)

    # ---- what is shown -------------------------------------------------------------------------
    def set_theme(self, colors: dict, theme: str) -> None:
        self.colors, self._table = colors, _lut(theme)
        self.update()

    @property
    def lo(self) -> float:
        return self.centre - self.span / 2

    @property
    def hi(self) -> float:
        return self.centre + self.span / 2

    def clear(self) -> None:
        self._data[:] = 0
        self._avg[:] = np.nan
        self._floor = None
        self.update()

    def set_kind(self, kind: str) -> None:
        if kind != self.kind:
            self.kind = kind
            self.clear()

    def set_view(self, centre: float, span: float) -> None:
        """Look at another stretch of the band. What has been drawn moves with it, so a signal
        stays on its own frequency when the radio is tuned or the view is made wider."""
        centre, span = float(centre), float(span)
        if (centre, span) == (self.centre, self.span):
            return
        old_lo, old_span = self.lo, self.span
        self.centre, self.span = centre, span
        f = self.lo + (np.arange(COLS) + 0.5) * (span / COLS)
        src = np.floor((f - old_lo) / old_span * COLS).astype(np.int64)
        ok = (src >= 0) & (src < COLS)
        src = np.clip(src, 0, COLS - 1)
        self._data = np.ascontiguousarray(np.where(ok[None, :], self._data[:, src], 0), dtype=np.uint8)
        self._avg = np.where(ok, self._avg[src], np.nan)
        self.update()

    def add_row(self, db, f_lo: float, bin_hz: float) -> None:
        """One spectrum (dB, lowest frequency first, `bin_hz` apart from `f_lo`) into the picture."""
        db = np.asarray(db, dtype=np.float64)
        n = len(db)
        if n < 2 or bin_hz <= 0:
            return
        med = float(np.median(db))
        self._floor = med if self._floor is None or abs(med - self._floor) > 20 else \
            self._floor + 0.08 * (med - self._floor)
        col_hz = self.span / COLS
        edges = (self.lo + np.arange(COLS + 1) * col_hz - f_lo) / bin_hz      # the spectrum's index at each column's edge
        inside = (edges[1:] > 0) & (edges[:-1] < n)
        if col_hz > bin_hz:                      # several points to a column: the strongest, so nothing narrow is lost
            first = np.clip(np.floor(edges[:-1]).astype(np.int64), 0, n - 1)
            cols = np.maximum.reduceat(db, first)
            flat = np.r_[first[1:] <= first[:-1], False]          # two columns starting on the same point
            cols = np.where(flat, db[first], cols)
        else:
            cols = np.interp((edges[:-1] + edges[1:]) / 2, np.arange(n), db)
        row = np.clip((cols - self._floor + 5.0) * (255.0 / RANGE_DB), 0, 255)
        self._data[1:] = self._data[:-1]
        self._data[0] = np.where(inside, row, 0).astype(np.uint8)
        old = self._avg
        self._avg = np.where(inside, np.where(np.isnan(old), cols, old + 0.3 * (cols - old)), old)
        self.live = True
        self.update()

    def peak_near(self, hz: float, reach_hz: float) -> float:
        """The strongest point of the spectrum line within `reach_hz` of a frequency, if one
        stands 8 dB out of the noise there; otherwise the frequency itself. For landing a tap
        exactly on a Morse carrier."""
        if self._floor is None:
            return hz
        a = int((hz - reach_hz - self.lo) / self.span * COLS)
        b = int((hz + reach_hz - self.lo) / self.span * COLS) + 1
        a, b = max(0, a), min(COLS, b)
        seg = self._avg[a:b]
        if not len(seg) or np.all(np.isnan(seg)) or np.nanmax(seg) < self._floor + 8:
            return hz
        k = a + int(np.nanargmax(seg))
        # the middle of the hump, weighed by power: a column is wide when much of the band is in view
        i = np.arange(max(0, k - 3), min(COLS, k + 4))
        near = self._avg[i]
        power = np.where(np.isnan(near) | (near < self._avg[k] - 12), 0.0, 10 ** (np.nan_to_num(near, nan=-200.0) / 10))
        return self.lo + (float((i * power).sum() / power.sum()) + 0.5) * self.span / COLS

    # ---- the band map ------------------------------------------------------------------------------
    def put_marks(self, marks) -> None:
        """Add marks, or put newer ones in the place of those with the same key."""
        for m in marks:
            self.marks[m.key] = m
        self._laid = (None, [], 0)
        self.update()

    def drop_marks(self, keys) -> None:
        for key in keys:
            self.marks.pop(key, None)
        self._laid = (None, [], 0)
        self.update()

    def labels(self) -> tuple[list, int]:
        """([(where its label is drawn, the Mark)], how many marks in view had no room). The
        marks inside the view, those that matter most first (a country never worked, then the
        newest), each in the first row where it does not run into one already there."""
        if not self.marks or self.kind != BAND:
            return [], 0
        w, h = self.width(), self.height()
        view = (self.lo, self.span, w, h)
        if self._laid[0] == view:
            return self._laid[1], self._laid[2]
        now = self.clock()
        inside = [m for m in self.marks.values() if self.lo <= m.hz <= self.hi and now - m.when <= self.mark_life]
        inside.sort(key=lambda m: (-m.level, -m.when))
        rows = max(1, min(MARK_ROWS, int((h - SCALE_H) * 0.5) // MARK_H))
        metrics = QFontMetricsF(self._mark_font)
        taken: list[list] = [[] for _ in range(rows)]
        placed, left = [], 0
        for m in inside:
            tw = metrics.horizontalAdvance(m.text) + 8
            x = max(2.0, min(self._x(m.hz) - tw / 2, w - 2.0 - tw))
            for r in range(rows):
                if all(x + tw + 3 <= a or b + 3 <= x for a, b in taken[r]):
                    taken[r].append((x, x + tw))
                    placed.append((QRectF(x, SCALE_H + 1 + r * MARK_H, tw, MARK_H - 1), m))
                    break
            else:
                left += 1
        self._laid = (view, placed, left)
        return placed, left

    def mark_at(self, pos) -> Mark | None:
        """The mark whose label a tap at `pos` is on: a label is small, so a finger within
        MARK_REACH px round it counts, and of several the nearest."""
        best, best_d = None, 0.0
        for rect, m in self.labels()[0]:
            dx = max(rect.left() - pos.x(), 0.0, pos.x() - rect.right())
            dy = max(rect.top() - pos.y(), 0.0, pos.y() - rect.bottom())
            if dx <= max(0.0, (MARK_REACH - rect.width()) / 2) and dy <= max(0.0, (MARK_REACH - rect.height()) / 2):
                d = math.hypot(pos.x() - rect.center().x(), pos.y() - rect.center().y())
                if best is None or d < best_d:
                    best, best_d = m, d
        return best

    # ---- drawing ---------------------------------------------------------------------------------
    def _x(self, hz: float) -> float:
        return (hz - self.lo) / self.span * self.width()

    def freq_at(self, x: float) -> float:
        return self.lo + x / max(1, self.width()) * self.span

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        w, h = self.width(), self.height()
        spec_h = max(18, int((h - SCALE_H) * 0.32))
        top = SCALE_H + spec_h
        p.fillRect(0, 0, w, top, QColor(c["panel2"]))
        img = QImage(self._data.data, COLS, ROWS, COLS, QImage.Format_Indexed8)
        img.setColorTable(self._table)
        p.drawImage(QRectF(0, top, w, h - top), img)
        f = QFont("Consolas")
        f.setPixelSize(10)
        p.setFont(f)
        # what the radio hears, as a lighter band behind the spectrum line
        a, b = self.passband
        if self.dial and (a or b):
            x0, x1 = self._x(self.dial + a), self._x(self.dial + b)
            shade = QColor(c["accent"])
            shade.setAlpha(34)
            p.fillRect(QRectF(x0, SCALE_H, max(1.0, x1 - x0), spec_h), shade)
        # the scale
        step = nice_step(self.span)
        sound = self.kind == SOUND
        digits = max(0, 6 - int(math.floor(math.log10(step)))) if not sound else 0
        tick = math.ceil(self.lo / step) * step
        p.setPen(QColor(c["dim"]))
        while tick < self.hi:
            x = self._x(tick)
            p.drawLine(QPointF(x, SCALE_H - 4), QPointF(x, SCALE_H))
            if 34 < x < w - 34:
                text = f"{tick:.0f}" if sound else f"{tick / 1e6:.{min(digits, 6)}f}"
                p.drawText(QRectF(x - 48, 0, 96, SCALE_H - 3), Qt.AlignCenter, text)
            tick += step
        # the spectrum line
        if self._floor is not None:
            n = max(2, min(w, COLS))
            idx = (np.arange(n) * COLS) // n
            lvl = self._avg[idx]
            ok = ~np.isnan(lvl)
            y = top - 2 - np.clip((np.where(ok, lvl, self._floor) - self._floor + 4.0) / RANGE_DB, 0, 1) * (spec_h - 4)
            xs = (np.arange(n) + 0.5) * w / n
            p.setPen(QPen(QColor(c["accent"]), 1))
            run: list = []
            for good, xa, ya in zip(ok, xs, y):  # only where something has been heard
                if good:
                    run.append(QPointF(float(xa), float(ya)))
                elif run:
                    p.drawPolyline(QPolygonF(run))
                    run = []
            if run:
                p.drawPolyline(QPolygonF(run))
        # where the radio is tuned
        if self.dial and self.lo < self.dial < self.hi and not sound:
            x = self._x(self.dial)
            p.setPen(QPen(QColor(c["tx"]), 1))
            p.drawLine(QPointF(x, SCALE_H), QPointF(x, h))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["tx"]))
            p.drawPolygon(QPolygonF([QPointF(x - 6, 0), QPointF(x + 6, 0), QPointF(x, SCALE_H - 2)]))
        # the band map: who has been reported where
        labels, left = self.labels()
        if labels:
            now = self.clock()
            p.setFont(self._mark_font)
            for rect, m in labels:
                back, letters, edge = mark_colors(c, m.level)
                age = min(1.0, max(0.0, (now - m.when) / self.mark_life))
                p.setOpacity(1.0 - (1.0 - MARK_FADE) * age)
                x = self._x(m.hz)
                p.setPen(QPen(QColor(edge), 1))
                if rect.bottom() < top - 1:      # a line down to the trace, exactly on the frequency
                    p.drawLine(QPointF(x, rect.bottom()), QPointF(x, top - 1))
                p.fillRect(rect, QColor(back))
                p.setBrush(Qt.NoBrush)
                p.drawRect(rect)
                p.setPen(QColor(letters))
                p.drawText(rect, Qt.AlignCenter, m.text)
            p.setOpacity(1.0)
            p.setFont(f)
        # the pointer
        if self.hover is not None and self.lo <= self.hover <= self.hi:
            x = self._x(self.hover)
            p.setPen(QPen(QColor(c["text"]), 1, Qt.DotLine))
            p.drawLine(QPointF(x, SCALE_H), QPointF(x, h))
            text = f"{self.hover:.0f} Hz" if sound else f"{self.hover / 1e6:.5f}"
            box = QRectF(min(max(2.0, x + 6), w - 92), SCALE_H + 2, 90, 14)
            p.fillRect(box, QColor(c["panel"]))
            p.setPen(QColor(c["text"]))
            p.drawText(box, Qt.AlignCenter, text)
        # how much is in view, and anything that has to be said
        p.setPen(QColor(c["dim"]))
        wide = ("SOUND " if sound else "") + span_text(self.span) + " WIDE"
        below = max([top + 2.0] + [r.bottom() + 2 for r, _m in labels if r.right() > w - 240])   # clear of the labels
        p.drawText(QRectF(w - 150, below, 146, 14), Qt.AlignRight | Qt.AlignVCenter, wide)
        if left:                                 # more stations reported here than there is room to name
            p.drawText(QRectF(w - 240, below + 14, 236, 14), Qt.AlignRight | Qt.AlignVCenter,
                       f"+{left} MORE SPOT{'S' if left != 1 else ''}: ZOOM IN (+)")
        if self.note:
            f.setPixelSize(12)
            p.setFont(f)
            p.setPen(QColor(c["text"]))
            p.drawText(QRectF(8, top, w - 16, h - top), Qt.AlignCenter | Qt.TextWordWrap, self.note)
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(0, 0, w - 1, h - 1)

    # ---- the pointer and the finger ----------------------------------------------------------------
    def mouseMoveEvent(self, e):
        self.hover = self.freq_at(e.position().x())
        self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def mousePressEvent(self, e):
        mark = self.mark_at(e.position()) if self.marks else None
        if mark is not None:                     # a station's label: its owner tunes to the station
            self.hover = mark.hz
            self.spotPicked.emit(mark.key)
            self.update()
            return
        hz = self.freq_at(e.position().x())
        self.hover = hz
        if self.kind == BAND:
            self.picked.emit(hz)
        else:
            self.refused.emit()
        self.update()

    def wheelEvent(self, e):
        if e.angleDelta().y():
            self.wheeled.emit(1 if e.angleDelta().y() > 0 else -1)
            e.accept()
