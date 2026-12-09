"""Sentences said aloud, with the voice that comes with Windows.

For the times the operator cannot look at the screen (swinging an antenna on a fox hunt). The
voice is Windows' own speech synthesiser (SAPI 5), reached through its COM interfaces with ctypes
alone: no package and nothing to install. It is NEVER left to speak to "Windows' default device"
(that can be a radio's sound interface, and sound sent there can key a transmitter). The
sentence is rendered into memory, and the samples are handed to whoever made the `Speaker`,
who plays them on the computer's own speaker by name (`Ctx.play_sound`).

The identifiers and the places of the functions in the interfaces were read from the Windows
SDK's own sapi.h / sapi.idl (10.0.26100) on 2026-12-08.

`backend` is what turns text into samples; tests put a stand-in there. No Qt here."""

from __future__ import annotations

import sys
import threading
import time

import numpy as np

RATE = 22_050                   # samples a second the voice is asked for
MAX_S = 12.0                    # no sentence goes on longer than this
DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


class SpeakError(Exception):
    """Why nothing can be said, in words for the operator."""


# ---- the wording of numbers -----------------------------------------------------------------------------
def bearing_words(degrees: float) -> str:
    """A bearing the way it is said on the air: 47 -> "zero four seven degrees"."""
    n = int(round(float(degrees))) % 360
    return " ".join(DIGITS[int(c)] for c in f"{n:03d}") + " degrees"


def level_words(db: float) -> str:
    """A signal reading: -42.3 -> "minus 42", 30.2 -> "30"."""
    n = int(round(float(db)))
    return f"minus {-n}" if n < 0 else str(n)


def distance_words(metres: float) -> str:
    """A distance as a person would say it: feet (rounded, never "327 feet") when near, else miles."""
    metres = max(0.0, float(metres))
    if metres < 400:
        feet = metres * 3.28084
        step = 10 if feet < 200 else 50
        n = max(step, int(round(feet / step)) * step)
        return f"{n} feet"
    miles = metres / 1609.344
    if miles < 10:
        text = f"{miles:.1f}".rstrip("0").rstrip(".")
        return "1 mile" if text == "1" else f"{text} miles"
    return f"{miles:.0f} miles"


def callsign_words(call: str) -> str:
    """A callsign letter by letter, so that no voice tries to read it as a word: "W4XYZ-9" ->
    "W 4 X Y Z dash 9". Anything else (a name) is left as it is."""
    text = call.strip().upper()
    if not text or not any(c.isdigit() for c in text) or not all(c.isalnum() or c in "-/" for c in text):
        return call.strip()
    return " ".join({"-": "dash", "/": "stroke"}.get(c, c) for c in text)


class LevelTalk:
    """When a signal reading is worth saying: the first one, and after that only when it has moved by
    `step_db` from the one last said and `gap_s` has passed. Nothing changing = nothing said."""

    def __init__(self, step_db: float = 4.0, gap_s: float = 3.0):
        self.step, self.gap = step_db, gap_s
        self.reset()

    def reset(self) -> None:
        self.said: float | None = None
        self.when = 0.0

    def due(self, db: float, now: float) -> bool:
        if self.said is not None and (abs(db - self.said) < self.step or now - self.when < self.gap):
            return False
        self.said, self.when = float(db), now
        return True


# ---- Windows' voice ---------------------------------------------------------------------------------------
class _Sapi:
    VOICE = ("96749377-3391-11d2-9ee3-00c04f797396", "6c44df74-72b9-4992-a1ec-ef996e0422d4")     # SpVoice, ISpVoice
    STREAM = ("715d9c59-4442-11d2-9605-00c04f8ee628", "12e3cca9-7518-44c5-a5e7-ba5a79cb929e")    # SpStream, ISpStream
    WAVE_FORMAT = "c31adbae-527f-4ff5-a230-f62bb61ff70c"          # SPDFID_WaveFormatEx
    SET_OUTPUT, SPEAK = 13, 20                                    # places in ISpVoice
    SEEK, SET_BASE = 5, 15                                        # places in ISpStream (IStream's Seek)
    NOT_XML = 16                                                  # SPF_IS_NOT_XML: "<" in a sentence is only a "<"

    def __init__(self):
        self._local = threading.local()                          # COM belongs to the thread that started it
        self._ole = None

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
            ole.CreateStreamOnHGlobal.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.POINTER(ctypes.c_void_p)]
            ole.CreateStreamOnHGlobal.restype = ctypes.c_long
            ole.GetHGlobalFromStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            ole.GetHGlobalFromStream.restype = ctypes.c_long
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GlobalLock.argtypes = [ctypes.c_void_p]
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            self._k32 = k32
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
        hr = ole.CoCreateInstance(clsid, None, 23, iid, ctypes.byref(p))
        if hr < 0 or not p:
            raise SpeakError(f"Windows' own voice could not be started (error {hr & 0xFFFFFFFF:08X}).")
        return p

    def _release(self, pointer) -> None:
        if pointer:
            self._method(pointer, 2)(pointer)

    def _voice(self, ole):
        voice = getattr(self._local, "voice", None)
        if voice is None:
            ole.CoInitializeEx(None, 0)                          # this thread only ever speaks: no window messages
            voice = self._local.voice = self._create(ole, self.VOICE)
        return voice

    def render(self, text: str) -> tuple[np.ndarray, int]:
        """(samples from -1 to 1, samples a second) of the sentence, made in memory. No sound."""
        import ctypes
        import struct
        import uuid
        from ctypes import wintypes

        ole = self._com()
        voice = self._voice(ole)
        base = ctypes.c_void_p()
        if ole.CreateStreamOnHGlobal(None, True, ctypes.byref(base)) < 0 or not base:
            raise SpeakError("Windows gave no memory for the voice.")
        stream = None
        try:
            stream = self._create(ole, self.STREAM)
            fmt = ctypes.create_string_buffer(uuid.UUID(self.WAVE_FORMAT).bytes_le, 16)
            wave = ctypes.create_string_buffer(struct.pack("<HHIIHHH", 1, 1, RATE, RATE * 2, 2, 16, 0), 18)
            hr = self._method(stream, self.SET_BASE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(stream, base, fmt, wave)
            if hr >= 0:
                hr = self._method(voice, self.SET_OUTPUT, ctypes.c_void_p, wintypes.BOOL)(voice, stream, True)
            if hr >= 0:
                hr = self._method(voice, self.SPEAK, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)(
                    voice, text, self.NOT_XML, None)
            if hr < 0:
                raise SpeakError("Windows has no voice to speak with (error "
                                 f"{hr & 0xFFFFFFFF:08X}): add one under Settings > Time & language > Speech.")
            size = ctypes.c_ulonglong()
            self._method(base, self.SEEK, ctypes.c_longlong, wintypes.DWORD, ctypes.POINTER(ctypes.c_ulonglong))(
                base, 0, 2, ctypes.byref(size))                  # from its end: where that is, is how much there is
            handle = ctypes.c_void_p()
            if ole.GetHGlobalFromStream(base, ctypes.byref(handle)) < 0 or not handle:
                raise SpeakError("The voice's sound could not be read back.")
            n = min(int(size.value), int(MAX_S * RATE) * 2) // 2 * 2
            at = self._k32.GlobalLock(handle)
            try:
                raw = ctypes.string_at(at, n) if at and n else b""
            finally:
                self._k32.GlobalUnlock(handle)
        finally:
            self._release(stream)
            self._release(base)
        return trim(np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0, RATE), RATE


class _Nowhere:
    """No voice (other systems)."""

    def render(self, text: str):
        raise SpeakError("Speaking is only built for Windows' own voice.")


def trim(x: np.ndarray, rate: int, quiet: float = 0.01) -> np.ndarray:
    """The sound without the silence a voice puts before and after it (a twentieth of a second kept)."""
    loud = np.flatnonzero(np.abs(x) > quiet)
    if not len(loud):
        return x[:0]
    keep = rate // 20
    return x[max(0, loud[0] - keep):loud[-1] + keep]


backend = _Sapi() if sys.platform == "win32" else _Nowhere()     # .render(text) -> (samples, rate); tests put a stand-in here


class Speaker:
    """Says sentences one after another without ever falling behind: while one is being said, only
    the NEWEST of those that arrive is kept for afterwards.

    `play(samples, rate)` is given each sentence's sound, from the speaker's own thread, and must
    return at once. `problem(words)` is told, once, when nothing can be said."""

    def __init__(self, play, problem=None, gap_s: float = 0.25):
        self.play, self.problem, self.gap = play, problem, gap_s
        self._cv = threading.Condition()
        self._waiting: str | None = None
        self._thread: threading.Thread | None = None
        self._closed = False
        self._hush = False
        self._told = False
        self.busy = False                        # a sentence is being made or said

    def say(self, text: str) -> None:
        text = " ".join(str(text).split())
        if not text or self._closed:
            return
        with self._cv:
            self._waiting = text                 # whatever was waiting is out of date now
            self._hush = False
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="speak", daemon=True)
                self._thread.start()
            self._cv.notify_all()

    def hush(self) -> None:
        """Forget what is waiting, and do not wait out the sentence being said."""
        with self._cv:
            self._waiting = None
            self._hush = True
            self._cv.notify_all()

    def close(self) -> None:
        with self._cv:
            self._closed, self._waiting = True, None
            self._cv.notify_all()

    def idle(self) -> bool:
        with self._cv:
            return self._waiting is None and not self.busy

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._waiting is None and not self._closed:
                    self.busy = False
                    self._cv.wait()
                if self._closed:
                    self.busy = False
                    return
                text, self._waiting = self._waiting, None
                self.busy = True
            try:
                samples, rate = backend.render(text)
                if len(samples):
                    self.play(samples, int(rate))
                seconds = len(samples) / float(rate) + self.gap
            except Exception as e:               # no voice, or the speaker would not take it
                seconds = 0.0
                if not self._told and self.problem is not None:
                    self._told = True
                    words = str(e) if isinstance(e, SpeakError) else f"Nothing could be said aloud: {e}"
                    try:
                        self.problem(words)
                    except Exception:
                        pass
            end = time.monotonic() + seconds     # the sentence is being heard: the next one waits its turn
            with self._cv:
                while not self._closed and not self._hush and time.monotonic() < end:
                    self._cv.wait(min(0.1, max(0.0, end - time.monotonic())))
