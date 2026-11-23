"""HF weather fax (radiofacsimile): the charts coast guard and weather stations send by radio.

Stations such as NOJ, NMF, NMG and DDK send surface analyses, forecasts, wave charts and
satellite pictures on a timetable, as an FM tone in a USB receiver's audio: 1500 Hz for
black, 2300 Hz for white and the greys in between, one line after another. This module
turns that audio (12 kHz) into the picture and also makes the signal, for the tests.

How a chart is sent:

  * Start signal: five seconds of the tone switching between black and white 300 times a
    second (675 for IOC 288). The rate says the index of cooperation.
  * Phasing: thirty seconds of lines that are black but for a short white pulse, which
    tells the receiver where each line begins.
  * The lines: 120 a minute usually (60, 90 and 240 are also used). The number of picture
    elements across is pi times the IOC: 1809 for IOC 576, 904 for IOC 288.
  * Stop signal: five seconds at 450 switches a second, then ten seconds of black.

The receiver's sound card and the station's clock never quite agree. An error of 100
parts per million is 50 microseconds a line, which over a ten-minute chart slants the
picture by a fifth of its width. So the length of a line is measured here from the
phasing pulses (a straight-line fit to where they fall), and the lines are cut from the
audio at that length rather than the nominal one. The tuning is measured from the start
signal (its two tones should average 1900 Hz) and taken off the grey levels.

What the sources say and do not: Wikipedia's "Radiofax" article gives the start, phasing
and stop signals (300 / 675 / 450 Hz, 5 s, 30 s of "black line interrupted by a white
pulse", 5 s and 10 s of black) and black 1500 / white 2300 Hz. The width of the pulse (5 %
of a line) and its place (centred on the line boundary, half at the end of one line and
half at the start of the next) are from memory of the WMO format and not checked; if a
real station puts it at the start of the line instead, every chart comes out shifted
sideways by 2.5 % of its width, which `shift` corrects.
"""

from __future__ import annotations

import math

import numpy as np

from .dsp import FS

BLACK, WHITE = 1500.0, 2300.0
CENTER = (BLACK + WHITE) / 2
START_TONES = {576: 300.0, 288: 675.0}
STOP_TONE = 450.0
PULSE = 0.05                    # the phasing pulse, as a fraction of a line


def pixels_across(ioc: int) -> int:
    return int(math.pi * ioc)


# ---- making the signal ---------------------------------------------------------------------
def _square(t: np.ndarray, rate_hz: float) -> np.ndarray:
    return np.where(np.floor(2 * rate_hz * t) % 2 == 0, BLACK, WHITE)


def encode(image: np.ndarray, lpm: int = 120, ioc: int = 576, rate: int = FS,
           start_s: float = 5.0, phasing_s: float = 30.0, stop_s: float = 5.0,
           black_s: float = 10.0, ppm: float = 0.0, offset_hz: float = 0.0,
           lead_s: float = 0.5, amplitude: float = 0.5) -> np.ndarray:
    """A chart (rows of 0 black to 255 white) as the audio a station sends.

    `ppm` makes the sender's clock that much fast against ours, `offset_hz` mistunes."""
    img = np.asarray(image, dtype=np.float64)
    width = img.shape[1]
    line = 60.0 / lpm
    clock = 1 + ppm * 1e-6
    nphase = int(round(phasing_s / line))
    parts = [("lead", lead_s), ("start", start_s), ("phasing", nphase * line),
             ("image", img.shape[0] * line), ("stop", stop_s), ("black", black_s), ("lead", lead_s)]
    freq = []
    for name, seconds in parts:
        n = int(round(seconds / clock * rate))
        t = np.arange(n) / rate * clock             # the sender's time within this part
        if name == "lead":
            freq.append(np.full(n, np.nan))
        elif name == "start":
            freq.append(_square(t, START_TONES[ioc]))
        elif name == "stop":
            freq.append(_square(t, STOP_TONE))
        elif name == "black":
            freq.append(np.full(n, BLACK))
        elif name == "phasing":
            frac = (t / line) % 1.0
            white = (frac < PULSE / 2) | (frac >= 1 - PULSE / 2)
            freq.append(np.where(white, WHITE, BLACK))
        else:
            pos = t / line
            row = np.minimum(pos.astype(np.int64), img.shape[0] - 1)
            col = np.minimum(((pos % 1.0) * width).astype(np.int64), width - 1)
            freq.append(BLACK + (WHITE - BLACK) * img[row, col] / 255.0)
    f = np.concatenate(freq) + offset_hz
    silent = np.isnan(f)
    phase = 2 * np.pi * np.cumsum(np.where(silent, CENTER, f)) / rate
    return np.where(silent, 0.0, amplitude * np.sin(phase)).astype(np.float32)


def test_chart(height: int = 240, ioc: int = 576) -> np.ndarray:
    """Stripes, a grey scale, vertical bars and blocks of "text", for trying the decoder."""
    w = pixels_across(ioc)
    img = np.full((height, w), 255, np.uint8)
    rng = np.random.default_rng(1)
    for y in range(0, height, 40):
        img[y:y + 6] = 0                            # horizontal stripes
    for i in range(8):
        img[:, 100 + 40 * i:140 + 40 * i] = 32 * i  # a grey scale
    img[:, w // 2:w // 2 + 6] = 0                    # a vertical bar
    img[:, w - 200:w - 196] = 0
    for _ in range(int(height * 1.5)):              # "text": small dark blocks
        y, x = rng.integers(0, height - 8), rng.integers(500, w - 300)
        img[y:y + rng.integers(3, 8), x:x + rng.integers(2, 9)] = 0
    return img


# ---- the receiver ----------------------------------------------------------------------------
def _lowpass(ntaps: int, cutoff: float) -> np.ndarray:
    n = np.arange(ntaps) - (ntaps - 1) / 2
    h = np.sinc(2 * cutoff / FS * n) * np.hamming(ntaps)
    return h / h.sum()


class Decoder:
    """Receiver audio at 12 kHz in; ("start", ioc), ("phasing", ppm), ("line", y) and
    ("done", image) out."""

    WIN = 1200                  # tone detection works in tenths of a second
    START_WINS = 15             # a start tone this long (1.5 s) starts a chart
    STOP_WINS = 25              # a stop tone this long (2.5 s) ends one
    MAX_LINES = 4000

    def __init__(self, lpm: int = 120, ioc: int = 576, ppm: float = 0.0, shift: float = 0.0):
        self.lpm = lpm
        self.ioc = ioc
        self.ppm = ppm              # used when there is no phasing to measure it
        self.shift = shift          # fraction of a line to move the picture right
        self.taps = _lowpass(41, 900.0)
        self.mixer = np.exp(-2j * np.pi * np.arange(120) * CENTER / FS)   # 1900/12000 = 19/120
        self.n = 0
        self.zhist = np.zeros(len(self.taps), np.complex128)
        self.f = np.zeros(0)        # the frequency heard, sample by sample
        self.f0 = 0                 # the absolute sample number of self.f[0]
        self.win_at = 0
        self.refs = {tone: np.exp(-2j * np.pi * tone * np.arange(self.WIN) / FS)
                     for tone in (*START_TONES.values(), STOP_TONE)}
        self.offset = 0.0
        self._idle()

    def _idle(self) -> None:
        self.state = "idle"
        self.run_tone: float | None = None
        self.run = 0
        self.run_from = 0
        self.quiet = 0
        self.rows: list[np.ndarray] = []
        self.offsets: list[float] = []

    @property
    def line_samples(self) -> float:
        return 60.0 / self.lpm * FS

    @property
    def width(self) -> int:
        return pixels_across(self.ioc)

    @property
    def image(self) -> np.ndarray:
        if not self.rows:
            return np.zeros((0, self.width), np.uint8)
        return np.vstack(self.rows)

    # -- input
    def feed(self, audio: np.ndarray) -> list[tuple]:
        events: list[tuple] = []
        x = np.asarray(audio, dtype=np.float64)
        if not len(x):
            return events
        z = x * self.mixer[(self.n + np.arange(len(x))) % 120]
        self.n = (self.n + len(x)) % 120
        buf = np.concatenate((self.zhist, z))
        self.zhist = buf[len(buf) - len(self.taps):]
        h = self.taps
        y = np.convolve(buf.real, h, "valid") + 1j * np.convolve(buf.imag, h, "valid")
        f = CENTER + np.angle(y[1:] * np.conj(y[:-1])) * FS / (2 * np.pi)
        self.f = np.concatenate((self.f, f))
        end = self.f0 + len(self.f)
        while self.win_at + self.WIN <= end:
            seg = self.f[self.win_at - self.f0:self.win_at - self.f0 + self.WIN]
            self._window(self._tone(seg), seg, events)
            self.win_at += self.WIN
            self._work(events)
        self._work(events)
        self._trim()
        return events

    def start(self, ioc: int | None = None) -> list[tuple]:
        """Begin a picture here and now, without waiting for a start signal or phasing."""
        events = self._finish() if self.rows else []
        if ioc:
            self.ioc = ioc
        self.state = "image"
        self.rows = []
        self.line_len = self.line_samples / (1 + self.ppm * 1e-6)
        self.img_start = float(self.f0 + len(self.f)) + self.shift * self.line_len
        return events

    def stop(self) -> list[tuple]:
        """End the picture now (as the stop signal would)."""
        return self._finish()

    # -- tones
    def _tone(self, seg: np.ndarray) -> float | None:
        x = seg - seg.mean()
        var = float(x @ x)
        if var < len(x) * 150.0 ** 2:
            return None
        for tone, ref in self.refs.items():
            if 2 * abs(x @ ref) ** 2 / (len(x) * var) > 0.5:
                return tone
        return None

    def _window(self, tone: float | None, seg: np.ndarray, events: list[tuple]) -> None:
        if tone == self.run_tone and tone is not None:
            self.run += 1
        else:
            self.run_tone, self.run, self.run_from = tone, (1 if tone else 0), self.win_at
            if tone in START_TONES.values():
                self.offsets = []
        if tone in START_TONES.values():
            self.offsets.append(float(seg.mean()) - CENTER)
        starting = tone in START_TONES.values() and self.run == self.START_WINS
        if starting and self.state in ("idle", "image", "phasing"):
            if self.rows:
                events += self._finish()
            self.ioc = next(i for i, t in START_TONES.items() if t == tone)
            self.state = "start"
            events.append(("start", self.ioc))
        elif self.state == "start" and tone in START_TONES.values():
            self.quiet = 0
        elif self.state == "start" and self.quiet < 1:
            self.quiet += 1             # one odd tenth of a second (noise) does not end it
        elif self.state == "start":
            # The start signal is over: phasing (or the picture) follows from here.
            self.quiet = 0
            self.offset = float(np.median(self.offsets)) if self.offsets else 0.0
            self.state = "phasing"
            self.search_from = self.win_at - self.WIN
            self.tries = 0
            self.pulses: list[float] = []
            self.line_len = self.line_samples / (1 + self.ppm * 1e-6)
        elif tone == STOP_TONE and self.run == self.STOP_WINS and self.state in ("image", "phasing"):
            cut = self.run_from - 0.5 * self.line_len
            if self.state == "image":
                keep = int(max(0, math.ceil((cut - self.img_start) / self.line_len)))
                del self.rows[keep:]
            events += self._finish()

    # -- the picture
    def _level(self, a: int, b: int) -> np.ndarray:
        """Whiteness 0..1 of the samples a..b (absolute), clipped to what is held."""
        seg = self.f[max(0, a - self.f0):max(0, b - self.f0)]
        return np.clip((seg - self.offset - BLACK) / (WHITE - BLACK), 0.0, 1.0)

    def _work(self, events: list[tuple]) -> None:
        if self.state == "phasing":
            self._phasing(events)
        if self.state == "image":
            self._lines(events)

    def _phasing(self, events: list[tuple]) -> None:
        nominal = self.line_samples
        w = int(PULSE * nominal)
        end = self.f0 + len(self.f)
        while self.state == "phasing":
            if self.pulses:
                pred = self.pulses[-1] + self.line_len
            else:
                lo = int(self.search_from)
                if end < lo + nominal + 2 * w:
                    return
                s = self._level(lo, lo + int(nominal) + w)
                box = np.convolve(s, np.ones(w) / w, "valid")
                pred = lo + int(np.argmax(box)) + w / 2
            if end < pred + self.line_len + w:
                return
            a = int(pred - w)
            s = self._level(a, a + 2 * w)
            c = a + float((s * np.arange(len(s))).sum() / max(s.sum(), 1e-9)) + 0.5
            # A phasing line: white over (nearly) the whole pulse width, where the line so far
            # says it should be, and black for the rest. The half pulse where the picture
            # begins fails the first test even if the picture starts black.
            inside = self._level(int(c - 0.4 * w), int(c + 0.4 * w)).mean()
            outside = self._level(int(c + w), int(c + self.line_len - w)).mean()
            near = len(self.pulses) < 2 or abs(c - pred) < 0.1 * w
            if inside > 0.75 and outside < 0.25 and near and len(self.pulses) < 240:
                self.pulses.append(c)
                fit = self._fit()
                if fit is not None:
                    self.line_len = fit[0]
                continue
            if self.pulses:
                fit = self._fit()
                if fit is not None:
                    start = fit[1] + fit[0] * len(self.pulses)
                else:
                    start = self.pulses[-1] + self.line_len
                ppm = (nominal / self.line_len - 1) * 1e6
                events.append(("phasing", round(ppm, 1)))
                self._begin(start)
            else:
                self.tries += 1
                self.search_from += nominal
                if self.tries > 4:          # no phasing: start the picture where it was
                    self._begin(float(self.search_from - 4 * nominal))

    def _fit(self) -> tuple[float, float] | None:
        """Line length and first pulse from a straight line through the phasing pulses.

        The first pulse found is usually only half there (phasing starts in the middle of
        one), and noise can spoil others, so points far off the line are dropped and the
        line drawn again."""
        if len(self.pulses) < 4:
            return None
        k = np.arange(len(self.pulses), dtype=np.float64)
        p = np.array(self.pulses) - self.pulses[0]
        use = np.ones(len(p), bool)
        if len(p) > 5:
            use[0] = False
        for _ in range(3):
            slope, icpt = np.polyfit(k[use], p[use], 1)
            res = np.abs(p - (icpt + slope * k))
            new = res < max(2.0, 3 * float(np.median(res[use])))
            if len(p) > 5:
                new[0] = False
            if new.sum() < 4 or (new == use).all():
                break
            use = new
        if abs(slope / self.line_samples - 1) > 1e-3:
            return None
        return float(slope), float(icpt + self.pulses[0])

    def _begin(self, start: float) -> None:
        self.state = "image"
        self.rows = []
        self.img_start = start + self.shift * self.line_len

    def _lines(self, events: list[tuple]) -> None:
        end = self.f0 + len(self.f)
        width = self.width
        while True:
            a = self.img_start + len(self.rows) * self.line_len
            b = a + self.line_len
            if b + 2 > end:
                return
            lo = int(math.floor(a)) - self.f0
            seg = np.clip(self.f[max(0, lo):int(math.ceil(b)) - self.f0 + 1] - self.offset, BLACK, WHITE)
            # Each picture element is the average over its stretch of the line: the running
            # integral, read at fractional places.
            c = np.r_[0.0, np.cumsum(seg)]
            edges = (a - self.f0 - max(0, lo)) + np.arange(width + 1) * (self.line_len / width)
            integ = np.interp(edges, np.arange(len(c)), c)
            mean = np.diff(integ) / (self.line_len / width)
            row = np.clip((mean - BLACK) / (WHITE - BLACK) * 255 + 0.5, 0, 255).astype(np.uint8)
            self.rows.append(row)
            events.append(("line", len(self.rows) - 1))
            if len(self.rows) >= self.MAX_LINES:
                events += self._finish()
                return

    def _finish(self) -> list[tuple]:
        image = self.image
        had = self.state in ("image", "phasing") and len(image)
        self._idle()
        return [("done", image)] if had else []

    def _trim(self) -> None:
        end = self.f0 + len(self.f)
        keep = min(self.win_at, end - 2 * self.WIN)
        if self.state == "phasing":
            keep = min(keep, int((self.pulses[-1] if self.pulses else self.search_from)
                                 - self.line_samples))
        elif self.state == "image":
            keep = min(keep, int(self.img_start + len(self.rows) * self.line_len) - 4)
        cut = keep - self.f0
        if cut > 0:
            self.f = self.f[cut:]
            self.f0 += cut
