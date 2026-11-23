"""SCAN page: a wide waterfall for an SDR receiver, the signals found in it, and what each
one probably is. Two ways of looking: LIVE shows everything the receiver delivers around
the frequency it is on; a sweep runs a HackRF across a whole band. Nothing here needs the
internet, and nothing here can transmit."""

from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import scan, sdr
from .waterfall import _lut
from .widgets import TouchCombo, button, grid_of, label, touch_scroll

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

    def __init__(self, colors: dict, theme: str, parent=None):
        super().__init__(parent)
        self.colors = colors
        self._table = _lut(theme)
        self.f_lo, self.f_hi = 0.0, 1.0
        self.marker = 0.0                    # Hz of the signal selected
        self.signals: list = []              # scan.Signal, marked along the top
        self._data = np.zeros((ROWS, COLS), dtype=np.uint8)
        self._avg: np.ndarray | None = None
        self._floor = -100.0
        self.setMinimumHeight(140)

    def set_theme(self, colors: dict, theme: str) -> None:
        self.colors, self._table = colors, _lut(theme)
        self.update()

    def set_span(self, f_lo: float, f_hi: float) -> None:
        if (f_lo, f_hi) != (self.f_lo, self.f_hi):
            self.f_lo, self.f_hi = f_lo, f_hi
            self._data[:] = 0
            self._avg = None
            self.update()

    @staticmethod
    def _fit(db: np.ndarray) -> np.ndarray:
        n = len(db)
        if n >= COLS:                        # the strongest point of each stretch: nothing narrow is lost
            return np.maximum.reduceat(db, (np.arange(COLS) * n) // COLS)
        return np.interp(np.linspace(0, n - 1, COLS), np.arange(n), db)

    def add_row(self, db: np.ndarray) -> None:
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
        p.setPen(QPen(QColor(c["line"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(0, 0, w - 1, h - 1)

    def mousePressEvent(self, e):
        self.picked.emit(self.f_lo + e.position().x() / max(1, self.width()) * (self.f_hi - self.f_lo))


class ScanPage(QWidget):
    rowReady = Signal(object, float, float)      # dB per bin, lowest frequency Hz, Hz per bin (from other threads)
    sweepError = Signal(str)

    NEED_RADIO = ("To look around a frequency and to listen, connect an SDR receiver on the RIG page "
                  "(a preset of maker SDR). A HackRF can be swept across a band without that.")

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
        for name, lo, hi in RANGES:
            self.where.addItem("SWEEP: " + name, f"{lo}:{hi}")
        self.where.activated.connect(lambda _: self._view())
        self.run_btn = button("STOP", checkable=True)
        self.run_btn.setChecked(True)
        self.run_btn.setFixedWidth(110)
        self.run_btn.clicked.connect(self._view)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.where, 1)
        top.addWidget(self.run_btn)

        self.wf = WideFall(ctx.colors, ctx.settings.get("theme"))
        self.wf.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.wf.picked.connect(self._picked)
        self.state = label("", "note")
        self.state.setWordWrap(True)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(top)
        left.addWidget(self.wf, 1)
        left.addWidget(self.state)

        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row_chosen)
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
        right.addWidget(label("SIGNALS FOUND (STRONGEST FIRST)", "caption"))
        right.addWidget(self.list, 1)
        right.addWidget(self.info)
        right.addLayout(grid_of(self.mode_btns.values(), 5, spacing=4))
        right.addWidget(self.listen_btn)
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

    # ---- which view, and whether it runs ---------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._view()

    def hideEvent(self, e):
        self._live(False)
        self.sweep.stop()                        # the receiver is somebody else's again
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
        if want == LIVE or not run:
            self.sweep.stop()
        self._live(run and want == LIVE)
        if run and want != LIVE:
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
            rx.wide = self._wide
            rx.add_sink(self._quiet)
        elif not on and self._live_on:
            rx.wide = None
            rx.remove_sink(self._quiet)
        self._live_on = on

    def _quiet(self, block) -> None:             # the receiver's thread
        pass

    def _wide(self, iq, centre: float, rate: float) -> None:      # the receiver's thread
        db = sdr.spectrum(iq, 4096, 16)
        mid = len(db) // 2                       # the receiver's own spike in the very middle is not a signal
        db[mid - 4:mid + 5] = np.median(db[mid - 24:mid + 25])
        self.rowReady.emit(db, centre - rate / 2, rate / len(db))

    def _sweep_failed(self, text: str) -> None:
        self._refuse(text)

    def _say(self) -> None:
        want, rx = self.where.currentData(), self.ctx.sdr
        if not self.run_btn.isChecked():
            text = "Stopped. START looks again."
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
        if not self.isVisible():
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
        keep = self.selected.freq if self.selected else None
        self.list.blockSignals(True)
        self.list.clear()
        for s in self.found:
            g = self._guess(s)
            self.list.addItem(f"{s.freq / 1e6:9.4f}  {s.snr:2.0f} dB  {g.what[:22]}")
        if keep is not None:                     # the one chosen stays chosen while it is still there
            near = [i for i, s in enumerate(self.found) if abs(s.freq - keep) <= max(s.width, 3 * bin_hz)]
            if near:
                self.list.setCurrentRow(near[0])
        self.list.blockSignals(False)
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
        if 0 <= row < len(self.found):
            self._select(self.found[row])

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
        self._show_mode(g.mode or self.ctx.sdr.mode)

    def _rig_state(self, _st) -> None:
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
            self.ctx.set_voice(False)
            return
        if not self.ctx.sdr_rx():
            self.ctx.error(self.NEED_RADIO)
            self.listen_btn.setChecked(False)
            return
        if self.where.currentData() != LIVE:     # the HackRF cannot sweep and listen at once
            self.where.select_data(LIVE)
            self.run_btn.setChecked(True)
            self._view()
        self.listen_btn.setChecked(self.ctx.set_voice(True))
