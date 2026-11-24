"""The band plan window opened from the LOG page: one band as the operator's license class
may use it, drawn as a bar and listed, for finding one's way with the tuning knob."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from .. import bandplan as bp
from .widgets import button, label, touch_scroll

KIND_COLOURS = {bp.CW: "#4a90d9", bp.DIGITAL: "#3fae4a", "cw+digital": "#35a3a3", bp.VOICE: "#e08a2c",
                bp.FM: "#d4b13a", bp.REPEATER: "#9b6bd1", bp.SATELLITE: "#2bb5a3", bp.BEACON: "#d0504c",
                bp.MIXED: "#8aa0a8", bp.OTHER: "#737a82"}
NIGHT_SHADES = {bp.CW: 255, bp.DIGITAL: 200, "cw+digital": 225, bp.VOICE: 150, bp.FM: 170, bp.REPEATER: 120,
                bp.SATELLITE: 135, bp.BEACON: 90, bp.MIXED: 105, bp.OTHER: 75}


def kind_colour(kind: str, colors: dict, theme: str) -> QColor:
    if theme == "night":                         # red only: shades of the theme's own colour
        c = QColor(colors["text"])
        c.setAlpha(NIGHT_SHADES.get(kind, 100))
        return c
    return QColor(KIND_COLOURS.get(kind, "#737a82"))


class BandBar(QWidget):
    """The band from end to end: each part in the colour of what it is for, the parts this
    license may not use hatched, and a mark where the radio is."""

    def __init__(self, colors: dict, theme: str = ""):
        super().__init__()
        self.colors, self.theme = colors, theme
        self.plan: bp.Plan | None = None
        self.radio_hz = 0
        self.setFixedHeight(66)

    def set_plan(self, plan: bp.Plan, radio_hz: int = 0) -> None:
        self.plan, self.radio_hz = plan, radio_hz
        self.update()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(c["bg"]))
        plan = self.plan
        if plan is None:
            return
        lo, hi = plan.band.lo, plan.band.hi
        left, right, top, height = 8.0, self.width() - 8.0, 12.0, 28.0

        def x(f: int) -> float:
            return left + (f - lo) / (hi - lo) * (right - left)

        for s in plan.closed:
            r = QRectF(x(s.lo), top, x(s.hi) - x(s.lo), height)
            p.fillRect(r, QColor(c["panel2"]))
            p.fillRect(r, QBrush(QColor(c["line"]), Qt.BDiagPattern))
        for s in plan.open:
            p.fillRect(QRectF(x(s.lo), top, max(1.5, x(s.hi) - x(s.lo)), height), kind_colour(s.kind, c, self.theme))
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(left, top, right - left, height))
        # the frequencies where one part ends and the next begins, as many as there is room for
        font = QFont(self.font())
        font.setPixelSize(10)
        p.setFont(font)
        fm = p.fontMetrics()
        edges = sorted({plan.band.lo, plan.band.hi} | {s.lo for s in plan.open} | {s.hi for s in plan.open})
        taken: list[QRectF] = []
        for f in [edges[0], edges[-1]] + edges[1:-1]:
            text = bp.mhz(f)
            w = fm.horizontalAdvance(text)
            px = min(max(x(f) - w / 2, 0.0), self.width() - w)
            box = QRectF(px - 3, top + height + 4, w + 6, 14)
            if any(box.intersects(t) for t in taken):
                continue
            taken.append(box)
            p.setPen(QPen(QColor(c["dim"]), 1))
            p.drawLine(QPointF(x(f), top + height), QPointF(x(f), top + height + 4))
            p.setPen(QColor(c["text"]))
            p.drawText(box, Qt.AlignCenter, text)
        if lo <= self.radio_hz <= hi:                # where the radio is now
            mx = x(self.radio_hz)
            p.setPen(QPen(QColor(c["bg"]), 1))
            p.setBrush(QColor(c["accent"]))
            p.drawPolygon(QPolygonF([QPointF(mx - 6, 1), QPointF(mx + 6, 1), QPointF(mx, top + 2)]))
            p.setPen(QPen(QColor(c["accent"]), 2))
            p.drawLine(QPointF(mx, top), QPointF(mx, top + height))


class BandPlanDialog(QDialog):
    def __init__(self, parent, ctx, band_name: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.title = label("", "title")
        self.bar = BandBar(ctx.colors, ctx.settings.get("theme"))
        self.rows = QListWidget()
        self.rows.setFocusPolicy(Qt.NoFocus)
        self.rows.setSelectionMode(QListWidget.NoSelection)
        self.rows.setWordWrap(True)
        touch_scroll(self.rows)
        self.note = label("", "note")
        self.note.setWordWrap(True)
        self.prev_btn = button("", on_click=lambda: self._step(-1))
        self.next_btn = button("", on_click=lambda: self._step(1))
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.prev_btn)
        row.addWidget(self.next_btn)
        row.addWidget(button("CLOSE", "primary", on_click=self.accept))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(self.title)
        lay.addWidget(self.bar)
        lay.addWidget(self.rows, 1)
        lay.addWidget(self.note)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(740, win.width() - 40) if win else 740)
        self.setMinimumHeight(min(470, win.height() - 30) if win else 470)
        if win:
            self.setMaximumHeight(win.height() - 20)
        self.plan: bp.Plan | None = None
        self.show_band(band_name)

    def _step(self, by: int) -> None:
        names = [b.name for b in bp.BANDS]
        self.show_band(names[(names.index(self.plan.band.name) + by) % len(names)])

    def _swatch(self, colour: QColor) -> QPixmap:
        pix = QPixmap(16, 16)
        pix.fill(colour)
        return pix

    def show_band(self, band_name: str) -> None:
        ctx, c = self.ctx, self.ctx.colors
        theme = ctx.settings.get("theme")
        licence = ctx.settings.get("license_class") or ""
        plan = self.plan = bp.plan(band_name, licence)
        radio = int(ctx.rig.state.freq) if ctx.rig.connected else 0
        who = bp.CLASS_NAMES[plan.licence].upper() if licence in bp.CLASSES else "LICENSE NOT SET: EVERYTHING SHOWN"
        self.title.setText(f"{plan.band.name} BAND PLAN   ·   {who}")
        self.bar.set_plan(plan, radio)
        self.rows.clear()
        for s in plan.open:
            text = f"{bp.mhz(s.lo)} – {bp.mhz(s.hi)}    {s.label}"
            if s.note:
                text += f"    {s.note}"
            if s.lo <= radio <= s.hi and radio:
                text += "    ◄ THE RADIO IS HERE"
            item = QListWidgetItem(text)
            item.setIcon(self._swatch(kind_colour(s.kind, c, theme)))
            self.rows.addItem(item)
        for s in plan.closed:
            if not s.owners:
                continue                             # between the 60 m channels: nobody's, and not worth a line each
            item = QListWidgetItem(f"{bp.mhz(s.lo)} – {bp.mhz(s.hi)}    NOT ON THIS LICENSE    "
                                   f"{bp.owners_text(s.owners)}")
            item.setForeground(QColor(c["dim"]))
            self.rows.addItem(item)
        if plan.spots:
            item = QListWidgetItem("WHERE TO LOOK:   " + "   ·   ".join(f"{bp.mhz(f)} {what}" for f, what in plan.spots))
            item.setForeground(QColor(c["accent"]))
            self.rows.addItem(item)
        lines = list(plan.notes)
        if licence not in bp.CLASSES:
            lines.append("Choose your license class in SETUP > STATION to see only what is yours.")
        lines.append("What each license may use is the FCC's rules as ARRL lists them; how each band is shared out is "
                     "the ARRL band plan, which is voluntary. Morse may be sent anywhere you may transmit. "
                     "Read 2026-11-23: check for changes.")
        self.note.setText("  ".join(lines))
        names = [b.name for b in bp.BANDS]
        i = names.index(plan.band.name)
        self.prev_btn.setText(f"◄  {names[i - 1]}")
        self.next_btn.setText(f"{names[(i + 1) % len(names)]}  ►")
