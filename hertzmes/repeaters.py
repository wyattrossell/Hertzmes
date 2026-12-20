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
    second), or from a radio's receive sound at another rate. Feed it a couple of seconds,
    then ask."""

    RATE = 48_000
    LOW = 1_000                 # the rate it works at: the tones are all under 255 Hz

    def __init__(self, rate: int = 48_000):
        self.RATE = int(rate)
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
        # A radio is dead silent while its squelch is shut: only the stretch with sound in it is
        # looked at, or a one-second repeater tail would be lost in the seconds of nothing round it.
        n = self.LOW // 20
        if len(x) >= 2 * n:
            loud = np.sqrt(np.mean(x[:len(x) // n * n].reshape(-1, n) ** 2, axis=1)) > 1e-4
            if loud.any() and not loud.all():
                first, last = int(np.argmax(loud)), len(loud) - int(np.argmax(loud[::-1]))
                x = x[first * n:last * n]
                if len(x) < 0.3 * self.LOW:
                    return 0.0
        x = x - x.mean()
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
        hz = np.fft.rfftfreq(len(x), 1.0 / self.LOW)
        band = (hz >= 60.0) & (hz <= 260.0)
        if not band.any() or spec[band].max() <= 0:
            return 0.0
        # A radio's sound output is weaker the lower the pitch (its own filter), so each part of
        # the spectrum is judged against what is round it, not against the whole 60 to 260 Hz.
        width = max(3, int(round(12.0 / (hz[1] - hz[0]))))
        pad = np.pad(spec, width, mode="edge")
        local = np.array([np.median(pad[i:i + 2 * width + 1]) for i in range(len(spec))])
        ratio = np.where(band, spec / np.maximum(local, 1e-30), 0.0)
        peak = int(np.argmax(ratio))
        if ratio[peak] < 40.0:                           # 16 dB over what else is down there
            return 0.0
        # the exact frequency, from the peak and its neighbours
        a, b, c = np.log(spec[peak - 1] + 1e-30), np.log(spec[peak] + 1e-30), np.log(spec[peak + 1] + 1e-30)
        shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
        f = float(hz[peak] + shift * (hz[1] - hz[0]))
        best = min(TONES, key=lambda t: abs(t - f))
        return best if abs(best - f) <= max(0.9, 0.006 * best) else 0.0


def channels(bands, covers=None) -> list:
    """Every repeater channel of the bands asked for, lowest first within each band: what a
    radio is stepped through. `covers` is (low Hz, high Hz) of each stretch the radio can
    receive; None = everything."""
    out = []
    for band in bands:
        for name, lo, hi, _off in SEGMENTS:
            if name != band:
                continue
            raster = 12_500 if lo >= 400 else 5_000
            for k in range(int(round((hi - lo) * 1e6 / raster)) + 1):
                hz = int(round(lo * 1e6)) + k * raster
                if covers is None or any(a <= hz <= b for a, b in covers):
                    out.append(hz)
    return out


def steady_noise(x: np.ndarray, rate: int = 12_000) -> bool:
    """Is this receive sound nothing but hiss? A squelch set low opens on noise and on carriers
    too weak to quiet it, and what comes out then is the receiver's own hiss: as loud in one
    twentieth of a second as in the next, and spread across the whole sound. Speech rises and
    falls, and a beep, a Morse identification or a steady tone stands out of the spectrum."""
    x = np.asarray(x, np.float64)
    n = int(rate * 0.05)
    frames = x[:len(x) // n * n].reshape(-1, n)
    if len(frames) < 8:
        return False
    db = 10 * np.log10(np.mean(frames ** 2, axis=1) + 1e-14)
    live = db > db.max() - 25                    # (the radio is silent once its squelch has shut)
    if live.sum() < 8:
        return False
    if float(np.mean(np.abs(db[live] - np.median(db[live])) < 2.0)) < 0.85:
        return False                             # it rises and falls: somebody is there
    m = 1024
    y = frames[live].reshape(-1)
    if len(y) < 4 * m:
        return True
    segs = y[:len(y) // m * m].reshape(-1, m) * np.hanning(m)
    spec = (np.abs(np.fft.rfft(segs, axis=1)) ** 2).mean(axis=0)
    hz = np.fft.rfftfreq(m, 1.0 / rate)
    # against what is round it, as for the tone: a radio's hiss is not equally loud at every pitch
    pad = np.pad(spec, 12, mode="edge")
    local = np.array([np.median(pad[i:i + 25]) for i in range(len(spec))])
    band = (hz >= 300) & (hz <= 3000)
    return bool((spec[band] / np.maximum(local[band], 1e-30)).max() < 8.0)


class RadioFinder:
    """Finding repeaters with an FM radio that has no spectrum to look at: the radio is stepped
    from channel to channel, and where its squelch opens it stays and the tone is measured
    from its sound at once (a repeater may only be up for a second or two). No Qt, no radio:
    whoever drives it tunes the radio to `want`, calls `tick` with what the radio reports and
    `sound` with its receive sound.

    A strong station opens the squelch on the channels beside its own as well, so after
    listening the channels above are tried, and the station is put in the middle of the busy
    ones. More busy channels in a row than one station can open are passed over, and a dozen
    in a row means the radio's squelch is open (`open_squelch`): nothing can be found until
    the operator closes it. A channel whose sound is only hiss is not counted as a station;
    `noise` counts those (many of them: the squelch wants turning up a little)."""

    SETTLE_S = 0.45             # on a new channel before its squelch is believed (longer than one poll)
    MEASURE_S = 2.6
    WIDEST = 5                  # more busy channels than this in a row is not one station
    OPEN = 12                   # this many in a row: the squelch is open

    def __init__(self, chans: list, rate: int = 12_000):
        self.chans = list(chans)
        self.rate = rate
        self.i = 0
        self.passes = 0
        self.state = "step"                      # step | measure (listening) | edge (how wide is it) | skip
        self.open_squelch = False
        self.noise = 0                           # times the squelch opened on nothing but hiss
        self._heard: list = []                   # the sound while listening
        self._run: list[int] = []                # indexes of the busy channels of the station in hand
        self._tone = 0.0
        self._on_since: float | None = None      # since when the radio has been on `want`
        self._meter: ToneMeter | None = None

    @property
    def want(self) -> int:
        return self.chans[self.i]

    def sound(self, block) -> None:              # any thread
        m = self._meter
        if m is not None:
            block = np.asarray(block, np.float32)
            m.feed(block)
            self._heard.append(block.copy())

    def _advance(self) -> None:
        self.i += 1
        if self.i >= len(self.chans):
            self.i, self.passes = 0, self.passes + 1
        self._on_since = None

    def _next_is_beside(self) -> bool:
        j = self.i + 1
        return j < len(self.chans) and self.chans[j] - self.chans[self.i] <= 12_500

    def _done(self):
        """The station in hand has been listened to and its width is known."""
        run, self._run = self._run, []
        self.state = "step"
        return self.chans[run[(len(run) - 1) // 2]], self._tone, len(run) > 1

    def tick(self, now: float, tuned: int, busy: bool | None):
        """Returns (channel Hz, tone Hz or 0.0, sure of the channel) when a station has been
        found and listened to, else None. Not sure of the channel: only one channel was seen
        busy, so a strong station that stopped in the meantime may be one channel higher."""
        if tuned != self.want or busy is None:
            self._on_since = None
            return None
        if self._on_since is None:
            self._on_since = now
            if self.state == "step":             # listening starts on arrival: a repeater's tail can be under a second
                self._heard = []
                self._meter = ToneMeter(self.rate)
            return None
        if self.state == "measure":
            if now - self._on_since < self.MEASURE_S:
                return None
            meter, self._meter = self._meter, None
            self._tone = meter.result(0.5) or 0.0
            heard, self._heard = self._heard, []
            hiss = not self._tone and bool(heard) and steady_noise(np.concatenate(heard), self.rate)
            self.noise += hiss
            if hiss or (not busy and not self._tone):    # only noise, or gone too soon to say anything about it
                self._run, self.state = [], "step"
                self._advance()
                return None
            if busy and self._next_is_beside():
                self.state = "edge"
                self._advance()
                return None
            found = self._done()
            self._advance()
            return found
        if now - self._on_since < self.SETTLE_S:
            return None
        if self.state == "skip":                 # past something too wide to be one station
            self._skipped = self._skipped + 1 if busy else 0
            if self._skipped >= self.OPEN - self.WIDEST:
                self.open_squelch = True
            if not busy or not self._next_is_beside():
                self.state = "step"
            self._advance()
            return None
        if self.state == "edge":
            if busy:
                self._run.append(self.i)
                if len(self._run) > self.WIDEST:
                    self._run, self.state, self._skipped = [], "skip", 0
                    self._advance()
                    return None
                if self._next_is_beside():
                    self._advance()
                    return None
            found = self._done()
            self._advance()
            return found
        if busy:                                 # the squelch has opened: listen now, before it shuts
            self._run = [self.i]
            if self._meter is None:
                self._heard, self._meter = [], ToneMeter(self.rate)
            self.state, self._on_since = "measure", now
            return None
        self._meter = None
        self._advance()
        return None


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
