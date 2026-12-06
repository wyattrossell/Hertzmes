"""The operator's own sounds for alerts.

A sound is a WAV file the operator chooses; a copy is kept in `sounds\\` in the data folder, so
it goes on working when the original is moved or the memory stick is taken out. It is played on
the computer's own speaker, by name, never on "whatever Windows' default is": a radio's sound
interface must not get it. An alert with no sound of its own makes the ordinary Windows beep.

Only WAV (uncompressed, 8 to 32 bit, or 32-bit float) is read: Python reads that by itself. MP3
and the like need a decoder this program does not carry. No Qt here."""

from __future__ import annotations

import shutil
import wave
from pathlib import Path

import numpy as np

from . import config

# alert -> what it is called on the screen, in the order offered
KINDS = {"grid": "NEW GRID", "dxcc": "NEW COUNTRY", "watch": "WATCH LIST", "message": "MESSAGE FOR YOU"}
MAX_S = 8.0                     # no alert goes on longer than this
MAX_BYTES = 20 * 1024 * 1024
LEVEL = 0.8                     # the loudest sample after it is brought to a common level


def folder() -> Path:
    return config.data_dir() / "sounds"


def load(path) -> tuple[np.ndarray, int]:
    """(samples from -1 to 1, one channel; samples a second) of a WAV file, at most MAX_S of it.
    ValueError, in words for the operator, if it is not a sound this program can play."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("that file is over 20 MB: an alert should be a few seconds long")
        with wave.open(str(path), "rb") as w:
            rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
            if not 4000 <= rate <= 192_000 or channels < 1 or width not in (1, 2, 3, 4):
                raise ValueError("that WAV file is of a kind this program does not play")
            raw = w.readframes(min(w.getnframes(), int(MAX_S * rate)))
    except (wave.Error, EOFError):
        raise ValueError("that is not a WAV sound file (MP3 and the like are not read: save it as WAV)") from None
    except OSError as e:
        raise ValueError(f"the file could not be read ({e.strerror or e})") from None
    if width == 1:
        x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, np.uint8)[:len(raw) // 3 * 3].reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        x = (v - ((v & 0x800000) << 1)).astype(np.float32) / 8388608.0
    else:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648.0
    x = x[:len(x) // channels * channels].reshape(-1, channels).mean(axis=1)
    if len(x) < rate // 50:
        raise ValueError("that sound is empty")
    peak = float(np.max(np.abs(x)))
    if peak < 1e-4:
        raise ValueError("that sound is silent")
    return (x * (LEVEL / peak)).astype(np.float32), rate


def adopt(path, kind: str, into: Path | None = None) -> Path:
    """Check a file the operator chose and keep a copy of it as the sound for `kind`."""
    if kind not in KINDS:
        raise ValueError("no such alert")
    load(path)                                   # raises if it cannot be played
    into = into or folder()
    into.mkdir(parents=True, exist_ok=True)
    kept = into / f"{kind}.wav"
    if Path(path).resolve() != kept.resolve():
        shutil.copyfile(path, kept)
    return kept


def _play_real(samples: np.ndarray, rate: int, speaker: str) -> None:
    import sounddevice as sd

    from . import audio

    try:
        device = audio._find_device(sd, speaker, False)
    except RuntimeError:
        device = audio._find_device(sd, "", False)       # the one chosen is not plugged in: Windows' own
    # Windows is asked to match the file's rate to the speaker's (a shared stream otherwise refuses any
    # rate but its own); it returns at once, and a new sound cuts the last one short
    sd.play(samples, rate, device=device, extra_settings=audio._extra(sd, device))


def _stop_real() -> None:
    import sounddevice as sd

    sd.stop()


player = _play_real             # fn(samples, rate, speaker name); tests put a recorder here
stopper = _stop_real            # fn(): whatever is playing stops


def play(path, speaker: str = "") -> bool:
    """Play a sound file on the speaker named ("" = Windows' default). False if it could not be:
    the caller then falls back to the plain beep."""
    try:
        samples, rate = load(path)
        player(samples, rate, speaker)
        return True
    except Exception:
        return False


def name_of(settings_value: dict | None, kind: str) -> str:
    """What the operator called the sound for an alert (the file's own name), or ""."""
    return str((settings_value or {}).get(kind, {}).get("name", "")) if isinstance(settings_value, dict) else ""
