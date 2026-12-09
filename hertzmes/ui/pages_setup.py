"""SETUP page: station details, radio presets with auto-detect, rotator."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget)

from .. import audio, bandplan, calib, openrotator, sdr, winsound
from ..geo import grid_to_latlon
from ..rig import cm108, detect, models
from ..rig.presets import PTT_METHODS, Preset, from_detection
from ..rotor import ROTOR_TYPES
from . import radio_ui, sound_ui
from .theme import THEMES, label_of
from .time_ui import TimeTab
from .widgets import FormDialog, TouchCombo, button, confirm, field, label, restyle, touch_scroll

BAUDS = [4800, 9600, 19200, 38400, 57600, 115200]
PTT_LABELS = {"cat": "CAT command", "rts": "RTS line", "dtr": "DTR line",
              "cm108": "Digirig Lite pin", "none": "None (VOX)"}
MANUAL_HINT = ("No CAT: CAT PORT is the sound interface's serial port, whose RTS line keys the radio "
               "(a Digirig does). Choose its two sound devices too. You tune the radio by hand.")
LITE_HINT = ("No CAT. The sound interface keys the radio by itself (a Digirig Lite: no serial port): "
             "choose its two sound devices, nothing else. You tune the radio by hand.")
ROTOR_LABELS = {"none": "None", "sim": "Simulator", "gs232": "Yaesu GS-232 / compatible",
                "rotctld": "Hamlib rotctld", "openrotator": "Open Rotator"}


def fill_ports(combo: TouchCombo, current: str = "", blank: str | None = None) -> list:
    """Load serial ports into combo; returns the PortInfo list."""
    try:
        ports = detect.list_ports()
    except Exception:
        ports = []
    combo.clear()
    if blank is not None:
        combo.addItem(blank, "")
    for p in ports:
        combo.addItem(f"{p.device}  {p.description}"[:44], p.device)
    if current and combo.findData(current) < 0:
        combo.addItem(f"{current}  (not present)", current)
    combo.select_data(current)
    return ports


FAVORITES = "*favorites"                   # the maker list's first entry, when there are favourite radios


def uses_port(model) -> bool:
    """The radio is reached through a serial port chosen in the form (a rigctld somebody else
    started is not; one started here for the radio is)."""
    return model.protocol not in ("sim", "sdr") and (model.protocol != "hamlib" or model.managed)


class StationTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        s = ctx.settings
        self.call = QLineEdit(s.get("callsign"))
        self.call.setMaxLength(12)
        self.grid = QLineEdit(s.get("grid"))
        self.grid.setMaxLength(8)
        self.grid.setPlaceholderText("e.g. FN31pr")
        self.theme = TouchCombo()
        for name in THEMES:
            self.theme.addItem(label_of(name), name)
        self.theme.select_data(s.get("theme"))
        self.margin = TouchCombo()
        for px in (0, 8, 16, 24, 32, 48):
            self.margin.addItem(f"{px} px", px)
        self.margin.select_data(s.get("edge_margin"))
        self.timeout = TouchCombo()
        for sec in (30, 60, 120, 180, 300, 600):
            self.timeout.addItem(f"{sec} s", sec)
        self.timeout.select_data(s.get("tx_timeout_s"))
        self.full = button("FULL SCREEN", checkable=True)
        self.full.setChecked(bool(s.get("fullscreen")))
        # the operator's United States license class: it decides what the LOG page's band plan shows
        self.license = TouchCombo()
        self.license.addItem("NOT SET (SHOW EVERYTHING)", "")
        for key in bandplan.CLASSES:
            self.license.addItem(bandplan.CLASS_NAMES[key].upper(), key)
        self.license.select_data(s.get("license_class") or "")

        g = QGridLayout(self)
        g.setContentsMargins(12, 12, 12, 12)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        g.addLayout(field("CALLSIGN", self.call), 0, 0)
        g.addLayout(field("GRID LOCATOR", self.grid), 0, 1)
        g.addLayout(field("TX WATCHDOG (auto-unkey)", self.timeout), 0, 2)
        g.addLayout(field("DISPLAY THEME", self.theme), 1, 0)
        g.addLayout(field("TOUCH DEAD-BORDER", self.margin), 1, 1)
        g.addLayout(field("WINDOW", self.full), 1, 2)
        g.addLayout(field("LICENSE CLASS (US): FOR THE BAND PLAN ON THE LOG PAGE", self.license), 2, 0, 1, 2)
        self.sounds_btn = button("ALERT SOUNDS", on_click=lambda: sound_ui.AlertSoundsDialog(self.window(), ctx).exec())
        g.addLayout(field("YOUR OWN SOUNDS FOR ALERTS", self.sounds_btn), 2, 2)
        # the computer's own speaker and microphone: what Windows should use for its own sounds, and what
        # VOICE plays the radio on and listens to you with. Never a radio's sound interface.
        self.own = {winsound.OUT: TouchCombo(), winsound.IN: TouchCombo()}
        self.guard = button("KEEP OFF THE RADIO", checkable=True)
        self.guard.setChecked(bool(s.get("sound_guard")))
        g.addLayout(field("THIS COMPUTER'S SPEAKER", self.own[winsound.OUT]), 3, 0)
        g.addLayout(field("THIS COMPUTER'S MICROPHONE", self.own[winsound.IN]), 3, 1)
        g.addLayout(field("WINDOWS SOUND", self.guard), 3, 2)
        self.backup_btn = button("BACKUP / RESTORE", on_click=self._backup)
        self.knob_btn = button("KNOB AND FOOT SWITCH", on_click=self._knob)
        g.addLayout(field("MOVE TO ANOTHER COMPUTER, OR KEEP A COPY", self.backup_btn), 4, 0)
        g.addLayout(field("USB TUNING DIAL AND PEDAL", self.knob_btn), 4, 1)
        self.note = label("", "note")
        self.note.setWordWrap(True)
        g.addWidget(self.note, 5, 0, 1, 3)
        g.setRowStretch(6, 1)

        self.call.editingFinished.connect(
            lambda: ctx.set("callsign", self.call.text().strip().upper()))
        self.grid.editingFinished.connect(self._grid)
        self.theme.activated.connect(lambda _: ctx.set("theme", self.theme.currentData()))
        self.margin.activated.connect(lambda _: ctx.set("edge_margin", self.margin.currentData()))
        self.timeout.activated.connect(lambda _: ctx.set("tx_timeout_s", self.timeout.currentData()))
        self.full.toggled.connect(lambda on: ctx.set("fullscreen", on))
        self.license.activated.connect(lambda _: ctx.set("license_class", self.license.currentData()))
        for flow, combo in self.own.items():
            combo.activated.connect(lambda _, flow=flow: self._own_chosen(flow))
        self.guard.toggled.connect(self._guard_toggled)
        ctx.settingsChanged.connect(lambda key: key in ("own_speaker", "own_microphone") and self._fill_own())
        self._fill_own()
        self._grid()

    # ---- the computer's own sound devices ------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._fill_own()                         # what is plugged in may have changed

    def _fill_own(self):
        try:
            found, radio = self.ctx.sound.state()
        except OSError:
            found, radio = [], set()
        for flow, combo in self.own.items():
            cur = self.ctx.settings.get(winsound.Guard.SETTING[flow]) or ""
            combo.clear()
            combo.addItem("(not chosen)", "")
            for e in winsound.candidates(flow, found, radio):
                combo.addItem(e.name[:40], e.name)
            if cur and combo.findData(cur) < 0:
                combo.addItem(f"{cur[:28]} (not present)", cur)
            combo.select_data(cur)

    def _own_chosen(self, flow):
        name = self.own[flow].currentData()
        if name:
            self.ctx.choose_own_sound(flow, name)       # remembered, and made Windows' default now
        else:
            self.ctx.set(winsound.Guard.SETTING[flow], "")
        self._fill_own()

    def _guard_toggled(self, on):
        self.ctx.set("sound_guard", on)
        if on:
            self.ctx.info("Hertzmes keeps Windows' default speaker and microphone on this computer's own devices: "
                          "when Windows changes one to a radio's sound interface, it is put back.")
            if self.ctx._sound_on:
                self.ctx.sound_guard()
        else:
            self.ctx.info("Hertzmes leaves Windows' default sound devices alone and only warns when one is a "
                          "radio's sound interface.")

    def _backup(self) -> None:
        from . import backup_ui

        backup_ui.BackupDialog(self.window(), self.ctx).exec()

    def _knob(self) -> None:
        from . import knob

        knob.KnobDialog(self.window(), self.ctx).exec()

    def _grid(self):
        g = self.grid.text().strip()
        if not g:
            self.note.setText("Set your grid locator to enable satellite pass prediction.")
            self.ctx.set("grid", "")
            return
        try:
            lat, lon = grid_to_latlon(g)
        except ValueError as e:
            self.note.setText(f"Grid not saved: {e}")
            return
        g = g[:2].upper() + g[2:4] + g[4:6].lower() + g[6:]
        self.grid.setText(g)
        self.ctx.set("grid", g)
        self.note.setText(f"Station position {abs(lat):.3f}°{'N' if lat >= 0 else 'S'} "
                          f"{abs(lon):.3f}°{'E' if lon >= 0 else 'W'}")


class RadiosTab(QWidget):
    scanDone = Signal(object)
    scanProgress = Signal(str)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._editing: str | None = None     # name of the stored preset shown in the form
        self._ports: list = []
        self._serial_hint = self._iface_hint = ""

        self._adv: dict = {}                 # the ADVANCED settings of the radio in the form
        self.list = QListWidget()
        self.list.setFixedWidth(160)
        touch_scroll(self.list)
        self.list.currentItemChanged.connect(lambda item, _old=None: self._select(
            item.data(Qt.UserRole) if item is not None else ""))
        left = QVBoxLayout()
        left.addWidget(self.list, 1)
        # a radio that has connected can be made a favourite: listed first here and on the RIG page
        self.fav_btn = button("\u2605 FAVORITE", checkable=True)
        self.fav_btn.clicked.connect(self._favorite)
        # every radio the program knows, searched by typing
        self.find_btn = button("FIND RADIO", on_click=self._find)
        left.addWidget(self.find_btn)
        left.addWidget(self.fav_btn)
        row = QHBoxLayout()
        row.addWidget(button("NEW", on_click=self._new))
        row.addWidget(button("DELETE", "danger", on_click=self._delete))
        left.addLayout(row)

        self.name = QLineEdit()
        self.name.setMaxLength(24)
        self.maker = TouchCombo()
        self._fill_makers()
        self.model = TouchCombo()
        self.port = TouchCombo()
        self.baud = TouchCombo()
        for b in BAUDS:
            self.baud.addItem(str(b), b)
        self.civ = QLineEdit()
        self.civ.setMaxLength(2)
        self.ptt = TouchCombo()
        for m in PTT_METHODS:
            self.ptt.addItem(PTT_LABELS[m], m)
        self.ptt.activated.connect(lambda _: self._ptt_changed())
        self.ptt_port = TouchCombo()
        self.host = QLineEdit()
        self.audio_in = TouchCombo()
        self.audio_out = TouchCombo()
        self.maker.activated.connect(lambda _: self._maker_changed())
        self.model.activated.connect(lambda _: self._model_changed(apply_defaults=True))

        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(6)
        g.addLayout(field("PRESET NAME", self.name), 0, 0)
        g.addLayout(field("MAKER", self.maker), 0, 1)
        g.addLayout(field("MODEL", self.model), 0, 2)
        g.addLayout(field("CAT PORT", self.port), 1, 0, 1, 2)
        g.addLayout(field("BAUD", self.baud), 1, 2)
        g.addLayout(field("PTT METHOD", self.ptt), 2, 0)
        g.addLayout(field("PTT PORT (RTS/DTR)", self.ptt_port), 2, 1)
        self.civ_box = field("CI-V ADDRESS (hex)", self.civ)
        g.addLayout(self.civ_box, 2, 2)
        g.addLayout(field("RIGCTLD HOST:PORT", self.host), 3, 2)
        g.addLayout(field("AUDIO FROM RADIO (RX)", self.audio_in), 3, 0)
        g.addLayout(field("AUDIO TO RADIO (TX)", self.audio_out), 3, 1)
        # what has to be set on the radio by hand before digital modes work (menus the computer cannot reach)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Notes for this radio: settings to make on the radio itself before digital "
                                      "modes, e.g. \"Menu 31 DATA SPEED 1200; squelch fully open; power 10 W\". "
                                      "Shown on the RIG page, and once when the DIGI page is first opened.")
        self.notes.setFixedHeight(44)
        g.addLayout(field("NOTES FOR THIS RADIO", self.notes), 4, 0, 1, 3)
        for col in range(3):
            g.setColumnStretch(col, 1)

        self.status = label("", "note")
        self.status.setWordWrap(True)        # a long hint must not push the window wider than a 7-inch screen
        self.scan_btn = button("AUTO-DETECT", "primary", on_click=self._scan)
        # what an old or home-made radio may need that the form has no room for
        self.adv_btn = button("ADVANCED", on_click=self._advanced)
        btns = QHBoxLayout()
        btns.setSpacing(6)
        btns.addWidget(self.scan_btn)
        btns.addWidget(self.adv_btn)
        btns.addWidget(button("REFRESH", on_click=self._refresh_ports))
        btns.addWidget(button("SAVE", on_click=self._save))
        btns.addWidget(button("SAVE + CONNECT", "primary", on_click=lambda: self._save(True)))

        right = QVBoxLayout()
        right.addLayout(g)
        right.addStretch(1)
        right.addWidget(self.status)
        right.addLayout(btns)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(12)
        lay.addLayout(left)
        lay.addLayout(right, 1)

        self.scanDone.connect(self._scan_done)
        self.scanProgress.connect(self.status.setText)
        ctx.presetsChanged.connect(self._reload)
        self._reload()

    # ---- list ----------------------------------------------------------------
    def _reload(self):
        keep = self._editing
        self.list.blockSignals(True)
        self.list.clear()
        accent = QColor(self.ctx.colors.get("accent", "#ffb000"))
        for p in self.ctx.presets.ordered():     # favourites first, and marked
            item = QListWidgetItem((radio_ui.STAR if p.favorite else "") + p.name)
            item.setData(Qt.UserRole, p.name)
            if p.favorite:
                item.setForeground(accent)
            self.list.addItem(item)
        self.list.blockSignals(False)
        names = [p.name for p in self.ctx.presets.ordered()]
        if keep in names:
            self.list.setCurrentRow(names.index(keep))
        elif names and keep is None and self.list.currentRow() < 0 and not self.name.text():
            self.list.setCurrentRow(0)
        # the favourites head the maker list too
        maker, mid = self.maker.currentData(), self.model.currentData() if hasattr(self, "model") else None
        self._fill_makers(maker)
        if hasattr(self, "model") and mid:
            self._maker_changed(select=mid)
        self._show_favorite()

    def _select(self, name):
        p = self.ctx.presets.get(name)
        if p:
            self._editing = p.name
            self._show(p)

    # ---- favourites ----------------------------------------------------------
    def _favorite_models(self) -> list:
        """The models of the radios made favourites, in their order, once each."""
        return list(dict.fromkeys(p.model_id for p in self.ctx.presets.favorites()))

    def _fill_makers(self, select: str | None = None) -> None:
        self.maker.blockSignals(True)
        self.maker.clear()
        if self.ctx.presets.favorites():
            self.maker.addItem("\u2605 FAVORITES", FAVORITES)
        for name in models.makers():
            self.maker.addItem(name, name)
        if select is not None and self.maker.findData(select) >= 0:
            self.maker.select_data(select)
        elif select == FAVORITES:                # the last favourite went: show the first maker instead
            self.maker.setCurrentIndex(0)
        self.maker.blockSignals(False)

    def _show_favorite(self) -> None:
        p = self.ctx.presets.get(self._editing or "")
        self.fav_btn.setChecked(bool(p and p.favorite))
        self.fav_btn.setEnabled(p is not None)

    def _favorite(self) -> None:
        p = self.ctx.presets.get(self._editing or "")
        if p is None:
            self.fav_btn.setChecked(False)
            self.status.setText("SAVE the radio first; it can be made a favorite once it has connected.")
            return
        if not p.connected:
            self.fav_btn.setChecked(False)
            self.status.setText(f"'{p.name}' has not connected yet. Connect to it once (SAVE + CONNECT) and it "
                                "can be made a favorite: favorites are listed first, here and on the RIG page.")
            return
        on = not p.favorite
        self.ctx.presets.set_favorite(p.name, on)
        self.ctx.presetsChanged.emit()
        self.status.setText(f"'{p.name}' is a favorite: first in this list, in the maker list and on the RIG page."
                            if on else f"'{p.name}' is no longer a favorite.")

    # ---- the library and the unusual ---------------------------------------------
    def _find(self) -> None:
        dlg = radio_ui.RadioPicker(self.window(), self.ctx, self._favorite_models(), self.model.currentData() or "")
        if dlg.exec() != QDialog.Accepted or not dlg.chosen:
            return
        m = models.get(dlg.chosen)
        self.maker.select_data(m.maker)
        self._maker_changed(select=m.id)
        self._model_changed(apply_defaults=True)
        if not self.name.text().strip():
            self.name.setText(m.name.split("  (")[0].split(" (")[0].upper()[:24])

    def _advanced(self) -> None:
        mid = self.model.currentData()
        if not mid:
            return
        dlg = radio_ui.AdvancedDialog(self.window(), self.ctx, self._adv, models.get(mid))
        if dlg.exec() == QDialog.Accepted:
            self._adv = dlg.result_values()
            self._show_advanced()
            words = radio_ui.advanced_words(self._adv)
            self.status.setText(("ADVANCED: " + words + ". SAVE keeps it.") if words else
                                "ADVANCED: everything at the usual. SAVE keeps it.")

    def _show_advanced(self) -> None:
        changed = bool(radio_ui.advanced_words(self._adv))
        self.adv_btn.setText("ADVANCED \u2022" if changed else "ADVANCED")

    def _show(self, p: Preset):
        m = p.model
        self.name.setText(p.name)
        self.maker.select_data(m.maker)
        self._maker_changed(select=m.id)
        self._serial_hint, self._iface_hint = p.port_serial, p.port_iface
        self._ports = fill_ports(self.port, p.port, blank="(select port)")
        fill_ports(self.ptt_port, p.ptt_port, blank="(same as CAT port)")
        self.baud.select_data(p.baud or m.baud or 9600)
        self.civ.setText(f"{(p.civ or m.civ):02X}" if m.protocol == "icom" else "")
        self.ptt.select_data(p.ptt)
        self.host.setText(p.host)
        self.notes.setPlainText(p.notes)
        self._adv = radio_ui.advanced_of(p)
        self._show_advanced()
        self._fill_audio(p.audio_in, p.audio_out)
        self._model_changed()
        self._show_favorite()

    def _fill_audio(self, cur_in: str, cur_out: str):
        ins, outs = audio.list_devices()
        for combo, names, cur in ((self.audio_in, ins, cur_in), (self.audio_out, outs, cur_out)):
            combo.clear()
            combo.addItem("(system default)", "")
            if combo is self.audio_in:
                combo.addItem("SDR receiver (SETUP > SDR)", sdr.IN)
            for n in names:
                combo.addItem(n[:40], n)
            if cur and combo.findData(cur) < 0:
                combo.addItem(f"{cur[:28]} (not present)", cur)
            combo.select_data(cur)

    def _new(self):
        self._editing = None
        self.list.clearSelection()
        self.list.setCurrentRow(-1)
        if self.maker.currentData() == FAVORITES:
            self.maker.select_data("Icom")
        self._show(Preset("", "icom-ic7300"))
        self._model_changed(apply_defaults=True)
        self.status.setText("New preset: pick the model and port, or tap AUTO-DETECT.")
        self.name.setFocus()

    def _delete(self):
        if not self._editing:
            return
        if confirm(self, f"Delete preset '{self._editing}'?", "DELETE"):
            name, self._editing = self._editing, None
            self.name.clear()
            self.ctx.presets.delete(name)
            self.ctx.presetsChanged.emit()

    # ---- form ----------------------------------------------------------------
    def _maker_changed(self, select: str | None = None):
        maker = self.maker.currentData()
        favs = self._favorite_models()
        self.model.clear()
        if maker == FAVORITES:                   # the radios made favourites, whoever made them
            for mid in favs:
                self.model.addItem(radio_ui.STAR + models.get(mid).label, mid)
        else:
            mine = models.of_maker(maker)
            for m in [m for m in mine if m.id in favs] + [m for m in mine if m.id not in favs]:
                self.model.addItem((radio_ui.STAR if m.id in favs else "") + m.name, m.id)
        if select:
            self.model.select_data(select)
        else:
            self._model_changed(apply_defaults=True)

    def _model_changed(self, apply_defaults: bool = False):
        mid = self.model.currentData()
        if not mid:
            return
        m = models.get(mid)
        serial = uses_port(m)
        if apply_defaults:
            if m.baud:
                self.baud.select_data(m.baud)
            self.civ.setText(f"{m.civ:02X}" if m.protocol == "icom" else "")
            if m.note:
                self.status.setText(m.note)      # what is particular about this radio
            self.ptt.select_data("none" if m.protocol == "sdr" else "cat" if m.cat_ptt else "rts")
            if m.protocol == "manual":
                lite = self._lite()
                if lite is not None:
                    # an interface with no serial port is connected: it can only be keyed by its own pin
                    self.ptt.select_data("cm108")
                self.status.setText(MANUAL_HINT if lite is None else LITE_HINT)
            if m.protocol not in ("sim", "sdr"):
                self._use_sounds(self._one_interface())      # one sound interface connected: it is this radio's
            elif m.protocol == "sdr":
                self.audio_in.select_data(sdr.IN)
                self.status.setText("A receiver by itself: nothing to fill in here. The device is chosen in "
                                    "SETUP > SDR. It cannot transmit.")
        self._ptt_changed()
        self.baud.setEnabled(serial and m.protocol != "manual")
        self.ptt.setEnabled(m.protocol != "sdr")
        for w in (self.audio_in, self.audio_out):
            w.setEnabled(m.protocol not in ("sim", "sdr"))
        # a radio reached through Hamlib may want its CI-V address passed on, or sit on the network
        self.civ.setEnabled(m.protocol == "icom" or m.managed)
        self.host.setEnabled(m.protocol == "hamlib")

    def _ptt_changed(self):
        """A keying pin on the sound interface needs no serial port: the port boxes are for
        CAT and for RTS / DTR keying."""
        mid = self.model.currentData()
        if not mid:
            return
        m = models.get(mid)
        serial = uses_port(m)
        pin = self.ptt.currentData() == "cm108"
        self.port.setEnabled(serial and not (pin and m.protocol == "manual"))
        self.ptt_port.setEnabled(serial and not pin)

    @staticmethod
    def _lite():
        """A connected sound interface that keys by its own pin and has no serial port, or None."""
        try:
            found = cm108.standalone()
        except Exception:
            return None
        return found[0] if len(found) == 1 else None

    @staticmethod
    def _one_interface():
        """The radio sound interface that is connected, when there is exactly one."""
        try:
            found = cm108.devices()
        except Exception:
            return None
        return found[0] if len(found) == 1 else None

    def _use_sounds(self, dev) -> str:
        """Put that interface's two sound devices in the boxes still on "system default".
        Returns its name when something was filled in."""
        if dev is None:
            return ""
        ins, outs = audio.list_devices()
        filled = False
        for combo, names in ((self.audio_in, ins), (self.audio_out, outs)):
            name = dev.sound(names)
            if name and not combo.currentData():
                combo.select_data(name)
                filled = True
        return dev.label if filled else ""

    def _refresh_ports(self):
        self._ports = fill_ports(self.port, self.port.currentData() or "", blank="(select port)")
        fill_ports(self.ptt_port, self.ptt_port.currentData() or "", blank="(same as CAT port)")
        self._fill_audio(self.audio_in.currentData() or "", self.audio_out.currentData() or "")
        self.status.setText(f"{len(self._ports)} serial port(s) present.")

    def _form_preset(self) -> Preset | None:
        name = self.name.text().strip()
        mid = self.model.currentData()
        if not name:
            self.ctx.error("Give the preset a name.")
            return None
        m = models.get(mid)
        civ = 0
        if m.protocol == "icom" or (m.managed and self.civ.text().strip()):
            try:
                civ = int(self.civ.text().strip() or f"{m.civ:02X}", 16)
            except ValueError:
                self.ctx.error("CI-V address must be two hex digits, e.g. 94.")
                return None
        port = self.port.currentData() or ""
        if m.protocol == "manual":
            # the port only keys the radio: it is needed for RTS / DTR keying unless that has
            # a port of its own, and CAT keying is not on offer
            if self.ptt.currentData() == "cat":
                self.ctx.error("This radio has no CAT: choose RTS, DTR or NONE (VOX) as the PTT method.")
                return None
            if (self.ptt.currentData() in ("rts", "dtr") and not port
                    and not self.ptt_port.currentData()):
                self.ctx.error("Select the serial port of the sound interface that keys the radio.")
                return None
        elif m.protocol == "sdr":
            return Preset(name, mid, ptt="none", audio_in=sdr.IN, notes=self.notes.toPlainText().strip())
        elif m.protocol not in ("hamlib", "sim") and not port:
            self.ctx.error("Select the CAT serial port.")
            return None
        elif m.id == "hamlib-custom" and not self._adv.get("hamlib_id"):
            self.ctx.error("Type the radio's Hamlib rig number under ADVANCED.")
            return None
        adv = dict(self._adv)
        if adv.get(self.ptt.currentData()) == "high" and not self.ptt_port.currentData():
            self.ctx.error(f"ADVANCED holds {self.ptt.currentData().upper()} on, and that is the line chosen to key "
                           "the transmitter: it would transmit as soon as it connected. Change one of the two.")
            return None
        stored = self.ctx.presets.get(self._editing or "")
        keep = {"favorite": stored.favorite, "connected": stored.connected} if stored else {}
        if self.ptt.currentData() == "cm108" and not (self.audio_in.currentData() or self.audio_out.currentData()):
            self.ctx.error("Choose the sound interface's two sound devices: they tell the program which "
                           "interface keys this radio.")
            return None
        info = next((p for p in self._ports if p.device == port), None)
        return Preset(name, mid, port=port, baud=self.baud.currentData() or 0, civ=civ,
                      ptt=self.ptt.currentData(), ptt_port=self.ptt_port.currentData() or "",
                      port_serial=info.serial_number if info else self._serial_hint,
                      port_iface=info.interface if info else self._iface_hint,
                      host=self.host.text().strip() or "127.0.0.1:4532",
                      audio_in=self.audio_in.currentData() or "",
                      audio_out=self.audio_out.currentData() or "",
                      notes=self.notes.toPlainText().strip(), **adv, **keep)

    def _save(self, connect: bool = False):
        p = self._form_preset()
        if not p:
            return
        other = self.ctx.presets.get(p.name)
        if other and p.name != self._editing:
            if not confirm(self, f"A preset called '{p.name}' exists. Replace it?", "REPLACE"):
                return
            if self._editing:
                self.ctx.presets.delete(self._editing)
            self._editing = p.name
        self.ctx.presets.put(p, replace=self._editing)
        self._editing = p.name
        self.ctx.presetsChanged.emit()
        self.status.setText(f"Saved '{p.name}'.")
        if connect:
            self.ctx.set("last_preset", p.name)
            self.ctx.presetsChanged.emit()
            self.ctx.rig.connect_preset(p)

    # ---- auto-detect ---------------------------------------------------------
    def _scan(self):
        if self.ctx.rig.connected:
            self.ctx.rig.disconnect_rig()      # free the port so it can be probed
        self.scan_btn.setEnabled(False)
        self.status.setText("Scanning serial ports...")

        def work():
            try:
                found = detect.scan(progress=self.scanProgress.emit)
            except Exception as e:
                found = e
            self.scanDone.emit(found)

        threading.Thread(target=work, daemon=True).start()

    def _scan_done(self, found):
        self.scan_btn.setEnabled(True)
        if isinstance(found, Exception):
            self.status.setText(f"Scan failed: {found}")
            return
        if not found:
            lite = self._lite()
            if lite is not None:
                # nothing with CAT, but an interface that keys by its own pin: offer the handheld
                self._editing = None
                self.list.setCurrentRow(-1)
                name, taken, n = "HANDHELD", self.ctx.presets.names(), 2
                while name in taken:
                    name, n = f"HANDHELD {n}", n + 1
                ins, outs = audio.list_devices()
                self._show(Preset(name, "handheld-k1", ptt="cm108", audio_in=lite.sound(ins),
                                  audio_out=lite.sound(outs)))
                self.status.setText(f"No radio answered CAT. A sound interface that keys by itself is connected "
                                    f"({lite.label}): a handheld is offered. Check its two sound devices, "
                                    "then SAVE.")
                return
            self.status.setText("No radio answered. Check power, cable and that CAT is "
                                "enabled in the radio menu, or set the preset manually.")
            return
        det = found[0] if len(found) == 1 else self._choose(found)
        if not det:
            self.status.setText(f"{len(found)} radios found.")
            return
        self._editing = None
        self.list.setCurrentRow(-1)
        name = det.label.split(" (")[0].upper()[:24]
        taken = self.ctx.presets.names()
        base, n = name, 2
        while name in taken:
            name = f"{base[:21]} {n}"
            n += 1
        self._show(from_detection(det, name))
        where = det.port if not det.baud else f"{det.port} at {det.baud} baud"
        sound = self._use_sounds(self._one_interface())
        self.status.setText(f"Found {det.label} on {where}."
                            + (f" Its sound devices are filled in ({sound})." if sound else
                               " Choose its two sound devices.")
                            + " Check the details, then SAVE.")

    def _choose(self, found):
        dlg = QDialog(self, Qt.Dialog | Qt.FramelessWindowHint)
        dlg.setWindowModality(Qt.WindowModal)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(label(f"{len(found)} RADIOS FOUND", "title"))
        lst = QListWidget()
        touch_scroll(lst)
        for d in found:
            lst.addItem(f"{d.label}   -   {d.port}")
        lst.setCurrentRow(0)
        lay.addWidget(lst)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=dlg.reject))
        row.addWidget(button("USE SELECTED", "primary", on_click=dlg.accept))
        lay.addLayout(row)
        dlg.setMinimumSize(460, 320)
        if dlg.exec() != QDialog.Accepted or lst.currentRow() < 0:
            return None
        return found[lst.currentRow()]


class RotorTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        cfg = ctx.settings.get("rotor")
        self.kind = TouchCombo()
        for k in ROTOR_TYPES:
            self.kind.addItem(ROTOR_LABELS[k], k)
        self.kind.select_data(cfg.get("type", "none"))
        self.port = TouchCombo()
        fill_ports(self.port, cfg.get("port", ""))
        self.baud = TouchCombo()
        for b in (1200, 4800, 9600, 19200, 38400, 115200):
            self.baud.addItem(str(b), b)
        self.baud.select_data(cfg.get("baud", 9600))
        self.host = QLineEdit(cfg.get("host", "127.0.0.1:4533"))
        self.btn = button("CONNECT", "primary", on_click=self._toggle)
        self.status = label("Not connected.", "note")
        self.status.setWordWrap(True)
        # Open Rotator: one controller, four ways to reach it. Each way keeps its own port or
        # address, apart from the settings of the other rotator types.
        self.link = TouchCombo()
        for k in openrotator.LINKS:
            self.link.addItem(openrotator.LINK_LABELS[k], k)
        self.link.select_data(cfg.get("or_link", "usb"))
        self.link_help = label("", "note")
        self.link_help.setWordWrap(True)
        self.host_caption = "ROTCTLD HOST:PORT"
        self._ports = {"gs232": cfg.get("port", ""), "usb": cfg.get("or_port_usb", ""),
                       "bt": cfg.get("or_port_bt", "")}
        self._hosts = {"rotctld": cfg.get("host", "127.0.0.1:4533"),
                       "wifi": cfg.get("or_host_wifi") or openrotator.DEFAULT_HOSTS["wifi"],
                       "eth": cfg.get("or_host_eth") or openrotator.DEFAULT_HOSTS["eth"]}
        self._slot = (None, None)                # which saved port / address the two widgets show

        g = QGridLayout(self)
        g.setContentsMargins(12, 12, 12, 12)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        g.addLayout(field("ROTATOR TYPE", self.kind), 0, 0)
        g.addLayout(field("SERIAL PORT", self.port), 0, 1)
        g.addLayout(field("BAUD", self.baud), 0, 2)
        host_box = field("HOST:PORT", self.host)
        self.host_label = host_box.itemAt(0).widget()
        g.addLayout(host_box, 1, 0)
        g.addWidget(button("REFRESH PORTS",
                           on_click=lambda: fill_ports(self.port, self.port.currentData() or "")),
                    1, 1, Qt.AlignBottom)
        g.addWidget(self.btn, 1, 2, Qt.AlignBottom)
        link_box = field("OPEN ROTATOR LINK", self.link)
        self.link_label = link_box.itemAt(0).widget()
        g.addLayout(link_box, 2, 0)
        g.addWidget(self.link_help, 2, 1)
        # a new ESP32, or one with old firmware, cannot be connected to: it is loaded from here
        self.loader_btn = button("FIRMWARE LOADER", on_click=self._loader)
        g.addWidget(self.loader_btn, 2, 2, Qt.AlignBottom)
        g.addWidget(self.status, 3, 0, 1, 3)
        g.setRowStretch(4, 1)
        self.kind.activated.connect(lambda _: self._enable())
        self.link.activated.connect(lambda _: self._enable())
        ctx.rotor.connectionChanged.connect(self._connection)
        ctx.rotor.error.connect(self._error)
        self._enable()

    def _slots(self) -> tuple[str | None, str | None]:
        """Which saved COM port and which saved address apply to what is selected."""
        k, link = self.kind.currentData(), self.link.currentData()
        if k == "gs232":
            return "gs232", None
        if k == "rotctld":
            return None, "rotctld"
        if k == "openrotator":
            return (link if link in openrotator.SERIAL_LINKS else None,
                    link if link in openrotator.NETWORK_LINKS else None)
        return None, None

    def _keep(self) -> None:
        """Remember what the port picker and the address box hold, under the selection they belong to."""
        port_slot, host_slot = self._slot
        if port_slot:
            self._ports[port_slot] = self.port.currentData() or ""
        if host_slot:
            self._hosts[host_slot] = self.host.text().strip()

    def _enable(self):
        self._keep()
        k = self.kind.currentData()
        port_slot, host_slot = self._slot = self._slots()
        if port_slot:
            fill_ports(self.port, self._ports[port_slot])
        if host_slot:
            self.host.setText(self._hosts[host_slot])
        self.port.setEnabled(port_slot is not None)
        self.baud.setEnabled(k == "gs232")       # the Open Rotator is always 9600
        self.host.setEnabled(host_slot is not None)
        is_open = k == "openrotator"
        for w in (self.link, self.link_label, self.link_help, self.loader_btn):
            w.setVisible(is_open)
        self.link_help.setText(openrotator.LINK_HELP[self.link.currentData()] if is_open else "")
        self.host_label.setText("ROTATOR ADDRESS (HOST:PORT)" if is_open else "ROTCTLD HOST:PORT")

    def config(self) -> dict:
        self._keep()
        return {"type": self.kind.currentData(), "port": self._ports["gs232"],
                "baud": self.baud.currentData(), "host": self._hosts["rotctld"],
                "or_link": self.link.currentData(), "or_port_usb": self._ports["usb"],
                "or_port_bt": self._ports["bt"], "or_host_wifi": self._hosts["wifi"],
                "or_host_eth": self._hosts["eth"]}

    def _error(self, text: str) -> None:
        if not self.ctx.rotor.connected:
            self.status.setText(f"Not connected: {text}")

    def set_wifi_host(self, address: str) -> None:
        """ROTATOR TOOLS > NETWORK found the controller's address: show it here too."""
        self._hosts["wifi"] = address
        if self._slot[1] == "wifi":
            self.host.setText(address)

    def _loader(self) -> None:
        from .rotator_tools import FirmwareLoader

        self._keep()
        FirmwareLoader(self.window(), self.ctx, self._ports["usb"]).exec()

    def _toggle(self):
        if self.ctx.rotor.connected:
            self.ctx.rotor.disconnect_rotor()
            return
        cfg = self.config()
        self.ctx.set("rotor", cfg)
        if cfg["type"] == "none":
            self.status.setText("Rotator type is set to None.")
            return
        slow = cfg["type"] == "openrotator" and cfg["or_link"] in openrotator.SERIAL_LINKS
        self.status.setText("Connecting: the controller restarts when its port opens, about 2 seconds..."
                            if slow else "Connecting...")
        self.ctx.rotor.connect_rotor(cfg)

    def _connection(self, connected):
        self.btn.setText("DISCONNECT" if connected else "CONNECT")
        rotor = self.ctx.rotor
        if not connected:
            self.status.setText("Not connected.")
        elif rotor.extended:
            version = openrotator.parse_version(rotor.version)
            text = "Open Rotator connected" + (
                f", firmware {'.'.join(str(p) for p in version)}." if version else ".")
            bundled = openrotator.bundled_version(board=openrotator.family(rotor.version))
            if rotor.firmware_note:
                text += "  " + rotor.firmware_note
            elif bundled is None:
                text += "  (No firmware file is bundled with this copy of Hertzmes to compare it with.)"
            self.status.setText(text)
        else:
            self.status.setText("Rotator connected.")


class SecurityTab(QWidget):
    """Switch for the secured messaging feature. Off until the operator accepts the notice."""

    NOTICE = (
        "Civilian amateur (ham) radio does not allow encryption. FCC rule 47 CFR 97.113(a)(4) "
        "forbids an amateur station to transmit \"messages encoded for the purpose of obscuring "
        "their meaning\", and other countries have equivalent rules.\n\n"
        "In the United States a violation can bring:\n"
        "  -  FCC fines of up to $25,132 for each violation or each day it continues, to a "
        "maximum of $188,491 for a single act (47 CFR 1.80: the 2025 figures, kept for 2026; "
        "normally raised each January)\n"
        "  -  suspension or revocation of your licence\n"
        "  -  for wilful violations, criminal prosecution: a fine of up to $10,000, up to one "
        "year in prison, or both (47 U.S.C. 501)\n\n"
        "Secured messaging is meant only for operation where encryption is lawful and "
        "authorised. If you enable it you operate it AT YOUR OWN RISK, and you alone are "
        "responsible for how it is used.")

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.toggle = button("", checkable=True, on_click=self._clicked)
        self.toggle.setMinimumHeight(56)
        self.state = label("", "note")
        self.state.setWordWrap(True)
        notice = label(self.NOTICE)
        notice.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        lay.addWidget(self.toggle)
        lay.addWidget(self.state)
        lay.addWidget(notice)
        lay.addStretch(1)
        ctx.settingsChanged.connect(lambda key: key == "secure_enabled" and self._show())
        self._show()

    def _show(self) -> None:
        on = self.ctx.secure_enabled
        self.toggle.setChecked(on)
        self.toggle.setText("SECURED MESSAGING: ON" if on else "SECURED MESSAGING: OFF")
        kind = "enc" if on else ""
        if self.toggle.property("kind") != kind:
            self.toggle.setProperty("kind", kind)
            restyle(self.toggle)
        self.state.setText(
            "The SECURE page is available. This switch stays on until you turn it off here; "
            "outgoing traffic still starts in CLEAR every time the program starts."
            if on else
            "Off: the SECURE page is hidden, nothing is encrypted or signed, and received "
            "protected traffic is shown as it arrives.")

    def _clicked(self) -> None:
        want = self.toggle.isChecked()
        if want and not confirm(self.window(), self.NOTICE, "I UNDERSTAND - ENABLE",
                                title="ENABLE SECURED MESSAGING?", width=640):
            want = False
        self.ctx.set_secure_enabled(want)
        self._show()


class GatewayTab(QWidget):
    """This station as a bridge between radio and e-mail: the switch, the mail account, who may
    use it, which links it answers, and a running list of what it does."""

    tested = Signal(str, bool)
    NET = [("off", "OFF"), ("local", "THIS COMPUTER ONLY"), ("lan", "THIS NETWORK")]
    MODEM = [("none", "NONE"), ("vara", "VARA"), ("ardop", "ARDOP")]
    ACCOUNT_NOTE = ("The gateway sends and collects mail through this account; its inbox is only read, "
                    "never changed. Gmail, Yahoo and iCloud want an \"app password\" made on their "
                    "website, not your normal one. The password is stored encrypted by Windows.")
    STATIONS_NOTE = ("A station gives this password when it connects (in the field: MSG > SEND / "
                     "RECEIVE asks for it). Anyone a station has written to may answer; other mail "
                     "goes on the air only from the addresses listed here.")

    def __init__(self, ctx):
        super().__init__()
        self.ctx, self.gw = ctx, ctx.gateway
        s = ctx.settings
        self.toggle = button("", checkable=True, on_click=self._clicked)
        self.toggle.setMinimumHeight(52)
        self.state = label("", "note")
        self.state.setWordWrap(True)
        self.net = TouchCombo()
        for key, text in self.NET:
            self.net.addItem(text, key)
        self.net.select_data(s.get("gateway_net"))
        self.modem = TouchCombo()
        for key, text in self.MODEM:
            self.modem.addItem(text, key)
        self.modem.select_data(s.get("gateway_modem"))
        self.js8 = button("E-MAIL BY JS8", checkable=True)
        self.js8.setChecked(bool(s.get("gateway_js8")))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("What the gateway does is listed here.")
        self.log.setPlainText("\n".join(self.gw.log))

        row = QHBoxLayout()
        row.setSpacing(6)
        self.account_btn = button("MAIL ACCOUNT", on_click=self._account)
        self.stations_btn = button("STATIONS", on_click=self._stations)
        self.test_btn = button("TEST ACCOUNT", on_click=self._test)
        self.check_btn = button("CHECK MAIL", on_click=self._check)
        for b in (self.account_btn, self.stations_btn, self.test_btn, self.check_btn):
            row.addWidget(b)
        links = QHBoxLayout()
        links.setSpacing(12)
        links.addLayout(field("ANSWER INTERNET LINKS", self.net), 1)
        links.addLayout(field("ANSWER A RADIO MODEM", self.modem), 1)
        links.addLayout(field("SHORT MESSAGES", self.js8), 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        lay.addWidget(self.toggle)
        lay.addWidget(self.state)
        lay.addLayout(row)
        lay.addLayout(links)
        lay.addWidget(self.log, 1)

        self.net.activated.connect(lambda _: self._set("gateway_net", self.net.currentData()))
        self.modem.activated.connect(lambda _: self._set("gateway_modem", self.modem.currentData()))
        self.js8.toggled.connect(lambda on: self._set("gateway_js8", on))
        self.tested.connect(self._tested)
        ctx.gatewayEvent.connect(self._event)
        ctx.settingsChanged.connect(lambda key: key == "callsign" and self._apply())
        self._show()

    def showEvent(self, e):
        super().showEvent(e)
        self._show()

    def _set(self, key: str, value) -> None:
        self.ctx.settings.set(key, value)
        self._apply()

    def _apply(self) -> None:
        self.gw.apply()
        self._show()

    def _event(self, _text: str) -> None:
        self.log.setPlainText("\n".join(self.gw.log))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        self._show()

    def _show(self) -> None:
        gw, s = self.gw, self.ctx.settings
        on = gw.enabled()
        self.toggle.setChecked(on)
        self.toggle.setText("MAIL GATEWAY: ON" if on else "MAIL GATEWAY: OFF")
        kind = "primary" if gw.running else ""
        if self.toggle.property("kind") != kind:
            self.toggle.setProperty("kind", kind)
            restyle(self.toggle)
        if not on:
            text = ("Off. Switched on, this station takes mail from your stations in the field, sends "
                    "it through your own e-mail account, and holds the answers until they next call.")
        elif not gw.running:
            text = "On, but it cannot run yet: " + "; ".join(gw.problems()) + "."
        else:
            parts = []
            if gw.port:
                parts.append(f"internet links on port {gw.port}")
            if s.get("gateway_modem") in ("vara", "ardop"):
                parts.append(f"{s.get('gateway_modem').upper()} calls to {gw.modem_call()}")
            if gw.js8_on():
                parts.append("JS8 messages (keep the JS8 screen open with AUTO REPLY on)")
            out, held = gw.waiting()
            waiting = f" Waiting to go out as e-mail: {out}." if out else ""
            if held:
                waiting += " Held for " + ", ".join(f"{c} ({n})" for c, n in sorted(held.items())) + "."
            text = "Running. It answers " + ("; ".join(parts) if parts else "nothing: choose a link below") \
                   + "." + waiting
        self.state.setText(text)

    def _clicked(self) -> None:
        want = self.toggle.isChecked()
        self.ctx.settings.set("gateway_enabled", want)
        self._apply()
        if want and not self.gw.running:
            self.ctx.error("The gateway is on but cannot run yet: " + "; ".join(self.gw.problems()) + ".")

    def _account(self) -> None:
        s = self.ctx.settings
        cfg = dict(s.get("gateway_mail") or {})
        saved = bool(self.ctx.secrets.get("gateway_mail_password"))
        v = FormDialog.ask(self.window(), "MAIL ACCOUNT", [
            ("address", "E-MAIL ADDRESS OF THE GATEWAY", cfg.get("address", ""), False),
            ("password", "PASSWORD (EMPTY = KEEP THE SAVED ONE)" if saved else "PASSWORD", "", True),
            ("smtp", "SENDING SERVER (SMTP), HOST:PORT - EMPTY = WORK IT OUT", cfg.get("smtp", ""), False),
            ("imap", "RECEIVING SERVER (IMAP), HOST:PORT - EMPTY = WORK IT OUT", cfg.get("imap", ""), False),
            ("user", "LOGIN NAME (EMPTY = THE ADDRESS)", cfg.get("user", ""), False)], "SAVE",
            self.ACCOUNT_NOTE)
        if v is None:
            return
        s.set("gateway_mail", {k: v[k].strip() for k in ("address", "smtp", "imap", "user")})
        if v["password"]:
            self.ctx.secrets.set("gateway_mail_password", v["password"])
        self._apply()
        problem = self.gw.account().problem()
        if problem:
            self.ctx.error(f"Mail account saved, but {problem}.")
        else:
            self.ctx.info("Mail account saved. TEST ACCOUNT tries the login without sending anything.")

    def _stations(self) -> None:
        s = self.ctx.settings
        saved = bool(self.gw.password())
        v = FormDialog.ask(self.window(), "STATIONS AND SENDERS", [
            ("stations", "CALLSIGNS THAT MAY USE THE GATEWAY", s.get("gateway_stations") or "", False),
            ("password", "STATION PASSWORD (EMPTY = KEEP THE SAVED ONE)" if saved else "STATION PASSWORD",
             "", True),
            ("senders", "E-MAIL ADDRESSES THAT MAY WRITE IN (OPTIONAL)", s.get("gateway_senders") or "",
             False)], "SAVE", self.STATIONS_NOTE)
        if v is None:
            return
        s.set("gateway_stations", v["stations"].upper().strip())
        s.set("gateway_stations", " ".join(self.gw.stations()))
        s.set("gateway_senders", " ".join(w.lower() for w in v["senders"].replace(",", " ").split()))
        if v["password"]:
            self.ctx.secrets.set("gateway_password", v["password"])
        self._apply()

    def _test(self) -> None:
        self.test_btn.setEnabled(False)
        self.ctx.info("Trying the mail account...")

        def work():
            try:
                text, ok = self.gw.test_account(), True
            except Exception as e:
                text, ok = f"Mail account: {e}", False
            self.tested.emit(text, ok)

        threading.Thread(target=work, name="gateway-test", daemon=True).start()

    def _tested(self, text: str, ok: bool) -> None:
        self.test_btn.setEnabled(True)
        (self.ctx.info if ok else self.ctx.error)(text)
        if ok:
            self.gw.check_now()

    def _check(self) -> None:
        if not self.gw.running:
            self.ctx.error("Switch the gateway on first.")
            return
        self.gw.check_now()
        self.ctx.info("Sending what is waiting and looking for new mail now.")


class SdrTab(QWidget):
    """The SDR receiver: where rtl_tcp answers, gain, frequency correction, and how voice sounds."""

    tested = Signal(str, bool)
    GAINS = ["auto", "0", "10", "20", "30", "40", "49"]
    KINDS = [("rtl", "RTL-SDR (RTL_TCP)"), ("hackrf", "HACKRF ONE")]
    WHERE = {"rtl": "RTL_TCP ADDRESS (HOST:PORT)", "hackrf": "HACKRF_TRANSFER PROGRAM (EMPTY = FIND IT)"}
    USE = ("To receive through it, choose \"SDR receiver\" as AUDIO FROM RADIO in a radio's preset "
           "(SETUP > RADIOS): it then listens wherever that radio is tuned, and goes on listening while "
           "the radio transmits. Narrow FM only so far")
    HELP = {"rtl": "An RTL-SDR dongle is reached through rtl_tcp, the small server that comes with the "
                   "RTL-SDR tools (the dongle needs the WinUSB driver first, put on once with Zadig). Start "
                   "rtl_tcp, then press TEST. " + USE + ", 24 to 1766 MHz.",
            "hackrf": "A HackRF One is received through its own program, hackrf_transfer, which Hertzmes "
                      "starts and stops itself and only ever in receive: the HackRF is never made to "
                      "transmit. The program comes with the HackRF tools (radioconda has them for Windows); "
                      "give its place here if TEST cannot find it. " + USE + ", 1 MHz to 6 GHz."}

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        s = ctx.settings
        self.kind = TouchCombo()
        for key, text in self.KINDS:
            self.kind.addItem(text, key)
        if not self.kind.select_data(s.get("sdr_kind")):
            self.kind.select_data("rtl")
        self.where_cap = label("", "caption")
        self.addr = QLineEdit()
        where = QVBoxLayout()
        where.setSpacing(2)
        where.addWidget(self.where_cap)
        where.addWidget(self.addr)
        self.gain = TouchCombo()
        for g in self.GAINS:
            self.gain.addItem("AUTOMATIC" if g == "auto" else f"{g} dB", g)
        self.gain.select_data(str(s.get("sdr_gain")))
        self.ppm = QLineEdit(str(s.get("sdr_ppm") or 0))
        self.ppm.setMaxLength(4)
        self.squelch = button("SQUELCH", checkable=True)
        self.squelch.setChecked(bool(s.get("sdr_squelch")))
        self.duplex = button("HEAR WHILE TALKING", checkable=True)
        self.duplex.setChecked(bool(s.get("sdr_duplex")))
        self.test_btn = button("TEST", "primary", on_click=self._test)
        self.state = label("", "status")
        self.state.setWordWrap(True)
        self.help = label("", "note")
        self.help.setWordWrap(True)
        self.test_btn.setMinimumWidth(120)
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        g.addLayout(field("RECEIVER", self.kind), 0, 0)
        g.addLayout(where, 0, 1, 1, 2)
        g.addLayout(field("GAIN", self.gain), 1, 0)
        g.addLayout(field("CORRECTION (PPM)", self.ppm), 1, 1)
        g.addLayout(field(" ", self.test_btn), 1, 2)
        g.addLayout(field("VOICE: QUIET BETWEEN SIGNALS", self.squelch), 2, 0)
        g.addLayout(field("VOICE: NEEDS HEADPHONES", self.duplex), 2, 1)
        self.quiet = TouchCombo()                # how good a signal has to be before the squelch opens
        for text, level in (("WEAK SIGNALS TOO", 0.48), ("NORMAL", 0.35), ("CLEAR SIGNALS ONLY", 0.2)):
            self.quiet.addItem(text, level)
        if not self.quiet.select_data(float(s.get("sdr_quiet") or 0.35)):
            self.quiet.select_data(0.35)
        self.quiet.activated.connect(lambda _: self.ctx.set("sdr_quiet", float(self.quiet.currentData())))
        g.addLayout(field("SQUELCH OPENS FOR", self.quiet), 2, 2)
        self.morse = button("DECODE MORSE", checkable=True)      # in USB / LSB; off: it prints nonsense on speech
        self.morse.setChecked(bool(s.get("decode_morse")))
        self.morse.toggled.connect(lambda on: self.ctx.settings.set("decode_morse", bool(on)))
        g.addLayout(field("IN USB AND LSB", self.morse), 3, 0)
        self.cal_btn = button("CALIBRATE", on_click=self._calibrate)     # from a time station's carrier
        g.addLayout(field("FREQUENCY ERROR", self.cal_btn), 3, 1)
        for col in range(3):
            g.setColumnStretch(col, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        lay.addLayout(g)
        lay.addWidget(self.state)
        lay.addWidget(self.help)
        lay.addStretch(1)

        self._kind_shown()
        self.kind.activated.connect(lambda _: self._kind())
        self.addr.editingFinished.connect(self._addr)
        self.ppm.editingFinished.connect(self._ppm)
        self.gain.activated.connect(lambda _: self._set("sdr_gain", self.gain.currentData()))
        self.squelch.toggled.connect(lambda on: self._voice("sdr_squelch", on))
        self.duplex.toggled.connect(lambda on: self._voice("sdr_duplex", on))
        self.tested.connect(self._tested)
        ctx.sdrState.connect(self._show)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._show)
        self._show()

    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(1000)
        self._show()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _set(self, key: str, value) -> None:
        self.ctx.settings.set(key, value)
        self.ctx.sdr.retune()

    def _voice(self, key: str, on: bool) -> None:
        self.ctx.settings.set(key, bool(on))
        if self.ctx.voice.running:               # takes effect the next time LISTEN is switched on
            self.ctx.info("That applies the next time LISTEN / VOICE is switched on.")

    def _hackrf(self) -> bool:
        return self.ctx.settings.get("sdr_kind") == "hackrf"

    def _kind_shown(self) -> None:
        """Captions, help and the address box for the kind of receiver chosen."""
        s = self.ctx.settings
        kind = "hackrf" if self._hackrf() else "rtl"
        self.where_cap.setText(self.WHERE[kind])
        self.addr.setText(str(s.get("sdr_hackrf") or "") if kind == "hackrf"
                          else str(s.get("sdr_addr") or sdr.DEFAULT_ADDR))
        self.help.setText(self.HELP[kind])

    def _kind(self) -> None:
        if self.kind.currentData() == self.ctx.settings.get("sdr_kind"):
            return
        self.ctx.settings.set("sdr_kind", self.kind.currentData())
        self._kind_shown()
        self.ctx.sdr.reconnect()
        self._show()

    def _addr(self) -> None:
        if self._hackrf():
            text = self.addr.text().strip().strip('"')
            if text == (self.ctx.settings.get("sdr_hackrf") or ""):
                return
            if text and not sdr.find_hackrf(text):
                self.ctx.error("There is no hackrf_transfer there: give the program itself or the folder it is in.")
                return
            self.ctx.settings.set("sdr_hackrf", text)
            self.ctx.sdr.reconnect()
            return
        text = self.addr.text().strip() or sdr.DEFAULT_ADDR
        if text == self.ctx.settings.get("sdr_addr"):
            return
        try:
            sdr.parse_addr(text)
        except sdr.SdrError as e:
            self.ctx.error(str(e))
            return
        self.ctx.settings.set("sdr_addr", text)
        self.ctx.sdr.reconnect()

    def _ppm(self) -> None:
        try:
            ppm = int(self.ppm.text().strip() or 0)
        except ValueError:
            self.ctx.error("The correction is a whole number of parts per million, such as -2.")
            return
        if ppm != self.ctx.settings.get("sdr_ppm"):
            self._set("sdr_ppm", ppm)

    def _show(self) -> None:
        rx = self.ctx.sdr
        if not rx.running:
            text = "Not in use. It starts when a radio whose preset receives through it is being listened to."
        elif not rx.connected:
            text = ("Starting hackrf_transfer..." if self._hackrf()
                    else f"Trying to reach rtl_tcp at {self.ctx.settings.get('sdr_addr')}...")
        else:
            text = (f"Receiving {rx.freq / 1e6:.4f} MHz FM. Tuner {rx.tuner}, signal {rx.level_db:.0f} dB, "
                    f"squelch {'OPEN' if rx.squelch_open else 'shut'}.")
        self.state.setText(text)

    def _test(self) -> None:
        self._addr()
        self.test_btn.setEnabled(False)
        addr, hackrf = self.ctx.settings.get("sdr_addr"), self._hackrf()
        if self.ctx.sdr.running:                 # one program at a time has the receiver: this one, already
            self.tested.emit(self.state.text() if self.ctx.sdr.connected
                             else "The receiver is not answering yet.", self.ctx.sdr.connected)
            return
        program = sdr.find_hackrf(self.ctx.settings.get("sdr_hackrf") or "") if hackrf else ""

        def work():
            try:
                if not hackrf:
                    text = sdr.probe(addr)
                elif not program:
                    raise sdr.SdrError("the hackrf_transfer program was not found. Install the HackRF tools "
                                       "(radioconda has them) and give the program's place above.")
                else:
                    text = sdr.hackrf_info(program) + f" Tools at {program}."
                self.tested.emit(text, True)
            except sdr.SdrError as e:
                self.tested.emit(str(e)[:1].upper() + str(e)[1:], False)

        threading.Thread(target=work, name="sdr-test", daemon=True).start()

    def _tested(self, text: str, ok: bool) -> None:
        self.test_btn.setEnabled(True)
        (self.ctx.info if ok else self.ctx.error)(text)

    def _calibrate(self) -> None:
        CalibrateDialog(self.window(), self.ctx).exec()
        self.ppm.setText(str(self.ctx.settings.get("sdr_ppm") or 0))


class CalibrateDialog(QDialog):
    """Measures the SDR's frequency error on a time station's carrier and corrects it."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.which = TouchCombo()
        for hz, name in calib.STANDARDS:
            self.which.addItem(name, hz)
        if not self.which.select_data(int(ctx.settings.get("sdr_cal_freq") or 10_000_000)):
            self.which.select_data(10_000_000)
        self.text = label("", "status")
        self.text.setWordWrap(True)
        self.go_btn = button("MEASURE", "primary", on_click=self._start)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("FREQUENCY ERROR", "title"))
        lay.addLayout(field("TIME STATION", self.which))
        lay.addWidget(self.text, 1)
        row = QHBoxLayout()
        row.addWidget(button("CLOSE", on_click=self.reject))
        row.addWidget(self.go_btn)
        lay.addLayout(row)
        self.setMinimumWidth(min(520, parent.window().width() - 60) if parent else 520)
        now = float(ctx.settings.get("sdr_ppm") or 0)
        self.text.setText(f"Now {now:+.0f} ppm. MEASURE listens to the time station's carrier, whose frequency "
                          "is exact, for about ten seconds, corrects the receiver, then listens again to make "
                          "sure. It needs an antenna that hears the station; choose the frequency that is best "
                          "at this time of day (10 MHz most of the time).")
        self.cal = None
        self.step = ""                           # "", "first", "check", "flipped"
        self.before = 0.0                        # the correction before this measurement
        self._first = (0.0, 0.0)                 # (offset Hz, ppm) of the first measurement
        self._restore = None                     # the radio's frequency and mode before
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    def _quiet(self, block) -> None:             # keeps the receiver running
        pass

    def _start(self) -> None:
        rx, rig = self.ctx.sdr, self.ctx.rig
        if not self.ctx.sdr_rx():
            self.text.setText("Connect the SDR receiver on the RIG page first (a preset of maker SDR).")
            return
        freq = int(self.which.currentData())
        self.ctx.settings.set("sdr_cal_freq", freq)
        if self._restore is None:
            self._restore = (rig.state.freq, rig.state.mode)
        rig.set_freq(freq)
        self.ctx.set_sdr_mode(sdr.AM)
        rx.add_sink(self._quiet)
        self.before = float(self.ctx.settings.get("sdr_ppm") or 0)
        self._measure("first")
        self.go_btn.setEnabled(False)
        self.timer.start(200)

    def _measure(self, step: str) -> None:
        self.step = step
        self.cal = calib.Calibration(int(self.which.currentData()), seconds=6.0 if step == "first" else 4.0)
        self.cal.skip = int(2.0 * sdr.RATE)     # the receiver retunes, and a HackRF may restart: wait
        self.ctx.sdr.tap = self.cal.feed

    def _apply(self, ppm: float) -> None:
        self.ctx.settings.set("sdr_ppm", int(round(ppm)))
        self.ctx.sdr.retune()

    def _good(self, off: float, first_off: float) -> bool:
        return abs(off) <= abs(first_off) / 2 or abs(off) < 2.0

    def _tick(self) -> None:
        rx = self.ctx.sdr
        if self.cal is None:
            return
        if not self.cal.done:
            self.text.setText(f"Listening to {self.which.currentText()}: {self.cal.progress * 100:.0f}%"
                              + ("" if rx.connected else " (waiting for the receiver)"))
            return
        rx.tap = None
        off, snr, err = self.cal.result()
        if snr < calib.MIN_SNR_DB:
            self._apply(self.before)
            self._end(f"The carrier was not heard clearly enough ({snr:.0f} dB over the noise; "
                      f"{calib.MIN_SNR_DB:.0f} is needed). Try another frequency, or later. Nothing was changed.")
            return
        if self.step == "first":
            self._first = (off, err)
            if abs(off) < 2.0:
                self._end(f"The receiver is already right: the carrier was {off:+.1f} Hz from where it should "
                          f"be. The correction stays {self.before:+.0f} ppm.")
                return
            self._apply(self.before + err)
            self._measure("check")
            self.text.setText(f"The carrier was {off:+.1f} Hz off ({err:+.2f} ppm). Corrected to "
                              f"{self.before + err:+.0f} ppm; listening again to make sure...")
            return
        first_off, first_err = self._first
        saved = int(self.ctx.settings.get("sdr_ppm") or 0)
        if self._good(off, first_off):
            self._end(f"Done: the carrier was {first_off:+.1f} Hz off and is {off:+.1f} Hz off now. "
                      f"Correction saved: {saved:+d} ppm.")
        elif self.step == "check":
            # receivers differ in which way they count the correction: try it the other way round
            self._apply(self.before - first_err)
            self._measure("flipped")
        else:
            self._apply(self.before)
            self._end(f"The correction did not help (the carrier was {first_off:+.1f} Hz off and is still "
                      f"{off:+.1f} Hz off). The receiver may be drifting while it warms up: try again in a few "
                      "minutes. Nothing was changed.")

    def _end(self, text: str) -> None:
        self.timer.stop()
        self.cal, self.step = None, ""
        self.ctx.sdr.tap = None
        self.text.setText(text)
        self.go_btn.setEnabled(True)

    def done(self, result):
        self.timer.stop()
        if self.ctx.sdr.tap is not None:
            self.ctx.sdr.tap = None
        self.ctx.sdr.remove_sink(self._quiet)
        if self._restore is not None and self.ctx.rig.connected:
            freq, mode = self._restore
            if freq:
                self.ctx.rig.set_freq(freq)
            if mode is not None:
                self.ctx.rig.set_mode(mode)
        super().done(result)


class SetupPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        tabs = QTabWidget()
        tabs.tabBar().setFocusPolicy(Qt.NoFocus)
        self.radios = RadiosTab(ctx)
        self.rotor = RotorTab(ctx)
        tabs.addTab(self.radios, "RADIOS")
        tabs.addTab(StationTab(ctx), "STATION")
        tabs.addTab(self.rotor, "ROTATOR")
        self.time_tab = TimeTab(ctx, fill_ports)
        tabs.addTab(self.time_tab, "TIME")
        self.security_tab = SecurityTab(ctx)
        tabs.addTab(self.security_tab, "SECURITY")
        self.gateway_tab = GatewayTab(ctx)
        tabs.addTab(self.gateway_tab, "GATEWAY")
        self.sdr_tab = SdrTab(ctx)
        tabs.addTab(self.sdr_tab, "SDR")
        self.tabs = tabs
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(tabs)
