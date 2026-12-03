"""Keying a radio through a pin of a C-Media sound chip: a Digirig Lite and interfaces like it.

A Digirig Lite is a CM108B sound chip and nothing else: no serial port, so no RTS line. The
radio's PTT hangs on the chip's GPIO 3, which is set over USB through the chip's HID interface
(Digirig's manual: "PTT via GPIO3 (also known as PTT by RA Board, C-Media PTT or PTT by HID)").
The pin is high to transmit, as in every program the manual names for it.

The report is the one Dire Wolf's `cm108.c` writes (read 2026-12-02): five bytes,
`00 00 <pin values> <pins that are outputs> 00`, GPIO 1 in the lowest bit. The list of chips is
that file's too.

Which interface belongs to a preset is settled by the preset's sound device: Windows gives a
chip's HID part and its sound devices the same container id, so no extra box has to be filled
in. With one interface connected, that one is used.

Windows only (SetupAPI and hid.dll through ctypes: no extra package). Everything that touches
the system is in `_Windows`; tests put a stand-in in `backend`.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

from .base import RigError

GPIO = 3                                 # the pin every product of this kind keys with
NAME = "sound interface (CM108 pin)"

# (vendor, product) of the chips that have these pins, from Dire Wolf's GOOD_DEVICE
_CMEDIA = 0x0D8C
_PIDS = set(range(0x0008, 0x0010)) | {0x0139, 0x013C, 0x0012, 0x013A, 0x0013}
_OTHERS = {(0x0C76, 0x1605), (0x0C76, 0x1607), (0x0C76, 0x160B), (0x1209, 0x7388)}

SILABS = 0x10C4                          # Silicon Labs: the serial chip of a Digirig Mobile (CP2102N, EA60),
                                         # and of a radio's own USB socket (an FT-891's CP2105, EA70)


def is_family(vid: int, pid: int) -> bool:
    return (vid == _CMEDIA and pid in _PIDS) or (vid, pid) in _OTHERS


def report(on: bool, gpio: int = GPIO) -> bytes:
    """The HID output report that makes `gpio` an output and sets it high or low."""
    if not 1 <= gpio <= 8:
        raise RigError(f"a CM108 has no GPIO {gpio}")
    mask = 1 << (gpio - 1)
    return bytes((0, 0, mask if on else 0, mask, 0))


@dataclass(frozen=True)
class Device:
    path: str                    # what the system opens
    vid: int
    pid: int
    container: str = ""          # the same for every part of one physical interface
    sounds: tuple = ()           # its sound devices as Windows names them

    @property
    def label(self) -> str:
        for s in self.sounds:
            m = re.search(r"\((.+)\)\s*$", s)            # "Speakers (2- USB Audio Device)"
            if m:
                return m.group(1)
        return self.sounds[0] if self.sounds else f"C-Media {self.vid:04X}:{self.pid:04X}"

    def sound(self, names) -> str:
        """Whichever of `names` (a list of sound devices) is this interface's, or ""."""
        return next((n for n in names if self.has_sound(n)), "")

    def has_sound(self, name: str) -> bool:
        want = name.strip().casefold()
        return bool(want) and any(s.casefold() == want or s.casefold().startswith(want)
                                  or want.startswith(s.casefold()) for s in self.sounds if s)


def devices() -> list[Device]:
    """The interfaces of this kind that are connected, one entry for each physical unit."""
    seen, out = set(), []
    for d in backend.devices():
        key = d.container or d.path
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def find(*sounds: str, found: list[Device] | None = None) -> Device:
    """The interface whose sound devices include one of `sounds` (a preset's), or the only one
    connected. Raises RigError when that cannot be settled."""
    found = devices() if found is None else found
    if not found:
        raise RigError("No sound interface that keys through its own chip (a Digirig Lite, say) is connected.")
    named = [s for s in sounds if s]
    for d in found:
        if any(d.has_sound(s) for s in named):
            return d
    if len(found) == 1:
        return found[0]
    raise RigError("More than one C-Media sound interface is connected: choose this radio's own sound "
                   "devices in its preset (SETUP > RADIOS) so the right one is keyed.")


def standalone(ports=None) -> list[Device]:
    """Interfaces that can only be keyed this way: connected, with no Silicon Labs serial chip
    present. A Digirig Mobile has the same sound chip, but its PTT is on its serial port; and
    an interface used with a radio that has a serial port of its own (an FT-891 on USB) is
    keyed by CAT. Seen 2026-12-02: an FT-891 with its Digirig shows a CP2105, not a CP2102N."""
    if ports is None:
        from .detect import list_ports

        try:
            ports = list_ports()
        except Exception:
            ports = []
    if any(getattr(p, "vid", None) == SILABS for p in ports):
        return []
    return devices()


class Line:
    """The keying pin of one interface. Opening it puts the pin low (not keyed), as a serial
    port's RTS is put low; closing it does too."""

    def __init__(self, device: Device, gpio: int = GPIO):
        self.device, self.gpio = device, gpio
        self._h = backend.open(device.path)
        try:
            self._write(False)
        except RigError:
            self.close()
            raise

    def _write(self, on: bool) -> None:
        if self._h is None:
            raise RigError("the sound interface's keying pin is not open")
        try:
            self._h.write(report(on, self.gpio))
        except OSError as e:
            raise RigError(f"cannot set the sound interface's keying pin: {e}") from e

    def set_line(self, line: str, on: bool) -> None:
        if line != "cm108":
            raise RigError("this connection has no RTS/DTR lines")
        self._write(on)

    def close(self) -> None:
        h, self._h = self._h, None
        if h is None:
            return
        try:
            h.write(report(False, self.gpio))
        except OSError:
            pass                         # unplugged: the pin went with it
        try:
            h.close()
        except OSError:
            pass


# ---- Windows ------------------------------------------------------------------------------
_ID = re.compile(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})", re.I)


class _Handle:
    def __init__(self, k32, hid, handle, length: int):
        self._k32, self._hid, self._h, self._len = k32, hid, handle, length

    def write(self, data: bytes) -> None:
        import ctypes
        from ctypes import wintypes

        # Windows wants exactly the length the chip declares for an output report
        buf = data.ljust(self._len, b"\0")[:max(self._len, len(data))]
        done = wintypes.DWORD(0)
        if self._k32.WriteFile(self._h, buf, len(buf), ctypes.byref(done), None):
            return
        err = ctypes.get_last_error()
        if self._hid.HidD_SetOutputReport(self._h, buf, len(buf)):
            return
        raise OSError(f"Windows error {err}")

    def close(self) -> None:
        if self._h:
            self._k32.CloseHandle(self._h)
            self._h = None


class _Windows:
    AUDIO_ENDPOINTS = "c166523c-fe0c-4a94-a586-f1a80cfbbf3e"     # device setup class
    KEY_CONTAINER = ("8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c", 2)   # DEVPKEY_Device_ContainerId
    KEY_NAME = ("a45c254e-df1c-4efd-8020-67d146a850e0", 14)       # DEVPKEY_Device_FriendlyName

    def __init__(self):
        self._libs = None

    def _load(self):
        if self._libs is None:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            hid = ctypes.WinDLL("hid", use_last_error=True)
            sapi = ctypes.WinDLL("setupapi", use_last_error=True)
            vp = ctypes.c_void_p
            k32.CreateFileW.restype = vp
            k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, vp, wintypes.DWORD,
                                        wintypes.DWORD, vp]
            k32.WriteFile.argtypes = [vp, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), vp]
            k32.WriteFile.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [vp]
            hid.HidD_GetHidGuid.argtypes = [vp]
            hid.HidD_GetHidGuid.restype = None
            hid.HidD_SetOutputReport.argtypes = [vp, ctypes.c_char_p, wintypes.ULONG]
            hid.HidD_SetOutputReport.restype = ctypes.c_ubyte
            hid.HidD_GetPreparsedData.argtypes = [vp, ctypes.POINTER(vp)]
            hid.HidD_GetPreparsedData.restype = ctypes.c_ubyte
            hid.HidD_FreePreparsedData.argtypes = [vp]
            hid.HidP_GetCaps.argtypes = [vp, vp]
            hid.HidP_GetCaps.restype = ctypes.c_long
            sapi.SetupDiGetClassDevsW.restype = vp
            sapi.SetupDiGetClassDevsW.argtypes = [vp, wintypes.LPCWSTR, vp, wintypes.DWORD]
            sapi.SetupDiEnumDeviceInterfaces.argtypes = [vp, vp, vp, wintypes.DWORD, vp]
            sapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
            sapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [vp, vp, vp, wintypes.DWORD,
                                                              ctypes.POINTER(wintypes.DWORD), vp]
            sapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
            sapi.SetupDiEnumDeviceInfo.argtypes = [vp, wintypes.DWORD, vp]
            sapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
            sapi.SetupDiGetDevicePropertyW.argtypes = [vp, vp, vp, ctypes.POINTER(wintypes.ULONG), vp,
                                                       wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                                       wintypes.DWORD]
            sapi.SetupDiGetDevicePropertyW.restype = wintypes.BOOL
            sapi.SetupDiDestroyDeviceInfoList.argtypes = [vp]
            self._libs = (k32, hid, sapi)
        return self._libs

    # the structures, as plain byte buffers: GUID = 16 bytes; SP_DEVINFO_DATA and
    # SP_DEVICE_INTERFACE_DATA = size, GUID, a DWORD and a pointer-sized reserve
    @staticmethod
    def _sized():
        import ctypes
        import struct

        size = 4 + 16 + 4 + ctypes.sizeof(ctypes.c_void_p)
        buf = ctypes.create_string_buffer(size)
        struct.pack_into("<I", buf, 0, size)
        return buf

    def _prop(self, sapi, info, data, key):
        import ctypes
        import struct
        import uuid
        from ctypes import wintypes

        k = ctypes.create_string_buffer(uuid.UUID(key[0]).bytes_le + struct.pack("<I", key[1]), 20)
        kind, need = wintypes.ULONG(0), wintypes.DWORD(0)
        buf = ctypes.create_string_buffer(1024)
        if not sapi.SetupDiGetDevicePropertyW(info, data, k, ctypes.byref(kind), buf, len(buf),
                                              ctypes.byref(need), 0):
            return ""
        raw = buf.raw[:need.value]
        if kind.value == 0x0D and len(raw) == 16:                # a GUID
            return str(uuid.UUID(bytes_le=raw))
        if kind.value == 0x12:                                   # a string
            return raw.decode("utf-16-le", "replace").rstrip("\0")
        return ""

    def _sounds(self, sapi) -> dict:
        """Container id -> the names of the sound devices in it."""
        import ctypes
        import uuid

        cls = ctypes.create_string_buffer(uuid.UUID(self.AUDIO_ENDPOINTS).bytes_le, 16)
        info = sapi.SetupDiGetClassDevsW(cls, None, None, 0x02)              # present
        out: dict = {}
        if not info or info == ctypes.c_void_p(-1).value:
            return out
        try:
            i = 0
            while True:
                data = self._sized()
                if not sapi.SetupDiEnumDeviceInfo(info, i, data):
                    break
                i += 1
                box, name = self._prop(sapi, info, data, self.KEY_CONTAINER), self._prop(sapi, info, data,
                                                                                         self.KEY_NAME)
                if box and name:
                    out.setdefault(box, []).append(name)
        finally:
            sapi.SetupDiDestroyDeviceInfoList(info)
        return out

    def devices(self) -> list[Device]:
        import ctypes
        import struct
        from ctypes import wintypes

        _, hid, sapi = self._load()
        guid = ctypes.create_string_buffer(16)
        hid.HidD_GetHidGuid(guid)
        info = sapi.SetupDiGetClassDevsW(guid, None, None, 0x02 | 0x10)      # present, by interface
        if not info or info == ctypes.c_void_p(-1).value:
            return []
        found = []
        try:
            i = 0
            while True:
                face = self._sized()
                if not sapi.SetupDiEnumDeviceInterfaces(info, None, guid, i, face):
                    break
                i += 1
                need = wintypes.DWORD(0)
                sapi.SetupDiGetDeviceInterfaceDetailW(info, face, None, 0, ctypes.byref(need), None)
                if not need.value:
                    continue
                detail = ctypes.create_string_buffer(need.value)
                struct.pack_into("<I", detail, 0, 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)
                data = self._sized()
                if not sapi.SetupDiGetDeviceInterfaceDetailW(info, face, detail, need.value, None, data):
                    continue
                path = detail.raw[4:].decode("utf-16-le", "replace").split("\0")[0]
                m = _ID.search(path)
                if not m:
                    continue
                vid, pid = int(m.group(1), 16), int(m.group(2), 16)
                if is_family(vid, pid):
                    found.append((path, vid, pid, self._prop(sapi, info, data, self.KEY_CONTAINER)))
        finally:
            sapi.SetupDiDestroyDeviceInfoList(info)
        if not found:
            return []
        sounds = self._sounds(sapi)
        return [Device(path, vid, pid, box, tuple(sorted(sounds.get(box, [])))) for path, vid, pid, box in found]

    def open(self, path: str) -> _Handle:
        import ctypes

        k32, hid, _ = self._load()
        handle = k32.CreateFileW(path, 0x40000000, 0x01 | 0x02, None, 3, 0, None)   # write; shared; existing
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise RigError(f"cannot open the sound interface's keying pin (Windows error {ctypes.get_last_error()}). "
                           "Another program may be holding it.")
        length = 5
        parsed = ctypes.c_void_p()
        if hid.HidD_GetPreparsedData(handle, ctypes.byref(parsed)):
            caps = (ctypes.c_ushort * 32)()
            if hid.HidP_GetCaps(parsed, caps) == 0x00110000 and caps[3]:
                length = caps[3]                                 # OutputReportByteLength
            hid.HidD_FreePreparsedData(parsed)
        return _Handle(k32, hid, handle, length)


class _Nowhere:
    def devices(self) -> list[Device]:
        return []

    def open(self, path: str):
        raise RigError("keying through a sound chip's pin is only built for Windows")


backend = _Windows() if sys.platform == "win32" else _Nowhere()
