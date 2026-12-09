"""Hamlib's rigctld, started by this program for one radio.

Hamlib knows several hundred radios. Its rigctld program speaks to one of them on a serial
port and offers it on a TCP port in a simple text protocol, which `other.HamlibRig` speaks.
So for a radio that has no driver here, Hertzmes starts rigctld with the radio's Hamlib
number, connects to it on this computer only, and stops it again when the radio is let go.

rigctld is NOT part of Hertzmes: it has to be on the computer. It comes with Hamlib itself
(hamlib.github.io) and a copy comes with WSJT-X (`rigctld-wsjtx.exe`). `find` looks in the
folder named in SETUP > RADIOS > ADVANCED, then on the PATH, then in the usual places.

The option names (-m -r -s -c -P -p -T -t, --set-conf with data_bits, stop_bits,
serial_parity, serial_handshake, dtr_state, rts_state) are Hamlib's, AS REMEMBERED from its
manual page: no rigctld was on the computer this was written on, so it has only met the
stand-in in tests/fake_rigctld.py."""

from __future__ import annotations

import glob
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time

from .base import RigError
from .transport import TcpTransport

#: the folder (or the program itself) the operator named; set from the `hamlib_dir` setting
where = ""
NAMES = ("rigctld.exe", "rigctld-wsjtx.exe", "rigctld", "rigctld-wsjtx")
PLACES = (r"C:\Program Files\hamlib*\bin", r"C:\Program Files (x86)\hamlib*\bin", r"C:\hamlib*\bin",
          r"C:\WSJT\wsjtx\bin", r"C:\Program Files\wsjtx\bin", r"C:\Program Files (x86)\wsjtx\bin",
          r"C:\Program Files\js8call\bin", r"C:\Program Files (x86)\js8call\bin",
          "/usr/bin", "/usr/local/bin", "/opt/homebrew/bin")
START_S = 8.0
MISSING = ("This radio is reached through Hamlib, and Hamlib's rigctld program was not found on this computer. "
           "Install Hamlib (hamlib.github.io) or WSJT-X, which brings a copy; or, if it is somewhere unusual, name "
           "its folder under SETUP > RADIOS > ADVANCED. Nothing is downloaded by Hertzmes.")


def find(folder: str | None = None) -> list[str] | None:
    """The command that starts rigctld, as a list, or None. `folder` (default: `where`) may be
    the folder it is in, the program itself, or a Python script (a stand-in, for tests)."""
    folder = (where if folder is None else folder).strip().strip('"')
    if folder:
        if os.path.isfile(folder):
            return [sys.executable, folder] if folder.lower().endswith(".py") else [folder]
        for sub in ("", "bin"):
            for name in NAMES:
                path = os.path.join(folder, sub, name)
                if os.path.isfile(path):
                    return [path]
        return None                              # a folder was named and it is not there: do not guess elsewhere
    for name in NAMES:
        path = shutil.which(name)
        if path:
            return [path]
    for pattern in PLACES:
        for place in sorted(glob.glob(pattern), reverse=True):      # the newest version's folder first
            for name in NAMES:
                path = os.path.join(place, name)
                if os.path.isfile(path):
                    return [path]
    return None


def version(folder: str | None = None) -> str:
    """What the rigctld found says it is ("rigctld Hamlib 4.6.2 ..."), or why there is none."""
    cmd = find(folder)
    if cmd is None:
        return ""
    try:
        out = subprocess.run(cmd + ["-V"], capture_output=True, text=True, timeout=8, **_quiet())
    except (OSError, subprocess.SubprocessError) as e:
        return f"{cmd[-1]} would not start: {e}"
    text = (out.stdout or out.stderr or "").strip().splitlines()
    return (text[0] if text else "rigctld") + f"   ({cmd[-1]})"


def _quiet() -> dict:
    """No console window flashing up on Windows."""
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


def arguments(number: int, preset, model, port: str) -> list[str]:
    """rigctld's command line for one radio (without the TCP port, which `start` adds)."""
    args = ["-m", str(int(number))]
    host = (preset.host or "").strip()
    if port:
        args += ["-r", port]
        baud = preset.baud or model.baud
        if baud:
            args += ["-s", str(int(baud))]
    elif host and host != "127.0.0.1:4532":      # a radio or program reached over the network
        args += ["-r", host]
    if preset.civ:
        args += ["-c", f"0x{preset.civ:02X}"]
    conf = []
    if preset.databits in (7, 8):
        conf.append(f"data_bits={preset.databits}")
    stop = preset.stopbits or (model.stopbits if model.stopbits != 1 else 0)
    if stop in (1, 2):
        conf.append(f"stop_bits={stop}")
    if preset.parity in ("N", "E", "O"):
        conf.append("serial_parity=" + {"N": "None", "E": "Even", "O": "Odd"}[preset.parity])
    if preset.handshake in ("rtscts", "xonxoff", "none"):
        conf.append("serial_handshake=" + {"rtscts": "Hardware", "xonxoff": "XONXOFF", "none": "None"}[preset.handshake])
    by_line = preset.ptt in ("rts", "dtr") and port and preset.ptt_port in ("", port)
    for line in ("dtr", "rts"):
        state = getattr(preset, line)
        if state in ("high", "low") and not (by_line and preset.ptt == line):
            conf.append(f"{line}_state=" + ("ON" if state == "high" else "OFF"))
    if conf:
        args.append("--set-conf=" + ",".join(conf))
    if by_line:                                  # the keying line is on the port rigctld holds: it has to do it
        args += ["-P", preset.ptt.upper(), "-p", port]
    if preset.hamlib_args.strip():
        args += shlex.split(preset.hamlib_args, posix=os.name != "nt")
    return args


def keys_for_us(preset, port: str) -> bool:
    """rigctld was told to work the RTS / DTR keying line (see `arguments`)."""
    return bool(preset.ptt in ("rts", "dtr") and port and preset.ptt_port in ("", port))


class Managed(TcpTransport):
    """The connection to a rigctld this program started; closing it stops that rigctld."""

    def __init__(self, port: int, proc: subprocess.Popen):
        super().__init__("127.0.0.1", port, timeout=1.0)
        self.proc = proc

    def close(self) -> None:
        super().close()
        stop(self.proc)


def stop(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=2.0)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def _said(proc: subprocess.Popen) -> str:
    try:
        text = (proc.stderr.read() or b"").decode("utf-8", "replace") if proc.stderr else ""
    except (OSError, ValueError):
        text = ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " / ".join(lines[-3:])[:300]


def start(args: list[str], folder: str | None = None) -> Managed:
    """Start rigctld with those arguments on a free port of this computer and connect to it."""
    cmd = find(folder)
    if cmd is None:
        raise RigError(MISSING)
    with socket.socket() as s:                   # a port nobody is using
        s.bind(("127.0.0.1", 0))
        tcp = s.getsockname()[1]
    try:
        proc = subprocess.Popen(cmd + list(args) + ["-T", "127.0.0.1", "-t", str(tcp)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **_quiet())
    except OSError as e:
        raise RigError(f"Hamlib's rigctld would not start ({cmd[-1]}): {e}") from None
    end = time.monotonic() + START_S
    while time.monotonic() < end:
        if proc.poll() is not None:              # it gave up: say why, in its own words
            said = _said(proc)
            raise RigError("Hamlib's rigctld stopped at once"
                           + (f": {said}" if said else " without saying why")
                           + ". Check the port, the speed and that the radio is on.")
        try:
            return Managed(tcp, proc)
        except RigError:
            time.sleep(0.15)
    stop(proc)
    raise RigError(f"Hamlib's rigctld did not come up within {START_S:.0f} s. {_said(proc)}".strip())
