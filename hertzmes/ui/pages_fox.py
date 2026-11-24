"""FOX page: finding a hidden transmitter. The rotator turns a directional antenna once round
while the receiver measures the signal; the bearing where it was strongest is kept, with the
place it was taken from, and drawn on the map. Bearings from two or more places cross at
the transmitter, which gives the distance."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import df, foxhunt, timesync
from ..geo import grid_to_latlon
from .streetmap import StreetMap
from .widgets import FormDialog, button, confirm, label, touch_scroll

RUNNING = ("turning", "settling", "measuring")


class FoxMap(StreetMap):
    """The street map with the hunt drawn on it: each place a bearing was taken, its line,
    where they cross, and the sweep in hand as spokes round where the operator is."""

    def __init__(self, colors: dict, theme: str = "", style: str = "day"):
        super().__init__(colors, theme, style)
        self.bearings: list = []
        self.fix = None
        self.chosen_row = -1
        self.readings: dict = {}                 # the sweep in hand: bearing -> dB
        self.heading: float | None = None        # where the antenna points now
        self.on_tap = None                       # fn(lat, lon) for a tap on the map

    def mouseReleaseEvent(self, e):
        tapped = self._press is not None and not self._dragged
        super().mouseReleaseEvent(e)
        if tapped and self.on_tap is not None:
            self.on_tap(*self.latlon(e.position().x(), e.position().y()))

    def _reach(self) -> float:
        """How long to draw a bearing's line, metres: well past the crossing, or right across the view."""
        return max(3000.0, 2.2 * self.width() * self.metres_per_pixel())

    def metres_per_pixel(self) -> float:
        from .. import basemap
        return basemap.metres_per_pixel(self.centre[0], self.zoom)

    def _overlay(self, p: QPainter) -> None:
        super()._overlay(p)
        c = self.pal
        p.setRenderHint(QPainter.Antialiasing, True)
        font = QFont("Segoe UI")
        font.setPixelSize(11)
        font.setBold(True)
        reach = self._reach()
        for i, b in enumerate(self.bearings):
            a = self.xy(b.lat, b.lon)
            z = self.xy(*foxhunt.ahead(b.lat, b.lon, b.bearing, reach))
            colour = QColor(c["home"] if i == self.chosen_row else c["plane"])
            p.setPen(QPen(QColor(c["halo"]), 4.5))
            p.drawLine(a, z)
            p.setPen(QPen(colour, 2.5, Qt.DashLine if b.by_hand else Qt.SolidLine))
            p.drawLine(a, z)
            p.setPen(QPen(QColor(c["halo"]), 1.6))
            p.setBrush(colour)
            p.drawEllipse(a, 6.0, 6.0)
            self._text(p, a.x() + 9, a.y() - 6, str(i + 1), font, c["text"], c["halo"])
        if self.home is not None and (self.readings or self.heading is not None):
            mid = self.xy(*self.home)
            radius = 46.0
            if self.readings:                    # the sweep so far: a spoke for each bearing measured
                lo, hi = min(self.readings.values()), max(self.readings.values())
                span = max(6.0, hi - lo)
                p.setPen(QPen(QColor(c["aprs"]), 3))
                for az, db in self.readings.items():
                    k = 0.15 + 0.85 * (db - lo) / span
                    a = math.radians(az)
                    p.drawLine(mid, QPointF(mid.x() + radius * k * math.sin(a), mid.y() - radius * k * math.cos(a)))
            if self.heading is not None:
                a = math.radians(self.heading)
                p.setPen(QPen(QColor(c["text"]), 1.2, Qt.DotLine))
                p.drawLine(mid, QPointF(mid.x() + radius * math.sin(a), mid.y() - radius * math.cos(a)))
        if self.fix is not None:
            mid = self.xy(self.fix.lat, self.fix.lon)
            r = max(10.0, min(4000.0, self.fix.error_m / self.metres_per_pixel()))
            fill = QColor(c["home"])
            fill.setAlpha(38)
            p.setPen(QPen(QColor(c["home"]), 1.5, Qt.DashLine))
            p.setBrush(fill)
            p.drawEllipse(mid, r, r)
            p.setPen(QPen(QColor(c["halo"]), 5))
            for dx, dy in ((9, 9), (9, -9)):
                p.drawLine(QPointF(mid.x() - dx, mid.y() - dy), QPointF(mid.x() + dx, mid.y() + dy))
            p.setPen(QPen(QColor(c["home"]), 3))
            for dx, dy in ((9, 9), (9, -9)):
                p.drawLine(QPointF(mid.x() - dx, mid.y() - dy), QPointF(mid.x() + dx, mid.y() + dy))
            self._text(p, mid.x() + 13, mid.y() + 4, "FOX", font, c["home"], c["halo"])


class FoxPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.hunt = foxhunt.Hunt()
        self.survey = df.Survey()
        self.result: tuple | None = None         # (bearing, contrast dB, peak level dB) of the sweep just made
        self.spot: tuple[float, float] | None = None     # where the operator is, if said by a tap on the map
        self._listening = False

        self.map = FoxMap(ctx.colors, ctx.settings.get("theme"), ctx.settings.get("map_style") or "day")
        self.map.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.map.on_tap = self._tapped
        zoom = QHBoxLayout()
        zoom.setSpacing(6)
        for text, step in (("-", -1), ("+", 1)):
            b = button(text, on_click=lambda _=False, s=step: self.map.step_zoom(s))
            b.setFixedWidth(48)
            zoom.addWidget(b)
        zoom.addWidget(button("ME", on_click=self._show_me))
        zoom.addWidget(button("ALL", on_click=self._show_all))
        self.spot_btn = button("MY SPOT", checkable=True)        # then a tap on the map says where the operator is
        self.spot_btn.toggled.connect(self._spot_toggled)
        zoom.addWidget(self.spot_btn)
        self.where = label("", "status")
        self.where.setWordWrap(True)
        self.where.setMinimumWidth(40)
        zoom.addWidget(self.where, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.map, 1)
        left.addLayout(zoom)

        self.signal = label("", "status")
        self.sweep_btn = button("SWEEP FOR A BEARING", "primary", on_click=self._sweep)
        self.text = label("", "status")
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignTop)
        self.text.setMinimumHeight(72)
        self.keep_btn = button("KEEP IT", on_click=self._keep)
        self.keep_btn.setEnabled(False)
        self.hand_btn = button("BY HAND", on_click=self._by_hand)
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(self.keep_btn)
        row1.addWidget(self.hand_btn)
        self.list = QListWidget()
        self.list.setMinimumHeight(60)
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row)
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(button("DELETE", on_click=self._delete))
        row2.addWidget(button("NEW HUNT", "danger", on_click=self._clear))
        self.answer = label("", "status")
        self.answer.setWordWrap(True)
        self.answer.setAlignment(Qt.AlignTop)
        self.answer.setMinimumHeight(88)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.signal)
        right.addWidget(self.sweep_btn)
        right.addWidget(self.text)
        right.addLayout(row1)
        right.addWidget(self.list, 1)
        right.addLayout(row2)
        right.addWidget(self.answer)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(270)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)

        ctx.settingsChanged.connect(self._setting)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._shown_once = False
        self._refresh()

    # ---- where the operator is ---------------------------------------------------------------------
    def here(self) -> tuple[tuple[float, float] | None, str]:
        """(lat, lon) and where that came from: a tap on the map, the GPS receiver, or the middle
        of the grid square in SETUP (which is kilometres wide: too rough to hunt with)."""
        if self.spot is not None:
            return self.spot, "from your tap on the map"
        fix = getattr(self.ctx.time, "gps_fix", None)
        if fix is not None:
            return fix, "from the GPS receiver"
        try:
            return grid_to_latlon(self.ctx.settings.get("grid")), "the middle of your grid square: TOO ROUGH. " \
                "Tap MY SPOT, then the map"
        except ValueError:
            return None, "not known: tap MY SPOT, then the map"

    def _spot_toggled(self, on: bool) -> None:
        if on:
            self.ctx.info("Now tap the map where you are standing. Zoom in first to be exact.")

    def _tapped(self, lat: float, lon: float) -> None:
        if self.spot_btn.isChecked():
            self.spot = (lat, lon)
            self.spot_btn.setChecked(False)
            self._refresh()

    def _show_me(self) -> None:
        here, _ = self.here()
        if here is None:
            self.ctx.error("Where you are is not known yet: tap MY SPOT, then the map (or set your grid in SETUP).")
        else:
            self.map.view(here[0], here[1], max(self.map.zoom, 12))

    def _show_all(self) -> None:
        pts = [(b.lat, b.lon) for b in self.hunt.bearings]
        here, _ = self.here()
        if here is not None:
            pts.append(here)
        if self.map.fix is not None:
            pts.append((self.map.fix.lat, self.map.fix.lon))
        self.map.fit(pts)

    # ---- showing ---------------------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(200)
        self._refresh()
        if not self._shown_once:
            self._shown_once = True
            self._show_all() if self.hunt.bearings else self._show_me() if self.here()[0] else None
        if not self.text.text():
            self.text.setText("Tune the receiver to the transmitter being hunted, point nothing in particular, and "
                              "tap SWEEP: the antenna goes once round and the bearing where the signal was strongest "
                              "is found.")

    def hideEvent(self, e):
        self.timer.stop()
        self._stop_sweep("")
        self._listen(False)
        super().hideEvent(e)

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.map.set_colors(self.ctx.colors, self.ctx.settings.get("theme"))
        elif key == "map_style":
            self.map.set_style(self.ctx.settings.get("map_style") or "day")
        elif key in ("grid", "callsign"):
            self._refresh()

    def _refresh(self) -> None:
        here, source = self.here()
        self.map.home = here
        self.map.home_label = "YOU"
        self.map.bearings = list(self.hunt.bearings)
        fix, why = self.hunt.fix()
        self.map.fix = fix
        keep = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for i, b in enumerate(self.hunt.bearings):
            strength = f"{b.contrast_db:3.0f}dB" if b.contrast_db is not None else " hand"
            when = time.strftime("%H:%M", time.gmtime(b.when)) if b.when else "--:--"
            self.list.addItem(f"{i + 1}  {b.bearing:03.0f}°  {strength}  {when}Z")
        if 0 <= keep < self.list.count():
            self.list.setCurrentRow(keep)
        self.list.blockSignals(False)
        self.map.chosen_row = self.list.currentRow()
        if here is None:
            self.where.setText("You: " + source)
        else:
            self.where.setText(f"You: {abs(here[0]):.4f}{'N' if here[0] >= 0 else 'S'} "
                               f"{abs(here[1]):.4f}{'E' if here[1] >= 0 else 'W'}, {source}.")
        if fix is not None:
            text = foxhunt.describe(fix, here)
        else:
            text = why or "No bearings kept yet."
        rough = self.hunt.strength_range()
        if rough is not None:
            text += (f" By signal strength alone it is about {foxhunt.miles_text(rough)} from the last place: "
                     "a rough check only, hills and buildings upset it.")
        self.answer.setText(text)
        self.map.update()

    def _row(self, row: int) -> None:
        self.map.chosen_row = row
        self.map.update()

    # ---- the receiver and the sweep ----------------------------------------------------------------------
    def _quiet(self, block) -> None:             # the receiver's thread: only there to keep it running
        pass

    def _listen(self, on: bool) -> None:
        if on != self._listening:
            self._listening = on
            (self.ctx.sdr.add_sink if on else self.ctx.sdr.remove_sink)(self._quiet)

    def _level(self) -> float | None:
        """How strong the signal reads now, dB on the receiver's own scale (None: nothing to read)."""
        if self.ctx.sdr_rx():
            return float(self.ctx.sdr.level_db) if self.ctx.sdr.connected else None
        s = self.ctx.rig.state.smeter if self.ctx.rig.connected else None
        return None if s is None else 6.0 * float(s)         # an S-unit is 6 dB

    def _sweep(self) -> None:
        rotor = self.ctx.rotor
        if self.survey.state in RUNNING:
            self._stop_sweep("Stopped.")
            return
        if not rotor.connected:
            self.ctx.error("The sweep turns the antenna: connect the rotator first (SETUP > ROTATOR). A bearing "
                           "taken another way can be put in with BY HAND.")
            return
        if rotor.pass_active:
            self.ctx.error("Not while a satellite pass is being tracked.")
            return
        if not self.ctx.rig.connected or (not self.ctx.sdr_rx() and self.ctx.rig.state.smeter is None):
            self.ctx.error("The sweep needs something that measures the signal: an SDR receiver, or a radio whose "
                           "S-meter the computer can read. Connect one on the RIG page and tune it to the transmitter.")
            return
        if self.here()[0] is None:
            self.ctx.error("Say where you are first: tap MY SPOT, then the map.")
            return
        self._listen(bool(self.ctx.sdr_rx()))
        self.survey = df.Survey()
        self.result = None
        self.keep_btn.setEnabled(False)
        self.map.readings = {}
        rotor.goto(self.survey.start(time.monotonic(), rotor.az), None)
        self.sweep_btn.setText("STOP")

    def _stop_sweep(self, say: str) -> None:
        if self.survey.state in RUNNING:
            self.survey.state = "idle"
            self.ctx.rotor.stop()
            if say:
                self.text.setText(say)
        self.sweep_btn.setText("SWEEP FOR A BEARING")

    def _tick(self) -> None:
        rotor, s = self.ctx.rotor, self.survey
        level = self._level()
        rig = self.ctx.rig
        if rig.connected:
            self.signal.setText(f"{rig.state.freq / 1e6:.4f} MHz   "
                                + (f"signal {level:.0f} dB" if level is not None else "no signal reading"))
        else:
            self.signal.setText("No receiver connected (RIG page).")
        self.map.heading = rotor.az if rotor.connected and s.state in RUNNING else None
        if s.state in RUNNING:
            if not rotor.connected or level is None:
                s.state, s.problem = "failed", "the rotator or the receiver went away"
            else:
                nxt = s.update(time.monotonic(), rotor.az, level)
                if nxt is not None:
                    rotor.goto(nxt, None)
            self.map.readings = dict(s.readings)
            if s.state == "done":
                bearing, contrast = s.result()
                self.result = (bearing, contrast, max(s.readings.values()))
                clear = contrast >= 3.0
                self.keep_btn.setEnabled(clear)
                self.text.setText(df.describe(bearing, contrast)
                                  + (" KEEP IT puts it on the map from where you are." if clear else ""))
                if clear:
                    rotor.goto(round(bearing) % 360, None)
                self.sweep_btn.setText("SWEEP FOR A BEARING")
            elif s.state == "failed":
                rotor.stop()
                self.text.setText(f"Stopped: {s.problem}.")
                self.sweep_btn.setText("SWEEP FOR A BEARING")
            else:
                self.text.setText(f"Sweeping: {len(s.readings)} of {len(s.bearings)} bearings measured. Antenna at "
                                  f"{rotor.az:03.0f}°.")
        self.map.update()

    # ---- bearings kept ---------------------------------------------------------------------------------------
    def _keep(self) -> None:
        here, _ = self.here()
        if self.result is None or here is None:
            return
        bearing, contrast, peak = self.result
        self.hunt.add(foxhunt.Bearing(here[0], here[1], round(bearing, 1), round(peak, 1), round(contrast, 1),
                                      timesync.now()))
        self.result = None
        self.keep_btn.setEnabled(False)
        self.map.readings = {}
        self.list.setCurrentRow(-1)
        self._refresh()
        self.list.setCurrentRow(self.list.count() - 1)
        n = len(self.hunt.bearings)
        self.text.setText(f"Bearing {n} kept. " + ("Now move a good way across the line of it, tap MY SPOT and the "
                                                   "map there, and sweep again." if n == 1 else
                                                   "Another from somewhere else will tighten it."))
        self._show_all()

    def _by_hand(self) -> None:
        v = FormDialog.ask(self.window(), "A BEARING BY HAND", [
            ("bearing", "BEARING TO THE SIGNAL, DEGREES FROM TRUE NORTH", "", False),
            ("from", "TAKEN FROM (EMPTY = WHERE YOU ARE; OR LAT, LON; OR A GRID LOCATOR)", "", False)], "KEEP",
            "For a bearing taken with a hand-held antenna, or reported by another hunter.")
        if v is None:
            return
        try:
            bearing = float(v["bearing"].replace("°", "").strip())
            if not 0 <= bearing <= 360:
                raise ValueError
            place = v["from"].strip()
            if not place:
                at, _ = self.here()
                if at is None:
                    self.ctx.error("Say where you are first: tap MY SPOT, then the map.")
                    return
            elif "," in place:
                lat, lon = (float(x) for x in place.split(","))
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError
                at = (lat, lon)
            else:
                at = grid_to_latlon(place)
        except ValueError:
            self.ctx.error("A bearing from 0 to 360, and a place as LAT, LON (37.1290, -84.0830) or a grid locator.")
            return
        self.hunt.add(foxhunt.Bearing(at[0], at[1], bearing % 360, when=timesync.now(), by_hand=True))
        self._refresh()
        self.list.setCurrentRow(self.list.count() - 1)
        self._show_all()

    def _delete(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.hunt.bearings):
            self.hunt.remove(row)
            self._refresh()

    def _clear(self) -> None:
        if self.hunt.bearings and not confirm(self.window(), "Forget every bearing and start a new hunt?", "NEW HUNT"):
            return
        self.hunt.clear()
        self.result = None
        self.keep_btn.setEnabled(False)
        self.map.readings = {}
        self.text.setText("A new hunt. Tune to the transmitter and tap SWEEP.")
        self._refresh()
