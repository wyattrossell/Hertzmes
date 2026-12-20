"""FOX page: finding a hidden transmitter. The page leads through it in numbered steps: (1) the
fox's frequency, typed here or picked from what the SCAN page found; (2) where the hunter is;
(3) a bearing, taken by the rotator turning a directional antenna once round while the receiver
measures the signal, or by swinging a hand-held antenna and listening to a tone that rises with
the signal; (4) the same again from somewhere else. Each bearing is kept with the place it was
taken from and drawn on the map; where they cross is the transmitter, which gives the distance."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import ax25, df, foxhunt, foxtone, geomag, sdr, secure, speak, timesync
from ..geo import grid_to_latlon
from ..rig import Mode
from .streetmap import StreetMap
from .widgets import FormDialog, TouchCombo, button, confirm, field, label, restyle, touch_scroll

RUNNING = ("turning", "settling", "measuring")
# offered until the operator saves frequencies of their own. 146.565 MHz is the usual one for 2 m
# transmitter hunts in the United States (FROM MEMORY); 3.579545 MHz is what many 80 m foxes use.
FOX_FREQS = [{"name": "2 m fox hunts (usual, US)", "hz": 146_565_000},
             {"name": "80 m fox (colorburst crystal)", "hz": 3_579_545}]


OTHERS = ("ship", "balloon", "aprs")             # the map colours the other hunters' pins take in turn
SHADE_ALPHA = 74                                 # how strongly a cone tints the map (of 255)
WAYS = (("true", "FROM TRUE NORTH"), ("compass", "BY COMPASS (MAGNETIC)"))


SEND_WAIT_S = 5.0               # how long the radio is given to get to the talk frequency, and its sound to start
DEFAULTS = {"fox_talk_hz": 0, "fox_take_reports": True, "fox_auto_send": False, "fox_speak": False}


def opt(ctx, key: str):
    """A setting of this page, or what it is until the operator has chosen."""
    value = ctx.settings.get(key)
    return DEFAULTS[key] if value is None else value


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
        self.talk = speak.LevelTalk()            # when the level is worth saying aloud (SPEAK)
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
        self.talk.reset()

    def tick(self) -> None:
        level = self.page._level()
        if level is None:
            self.bar.show_level(None, None, "NO SIGNAL READING: CONNECT A RECEIVER ON THE RIG PAGE")
            self.tone.set(0.0)
            return
        frac = self.scale.frac(level)
        first, peak_now = self.talk.said is None, self.best is not None and level > self.best
        self.best = level if self.best is None else max(self.best, level)
        if opt(self.ctx, "fox_speak") and self.talk.due(level, time.monotonic()):
            self.page.say(("Signal " if first else "") + speak.level_words(level) + (", strongest" if peak_now else ""))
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
        self.page.speaker.hush()
        self.page._listen(False)
        super().done(result)


class ReportDialog(QDialog):
    """What one other hunter reports: who, where they stand, and which way the signal is from there."""

    def __init__(self, parent, page, draft: dict):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx = page, page.ctx
        self.row = draft.get("row")              # the bearing being changed, or None for a new one
        self.kept: foxhunt.Bearing | None = None
        self.pick: dict | None = None            # set when the place is to be tapped on the map
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("ANOTHER HUNTER'S BEARING" if self.row is None else "CHANGE A HUNTER'S BEARING", "title"))
        note = label("Have them say where they are standing and which way the signal is from there. It goes on the "
                     "map as a pin with a cone.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.who = QLineEdit(draft.get("who", ""))
        self.who.setPlaceholderText("callsign or name")
        self.who.setMaxLength(10)
        self.bearing = QLineEdit(draft.get("bearing", ""))
        self.bearing.setPlaceholderText("0 to 360")
        self.way = TouchCombo()
        for key, text in WAYS:
            self.way.addItem(text, key)
        self.way.select_data(draft.get("way") or self.ctx.settings.get("fox_bearing_way") or "true")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("WHO", self.who), 3)
        top.addLayout(field("BEARING, DEGREES", self.bearing), 2)
        top.addLayout(field("THE BEARING IS", self.way), 4)
        lay.addLayout(top)
        self.place = QLineEdit(draft.get("place", ""))
        self.place.setPlaceholderText("37.1290, -84.0830   or   N37 07.740 W084 04.980   or   EM77wd")
        self.place.returnPressed.connect(self._keep)
        self.cone = TouchCombo()
        for width, text in foxhunt.CONE_CHOICES:
            self.cone.addItem(text, width)
        self.cone.select_data(draft.get("width") or foxhunt.CONE_DEG)
        mid = QHBoxLayout()
        mid.setSpacing(8)
        mid.addLayout(field("WHERE THEY ARE: LATITUDE, LONGITUDE (OR TAP THE MAP)", self.place), 5)
        mid.addLayout(field("HOW SURE: THE CONE", self.cone), 3)
        lay.addLayout(mid)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.map_btn = button("TAP THE MAP", on_click=self._on_map)
        row.addWidget(self.map_btn)
        self.ok = button("KEEP IT", "primary", on_click=self._keep)
        row.addWidget(self.ok)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 40) if win else 700)

    def draft(self) -> dict:
        return {"row": self.row, "who": self.who.text().strip(), "bearing": self.bearing.text().strip(),
                "way": self.way.currentData(), "place": self.place.text().strip(), "width": self.cone.currentData()}

    def _on_map(self) -> None:
        self.pick = self.draft()
        self.accept()

    def _keep(self) -> None:
        try:
            typed = float(self.bearing.text().replace("°", "").strip())
            if not 0 <= typed <= 360:
                raise ValueError
        except ValueError:
            self.ctx.error("The bearing they read to the signal: 0 to 360 degrees.")
            return
        try:
            lat, lon = foxhunt.parse_place(self.place.text())
        except ValueError:
            self.ctx.error("Where they are, as LATITUDE, LONGITUDE (37.1290, -84.0830), in degrees and minutes "
                           "(N37 07.740 W084 04.980), or as a grid locator. Or tap TAP THE MAP and point.")
            return
        here, _ = self.page.here()
        if here is not None:
            away = foxhunt.distance_bearing(here[0], here[1], lat, lon)[0]
            if away > foxhunt.FAR_M:
                self.ctx.error(f"That place is {foxhunt.miles_text(away)} from you. West longitude and south latitude "
                               "need a minus sign (or a W or an S): 37.1290, -84.0830.")
                return
        compass = self.way.currentData() == "compass"
        self.ctx.settings.set("fox_bearing_way", "compass" if compass else "true")
        true = geomag.true_heading(typed, lat, lon, 0.0, timesync.now()) if compass else typed % 360
        who = self.who.text().strip() or f"HUNTER {len({b.who for _, b in self.page.hunt.others()}) + 1}"
        old = self.page.hunt.bearings[self.row] if self.row is not None else None
        self.kept = foxhunt.Bearing(lat, lon, round(true, 1) % 360, when=old.when if old else timesync.now(),
                                    by_hand=True, who=who, width=float(self.cone.currentData()),
                                    magnetic=typed % 360 if compass else None)
        self.accept()


class CollabDialog(QDialog):
    """COLLABORATE: the bearings the other hunters have reported, and the operator's own in the
    words to pass back to them."""

    def __init__(self, parent, page):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.page, self.ctx = page, page.ctx
        self.picking = False                     # closed so that a place can be tapped on the map
        self.changed = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("COLLABORATE: BEARINGS FROM OTHER HUNTERS", "title"))
        note = label("Each hunter's place and bearing is a pin with a cone on the map. Where the most cones overlap "
                     "the map is left clear: the fox is most likely there.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.setMinimumHeight(88)
        self.list.currentRowChanged.connect(self._row)
        self.list.itemDoubleClicked.connect(lambda _item: self._change())
        lay.addWidget(self.list, 1)
        self.mine = label("", "status")
        self.mine.setWordWrap(True)
        lay.addWidget(self.mine)
        # on the air: every hunter's program sends its own bearing, and takes in the others'
        self.talk = QLineEdit()
        self.talk.setPlaceholderText("empty = where the radio is")
        self.talk.editingFinished.connect(self._talk_typed)
        self.go_btn = button("", on_click=self._go)
        self.send_btn = button("SEND MINE", "primary", on_click=self._send)
        air = QHBoxLayout()
        air.setSpacing(6)
        air.addLayout(field("REPORTS GO OUT ON, MHz (FM)", self.talk), 3)
        air.addWidget(self.go_btn, 4, Qt.AlignBottom)
        air.addWidget(self.send_btn, 2, Qt.AlignBottom)
        lay.addLayout(air)
        self.take_btn = button("TAKE IN REPORTS HEARD", checkable=True)
        self.take_btn.setChecked(bool(opt(self.ctx, "fox_take_reports")))
        self.take_btn.toggled.connect(self._take)
        self.auto_btn = button("SEND EACH BEARING I TAKE", checkable=True)
        self.auto_btn.setChecked(bool(page.auto_send))
        self.auto_btn.toggled.connect(self._auto)
        switches = QHBoxLayout()
        switches.setSpacing(6)
        switches.addWidget(self.take_btn)
        switches.addWidget(self.auto_btn)
        lay.addLayout(switches)
        self.watch = QTimer(self)                # reports come in, and the radio moves, while this window is open
        self.watch.timeout.connect(self._watch)
        self.watch.start(400)
        self._seen = None
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CLOSE", on_click=self.accept))
        self.del_btn = button("DELETE", "danger", on_click=self._delete)
        self.edit_btn = button("CHANGE", on_click=self._change)
        self.add_btn = button("ADD A HUNTER", "primary", on_click=self._add)
        for b in (self.del_btn, self.edit_btn, self.add_btn):
            row.addWidget(b)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 40) if win else 700)
        self._fill()

    def _fill(self) -> None:
        self.rows = [i for i, _ in self.page.hunt.others()]
        keep = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for i, b in self.page.hunt.others():
            said = f"{b.bearing:03.0f}° true" + (f" ({b.magnetic:03.0f}° by compass)" if b.magnetic is not None else "")
            air = {"radio": "  ON AIR", "internet": "  INTERNET"}.get(b.heard, "")
            self.list.addItem(f"{i + 1}  {b.who:<10} {abs(b.lat):.5f}{'N' if b.lat >= 0 else 'S'} "
                              f"{abs(b.lon):.5f}{'E' if b.lon >= 0 else 'W'}  {said}  ±{foxhunt.cone_width(b) / 2:g}°{air}")
        if not self.rows:
            self.list.addItem("Nobody else's bearing yet: tap ADD A HUNTER, or wait for one sent on the air.")
        self.list.blockSignals(False)
        self.list.setCurrentRow(keep if 0 <= keep < len(self.rows) else len(self.rows) - 1)
        self._row(self.list.currentRow())
        own = self.page.hunt.mine()
        if own:
            b = own[-1]
            dec = geomag.declination(b.lat, b.lon, 0.0, timesync.now())[0]
            self.mine.setText("YOURS TO PASS ON: " + foxhunt.report_text(b, dec))
        else:
            self.mine.setText("Your own last bearing is shown here, in the words to pass to the others, once you "
                              "have taken one.")
        self._seen = self._state()
        if not self.talk.hasFocus():
            hz = self.page.talk_hz()
            self.talk.setText(f"{hz / 1e6:.4f}" if hz else "")
        self.go_btn.setText("BACK TO THE FOX" if self.page._away is not None else "GO TO THE TALK FREQUENCY")

    def _state(self):
        return (len(self.page.hunt.bearings), [(b.who, b.lat, b.lon, b.bearing) for b in self.page.hunt.bearings],
                self.page._away is not None)

    def _watch(self) -> None:
        if self._state() != self._seen:
            self._fill()

    def _talk_typed(self) -> None:
        text = self.talk.text().strip()
        try:
            hz = parse_mhz(text) if text else 0
        except ValueError:
            self.ctx.error("The frequency the hunters talk on, in megahertz, such as 146.520. Empty = wherever the "
                           "radio is.")
            hz = self.page.talk_hz()
        if hz != self.page.talk_hz():
            self.ctx.set("fox_talk_hz", int(hz))
        self.talk.setText(f"{hz / 1e6:.4f}" if hz else "")

    def _go(self) -> None:
        self._talk_typed()
        self.page.go_talk(self.page._away is None)
        self._fill()

    def _send(self) -> None:
        self._talk_typed()
        self.page.send_mine()

    def _take(self, on: bool) -> None:
        self.ctx.set("fox_take_reports", bool(on))

    def _auto(self, on: bool) -> None:
        self._talk_typed()
        self.page.set_auto_send(bool(on))
        if self.auto_btn.isChecked() != self.page.auto_send:
            self.auto_btn.blockSignals(True)
            self.auto_btn.setChecked(self.page.auto_send)
            self.auto_btn.blockSignals(False)

    def done(self, result):
        self.watch.stop()
        if self.talk.hasFocus():
            self._talk_typed()
        super().done(result)

    def _row(self, row: int) -> None:
        on = 0 <= row < len(self.rows)
        self.del_btn.setEnabled(on)
        self.edit_btn.setEnabled(on)

    def _ask(self, draft: dict) -> None:
        got = self.page.ask_report(self, draft)
        if got == "pick":
            self.picking = True
            self.accept()
        elif got == "kept":
            self.changed = True
            self._fill()
            if draft.get("row") is None:
                self.list.setCurrentRow(len(self.rows) - 1)

    def _add(self) -> None:
        self._ask({})

    def _change(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.rows):
            self._ask(self.page.draft_of(self.rows[row]))

    def _delete(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.rows):
            self.page.hunt.remove(self.rows[row])
            self.changed = True
            self._fill()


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
        self.clear: QPainterPath | None = None   # where the most cones overlap: left clear, so the ground shows
        self.agree = 0                           # how many cones overlap there
        self._cone_key = None
        self._cone_paths: list = []
        self._shade: QPainterPath | None = None

    def mouseReleaseEvent(self, e):
        tapped = self._press is not None and not self._dragged
        super().mouseReleaseEvent(e)
        if tapped and self.on_tap is not None:
            self.on_tap(*self.latlon(e.position().x(), e.position().y()))

    def _reach(self, b=None) -> float:
        """How long to draw a bearing's line and cone, metres: well past the crossing, or right
        across the view from wherever it was taken."""
        across = 2.2 * max(self.width(), self.height()) * self.metres_per_pixel()
        if b is None:
            return max(3000.0, across)
        away = foxhunt.distance_bearing(b.lat, b.lon, *self.centre)[0]
        return max(3000.0, min(foxhunt.FAR_M, away) + across)

    def _cones(self) -> None:
        """Each bearing's cone as a shape on the screen, the part of them to shade, and the part
        to leave clear: where the most of them overlap (two at least)."""
        key = (self.centre, self.zoom, self.width(), self.height(),
               tuple((b.lat, b.lon, b.bearing, foxhunt.cone_width(b)) for b in self.bearings))
        if key == self._cone_key:
            return
        self._cone_key = key
        self._cone_paths = []
        levels: list = []                        # levels[k - 1]: the ground at least k cones cover
        for b in self.bearings:
            path = QPainterPath()
            path.addPolygon(QPolygonF([self.xy(lat, lon) for lat, lon in foxhunt.cone(b, self._reach(b))]))
            path.closeSubpath()
            self._cone_paths.append(path)
            for k in range(len(levels), 0, -1):
                deeper = levels[k - 1].intersected(path)
                box = deeper.boundingRect()
                if deeper.isEmpty() or box.width() * box.height() < 4.0:
                    continue
                if k == len(levels):
                    levels.append(deeper)
                else:
                    levels[k] = levels[k].united(deeper)
            if levels:
                levels[0] = levels[0].united(path)
            else:
                levels.append(path)
        self.agree = len(levels) if len(levels) >= 2 else 0
        self.clear = levels[-1] if self.agree else None
        self._shade = None if not levels else levels[0].subtracted(self.clear) if self.agree else levels[0]

    def colour_of(self, i: int) -> str:
        """The colour a bearing is drawn in: the operator's own in one, each other hunter in one of theirs."""
        c, b = self.pal, self.bearings[i]
        if i == self.chosen_row:
            return c["home"]
        if not b.who:
            return c["plane"]
        names = []
        for other in self.bearings:
            if other.who and other.who not in names:
                names.append(other.who)
        return c[OTHERS[names.index(b.who) % len(OTHERS)]]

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
        # the cones: shaded where one bearing alone says the fox may be, and left clear where the
        # most of them agree, so that the ground there can be read
        self._cones()
        if self._shade is not None:
            shade = QColor(c["plane"])
            shade.setAlpha(SHADE_ALPHA)
            p.fillPath(self._shade, shade)
        if self.clear is not None:               # nothing at all is drawn inside the clear patch
            outside = QPainterPath()
            outside.addRect(QRectF(self.rect()).adjusted(-2, -2, 2, 2))
            p.setClipPath(outside.subtracted(self.clear))
        for i, b in enumerate(self.bearings):
            edge = QColor(self.colour_of(i))
            edge.setAlpha(170)
            p.setPen(QPen(edge, 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawPath(self._cone_paths[i])
        for i, b in enumerate(self.bearings):
            a = self.xy(b.lat, b.lon)
            z = self.xy(*foxhunt.ahead(b.lat, b.lon, b.bearing, self._reach(b)))
            colour = QColor(self.colour_of(i))
            if b.who:                            # another hunter's: the cone says it, a thin line down its middle
                p.setPen(QPen(colour, 1.2, Qt.DotLine))
                p.drawLine(a, z)
                continue
            p.setPen(QPen(QColor(c["halo"]), 4.5))
            p.drawLine(a, z)
            p.setPen(QPen(colour, 2.5, Qt.DashLine if b.by_hand else Qt.SolidLine))
            p.drawLine(a, z)
        if self.clear is not None:               # its edge: the half of the line that falls outside it
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(c["halo"]), 7.0))
            p.drawPath(self.clear)
            p.setPen(QPen(QColor(c["home"]), 4.0))
            p.drawPath(self.clear)
        p.setClipping(False)
        for i, b in enumerate(self.bearings):
            a = self.xy(b.lat, b.lon)
            colour = QColor(self.colour_of(i))
            p.setPen(QPen(QColor(c["halo"]), 1.6))
            p.setBrush(colour)
            if b.who:                            # a pin, with who it is
                pin = QPainterPath()
                pin.addEllipse(QPointF(a.x(), a.y() - 16.0), 8.0, 8.0)
                point = QPainterPath()
                point.addPolygon(QPolygonF([a, QPointF(a.x() - 6.5, a.y() - 12.0), QPointF(a.x() + 6.5, a.y() - 12.0)]))
                point.closeSubpath()
                p.drawPath(pin.united(point))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(c["halo"]))
                p.drawEllipse(QPointF(a.x(), a.y() - 16.0), 3.0, 3.0)
                self._text(p, a.x() + 11, a.y() - 12, f"{i + 1} {b.who}", font, c["text"], c["halo"])
            else:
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
            arm = 9
            if self.clear is None:               # no clear patch to say how unsure it is: the circle does
                r = max(10.0, min(4000.0, self.fix.error_m / self.metres_per_pixel()))
                fill = QColor(c["home"])
                fill.setAlpha(38)
                p.setPen(QPen(QColor(c["home"]), 1.5, Qt.DashLine))
                p.setBrush(fill)
                p.drawEllipse(mid, r, r)
            else:                                # the ground in the patch is to be seen: a small mark, and only
                arm = 5                          # when the crossing worked out falls outside the patch
                patch = next((piece for piece in self.clear.toSubpathPolygons()
                              if piece.containsPoint(mid, Qt.OddEvenFill)), None)
                if patch is not None:            # inside it: the patch is the mark, its name beside it
                    box = patch.boundingRect()
                    self._text(p, box.right() + 6, mid.y() + 4, "FOX", font, c["home"], c["halo"])
                    return
            p.setPen(QPen(QColor(c["halo"]), arm / 2 + 0.5))
            for dx, dy in ((arm, arm), (arm, -arm)):
                p.drawLine(QPointF(mid.x() - dx, mid.y() - dy), QPointF(mid.x() + dx, mid.y() + dy))
            p.setPen(QPen(QColor(c["home"]), arm / 3))
            for dx, dy in ((arm, arm), (arm, -arm)):
                p.drawLine(QPointF(mid.x() - dx, mid.y() - dy), QPointF(mid.x() + dx, mid.y() + dy))
            self._text(p, mid.x() + arm + 4, mid.y() + 4, "FOX", font, c["home"], c["halo"])


class FoxPage(QWidget):
    _spoken = Signal(object, int)                # a sentence's sound, from the speaker's thread

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._fox_hz = 0                         # the fox's frequency, once chosen here in step 1
        self._away = None                        # where the radio was before it went to the talk frequency
        self._sending: dict | None = None        # a report on its way out
        self._sound_on = False
        self._preface = ""
        self.auto_send = False                   # SEND EACH BEARING I TAKE: off at every start, it transmits by itself
        if ctx.settings.get("fox_auto_send"):
            ctx.settings.set("fox_auto_send", False)
        self.speaker = speak.Speaker(self._spoken.emit, ctx.error)
        self._spoken.connect(lambda samples, rate: ctx.play_sound(samples, rate))
        self.hunt = foxhunt.Hunt()
        self.survey = df.Survey()
        self.result: tuple | None = None         # (bearing, contrast dB, peak level dB) of the sweep just made
        self.spot: tuple[float, float] | None = None     # where the operator is, if said by a tap on the map
        self._draft: dict | None = None          # another hunter's report, waiting for a tap on the map for its place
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
        for text, fn in (("ME", self._show_me), ("ALL", self._show_all)):
            b = button(text, on_click=fn)
            b.setFixedWidth(50)
            zoom.addWidget(b)
        self.speak_btn = button("SPEAK", checkable=True)                        # level, bearing and distance said aloud
        self.speak_btn.setFixedWidth(72)
        self.speak_btn.setChecked(bool(opt(ctx, "fox_speak")))
        self.speak_btn.toggled.connect(self._speak_toggled)
        zoom.addWidget(self.speak_btn)
        self.collab_btn = button("COLLABORATE", on_click=self._collaborate)     # the other hunters' bearings
        self.collab_btn.setMinimumWidth(60)
        zoom.addWidget(self.collab_btn, 1)
        self.where = label("", "note")
        self.where.setWordWrap(True)
        self.where.setMinimumWidth(40)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.map, 1)
        left.addWidget(self.where)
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
        ctx.positionHeard.connect(self._packet)          # packets decoded from the radio, on whatever page
        ctx.aprsNet.connect(self._net)                   # and from the APRS internet feed, when that is on
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._shown_once = False
        self._said_fix = self.hunt.fix()[0]              # what is already known is not announced at the start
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
        n = len(self.hunt.mine())                # the first three are the operator's own doing
        placed = self.spot is not None or getattr(self.ctx.time, "gps_fix", None) is not None
        return [bool(rig.connected and (self._freq_set or n)), bool(placed or n), bool(n or self.result is not None),
                self.hunt.fix()[0] is not None]

    def _show_steps(self) -> None:
        rig, done = self.ctx.rig, self.steps()
        nxt = done.index(False) if False in done else -1
        tick = "\u2713 "
        if rig.connected and self._away is not None:
            self.freq_btn.setText("1  ON THE TALK FREQUENCY")
        elif rig.connected and rig.state.freq:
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
        others = len(self.hunt.others())
        self.collab_btn.setText("NOW TAP THE MAP" if self._draft is not None else
                                f"COLLABORATE: {others}" if others else "COLLABORATE")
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
        self._fox_hz, self._away = int(hz), None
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
            self._own_kept()
            self.list.setCurrentRow(self.list.count() - 1)
            n = len(self.hunt.bearings)
            self.text.setText(f"Bearing {n} kept. " + ("Step 4: move a good way across the line of it, tap WHERE AM "
                                                       "I and the map there, and take another." if n == 1 else
                                                       "Another from somewhere else will tighten it."))
            self._show_all()

    # ---- the other hunters ---------------------------------------------------------------------------------
    def draft_of(self, row: int) -> dict:
        """A kept report as the boxes of its window."""
        b = self.hunt.bearings[row]
        compass = b.magnetic is not None
        return {"row": row, "who": b.who, "bearing": f"{b.magnetic if compass else b.bearing:g}",
                "way": "compass" if compass else "true", "place": foxhunt.place_text(b.lat, b.lon),
                "width": foxhunt.cone_width(b)}

    def ask_report(self, parent, draft: dict) -> str:
        """The window for one hunter's report. "kept" when it went into the hunt, "pick" when its
        place is to be tapped on the map first (the window comes back after the tap), else ""."""
        dlg = ReportDialog(parent, self, draft)
        if dlg.exec() != QDialog.Accepted:
            return ""
        if dlg.pick is not None:
            self._draft = dlg.pick
            return "pick"
        if dlg.row is None:
            self.hunt.add(dlg.kept)
        else:
            self.hunt.replace(dlg.row, dlg.kept)
        self._refresh()
        return "kept"

    def _collaborate(self) -> None:
        if self._draft is not None:              # tapped again instead of the map: the report waiting is dropped
            self._draft = None
            self._show_steps()
        dlg = CollabDialog(self.window(), self)
        dlg.exec()
        self._refresh()
        if dlg.picking and self._draft is not None:
            self.spot_btn.setChecked(False)
            self.ctx.info(f"Now tap the map where {self._draft.get('who') or 'the other hunter'} is standing. Zoom in "
                          "first to be exact.")
            self._show_steps()
        elif dlg.changed:
            self._show_all()

    def _tapped(self, lat: float, lon: float) -> None:
        if self._draft is not None:
            draft, self._draft = self._draft, None
            draft["place"] = foxhunt.place_text(lat, lon)
            self._show_steps()
            if self.ask_report(self.window(), draft) == "pick":
                self.ctx.info("Now tap the map where they are standing.")
                self._show_steps()
            return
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
        QTimer.singleShot(0, self._sync_sound)   # the page being left lets go of the sound after this one shows
        if not self._shown_once:
            self._shown_once = True
            self._show_all() if self.hunt.bearings else self._show_me() if self.here()[0] else None
        if not self.text.text():
            self.text.setText("Follow the numbers: 1 the fox's frequency, 2 where you are, 3 a bearing (SWEEP turns "
                              "the rotator once round; HAND-HELD is for an antenna in your hand), 4 the same again "
                              "from somewhere else.")

    def hideEvent(self, e):
        self.timer.stop()
        self._draft = None
        self._stop_sweep("")
        self._listen(False)
        self._send_over("", stop=True)
        self.speaker.hush()
        if self._sound_on:                       # stops the engine unless the page taking over wants it
            self._sound_on = False
            self.ctx.release_audio("fox")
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
            strength = b.who[:7] if b.who else f"{b.contrast_db:3.0f}dB" if b.contrast_db is not None else " hand"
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
        self._speak_fix(fix, here)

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
        self._sync_sound()
        self._send_step()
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
                self.say(f"Strongest at {speak.bearing_words(bearing)}." if clear else "No clear direction.")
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

    # ---- said aloud -------------------------------------------------------------------------------------------
    def say(self, text: str) -> None:
        """Say a sentence on the computer's own speaker, if SPEAK is on."""
        if opt(self.ctx, "fox_speak"):
            self.speaker.say(text)

    def _speak_toggled(self, on: bool) -> None:
        self.ctx.set("fox_speak", bool(on))
        if on:
            self.speaker.say("Speaking is on.")
            self.ctx.info("SPEAK is on: the signal level (hand-held), the bearing of a sweep, the distance to the "
                          "fox and reports taken in are said aloud on this computer's speaker.")
        else:
            self.speaker.hush()
            self.ctx.stop_sound()

    def _speak_fix(self, fix, here) -> None:
        """The distance and bearing to the fox, when the crossing is new or has moved a good deal."""
        preface, self._preface = self._preface, ""
        words = ""
        if fix is None:
            self._said_fix = None
        elif here is not None:
            metres, bearing = foxhunt.distance_bearing(here[0], here[1], fix.lat, fix.lon)
            old = self._said_fix
            moved = None if old is None else foxhunt.distance_bearing(old.lat, old.lon, fix.lat, fix.lon)[0]
            if moved is None or moved > max(100.0, 0.2 * metres):
                self._said_fix = fix
                words = f"The fox is {speak.distance_words(metres)} away, toward {speak.bearing_words(bearing)}."
        if preface or words:
            self.say(" ".join(x for x in (preface, words) if x))

    # ---- reports on the air: COLLABORATE without reading numbers to each other ----------------------------------
    def talk_hz(self) -> int:
        """The frequency the hunters send their reports on (0 = wherever the radio is)."""
        try:
            return max(0, int(opt(self.ctx, "fox_talk_hz") or 0))
        except (TypeError, ValueError):
            return 0

    def fox_hz(self) -> int:
        """The fox's frequency if it is known (0 if not): the one chosen in step 1, else where a
        radio the computer tunes is sitting, unless that is the talk frequency."""
        if self._fox_hz:
            return self._fox_hz
        rig = self.ctx.rig
        if not rig.connected or not (rig.cat or self.ctx.sdr_rx()) or not rig.state.freq:
            return 0
        for back in (self._away, (self._sending or {}).get("back")):
            if back is not None:
                return int(back[0])
        talk = self.talk_hz()
        return 0 if talk and abs(int(rig.state.freq) - talk) <= 1500 else int(rig.state.freq)

    def _sync_sound(self) -> None:
        """While this page shows, the connected radio's sound runs (as on the MAP page): it is what
        hears the other hunters' packets, and what a report of ours is played into."""
        ctx, rig = self.ctx, self.ctx.rig
        p = rig.preset if rig.connected else None
        want = self.isVisible() and self.timer.isActive() and p is not None and not rig.receive_only and \
            (p.model.protocol == "sim" or bool(p.rx_in))     # never "whatever Windows' microphone is"
        if want and (not self._sound_on or not ctx.audio.running) and not ctx.audio.tx_active:
            ctx.hold_audio("fox")
            if not ctx.audio.running:
                ctx.audio.scene = None
                ctx.audio.start(p.rx_in, p.audio_out, sim=p.model.protocol == "sim")
        elif not want and self._sound_on:
            ctx.release_audio("fox")
        self._sound_on = bool(want)

    def _where(self) -> tuple:
        st = self.ctx.rig.state
        return int(st.freq or 0), st.mode, self.ctx.sdr.mode if self.ctx.sdr_rx() else ""

    def _put(self, hz: int, mode, sdr_mode: str = "") -> None:
        rig = self.ctx.rig
        if hz:
            rig.set_freq(hz)
        if self.ctx.sdr_rx():
            self.ctx.set_sdr_mode(sdr_mode or sdr.NFM)
        elif mode is not None:
            rig.set_mode(mode)

    def _on_talk(self) -> bool:
        """True when a radio the computer tunes is on the talk frequency in FM (a radio tuned by
        hand is trusted to be)."""
        rig, talk = self.ctx.rig, self.talk_hz()
        if not rig.cat:
            return True
        st = rig.state
        fm = (st.mode.value if st.mode else "") in ("FM", "DATA-FM")
        return fm and (not talk or abs(int(st.freq) - talk) <= 1500)

    def go_talk(self, there: bool) -> None:
        """Put the receiver on the talk frequency to listen for reports, or back on the fox."""
        rig = self.ctx.rig
        if not rig.connected:
            self.ctx.error("Connect a radio on the RIG page first.")
            return
        if self.survey.state in RUNNING or self._sending is not None:
            self.ctx.error("Not during a sweep, nor while a report is going out.")
            return
        if not there:
            back, self._away = self._away, None
            if back is not None:
                self._put(*back)
                self._listen(False)
                self.ctx.info(f"Back on the fox: {back[0] / 1e6:.4f} MHz."
                              + ("" if rig.cat or self.ctx.sdr_rx() else " Set the radio to it yourself."))
            self._show_steps()
            return
        talk = self.talk_hz()
        if not talk:
            self.ctx.error("No talk frequency is set: type the one the hunters agreed on into the box first.")
            return
        self._away = self._where()
        self._put(talk, Mode.FM)
        self._listen(bool(self.ctx.sdr_rx()))        # an SDR receiver has to be kept running to hear them
        if rig.cat or self.ctx.sdr_rx():
            self.ctx.info(f"Listening on the talk frequency, {talk / 1e6:.4f} MHz FM. BACK TO THE FOX returns.")
        else:
            self.ctx.info(f"Set the radio to {talk / 1e6:.4f} MHz FM yourself: the computer cannot tune this one.")
        self._show_steps()

    def set_auto_send(self, on: bool) -> None:
        if on:
            why = self.can_report()
            if why:
                self.ctx.error(why)
                on = False
        self.auto_send = bool(on)
        self.ctx.settings.set("fox_auto_send", self.auto_send)
        if on:
            talk = self.talk_hz()
            self.ctx.info("Each bearing of your own is now TRANSMITTED as soon as it is kept, as "
                          f"{self.ctx.aprs_call()}, " + (f"on {talk / 1e6:.4f} MHz" if talk else "wherever the radio is")
                          + ". It is off again when the program is next started.")

    def _own_kept(self) -> None:
        if self.auto_send:
            QTimer.singleShot(0, lambda: self.send_mine(auto=True))

    def can_report(self) -> str:
        """"" when a report can go out now, otherwise why not, in words for the operator."""
        ctx, rig = self.ctx, self.ctx.rig
        if not rig.connected:
            return "Connect a radio that can transmit on the RIG page first: reports go out through it."
        if rig.receive_only:
            return ("This is a receiver: it takes in the other hunters' reports, but nothing can be sent with it. "
                    "Read yours to them instead.")
        if not ctx.aprs_call():
            return "Set your callsign in SETUP > STATION first."
        if self.survey.state in RUNNING:
            return "Not during a sweep: the receiver has to stay on the fox."
        if self._sending is not None:
            return "A report is going out already."
        if rig.cat and not self.talk_hz() and not self._on_talk():
            mode = rig.state.mode.value if rig.state.mode else "another mode"
            return (f"Reports are sent in FM, and the radio is in {mode}. Type the frequency the hunters talk on into "
                    "the box in COLLABORATE: the radio then goes there to send and comes back.")
        return ""

    def report_payload(self, b) -> str:
        """The text that goes out for a bearing, as protected as the SECURE page says. ValueError,
        in words, when it cannot go in one packet."""
        hz = self.fox_hz()
        payload = ""
        for line in ([foxhunt.report_line(b, hz)] if hz else []) + [foxhunt.report_line(b)]:
            try:
                payload = self.ctx.protect_text(line)
            except secure.SecureError as e:
                raise ValueError(str(e)) from None
            if len(payload.encode("utf-8")) <= foxhunt.REPORT_MAX:
                return payload
        raise ValueError(f"With the protection armed on the SECURE page the report is {len(payload)} characters, and "
                         f"one packet carries {foxhunt.REPORT_MAX}. NOTHING WAS SENT: it is not sent in clear "
                         "behind your back. Read it to them, or put the SECURE page in CLEAR to send it openly.")

    def send_mine(self, auto: bool = False) -> bool:
        """Transmit the operator's own last bearing as a packet for the other hunters' programs."""
        why = self.can_report()
        own = self.hunt.mine()
        if not why and not own:
            why = "You have no bearing of your own yet: take one first (step 3)."
        if why:
            self.ctx.error(("The bearing was not sent. " if auto else "") + why)
            return False
        b = own[-1]
        try:
            info = ax25.message_info(foxhunt.REPORT_GROUP, self.report_payload(b))
            frame = ax25.aprs_frame(self.ctx.aprs_call(), info, [])      # no path: nothing repeats it further
        except ValueError as e:
            self.ctx.error(str(e))
            return False
        back = None
        if not self._on_talk():                  # go there, send, and come back to the fox
            back = self._where()
            self._put(self.talk_hz(), Mode.FM)
        self._sending = {"frame": frame, "bearing": b, "back": back, "stage": "ready",
                         "until": time.monotonic() + SEND_WAIT_S}
        self._sync_sound()
        self._send_step()
        return True

    def _send_step(self) -> None:
        """A report on its way out, one step further (from the page's timer)."""
        s = self._sending
        if s is None:
            return
        ctx, rig = self.ctx, self.ctx.rig
        digi = self.window().digi_page
        now = time.monotonic()
        if not rig.connected:
            self._send_over("The radio went away: the report was not sent.")
        elif s["stage"] == "ready":
            if self._on_talk() and ctx.audio.running and not ctx.audio.tx_active and not digi.tx_pending:
                try:
                    sound = ax25.modulate(s["frame"], amplitude=digi.amplitude())
                except ValueError as e:
                    self._send_over(f"That cannot be sent as a packet: {e}")
                    return
                if digi.transmit(sound, kind="PKT"):
                    s["stage"], s["until"] = "sending", now + 0.6
                else:
                    self._send_over("")              # the reason has been said already
            elif now > s["until"]:
                self._send_over("The report was not sent: " + (
                    "the radio's sound is not running (check its two sound devices in SETUP > RADIOS)."
                    if self._on_talk() else "the radio did not get to the talk frequency in FM."))
        elif s["stage"] == "sending":
            if now > s["until"] and not ctx.audio.tx_active and not digi.tx_pending and not rig.state.ptt:
                b = s["bearing"]
                self._send_over("")
                self.ctx.info(f"Your bearing {b.bearing:03.0f}° from {foxhunt.place_text(b.lat, b.lon)} was sent as "
                              f"{ctx.aprs_call()}" + (", and the radio is back on the fox." if s["back"] else "."))

    def _send_over(self, problem: str, stop: bool = False) -> None:
        s, self._sending = self._sending, None
        if s is None:
            return
        if stop and s["stage"] == "sending":
            self.window().digi_page.stop_tx()
        if s["back"] is not None and self.ctx.rig.connected:
            self._put(*s["back"])
        if problem:
            self.ctx.error(problem)

    def _packet(self, kind: str, rep) -> None:   # a decoder's report, on the GUI thread
        if kind == "aprs-msg":
            self._aprs(rep, "radio")

    def _net(self, rep, _state: str) -> None:    # the APRS internet feed
        if rep is not None and getattr(rep, "lat", None) is None:
            self._aprs(rep, "internet")

    def _aprs(self, rep, via: str) -> None:
        if getattr(rep, "kind", "") == "message" and (rep.addressee or "").upper() == foxhunt.REPORT_GROUP:
            self.report_heard(rep.source or "", rep.text or "", via)

    def report_heard(self, sender: str, text: str, via: str = "radio") -> str:
        """What another hunter's program sent: the sender's callsign and the message text. It
        becomes a pin and cone like one typed in. Returns what was done with it: "new",
        "replaced", or why it was left out ("off", "unread", "junk", "own", "repeat",
        "other fox", "far")."""
        if not opt(self.ctx, "fox_take_reports"):
            return "off"
        finding = self.ctx.inspect(text)
        if finding is not None:                  # sent protected: read only if it opens
            if finding.opened is None:
                return "unread"
            text = finding.opened.text
        try:
            report = foxhunt.parse_report(text)
        except ValueError:
            return "junk"
        what, row = foxhunt.take_in(self.hunt, sender, report, me=self.ctx.aprs_call(), fox_hz=self.fox_hz(),
                                    now=timesync.now(), via=via, here=self.here()[0])
        if row < 0:
            return what
        b = self.hunt.bearings[row]
        self.ctx.info(f"{b.who} reports the fox toward {b.bearing:03.0f}° from where they are"
                      + (" (a newer bearing from the same spot)" if what == "replaced" else "")
                      + (", by the internet feed" if via == "internet" else "") + f": pin {row + 1} on the FOX map.")
        self._preface = f"{speak.callsign_words(b.who)} reports {speak.bearing_words(b.bearing)}."
        self._refresh()
        return what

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
        self._own_kept()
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
            "For a bearing of your own taken by ear or with a compass. Another hunter's goes in with COLLABORATE.")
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
            else:
                at = foxhunt.parse_place(place)
        except ValueError:
            self.ctx.error("A bearing from 0 to 360, and a place as LAT, LON (37.1290, -84.0830) or a grid locator.")
            return
        self.hunt.add(foxhunt.Bearing(at[0], at[1], bearing % 360, when=timesync.now(), by_hand=True))
        self._refresh()
        self._own_kept()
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
        self._fox_hz = 0
        self.keep_btn.setEnabled(False)
        self.map.readings = {}
        self.text.setText("A new hunt. Tune to the transmitter and tap SWEEP.")
        self._refresh()
