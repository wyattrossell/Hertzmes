"""Firmware loader for the Open Rotator controller (an ESP32 DevKit on a USB cable).

Writes the ready-built image in firmware/prebuilt/ to the board, so someone building
their own rotator needs no Arduino tools. Nothing is downloaded: the image ships with
Hertzmes and the flashing is done by the `esptool` Python package over the serial port.

Two ways to load:
  * update   - bootloader, partition table and program are replaced; the controller's
               stored settings (calibration, directions, steps per degree, WiFi) are kept.
  * erase    - the same, and the stored settings are wiped: a factory-fresh controller.

Getting an ESP32 into its flashing mode: most DevKits do it by themselves when the
serial port's DTR/RTS lines are toggled. Some do not; on those the BOOT button has to be
held while the board is reset. `flash()` tries the automatic way and, when that does not
work, keeps resetting the board until someone holds BOOT.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

PREBUILT_DIR = Path("firmware") / "prebuilt"
MANIFEST = "manifest.json"
NVS = (0x9000, 0x5000)               # where the controller keeps its settings
PROGRAM_BAUD = 230400                # 460800 dropped data on a CH340 board
BOOT_WAIT_S = 120.0


class LoaderError(Exception):
    pass


@dataclass
class Image:
    version: str
    chip: str
    path: Path
    data: bytes
    built_with: str = ""
    source_sha256: str = ""
    links: str = ""              # which of the controller's links this build has, in words

    def regions(self) -> list[tuple[int, bytes]]:
        """What to write where. The settings area is never written (it is blank in the image);
        `flash` erases it separately when a factory-fresh controller is wanted."""
        lo, size = NVS
        parts = [(0x1000, self.data[0x1000:lo]), (lo + size, self.data[lo + size:])]
        return [(addr, blob.rstrip(b"\xff") or b"\xff") for addr, blob in parts if blob]


def prebuilt_dir() -> Path:
    roots = [Path(__file__).resolve().parent.parent]
    if getattr(sys, "_MEIPASS", None):
        roots.insert(0, Path(sys._MEIPASS))
    for root in roots:
        if (root / PREBUILT_DIR / MANIFEST).is_file():
            return root / PREBUILT_DIR
    return roots[-1] / PREBUILT_DIR


def load_image(folder: Path | None = None) -> Image:
    """The image that ships with Hertzmes, checked against its manifest."""
    folder = folder or prebuilt_dir()
    try:
        m = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        data = (folder / m["file"]).read_bytes()
    except (OSError, ValueError, KeyError) as e:
        raise LoaderError(f"no ready-built firmware found in {folder} ({e})") from None
    if hashlib.sha256(data).hexdigest() != m.get("sha256"):
        raise LoaderError(f"{m['file']} does not match its manifest: the file is damaged or was replaced")
    if len(data) < 0x10020 or data[0x1000] != 0xE9 or data[0x10000] != 0xE9:
        raise LoaderError(f"{m['file']} is not an ESP32 flash image")
    return Image(str(m["version"]), str(m.get("chip", "ESP32")), folder / m["file"], data,
                 str(m.get("built_with", "")), str(m.get("source_sha256", "")), str(m.get("links", "")))


# ---- the board ---------------------------------------------------------------------------
class Reporter:
    """Where progress goes. The UI passes its own; tests collect the calls."""

    def step(self, text: str) -> None: ...
    def progress(self, fraction: float) -> None: ...
    def need_boot(self, on: bool) -> None: ...
    def log(self, text: str) -> None: ...


class EsptoolBackend:
    """The real thing: pyserial for the reset lines, esptool for the flashing."""

    def __init__(self):
        self.esp = None
        self._rep: Reporter = Reporter()

    def set_reporter(self, reporter: Reporter) -> None:
        """Where esptool's progress and messages go from now on."""
        self._rep = reporter

    def boot_message(self, port: str) -> bytes:
        """Reset the board the way programming tools do and return what it prints."""
        import serial

        s = serial.Serial()
        s.port, s.baudrate, s.timeout = port, 115200, 0.05
        s.dtr = False
        s.rts = False
        try:
            s.open()
        except (serial.SerialException, OSError) as e:
            raise LoaderError(f"cannot open {port}: {e}") from None
        try:
            s.reset_input_buffer()
            s.dtr, s.rts = False, True       # EN low: reset
            time.sleep(0.1)
            s.dtr, s.rts = True, False       # IO0 low, EN released: boards that auto-program enter flashing mode
            time.sleep(0.05)
            s.dtr = False
            until, buf = time.time() + 0.7, b""
            while time.time() < until:
                buf += s.read(2048)
            return buf
        finally:
            s.close()

    def connect(self, port: str, reporter: Reporter) -> str:
        from esptool import cmds
        from esptool.logger import TemplateLogger, log

        backend = self
        self._rep = reporter

        class Quiet(TemplateLogger):                 # esptool prints; Hertzmes may have no console at all
            def print(self, *args, **kwargs):
                text = " ".join(str(a) for a in args).strip()
                if text:
                    backend._rep.log(text)

            def note(self, message):
                backend._rep.log(str(message))

            def warning(self, message):
                backend._rep.log("Warning: " + str(message))

            def error(self, message):
                backend._rep.log("Error: " + str(message))

            def stage(self, finish=False):
                pass

            def progress_bar(self, cur_iter, total_iters, prefix="", suffix="", bar_length=30):
                if total_iters:
                    backend._rep.progress(min(1.0, cur_iter / total_iters))

            def set_verbosity(self, verbosity):
                pass

        log.set_logger(Quiet())
        self._cmds = cmds
        self.esp = cmds.detect_chip(port, 115200, connect_mode="no-reset", connect_attempts=3)
        return self.esp.CHIP_NAME

    def prepare(self) -> None:
        self.esp = self._cmds.run_stub(self.esp)
        self._cmds.attach_flash(self.esp)
        self.esp.change_baud(PROGRAM_BAUD)

    def erase(self, address: int, size: int) -> None:
        self._cmds.erase_region(self.esp, address, size)

    def write(self, address: int, data: bytes) -> None:
        self._cmds.write_flash(self.esp, [(address, data)])

    def reset(self) -> None:
        self._cmds.reset_chip(self.esp, "hard-reset")

    def close(self) -> None:
        if self.esp is not None:
            try:
                self.esp._port.close()
            except Exception:
                pass
            self.esp = None

    def running_version(self, port: str, timeout: float = 15.0) -> str:
        """Ask the freshly started controller what it is ("" if it never answers)."""
        from .rig.base import RigError
        from .rig.transport import SerialTransport

        end = time.monotonic() + timeout
        try:
            t = SerialTransport(port, 9600)
        except RigError:
            return ""
        try:
            while time.monotonic() < end:
                t.flush_input()
                t.write(b"$VER\r")
                reply = t.read_until(b"\n", 0.6).decode("ascii", "replace").strip()
                if reply.startswith("OpenRotator"):
                    return reply
            return ""
        except RigError:
            return ""
        finally:
            t.close()


def flash(port: str, image: Image, keep_settings: bool = True, reporter: Reporter | None = None,
          backend=None, boot_wait: float = BOOT_WAIT_S, cancelled=lambda: False, sleep=time.sleep) -> str:
    """Load `image` onto the board on `port`. Returns the version the controller reports
    afterwards. Raises LoaderError with words for the operator if it cannot be done; the
    board is not written to unless it has been identified as the right kind of chip."""
    rep = reporter or Reporter()
    be = backend or EsptoolBackend()
    if not port:
        raise LoaderError("choose the COM port the controller's USB cable is on")
    rep.step("Looking for the board...")
    rep.progress(0.0)
    deadline = time.monotonic() + boot_wait
    tries, asked = 0, False
    while True:
        text = be.boot_message(port)
        if b"DOWNLOAD" in text or b"waiting for download" in text:
            break
        tries += 1
        if cancelled():
            rep.need_boot(False)
            raise LoaderError("Cancelled. Nothing was changed on the board.")
        if time.monotonic() > deadline:
            rep.need_boot(False)
            if not text.strip():
                raise LoaderError(f"Nothing came back from {port}. Is it the controller's port, and is the USB "
                                  "cable a data cable? Nothing was changed.")
            raise LoaderError("The board never entered its loading mode. Hold the BOOT button (next to the USB "
                              "socket) and try again. Nothing was changed.")
        if tries >= 2 and not asked:
            asked = True
            rep.need_boot(True)
            rep.step("HOLD THE BOOT BUTTON on the board (next to the USB socket) until this message changes.")
        sleep(0.2)
    rep.need_boot(False)
    rep.step("Board is in loading mode. You can let go of BOOT.")
    try:
        chip = be.connect(port, rep)
        if chip.upper() != image.chip.upper():
            raise LoaderError(f"This board is an {chip}. The Open Rotator firmware needs an {image.chip} "
                              "(ESP32-WROOM-32 DevKit); the S2, S3 and C3 kinds have no Bluetooth serial. "
                              "Nothing was changed.")
        be.prepare()
        if not keep_settings:
            rep.step("Erasing the controller's stored settings...")
            be.erase(*NVS)
        regions = image.regions()
        total = sum(len(blob) for _, blob in regions)
        done = 0

        class Part(Reporter):                       # scale each part's progress into the whole
            def __init__(self, size):
                self.size = size

            def progress(self, fraction):
                rep.progress((done + fraction * self.size) / total)

            def log(self, text):
                rep.log(text)

        for address, blob in regions:
            rep.step(f"Writing firmware {image.version}: {done * 100 // total}%")
            if hasattr(be, "set_reporter"):
                be.set_reporter(Part(len(blob)))
            be.write(address, blob)
            done += len(blob)
            rep.progress(done / total)
        rep.step("Starting the new firmware...")
        be.reset()
    except LoaderError:
        raise
    except Exception as e:                           # esptool's own errors: say what and that it is safe to retry
        raise LoaderError(f"Loading failed: {e}. The board may be left without working firmware; "
                          "run the loader again (hold BOOT if asked).") from None
    finally:
        be.close()
    rep.step("Waiting for the controller to start...")
    version = be.running_version(port)
    if not version:
        raise LoaderError("The firmware was written and verified, but the controller did not answer afterwards. "
                          "Unplug and replug its USB cable, then connect.")
    rep.progress(1.0)
    rep.step(f"Done. The controller is running {version}.")
    return version


def serial_ports() -> list[tuple[str, str]]:
    """(device, description) of the serial ports present, USB adapters first."""
    try:
        from serial.tools import list_ports

        ports = [(p.device, p.description or "") for p in list_ports.comports()]
    except Exception:
        return []
    usb = ("CH340", "CH9102", "CP210", "FTDI", "USB")
    return sorted(ports, key=lambda p: (not any(k in p[1].upper() for k in usb), "BLUETOOTH" in p[1].upper(), p[0]))
