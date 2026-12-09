"""A street map in colour, drawn from the program's own data (hertzmes/basemap.py): no
internet. Drag to move, the buttons (or a mouse wheel) to zoom. The MAP page draws what
has been heard on top of it.

Close in (zoom 13 and beyond) the streets of the counties the operator has fetched
(hertzmes/streets.py) are drawn as well, with their names written along them. Where none
are held the map is what it always was."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
import numpy as np
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import basemap, streets

# three ways of colouring it: by day (like a printed street map), dark, and red-only for
# the night theme
PALETTES = {
    "day": dict(sea="#a9d3ee", land="#f3f0e8", urban="#e4dfd3", waterline="#7fb2d6", river="#9ccbe8",
                country="#6f5f85", state="#8a8296", county="#bdb3c9",
                fw="#f6a94a", fw_edge="#c2741a", us="#fbe38e", us_edge="#c9aa4b", st="#ffffff", st_edge="#b0aba0",
                text="#262626", halo="#ffffff", town="#ffffff", town_edge="#444444", area="#7d6f96",
                big_area="#6a6478", shield_i="#2b5fb3", shield_text="#ffffff", shield_box="#ffffff",
                shield_edge="#333333", home="#d0021b", bar="#333333",
                aprs="#1e8f2d", ship="#1757a6", plane="#c44d00", balloon="#8e24aa",
                lane="#a8a297", track="#b09a78"),
    "dark": dict(sea="#0d1822", land="#1d2225", urban="#272c30", waterline="#1f3a50", river="#17304a",
                 country="#9a94a8", state="#6e6a7a", county="#3f3d49",
                 fw="#b56e1d", fw_edge="#3b2a12", us="#8f7d38", us_edge="#2e2a16", st="#5d6266", st_edge="#24282b",
                 text="#e8e8e8", halo="#111416", town="#1d2225", town_edge="#c8c8c8", area="#8d86a0",
                 big_area="#9d98ad", shield_i="#2b5fb3", shield_text="#ffffff", shield_box="#d8d8d8",
                 shield_edge="#111111", home="#ff5a4e", bar="#d0d0d0",
                 aprs="#4fd15c", ship="#59a8f0", plane="#ffb000", balloon="#dd8cff",
                 lane="#565c61", track="#5e5544"),
    "night": dict(sea="#000000", land="#150000", urban="#210000", waterline="#3a0704", river="#2a0503",
                  country="#8a1a12", state="#5c100b", county="#360a07",
                  fw="#a81a10", fw_edge="#000000", us="#7c140d", us_edge="#000000", st="#551009", st_edge="#000000",
                  text="#ff4a3d", halo="#000000", town="#150000", town_edge="#ff4a3d", area="#8a1a12",
                  big_area="#a01f15", shield_i="#3a0704", shield_text="#ff4a3d", shield_box="#210000",
                  shield_edge="#ff4a3d", home="#ff4a3d", bar="#ff4a3d",
                  aprs="#ff4a3d", ship="#ff4a3d", plane="#ff4a3d", balloon="#ff4a3d",
                  lane="#5c100b", track="#3a0704"),
}
# road widths in pixels at each zoom: (freeway, US highway, state highway)
ROAD_WIDTHS = {5: (1.2, 0, 0), 6: (1.5, 0, 0), 7: (2.0, 0, 0), 8: (2.6, 0, 0), 9: (3.0, 1.8, 0), 10: (3.6, 2.4, 0),
               11: (4.2, 3.0, 1.8), 12: (5.2, 3.8, 2.6), 13: (6.4, 4.8, 3.4),
               14: (7.6, 5.8, 4.4), 15: (9.0, 7.0, 5.6), 16: (11.0, 9.0, 7.4)}
# the streets of a fetched county, in pixels at each zoom. "us", "state" and "road" are the three
# kinds of highway a county's file has: with a US number, a state number, or a name only. A width
# under 2.4 is one plain line (exactly 1.0 is far the quickest to draw: see the lines() note below).
S = streets
STREET_WIDTHS = {
    13: {S.MAIN: 1.8, S.STREET: 1.0, S.RAMP: 1.0},
    14: {S.FREEWAY: 7.6, "us": 5.8, "state": 4.4, "road": 4.4, S.MAIN: 3.2, S.STREET: 1.0, S.RAMP: 2.4},
    15: {S.FREEWAY: 9.0, "us": 7.0, "state": 5.6, "road": 5.6, S.MAIN: 4.6, S.STREET: 3.2, S.RAMP: 3.2,
         S.SERVICE: 1.0, S.TRACK: 1.0},
    16: {S.FREEWAY: 11.0, "us": 9.0, "state": 7.4, "road": 7.4, S.MAIN: 7.0, S.STREET: 5.6, S.RAMP: 4.6,
         S.SERVICE: 2.6, S.TRACK: 1.0, S.PATH: 1.0},
}
FIT_ZOOM = 13                       # ALL and the like never go closer than the map that comes with the program
MAX_CACHED_POINTS = 1_500_000
NAME_APART = 300                    # a street's name again only this many pixels on
MOST_NAMES = 70                     # street names on the screen at once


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
        self.street_labels: list = []               # (name, x, y, degrees) of each street name in the picture
        self.streets_drawn = 0                      # stretches of fetched street in the picture
        self.no_streets = False                     # close in, and no county's streets are held for this view
        self._glyphs: dict = {}                     # (font key, text) -> QPainterPath at the origin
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
        zoom = FIT_ZOOM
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
            for ring in ((lay.line(i),) if isinstance(lay, streets.Held) else lay.rings(i)):
                polys.append(QPolygonF([QPointF(x, y) for x, y in ring.tolist()]))
                self._path_points += len(ring)
            self._paths[key] = polys
        return polys

    def _gather(self, name: str | None, box: tuple, classes=None, leave=()) -> list:
        """The polygons of every piece of a layer in view (but for the pieces in `leave`)."""
        lay = basemap.layer(name) if name else None
        if lay is None:
            return []
        out = []
        for i in lay.pieces(*box, classes):
            if leave and int(i) in leave:
                continue
            out += self._polys(name, lay, i)
        return out

    # ---- the streets of the counties the operator has fetched -------------------------------------------
    def _held(self, plan: dict, box: tuple) -> list:
        """(county, its lines) for each fetched county in view, at a zoom that draws streets."""
        if not plan.get("streets"):
            return []
        store = streets.store()
        return store.layers(*box) if store.index else []

    def _street_polys(self, held: list, box: tuple, classes: tuple) -> dict:
        """The stretches of street of some classes in view as polygons, sorted by what they are:
        a class of streets.py, or "us" / "state" / "road" for the three kinds of highway."""
        out: dict = {}
        gen = streets.store().generation
        for fips, lay in held:
            idx = lay.pieces(*box, classes)
            kinds = lay.cls[idx]
            routes = lay.route[idx]
            key = ("streets", fips, gen)
            for i, cls, route in zip(idx.tolist(), kinds.tolist(), routes.tolist()):
                if cls == streets.HIGHWAY:               # (another name of a line is a class of its own: not asked for)
                    cls = "us" if route in (streets.ROUTE_US, streets.ROUTE_I) else \
                        "state" if route == streets.ROUTE_STATE else "road"
                out.setdefault(cls, []).extend(self._polys(key, lay, i))
        return out

    def _twice(self, name: str | None, box: tuple, held: list) -> set:
        """The pieces of the program's own highways that a fetched county has as well (and
        truer: the program's are smoothed to 15 metres). Drawn both, a bend would show double."""
        lay = basemap.layer(name) if name else None
        if lay is None:
            return set()
        a, b = [], []
        for _fips, county in held:
            for i in county.pieces(*box, (streets.FREEWAY, streets.HIGHWAY)).tolist():
                pts = county.line(i)
                a.append(pts[:-1])
                b.append(pts[1:])
        if not a:
            return set()
        a, b = np.concatenate(a), np.concatenate(b)
        ab = b - a
        len2 = np.maximum((ab ** 2).sum(axis=1), 1e-30)
        near = 25.0 / (40_075_017.0 * max(0.05, math.cos(math.radians(self.centre[0]))))
        out = set()
        for i in lay.pieces(*box).tolist():
            ring = lay.rings(i)[0]
            run = streets.in_view(ring[:, 0] - box[0], ring[:, 1] - box[1], box[2] - box[0], box[3] - box[1])
            if run is None:
                continue
            # five places along the part of it that is in view: all of them on the county's own line?
            cum = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(run[0]), np.diff(run[1])))])
            at = np.linspace(0.0, cum[-1], 5)
            pts = np.column_stack([np.interp(at, cum, run[0]) + box[0], np.interp(at, cum, run[1]) + box[1]])
            ap = pts[:, None, :] - a[None, :, :]
            t = np.clip((ap * ab[None, :, :]).sum(axis=2) / len2[None, :], 0.0, 1.0)
            d = np.hypot(ap[:, :, 0] - t * ab[None, :, 0], ap[:, :, 1] - t * ab[None, :, 1]).min(axis=1)
            if (d <= near).all():
                out.add(i)
        return out

    # ---- drawing the map itself (into a picture that is kept until the view changes) ----------------
    def _key(self) -> tuple:
        cx, cy = self._centre_world()
        # close in, the picture also depends on which counties' streets are held
        held = streets.store().generation if self.zoom >= basemap.STREETS_FROM else 0
        return (self.zoom, round(cx, 9), round(cy, 9), self.width(), self.height(), self.palette_name(), held)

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
        # close in, the streets of the counties fetched: the lesser ones go under the highways
        held = self._held(plan, box)
        self.no_streets = z >= basemap.NAMES_FROM and not held
        sw = STREET_WIDTHS.get(z, {})
        twice = set()
        self.streets_drawn = 0
        if held:
            found = self._street_polys(held, box, plan["streets"])
            self.streets_drawn = sum(len(v) for v in found.values())
            lines(found.get(streets.PATH, ()) if streets.PATH in sw else (), c["track"], 1.0, Qt.DotLine, Qt.FlatCap)
            lines(found.get(streets.TRACK, ()) if streets.TRACK in sw else (), c["track"], 1.0, Qt.DashLine, Qt.FlatCap)
            lesser = [(found.get(k, ()), sw[k]) for k in (streets.SERVICE, streets.STREET, streets.RAMP, streets.MAIN)
                      if k in sw]
            for polys, width in lesser:
                if width >= 2.4:
                    lines(polys, c["st_edge"], width + 1.6)
            for polys, width in lesser:
                lines(polys, c["st"] if width >= 2.4 else c["lane"], width)
            if streets.HIGHWAY in plan["streets"]:
                twice = self._twice(plan["roads"], box, held)
        roads = []
        if plan["roads"]:
            for cls, fill, edge in styles:
                if cls in plan["road_classes"] and widths[cls] > 0:
                    polys = self._gather(plan["roads"], box, (cls,), twice)
                    roads.append((polys, widths[cls], fill, edge))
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
        if held and streets.HIGHWAY in plan["streets"]:
            # the county's own highways, which are truer than the ones that come with the program
            greater = [(found.get(k, ()), sw[k], fill, edge) for k, fill, edge in (
                ("road", c["st"], c["st_edge"]), ("state", c["st"], c["st_edge"]), ("us", c["us"], c["us_edge"]),
                (streets.FREEWAY, c["fw"], c["fw_edge"]))]
            for polys, width, _fill, edge in greater:
                lines(polys, edge, width + 1.6)
            for polys, width, fill, _edge in greater:
                lines(polys, fill, width)
        p.resetTransform()
        self._labels(p, plan, box, world, held)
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

    def _labels(self, p: QPainter, plan: dict, box: tuple, world: QTransform, held=()) -> None:
        c, z = self.pal, self.zoom
        self.street_labels = []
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
        if held and plan.get("street_names"):
            self._street_names(p, plan, box, held, taken)

    # ---- the names of streets, written along them -------------------------------------------------------
    def _glyph(self, font: QFont, key, text: str) -> QPainterPath:
        path = self._glyphs.get((key, text))
        if path is None:
            if len(self._glyphs) > 4000:
                self._glyphs.clear()
            path = QPainterPath()
            path.addText(0, 0, font, text)
            self._glyphs[(key, text)] = path
        return path

    def _street_names(self, p: QPainter, plan: dict, box: tuple, held: list, taken: list) -> None:
        """Each name once along a stretch of its street that is in view and long enough: upright
        (never upside down), bent with the street where it bends, with a halo, clear of the
        names already there and of each other, and not again until NAME_APART pixels on."""
        c, z = self.pal, self.zoom
        w, h = self.width(), self.height()
        s = self.scale()
        cx, cy = self._centre_world()
        room = np.zeros((h // 8 + 2, w // 8 + 2), bool)          # the screen in squares of 8 pixels: taken or not
        for r in taken:
            room[max(0, int(r.top()) // 8):max(0, int(r.bottom()) // 8 + 1),
                 max(0, int(r.left()) // 8):max(0, int(r.right()) // 8 + 1)] = True
        fonts = {}
        for big in (False, True):
            f = QFont("Segoe UI")
            f.setPixelSize(12 if big or z >= 16 else 11)
            if big:
                f.setWeight(QFont.DemiBold)
            fm = QFontMetricsF(f)
            fonts[big] = (f, fm, fm.capHeight() / 2, (f.pixelSize(), big))
        widths: dict = {}
        cands = []
        for n, (_fips, lay) in enumerate(held):
            idx = lay.named(*box, plan["street_names"])
            if not len(idx):
                continue
            b = lay.bbox[idx]
            reach = np.hypot(b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]) * s
            keep = reach * 1.6 >= 36                             # too short on the screen to hold any name
            for i, cls, r in zip(idx[keep].tolist(), lay.base[idx[keep]].tolist(), reach[keep].tolist()):
                cands.append((cls, -r, n, i))
        cands.sort()
        inks = []
        placed: dict[str, list] = {}
        for cls, reach, n, i in cands[:900]:
            if len(self.street_labels) >= MOST_NAMES:
                break
            lay = held[n][1]
            name = lay.name(i)
            font, fm, drop, fkey = fonts[cls <= streets.MAIN]
            tw = widths.get((fkey, name))
            if tw is None:
                tw = widths[(fkey, name)] = fm.horizontalAdvance(name)
            if -reach * 1.6 < tw + 12:
                continue
            pts = lay.line(i)
            run = streets.in_view((pts[:, 0] - cx) * s + w / 2, (pts[:, 1] - cy) * s + h / 2, w, h, 8.0)
            if run is None:
                continue
            xs, ys = run
            cum = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(xs), np.diff(ys)))])
            length = float(cum[-1])
            if length < tw + 12:
                continue
            for share in ((0.5,) if length < 2.2 * tw else (0.5, 0.25, 0.75)):
                d0 = max(6.0, min(length - tw - 6.0, length * share - tw / 2))
                steps = max(3, int(tw // 10) + 2)
                d = np.linspace(d0, d0 + tw, steps)
                px, py = np.interp(d, cum, xs), np.interp(d, cum, ys)
                chord = math.hypot(px[-1] - px[0], py[-1] - py[0])
                if chord < 0.85 * tw:
                    continue                             # the street doubles back here: no place for a name
                mx, my = float(px[steps // 2]), float(py[steps // 2])
                if any(abs(mx - qx) + abs(my - qy) < NAME_APART for qx, qy in placed.get(name, ())):
                    break
                cells = {(int(y) // 8 + dy, int(x) // 8 + dx) for x, y in zip(px.tolist(), py.tolist())
                         for dy in (-1, 0, 1) for dx in (-1, 0, 1)}
                if any(gy < 0 or gx < 0 or gy >= room.shape[0] or gx >= room.shape[1] or room[gy, gx]
                       for gy, gx in cells):
                    continue
                if px[-1] < px[0] - 0.5 or (abs(px[-1] - px[0]) <= 0.5 and py[-1] > py[0]):
                    xs, ys = xs[::-1], ys[::-1]          # so that it reads from the left (or upward)
                    cum = float(cum[-1]) - cum[::-1]
                    d0 = length - d0 - tw
                    d = np.linspace(d0, d0 + tw, steps)
                    px, py = np.interp(d, cum, xs), np.interp(d, cum, ys)
                ux, uy = (px[-1] - px[0]) / chord, (py[-1] - py[0]) / chord
                bend = float(np.abs((px - px[0]) * uy - (py - py[0]) * ux).max())
                if bend <= 1.5:                          # straight: the whole name as one
                    t = QTransform()
                    t.translate(float(px[0]), float(py[0]))
                    t.rotate(math.degrees(math.atan2(uy, ux)))
                    t.translate(0, drop)
                    inks.append(t.map(self._glyph(font, fkey, name)))
                else:                                    # letter by letter round the bend
                    ink = QPainterPath()
                    adv = [fm.horizontalAdvance(ch) for ch in name]
                    at = d0 + np.concatenate([[0.0], np.cumsum(adv)])
                    gx, gy = np.interp(at, cum, xs), np.interp(at, cum, ys)
                    for k, ch in enumerate(name):
                        if ch == " ":
                            continue
                        t = QTransform()
                        t.translate(float(gx[k]), float(gy[k]))
                        t.rotate(math.degrees(math.atan2(gy[k + 1] - gy[k], gx[k + 1] - gx[k])))
                        t.translate(0, drop)
                        ink.addPath(t.map(self._glyph(font, fkey, ch)))
                    inks.append(ink)
                for gy_, gx_ in cells:
                    room[gy_, gx_] = True
                placed.setdefault(name, []).append((mx, my))
                self.street_labels.append((name, mx, my, math.degrees(math.atan2(uy, ux))))
                break
        if self.street_labels:
            p.setRenderHint(QPainter.Antialiasing, True)
            # The halo is the letters themselves in the halo's colour, put down eight times a little
            # to every side: stroking the outline of so many letters takes ten times as long.
            # (And a name at a time: one shape with every name in it is as wide as the screen, and
            # filling that is slow too.)
            light, dark = QColor(c["halo"]), QColor(c["text"])
            for path in inks:
                for dx, dy in ((1.4, 0), (-1.4, 0), (0, 1.4), (0, -1.4), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                    p.translate(dx, dy)
                    p.fillPath(path, light)
                    p.translate(-dx, -dy)
                p.fillPath(path, dark)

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
        if self.no_streets and self.zoom >= basemap.NAMES_FROM:
            self._text(p, x0, 16, "No streets held here. MAP > STREETS fetches them (US only).", font, c["bar"],
                       c["halo"], 2.4)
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
