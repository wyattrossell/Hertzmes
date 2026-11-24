"""REPEATERS page: an SDR receiver looks for the repeaters that can be heard from here, measures
each one's tone, and keeps the list. The list can be written into a Kenwood TM-V71A's
memories, or saved as a file for a handheld's programming software."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QVBoxLayout, QWidget

from .. import repeaters, scan, sdr, timesync
from ..rig import Mode
from .widgets import FormDialog, TouchCombo, button, confirm, label, touch_scroll

LOOK_S, SETTLE_S, MEASURE_S = 2.5, 0.7, 2.6        # how long each window is watched, and each carrier measured
MOST_PER_WINDOW = 4


class RepeatersPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.book = repeaters.Book()
        self.folder = Path.home() / "Documents" / "Hertzmes"
        self.finding = False
        self._windows: list[int] = []
        self._w = 0
        self._state = "idle"                     # look | settle | measure
        self._since = 0.0
        self._peak: np.ndarray | None = None     # the strongest seen in each bin while looking
        self._view = (0.0, 0.0)                  # centre and rate of that spectrum
        self._todo: list = []                    # carriers still to measure in this window
        self._meter = repeaters.ToneMeter()
        self._lock = threading.Lock()
        self._listening = False

        self.list = QListWidget()
        touch_scroll(self.list)
        self.status = label("", "status")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(54)
        self.status.setAlignment(Qt.AlignTop)
        self.bands = TouchCombo()
        for text, value in (("2 m AND 70 cm", "2 m,70 cm"), ("2 m ONLY", "2 m"), ("70 cm ONLY", "70 cm"),
                            ("ALL: 10 m TO 70 cm", ",".join(repeaters.BANDS))):
            self.bands.addItem(text, value)
        self.bands.select_data(ctx.settings.get("repeater_bands") or "2 m,70 cm")
        self.bands.activated.connect(lambda _: ctx.settings.set("repeater_bands", self.bands.currentData()))
        self.find_btn = button("FIND REPEATERS", "primary", on_click=self._toggle)
        self.tune_btn = button("TUNE TO IT", on_click=self._tune)
        self.name_btn = button("NAME", on_click=self._name)
        self.del_btn = button("DELETE", on_click=self._delete)
        self.write_btn = button("WRITE TO THE RADIO", on_click=self._write)
        self.export_btn = button("SAVE AS A FILE", on_click=self._export)
        self.clear_btn = button("FORGET ALL", "danger", on_click=self._clear)
        side = QVBoxLayout()
        side.setSpacing(6)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self.bands)
        side.addWidget(self.find_btn)
        side.addWidget(self.status, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.tune_btn)
        row.addWidget(self.name_btn)
        side.addLayout(row)
        side.addWidget(self.write_btn)
        side.addWidget(self.export_btn)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.del_btn)
        row.addWidget(self.clear_btn)
        side.addLayout(row)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(270)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(self.list, 1)
        lay.addWidget(sw)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._fill()
        self.status.setText("Connect an SDR receiver on the RIG page, then FIND REPEATERS: it watches the repeater "
                            "parts of the bands and measures the tone of each one that comes up. Leave it running: "
                            "a repeater is only found while it is transmitting.")

    # ---- the list ------------------------------------------------------------------------------------
    def _fill(self) -> None:
        keep = self.list.currentRow()
        self.list.clear()
        self.list.addItems([r.line() for r in self.book.items])
        if 0 <= keep < self.list.count():
            self.list.setCurrentRow(keep)

    def _chosen(self):
        row = self.list.currentRow()
        return self.book.items[row] if 0 <= row < len(self.book.items) else None

    # ---- finding -----------------------------------------------------------------------------------------
    def hideEvent(self, e):
        self._stop("")
        super().hideEvent(e)

    def _quiet(self, block) -> None:             # the receiver's thread: only there to keep it running
        pass

    def _wide(self, iq, centre, rate) -> None:   # the receiver's thread: everything it hears
        if self._state != "look":
            return
        db = sdr.spectrum(np.asarray(iq), 2048, 8)
        with self._lock:
            if self._peak is None or len(self._peak) != len(db) or self._view != (centre, rate):
                self._peak, self._view = db, (centre, rate)
            else:
                self._peak = np.maximum(self._peak, db)

    def _disc(self, d) -> None:                  # the receiver's thread: the FM discriminator
        if self._state == "measure":
            with self._lock:
                self._meter.feed(d)

    def _toggle(self) -> None:
        if self.finding:
            self._stop("Stopped.")
            return
        if not self.ctx.sdr_rx():
            self.ctx.error("Finding repeaters needs an SDR receiver: connect one on the RIG page (a preset of maker "
                           "SDR).")
            return
        bands = [b for b in (self.bands.currentData() or "").split(",") if b]
        rate = float(sdr.HACKRF_RATE if self.ctx.settings.get("sdr_kind") == "hackrf" else sdr.RATE)
        self._windows = repeaters.windows(bands, rate)
        self._w = -1
        self.finding = True
        self.find_btn.setText("STOP")
        self.ctx.rig.set_mode(Mode.FM)
        self.ctx.sdr.add_sink(self._quiet)
        self.ctx.sdr.wide = self._wide
        self.ctx.decoders.disc_listeners.append(self._disc)
        self._listening = True
        self.timer.start(200)
        self._next_window()

    def _stop(self, say: str) -> None:
        if not self.finding:
            return
        self.finding = False
        self.timer.stop()
        self._state = "idle"
        if self._listening:
            self._listening = False
            self.ctx.sdr.remove_sink(self._quiet)
            if self.ctx.sdr.wide == self._wide:
                self.ctx.sdr.wide = None
            if self._disc in self.ctx.decoders.disc_listeners:
                self.ctx.decoders.disc_listeners.remove(self._disc)
        self.find_btn.setText("FIND REPEATERS")
        if say:
            self.status.setText(say + f" {len(self.book.items)} on the list.")

    def _next_window(self) -> None:
        self._w = (self._w + 1) % len(self._windows)
        with self._lock:
            self._peak = None
        self.ctx.rig.set_freq(self._windows[self._w])
        self._state, self._since = "look", time.monotonic() + 0.6       # a moment for the receiver to get there
        self.status.setText(f"Watching round {self._windows[self._w] / 1e6:.3f} MHz "
                            f"(part {self._w + 1} of {len(self._windows)}). {len(self.book.items)} found so far.")

    def _measure_next(self) -> None:
        if not self._todo:
            self._next_window()
            return
        ch, _snr = self._todo[0]
        with self._lock:
            self._meter = repeaters.ToneMeter()
        self.ctx.rig.set_freq(ch)
        self._state, self._since = "settle", time.monotonic()
        self.status.setText(f"A carrier on {ch / 1e6:.4f} MHz: measuring its tone.")

    def _tick(self) -> None:
        if not self.finding:
            return
        if not self.ctx.sdr_rx():
            self._stop("The receiver went away.")
            return
        now = time.monotonic()
        if self._state == "look" and now - self._since >= LOOK_S:
            with self._lock:
                peak, (centre, rate) = self._peak, self._view
            hackrf = self.ctx.settings.get("sdr_kind") == "hackrf"
            found = repeaters.carriers(peak, centre, rate) if peak is not None else []
            self._todo = [(ch, snr) for ch, snr in found if not (hackrf and scan.own_clock(ch))][:MOST_PER_WINDOW]
            self._measure_next()
        elif self._state == "settle" and now - self._since >= SETTLE_S:
            with self._lock:
                self._meter = repeaters.ToneMeter()
            self._state, self._since = "measure", now
        elif self._state == "measure" and now - self._since >= MEASURE_S:
            ch, snr = self._todo.pop(0)
            with self._lock:
                tone = self._meter.result()
                off = self._meter.offset_hz
            if abs(off) < 7000:                      # where the carrier really is, now that it has been listened to
                ch = repeaters.snap(ch + off)
            still = self.ctx.sdr.demod.nfm.open      # is it still transmitting? (the squelch is open)
            self._state = "idle"
            if still or tone:
                r = self.book.note(ch, tone if still else None, snr, timesync.now())
                self._fill()
                self.ctx.info(f"Repeater on {r.out / 1e6:.4f} MHz" + (f", tone {r.tone:.1f} Hz" if r.tone else
                                                                    ", no tone heard on its output"))
            self._measure_next()

    # ---- what is done with the list -------------------------------------------------------------------------
    def _tune(self) -> None:
        r = self._chosen()
        if r is None or not self.ctx.rig.connected:
            self.ctx.error("Choose a repeater on the list, with a radio connected.")
            return
        self._stop("")
        rig = self.ctx.rig
        rig.set_freq(r.out)
        rig.set_mode(Mode.FM)
        shift = f"offset {r.offset / 1e6:+.1f} MHz" if r.offset else "simplex"
        self.ctx.info(f"Tuned to {r.out / 1e6:.4f} MHz. To talk through it the radio needs {shift}"
                      + (f" and tone {r.tone:.1f} Hz" if r.tone else "") + ": WRITE TO THE RADIO stores all that.")

    def _name(self) -> None:
        r = self._chosen()
        if r is None:
            return
        v = FormDialog.ask(self.window(), f"{r.out / 1e6:.4f} MHz", [
            ("name", "A NAME FOR IT (SIX LETTERS FIT A RADIO'S DISPLAY)", r.name, False),
            ("tone", "TONE, Hz (EMPTY = NONE; CHANGE IT IF YOU KNOW BETTER)", f"{r.tone:g}" if r.tone else "", False)],
            "SAVE")
        if v is None:
            return
        try:
            tone = float(v["tone"]) if v["tone"].strip() else 0.0
            if tone and min(abs(tone - t) for t in repeaters.TONES) > 0.06:
                raise ValueError
        except ValueError:
            self.ctx.error("That is not one of the standard tones (67.0 to 254.1 Hz).")
            return
        r.name, r.tone = v["name"].strip()[:12], tone
        self.book.save()
        self._fill()

    def _delete(self) -> None:
        r = self._chosen()
        if r is not None:
            self.book.remove(r.out)
            self._fill()

    def _clear(self) -> None:
        if self.book.items and confirm(self.window(), "Forget every repeater found so far?", "FORGET ALL"):
            self.book.clear()
            self._fill()

    def _export(self) -> None:
        if not self.book.items:
            self.ctx.error("Nothing found yet to save.")
            return
        try:
            path = self.folder / "repeaters.csv"
            n = self.book.export_chirp(path)
        except OSError as e:
            self.ctx.error(f"Could not save the file: {e}")
            return
        self.ctx.info(f"{n} repeaters saved to {path} in the layout the CHIRP programming software reads (Baofeng "
                      "and many others). For the MD-390, copy them into its own programming software.")

    def _write(self) -> None:
        rig = self.ctx.rig
        p = rig.preset if rig.connected else None
        if p is None or p.model.protocol != "tmv71":
            self.ctx.error("Writing memories works with the Kenwood TM-V71A: connect it on the RIG page. For other "
                           "radios use SAVE AS A FILE.")
            return
        mine = [r for r in self.book.items if r.band in ("2 m", "70 cm")]
        if not mine:
            self.ctx.error("No 2 m or 70 cm repeaters on the list.")
            return
        v = FormDialog.ask(self.window(), "WRITE TO THE TM-V71A", [
            ("first", "FIRST MEMORY CHANNEL TO USE (0 TO 999)", "100", False)], "WRITE",
            f"{len(mine)} repeaters will be stored in that channel and the ones after it, REPLACING whatever is in "
            "them now.")
        if v is None:
            return
        try:
            first = int(v["first"])
            if not 0 <= first <= 999 - len(mine) + 1:
                raise ValueError
        except ValueError:
            self.ctx.error("A channel number from 0 to 999, with room for them all after it.")
            return
        for i, r in enumerate(mine):
            rig.do("write_memory", first + i, r.out, r.offset, r.tone, r.name or f"{r.out / 1e3:.0f}"[-6:])
        self.ctx.info(f"{len(mine)} repeaters sent to memory channels {first} to {first + len(mine) - 1}. "
                      "Anything the radio refused is shown as an error.")
