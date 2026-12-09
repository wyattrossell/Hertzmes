"""WSPR page (behind MORE): weak beacons, on a map.

WSPR stations send their callsign, locator and power in a two-minute transmission a few hertz
wide; everybody listening reports what was heard. Left running, it shows how far an antenna
reaches on each band. This page is three things:

  the map      every spot in view: the stations as dots, and (LINES) the great-circle path of
               each spot between transmitter and receiver, coloured by band. A time filter and
               a band filter; a tap on a station says what is known about it
  RECEIVE      the radio's sound cut into two-minute slots by the station clock, each decoded
               on a thread of its own as it ends; what was heard goes on the map. It keeps
               running while other pages are shown
  BEACON       this station's own callsign, locator and power, sent in a share of the slots
               through the DIGI page's transmit routine (so the radio is keyed by RigManager and
               the transmit watchdog applies). Off at every start

Spots also come from the internet (wsprspots.py: who hears me, band activity), only while the
operator has switched each on in OPTIONS and only while this page shows.

The seams a check drives: `clock` (the station clock), `heard(block)` with `take_engine` False
(the sound), `codec` (wspr.py or a stand-in), `fetch` (the internet), `schedule.rng`.
"""

from __future__ import annotations

import math
import random
import re
import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QListWidget, QListWidgetItem, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import basemap, timesync, wsprspots
from ..dsp import FS
from ..rig import Mode
from ..wsprspots import ACTIVITY, HEARD, HEARS_ME, SLOT_S
from .pages_grid import BAND_COLORS
from .streetmap import StreetMap
from .time_ui import SOURCE_NAMES
from .widgets import TouchCombo, button, confirm, field, label, touch_scroll

HOLDER = "wspr"                  # this page's name with Ctx.hold_audio
WINDOWS = ((900, "15 MIN"), (3600, "1 HOUR"), (6 * 3600, "6 HOURS"), (24 * 3600, "24 HOURS"))
SHARES = ((10, "1 SLOT IN 10"), (20, "1 SLOT IN 5"), (25, "1 SLOT IN 4"), (33, "1 SLOT IN 3"), (50, "EVERY OTHER SLOT"))
TX_S = 110.6                     # a transmission: 162 symbols of 8192 / 12000 s
START_S = 1.0                    # the tones begin this long after the even minute
LEAD_S = 0.25                    # the radio is keyed this long before them
PLAN_S = 4.0                     # the next slot is decided on this long before it begins
LATE_S = 10.0                    # a slot whose recording began later than this is not decoded
WATCHDOG_S = 115                 # the transmit watchdog must allow at least this (111 s, the lead and a margin)
TONE_LO, TONE_HI = 1420, 1580    # where in the 1400 to 1600 Hz of a WSPR segment this station's tones may fall
MAX_LINES = 500                  # lines drawn at once (the newest)
LINE_ALPHA = 150
LINE_ALPHA_NIGHT = 95            # red lines on a black map are bright enough at that
HEADER = " dB DR CALL     GRID dBm    km"        # over the rows of the decode list
DEFAULTS = {"wspr_time": 3600, "wspr_band_filter": "", "wspr_lines": True, "wspr_hears_me": False,
            "wspr_net": False, "wspr_tx_pct": 20, "wspr_dbm": 37, "wspr_band": "20 m"}


def setting(ctx, key: str):
    """A stored setting of this page, or its default (they are not in config.py's table)."""
    value = ctx.settings.get(key)
    return DEFAULTS[key] if value is None else value


def store(ctx) -> wsprspots.Store:
    """The one store of spots, made (and read from the data folder) at first use."""
    st = getattr(ctx, "wspr_spots", None)
    if st is None:
        st = ctx.wspr_spots = wsprspots.Store()
        st.load(timesync.now())
    return st


def age_text(seconds: float) -> str:
    s = int(max(0.0, seconds))
    if s < 120:
        return "under 2 min"
    return f"{s // 60} min" if s < 5400 else f"{s / 3600:.0f} h"


def km_text(km: float) -> str:
    return f"{km:,.0f} km ({km * 0.621371:,.0f} mi)"


def _band_key(name: str) -> str:
    """"160m" or "160 m" -> "160 m", the way bands are written on this page."""
    return re.sub(r"^\s*(\d+)\s*(c?m)\s*$", r"\1 \2", str(name))


class Dot:
    """A station on the map (the street map picks what is tapped by key, lat and lon)."""
    __slots__ = ("key", "lat", "lon", "band", "mine")

    def __init__(self, key, lat, lon, band, mine):
        self.key, self.lat, self.lon, self.band, self.mine = key, lat, lon, band, mine


class SpotMap(StreetMap):
    """The colour street map, seen from far off, with the spots drawn over it."""

    def __init__(self, colors: dict, theme: str = "", style: str = "day"):
        super().__init__(colors, theme, style)
        self.lines_on = True
        self._lines: dict = {}               # band -> [(points in world coordinates, their box, tx, rx)]
        self.line_count = 0
        self.last_overlay_ms = 0.0

    # ---- the whole world in view -------------------------------------------------------------------
    # The street map's lowest step draws the world 512 pixels wide, wider than this map is on a
    # small screen, so a path over the Pacific would always be cut off at one end. Here the lowest
    # step is a little lower when need be: the world exactly as wide as the map.
    def _world_zoom(self) -> float:
        return min(float(basemap.MIN_ZOOM), math.log2(max(64, self.width()) / 256.0))

    def view(self, lat: float, lon: float, zoom: int | None = None) -> None:
        super().view(lat, lon, zoom)
        if self.zoom <= basemap.MIN_ZOOM:
            self.zoom = self._world_zoom()
            self._clamp()
            self.update()

    def step_zoom(self, direction: int, at=None) -> None:
        if self.zoom < basemap.MIN_ZOOM:
            if direction <= 0:
                return
            self.zoom = basemap.MIN_ZOOM         # from the whole world, one step in is the street map's second step
        super().step_zoom(direction, at)

    def resizeEvent(self, e):
        if self.zoom <= basemap.MIN_ZOOM:
            self.zoom = self._world_zoom()
        super().resizeEvent(e)

    def band_color(self, band: str) -> QColor:
        if self.theme == "night":                # red only: keep the operator's night vision
            return QColor(self.pal["home"])
        return QColor(BAND_COLORS.get(band.replace(" ", ""), BAND_COLORS[""]))

    def show_spots(self, lines: list, stations: dict, me: str) -> None:
        """`lines`: one spot for each path to draw; `stations`: callsign -> wsprspots.Station."""
        self.tracks = [Dot(st.call, st.lat, st.lon, st.band, st.call == me)
                       for st in stations.values() if st.lat is not None]
        self._lines, self.line_count = {}, 0
        for s in lines[:MAX_LINES]:
            way = wsprspots.great_circle(s.tx_lat, s.tx_lon, s.rx_lat, s.rx_lon)
            for piece in wsprspots.split_date_line(way):
                poly = QPolygonF([QPointF(*basemap.to_world(la, lo)) for la, lo in piece])
                self._lines.setdefault(s.band, []).append((poly, poly.boundingRect(), s.tx, s.rx))
            self.line_count += 1
        self.update()

    def bands_shown(self) -> list:
        names = set(self._lines) if self.lines_on else set()
        names |= {t.band for t in self.tracks}
        return sorted((b for b in names if b), key=lambda b: (wsprspots.BAND_ORDER.get(b, 99), b))

    def _overlay(self, p: QPainter) -> None:
        t0 = time.perf_counter()
        c = self.pal
        w, h = self.width(), self.height()
        p.setRenderHint(QPainter.Antialiasing, True)
        if self.lines_on and self._lines:
            # In the map's own coordinates, with a pen exactly one pixel wide: that is the way Qt
            # draws a great many lines quickly. Thin and half see-through, so the map stays readable.
            s = self.scale()
            cx, cy = self._centre_world()
            x0, y0, x1, y1 = cx - w / 2 / s, cy - h / 2 / s, cx + w / 2 / s, cy + h / 2 / s
            p.save()
            p.setTransform(QTransform(s, 0, 0, s, w / 2 - cx * s, h / 2 - cy * s), True)
            p.setBrush(Qt.NoBrush)
            chosen = []
            for band, polys in self._lines.items():
                colour = self.band_color(band)
                colour.setAlpha(LINE_ALPHA_NIGHT if self.theme == "night" else LINE_ALPHA)
                pen = QPen(colour, 1.0)
                pen.setCosmetic(True)
                p.setPen(pen)
                for poly, box, tx, rx in polys:
                    if box.right() < x0 or box.left() > x1 or box.bottom() < y0 or box.top() > y1:
                        continue
                    if self.chosen and self.chosen in (tx, rx):
                        chosen.append(poly)
                    else:
                        p.drawPolyline(poly)
            if chosen:                               # the paths of the station tapped stand out
                for colour, width in ((c["halo"], 4.0), (c["home"], 2.0)):
                    pen = QPen(QColor(colour), width)
                    pen.setCosmetic(True)
                    p.setPen(pen)
                    for poly in chosen:
                        p.drawPolyline(poly)
            p.restore()
        # the stations
        area = QRectF(self.rect()).adjusted(-8, -8, 8, 8)
        seen = [(t, self.xy(t.lat, t.lon)) for t in self.tracks]
        seen = [(t, q) for t, q in seen if area.contains(q)]
        names = len(seen) <= 40
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        halo = QPen(QColor(c["halo"]), 1.4)
        for t, q in seen:
            if t.mine:
                continue                             # the diamond drawn below is this station
            picked = t.key == self.chosen
            p.setPen(QPen(QColor(c["home"]), 3) if picked else halo)
            p.setBrush(self.band_color(t.band))
            p.drawEllipse(q, 5.5 if picked else 4.0, 5.5 if picked else 4.0)
            if names or picked:
                p.setFont(font)
                tw = p.fontMetrics().horizontalAdvance(t.key)
                x = q.x() + 8 if q.x() + 10 + tw <= w else q.x() - 8 - tw      # at the right-hand edge: to the left of it
                self._text(p, x, q.y() + 4, t.key, font, c["text"], c["halo"])
        super()._overlay(p)                          # the scale, and this station
        # which colour is which band
        bands = self.bands_shown()
        if bands and self.theme != "night":
            small = QFont("Segoe UI")
            small.setPixelSize(11)
            p.setFont(small)
            fm = p.fontMetrics()
            x, y = 6.0, 6.0
            back = QColor(c["halo"])
            back.setAlpha(200)
            p.setPen(Qt.NoPen)
            p.setBrush(back)
            p.drawRect(QRectF(x - 3, y - 3, sum(fm.horizontalAdvance(b) + 22 for b in bands) + 4, 18))
            for b in bands:
                p.fillRect(QRectF(x, y + 1, 10, 10), self.band_color(b))
                p.setPen(QColor(c["text"]))
                p.drawText(QRectF(x + 13, y - 2, 80, 16), Qt.AlignLeft | Qt.AlignVCenter, b)
                x += fm.horizontalAdvance(b) + 22
        self.last_overlay_ms = (time.perf_counter() - t0) * 1000


class BandDialog(QDialog):
    """The WSPR frequencies, a button each: a tap tunes the radio there."""

    def __init__(self, parent, dials: dict, on_now: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.choice = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(label("TUNE THE RADIO TO A WSPR FREQUENCY", "title"))
        note = label("Upper sideband (the radio's data mode where it has one). WSPR signals are 1400 to 1600 Hz "
                     "above the frequency shown.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.buttons = {}
        for i, (name, hz) in enumerate(dials.items()):
            b = button(f"{name}\n{hz / 1e6:.4f}", "primary" if name == on_now else "")
            b.setMinimumHeight(48)
            b.clicked.connect(lambda _=False, n=name: self._take(n))
            grid.addWidget(b, i // 4, i % 4)
            self.buttons[name] = b
        lay.addLayout(grid)
        lay.addWidget(button("CANCEL", on_click=self.reject))
        self.setMinimumWidth(460)

    def _take(self, name: str) -> None:
        self.choice = name
        self.accept()


class WsprOptions(QDialog):
    """Power, how often the beacon sends, and the two switches for spots from the internet."""

    def __init__(self, page):
        super().__init__(page, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, ctx = page, page.ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("WSPR OPTIONS", "title"))
        self.power = TouchCombo()
        for dbm in page.powers():
            self.power.addItem(wsprspots.power_text(dbm), dbm)
        self.power.select_data(int(setting(ctx, "wspr_dbm")))
        self.power.currentIndexChanged.connect(lambda _i: ctx.set("wspr_dbm", int(self.power.currentData())))
        self.share = TouchCombo()
        for pct, text in SHARES:
            self.share.addItem(f"{text} ({pct}%)", pct)
        if not self.share.select_data(int(setting(ctx, "wspr_tx_pct"))):
            self.share.addItem(f"{int(setting(ctx, 'wspr_tx_pct'))}% OF THE SLOTS", int(setting(ctx, "wspr_tx_pct")))
            self.share.setCurrentIndex(self.share.count() - 1)
        self.share.currentIndexChanged.connect(lambda _i: ctx.set("wspr_tx_pct", int(self.share.currentData())))
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addLayout(field("POWER YOUR RADIO REALLY PUTS OUT", self.power), 1)
        row.addLayout(field("BEACON SENDS IN", self.share), 1)
        lay.addLayout(row)
        note = label("BEACON sends your callsign, your four-character grid square and this power, for 111 seconds "
                     "at a time. Set the power to what the radio is set to: others work out how well the band is "
                     "open from it.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.net_btn = button("", checkable=True)
        self.net_btn.setChecked(bool(setting(ctx, "wspr_net")))
        self.net_btn.toggled.connect(self._net)
        self.net_note = label("Fetches the newest spots between any stations on one band from the public database "
                              "wspr.live, every few minutes while this page shows. Nothing about you is sent.", "note")
        self.net_note.setWordWrap(True)
        self.me_btn = button("", checkable=True)
        self.me_btn.setChecked(bool(setting(ctx, "wspr_hears_me")))
        self.me_btn.toggled.connect(self._me)
        self.me_note = label("Asks wspr.live which stations heard YOUR beacon. The question holds your callsign, "
                             "and nothing else about you.", "note")
        self.me_note.setWordWrap(True)
        for b, n in ((self.net_btn, self.net_note), (self.me_btn, self.me_note)):
            two = QHBoxLayout()
            two.setSpacing(10)
            b.setFixedWidth(250)
            two.addWidget(b)
            two.addWidget(n, 1)
            lay.addLayout(two)
        self.close_btn = button("CLOSE", "primary", on_click=self.accept)
        self.close_btn.setDefault(True)              # Enter closes it, Esc too
        lay.addWidget(self.close_btn)
        self.setMinimumWidth(min(640, page.window().width() - 60))
        self._words()

    def _words(self) -> None:
        self.net_btn.setText("BAND ACTIVITY: " + ("ON" if self.net_btn.isChecked() else "OFF"))
        self.me_btn.setText("WHO HEARS ME: " + ("ON" if self.me_btn.isChecked() else "OFF"))

    def _net(self, on: bool) -> None:
        self.page.ctx.set("wspr_net", bool(on))
        self._words()

    def _me(self, on: bool) -> None:
        ctx = self.page.ctx
        if on and not bool(setting(ctx, "wspr_hears_me")):
            call = (ctx.settings.get("callsign") or "").upper()
            if not call:
                ctx.error("Set your callsign in SETUP > STATION first: it is what is asked about.")
                self.me_btn.setChecked(False)
                return
            if not confirm(self, f"This sends your callsign, {call}, to the public spot database wspr.live "
                                 "(run by volunteers) every few minutes while the WSPR page shows, to ask which "
                                 "stations heard you. Nothing else about you is sent. It stays on until you switch "
                                 "it off here.", yes="SWITCH ON", danger=False, title="WHO HEARS ME", width=440):
                self.me_btn.setChecked(False)
                return
        ctx.set("wspr_hears_me", bool(on))
        self._words()


class WsprPage(QWidget):
    _slot = Signal(float, object, float)         # a slot of sound is ready (from the sound engine's thread)
    _decoded = Signal(float, int, object)        # its decodes, or the exception (from the decoding thread)
    _fetched = Signal(str, object)               # spots from the internet, or the exception (from its thread)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.spots = store(ctx)
        # ---- the seams ----
        self.clock = timesync.now                # the station clock
        self.take_engine = True                  # False: a check feeds the sound through heard() itself
        self.codec = None                        # wspr.py, found at first use; a check may put a stand-in here
        self.fetch = wsprspots.fetch_text        # how the internet is asked (a stand-in in checks)
        self.schedule = wsprspots.Schedule()     # which slots the beacon takes
        self.recorder = wsprspots.SlotRecorder(lambda: self.clock(), self._slot.emit, rate=FS)
        self.pace = {ACTIVITY: wsprspots.Pacer(), HEARS_ME: wsprspots.Pacer()}
        self.dials = self._dials()               # band -> dial frequency, for the band buttons
        self.tone_hz = float(random.Random().randint(TONE_LO, TONE_HI))     # this station's tones, picked once a session

        self._rx = False
        self._holding = False
        self._decoding = False
        self._net_busy = False
        self._net_words = ""
        self._net_told: set = set()
        self._tx_slots: list = []                # the slots this station transmitted in: they are not decoded
        self._tx_slot: float | None = None       # the slot the beacon will transmit in next
        self._tx_samples = None
        self._tx_end = 0.0                       # by the station clock, when the transmission in hand is over
        self._planned: float | None = None
        self._first_tx = False                   # the first slot after BEACON is switched on is always taken
        self._retuned: set = set()               # slots during which the radio was moved
        self._dial_seen = (None, 0)
        self._last_second = 0
        self._shown = None                       # what the map was last drawn from
        self._rows: list = []                    # the callsigns of the decode list's rows
        self.sent = 0                            # transmissions made this session
        self.stations: dict = {}                 # callsign -> what the spots in view say about it
        self._filled = False                     # the band list has been filled once
        self.last_decodes: list = []
        self.count_text = ""

        # ---- the map and what goes under it ----
        self.map = SpotMap(ctx.colors, ctx.settings.get("theme"), ctx.settings.get("map_style") or "day")
        self.map.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.map.lines_on = bool(setting(ctx, "wspr_lines"))
        self.map.on_pick = self._picked
        self.count = label("", "note")
        self.count.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)       # long words never widen the window
        row = QHBoxLayout()
        row.setSpacing(6)
        self.zoom_btns = []
        for text, step in (("-", -1), ("+", 1)):
            b = button(text, on_click=lambda _=False, s=step: self.map.step_zoom(s))
            b.setFixedWidth(44)
            row.addWidget(b)
            self.zoom_btns.append(b)
        self.all_btn = button("ALL", on_click=self.fit)
        self.all_btn.setFixedWidth(44)
        row.addWidget(self.all_btn)
        self.lines_btn = button("LINES", checkable=True)
        self.lines_btn.setChecked(self.map.lines_on)
        self.lines_btn.setFixedWidth(58)
        self.lines_btn.toggled.connect(self._lines_toggled)
        row.addWidget(self.lines_btn)
        self.time_box = TouchCombo()
        for seconds, text in WINDOWS:
            self.time_box.addItem(text, seconds)
        if not self.time_box.select_data(int(setting(ctx, "wspr_time"))):
            self.time_box.select_data(3600)
        self.time_box.currentIndexChanged.connect(self._time_chosen)
        row.addWidget(self.time_box)
        self.band_box = TouchCombo()
        self.band_box.addItem("ALL BANDS", "")
        self.band_box.currentIndexChanged.connect(self._band_chosen)
        row.addWidget(self.band_box, 1)
        self.time_box.setFixedWidth(116)         # "24 HOURS" can be read in it
        self.band_box.setMinimumWidth(100)       # narrower than its longest entry if need be: the window must not grow
        left = QVBoxLayout()
        left.setSpacing(4)
        left.addWidget(self.map, 1)
        left.addWidget(self.count)
        left.addLayout(row)

        # ---- the side: the switches, what was decoded, the station tapped ----
        self.rx_btn = button("RECEIVE", checkable=True)          # off at every start
        self.rx_btn.toggled.connect(self._rx_toggled)
        self.beacon_btn = button("BEACON", checkable=True)       # off at every start: a transmission is switched on
        self.beacon_btn.toggled.connect(self._beacon_toggled)
        self.band_btn = button("BAND", on_click=self.choose_band)
        self.opt_btn = button("OPTIONS", on_click=self.options)
        self.status = label("", "note")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignTop)
        self.status.setFixedHeight(64)
        self.heard_cap = label("DECODED HERE: NOTHING YET", "caption")
        self.heard_cap.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.list = QListWidget()
        self.list.setObjectName("decodes")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        touch_scroll(self.list)
        self.list.itemClicked.connect(self._row_tapped)
        self.info = label("Tap a station on the map to see what is known about it.", "note")
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignTop)
        self.info.setFixedHeight(78)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        for a, b in ((self.rx_btn, self.beacon_btn), (self.band_btn, self.opt_btn)):
            two = QHBoxLayout()
            two.setSpacing(6)
            two.addWidget(a, 1)
            two.addWidget(b, 1)
            right.addLayout(two)
        right.addWidget(self.status)
        right.addWidget(self.heard_cap)
        right.addWidget(self.list, 1)
        right.addWidget(self.info)
        side = QWidget()
        side.setLayout(right)
        side.setFixedWidth(254)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(side)

        self.beat = QTimer(self)                 # ten times a second while anything here is going on
        self.beat.setInterval(100)
        self.beat.timeout.connect(self._tick)
        self._slot.connect(self._slot_ready)
        self._decoded.connect(self._decode_done)
        self._fetched.connect(self._fetch_done)
        ctx.audio.monitors.append(self._engine_heard)
        ctx.rig.connectionChanged.connect(lambda *_: QTimer.singleShot(0, self._radio_changed))
        ctx.rig.stateChanged.connect(self._rig_state)
        ctx.settingsChanged.connect(self._setting)
        ctx.nicknamesChanged.connect(lambda: self._picked(self.map.chosen) if self.map.chosen else None)
        self._fitted = False
        self._band_words()

    # ---- what this copy of the program has ---------------------------------------------------------
    def _codec(self):
        """wspr.py (the coder and decoder), or None if this copy of the program has none."""
        if self.codec is None:
            try:
                from .. import wspr
            except ImportError:
                return None
            self.codec = wspr
        return self.codec

    def _dials(self) -> dict:
        try:
            from .. import wspr

            table = {_band_key(name): int(hz) for name, hz in wspr.BANDS.items()}
        except (ImportError, AttributeError):
            table = {name: hz for name, _n, hz in wsprspots.BANDS if 1_000_000 < hz < 200_000_000 and name != "4 m"}
        return dict(sorted(table.items(), key=lambda kv: kv[1]))

    def powers(self) -> tuple:
        codec = self._codec()
        return tuple(getattr(codec, "POWERS", ())) or (0, 3, 7, 10, 13, 17, 20, 23, 27, 30, 33, 37, 40, 43, 47, 50,
                                                       53, 57, 60)

    # ---- this station ------------------------------------------------------------------------------
    def my_call(self) -> str:
        return (self.ctx.settings.get("callsign") or "").strip().upper()

    def my_grid(self) -> str:
        return (self.ctx.settings.get("grid") or "").strip()

    def my_place(self):
        fix = getattr(self.ctx.time, "gps_fix", None)
        if fix is not None:
            return float(fix[0]), float(fix[1])
        obs = self.ctx.observer()
        return (obs.lat, obs.lon) if obs is not None else None

    def radio_band(self) -> str:
        """The WSPR band the radio is on just now ("" when it is on none, or there is no radio)."""
        rig = self.ctx.rig
        return wsprspots.on_dial(int(rig.state.freq or 0), self.dials) if rig.connected else ""

    def _sideband_ok(self) -> bool:
        mode = self.ctx.rig.state.mode
        return mode in (Mode.USB, Mode.DATA_U)

    # ---- showing -----------------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._home()
        if not self._fitted:
            self._fitted = True
            place = self.my_place()
            self.map.view(20.0, place[1] if place else 0.0, basemap.MIN_ZOOM)
        self.beat.start()
        self.refresh(force=True)
        self._status()

    def hideEvent(self, e):
        if not (self._rx or self.beacon_btn.isChecked()):
            self.beat.stop()                     # nothing here is running: RECEIVE and BEACON carry on when they are
        super().hideEvent(e)

    def _home(self) -> None:
        self.map.home = self.my_place()
        self.map.home_label = self.my_call()
        self.map.update()

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.map.set_colors(self.ctx.colors, self.ctx.settings.get("theme"))
        elif key == "map_style":
            self.map.set_style(self.ctx.settings.get("map_style") or "day")
        elif key in ("callsign", "grid"):
            self._home()
            self.refresh(force=True)
        elif key in ("wspr_net", "wspr_hears_me"):
            self._net_told.clear()
            self._net_words = ""
            self._status()

    # ---- the map's buttons -------------------------------------------------------------------------
    def age(self) -> int:
        return int(self.time_box.currentData() or 3600)

    def band_filter(self) -> str:
        return self.band_box.currentData() or ""

    def _lines_toggled(self, on: bool) -> None:
        self.ctx.set("wspr_lines", bool(on))
        self.map.lines_on = bool(on)
        self.map.update()
        self.refresh(force=True)

    def _time_chosen(self, _i: int) -> None:
        self.ctx.set("wspr_time", self.age())
        self.refresh(force=True)

    def _band_chosen(self, _i: int) -> None:
        self.ctx.set("wspr_band_filter", self.band_filter())
        self.refresh(force=True)

    def fit(self) -> None:
        """ALL: every station showing in view (the whole world when there are none)."""
        points = [(t.lat, t.lon) for t in self.map.tracks]
        if self.map.home is not None:
            points.append(self.map.home)
        if len(points) < 2:
            place = self.my_place()
            self.map.view(20.0, place[1] if place else 0.0, basemap.MIN_ZOOM)
        else:
            self.map.fit(points)

    def refresh(self, force: bool = False) -> None:
        """The map, the band list and the count line, from the spots as they stand."""
        now = self.clock()
        age, band = self.age(), self.band_filter()
        key = (self.spots.version, age, band, int(now // 30))
        if not force and key == self._shown:
            return
        self._shown = key
        # the band list: the bands that have spots in this time, and the one chosen whatever it has
        names = self.spots.bands(now, age)
        want = band or (setting(self.ctx, "wspr_band_filter") if not self._filled else "")
        if want and want not in names:
            names.append(want)
            names.sort(key=lambda b: (wsprspots.BAND_ORDER.get(b, 99), b))
        have = [self.band_box.itemData(i) for i in range(1, self.band_box.count())]
        if names != have:
            self.band_box.blockSignals(True)
            while self.band_box.count() > 1:
                self.band_box.removeItem(1)
            for name in names:
                self.band_box.addItem(name, name)
            self.band_box.select_data(want) if want else self.band_box.setCurrentIndex(0)
            self.band_box.blockSignals(False)
            band = self.band_filter()
        self._filled = True
        spots = self.spots.query(now, age, band)
        stations = wsprspots.stations(spots)
        lines = wsprspots.paths(spots)
        self.stations = stations
        self.map.show_spots(lines, stations, self.my_call())
        if self.map.chosen and self.map.chosen not in stations:
            self.map.chosen = ""
            self.info.setText("Tap a station on the map to see what is known about it.")
        elif self.map.chosen:
            self._picked(self.map.chosen)
        if spots:
            text = (f"{len(spots):,} spot{'s' if len(spots) != 1 else ''}, {len(stations):,} stations, newest "
                    f"{age_text(now - spots[0].when)} old")
            if self.map.lines_on and len(lines) > MAX_LINES:
                text += f" (the newest {MAX_LINES} lines drawn)"
        elif len(self.spots):
            text = "No spots in this time or band: try a longer time, or ALL BANDS."
        else:
            text = "No spots yet: RECEIVE hears them; OPTIONS can fetch them from the internet."
        self.count_text = text
        self.count.setText(text)
        self.count.setToolTip(text)

    # ---- a station tapped --------------------------------------------------------------------------
    def _picked(self, key: str) -> None:
        self.map.chosen = key
        self.map.update()
        st = self.stations.get(key)
        if st is None:
            self.info.setText("Tap a station on the map to see what is known about it.")
            return
        name = self.ctx.nicknames.named(st.call)
        mine = st.call == self.my_call()
        words = f"{name}  {st.loc}".strip()
        here = self.my_place()
        if mine:
            words += "  (this station)"
        elif here is not None and st.lat is not None:
            km = wsprspots.distance_km(here[0], here[1], st.lat, st.lon)
            words += f"\n{km_text(km)} from here, bearing {wsprspots.bearing_deg(here[0], here[1], st.lat, st.lon):03.0f}°"
        parts = []
        if st.heard_by:
            parts.append(f"Heard by {len(st.heard_by)}, best {st.best_snr:+d} dB")
        if st.heard:
            parts.append(f"{'Hears' if not st.heard_by else 'hears'} {len(st.heard)}")
        if st.best_km >= 0:
            parts.append(f"farthest {st.best_km:,} km")
        words += "\n" + "; ".join(parts) + f".\nLast on {st.band}, {age_text(self.clock() - st.last)} ago."
        self.info.setText(words)

    def _row_tapped(self, item: QListWidgetItem) -> None:
        row = self.list.row(item)
        if 0 <= row < len(self._rows) and self._rows[row] in self.stations:
            self._picked(self._rows[row])

    # ---- the radio's sound -------------------------------------------------------------------------
    def _wants_sound(self) -> bool:
        return self._rx or self.beacon_btn.isChecked()

    def _see_to_sound(self) -> None:
        """While RECEIVE or BEACON is on, the connected radio's sound runs, whichever page shows."""
        ctx, rig = self.ctx, self.ctx.rig
        p = rig.preset if rig.connected else None
        want = self._wants_sound() and p is not None and (p.model.protocol == "sim" or bool(p.rx_in))
        if want:
            if not self._holding:
                ctx.hold_audio(HOLDER)
                self._holding = True
            if not ctx.audio.running:
                ctx.audio.scene = None
                ctx.audio.start(p.rx_in, p.audio_out, sim=p.model.protocol == "sim")
        elif self._holding:
            self._holding = False
            ctx.release_audio(HOLDER)

    def _radio_changed(self) -> None:
        if not self.ctx.rig.connected and self._wants_sound():
            self.rx_btn.setChecked(False)
            self.beacon_btn.setChecked(False)
            self.ctx.info("WSPR: RECEIVE and BEACON are off, because the radio is no longer connected.")
        self._see_to_sound()
        self._band_words()
        self._status()

    def _rig_state(self, _st) -> None:
        self._band_words()

    def _band_words(self) -> None:
        band = self.radio_band()
        text = f"BAND: {band}" if band else "BAND"
        if text != self.band_btn.text():
            self.band_btn.setText(text)

    def _engine_heard(self, block) -> None:      # the sound engine's thread
        if self._rx and self.take_engine:
            self.recorder.feed(block)

    def heard(self, block) -> None:
        """Receive sound at 12 kHz, as the sound engine would hand it over (for a check, with
        `take_engine` False and `clock` its own)."""
        if self._rx:
            self.recorder.feed(block)

    # ---- RECEIVE -----------------------------------------------------------------------------------
    def cannot_receive(self) -> str:
        rig = self.ctx.rig
        if self._codec() is None:
            return "This copy of the program has no WSPR decoder (hertzmes/wspr.py is missing)."
        if not rig.connected or rig.preset is None:
            return "Connect the radio on the RIG page first: WSPR is decoded from its sound."
        p = rig.preset
        if p.model.protocol != "sim" and not p.rx_in:
            return "The radio's preset names no sound device (SETUP > RADIOS): WSPR is decoded from its sound."
        return ""

    def _rx_toggled(self, on: bool) -> None:
        if on:
            why = self.cannot_receive()
            if why:
                self.ctx.error(why)
                self.rx_btn.setChecked(False)
                return
            self.recorder.reset()
            self._rx = True
            self.beat.start()
            band = self.radio_band()
            self.ctx.info("RECEIVE is on: each two-minute slot is decoded as it ends, on this page or any other."
                          + ("" if band and self._sideband_ok() else
                             " The radio is not on a WSPR frequency in upper sideband: BAND puts it there."))
        else:
            self._rx = False
            self._rest()
        self._see_to_sound()
        self._status()

    def _rest(self) -> None:
        if not self._wants_sound() and not self.isVisible():
            self.beat.stop()                     # nothing is running and nobody is looking

    def _slot_ready(self, start: float, sound, first: float) -> None:
        """A slot of sound has ended (handed over by the recorder): decode it, unless it was ours."""
        if not self._rx:
            return
        when = time.strftime("%H:%M", time.gmtime(start))
        if start in self._tx_slots:
            self._caption(f"{when}Z: THAT SLOT WAS THIS STATION'S OWN")
            return
        if start in self._retuned:
            self._caption(f"{when}Z: NOT DECODED, THE RADIO WAS MOVED")
            return
        if first > LATE_S:
            self._caption(f"{when}Z: JOINED LATE, NEXT SLOT WILL BE DECODED")
            return
        if self._decoding:
            return                               # the last slot is still being worked on (a very slow computer)
        codec = self._codec()
        dial = int(self.ctx.rig.state.freq or 0) if self.ctx.rig.connected else 0
        self._decoding = True
        self._caption(f"{when}Z: DECODING...")
        sound = sound.copy()

        def work():
            try:
                found = list(codec.decode(sound, FS))
            except Exception as e:               # a fault in the decoder must not stop RECEIVE
                found = e
            self._decoded.emit(start, dial, found)

        threading.Thread(target=work, name="wspr-decode", daemon=True).start()

    def _caption(self, text: str) -> None:
        self.heard_cap.setText(text)

    def _decode_done(self, start: float, dial: int, found) -> None:
        self._decoding = False
        when = time.strftime("%H:%M", time.gmtime(start))
        if isinstance(found, Exception):
            self._caption(f"{when}Z: THE DECODER FAILED")
            self.ctx.error(f"WSPR: the slot of {when}Z could not be decoded ({found!r}).")
            return
        spots = [wsprspots.heard_spot(start, dial + d.freq_hz, d.call, d.grid or "", d.dbm, d.snr, d.drift,
                                      self.my_call(), self.my_grid()) for d in found if d.call]
        self.last_decodes = spots
        band = wsprspots.band_for(dial + 1500) if dial else ""
        self._caption(f"{when}Z{' ' + band if band else ''}: {len(spots) or 'NOTHING'} HEARD HERE")
        self.list.clear()
        self._rows = []
        if spots:                                # what the columns are (DR: drift, Hz a minute), not to be tapped
            head = QListWidgetItem(HEADER)
            head.setFlags(Qt.NoItemFlags)
            self.list.addItem(head)
            self._rows.append("")
        for s in spots:
            km = f"{s.km:,}" if s.km >= 0 else "?"
            self.list.addItem(f"{s.snr:>+3d} {s.drift:>+2d} {s.tx:<9.9}{s.tx_loc:<5.4}{s.dbm:>3d} {km:>6}")
            self._rows.append(s.tx)
        if spots:
            self.spots.add(spots, self.clock())
            self.spots.save()
            self.refresh(force=True)

    # ---- the band buttons --------------------------------------------------------------------------
    def choose_band(self) -> None:
        dlg = BandDialog(self, self.dials, self.radio_band())
        ok = dlg.exec() == QDialog.Accepted
        dlg.deleteLater()                        # (a window shut is otherwise kept for as long as the page)
        if ok and dlg.choice:
            self.tune(dlg.choice)

    def tune(self, band: str) -> bool:
        """Put the radio on a band's WSPR frequency, in upper sideband (its data mode if it has one)."""
        rig = self.ctx.rig
        hz = self.dials.get(band)
        if hz is None:
            return False
        if not rig.connected or rig.preset is None:
            self.ctx.error("Connect the radio on the RIG page first.")
            return False
        model = rig.preset.model
        want = Mode.DATA_U if model.data_mode and model.protocol not in ("sim", "sdr", "manual") else Mode.USB
        rig.set_freq(hz)
        rig.set_mode(want)
        self.ctx.set("wspr_band", band)
        text = f"WSPR, {band}: {hz / 1e6:.4f} MHz {want.value}."
        if not rig.cat:
            text += " This radio is tuned by hand: set it there yourself (BEACON needs a radio the computer tunes)."
        if band == "60 m":
            text += (" 60 m WSPR frequencies differ from country to country: make sure this one is allowed where "
                     "you are before using BEACON.")
        self.ctx.info(text)
        return True

    def options(self) -> None:
        dlg = WsprOptions(self)
        dlg.exec()
        dlg.deleteLater()
        self._status()

    # ---- BEACON ------------------------------------------------------------------------------------
    def message(self) -> tuple:
        """(callsign, four-character locator, dBm): what the beacon says."""
        return self.my_call(), self.my_grid()[:4].upper(), int(setting(self.ctx, "wspr_dbm"))

    def cannot_beacon(self) -> str:
        """"" when the beacon may transmit now, otherwise why not, in words for the operator."""
        ctx, rig = self.ctx, self.ctx.rig
        call, grid, dbm = self.message()
        if not call:
            return "Set your callsign in SETUP > STATION first: it is what the beacon sends."
        if len(grid) < 4:
            return "Set your grid square in SETUP > STATION first: the beacon sends its first four characters."
        codec = self._codec()
        if codec is None:
            return "This copy of the program has no WSPR coder (hertzmes/wspr.py is missing)."
        try:
            codec.encode(call, grid, dbm)
        except ValueError as e:
            return f"WSPR cannot carry that: {e}"
        if not rig.connected or rig.preset is None:
            return "Connect the radio on the RIG page first: the beacon goes out through it."
        if rig.receive_only:
            return "This is a receiver: it can RECEIVE WSPR, but nothing can be sent with it."
        if not rig.cat:
            return ("This radio is tuned by hand, so the computer cannot be sure where it would transmit: "
                    "BEACON needs a radio it tunes itself.")
        st = rig.state
        mode = st.mode.value if st.mode else "no mode"
        if not self.radio_band() or not self._sideband_ok():
            return (f"The radio is on {st.freq / 1e6:.4f} MHz {mode}, not on a WSPR frequency in upper sideband: "
                    "BAND puts it there.")
        if st.split:
            return "The radio is in SPLIT, so it would transmit somewhere else: SPLIT OFF is on the RIG page."
        try:
            limit = float(ctx.settings.get("tx_timeout_s"))
        except (TypeError, ValueError):
            limit = 0.0
        if limit < WATCHDOG_S:
            return (f"A WSPR transmission lasts 111 seconds, and the transmit watchdog would cut it off after "
                    f"{limit:.0f}: set it to {WATCHDOG_S + 5} s or more in SETUP first.")
        return ""

    def _beacon_toggled(self, on: bool) -> None:
        if on:
            why = self.cannot_beacon()
            if why:
                self.ctx.error(why)
                self.beacon_btn.setChecked(False)
                return
            call, grid, dbm = self.message()
            self._planned, self._tx_slot, self._first_tx = None, None, True
            self.schedule.last = None
            self.beat.start()
            self._see_to_sound()
            pct = int(setting(self.ctx, "wspr_tx_pct"))
            self.ctx.info(f"BEACON is on: {call} {grid} {wsprspots.power_text(dbm)} goes out at the next even "
                          f"minute on {self.radio_band()}, then in about {pct}% of the two-minute slots. "
                          "It carries on while other pages show.")
        else:
            self._tx_slot = self._tx_samples = None
            if self._tx_end and self.clock() < self._tx_end:         # switched off in mid transmission: stop it
                digi = self.window().digi_page
                self.ctx.audio.keep_tx_until = 0.0
                digi.stop_tx()
                self._tx_end = 0.0
            self._see_to_sound()
            self._rest()
        self._status()

    def _beacon_off(self, why: str) -> None:
        self.beacon_btn.setChecked(False)
        self.ctx.error("BEACON switched off: " + why)

    def _plan(self, slot: float) -> None:
        """A few seconds before a slot: does the beacon take it? If so its sound is made ready."""
        why = self.cannot_beacon()
        if why:
            self._beacon_off(why)
            return
        take = self.schedule.decide(slot, float(setting(self.ctx, "wspr_tx_pct")))
        if self._first_tx:
            self._first_tx, take = False, True
            self.schedule.last = float(slot)
        self._tx_slot = self._tx_samples = None
        if take:
            codec = self._codec()
            digi = self.window().digi_page
            self._tx_samples = codec.modulate(codec.encode(*self.message()), self.tone_hz, FS, digi.amplitude())
            self._tx_slot = float(slot)

    def _send(self, now: float) -> None:
        """Key the radio so that the tones begin a second after the even minute."""
        slot, samples = self._tx_slot, self._tx_samples
        self._tx_slot = self._tx_samples = None
        if now > slot + START_S + 1.5:
            return                               # the program was held up: too late for this slot
        why = self.cannot_beacon()
        if why:
            self._beacon_off(why)
            return
        ctx, digi = self.ctx, self.window().digi_page
        if ctx.audio.tx_active or digi.tx_pending or ctx.rig.state.ptt:
            return                               # something else is going out: this slot is let go
        self._see_to_sound()
        if not digi.transmit(samples, lead_ms=int(max(0.0, slot + START_S - now) * 1000)):
            self.beacon_btn.setChecked(False)    # the DIGI page said why
            return
        ctx.audio.keep_tx_until = time.monotonic() + max(0.0, slot + START_S - now) + len(samples) / FS + 2.0
        self._tx_slots = (self._tx_slots + [slot])[-8:]
        self._tx_end = slot + START_S + len(samples) / FS
        self.sent += 1
        self._status()

    # ---- ten times a second ------------------------------------------------------------------------
    def _tick(self) -> None:
        now = self.clock()
        slot = math.floor(now / SLOT_S) * SLOT_S
        rig = self.ctx.rig
        if rig.connected:                        # a radio moved in mid slot spoils that slot's frequencies
            freq = int(rig.state.freq or 0)
            if self._dial_seen[0] == slot and abs(freq - self._dial_seen[1]) > 50 and now - slot > 2:
                self._retuned = {s for s in self._retuned if slot - s < 600} | {slot}
            self._dial_seen = (slot, freq)
        if self.beacon_btn.isChecked():
            nxt = slot + SLOT_S
            if self._planned != nxt and nxt - now <= PLAN_S:
                self._planned = nxt
                self._plan(nxt)
            if self._tx_slot is not None and now >= self._tx_slot + START_S - LEAD_S - 0.1:
                self._send(now)
        if int(now) != self._last_second:
            self._last_second = int(now)
            if self._wants_sound():
                self._see_to_sound()             # the sound engine, if something else stopped it
            if self.isVisible():
                self._status()
                self._ask_internet()
                self.refresh()

    def _status(self) -> None:
        now = self.clock()
        into = now % SLOT_S
        source = timesync.clock.source
        clock = "Clock: " + SOURCE_NAMES.get(source, source.upper())
        clock += " (WSPR needs it right to a second" + (": not checked, see SETUP)" if source == "system" else ")")
        if self._tx_end and now < self._tx_end:
            doing = f"BEACON: SENDING, {self._tx_end - now:.0f} s left."
        elif self.beacon_btn.isChecked() and self._tx_slot is not None:
            doing = f"BEACON: sends in {max(0.0, self._tx_slot + START_S - now):.0f} s."
        elif self._rx:
            doing = f"RECEIVE: this slot ends in {SLOT_S - into:.0f} s."
            if self.beacon_btn.isChecked():
                doing = f"RECEIVE and BEACON ({self.sent} sent): slot ends in {SLOT_S - into:.0f} s."
        elif self.beacon_btn.isChecked():
            doing = f"BEACON on ({self.sent} sent): next slot in {SLOT_S - into:.0f} s."
        else:
            doing = "RECEIVE and BEACON are off."
        text = clock + "\n" + doing + ("\n" + self._net_words if self._net_words else "")
        if text != self.status.text():
            self.status.setText(text)

    # ---- spots from the internet -------------------------------------------------------------------
    def activity_band(self) -> str:
        """The band whose activity is fetched: the one filtered for, else the one the radio is on,
        else the last one tuned to here."""
        for band in (self.band_filter(), self.radio_band(), setting(self.ctx, "wspr_band")):
            if band and wsprspots.band_number(band) is not None:
                return band
        return "20 m"

    def _ask_internet(self) -> None:
        """One question at a time, each kind no more often than its pacer allows, and only while
        its switch is on and this page shows."""
        if self._net_busy:
            return
        ctx = self.ctx
        try:
            if setting(ctx, "wspr_net") and self.pace[ACTIVITY].due():
                source, sql = ACTIVITY, wsprspots.activity_query(self.activity_band(), 20, 300)
            elif setting(ctx, "wspr_hears_me") and self.my_call() and self.pace[HEARS_ME].due():
                hours = max(1, min(24, math.ceil(self.age() / 3600)))
                source, sql = HEARS_ME, wsprspots.hears_me_query(self.my_call(), hours, 500)
            else:
                return
        except ValueError as e:
            self._net_note(str(e))
            return
        self.pace[source].mark()
        self._net_busy = True
        url, fetch = wsprspots.query_url(sql), self.fetch

        def work():
            try:
                found = wsprspots.parse_live(fetch(url), source)
            except Exception as e:
                found = e
            self._fetched.emit(source, found)

        threading.Thread(target=work, name="wspr-net", daemon=True).start()

    def _net_note(self, words: str) -> None:
        self._net_words = words
        self.refresh(force=True)
        self._status()

    def _fetch_done(self, source: str, found) -> None:
        self._net_busy = False
        what = "Band activity" if source == ACTIVITY else "Who hears me"
        if isinstance(found, Exception):
            words = str(found) if isinstance(found, (OSError, ValueError)) else repr(found)
            if source not in self._net_told:     # said once in a banner, then only in the count line
                self._net_told.add(source)
                self.ctx.error(f"WSPR, {what.lower()}: {words}. It will be tried again in a few minutes.")
            self._net_note(f"{what}: not fetched ({words[:70]}).")
            return
        self._net_told.discard(source)
        new = self.spots.add(found, self.clock())
        if new:
            self.spots.save()
        stamp = time.strftime("%H:%M", time.gmtime(self.clock()))
        self._net_note(f"Internet {stamp}Z: {len(found)} " + ("on " + self.activity_band() if source == ACTIVITY
                                                             else "of you") + f", {new} new.")
