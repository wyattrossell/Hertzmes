"""SAT and ROTOR pages."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import openrotator, sat
from ..rig import Mode
from .widgets import PolarView, button, confirm, field, grid_of, label, touch_scroll


PREPOSITION_S = 300.0        # how long before a pass the rotator is turned to where the satellite rises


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

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addLayout(vals)
        right.addLayout(grid_of(btns, 3))
        right.addLayout(nudge)
        right.addWidget(self.status)
        right.addWidget(self.ext)
        right.addWidget(self.tools_btn)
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
        ctx.rotor.passChanged.connect(self._pass)
        ctx.settingsChanged.connect(lambda k: k == "theme" and self.view.set_colors(ctx.colors))

    def _status(self, stat) -> None:
        rotor = self.ctx.rotor
        text = openrotator.describe(stat)
        if text and rotor.version:
            text += f"   Firmware {'.'.join(str(p) for p in openrotator.parse_version(rotor.version))}"
        self.ext.setText(text)

    def _pass(self, active: bool) -> None:
        self.tools_btn.setEnabled(not active)
        self.tools_btn.setText("TOOLS OFF DURING A PASS" if active else "ROTATOR TOOLS")

    def _tools(self) -> None:
        if not self.ctx.rotor.connected or not self.ctx.rotor.extended:
            return
        RotatorTools(self.window(), self.ctx).exec()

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


class RotatorTools(QDialog):
    """Setup commands of a controller that has them (Open Rotator)."""

    NORTH = ("Point the antenna at {bearing}° true before continuing, and make sure the coax is "
             "untwisted: this position becomes the middle of the cable's travel.\n\n"
             "The controller will take the antenna's present direction to be {bearing}°.")
    LEVEL = ("Set the boom level (pointing at the horizon) before continuing.\n\n"
             "The controller will take the boom's present angle to be 0° elevation.")

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        rotor = ctx.rotor
        self.state = label("", "status")
        self.state.setWordWrap(True)
        self.result = label("", "note")
        self.result.setWordWrap(True)
        self.bearing = QLineEdit("0")
        self.bearing.setMaxLength(3)
        self.bearing.setFixedWidth(90)
        self.clear_btn = button("CLEAR FAULT", on_click=lambda: self._run("clear_fault"))
        self.north_btn = button("SET NORTH", on_click=self._north)
        self.level_btn = button("SET LEVEL", on_click=self._level)
        self.off_btn = button("MOTORS OFF", "danger", on_click=lambda: self._run("motors", False))
        self.on_btn = button("MOTORS ON", on_click=lambda: self._run("motors", True))
        self.tools = [self.clear_btn, self.north_btn, self.level_btn, self.off_btn, self.on_btn]
        north = QHBoxLayout()
        north.setSpacing(6)
        north.addLayout(field("ANTENNA IS POINTING AT (0-359)", self.bearing))
        north.addWidget(self.north_btn, 1, Qt.AlignBottom)
        north.addWidget(self.level_btn, 1, Qt.AlignBottom)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.clear_btn)
        row.addWidget(self.off_btn)
        row.addWidget(self.on_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("ROTATOR TOOLS", "title"))
        lay.addWidget(self.state)
        lay.addLayout(north)
        lay.addLayout(row)
        if rotor.simulated:                      # ways to see the fault handling with no hardware
            sim = QHBoxLayout()
            sim.setSpacing(6)
            for text, what in (("SIM: STALL", "stall"), ("SIM: LOW BATTERY", "lowbatt"),
                               ("SIM: NO POWER", "nopower"), ("SIM: LOSE CAL", "uncal"),
                               ("SIM: POWER OK", "power")):
                sim.addWidget(button(text, on_click=lambda _=False, w=what: rotor.simulate(w)))
            lay.addLayout(sim)
        lay.addWidget(self.result)
        lay.addWidget(button("CLOSE", on_click=self.accept))
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 60) if win else 700)
        rotor.statusChanged.connect(self._status)
        rotor.toolDone.connect(self._done)
        rotor.passChanged.connect(self._pass)
        rotor.connectionChanged.connect(lambda on: on or self.reject())
        self._status(rotor.status)
        self._pass(rotor.pass_active)

    def _status(self, stat) -> None:
        self.state.setText(openrotator.describe(stat) or "Waiting for the controller's status...")

    def _pass(self, active: bool) -> None:
        for b in self.tools:
            b.setEnabled(not active)
        if active:
            self.result.setText("These are switched off while a satellite pass is being tracked.")

    def _run(self, name: str, arg=None) -> None:
        self.result.setText("Sent. Waiting for the controller...")
        self.ctx.rotor.tool(name, arg)

    def _north(self) -> None:
        text = self.bearing.text().strip()
        if not text.isdigit() or not 0 <= int(text) <= 359:
            self.result.setText("The bearing is a whole number from 0 to 359.")
            return
        if confirm(self, self.NORTH.format(bearing=int(text)), "SET NORTH", title="SET NORTH?", width=520):
            self._run("set_north", int(text))

    def _level(self) -> None:
        if confirm(self, self.LEVEL, "SET LEVEL", title="SET LEVEL?", width=520):
            self._run("set_level")

    def _done(self, name: str, ok: bool, reply: str) -> None:
        self.result.setText(f"Controller: {reply}")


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

        self.list = QListWidget()
        self.list.setFixedWidth(180)
        touch_scroll(self.list)
        self.list.currentTextChanged.connect(self._select)
        self.update_btn = button("UPDATE ELEMENTS", on_click=self._fetch)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.list, 1)
        left.addWidget(self.update_btn)

        self.view = PolarView(ctx.colors)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        g = QGridLayout()
        g.setHorizontalSpacing(14)
        self.vals = {}
        for i, (key, cap) in enumerate((("az", "AZIMUTH"), ("el", "ELEVATION"),
                                        ("rng", "RANGE km"), ("dop", "DOWNLINK"))):
            box, v = _value(cap)
            self.vals[key] = v
            g.addLayout(box, i // 2, i % 2)
        self.passes_lbl = label("", "status")
        self.passes_lbl.setWordWrap(True)
        self.passes_lbl.setAlignment(Qt.AlignTop)
        self.track_btn = button("ROTOR TRACK", checkable=True)
        self.track_btn.toggled.connect(self._track_toggled)
        self.doppler_btn = button("DOPPLER > RIG", checkable=True)
        self.doppler_btn.toggled.connect(self._doppler_toggled)
        toggles = QHBoxLayout()
        toggles.addWidget(self.track_btn)
        toggles.addWidget(self.doppler_btn)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addLayout(g)
        right.addWidget(label("NEXT PASSES (UTC)", "caption"))
        right.addWidget(self.passes_lbl, 1)
        right.addLayout(toggles)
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
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._fill()

    def _setting(self, key):
        if key == "theme":
            self.view.set_colors(self.ctx.colors)
        elif key == "grid":
            self._select(self.current or "")

    def _fill(self):
        keep = self.current
        names = sorted(self.sats, key=lambda n: (sat.transponder_for(n) is None, n))
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems(names)
        self.list.blockSignals(False)
        if names:
            self.list.setCurrentRow(names.index(keep) if keep in names else 0)
        else:
            self.passes_lbl.setText("No orbital elements stored.\nTap UPDATE ELEMENTS while "
                                    "online; they are kept for offline use.")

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
        self.ctx.info(f"Rotator turning to {nxt.aos_az:03.0f}° for the {nxt.aos:%H:%M} UTC pass of {self.current}.")

    def _select(self, name):
        self.current = name if name in self.sats else None
        self._parked = None
        self.passes, self.view.track = [], []
        obs = self.ctx.observer()
        if not self.current:
            return
        if not obs:
            self.passes_lbl.setText("Set your grid locator in SETUP > STATION.")
            return
        s = self.sats[self.current]
        self.passes = sat.next_passes(s, obs, hours=24, min_el=5, limit=5)
        now = sat.utcnow()
        lines = []
        for p in self.passes:
            mins = (p.aos - now).total_seconds() / 60
            when = "NOW    " if mins <= 0 else (f"in {mins:3.0f}m" if mins < 100
                                                else f"in {mins / 60:3.0f}h")
            lines.append(f"{when} {p.aos:%H:%M}-{p.los:%H:%M} max {p.max_el:2.0f}° "
                         f"{p.aos_az:03.0f}>{p.los_az:03.0f}")
        text = "\n".join(lines) or "No passes above 5° in the next 24 h."
        age = sat.elements_age_days(s)
        if age > 14:
            text = f"ELEMENTS {age:.0f} DAYS OLD - UPDATE\n" + text
        self.passes_lbl.setText(text)
        if self.passes:
            p, pts, t = self.passes[0], [], self.passes[0].aos
            while t <= p.los:
                lk = sat.look(s, obs, t)
                pts.append((lk.az, lk.el))
                t += timedelta(seconds=20)
            self.view.track = pts
        self._tick()

    def _doppler_toggled(self, on):
        if on and (not self.current or not sat.transponder_for(self.current)):
            self.ctx.error("No downlink frequency on file for this satellite.")
            self.doppler_btn.setChecked(False)
        elif on and not self.ctx.rig.connected:
            self.ctx.error("Connect a radio first.")
            self.doppler_btn.setChecked(False)
        elif on:
            self.ctx.rig.set_mode(Mode(sat.transponder_for(self.current)[2]))

    def _tick(self):
        obs = self.ctx.observer()
        if not self.current or not obs or not self.isVisible() and not (
                self.track_btn.isChecked() or self.doppler_btn.isChecked()):
            return
        try:
            lk = sat.look(self.sats[self.current], obs)
        except ValueError as e:
            self.passes_lbl.setText(str(e))
            return
        self.vals["az"].setText(f"{lk.az:05.1f}°")
        self.vals["el"].setText(f"{lk.el:+05.1f}°")
        self.vals["rng"].setText(f"{lk.range_km:,.0f}")
        tp = sat.transponder_for(self.current)
        if tp:
            rx = tp[0] + lk.doppler(tp[0])
            self.vals["dop"].setText(f"{rx / 1e6:.4f}")
            if self.doppler_btn.isChecked() and self.ctx.rig.connected and lk.el > 0:
                self.ctx.rig.set_freq(int(round(rx / 10) * 10))
        else:
            self.vals["dop"].setText("--")
        self.view.target = (lk.az, lk.el)
        if self.ctx.rotor.connected:
            self.view.heading = (self.ctx.rotor.az, self.ctx.rotor.el)
        self.view.update()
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
