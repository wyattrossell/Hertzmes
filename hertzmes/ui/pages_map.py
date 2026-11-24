"""MAP page: everything heard that says where it is, on a street map in colour that needs no
internet (towns, counties, highways, rivers and lakes come with the program). APRS stations
and objects (heard by an FM radio on the PKT mode or by the SDR), ships (AIS) and aircraft
(ADS-B), each with the last few places it was seen, and this station."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import adsb, timesync, tracks
from .pages_scan import geo_bearing
from .streetmap import StreetMap
from .widgets import button, grid_of, label, touch_scroll

# their colours in a map palette
KIND_KEYS = {tracks.APRS: "aprs", tracks.SHIP: "ship", tracks.PLANE: "plane", tracks.BALLOON: "balloon"}


class TrackMap(StreetMap):
    """The street map, with what has been heard drawn over it."""

    def _overlay(self, p: QPainter) -> None:
        super()._overlay(p)                      # the scale, and this station
        c = self.pal
        area = QRectF(self.rect()).adjusted(-20, -20, 20, 20)
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        labels = len(self.tracks) <= 60 or self.zoom >= 7
        for t in self.tracks:
            colour = QColor(c[KIND_KEYS[t.kind]])
            if len(t.trail) > 1:                 # where it has been
                faint = QColor(colour)
                faint.setAlpha(170)
                p.setPen(QPen(faint, 2.0))
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(QPolygonF([self.xy(la, lo) for la, lo in t.trail]))
            mid = self.xy(t.lat, t.lon)
            if t.aim is not None:                # a balloon: where it will come down
                land = self.xy(t.aim[0], t.aim[1])
                p.setPen(QPen(colour, 1.6, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawLine(mid, land)
                p.setPen(QPen(QColor(c["halo"]), 5))
                for dx, dy in ((7, 7), (7, -7)):
                    p.drawLine(QPointF(land.x() - dx, land.y() - dy), QPointF(land.x() + dx, land.y() + dy))
                p.setPen(QPen(colour, 2.6))
                for dx, dy in ((7, 7), (7, -7)):
                    p.drawLine(QPointF(land.x() - dx, land.y() - dy), QPointF(land.x() + dx, land.y() + dy))
                self._text(p, land.x() + 10, land.y() + 4, "LANDS HERE?" if t.aim[2] else "LANDS HERE", font,
                           c[KIND_KEYS[t.kind]], c["halo"])
            if not area.contains(mid):
                continue
            ring = QPen(QColor(c["home"]), 3) if t.key == self.chosen else QPen(QColor(c["halo"]), 1.6)
            p.setPen(ring)
            p.setBrush(colour)
            if t.course is not None and t.kind != tracks.APRS:          # a pointer, nose along the course
                a = math.radians(t.course)
                r = 9.0
                tip = QPointF(mid.x() + r * math.sin(a), mid.y() - r * math.cos(a))
                left = QPointF(mid.x() + 0.6 * r * math.sin(a + 2.5), mid.y() - 0.6 * r * math.cos(a + 2.5))
                right = QPointF(mid.x() + 0.6 * r * math.sin(a - 2.5), mid.y() - 0.6 * r * math.cos(a - 2.5))
                p.drawPolygon(QPolygonF([tip, left, mid, right]))
            elif t.kind == tracks.SHIP:
                p.drawRect(QRectF(mid.x() - 5, mid.y() - 5, 10, 10))
            else:
                p.drawEllipse(mid, 5.5, 5.5)
            if labels or t.key == self.chosen:
                self._text(p, mid.x() + 9, mid.y() + 4, t.label, font, c[KIND_KEYS[t.kind]], c["halo"])


class MapPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.map = TrackMap(ctx.colors, ctx.settings.get("theme"), ctx.settings.get("map_style") or "day")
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
        self.dark_btn = button("DARK", checkable=True)      # the map in dark colours instead of daylight ones
        self.dark_btn.setChecked(ctx.settings.get("map_style") == "dark")
        self.dark_btn.toggled.connect(self._dark)
        zoom.addWidget(self.dark_btn)
        self.counts = label("", "status")
        self.counts.setWordWrap(True)
        self.counts.setMinimumWidth(40)
        zoom.addWidget(self.counts, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.map, 1)
        left.addLayout(zoom)

        s = ctx.settings
        shown = set(s.get("map_kinds") or [tracks.APRS, tracks.SHIP, tracks.PLANE, tracks.BALLOON])
        self.kind_btns = {}
        for kind, text in ((tracks.APRS, "APRS"), (tracks.SHIP, "SHIPS"), (tracks.PLANE, "PLANES"),
                           (tracks.BALLOON, "SONDES")):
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
        right.addLayout(grid_of(self.kind_btns.values(), 2, spacing=4))
        right.addWidget(self.list, 1)
        # the rotator turned to whatever is chosen on the map, and kept on it as it moves
        self.point_btn = button("POINT ANTENNA", checkable=True)
        self.point_btn.toggled.connect(self._point_toggled)
        self._pointed = (None, None)
        both = QHBoxLayout()
        both.setSpacing(4)
        both.addWidget(self.point_btn)
        both.addWidget(self.air_btn)
        right.addWidget(self.info)
        right.addLayout(both)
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
        self.map.home_label = (self.ctx.settings.get("callsign") or "").upper()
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

    def _dark(self, on: bool) -> None:
        self.ctx.settings.set("map_style", "dark" if on else "day")
        self.map.set_style("dark" if on else "day")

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
        self._point()
        n = {k: sum(1 for t in items if t.kind == k) for k in self.kind_btns}
        air = " Listening on 1090 MHz." if self.ctx.air.running else ""
        sondes = f"  {n[tracks.BALLOON]} sondes." if n[tracks.BALLOON] else ""
        self.counts.setText(f"{n[tracks.APRS]} APRS  {n[tracks.SHIP]} ships  {n[tracks.PLANE]} planes.{sondes}{air}")
        if keep:
            self._describe(keep)
        elif not items:
            self.info.setText("Nothing with a position heard yet. APRS comes from DIGI > PKT or the SDR on "
                              "144.390 MHz; ships from the SDR on 161.975 or 162.025 MHz; aircraft from "
                              "LISTEN 1090 with a HackRF; weather balloons from the SDR on 400 to 406 MHz.")

    # ---- choosing --------------------------------------------------------------------------------
    # ---- the rotator ----------------------------------------------------------------------------------
    def _point_toggled(self, on: bool) -> None:
        self._pointed = (None, None)
        if not on:
            return
        rotor = self.ctx.rotor
        why = ("Connect the rotator first (SETUP > ROTATOR)." if not rotor.connected else
               "Not while a satellite pass is being tracked." if rotor.pass_active else
               "Set your grid locator in SETUP > STATION first." if self._home_place() is None else
               "" if self.map.chosen else "Tap something on the map or in the list first.")
        if why:
            self.ctx.error(why)
            self.point_btn.setChecked(False)
        else:
            self._point()

    def _point(self) -> None:
        """POINT ANTENNA is on: turn to the thing chosen, and again whenever it has moved 2 degrees."""
        if not self.point_btn.isChecked():
            return
        rotor, home = self.ctx.rotor, self._home_place()
        t = next((t for t in self.map.tracks if t.key == self.map.chosen), None)
        if t is None or home is None or not rotor.connected or rotor.pass_active:
            return
        az, el = tracks.look_at(home[0], home[1], t)
        last_az, last_el = self._pointed
        if last_az is None or abs((az - last_az + 180) % 360 - 180) >= 2 or abs(el - last_el) >= 2:
            self._pointed = (az, el)
            rotor.goto(round(az) % 360, round(el))

    def _picked(self, key: str) -> None:
        self.map.chosen = key
        self._pointed = (None, None)
        self._point()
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
                self.map.view(t.lat, t.lon)
            self._pointed = (None, None)
            self._point()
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
        self.map.view(home[0], home[1], max(self.map.zoom, 10))

    def _fit(self) -> None:
        """Zoom out until everything on the map, and this station, is in view."""
        pts = [(t.lat, t.lon) for t in self.map.tracks]
        home = self._home_place()
        if home:
            pts.append(home)
        self.map.fit(pts)
