"""Saved radio presets: one tap switches the whole station between radios."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .. import config
from ..sdr import IN as SDR_IN
from . import models
from .ascii_cat import KenwoodRig, YaesuRig
from .base import Rig, RigError
from .icom import IcomRig, XieguRig
from .kenwood_tmv71 import TmV71Rig
from .other import HamlibRig, ManualRig, SdrRig, SimRig
from .transport import SerialTransport, TcpTransport, parse_hostport
from .yaesu_legacy import YaesuLegacyRig

# "cm108" = a pin of the sound interface's own chip (a Digirig Lite: see cm108.py);
# "none" = VOX / radio-side keying
PTT_METHODS = ["cat", "rts", "dtr", "cm108", "none"]


@dataclass
class Preset:
    name: str
    model_id: str
    port: str = ""
    baud: int = 0
    civ: int = 0
    ptt: str = "cat"
    ptt_port: str = ""       # separate serial port for RTS/DTR keying; blank = CAT port
    port_serial: str = ""    # USB serial number, so the preset survives COM renumbering
    port_iface: str = ""     # which port of a several-in-one USB adapter (they share a serial number)
    host: str = "127.0.0.1:4532"
    audio_in: str = ""       # sound device carrying receive audio; blank = system default
    audio_out: str = ""      # sound device feeding transmit audio
    notes: str = ""          # the operator's reminders: settings on the radio itself the computer cannot make
    favorite: bool = False   # listed first and marked, in SETUP and on the RIG page
    connected: str = ""      # the day it last connected: a radio can be made a favourite once it has
    # For old and unusual radios (SETUP > RADIOS > ADVANCED). 0 or "" = the model's own, the usual.
    databits: int = 0        # 7 or 8
    parity: str = ""         # "N", "E", "O"
    stopbits: int = 0        # 1 or 2
    handshake: str = ""      # "rtscts", "xonxoff" ("" = none)
    dtr: str = ""            # "high": held on while connected (interfaces that take their power from it)
    rts: str = ""
    timeout_ms: int = 0      # how long to wait for the radio's answer
    pace_ms: int = 0         # a pause after each command sent
    hamlib_id: int = 0       # a Hamlib rig number to use (for "Hamlib, by its rig number")
    hamlib_args: str = ""    # extra words for rigctld's command line
    tx_level: int = 0        # this radio's own transmit sound level, percent; 0 = the general setting

    @property
    def model(self) -> models.RadioModel:
        return models.get(self.model_id)

    @property
    def rx_in(self) -> str:
        """Where receive audio comes from: a sound device's name, "" for the system default,
        or the SDR receiver (always, for a preset that is an SDR by itself)."""
        return SDR_IN if self.model.protocol == "sdr" else self.audio_in


def from_detection(det, name: str | None = None) -> Preset:
    p = Preset(name or det.label, det.model_id, baud=det.baud, civ=det.civ,
               port_serial=det.serial_number, port_iface=det.interface)
    if det.protocol == "hamlib":
        p.host = det.port
    else:
        p.port = det.port
    if not models.get(det.model_id).cat_ptt:
        p.ptt = "rts"
    return p


class PresetStore:
    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "presets.json"
        self.presets: list[Preset] = []
        known = {f.name for f in fields(Preset)}
        for d in config.load_json(self.path, []):
            try:
                p = Preset(**{k: v for k, v in d.items() if k in known})
                models.get(p.model_id)
                self.presets.append(p)
            except (TypeError, KeyError):
                continue
        if not self.presets:
            self.presets.append(Preset("SIMULATOR", "sim"))

    def save(self) -> None:
        config.save_json(self.path, [asdict(p) for p in self.presets])

    def names(self) -> list[str]:
        return [p.name for p in self.presets]

    def ordered(self) -> list[Preset]:
        """Favourites first, each group in the order the radios were added."""
        return [p for p in self.presets if p.favorite] + [p for p in self.presets if not p.favorite]

    def favorites(self) -> list[Preset]:
        return [p for p in self.presets if p.favorite]

    def mark_connected(self, name: str, day: str) -> bool:
        """Note that the radio connected today. True if that is new (it may now be a favourite)."""
        p = self.get(name)
        if p is None:
            return False
        first = not p.connected
        if p.connected != day:
            p.connected = day
            self.save()
        return first

    def set_favorite(self, name: str, on: bool) -> bool:
        """Make a radio a favourite, or not. Refused (False) for one that has never connected."""
        p = self.get(name)
        if p is None or (on and not p.connected):
            return False
        if p.favorite != bool(on):
            p.favorite = bool(on)
            self.save()
        return True

    def set_tx_level(self, name: str, percent: int) -> bool:
        """Keep this radio's own transmit sound level. False when there is no such radio."""
        p = self.get(name)
        if p is None:
            return False
        if p.tx_level != int(percent):
            p.tx_level = int(percent)
            self.save()
        return True

    def get(self, name: str) -> Preset | None:
        return next((p for p in self.presets if p.name == name), None)

    def put(self, preset: Preset, replace: str | None = None) -> None:
        """Add preset, or overwrite the one called `replace` (or with the same name)."""
        target = replace or preset.name
        for i, p in enumerate(self.presets):
            if p.name == target:
                self.presets[i] = preset
                break
        else:
            self.presets.append(preset)
        self.save()

    def delete(self, name: str) -> None:
        self.presets = [p for p in self.presets if p.name != name]
        self.save()


def resolve_port(preset: Preset, ports=None) -> str:
    """The preset's port, following the USB adapter if Windows renumbered it."""
    if not preset.port_serial:
        return preset.port
    if ports is None:
        from .detect import list_ports
        ports = list_ports()
    same = [p for p in ports if p.serial_number == preset.port_serial]
    if preset.port_iface:
        # a radio that is two ports in one (CAT and something else): only the same one will do
        same = [p for p in same if p.interface == preset.port_iface]
    matches = [p.device for p in same]
    if not matches or preset.port in matches:
        return preset.port
    return matches[0]


def serial_port(preset: Preset, port: str, default_stop: int = 1) -> SerialTransport:
    """The radio's serial port, opened the way the preset (or else its model) says."""
    model = preset.model
    return SerialTransport(port, preset.baud or model.baud or 9600,
                           stopbits=preset.stopbits or model.stopbits or default_stop,
                           bytesize=preset.databits or 8, parity=preset.parity or "N", handshake=preset.handshake,
                           # a line that keys the transmitter is never held on
                           dtr=preset.dtr == "high" and not (preset.ptt == "dtr" and not preset.ptt_port),
                           rts=preset.rts == "high" and not (preset.ptt == "rts" and not preset.ptt_port),
                           pace=preset.pace_ms / 1000.0)


def build_rig(preset: Preset) -> Rig:
    rig = _build_rig(preset)
    if preset.timeout_ms and hasattr(rig, "reply_timeout"):
        rig.reply_timeout = max(0.1, preset.timeout_ms / 1000.0)
    return rig


def _build_rig(preset: Preset) -> Rig:
    model = preset.model
    proto = model.protocol
    if proto == "sim":
        return SimRig()
    if proto == "sdr":
        return SdrRig()
    if proto == "hamlib":
        number = preset.hamlib_id or model.hamlib_id
        if number in (0, models.HAMLIB_NET):     # a rigctld that somebody else started
            host, port = parse_hostport(preset.host, 4532)
            return HamlibRig(lambda: TcpTransport(host, port), model)
        if number < 0:
            raise RigError("Type the radio's Hamlib rig number under ADVANCED (rigctl -l lists them).")
        from . import hamlib_run                 # Hamlib's rigctld, started here for this radio

        port = resolve_port(preset)
        args = hamlib_run.arguments(number, preset, model, port)
        rig = HamlibRig(lambda: hamlib_run.start(args), model)
        rig.keys_line = hamlib_run.keys_for_us(preset, port)
        return rig
    if proto == "tmv71" and preset.port.strip().upper() == "SIM":
        from . import tmv71_sim              # the pretend radio (tests and screen checks)

        return TmV71Rig(lambda: tmv71_sim.shared_port(preset.baud or model.baud), model)
    port = resolve_port(preset)
    if proto == "manual":
        # the port is only a keying line; with PTT on a port of its own, or none (VOX), no
        # port is opened here at all
        if preset.ptt in ("rts", "dtr") and not preset.ptt_port:
            if not port:
                raise RigError("select the serial port whose RTS or DTR line keys this radio")
            return ManualRig(lambda: serial_port(preset, port))
        return ManualRig()
    if not port:
        raise RigError("no serial port selected for this preset")
    baud = preset.baud or model.baud
    if proto == "icom":
        if model.maker == "Xiegu":
            from .detect import CH342, list_ports

            info = next((p for p in list_ports() if p.device == port), None)
            if info and (info.vid, info.pid) == CH342 and info.interface == "0":
                raise RigError(f"{port} is the radio's system console, not CAT: choose the other "
                               "USB serial port the radio provides")
        cls = XieguRig if model.maker == "Xiegu" else IcomRig
        return cls(lambda: serial_port(preset, port), model, preset.civ or model.civ)
    if proto == "yaesu":
        from .detect import CP2105, list_ports

        info = next((p for p in list_ports() if p.device == port), None)
        if info and (info.vid, info.pid) == CP2105 and info.interface == "1":
            raise RigError(f"{port} is the radio's keying port (\"Standard COM Port\"), not CAT: choose the "
                           "other USB serial port the radio provides, the \"Enhanced COM Port\"")
        return YaesuRig(lambda: serial_port(preset, port), model)
    if proto in ("kenwood", "elecraft", "qrplabs"):
        return KenwoodRig(lambda: serial_port(preset, port), model)
    if proto == "tmv71":
        return TmV71Rig(lambda: serial_port(preset, port), model)
    if proto == "yaesu_legacy":
        return YaesuLegacyRig(lambda: serial_port(preset, port, default_stop=2), model)
    raise RigError(f"unsupported protocol {proto}")
