"""TERRAIN page: what the ground does to a VHF path. The height of the ground is fetched once,
at the operator's word, a square of a degree at a time (terrain.py) and kept; after that the
page needs no internet. Two views: PROFILE, the ground between two places A and B with the
sight line over a curved earth and the Fresnel zone, and COVERAGE, where an antenna at A can be
seen from. It is line of sight and Fresnel clearance only, and the page says so."""

from __future__ import annotations

import math
import threading

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QDialog, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .. import terrain
from .streetmap import StreetMap
from .widgets import TouchCombo, button, confirm, field, label

DEFAULTS = {"terrain_view": "profile",      # or "coverage"
            "terrain_ant_a_ft": 20,         # the antenna at A, feet above the ground
            "terrain_ant_b_ft": 5,          # the antenna at B (and the other station's in COVERAGE)
            "terrain_freq": "radio",        # "radio" = the connected radio's frequency, or a number of Hz
            "terrain_cover_km": 50,         # how far out COVERAGE looks
            "terrain_get_km": 100}          # what GET TERRAIN last fetched round
FEET = (5, 10, 15, 20, 30, 40, 50, 75, 100, 150, 200, 300, 500)
BANDS = (("10 m  (28.4 MHz)", 28_400_000), ("6 m  (52 MHz)", 52_000_000), ("2 m  (146 MHz)", 146_000_000),
         ("1.25 m  (223 MHz)", 223_500_000), ("70 cm  (446 MHz)", 446_000_000), ("33 cm  (915 MHz)", 915_000_000),
         ("23 cm  (1290 MHz)", 1_290_000_000))
NO_RADIO_HZ = 146_000_000                   # reckoned on while no radio is connected and no band is chosen
COVER_KM = (10, 25, 50, 100)
TINT_SIDE = 512                             # the coverage tint is worked out on a grid this many squares each way
TINT_ALPHA, STRIPE_ALPHA = 96, 190          # how strongly it colours the map (of 255): the map must still be read
LINES = {"clear": Qt.SolidLine, "marginal": Qt.DashDotLine, "blocked": Qt.DashLine, "unknown": Qt.DotLine}


def setting(ctx, key: str):
    value = ctx.settings.get(key)
    return DEFAULTS[key] if value is None else value


def km_text(km: float) -> str:
    return terrain.miles_text(km * 1000.0)


def tint_grid(cover: terrain.Coverage) -> tuple[np.ndarray, tuple]:
    """A coverage as a square grid laid on the map: (what each square is, the grid's box in the
    map's own coordinates (x0, y0, x1, y1), the world being 1 wide and 1 high)."""
    lat, lon = cover.place
    half = 1.06 * cover.radius_m / (40_075_017.0 * max(0.05, math.cos(math.radians(lat))))
    cx = (lon + 180.0) / 360.0
    cy = 0.5 - math.log(math.tan(math.pi / 4 + math.radians(max(-85.0, min(85.0, lat))) / 2)) / (2 * math.pi)
    box = (cx - half, cy - half, cx + half, cy + half)
    at = (np.arange(TINT_SIDE) + 0.5) / TINT_SIDE
    xs, ys = box[0] + at * 2 * half, box[1] + at * 2 * half
    lats = np.degrees(2 * np.arctan(np.exp((0.5 - ys) * 2 * math.pi)) - math.pi / 2)
    lons = xs * 360.0 - 180.0
    return cover.lookup(lats[:, None], lons[None, :]), box


def tint_image(grid: np.ndarray, seen: str) -> tuple[QImage, QImage]:
    """The grid as two pictures to lay on the map: a see-through colour where the antenna is in
    sight (nothing at all where it is hidden), and a mask of where no terrain is held, which the
    map hatches."""
    c = QColor(seen)
    a = TINT_ALPHA
    ink = (a << 24) | ((c.red() * a // 255) << 16) | ((c.green() * a // 255) << 8) | (c.blue() * a // 255)
    n = grid.shape[0]
    pix = np.zeros(grid.shape, np.uint32)
    pix[grid == terrain.SEEN] = ink
    mask = np.zeros(grid.shape, np.uint32)
    mask[grid == terrain.UNKNOWN] = 0xFFFFFFFF
    return (QImage(pix.tobytes(), n, n, 4 * n, QImage.Format_ARGB32_Premultiplied).copy(),
            QImage(mask.tobytes(), n, n, 4 * n, QImage.Format_ARGB32_Premultiplied).copy())


class TerrainMap(StreetMap):
    """The street map with the path on it: A and B, the sight line between them drawn by what was
    found, and the coverage of A as a tint the map can be read through."""

    def __init__(self, colors: dict, theme: str = "", style: str = "day"):
        super().__init__(colors, theme, style)
        self.a: tuple | None = None
        self.b: tuple | None = None
        self.a_is_me = True
        self.sight: terrain.Sight | None = None
        self.cover: terrain.Coverage | None = None
        self.grid: np.ndarray | None = None      # the coverage as tint_grid gives it
        self.box: tuple | None = None
        self._tint: tuple | None = None          # (the tint, the mask of where nothing is held)
        self._tint_key = None
        self.on_tap = None                       # fn(lat, lon) for a tap on the map

    def mouseReleaseEvent(self, e):
        tapped = self._press is not None and not self._dragged
        super().mouseReleaseEvent(e)
        if tapped and self.on_tap is not None:
            self.on_tap(*self.latlon(e.position().x(), e.position().y()))

    def set_cover(self, cover, grid=None, box=None) -> None:
        self.cover, self.grid, self.box = cover, grid, box
        self._tint = self._tint_key = None
        self.update()

    def cover_colours(self) -> tuple[str, str]:
        """(the tint where A is in sight, the stripes where no terrain is held)."""
        return self.pal["aprs"], self.pal["bar"]

    def _from_world(self, x: float, y: float) -> QPointF:
        s = self.scale()
        cx, cy = self._centre_world()
        return QPointF(self.width() / 2 + (x - cx) * s, self.height() / 2 + (y - cy) * s)

    def _pin(self, p: QPainter, at: QPointF, name: str, colour: str, font: QFont) -> None:
        c = self.pal
        p.setPen(QPen(QColor(c["halo"]), 2.0))
        p.setBrush(QColor(colour))
        p.drawEllipse(at, 9.0, 9.0)
        p.setFont(font)
        p.setPen(QColor(c["halo"]))
        p.drawText(QRectF(at.x() - 9, at.y() - 9, 18, 18), Qt.AlignCenter, name[0])
        if len(name) > 1:
            self._text(p, at.x() + 12, at.y() - 6, name, font, colour, c["halo"])

    def _overlay(self, p: QPainter) -> None:
        c = self.pal
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        if self.cover is not None and self.grid is not None:
            key = (self.palette_name(), id(self.grid))
            if self._tint is None or self._tint_key != key:
                self._tint, self._tint_key = tint_image(self.grid, self.cover_colours()[0]), key
            where = QRectF(self._from_world(self.box[0], self.box[1]), self._from_world(self.box[2], self.box[3]))
            p.drawImage(where, self._tint[0])
            # where no terrain is held: those places first, then a hatch kept only on them (drawn in
            # screen pixels, so that the lines stay lines however far the map is zoomed)
            dpr = self.devicePixelRatioF()
            hatch = QImage(int(self.width() * dpr), int(self.height() * dpr), QImage.Format_ARGB32_Premultiplied)
            hatch.setDevicePixelRatio(dpr)
            hatch.fill(0)
            q = QPainter(hatch)
            q.drawImage(where, self._tint[1])
            stripes = QColor(self.cover_colours()[1])
            stripes.setAlpha(STRIPE_ALPHA)
            q.setCompositionMode(QPainter.CompositionMode_SourceIn)
            q.fillRect(self.rect(), QBrush(stripes, Qt.BDiagPattern))
            q.end()
            p.drawImage(0, 0, hatch)
            ring = [self.xy(float(la), float(lo)) for la, lo in
                    zip(*terrain.ahead(self.cover.place, np.arange(0, 361, 5), self.cover.radius_m))]
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(c["halo"]), 3.0))
            p.drawPolyline(QPolygonF(ring))
            p.setPen(QPen(QColor(c["bar"]), 1.4, Qt.DashLine))
            p.drawPolyline(QPolygonF(ring))
        super()._overlay(p)
        p.setRenderHint(QPainter.Antialiasing, True)
        s = self.sight
        if s is not None and self.a is not None and self.b is not None:
            prof = s.profile
            pick = np.unique(np.linspace(0, len(prof.dist) - 1, 80).astype(int))
            pts = [self.xy(float(prof.lats[i]), float(prof.lons[i])) for i in pick]
            dist = prof.dist[pick]
            colour = {"clear": c["aprs"], "marginal": c["plane"], "blocked": c["home"]}.get(s.state, c["bar"])
            p.setPen(QPen(QColor(c["halo"]), 6.0, Qt.SolidLine, Qt.RoundCap))
            p.drawPolyline(QPolygonF(pts))
            if s.state == "blocked" and s.first_block_m is not None:
                # in sight as far as the ground that stops it, in its shadow beyond
                near = [q for q, d in zip(pts, dist) if d <= s.first_block_m]
                far = [q for q, d in zip(pts, dist) if d >= s.first_block_m]
                if len(near) > 1:
                    p.setPen(QPen(QColor(c["aprs"]), 3.0, Qt.SolidLine, Qt.RoundCap))
                    p.drawPolyline(QPolygonF(near + far[:1]))
                p.setPen(QPen(QColor(colour), 3.0, LINES["blocked"]))
                p.drawPolyline(QPolygonF(near[-1:] + far))
            else:
                p.setPen(QPen(QColor(colour), 3.0, LINES.get(s.state, Qt.DotLine)))
                p.drawPolyline(QPolygonF(pts))
            if s.state == "blocked" and s.worst_place is not None:
                mid = self.xy(*s.worst_place)            # the ground that stands highest over the line
                for width, col in ((5.0, c["halo"]), (2.4, c["home"])):
                    p.setPen(QPen(QColor(col), width, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(QPointF(mid.x() - 6, mid.y() - 6), QPointF(mid.x() + 6, mid.y() + 6))
                    p.drawLine(QPointF(mid.x() - 6, mid.y() + 6), QPointF(mid.x() + 6, mid.y() - 6))
        if self.b is not None and self.cover is None:
            self._pin(p, self.xy(*self.b), "B", c["ship"], font)
        if self.a is not None:
            self._pin(p, self.xy(*self.a), "A (YOU)" if self.a_is_me else "A", c["home"], font)
        if self.cover is not None and self.grid is not None:
            seen, stripe = self.cover_colours()          # a key, top left
            tint = QColor(seen)
            tint.setAlpha(TINT_ALPHA + 60)
            p.setPen(QPen(QColor(c["bar"]), 1.0))
            p.setBrush(tint)
            p.drawRect(QRectF(8, 8, 14, 14))
            self._text(p, 27, 20, "IN SIGHT OF A", font, c["text"], c["halo"])
            p.setBrush(QBrush(QColor(stripe), Qt.BDiagPattern))
            p.drawRect(QRectF(8, 27, 14, 14))
            self._text(p, 27, 39, "NO TERRAIN HELD", font, c["text"], c["halo"])


class ProfileGraph(QWidget):
    """The ground between A and B from the side: the ground lifted by the earth's curve, the
    straight line between the antennas, the part of the first Fresnel zone that wants to be
    clear, and the ground that stands in the way."""

    def __init__(self, colors: dict):
        super().__init__()
        self.colors = colors
        self.sight: terrain.Sight | None = None
        self.hint = ""
        self.setFixedHeight(118)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def show_sight(self, sight, hint: str = "") -> None:
        self.sight, self.hint = sight, hint
        self.update()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(c["panel"]))
        mono = QFont("Consolas")
        mono.setPixelSize(11)
        mono.setBold(True)
        p.setFont(mono)
        s = self.sight
        if s is None or s.profile.distance_m <= 0:
            p.setPen(QColor(c["dim"]))
            p.drawText(QRectF(8, 0, w - 16, h), Qt.AlignCenter | Qt.TextWordWrap,
                       self.hint or "The ground between A and B is drawn here.")
            p.setPen(QPen(QColor(c["line"]), 1))
            p.drawRect(0, 0, w - 1, h - 1)
            return
        prof = s.profile
        left, right, top, bottom = 6.0, w - 6.0, 17.0, h - 15.0
        d, total = prof.dist, prof.distance_m
        ground = prof.ground + s.bulge                   # as the straight line between the antennas meets it
        known = ~np.isnan(ground)
        lowest = float(np.nanmin(prof.ground)) if known.any() else 0.0
        tops = [float(np.nanmax(ground))] if known.any() else []
        if s.ray is not None:
            tops += [float(s.ray.max())]
            lowest = min(lowest, float(s.ray.min()))
        highest = max(tops) if tops else lowest + 10.0
        span = max(20.0, highest - lowest)
        lo, hi = lowest - 0.06 * span, highest + 0.20 * span

        def x(m):
            return left + (right - left) * m / total

        def y(v):
            return bottom - (bottom - top) * (v - lo) / (hi - lo)

        plot = QRectF(left, top, right - left, bottom - top)
        p.setClipRect(plot)
        p.setRenderHint(QPainter.Antialiasing, True)
        # the ground, in each stretch where it is known
        runs, start = [], None
        for i, ok in enumerate(known):
            if ok and start is None:
                start = i
            if start is not None and (not ok or i == len(known) - 1):
                runs.append((start, i if ok else i - 1))
                start = None
        for i0, i1 in runs:
            poly = [QPointF(x(d[i0]), bottom)] + [QPointF(x(d[i]), y(ground[i])) for i in range(i0, i1 + 1)] \
                + [QPointF(x(d[i1]), bottom)]
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["line"]))
            p.drawPolygon(QPolygonF(poly))
        # the earth's own curve under it: what a smooth earth at the height of the lowest ground would do
        curve = [QPointF(x(d[i]), y(lowest + s.bulge[i])) for i in range(len(d))]
        hump = QColor(c["dim"])
        hump.setAlpha(70)
        p.setBrush(hump)
        p.setPen(QPen(QColor(c["dim"]), 1.0, Qt.DashLine))
        p.drawPolygon(QPolygonF([QPointF(left, bottom)] + curve + [QPointF(right, bottom)]))
        # where no terrain is held: hatched, and said
        for g0, g1 in prof.gaps():
            gap = QRectF(x(g0), top, max(2.0, x(g1) - x(g0)), bottom - top)
            p.fillRect(gap, QColor(c["panel"]))
            p.fillRect(gap, QBrush(QColor(c["dim"]), Qt.BDiagPattern))
            if gap.width() > 78:
                p.setPen(QColor(c["text"]))
                p.drawText(gap, Qt.AlignCenter, "NO TERRAIN")
        if s.ray is not None:
            ray = [QPointF(x(d[i]), y(s.ray[i])) for i in range(len(d))]
            # 60 percent of the first Fresnel zone, both sides of the line
            need = terrain.FRESNEL_SHARE * s.fresnel
            zone = [QPointF(x(d[i]), y(s.ray[i] + need[i])) for i in range(len(d))] \
                + [QPointF(x(d[i]), y(s.ray[i] - need[i])) for i in range(len(d) - 1, -1, -1)]
            fill = QColor(c["accent"])
            fill.setAlpha(46)
            p.setBrush(fill)
            p.setPen(QPen(QColor(c["accent"]), 1.0, Qt.DotLine))
            p.drawPolygon(QPolygonF(zone))
            # the ground that stands over the line
            over = known & (np.nan_to_num(ground, nan=-1e9) > s.ray)
            if over.any():
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(c["tx"]))
                i = 0
                while i < len(d):
                    if over[i]:
                        j = i
                        while j + 1 < len(d) and over[j + 1]:
                            j += 1
                        a, b = max(0, i - 1), min(len(d) - 1, j + 1)
                        p.drawPolygon(QPolygonF([QPointF(x(d[k]), y(max(ground[k], s.ray[k]) if known[k] else s.ray[k]))
                                                 for k in range(a, b + 1)]
                                                + [QPointF(x(d[k]), y(s.ray[k])) for k in range(b, a - 1, -1)]))
                        i = j + 1
                    else:
                        i += 1
            colour = {"clear": c["ok"], "marginal": c["accent"], "blocked": c["tx"]}.get(s.state, c["dim"])
            p.setPen(QPen(QColor(colour), 2.2, LINES.get(s.state, Qt.DotLine)))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF(ray))
            # the masts at both ends
            p.setPen(QPen(QColor(c["text"]), 2.0))
            for i in (0, len(d) - 1):
                if known[i]:
                    p.drawLine(QPointF(x(d[i]), y(ground[i])), QPointF(x(d[i]), y(s.ray[i])))
            if s.worst_m is not None and s.state in ("blocked", "marginal"):
                # the place that decides it: an arrow down on to it
                spot = s.worst_at_m if s.state == "blocked" else s.fresnel_at_m
                mx = x(spot)
                i = int(np.argmin(np.abs(d - spot)))
                my = y(max(ground[i], s.ray[i])) - 3
                p.setPen(QPen(QColor(c["panel"]), 1.0))
                p.setBrush(QColor(c["text"]))
                p.drawPolygon(QPolygonF([QPointF(mx, my), QPointF(mx - 6, my - 10), QPointF(mx + 6, my - 10)]))
        p.setClipping(False)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(0, 0, w - 1, h - 1)
        # the ends and the distance, in words along the top; the distance along the bottom
        ends = []
        for name, g, mast in (("A", prof.ground[0], s.height_a_m), ("B", prof.ground[-1], s.height_b_m)):
            ends.append(f"{name} ground ?" if np.isnan(g) else f"{name} {g * 3.28084:,.0f} ft +{mast * 3.28084:.0f}")
        _, bearing = terrain.distance_bearing(prof.a, prof.b)
        p.setPen(QColor(c["text"]))
        strip = QRectF(left, 1, right - left, top - 2)
        p.drawText(strip, Qt.AlignLeft | Qt.AlignVCenter, ends[0])
        p.drawText(strip, Qt.AlignRight | Qt.AlignVCenter, ends[1])
        p.setPen(QColor(c["accent"]))
        p.drawText(strip, Qt.AlignCenter, f"{terrain.miles_text(total)} toward {bearing:03.0f}°")
        p.setPen(QColor(c["dim"]))
        foot = QRectF(left, bottom, right - left, h - bottom - 1)
        miles = total / 1609.344
        p.drawText(foot, Qt.AlignLeft | Qt.AlignVCenter, "0")
        p.drawText(foot, Qt.AlignCenter, f"{miles / 2:.1f} mi")
        p.drawText(foot, Qt.AlignRight | Qt.AlignVCenter, f"{miles:.1f} mi")
        p.setPen(QPen(QColor(c["line"]), 1))
        p.drawLine(QPointF((left + right) / 2, bottom), QPointF((left + right) / 2, bottom - 4))


class TerrainDialog(QDialog):
    """GET TERRAIN: what is held, fetching more round a place, and deleting it."""

    progress = Signal(int, int, str, int, int)   # from the fetching thread
    finished = Signal(object)                    # the terrain.Fetched it ended with

    def __init__(self, parent, page):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx, self.terrain = page, page.ctx, page.terrain
        self.busy = False
        self.changed = False
        self._stop = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("TERRAIN: THE HEIGHT OF THE GROUND", "title"))
        note = label("It comes from the internet a square of one degree at a time, only when you ask for it here, "
                     "and is kept on this computer: after that this page needs no internet. " + terrain.CREDIT + ".",
                     "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.held = label("", "status")
        self.held.setWordWrap(True)
        lay.addWidget(self.held)
        self.round = TouchCombo()
        for key, text in (("me", "WHERE YOU ARE"), ("a", "POINT A"), ("b", "POINT B")):
            if page.place_of(key) is not None:
                self.round.addItem(text, key)
        self.reach = TouchCombo()
        for km in terrain.RADII_KM:
            self.reach.addItem(km_text(km), km)
        self.reach.select_data(int(setting(self.ctx, "terrain_get_km")))
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addLayout(field("TERRAIN ROUND", self.round), 1)
        row.addLayout(field("OUT TO", self.reach), 1)
        lay.addLayout(row)
        self.plan = label("")
        self.plan.setWordWrap(True)
        self.plan.setMinimumHeight(38)
        lay.addWidget(self.plan)
        self.status = label("", "status")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(34)
        lay.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.close_btn = button("CLOSE", on_click=self.reject)
        self.del_btn = button("DELETE IT ALL", "danger", on_click=self._delete)
        self.get_btn = button("GET IT", "primary", on_click=self._get)
        for b in (self.close_btn, self.del_btn, self.get_btn):
            buttons.addWidget(b)
        lay.addLayout(buttons)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(640, win.width() - 40) if win else 640)
        self.round.currentIndexChanged.connect(lambda _i: self._say())
        self.reach.currentIndexChanged.connect(lambda _i: self._say())
        self.progress.connect(self._progress)
        self.finished.connect(self._done)
        self._say()

    def names(self) -> list:
        """The squares the two boxes ask for."""
        place = self.page.place_of(self.round.currentData())
        return [] if place is None else terrain.tiles_for(place[0], place[1], float(self.reach.currentData()))

    def _say(self) -> None:
        self.held.setText("HELD NOW: " + self.terrain.held_text())
        self.del_btn.setEnabled(not self.busy and bool(self.terrain.held()))
        names = self.names()
        if not names:
            self.plan.setText("Where you are is not known, and no point is on the map: tap the map first, or set "
                              "your grid square in SETUP.")
            self.get_btn.setEnabled(False)
            return
        want = self.terrain.missing(names)
        down, kept = terrain.estimate(len(want))
        if want:
            self.plan.setText(f"{len(names)} squares cover that; {len(names) - len(want)} are held. To fetch: "
                              f"{len(want)}, about {down:.0f} MB to download, about {kept:.0f} MB kept afterwards.")
        else:
            self.plan.setText(f"{len(names)} squares cover that, and all of them are held: nothing to fetch.")
        self.get_btn.setEnabled(not self.busy and bool(want))

    def _get(self) -> None:
        names = self.names()
        want = self.terrain.missing(names)
        if self.busy or not want:
            return
        down, kept = terrain.estimate(len(want))
        if not confirm(self.window(), f"Fetch {len(want)} square{'' if len(want) == 1 else 's'} of terrain from the "
                       f"internet now? About {down:.0f} MB to download (mind a slow or metered connection) and "
                       f"about {kept:.0f} MB kept. They come from a public store of map data kept by Amazon. "
                       "Nothing about you or this station is sent; the squares asked for do show which part of the "
                       "world is being looked at.", "FETCH", danger=False, title="GET TERRAIN", width=460):
            return
        self.ctx.settings.set("terrain_get_km", int(self.reach.currentData()))
        self.busy, self._stop = True, False
        self.close_btn.setText("CANCEL")
        self.get_btn.setEnabled(False)
        self.del_btn.setEnabled(False)
        self.round.setEnabled(False)
        self.reach.setEnabled(False)
        self.status.setText(f"Fetching {len(want)} squares...")

        def work():
            try:
                self.finished.emit(self.terrain.get(names, self.progress.emit, lambda: self._stop))
            except Exception as e:               # nothing should get here: say it rather than hang
                self.finished.emit(terrain.Fetched(error=terrain.why(e)))

        threading.Thread(target=work, name="terrain-get", daemon=True).start()

    def _progress(self, done: int, total: int, name: str, got: int, size: int) -> None:
        if not self.busy or not name:
            return
        said = f"Fetching square {done + 1} of {total} ({name})"
        if got:
            said += f": {got / 1e6:.1f}" + (f" of {size / 1e6:.1f} MB" if size else " MB")
        self.status.setText(said + ("  STOPPING..." if self._stop else ""))

    def _done(self, result) -> None:
        self.busy = False
        self.changed = self.changed or bool(result.new or result.sea)
        self.close_btn.setText("CLOSE")
        self.round.setEnabled(True)
        self.reach.setEnabled(True)
        self.status.setText(result.text())
        if result.error:
            self.ctx.error("Terrain: " + result.text())
        elif not result.stopped:
            self.ctx.info(result.text() + " This page now works there with no internet.")
        self._say()
        self.page.terrain_changed()

    def _delete(self) -> None:
        if self.busy or not confirm(self.window(), "Delete all the terrain kept on this computer? It has to be "
                                    "fetched from the internet again before this page can say anything.",
                                    "DELETE", title="TERRAIN"):
            return
        self.terrain.delete()
        self.changed = True
        self.status.setText("All of it deleted.")
        self._say()
        self.page.terrain_changed()

    def reject(self) -> None:
        if self.busy:                            # CANCEL (or Esc) while fetching: stop, and stay to say how it ended
            self._stop = True
            self.status.setText("Stopping...")
            return
        super().reject()


class TerrainPage(QWidget):
    covered = Signal(object, int)                # what the coverage thread found, and which request it was

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.terrain = terrain.shared(ctx)
        self.a_spot: tuple | None = None         # A, when it was tapped (None: A is where the operator is)
        self.b: tuple | None = None
        self.sight: terrain.Sight | None = None
        self.cover: terrain.Coverage | None = None
        self._cover_no = 0                       # the latest coverage asked for
        self._cover_key = None
        self._grid: tuple | None = None          # the coverage as a tint for the map: (grid, its box)
        self._cover_busy = False
        self._last = None                        # what the last look at the radio and the place found
        self._shown_once = False

        self.map = TerrainMap(ctx.colors, ctx.settings.get("theme"), ctx.settings.get("map_style") or "day")
        self.map.on_tap = self._tapped
        self.where = label("", "note")
        self.where.setWordWrap(True)
        self.where.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.where.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.where.setFixedHeight(30)
        self.graph = ProfileGraph(ctx.colors)
        row = QHBoxLayout()
        row.setSpacing(6)
        for text, step in (("-", -1), ("+", 1)):
            b = button(text, on_click=lambda _=False, s=step: self.map.step_zoom(s))
            b.setFixedWidth(48)
            row.addWidget(b)
        self.me_btn = button("ME", on_click=self._show_me)
        self.all_btn = button("ALL", on_click=self.show_all)
        self.get_btn = button("GET TERRAIN", on_click=self.get_terrain)
        for b in (self.me_btn, self.all_btn):
            b.setFixedWidth(58)
            row.addWidget(b)
        row.addWidget(self.get_btn, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.map, 1)
        left.addWidget(self.where)
        left.addWidget(self.graph)
        left.addLayout(row)

        self.profile_btn = button("PROFILE", checkable=True, on_click=lambda: self.set_view("profile"))
        self.cover_btn = button("COVERAGE", checkable=True, on_click=lambda: self.set_view("coverage"))
        views = QHBoxLayout()
        views.setSpacing(6)
        views.addWidget(self.profile_btn)
        views.addWidget(self.cover_btn)
        self.move_a = button("MOVE A", checkable=True, on_click=lambda: self._arm("a"))
        self.move_b = button("MOVE B", checkable=True, on_click=lambda: self._arm("b"))
        self.a_me = button("A = ME", on_click=self._a_is_me)
        moves = QHBoxLayout()
        moves.setSpacing(6)
        for b in (self.move_a, self.move_b, self.a_me):
            moves.addWidget(b)
        self.ant_a, self.ant_b = TouchCombo(), TouchCombo()
        for combo, key in ((self.ant_a, "terrain_ant_a_ft"), (self.ant_b, "terrain_ant_b_ft")):
            for ft in FEET:
                combo.addItem(f"{ft} ft ({ft * 0.3048:.1f} m)" if ft < 30 else f"{ft} ft ({ft * 0.3048:.0f} m)", ft)
            if not combo.select_data(int(setting(ctx, key))):
                combo.select_data(DEFAULTS[key])
            combo.activated.connect(lambda _i, c=combo, k=key: self._antenna(c, k))
        masts = QHBoxLayout()
        masts.setSpacing(6)
        self.ant_b_caption = "ANTENNA AT B"
        masts.addLayout(field("ANTENNA AT A", self.ant_a), 1)
        self.ant_b_field = field(self.ant_b_caption, self.ant_b)
        masts.addLayout(self.ant_b_field, 1)
        self.freq = TouchCombo()
        self.freq.activated.connect(self._freq_chosen)
        self.freq_box = QWidget()
        box = field("FREQUENCY (FOR THE FRESNEL ZONE)", self.freq)
        box.setContentsMargins(0, 0, 0, 0)
        self.freq_box.setLayout(box)
        self.radius = TouchCombo()
        for km in COVER_KM:
            self.radius.addItem(km_text(km), km)
        if not self.radius.select_data(int(setting(ctx, "terrain_cover_km"))):
            self.radius.select_data(DEFAULTS["terrain_cover_km"])
        self.radius.activated.connect(self._radius_chosen)
        self.radius_box = QWidget()
        box = field("COVERAGE OUT TO", self.radius)
        box.setContentsMargins(0, 0, 0, 0)
        self.radius_box.setLayout(box)
        self.text = label("")
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.text.setMinimumHeight(40)
        self.caveat = label(terrain.CAVEAT, "note")
        self.caveat.setWordWrap(True)
        self.caveat.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.caveat.setFixedHeight(48)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addLayout(views)
        right.addLayout(moves)
        right.addLayout(masts)
        right.addWidget(self.freq_box)
        right.addWidget(self.radius_box)
        right.addWidget(self.text, 1)
        right.addWidget(self.caveat)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(270)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)

        self.view = "coverage" if setting(ctx, "terrain_view") == "coverage" else "profile"
        self.armed = "a" if self.view == "coverage" else "b"
        self.covered.connect(self._covered)
        ctx.settingsChanged.connect(self._setting)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._fill_freq()
        self._show_view()
        self.refresh()

    # ---- where things are -------------------------------------------------------------------------
    def my_place(self):
        """(lat, lon, where that came from) of this station, as the MAP page reckons it and in its
        order: the GPS receiver, else the spot tapped on the MAP page, else the middle of the
        grid square. None if none of them is known."""
        fix = getattr(self.ctx.time, "gps_fix", None)
        if fix is not None:
            return fix[0], fix[1], "the GPS receiver"
        spot = self.ctx.settings.get("aprs_spot")
        if isinstance(spot, (list, tuple)) and len(spot) == 2:
            return float(spot[0]), float(spot[1]), "your spot on the MAP page"
        obs = self.ctx.observer()
        if obs is not None:
            return obs.lat, obs.lon, "the middle of your grid square (rough)"
        return None

    def a(self) -> tuple | None:
        if self.a_spot is not None:
            return self.a_spot
        me = self.my_place()
        return None if me is None else (me[0], me[1])

    def place_of(self, key: str) -> tuple | None:
        """"me", "a" or "b" as (lat, lon); None when that is not known or not set."""
        if key == "me":
            me = self.my_place()
            return None if me is None else (me[0], me[1])
        if key == "a":
            return self.a_spot                   # only when it is somewhere other than "me"
        return self.b if key == "b" else None

    # ---- the choices ------------------------------------------------------------------------------
    def freq_hz(self) -> float:
        """The frequency the Fresnel zone is reckoned at."""
        choice = self.freq.currentData()
        rig = self.ctx.rig
        if choice == "radio":
            return float(rig.state.freq) if rig.connected and rig.state.freq else float(NO_RADIO_HZ)
        return float(choice or NO_RADIO_HZ)

    def _radio_hz(self) -> int:
        rig = self.ctx.rig
        return int(rig.state.freq) if rig.connected and rig.state.freq else 0

    def _fill_freq(self) -> None:
        """The frequency box: the radio's own first while one is connected, then the bands."""
        want = setting(self.ctx, "terrain_freq")
        hz = self._radio_hz()
        self.freq.blockSignals(True)
        self.freq.clear()
        if hz:
            self.freq.addItem(f"THE RADIO'S: {hz / 1e6:.4f} MHz", "radio")
        for text, band in BANDS:
            self.freq.addItem(text, band)
        if not (want == "radio" and hz and self.freq.select_data("radio")):
            if not isinstance(want, (int, float)) or not self.freq.select_data(int(want)):
                self.freq.select_data(NO_RADIO_HZ)
        self.freq.blockSignals(False)

    def _freq_chosen(self, _index: int) -> None:
        self.ctx.settings.set("terrain_freq", self.freq.currentData())
        self.work_out()

    def _antenna(self, combo, key: str) -> None:
        self.ctx.settings.set(key, int(combo.currentData()))
        self.work_out()

    def _radius_chosen(self, _index: int) -> None:
        self.ctx.settings.set("terrain_cover_km", int(self.radius.currentData()))
        self.work_out()
        self.show_all()

    def heights(self) -> tuple[float, float]:
        """The two antennas, metres above the ground."""
        return int(self.ant_a.currentData()) * 0.3048, int(self.ant_b.currentData()) * 0.3048

    def set_view(self, view: str) -> None:
        self.view = "coverage" if view == "coverage" else "profile"
        self.ctx.settings.set("terrain_view", self.view)
        self.armed = "a" if self.view == "coverage" else "b"
        self._show_view()
        self.work_out()
        if self.view == "coverage" and self.a() is not None:
            self.show_all()

    def _arm(self, which: str) -> None:
        self.armed = which
        self._show_view()
        self.ctx.info(f"Now tap the map where {which.upper()} is to be. Zoom in first to be exact.")

    def _show_view(self) -> None:
        cover = self.view == "coverage"
        for b, on in ((self.profile_btn, not cover), (self.cover_btn, cover), (self.move_a, self.armed == "a"),
                      (self.move_b, self.armed == "b")):
            b.setChecked(on)
        self.move_b.setEnabled(not cover)
        self.graph.setVisible(not cover)
        self.freq_box.setVisible(not cover)
        self.radius_box.setVisible(cover)
        self.ant_b_field.itemAt(0).widget().setText("THE OTHER STATION'S" if cover else "ANTENNA AT B")

    def _a_is_me(self) -> None:
        if self.my_place() is None:
            self.ctx.error("Where you are is not known: no GPS receiver, no spot tapped on the MAP page, no grid "
                           "square in SETUP. Tap MOVE A, then the map.")
            return
        self.a_spot = None
        self.work_out()
        self.show_all()

    def _tapped(self, lat: float, lon: float) -> None:
        if self.armed == "a" or self.view == "coverage":
            self.a_spot = (lat, lon)
            if self.view == "profile":           # A is put: the next tap is B again
                self.armed = "b"
                self._show_view()
        else:
            self.b = (lat, lon)
        self.work_out()

    # ---- showing ----------------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(1000)
        self._fill_freq()
        self.work_out()
        if not self._shown_once:
            self._shown_once = True
            if self.a() is not None:
                self.show_all()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.map.set_colors(self.ctx.colors, self.ctx.settings.get("theme"))
            self.graph.colors = self.ctx.colors
            self.graph.update()
        elif key == "map_style":
            self.map.set_style(self.ctx.settings.get("map_style") or "day")
        elif key in ("grid", "aprs_spot") and self.isVisible():
            self.work_out()

    def _tick(self) -> None:
        """Once a second while the page shows: has the radio moved, or the operator?"""
        me = self.my_place()
        now = (self._radio_hz(), None if me is None else (round(me[0], 5), round(me[1], 5)))
        if now == self._last:
            return
        radio_changed = self._last is None or now[0] != self._last[0]
        self._last = now
        if radio_changed:
            self._fill_freq()
        self.work_out()

    def _show_me(self) -> None:
        me = self.my_place()
        if me is None:
            self.ctx.error("Where you are is not known: no GPS receiver, no spot tapped on the MAP page, no grid "
                           "square in SETUP.")
        else:
            self.map.view(me[0], me[1], max(self.map.zoom, 10))

    def show_all(self) -> None:
        """A, B and the coverage circle all in view."""
        a = self.a()
        pts = [q for q in (a, self.b if self.view == "profile" else None) if q is not None]
        if self.view == "coverage" and a is not None:
            lats, lons = terrain.ahead(a, np.array([0.0, 90.0, 180.0, 270.0]), float(self.radius.currentData()) * 1000.0)
            pts += [(float(la), float(lo)) for la, lo in zip(lats, lons)]
        if pts:
            self.map.fit(pts)
            if len(pts) == 1:
                self.map.view(pts[0][0], pts[0][1], 10)

    def get_terrain(self) -> None:
        dlg = TerrainDialog(self.window(), self)
        dlg.exec()

    def terrain_changed(self) -> None:
        """Squares were fetched or deleted: what was worked out is stale."""
        self._cover_key = None
        self.work_out()

    # ---- working it out ---------------------------------------------------------------------------
    def refresh(self) -> None:
        """Everything on the page from what is known now (nothing is worked out here)."""
        a, me = self.a(), self.my_place()
        cover = self.view == "coverage"
        self.map.home = None if me is None else (me[0], me[1])
        self.map.home_label = "" if self.a_spot is None else "YOU"
        self.map.a, self.map.b, self.map.a_is_me = a, self.b, self.a_spot is None
        self.map.sight = None if cover else self.sight
        if not cover or self.cover is None or self._grid is None:
            if self.map.cover is not None:
                self.map.set_cover(None)
        elif self.map.cover is not self.cover:
            self.map.set_cover(self.cover, *self._grid)
        if a is None:
            where = "A is not set: where you are is not known. Tap MOVE A, then the map."
        elif self.a_spot is None:
            where = f"A {terrain.place_text(*a)} = YOU, from {me[2]}."
        else:
            where = f"A {terrain.place_text(*a)}, where you tapped."
        if not cover:
            where += f"   B {terrain.place_text(*self.b)}." if self.b is not None else "   B: tap the map."
        self.where.setText(where)
        held = bool(self.terrain.held())
        nothing = "No terrain is held on this computer yet: tap GET TERRAIN (it needs the internet, once). "
        if cover:
            self.graph.show_sight(None)
            if a is None:
                self.text.setText("Tap the map where the antenna stands: that is A, and what it can see is tinted.")
            elif self._cover_busy:
                self.text.setText("Working out what A can see...")
            elif self.cover is not None:
                self.text.setText(("" if held else nothing) + self.cover.text())
            else:
                self.text.setText(nothing if not held else "")
        else:
            if a is None or self.b is None or self.sight is None:
                hint = "Tap the map where the other station is: that is B. A is where you are until you move it."
                self.graph.show_sight(None, hint if a is not None else "Tap MOVE A, then the map, to say where A is.")
                self.text.setText(("" if held else nothing) + (hint if a is not None else
                                                                 "Where you are is not known. Tap MOVE A, then the map."))
            else:
                self.graph.show_sight(self.sight)
                self.text.setText(("" if held else nothing) + self.sight.verdict())
        self.map.update()

    def work_out(self) -> None:
        """The sight line from A to B, or what A can see, afresh; then the page."""
        a = self.a()
        mast_a, mast_b = self.heights()
        if self.view == "coverage":
            self.sight = None
            if a is None:
                self.cover = None
            else:
                self._ask_cover(a, mast_a, mast_b)
        else:
            self.sight = None
            if a is not None and self.b is not None:
                self.sight = self.terrain.line_of_sight(a, mast_a, self.b, mast_b, self.freq_hz())
        self.refresh()

    def _ask_cover(self, a, mast_a: float, mast_b: float) -> None:
        km = float(self.radius.currentData())
        key = (round(a[0], 6), round(a[1], 6), mast_a, mast_b, km)
        if key == self._cover_key:
            return
        self._cover_key = key
        self._cover_no += 1
        self._cover_busy = True
        number, source = self._cover_no, self.terrain

        def work():
            try:
                cover = source.coverage(a, mast_a, km, mast_b)
                self.covered.emit((cover,) + tint_grid(cover), number)
            except Exception as e:
                self.covered.emit(e, number)

        threading.Thread(target=work, name="terrain-coverage", daemon=True).start()

    def _covered(self, result, number: int) -> None:
        if number != self._cover_no:
            return                               # something was changed meanwhile: a newer one is on its way
        self._cover_busy = False
        if isinstance(result, Exception):
            self.cover = None
            self._cover_key = None
            self.ctx.error(f"The coverage could not be worked out: {result}")
        else:
            self.cover, grid, box = result
            self._grid = (grid, box)
        self.refresh()
