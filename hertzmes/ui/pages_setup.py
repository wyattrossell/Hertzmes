"""SETUP page: station details, radio presets with auto-detect, rotator."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import audio, openrotator
from ..geo import grid_to_latlon
from ..rig import detect, models
from ..rig.presets import PTT_METHODS, Preset, from_detection
from ..rotor import ROTOR_TYPES
from .theme import THEMES
from .time_ui import TimeTab
from .widgets import TouchCombo, button, confirm, field, label, restyle, touch_scroll

BAUDS = [4800, 9600, 19200, 38400, 57600, 115200]
PTT_LABELS = {"cat": "CAT command", "rts": "RTS line", "dtr": "DTR line", "none": "None (VOX)"}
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
            self.theme.addItem(name.upper(), name)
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
        self.note = label("", "note")
        self.note.setWordWrap(True)
        g.addWidget(self.note, 2, 0, 1, 3)
        g.setRowStretch(3, 1)

        self.call.editingFinished.connect(
            lambda: ctx.set("callsign", self.call.text().strip().upper()))
        self.grid.editingFinished.connect(self._grid)
        self.theme.activated.connect(lambda _: ctx.set("theme", self.theme.currentData()))
        self.margin.activated.connect(lambda _: ctx.set("edge_margin", self.margin.currentData()))
        self.timeout.activated.connect(lambda _: ctx.set("tx_timeout_s", self.timeout.currentData()))
        self.full.toggled.connect(lambda on: ctx.set("fullscreen", on))
        self._grid()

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

        self.list = QListWidget()
        self.list.setFixedWidth(190)
        touch_scroll(self.list)
        self.list.currentTextChanged.connect(self._select)
        left = QVBoxLayout()
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(button("NEW", on_click=self._new))
        row.addWidget(button("DELETE", "danger", on_click=self._delete))
        left.addLayout(row)

        self.name = QLineEdit()
        self.name.setMaxLength(24)
        self.maker = TouchCombo(models.makers())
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
        for col in range(3):
            g.setColumnStretch(col, 1)

        self.status = label("", "note")
        self.scan_btn = button("AUTO-DETECT", "primary", on_click=self._scan)
        btns = QHBoxLayout()
        btns.addWidget(self.scan_btn)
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
        self.list.addItems(self.ctx.presets.names())
        self.list.blockSignals(False)
        names = self.ctx.presets.names()
        if keep in names:
            self.list.setCurrentRow(names.index(keep))
        elif names and keep is None and self.list.currentRow() < 0 and not self.name.text():
            self.list.setCurrentRow(0)

    def _select(self, name):
        p = self.ctx.presets.get(name)
        if p:
            self._editing = p.name
            self._show(p)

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
        self._fill_audio(p.audio_in, p.audio_out)
        self._model_changed()

    def _fill_audio(self, cur_in: str, cur_out: str):
        ins, outs = audio.list_devices()
        for combo, names, cur in ((self.audio_in, ins, cur_in), (self.audio_out, outs, cur_out)):
            combo.clear()
            combo.addItem("(system default)", "")
            for n in names:
                combo.addItem(n[:40], n)
            if cur and combo.findData(cur) < 0:
                combo.addItem(f"{cur[:28]} (not present)", cur)
            combo.select_data(cur)

    def _new(self):
        self._editing = None
        self.list.clearSelection()
        self.list.setCurrentRow(-1)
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
        self.model.clear()
        for m in models.MODELS:
            if m.maker == maker:
                self.model.addItem(m.name, m.id)
        if select:
            self.model.select_data(select)
        else:
            self._model_changed(apply_defaults=True)

    def _model_changed(self, apply_defaults: bool = False):
        mid = self.model.currentData()
        if not mid:
            return
        m = models.get(mid)
        serial = m.protocol not in ("hamlib", "sim")
        if apply_defaults:
            if m.baud:
                self.baud.select_data(m.baud)
            self.civ.setText(f"{m.civ:02X}" if m.protocol == "icom" else "")
            self.ptt.select_data("cat" if m.cat_ptt else "rts")
        for w in (self.port, self.baud, self.ptt_port):
            w.setEnabled(serial)
        for w in (self.audio_in, self.audio_out):
            w.setEnabled(m.protocol != "sim")
        self.civ.setEnabled(m.protocol == "icom")
        self.host.setEnabled(m.protocol == "hamlib")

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
        if m.protocol == "icom":
            try:
                civ = int(self.civ.text().strip() or f"{m.civ:02X}", 16)
            except ValueError:
                self.ctx.error("CI-V address must be two hex digits, e.g. 94.")
                return None
        port = self.port.currentData() or ""
        if m.protocol not in ("hamlib", "sim") and not port:
            self.ctx.error("Select the CAT serial port.")
            return None
        info = next((p for p in self._ports if p.device == port), None)
        return Preset(name, mid, port=port, baud=self.baud.currentData() or 0, civ=civ,
                      ptt=self.ptt.currentData(), ptt_port=self.ptt_port.currentData() or "",
                      port_serial=info.serial_number if info else self._serial_hint,
                      port_iface=info.interface if info else self._iface_hint,
                      host=self.host.text().strip() or "127.0.0.1:4532",
                      audio_in=self.audio_in.currentData() or "",
                      audio_out=self.audio_out.currentData() or "")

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
        self.status.setText(f"Found {det.label} on {where}. Check the details, then SAVE.")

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
        g.addWidget(self.link_help, 2, 1, 1, 2)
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
        for w in (self.link, self.link_label, self.link_help):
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
            bundled = openrotator.bundled_version()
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
        self.tabs = tabs
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(tabs)
