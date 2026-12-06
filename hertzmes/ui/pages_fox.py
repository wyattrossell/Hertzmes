"""FOX page: finding a hidden transmitter. The page leads through it in numbered steps: (1) the
fox's frequency, typed here or picked from what the SCAN page found; (2) where the hunter is;
(3) a bearing, taken by the rotator turning a directional antenna once round while the receiver
measures the signal, or by swinging a hand-held antenna and listening to a tone that rises with
the signal; (4) the same again from somewhere else. Each bearing is kept with the place it was
taken from and drawn on the map; where they cross is the transmitter, which gives the distance."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import df, foxhunt, foxtone, sdr, timesync
from ..geo import grid_to_latlon
from ..rig import Mode
from .streetmap import StreetMap
from .widgets import FormDialog, button, confirm, field, label, restyle, touch_scroll

RUNNING = ("turning", "settling", "measuring")
# offered until the operator saves frequencies of their own. 146.565 MHz is the usual one for 2 m
# transmitter hunts in the United States (FROM MEMORY); 3.579545 MHz is what many 80 m foxes use.
FOX_FREQS = [{"name": "2 m fox hunts (usual, US)", "hz": 146_565_000},
             {"name": "80 m fox (colorburst crystal)", "hz": 3_579_545}]


def parse_mhz(text: str) -> int:
    """A frequency as typed ("146.565", "146,565", "146.565 MHz") in Hz. ValueError if it is not one."""
    t = text.strip().lower().replace("mhz", "").replace(",", ".").strip()
    hz = int(round(float(t) * 1e6))
    if not 100_000 <= hz <= 6_000_000_000:
        raise ValueError("out of range")
    return hz


class LevelBar(QWidget):
    """The signal as a bar, with a mark where it was strongest."""

    def __init__(self, colors: dict, height: int = 22):
        super().__init__()
        self.colors = colors
        self.frac: float | None = None           # 0..1 of the range seen; None = no reading
        self.peak: float | None = None
        self.text = ""
        self.setFixedHeight(height)

    def show_level(self, frac: float | None, peak: float | None, text: str) -> None:
        self.frac, self.peak, self.text = frac, peak, text
        self.update()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(c["panel"]))
        if self.frac is not None:
            p.fillRect(QRectF(0, 0, w * self.frac, h), QColor(c["ok"]))
            if self.peak is not None:
                p.setPen(QPen(QColor(c["tx"]), 3))
                x = min(w - 2.0, max(1.0, w * self.peak))
                p.drawLine(QPointF(x, 0), QPointF(x, h))
        f = QFont("Consolas")
        f.setPixelSize(12 if h < 30 else 15)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        p.drawText(self.rect(), Qt.AlignCenter, self.text)
        p.setPen(QPen(QColor(c["line"]), 1))
        p.drawRect(0, 0, w - 1, h - 1)


class FoxFreqDialog(QDialog):
    """Step 1: which frequency to hunt. Type it, or tap one: the operator's own saved ones, the
    SCAN page's bookmarks, and what SCAN has found lately."""

    def __init__(self, parent, ctx, current: int = 0):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.hz = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("STEP 1: THE FOX'S FREQUENCY", "title"))
        self.edit = QLineEdit(f"{current / 1e6:.4f}" if current else "")
        self.edit.setPlaceholderText("e.g. 146.565")
        self.edit.returnPressed.connect(self._use)
        lay.addLayout(field("FREQUENCY, MHz (TYPE IT, OR TAP ONE BELOW)", self.edit))
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.setMinimumHeight(132)
        self.list.currentRowChanged.connect(self._row)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.save_btn = button("SAVE IT", on_click=self._save)
        self.del_btn = button("DELETE", "danger", on_click=self._delete)
        self.ok = button("HUNT THIS", "primary", on_click=self._use)
        for b in (self.save_btn, self.del_btn, self.ok):
            row.addWidget(b)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(620, win.width() - 60) if win else 620)
        self._fill()

    def _saved(self) -> list:
        got = self.ctx.settings.get("fox_freqs")
        return list(got) if isinstance(got, list) else list(FOX_FREQS)

    def _fill(self) -> None:
        self.rows = []                           # (Hz, is it one of the operator's saved ones)
        self.list.blockSignals(True)
        self.list.clear()
        for f in self._saved():
            self.rows.append((int(f["hz"]), True))
            self.list.addItem(f"{f['hz'] / 1e6:9.4f}  SAVED: {f['name']}")
        for b in self.ctx.bookmarks.items:
            self.rows.append((int(b.freq), False))
            self.list.addItem(f"{b.freq / 1e6:9.4f}  SCAN BOOKMARK: {b.name}")
        now = timesync.now()
        for h in sorted(self.ctx.activity.recent(now, hours=2.0), key=lambda h: -h.last)[:25]:
            ago = (now - h.last) / 60
            when = "just now" if ago < 2 else f"{ago:.0f} min ago"
            self.rows.append((int(h.freq), False))
            self.list.addItem(f"{h.freq / 1e6:9.4f}  SCAN FOUND IT {when}: {h.what[:22]}")
        self.list.blockSignals(False)
        self.del_btn.setEnabled(False)

    def _row(self, row: int) -> None:
        if 0 <= row < len(self.rows):
            self.edit.setText(f"{self.rows[row][0] / 1e6:.4f}")
            self.del_btn.setEnabled(self.rows[row][1])

    def _typed(self) -> int:
        try:
            return parse_mhz(self.edit.text())
        except ValueError:
            self.ctx.error("A frequency in megahertz, such as 146.565.")
            return 0

    def _save(self) -> None:
        hz = self._typed()
        if not hz:
            return
        v = FormDialog.ask(self.window(), f"SAVE {hz / 1e6:.4f} MHz", [("name", "A NAME FOR IT", "", False)], "SAVE")
        if v is None:
            return
        saved = [f for f in self._saved() if int(f["hz"]) != hz]
        saved.append({"name": (v["name"].strip() or "fox")[:28], "hz": hz})
        self.ctx.settings.set("fox_freqs", sorted(saved, key=lambda f: f["hz"]))
        self._fill()

    def _delete(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.rows) and self.rows[row][1]:
            self.ctx.settings.set("fox_freqs", [f for f in self._saved() if int(f["hz"]) != self.rows[row][0]])
            self._fill()

    def _use(self) -> None:
        hz = self._typed()
        if hz:
            self.hz = hz
            self.accept()


class HandHeldDialog(QDialog):
    """Step 3 without a rotator: swing a hand-held directional antenna, find where the signal is
    strongest (a big bar, and a tone that rises with it), and say which way that was."""

    def __init__(self, parent, page):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx = page, page.ctx
        self.scale = foxtone.Scale()
        self.tone = foxtone.Tone()
        self.best: float | None = None           # the strongest reading, dB
        self.kept = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("STEP 3: A BEARING WITH A HAND-HELD ANTENNA", "title"))
        note = label("Turn slowly once round with the antenna. The bar and the tone rise with the signal; the mark "
                     "stays where it was strongest. Point back at the strongest, read your compass, and type that "
                     "bearing (true north: add or subtract your local declination).", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.bar = LevelBar(self.ctx.colors, 54)
        lay.addWidget(self.bar)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("0 to 360")
        self.edit.returnPressed.connect(self._keep)
        lay.addLayout(field("BEARING WHERE IT WAS STRONGEST, DEGREES", self.edit))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.tone_btn = button("TONE", checkable=True)
        self.tone_btn.setChecked(bool(self.ctx.settings.get("fox_tone")))
        self.tone_btn.toggled.connect(self._tone)
        row.addWidget(button("CLOSE", on_click=self.reject))
        row.addWidget(self.tone_btn)
        row.addWidget(button("START AGAIN", on_click=self._again))
        self.ok = button("KEEP IT", "primary", on_click=self._keep)
        row.addWidget(self.ok)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(620, win.width() - 60) if win else 620)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(100)
        self.page._listen(bool(self.ctx.sdr_rx()))
        self._tone(self.tone_btn.isChecked())
        self.tick()

    def _tone(self, on: bool) -> None:
        self.ctx.settings.set("fox_tone", bool(on))
        if on:
            from .. import winsound
            if not self.tone.start(self.ctx.own_sound(winsound.OUT)):
                self.ctx.error("The tone could not be played on this computer's speaker.")
                self.tone_btn.blockSignals(True)
                self.tone_btn.setChecked(False)
                self.tone_btn.blockSignals(False)
        else:
            self.tone.stop()

    def _again(self) -> None:
        self.scale.reset()
        self.best = None

    def tick(self) -> None:
        level = self.page._level()
        if level is None:
            self.bar.show_level(None, None, "NO SIGNAL READING: CONNECT A RECEIVER ON THE RIG PAGE")
            self.tone.set(0.0)
            return
        frac = self.scale.frac(level)
        self.best = level if self.best is None else max(self.best, level)
        peak = self.scale.frac(self.best)
        self.tone.set(frac)
        self.bar.show_level(frac, peak, f"SIGNAL {level:.0f} dB    STRONGEST {self.best:.0f} dB")

    def _keep(self) -> None:
        try:
            bearing = float(self.edit.text().replace("°", "").strip())
            if not 0 <= bearing <= 360:
                raise ValueError
        except ValueError:
            self.ctx.error("Type the bearing you were pointing at when it was strongest: 0 to 360 degrees.")
            return
        here, _ = self.page.here()
        if here is None:
            self.ctx.error("Say where you are first (step 2): tap WHERE AM I, then the map.")
            return
        contrast = None if self.best is None or self.scale.lo is None else round(self.best - self.scale.lo, 1)
        self.page.hunt.add(foxhunt.Bearing(here[0], here[1], bearing % 360, None if self.best is None else
                                           round(self.best, 1), contrast, timesync.now(), by_hand=True))
        self.kept = True
        self.accept()

    def done(self, result):
        self.timer.stop()
        self.tone.stop()
        self.page._listen(False)
        super().done(result)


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
        self.where = label("", "status")
        self.where.setWordWrap(True)
        self.where.setMinimumWidth(40)
        zoom.addWidget(self.where, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.map, 1)
        left.addLayout(zoom)

        # the hunt in numbered steps, top to bottom: the one to do next is outlined
        self._freq_set = False                   # a frequency was chosen here during this hunt
        self.freq_btn = button("", on_click=self._frequency)             # 1: the fox's frequency
        self.spot_btn = button("", checkable=True)                       # 2: then a tap on the map says where the operator is
        self.spot_btn.toggled.connect(self._spot_toggled)
        self.signal = label("", "status")        # the frequency and level in words (kept for the bar's caption)
        self.signal.hide()
        self.bar = LevelBar(ctx.colors)
        self.scale = foxtone.Scale()
        self.sweep_btn = button("SWEEP FOR A BEARING", "primary", on_click=self._sweep)      # 3, with the rotator
        self.held_btn = button("3  HAND-HELD", on_click=self._hand_held)                    # 3, without one
        self.hand_btn = button("TYPE ONE IN", on_click=self._by_hand)
        row0 = QHBoxLayout()
        row0.setSpacing(6)
        row0.addWidget(self.held_btn)
        row0.addWidget(self.hand_btn)
        self.text = label("", "status")
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignTop)
        self.text.setMinimumHeight(40)
        self.keep_btn = button("KEEP IT", on_click=self._keep)
        self.keep_btn.setEnabled(False)
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(self.keep_btn)
        self.delete_btn = button("DELETE", on_click=self._delete)
        self.new_btn = button("NEW HUNT", "danger", on_click=self._clear)
        row1.addWidget(self.delete_btn)
        row1.addWidget(self.new_btn)
        self.list = QListWidget()
        self.list.setMinimumHeight(50)
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row)
        self.answer = label("", "status")
        self.answer.setWordWrap(True)
        self.answer.setAlignment(Qt.AlignTop)
        self.answer.setMinimumHeight(56)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.freq_btn)
        right.addWidget(self.spot_btn)
        right.addWidget(self.bar)
        right.addWidget(self.sweep_btn)
        right.addLayout(row0)
        right.addWidget(self.text)
        right.addLayout(row1)
        right.addWidget(self.list, 1)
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
        self._show_steps()

    # ---- the steps ------------------------------------------------------------------------------------
    def steps(self) -> list:
        """Which of the four steps are done: frequency, place, a bearing, a fix."""
        rig = self.ctx.rig
        n = len(self.hunt.bearings)
        placed = self.spot is not None or getattr(self.ctx.time, "gps_fix", None) is not None
        return [bool(rig.connected and (self._freq_set or n)), bool(placed or n), bool(n or self.result is not None),
                self.hunt.fix()[0] is not None]

    def _show_steps(self) -> None:
        rig, done = self.ctx.rig, self.steps()
        nxt = done.index(False) if False in done else -1
        tick = "\u2713 "
        if rig.connected and rig.state.freq:
            mode = rig.state.mode.value if rig.state.mode else ""
            self.freq_btn.setText(f"{tick if done[0] else ''}1  {rig.state.freq / 1e6:.4f} MHz {mode}".rstrip())
        else:
            self.freq_btn.setText("1  THE FOX'S FREQUENCY")
        if self.spot_btn.isChecked():
            where = "2  NOW TAP THE MAP"
        elif self.spot is not None:
            where = f"{tick}2  WHERE AM I: SET"
        elif getattr(self.ctx.time, "gps_fix", None) is not None:
            where = f"{tick}2  WHERE AM I: GPS"
        else:
            where = "2  WHERE AM I"
        self.spot_btn.setText(where)
        if self.survey.state not in RUNNING:
            self.sweep_btn.setText("SWEEP FOR A BEARING")
        # the step to do next is outlined: 1, 2, or the two ways of taking a bearing (3, and 4 is 3 again)
        wants = {self.freq_btn: nxt == 0, self.spot_btn: nxt == 1, self.sweep_btn: nxt in (2, 3),
                 self.held_btn: nxt in (2, 3)}
        for b, lit in wants.items():
            kind = "primary" if lit else ""
            if (b.property("kind") or "") != kind:
                b.setProperty("kind", kind)
                restyle(b)

    def _frequency(self) -> None:
        """Step 1: choose the fox's frequency, and put the receiver on it."""
        rig = self.ctx.rig
        dlg = FoxFreqDialog(self.window(), self.ctx, rig.state.freq if rig.connected else 0)
        if dlg.exec() != QDialog.Accepted or not dlg.hz:
            return
        self.tune(dlg.hz)

    def tune(self, hz: int) -> None:
        rig = self.ctx.rig
        if not rig.connected:
            self.ctx.error(f"Connect the receiver on the RIG page first; then it is put on {hz / 1e6:.4f} MHz from here.")
            return
        hf = hz < 30_000_000                     # an 80 m fox sends Morse; VHF and UHF foxes are FM
        rig.set_freq(hz)
        if self.ctx.sdr_rx():
            self.ctx.set_sdr_mode(sdr.USB if hf else sdr.NFM)
        else:
            rig.set_mode(Mode.CW if hf else Mode.FM)
        self._freq_set = True
        self.scale.reset()
        if rig.cat or self.ctx.sdr_rx():
            self.ctx.info(f"Hunting {hz / 1e6:.4f} MHz. The receiver is on it.")
        else:
            self.ctx.info(f"Hunting {hz / 1e6:.4f} MHz: set the radio to it yourself, the computer cannot tune this one.")
        self._show_steps()

    def _hand_held(self) -> None:
        """Step 3 without the rotator."""
        if self._level() is None:
            self.ctx.error("Nothing is measuring the signal yet: connect an SDR receiver, or a radio whose S-meter "
                           "the computer can read, on the RIG page (step 1). A bearing taken by ear alone can be "
                           "put in with TYPE ONE IN.")
            return
        dlg = HandHeldDialog(self.window(), self)
        dlg.exec()
        if dlg.kept:
            self._refresh()
            self.list.setCurrentRow(self.list.count() - 1)
            n = len(self.hunt.bearings)
            self.text.setText(f"Bearing {n} kept. " + ("Step 4: move a good way across the line of it, tap WHERE AM "
                                                       "I and the map there, and take another." if n == 1 else
                                                       "Another from somewhere else will tighten it."))
            self._show_all()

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
            self.text.setText("Follow the numbers: 1 the fox's frequency, 2 where you are, 3 a bearing (SWEEP turns "
                              "the rotator once round; HAND-HELD is for an antenna in your hand), 4 the same again "
                              "from somewhere else.")

    def hideEvent(self, e):
        self.timer.stop()
        self._stop_sweep("")
        self._listen(False)
        super().hideEvent(e)

    def _setting(self, key: str) -> None:
        if key == "theme":
            self.map.set_colors(self.ctx.colors, self.ctx.settings.get("theme"))
            self.bar.colors = self.ctx.colors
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
        self._show_steps()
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
            self.bar.show_level(self.scale.frac(level) if level is not None else None, None,
                                f"SIGNAL {level:.0f} dB" if level is not None else "NO SIGNAL READING")
        else:
            self.signal.setText("No receiver connected (RIG page).")
            self.bar.show_level(None, None, "NO RECEIVER (RIG PAGE)")
        self._show_steps()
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
        self._freq_set = False
        self.keep_btn.setEnabled(False)
        self.map.readings = {}
        self.text.setText("A new hunt. Tune to the transmitter and tap SWEEP.")
        self._refresh()
