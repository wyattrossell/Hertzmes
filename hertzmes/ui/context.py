"""Shared application state handed to every page."""

from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from .. import dxcc, secure, timesync, tracker, wsjtx
from ..audio import AudioEngine
from ..config import Settings
from ..geo import grid_to_latlon
from ..logbook import Logbook, Qso
from ..prop import HeardLog
from ..rig.manager import RigManager
from ..rig.presets import PresetStore
from ..rotor import RotorManager
from ..sat import Observer
from ..secretstore import SecretStore
from ..secure import KeyStore
from . import theme
from .logging_ui import LogCoordinator
from .time_ui import TimeManager


class Ctx(QObject):
    notify = Signal(str, str)          # text, "info" | "error"
    presetsChanged = Signal()
    settingsChanged = Signal(str)      # key
    protectionChanged = Signal()

    def __init__(self):
        super().__init__()
        self.settings = Settings()
        self.presets = PresetStore()
        self.rig = RigManager(self.settings.get("tx_timeout_s"))
        self.rotor = RotorManager()
        self.log = Logbook()
        self.keystore = KeyStore()
        self.secrets = SecretStore()         # passwords and API keys for online logbooks
        self.logger = LogCoordinator(self)
        self.time = TimeManager(self)
        self.audio = AudioEngine()
        self.heard = HeardLog()              # every station decoded, for the PROP and GRID maps
        for q in self.log.entries():         # a station worked before is placed by its logged locator
            self.heard.learn(q.call, q.grid)
        self.heard_me = HeardLog()           # stations that reported hearing this one (PSK Reporter)
        self.wsjtx = wsjtx.Listener()        # what WSJT-X is decoding (started by apply_wsjtx)
        self.wsjtx.heard.connect(self._wsjtx_heard)
        self.wsjtx.logged.connect(self._wsjtx_logged)
        # what the log already holds, and which stations heard are worth an alert
        self.worked = tracker.Worked(dxcc.load())
        self.alerts = tracker.Alerts(self.worked)
        self._alert_queue: list = []
        self._alert_timer = QTimer(self)
        self._alert_timer.setSingleShot(True)
        self._alert_timer.setInterval(1500)  # a slot's decodes arrive together: one banner for them all
        self._alert_timer.timeout.connect(self._tell_alerts)
        self.logger.changed.connect(self.reload_worked)
        self.reload_worked()
        self.apply_alerts()
        self.heard.listeners.append(self._station_heard)
        self.audio.error.connect(self.error)
        # Transmit protection is never restored from disk: every session starts in CLEAR.
        self.protect = "clear"         # "clear" | "sign" | "encrypt"
        self.protect_key = ""
        self.colors = theme.colors(self.settings.get("theme"))
        self.rig.error.connect(self.error)
        self.rotor.error.connect(self.error)
        self.rotor.info.connect(self.info)

    def info(self, text: str) -> None:
        self.notify.emit(text, "info")

    def error(self, text: str) -> None:
        self.notify.emit(text, "error")

    def set(self, key: str, value) -> None:
        self.settings.set(key, value)
        if key == "theme":
            self.colors = theme.colors(value)
        elif key == "tx_timeout_s":
            self.rig.tx_timeout_s = value
        self.settingsChanged.emit(key)

    # ---- stations heard by WSJT-X ------------------------------------------------
    def _wsjtx_heard(self, h) -> None:       # arrives here on the GUI thread
        self.heard.add(h.call, h.grid, h.snr, h.freq, h.mode, timesync.now(), "WSJT-X")

    def _wsjtx_logged(self, q) -> None:
        """A contact saved in WSJT-X is offered for this log too, through the usual popup."""
        if self.settings.get("wsjtx_log"):
            self.logger.propose(Qso(q.call, int(q.freq), q.mode, q.sent, q.rcvd, q.grid, q.name, q.comments,
                                    int(q.ts or timesync.now())), "LOGGED IN WSJT-X: CHECK AND SAVE")

    # ---- what is in the log, and alerts ------------------------------------------------
    def reload_worked(self) -> None:
        self.worked.load(self.log.entries())

    def apply_alerts(self) -> None:
        s = self.settings
        self.alerts.new_grid = bool(s.get("grid_alert_grid"))
        self.alerts.new_dxcc = bool(s.get("grid_alert_dxcc"))
        self.alerts.set_watch(s.get("grid_watch") or "")

    def _station_heard(self, spot) -> None:
        due = self.alerts.check(spot, timesync.now())
        if due:
            self._alert_queue.extend(due)
            if not self._alert_timer.isActive():
                self._alert_timer.start()

    def _tell_alerts(self) -> None:
        due, self._alert_queue = self._alert_queue, []
        if not due:
            return
        if self.settings.get("grid_alert_sound"):
            QApplication.beep()
        self.info(tracker.summarise(due))

    def apply_wsjtx(self) -> None:
        """Start or stop listening to WSJT-X as the settings say."""
        if self.settings.get("wsjtx_feed"):
            self.wsjtx.start(self.settings.get("wsjtx_addr") or wsjtx.DEFAULT_ADDRESS)
        else:
            self.wsjtx.stop()

    def observer(self) -> Observer | None:
        try:
            lat, lon = grid_to_latlon(self.settings.get("grid"))
        except ValueError:
            return None
        return Observer(lat, lon)

    # ---- transmit protection ---------------------------------------------------
    @property
    def secure_enabled(self) -> bool:
        """Secured messaging is an opt-in feature (SETUP > SECURITY)."""
        return bool(self.settings.get("secure_enabled"))

    def set_secure_enabled(self, on: bool) -> None:
        if not on:                     # switching the feature off drops everything it holds
            self.set_protection("clear")
            self.keystore.lock()
        self.set("secure_enabled", bool(on))

    def inspect(self, text: str):
        """Look for encrypted or signed traffic in received text (None when the feature is off)."""
        if not self.secure_enabled:
            return None
        return secure.inspect_line(self.keystore.keys, text)

    def set_protection(self, mode: str, key_name: str = "") -> None:
        if not self.secure_enabled:
            mode = "clear"
        if mode != "clear" and key_name not in self.keystore.keys:
            mode, key_name = "clear", ""
        if mode == "clear":
            key_name = ""
        if (mode, key_name) != (self.protect, self.protect_key):
            self.protect, self.protect_key = mode, key_name
            self.protectionChanged.emit()

    def protect_text(self, text: str) -> str:
        """Apply the armed protection to an outgoing message."""
        if self.protect == "clear" or not self.secure_enabled:
            return text
        key = self.keystore.keys.get(self.protect_key)
        if key is None:
            self.set_protection("clear")
            raise secure.SecureError("protection key is no longer loaded - nothing was sent")
        if self.protect == "encrypt":
            return secure.encrypt(key, text)
        return secure.sign(key, text)

    def shutdown(self) -> None:
        self.wsjtx.stop()
        self.time.shutdown()
        self.audio.stop()
        self.rig.shutdown()
        self.rotor.shutdown()
