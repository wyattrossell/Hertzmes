"""Finding the repeaters that can be heard from here, and keeping what was found.

An SDR receiver looks across the parts of the VHF and UHF bands where repeaters transmit.
Wherever a carrier comes up it listens for a moment and measures the sub-audible tone
(CTCSS) under the speech; the offset follows from where in the band the repeater is. The
list is kept (`repeaters.json` in the data folder) and can be written into a Kenwood
TM-V71A's memories or saved as a CHIRP-style CSV file for a handheld's programming software.

The band segments are the ARRL band plan's (arrl.org/band-plan, read 2026-11-23). The 70 cm
offsets (+5 MHz on 442 to 445, -5 MHz on 447 to 450) are the usual ones in the United
States, FROM MEMORY: that plan leaves 70 cm to local option. What a repeater's tone is can
only be measured while it is transmitting one; many send none on their output at all.
No Qt here."""

from __future__ import annotations

import csv
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import config
from .rig.kenwood_tmv71 import TONES

# (band, where repeaters transmit: low MHz, high MHz, their input is this many Hz away)
SEGMENTS = (
    ("10 m", 29.610, 29.700, -100_000),
    ("6 m", 51.620, 51.980, -500_000), ("6 m", 52.500, 52.980, -500_000), ("6 m", 53.500, 53.980, -500_000),
    ("2 m", 145.200, 145.500, -600_000), ("2 m", 146.610, 146.970, -600_000), ("2 m", 147.000, 147.390, 600_000),
    ("1.25 m", 223.850, 224.980, -1_600_000),
    ("70 cm", 442.000, 445.000, 5_000_000), ("70 cm", 447.000, 450.000, -5_000_000),
)
BANDS = ("2 m", "70 cm", "6 m", "1.25 m", "10 m")       # the order they are searched in


def segment_of(hz: float):
    return next((s for s in SEGMENTS if s[1] * 1e6 - 1 <= hz <= s[2] * 1e6 + 1), None)


def standard_offset(output_hz: float) -> int | None:
    """Where a repeater on this frequency listens, relative to it (None: not a repeater output)."""
    seg = segment_of(output_hz)
    return seg[3] if seg else None


def snap(hz: float) -> int:
    """The channel a carrier is on. Below 70 cm every repeater channel is a multiple of 5 kHz;
    on 70 cm they are 25 kHz apart with others half way between, so multiples of 12.5 kHz. (A
    spectrum cannot place a carrier closer than a kilohertz or so: the raster does the rest.)"""
    raster = 12_500 if hz >= 400e6 else 5_000
    return int(round(hz / raster) * raster)


def windows(bands, rate: float) -> list:
    """Centre frequencies to listen on, so that pieces `rate` Hz wide cover every repeater
    segment of the bands asked for (the outer tenth of each piece is not trusted)."""
    span = rate * 0.8
    out = []
    for band in bands:
        for name, lo, hi, _off in SEGMENTS:
            if name != band:
                continue
            lo, hi = lo * 1e6, hi * 1e6
            n = max(1, int(np.ceil((hi - lo) / span)))
            width = (hi - lo) / n
            out += [int(lo + width * (k + 0.5)) for k in range(n)]
    return out


def carriers(db: np.ndarray, centre: float, rate: float, min_snr: float = 12.0) -> list:
    """Channels with a carrier in a spectrum (dB, lowest frequency first, across `rate` Hz
    about `centre`): (channel Hz, dB above the floor), the strongest first. Only inside the
    repeater segments, and not in the outer tenth of the spectrum."""
    n = len(db)
    floor = float(np.median(db))
    bin_hz = rate / n
    found: dict[int, float] = {}
    edge = int(n * 0.1)
    for i in np.nonzero(db[edge:n - edge] > floor + min_snr)[0] + edge:
        if db[i] < db[i - 1] or db[i] < db[i + 1]:
            continue                             # not the top of its hump
        hz = centre + (i - n / 2) * bin_hz
        if abs(hz - centre) < 3 * bin_hz:
            continue                             # the receiver's own centre spike
        ch = snap(hz)
        if segment_of(ch) is not None:
            found[ch] = max(found.get(ch, -1e9), float(db[i] - floor))
    return sorted(found.items(), key=lambda kv: -kv[1])


class ToneMeter:
    """Finds the CTCSS tone in an FM signal from its discriminator output (48,000 samples a
    second). Feed it a couple of seconds, then ask."""

    RATE = 48_000
    LOW = 1_000                 # the rate it works at: the tones are all under 255 Hz

    def __init__(self):
        self._kept: list[np.ndarray] = []
        self._part = np.zeros(0, np.float32)
        self._sum, self._n = 0.0, 0

    @property
    def seconds(self) -> float:
        return sum(len(k) for k in self._kept) / self.LOW

    @property
    def offset_hz(self) -> float:
        """How far the carrier is from where the receiver is tuned (above it if positive): an FM
        signal's discriminator output averages to exactly that."""
        return self._sum / self._n * self.RATE / (2 * np.pi) if self._n else 0.0

    def feed(self, disc: np.ndarray) -> None:
        self._sum += float(np.sum(disc, dtype=np.float64))
        self._n += len(disc)
        x = np.concatenate([self._part, np.asarray(disc, np.float32)])
        step = self.RATE // self.LOW
        whole = len(x) // step * step
        self._part = x[whole:]
        if whole:
            self._kept.append(x[:whole].reshape(-1, step).mean(axis=1))       # averaged down: speech mostly cancels

    def result(self, least_s: float = 1.5) -> float | None:
        """The tone in Hz, 0.0 if there is none, None if there is not enough to say yet."""
        if self.seconds < least_s:
            return None
        x = np.concatenate(self._kept)
        x = x - x.mean()
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
        hz = np.fft.rfftfreq(len(x), 1.0 / self.LOW)
        band = (hz >= 60.0) & (hz <= 260.0)
        if not band.any() or spec[band].max() <= 0:
            return 0.0
        floor = float(np.median(spec[band]))
        peak = int(np.argmax(np.where(band, spec, 0.0)))
        if spec[peak] < 40.0 * max(floor, 1e-20):        # 16 dB over what else is down there
            return 0.0
        # the exact frequency, from the peak and its neighbours
        a, b, c = np.log(spec[peak - 1] + 1e-30), np.log(spec[peak] + 1e-30), np.log(spec[peak + 1] + 1e-30)
        shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
        f = float(hz[peak] + shift * (hz[1] - hz[0]))
        best = min(TONES, key=lambda t: abs(t - f))
        return best if abs(best - f) <= max(0.9, 0.006 * best) else 0.0


@dataclass
class Repeater:
    out: int                    # Hz it transmits on
    offset: int                 # its input is this far from that
    tone: float = 0.0           # CTCSS measured on its output (0 = none heard: it may still need one)
    name: str = ""
    heard: int = 0              # how many times it has been found
    last: float = 0.0
    snr: float = 0.0

    @property
    def band(self) -> str:
        seg = segment_of(self.out)
        return seg[0] if seg else ""

    def line(self) -> str:
        shift = f"{self.offset / 1e6:+.3f}".rstrip("0").rstrip(".") if self.offset else "simplex"
        tone = f"{self.tone:5.1f} Hz" if self.tone else " no tone"
        when = time.strftime("%H:%M", time.gmtime(self.last)) + "Z" if self.last else ""
        return f"{self.out / 1e6:8.4f}  {shift:>6}  {tone}  x{self.heard:<3} {when} {self.name}".rstrip()


class Book:
    """The repeaters found so far."""

    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "repeaters.json"
        self.items: list[Repeater] = []
        known = set(Repeater.__dataclass_fields__)
        for d in config.load_json(self.path, []):
            try:
                self.items.append(Repeater(**{k: v for k, v in d.items() if k in known}))
            except TypeError:
                continue

    def save(self) -> None:
        config.save_json(self.path, [asdict(r) for r in self.items])

    def note(self, out_hz: int, tone: float | None, snr: float, now: float) -> Repeater:
        """A carrier was found on a repeater channel (and perhaps its tone measured)."""
        r = next((r for r in self.items if abs(r.out - out_hz) < 6_000), None)      # the one carrier, not two
        if r is None:
            r = Repeater(int(out_hz), standard_offset(out_hz) or 0)
            self.items.append(r)
            self.items.sort(key=lambda r: r.out)
        r.heard += 1
        r.last, r.snr = now, max(r.snr, snr)
        if tone:
            r.tone = float(tone)                 # a tone once measured is kept; "none heard" does not erase it
        self.save()
        return r

    def keep(self, new: "Repeater") -> "Repeater":
        """Put a repeater from somewhere else (the imported directory) on the list. One already
        there on that channel is filled in from it, not doubled."""
        r = next((r for r in self.items if abs(r.out - new.out) < 6_000), None)
        if r is None:
            self.items.append(new)
            self.items.sort(key=lambda r: r.out)
            r = new
        else:
            r.name = r.name or new.name
            r.tone = r.tone or new.tone
            if new.offset:
                r.offset = new.offset
        self.save()
        return r

    def remove(self, out_hz: int) -> None:
        self.items = [r for r in self.items if r.out != out_hz]
        self.save()

    def clear(self) -> None:
        self.items = []
        self.save()

    def export_chirp(self, path: Path) -> int:
        """A CSV file in the layout the CHIRP programming software reads (and many others
        import): one memory per repeater, from channel 1. Returns how many were written."""
        cols = ["Location", "Name", "Frequency", "Duplex", "Offset", "Tone", "rToneFreq", "cToneFreq", "DtcsCode",
                "DtcsPolarity", "Mode", "TStep", "Skip", "Comment", "URCALL", "RPT1CALL", "RPT2CALL", "DVCODE"]
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for i, r in enumerate(self.items, 1):
                w.writerow([i, (r.name or f"{r.out / 1e6:.3f}".replace(".", ""))[:7], f"{r.out / 1e6:.6f}",
                            "+" if r.offset > 0 else "-" if r.offset < 0 else "", f"{abs(r.offset) / 1e6:.6f}",
                            "Tone" if r.tone else "", f"{r.tone or 88.5:.1f}", f"{r.tone or 88.5:.1f}", "023", "NN",
                            "FM", "5.00" if r.out % 5000 == 0 else "12.50", "",
                            f"heard {r.heard} time(s); tone {'measured' if r.tone else 'not heard'}", "", "", "", ""])
        return len(self.items)
