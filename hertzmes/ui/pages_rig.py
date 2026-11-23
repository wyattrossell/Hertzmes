"""RIG page: frequency, band, mode, PTT and one-tap radio switching."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..geo import BANDS, FM_CALLING, band_for
from ..rig import Mode
from .panel_tmv71 import TwoBandPanel
from .widgets import FreqDisplay, SMeter, TouchCombo, button, grid_of, restyle, show_text

MODE_BUTTONS = [Mode.LSB, Mode.USB, Mode.CW, Mode.AM, Mode.FM,
                Mode.DATA_U, Mode.DATA_L, Mode.DATA_FM, Mode.RTTY]


class RigPage(QWidget):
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
        top = QHBoxLayout()
        top.addWidget(self.preset, 1)
        top.addWidget(self.notes_btn)
        top.addWidget(self.connect_btn)

        # --- frequency + meter ---
        self.freq = FreqDisplay(ctx.colors)
        self.freq.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.freq.freqRequested.connect(rig.set_freq)
        self.meter = SMeter(ctx.colors)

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
        left.addWidget(self.freq, 1)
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
        current = self.preset.currentText() or self.ctx.settings.get("last_preset")
        self.preset.clear()
        for p in self.ctx.presets.presets:
            self.preset.addItem(f"{p.name}   [{p.model.label}]", p.name)
        self.preset.select_data(current)
        self._show_notes_btn()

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

    # ---- radio state -------------------------------------------------------
    def _state(self, st):
        self.freq.set_freq(st.freq)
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
        if not on and self._tx:
            self.ctx.rig.set_ptt(False)
            self._mic(False)

    def hideEvent(self, e):
        # never leave a momentary PTT keyed when the operator leaves this page
        if self._tx and not self.latch.isChecked():
            self.ctx.rig.set_ptt(False)
        self._mic(False)                         # the microphone never stays open behind another page
        super().hideEvent(e)

    def _setting(self, key):
        if key == "theme":
            self.freq.set_colors(self.ctx.colors)
            self.meter.set_colors(self.ctx.colors)
