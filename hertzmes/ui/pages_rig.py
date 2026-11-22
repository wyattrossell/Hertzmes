"""RIG page: frequency, band, mode, PTT and one-tap radio switching."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..geo import BANDS, band_for
from ..rig import Mode
from .widgets import FreqDisplay, SMeter, TouchCombo, button, grid_of, restyle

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
        self.connect_btn = button("CONNECT", "primary", on_click=self._toggle_connect)
        self.connect_btn.setMinimumWidth(150)
        top = QHBoxLayout()
        top.addWidget(self.preset, 1)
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

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addLayout(top)
        left.addWidget(self.freq, 1)
        left.addWidget(self.meter)
        left.addLayout(bands)
        left.addLayout(modes)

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
        right = QVBoxLayout()
        right.setSpacing(8)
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
        self._load_presets()
        self._connection(False, "")

    # ---- presets / connection -------------------------------------------
    def _load_presets(self):
        current = self.preset.currentText() or self.ctx.settings.get("last_preset")
        self.preset.clear()
        for p in self.ctx.presets.presets:
            self.preset.addItem(f"{p.name}   [{p.model.label}]", p.name)
        self.preset.select_data(current)

    def selected_preset(self):
        return self.ctx.presets.get(self.preset.currentData() or "")

    def connect_selected(self):
        p = self.selected_preset()
        if p:
            self.ctx.set("last_preset", p.name)
            self.ctx.rig.connect_preset(p)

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
        if not connected:
            self.meter.set_value(None, False)
            self._show_tx(False)

    # ---- radio state -------------------------------------------------------
    def _state(self, st):
        self.freq.set_freq(st.freq)
        self.meter.set_value(st.smeter, st.ptt)
        band = band_for(st.freq)
        for name, b in self.band_btns.items():
            b.setChecked(name == band)
        for m, b in self.mode_btns.items():
            b.setChecked(m == st.mode)
        self._show_tx(st.ptt)

    def _show_tx(self, tx):
        if tx != self._tx:
            self._tx = tx
            self.ptt.setProperty("tx", "true" if tx else "false")
            self.ptt.setText("ON AIR" if tx else "PTT")
            restyle(self.ptt)

    def _band(self, freq, mode):
        self.ctx.rig.set_freq(freq)
        self.ctx.rig.set_mode(Mode(mode))

    # ---- PTT -----------------------------------------------------------------
    def _ptt_pressed(self):
        if self.latch.isChecked():
            self.ctx.rig.set_ptt(not self._tx)
        else:
            self.ctx.rig.set_ptt(True)

    def _ptt_released(self):
        if not self.latch.isChecked():
            self.ctx.rig.set_ptt(False)

    def _latch_toggled(self, on):
        self.ctx.settings.set("ptt_latch", on)
        if not on and self._tx:
            self.ctx.rig.set_ptt(False)

    def hideEvent(self, e):
        # never leave a momentary PTT keyed when the operator leaves this page
        if self._tx and not self.latch.isChecked():
            self.ctx.rig.set_ptt(False)
        super().hideEvent(e)

    def _setting(self, key):
        if key == "theme":
            self.freq.set_colors(self.ctx.colors)
            self.meter.set_colors(self.ctx.colors)
