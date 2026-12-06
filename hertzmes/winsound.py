"""Which sound device Windows uses by default, and keeping it off the radio.

Windows makes a sound interface its default speaker and microphone the moment it is plugged
in. For a radio's interface that is wrong twice over: every sound the computer makes goes to
the radio's transmit audio (and an interface that keys on sound by itself transmits it), and
"the computer's own speaker and microphone", which VOICE needs, turn out to be the radio.

This module (no Qt) lists the sound devices, says which one is the default, changes the
default, and holds the rule the program follows (`Guard`): when the default is a radio's
interface, put it back to the computer's own device.

Listing and reading use documented Windows interfaces (SetupAPI, the MMDevice enumerator).
CHANGING the default has no documented way: it is done with the `IPolicyConfig` interface
that Windows' own sound settings and every device-switching tool use. Its identifiers and the
place of `SetDefaultEndpoint` in it (the 14th entry, index 13) were read on 2026-12-02 from
two independent open-source definitions that agree (EarTrumpet's IPolicyConfig.cs, which says
"Win7-Win8, W10_RS1-Present", and tartakynov/audioswitch's IPolicyConfig.h).

Everything that touches the system is in `_Windows`; tests put a stand-in in `backend`.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

OUT, IN = "out", "in"
_VIRTUAL = ("virtual", "streaming", "vb-audio", "voicemeeter", "cable", "nvidia", "display audio", "hdmi")


@dataclass(frozen=True)
class Endpoint:
    id: str                  # Windows' own id for it: "{0.0.0.00000000}.{...}"
    name: str                # "Speakers (Realtek(R) Audio)": the name the rest of the program uses
    flow: str                # OUT (a speaker) or IN (a microphone)
    container: str = ""      # the same for every part of one physical device


def endpoints() -> list[Endpoint]:
    return list(backend.endpoints())


def default(flow: str, found: list[Endpoint] | None = None) -> Endpoint | None:
    """The device Windows uses by default for `flow`, or None when there is none."""
    found = endpoints() if found is None else found
    want = (backend.default(flow) or "").casefold()
    return next((e for e in found if e.flow == flow and e.id.casefold() == want), None) if want else None


def set_default(endpoint: Endpoint) -> None:
    """Make `endpoint` Windows' default for its direction (sounds, media and calls alike).
    Raises OSError when Windows will not."""
    backend.set_default(endpoint.id)


def named(name: str, flow: str, found: list[Endpoint]) -> Endpoint | None:
    return next((e for e in found if e.flow == flow and e.name == name), None) if name else None


def radio_ids(found: list[Endpoint], radio_names=(), radio_containers=()) -> set:
    """The ids of the devices that belong to a radio: those a preset names as a radio's sound
    device, and both halves of any interface that is one of those or has a radio keying chip."""
    names = {n for n in radio_names if n}
    boxes = {c for c in radio_containers if c}
    boxes |= {e.container for e in found if e.name in names and e.container and not _whole_computer(e.container)}
    return {e.id for e in found if e.name in names or e.container in boxes}


def _whole_computer(container: str) -> bool:
    """Built-in sound has no container of its own: Windows files it under the computer's."""
    return container.replace("-", "").strip("{}").lower() in ("", "0000000000000000ffffffffffffffff")


def _pretend(e: Endpoint) -> bool:
    return any(w in e.name.lower() for w in _VIRTUAL)


def candidates(flow: str, found: list[Endpoint], radio: set) -> list[Endpoint]:
    """The devices that could be the computer's own for `flow`, likeliest first: real ones
    before the pretend devices that games and headset programs install."""
    own = [e for e in found if e.flow == flow and e.id not in radio]
    return sorted(own, key=lambda e: (_pretend(e), e.name.lower()))


@dataclass(frozen=True)
class Finding:
    kind: str                # "fixed" | "choose" | "warn" | "failed"
    flow: str
    was: Endpoint            # the radio's device Windows had as its default
    now: Endpoint | None = None
    choices: tuple = ()
    why: str = ""


class Guard:
    """The rule. `look()` is called now and then; it returns what it did or needs.

    - Windows' default is NOT a radio's device: if no device is remembered yet as the
      computer's own, one is now (so that there is something to go back to later): the
      default itself, or a real device in place of a pretend one a game or headset program
      installed. Once remembered it is only changed by the operator. Nothing in Windows is
      changed.
    - It IS a radio's device and the guard is on: the default is put back to the remembered
      device ("fixed"); if none is remembered or it is not there, the operator has to say
      which it is ("choose"; with nothing to choose from, nothing is said).
    - It is a radio's device and the guard is off: "warn".
    """

    SETTING = {OUT: "own_speaker", IN: "own_microphone"}

    def __init__(self, get, put, radio_names, radio_containers=lambda: ()):
        self.get, self.put = get, put                    # settings
        self.radio_names, self.radio_containers = radio_names, radio_containers

    def state(self):
        found = endpoints()
        return found, radio_ids(found, self.radio_names(), self.radio_containers())

    def look(self) -> list[Finding]:
        try:
            found, radio = self.state()
        except OSError:
            return []
        out = []
        for flow in (OUT, IN):
            try:
                cur = default(flow, found)
            except OSError:
                continue
            if cur is None:
                continue
            key = self.SETTING[flow]
            if cur.id not in radio:
                if not self.get(key):
                    best = candidates(flow, found, radio)
                    real = cur if not _pretend(cur) or not best or _pretend(best[0]) else best[0]
                    self.put(key, real.name)
                continue
            if not self.get("sound_guard"):
                out.append(Finding("warn", flow, cur))
                continue
            target = named(self.get(key) or "", flow, found)
            if target is not None and target.id not in radio:
                try:
                    set_default(target)
                    out.append(Finding("fixed", flow, cur, target))
                except OSError as e:
                    out.append(Finding("failed", flow, cur, target, why=str(e)))
                continue
            choices = tuple(candidates(flow, found, radio))
            if choices:
                out.append(Finding("choose", flow, cur, choices=choices))
        return out

    def choose(self, flow: str, name: str) -> Endpoint:
        """The operator says which device is the computer's own: remember it and make it the
        default now. Raises OSError (with words for the operator) when that cannot be done."""
        found, radio = self.state()
        target = named(name, flow, found)
        if target is None:
            raise OSError(f"{name} is not connected")
        if target.id in radio:
            raise OSError(f"{name} is a radio's sound device: choose the computer's own")
        set_default(target)
        self.put(self.SETTING[flow], target.name)
        return target


# ---- Windows ------------------------------------------------------------------------------
class _Windows:
    AUDIO_ENDPOINTS = "c166523c-fe0c-4a94-a586-f1a80cfbbf3e"     # device setup class
    ENUMERATOR = ("bcde0395-e52f-467c-8e3d-c4579291692e", "a95664d2-9614-4f35-a746-de8db63617e6")
    POLICY = ("870af99c-171d-4f9e-af0d-e63df40c2bc9", "f8679f50-850a-41cf-9c72-430f290290c8")
    SET_DEFAULT = 13                                              # IPolicyConfig::SetDefaultEndpoint
    ROLES = (0, 1, 2)                                             # console, multimedia, communications

    def __init__(self):
        self._dev = None
        self._ole = None

    # -- listing: the same SetupAPI calls the keying-pin module uses
    def endpoints(self) -> list[Endpoint]:
        import ctypes
        import uuid
        from ctypes import wintypes

        from .rig import cm108

        if self._dev is None:
            self._dev = cm108._Windows()
        dev = self._dev
        _, _, sapi = dev._load()
        sapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p,
                                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        sapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
        cls = ctypes.create_string_buffer(uuid.UUID(self.AUDIO_ENDPOINTS).bytes_le, 16)
        info = sapi.SetupDiGetClassDevsW(cls, None, None, 0x02)              # present
        out: list[Endpoint] = []
        if not info or info == ctypes.c_void_p(-1).value:
            return out
        try:
            i = 0
            while True:
                data = dev._sized()
                if not sapi.SetupDiEnumDeviceInfo(info, i, data):
                    break
                i += 1
                buf = ctypes.create_unicode_buffer(512)
                if not sapi.SetupDiGetDeviceInstanceIdW(info, data, buf, len(buf), None):
                    continue
                ident = buf.value.rsplit("\\", 1)[-1].lower()                # "{0.0.1.00000000}.{...}"
                name = dev._prop(sapi, info, data, dev.KEY_NAME)
                if not name or not ident.startswith("{0.0."):
                    continue
                flow = IN if ident.startswith("{0.0.1.") else OUT
                out.append(Endpoint(ident, name, flow, dev._prop(sapi, info, data, dev.KEY_CONTAINER)))
        finally:
            sapi.SetupDiDestroyDeviceInfoList(info)
        return out

    # -- COM, by hand: an interface pointer points at a table of functions
    def _com(self):
        import ctypes
        from ctypes import wintypes

        if self._ole is None:
            ole = ctypes.WinDLL("ole32", use_last_error=True)
            ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            ole.CoInitializeEx.restype = ctypes.c_long
            ole.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                             ctypes.POINTER(ctypes.c_void_p)]
            ole.CoCreateInstance.restype = ctypes.c_long
            ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole.CoTaskMemFree.restype = None
            ole.CoUninitialize.restype = None
            self._ole = ole
        return self._ole

    @staticmethod
    def _method(pointer, index: int, *argtypes):
        import ctypes

        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])

    def _create(self, ole, ids):
        import ctypes
        import uuid

        clsid = ctypes.create_string_buffer(uuid.UUID(ids[0]).bytes_le, 16)
        iid = ctypes.create_string_buffer(uuid.UUID(ids[1]).bytes_le, 16)
        p = ctypes.c_void_p()
        hr = ole.CoCreateInstance(clsid, None, 23, iid, ctypes.byref(p))     # any kind of server
        if hr < 0 or not p:
            raise OSError(f"Windows would not open its sound settings (error {hr & 0xFFFFFFFF:08X})")
        return p

    def _release(self, pointer) -> None:
        if pointer:
            self._method(pointer, 2)(pointer)

    def _session(self):
        """COM switched on for this thread; returns what to call when done."""
        ole = self._com()
        hr = ole.CoInitializeEx(None, 2)                                     # apartment threaded, as Qt has it
        return ole, (ole.CoUninitialize if hr in (0, 1) else (lambda: None))

    def default(self, flow: str) -> str:
        import ctypes

        ole, done = self._session()
        try:
            enum = self._create(ole, self.ENUMERATOR)
            try:
                dev = ctypes.c_void_p()
                get = self._method(enum, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
                if get(enum, 1 if flow == IN else 0, 0, ctypes.byref(dev)) < 0 or not dev:
                    return ""                                                # no device at all for this direction
                try:
                    text = ctypes.c_void_p()
                    if self._method(dev, 5, ctypes.POINTER(ctypes.c_void_p))(dev, ctypes.byref(text)) < 0 or not text:
                        return ""
                    ident = ctypes.wstring_at(text.value)
                    ole.CoTaskMemFree(text)
                    return ident.lower()
                finally:
                    self._release(dev)
            finally:
                self._release(enum)
        finally:
            done()

    def set_default(self, ident: str) -> None:
        import ctypes

        ole, done = self._session()
        try:
            policy = self._create(ole, self.POLICY)
            try:
                put = self._method(policy, self.SET_DEFAULT, ctypes.c_wchar_p, ctypes.c_int)
                for role in self.ROLES:
                    hr = put(policy, ident, role)
                    if hr < 0:
                        raise OSError(f"Windows would not change its default sound device (error {hr & 0xFFFFFFFF:08X})")
            finally:
                self._release(policy)
        finally:
            done()


class _Nowhere:
    """No sound devices to speak of, and nothing is ever changed (other systems, and tests)."""

    def endpoints(self) -> list[Endpoint]:
        return []

    def default(self, flow: str) -> str:
        return ""

    def set_default(self, ident: str) -> None:
        raise OSError("changing the default sound device is only built for Windows")


backend = _Windows() if sys.platform == "win32" else _Nowhere()
