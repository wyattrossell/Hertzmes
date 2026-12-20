"""REPEATERS page. Two lists. MY LIST: an SDR receiver looks for the repeaters that can be heard
from here, measures each one's tone, and keeps them; it can be written into a Kenwood TM-V71A's
memories, or saved as a file for a handheld's programming software. DIRECTORY: repeater lists
the operator exported from RepeaterBook.com (or any CHIRP-style file) and imported here, to look
repeaters up with no internet: by callsign, town, frequency or band, the nearest first. Their
data is not fetched or bundled by this program: RepeaterBook's terms allow a registered user to
export lists for their own use, and that file is what is read."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLineEdit, QListWidget, QVBoxLayout, QWidget

from .. import foxhunt, repeaters, rptdir, scan, sdr, timesync
from ..rig import Mode
from .widgets import FormDialog, TouchCombo, button, confirm, label, touch_scroll

MINE, DIRECTORY = "mine", "directory"
HOW_TO = ("RepeaterBook.com lists the public repeaters everywhere. To have them here with no internet: sign in "
          "there (registering is free), search your area, use its EXPORT (CSV or CHIRP), then IMPORT A FILE here. "
          "RepeaterBook's terms: an export is for your own use and may not be passed on.")

LOOK_S, SETTLE_S, MEASURE_S = 2.5, 0.7, 2.6        # how long each window is watched, and each carrier measured
MOST_PER_WINDOW = 4


class RepeatersPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.book = repeaters.Book()
        self.directory = rptdir.Directory()      # lists the operator imported, for looking up offline
        self.shown: list = []                    # the directory entries in the list now
        self.open_url = lambda url: QDesktopServices.openUrl(QUrl(url))     # checks put a recorder here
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
        self._finder: repeaters.RadioFinder | None = None      # set while a radio (not an SDR) is being stepped
        self._asked, self._asked_at = 0, 0.0

        self.list = QListWidget()
        self.list.setObjectName("decodes")       # one-width letters, so the columns line up
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._row)
        # which list, and (for the directory) what to look for in it
        self.view = TouchCombo()
        self.view.addItem("MY LIST: FOUND BY LISTENING", MINE)
        self.view.addItem("DIRECTORY: IMPORTED LISTS", DIRECTORY)
        self.view.activated.connect(lambda _: self._view_changed())
        self.search = QLineEdit()
        self.search.setPlaceholderText("CALLSIGN, TOWN OR FREQUENCY")
        self.search.textChanged.connect(lambda _: self._fill())
        self.dir_band = TouchCombo()
        self.dir_band.addItem("ALL BANDS", "")
        for name, _lo, _hi in rptdir.BANDS:
            self.dir_band.addItem(name, name)
        self.dir_band.setFixedWidth(120)
        self.dir_band.activated.connect(lambda _: self._fill())
        find = QHBoxLayout()
        find.setSpacing(6)
        find.addWidget(self.view, 3)
        find.addWidget(self.search, 3)
        find.addWidget(self.dir_band)
        self.web_btn = button("REPEATERBOOK", on_click=self._website)
        self.import_btn = button("IMPORT A FILE", on_click=self._import)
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
        row.addWidget(self.web_btn)
        row.addWidget(self.import_btn)
        side.addLayout(row)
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
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(find)
        left.addWidget(self.list, 1)
        lay.addLayout(left, 1)
        lay.addWidget(sw)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._view_changed()
        self.status.setText("Connect an SDR receiver or a Kenwood TM-V71A on the RIG page, then FIND REPEATERS: it "
                            "watches the repeater parts of the bands and measures the tone of each one that comes "
                            "up. Leave it running: a repeater is only found while it is transmitting.")

    # ---- the list ------------------------------------------------------------------------------------
    def in_directory(self) -> bool:
        return self.view.currentData() == DIRECTORY

    def _home(self):
        """Where this station is, for "the nearest first": the GPS receiver, else the grid square."""
        fix = getattr(self.ctx.time, "gps_fix", None)
        if fix is not None:
            return fix
        obs = self.ctx.observer()
        return (obs.lat, obs.lon) if obs else None

    def _view_changed(self) -> None:
        d = self.in_directory()
        self.search.setVisible(d)
        self.dir_band.setVisible(d)
        # the same buttons, acting on the list that is showing
        self.name_btn.setText("KEEP IN MY LIST" if d else "NAME")
        self.del_btn.setEnabled(not d)
        self.clear_btn.setText("EMPTY IT" if d else "FORGET ALL")
        self._fill()
        if d:
            n = len(self.directory.items)
            files = ", ".join(f"{name} ({count})" for name, count in self.directory.sources().items())
            self.status.setText(f"{n} repeaters from {files}. Type part of a callsign, a town or a frequency; the "
                                f"nearest are first. {rptdir.CREDIT}." if n else HOW_TO)

    def _fill(self) -> None:
        keep = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        if self.in_directory():
            home = self._home()
            self.shown = self.directory.search(home=home, band=self.dir_band.currentData() or "",
                                               text=self.search.text().strip(), limit=300)
            self.list.addItems([e.line(home) for e in self.shown])
        else:
            self.shown = []
            self.list.addItems([r.line() for r in self.book.items])
        self.list.blockSignals(False)
        if 0 <= keep < self.list.count():
            self.list.setCurrentRow(keep)

    def _chosen(self):
        """The repeater chosen, as an entry of MY LIST (one from the directory is turned into that)."""
        row = self.list.currentRow()
        if self.in_directory():
            return rptdir.to_found(self.shown[row]) if 0 <= row < len(self.shown) else None
        return self.book.items[row] if 0 <= row < len(self.book.items) else None

    def _row(self, row: int) -> None:
        """A directory entry chosen: everything the file says about it."""
        if not self.in_directory() or not 0 <= row < len(self.shown):
            return
        e, home = self.shown[row], self._home()
        shift = f"{e.offset / 1e6:+.3f} MHz".replace("+0.000 MHz", "simplex") if e.offset else "simplex"
        parts = [f"{e.call or 'Repeater'} on {e.out / 1e6:.4f} MHz, shift {shift}"]
        tone = (f"tone {e.tone:.1f} Hz" if e.tone else "") + (f", tone squelch {e.tsq:.1f}" if e.tsq else "") \
            + (f" DCS {e.dcs}" if e.dcs else "")
        parts.append(tone.strip(", ") or "no tone listed")
        where = ", ".join(x for x in (e.place, e.county, e.state) if x)
        if where:
            parts.append(where)
        if home is not None and e.lat is not None:
            metres, bearing = foxhunt.distance_bearing(home[0], home[1], e.lat, e.lon)
            parts.append(f"{rptdir.far_text(metres)} away toward {bearing:03.0f} degrees (the place given is "
                         "approximate)")
        parts.append(" ".join(x for x in (e.mode, e.use) if x))
        if e.notes:
            parts.append(e.notes[:120])
        self.status.setText(". ".join(p for p in parts if p) + f". From {e.source}.")

    # ---- RepeaterBook: the website, and a list exported from it ---------------------------------------------
    def _website(self) -> None:
        self.open_url(rptdir.website_url())
        self.ctx.info("RepeaterBook is opening in your browser. " + HOW_TO)

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self.window(), "A repeater list you exported", str(Path.home()),
                                              "Repeater lists (*.csv *.gpx *.txt *.tsv);;All files (*)")
        if path:
            self.import_file(path)

    def import_file(self, path: str) -> bool:
        try:
            entries = rptdir.read(path)
        except ValueError as e:
            self.ctx.error(f"Not imported: {e}")
            return False
        added, updated = self.directory.add(entries, Path(path).name)
        left = (f" {entries.skipped} rows had no usable frequency and were left out." if entries.skipped else "") \
            + (" The file was longer than can be taken: the rest was left out." if entries.truncated else "")
        self.view.select_data(DIRECTORY)
        self._view_changed()
        self.ctx.info(f"{added} repeaters added and {updated} brought up to date from {Path(path).name} "
                      f"({entries.layout} layout).{left} They are kept on this computer for looking up offline. "
                      f"{rptdir.CREDIT}: for your own use, not to be passed on.")
        return True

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
        bands = [b for b in (self.bands.currentData() or "").split(",") if b]
        if not self.ctx.sdr_rx():
            self._start_radio(bands)
            return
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
        if self._finder is not None:
            self._finder = None
            if self._sound in self.ctx.audio.monitors:
                self.ctx.audio.monitors.remove(self._sound)
            self.ctx.release_audio("repeaters")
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

    # ---- finding with a radio that has no spectrum: stepped channel by channel -------------------------------
    def _radio_busy(self):
        """Is the radio's squelch open on the side it listens on? None: it does not say."""
        extra = self.ctx.rig.state.extra or {}
        try:
            return extra["bands"][extra["rx"]]["busy"]
        except (KeyError, IndexError, TypeError):
            return None

    def _sound(self, block) -> None:             # the sound engine's thread
        f = self._finder
        if f is not None:
            f.sound(block)

    def _start_radio(self, bands) -> None:
        rig = self.ctx.rig
        if not rig.connected or self._radio_busy() is None:
            self.ctx.error("Finding repeaters needs an SDR receiver, or a radio that reports its squelch (the Kenwood "
                           "TM-V71A): connect one on the RIG page.")
            return
        extra = rig.state.extra or {}
        if extra.get("data_rx") not in (None, extra.get("rx")):
            self.ctx.error("The radio's sound comes from its other band (menu 517, the DATA band): the tones could "
                           "not be measured. Make the DATA band the one this program tunes, then try again.")
            return
        # each side of this radio stays on the band it is on: that band is the one searched
        here = next((b for b, lo, hi in (("2 m", 136e6, 174e6), ("70 cm", 400e6, 524e6))
                     if lo <= rig.state.freq <= hi), "")
        chans = repeaters.channels([b for b in bands if b == here])
        if not chans:
            self.ctx.error(f"The radio is on {here or 'another band'}, which is not among the bands chosen here. Put "
                           "the side it listens on onto the band to search (F, BAND SEL on the radio), or choose "
                           "that band above.")
            return
        self._finder = repeaters.RadioFinder(chans)
        self._band_here = here
        self._asked = 0
        self.finding = True
        self.find_btn.setText("STOP")
        p = rig.preset
        self.ctx.hold_audio("repeaters")
        if not self.ctx.audio.running:
            self.ctx.audio.scene = None
            self.ctx.audio.start(p.rx_in, p.audio_out, sim=p.model.protocol == "sim")
        self.ctx.audio.monitors.append(self._sound)
        self.timer.start(100)

    def _tick_radio(self) -> None:
        f, rig = self._finder, self.ctx.rig
        if not rig.connected:
            self._stop("The radio went away.")
            return
        now = time.monotonic()
        if f.want != self._asked or (int(rig.state.freq) != f.want and now - self._asked_at > 3.0):
            self._asked, self._asked_at = f.want, now
            rig.set_freq(f.want)
        found = f.tick(now, int(rig.state.freq), self._radio_busy())
        if f.open_squelch:
            self._stop("The radio's squelch is open, so every channel looks busy. Turn its squelch up until the "
                       "hiss just stops, then FIND REPEATERS again.")
            return
        if found:
            ch, tone, sure = found
            r = self.book.note(ch, tone or None, 0.0, timesync.now())
            if sure and r.out != ch and not r.name:      # seen across its whole width this time: this is its channel
                r.out, r.offset = int(ch), repeaters.standard_offset(ch) or 0
                self.book.save()
            self._fill()
            self.ctx.info(f"Repeater on {r.out / 1e6:.4f} MHz" + (f", tone {r.tone:.1f} Hz" if r.tone else
                                                                ", no tone heard on its output"))
        if f.state == "measure":
            self.status.setText(f"Somebody on {f.want / 1e6:.4f} MHz: listening for its tone.")
        elif f.state == "edge":
            self.status.setText(f"Somebody round {f.want / 1e6:.4f} MHz: finding the middle of it.")
        else:
            self.status.setText(f"Stepping the radio through {self._band_here}: {f.want / 1e6:.4f} MHz (pass "
                                f"{f.passes + 1}). {len(self.book.items)} found so far."
                                + (f" The squelch has opened on plain noise {f.noise} times: turn the radio's "
                                   "squelch up a little." if f.noise >= 3 else ""))

    def _tick(self) -> None:
        if not self.finding:
            return
        if self._finder is not None:
            self._tick_radio()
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
        if self.in_directory():                  # KEEP IN MY LIST: from there it can go to a radio or a file
            kept = self.book.keep(r)
            self.ctx.info(f"{kept.name or 'It'} on {kept.out / 1e6:.4f} MHz is in MY LIST now, with its shift"
                          + (f" and tone {kept.tone:.1f} Hz" if kept.tone else "") + ". WRITE TO THE RADIO and "
                          "SAVE AS A FILE work from MY LIST.")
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
        if self.in_directory():
            if self.directory.items and confirm(self.window(), "Remove every imported list from this computer? "
                                                "(The files you imported are not touched.)", "EMPTY IT"):
                self.directory.clear()
                self._view_changed()
            return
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
