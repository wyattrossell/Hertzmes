"""RIG page: frequency, the waterfall (tap to tune), band, mode, PTT and one-tap radio switching."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .. import cluster, sdr, simband, timesync
from ..audio import SPAN_BINS, SPAN_HZ
from ..geo import BANDS, FM_CALLING, band_for
from ..rig import Mode
from . import rigfall
from .panel_tmv71 import TwoBandPanel
from .widgets import FreqDisplay, SMeter, TouchCombo, button, grid_of, restyle, show_text

MODE_BUTTONS = [Mode.LSB, Mode.USB, Mode.CW, Mode.AM, Mode.FM,
                Mode.DATA_U, Mode.DATA_L, Mode.DATA_FM, Mode.RTTY]


# what an SDR receiver hears in each of its modes, Hz either side of where it is tuned
SDR_PASS = {sdr.NFM: (-6000, 6000), sdr.AM: (-4000, 4000), sdr.WFM: (-90_000, 90_000), sdr.USB: (0, 2700),
            sdr.LSB: (-2700, 0)}
# ... and a radio heard through a sound card, in the modes whose sound is a piece of the band
SOUND_PASS = {"USB": (0, 2700), "DATA-U": (0, 2700), "LSB": (-2700, 0), "DATA-L": (-2700, 0), "CW": (-250, 250),
              "CW-R": (-250, 250)}
SOUND_NOTE = ("In FM and AM the picture shows the pitch of the sound, not the band, so a tap cannot tune. "
              "It tunes in SSB and CW, and with an SDR receiver in any mode.")


class RigPage(QWidget):
    wideRow = Signal(object, float, float)       # from the SDR receiver's thread: dB, lowest Hz, Hz per point

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        rig = ctx.rig

        # --- radio selection ---
        self.preset = TouchCombo()
        self.preset.activated.connect(self._preset_chosen)
        self.preset.currentIndexChanged.connect(lambda _: self._show_notes_btn())
        self.connect_btn = button("CONNECT", "primary", on_click=self._toggle_connect)
        self.connect_btn.setMinimumWidth(150)
        # the operator's own reminders for the radio chosen (SETUP > RADIOS > NOTES)
        self.notes_btn = button("NOTES", on_click=self._notes)
        self.notes_btn.setFixedWidth(90)
        # a radio that has connected can be made a favourite: listed first, here and in SETUP > RADIOS
        self.fav_btn = button("★", checkable=True)
        self.fav_btn.setFixedWidth(56)
        self.fav_btn.clicked.connect(self._favorite)
        top = QHBoxLayout()
        top.addWidget(self.preset, 1)
        top.addWidget(self.fav_btn)
        top.addWidget(self.notes_btn)
        top.addWidget(self.connect_btn)

        # --- frequency + meter ---
        self.freq = FreqDisplay(ctx.colors)
        self.freq.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.freq.setMaximumHeight(150)
        self.freq.freqRequested.connect(rig.set_freq)
        self.meter = SMeter(ctx.colors)

        # --- the waterfall: shares the room the frequency used to have to itself ---
        self.fall = rigfall.RigFall(ctx.colors, ctx.settings.get("theme"))
        self.fall.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.fall.picked.connect(self._fall_picked)
        self.fall.wheeled.connect(self._fall_wheel)
        self.fall.refused.connect(lambda: ctx.info(SOUND_NOTE))
        self.zoom_in = button("+", on_click=lambda: self._zoom(-1))      # narrower: a closer look
        self.zoom_out = button("-", on_click=lambda: self._zoom(1))      # wider: more of the band
        zoom = QVBoxLayout()
        zoom.setSpacing(4)
        for b in (self.zoom_in, self.zoom_out):
            b.setFixedWidth(48)
            zoom.addWidget(b)
        zoom.addStretch(1)
        fall_row = QHBoxLayout()
        fall_row.setSpacing(6)
        fall_row.addWidget(self.fall, 1)
        fall_row.addLayout(zoom)
        self._fall_src = ""                      # "sdr", "sound" or "" (nothing to draw)
        self._sdr_rate = float(sdr.RATE)         # how much of the band the SDR delivers at once
        self._sdr_lo = 0.0                       # ... and where that stretch begins (0 = not known yet)
        self._sdr_on = False
        self._scene = None                       # the simulated band, for the simulated radio
        self._fall_for = ""                      # the radio the sound was started for
        self.wideRow.connect(self._wide_row)
        ctx.audio.spectrum.connect(self._sound_row)
        # the band map: stations reported on the DX cluster (MORE > SPOTS), named on the waterfall.
        # The store is empty, and nothing is drawn, until something is switched on there.
        self._spots = cluster.hub(ctx).store     # making the hub connects to nothing
        self._spots.listeners.append(self._spots_changed)
        self.fall.clock = timesync.now
        self.fall.mark_life = self._spots.life_s
        self.fall.spotPicked.connect(self._fall_spot)

        # --- bands ---
        self.band_group = QButtonGroup(self)
        self.band_group.setExclusive(False)
        self.band_btns = {}
        for name, _lo, _hi, default, mode in BANDS:
            b = button(name, checkable=True)
            b.clicked.connect(lambda _=False, f=default, m=mode: self._band(f, m))
            self.band_btns[name] = b
        bands = grid_of(self.band_btns.values(), 7)

        # --- modes ---
        self.mode_btns = {}
        for m in MODE_BUTTONS:
            b = button(m.value, checkable=True)
            b.clicked.connect(lambda _=False, m=m: rig.set_mode(m))
            self.mode_btns[m] = b
        modes = grid_of(self.mode_btns.values(), len(MODE_BUTTONS))

        # the meter, bands and modes of an ordinary radio; a two-band FM radio (TM-V71A) shows
        # its own panel in their place while it is connected
        self.hf_box = QWidget()
        hf = QVBoxLayout(self.hf_box)
        hf.setContentsMargins(0, 0, 0, 0)
        hf.setSpacing(8)
        hf.addWidget(self.meter)
        hf.addLayout(bands)
        hf.addLayout(modes)
        self.two_band = TwoBandPanel(ctx)
        self.two_band.hide()

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addLayout(top)
        left.addWidget(self.freq, 2)
        left.addLayout(fall_row, 3)
        left.addWidget(self.hf_box)
        left.addWidget(self.two_band)

        # --- PTT column: under the right thumb when the tablet is held two-handed ---
        self.ptt = button("PTT", "ptt")
        self.ptt.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.ptt.setFixedWidth(112)
        self.ptt.pressed.connect(self._ptt_pressed)
        self.ptt.released.connect(self._ptt_released)
        self.latch = button("LATCH", checkable=True)
        self.latch.setFixedWidth(112)
        self.latch.setChecked(bool(ctx.settings.get("ptt_latch")))
        self.latch.toggled.connect(self._latch_toggled)
        # only there while the radio is in split: one tap puts transmit back on the frequency shown
        self.split_btn = button("SPLIT OFF", "danger", on_click=rig.split_off)
        self.split_btn.setFixedWidth(112)
        self.split_btn.hide()
        # speech through the computer: the radio is heard on the speaker, and the microphone
        # goes to the radio while PTT is held (for a radio on a sound-card interface)
        self.voice_btn = button("VOICE", checkable=True)
        self.voice_btn.setFixedWidth(112)
        self.voice_btn.clicked.connect(self._voice_clicked)
        ctx.voice.runningChanged.connect(self.voice_btn.setChecked)
        self.nr_btn = ctx.nr_button()
        self.nr_btn.setFixedWidth(112)
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.voice_btn)
        right.addWidget(self.nr_btn)
        right.addWidget(self.split_btn)
        right.addWidget(self.ptt, 1)
        right.addWidget(self.latch)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addLayout(right)

        rig.stateChanged.connect(self._state)
        rig.connectionChanged.connect(self._connection)
        rig.busyChanged.connect(self._busy)
        ctx.presetsChanged.connect(self._load_presets)
        ctx.settingsChanged.connect(self._setting)
        self._tx = False
        self._mic_on = self._mic_keyed = False
        self._load_presets()
        self._connection(False, "")

    # ---- presets / connection -------------------------------------------
    def _load_presets(self):
        rig = self.ctx.rig
        # the radio that is connected, else the one chosen here, else the one used last
        current = ((rig.preset.name if rig.connected and rig.preset is not None else "")
                   or self.preset.currentData() or self.ctx.settings.get("last_preset"))
        self.preset.blockSignals(True)
        self.preset.clear()
        for p in self.ctx.presets.ordered():     # favourites first, and marked
            self.preset.addItem(f"{'★ ' if p.favorite else ''}{p.name}   [{p.model.label}]", p.name)
        self.preset.select_data(current)
        self.preset.blockSignals(False)
        self._show_notes_btn()

    def _favorite(self) -> None:
        """Make the radio chosen a favourite, or no longer one. Only a radio that has connected."""
        p = self.selected_preset()
        if p is None:
            self.fav_btn.setChecked(False)
            return
        if not p.connected:
            self.fav_btn.setChecked(False)
            self.ctx.info(f"'{p.name}' has not connected yet: connect to it once, then it can be made a favorite.")
            return
        on = not p.favorite
        self.ctx.presets.set_favorite(p.name, on)
        self.ctx.presetsChanged.emit()
        self.ctx.info(f"'{p.name}' is a favorite: listed first here and in SETUP > RADIOS." if on
                      else f"'{p.name}' is no longer a favorite.")

    def selected_preset(self):
        return self.ctx.presets.get(self.preset.currentData() or "")

    def connect_selected(self):
        p = self.selected_preset()
        if p:
            self.ctx.set("last_preset", p.name)
            self.ctx.rig.connect_preset(p)

    def _show_notes_btn(self) -> None:
        p = self.selected_preset()
        self.notes_btn.setEnabled(bool(p and p.notes))
        self.fav_btn.setEnabled(p is not None)
        self.fav_btn.setChecked(bool(p and p.favorite))

    def _notes(self) -> None:
        p = self.selected_preset()
        if p and p.notes:
            show_text(self.window(), f"NOTES: {p.name}", p.notes,
                      "Your own reminders for this radio (SETUP > RADIOS). The computer cannot make these settings.")

    def _preset_chosen(self, _index):
        """Picking a different radio while connected switches straight to it."""
        if self.ctx.rig.connected:
            self.connect_selected()

    def _toggle_connect(self):
        if self.ctx.rig.connected:
            self.ctx.rig.disconnect_rig()
        else:
            self.connect_selected()

    def _busy(self, busy):
        self.connect_btn.setEnabled(not busy)
        if busy:
            self.connect_btn.setText("CONNECTING...")
        else:
            self._connection(self.ctx.rig.connected, "")

    def _connection(self, connected, _name):
        self.connect_btn.setText("DISCONNECT" if connected else "CONNECT")
        p = self.ctx.rig.preset if connected else None
        if p is not None and self.preset.currentData() != p.name and self.preset.findData(p.name) >= 0:
            # connected from somewhere else (SETUP > RADIOS): show which radio it is
            self.preset.blockSignals(True)
            self.preset.select_data(p.name)
            self.preset.blockSignals(False)
            self._show_notes_btn()
        self.freq.set_active(connected)
        for b in list(self.band_btns.values()) + list(self.mode_btns.values()) + [self.ptt]:
            b.setEnabled(connected)
        p = self.ctx.rig.preset if connected else None
        two = p is not None and p.model.protocol == "tmv71"
        self.hf_box.setVisible(not two)
        self.two_band.setVisible(two)
        if p is not None and p.model.protocol == "manual":
            # a radio tuned by hand does FM only, and perhaps only some bands
            bands = p.model.bands
            for name, b in self.band_btns.items():
                b.setEnabled(not bands or name in bands)
            for m, b in self.mode_btns.items():
                b.setEnabled(m in (Mode.FM, Mode.DATA_FM))
        if not connected:
            self.meter.set_value(None, False)
            self._show_tx(False)
            self.split_btn.hide()
        QTimer.singleShot(0, self._sync_fall)

    # ---- the waterfall ---------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._sync_fall)    # after the page being left has let go of the audio

    def _mode(self) -> str:
        st = self.ctx.rig.state
        return st.mode.value if st.mode else ""

    def _radio_step(self) -> int:
        """The channel step of a radio that only tunes onto channels (0 = it tunes freely)."""
        rig = self.ctx.rig
        if not (rig.connected and rig.steps):
            return 0
        try:
            return int(self.ctx.settings.get("sat_step") or 5000) if int(self.ctx.settings.get("sat_step") or 5000) \
                in rig.steps else int(min(rig.steps))
        except (TypeError, ValueError):
            return 0

    def _sync_fall(self) -> None:
        """Start whatever can draw the band for the radio connected, while this page is showing,
        and let go of it otherwise."""
        ctx, rig = self.ctx, self.ctx.rig
        p = rig.preset if rig.connected else None
        show = self.isVisible() and p is not None
        want = ""
        if show and ctx.sdr_rx():
            want = "sdr"
        elif show and (p.model.protocol == "sim" or p.rx_in):
            want = "sound"
        if (want == "sdr") != self._sdr_on:
            self._sdr_on = want == "sdr"
            if self._sdr_on:
                ctx.sdr.wide = self._wide
                ctx.sdr.add_sink(self._quiet)
            else:
                if ctx.sdr.wide == self._wide:
                    ctx.sdr.wide = None
                ctx.sdr.remove_sink(self._quiet)
        if want == "sound":
            sim = p.model.protocol == "sim"
            if "rig" not in ctx._audio_holders or not ctx.audio.running or self._fall_for != p.name:
                self._fall_for = p.name          # another radio: its own sound device
                ctx.hold_audio("rig")
                if sim:
                    self._scene = simband.TuningScene(float(rig.state.freq or 14_074_000))
                    ctx.audio.scene = self._scene
                ctx.audio.start(p.rx_in, p.audio_out, sim=sim)
        elif "rig" in ctx._audio_holders:
            ctx.release_audio("rig")
        if want != self._fall_src:
            self._fall_src = want
            self._sdr_lo = 0.0
            self.fall.clear()
        if not want:
            self.fall.live = False
            self.fall.note = ("" if not self.isVisible() else
                              "Connect a radio to see the band here." if p is None else
                              "This radio has no AUDIO FROM RADIO device (SETUP > RADIOS): there is nothing to draw.")
        else:
            self.fall.note = ""
        self._place_fall()

    def _quiet(self, block) -> None:             # the receiver's thread: only there to keep it running
        pass

    def _wide(self, iq, centre: float, rate: float) -> None:      # the receiver's thread
        db = sdr.spectrum(iq, 2048, 8)
        mid = len(db) // 2                       # the receiver's own spike in the very middle is not a signal
        db[mid - 2:mid + 3] = np.median(db[mid - 16:mid + 17])
        self.wideRow.emit(db, centre - rate / 2, rate / len(db))

    def _wide_row(self, db, f_lo: float, bin_hz: float) -> None:
        if self._fall_src == "sdr" and self.isVisible():
            rate = bin_hz * len(db)
            if abs(rate - self._sdr_rate) > 1 or abs(f_lo - self._sdr_lo) > 1:
                # now it is known how much this receiver delivers, and which stretch (a HackRF is
                # tuned to one side of where it listens, and moved only for a big change)
                self._sdr_rate, self._sdr_lo = rate, f_lo
                self._place_fall()
            self.fall.add_row(db, f_lo, bin_hz)

    def _sound_row(self, db, _peak) -> None:
        if self._fall_src != "sound" or not self.isVisible():
            return
        dial, bin_hz = float(self.ctx.rig.state.freq), SPAN_HZ / SPAN_BINS
        row = rigfall.sound_row(self._mode(), dial, db, bin_hz, self._pitch())
        if row is None:                          # FM, AM: the picture is the sound
            self.fall.add_row(db, 0.0, bin_hz)
        else:
            self.fall.add_row(*row)

    def _pitch(self) -> float:
        try:
            return float(self.ctx.settings.get("cw_pitch") or rigfall.CW_PITCH)
        except (TypeError, ValueError):
            return rigfall.CW_PITCH

    def _spans(self) -> tuple[list, str]:
        """(the widths the zoom buttons may choose, the setting the choice is kept in)."""
        if self._fall_src == "sdr":
            return [s for s in rigfall.SPANS if 12_000 <= s <= self._sdr_rate], "rig_fall_span_sdr"
        if self.fall.kind == rigfall.SOUND:
            return [s for s in rigfall.SPANS if s <= SPAN_HZ], "rig_fall_span"
        return [s for s in rigfall.SPANS if s <= 96_000], "rig_fall_span"

    def _span(self) -> float:
        spans, key = self._spans()
        try:
            want = float(self.ctx.settings.get(key))
        except (TypeError, ValueError):
            want = spans[-1]
        return float(min(spans, key=lambda s: abs(s - want)) if want <= spans[-1] else spans[-1])

    def _place_fall(self) -> None:
        """Put the view, the marker and the lighter band of what is heard where the radio is."""
        st, fall, mode = self.ctx.rig.state, self.fall, self._mode()
        dial = float(st.freq)
        if self._scene is not None:
            self._scene.dial, self._scene.mode = dial, mode
        if self._fall_src == "sdr":
            fall.set_kind(rigfall.BAND)
            fall.dial, fall.passband = dial, SDR_PASS.get(self.ctx.sdr.mode, (-6000, 6000))
            span, mid = self._span(), dial
            lo, hi = self._sdr_lo, self._sdr_lo + self._sdr_rate
            if lo and lo <= dial <= hi:          # keep the view inside what the receiver delivers
                mid = (lo + hi) / 2 if span >= hi - lo else min(max(dial, lo + span / 2), hi - span / 2)
            fall.set_view(mid, span)
        elif self._fall_src == "sound" and mode in SOUND_PASS:
            fall.set_kind(rigfall.BAND)
            fall.dial, fall.passband = dial, SOUND_PASS[mode]
            span = self._span()
            if mode in ("CW", "CW-R"):
                off = 0.0 if span < SPAN_HZ else (1500 - self._pitch()) * (1 if mode == "CW" else -1)
            else:
                off = 1500.0 if mode in ("USB", "DATA-U") else -1500.0
            fall.set_view(dial + off, span)
        else:
            fall.set_kind(rigfall.SOUND)
            fall.dial, fall.passband = 0.0, (0.0, 0.0)
            span = min(self._span(), float(SPAN_HZ))
            fall.set_view(SPAN_HZ / 2 if span >= SPAN_HZ else span / 2, span)
        spans, _ = self._spans()
        self.zoom_in.setEnabled(bool(self._fall_src) and fall.span > spans[0])
        self.zoom_out.setEnabled(bool(self._fall_src) and fall.span < spans[-1])
        fall.update()

    def _zoom(self, direction: int) -> None:
        """+ shows less of the band, closer; - shows more."""
        spans, key = self._spans()
        i = min(range(len(spans)), key=lambda k: abs(spans[k] - self.fall.span))
        self.ctx.settings.set(key, spans[max(0, min(len(spans) - 1, i + direction))])
        self._place_fall()

    def _fall_picked(self, hz: float) -> None:
        """A tap or a click on the waterfall: tune the radio to the frequency under it."""
        rig = self.ctx.rig
        if not rig.connected:
            return
        mode = self.ctx.sdr.mode if self._fall_src == "sdr" else self._mode()
        if rigfall.snaps(mode):                  # land on the signal tapped: a finger is many kHz wide in a wide view
            hz = self.fall.peak_near(hz, max(40.0, self.fall.span * 14 / max(1, self.fall.width())))
        self.freq.go(rigfall.tap_round(mode, hz, self._radio_step()))

    def _spots_changed(self, changed, removed) -> None:
        """The spots that are new, changed or gone: only those are handed to the waterfall."""
        self.fall.drop_marks(removed)
        self.fall.put_marks([rigfall.Mark(s.key, s.freq, s.call, {cluster.NEW_COUNTRY: 2, cluster.NEW_BAND: 1}.get(s.needed, 0),
                                          s.when) for s in changed])

    def _fall_spot(self, key) -> None:
        """A tap on a station's label: tune to where it was reported, in the mode it is likely using."""
        rig, spot = self.ctx.rig, self._spots.get(key)
        if spot is None or not rig.connected:
            return
        step = self._radio_step()
        self.freq.go(rigfall.tap_round(self._mode(), spot.freq, step) if step else spot.freq)
        mode = cluster.rig_mode(spot)
        if mode and rig.cat and mode != self._mode():
            rig.set_mode(Mode(mode))
        said = ", ".join(x for x in (spot.country, spot.ref, spot.comment) if x)
        self.ctx.info(f"{self.ctx.nicknames.named(spot.call)} on {spot.khz} kHz"
                      + (f" {spot.mode_text}" if spot.mode else "") + (f": {said[:70]}" if said else ""))

    def _fall_wheel(self, notches: int) -> None:
        """The mouse wheel over the waterfall: fine tuning."""
        if not self.ctx.rig.connected:
            return
        mode = self.ctx.sdr.mode if self._fall_src == "sdr" else self._mode()
        self.freq.step_by(notches * rigfall.fine_step(mode, self._radio_step()))

    # ---- radio state -------------------------------------------------------
    def _state(self, st):
        self.freq.set_freq(st.freq)
        if self.isVisible():
            self._place_fall()
        self.meter.set_value(st.smeter, st.ptt)
        if st.extra:
            self.two_band.show_state(st)
        band = band_for(st.freq)
        for name, b in self.band_btns.items():
            b.setChecked(name == band)
        for m, b in self.mode_btns.items():
            b.setChecked(m == st.mode)
        self.split_btn.setVisible(bool(st.split))
        if self._mic_on:                         # the microphone was opened by this page's PTT button
            if st.ptt:
                self._mic_keyed = True
            elif self._mic_keyed:
                self._mic(False)                 # unkeyed by something else (the TX watchdog): close it
        self._show_tx(st.ptt)

    def _show_tx(self, tx):
        if tx != self._tx:
            self._tx = tx
            self.ptt.setProperty("tx", "true" if tx else "false")
            self.ptt.setText("ON AIR" if tx else "PTT")
            restyle(self.ptt)

    def _band(self, freq, mode):
        rig = self.ctx.rig
        if not rig.cat:
            # an FM radio tuned by hand: note the band's FM calling frequency, not a data frequency
            freq, mode = FM_CALLING.get(band_for(freq), freq), "FM"
        rig.set_freq(freq)
        rig.set_mode(Mode(mode))

    # ---- PTT -----------------------------------------------------------------
    def _ptt_pressed(self):
        on = not self._tx if self.latch.isChecked() else True
        self.ctx.rig.set_ptt(on)
        self._mic(on)

    def _ptt_released(self):
        if not self.latch.isChecked():
            self.ctx.rig.set_ptt(False)
            self._mic(False)

    def _mic(self, on):
        """With VOICE on, the computer's microphone goes to the radio for this button's
        transmissions only: never for one keyed by a digital mode or the mail gateway."""
        self._mic_on, self._mic_keyed = on, False
        self.ctx.speech_ptt(on)
        self.ctx.voice.talk(on)

    def _voice_clicked(self):
        self.ctx.set_voice(self.voice_btn.isChecked())
        self.voice_btn.setChecked(self.ctx.voice.running)

    def _latch_toggled(self, on):
        self.ctx.settings.set("ptt_latch", on)
        if not on and self._tx and self._mic_on:
            self.ctx.rig.set_ptt(False)
            self._mic(False)

    def hideEvent(self, e):
        QTimer.singleShot(0, self._sync_fall)    # the receiver and the sound are the next page's now
        # never leave a momentary PTT keyed when the operator leaves this page (only this page's own PTT:
        # a digital mode, a WSPR beacon or the mail gateway keyed from elsewhere is not this page's to end)
        if self._tx and self._mic_on and not self.latch.isChecked():
            self.ctx.rig.set_ptt(False)
        self._mic(False)                         # the microphone never stays open behind another page
        super().hideEvent(e)

    def _setting(self, key):
        if key == "theme":
            self.freq.set_colors(self.ctx.colors)
            self.meter.set_colors(self.ctx.colors)
            self.fall.set_theme(self.ctx.colors, self.ctx.settings.get("theme"))
