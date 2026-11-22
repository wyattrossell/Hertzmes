"""Shared application state handed to every page."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from .. import secure
from ..audio import AudioEngine
from ..config import Settings
from ..geo import grid_to_latlon
from ..logbook import Logbook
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
        self.heard = HeardLog()              # stations decoded with a locator, for the PROP map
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
        self.time.shutdown()
        self.audio.stop()
        self.rig.shutdown()
        self.rotor.shutdown()
