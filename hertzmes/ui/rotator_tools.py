"""ROTATOR TOOLS for a controller that has setup commands (Open Rotator), and the firmware loader."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QProgressBar,
                               QSizePolicy, QTabWidget, QVBoxLayout, QWidget)

from .. import fwloader, openrotator, rotor_tlm
from .widgets import TouchCombo, button, confirm, field, label, restyle, touch_scroll


def _version_text(text: str) -> str:
    v = openrotator.parse_version(text)
    return ".".join(str(p) for p in v) if v else "unknown"


class RotatorTools(QDialog):
    """Everyday commands (OPERATE), first-time setup of a newly built rotator (SET UP), every
    stored setting (SETTINGS), the controller's radio links (NETWORK) and the firmware (FIRMWARE)."""

    NORTH = ("Point the antenna at {bearing}° true before continuing, and make sure the coax is "
             "untwisted: this position becomes the middle of the cable's travel.\n\n"
             "The controller will take the antenna's present direction to be {bearing}°.")
    LEVEL = ("Set the boom level (pointing at the horizon) before continuing.\n\n"
             "The controller will take the boom's present angle to be 0° elevation.")
    MEASURE = ("The {name} axis will turn slowly {way} for about four seconds, roughly 25°, then stop.\n\n"
               "Make sure it has room to turn that far, the cables are free, and nobody is near the "
               "antenna. Stall detection is set aside for the test and put back afterwards. STOP on "
               "this screen, or switching the motor power off, ends it at once.")
    NO_ENCODERS = ("The controller will IGNORE its encoders: no encoder or stall faults, and nothing checks "
                   "that the antenna went where the motors were told. This is for bench work with no magnets "
                   "fitted.\n\n"
                   "Calibration is cleared now and after every power-up: jog to north and level, then SET NORTH "
                   "and SET LEVEL, each time. Keep the travel limits small (BENCH LIMITS) and stay by the "
                   "power switch.")
    BENCH = ("Sets a small, slow envelope for seeing a half-built rotator turn:\n\n"
             "azimuth -20° to +20°, elevation 0° to 20°, top speed 6° a second, jog 3° a second.\n\n"
             "The limits take hold once SET NORTH and SET LEVEL have been done; before that a jog goes no "
             "further than the width of the travel (40° and 20°). NORMAL LIMITS puts the full travel back.")
    DEFAULTS = ("Every setting stored in the controller goes back to its factory value: calibration, motor and "
                "encoder directions, steps per degree, travel limits and the WiFi settings. The controller "
                "then restarts.\n\n"
                "That includes the battery check, which comes back ON at 10 V. A controller built with no "
                "battery sense wire will then report NOPOWER and refuse to move until BATTERY CHECK is "
                "switched off again on the SET UP tab.")

    JOIN = ("The controller will join the network \"{ssid}\" after it restarts, so this computer can stay on "
            "the same router (and keep its internet) and still reach the rotator.\n\n"
            "The password is sent to the controller over this link and kept there; Hertzmes does not keep it. "
            "If the controller cannot join within 15 seconds it puts up its own network instead, so it is "
            "never out of reach.\n\nRESTART on this tab applies it.")
    NORTH_HDG = ("The heading sensor on the rotator's base reads {mag:.0f}° magnetic, which is {true:.0f}° TRUE "
                 "here (declination {dec:+.1f}°). Its own accuracy report: {acc}.\n\n"
                 "Hertzmes will take the rotator's own 0° to point at {true:.0f}° true: every bearing it sends and "
                 "shows is corrected by that much (the same correction SET TRUE NORTH on the ROTOR page makes).\n\n"
                 "This is only right once the sensor's offset (hdg_off on the SETTINGS tab) has been set so that "
                 "the heading shown is the direction the rotator's 0° mark points, and with the sensor well away "
                 "from the motors' magnets.")
    UPDATE = ("Sends OpenRotator {version} to the controller over the link it is connected by now. The motors "
              "are released first. It takes about a minute over WiFi and several minutes over Bluetooth "
              "(about half an hour over the USB cable, where the FIRMWARE LOADER is quicker).\n\n"
              "The controller checks what arrived and only then restarts into it; if anything goes wrong it "
              "keeps the firmware it has. Its stored settings are kept. Do not start this during a pass.")

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        rotor = self.rotor = ctx.rotor
        self.params: dict = dict(rotor.params)
        self.net: dict = dict(rotor.net)
        self._updating = False
        self._jogged = False
        self._measuring = False
        self._pending_scale: tuple[str, float] | None = None

        self.state = label("", "status")
        self.state.setWordWrap(True)
        self.result = label("", "note")
        self.result.setWordWrap(True)
        self.result.setMinimumHeight(52)
        self.result.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.board = openrotator.family(rotor.version)       # 1 = the first build, 2 = the V2 carrier board
        self.tabs = QTabWidget()
        self.tabs.tabBar().setFocusPolicy(Qt.NoFocus)
        self.tabs.addTab(self._operate_tab(), "OPERATE")
        self.tabs.addTab(self._setup_tab(), "SET UP")
        self.tabs.addTab(self._settings_tab(), "SETTINGS")
        self.tabs.addTab(self._network_tab(), "NETWORK")
        self.tabs.addTab(self._firmware_tab(), "FIRMWARE")
        if self.board >= 2:                                  # GPS, heading, battery: only that board has them
            self.tabs.addTab(self._status_tab(), "STATUS")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(self.state)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(self.result)
        lay.addWidget(button("CLOSE", on_click=self.accept))
        win = parent.window() if parent else None
        self.setMinimumWidth(min(780, win.width() - 40) if win else 780)

        rotor.statusChanged.connect(self._status)
        rotor.toolDone.connect(self._done)
        rotor.passChanged.connect(self._pass)
        rotor.paramsChanged.connect(self._params)
        rotor.measureDone.connect(self._measured)
        rotor.netChanged.connect(self._net)
        rotor.fwProgress.connect(self._fw_progress)
        rotor.connectionChanged.connect(self._connection)
        if self.board >= 2:
            rotor.telemetryChanged.connect(self._tlm)
            self._tlm(rotor.tlm)
        self.finished.connect(self._closing)
        rotor.set_status_interval(1.0)           # a live readout while this window is open
        rotor.tool("params")
        rotor.tool("net")
        self._status(rotor.status)
        self._pass(rotor.pass_active)
        self._show_params()

    # ---- tabs ---------------------------------------------------------------------------------
    def _operate_tab(self) -> QWidget:
        rotor = self.rotor
        self.bearing = QLineEdit("0")
        self.bearing.setMaxLength(3)
        self.bearing.setFixedWidth(90)
        self.clear_btn = button("CLEAR FAULT", on_click=lambda: self._run("clear_fault"))
        self.north_btn = button("SET NORTH", on_click=self._north)
        self.level_btn = button("SET LEVEL", on_click=self._level)
        self.off_btn = button("MOTORS OFF", "danger", on_click=lambda: self._run("motors", False))
        self.on_btn = button("MOTORS ON", on_click=lambda: self._run("motors", True))
        north = QHBoxLayout()
        north.setSpacing(6)
        north.addLayout(field("ANTENNA IS POINTING AT (0-359)", self.bearing))
        north.addWidget(self.north_btn, 1, Qt.AlignBottom)
        north.addWidget(self.level_btn, 1, Qt.AlignBottom)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.clear_btn)
        row.addWidget(self.off_btn)
        row.addWidget(self.on_btn)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        lay.addLayout(north)
        lay.addLayout(row)
        if rotor.simulated:                      # ways to see the fault handling with no hardware
            sim = QHBoxLayout()
            sim.setSpacing(6)
            for text, what in (("SIM: STALL", "stall"), ("SIM: LOW BATTERY", "lowbatt"),
                               ("SIM: NO POWER", "nopower"), ("SIM: LOSE CAL", "uncal"),
                               ("SIM: POWER OK", "power")):
                sim.addWidget(button(text, on_click=lambda _=False, w=what: rotor.simulate(w)))
            lay.addLayout(sim)
        lay.addStretch(1)
        self.tools = [self.clear_btn, self.north_btn, self.level_btn, self.off_btn, self.on_btn]
        return w

    def _setup_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        jog = QHBoxLayout()
        jog.setSpacing(6)
        self.jog_btns = {}
        for text, axis, direction in (("◄ AZ LEFT", "az", -1), ("AZ RIGHT ►", "az", 1),
                                      ("▼ EL DOWN", "el", -1), ("EL UP ▲", "el", 1)):
            b = button(text)
            b.pressed.connect(lambda a=axis, d=direction: self._jog(a, d))
            b.released.connect(lambda a=axis: self._jog_stop(a))
            self.jog_btns[(axis, direction)] = b
            jog.addWidget(b, 1)
        self.stop_btn = button("STOP", "danger", on_click=lambda: self._jog_stop(""))
        jog.addWidget(self.stop_btn, 1)
        measure = QHBoxLayout()
        measure.setSpacing(6)
        self.measure_az = button("MEASURE AZIMUTH", on_click=lambda: self._measure("az"))
        self.measure_el = button("MEASURE ELEVATION", on_click=lambda: self._measure("el"))
        self.apply_scale = button("APPLY SCALE", "primary", on_click=self._apply_scale)
        self.apply_scale.setEnabled(False)
        self.bench = button("", on_click=self._bench)
        for b in (self.measure_az, self.measure_el, self.apply_scale, self.bench):
            measure.addWidget(b, 1)
        flips = QHBoxLayout()
        flips.setSpacing(6)
        self.flip_btns = {}
        for text, name in (("FLIP AZ MOTOR", "az_mdir"), ("FLIP AZ ENCODER", "az_edir"),
                           ("FLIP EL MOTOR", "el_mdir"), ("FLIP EL ENCODER", "el_edir")):
            b = button(text, on_click=lambda _=False, n=name: self._flip(n))
            self.flip_btns[name] = b
            flips.addWidget(b, 1)
        bench = QHBoxLayout()
        bench.setSpacing(6)
        self.enc_btn = button("", on_click=self._encoders)
        self.sensors_btn = button("SENSORS", on_click=self._sensors)
        self.bench_limits = button("BENCH LIMITS", on_click=self._bench_limits)
        self.normal_limits = button("NORMAL LIMITS", on_click=lambda: self._run("apply", openrotator.NORMAL_LIMITS))
        for b in (self.enc_btn, self.sensors_btn, self.bench_limits, self.normal_limits):
            bench.addWidget(b, 1)
        hint = label("", "note")
        hint.setWordWrap(True)
        hint.setText("Hold a jog button to turn slowly; let go to stop. It works before calibration. RIGHT "
                     "must turn the antenna clockwise seen from above, UP must raise it."
                     if self.rotor.can_jog else
                     "Jogging and measuring need the USB or Bluetooth link: the controller has no jog "
                     "command on its network port.")
        lay.addLayout(jog)
        lay.addLayout(measure)
        lay.addLayout(flips)
        lay.addLayout(bench)
        lay.addWidget(hint)
        lay.addStretch(1)
        self.setup_tools = [self.measure_az, self.measure_el, self.bench, *self.flip_btns.values(),
                            self.enc_btn, self.bench_limits, self.normal_limits]      # SENSORS only asks: always on
        self.jog_only = [*self.jog_btns.values(), self.measure_az, self.measure_el]
        return w

    def _settings_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        self.plist = QListWidget()
        self.plist.setObjectName("decodes")
        self.plist.setMinimumHeight(120)
        touch_scroll(self.plist)
        self.plist.currentItemChanged.connect(self._param_selected)
        self.value = QLineEdit()
        self.value.setFixedWidth(130)
        self.value.setPlaceholderText("new value")
        self.value.returnPressed.connect(self._set_value)
        self.set_btn = button("SET", "primary", on_click=self._set_value)
        self.reload_btn = button("RELOAD", on_click=lambda: self.rotor.tool("params"))
        self.defaults_btn = button("FACTORY DEFAULTS", "danger", on_click=self._defaults)
        self.reboot_btn = button("RESTART", on_click=lambda: self._run("reboot"))
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.value)
        for b in (self.set_btn, self.reload_btn, self.defaults_btn, self.reboot_btn):
            row.addWidget(b, 1)
        lay.addWidget(self.plist, 1)
        lay.addLayout(row)
        self.settings_tools = [self.set_btn, self.defaults_btn, self.reboot_btn]
        return w

    def _network_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        self.net_info = label("", "status")
        self.net_info.setWordWrap(True)
        self.ssid = QLineEdit()
        self.ssid.setMaxLength(32)
        self.ssid.setPlaceholderText("your router's network name")
        self.wifi_pass = QLineEdit()
        self.wifi_pass.setMaxLength(63)
        self.wifi_pass.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        self.wifi_pass.setPlaceholderText("8 to 63 characters")
        names = QHBoxLayout()
        names.setSpacing(6)
        names.addLayout(field("ROUTER NAME (SSID)", self.ssid), 1)
        names.addLayout(field("PASSWORD", self.wifi_pass), 1)
        self.join_btn = button("JOIN ROUTER", "primary", on_click=self._join)
        self.own_btn = button("OWN NETWORK", on_click=self._own)
        self.wifi_off_btn = button("WIFI OFF", on_click=lambda: self._run("wifi_off"))
        self.bt_btn = button("BLUETOOTH", on_click=self._bluetooth)
        row = QHBoxLayout()
        row.setSpacing(6)
        for b in (self.join_btn, self.own_btn, self.wifi_off_btn, self.bt_btn):
            row.addWidget(b, 1)
        self.net_restart = button("RESTART TO APPLY", on_click=lambda: self._run("reboot"))
        self.net_refresh = button("REFRESH", on_click=lambda: self.rotor.tool("net"))
        self.use_addr = button("USE THIS ADDRESS FOR THE WIFI LINK", on_click=self._use_address)
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(self.net_restart, 1)
        row2.addWidget(self.net_refresh, 1)
        row2.addWidget(self.use_addr, 2)
        lay.addWidget(self.net_info)
        lay.addLayout(names)
        lay.addLayout(row)
        lay.addLayout(row2)
        lay.addStretch(1)
        self.net_tools = [self.join_btn, self.own_btn, self.wifi_off_btn, self.bt_btn, self.net_restart]
        self._show_net()
        return w

    def _status_tab(self) -> QWidget:
        """A V2 controller's sensors: where it is, what time its GPS says, which way its base
        points, how its battery is, and what is wrong."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.tlm_rows = {}
        for key in ("gps", "time", "heading", "battery", "faults"):
            lb = label("", "status")
            lb.setWordWrap(True)
            lb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.tlm_rows[key] = lb
            lay.addWidget(lb)
        s = self.ctx.settings
        self.pos_btn = button("", checkable=True)
        self.pos_btn.setChecked(bool(s.get("rotor_gps_position")))
        self.pos_btn.toggled.connect(self._gps_position)
        self.clock_btn = button("", checkable=True)
        self.clock_btn.setChecked(s.get("time_source") == "rotator")
        self.clock_btn.toggled.connect(self._gps_clock)
        self.hdg_btn = button("TRUE NORTH FROM HEADING", on_click=self._north_from_heading)
        self.scan_btn = button("SENSOR SCAN", on_click=lambda: self._run("scan"))
        self._source_words()
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.pos_btn, 1)
        row.addWidget(self.clock_btn, 1)
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(self.hdg_btn, 1)
        row2.addWidget(self.scan_btn, 1)
        lay.addStretch(1)
        lay.addLayout(row)
        lay.addLayout(row2)
        return w

    def _firmware_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        self.fw_info = label("", "status")
        self.fw_info.setWordWrap(True)
        self.loader_btn = button("FIRMWARE LOADER (USB CABLE)", on_click=self._loader)
        self.update_btn = button("UPDATE OVER THIS LINK", "primary", on_click=self._update)
        self.fw_bar = QProgressBar()
        self.fw_bar.setRange(0, 1000)
        self.fw_bar.setTextVisible(False)
        self.fw_bar.setFixedHeight(14)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.update_btn, 1)
        row.addWidget(self.loader_btn, 1)
        lay.addWidget(self.fw_info)
        lay.addLayout(row)
        lay.addWidget(self.fw_bar)
        lay.addStretch(1)
        self._show_firmware()
        return w

    # ---- live state ------------------------------------------------------------------------------
    def _status(self, stat) -> None:
        if not stat:
            self.state.setText("Waiting for the controller's status...")
            return
        num = openrotator.stat_number
        cal = {"0": "not calibrated", "1": "azimuth only", "2": "elevation only", "3": "north and level set"}
        az, el, enc_az, enc_el = (num(stat, k) for k in ("AZ", "EL", "ENCAZ", "ENCEL"))
        line = openrotator.describe(stat)
        if None not in (az, el, enc_az, enc_el):
            line += (f"\nMotor count: AZ {az:.1f}°  EL {el:.1f}°     Encoders: AZ {enc_az:.1f}°  "
                     f"EL {enc_el:.1f}°     {cal.get(stat.get('CAL', ''), '')}")
        self.state.setText(line)

    # ---- STATUS (V2 controller) ---------------------------------------------------------------------
    def _source_words(self) -> None:
        self.pos_btn.setText("MY POSITION FROM ITS GPS: " + ("ON" if self.pos_btn.isChecked() else "OFF"))
        self.clock_btn.setText("STATION CLOCK FROM ITS GPS: " + ("ON" if self.clock_btn.isChecked() else "OFF"))

    def _tlm(self, tlm) -> None:
        rows = self.tlm_rows
        if tlm is None:
            rows["gps"].setText("No telemetry from the controller yet.")
            for key in ("time", "heading", "battery", "faults"):
                rows[key].setText("")
            self.hdg_btn.setEnabled(False)
            return
        dec = self.ctx.declination(tlm)
        rows["gps"].setText(rotor_tlm.gps_text(tlm))
        off = tlm.clock_offset
        rows["time"].setText(rotor_tlm.time_text(tlm) + (
            f"   (this computer's clock is {off:+.2f} s off it)" if off is not None else ""))
        rows["heading"].setText(rotor_tlm.heading_text(tlm, dec))
        rows["battery"].setText(rotor_tlm.battery_text(tlm))
        wrong = rotor_tlm.fault_text(tlm)
        rows["faults"].setText(("Wrong: " + wrong) if wrong else "Nothing is wrong.")
        colour = self.ctx.colors.get("tx" if tlm.faults else ("accent" if tlm.warn else "ok"), "")
        rows["faults"].setStyleSheet(f"color: {colour};" if colour else "")
        self.hdg_btn.setEnabled(bool(tlm.imu_ok and tlm.heading is not None) and not self.rotor.pass_active)

    def _gps_position(self, on: bool) -> None:
        self.ctx.settings.set("rotor_gps_position", bool(on))
        self._source_words()
        self.result.setText("The station's position (grid square, map, forms) now follows the rotator's GPS."
                            if on else "The rotator's GPS no longer sets the station's position.")
        if on:
            self.ctx.time.feed_rotator(self.rotor.tlm)

    def _gps_clock(self, on: bool) -> None:
        if on:
            self.ctx.time.use_rotator()
            self.result.setText("The station clock now follows the rotator's GPS (SETUP > TIME shows it). Over "
                                "Bluetooth or WiFi it is good to a few hundredths of a second; over the USB "
                                "cable allow a tenth.")
        else:
            self.ctx.time.use_system()
            self.result.setText("The station clock is back on the computer's own clock (SETUP > TIME has the "
                                "other sources).")
        self._source_words()

    def _north_from_heading(self) -> None:
        tlm = self.rotor.tlm
        if tlm is None or not tlm.imu_ok or tlm.heading is None:
            self.result.setText("The heading sensor is not answering.")
            return
        dec = self.ctx.declination(tlm)
        if dec is None:
            self.result.setText("Hertzmes does not know where the station is (no GPS fix and no grid square), "
                                "so it cannot work out true north from a magnetic heading.")
            return
        true = (tlm.heading + dec) % 360.0
        text = self.NORTH_HDG.format(mag=tlm.heading, true=true, dec=dec,
                                     acc=rotor_tlm.IMU_ACCURACY.get(tlm.imu_acc, "?"))
        if confirm(self, text, "USE IT", danger=False, title="TRUE NORTH FROM THE HEADING SENSOR?", width=580):
            self.ctx.set("rotor_north", round(true, 1))
            self.result.setText(f"True-north correction set to {true:.1f}°. ROTOR > FIND DIRECTION > SET TRUE NORTH "
                                "changes it; setting rotor_north to 0 takes it away.")

    def _show_scan(self, text: str) -> None:
        dlg = QDialog(self, Qt.Dialog | Qt.FramelessWindowHint)
        dlg.setWindowModality(Qt.WindowModal)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("SENSOR SCAN: WHAT THE CONTROLLER FINDS ON ITS OWN BOARD", "caption"))
        lines = QListWidget()
        lines.setObjectName("decodes")
        lines.setWordWrap(True)
        touch_scroll(lines)
        for line in text.splitlines():
            lines.addItem(QListWidgetItem(line))
        lines.setMinimumHeight(260)
        lay.addWidget(lines, 1)
        note = label("Each I2C line lists the addresses that answered: 06 is an angle sensor, 4A or 4B the heading "
                     "sensor, 40 the battery monitor.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addWidget(button("CLOSE", "primary", on_click=dlg.accept))
        dlg.setMinimumWidth(min(760, self.width()))
        dlg.exec()

    def _pass(self, active: bool) -> None:
        self._enable()
        if active:
            self.result.setText("These are switched off while a satellite pass is being tracked.")

    def _connection(self, on: bool) -> None:
        if not on and not self._updating:        # an update ends with the link dropping: stay to say so
            self.reject()

    def _enable(self) -> None:
        free = not self.rotor.pass_active and not self._measuring and not self._updating
        for b in (*self.tools, *self.setup_tools, *self.settings_tools, *self.net_tools):
            b.setEnabled(free)
        self.loader_btn.setEnabled(free and self._image_ok)
        self.update_btn.setEnabled(free and self._can_update)
        for b in self.jog_only:
            b.setEnabled(free and self.rotor.can_jog)
        self.apply_scale.setEnabled(free and self._pending_scale is not None)

    def _closing(self, _result) -> None:
        if self._jogged and self.rotor.connected:
            self.rotor.tool("jog_stop", "")
        self.rotor.set_status_interval(5.0)

    def reject(self) -> None:                    # Esc must not abandon an update that is being sent
        if not self._updating:
            super().reject()

    def accept(self) -> None:
        if self._updating:
            self.rotor.fw_cancel = True          # CLOSE during an update asks for it to be abandoned
            self.result.setText("Stopping the update...")
            return
        super().accept()

    # ---- OPERATE ------------------------------------------------------------------------------------
    def _run(self, name: str, arg=None) -> None:
        self.result.setText("Sent. Waiting for the controller...")
        self.rotor.tool(name, arg)

    def _north(self) -> None:
        text = self.bearing.text().strip()
        if not text.isdigit() or not 0 <= int(text) <= 359:
            self.result.setText("The bearing is a whole number from 0 to 359.")
            return
        if confirm(self, self.NORTH.format(bearing=int(text)), "SET NORTH", title="SET NORTH?", width=520):
            self._run("set_north", int(text))

    def _level(self) -> None:
        if confirm(self, self.LEVEL, "SET LEVEL", title="SET LEVEL?", width=520):
            self._run("set_level")

    def _done(self, name: str, ok: bool, reply: str) -> None:
        if name == "measure":                    # only reported here when it could not be done
            self._measuring = False
            self._enable()
        if name == "scan":
            self.result.setText("Sensor scan done." if ok else f"Controller: {reply}")
            if ok:
                self._show_scan(reply)
            return
        self.result.setText(f"Controller: {reply}")
        if ok and name == "set_param" and "enc_check=" in reply:
            self.result.setText(f"Controller: {reply}. Calibration was cleared: do SET NORTH and SET LEVEL.")
        if ok and name in ("wifi_off", "wifi_own", "wifi_join", "bluetooth"):
            self.wifi_pass.clear()
            self.result.setText("Stored in the controller. It takes effect when the controller restarts: "
                                "RESTART TO APPLY. If this link is the one being changed, it will drop.")
        if name == "fw_update":
            self._updating = False
            self.fw_bar.setValue(1000 if ok else 0)
            self.result.setText(reply)
            if ok:
                self.ctx.info(reply)
            if not self.rotor.connected:
                self.state.setText("Not connected.")
                for b in (*self.tools, *self.setup_tools, *self.settings_tools, *self.net_tools,
                          *self.jog_only, self.loader_btn, self.update_btn, self.apply_scale):
                    b.setEnabled(False)
                return
            self._show_firmware()
            self._enable()
        if ok and name == "set_param" and reply.split("=")[0].endswith(("_edir",)):
            self.result.setText(f"Controller: {reply}. An encoder now reads the other way: do SET NORTH "
                                "(azimuth) or SET LEVEL (elevation) again.")

    # ---- SET UP -------------------------------------------------------------------------------------
    def _jog(self, axis: str, direction: int) -> None:
        self._jogged = True
        self.rotor.tool("jog", (axis, direction))

    def _jog_stop(self, axis: str) -> None:
        self.rotor.tool("jog_stop", axis)

    def _measure(self, axis: str) -> None:
        name, way = ("azimuth", "clockwise (seen from above)") if axis == "az" else ("elevation", "upwards")
        if not confirm(self, self.MEASURE.format(name=name, way=way), "START", title=f"MEASURE {name.upper()}?",
                       width=540):
            return
        self._measuring, self._pending_scale = True, None
        self._enable()
        self.result.setText(f"Measuring {name}: turning slowly for about four seconds...")
        self.rotor.tool("measure", axis)

    def _measured(self, m: dict) -> None:
        self._measuring = False
        off = abs(m["spd_suggested"] / m["spd_now"] - 1.0) if m["spd_now"] else 0.0
        self._pending_scale = (m["axis"], m["spd_suggested"]) if not m["problem"] and off > 0.03 else None
        self._enable()
        self.result.setText(openrotator.describe_measure(m))

    def _apply_scale(self) -> None:
        if self._pending_scale:
            axis, value = self._pending_scale
            self._pending_scale = None
            self._run("set_param", (f"{axis}_spd", round(value, 4)))
            self._enable()

    def _flip(self, name: str) -> None:
        if name not in self.params:
            self.result.setText("The controller's settings have not been read yet. Try again in a moment.")
            return
        self._run("set_param", (name, -1.0 if self.params[name] >= 0 else 1.0))

    def _encoders(self) -> None:
        if "enc_check" not in self.params:
            self.result.setText("This controller's firmware has no encoder switch (it came with 1.1.1). "
                                "Load the included firmware from the FIRMWARE tab.")
            return
        if self.params["enc_check"] == 1:
            if confirm(self, self.NO_ENCODERS, "IGNORE ENCODERS", title="IGNORE THE ENCODERS?", width=560):
                self._run("set_param", ("enc_check", 0.0))
        else:                                    # ignored, or one axis only (set on the SETTINGS tab): back to both
            self._run("set_param", ("enc_check", 1.0))

    def _sensors(self) -> None:
        SensorsDialog(self, self.ctx).exec()

    def _bench_limits(self) -> None:
        if confirm(self, self.BENCH, "SET BENCH LIMITS", danger=False, title="BENCH LIMITS?", width=560):
            self._run("apply", openrotator.BENCH_LIMITS)

    def _bench(self) -> None:
        if "batt_min" not in self.params:
            return
        self._run("set_param", ("batt_min", 10.0 if self.params["batt_min"] <= 0 else 0.0))

    # ---- SETTINGS -------------------------------------------------------------------------------------
    def _params(self, params: dict) -> None:
        self.params = dict(params)
        self._show_params()

    def _show_params(self) -> None:
        p = self.params
        keep = self.plist.currentItem().data(Qt.UserRole) if self.plist.currentItem() else None
        self.plist.blockSignals(True)
        self.plist.clear()
        for name in p:                            # in the controller's own order
            words = openrotator.PARAM_WORDS.get(name)
            if words:
                item = QListWidgetItem(f"{name} = {self._shown(name)}      {words}")
                item.setData(Qt.UserRole, name)
                self.plist.addItem(item)
                if name == keep:
                    self.plist.setCurrentItem(item)
        self.plist.blockSignals(False)
        for name, b in self.flip_btns.items():
            arrow = "" if name not in p else ("  (+)" if p[name] >= 0 else "  (−)")
            b.setText(b.text().split("  ")[0] + arrow)
        if "batt_min" in p:
            self.bench.setText("BATTERY CHECK: OFF" if p["batt_min"] <= 0 else f"BATTERY CHECK: {p['batt_min']:g} V")
        else:
            self.bench.setText("BATTERY CHECK")
        mode = int(p["enc_check"]) if "enc_check" in p else 1
        self.enc_btn.setText("ENCODERS: " + openrotator.ENC_CHECK_WORDS.get(mode, "USED"))
        kind = "danger" if mode != 1 else ""
        if self.enc_btn.property("kind") != kind:
            self.enc_btn.setProperty("kind", kind)
            restyle(self.enc_btn)
        small = "az_min" in p and p["az_max"] - p["az_min"] < 360
        self.bench_limits.setText("BENCH LIMITS (ON)" if small else "BENCH LIMITS")
        if p.get("stall_deg", 0) >= openrotator.STALL_OFF_ABOVE:
            self.result.setText(f"WARNING: stall detection is effectively off (stall_deg = {p['stall_deg']:g}). "
                                "Set stall_deg back to 4 on the SETTINGS tab.")

    def _shown(self, name: str) -> str:
        """A setting's value as the operator reads and types it: a colour as #RRGGBB."""
        value = self.params.get(name, 0)
        if name in openrotator.COLOUR_PARAMS:
            return f"#{int(round(value)) & 0xFFFFFF:06X}"
        return f"{value:g}"

    def _param_selected(self, item, _old=None) -> None:
        if item is not None:
            self.value.setText(self._shown(item.data(Qt.UserRole)))

    def _set_value(self) -> None:
        item = self.plist.currentItem()
        if item is None:
            self.result.setText("Tap a setting first.")
            return
        name, text = item.data(Qt.UserRole), self.value.text().strip()
        try:
            if name in openrotator.COLOUR_PARAMS:
                digits = text.lstrip("#")
                if digits.lower().startswith("0x"):
                    digits = digits[2:]
                if len(digits) != 6:
                    raise ValueError
                value = float(int(digits, 16))
            else:
                value = float(text)
        except ValueError:
            self.result.setText("A colour is six hex digits, red green blue: #FF8000 is amber."
                                if name in openrotator.COLOUR_PARAMS else "The value has to be a number.")
            return
        self._run("set_param", (name, value))

    def _defaults(self) -> None:
        if confirm(self, self.DEFAULTS, "RESET EVERYTHING", title="FACTORY DEFAULTS?", width=520):
            self._run("defaults")

    # ---- NETWORK -----------------------------------------------------------------------------------------
    def _net(self, net: dict) -> None:
        self.net = dict(net)
        self._show_net()

    def _show_net(self) -> None:
        net = self.net
        self.net_info.setText(openrotator.describe_net(net))
        self.bt_btn.setText("BLUETOOTH" if net.get("bt") is None
                            else ("BLUETOOTH: ON" if net["bt"] else "BLUETOOTH: OFF"))
        address = openrotator.net_address(net)
        self.use_addr.setEnabled(bool(address))
        self.use_addr.setText(f"USE {address} FOR THE WIFI LINK" if address else "USE THIS ADDRESS FOR THE WIFI LINK")

    def _join(self) -> None:
        ssid, password = self.ssid.text().strip(), self.wifi_pass.text()
        if not ssid:
            self.result.setText("Type the router's network name first.")
            return
        if password and len(password) < 8:
            self.result.setText("A WiFi password has 8 to 63 characters. Leave it empty only for an open network.")
            return
        if confirm(self, self.JOIN.format(ssid=ssid), "JOIN", danger=False, title="JOIN THIS ROUTER?", width=560):
            self._run("wifi_join", (ssid, password))

    def _own(self) -> None:
        password = self.wifi_pass.text()
        if password and len(password) < 8:
            self.result.setText("A password for the controller's own network has 8 to 63 characters. Leave it "
                                "empty to keep the one it has.")
            return
        self._run("wifi_own", password)

    def _bluetooth(self) -> None:
        if self.net.get("bt") is None:
            self.rotor.tool("net")
            return
        self._run("bluetooth", not self.net["bt"])

    def _use_address(self) -> None:
        address = openrotator.net_address(self.net)
        if not address:
            return
        cfg = dict(self.ctx.settings.get("rotor"))
        cfg["or_host_wifi"] = address
        self.ctx.set("rotor", cfg)
        from .pages_setup import RotorTab

        win = self.parent().window() if self.parent() else None
        for tab in (win.findChildren(RotorTab) if win else []):
            tab.set_wifi_host(address)
        self.result.setText(f"Stored: the WiFi link in SETUP > ROTATOR now uses {address}. Choose WiFi there and "
                            "CONNECT once this computer and the controller are on the same network.")

    # ---- FIRMWARE ----------------------------------------------------------------------------------------
    _image_ok = False
    _can_update = False

    def _show_firmware(self) -> None:
        running = _version_text(self.rotor.version)
        bundled = openrotator.bundled_version(board=self.board)
        lines = [f"This controller is running OpenRotator {running}"
                 + (f" ({openrotator.BOARD_NAMES[self.board]})." if self.board >= 2 else ".")]
        self._can_update = False
        try:
            image = fwloader.load_image(family=self.board)      # this board's own firmware, never the other's
            if image.family != self.board:
                raise fwloader.LoaderError("The ready-built firmware found is for the other board.")
            lines.append(f"Hertzmes includes a ready-built OpenRotator {image.version} for the {image.chip} "
                         "DevKit, which the FIRMWARE LOADER can write over the USB cable. Nothing is downloaded.")
            if image.links:
                lines.append(f"Links in that build: {image.links}.")
            if openrotator.version_older(self.rotor.version, image.version):
                lines.append("The controller's firmware is OLDER than the one included.")
            if not image.over_link:
                lines.append("The included build cannot be sent over a link.")
            elif openrotator.version_older(self.rotor.version, openrotator.LINK_UPDATE_FROM):
                lines.append(f"UPDATE OVER THIS LINK needs {openrotator.LINK_UPDATE_FROM} or later in the "
                             "controller: load it once over the USB cable.")
            else:
                lines.append("UPDATE OVER THIS LINK sends it over the present connection (Bluetooth, WiFi or "
                             "USB): no cable to fetch, no BOOT button.")
                self._can_update = True
            self._image_ok = True
        except fwloader.LoaderError as e:
            lines.append(str(e))
            self._image_ok = False
        self.loader_btn.setEnabled(self._image_ok)
        self.update_btn.setEnabled(self._can_update and not self._updating)
        if bundled:
            lines.append(f"Source (version {bundled}): {openrotator.firmware_path(self.board)}")
        self.fw_info.setText("\n".join(lines))

    def _update(self) -> None:
        try:
            image = fwloader.load_image(family=self.board)
        except fwloader.LoaderError as e:
            self.result.setText(str(e))
            return
        if self.rotor.pass_active:
            self.result.setText("Not while a satellite pass is being tracked.")
            return
        if not confirm(self, self.UPDATE.format(version=image.version), "SEND FIRMWARE", title="UPDATE THE FIRMWARE?",
                       width=560):
            return
        self._updating = True
        self._enable()
        self.fw_bar.setValue(0)
        self.result.setText("Starting the update...")
        self.rotor.tool("fw_update")

    def _fw_progress(self, fraction: float, text: str) -> None:
        if fraction >= 0:
            self.fw_bar.setValue(int(fraction * 1000))
        if text:
            self.result.setText(text + "   (CLOSE stops it.)")

    def _loader(self) -> None:
        cfg = self.ctx.settings.get("rotor")
        port = cfg.get("or_port_usb", "") if cfg.get("or_link") == "usb" else ""
        self.accept()                            # the loader needs the port this window's link is using
        FirmwareLoader(self.parent(), self.ctx, port, board=self.board).exec()


class SensorsDialog(QDialog):
    """What each angle sensor says about its magnet, live, for placing the magnets: a verdict
    in a word, the numbers behind it, and (once the axis has been turned a whole turn) whether
    the magnet is centred. Jog buttons are here so the axis can be turned while watching."""

    EVERY_MS = 400
    COLOURS = {"good": "ok", "warn": "accent", "bad": "tx"}        # names in the theme

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        rotor = self.rotor = ctx.rotor
        self.watch = {"az": openrotator.EncWatch(), "el": openrotator.EncWatch()}
        self.last: dict = {}
        self._jogged = False
        self._waiting = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("ANGLE SENSORS", "caption"))
        self.rows = {}
        for axis in ("az", "el"):
            word = label("...", "status")
            word.setMinimumWidth(150)
            numbers = label("", "note")
            numbers.setWordWrap(True)
            numbers.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            gain = QProgressBar()
            gain.setRange(0, openrotator.ENC_GAIN_MAX)
            gain.setTextVisible(False)
            gain.setFixedHeight(12)
            advice = label("", "note")
            advice.setWordWrap(True)
            advice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            centre = label("", "note")
            centre.setWordWrap(True)
            centre.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            head = QHBoxLayout()
            head.setSpacing(8)
            head.addWidget(label(openrotator.AXIS_NAMES[axis], "caption"))
            head.addWidget(word)
            head.addWidget(numbers, 1)
            lay.addLayout(head)
            lay.addWidget(gain)
            lay.addWidget(advice)
            lay.addWidget(centre)
            self.rows[axis] = {"word": word, "numbers": numbers, "gain": gain, "advice": advice, "centre": centre}
        self.note = label("", "note")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(self.note)
        lay.addStretch(1)
        jog = QHBoxLayout()
        jog.setSpacing(6)
        self.jog_btns = {}
        for text, axis, direction in (("◄ AZ LEFT", "az", -1), ("AZ RIGHT ►", "az", 1),
                                      ("▼ EL DOWN", "el", -1), ("EL UP ▲", "el", 1)):
            b = button(text)
            b.pressed.connect(lambda a=axis, d=direction: self._jog(a, d))
            b.released.connect(lambda a=axis: rotor.tool("jog_stop", a))
            b.setEnabled(rotor.can_jog and not rotor.pass_active)
            self.jog_btns[(axis, direction)] = b
            jog.addWidget(b, 1)
        lay.addLayout(jog)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.again_btn = button("START OVER", on_click=self._again)
        row.addWidget(self.again_btn, 1)
        row.addWidget(button("CLOSE", "primary", on_click=self.accept), 1)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(760, win.width() - 40) if win else 760)

        self.timer = QTimer(self)
        self.timer.setInterval(self.EVERY_MS)
        self.timer.timeout.connect(self._ask)
        rotor.encChanged.connect(self._reading)
        rotor.connectionChanged.connect(self._connection)
        self.finished.connect(self._closing)
        self.usable = not openrotator.version_older(rotor.version, openrotator.SENSORS_FROM)
        if self.usable:
            self.note.setText("Aim for GOOD on both, with a gain bar near the middle and a field strength that "
                              "hardly changes while the axis goes round. The jog buttons turn an axis slowly "
                              "while they are held"
                              + ("." if rotor.can_jog else " (on the USB or Bluetooth link only)."))
            self.timer.start()
            self._ask()
        else:
            self.note.setText(f"This controller's firmware ({_version_text(rotor.version)}) cannot report on its "
                              f"sensors: that came with {openrotator.SENSORS_FROM}. Load the included firmware "
                              "from the FIRMWARE tab.")
            for row_ in self.rows.values():
                row_["word"].setText("NOT AVAILABLE")

    def _ask(self) -> None:
        if not self._waiting and self.rotor.connected:
            self._waiting = True
            self.rotor.tool("enc")

    def _reading(self, enc: dict) -> None:
        self._waiting = False
        if "error" in enc:
            self.note.setText(enc["error"][:1].upper() + enc["error"][1:] + ".")
            return
        self.last = enc
        for axis, row in self.rows.items():
            reading = enc.get(axis, {})
            self.watch[axis].add(reading)
            word, kind, advice = openrotator.enc_verdict(reading)
            row["word"].setText(word)
            colour = self.ctx.colors.get(self.COLOURS[kind], "")
            row["word"].setStyleSheet(f"color: {colour}; font-weight: 700; font-size: 15px;" if colour else "")
            row["numbers"].setText(openrotator.describe_enc(reading))
            row["gain"].setValue(reading.get("gain", 0) if reading.get("ok") else 0)
            row["advice"].setText(advice)
            row["centre"].setText(self.watch[axis].text())

    def _again(self) -> None:
        for w in self.watch.values():
            w.reset()
        for row in self.rows.values():
            row["centre"].setText("No reading yet.")

    def _jog(self, axis: str, direction: int) -> None:
        self._jogged = True
        self.rotor.tool("jog", (axis, direction))

    def _connection(self, on: bool) -> None:
        if not on:
            self.reject()

    def _closing(self, _result) -> None:
        self.timer.stop()
        if self._jogged and self.rotor.connected:
            self.rotor.tool("jog_stop", "")
        try:
            self.rotor.encChanged.disconnect(self._reading)
            self.rotor.connectionChanged.disconnect(self._connection)
        except (RuntimeError, TypeError):
            pass


class FirmwareLoader(QDialog):
    """Write the OpenRotator firmware that ships with Hertzmes to an ESP32 over USB."""

    _step = Signal(str)
    _progress = Signal(float)
    _boot = Signal(bool)
    _log = Signal(str)
    _finished = Signal(bool, str)

    WRONG_BOARD = ("THE TWO BOARDS TAKE DIFFERENT FIRMWARE. The V1 build has AS5600 angle sensors and no carrier "
                   "board; the V2 carrier board has MT6701 sensors, GPS, a heading sensor and a battery monitor. "
                   "Firmware for the wrong one starts, but reads the wrong sensors on the wrong pins.")
    ABOUT = ("Loads OpenRotator {version} onto an ESP32 DevKit (ESP32-WROOM-32) through its USB cable. "
             "Nothing is downloaded: the firmware is part of Hertzmes. Use it for a new board, or to "
             "update a controller. If the board does not enter its loading mode by itself, you will be "
             "asked to hold its BOOT button for a few seconds.")
    ERASE = ("The controller's stored settings will be erased as well: calibration, motor and encoder "
             "directions, steps per degree, travel limits and WiFi settings. It will start as a "
             "factory-fresh controller and must be set up again.")

    def __init__(self, parent, ctx, port: str = "", backend_factory=None, board: int = 1):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self._backend_factory = backend_factory
        self._running = False
        self._cancel = False
        self.version = ""                        # what the controller reported after a successful load
        self.board = board if board in openrotator.BOARD_NAMES else 1
        self.image, about = self._image_for(self.board)
        self.board_pick = TouchCombo()
        for key, name in openrotator.BOARD_NAMES.items():
            self.board_pick.addItem(name.split(" (")[0].upper(), key)      # the short name: the box is narrow
        self.board_pick.select_data(self.board)
        self.board_pick.activated.connect(self._board_chosen)

        self.port = TouchCombo()
        self._fill_ports(port)
        self.keep = button("", checkable=True)
        self.keep.setChecked(True)
        self.keep.toggled.connect(self._keep_text)
        self._keep_text(True)
        self.status = label("", "status")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(54)
        self.status.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(14)
        self.detail = label("", "note")
        self.load_btn = button("LOAD FIRMWARE", "primary", on_click=self._start)
        self.load_btn.setEnabled(self.image is not None)
        self.close_btn = button("CLOSE", on_click=self._close)
        note = label(about, "note")
        note.setWordWrap(True)

        self.about = note
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addLayout(field("WHICH BOARD", self.board_pick), 3)
        top.addLayout(field("ITS USB PORT", self.port), 2)
        self.refresh_btn = button("REFRESH", on_click=lambda: self._fill_ports(self.port.currentData() or ""))
        top.addWidget(self.refresh_btn, 0, Qt.AlignBottom)
        top.addWidget(self.keep, 2, Qt.AlignBottom)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.load_btn, 2)
        row.addWidget(self.close_btn, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(label("OPEN ROTATOR FIRMWARE LOADER", "title"))
        lay.addWidget(note)
        lay.addLayout(top)
        lay.addWidget(self.status)
        lay.addWidget(self.bar)
        lay.addWidget(self.detail)
        lay.addLayout(row)
        win = parent.window() if parent else None
        self.setMinimumWidth(min(700, win.width() - 60) if win else 700)

        self._step.connect(self._on_step)
        self._progress.connect(lambda f: self.bar.setValue(int(f * 1000)))
        self._boot.connect(self._on_boot)
        self._log.connect(lambda text: self.detail.setText(text[:90]))
        self._finished.connect(self._on_finished)

    def _image_for(self, board: int):
        """(the ready-built firmware for that board or None, the words to show about it)."""
        try:
            image = fwloader.load_image(family=board)
            if image.family != board:
                raise fwloader.LoaderError("The ready-built firmware found is for the other board.")
        except fwloader.LoaderError as e:
            return None, str(e)
        about = self.ABOUT.format(version=image.version)
        about += f" FOR THE {openrotator.BOARD_NAMES[board].upper()}."
        if image.links:
            about += f" This build: {image.links}."
        return image, about

    def _board_chosen(self, _index=None) -> None:
        if self._running:
            return
        self.board = self.board_pick.currentData() or 1
        self.image, about = self._image_for(self.board)
        self.about.setText(about)
        self.load_btn.setEnabled(self.image is not None)
        self.status.setText(self.WRONG_BOARD)

    def _fill_ports(self, current: str) -> None:
        self.port.clear()
        for device, description in fwloader.serial_ports():
            self.port.addItem(f"{device}  {description}"[:46], device)
        if current and self.port.findData(current) < 0:
            self.port.addItem(f"{current}  (not present)", current)
        if current:
            self.port.select_data(current)

    def _keep_text(self, on: bool) -> None:
        self.keep.setText("KEEP CONTROLLER SETTINGS" if on else "ERASE CONTROLLER SETTINGS")
        kind = "" if on else "danger"
        if self.keep.property("kind") != kind:
            self.keep.setProperty("kind", kind)
            restyle(self.keep)

    def _start(self) -> None:
        port = self.port.currentData() or ""
        if not port:
            self.status.setText("Choose the COM port the controller's USB cable is on.")
            return
        keep = self.keep.isChecked()
        if not keep and not confirm(self, self.ERASE, "ERASE AND LOAD", title="ERASE SETTINGS?", width=520):
            return
        self._running, self._cancel = True, False
        self._lock(True)
        self.bar.setValue(0)
        self.detail.setText("")
        delay = 0
        if self.ctx.rotor.connected:             # the rotator link may be holding this very port
            self.status.setText("Disconnecting the rotator link...")
            self.ctx.rotor.disconnect_rotor()
            delay = 900
        QTimer.singleShot(delay, lambda: threading.Thread(
            target=self._work, args=(port, keep), name="firmware-loader", daemon=True).start())

    def _work(self, port: str, keep: bool) -> None:
        dialog = self

        class Rep(fwloader.Reporter):
            def step(self, text):
                dialog._step.emit(text)

            def progress(self, fraction):
                dialog._progress.emit(float(fraction))

            def need_boot(self, on):
                dialog._boot.emit(bool(on))

            def log(self, text):
                dialog._log.emit(str(text))

        try:
            backend = self._backend_factory() if self._backend_factory else None
            version = fwloader.flash(port, self.image, keep, Rep(), backend=backend, cancelled=lambda: self._cancel)
            self._finished.emit(True, version)
        except fwloader.LoaderError as e:
            self._finished.emit(False, str(e))
        except Exception as e:                   # never leave the window stuck on "working"
            self._finished.emit(False, f"The loader failed unexpectedly: {e!r}")

    def _lock(self, busy: bool) -> None:
        for w in (self.port, self.keep, self.load_btn, self.refresh_btn):
            w.setEnabled(not busy and (w is not self.load_btn or self.image is not None))
        self.close_btn.setText("CANCEL" if busy else "CLOSE")
        self.load_btn.setText("LOADING..." if busy else "LOAD FIRMWARE")

    def _on_step(self, text: str) -> None:
        self.status.setText(text)
        # once the board is being written there is nothing safe to cancel
        self.close_btn.setEnabled(not self._running or text.startswith(("Looking", "HOLD")))

    def _on_boot(self, on: bool) -> None:
        kind = "title" if on else "status"
        if self.status.property("kind") != kind:
            self.status.setProperty("kind", kind)
            restyle(self.status)

    def _on_finished(self, ok: bool, text: str) -> None:
        self._running = False
        self._on_boot(False)
        self._lock(False)
        self.close_btn.setEnabled(True)
        if ok:
            self.version = text
            self.bar.setValue(1000)
            self.status.setText(f"Done. The controller is running {text}. Close this window and press "
                                "CONNECT in SETUP > ROTATOR.")
            self.ctx.info(f"Firmware loaded: {text}.")
        else:
            self.status.setText(text)
            self.ctx.error(text)

    def _close(self) -> None:
        if self._running:
            self._cancel = True                  # takes effect while it is still waiting for the board
            self.status.setText("Cancelling...")
            return
        self.accept()

    def reject(self) -> None:                    # Esc must not abandon a write in progress
        if not self._running:
            super().reject()
