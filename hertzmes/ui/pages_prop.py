"""PROP page: solar indices, day/night map, and a band-by-hour forecast for one path."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from .. import prop, spaceweather, timesync
from ..geo import band_for, grid_to_latlon, latlon_to_grid
from .widgets import FormDialog, TouchCombo, button, field, label

POWERS = (5, 10, 25, 50, 100, 500, 1500)
GRADE_TEXT = {"good": "GOOD", "fair": "FAIR", "weak": "WEAK (digital modes)", "closed": "CLOSED"}
_LAND: list | None = None


def land() -> list:
    global _LAND
    if _LAND is None:
        try:
            _LAND = json.loads((Path(__file__).parent.parent / "land110.json").read_text("utf-8"))["rings"]
        except (OSError, ValueError, KeyError):
            _LAND = []
    return _LAND


def grade_colors(c: dict) -> dict:
    return {"good": QColor(c["ok"]), "fair": QColor(c["accent"]), "weak": QColor(c["dim"]),
            "closed": QColor(c["panel2"])}


def mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t))


class MapView(QWidget):
    """World map with the night side shaded. Tap to choose the far end of the path."""

    picked = Signal(float, float)          # lat, lon

    def __init__(self, colors: dict):
        super().__init__()
        self.colors = colors
        self.home: tuple[float, float] | None = None
        self.target: tuple[float, float] | None = None
        self.long_path = False
        self.spots: list[tuple[float, float]] = []
        self.when = 0.0
        self._land_path: QPainterPath | None = None
        self._land_size = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(240, 120)

    def set_colors(self, colors: dict) -> None:
        self.colors = colors
        self.update()

    def _frame(self) -> QRectF:
        w, h = self.width(), self.height()
        mw = min(w, h * 2.0)
        return QRectF((w - mw) / 2, (h - mw / 2) / 2, mw, mw / 2)

    def _xy(self, lat: float, lon: float) -> QPointF:
        r = self._frame()
        return QPointF(r.left() + (lon + 180.0) / 360.0 * r.width(), r.top() + (90.0 - lat) / 180.0 * r.height())

    def mousePressEvent(self, e):
        r = self._frame()
        p = e.position()
        if r.contains(p):
            lon = (p.x() - r.left()) / r.width() * 360.0 - 180.0
            lat = 90.0 - (p.y() - r.top()) / r.height() * 180.0
            self.picked.emit(max(-89.5, min(89.5, lat)), lon)

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(c["bg"]))
        r = self._frame()
        p.fillRect(r, QColor(c["panel"]))
        p.setClipRect(r)
        p.setRenderHint(QPainter.Antialiasing)
        if self._land_path is None or self._land_size != (r.width(), r.height(), r.left(), r.top()):
            path = QPainterPath()
            for ring in land():
                poly = QPolygonF([self._xy(ring[i + 1], ring[i]) for i in range(0, len(ring), 2)])
                path.addPolygon(poly)
                path.closeSubpath()
            self._land_path, self._land_size = path, (r.width(), r.height(), r.left(), r.top())
        p.setPen(QPen(QColor(c["dim"]), 1))
        p.setBrush(QColor(c["panel2"]))
        p.drawPath(self._land_path)
        # graticule
        p.setPen(QPen(QColor(c["line"]), 1, Qt.DotLine))
        for lon in range(-120, 180, 60):
            p.drawLine(self._xy(90, lon), self._xy(-90, lon))
        for lat in (-60, -30, 0, 30, 60):
            p.drawLine(self._xy(lat, -180), self._xy(lat, 180))
        # night
        if self.when:
            line, night_north = prop.terminator(self.when)
            edge = 90.0 if night_north else -90.0
            poly = QPolygonF([self._xy(edge, -180.0)] + [self._xy(lat, lon) for lon, lat in line]
                             + [self._xy(edge, 180.0)])
            shade = QColor(0, 0, 0, 120) if QColor(c["bg"]).lightness() < 128 else QColor(0, 0, 40, 70)
            p.setPen(Qt.NoPen)
            p.setBrush(shade)
            p.drawPolygon(poly)
            p.setPen(QPen(QColor(c["accent"]), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF([self._xy(lat, lon) for lon, lat in line]))
            slat, slon = prop.subsolar(self.when)
            p.setBrush(QColor(c["accent"]))
            p.drawEllipse(self._xy(slat, slon), 5, 5)
        # stations heard
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["ok"]))
        for lat, lon in self.spots:
            p.drawEllipse(self._xy(lat, lon), 2.5, 2.5)
        # the path
        if self.home and self.target:
            pts = prop.great_circle(*self.home, *self.target, 144 if self.long_path else 72, self.long_path)
            p.setPen(QPen(QColor(c["text"]), 1.6))
            seg = [self._xy(*pts[0])]
            for (la0, lo0), (la1, lo1) in zip(pts, pts[1:]):
                if abs(lo1 - lo0) > 180:               # crosses the date line: break the line there
                    p.drawPolyline(QPolygonF(seg))
                    seg = []
                seg.append(self._xy(la1, lo1))
            p.drawPolyline(QPolygonF(seg))
        for place, color, size in ((self.target, c["tx"], 5), (self.home, c["text"], 5)):
            if place:
                p.setPen(QPen(QColor(c["bg"]), 1.5))
                p.setBrush(QColor(color))
                p.drawEllipse(self._xy(*place), size, size)
        p.setClipping(False)
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r.adjusted(0, 0, -1, -1))


class BandGrid(QWidget):
    """One row per band, one column per UTC hour."""

    def __init__(self, colors: dict):
        super().__init__()
        self.colors = colors
        self.hours: list = []                 # 24 prop.Hour, or empty
        self.now_hour = 0
        self.setFixedHeight(16 + 15 * len(prop.HF_BANDS) + 2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_colors(self, colors: dict) -> None:
        self.colors = colors
        self.update()

    def cell_grade(self, band: int, hour: int) -> str:
        return prop.grade(self.hours[hour].modes.get(prop.HF_BANDS[band][1])) if self.hours else "closed"

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        left, top = 40, 16
        cw = (self.width() - left - 1) / 24.0
        ch = (self.height() - top - 2) / len(prop.HF_BANDS)
        shades = grade_colors(c)
        p.setPen(QColor(c["dim"]))
        for h in range(0, 24, 3):
            p.drawText(QRectF(left + h * cw, 0, cw * 3, top), Qt.AlignLeft | Qt.AlignVCenter, f"{h:02d}Z")
        for b, (name, freq) in enumerate(prop.HF_BANDS):
            y = top + b * ch
            p.setPen(QColor(c["text"]))
            p.drawText(QRectF(0, y, left - 4, ch), Qt.AlignRight | Qt.AlignVCenter, name)
            for h in range(24):
                cell = QRectF(left + h * cw + 0.5, y + 0.5, cw - 1, ch - 1)
                if not self.hours:
                    p.fillRect(cell, QColor(c["panel"]))
                    continue
                p.fillRect(cell, shades[self.cell_grade(b, h)])
        if self.hours:
            p.setPen(QPen(QColor(c["text"]), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(left + self.now_hour * cw, top - 1, cw, ch * len(prop.HF_BANDS) + 1))
        else:
            p.setPen(QColor(c["dim"]))
            p.drawText(QRectF(left, top, self.width() - left, self.height() - top), Qt.AlignCenter,
                       "Set your grid in SETUP > STATION and choose a target to see the forecast.")


class Legend(QWidget):
    def __init__(self, colors: dict):
        super().__init__()
        self.colors = colors
        self.setFixedHeight(16)

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        x = 40.0
        for key, color in grade_colors(c).items():
            p.fillRect(QRectF(x, 3, 12, 10), color)
            p.setPen(QColor(c["dim"]))
            text = GRADE_TEXT[key]
            p.drawText(QRectF(x + 16, 0, 200, 16), Qt.AlignLeft | Qt.AlignVCenter, text)
            x += 16 + p.fontMetrics().horizontalAdvance(text) + 14
        p.setPen(QColor(c["dim"]))
        p.drawText(QRectF(x, 0, self.width() - x, 16), Qt.AlignRight | Qt.AlignVCenter,
                   "MINIMUF 3.5 estimate, median day")


class PropPage(QWidget):
    _fetched = Signal(object, str)         # Indices or None, error text

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.hours: list = []
        self.path: prop.Path | None = None
        self._busy = False
        self._auto_tried = 0.0

        self.indices = label("", "value")
        self.indices_note = label("", "note")
        self.indices_note.setWordWrap(True)  # its longest text is wider than a small screen
        icol = QVBoxLayout()
        icol.setSpacing(0)
        icol.addWidget(self.indices)
        icol.addWidget(self.indices_note)
        self.update_btn = button("UPDATE", on_click=lambda: self.fetch(quiet=False))
        self.power = TouchCombo()
        for w in POWERS:
            self.power.addItem(f"{w} W", w)
        self.power.select_data(int(ctx.settings.get("prop_power")))
        self.power.setFixedWidth(100)
        self.power.activated.connect(lambda _: (ctx.settings.set("prop_power", self.power.currentData()),
                                                self.recompute()))
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addLayout(icol, 1)
        top.addWidget(self.update_btn)
        top.addWidget(button("SET BY HAND", on_click=self.set_by_hand))
        top.addWidget(self.power)

        self.map = MapView(ctx.colors)
        self.map.picked.connect(self._map_picked)
        self.target = QLineEdit(ctx.settings.get("prop_target"))
        self.target.setMaxLength(8)
        self.target.setPlaceholderText("grid, e.g. JO62")
        self.target.editingFinished.connect(self._target_edited)
        self.path_info = label("", "status")
        self.path_info.setWordWrap(True)
        self.now_info = label("", "status")
        self.now_info.setWordWrap(True)
        self.heard_info = label("", "note")
        self.heard_info.setWordWrap(True)
        side = QVBoxLayout()
        side.setSpacing(6)
        side.setContentsMargins(0, 0, 0, 0)
        self.long_btn = button("LONG", checkable=True)
        self.long_btn.setChecked(bool(ctx.settings.get("prop_long")))
        self.long_btn.setFixedWidth(76)
        self.long_btn.toggled.connect(lambda on: (ctx.settings.set("prop_long", bool(on)), self.recompute()))
        trow = QHBoxLayout()
        trow.setSpacing(6)
        trow.addLayout(field("TARGET (or tap map)", self.target), 1)
        trow.addWidget(self.long_btn, 0, Qt.AlignBottom)
        side.addLayout(trow)
        side.addWidget(self.path_info)
        side.addWidget(self.now_info)
        side.addWidget(self.heard_info)
        side.addStretch(1)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(236)
        mid = QHBoxLayout()
        mid.setSpacing(10)
        mid.addWidget(self.map, 1)
        mid.addWidget(sw)

        self.grid = BandGrid(ctx.colors)
        self.legend = Legend(ctx.colors)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(top)
        lay.addLayout(mid, 1)
        lay.addWidget(self.grid)
        lay.addWidget(self.legend)

        self._fetched.connect(self._on_fetched)
        ctx.settingsChanged.connect(self._setting)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._show_indices()
        self.recompute()

    # ---- lifecycle --------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(30000)
        self._tick()
        s = self.ctx.settings
        age = timesync.now() - float(s.get("prop_updated") or 0)
        # refresh quietly when the numbers are stale; never more than once every ten minutes
        if s.get("prop_auto") and age > 3 * 3600 and time.monotonic() - self._auto_tried > 600:
            self.fetch(quiet=True)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _setting(self, key: str) -> None:
        if key == "theme":
            for w in (self.map, self.grid):
                w.set_colors(self.ctx.colors)
            self.legend.colors = self.ctx.colors
            self.legend.update()
        elif key == "grid":
            self.recompute()

    def _tick(self) -> None:
        now = timesync.now()
        self.map.when = now
        self.ctx.heard.prune(now)
        spots = self.ctx.heard.recent(now)
        places = []
        for s in spots:
            try:
                places.append(grid_to_latlon(s.grid[:6] if len(s.grid) >= 6 else s.grid[:4]))
            except ValueError:
                pass
        self.map.spots = places
        self.map.update()
        hour = time.gmtime(now).tm_hour
        if self.hours and (hour != self.grid.now_hour or time.gmtime(now).tm_mday != self._day):
            self.recompute()
        else:
            self._describe_now()
        self._describe_heard(spots)

    # ---- solar numbers ----------------------------------------------------------------------
    def flux(self) -> float:
        return float(self.ctx.settings.get("prop_sfi") or 0) or 100.0

    def _show_indices(self) -> None:
        s = self.ctx.settings
        sfi, a, k = s.get("prop_sfi"), s.get("prop_a"), s.get("prop_k")
        if not sfi:
            self.indices.setText("SFI ?   A ?   K ?")
            self.indices_note.setText("No solar numbers yet: the forecast assumes a solar flux of 100. "
                                      "UPDATE needs internet; SET BY HAND takes the numbers WWV reads out.")
            return
        parts = [f"SFI {sfi:g}", f"SSN {prop.spots(float(sfi)):.0f}"]
        if a is not None:
            parts.append(f"A {a:g}")
        if k is not None:
            parts.append(f"K {k:g}")
        self.indices.setText("   ".join(parts))
        age = max(0.0, timesync.now() - float(s.get("prop_updated") or 0))
        old = f"{age / 3600:.0f} h ago" if age < 48 * 3600 else f"{age / 86400:.0f} days ago"
        if age < 5400:
            old = f"{age / 60:.0f} min ago"
        src = "NOAA" if s.get("prop_source") == "noaa" else "entered by hand"
        note = f"{src}, {old}"
        if k is not None:
            note += f".  Geomagnetic field: {spaceweather.k_text(float(k))}"
        if age > 3 * 86400:
            note += ".  These numbers are old."
        self.indices_note.setText(note)

    def _store(self, sfi: float, a, k, source: str) -> None:
        s = self.ctx.settings
        s.set("prop_sfi", sfi)
        s.set("prop_a", a)
        s.set("prop_k", k)
        s.set("prop_source", source)
        s.set("prop_updated", timesync.now())
        self._show_indices()
        self.recompute()

    def fetch(self, quiet: bool = False, url: str | None = None) -> None:
        if self._busy:
            return
        self._busy, self._quiet = True, quiet
        self._auto_tried = time.monotonic()
        self.update_btn.setEnabled(False)

        def work():
            try:
                self._fetched.emit(spaceweather.fetch(url or spaceweather.URL), "")
            except Exception as e:                # no network, bad reply: report, keep old numbers
                self._fetched.emit(None, str(e) or e.__class__.__name__)

        threading.Thread(target=work, name="spaceweather", daemon=True).start()

    def _on_fetched(self, ind, err: str) -> None:
        self._busy = False
        self.update_btn.setEnabled(True)
        if ind is None:
            if not self._quiet:
                self.ctx.error(f"Could not get the solar numbers from NOAA: {err}")
            return
        self._store(ind.sfi, ind.a, ind.k, "noaa")
        if not self._quiet:
            self.ctx.info(f"Solar flux {ind.sfi:g}, K index {ind.k if ind.k is not None else '?'}.")

    def set_by_hand(self) -> None:
        s = self.ctx.settings
        v = FormDialog.ask(self.window(), "SOLAR NUMBERS", [
            ("sfi", "SOLAR FLUX (65-300)", f"{s.get('prop_sfi') or '':g}" if s.get("prop_sfi") else "", False),
            ("a", "A INDEX (optional)", "", False),
            ("k", "K INDEX (optional)", "", False)], "SAVE",
            "WWV (2.5, 5, 10, 15, 20 MHz) reads these at 18 minutes past each hour, WWVH at 45.")
        if v is None:
            return
        try:
            sfi = float(v["sfi"])
            a = float(v["a"]) if v["a"].strip() else None
            k = float(v["k"]) if v["k"].strip() else None
            if not 60 <= sfi <= 400 or (a is not None and not 0 <= a <= 400) or (k is not None and not 0 <= k <= 9):
                raise ValueError
        except ValueError:
            self.ctx.error("Not saved: solar flux is a number from 60 to 400, A from 0 to 400, K from 0 to 9.")
            return
        self._store(sfi, a, k, "manual")

    # ---- the path -------------------------------------------------------------------------------
    def _map_picked(self, lat: float, lon: float) -> None:
        self.target.setText(latlon_to_grid(lat, lon)[:4])
        self._target_edited()

    def set_target(self, grid: str) -> None:
        """Forecast the path to this locator (used by the GRID page)."""
        self.target.setText(grid)
        self._target_edited()

    def _target_edited(self) -> None:
        g = self.target.text().strip()
        if g:
            try:
                grid_to_latlon(g)
            except ValueError as e:
                self.path_info.setText(f"Target not used: {e}")
                return
            g = g[:2].upper() + g[2:4] + g[4:6].lower() + g[6:]
            self.target.setText(g)
        self.ctx.settings.set("prop_target", g)
        self.recompute()

    def recompute(self) -> None:
        s = self.ctx.settings
        now = timesync.now()
        t = time.gmtime(now)
        self._day = t.tm_mday
        self.grid.now_hour = t.tm_hour
        self.hours, self.path = [], None
        home = target = None
        try:
            home = grid_to_latlon(s.get("grid"))
        except ValueError:
            pass
        try:
            target = grid_to_latlon(s.get("prop_target"))
        except ValueError:
            pass
        self.map.home, self.map.target, self.map.when = home, target, now
        long_path = self.map.long_path = self.long_btn.isChecked()
        if home is None:
            self.path_info.setText("Set your grid locator in SETUP > STATION.")
        elif target is None:
            self.path_info.setText("Enter the other station's grid, or tap the map.")
        else:
            km, bearing = prop.distance_bearing(*home, *target)
            if long_path:
                km = 2 * 3.141592653589793 * prop.R_EARTH - km
                text = (f"LONG PATH {km:,.0f} km ({km * 0.621371:,.0f} mi)\n"
                        f"Beam {(bearing + 180) % 360:03.0f}°   short path {bearing:03.0f}°")
            else:
                text = (f"{km:,.0f} km ({km * 0.621371:,.0f} mi)\n"
                        f"Beam {bearing:03.0f}°   long path {(bearing + 180) % 360:03.0f}°")
            for name, place in (("Here", home), ("There", target)):
                rise, sset = prop.sun_times(*place, now)
                fmt = lambda h: "--:--" if h is None else f"{int(h):02d}:{int(h % 1 * 60):02d}"
                text += f"\n{name}: sun up {fmt(rise)}Z, down {fmt(sset)}Z"
            try:
                self.path = prop.Path(*home, *target, long_path=long_path)
                self.hours = self.path.day(self.flux(), t.tm_mon, t.tm_mday, float(self.power.currentData()),
                                           [f for _, f in prop.HF_BANDS])
            except ValueError as e:
                text += f"\nNo forecast: {e}."
            self.path_info.setText(text)
        self.grid.hours = self.hours
        self.grid.update()
        self.map.update()
        self._describe_now()

    def _describe_now(self) -> None:
        if not self.hours:
            self.now_info.setText("")
            return
        h = self.hours[self.grid.now_hour]
        by_grade = {"good": [], "fair": [], "weak": []}
        for name, freq in prop.HF_BANDS:
            g = prop.grade(h.modes.get(freq))
            if g in by_grade:
                by_grade[g].append(name)
        lines = [f"Now ({h.hour:02d}Z): MUF {h.muf:.1f} MHz"]
        if by_grade["good"]:
            lines.append("Good: " + " ".join(by_grade["good"]))
        if by_grade["fair"]:
            lines.append("Fair: " + " ".join(by_grade["fair"]))
        if by_grade["weak"]:
            lines.append("Weak: " + " ".join(by_grade["weak"]))
        if len(lines) == 1:
            lines.append("No band is predicted open.")
        self.now_info.setText("\n".join(lines))

    def _describe_heard(self, spots) -> None:
        if not spots:
            self.heard_info.setText("Stations you decode in FT8, FT4 and JS8 appear on the map as dots.")
            return
        home = self.map.home
        bands: dict[str, int] = {}
        far = None
        for s in spots:
            b = band_for(s.freq) or "?"
            bands[b] = bands.get(b, 0) + 1
            if home:
                try:
                    km, _ = prop.distance_bearing(*home, *grid_to_latlon(s.grid[:4]))
                except ValueError:
                    continue
                if far is None or km > far[0]:
                    far = (km, s.call)
        text = "Heard in the last hour: " + ", ".join(f"{n} on {b}" for b, n in sorted(bands.items(), key=lambda x: -x[1]))
        if far:
            text += f". Farthest {far[1]}, {far[0]:,.0f} km."
        self.heard_info.setText(text)
