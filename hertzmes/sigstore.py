"""What the operator keeps about signals: bookmarks (frequencies with names), a record of
every signal found (when, how strong, what it probably was), recordings of what a receiver
delivered so that it can be listened to and decoded again later, and the text decoders
have produced. All of it lives in the data folder and needs no internet."""

from __future__ import annotations

import json
import os
import time
import wave
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import config, sdr


# ---- bookmarks ------------------------------------------------------------------------------
@dataclass
class Bookmark:
    name: str
    freq: int               # Hz
    mode: str = sdr.NFM     # one of sdr.MODES


class Bookmarks:
    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "bookmarks.json"
        self.items: list[Bookmark] = []
        for d in config.load_json(self.path, []):
            try:
                b = Bookmark(str(d["name"]), int(d["freq"]), str(d.get("mode") or sdr.NFM))
            except (KeyError, TypeError, ValueError):
                continue
            if b.mode in sdr.MODES and b.freq > 0:
                self.items.append(b)
        self._sort()

    def _sort(self) -> None:
        self.items.sort(key=lambda b: b.freq)

    def save(self) -> None:
        config.save_json(self.path, [asdict(b) for b in self.items])

    def at(self, freq: int, slack: int = 2500) -> Bookmark | None:
        return next((b for b in self.items if abs(b.freq - freq) <= slack), None)

    def put(self, name: str, freq: int, mode: str) -> Bookmark:
        """Add a bookmark, or rename / re-mode the one already on that frequency."""
        name = " ".join(name.split())[:24] or f"{freq / 1e6:.4f}"
        old = self.at(freq)
        if old is not None:
            self.items.remove(old)
        b = Bookmark(name, int(freq), mode if mode in sdr.MODES else sdr.NFM)
        self.items.append(b)
        self._sort()
        self.save()
        return b

    def remove(self, freq: int) -> bool:
        old = self.at(freq)
        if old is None:
            return False
        self.items.remove(old)
        self.save()
        return True


# ---- every signal found -----------------------------------------------------------------------
RASTER = 5000               # Hz: signals within one step of each other are the same entry


@dataclass
class Heard:
    freq: int               # Hz, on the raster
    what: str               # what it probably was
    first: float            # unix time first seen
    last: float             # unix time last seen
    count: int = 1          # how many times it was found
    best: float = 0.0       # strongest it has been, dB over the noise
    width: float = 0.0      # Hz, as last measured


class Activity:
    """A running record of the signals found, one entry per frequency."""

    def __init__(self, path: Path | None = None, keep: int = 5000):
        self.path = path or config.data_dir() / "signals_heard.json"
        self.keep = keep
        self.items: dict[int, Heard] = {}
        self._dirty = False
        self._saved = time.monotonic()
        for d in config.load_json(self.path, []):
            try:
                h = Heard(int(d["freq"]), str(d.get("what", "")), float(d["first"]), float(d["last"]),
                          int(d.get("count", 1)), float(d.get("best", 0.0)), float(d.get("width", 0.0)))
            except (KeyError, TypeError, ValueError):
                continue
            self.items[h.freq] = h

    def note(self, freq: float, width: float, snr: float, what: str, now: float, again_s: float = 60.0) -> Heard:
        """A signal was found. Seeing it again within `again_s` is the same sighting."""
        key = int(round(freq / RASTER) * RASTER)
        h = self.items.get(key)
        if h is None:
            h = self.items[key] = Heard(key, what, now, now, 1, snr, width)
        else:
            if now - h.last > again_s:
                h.count += 1
            h.last, h.best, h.width = now, max(h.best, snr), width
            h.what = what or h.what
        self._dirty = True
        return h

    def recent(self, now: float, hours: float = 24.0) -> list[Heard]:
        """Entries seen in the last `hours`, most recently seen first."""
        return sorted((h for h in self.items.values() if now - h.last <= hours * 3600), key=lambda h: -h.last)

    def save(self, force: bool = False) -> None:
        """Written at most twice a minute unless forced (it is called from the screen's timer)."""
        if not self._dirty or (not force and time.monotonic() - self._saved < 30):
            return
        if len(self.items) > self.keep:                 # the oldest sightings make room
            for h in sorted(self.items.values(), key=lambda h: h.last)[:len(self.items) - self.keep]:
                del self.items[h.freq]
        config.save_json(self.path, [asdict(h) for h in self.items.values()])
        self._dirty, self._saved = False, time.monotonic()

    def clear(self) -> None:
        self.items.clear()
        self._dirty = True
        self.save(force=True)


# ---- recordings -------------------------------------------------------------------------------
def recordings_dir() -> Path:
    d = config.data_dir() / "recordings"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Recorder:
    """Records what a receiver delivers: the samples themselves (so the stretch can be tuned,
    listened to and decoded again, in any mode) and, beside them, the audio as a WAV file
    that any player opens. One recording at a time."""

    MAX_SECONDS = 900                    # a recording stops by itself after a quarter of an hour (1.7 GB)

    def __init__(self, folder: Path | None = None):
        self.folder = folder
        self.path: Path | None = None    # the .iq file being written
        self.seconds = 0.0
        self._iq = None
        self._wav = None
        self._meta: dict = {}

    @property
    def running(self) -> bool:
        return self._iq is not None

    def start(self, centre_hz: int, freq_hz: int, mode: str, now: float, name: str = "") -> Path:
        self.stop()
        folder = self.folder or recordings_dir()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
        base = folder / f"{stamp}_{freq_hz / 1e3:.0f}kHz_{mode}"      # no dot: the three files differ by suffix
        self._meta = {"centre": int(centre_hz), "freq": int(freq_hz), "mode": mode, "rate": sdr.RATE,
                      "time": now, "name": name, "seconds": 0.0}
        self._iq = open(base.with_suffix(".iq"), "wb")
        self._wav = wave.open(str(base.with_suffix(".wav")), "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(12000)
        self.path, self.seconds = base.with_suffix(".iq"), 0.0
        return self.path

    def samples(self, iq: np.ndarray) -> None:
        """The receiver's samples at sdr.RATE (its own thread)."""
        f = self._iq
        if f is None:
            return
        f.write(np.asarray(iq, dtype=np.complex64).tobytes())
        self.seconds += len(iq) / sdr.RATE
        if self.seconds >= self.MAX_SECONDS:
            self.stop()

    def audio(self, block: np.ndarray) -> None:
        w = self._wav
        if w is not None:
            w.writeframes((np.clip(block, -1.0, 1.0) * 32000).astype("<i2").tobytes())

    def stop(self) -> Path | None:
        """End the recording. Returns its .iq file (None if nothing was being recorded)."""
        iq, wav_file, path = self._iq, self._wav, self.path
        self._iq = self._wav = None
        if iq is None:
            return None
        iq.close()
        try:
            wav_file.close()
        except Exception:
            pass
        self._meta["seconds"] = round(self.seconds, 1)
        config.save_json(path.with_suffix(".json"), self._meta)
        return path


@dataclass
class Recording:
    path: Path              # the .iq file
    freq: int
    mode: str
    centre: int
    seconds: float
    time: float

    @property
    def label(self) -> str:
        when = time.strftime("%d %b %H:%M", time.gmtime(self.time))
        return f"{when}  {self.freq / 1e6:.4f} {self.mode}  {self.seconds:.0f} s"


def recordings(folder: Path | None = None) -> list[Recording]:
    """The recordings in the data folder, newest first."""
    out = []
    for meta in sorted((folder or recordings_dir()).glob("*.json"), reverse=True):
        d = config.load_json(meta, {})
        iq = meta.with_suffix(".iq")
        try:
            if iq.is_file() and int(d["rate"]) == sdr.RATE:
                out.append(Recording(iq, int(d["freq"]), str(d["mode"]), int(d["centre"]),
                                     float(d.get("seconds") or iq.stat().st_size / 8 / sdr.RATE), float(d["time"])))
        except (KeyError, TypeError, ValueError, OSError):
            continue
    return out


def delete_recording(rec: Recording) -> bool:
    """Remove a recording's files. False if the samples are still in use (being played)."""
    try:
        os.remove(rec.path)
    except FileNotFoundError:
        pass
    except OSError:
        return False
    for suffix in (".wav", ".json"):
        try:
            os.remove(rec.path.with_suffix(suffix))
        except OSError:
            pass
    return True


class Playback:
    """A recording played back as if it were the receiver: the same five methods as
    sdr.RtlTcp, so everything that listens to a receiver listens to it. It can be tuned up
    to 100 kHz either side of where it was recorded, runs at the speed it was recorded at,
    and starts again from the beginning when it reaches the end."""

    tuner = "recording"
    min_hz, max_hz = 1, 10_000_000_000

    def __init__(self, rec: Recording, pace: float = 1.0):
        self.rec, self.pace = rec, pace
        self._f = None
        self._want = rec.centre
        self._phase = 0.0
        self._t0 = self._sent = 0.0
        self.loops = 0

    def open(self) -> None:
        try:
            self._f = open(self.rec.path, "rb")
        except OSError as e:
            raise sdr.SdrError(f"the recording could not be opened: {e}") from None
        self._t0, self._sent = time.monotonic(), 0.0

    def close(self) -> None:
        if self._f is not None:
            self._f.close()
            self._f = None

    def set_rate(self, hz: int) -> None:
        if hz != sdr.RATE:
            raise sdr.SdrError("a recording plays at the rate it was made at")

    def set_gain(self, db) -> None:
        pass

    def set_ppm(self, ppm: int) -> None:
        pass

    def set_freq(self, hz: int) -> None:
        self._want = int(hz)

    def read(self, n: int) -> np.ndarray:
        if self._f is None:
            raise sdr.SdrError("the recording is not open")
        raw = self._f.read(8 * n)
        if len(raw) < 8 * n:                     # the end: start again
            self._f.seek(0)
            self.loops += 1
            raw = self._f.read(8 * n)
            if len(raw) < 8 * n:
                raise sdr.SdrError("the recording is too short to play")
        iq = np.frombuffer(raw, dtype=np.complex64)
        shift = (self._want - self.rec.centre) / sdr.RATE
        if abs(self._want - self.rec.centre) > 100_000:
            iq = np.zeros(n, dtype=np.complex64)  # tuned right away from what was recorded: silence
        elif shift:
            turn = np.exp(-2j * np.pi * ((self._phase + shift * np.arange(n)) % 1.0)).astype(np.complex64)
            self._phase = (self._phase + shift * n) % 1.0
            iq = iq * turn
        if self.pace:
            self._sent += n / sdr.RATE / self.pace
            ahead = self._sent - (time.monotonic() - self._t0)
            if ahead > 0:
                time.sleep(min(ahead, 0.5))
        return iq


# ---- what the decoders said ---------------------------------------------------------------------
class Messages:
    """Text the decoders have produced, newest last, also appended to a file."""

    def __init__(self, path: Path | None = None, keep: int = 500):
        self.path = path or config.data_dir() / "decoded.log"
        self.keep = keep
        self.items: list[tuple[float, str, int, str]] = []     # (time, kind, frequency Hz, text)

    def add(self, kind: str, freq: int, text: str, now: float) -> None:
        self.items.append((now, kind, int(freq), text))
        del self.items[:-self.keep]
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(now))}Z\t{kind}\t{freq / 1e6:.4f}\t{text}\n")
        except OSError:
            pass
