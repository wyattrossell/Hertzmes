"""A street map in colour, drawn from the program's own data (hertzmes/basemap.py): no
internet. Drag to move, the buttons (or a mouse wheel) to zoom. The MAP page draws what
has been heard on top of it."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import basemap

# three ways of colouring it: by day (like a printed street map), dark, and red-only for
# the night theme
PALETTES = {
    "day": dict(sea="#a9d3ee", land="#f3f0e8", urban="#e4dfd3", waterline="#7fb2d6", river="#9ccbe8",
                country="#6f5f85", state="#8a8296", county="#bdb3c9",
                fw="#f6a94a", fw_edge="#c2741a", us="#fbe38e", us_edge="#c9aa4b", st="#ffffff", st_edge="#b0aba0",
                text="#262626", halo="#ffffff", town="#ffffff", town_edge="#444444", area="#7d6f96",
                big_area="#6a6478", shield_i="#2b5fb3", shield_text="#ffffff", shield_box="#ffffff",
                shield_edge="#333333", home="#d0021b", bar="#333333",
                aprs="#1e8f2d", ship="#1757a6", plane="#c44d00", balloon="#8e24aa"),
    "dark": dict(sea="#0d1822", land="#1d2225", urban="#272c30", waterline="#1f3a50", river="#17304a",
                 country="#9a94a8", state="#6e6a7a", county="#3f3d49",
                 fw="#b56e1d", fw_edge="#3b2a12", us="#8f7d38", us_edge="#2e2a16", st="#5d6266", st_edge="#24282b",
                 text="#e8e8e8", halo="#111416", town="#1d2225", town_edge="#c8c8c8", area="#8d86a0",
                 big_area="#9d98ad", shield_i="#2b5fb3", shield_text="#ffffff", shield_box="#d8d8d8",
                 shield_edge="#111111", home="#ff5a4e", bar="#d0d0d0",
                 aprs="#4fd15c", ship="#59a8f0", plane="#ffb000", balloon="#dd8cff"),
    "night": dict(sea="#000000", land="#150000", urban="#210000", waterline="#3a0704", river="#2a0503",
                  country="#8a1a12", state="#5c100b", county="#360a07",
                  fw="#a81a10", fw_edge="#000000", us="#7c140d", us_edge="#000000", st="#551009", st_edge="#000000",
                  text="#ff4a3d", halo="#000000", town="#150000", town_edge="#ff4a3d", area="#8a1a12",
                  big_area="#a01f15", shield_i="#3a0704", shield_text="#ff4a3d", shield_box="#210000",
                  shield_edge="#ff4a3d", home="#ff4a3d", bar="#ff4a3d",
                  aprs="#ff4a3d", ship="#ff4a3d", plane="#ff4a3d", balloon="#ff4a3d"),
}
# road widths in pixels at each zoom: (freeway, US highway, state highway)
ROAD_WIDTHS = {5: (1.2, 0, 0), 6: (1.5, 0, 0), 7: (2.0, 0, 0), 8: (2.6, 0, 0), 9: (3.0, 1.8, 0), 10: (3.6, 2.4, 0),
               11: (4.2, 3.0, 1.8), 12: (5.2, 3.8, 2.6), 13: (6.4, 4.8, 3.4)}
MAX_CACHED_POINTS = 1_500_000


class StreetMap(QWidget):
    def __init__(self, colors: dict, theme: str = "", style: str = "day"):
        super().__init__()
        self.colors, self.theme, self.style = colors, theme, style
        self.zoom = 4                               # the world is 256 * 2**zoom pixels wide
        self.centre = (37.0, -95.0)                 # lat, lon
        self.home: tuple[float, float] | None = None
        self.home_label = ""
        self.tracks: list = []
        self.chosen = ""
        self.on_pick = None                         # fn(key) when a track is tapped ("" = none there)
        self.draw_over = None                       # fn(painter): what the page puts on top of the map
        self._pix: QPixmap | None = None
        self._pix_key = None                        # (zoom, centre x, centre y, width, height, palette)
        self._paths: dict = {}                      # (layer, piece) -> QPainterPath in world coordinates
        self._path_points = 0
        self._press = None
        self._dragged = False
        self.last_render_ms = 0.0
        self._later = QTimer(self)                  # while the map is being dragged: redraw now and then
        self._later.setSingleShot(True)
        self._later.setInterval(140)
        self._later.timeout.connect(self._redraw)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(240, 140)

    # ---- which colours ----------------------------------------------------------------------
    def palette_name(self) -> str:
        return "night" if self.theme == "night" else self.style if self.style in PALETTES else "day"

    @property
    def pal(self) -> dict:
        return PALETTES[self.palette_name()]

    def set_colors(self, colors: dict, theme: str = "") -> None:
        self.colors, self.theme = colors, theme
        self.update()

    def set_style(self, style: str) -> None:
        self.style = style
        self.update()

    # ---- geometry -----------------------------------------------------------------------------
    def scale(self) -> float:
        """Pixels per world unit."""
        return 256.0 * 2 ** self.zoom

    def _centre_world(self) -> tuple[float, float]:
        return basemap.to_world(*self.centre)

    def xy(self, lat: float, lon: float) -> QPointF:
        s = self.scale()
        cx, cy = self._centre_world()
        x, y = basemap.to_world(lat, lon)
        return QPointF(self.width() / 2 + (x - cx) * s, self.height() / 2 + (y - cy) * s)

    def latlon(self, px: float, py: float) -> tuple[float, float]:
        s = self.scale()
        cx, cy = self._centre_world()
        return basemap.from_world(cx + (px - self.width() / 2) / s, cy + (py - self.height() / 2) / s)

    def _clamp(self) -> None:
        s = self.scale()
        cx, cy = self._centre_world()
        half_x, half_y = self.width() / 2 / s, self.height() / 2 / s
        cx = 0.5 if half_x >= 0.5 else max(half_x, min(1 - half_x, cx))
        cy = 0.5 if half_y >= 0.5 else max(half_y, min(1 - half_y, cy))
        self.centre = basemap.from_world(cx, cy)

    def view(self, lat: float, lon: float, zoom: int | None = None) -> None:
        if zoom is not None:
            self.zoom = int(max(basemap.MIN_ZOOM, min(basemap.MAX_ZOOM, zoom)))
        self.centre = (lat, lon)
        self._clamp()
        self.update()

    def step_zoom(self, direction: int, at=None) -> None:
        """One step in or out. With `at` (a point of this widget) the place under that point
        stays under it: the map zooms where the pointer or the finger is, not at its middle."""
        zoom = int(max(basemap.MIN_ZOOM, min(basemap.MAX_ZOOM, self.zoom + direction)))
        if at is None or zoom == self.zoom:
            self.view(self.centre[0], self.centre[1], zoom)
            return
        cx, cy = self._centre_world()
        s = self.scale()
        wx, wy = cx + (at.x() - self.width() / 2) / s, cy + (at.y() - self.height() / 2) / s
        s = 256.0 * 2 ** zoom
        lat, lon = basemap.from_world(wx - (at.x() - self.width() / 2) / s,
                                      min(0.999, max(0.001, wy - (at.y() - self.height() / 2) / s)))
        self.view(lat, lon, zoom)

    def show_world(self) -> None:
        self.view(20.0, 0.0, basemap.MIN_ZOOM)

    def fit(self, points: list) -> None:
        """The closest zoom at which every (lat, lon) given is in view, with some room."""
        if not points:
            self.show_world()
            return
        w = [basemap.to_world(la, lo) for la, lo in points]
        xs, ys = [p[0] for p in w], [p[1] for p in w]
        span_x, span_y = max(xs) - min(xs), max(ys) - min(ys)
        zoom = basemap.MAX_ZOOM
        while zoom > basemap.MIN_ZOOM and (span_x * 256 * 2 ** zoom > 0.8 * self.width()
                                           or span_y * 256 * 2 ** zoom > 0.8 * self.height()):
            zoom -= 1
        lat, lon = basemap.from_world((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2)
        self.view(lat, lon, min(zoom, 11) if len(points) == 1 else zoom)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._clamp()

    # ---- touch -----------------------------------------------------------------------------------
    def mousePressEvent(self, e):
        self._press, self._dragged = (e.position(), self._centre_world()), False

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        start, (cx, cy) = self._press
        d = e.position() - start
        if not self._dragged and abs(d.x()) + abs(d.y()) < 8:
            return                                   # a finger never lands perfectly still
        self._dragged = True
        s = self.scale()
        self.centre = basemap.from_world(cx - d.x() / s, min(0.999, max(0.001, cy - d.y() / s)))
        self._clamp()
        self.update()

    def mouseReleaseEvent(self, e):
        if self._press is not None and not self._dragged and self.on_pick is not None:
            best, key = 26.0, ""
            for t in self.tracks:
                q = self.xy(t.lat, t.lon)
                d = abs(q.x() - e.position().x()) + abs(q.y() - e.position().y())
                if d < best:
                    best, key = d, t.key
            self.on_pick(key)
        self._press = None
        if self._dragged:
            self._redraw()

    def wheelEvent(self, e):
        if e.angleDelta().y():
            self.step_zoom(1 if e.angleDelta().y() > 0 else -1, e.position())

    def mouseDoubleClickEvent(self, e):
        """A double tap (or double click) zooms in on the place tapped."""
        self._press = None                       # the release that follows is not another tap
        self.step_zoom(1, e.position())

    # ---- the pieces of the map, ready to draw ----------------------------------------------------------
    def _polys(self, name: str, lay, i: int) -> list:
        """A piece as polygons in world coordinates (one for a line, one for each ring of a
        filled piece), kept once made."""
        key = (name, int(i))
        polys = self._paths.get(key)
        if polys is None:
            if self._path_points > MAX_CACHED_POINTS:
                self._paths.clear()
                self._path_points = 0
            polys = []
            for ring in lay.rings(i):
                polys.append(QPolygonF([QPointF(x, y) for x, y in ring.tolist()]))
                self._path_points += len(ring)
            self._paths[key] = polys
        return polys

    def _gather(self, name: str | None, box: tuple, classes=None) -> list:
        """The polygons of every piece of a layer in view."""
        lay = basemap.layer(name) if name else None
        if lay is None:
            return []
        out = []
        for i in lay.pieces(*box, classes):
            out += self._polys(name, lay, i)
        return out

    # ---- drawing the map itself (into a picture that is kept until the view changes) ----------------
    def _key(self) -> tuple:
        cx, cy = self._centre_world()
        return (self.zoom, round(cx, 9), round(cy, 9), self.width(), self.height(), self.palette_name())

    def _redraw(self) -> None:
        if self.isVisible() and self._pix_key != self._key():
            self._pix = None
            self.update()

    def render_map(self) -> QPixmap:
        import time

        t0 = time.perf_counter()
        c, z = self.pal, self.zoom
        dpr = self.devicePixelRatioF()
        pix = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(QColor(c["sea"]))
        s = self.scale()
        cx, cy = self._centre_world()
        w, h = self.width(), self.height()
        pad = 24 / s
        box = (cx - w / 2 / s - pad, cy - h / 2 / s - pad, cx + w / 2 / s + pad, cy + h / 2 / s + pad)
        plan = basemap.plan(z)
        p = QPainter(pix)
        world = QTransform(s, 0, 0, s, w / 2 - cx * s, h / 2 - cy * s)
        p.setTransform(world)

        def lines(polys: list, colour: str, width: float = 1.0, style=Qt.SolidLine, cap=Qt.RoundCap) -> None:
            # Lines exactly one pixel wide take Qt's quick path (a hundred times quicker than
            # any other width), so everything fine is drawn so; wider lines are drawn a piece
            # at a time, which is several times quicker than stroking them all as one shape.
            if not polys:
                return
            pen = QPen(QColor(colour), width, style, cap, Qt.RoundJoin)
            pen.setCosmetic(True)
            p.setPen(pen)
            for q in polys:
                p.drawPolyline(q)

        # filled areas are drawn without smoothing: they are cut along a grid, and smoothed edges
        # would leave hairlines where the squares meet. The outlines drawn afterwards are smooth.
        p.setRenderHint(QPainter.Antialiasing, False)
        for name, colour in ((plan["land"], c["land"]), ("urban" if plan["urban"] else None, c["urban"]),
                             (plan["lakes"], c["sea"])):
            polys = self._gather(name, box)
            if polys:
                path = QPainterPath()
                for q in polys:
                    path.addPolygon(q)
                    path.closeSubpath()
                p.fillPath(path, QColor(colour))
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(Qt.NoBrush)
        if plan["rivers"]:
            for cls, width in ((2, 1.0), (1, 1.0), (0, 2.0 if z >= 6 else 1.0)):
                if cls in plan["river_classes"]:
                    lines(self._gather(plan["rivers"], box, (cls,)), c["river"], width)
        for name in (plan["coast"], plan["shore"]):
            lines(self._gather(name, box), c["waterline"])
        # borders: counties under states under countries
        if basemap.ADMIN_COUNTY in plan["admin"]:
            lines(self._gather("admin", box, (basemap.ADMIN_COUNTY,)), c["county"])
        if basemap.ADMIN_STATE in plan["admin"]:
            lines(self._gather("admin", box, (basemap.ADMIN_STATE,)), c["state"], 1.0 if z < 7 else 1.6,
                  Qt.SolidLine if z < 5 else Qt.DashLine, Qt.FlatCap)
        lines(self._gather("admin", box, (basemap.ADMIN_COUNTRY,)), c["country"], 1.0 if z < 5 else 2.0)
        # roads: every edge first, then every middle, the lesser roads underneath
        widths = ROAD_WIDTHS.get(z, (0, 0, 0))
        styles = ((basemap.ROAD_STATE, c["st"], c["st_edge"]), (basemap.ROAD_US, c["us"], c["us_edge"]),
                  (basemap.ROAD_FREEWAY, c["fw"], c["fw_edge"]))
        roads = []
        if plan["roads"]:
            for cls, fill, edge in styles:
                if cls in plan["road_classes"] and widths[cls] > 0:
                    roads.append((self._gather(plan["roads"], box, (cls,)), widths[cls], fill, edge))
            for polys, width, _fill, edge in roads:
                if width >= 2.4:
                    lines(polys, edge, width + 1.6)
            for polys, width, fill, edge in roads:
                if width >= 2.4:
                    lines(polys, fill, width)
                elif width >= 1.8:                   # too fine for an edge of its own
                    lines(polys, fill if fill != c["st"] else edge, width)
                else:
                    lines(polys, c["fw_edge"] if fill == c["fw"] else edge, 1.0)
        p.resetTransform()
        self._labels(p, plan, box, world)
        p.end()
        self.last_render_ms = (time.perf_counter() - t0) * 1000
        return pix

    # ---- names -----------------------------------------------------------------------------------------
    def _text(self, p: QPainter, x: float, y: float, text: str, font: QFont, colour: str, halo: str,
              width: float = 3.0) -> None:
        path = QPainterPath()
        path.addText(x, y, font, text)
        p.strokePath(path, QPen(QColor(halo), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(path, QColor(colour))

    def _labels(self, p: QPainter, plan: dict, box: tuple, world: QTransform) -> None:
        c, z = self.pal, self.zoom
        s = self.scale()
        view = QRectF(0, 0, self.width(), self.height())
        taken: list[QRectF] = []
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        def free(r: QRectF) -> bool:
            return view.contains(r) and not any(r.intersects(t) for t in taken)

        # towns, the largest first: they have first call on the room
        towns = basemap.places()
        named = 0
        if towns is not None:
            for name, x, y, pop, capital in towns.within(*box, plan["least_population"], 500):
                pt = world.map(QPointF(x, y))
                big = pop >= plan["least_population"] * 25
                font = QFont("Segoe UI")
                font.setPixelSize(14 if big else 12)
                font.setBold(big or capital)
                p.setFont(font)
                tw = p.fontMetrics().horizontalAdvance(name)
                r = QRectF(pt.x() - 5, pt.y() - 9, tw + 14, 18)
                if not free(r):
                    continue
                taken.append(r)
                p.setPen(QPen(QColor(c["town_edge"]), 1.2))
                p.setBrush(QColor(c["town"]))
                p.drawEllipse(pt, 3.0 if big else 2.4, 3.0 if big else 2.4)
                self._text(p, pt.x() + 7, pt.y() + 4.5, name, font, c["text"], c["halo"])
                named += 1
                if named >= 60:
                    break

        # road numbers, on shields; a road known by a name gets the name
        if plan["roads"] and z >= 6:
            self._shields(p, plan, box, world, taken, free)

        # the names of areas go where there is room left
        marks = basemap.labels()
        if plan["county_names"]:
            font = QFont("Segoe UI")
            font.setPixelSize(10 if z < 11 else 11)
            font.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
            p.setFont(font)
            fm = p.fontMetrics()
            for name, x, y, width in marks["counties"]:
                if not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
                    continue
                text = name.upper()
                tw = fm.horizontalAdvance(text)
                if tw + 8 > width * s:
                    continue                             # the county is too small on screen to hold its name
                pt = world.map(QPointF(x, y))
                r = QRectF(pt.x() - tw / 2 - 2, pt.y() - 7, tw + 4, 14)
                if free(r):
                    taken.append(r)
                    self._text(p, r.x() + 2, pt.y() + 4, text, font, c["area"], c["halo"], 2.4)
        if plan["state_names"]:
            font = QFont("Segoe UI")
            font.setPixelSize(11 if z < 6 else 13)
            font.setLetterSpacing(QFont.AbsoluteSpacing, 2.0)
            p.setFont(font)
            fm = p.fontMetrics()
            for name, x, y in marks["states"]:
                if not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
                    continue
                text = name.upper()
                tw = fm.horizontalAdvance(text)
                pt = world.map(QPointF(x, y))
                r = QRectF(pt.x() - tw / 2 - 2, pt.y() - 8, tw + 4, 16)
                if free(r):
                    taken.append(r)
                    self._text(p, r.x() + 2, pt.y() + 5, text, font, c["big_area"], c["halo"], 2.4)

    def _shields(self, p: QPainter, plan: dict, box: tuple, world: QTransform, taken: list, free) -> None:
        c, z = self.pal, self.zoom
        lay = basemap.layer(plan["roads"])
        if lay is None:
            return
        font = QFont("Segoe UI")
        font.setPixelSize(10)
        font.setBold(True)
        named = QFont("Segoe UI")
        named.setPixelSize(10)
        named.setItalic(True)
        placed: dict[str, list] = {}
        count = 0
        apart, most = (300, 22) if z <= 8 else (230, 40)      # the same number again only this far on, and not too many
        for cls in (basemap.ROAD_FREEWAY, basemap.ROAD_US, basemap.ROAD_STATE):
            if cls not in plan["road_classes"] or (cls == basemap.ROAD_STATE and z < 11):
                continue
            idx = lay.pieces(*box, (cls,))
            for i in idx[::max(1, len(idx) // 400)]:
                text = lay.name(int(i))
                kind, words = basemap.shield(text)
                if not words or (kind == "M" and z < 10):
                    continue
                # the middle of the piece's own points, so that the shield sits on the road
                ring = lay.rings(int(i))[0]
                mid = ring[len(ring) // 2]
                pt = world.map(QPointF(float(mid[0]), float(mid[1])))
                if any(abs(pt.x() - q.x()) + abs(pt.y() - q.y()) < apart for q in placed.get(text, ())):
                    continue
                p.setFont(named if kind == "M" else font)
                tw = p.fontMetrics().horizontalAdvance(words)
                if kind == "M":
                    r = QRectF(pt.x() - tw / 2 - 2, pt.y() - 7, tw + 4, 14)
                    if not free(r):
                        continue
                    self._text(p, r.x() + 2, pt.y() + 4, words, named, c["text"], c["halo"], 2.4)
                else:
                    r = QRectF(pt.x() - tw / 2 - 4, pt.y() - 7.5, tw + 8, 15)
                    if not free(r.adjusted(-3, -3, 3, 3)):
                        continue
                    if kind == "I":
                        p.setPen(QPen(QColor(c["shield_text"]), 1.0))
                        p.setBrush(QColor(c["shield_i"]))
                        p.drawRoundedRect(r, 4, 4)
                        p.setPen(QColor(c["shield_text"]))
                    else:
                        p.setPen(QPen(QColor(c["shield_edge"]), 1.0))
                        p.setBrush(QColor(c["shield_box"]))
                        if kind == "U":
                            p.drawRoundedRect(r, 3, 3)
                        else:
                            p.drawRoundedRect(r, 7.5, 7.5)
                        p.setPen(QColor(c["shield_edge"]))
                    p.drawText(r, Qt.AlignCenter, words)
                taken.append(r.adjusted(-3, -3, 3, 3))
                placed.setdefault(text, []).append(pt)
                count += 1
                if count >= most:
                    return

    # ---- putting it on the screen ---------------------------------------------------------------------------
    def paintEvent(self, _):
        key = self._key()
        p = QPainter(self)
        if self._pix is None or self._pix_key is None or self._pix_key[0] != key[0] or self._pix_key[3:] != key[3:] \
                or (self._pix_key != key and not self._dragged):
            self._pix, self._pix_key = self.render_map(), key
            p.drawPixmap(0, 0, self._pix)
        elif self._pix_key != key:
            # being dragged: the picture made a moment ago, moved along, until the next one is ready
            s = self.scale()
            p.fillRect(self.rect(), QColor(self.pal["sea"]))
            p.drawPixmap(QPointF((self._pix_key[1] - key[1]) * s, (self._pix_key[2] - key[2]) * s), self._pix)
            if not self._later.isActive():
                self._later.start()
        else:
            p.drawPixmap(0, 0, self._pix)
        self._overlay(p)
        p.end()

    def _overlay(self, p: QPainter) -> None:
        c = self.pal
        p.setRenderHint(QPainter.Antialiasing, True)
        # a scale, bottom left
        lat = self.centre[0]
        mpp = basemap.metres_per_pixel(lat, self.zoom)
        want = mpp * 110 / 1609.344                 # miles that about 110 pixels cover
        step = 10 ** math.floor(math.log10(want)) if want > 0 else 1
        miles = next((m * step for m in (5, 2, 1) if m * step <= want), step)
        length = miles * 1609.344 / mpp
        x0, y0 = 10, self.height() - 12
        p.setPen(QPen(QColor(c["halo"]), 4))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + length, y0))
        p.setPen(QPen(QColor(c["bar"]), 2))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + length, y0))
        font = QFont("Segoe UI")
        font.setPixelSize(10)
        km = miles * 1.609344
        self._text(p, x0, y0 - 5, f"{miles:g} mi  ({km:.3g} km)", font, c["bar"], c["halo"], 2.4)
        credit = QFont("Segoe UI")
        credit.setPixelSize(9)
        p.setFont(credit)
        tw = p.fontMetrics().horizontalAdvance(basemap.CREDIT)
        self._text(p, self.width() - tw - 6, self.height() - 5, basemap.CREDIT, credit, c["area"], c["halo"], 2.0)
        if self.home is not None:
            mid = self.xy(*self.home)
            if QRectF(self.rect()).adjusted(-10, -10, 10, 10).contains(mid):
                p.setPen(QPen(QColor(c["halo"]), 2))
                p.setBrush(QColor(c["home"]))
                p.drawPolygon(QPolygonF([QPointF(mid.x(), mid.y() - 8), QPointF(mid.x() + 7, mid.y()),
                                         QPointF(mid.x(), mid.y() + 8), QPointF(mid.x() - 7, mid.y())]))
                if self.home_label:
                    bold = QFont("Segoe UI")
                    bold.setPixelSize(11)
                    bold.setBold(True)
                    self._text(p, mid.x() + 10, mid.y() + 4, self.home_label, bold, c["home"], c["halo"])
        if self.draw_over is not None:
            self.draw_over(p)
