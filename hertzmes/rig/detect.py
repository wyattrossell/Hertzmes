"""Find radios by probing serial ports.

Each port is tried at the common CAT baud rates with three harmless read-only
queries: Yaesu 5-byte "read frequency", ASCII "ID;", and the CI-V "read
transceiver ID" broadcast. RTS/DTR are held low so a probe can never key a radio.
"""

from __future__ import annotations

import re
import socket
import threading
from dataclasses import dataclass
from typing import Callable

from . import models
from .base import RigError
from .icom import CTRL, END, PRE, frames
from .transport import SerialTransport, Transport
from .yaesu_legacy import MODES as LEGACY_MODES
from .yaesu_legacy import READ_FREQ, parse_freq_mode

BAUDS = [38400, 19200, 9600, 4800, 115200, 57600]
LEGACY_BAUDS = (38400, 9600, 4800)
TMV71_BAUDS = (57600, 38400, 19200, 9600)        # what the TM-V71A's menu 519 offers
WINDOW = 0.28


@dataclass
class PortInfo:
    device: str
    description: str = ""
    serial_number: str = ""
    vid: int = 0
    pid: int = 0
    interface: str = ""      # USB interface number, for adapters that are several ports in one ("0", "2")


@dataclass
class Detection:
    port: str
    protocol: str
    baud: int
    model_id: str
    label: str
    civ: int = 0
    description: str = ""
    serial_number: str = ""
    interface: str = ""


# The Xiegu X6100's USB socket is a WCH CH342: two serial ports in one. The second
# (interface 2) is CAT; the first (interface 0) is the radio's own system console, which
# takes whatever is sent to it as typing at a log-in prompt.
CH342 = (0x1A86, 0x55D2)
# A Yaesu's own USB socket (FT-891, FT-991A...) is a Silicon Labs CP2105: two serial ports with
# one serial number. The "Enhanced" one (interface 0) is CAT; the "Standard" one (interface 1)
# carries only the RTS / DTR lines the radio can be keyed by. Seen on an FT-891, 2026-12-02:
# the system gives interface 1 a location and interface 0 none, so the name is gone by too.
CP2105 = (0x10C4, 0xEA70)


def _interface(p) -> str:
    m = re.search(r":\w+\.(\d+)$", getattr(p, "location", None) or "")       # "1-2.4:x.2" -> "2"
    if m:
        return m.group(1)
    if (p.vid, p.pid) == CP2105:
        text = (p.description or "").lower()
        return "0" if "enhanced" in text else "1" if "standard" in text else ""
    return ""


def list_ports() -> list[PortInfo]:
    from serial.tools import list_ports as lp

    out = []
    for p in sorted(lp.comports(), key=lambda p: p.device):
        out.append(PortInfo(p.device, p.description or "", p.serial_number or "",
                            p.vid or 0, p.pid or 0, _interface(p)))
    return out


def _identify_ascii(code: str) -> tuple[str, str, str]:
    """ID code -> (protocol, model_id, label)."""
    m = models.by_id_code(code)
    if len(code) == 4:
        if m:
            return "yaesu", m.id, m.label
        return "yaesu", "generic-yaesu", f"Yaesu (unlisted model, ID {code})"
    if code == "017":
        return "elecraft", "elecraft-k3", "Elecraft K3 / KX3 / KX2 / K4"
    if m:
        return "kenwood", m.id, m.label
    return "kenwood", "generic-kenwood", f"Kenwood-compatible (ID {code})"


def probe_transport(t: Transport, bauds=BAUDS, cancel: Callable[[], bool] = lambda: False):
    """Probe an open transport. Returns (protocol, baud, model_id, label, civ) or None."""
    for baud in bauds:
        if cancel():
            return None
        if baud in LEGACY_BAUDS:
            t.configure(baud, 2)
            t.write(READ_FREQ)
            r = t.read_window(WINDOW)
            if len(r) == 5 and r[4] in LEGACY_MODES:
                try:
                    hz, _ = parse_freq_mode(r)
                except ValueError:
                    hz = 0
                if 100_000 <= hz <= 470_000_000:
                    return ("yaesu_legacy", baud, "yaesu-ft817",
                            "Yaesu FT-817 / 818 / 857 / 897", 0)
        t.configure(baud, 1)
        t.write(b";ID;")
        m = re.search(rb"ID(\d{3,4});", t.read_window(WINDOW))
        if m:
            proto, mid, label = _identify_ascii(m.group(1).decode())
            if m.group(1) == b"020":
                # QRP Labs radios also answer as a TS-480; only they report a firmware
                # version (read-only query)
                t.flush_input()
                t.write(b"VN;")
                if re.search(rb"VN[0-9A-Za-z_.]+;", t.read_window(WINDOW)):
                    proto, mid, label = "qrplabs", "qrplabs-qmx", "QRP Labs QMX / QDX"
            return (proto, baud, mid, label, 0)
        if baud in TMV71_BAUDS:
            # Kenwood's FM dual-banders end their lines with a carriage return, not ";". The
            # first one closes whatever the radio has been sent so far; ID only reads.
            t.flush_input()
            t.write(b"\rID\r")
            m = re.search(rb"ID (TM-V71|TM-D710)", t.read_window(WINDOW))
            if m:
                found = models.by_id_code(m.group(1).decode())
                if found and found.protocol == "tmv71":
                    return ("tmv71", baud, found.id, found.label, 0)
        t.flush_input()
        t.write(PRE + bytes([0x00, CTRL, 0x19, 0x00]) + END)
        for to, frm, payload in frames(t.read_window(WINDOW)):
            if to == CTRL and payload[:2] == b"\x19\x00":
                model = models.by_civ(frm)
                if model:
                    return ("icom", baud, model.id, model.label, frm)
                return ("icom", baud, "generic-icom", f"Icom (CI-V address {frm:02X}h)", frm)
    return None


def probe_port(info: PortInfo, cancel: Callable[[], bool] = lambda: False) -> Detection | None:
    try:
        t = SerialTransport(info.device, BAUDS[0])
    except RigError:
        return None          # busy or vanished
    try:
        hit = probe_transport(t, cancel=cancel)
    except RigError:
        return None
    finally:
        t.close()
    if not hit:
        return None
    proto, baud, mid, label, civ = hit
    if proto == "icom" and civ == 0xA4 and (info.vid, info.pid) == CH342:
        # the IC-705's address, but on Xiegu's USB chip rather than Icom's
        mid, label = "xiegu-x6100", models.get("xiegu-x6100").label
    return Detection(info.device, proto, baud, mid, label, civ,
                     info.description, info.serial_number, info.interface)


def probe_rigctld(host: str = "127.0.0.1", port: int = 4532) -> Detection | None:
    try:
        socket.create_connection((host, port), timeout=0.3).close()
    except OSError:
        return None
    return Detection(f"{host}:{port}", "hamlib", 0, "hamlib", "Hamlib rigctld (running locally)")


def probe_groups(ports: list[PortInfo]) -> list[list[PortInfo]]:
    """Ports to probe at the same time, each group in order. Every port is its own group,
    except the two ports of one CH342, which go together with the higher interface first
    so that an X6100 is recognised on its CAT port before its console would be probed."""
    groups: dict = {}
    for p in ports:
        key = (p.serial_number, "ch342") if (p.vid, p.pid) == CH342 and p.serial_number else p.device
        groups.setdefault(key, []).append(p)
    return [sorted(g, key=lambda p: p.interface, reverse=True) for g in groups.values()]


def scan(progress: Callable[[str], None] = lambda s: None,
         cancel: Callable[[], bool] = lambda: False) -> list[Detection]:
    """Probe every serial port in parallel. Blocking - call from a worker thread."""
    ports = [p for p in list_ports() if "bluetooth" not in p.description.lower()]
    found: list[Detection] = []
    lock = threading.Lock()

    def work(group: list[PortInfo]):
        for info in group:
            progress(f"Probing {info.device}...")
            det = probe_port(info, cancel)
            if det:
                with lock:
                    found.append(det)
                progress(f"{info.device}: {det.label}")
                if det.model_id == "xiegu-x6100":
                    return                   # its other port is the console: send it nothing

    threads = [threading.Thread(target=work, args=(g,), daemon=True) for g in probe_groups(ports)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    det = probe_rigctld()
    if det:
        found.append(det)
    found.sort(key=lambda d: d.port)
    return found
