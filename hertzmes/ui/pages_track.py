"""SAT and ROTOR pages."""

from __future__ import annotations

import math
import threading
import time
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QSizePolicy, QVBoxLayout, QWidget)

from .. import df, foxhunt, moonsun, openrotator, sat, sdr, timesync
from ..rig import Mode
from .rotator_tools import RotatorTools
from .widgets import (FormDialog, PolarView, TouchCombo, button, confirm, field, grid_of, label, restyle,
                      touch_scroll)


PREPOSITION_S = 300.0        # how long before a pass the rotator is turned to where the satellite rises
DOPPLER_CAT, DOPPLER_MANUAL = "DOPPLER > RIG", "DIAL PROMPTS"
STEPS = (2500, 5000, 6250, 10000, 12500)         # tuning steps a hand-tuned FM radio offers, Hz


def _value(caption: str):
    box = QVBoxLayout()
    box.setSpacing(0)
    box.addWidget(label(caption, "caption"))
    v = label("--", "value")
    box.addWidget(v)
    return box, v


class RotorPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.view = PolarView(ctx.colors)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.view.pointRequested.connect(self._tap)

        az_box, self.az = _value("AZIMUTH")
        el_box, self.el = _value("ELEVATION")
        tg_box, self.tgt = _value("TARGET")
        vals = QHBoxLayout()
        vals.addLayout(az_box)
        vals.addLayout(el_box)
        vals.addLayout(tg_box)

        points = [("NW", 315), ("N", 0), ("NE", 45), ("W", 270), ("STOP", None), ("E", 90),
                  ("SW", 225), ("S", 180), ("SE", 135)]
        btns = []
        for text, az in points:
            if az is None:
                b = button("STOP", "danger", on_click=self._stop)
            else:
                b = button(text, on_click=lambda _=False, a=az: self._goto(a, None))
            b.setMinimumHeight(52)
            btns.append(b)
        nudge = QHBoxLayout()
        for text, d in (("-10°", -10), ("-1°", -1), ("+1°", 1), ("+10°", 10)):
            nudge.addWidget(button(text, on_click=lambda _=False, d=d: self._nudge(d)))
        self.status = label("Rotator not connected: SETUP > ROTATOR", "note")
        self.status.setWordWrap(True)
        # controllers that report on themselves (Open Rotator): state, fault, battery, cable wrap
        self.ext = label("", "status")
        self.ext.setWordWrap(True)
        self.tools_btn = button("ROTATOR TOOLS", on_click=self._tools)
        self.ext.hide()
        self.tools_btn.hide()
        # turn the antenna through a circle while an SDR receiver measures one signal
        self.find_btn = button("FIND DIRECTION", on_click=self._find)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addLayout(vals)
        right.addLayout(grid_of(btns, 3))
        right.addLayout(nudge)
        right.addWidget(self.status)
        right.addWidget(self.ext)
        right.addWidget(self.tools_btn)
        right.addWidget(self.find_btn)
        right.addStretch(1)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(300)
        right.setContentsMargins(0, 0, 0, 0)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(self.view, 1)
        lay.addWidget(rw)

        self._target_az: float | None = None
        ctx.rotor.positionChanged.connect(self._pos)
        ctx.rotor.connectionChanged.connect(self._connection)
        ctx.rotor.statusChanged.connect(self._status)
        ctx.rotor.telemetryChanged.connect(self._telemetry)
        ctx.rotor.passChanged.connect(self._pass)
        ctx.settingsChanged.connect(lambda k: k == "theme" and self.view.set_colors(ctx.colors))

    def _status(self, stat) -> None:
        rotor = self.ctx.rotor
        text = openrotator.describe(stat)
        if text and rotor.version:
            text += f"   Firmware {'.'.join(str(p) for p in openrotator.parse_version(rotor.version))}"
        self._stat_text = text
        self.ext.setText(text + getattr(self, "_tlm_text", ""))

    def _telemetry(self, tlm) -> None:
        """A V2 controller's battery, heading and GPS, as a second line under its status."""
        from .. import rotor_tlm

        self._tlm_text = ("\n" + rotor_tlm.summary(tlm, self.ctx.declination(tlm))) if tlm is not None else ""
        self.ext.setText(getattr(self, "_stat_text", "") + self._tlm_text)

    def _pass(self, active: bool) -> None:
        self.tools_btn.setEnabled(not active)
        self.tools_btn.setText("TOOLS OFF DURING A PASS" if active else "ROTATOR TOOLS")

    def _tools(self) -> None:
        if not self.ctx.rotor.connected or not self.ctx.rotor.extended:
            return
        RotatorTools(self.window(), self.ctx).exec()

    def _find(self) -> None:
        if not self.ctx.rotor.connected:
            self.ctx.error("Direction finding turns the antenna: connect the rotator first (SETUP > ROTATOR).")
        elif not self.ctx.sdr_rx():
            self.ctx.error("Direction finding measures with an SDR receiver: connect one on the RIG page and "
                           "tune it to the signal (the SCAN page finds signals).")
        elif self.ctx.rotor.pass_active:
            self.ctx.error("Not while a satellite pass is being tracked.")
        else:
            DirectionFinder(self.window(), self.ctx).exec()

    def _connection(self, connected):
        extended = bool(connected and self.ctx.rotor.extended)
        self.ext.setVisible(extended)
        self.tools_btn.setVisible(extended)
        if not extended:
            self.ext.setText("")
        self.status.setText("Tap the compass or a heading to turn the antenna." if connected
                            else "Rotator not connected: SETUP > ROTATOR")
        if not connected:
            self.view.heading = None
            self.view.update()
            self.az.setText("--")
            self.el.setText("--")

    def _pos(self, az, el):
        self.az.setText(f"{az:05.1f}°")
        self.el.setText("--" if el is None else f"{el:04.1f}°")
        self.view.heading = (az, el)
        self.view.update()

    def _goto(self, az, el):
        if not self.ctx.rotor.connected:
            self.ctx.error("No rotator connected.")
            return
        self._target_az = az % 360
        self.tgt.setText(f"{self._target_az:03.0f}°")
        self.ctx.rotor.goto(self._target_az, el)

    def _tap(self, az, el):
        self._goto(az, el if self.ctx.rotor.el is not None and el > 2 else None)

    def _nudge(self, delta):
        base = self._target_az if self._target_az is not None else self.ctx.rotor.az
        self._goto(round(base) + delta, None)

    def _stop(self):
        if self.ctx.rotor.connected:
            self.ctx.rotor.stop()
            self._target_az = None
            self.tgt.setText("--")


class StrengthRose(QWidget):
    """Signal strength against bearing, north at the top: one spoke per bearing measured."""

    def __init__(self, colors: dict, parent=None):
        super().__init__(parent)
        self.colors = colors
        self.readings: dict[int, float] = {}
        self.heading: float | None = None        # where the antenna is now
        self.peak: float | None = None           # the answer, once there is one
        self.setMinimumSize(220, 220)

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = min(w, h) / 2 - 14
        cx, cy = w / 2, h / 2
        p.setPen(QPen(QColor(c["line"]), 1))
        for k in (1.0, 0.5):
            p.drawEllipse(QPointF(cx, cy), r * k, r * k)
        p.setPen(QColor(c["dim"]))
        for text, az in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
            a = math.radians(az)
            p.drawText(QRectF(cx + (r + 7) * math.sin(a) - 8, cy - (r + 7) * math.cos(a) - 8, 16, 16),
                       Qt.AlignCenter, text)
        if self.readings:
            lo, hi = min(self.readings.values()), max(self.readings.values())
            span = max(6.0, hi - lo)
            p.setPen(QPen(QColor(c["accent"]), 3))
            for az, db in self.readings.items():
                a, k = math.radians(az), 0.12 + 0.88 * (db - lo) / span
                p.drawLine(QPointF(cx, cy), QPointF(cx + r * k * math.sin(a), cy - r * k * math.cos(a)))
        for az, colour, width in ((self.heading, c["dim"], 1), (self.peak, c["tx"], 2)):
            if az is not None:
                a = math.radians(az)
                p.setPen(QPen(QColor(colour), width))
                p.drawLine(QPointF(cx, cy), QPointF(cx + r * math.sin(a), cy - r * math.cos(a)))


class DirectionFinder(QDialog):
    """Turns the antenna through a full circle while the SDR receiver measures the signal it is
    tuned to, then says which way it was strongest and turns the antenna there."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.survey = df.Survey()
        self.rose = StrengthRose(ctx.colors)
        self.text = label("", "status")
        self.text.setWordWrap(True)
        self.text.setMinimumWidth(300)
        self.go_btn = button("START", "primary", on_click=self._start)
        # a transmitter whose true bearing is known shows how far out the rotator's north is
        self.north_btn = button("SET TRUE NORTH", on_click=self._north)
        self.north_btn.setEnabled(False)
        self.close_btn = button("CLOSE", on_click=self.reject)
        self.found: float | None = None          # the bearing the last sweep found, if it was a clear one
        side = QVBoxLayout()
        side.setSpacing(8)
        side.addWidget(label("FIND DIRECTION", "title"))
        side.addWidget(self.text, 1)
        side.addWidget(self.go_btn)
        side.addWidget(self.north_btn)
        side.addWidget(self.close_btn)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(14)
        lay.addWidget(self.rose, 1)
        lay.addLayout(side)
        rx = ctx.sdr
        self.text.setText(f"The receiver is on {ctx.rig.state.freq / 1e6:.4f} MHz {rx.mode}. START turns the antenna once "
                          "round (about a minute and a half), measuring that signal every 15°. It needs an "
                          "antenna that favours one direction, and a signal that stays on the air."
                          + (f" True-north correction in use: {ctx.rotor.correction:+.1f}°."
                             if ctx.rotor.correction else ""))
        ctx.sdr.add_sink(self._quiet)            # keeps the receiver running while this window is open
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(200)

    def _quiet(self, block) -> None:             # the receiver's thread
        pass

    def _start(self) -> None:
        rotor = self.ctx.rotor
        if self.survey.state in ("turning", "settling", "measuring"):
            self.survey.state = "idle"           # STOP
            rotor.stop()
            self.go_btn.setText("START")
            self.text.setText("Stopped.")
            return
        if not rotor.connected:
            self.text.setText("The rotator is no longer connected.")
            return
        self.survey = df.Survey()
        self.rose.readings, self.rose.peak = {}, None
        self.found = None
        self.north_btn.setEnabled(False)
        rotor.goto(self.survey.start(time.monotonic(), rotor.az), None)
        self.go_btn.setText("STOP")

    def _north(self) -> None:
        """The transmitter just found is one whose true bearing is known: from the difference,
        work out how far the rotator's north is from true north, and correct for it from now on."""
        ctx = self.ctx
        if self.found is None:
            return
        v = FormDialog.ask(self.window(), "SET TRUE NORTH", [
            ("true", "TRUE BEARING TO THIS TRANSMITTER (DEGREES), OR WHERE IT IS (LAT, LON), OR CLEAR", "", False)],
            "SET", f"The sweep found it at {self.found:03.0f}°. Give its real bearing from here (from a map), or its "
                   "position: the difference is the rotator's error, and every bearing is corrected by it from now "
                   f"on. Correction in use now: {ctx.rotor.correction:+.1f}°. CLEAR removes it.")
        if v is None:
            return
        text = v["true"].strip()
        try:
            if text.upper() == "CLEAR":
                ctx.set("rotor_north", 0.0)
                ctx.info("True-north correction removed.")
                return
            if "," in text:
                obs = ctx.observer()
                if obs is None:
                    ctx.error("Set your grid locator in SETUP > STATION first: the bearing is worked out from it.")
                    return
                lat, lon = (float(x) for x in text.split(","))
                true = foxhunt.distance_bearing(obs.lat, obs.lon, lat, lon)[1]
            else:
                true = float(text.replace("°", ""))
            if not 0 <= true <= 360:
                raise ValueError
        except ValueError:
            ctx.error("A bearing from 0 to 360, or a position as LAT, LON (37.1290, -84.0830), or CLEAR.")
            return
        new = round(df.north_correction(ctx.rotor.correction, self.found, true), 1)
        ctx.set("rotor_north", new)
        self.found = None
        self.north_btn.setEnabled(False)
        ctx.info(f"True north set: this transmitter is at {true:03.0f}°, so the rotator's bearings are corrected by "
                 f"{new:+.1f}° from now on.")

    def _tick(self) -> None:
        s, rotor, rx = self.survey, self.ctx.rotor, self.ctx.sdr
        self.rose.heading = rotor.az if rotor.connected else None
        if s.state in ("turning", "settling", "measuring"):
            if not rotor.connected or not rx.connected:
                s.state, s.problem = "failed", "the rotator or the receiver went away"
            else:
                nxt = s.update(time.monotonic(), rotor.az, rx.level_db)
                if nxt is not None:
                    rotor.goto(nxt, None)
            self.rose.readings = dict(s.readings)
            if s.state == "done":
                bearing, contrast = s.result()
                self.rose.peak = bearing
                shape = df.pattern(s.readings, s.step)
                self.text.setText(df.describe(bearing, contrast)
                                  + (" The antenna is being turned there." if contrast >= 3.0 else "")
                                  + (" " + df.describe_pattern(shape) if shape and contrast >= 3.0 else ""))
                if contrast >= 3.0:
                    rotor.goto(round(bearing) % 360, None)
                    self.found = bearing
                    self.north_btn.setEnabled(True)
                self.go_btn.setText("START")
            elif s.state == "failed":
                rotor.stop()
                self.text.setText(f"Stopped: {s.problem}.")
                self.go_btn.setText("START")
            else:
                self.text.setText(f"Measuring: {len(s.readings)} of {len(s.bearings)} bearings done. "
                                  f"Antenna at {rotor.az:03.0f}°, signal {rx.level_db:.0f} dB.")
        self.rose.update()

    def done(self, result):
        self.timer.stop()
        if self.survey.state in ("turning", "settling", "measuring"):
            self.ctx.rotor.stop()
        self.ctx.sdr.remove_sink(self._quiet)
        super().done(result)


class SatRadio(QDialog):
    """A satellite's transponders: choose one, read what it needs (tone, arming, schedule),
    and see the frequencies to set through the next pass on a radio that tunes in steps."""

    def __init__(self, parent, ctx, name: str, satrec, current, next_pass):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx, self.satrec, self.next_pass = ctx, satrec, next_pass
        self.name = name
        self.body = satrec if moonsun.is_body(satrec) else None      # the Moon: nothing on file, no dial plan
        self.found = self._all()
        self.chosen = current
        self.plan: list = []
        self.pick = TouchCombo()
        for tp in self.found:
            self.pick.addItem(tp.label, tp.label)
        if current is not None:
            self.pick.select_data(current.label)
        self.pick.activated.connect(lambda _: self._chosen())
        self.step = TouchCombo()
        for hz in STEPS:
            self.step.addItem(f"{hz / 1000:g} kHz", hz)
        if not self.step.select_data(int(ctx.settings.get("sat_step") or 5000)):
            self.step.select_data(5000)
        self.step.activated.connect(lambda _: self._stepped())
        self.info = label("", "status")
        self.info.setWordWrap(True)
        self.plan_cap = label("", "caption")
        self.plan_cap.setWordWrap(True)
        self.rows = QListWidget()
        self.rows.setFocusPolicy(Qt.NoFocus)
        self.rows.setSelectionMode(QListWidget.NoSelection)
        self.rows.setMinimumHeight(132)
        touch_scroll(self.rows)
        self.rows.setVisible(not self.body)      # no dial plan for the Moon: no empty box either
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addLayout(field("TRANSPONDER", self.pick), 2)
        top.addLayout(field("RADIO'S TUNING STEP", self.step), 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label(f"{name}: RADIO", "title"))
        lay.addLayout(top)
        lay.addWidget(self.info)
        lay.addWidget(self.plan_cap)
        lay.addWidget(self.rows, 1)
        row = QHBoxLayout()
        row.addWidget(button("MY FREQUENCIES", on_click=self._mine))
        row.addWidget(button("CLOSE", on_click=self.accept))
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(620, win.width() - 60) if win else 620)
        if win:
            self.setMaximumHeight(win.height() - 40)
        self._show()

    def _all(self) -> list:
        own = sat.custom((self.ctx.settings.get("sat_custom") or {}).get(self.name))
        return ([own] if own else []) + sat.transponders_for(self.name)

    def _mine(self) -> None:
        """The operator's own downlink, uplink and tone for this satellite (they come first)."""
        old = (self.ctx.settings.get("sat_custom") or {}).get(self.name) or {}
        base = self.chosen
        down = old.get("down") or (base.down if base else 0)
        up = old.get("up") if old else (base.up if base else 0)
        tone = old.get("tone") if old else (base.tone if base else 0)
        mode = old.get("mode") or (base.mode if base and base.kind == sat.LINEAR else "USB" if self.body else "FM")
        v = FormDialog.ask(self.window(), f"{self.name}: MY FREQUENCIES", [
            ("down", "RECEIVE ON, MHz (EMPTY = FORGET MY FREQUENCIES)" if self.body else
             "DOWNLINK, MHz (EMPTY = FORGET MY FREQUENCIES)", f"{down / 1e6:.4f}" if down else "", False),
            ("up", "TRANSMIT ON, MHz (EMPTY = RECEIVE ONLY)" if self.body else
             "UPLINK, MHz (EMPTY = RECEIVE ONLY)", f"{up / 1e6:.4f}" if up else "", False),
            ("tone", "UPLINK TONE, Hz (EMPTY = NONE)", f"{tone:g}" if tone else "", False),
            ("mode", "USB (CW AND DIGITAL MOONBOUNCE), OR FM" if self.body else
             "FM, OR USB FOR A LINEAR TRANSPONDER", mode, False)], "SAVE",
            "The Moon has no frequencies of its own: these are the ones you work on. For moonbounce, transmit on "
            "the frequency you receive on." if self.body else
            "These replace the built-in frequencies for this satellite, which change from time to time.")
        if v is None:
            return
        saved = dict(self.ctx.settings.get("sat_custom") or {})
        try:
            if not v["down"].strip():
                saved.pop(self.name, None)
            else:
                entry = {"down": int(round(float(v["down"]) * 1e6)),
                         "up": int(round(float(v["up"]) * 1e6)) if v["up"].strip() else 0,
                         "tone": float(v["tone"]) if v["tone"].strip() else 0.0,
                         "mode": "USB" if v["mode"].strip().upper() in ("USB", "SSB", "LINEAR") else "FM"}
                if not 1e6 <= entry["down"] <= 6e9 or (entry["up"] and not 1e6 <= entry["up"] <= 6e9):
                    raise ValueError
                if self.body:
                    entry["invert"] = False      # a mirror, not an inverting transponder: the same sideband both ways
                saved[self.name] = entry
        except ValueError:
            self.ctx.error("Frequencies in MHz (such as 436.795) and the tone in Hz (such as 67).")
            return
        self.ctx.set("sat_custom", saved)
        self.found = self._all()
        self.pick.clear()
        for tp in self.found:
            self.pick.addItem(tp.label, tp.label)
        self.chosen = self.found[0] if saved.get(self.name) else (self.found[0] if self.found else None)
        if self.chosen is not None:
            self.pick.select_data(self.chosen.label)
        self._show()

    def _chosen(self) -> None:
        self.chosen = next((t for t in self.found if t.label == self.pick.currentData()), self.chosen)
        self._show()

    def _stepped(self) -> None:
        self.ctx.set("sat_step", int(self.step.currentData()))
        self._show()

    def _show(self) -> None:
        tp, p = self.chosen, self.next_pass
        self.rows.clear()
        self.plan = []
        if tp is None:
            self.info.setText(self.body.about if self.body else
                              "No frequencies are on file for this satellite. It can still be tracked.")
            self.plan_cap.setText("")
            return
        text = f"Downlink {tp.down / 1e6:.4f} MHz {tp.mode}"
        if tp.up:
            text += f", uplink {tp.up / 1e6:.4f} MHz {tp.tx_mode}"
        self.info.setText(f"{text}. {tp.describe()}".strip())
        obs = self.ctx.observer()
        if self.body:
            self.info.setText(f"Receive on {tp.down / 1e6:.4f} MHz {tp.mode}, "
                              + (f"transmit on {tp.up / 1e6:.4f} MHz {tp.tx_mode}" if tp.up else "receive only")
                              + f". {self.body.about}")
            self.plan_cap.setText(f"No list of frequencies to set for the {self.name.title()}: it is up for hours and "
                                  "its Doppler shift changes slowly. With DIAL PROMPTS on, a radio tuned by hand is "
                                  "told each time it has to be moved.")
            self.adjustSize()                    # the words are all there is: the window takes their height
            return
        if p is None or obs is None:
            self.plan_cap.setText("No pass above 5° in the next 24 hours to plan for.")
            return
        self.plan = sat.dial_plan(self.satrec, obs, p, tp, int(self.step.currentData()))
        pairs = len({(s.rx, s.tx) for s in self.plan})
        self.plan_cap.setText(f"PASS {p.aos:%H:%M:%S} TO {p.los:%H:%M:%S} UTC, UP TO {p.max_el:.0f}°: SET THE RADIO TO "
                              f"THESE, IN TURN ({pairs} PAIR{'S' if pairs != 1 else ''} TO STORE AS MEMORIES)")
        for s in self.plan:
            tx = f"transmit {s.tx / 1e6:.4f}" if s.tx else "receive only"
            self.rows.addItem(f"{s.at:%H:%M:%S}   receive {s.rx / 1e6:.4f}   {tx}   at {max(0.0, s.el):2.0f}°")


class _Pinned(QListWidget):
    """A short list that is exactly as tall as its rows: the Moon and the Sun, kept in view above
    the satellites, which scroll."""

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setHeight(self.count() * max(1, self.sizeHintForRow(0)) + 2 * self.frameWidth())
        return hint

    minimumSizeHint = sizeHint


class SatPage(QWidget):
    tleDone = Signal(object)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.sats = sat.load_cached_tle()
        self.current = None
        self.passes: list[sat.Pass] = []
        self._last_rotor = (None, None)
        self._parked = None                      # AOS of the pass the rotator has been turned towards
        self.tp: sat.Transponder | None = None   # the transponder being worked
        self._sent = (None, None)                # receive and transmit frequencies last given to the radio
        self._split_set = False                  # this page put the radio in split
        self._talking = self._keyed = False      # TALK is held; the radio has been seen to transmit

        self.list = QListWidget()
        self.list.setFixedWidth(180)
        touch_scroll(self.list)
        # the Moon and the Sun head the list. They need no orbital elements, so they are there from
        # the first start, and they stay in view while the satellites under them scroll.
        self.sky = _Pinned()
        self.sky.setFixedWidth(180)
        self.sky.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.sky.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sky.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sky.addItems(list(moonsun.BODIES))
        self.list.currentTextChanged.connect(lambda name: self._picked(name, self.sky))
        self.sky.currentTextChanged.connect(lambda name: self._picked(name, self.list))
        self._pass_text = ""                     # the rises and sets, under the Moon's own line
        self.update_btn = button("UPDATE ELEMENTS", on_click=self._fetch)
        left = QVBoxLayout()
        left.setSpacing(6)
        both = QVBoxLayout()
        both.setSpacing(2)
        both.addWidget(self.sky)
        both.addWidget(self.list, 1)
        left.addLayout(both, 1)
        left.addWidget(self.update_btn)

        self.view = PolarView(ctx.colors)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        g = QGridLayout()
        g.setHorizontalSpacing(14)
        self.vals = {}
        for i, (key, cap) in enumerate((("az", "AZIMUTH"), ("el", "ELEVATION"),
                                        ("rx", "RECEIVE ON"), ("tx", "TRANSMIT ON"))):
            box, v = _value(cap)
            self.vals[key] = v
            g.addLayout(box, i // 2, i % 2)
        # where the radio itself says it is, under where the satellite needs it: both turn the
        # theme's "good" colour when they agree. A radio that cannot say gets one line instead.
        self.radio_caps = {}
        for col, (key, cap) in enumerate((("radio_rx", "RADIO RECEIVE"), ("radio_tx", "RADIO TRANSMIT"))):
            box, v = _value(cap)
            self.vals[key] = v
            self.radio_caps[key] = box.itemAt(0).widget()
            g.addLayout(box, 2, col)
        self.radio_unknown = label("RADIO FREQ UNKNOWN", "value")
        self.radio_unknown.hide()
        g.addWidget(self.radio_unknown, 2, 0, 1, 2, Qt.AlignBottom)
        self._paint_radio()
        # which of the satellite's transponders is in use; opens its details and tuning plan
        self.radio_btn = button("", on_click=self._radio)
        self.passes_cap = label("NEXT PASSES (UTC)", "caption")
        self.passes_lbl = label("", "status")
        self.passes_lbl.setWordWrap(True)
        self.passes_lbl.setAlignment(Qt.AlignTop)
        self.track_btn = button("ROTOR TRACK", checkable=True)
        self.track_btn.toggled.connect(self._track_toggled)
        self.doppler_btn = button(DOPPLER_CAT, checkable=True)
        self.doppler_btn.toggled.connect(self._doppler_toggled)
        toggles = QHBoxLayout()
        toggles.setSpacing(6)
        toggles.addWidget(self.track_btn)
        toggles.addWidget(self.doppler_btn)
        # speech through the computer: LISTEN plays the radio on the speaker, TALK is held to transmit
        self.listen_btn = button("LISTEN", checkable=True)
        self.listen_btn.clicked.connect(self._listen)
        self.talk_btn = button("TALK", "ptt")
        self.talk_btn.setEnabled(False)
        self.talk_btn.pressed.connect(lambda: self._talk(True))
        self.talk_btn.released.connect(lambda: self._talk(False))
        # an unattended pass: tracking and Doppler switched on as it rises, the SDR's samples recorded,
        # and a picture made from them afterwards where the satellite sends one
        self.auto_btn = button("AUTO", checkable=True)
        self.auto_btn.toggled.connect(self._auto_toggled)
        self._auto_aos = None                    # the pass being recorded (its rise time)
        self._auto_done = set()                  # passes already recorded, by rise time
        speech = QHBoxLayout()
        speech.setSpacing(6)
        self.nr_btn = ctx.nr_button()
        speech.addWidget(self.listen_btn)
        speech.addWidget(self.nr_btn)
        speech.addWidget(self.talk_btn)
        speech.addWidget(self.auto_btn)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addLayout(g)
        right.addWidget(self.radio_btn)
        right.addWidget(self.passes_cap)
        right.addWidget(self.passes_lbl, 1)
        right.addLayout(toggles)
        right.addLayout(speech)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(260)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left)
        lay.addWidget(self.view, 1)
        lay.addWidget(rw)

        self.tleDone.connect(self._fetched)
        ctx.settingsChanged.connect(self._setting)
        ctx.voice.runningChanged.connect(self._voice)
        ctx.rig.connectionChanged.connect(self._rig_changed)
        ctx.rig.stateChanged.connect(self._rig_state)
        # one update drives everything. It runs a few times a second for the radio (the Doppler
        # shift moves fastest at closest approach); the rotator and AUTO are still seen to once a
        # second, exactly as before, on every `rate`th update.
        self._ticks = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._timed)
        self.timer.start(1000 // self._rate())
        self._fill()

    def _rate(self) -> int:
        """Updates a second."""
        try:
            return max(1, min(5, int(self.ctx.settings.get("sat_rate_hz") or 2)))
        except (TypeError, ValueError):
            return 2

    def _timed(self) -> None:
        self._ticks += 1
        self._tick(slow=self._ticks % self._rate() == 0)

    def _setting(self, key):
        if key == "sat_rate_hz":
            self.timer.start(1000 // self._rate())
        if key == "theme":
            self.view.set_colors(self.ctx.colors)
        elif key == "grid":
            self._select(self.current or "")

    def _fill(self):
        keep = self.current
        mine = self.ctx.settings.get("sat_custom") or {}
        names = sorted(self.sats, key=lambda n: (not (n in mine or sat.transponders_for(n)), n))
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems(names)
        self.list.blockSignals(False)
        if keep in moonsun.BODIES:
            self._select(keep)                   # the Moon or the Sun stays chosen
        elif names:
            self.list.setCurrentRow(names.index(keep) if keep in names else 0)
        else:
            self.sky.setCurrentRow(0)            # no satellites yet: the Moon needs no elements

    def _picked(self, name: str, other) -> None:
        """A row was chosen in the satellites' list or among the Moon and the Sun above it: the
        two are one list to the operator, so the other one lets go of its row."""
        if not name:
            return
        other.blockSignals(True)
        other.setCurrentRow(-1)
        other.clearSelection()
        other.blockSignals(False)
        self._select(name)

    def _object(self):
        """What is being tracked: a satellite's orbital elements, or the Moon or the Sun."""
        return moonsun.BODIES.get(self.current) or self.sats[self.current]

    def _fetch(self):
        self.update_btn.setEnabled(False)
        self.update_btn.setText("DOWNLOADING...")

        def work():
            try:
                self.tleDone.emit(sat.parse_tle(sat.fetch_tle()))
            except Exception as e:
                self.tleDone.emit(e)

        threading.Thread(target=work, daemon=True).start()

    def _fetched(self, result):
        self.update_btn.setEnabled(True)
        self.update_btn.setText("UPDATE ELEMENTS")
        if isinstance(result, Exception):
            self.ctx.error(f"Element download failed: {result}")
            return
        self.sats = result
        self._fill()
        self.ctx.info(f"Loaded elements for {len(result)} satellites.")

    def _track_toggled(self, on):
        self._parked = None
        if not on:
            self.ctx.rotor.set_pass_active(False)

    def _preposition(self, now) -> None:
        """ROTOR TRACK is on and the satellite is still down: shortly before it rises, turn
        to where it will come up, so the pass starts with the antenna already there."""
        nxt = next((p for p in self.passes if p.aos > now), None)
        if nxt is None or nxt.aos == self._parked or (nxt.aos - now).total_seconds() > PREPOSITION_S:
            return
        self._parked = nxt.aos
        self._last_rotor = (None, None)
        self.ctx.rotor.goto(nxt.aos_az % 360.0, 0.0)
        what = f"rise of the {self.current.title()}" if self.current in moonsun.BODIES else f"pass of {self.current}"
        self.ctx.info(f"Rotator turning to {nxt.aos_az:03.0f}° for the {nxt.aos:%H:%M} UTC {what}.")

    def _select(self, name):
        changed = name != self.current
        self.current = name if name in self.sats or name in moonsun.BODIES else None
        body = moonsun.BODIES.get(self.current)
        self._parked = None
        self.passes, self.view.track = [], []
        obs = self.ctx.observer()
        if changed and self.auto_btn.isChecked():
            self.auto_btn.setChecked(False)      # AUTO was for the other satellite
        if changed and self.doppler_btn.isChecked():
            self.doppler_btn.setChecked(False)   # another satellite: the radio is not retuned unasked
        self._show_radio()
        if not self.current:
            return
        if not obs:
            self.passes_lbl.setText("Set your grid locator in SETUP > STATION.")
            return
        s = self._object()
        # a satellite: the next day's passes. The Moon and the Sun: the next three days' rises and sets
        self.passes = sat.next_passes(s, obs, hours=72 if body else 24, min_el=5, limit=3 if body else 5)
        now = sat.utcnow()
        lines = []
        for p in self.passes:
            mins = (p.aos - now).total_seconds() / 60
            when = "NOW    " if mins <= 0 else (f"in {mins:3.0f}m" if mins < 100
                                                else f"in {mins / 60:3.0f}h")
            lines.append(f"{when} {p.aos:%H:%M}-{p.los:%H:%M} max {p.max_el:2.0f}° "
                         f"{p.aos_az:03.0f}>{p.los_az:03.0f}")
        text = "\n".join(lines) or ("Not above 5° in the next 3 days." if body else
                                    "No passes above 5° in the next 24 h.")
        age = sat.elements_age_days(s)
        if age > 14:
            text = f"ELEMENTS {age:.0f} DAYS OLD - UPDATE\n" + text
        if body and not self.sats:
            text += "\nNo satellites yet: tap UPDATE ELEMENTS while online; they are kept for offline use."
        self._pass_text = text
        self.passes_lbl.setText(text)
        if self.passes:
            p, pts, t = self.passes[0], [], self.passes[0].aos
            every = timedelta(seconds=max(20.0, (p.los - p.aos).total_seconds() / 90))     # hours for the Moon
            while t <= p.los:
                lk = sat.look(s, obs, t)
                pts.append((lk.az, lk.el))
                t += every
            self.view.track = pts
        self._tick()

    # ---- the transponder in use ---------------------------------------------------------
    def _show_radio(self) -> None:
        """Pick the transponder for the satellite now selected and name it on its button."""
        chosen = (self.ctx.settings.get("sat_radio") or {}).get(self.current or "", "")
        mine = (self.ctx.settings.get("sat_custom") or {}).get(self.current or "")
        body = moonsun.BODIES.get(self.current or "")
        tunable = bool(self.current) and (body is None or body.tunable)
        self.tp = sat.transponder_for(self.current, chosen, mine) if tunable else None
        self._sent = (None, None)
        tp = self.tp
        if tp is None:
            self.radio_btn.setText("NO FREQUENCIES ON FILE" if body is None else
                                   "MY FREQUENCIES: NOT SET" if body.tunable else "NOTHING TO TUNE")
        else:
            self.radio_btn.setText(tp.label + (f"   TONE {tp.tone:g}" if tp.tone else ""))
        for key in ("rx", "tx"):
            self.vals[key].setText("--")

    def _radio(self) -> None:
        if not self.current:
            return
        body = moonsun.BODIES.get(self.current)
        if body is not None and not body.tunable:
            self.ctx.info(body.about)
            return
        dlg = SatRadio(self, self.ctx, self.current, self._object(), self.tp,
                       next((p for p in self.passes if p.los > sat.utcnow()), None))
        dlg.exec()
        if dlg.chosen != self.tp:
            saved = dict(self.ctx.settings.get("sat_radio") or {})
            saved[self.current] = dlg.chosen.label if dlg.chosen is not None else ""
            self.ctx.set("sat_radio", saved)
            if self.doppler_btn.isChecked():
                self.doppler_btn.setChecked(False)
            self._show_radio()
            self._tick()

    def _manual(self) -> bool:
        """True when the connected radio is tuned by hand."""
        return self.ctx.rig.connected and not self.ctx.rig.cat

    def radio_freqs(self) -> tuple[int | None, int | None]:
        """(receive, transmit) Hz as the radio itself reports them. None = it does not say (no
        radio, or one tuned by hand, whose frequency here is only a note); transmit 0 = it
        cannot transmit (an SDR receiver)."""
        rig = self.ctx.rig
        if not rig.connected:
            return None, None
        st = rig.state
        if not rig.cat:                          # tuned by hand; an SDR beside it does say where it listens
            return (st.freq or None) if self.ctx.sdr_rx() else None, None
        if rig.receive_only:
            return st.freq or None, 0
        return st.freq or None, (st.tx_freq if st.split and st.tx_freq else st.freq) or None

    def _paint_radio(self, want_rx: int = 0, want_tx: int = 0) -> None:
        """Show the radio's own frequencies beside the satellite's, and colour each pair: the
        "good" colour when the radio is where the satellite needs it, the "transmit" colour
        when it is not. The caption says the same in words (colour alone is not relied on)."""
        c = self.ctx.colors
        rx, tx = self.radio_freqs()
        unknown = rx is None and tx is None
        for key in ("radio_rx", "radio_tx"):
            self.vals[key].setVisible(not unknown)
            self.radio_caps[key].setVisible(not unknown)
        self.radio_unknown.setVisible(unknown)
        self.radio_unknown.setStyleSheet(f"color: {c['tx']};")
        tp = getattr(self, "tp", None)
        slack = 250 if tp is None or tp.mode == "FM" else 20
        for sat_key, key, want, have, name in (("rx", "radio_rx", want_rx, rx, "RADIO RECEIVE"),
                                               ("tx", "radio_tx", want_tx, tx, "RADIO TRANSMIT")):
            how = "" if unknown else sat.compare(want, have, slack)
            self.vals[key].setText("RX ONLY" if have == 0 and key == "radio_tx" else
                                   f"{have / 1e6:.4f}" if have else "UNKNOWN" if not unknown else "")
            colour = {"match": c["ok"], "off": c["tx"], "unknown": c["tx"]}.get(how, "")
            style = f"color: {colour};" if colour else ""
            self.vals[key].setStyleSheet(style)
            self.vals[sat_key].setStyleSheet(style if how == "match" else "")
            short = name.replace("RECEIVE", "RX").replace("TRANSMIT", "TX")      # the caption has half the column
            self.radio_caps[key].setText(f"{short}: MATCH" if how == "match" else
                                         f"{short}: {sat.off_text(want, have)}" if how == "off" else name)
        self.radio_match = (sat.compare(want_rx, rx, slack), sat.compare(want_tx, tx, slack))     # for checks

    def _step(self) -> int:
        """The tuning step of a radio tuned by hand."""
        return max(100, int(self.ctx.settings.get("sat_step") or 5000))

    def _cat_step(self) -> int:
        """The step used for a radio the computer tunes but only onto channels (TM-V71A): the
        one chosen in the transponder window if the radio has it, else its finest."""
        steps = self.ctx.rig.steps
        return self._step() if self._step() in steps else steps[0]

    def _rig_changed(self, connected, _name) -> None:
        self.doppler_btn.setText(DOPPLER_MANUAL if self._manual() else DOPPLER_CAT)
        self._sent, self._split_set = (None, None), False
        if not connected:
            self.doppler_btn.setChecked(False)
            self._talk(False)
            self._paint_radio()

    def _doppler_toggled(self, on):
        rig = self.ctx.rig
        if not on:
            rig.pass_done()
            if self._split_set and rig.connected:
                rig.split_off()                  # give the radio back the way an HF operator expects it
            self._sent, self._split_set = (None, None), False
            return
        rig.pass_alive()                         # from here on, transmitting depends on this page's updates
        if not self.current or self.tp is None:
            body = moonsun.BODIES.get(self.current or "")
            self.ctx.error("No frequencies on file for this satellite." if body is None else
                           "Set MY FREQUENCIES for the Moon first: the button above RISES AND SETS."
                           if body.tunable else body.about)
            self.doppler_btn.setChecked(False)
        elif not rig.connected:
            self.ctx.error("Connect a radio first.")
            self.doppler_btn.setChecked(False)
        elif self._manual():
            self._sent = (None, None)
            self.ctx.info("This radio is tuned by hand: you will be told each time it has to be moved. "
                          "The button above NEXT PASSES lists the whole pass beforehand.")
        else:
            self._sent = (None, None)
            rig.set_mode(Mode(self.tp.mode))
            if self.tp.up and rig.tone_cat:
                rig.do("set_tx_tone", float(self.tp.tone or 0.0))     # the uplink tone, or none
            if self.tp.up and not rig.tx_tune and not rig.receive_only:
                self.ctx.info("Receive is tuned for you. This radio type cannot be given the uplink "
                              "from here: set TRANSMIT ON on the radio yourself.")

    def _follow(self, rx: int, tx: int) -> None:
        """DOPPLER is on and the satellite is up: keep the radio (or the operator) on frequency."""
        rig = self.ctx.rig
        if self._manual() and self.ctx.sdr_rx():
            # the SDR receives and follows the shift by itself (it is tuned to the frequency
            # noted for the radio), also during a transmission; only the transmitter is the
            # operator's to move
            last_rx, last_tx = self._sent
            if last_rx is None or abs(rx - last_rx) >= (250 if self.tp.mode == "FM" else 20):
                rig.set_freq(rx)
                last_rx = rx
            if tx != last_tx and tx:
                if last_tx is not None:
                    QApplication.beep()
                self.ctx.info(f"DIAL NOW: transmit {tx / 1e6:.4f} MHz (the SDR receiver is following the downlink)")
            self._sent = (last_rx, tx)
            return
        # (PTT just asked for counts too: the radio's state only says so at its next poll, and a retune
        # queued in between would land in the transmission)
        keyed = bool(rig.state.ptt) or time.monotonic() - rig.ptt_asked < 1.0
        if keyed and not rig.full_duplex:
            return                               # never retune in the middle of a transmission
        if self._manual():
            if (rx, tx) != self._sent:
                first = self._sent == (None, None)
                self._sent = (rx, tx)
                rig.set_freq(rx)                 # a note of where the radio is, for the log
                rig.set_mode(Mode(self.tp.mode))
                if not first:
                    QApplication.beep()
                self.ctx.info(f"DIAL NOW: receive {rx / 1e6:.4f}"
                              + (f", transmit {tx / 1e6:.4f}" if tx else "") + " MHz")
            return
        slack = 250 if self.tp.mode == "FM" else 20        # Hz the radio may be off before it is moved
        # a two-band radio goes on following the downlink while it transmits; the transmitter
        # itself is never moved while keyed, on any radio
        new_rx, new_tx, self._sent = sat.retune(self._sent, rx, tx, slack, rig.tx_tune and not keyed)
        if new_rx is not None:
            rig.set_freq(new_rx)
        if new_tx is not None:
            rig.set_tx_freq(new_tx)
            self._split_set = True

    # ---- unattended passes -------------------------------------------------------------------
    def _auto_toggled(self, on: bool) -> None:
        if not on:
            self._auto_finish("AUTO was switched off")
            return
        if self.current in moonsun.BODIES:
            self.ctx.error(f"AUTO records a satellite's pass by itself: it is not for the {self.current.title()}. "
                           "ROTOR TRACK follows it for as long as it is up.")
        elif not self.current or self.tp is None:
            self.ctx.error("AUTO needs a satellite with a downlink on file.")
        elif not self.ctx.sdr_rx():
            self.ctx.error("AUTO records with an SDR receiver: connect one on the RIG page (a preset of maker SDR).")
        else:
            if self.ctx.rotor.connected:
                self.track_btn.setChecked(True)
            nxt = next((p for p in self.passes if p.los > sat.utcnow()), None)
            when = f" The next pass rises at {nxt.aos:%H:%M} UTC." if nxt else ""
            self.ctx.info(f"AUTO: {self.current} will be recorded on {self.tp.down / 1e6:.3f} MHz while it is up, "
                          f"following its Doppler shift.{when} Leave the program running.")
            return
        self.auto_btn.setChecked(False)

    def _auto_step(self, lk) -> None:
        """Once a second while AUTO is on: start at the rise, stop at the set."""
        rec = self.ctx.recorder
        now = sat.utcnow()
        p = next((p for p in self.passes if p.aos <= now <= p.los), None)
        if lk.el > 0 and p is not None and self._auto_aos is None and p.aos not in self._auto_done:
            if not self.ctx.sdr_rx() or rec.running:
                return                           # the receiver went, or something else is being recorded
            if not self.doppler_btn.isChecked():
                self.doppler_btn.setChecked(True)
            if self.tp.picture:
                self.ctx.set_sdr_mode(sdr.WFM)   # wide and centred: the whole picture signal is kept
            rx = self.ctx.sdr
            rx.add_sink(rec.audio)               # keeps the receiver running while the pass is recorded
            want = sat.tuning(self.tp, lk.range_rate).rx
            if not rx.connected or abs(rx.freq - want) > 5000:
                return                           # next second, once it is running and on the downlink
            rec.MAX_SECONDS = 1500
            rec.start(rx.centre, rx.freq, rx.mode, timesync.now(), name=self.current)
            rx.tap = rec.samples
            self._auto_aos = p.aos
            self.ctx.info(f"AUTO: recording the pass of {self.current} (sets at {p.los:%H:%M} UTC).")
        elif self._auto_aos is not None and (lk.el <= 0 or not rec.running):
            self._auto_finish("")

    def _auto_finish(self, why: str) -> None:
        rec, rx = self.ctx.recorder, self.ctx.sdr
        if self._auto_aos is None:
            return
        self._auto_done.add(self._auto_aos)
        self._auto_aos = None
        if rx.tap == rec.samples:
            rx.tap = None
        rx.remove_sink(rec.audio)
        path = rec.stop()
        if self.doppler_btn.isChecked():
            self.doppler_btn.setChecked(False)
        if path is None:
            return
        what = f"AUTO: the pass of {self.current} was recorded ({rec.seconds / 60:.1f} minutes)"
        if self.tp is not None and self.tp.picture == "lrpt":
            self.ctx.info(what + ". Making the picture from it now; it will be saved beside the recording.")
            self.ctx.make_picture(path)
        else:
            self.ctx.info(what + f"{': ' + why if why else ''}. SCAN > RECORDINGS plays it back.")

    # ---- speech through the computer ------------------------------------------------------
    def _listen(self) -> None:
        self.ctx.set_voice(self.listen_btn.isChecked())
        self._voice(self.ctx.voice.running)

    def _voice(self, running: bool) -> None:
        self.listen_btn.setChecked(running)
        self.talk_btn.setEnabled(running)
        if not running:
            self._talk(False)

    def _rig_state(self, st) -> None:
        if self._talking:
            if st.ptt:
                self._keyed = True
            elif self._keyed:
                self._talk(False)                # unkeyed by something else (the TX watchdog)

    def _talk(self, on: bool) -> None:
        if on == self._talking or (on and not self.ctx.voice.running):
            return
        self._talking, self._keyed = on, False
        self.ctx.speech_ptt(on)
        self.ctx.voice.talk(on)
        if self.ctx.rig.connected:
            self.ctx.rig.set_ptt(on)             # through the rig manager, so the TX watchdog applies
        self.talk_btn.setProperty("tx", "true" if on else "false")
        self.talk_btn.setText("ON AIR" if on else "TALK")
        restyle(self.talk_btn)

    def hideEvent(self, e):
        self._talk(False)                        # never leave the radio keyed behind another page
        super().hideEvent(e)

    def _tick(self, slow: bool = True):
        """One update. `slow` is False on the extra updates between seconds, which are for the
        radio only: the rotator and AUTO are left exactly as they were."""
        obs = self.ctx.observer()
        if not self.current or not obs or not self.isVisible() and not (
                self.track_btn.isChecked() or self.doppler_btn.isChecked() or self.auto_btn.isChecked()):
            return
        try:
            lk = sat.look(self._object(), obs)
        except ValueError as e:
            self.passes_lbl.setText(str(e))
            return
        self.vals["az"].setText(f"{lk.az:05.1f}°")
        self.vals["el"].setText(f"{lk.el:+05.1f}°")
        if self.current in moonsun.BODIES:
            self.passes_cap.setText("RISES AND SETS (UTC)")
            if self.current == "MOON":           # how far, and what one's own echo does
                text = moonsun.moon_line(lk, self.tp.down if self.tp else 0) + "\n" + self._pass_text
                if text != self.passes_lbl.text():
                    self.passes_lbl.setText(text)
        else:
            self.passes_cap.setText(f"NEXT PASSES (UTC)   RANGE {lk.range_km:,.0f} km")
        if self.doppler_btn.isChecked():
            self.ctx.rig.pass_alive()            # the pass is being worked out: the radio may stay keyed
        tp = self.tp
        if tp:
            if self.ctx.rig.connected and self.ctx.rig.steps:
                # tuned by the computer, but only onto channels: both ways to the nearest step
                tn, step = sat.tuning(tp, lk.range_rate), self._cat_step()
                rx, tx = sat.dial(tn.rx, step), sat.dial(tn.tx, step) if tn.tx else 0
            elif self._manual():
                rx, tx = sat.hand_tuning(tp, lk.range_rate, self._step())
                if self.ctx.sdr_rx():            # the SDR does the receiving, and is tuned exactly
                    rx = sat.dial(sat.tuning(tp, lk.range_rate).rx, 10)
            else:
                tn = sat.tuning(tp, lk.range_rate)
                rx, tx = sat.dial(tn.rx, 10), sat.dial(tn.tx, 10) if tn.tx else 0
            self.vals["rx"].setText(f"{rx / 1e6:.4f}")
            self.vals["tx"].setText(f"{tx / 1e6:.4f}" if tx else "--")
            if self.doppler_btn.isChecked() and self.ctx.rig.connected and lk.el > 0:
                self._follow(rx, tx)
            self._paint_radio(rx, tx)
        else:
            self._paint_radio()
        self.view.target = (lk.az, lk.el)
        if self.ctx.rotor.connected:
            self.view.heading = (self.ctx.rotor.az, self.ctx.rotor.el)
        self.view.update()
        if not slow:
            return
        if self.auto_btn.isChecked():
            self._auto_step(lk)
        tracking = self.track_btn.isChecked() and self.ctx.rotor.connected and lk.el > 0
        self.ctx.rotor.set_pass_active(bool(tracking))
        if tracking and self.ctx.rotor.wants_every_target:
            # the controller wants the true bearing every second and does its own north
            # crossings and cable unwinding
            self._last_rotor = (lk.az, lk.el)
            self.ctx.rotor.goto(lk.az, lk.el)
        elif tracking:
            az, el = round(lk.az), round(lk.el)
            la, le = self._last_rotor
            if la is None or abs(az - la) >= 2 or abs(el - le) >= 2:
                self._last_rotor = (az, el)
                self.ctx.rotor.goto(az, el)
        elif self.track_btn.isChecked() and self.ctx.rotor.connected:
            now = sat.utcnow()
            if self.passes and self.passes[-1].los < now:
                self._select(self.current)       # the list has run out: work out the next day's passes
            else:
                self._preposition(now)
