"""Hearing again what has just gone by.

A transmission is often over before anyone can press a record button. So while the SCAN page
looks at a receiver, the last half minute of everything it delivers is kept in memory (`Ring`).
When the picture is frozen, that half minute is frozen with it (`Frozen`): a tap on a
transmission in the frozen waterfall says which frequency and how long ago, and the sound of
exactly that is made from what was kept, in whichever listening mode is chosen, as often as
wanted.

Each stretch listened to again is saved as an ordinary WAV sound file (`Clips`): only the ten
newest are kept, the oldest making way, so the folder never grows. A clip worth keeping is
copied out to a folder of the operator's (EXPORT).

What is kept is the receiver's own samples at 8 bits, as a HackRF or an RTL-SDR sends them:
half a megabyte a second at 240 kHz, five at a HackRF's 2.4 MHz (150 MB for the half minute).
A radio heard through a sound card has no samples to keep: there the sound itself is kept, by
the sound-card engine. No Qt here."""

from __future__ import annotations

import shutil
import threading
import time
import wave
from pathlib import Path

import numpy as np

from . import config, sdr
from .dsp import FS, FirDecimator, lowpass_taps

SECONDS = 30.0                  # how much is kept
CLIP_S = 20.0                   # the longest stretch played (and saved) from one tap
KEEP = 10                       # clips kept; the oldest is overwritten


class Ring:
    """The last `seconds` of what a receiver delivered. `add` is called on the receiver's
    thread with every block; `freeze` hands over what is there."""

    def __init__(self, seconds: float = SECONDS):
        self.seconds = float(seconds)
        self._blocks: list = []                  # (time of its last sample, centre Hz, rate, int8 I/Q pairs, scale)
        self._lock = threading.Lock()

    def add(self, iq: np.ndarray, centre: float, rate: float, now: float | None = None) -> None:
        now = time.time() if now is None else now
        x = np.asarray(iq, dtype=np.complex64)
        peak = float(np.max(np.abs(x.view(np.float32)))) if len(x) else 0.0
        scale = 127.0 / peak if peak > 0 else 1.0
        packed = np.round(x.view(np.float32) * scale).astype(np.int8)
        with self._lock:
            self._blocks.append((now, float(centre), float(rate), packed, scale))
            while self._blocks and now - self._blocks[0][0] > self.seconds:
                self._blocks.pop(0)

    def clear(self) -> None:
        with self._lock:
            self._blocks = []

    @property
    def held_s(self) -> float:
        with self._lock:
            return sum(len(b[3]) / 2 / b[2] for b in self._blocks)

    def freeze(self) -> "Frozen":
        with self._lock:
            return Frozen(list(self._blocks))


class Frozen:
    """A half minute of a receiver, held still."""

    def __init__(self, blocks: list):
        self.blocks = blocks

    @property
    def end(self) -> float:
        return self.blocks[-1][0] if self.blocks else 0.0

    @property
    def start(self) -> float:
        if not self.blocks:
            return 0.0
        t, _c, rate, packed, _s = self.blocks[0]
        return t - len(packed) / 2 / rate

    def span_at(self, when: float) -> tuple[float, float] | None:
        """(lowest, highest) Hz that was being received at a moment, or None if that moment was not kept."""
        for t, centre, rate, packed, _s in self.blocks:
            if t - len(packed) / 2 / rate <= when <= t:
                return centre - rate / 2, centre + rate / 2
        return None

    def reach(self, freq: float, mode: str) -> float:
        """Hz either side of a frequency that a listening mode needs."""
        return 100_000.0 if mode == sdr.WFM else 10_000.0

    def covers(self, freq: float, when: float, mode: str = sdr.NFM) -> bool:
        span = self.span_at(min(max(when, self.start), self.end)) if self.blocks else None
        return span is not None and span[0] + self.reach(freq, mode) <= freq <= span[1] - self.reach(freq, mode)

    def audio(self, freq: float, mode: str, start: float, seconds: float = CLIP_S,
              quiet: float | None = None) -> np.ndarray:
        """The sound (12,000 samples a second, -1 to 1) of one frequency from `start` on, as the
        listening mode `mode` hears it. Empty when that frequency was not being received then.
        With `quiet` given, narrow FM is squelched at that level as it is live; without it the
        squelch is left open, so that a weak transmission is heard however rough it is."""
        start = min(max(start, self.start), self.end)
        out: list = []
        demod = sdr.Demod(mode)
        demod.nfm.quiet = quiet if quiet is not None else 1e9
        front = None
        n_in = 0
        got = 0.0
        last = None
        for t, centre, rate, packed, scale in self.blocks:
            n = len(packed) // 2
            begin = t - n / rate
            if t <= start or got >= seconds:
                continue
            if last is not None and (centre, rate) != last:
                break                            # the receiver was moved: the stretch ends there
            if not centre - rate / 2 + self.reach(freq, mode) <= freq <= centre + rate / 2 - self.reach(freq, mode):
                break
            last = (centre, rate)
            x = (packed.astype(np.float32) / scale).view(np.complex64)
            skip = int(max(0.0, start - begin) * rate)
            x = x[skip:]
            if not len(x):
                continue
            # put the wanted frequency where the demodulator expects it: `offset` above the middle
            shift = freq - centre - sdr.offset_for(mode)
            k = n_in + np.arange(len(x))
            n_in += len(x)
            x = (x * np.exp(-2j * np.pi * (shift / rate) * k)).astype(np.complex64)
            if int(round(rate)) != sdr.RATE:     # a HackRF's ten times as much: down to what is listened to
                factor = int(round(rate / sdr.RATE))
                if front is None:
                    front = FirDecimator(lowpass_taps(81, sdr.RATE / 2.0, rate), factor, dtype=np.complex64)
                x = front.process(x)
            for i in range(0, len(x), sdr.CHUNK):
                a = demod.process(x[i:i + sdr.CHUNK])
                if len(a):
                    out.append(a)
            got += (n - skip) / rate
        if not out:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(out)[:int(seconds * FS)].astype(np.float32)


# ---- clips ----------------------------------------------------------------------------------------
def clips_dir() -> Path:
    return config.data_dir() / "clips"


def export_dir() -> Path:
    return Path.home() / "Documents" / "Hertzmes" / "clips"


def write_wav(path: Path, audio: np.ndarray, rate: int = FS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes())


class Clip:
    def __init__(self, path: Path):
        self.path = Path(path)

    @property
    def seconds(self) -> float:
        try:
            with wave.open(str(self.path), "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except (wave.Error, OSError, EOFError):
            return 0.0

    @property
    def label(self) -> str:
        """`clip_20261203_141502_146.5200MHz_NFM` -> `14:15:02  146.5200 NFM  12 s`."""
        parts = self.path.stem.split("_")
        try:
            when = f"{parts[2][:2]}:{parts[2][2:4]}:{parts[2][4:6]}"
            return f"{when}  {parts[3].replace('MHz', '')} {parts[4]}  {self.seconds:.0f} s"
        except IndexError:
            return self.path.stem

    def read(self) -> tuple[np.ndarray, int]:
        with wave.open(str(self.path), "rb") as w:
            raw, rate = w.readframes(w.getnframes()), w.getframerate()
        return np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0, rate


class Clips:
    """The stretches listened to again, as WAV files: the `keep` newest only."""

    def __init__(self, folder: Path | None = None, keep: int = KEEP):
        self.folder, self.keep = folder, keep

    def _dir(self) -> Path:
        return self.folder or clips_dir()

    def items(self) -> list[Clip]:
        """The one made last first."""
        d = self._dir()
        if not d.is_dir():
            return []

        def made(p: Path):
            try:
                return p.stat().st_mtime_ns, p.name
            except OSError:
                return 0, p.name
        return [Clip(p) for p in sorted(d.glob("clip_*.wav"), key=made, reverse=True)]

    def save(self, audio: np.ndarray, freq: float, mode: str, when: float) -> Clip | None:
        if len(audio) < FS // 4:                 # under a quarter of a second: nothing worth keeping
            return None
        stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime(when))
        base = f"clip_{stamp}_{freq / 1e6:.4f}MHz_{mode}"
        path, n = self._dir() / f"{base}.wav", 1
        while path.exists():                     # the same moment listened to again on another frequency or twice
            n += 1
            path = self._dir() / f"{base}_{n}.wav"
        write_wav(path, audio)
        for old in self.items()[self.keep:]:     # the oldest make way
            try:
                old.path.unlink()
            except OSError:
                pass
        return Clip(path)

    def export(self, clip: Clip, into: Path | None = None) -> Path:
        """Copy a clip to a folder of the operator's, where nothing overwrites it."""
        into = Path(into) if into else export_dir()
        into.mkdir(parents=True, exist_ok=True)
        dest, n = into / clip.path.name, 1
        while dest.exists():
            n += 1
            dest = into / f"{clip.path.stem} ({n}).wav"
        shutil.copyfile(clip.path, dest)
        return dest
