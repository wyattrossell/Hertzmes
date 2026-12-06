"""SCAN page: a wide waterfall, the signals found in it, and what each one probably is. Three
ways of looking: LIVE shows everything the receiver delivers around the frequency it is on; a
sweep runs a HackRF across a whole band; STEP tunes an ordinary radio across a band a step at
a time. When the picture is frozen (LISTEN switched off, or STOP), the last half minute is
frozen with it: a tap on a transmission plays it again, and what was played is kept as a clip.
Nothing here needs the internet, and nothing here can transmit."""

from __future__ import annotations

import math
import threading
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import adsb, capture, decoders, geo, scan, sdr, simband, sigstore, timesync
from ..audio import SPAN_BINS, SPAN_HZ
from ..dsp import FS
from ..rig import Mode
from . import rigfall
from .waterfall import _lut
from .widgets import FormDialog, TouchCombo, button, confirm, grid_of, label, touch_scroll

FOUND, MARKS, HEARD, TEXT, TAPES, AIR, CLIPS = "found", "marks", "heard", "text", "tapes", "air", "clips"
STEP = "step:"               # a view that tunes the radio itself across a stretch: "step:100000", "step:band"
# the modes in which the sound of a radio heard through a sound card is a piece of the band
SIDEBAND = ("USB", "DATA-U", "LSB", "DATA-L", "CW", "CW-R")
ADSB = "adsb"                # the view that puts a HackRF on 1090 MHz for aircraft positions
WIDE = "wide"                # a sweep of 20 MHz centred on the frequency the receiver is tuned to


def geo_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from one place to another, degrees from north."""
    a1, a2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(a2)
    x = math.cos(a1) * math.sin(a2) - math.sin(a1) * math.cos(a2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360.0
SCAN_SETTLE_S = 0.9          # how long the scanner waits on a narrow-FM bookmark for its squelch to open
SCAN_LISTEN_S = 4.0          # how long it stays on a bookmark in a mode that has no squelch
SCAN_HANG_S = 3.0            # how long it stays after a transmission ends, for the reply
COLS, ROWS = 1024, 160
RANGE_DB = 45.0
SCALE_H = 16
LIVE = "live"
# name, from MHz, to MHz: what a HackRF can be swept across
RANGES = [("FM BROADCAST 88-108", 88, 108), ("AIRCRAFT 118-137", 118, 137), ("2 m 144-148", 144, 148),
          ("VHF 136-174", 136, 174), ("70 cm 420-450", 420, 450), ("UHF 400-520", 400, 520),
          ("VHF + UHF 30-520", 30, 520), ("30-1000 MHz", 30, 1000), ("HF 1-30", 1, 30)]


def _nice_step(span_hz: float, most: int = 7) -> float:
    for exp in range(0, 10):
        for m in (1, 2, 5):
            step = m * 10 ** exp
            if span_hz / step <= most:
                return float(step)
    return span_hz


class WideFall(QWidget):
    """A spectrum line over a waterfall, for any span of frequencies. Tap to pick a frequency."""

    picked = Signal(float)
    tapped = Signal(float, float)        # the frequency under a tap, and when that row was drawn (0 = no row there)

    def __init__(self, colors: dict, theme: str, parent=None):
        super().__init__(parent)
        self.colors = colors
        self._table = _lut(theme)
        self.f_lo, self.f_hi = 0.0, 1.0
        self.marker = 0.0                    # Hz of the signal selected
        self.signals: list = []              # scan.Signal, marked along the top
        self.frozen = False                  # held still: rows that arrive are not drawn
        self.heard: tuple | None = None      # (Hz, from when, to when) of the stretch being played again
        self.kept: tuple | None = None       # (lowest Hz, highest Hz) of what can be played again, when frozen
        self._times = np.zeros(ROWS)         # when each row was drawn (newest first)
        self._data = np.zeros((ROWS, COLS), dtype=np.uint8)
        self._avg: np.ndarray | None = None
        self._floor = -100.0
        self.setMinimumHeight(140)

    def set_theme(self, colors: dict, theme: str) -> None:
        self.colors, self._table = colors, _lut(theme)
        self.update()

    def set_span(self, f_lo: float, f_hi: float) -> None:
        if (f_lo, f_hi) != (self.f_lo, self.f_hi) and not self.frozen:
            self.f_lo, self.f_hi = f_lo, f_hi
            self._data[:] = 0
            self._times[:] = 0
            self._avg = None
            self.update()

    def _top(self) -> int:
        """Where the waterfall begins, under the scale and the spectrum line."""
        return SCALE_H + max(40, int((self.height() - SCALE_H) * 0.3))

    def _y(self, when: float) -> float | None:
        """Where on the widget the row drawn at a moment is (None: not in the picture)."""
        rows = np.nonzero(self._times > 0)[0]
        if not len(rows) or not self._times[rows[-1]] - 1.0 <= when <= self._times[0] + 1.0:
            return None
        row = int(np.argmin(np.abs(self._times[:rows[-1] + 1] - when)))
        return self._top() + (row + 0.5) * (self.height() - self._top()) / ROWS

    @staticmethod
    def _fit(db: np.ndarray) -> np.ndarray:
        n = len(db)
        if n >= COLS:                        # the strongest point of each stretch: nothing narrow is lost
            return np.maximum.reduceat(db, (np.arange(COLS) * n) // COLS)
        return np.interp(np.linspace(0, n - 1, COLS), np.arange(n), db)

    def add_row(self, db: np.ndarray, now: float | None = None) -> None:
        if self.frozen:
            return
        self._times[1:] = self._times[:-1]
        self._times[0] = time.time() if now is None else now
        cols = self._fit(np.asarray(db, dtype=np.float64))
        self._avg = cols if self._avg is None else self._avg + 0.35 * (cols - self._avg)
        med = float(np.median(cols))
        self._floor = med if abs(med - self._floor) > 20 else self._floor + 0.1 * (med - self._floor)
        self._data[1:] = self._data[:-1]
        self._data[0] = np.clip((cols - self._floor + 7.0) * (255.0 / RANGE_DB), 0, 255).astype(np.uint8)
        self.update()

    def _x(self, hz: float) -> float:
        return (hz - self.f_lo) / max(1.0, self.f_hi - self.f_lo) * self.width()

    def paintEvent(self, _):
        c = self.colors
        p = QPainter(self)
        w, h = self.width(), self.height()
        spec_h = max(40, int((h - SCALE_H) * 0.3))
        top = SCALE_H + spec_h
        p.fillRect(0, 0, w, top, QColor(c["panel2"]))
        img = QImage(self._data.data, COLS, ROWS, COLS, QImage.Format_Indexed8)
        img.setColorTable(self._table)
        p.drawImage(QRectF(0, top, w, h - top), img)
        f = QFont("Consolas")
        f.setPixelSize(10)
        p.setFont(f)
        span = self.f_hi - self.f_lo
        step = _nice_step(span)
        digits = 0 if step >= 1e6 else 1 if step >= 1e5 else 2 if step >= 1e4 else 3
        tick = np.ceil(self.f_lo / step) * step
        p.setPen(QColor(c["dim"]))
        while tick < self.f_hi:
            x = self._x(tick)
            p.drawLine(QPointF(x, SCALE_H - 4), QPointF(x, SCALE_H))
            if 30 < x < w - 30:
                p.drawText(QRectF(x - 40, 0, 80, SCALE_H - 3), Qt.AlignCenter, f"{tick / 1e6:.{digits}f}")
            tick += step
        if self._avg is not None:            # the spectrum line: one point per pixel across
            n = max(2, min(w, COLS))
            lvl = np.maximum.reduceat(self._avg, (np.arange(n) * COLS) // n)
            y = top - 2 - np.clip((lvl - self._floor + 4.0) / RANGE_DB, 0, 1) * (spec_h - 6)
            xs = (np.arange(n) + 0.5) * w / n
            p.setPen(QPen(QColor(c["accent"]), 1))
            p.drawPolyline(QPolygonF([QPointF(float(a), float(b)) for a, b in zip(xs, y)]))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["dim"]))
        for s in self.signals:               # a small mark over each signal found
            x = self._x(s.freq)
            p.drawPolygon(QPolygonF([QPointF(x - 3, SCALE_H), QPointF(x + 3, SCALE_H), QPointF(x, SCALE_H + 5)]))
        if self.f_lo < self.marker < self.f_hi:
            x = self._x(self.marker)
            p.setPen(QPen(QColor(c["tx"]), 1))
            p.drawLine(QPointF(x, SCALE_H), QPointF(x, h))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["tx"]))
            p.drawPolygon(QPolygonF([QPointF(x - 6, 0), QPointF(x + 6, 0), QPointF(x, SCALE_H - 2)]))
        if self.frozen:
            if self.kept is not None:        # what can be played again: the rest is dimmed
                shade = QColor(c["bg"])
                shade.setAlpha(150)
                x0, x1 = max(0.0, self._x(self.kept[0])), min(float(w), self._x(self.kept[1]))
                p.fillRect(QRectF(0, top, x0, h - top), shade)
                p.fillRect(QRectF(x1, top, w - x1, h - top), shade)
            if self.heard is not None:       # the stretch being played again: a bracket beside it
                hz, t0, t1 = self.heard
                y0, y1, x = self._y(t0), self._y(t1), self._x(hz)
                if y0 is not None:
                    y1 = y1 if y1 is not None else float(top)
                    p.setPen(QPen(QColor(c["text"]), 2))
                    for dx in (-9.0, 9.0):
                        p.drawLine(QPointF(x + dx, y0), QPointF(x + dx, y1))
                        p.drawLine(QPointF(x + dx, y0), QPointF(x + dx - dx / 3, y0))
                        p.drawLine(QPointF(x + dx, y1), QPointF(x + dx - dx / 3, y1))
            f.setPixelSize(11)
            f.setBold(True)
            p.setFont(f)
            box = QRectF(6, top + 4, 62, 16)
            p.fillRect(box, QColor(c["tx"]))
            p.setPen(QColor("#000000"))
            p.drawText(box, Qt.AlignCenter, "FROZEN")
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(0, 0, w - 1, h - 1)

    def when_at(self, y: float) -> float:
        """When the row under a height of the widget was drawn (0: there is no row there)."""
        top = self._top()
        if y < top:
            return 0.0
        row = int((y - top) / max(1, self.height() - top) * ROWS)
        return float(self._times[min(ROWS - 1, max(0, row))])

    def mousePressEvent(self, e):
        hz = self.f_lo + e.position().x() / max(1, self.width()) * (self.f_hi - self.f_lo)
        self.tapped.emit(hz, self.when_at(e.position().y()))
        self.picked.emit(hz)


class ScanPage(QWidget):
    rowReady = Signal(object, float, float)      # dB per bin, lowest frequency Hz, Hz per bin (from other threads)
    sweepError = Signal(str)
    clipReady = Signal(object, float, str, float, float)     # sound, Hz, mode, from when, which request it answers

    NEED_RADIO = ("To look around a frequency and to listen, connect a radio on the RIG page: an SDR receiver "
                  "(a preset of maker SDR) shows the most; an ordinary radio shows what it hears, and STEP tunes "
                  "it across a band. A HackRF can be swept across a band without any of that.")
    NEED_CAT = ("STEP tunes the radio itself across the band, so it needs a radio the computer can tune (CAT), "
                "connected on the RIG page. With an SDR receiver use LIVE, WIDE or a SWEEP instead.")

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.found: list[scan.Signal] = []
        self.selected: scan.Signal | None = None
        self._avg: np.ndarray | None = None
        self._span = (0.0, 0.0)                  # (lowest Hz, Hz per bin) of the rows being shown
        self._rows = 0
        self._last_detect = 0.0
        self._coarse = 0.0                       # Hz a sweep-read frequency may be off; 0 once refined
        self._live_on = False
        self._program = None                     # hackrf_sweep as a list, set by checks; None = find it
        self.sweep = scan.Sweep("", self.rowReady.emit, self.sweepError.emit)

        self.where = TouchCombo()
        self.where.addItem("LIVE: AROUND THE FREQUENCY TUNED", LIVE)
        self.where.addItem("WIDE: 20 MHz AROUND IT (SWEPT)", WIDE)
        for text, what in (("100 kHz AROUND IT", "100000"), ("500 kHz AROUND IT", "500000"),
                           ("THE WHOLE BAND IT IS ON", "band")):
            self.where.addItem("STEP THE RADIO: " + text, STEP + what)
        for name, lo, hi in RANGES:
            self.where.addItem("SWEEP: " + name, f"{lo}:{hi}")
        self.where.addItem("AIRCRAFT: POSITIONS ON 1090 MHz", ADSB)
        self.planes: list = []                   # (km away or None, adsb.Aircraft), nearest first
        self.air = ctx.air                       # shared with the MAP page
        ctx.airTable.connect(self._air_table)
        self.where.activated.connect(self._where_chosen)
        self.run_btn = button("STOP", checkable=True)
        self.run_btn.setChecked(True)
        self.run_btn.setFixedWidth(110)
        self.run_btn.clicked.connect(self._run_clicked)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.where, 1)
        top.addWidget(self.run_btn)

        self.wf = WideFall(ctx.colors, ctx.settings.get("theme"))
        self.wf.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.wf.picked.connect(self._picked)
        self.wf.tapped.connect(self._tapped)
        # the last half minute of what the receiver delivers, to hear again once the picture is frozen
        self.ring = capture.Ring(float(ctx.settings.get("scan_keep_s") or capture.SECONDS))
        self.held: capture.Frozen | None = None  # that half minute, frozen
        self._held_sound = None                  # (sound, when it ends, dial Hz, mode) of a radio heard through a sound card
        self._frozen = False
        self._replay_n = 0                       # which replay is wanted (an older one still being made is dropped)
        self._stepper = None                     # scan.Stepper or scan.MeterStepper while the radio is being stepped
        self._step_back = None                   # (Hz, mode) the radio was on before it was stepped
        self._step_what = ""
        self._sound_on = False                   # this page has the sound-card engine running
        self._scene = None                       # the simulated band, for the simulated radio
        self._export_dir = None                  # where EXPORT copies a clip (None: Documents, Hertzmes, clips)
        self.clipReady.connect(self._clip_ready)
        ctx.audio.spectrum.connect(self._sound_row)
        self.state = label("", "note")
        self.state.setWordWrap(True)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(top)
        left.addWidget(self.wf, 1)
        left.addWidget(self.state)

        self.show_what = TouchCombo()            # what the list below holds
        for key, text in ((FOUND, "SIGNALS FOUND"), (MARKS, "BOOKMARKS"), (HEARD, "HEARD BEFORE"),
                          (TEXT, "MESSAGES DECODED"), (CLIPS, "CLIPS (HEARD AGAIN)"), (TAPES, "RECORDINGS"),
                          (AIR, "AIRCRAFT")):
            self.show_what.addItem(text, key)
        self.show_what.activated.connect(lambda _: self._fill())
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row_chosen)
        self.save_btn = button("SAVE", on_click=self._save)
        self.rec_btn = button("REC", checkable=True)
        self.rec_btn.clicked.connect(self._record)
        self.step_btn = button("SCAN", checkable=True)
        self.step_btn.clicked.connect(self._scan_toggled)
        self.info = label("Tap a signal in the list or on the waterfall.", "status")
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignTop)
        self.info.setMinimumHeight(96)
        self.mode_btns = {}
        for m in sdr.MODES:
            b = button(m, checkable=True)
            b.clicked.connect(lambda _=False, m=m: self._mode(m))
            self.mode_btns[m] = b
        self.listen_btn = button("LISTEN", "primary", checkable=True)
        self.listen_btn.clicked.connect(self._listen)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.show_what)
        right.addWidget(self.list, 1)
        right.addWidget(self.info)
        right.addLayout(grid_of([self.save_btn, self.rec_btn, self.step_btn], 3, spacing=4))
        right.addLayout(grid_of(self.mode_btns.values(), 5, spacing=4))
        self.nr_btn = ctx.nr_button()
        self.nr_btn.setFixedWidth(64)
        listen_row = QHBoxLayout()
        listen_row.setSpacing(4)
        listen_row.addWidget(self.listen_btn, 1)
        listen_row.addWidget(self.nr_btn)
        right.addLayout(listen_row)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(270)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)

        self.rowReady.connect(self._row)
        self.sweepError.connect(self._sweep_failed)
        ctx.settingsChanged.connect(lambda key: key == "theme" and self.wf.set_theme(ctx.colors, ctx.settings.get("theme")))
        ctx.voice.runningChanged.connect(self.listen_btn.setChecked)
        ctx.rig.connectionChanged.connect(lambda *_: self._view())
        ctx.rig.stateChanged.connect(self._rig_state)
        ctx.sdrState.connect(self._say)
        ctx.decodedText.connect(self._decoded)
        self._rows_of: list = []                 # what each row of the list stands for, in the view shown
        self._playing = None                     # the recording being played instead of the receiver
        self._scan_i, self._scan_until, self._scan_held = -1, 0.0, False
        self.tick = QTimer(self)                 # the bookmark scanner, and the recorder's clock
        self.tick.timeout.connect(self._tick)
        self.tick.start(200)
        self._fill()

    # ---- which view, and whether it runs ---------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._view()

    def hideEvent(self, e):
        self._stop_scan()
        self._stop_recording()
        self._play(None)
        self._step_stop()
        self._unfreeze()
        self.ring.clear()
        self.ctx.stop_sound()
        self._live(False)
        self._sound(False)
        self.sweep.stop()                        # the receiver is somebody else's again
        self.air.stop()
        self.ctx.activity.save(force=True)
        super().hideEvent(e)

    def _sweep_program(self):
        if self._program is not None:
            return self._program
        return scan.sweep_program(sdr.find_hackrf(self.ctx.settings.get("sdr_hackrf") or ""))

    def _view(self) -> None:
        """Start whatever the two controls at the top ask for, and stop the other."""
        want = self.where.currentData()
        run = self.run_btn.isChecked() and self.isVisible()
        self.run_btn.setText("STOP" if self.run_btn.isChecked() else "START")
        if run:
            self._unfreeze()
        stepping = run and want.startswith(STEP)
        if want in (LIVE, ADSB) or not run or stepping:
            self.sweep.stop()
        if want != ADSB or not run:
            self.air.stop()
        if not stepping:
            self._step_stop()
        self._live(run and want == LIVE)
        self._sound(run and (stepping or want == LIVE) and self._radio_kind() == "sound")
        if stepping:
            self._step_start(want[len(STEP):])
            self._say()
            return
        if run and want == ADSB:
            if self.air.running:
                return
            if self.ctx.settings.get("sdr_kind") != "hackrf":
                self._refuse("Aircraft positions need a HackRF (SETUP > SDR): they are sent on 1090 MHz, "
                             "two million pulses a second.")
                return
            self.planes = []
            self.ctx.start_aircraft()
            self.show_what.select_data(AIR)
            self._fill()
        elif run and want != LIVE:
            if want == WIDE:                     # 20 MHz centred on where the receiver was tuned
                mid = (self.ctx.rig.state.freq if self.ctx.sdr_rx() and self.ctx.rig.state.freq else 146_000_000) / 1e6
                lo = max(1, int(round(mid)) - 10)
                hi = lo + 20
            else:
                lo, hi = (int(v) for v in want.split(":"))
            if self.sweep.running and (self.sweep.lo, self.sweep.hi) == (lo, hi):
                return
            if self.ctx.settings.get("sdr_kind") != "hackrf":
                self._refuse("Sweeping a band needs a HackRF (SETUP > SDR). An RTL-SDR shows LIVE only.")
                return
            self.ctx.set_voice(False)            # one program at a time has the HackRF
            self.sweep._argv = self._program or [self._sweep_program()]
            try:
                self.sweep.start(lo, hi)
            except sdr.SdrError as e:
                self._refuse(str(e)[:1].upper() + str(e)[1:])
                return
            self._avg, self._rows = None, 0
        self._say()

    def _refuse(self, text: str) -> None:
        self.ctx.error(text)
        self.run_btn.setChecked(False)
        self.run_btn.setText("START")
        self._say()

    def _live(self, on: bool) -> None:
        """LIVE keeps the receiver running (as a listener that wants no audio) and takes
        everything it delivers for the waterfall."""
        rx = self.ctx.sdr
        on = on and self.ctx.sdr_rx()
        if on and not self._live_on:
            self._avg, self._rows = None, 0
            self.ring.clear()
            rx.wide = self._wide
            rx.add_sink(self._quiet)
        elif not on and self._live_on:
            if rx.wide == self._wide:            # the RIG page may have taken the picture over meanwhile
                rx.wide = None
            rx.remove_sink(self._quiet)
        self._live_on = on

    # ---- an ordinary radio, heard through its sound card ------------------------------------------
    def _radio_kind(self) -> str:
        """"sdr": an SDR receiver does the receiving. "sound": a radio the computer hears through
        a sound card. "": nothing to look with."""
        rig = self.ctx.rig
        p = rig.preset if rig.connected else None
        if p is None:
            return ""
        if self.ctx.sdr_rx():
            return "sdr"
        return "sound" if (p.model.protocol == "sim" or p.rx_in) else ""

    def _sound(self, on: bool) -> None:
        """Have the sound-card engine running for this page, or let it go."""
        ctx, rig = self.ctx, self.ctx.rig
        if on and not self._sound_on:
            p = rig.preset
            sim = p.model.protocol == "sim"
            ctx.hold_audio("scan")
            if sim:
                self._scene = simband.TuningScene(float(rig.state.freq or 14_074_000))
                self._scene.mode = rig.state.mode.value if rig.state.mode else "USB"
                ctx.audio.scene = self._scene
            ctx.audio.start(p.rx_in, p.audio_out, sim=sim)
            self._avg, self._rows = None, 0
        elif not on and self._sound_on:
            ctx.release_audio("scan")
        self._sound_on = on

    def _sound_row(self, db, _peak) -> None:
        """A spectrum of the radio's sound (from the sound-card engine, on this thread)."""
        if not self._sound_on or not self.isVisible():
            return
        st = self.ctx.rig.state
        if self._stepper is not None:
            if isinstance(self._stepper, scan.Stepper):
                nxt = self._stepper.feed(db, time.monotonic(), st.freq)
                if nxt is not None:
                    self.ctx.rig.set_freq(nxt)
                    self._row(*self._stepper.spectrum())
            return
        if self.where.currentData() != LIVE or self._frozen:
            return
        mode = st.mode.value if st.mode else ""
        row = rigfall.sound_row(mode, float(st.freq), db, SPAN_HZ / SPAN_BINS,
                                float(self.ctx.settings.get("cw_pitch") or rigfall.CW_PITCH))
        if row is not None:
            self._row(*row)

    def _meter_level(self) -> float | None:
        """What the radio's own meter says, dB (an S-unit is 6): for stepping an FM radio. A radio
        with no meter but a squelch that reports (the TM-V71A) gives 0 or 30."""
        st = self.ctx.rig.state
        if st.smeter is not None:
            return 6.0 * float(st.smeter)
        extra = st.extra or {}
        try:
            busy = extra["bands"][extra["rx"]]["busy"]
        except (KeyError, IndexError, TypeError):
            return None
        return None if busy is None else 30.0 if busy else 0.0

    def _step_start(self, what: str) -> None:
        rig = self.ctx.rig
        if self._stepper is not None:
            if what == self._step_what:
                return
            self._step_stop()
        if not rig.connected or not rig.cat or self.ctx.sdr_rx():
            self._refuse(self.NEED_CAT)
            return
        st = rig.state
        mode = st.mode.value if st.mode else ""
        fm = mode in ("FM", "DATA-FM") or bool(rig.steps)
        lo, hi = scan.step_range(float(st.freq), what if what == "band" else int(what),
                                 [(b[0], b[1], b[2]) for b in geo.BANDS])
        if fm:
            if self._meter_level() is None:
                self._refuse("This radio has no signal meter or squelch report the computer can read, so an FM "
                             "band cannot be stepped with it. An SDR receiver shows FM bands.")
                return
            step = max(5000, int(min(rig.steps))) if rig.steps else 5000
            self._stepper = scan.MeterStepper(lo, hi, step)
        else:
            if self._radio_kind() != "sound":
                self._refuse("Stepping an SSB radio needs its receive sound: choose AUDIO FROM RADIO for it in "
                             "SETUP > RADIOS.")
                return
            self._stepper = scan.Stepper(lo, hi, float(SPAN_HZ), SPAN_BINS)
        self._step_what = what
        self._step_back = (st.freq, st.mode)
        self.ctx.set_voice(False)                # what would be heard is a moment of each step
        if not fm and mode not in ("USB", "DATA-U"):
            rig.set_mode(Mode.USB)               # one sideband throughout, so every step lies the same way round
        rig.set_freq(self._stepper.dial)
        self._avg, self._rows = None, 0

    def _step_stop(self) -> None:
        """Stop stepping and put the radio back where it was."""
        if self._stepper is None:
            return
        self._stepper = None
        rig, back = self.ctx.rig, self._step_back
        self._step_back = None
        if back is not None and rig.connected and not rig.state.ptt:
            rig.set_freq(back[0])
            if back[1] is not None and rig.state.mode != back[1]:
                rig.set_mode(back[1])

    # ---- frozen: the picture and the last half minute held still -----------------------------------------
    def _where_chosen(self, _index: int = 0) -> None:
        """Choosing a way of looking starts it (also out of a frozen or stopped picture)."""
        self.run_btn.setChecked(True)
        self._view()

    def _run_clicked(self) -> None:
        """STOP holds the picture still; in LIVE the last half minute is held with it."""
        if not self.run_btn.isChecked():
            self._freeze()
        self._view()

    def _freeze(self) -> None:
        if self._frozen or self.where.currentData() != LIVE or not (self._live_on or self._sound_on):
            return
        st = self.ctx.rig.state
        if self._live_on:
            self.held = self.ring.freeze()
            self.wf.kept = self.held.span_at(self.held.end) if self.held.blocks else None
        else:
            keep = float(capture.SECONDS)
            self._held_sound = (self.ctx.audio.capture(time.time() - keep, keep), time.time(), st.freq,
                                st.mode.value if st.mode else "USB")
            self.wf.kept = None
        self._frozen = self.wf.frozen = True
        self.wf.heard = None
        self.wf.update()

    def _unfreeze(self) -> None:
        if self._frozen:
            self._frozen = self.wf.frozen = False
            self.held, self._held_sound, self.wf.heard, self.wf.kept = None, None, None, None
            self._replay_n += 1
            self.ctx.stop_sound()
            self.wf.update()

    def _tapped(self, hz: float, when: float) -> None:
        """A tap on the frozen picture: play that transmission again, from the moment tapped."""
        if not self._frozen:
            return
        if not when:
            self.info.setText("Tap a transmission in the waterfall itself (below the line): where you tap says "
                              "which frequency, and how far down says how long ago.")
            return
        self._replay_n += 1
        n = self._replay_n
        start = when - 0.4                       # a finger lands a little late
        if self._held_sound is not None:
            sound, end, dial, mode = self._held_sound
            first = max(0, len(sound) - int(max(0.0, end - start) * FS))
            piece = sound[first:first + int(capture.CLIP_S * FS)]
            peak = float(np.max(np.abs(piece))) if len(piece) else 0.0
            if peak > 0:                         # as loud as a clip should be, whatever the radio's volume was
                piece = piece * (0.5 / peak)
            self.clipReady.emit(piece.astype(np.float32), float(dial), mode, start, float(n))
            return
        held, mode = self.held, self.ctx.sdr.mode
        near = min(self.found, key=lambda s: abs(s.freq - hz), default=None)
        reach = (self.wf.f_hi - self.wf.f_lo) * 22 / max(1, self.wf.width())
        if near is not None and abs(near.freq - hz) <= max(reach, near.width / 2):
            hz = near.freq                       # the signal the finger meant
        hz = float(rigfall.tap_round(mode, hz))
        if held is None or not held.covers(hz, start, mode):
            kept = self.wf.kept
            where = f" ({kept[0] / 1e6:.3f} to {kept[1] / 1e6:.3f} MHz)" if kept else ""
            self.info.setText(f"{hz / 1e6:.4f} MHz was not being received then, so it cannot be played again: only "
                              f"what the receiver was delivering is kept{where}, the bright part of the picture.")
            return
        self.wf.marker = hz
        self.info.setText(f"Getting {hz / 1e6:.4f} MHz as {mode} from what was kept...")

        def work():
            audio = held.audio(hz, mode, start, capture.CLIP_S)
            self.clipReady.emit(audio, hz, mode, start, float(n))

        threading.Thread(target=work, name="replay", daemon=True).start()

    def _clip_ready(self, audio, hz: float, mode: str, start: float, n: float) -> None:
        if int(n) != self._replay_n or not self._frozen:
            return                               # another one was asked for meanwhile, or the picture runs again
        if len(audio) < FS // 4:
            self.info.setText("There is nothing kept from that moment on.")
            return
        secs = len(audio) / FS
        self.wf.heard = (hz, start, start + secs)
        self.wf.update()
        self.ctx.play_sound(audio, FS)
        clip = self.ctx.clips.save(audio, hz, mode, start)
        self.info.setText(f"Playing {secs:.0f} s of {hz / 1e6:.4f} MHz as {mode}, from "
                          f"{time.strftime('%H:%M:%S', time.gmtime(start))} UTC. Another mode button and another tap "
                          "plays it that way. It is kept as a clip (the ten newest): CLIPS in the list above, "
                          "EXPORT there to keep one for good.")
        if clip is not None and self.show_what.currentData() == CLIPS:
            self._fill()

    def _quiet(self, block) -> None:             # the receiver's thread
        pass

    # ---- aircraft: a HackRF on 1090 MHz, by itself -------------------------------------------------
    def _air_table(self, planes) -> None:
        """The table of aircraft, about once a second. Nearest first when this station's place is known."""
        if not self.isVisible():
            return
        obs = self.ctx.observer()
        self.planes = []
        for p in planes:
            km = adsb.distance_km(obs.lat, obs.lon, p.lat, p.lon) if obs and p.lat is not None else None
            self.planes.append((km, p))
        self.planes.sort(key=lambda kp: (kp[0] is None, kp[0] or 0.0, -kp[1].seen))
        if self.show_what.currentData() == AIR:
            self._fill()
        self._say()

    def _wide(self, iq, centre: float, rate: float) -> None:      # the receiver's thread
        self.ring.add(iq, centre, rate)          # kept, to be heard again when the picture is frozen
        db = sdr.spectrum(iq, 4096, 16)
        mid = len(db) // 2                       # the receiver's own spike in the very middle is not a signal
        db[mid - 4:mid + 5] = np.median(db[mid - 24:mid + 25])
        self.rowReady.emit(db, centre - rate / 2, rate / len(db))

    def _sweep_failed(self, text: str) -> None:
        self._refuse(text)

    def _say(self) -> None:
        want, rx = self.where.currentData(), self.ctx.sdr
        kind = self._radio_kind()
        if self._frozen:
            text = ("FROZEN, with the last half minute. Tap a transmission in the waterfall to hear it again; the "
                    "mode buttons choose how. START or LISTEN goes on.")
        elif not self.run_btn.isChecked():
            text = "Stopped. START looks again."
        elif self._stepper is not None:
            st, name = self._stepper, (self.ctx.rig.preset.name if self.ctx.rig.preset else "radio")
            text = (f"Stepping {name} from {st.dials[0] / 1e6:.3f} to {st.dials[-1] / 1e6:.3f} MHz: pass "
                    f"{st.passes + 1}, about {st.pass_s:.0f} s each. It cannot be listened to meanwhile. Tap a "
                    "signal to stop and go to it.")
        elif want.startswith(STEP):
            text = ""
        elif want == LIVE and kind == "sound":
            mode = self.ctx.rig.state.mode.value if self.ctx.rig.state.mode else ""
            text = (f"{self.ctx.rig.preset.name}: the 3 kHz it hears on {self.ctx.rig.state.freq / 1e6:.4f} MHz. "
                    "STEP THE RADIO (above) looks across more of the band." if mode in SIDEBAND else
                    "In FM and AM this radio's sound says nothing about the band: STEP THE RADIO (above) looks "
                    "across it channel by channel.")
        elif want == ADSB:
            where = "" if self.ctx.observer() else " Set your grid in SETUP > STATION to see how far away they are."
            text = (f"HackRF on 1090 MHz: {len(self.planes)} aircraft in range, {self.air.frames} position and "
                    f"identity messages so far.{where}" if self.air.running else "")
        elif want != LIVE:
            text = (f"Sweeping {self.sweep.lo:.0f} to {self.sweep.hi:.0f} MHz with the HackRF. LISTEN, or LIVE, "
                    "stops the sweep and goes to the signal chosen." if self.sweep.running else "")
        elif not self.ctx.sdr_rx():
            text = self.NEED_RADIO
        elif not rx.connected:
            text = "Waiting for the receiver..."
        else:
            text = (f"{rx.tuner} on {rx.freq / 1e6:.4f} MHz, {rx.mode}. Tap the waterfall to tune; "
                    "the list is what stands out of the noise.")
        self.state.setText(text)

    # ---- rows from the receiver or the sweep ---------------------------------------------------------
    def _row(self, db, f_lo: float, bin_hz: float) -> None:
        if not self.isVisible() or self._frozen:
            return
        db = np.asarray(db, dtype=np.float64)
        if self._avg is None or len(self._avg) != len(db) or self._span != (f_lo, bin_hz):
            self._avg, self._span, self._rows = db.copy(), (f_lo, bin_hz), 0
            self.wf.set_span(f_lo, f_lo + bin_hz * len(db))
        else:
            self._avg += 0.3 * (db - self._avg)
        self._rows += 1
        self.wf.add_row(db)
        now = time.monotonic()
        if self._rows >= 4 and now - self._last_detect > 0.7:
            self._last_detect = now
            self._detect()

    def _detect(self) -> None:
        f_lo, bin_hz = self._span
        self.found = scan.detect(self._avg, f_lo, bin_hz)
        self.wf.signals = self.found
        now = timesync.now()
        for s in self.found:                     # every signal found goes into the record of what was heard
            g = self._guess(s)
            if not g.what.startswith("HackRF's own clock"):
                self.ctx.activity.note(s.freq, s.width, s.snr, g.what, now)
        self.ctx.activity.save()
        if self.show_what.currentData() == FOUND:
            self._fill()
        self._refine()

    def _fill(self) -> None:
        """Fill the list with what the selector above it asks for."""
        view = self.show_what.currentData()
        rows: list = []
        texts: list[str] = []
        if view == FOUND:
            for s in self.found:
                rows.append(s)
                texts.append(f"{s.freq / 1e6:9.4f}  {s.snr:2.0f} dB  {self._guess(s).what[:22]}")
        elif view == MARKS:
            for b in self.ctx.bookmarks.items:
                rows.append(b)
                texts.append(f"{b.freq / 1e6:9.4f}  {b.mode:<3}  {b.name}")
        elif view == HEARD:
            now = timesync.now()
            for h in self.ctx.activity.recent(now)[:200]:
                ago = (now - h.last) / 60
                when = "now" if ago < 2 else f"{ago:.0f} m" if ago < 90 else f"{ago / 60:.0f} h"
                rows.append(h)
                texts.append(f"{h.freq / 1e6:9.4f}  {when:>5}  x{h.count}  {h.what[:16]}")
        elif view == TEXT:
            for when, kind, freq, text in reversed(self.ctx.messages.items):
                rows.append((when, kind, freq, text))
                texts.append(f"{time.strftime('%H:%M', time.gmtime(when))} {kind}  {text[:30]}")
        elif view == CLIPS:
            for clip in self.ctx.clips.items():
                rows.append(clip)
                texts.append(clip.label)
        elif view == AIR:
            for km, p in self.planes:
                rows.append((km, p))
                where = f"{km:4.0f} km" if km is not None else "   ?   "
                alt = "ground" if p.on_ground else f"{p.altitude / 1000:4.1f}k ft" if p.altitude is not None else "   ?   "
                texts.append(f"{(p.callsign or p.icao):<8} {alt}  {where}")
        else:
            if self._playing is not None:
                rows.append(None)
                texts.append("BACK TO THE RECEIVER")
            for r in sigstore.recordings():
                rows.append(r)
                texts.append(r.label)
        keep = self.selected.freq if self.selected and view == FOUND else None
        self._rows_of = rows
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems(texts)
        if keep is not None:                     # the one chosen stays chosen while it is still there
            bin_hz = self._span[1]
            near = [i for i, s in enumerate(self.found) if abs(s.freq - keep) <= max(s.width, 3 * bin_hz)]
            if near:
                self.list.setCurrentRow(near[0])
        if view == TAPES and self._playing is not None:      # the one being played stays chosen
            playing = [i for i, r in enumerate(rows) if r is not None and r.path == self._playing.path]
            if playing:
                self.list.setCurrentRow(playing[0])
        self.list.blockSignals(False)
        self.save_btn.setText("DELETE" if view in (MARKS, TAPES) else "CLEAR" if view == HEARD else
                              "EXPORT" if view == CLIPS else "SAVE")

    def _refine(self) -> None:
        if self._coarse and self.selected is not None and self.where.currentData() == LIVE:
            # it was picked out of a sweep, whose points are several kHz apart: now that the
            # live view shows it finely, go to where it really is (once)
            close = [s for s in self.found if abs(s.freq - self.selected.freq) <= self._coarse]
            if close:
                self._coarse = 0.0
                self._select(max(close, key=lambda s: s.snr))

    # ---- choosing a signal ------------------------------------------------------------------------------
    def _picked(self, hz: float) -> None:
        """A tap on the waterfall: the signal found nearest to it (within a finger's width), or
        the bare frequency."""
        if self._frozen:
            return                               # frozen: a tap plays that transmission again (_tapped)
        reach = (self.wf.f_hi - self.wf.f_lo) * 22 / max(1, self.wf.width())
        near = min(self.found, key=lambda s: abs(s.freq - hz), default=None)
        if near is not None and abs(near.freq - hz) <= max(reach, near.width / 2):
            self._select(near)
        else:
            self._select(scan.Signal(hz, 0.0, 0.0, 0.0))

    def _guess(self, s: scan.Signal) -> scan.Guess:
        """What a signal probably is. With a HackRF, something narrow sitting on a multiple of
        10 MHz is put down to the receiver's own clock."""
        return scan.identify(s.freq, s.width, hackrf=self.ctx.settings.get("sdr_kind") == "hackrf",
                             slack_hz=max(15_000.0, 1.5 * self._span[1]))

    def _row_chosen(self, row: int) -> None:
        if not 0 <= row < len(self._rows_of):
            return
        item, view = self._rows_of[row], self.show_what.currentData()
        if view == FOUND:
            self._select(item)
        elif view == MARKS:
            self._go(item.freq, item.mode, f"{item.freq / 1e6:.4f} MHz. Bookmark: {item.name}.")
        elif view == HEARD:
            first = time.strftime("%d %b %H:%M", time.gmtime(item.first))
            self._go(item.freq, "", f"{item.freq / 1e6:.4f} MHz. {item.what}. Found {item.count} time(s) since "
                                    f"{first} UTC, at best {item.best:.0f} dB over the noise.")
        elif view == TEXT:
            when, kind, freq, text = item
            self.info.setText(f"{time.strftime('%d %b %H:%M:%S', time.gmtime(when))} UTC, {kind} on "
                              f"{freq / 1e6:.4f} MHz: {text}")
        elif view == CLIPS:
            try:
                audio, rate = item.read()
            except (OSError, EOFError, ValueError):
                self.info.setText("That clip can no longer be read.")
                return
            self.ctx.play_sound(audio, rate)
            self.info.setText(f"Playing the clip {item.label}. EXPORT copies it to a folder of yours, where it is "
                              "not overwritten; only the ten newest stay in this list.")
        elif view == AIR:
            km, p = item
            obs = self.ctx.observer()
            far = ""
            if km is not None and obs is not None:
                far = f" {km:.0f} km away, bearing {geo_bearing(obs.lat, obs.lon, p.lat, p.lon):03.0f}°."
            climb = f" {'Climbing' if p.vertical_rate > 0 else 'Descending'} {abs(p.vertical_rate):,} ft a minute." \
                if p.vertical_rate else ""
            self.info.setText(f"{p.summary()}.{far}{climb} {p.messages} messages heard.")
        else:
            self._play(item)

    def _go(self, freq: int, mode: str, text: str) -> None:
        """Tune to a frequency that was kept (a bookmark, or something heard before)."""
        self.selected = scan.Signal(float(freq), 0.0, 0.0, 0.0)
        self._coarse = 0.0
        self.wf.marker = float(freq)
        self.wf.update()
        self.info.setText(text)
        if self.ctx.sdr_rx():
            self.ctx.rig.set_freq(int(freq))
            if mode:
                self._mode(mode)

    # ---- bookmarks, recordings, the scanner ------------------------------------------------------------
    def _save(self) -> None:
        """SAVE keeps the frequency chosen as a bookmark; in the other lists the button deletes."""
        view, row = self.show_what.currentData(), self.list.currentRow()
        item = self._rows_of[row] if 0 <= row < len(self._rows_of) else None
        if view == MARKS:
            if item is not None and confirm(self, f"Delete the bookmark '{item.name}'?", "DELETE"):
                self.ctx.bookmarks.remove(item.freq)
                self._fill()
            return
        if view == TAPES:
            if item is not None and confirm(self, f"Delete the recording {item.label}?", "DELETE"):
                if self._playing is not None and self._playing.path == item.path:
                    self._play(None)             # the receiver's thread lets go of the file in a moment
                if not sigstore.delete_recording(item):
                    QTimer.singleShot(800, lambda: (sigstore.delete_recording(item), self._fill()))
                self._fill()
            return
        if view == HEARD:
            if confirm(self, "Forget every signal heard before?", "CLEAR"):
                self.ctx.activity.clear()
                self._fill()
            return
        if view == CLIPS:
            if item is None:
                self.ctx.error("Choose a clip in the list first.")
                return
            try:
                dest = self.ctx.clips.export(item, self._export_dir)
            except OSError as e:
                self.ctx.error(f"The clip could not be copied: {e}")
                return
            self.ctx.info(f"Saved for good as {dest}")
            return
        freq = int(self.wf.marker) or (self.ctx.rig.state.freq if self.ctx.sdr_rx() else 0)
        if not freq:
            self.ctx.error("Choose a signal or tune somewhere first.")
            return
        old = self.ctx.bookmarks.at(freq)
        guess = scan.identify(freq).what
        v = FormDialog.ask(self.window(), f"BOOKMARK {freq / 1e6:.4f} MHz",
                           [("name", "NAME", old.name if old else guess[:24], False)], "SAVE")
        if v is not None:
            b = self.ctx.bookmarks.put(v["name"], freq, self.ctx.sdr.mode)
            self.ctx.info(f"Saved: {b.name}, {b.freq / 1e6:.4f} MHz {b.mode}. BOOKMARKS lists them; SCAN steps through them.")
            if self.show_what.currentData() == MARKS:
                self._fill()

    def _record(self) -> None:
        if not self.rec_btn.isChecked():
            self._stop_recording()
            return
        rx = self.ctx.sdr
        if not (self._live_on and rx.connected) or self._playing is not None:
            self.ctx.error("Recording needs the LIVE view of a receiver that is running.")
            self.rec_btn.setChecked(False)
            return
        rec = self.ctx.recorder
        rec.start(rx.centre, rx.freq, rx.mode, timesync.now())
        rx.tap = rec.samples
        rx.add_sink(rec.audio)
        self.ctx.info("Recording what the receiver hears (up to 15 minutes). REC again stops it.")

    def _stop_recording(self) -> None:
        rec, rx = self.ctx.recorder, self.ctx.sdr
        if rx.tap is not None:
            rx.tap = None
            rx.remove_sink(rec.audio)
        path = rec.stop()
        self.rec_btn.setChecked(False)
        self.rec_btn.setText("REC")
        if path is not None:
            self.ctx.info(f"Recorded {rec.seconds:.0f} s. RECORDINGS plays it back; the audio is also {path.with_suffix('.wav')}")
            if self.show_what.currentData() == TAPES:
                self._fill()

    def _play(self, rec) -> None:
        """Play a recording in place of the receiver (None = back to the receiver)."""
        rx = self.ctx.sdr
        if rec is None:
            if self._playing is None:
                return
            self._playing, rx.override = None, None
            rx.reconnect()
            self._say()
            if self.show_what.currentData() == TAPES:
                self._fill()
            return
        if not self.ctx.sdr_rx():
            self.ctx.error(self.NEED_RADIO)
            return
        self._stop_recording()
        self._stop_scan()
        self._playing = rec
        rx.override = lambda: sigstore.Playback(rec)
        self.ctx.rig.set_freq(rec.freq)
        self._mode(rec.mode)
        self.where.select_data(LIVE)
        self.run_btn.setChecked(True)
        rx.reconnect()
        self._view()
        self.info.setText(f"Playing the recording of {rec.label}, round and round. Tune, change mode and LISTEN as "
                          "if it were live. BACK TO THE RECEIVER is at the top of RECORDINGS.")
        self._fill()

    def _scan_toggled(self) -> None:
        if not self.step_btn.isChecked():
            self._stop_scan()
            return
        if not self.ctx.bookmarks.items:
            self.ctx.error("There are no bookmarks to step through yet: choose a signal and press SAVE.")
        elif not self.ctx.sdr_rx():
            self.ctx.error(self.NEED_RADIO)
        else:
            self._play(None)
            self.where.select_data(LIVE)
            self.run_btn.setChecked(True)
            self._view()
            self.show_what.select_data(MARKS)
            self._fill()
            self._scan_i, self._scan_until, self._scan_held = -1, 0.0, False
            return
        self.step_btn.setChecked(False)

    def _stop_scan(self) -> None:
        self._scan_i = -1
        self.step_btn.setChecked(False)

    def _tick(self) -> None:
        if isinstance(self._stepper, scan.MeterStepper) and self.isVisible():
            nxt = self._stepper.feed(self._meter_level(), time.monotonic(), self.ctx.rig.state.freq)
            if nxt is not None:
                self.ctx.rig.set_freq(nxt)
                self._row(*self._stepper.spectrum())
        rec = self.ctx.recorder
        if self.rec_btn.isChecked():
            if rec.running:
                self.rec_btn.setText(f"{rec.seconds:.0f} s")
            else:
                self._stop_recording()           # it reached its limit and stopped by itself
        if not self.step_btn.isChecked() or not self.isVisible():
            return
        marks, rx, now = self.ctx.bookmarks.items, self.ctx.sdr, time.monotonic()
        if not marks or not self.ctx.sdr_rx():
            self._stop_scan()
            return
        busy = rx.connected and rx.mode == sdr.NFM and rx.squelch_open
        if busy:                                 # somebody is there: stay, and for a little after they stop
            self._scan_held, self._scan_until = True, now + SCAN_HANG_S
            return
        if now < self._scan_until:
            return
        self._scan_i = (self._scan_i + 1) % len(marks)
        b = marks[self._scan_i]
        self._scan_held = False
        # narrow FM is judged by its squelch after a moment; other modes have none, so they get a listen
        self._scan_until = now + (SCAN_SETTLE_S if b.mode == sdr.NFM else SCAN_LISTEN_S)
        self.ctx.rig.set_freq(b.freq)
        self._mode(b.mode)
        self.wf.marker = float(b.freq)
        if self.show_what.currentData() == MARKS and self._scan_i < self.list.count():
            self.list.blockSignals(True)
            self.list.setCurrentRow(self._scan_i)
            self.list.blockSignals(False)
        self.info.setText(f"Scanning: {b.freq / 1e6:.4f} MHz {b.mode}, {b.name}. It stays where someone is "
                          "transmitting. SCAN again stops it.")

    def _decoded(self, kind: str, freq: int, text: str) -> None:
        if self.show_what.currentData() == TEXT and self.isVisible():
            self._fill()

    def _select(self, s: scan.Signal) -> None:
        self.selected = s
        # how far off a frequency read from a sweep may be (its points are that far apart)
        self._coarse = 1.5 * self._span[1] if self.where.currentData() != LIVE and s.width else 0.0
        g = self._guess(s)
        # voice channels sit on a 1.25 kHz raster (it holds the 2.5, 5, 6.25, 12.5 and 25 kHz plans);
        # the middle of a measured signal is good to a few hundred hertz, so go to the channel
        hz = int(round(s.freq / 1250.0) * 1250) if s.width > 5000 else int(round(s.freq / 10.0) * 10)
        self.wf.marker = float(hz)
        self.wf.update()
        seen = (f"{s.width / 1e3:.1f} kHz wide, {s.snr:.0f} dB over the noise. " if s.width else "")
        looks = f"Looks like {g.shape}. " if g.shape else ""
        self.info.setText(f"{hz / 1e6:.4f} MHz. {seen}{g.what}. {looks}{g.can}.")
        if self.ctx.sdr_rx():
            self.ctx.rig.set_freq(hz)
            if g.mode:
                self._mode(g.mode)
        elif self._stepper is not None:
            # an ordinary radio that was being stepped: stop there, and tune so that the signal is
            # in the middle of what the radio hears (in upper sideband the dial goes 1.5 kHz below)
            fm = isinstance(self._stepper, scan.MeterStepper)
            self._step_back = None               # it is not put back: this is where the operator wants it
            self._stepper = None
            self._coarse = 0.0
            self.where.select_data(LIVE)
            self.ctx.rig.set_freq(hz if fm else int(round((s.freq - 1500) / 10.0) * 10))
            self._view()
            self.info.setText(self.info.text() + (" The radio is on it." if fm else
                              " The radio is tuned 1.5 kHz below it in upper sideband, so it sits in the middle of "
                              "what is heard: LISTEN, and use the RIG page to tune finely or change sideband."))
            return
        self._show_mode(g.mode or self.ctx.sdr.mode)

    def _rig_state(self, st) -> None:
        if self._scene is not None:
            self._scene.dial, self._scene.mode = float(st.freq), st.mode.value if st.mode else "USB"
        if self._stepper is not None and st.ptt:
            self._step_stop()
            self.run_btn.setChecked(False)
            self._view()
            self.ctx.error("Stepping stopped: the radio is transmitting.")
        if self.isVisible():
            self._show_mode(self.ctx.sdr.mode)
            self._say()

    def _show_mode(self, mode: str) -> None:
        for m, b in self.mode_btns.items():
            b.setChecked(m == mode)

    def _mode(self, mode: str) -> None:
        self.ctx.set_sdr_mode(mode)
        self._show_mode(mode)

    def _listen(self) -> None:
        if not self.listen_btn.isChecked():
            # LISTEN off holds the picture still, with the last half minute: a transmission that
            # has just ended can be chosen in it and heard again
            self.ctx.set_voice(False)
            if self.where.currentData() == LIVE and self.run_btn.isChecked() and (self._live_on or self._sound_on):
                self._freeze()
                self.run_btn.setChecked(False)
                self._view()
            return
        if not self._radio_kind():
            self.ctx.error(self.NEED_RADIO)
            self.listen_btn.setChecked(False)
            return
        if self.where.currentData() != LIVE or not self.run_btn.isChecked():
            # the HackRF cannot sweep and listen at once, nor a radio be stepped and listened to
            self.where.select_data(LIVE)
            self.run_btn.setChecked(True)
            self._view()
        self.listen_btn.setChecked(self.ctx.set_voice(True))
