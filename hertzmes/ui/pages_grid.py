"""GRID page: every station heard, on a world map of grid squares, with a roster beside it.

Stations come from this program's own FT8, FT4 and JS8 decoding and, when the feed is
on, from WSJT-X (see wsjtx.py). A square that has been heard but is not in the logbook
is marked as new; a station that sent no locator is shown on its country (dxcc.py).
The other view, HEARS ME, shows the stations that reported hearing this one
(pskreporter.py). AWARDS adds up the logbook; OPTIONS holds the sources and alerts.
"""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import mapdata, prop, pskreporter, timesync
from ..geo import BANDS, band_for, grid_to_latlon
from ..tracker import AWARD_BANDS
from .pages_prop import land
from .widgets import TouchCombo, button, field, label, touch_scroll

# One colour per band, chosen to stay apart on a dark or a light map.
BAND_COLORS = {"160m": "#9b59b6", "80m": "#5b6ee1", "60m": "#3498db", "40m": "#17a2b8", "30m": "#1abc9c",
               "20m": "#2ecc71", "17m": "#a3cb38", "15m": "#f1c40f", "12m": "#f39c12", "10m": "#e67e22",
               "6m": "#e74c3c", "2m": "#ff6fb5", "70cm": "#c0392b", "23cm": "#8d6e63", "": "#95a5a6"}
WINDOWS = ((900, "15 MIN"), (3600, "1 HOUR"), (6 * 3600, "6 HOURS"))
ZOOMS = (1.0, 2.0, 4.0, 8.0, 16.0, 32.0)


def square_origin(square: str) -> tuple[float, float]:
    """South-west corner (lat, lon) of a four-character square, which is 1 degree by 2."""
    lat, lon = grid_to_latlon(square[:4])
    return lat - 0.5, lon - 1.0


def age_text(seconds: float) -> str:
    s = int(max(0.0, seconds))
    if s < 90:
        return f"{s}s"
    return f"{s // 60}m" if s < 5400 else f"{s // 3600}h"


class GridMap(QWidget):
    """World map of grid squares. Drag to move, the buttons (or a mouse wheel) to zoom,
    tap a square to choose it."""

    picked = Signal(str)                   # four-character square under a tap ("" if none heard there)

    def __init__(self, colors: dict, theme: str = ""):
        super().__init__()
        self.colors, self.theme = colors, theme
        self.squares: dict[str, list] = {}         # square -> spots heard there, newest first
        # stations with no locator, gathered at their country's reference point:
        # "~JA" -> (lat, lon, spots). Drawn as open diamonds: a country, not a square.
        self.unplaced: dict[str, tuple] = {}
        self.marks: dict[str, str] = {}            # square or "~JA" -> "watch" | "dxcc": a brighter outline
        self.show_new = True                       # outline squares that are not in the log
        self.worked: set[str] = set()
        self.home: tuple[float, float] | None = None
        self.selected = ""
        self.when = 0.0
        self.zoom = 1.0
        self.zooms = ZOOMS                         # the steps the zoom buttons go through
        self.centre = (20.0, 0.0)                  # lat, lon
        self._land: QPainterPath | None = None
        self._borders: QPainterPath | None = None
        self._states: QPainterPath | None = None
        self._press = None
        self._dragged = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(240, 140)

    # ---- geometry -------------------------------------------------------------------
    def set_colors(self, colors: dict, theme: str = "") -> None:
        self.colors, self.theme = colors, theme
        self.update()

    def scale(self) -> float:
        """Pixels per degree."""
        return min(self.width() / 360.0, self.height() / 180.0) * self.zoom

    def _clamp(self) -> None:
        s = self.scale()
        half_lon, half_lat = self.width() / 2 / s, self.height() / 2 / s
        lat, lon = self.centre
        lon = 0.0 if half_lon >= 180 else max(-180 + half_lon, min(180 - half_lon, lon))
        lat = 0.0 if half_lat >= 90 else max(-90 + half_lat, min(90 - half_lat, lat))
        self.centre = (lat, lon)

    def xy(self, lat: float, lon: float) -> QPointF:
        s = self.scale()
        return QPointF(self.width() / 2 + (lon - self.centre[1]) * s, self.height() / 2 - (lat - self.centre[0]) * s)

    def latlon(self, x: float, y: float) -> tuple[float, float]:
        s = self.scale()
        return self.centre[0] - (y - self.height() / 2) / s, self.centre[1] + (x - self.width() / 2) / s

    def set_zoom(self, zoom: float, about: tuple[float, float] | None = None) -> None:
        self.zoom = min(self.zooms[-1], max(self.zooms[0], zoom))
        if about is not None:
            self.centre = about
        self._clamp()
        self.update()

    def step_zoom(self, direction: int, at: QPointF | None = None) -> None:
        """One step in or out. With `at` (a point of this widget) the place under that point
        stays under it: the map zooms where the pointer or the finger is, not at its middle."""
        z = self.zooms
        i = min(range(len(z)), key=lambda k: abs(z[k] - self.zoom))
        zoom = z[max(0, min(len(z) - 1, i + direction))]
        if at is None or zoom == self.zoom:
            self.set_zoom(zoom)
            return
        lat, lon = self.latlon(at.x(), at.y())
        self.zoom = zoom
        s = self.scale()
        self.set_zoom(zoom, (lat + (at.y() - self.height() / 2) / s, lon - (at.x() - self.width() / 2) / s))

    def show_world(self) -> None:
        self.zoom, self.centre = 1.0, (0.0, 0.0)
        self._clamp()
        self.update()

    def centre_on(self, square: str) -> None:
        try:
            self.centre = grid_to_latlon(square[:4])
        except ValueError:
            return
        self._clamp()
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._clamp()

    # ---- touch ----------------------------------------------------------------------
    def mousePressEvent(self, e):
        self._press, self._dragged = (e.position(), self.centre), False

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        start, centre = self._press
        d = e.position() - start
        if not self._dragged and abs(d.x()) + abs(d.y()) < 8:
            return                             # a finger never lands perfectly still
        self._dragged = True
        s = self.scale()
        self.centre = (centre[0] + d.y() / s, centre[1] - d.x() / s)
        self._clamp()
        self.update()

    def mouseReleaseEvent(self, e):
        if self._press is not None and not self._dragged:
            lat, lon = self.latlon(e.position().x(), e.position().y())
            if -90 <= lat < 90 and -180 <= lon < 180:
                from ..geo import latlon_to_grid

                square = latlon_to_grid(lat, lon)[:4].upper()
                if square not in self.squares:           # a small mark is hard to hit: take the nearest
                    square = self._nearest(e.position())
                self.picked.emit(square)
        self._press = None

    def _nearest(self, pos: QPointF, reach: float = 22.0) -> str:
        best, found = reach, ""
        places = [(key, grid_to_latlon(key)) for key in self.squares]
        places += [(key, (lat, lon)) for key, (lat, lon, _) in self.unplaced.items()]
        for key, (lat, lon) in places:
            p = self.xy(lat, lon)
            d = abs(p.x() - pos.x()) + abs(p.y() - pos.y())
            if d < best:
                best, found = d, key
        return found

    def spots_at(self, key: str) -> list:
        """The stations behind a square or a country mark, newest first."""
        if key in self.squares:
            return self.squares[key]
        return self.unplaced[key][2] if key in self.unplaced else []

    def centre_on_key(self, key: str) -> None:
        if key in self.unplaced:
            self.centre = self.unplaced[key][:2]
            self._clamp()
            self.update()
        elif key:
            self.centre_on(key)

    def wheelEvent(self, e):
        if e.angleDelta().y():
            self.step_zoom(1 if e.angleDelta().y() > 0 else -1, e.position())

    def mouseDoubleClickEvent(self, e):
        """A double tap (or double click) zooms in on the place tapped."""
        self._press = None                       # the release that follows is not another tap
        self.step_zoom(1, e.position())

    # ---- drawing --------------------------------------------------------------------
    def band_color(self, band: str) -> QColor:
        if self.theme == "night":                    # red only: keep the operator's night vision
            return QColor(self.colors["text"])
        return QColor(BAND_COLORS.get(band, BAND_COLORS[""]))

    def _square_rect(self, square: str) -> QRectF:
        lat, lon = square_origin(square)
        a, b = self.xy(lat + 1.0, lon), self.xy(lat, lon + 2.0)
        return QRectF(a, b)

    def _draw_towns(self, p: QPainter, s: float) -> None:
        """Town names, more of them the closer in, none on top of another."""
        most = mapdata.rank_for(s)
        if most < 0:
            return
        c = self.colors
        font = QFont(self.font())
        font.setPixelSize(10)
        p.setFont(font)
        fm = p.fontMetrics()
        view = QRectF(self.rect())
        taken: list[QRectF] = []
        dot = QColor(c["dim"])
        for name, lat, lon, rank, _pop in mapdata.places():
            if rank > most:
                break                                    # they are in order of importance
            mid = self.xy(lat, lon)
            if not view.contains(mid):
                continue
            box = QRectF(mid.x() + 4, mid.y() - 7, fm.horizontalAdvance(name) + 2, 13)
            if any(box.intersects(t) for t in taken):
                continue
            taken.append(box)
            p.setPen(Qt.NoPen)
            p.setBrush(dot)
            p.drawEllipse(mid, 2.0, 2.0)
            p.setPen(dot)
            p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, name)
            if len(taken) >= 160:
                break

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(c["bg"]))
        s = self.scale()
        world = QRectF(self.xy(90, -180), self.xy(-90, 180))
        p.fillRect(world, QColor(c["panel"]))
        p.setClipRect(world.intersected(QRectF(self.rect())))
        p.setRenderHint(QPainter.Antialiasing)
        if self._land is None:                       # in degrees: x = longitude, y = -latitude
            path = QPainterPath()
            for ring in land():
                path.addPolygon(QPolygonF([QPointF(ring[i], -ring[i + 1]) for i in range(0, len(ring), 2)]))
                path.closeSubpath()
            self._land = path
        origin = self.xy(0, 0)
        p.save()
        p.setTransform(QTransform(s, 0, 0, s, origin.x(), origin.y()))
        pen = QPen(QColor(c["dim"]), 1)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(QColor(c["panel2"]))
        p.drawPath(self._land)
        if self._borders is None:                    # countries, and states and provinces, in the same degrees
            self._borders, self._states = QPainterPath(), QPainterPath()
            for target, rings in ((self._borders, mapdata.borders()), (self._states, mapdata.states())):
                for ring in rings:
                    target.addPolygon(QPolygonF([QPointF(ring[i], -ring[i + 1]) for i in range(0, len(ring), 2)]))
        p.setBrush(Qt.NoBrush)
        if s >= 2.0:
            pen = QPen(QColor(c["dim"]), 1)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawPath(self._borders)
        if s >= 6.0:
            pen = QPen(QColor(c["line"]), 1, Qt.DashLine)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawPath(self._states)
        p.restore()
        self._draw_towns(p, s)

        # squares in the logbook, quietly, so that new ones stand out against them
        lat0, lon0 = self.latlon(0, self.height())
        lat1, lon1 = self.latlon(self.width(), 0)
        worked = QColor(c["dim"])
        worked.setAlpha(70)
        p.setPen(Qt.NoPen)
        p.setBrush(worked)
        if s * 2.0 >= 3.0:
            for square in self.worked:
                if square in self.squares:
                    continue
                la, lo = square_origin(square)
                if lo + 2 >= lon0 and lo <= lon1 and la + 1 >= lat0 and la <= lat1:
                    p.drawRect(self._square_rect(square))

        # night
        if self.when:
            line, night_north = prop.terminator(self.when)
            edge = 90.0 if night_north else -90.0
            poly = QPolygonF([self.xy(edge, -180.0)] + [self.xy(lat, lon) for lon, lat in line]
                             + [self.xy(edge, 180.0)])
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 95) if QColor(c["bg"]).lightness() < 128 else QColor(0, 0, 40, 55))
            p.drawPolygon(poly)

        # the grid: fields always, squares once they are wide enough to mean something
        font = QFont(self.font())
        p.setPen(QPen(QColor(c["line"]), 1))
        if s * 2.0 >= 12.0:
            lon = int((max(-180.0, lon0) + 180) // 2) * 2 - 180
            while lon <= min(180.0, lon1):
                p.drawLine(self.xy(max(-90.0, lat0), lon), self.xy(min(90.0, lat1), lon))
                lon += 2
            lat = int((max(-90.0, lat0) + 90) // 1) - 90
            while lat <= min(90.0, lat1):
                p.drawLine(self.xy(lat, max(-180.0, lon0)), self.xy(lat, min(180.0, lon1)))
                lat += 1
        p.setPen(QPen(QColor(c["dim"] if s * 2.0 >= 12.0 else c["line"]), 1))     # bolder once squares are drawn
        for i in range(19):
            p.drawLine(self.xy(-90, -180 + 20 * i), self.xy(90, -180 + 20 * i))
            p.drawLine(self.xy(-90 + 10 * i, -180), self.xy(-90 + 10 * i, 180))
        if s * 20.0 >= 44.0 and s * 2.0 < 44.0:      # field names, until the squares carry their own
            font.setPixelSize(12 if s * 20.0 < 120 else 16)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(c["dim"]))
            for i in range(18):
                for j in range(18):
                    cell = QRectF(self.xy(-90 + 10 * (j + 1), -180 + 20 * i), self.xy(-90 + 10 * j, -180 + 20 * (i + 1)))
                    if cell.intersects(QRectF(self.rect())):
                        p.drawText(cell.adjusted(3, 2, 0, 0), Qt.AlignLeft | Qt.AlignTop, chr(65 + i) + chr(65 + j))

        # the stations
        new_pen = QPen(QColor(c["text"]), 2)
        mark_pens = {"watch": QPen(QColor(c["tx"]), 3), "dxcc": QPen(QColor(c["accent"]), 3)}
        for key, (lat, lon, spots) in self.unplaced.items():     # no locator: an open diamond on its country
            mid = self.xy(lat, lon)
            if not QRectF(self.rect()).adjusted(-8, -8, 8, 8).contains(mid):
                continue
            color = self.band_color(band_for(spots[0].freq))
            p.setPen(mark_pens.get(self.marks.get(key, ""), QPen(color, 2)))
            hollow = QColor(color)
            hollow.setAlpha(70)
            p.setBrush(hollow)
            r = 6.0
            p.drawPolygon(QPolygonF([QPointF(mid.x(), mid.y() - r), QPointF(mid.x() + r, mid.y()),
                                     QPointF(mid.x(), mid.y() + r), QPointF(mid.x() - r, mid.y())]))
            if s * 2.0 >= 20.0:
                font.setBold(True)
                font.setPixelSize(11)
                p.setFont(font)
                p.setPen(QColor(c["text"]))
                more = f" +{len(spots) - 1}" if len(spots) > 1 else ""
                p.drawText(QRectF(mid.x() + 9, mid.y() - 8, 140, 16), Qt.AlignLeft | Qt.AlignVCenter,
                           spots[0].call + more)
        for square, spots in self.squares.items():
            r = self._square_rect(square)
            if not r.intersects(QRectF(self.rect())):
                continue
            if r.width() < 9.0:                          # seen from far off: a mark big enough to see
                mid = r.center()
                r = QRectF(mid.x() - 4.5, mid.y() - 4.5, 9.0, 9.0)
            fill = self.band_color(band_for(spots[0].freq))
            fill.setAlpha(205)
            is_new = self.show_new and square not in self.worked
            p.setPen(mark_pens.get(self.marks.get(square, ""), new_pen if is_new else QPen(QColor(c["bg"]), 1)))
            p.setBrush(fill)
            p.drawRect(r)
            if r.width() >= 44.0:
                font.setBold(True)
                font.setPixelSize(11 if r.width() < 70 else 13)
                p.setFont(font)
                p.setPen(QColor("#000000"))
                p.drawText(r.adjusted(2, 1, -2, 0), Qt.AlignLeft | Qt.AlignTop, square)
                if r.width() >= 70.0:
                    more = f" +{len(spots) - 1}" if len(spots) > 1 else ""
                    p.drawText(r.adjusted(2, 0, -2, -1), Qt.AlignLeft | Qt.AlignBottom, spots[0].call + more)
        if self.selected:
            try:
                if self.selected in self.unplaced:
                    mid = self.xy(*self.unplaced[self.selected][:2])
                    r = QRectF(mid.x() - 7, mid.y() - 7, 14, 14)
                else:
                    r = self._square_rect(self.selected)
            except ValueError:
                r = None
            if r is not None:
                if r.width() < 14.0:
                    mid = r.center()
                    r = QRectF(mid.x() - 7, mid.y() - 7, 14, 14)
                p.setPen(QPen(QColor(c["accent"]), 3))
                p.setBrush(Qt.NoBrush)
                p.drawRect(r.adjusted(-2, -2, 2, 2))
        if self.home:
            p.setPen(QPen(QColor(c["bg"]), 1.5))
            p.setBrush(QColor(c["text"]))
            p.drawEllipse(self.xy(*self.home), 5, 5)

        # which colour is which band, for the bands on the map just now
        p.setClipping(False)
        shown = list(self.squares.values()) + [u[2] for u in self.unplaced.values()]
        bands = [name for name, *_ in BANDS if any(band_for(sp[0].freq) == name for sp in shown)]
        if bands and self.theme != "night":
            font.setBold(False)
            font.setPixelSize(11)
            p.setFont(font)
            x, y = 6.0, self.height() - 18.0
            width = sum(p.fontMetrics().horizontalAdvance(b) + 22 for b in bands) + 4
            back = QColor(c["bg"])
            back.setAlpha(190)
            p.fillRect(QRectF(x - 3, y - 3, width, 18), back)
            for b in bands:
                p.fillRect(QRectF(x, y, 10, 10), self.band_color(b))
                p.setPen(QColor(c["text"]))
                p.drawText(QRectF(x + 13, y - 3, 80, 16), Qt.AlignLeft | Qt.AlignVCenter, b)
                x += p.fontMetrics().horizontalAdvance(b) + 22
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class GridPage(QWidget):
    pathRequested = Signal(str)            # locator to forecast a path to (handled by the main window)
    _reports = Signal(object, str)         # PSK Reporter's answer (list of reports, or None and why)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.spots: list = []
        self.keys: dict = {}                            # (call, band) -> where it is drawn: "FN42", "~JA" or ""
        self.choice: tuple[str, str] | None = None      # (call, band) picked in the roster
        self.pskr_url = pskreporter.URL
        self.pacer = pskreporter.Pacer()
        self.pskr_state = ""
        self._asking = False
        s = ctx.settings

        self.view = TouchCombo()
        self.view.addItem("I HEAR", "heard")
        self.view.addItem("HEARS ME", "hears")
        if not self.view.select_data(s.get("grid_view")):
            self.view.select_data("heard")
        self.view.setFixedWidth(112)
        self.view.activated.connect(lambda _: self._view_changed())
        self.band = TouchCombo()
        self.band.addItem("ALL BANDS", "")
        for name, *_ in BANDS:
            self.band.addItem(name, name)
        self.band.select_data(s.get("grid_band") or "")
        self.band.setFixedWidth(120)
        self.band.activated.connect(lambda _: (s.set("grid_band", self.band.currentData()), self.refresh()))
        self.window_box = TouchCombo()
        for seconds, text in WINDOWS:
            self.window_box.addItem(text, seconds)
        if not self.window_box.select_data(int(s.get("grid_window") or 3600)):
            self.window_box.select_data(3600)
        self.window_box.setFixedWidth(104)
        self.window_box.activated.connect(lambda _: (s.set("grid_window", self.window_box.currentData()),
                                                     self.refresh()))
        self.map = GridMap(ctx.colors, s.get("theme"))
        self.map.picked.connect(self._mark_picked)
        out_btn = button("−", on_click=lambda: self.map.step_zoom(-1))
        in_btn = button("+", on_click=lambda: self.map.step_zoom(1))
        for b in (out_btn, in_btn):
            b.setFixedWidth(44)
        world_btn = button("WORLD", on_click=self.map.show_world)
        world_btn.setFixedWidth(66)
        self.counts = label("", "status")
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(self.view)
        top.addWidget(self.band)
        top.addWidget(self.window_box)
        top.addWidget(out_btn)
        top.addWidget(in_btn)
        top.addWidget(world_btn)
        top.addWidget(self.counts, 1)

        self.roster = QListWidget()
        self.roster.setObjectName("decodes")
        self.roster.setFixedWidth(250)
        touch_scroll(self.roster)
        self.roster.itemClicked.connect(self._row_tapped)
        mid = QHBoxLayout()
        mid.setSpacing(8)
        mid.addWidget(self.map, 1)
        mid.addWidget(self.roster)

        self.detail = label("", "status")
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(46)
        self.detail.mousePressEvent = lambda _e: self._open_card()     # the full callbook entry
        ctx.callbook.result.connect(lambda *_: self._describe())
        ctx.nicknamesChanged.connect(self.refresh)
        self.path_btn = button("PATH", on_click=self._path)
        self.path_btn.setFixedWidth(68)
        self.path_btn.setEnabled(False)
        self.awards_btn = button("AWARDS", on_click=self._awards)
        self.awards_btn.setFixedWidth(84)
        self.options_btn = button("OPTIONS", on_click=self._options)
        self.options_btn.setFixedWidth(88)
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addWidget(self.detail, 1)
        bottom.addWidget(self.path_btn)
        bottom.addWidget(self.awards_btn)
        bottom.addWidget(self.options_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(top)
        lay.addLayout(mid, 1)
        lay.addLayout(bottom)

        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self._reports.connect(self._got_reports)
        ctx.settingsChanged.connect(self._setting)
        ctx.logger.changed.connect(self._load_worked)
        ctx.wsjtx.stateChanged.connect(lambda _: self._describe())
        self._load_worked()
        self.refresh()

    # ---- lifecycle ----------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._load_worked()
        self.refresh()
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.map.set_colors(self.ctx.colors, self.ctx.settings.get("theme"))
            self.refresh()
        elif key in ("grid", "callsign"):
            self.refresh()

    def hears(self) -> bool:
        """True when the page shows who hears this station, not whom it hears."""
        return self.view.currentData() == "hears"

    def _view_changed(self) -> None:
        self.ctx.settings.set("grid_view", self.view.currentData())
        self.choice, self.map.selected = None, ""
        self.refresh()

    def _load_worked(self) -> None:
        """Squares in the logbook: a station heard from any other square is a new one."""
        self.map.worked = set(self.ctx.worked.all.squares)
        self.map.update()

    # ---- who hears me (PSK Reporter) -------------------------------------------------------------
    def _ask_pskreporter(self) -> None:
        s = self.ctx.settings
        mycall = (s.get("callsign") or "").strip().upper()
        if not self.hears() or self._asking or not self.isVisible():
            return
        if not s.get("pskr_enabled"):
            self.pskr_state = "PSK Reporter is switched off: OPTIONS turns it on."
            return
        if not mycall:
            self.pskr_state = "Set your callsign in SETUP > STATION to ask PSK Reporter who hears you."
            return
        if not self.pacer.due():
            return
        self.pacer.mark()
        self._asking = True
        self.pskr_state = f"Asking PSK Reporter who has heard {mycall}..."
        url = self.pskr_url

        def work():
            try:
                self._reports.emit(pskreporter.fetch(mycall, 6 * 3600, url), mycall)
            except (OSError, ValueError) as e:
                self._reports.emit(None, str(e) or e.__class__.__name__)

        threading.Thread(target=work, name="pskreporter", daemon=True).start()

    def _got_reports(self, reports, info: str) -> None:
        self._asking = False
        if reports is None:
            self.pskr_state = f"PSK Reporter could not be asked: {info}. It will be tried again in 5 minutes."
        else:
            for r in reports:
                self.ctx.heard_me.add(r.call, r.grid, r.snr if r.snr is not None else 0, r.freq, r.mode, r.when,
                                      "PSKR", any_name=True)
            self.pskr_state = (f"PSK Reporter: {len(reports)} report{'' if len(reports) == 1 else 's'} of {info} "
                               f"in the last 6 hours, asked at {time.strftime('%H:%M', time.gmtime(timesync.now()))}Z.")
        self.refresh()

    # ---- the picture ----------------------------------------------------------------------
    def refresh(self) -> None:
        now = timesync.now()
        hears = self.hears()
        if hears:
            self._ask_pskreporter()
        log = self.ctx.heard_me if hears else self.ctx.heard
        log.prune(now)
        self.spots = sorted(log.recent(now, float(self.window_box.currentData()),
                                       self.band.currentData() or "", located=False), key=lambda sp: -sp.when)
        countries, alerts = self.ctx.worked.countries, self.ctx.alerts
        squares: dict[str, list] = {}
        unplaced: dict[str, tuple] = {}
        marks: dict[str, str] = {}
        self.keys = {}
        new_countries = 0
        for sp in self.spots:
            ent = countries.lookup(sp.call)
            if sp.square:
                key = sp.square
                squares.setdefault(key, []).append(sp)
            elif ent is not None:                         # no locator: gathered on its country
                key = "~" + ent.prefix
                unplaced.setdefault(key, (ent.lat, ent.lon, []))[2].append(sp)
            else:
                key = ""
            self.keys[(sp.call, band_for(sp.freq))] = key
            if key and not hears:
                _, new_country, watched = alerts.flags(sp)
                if watched:
                    marks[key] = "watch"
                elif new_country and marks.get(key) != "watch":
                    marks[key] = "dxcc"
        self.map.squares, self.map.unplaced, self.map.marks = squares, unplaced, marks
        self.map.show_new, self.map.when = not hears, now
        try:
            self.map.home = grid_to_latlon(self.ctx.settings.get("grid"))
        except ValueError:
            self.map.home = None
        if self.map.selected and not self.map.spots_at(self.map.selected):
            self.map.selected = ""
        self.map.update()

        c = self.ctx.colors
        keep = self.choice
        self.roster.clear()
        seen_new = set()
        for sp in self.spots:
            band = band_for(sp.freq)
            key = self.keys[(sp.call, band)]
            # a station with a nickname is listed by it (the callsign is in the line below the map)
            name = self.ctx.nicknames.get(sp.call) or sp.call
            text = f"{name:<9.9} {(key or '----'):<4.4} {sp.snr:+03d} {band or '?':>4} {age_text(now - sp.when):>4}"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, (sp.call, band))
            if not hears:
                new_square, new_country, watched = alerts.flags(sp)
                if new_country:
                    ent = countries.lookup(sp.call)
                    if ent.counts_as not in seen_new:
                        seen_new.add(ent.counts_as)
                        new_countries += 1
                if watched:
                    item.setForeground(QColor(c["tx"]))
                elif new_country:
                    item.setForeground(QColor(c["accent"]))
                elif new_square:
                    item.setForeground(QColor(c["ok"]))
                elif not key:
                    item.setForeground(QColor(c["dim"]))
            elif not key:
                item.setForeground(QColor(c["dim"]))
            self.roster.addItem(item)
            if keep == (sp.call, band):
                self.roster.setCurrentItem(item)
        if not self.spots:
            item = QListWidgetItem("Nobody reported yet." if hears else "No stations heard yet.")
            item.setForeground(QColor(c["dim"]))
            item.setFlags(Qt.NoItemFlags)
            self.roster.addItem(item)
        if hears:
            self.counts.setText(f"{len(self.spots)} hear me  {len(squares)} sq")
        else:
            new = sum(1 for sq in squares if sq not in self.map.worked)
            self.counts.setText(f"{len(self.spots)} stn  {len(squares)} sq  {new} new")
        self.new_countries = new_countries
        self._describe()

    def _find(self, key) -> object | None:
        return next((sp for sp in self.spots if (sp.call, band_for(sp.freq)) == key), None)

    def _row_tapped(self, item) -> None:
        key = item.data(Qt.UserRole)
        if not key:
            return
        self.choice = tuple(key)
        self.map.selected = self.keys.get(self.choice, "")
        self.map.centre_on_key(self.map.selected)
        self.map.update()
        self.ctx.callbook.request(self.choice[0])    # tapping a station looks it up (if a callbook is set up)
        self._describe()

    def _open_card(self) -> None:
        if self.choice:                              # the card is also where a nickname is given
            self.ctx.callbook.show(self.window(), self.choice[0])

    def _mark_picked(self, key: str) -> None:
        here = self.map.spots_at(key)
        self.map.selected = key if here else ""
        self.choice = (here[0].call, band_for(here[0].freq)) if here else None
        if here:
            for i in range(self.roster.count()):
                if self.roster.item(i).data(Qt.UserRole) == self.choice:
                    self.roster.setCurrentRow(i)
                    break
        else:
            self.roster.clearSelection()
            self.roster.setCurrentRow(-1)
        self.map.update()
        if self.choice:
            self.ctx.callbook.request(self.choice[0])
        self._describe()

    def _describe(self) -> None:
        sp = self._find(self.choice) if self.choice else None
        self.path_btn.setEnabled(bool(sp and sp.square))
        hears = self.hears()
        if sp is None:
            if hears:
                self.detail.setText(f"{self.pskr_state}\nStations that reported hearing you, from PSK Reporter.")
            else:
                self.detail.setText(f"{self.ctx.wsjtx.state}\nTap a station or a mark. Brightly outlined squares "
                                    "are not in your log.")
            return
        now = timesync.now()
        band = band_for(sp.freq) or "?"
        ent = self.ctx.worked.countries.lookup(sp.call)
        country = f"  {ent.counts_as}" if ent is not None else ""
        via = "  via PSK Reporter" if sp.source == "PSKR" else (f"  via {sp.source}" if sp.source else "")
        who = f"{self.ctx.nicknames.named(sp.call)}  {sp.grid or 'no locator'}{country}  {band} {sp.mode}  {sp.snr:+d} dB  " \
              f"{age_text(now - sp.when)} ago{via}"
        notes = []
        if not hears:
            new_square, new_country, watched = self.ctx.alerts.flags(sp)
            if watched:
                notes.append(f"WATCHED ({watched})")
            if new_country:
                notes.append("NEW COUNTRY")
            if sp.square:
                notes.append("NEW GRID" if new_square else "grid worked before")
        place = grid_to_latlon(sp.grid) if sp.square else ((ent.lat, ent.lon) if ent is not None else None)
        if self.map.home and place:
            km, bearing = prop.distance_bearing(*self.map.home, *place)
            notes.append(f"{'' if sp.square else 'about '}{km:,.0f} km at {bearing:03.0f}°")
        if ent is not None:
            notes.append(f"CQ zone {ent.cq}")
        uses = self.ctx.lotw_text(sp.call)             # from ARRL's list of LoTW users, once fetched
        if uses:
            notes.append(uses)
        others = [o.call for o in self.map.spots_at(self.keys.get(self.choice, "")) if o is not sp]
        if others:
            notes.append("also " + " ".join(others[:3]) + (f" +{len(others) - 3}" if len(others) > 3 else ""))
        book = self.ctx.callbook.summary(sp.call)      # from HamQTH, once the station has been tapped
        text = f"{who}\n{'  '.join(notes)}".rstrip()
        self.detail.setText(text + (f"\n{book} (tap for the full entry)" if book
                                    else "\nTap here for the station card and its nickname."))

    def _path(self) -> None:
        sp = self._find(self.choice) if self.choice else None
        if sp and sp.square:
            self.pathRequested.emit(sp.grid)

    def _awards(self) -> None:
        AwardsDialog(self.window(), self.ctx).exec()

    def _options(self) -> None:
        GridOptions(self.window(), self.ctx).exec()
        self.refresh()


def awards_text(worked) -> str:
    """The awards table as fixed-width text."""
    lines = [f"{'':<14}{'ALL':>5}" + "".join(f"{b[:-1]:>4}" for b in AWARD_BANDS)]
    for title, total, per_band in worked.table():
        lines.append(f"{title:<14}{total:>5}" + "".join(f"{n or '.':>4}" for n in per_band))
    return "\n".join(lines)


class AwardsDialog(QDialog):
    """What the logbook adds up to: squares, countries, zones and continents, by band."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        worked, confirmed = ctx.worked, ctx.confirmed
        table = label(awards_text(worked), "status")
        table.setTextInteractionFlags(Qt.TextSelectableByMouse)
        need = worked.missing_continents()
        zones = worked.missing_cq_zones()
        lines = [f"Worked: from {worked.contacts} logged contact{'' if worked.contacts == 1 else 's'}. Confirmed: "
                 f"the {confirmed.contacts} of them that LoTW has matched with the other station's log"
                 + ("" if ctx.logger.lotw_ready() else " (LOG > ACCOUNTS > LoTW sets that up)") + ".",
                 "Continents still to work: " + (" ".join(need) if need else "none, all six worked."),
                 "CQ zones still to work: " + (" ".join(str(z) for z in zones) if zones else "none, all 40 worked.")]
        note = label("\n".join(lines), "note")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        lay.addWidget(label("WORKED SO FAR", "title"))
        lay.addWidget(table)
        if confirmed.contacts or ctx.logger.lotw_ready():
            lay.addWidget(label("CONFIRMED BY LoTW", "title"))
            ctable = label(awards_text(confirmed), "status")
            ctable.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(ctable)
        lay.addWidget(note)
        lay.addWidget(button("CLOSE", on_click=self.accept))
        win = parent.window() if parent else None
        self.setMinimumWidth(min(640, win.width() - 60) if win else 640)


class GridOptions(QDialog):
    """Where the GRID page gets its stations, and what it should point out."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        s = ctx.settings

        def switch(text, key, after=None):
            b = button(text, checkable=True)
            b.setChecked(bool(s.get(key)))
            b.toggled.connect(lambda on: (s.set(key, bool(on)), after() if after else None))
            return b

        self.feed = button("WSJT-X FEED", checkable=True)
        self.feed.setChecked(bool(s.get("wsjtx_feed")))
        self.feed.toggled.connect(self._feed_toggled)
        self.wlog = switch("LOG WSJT-X CONTACTS", "wsjtx_log")
        self.a_grid = switch("ALERT: NEW GRID", "grid_alert_grid", ctx.apply_alerts)
        self.a_dxcc = switch("ALERT: NEW COUNTRY", "grid_alert_dxcc", ctx.apply_alerts)
        self.a_sound = switch("ALERT SOUND", "grid_alert_sound")
        self.pskr = switch("PSK REPORTER", "pskr_enabled")
        self.watch = QLineEdit(s.get("grid_watch") or "")
        self.watch.setMaxLength(120)
        self.watch.setPlaceholderText("e.g. 3Y0J JA FN42")
        self.watch.editingFinished.connect(self._watch_edited)
        self.state = label("", "note")
        self.state.setWordWrap(True)
        note = label("LOG WSJT-X CONTACTS: a contact you save in WSJT-X is offered for this log too, in the "
                     "usual check-and-save window. Alerts are shown as a message wherever you are in the "
                     "program, each at most once an hour; the watch list always alerts. PSK REPORTER asks "
                     "pskreporter.info which stations reported hearing you (view HEARS ME): your callsign "
                     "is sent to that site, at most once every five minutes, and nothing else.", "note")
        note.setWordWrap(True)
        rows = []
        for widgets in ((self.feed, self.wlog, self.pskr), (self.a_grid, self.a_dxcc, self.a_sound)):
            row = QHBoxLayout()
            row.setSpacing(6)
            for w in widgets:
                row.addWidget(w)
            rows.append(row)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("GRID OPTIONS", "title"))
        lay.addLayout(rows[0])
        lay.addWidget(self.state)
        lay.addLayout(rows[1])
        lay.addLayout(field("WATCH LIST: callsigns, prefixes, grid squares or fields", self.watch))
        lay.addWidget(note)
        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.sounds_btn = button("CHOOSE SOUNDS", on_click=self._sounds)       # your own sound for each alert
        foot.addWidget(self.sounds_btn)
        foot.addWidget(button("CLOSE", on_click=self.accept), 1)
        lay.addLayout(foot)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 60) if win else 700)
        ctx.wsjtx.stateChanged.connect(self._show_state)
        self._show_state()

    def _sounds(self) -> None:
        from .sound_ui import AlertSoundsDialog
        AlertSoundsDialog(self, self.ctx).exec()

    def _show_state(self, _text: str = "") -> None:
        try:
            self.state.setText(self.ctx.wsjtx.state)
        except RuntimeError:                         # the window has gone; the listener is still talking
            pass

    def _feed_toggled(self, on: bool) -> None:
        self.ctx.settings.set("wsjtx_feed", bool(on))
        self.ctx.apply_wsjtx()
        if on and not self.ctx.wsjtx.running:        # could not listen: say why, and show it as off
            self.ctx.error(self.ctx.wsjtx.state)
            self.feed.blockSignals(True)
            self.feed.setChecked(False)
            self.feed.blockSignals(False)
            self.ctx.settings.set("wsjtx_feed", False)
        self._show_state()

    def _watch_edited(self) -> None:
        tidy = self.ctx.alerts.set_watch(self.watch.text())
        self.watch.setText(tidy)
        self.ctx.settings.set("grid_watch", tidy)
