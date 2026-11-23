"""MAP page: everything heard that says where it is, on one map, with no internet. APRS
stations and objects (heard by an FM radio on the PKT mode or by the SDR), ships (AIS) and
aircraft (ADS-B), each with the last few places it was seen, and this station."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import adsb, timesync, tracks
from .pages_grid import GridMap
from .pages_scan import geo_bearing
from .widgets import button, grid_of, label, touch_scroll

KIND_COLORS = {tracks.APRS: "#3fae4a", tracks.SHIP: "#3498db", tracks.PLANE: "#ffb000"}


class TrackMap(GridMap):
    """The grid map, with tracks drawn over it instead of grid squares."""

    def __init__(self, colors: dict, theme: str = ""):
        super().__init__(colors, theme)
        self.zooms = (1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0)       # close enough to see one town
        self.tracks: list[tracks.Track] = []
        self.chosen = ""                          # key of the track tapped
        self.on_pick = None                       # fn(key) when a track is tapped

    def _colour(self, kind: str) -> QColor:
        if self.theme == "night":
            return QColor(self.colors["text"])
        return QColor(KIND_COLORS[kind])

    def paintEvent(self, e):
        super().paintEvent(e)                    # land, night, the grid, this station
        c = self.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(-20, -20, 20, 20)
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)
        labels = len(self.tracks) <= 60 or self.zoom >= 4
        for t in self.tracks:
            colour = self._colour(t.kind)
            if len(t.trail) > 1:                 # where it has been
                faint = QColor(colour)
                faint.setAlpha(120)
                p.setPen(QPen(faint, 1.5))
                p.drawPolyline(QPolygonF([self.xy(la, lo) for la, lo in t.trail]))
            mid = self.xy(t.lat, t.lon)
            if not area.contains(mid):
                continue
            ring = QPen(QColor(c["accent"]), 3) if t.key == self.chosen else QPen(QColor(c["bg"]), 1.2)
            p.setPen(ring)
            p.setBrush(colour)
            if t.course is not None and t.kind != tracks.APRS:          # a pointer, nose along the course
                a = math.radians(t.course)
                r = 8.0
                tip = QPointF(mid.x() + r * math.sin(a), mid.y() - r * math.cos(a))
                left = QPointF(mid.x() + 0.6 * r * math.sin(a + 2.5), mid.y() - 0.6 * r * math.cos(a + 2.5))
                right = QPointF(mid.x() + 0.6 * r * math.sin(a - 2.5), mid.y() - 0.6 * r * math.cos(a - 2.5))
                p.drawPolygon(QPolygonF([tip, left, mid, right]))
            elif t.kind == tracks.SHIP:
                p.drawRect(QRectF(mid.x() - 4.5, mid.y() - 4.5, 9, 9))
            else:
                p.drawEllipse(mid, 5.0, 5.0)
            if labels or t.key == self.chosen:
                p.setPen(QColor(c["text"]))
                p.drawText(QRectF(mid.x() + 8, mid.y() - 8, 160, 16), Qt.AlignLeft | Qt.AlignVCenter, t.label)
        p.end()

    def mouseReleaseEvent(self, e):
        if self._press is not None and not self._dragged:
            best, key = 26.0, ""
            for t in self.tracks:
                q = self.xy(t.lat, t.lon)
                d = abs(q.x() - e.position().x()) + abs(q.y() - e.position().y())
                if d < best:
                    best, key = d, t.key
            if self.on_pick is not None:
                self.on_pick(key)
        self._press = None


class MapPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.map = TrackMap(ctx.colors, ctx.settings.get("theme"))
        self.map.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.map.on_pick = self._picked
        zoom = QHBoxLayout()
        zoom.setSpacing(6)
        for text, step in (("-", -1), ("+", 1)):
            b = button(text, on_click=lambda _=False, s=step: self.map.step_zoom(s))
            b.setFixedWidth(48)
            zoom.addWidget(b)
        zoom.addWidget(button("HOME", on_click=self._home))
        zoom.addWidget(button("ALL", on_click=self._fit))
        self.counts = label("", "status")
        zoom.addWidget(self.counts, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.map, 1)
        left.addLayout(zoom)

        s = ctx.settings
        shown = set(s.get("map_kinds") or [tracks.APRS, tracks.SHIP, tracks.PLANE])
        self.kind_btns = {}
        for kind, text in ((tracks.APRS, "APRS"), (tracks.SHIP, "SHIPS"), (tracks.PLANE, "PLANES")):
            b = button(text, checkable=True)
            b.setChecked(kind in shown)
            b.toggled.connect(self._kinds)
            self.kind_btns[kind] = b
        self.air_btn = button("LISTEN 1090", checkable=True)       # a HackRF on 1090 MHz while this page is open
        self.air_btn.setChecked(bool(s.get("map_air")))
        self.air_btn.toggled.connect(self._air_toggled)
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row)
        self.info = label("", "status")
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignTop)
        self.info.setMinimumHeight(80)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addLayout(grid_of(self.kind_btns.values(), 3, spacing=4))
        right.addWidget(self.list, 1)
        right.addWidget(self.info)
        right.addWidget(self.air_btn)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(250)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)

        self._rows: list[str] = []
        self._fitted = False
        ctx.tracksChanged.connect(self._changed)
        ctx.settingsChanged.connect(self._setting)
        self.timer = QTimer(self)                # ages, and what has been forgotten
        self.timer.timeout.connect(self.refresh)
        self._pending = False

    # ---- showing --------------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.map.home = self._home_place()
        self.timer.start(5000)
        if self.air_btn.isChecked():
            self._air_toggled(True)
        self.refresh()
        if not self._fitted:
            self._fitted = True
            self._fit()

    def hideEvent(self, e):
        self.timer.stop()
        if self.air_btn.isChecked():
            self.ctx.air.stop()                  # the HackRF is free for the other pages again
        super().hideEvent(e)

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.map.set_colors(self.ctx.colors, self.ctx.settings.get("theme"))
        elif key == "grid":
            self.map.home = self._home_place()
            self.map.update()

    def _home_place(self):
        obs = self.ctx.observer()
        return (obs.lat, obs.lon) if obs else None

    def _changed(self) -> None:
        if self.isVisible() and not self._pending:        # many reports can arrive at once: draw once
            self._pending = True
            QTimer.singleShot(300, self.refresh)

    def _kinds(self) -> None:
        self.ctx.settings.set("map_kinds", [k for k, b in self.kind_btns.items() if b.isChecked()])
        self.refresh()

    def _air_toggled(self, on: bool) -> None:
        self.ctx.settings.set("map_air", bool(on))
        if not self.isVisible():
            return
        if on:
            if not self.ctx.start_aircraft():
                self.air_btn.setChecked(False)
        else:
            self.ctx.air.stop()
        self.refresh()

    def refresh(self) -> None:
        self._pending = False
        now = timesync.now()
        kinds = {k for k, b in self.kind_btns.items() if b.isChecked()}
        items = self.ctx.tracks.current(now, kinds)
        self.map.tracks = items
        self.map.update()
        home = self._home_place()

        def away(t):
            return adsb.distance_km(home[0], home[1], t.lat, t.lon) if home else 0.0

        ordered = sorted(items, key=away)
        keep = self.map.chosen
        self._rows = [t.key for t in ordered]
        self.list.blockSignals(True)
        self.list.clear()
        for t in ordered:
            ago = (now - t.seen) / 60
            when = "now" if ago < 1 else f"{ago:.0f}m"
            far = f"{away(t):4.0f}km" if home else ""
            self.list.addItem(f"{t.label[:10]:<10} {far} {when:>4}")
        if keep in self._rows:
            self.list.setCurrentRow(self._rows.index(keep))
        self.list.blockSignals(False)
        n = {k: sum(1 for t in items if t.kind == k) for k in self.kind_btns}
        air = " Listening on 1090 MHz." if self.ctx.air.running else ""
        self.counts.setText(f"{n[tracks.APRS]} APRS  {n[tracks.SHIP]} ships  {n[tracks.PLANE]} planes.{air}")
        if keep:
            self._describe(keep)
        elif not items:
            self.info.setText("Nothing with a position heard yet. APRS comes from DIGI > PKT or the SDR on "
                              "144.390 MHz; ships from the SDR on 161.975 or 162.025 MHz; aircraft from "
                              "LISTEN 1090 with a HackRF.")

    # ---- choosing --------------------------------------------------------------------------------
    def _picked(self, key: str) -> None:
        self.map.chosen = key
        self.map.update()
        if key in self._rows:
            self.list.blockSignals(True)
            self.list.setCurrentRow(self._rows.index(key))
            self.list.blockSignals(False)
        self._describe(key)

    def _row(self, row: int) -> None:
        if 0 <= row < len(self._rows):
            key = self._rows[row]
            self.map.chosen = key
            t = next((t for t in self.map.tracks if t.key == key), None)
            if t is not None:
                self.map.centre = (t.lat, t.lon)
                self.map._clamp()
            self.map.update()
            self._describe(key)

    def _describe(self, key: str) -> None:
        t = next((t for t in self.map.tracks if t.key == key), None)
        if t is None:
            self.info.setText("")
            return
        home = self._home_place()
        where = f"{abs(t.lat):.4f}{'N' if t.lat >= 0 else 'S'} {abs(t.lon):.4f}{'E' if t.lon >= 0 else 'W'}"
        if home:
            km = adsb.distance_km(home[0], home[1], t.lat, t.lon)
            where += f", {km:.0f} km away, bearing {geo_bearing(home[0], home[1], t.lat, t.lon):03.0f}°"
        ago = timesync.now() - t.seen
        when = "just now" if ago < 60 else f"{ago / 60:.0f} minutes ago"
        self.info.setText(f"{t.detail or t.label}\n{where}. Heard {when}.")

    # ---- moving the map --------------------------------------------------------------------------
    def _home(self) -> None:
        home = self._home_place()
        if home is None:
            self.ctx.error("Set your grid locator in SETUP > STATION first.")
            return
        self.map.set_zoom(max(self.map.zoom, 8.0), home)

    def _fit(self) -> None:
        """Zoom out until everything on the map, and this station, is in view."""
        pts = [(t.lat, t.lon) for t in self.map.tracks]
        home = self._home_place()
        if home:
            pts.append(home)
        if not pts:
            self.map.show_world()
            return
        lats, lons = [p[0] for p in pts], [p[1] for p in pts]
        mid = ((max(lats) + min(lats)) / 2, (max(lons) + min(lons)) / 2)
        span_lat, span_lon = max(0.2, max(lats) - min(lats)), max(0.4, max(lons) - min(lons))
        w, h = max(1, self.map.width()), max(1, self.map.height())
        base = min(w / 360.0, h / 180.0)
        want = 0.8 * min(w / span_lon, h / span_lat) / base
        steps = self.map.zooms
        zoom = max(z for z in steps if z <= want) if want >= steps[0] else steps[0]
        self.map.set_zoom(zoom, mid)
