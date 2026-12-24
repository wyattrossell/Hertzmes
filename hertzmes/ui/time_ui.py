"""Time synchronisation: the manager that drives the station clock, and its SETUP tab."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from .. import timesync
from ..geo import latlon_to_grid
from ..rig.transport import SerialTransport
from ..timesync import clock
from .widgets import TouchCombo, button, field, label

SOURCE_NAMES = {"system": "COMPUTER CLOCK", "ntp": "INTERNET TIME", "gps": "GPS",
                "signals": "DECODED SIGNALS", "manual": "MANUAL", "rotator": "ROTATOR GPS"}
SOURCE_TAGS = {"system": "PC", "ntp": "NTP", "gps": "GPS", "signals": "SIG", "manual": "MAN", "rotator": "ROT"}
GPS_SOURCE_NAMES = {"auto": "AUTOMATIC", "serial": "SERIAL PORT", "gpsd": "GPSD SERVICE"}


class TimeManager(QObject):
    changed = Signal()
    _ntp_done = Signal(object)                 # (offset, servers) or Exception
    _gps_offset = Signal(float, object)
    _gps_status = Signal(str)
    _gps_fix = Signal(object)                  # every fix a gpsd reports, and an invalid one when it is lost
    _gps_pick = Signal(str, int)               # automatic source: what was found, and for which start

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.status = ""
        self.gps_grid = ""
        self.gps_fix: tuple[float, float] | None = None      # the receiver's last position (lat, lon), exactly
        self.gps_speed: float | None = None      # km/h over the ground, and which way (None: not said)
        self.gps_course: float | None = None
        self.last_dts: list[float] = []        # timing of FT8/FT4 decodes in the last 90 s
        self._dt_log: list[tuple[float, float]] = []
        self._gps = None                       # a timesync.GpsReader or GpsdReader: the same calls
        self.gps_kind = ""                     # "serial" or "gpsd" while one runs
        self._gps_start = 0                    # counts starts and stops, so a late answer is dropped
        self.gpsd_answers = timesync.gpsd_answers      # tests put a stand-in here
        self._rot_offsets: list[float] = []      # the last few clock offsets from the rotator's GPS
        self._ntp_busy = False
        self._quiet = False
        self._ntp_done.connect(self._on_ntp)
        self._gps_offset.connect(self._on_gps)
        self._gps_status.connect(self._set_status)
        self._gps_fix.connect(self._on_gps_fix)
        self._gps_pick.connect(self._on_gps_pick)

    def _set_status(self, text: str) -> None:
        self.status = text
        self.changed.emit()

    def _apply(self, offset: float, source: str, persist: bool = True) -> None:
        clock.set(offset, source)
        self.ctx.settings.set("time_source", source)
        if persist:
            self.ctx.settings.set("time_offset", round(offset, 3))
        self.changed.emit()

    def apply_startup(self) -> None:
        """Restore the operator's chosen time source when the program starts."""
        s = self.ctx.settings
        source = s.get("time_source") or "system"
        if source == "ntp":
            self.sync_ntp(quiet=True)
        elif source == "gps" and (s.get("gps_port") or self.gps_source() != "serial"):
            self.start_gps(s.get("gps_port"), int(s.get("gps_baud") or 9600))
        elif source in ("manual", "signals"):
            clock.set(float(s.get("time_offset") or 0), source)
            self.changed.emit()
        elif source == "rotator":
            self._set_status("Waiting for the rotator's GPS time (connect the rotator).")

    # ---- sources -------------------------------------------------------------------
    def use_system(self) -> None:
        self.stop_gps()
        self._apply(0.0, "system")
        self._set_status("Using the computer's clock as it is.")

    def sync_ntp(self, quiet: bool = False) -> None:
        if self._ntp_busy:
            return
        self.stop_gps()
        self._ntp_busy, self._quiet = True, quiet
        self._set_status("Asking internet time servers...")

        def work():
            try:
                self._ntp_done.emit(timesync.ntp_sync())
            except timesync.TimeSyncError as e:
                self._ntp_done.emit(e)

        threading.Thread(target=work, name="ntp", daemon=True).start()

    def _on_ntp(self, result) -> None:
        self._ntp_busy = False
        if isinstance(result, Exception):
            self._set_status(f"Internet time failed: {result}")
            if not self._quiet:
                self.ctx.error(f"Internet time sync failed: {result}")
            return
        offset, n = result
        self._apply(offset, "ntp", persist=False)
        self._set_status(f"Internet time: computer clock was {offset:+.3f} s off "
                         f"({n} server{'s' if n != 1 else ''}).")

    def start_gps(self, port: str, baud: int) -> None:
        """Start following the GPS, from the source the `gps_source` setting names: the
        receiver's serial port, the gpsd service, or (automatic) gpsd if one answers and the
        serial port if not. With gpsd no serial port is opened at all."""
        self.stop_gps()
        s = self.ctx.settings
        source = self.gps_source()
        if source == "serial" and not port:
            self.ctx.error("Choose the GPS receiver's serial port first.")
            return
        if port:
            s.set("gps_port", port)
            s.set("gps_baud", baud)
        s.set("time_source", "gps")
        if source == "serial":
            self._start_serial(port, baud)
        elif source == "gpsd":
            self._start_gpsd()
        else:
            # asking whether a gpsd answers may take a moment: never on the screen's thread
            host, tcp = timesync.gpsd_addr(s.get("gpsd_addr"))
            start = self._gps_start
            self._set_status(f"GPS: looking for gpsd at {host}:{tcp}...")

            def look():
                kind = timesync.choose_gps_source("auto", host, tcp, self.gpsd_answers)
                self._gps_pick.emit(kind, start)

            threading.Thread(target=look, name="gps-pick", daemon=True).start()

    def gps_source(self) -> str:
        return timesync.gps_source(self.ctx.settings.get("gps_source"))

    def _start_serial(self, port: str, baud: int) -> None:
        self.gps_kind = "serial"
        self._gps = timesync.GpsReader(lambda: SerialTransport(port, baud),
                                       self._gps_offset.emit, self._gps_status.emit)
        self._gps.start()

    def _start_gpsd(self) -> None:
        host, tcp = timesync.gpsd_addr(self.ctx.settings.get("gpsd_addr"))
        self.gps_kind = "gpsd"
        self._gps = timesync.GpsdReader(host, tcp, self._gps_offset.emit, self._gps_status.emit,
                                        self._gps_fix.emit)
        self._gps.start()

    def _on_gps_pick(self, kind: str, start: int) -> None:
        if start != self._gps_start or self._gps is not None:
            return                               # stopped or started again while it was looking
        s = self.ctx.settings
        if kind == "gpsd":
            self._start_gpsd()
        elif s.get("gps_port"):
            self._start_serial(s.get("gps_port"), int(s.get("gps_baud") or 9600))
        else:
            host, tcp = timesync.gpsd_addr(s.get("gpsd_addr"))
            self._set_status(f"GPS: no gpsd answers at {host}:{tcp} and no serial port is chosen.")

    def _on_gps_fix(self, fix) -> None:
        """A gpsd's report of the fix. The position is kept as it comes; when the fix is
        lost the position is forgotten, so that nothing goes on using a stale one."""
        if self.gps_kind != "gpsd":
            return                               # a report still on its way from a reader since stopped
        if fix.valid and fix.lat is not None and fix.lon is not None:
            had = self.gps_fix is not None
            self._place(fix.lat, fix.lon, fix.speed_kmh, fix.course, bool(self.ctx.settings.get("gps_position")),
                        "the GPS receiver")
            if not had:
                self.changed.emit()
        elif self.gps_fix is not None:
            self.gps_fix, self.gps_speed, self.gps_course = None, None, None
            self.changed.emit()

    def stop_gps(self) -> None:
        self._gps_start += 1
        if self._gps is not None:
            self._gps.stop()
            self._gps = None
        if self.gps_kind == "gpsd":
            self.gps_fix, self.gps_speed, self.gps_course = None, None, None
        self.gps_kind = ""

    def _place(self, lat: float, lon: float, speed, course, follow: bool, who: str) -> None:
        """A receiver's position: kept for the pages that want it exactly, and, if the grid is
        to follow it, the station's grid square (to six characters, about five kilometres);
        the operator is told when that changes."""
        self.gps_grid = latlon_to_grid(lat, lon)
        self.gps_fix = (float(lat), float(lon))
        self.gps_speed, self.gps_course = speed, course
        s = self.ctx.settings
        if follow and self.gps_grid[:6].lower() != (s.get("grid") or "")[:6].lower():
            grid = self.gps_grid[:4].upper() + self.gps_grid[4:6].lower()
            self.ctx.set("grid", grid)
            self.ctx.info(f"Station position from {who}: {grid}.")

    def use_rotator(self) -> None:
        """Take the time from the rotator controller's GPS, which comes with its telemetry."""
        self.stop_gps()
        self._rot_offsets = []
        self.ctx.settings.set("time_source", "rotator")
        self._set_status("Waiting for the rotator's GPS time...")

    def feed_rotator(self, tlm) -> None:
        """Telemetry from a V2 rotator controller (None when it stops). Its GPS gives the
        station's position while `rotor_gps_position` is on, and the station clock while the
        time source is the rotator."""
        if tlm is None:
            return
        s = self.ctx.settings
        if s.get("rotor_gps_position") and tlm.fix and tlm.lat is not None and tlm.lon is not None:
            self._place(tlm.lat, tlm.lon, None, None, True, "the rotator's GPS")
            self.changed.emit()
        if s.get("time_source") != "rotator":
            return
        offset = tlm.clock_offset
        if offset is None:
            self._set_status("Rotator GPS: no time yet (it needs a fix first).")
            return
        # the middle of the last five: one late answer on the link does not move the clock
        self._rot_offsets = (self._rot_offsets + [offset])[-5:]
        best = sorted(self._rot_offsets)[len(self._rot_offsets) // 2]
        clock.set(best, "rotator")
        self.status = (f"Rotator GPS time: computer clock is {best:+.2f} s off"
                       + (" (counted from the GPS pulse)." if tlm.pps else " (no pulse: good to about a second)."))
        self.changed.emit()

    def _on_gps(self, offset: float, fix) -> None:
        clock.set(offset, "gps")
        if fix.lat is not None and fix.lon is not None and fix.valid:
            self._place(fix.lat, fix.lon, fix.speed_kmh, fix.course, bool(self.ctx.settings.get("gps_position")),
                        "the GPS receiver")
        self.status = f"GPS time: computer clock is {offset:+.2f} s off." + \
                      ("" if fix.valid else " (no position fix yet)")
        if self.gps_kind == "gpsd":
            words = timesync.fix_words(fix)
            self.status += " From gpsd" + (f": {words}." if words else ".")
        self.changed.emit()

    def nudge(self, delta: float) -> None:
        self.stop_gps()
        self._apply(clock.offset + delta, "manual")
        self._set_status(f"Manual offset {clock.offset:+.1f} s.")

    def note_dts(self, dts: list[float]) -> None:
        """Pool the timing of recent decodes: a few periods together give enough
        stations for a trustworthy median even on a quiet band."""
        now = time.time()
        self._dt_log = [(t, d) for t, d in self._dt_log if now - t < 90] + [(now, d) for d in dts]
        self.last_dts = [d for _, d in self._dt_log]

    def sync_from_signals(self) -> bool:
        shift = timesync.offset_from_dts(self.last_dts)
        if shift is None:
            self.ctx.error("Not enough decoded stations yet. Open DIGI > FT8 and wait until at "
                           "least three stations have been decoded, then try again.")
            return False
        self.stop_gps()
        # stations that look late (positive DT) mean our clock is ahead: move it back
        self._apply(clock.offset - shift, "signals")
        self.last_dts, self._dt_log = [], []
        self._set_status(f"Lined up with {SOURCE_NAMES['signals'].lower()}: moved {-shift:+.2f} s.")
        return True

    def shutdown(self) -> None:
        self.stop_gps()


class TimeTab(QWidget):
    def __init__(self, ctx, fill_ports):
        super().__init__()
        self.ctx, self.tm = ctx, ctx.time
        self.utc = label("", "value")
        self.detail = label("", "status")
        self.src_btns = {}
        srow = QHBoxLayout()
        srow.setSpacing(6)
        for key, slot in (("system", self.tm.use_system), ("ntp", self.tm.sync_ntp),
                          ("gps", self._gps), ("signals", self.tm.sync_from_signals)):
            b = button(SOURCE_NAMES[key], checkable=True)
            b.clicked.connect(lambda _=False, s=slot: s())
            self.src_btns[key] = b
            srow.addWidget(b)
        self.port = TouchCombo()
        self._fill_ports = fill_ports
        fill_ports(self.port, ctx.settings.get("gps_port") or "", blank="(select port)")
        self.baud = TouchCombo()
        for b in (4800, 9600, 19200, 38400, 57600, 115200):
            self.baud.addItem(str(b), b)
        self.baud.select_data(int(ctx.settings.get("gps_baud") or 9600))
        # where the GPS is read from: its serial port, the gpsd service, or whichever is there
        self.source = TouchCombo()
        for key in timesync.GPS_SOURCES:
            self.source.addItem(GPS_SOURCE_NAMES[key], key)
        self.source.select_data(self.tm.gps_source())
        self.source.currentIndexChanged.connect(self._source_chosen)
        self.gpsd = QLineEdit(str(ctx.settings.get("gpsd_addr") or timesync.GPSD_ADDR))
        self.gpsd.setPlaceholderText(timesync.GPSD_ADDR)
        self.gpsd.editingFinished.connect(self._gpsd_typed)
        # the station's grid square follows the GPS receiver's position while this is on
        self.grid_btn = button("GRID FROM GPS", checkable=True)
        self.grid_btn.setChecked(bool(ctx.settings.get("gps_position")))
        self.grid_btn.toggled.connect(self._use_grid)
        nudge = QHBoxLayout()
        nudge.setSpacing(6)
        for text, d in (("-1 s", -1.0), ("-0.1 s", -0.1), ("+0.1 s", 0.1), ("+1 s", 1.0)):
            nudge.addWidget(button(text, on_click=lambda _=False, d=d: self.tm.nudge(d)))
        self.note = label("", "note")
        self.note.setWordWrap(True)

        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        g.addLayout(field("GPS SERIAL PORT", self.port), 0, 0, 1, 2)
        g.addLayout(field("GPS BAUD", self.baud), 0, 2)
        g.addWidget(button("REFRESH PORTS", on_click=lambda: fill_ports(
            self.port, self.port.currentData() or "", blank="(select port)")), 0, 3, alignment=Qt.AlignBottom)
        g.addLayout(field("GPS SOURCE", self.source), 1, 0, 1, 2)
        g.addLayout(field("GPSD ADDRESS (HOST:PORT)", self.gpsd), 1, 2, 1, 2)
        nl = QVBoxLayout()
        nl.setSpacing(2)
        nl.addWidget(label("ADJUST BY HAND", "caption"))
        nl.addLayout(nudge)
        g.addLayout(nl, 2, 0, 1, 3)
        g.addWidget(self.grid_btn, 2, 3, alignment=Qt.AlignBottom)

        top = QHBoxLayout()
        top.addWidget(self.utc)
        top.addWidget(self.detail, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addWidget(label("TIME SOURCE (FT8, FT4 and JS8 need the clock within about a second)",
                            "caption"))
        lay.addLayout(srow)
        lay.addLayout(g)
        lay.addWidget(self.note)
        lay.addStretch(1)
        self.tm.changed.connect(self._refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(500)
        self._show_source()
        self._refresh()

    def _gps(self):
        self.tm.start_gps(self.port.currentData() or "", self.baud.currentData())

    def _source_chosen(self, _index=0):
        """Another GPS source: stored, and used at once if the GPS is what sets the clock."""
        self.ctx.settings.set("gps_source", self.source.currentData())
        self._show_source()
        self._again()

    def _gpsd_typed(self):
        host, tcp = timesync.gpsd_addr(self.gpsd.text())
        text = f"{host}:{tcp}"
        self.gpsd.setText(text)
        if text != (self.ctx.settings.get("gpsd_addr") or timesync.GPSD_ADDR):
            self.ctx.settings.set("gpsd_addr", text)
            self._again()

    def _again(self):
        if timesync.clock.source == "gps" or self.tm.gps_kind or self.ctx.settings.get("time_source") == "gps":
            port = self.port.currentData() or ""
            if port or self.tm.gps_source() != "serial":
                self.tm.start_gps(port, self.baud.currentData())
            else:
                self.tm.stop_gps()
                self.tm._set_status("GPS: choose the receiver's serial port, then press GPS.")

    def _show_source(self):
        """The serial boxes matter for the serial port (and as automatic's second choice);
        the address only for gpsd."""
        source = self.tm.gps_source()
        self.port.setEnabled(source != "gpsd")
        self.baud.setEnabled(source != "gpsd")
        self.gpsd.setEnabled(source != "serial")

    def _use_grid(self, on: bool):
        self.ctx.settings.set("gps_position", bool(on))
        g = self.tm.gps_grid
        if on and g and g[:6].lower() != (self.ctx.settings.get("grid") or "")[:6].lower():
            grid = g[:4].upper() + g[4:6].lower()
            self.ctx.set("grid", grid)
            self.ctx.info(f"Grid locator set to {grid} from GPS.")

    def _refresh(self):
        if not self.isVisible():
            return
        c = timesync.clock
        self.utc.setText(time.strftime("%H:%M:%S", time.gmtime(c.now())) + " UTC")
        age = f", set {int(time.time() - c.updated)} s ago" if c.updated else ""
        self.detail.setText(f"  {SOURCE_NAMES[c.source]}   offset {c.offset:+.3f} s{age}")
        for key, b in self.src_btns.items():
            b.setChecked(key == c.source)
        self.grid_btn.setText(f"GRID FROM GPS {self.tm.gps_grid[:6]}" if self.tm.gps_grid else "GRID FROM GPS")
        self.note.setText(self.tm.status or
                          "COMPUTER CLOCK trusts Windows. INTERNET TIME checks time servers "
                          "directly. GPS reads a receiver's serial data, or asks the gpsd service. DECODED SIGNALS lines "
                          "up with FT8 stations already on the band and needs no internet.")
