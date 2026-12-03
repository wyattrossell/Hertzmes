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


def build_rig(preset: Preset) -> Rig:
    model = preset.model
    proto = model.protocol
    if proto == "sim":
        return SimRig()
    if proto == "sdr":
        return SdrRig()
    if proto == "hamlib":
        host, port = parse_hostport(preset.host, 4532)
        return HamlibRig(lambda: TcpTransport(host, port), model)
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
            return ManualRig(lambda: SerialTransport(port, 9600))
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
        return cls(lambda: SerialTransport(port, baud), model, preset.civ or model.civ)
    if proto == "yaesu":
        from .detect import CP2105, list_ports

        info = next((p for p in list_ports() if p.device == port), None)
        if info and (info.vid, info.pid) == CP2105 and info.interface == "1":
            raise RigError(f"{port} is the radio's keying port (\"Standard COM Port\"), not CAT: choose the "
                           "other USB serial port the radio provides, the \"Enhanced COM Port\"")
        return YaesuRig(lambda: SerialTransport(port, baud), model)
    if proto in ("kenwood", "elecraft", "qrplabs"):
        return KenwoodRig(lambda: SerialTransport(port, baud), model)
    if proto == "tmv71":
        return TmV71Rig(lambda: SerialTransport(port, baud), model)
    if proto == "yaesu_legacy":
        return YaesuLegacyRig(lambda: SerialTransport(port, baud, stopbits=2), model)
    raise RigError(f"unsupported protocol {proto}")
