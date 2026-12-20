"""SSTV (slow-scan television): encoder and streaming decoder.

Analogue SSTV sends a picture one line at a time as an audio tone whose
frequency is the brightness: 1500 Hz black to 2300 Hz white, with 1200 Hz sync
pulses. A digital header (the VIS code) at the start names the mode. Every mode
has a fixed picture size and duration, so there is nothing to compress: the
choice of mode is the trade between speed and resolution.

Timings follow the published mode specifications (N7CXI, "Proposal for SSTV Mode
Specifications").

The PD modes (G4IJE; PD120 is what the International Space Station sends) put two
picture lines into every transmitted line: one long sync pulse, then the brightness
of the first line, the two colour-difference signals shared by the pair, and the
brightness of the second line. For them `Mode.rows` is 2, and `Decoder.line` and the
("line", y) events still count picture lines: two arrive together.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .dsp import FS, lowpass_taps

BLACK, WHITE, SYNC = 1500.0, 2300.0, 1200.0
VIS_BIT = 0.030
LINES_KEEP_S = 4.6           # sound kept while nothing is being received: five lines of the slowest mode
LINES_PICTURE = 0.9          # share of the time between those pulses that must be picture (1500 Hz and up)
LINES_NEED = 5               # sync pulses in a row, one line apart, that name a mode without its header


@dataclass(frozen=True)
class Mode:
    name: str
    vis: int
    width: int
    height: int
    kind: str                 # "martin" | "scottie" | "robot36" | "pd"
    scan_ms: float            # one colour scan (Robot: the luminance scan)

    def segments(self, y: int) -> list[tuple]:
        """One transmitted line as ("tone", ms, Hz) and ("scan", ms, channel) pieces. y is the
        picture line it starts with."""
        s = self.scan_ms
        if self.kind == "pd":     # picture lines y ("Y") and y + 1 ("Y2") share their colour
            return [("tone", 20.0, SYNC), ("tone", 2.08, BLACK), ("scan", s, "Y"), ("scan", s, "RY"),
                    ("scan", s, "BY"), ("scan", s, "Y2")]
        if self.kind == "martin":
            return [("tone", 4.862, SYNC), ("tone", 0.572, BLACK), ("scan", s, "G"),
                    ("tone", 0.572, BLACK), ("scan", s, "B"), ("tone", 0.572, BLACK),
                    ("scan", s, "R"), ("tone", 0.572, BLACK)]
        if self.kind == "scottie":
            return [("tone", 1.5, BLACK), ("scan", s, "G"), ("tone", 1.5, BLACK), ("scan", s, "B"),
                    ("tone", 9.0, SYNC), ("tone", 1.5, BLACK), ("scan", s, "R")]
        even = y % 2 == 0     # Robot 36: R-Y on even lines, B-Y on odd, half the scan time
        return [("tone", 9.0, SYNC), ("tone", 3.0, BLACK), ("scan", s, "Y"),
                ("tone", 4.5, BLACK if even else WHITE), ("tone", 1.5, 1900.0),
                ("scan", s / 2, "RY" if even else "BY")]

    @property
    def prefix_ms(self) -> float:
        """Scottie modes send one extra sync pulse before the first line."""
        return 9.0 if self.kind == "scottie" else 0.0

    @property
    def rows(self) -> int:
        """Picture lines carried by one transmitted line."""
        return 2 if self.kind == "pd" else 1

    @property
    def line_ms(self) -> float:
        """One transmitted line (a PD mode's holds two picture lines)."""
        return sum(seg[1] for seg in self.segments(0))

    @property
    def sync_at_ms(self) -> float:
        """Where the sync pulse starts within a line."""
        at = 0.0
        for kind, ms, what in self.segments(0):
            if kind == "tone" and what == SYNC:
                return at
            at += ms
        return 0.0

    @property
    def sync_ms(self) -> float:
        return {"martin": 4.862, "pd": 20.0}.get(self.kind, 9.0)

    @property
    def seconds(self) -> float:
        """Whole transmission including the VIS header."""
        lines = self.height // self.rows
        return 0.3 + 0.01 + 0.3 + 10 * VIS_BIT + (self.prefix_ms + lines * self.line_ms) / 1000


MODES = {m.name: m for m in [
    Mode("Robot 36", 8, 320, 240, "robot36", 88.0),
    Mode("Martin M2", 40, 320, 256, "martin", 73.216),
    Mode("Scottie S2", 56, 320, 256, "scottie", 88.064),
    Mode("Scottie S1", 60, 320, 256, "scottie", 138.240),
    Mode("Martin M1", 44, 320, 256, "martin", 146.432),
    Mode("PD90", 99, 320, 256, "pd", 170.240),        # 532 us a pixel
    Mode("PD120", 95, 640, 496, "pd", 121.600),       # 190 us a pixel
    Mode("PD180", 96, 640, 496, "pd", 183.040),       # 286 us a pixel
]}
_BY_VIS = {m.vis: m for m in MODES.values()}


def by_speed() -> list[Mode]:
    return sorted(MODES.values(), key=lambda m: m.seconds)


# ---- colour ---------------------------------------------------------------------
def _rgb_to_yuv(rgb: np.ndarray):
    r, g, b = (rgb[..., i].astype(np.float64) for i in range(3))
    y = 16.0 + 0.003906 * (65.738 * r + 129.057 * g + 25.064 * b)
    ry = 128.0 + 0.003906 * (112.439 * r - 94.154 * g - 18.285 * b)
    by = 128.0 + 0.003906 * (-37.945 * r - 74.494 * g + 112.439 * b)
    return y, ry, by


def _yuv_to_rgb(y, ry, by) -> np.ndarray:
    y, cr, cb = y - 16.0, ry - 128.0, by - 128.0
    rgb = np.stack([1.164 * y + 1.596 * cr, 1.164 * y - 0.813 * cr - 0.391 * cb,
                    1.164 * y + 2.018 * cb], axis=-1)
    return np.clip(np.round(rgb), 0, 255).astype(np.uint8)


# ---- encoder -----------------------------------------------------------------------
def _vis_segments(code: int) -> list[tuple[float, float]]:
    bits = [(code >> i) & 1 for i in range(7)]
    bits.append(sum(bits) & 1)                              # even parity
    out = [(300.0, 1900.0), (10.0, SYNC), (300.0, 1900.0), (30.0, SYNC)]
    out += [(30.0, 1100.0 if b else 1300.0) for b in bits]
    return out + [(30.0, SYNC)]


def encode(image: np.ndarray, mode: Mode, amplitude: float = 0.5) -> np.ndarray:
    """Audio at 12 kHz for a uint8 [height, width, 3] RGB picture sized for the mode."""
    if image.shape != (mode.height, mode.width, 3) or image.dtype != np.uint8:
        raise ValueError(f"{mode.name} needs a uint8 image of {mode.width}x{mode.height}")
    durations: list[float] = []            # ms
    freqs: list[np.ndarray] = []
    for ms, f in _vis_segments(mode.vis):
        durations.append(ms)
        freqs.append(np.array([f]))
    if mode.prefix_ms:
        durations.append(mode.prefix_ms)
        freqs.append(np.array([SYNC]))
    img = image.astype(np.float64)
    channel = {"R": img[..., 0], "G": img[..., 1], "B": img[..., 2]}
    if mode.kind == "robot36":
        y, ry, by = _rgb_to_yuv(image)
        pair = np.arange(mode.height) // 2 * 2
        nxt = np.minimum(pair + 1, mode.height - 1)
        channel = {"Y": y, "RY": (ry[pair] + ry[nxt]) / 2, "BY": (by[pair] + by[nxt]) / 2}
    elif mode.kind == "pd":                # one entry for each pair of picture lines
        y, ry, by = _rgb_to_yuv(image)
        channel = {"Y": y[0::2], "Y2": y[1::2], "RY": (ry[0::2] + ry[1::2]) / 2,
                   "BY": (by[0::2] + by[1::2]) / 2}
    for line in range(mode.height // mode.rows):
        for kind, ms, what in mode.segments(line * mode.rows):
            durations.append(ms)
            freqs.append(np.array([what]) if kind == "tone"
                         else BLACK + (WHITE - BLACK) * channel[what][line] / 255.0)
    # every tone or pixel is an "atom" with a start time; each sample takes the atom it falls in
    counts = np.array([len(f) for f in freqs])
    atom_ms = np.repeat(np.array(durations) / counts, counts)
    starts = np.concatenate([[0.0], np.cumsum(atom_ms)]) / 1000.0
    n = int(round(starts[-1] * FS))
    idx = np.searchsorted(starts, (np.arange(n) + 0.5) / FS, side="right") - 1
    f = np.concatenate(freqs)[np.clip(idx, 0, len(atom_ms) - 1)]
    sig = np.sin(np.cumsum(2 * np.pi * f / FS))
    k = 60
    ramp = 0.5 * (1 - np.cos(np.pi * np.arange(k) / k))
    sig[:k] *= ramp
    sig[-k:] *= ramp[::-1]
    return (amplitude * sig).astype(np.float32)


# ---- decoder ------------------------------------------------------------------------
_TAPS = lowpass_taps(49, 900.0, FS)
_DELAY = (len(_TAPS) - 1) // 2


class Decoder:
    """Streaming SSTV receiver. feed() 12 kHz audio; read the picture from `image`."""

    def __init__(self):
        self.auto = True                      # name the mode from the line timing when the header was missed
        self.reset()

    def reset(self) -> None:
        self._lines_from = 0                  # absolute index the line-timing search has reached
        self.mode: Mode | None = None
        self.image: np.ndarray | None = None
        self.line = 0
        self.active = False
        self._n = 0                           # samples consumed (for the mixer phase)
        self._tail = np.zeros(len(_TAPS) - 1, dtype=np.complex128)
        self._prev = 0j
        self._f = np.zeros(0)                 # demodulated frequency, Hz
        self._base = 0                        # absolute index of self._f[0]
        self._scan_from = 0                   # absolute index VIS search has reached
        self._tune = 0.0                      # how far off-frequency the signal is, Hz
        self._t0 = 0.0                        # absolute sample time of the next line's start
        self._rate = 0.0                      # timing drift, samples per line
        self._manual = False
        self._chroma: dict = {}

    def start(self, mode_name: str) -> None:
        """Receive in a given mode without waiting for a VIS header."""
        keep = (self._n, self._tail, self._prev, self._f, self._base)
        self.reset()
        self._n, self._tail, self._prev, self._f, self._base = keep
        # the first sync pulse may be anywhere within a line: start half a line ahead and
        # search the whole line around that point
        mode = MODES[mode_name]
        self._begin(mode, self._base + len(self._f) + mode.line_ms * FS / 2000, manual=True)

    # -- demodulation -----------------------------------------------------------------
    def _demod(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        t = (self._n + np.arange(n)) / FS
        self._n += n
        z = np.concatenate([self._tail, x * np.exp(-2j * np.pi * 1900.0 * t)])
        self._tail = z[-(len(_TAPS) - 1):]
        y = np.convolve(z, _TAPS, mode="valid")
        prev = np.concatenate([[self._prev], y[:-1]])
        self._prev = y[-1]
        return 1900.0 + np.angle(y * np.conj(prev)) * FS / (2 * np.pi)

    def _mean(self, c: np.ndarray, a, b):
        """Mean of the demodulated frequency over [a, b) (buffer-relative, fractional)."""
        idx = np.arange(len(c))
        return (np.interp(b, idx, c) - np.interp(a, idx, c)) / np.maximum(np.asarray(b) - a, 1e-9)

    # -- feed ---------------------------------------------------------------------------
    def feed(self, x: np.ndarray) -> list[tuple]:
        if not len(x):
            return []
        self._f = np.concatenate([self._f, self._demod(np.asarray(x, dtype=np.float64))])
        events: list[tuple] = []
        if not self.active:
            self._find_vis(events)
        if not self.active and self.auto:
            self._find_lines(events)
        if self.active:
            self._decode_lines(events)
        if not self.active:                    # keep only what the searches still need
            drop = max(0, len(self._f) - int((LINES_KEEP_S if self.auto else 1.2) * FS))
            if drop:
                self._f = self._f[drop:]
                self._base += drop
        return events

    # -- VIS header -----------------------------------------------------------------------
    def _find_vis(self, events: list) -> None:
        f = self._f
        bit = int(VIS_BIT * FS)                # 360 samples
        need = 11 * bit + int(0.25 * FS)
        lo = max(self._scan_from - self._base, int(0.25 * FS))
        hi = len(f) - 10 * bit - 1
        if hi <= lo:
            return
        c = np.concatenate([[0.0], np.cumsum(f)])
        step = 12                              # 1 ms
        starts = np.arange(lo, hi, step)       # candidate first sample of the start bit
        if not len(starts):
            return
        self._scan_from = self._base + int(starts[-1]) + step

        def win(offset_bits: float, length_bits: float = 0.6):
            a = starts + int((offset_bits + (1 - length_bits) / 2) * bit)
            return (c[a + int(length_bits * bit)] - c[a]) / int(length_bits * bit)

        lead_a, lead_b = starts - int(0.22 * FS), starts - int(0.03 * FS)
        leader = (c[lead_b] - c[lead_a]) / (lead_b - lead_a)
        tune = leader - 1900.0
        ok = (np.abs(tune) < 80) & (np.abs(win(0) - tune - SYNC) < 60) & (np.abs(win(9) - tune - SYNC) < 60)
        if not ok.any():
            return
        bits = np.stack([win(1 + i) - tune for i in range(8)])
        is_one = np.abs(bits - 1100.0) < 60
        is_zero = np.abs(bits - 1300.0) < 60
        ok &= (is_one | is_zero).all(axis=0) & (is_one.sum(axis=0) % 2 == 0)
        hits = np.nonzero(ok)[0]
        if not len(hits):
            return
        # several neighbouring candidates match; the middle one is closest to the true edge
        first = hits[0]
        run = hits[(hits - first) < 3 * (bit // step)]
        k = int(run[len(run) // 2])
        code = int(sum(int(is_one[i, k]) << i for i in range(7)))
        mode = _BY_VIS.get(code)
        if mode is None:
            return
        self._tune = float(tune[k])
        # sharpen the timing: the leader -> start-bit edge is where the tone crosses half way
        s0 = int(starts[k])
        i = np.arange(max(0, s0 - 240), min(len(f) - 12, s0 + 120))
        low = np.nonzero((c[i + 12] - c[i]) / 12 - self._tune < 1550.0)[0]
        edge = float(i[low[0]] + 6) if len(low) else float(s0)
        self._begin(mode, self._base + edge + 10 * bit)
        events.append(("start", mode.name))

    # -- no header: the mode from the line timing ------------------------------------------
    def _find_lines(self, events: list) -> None:
        """A transmission joined part-way has no header to read. Every mode sends a 1200 Hz sync pulse
        once a line, and no two modes here have the same line length: LINES_NEED pulses in a row, each
        of the mode's own length and one line apart, name the mode, and the picture is picked up from
        the next line (as START does for a mode chosen by hand)."""
        f = self._f
        if self._base + len(f) - self._lines_from < int(0.5 * FS) or len(f) < int(0.7 * FS):
            return                              # looked at twice a second, not on every block
        self._lines_from = self._base + len(f)
        box = 18                                # 1.5 ms
        c = np.concatenate([[0.0], np.cumsum(f)])
        sm = (c[box:] - c[:-box]) / box         # sm[i] = mean of f[i:i + box]
        low = ((sm > 1090.0) & (sm < 1310.0)).astype(np.int8)
        d = np.diff(np.concatenate([[0], low, [0]]))
        starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
        widths = (ends - starts + box) * 1000.0 / FS            # ms, roughly the pulse itself
        for mode in sorted(MODES.values(), key=lambda m: m.line_ms):
            per = mode.line_ms * FS / 1000
            fit = (widths > 0.55 * mode.sync_ms) & (widths < 1.7 * mode.sync_ms)
            t = starts[fit]
            if len(t) < LINES_NEED:
                continue
            tol = 12.0 + 0.001 * per            # 1 ms and a sound card 0.1 % off
            for first in range(len(t) - LINES_NEED + 1):
                chain = [int(t[first])]
                for _ in range(LINES_NEED - 1):
                    k = int(np.searchsorted(t, chain[-1] + per - tol))
                    if k >= len(t) or t[k] > chain[-1] + per + tol:
                        break
                    chain.append(int(t[k]))
                if len(chain) < LINES_NEED:
                    continue
                # the last LINES_NEED pulses fit this mode: how far off tune, then start at the next line
                level = np.mean([np.mean(f[s + box:s + box + max(6, int(0.5 * mode.sync_ms * FS / 1000))])
                                 for s in chain])
                if abs(level - SYNC) > 90:
                    continue
                # between its pulses a picture is all picture: 1500 Hz and up. A signal that merely sits
                # near 1200 Hz (FT8, RTTY, a carrier) gives pulses of the right length often enough.
                wide = int(mode.sync_ms * FS / 1000)
                between = np.concatenate([sm[a + wide + box:b - box] for a, b in zip(chain, chain[1:])])
                between = between - (level - SYNC)
                if np.mean((between > 1420.0) & (between < 2400.0)) < LINES_PICTURE:
                    continue
                last = chain[-1] + per          # the next pulse
                self._begin(mode, self._base + last - mode.sync_at_ms * FS / 1000 - mode.prefix_ms * FS / 1000,
                            manual=True)
                self._tune = float(level - SYNC)
                events.append(("start", mode.name))
                events.append(("joined", mode.name))
                return

    def _begin(self, mode: Mode, t0: float, manual: bool = False) -> None:
        self.mode, self.active, self.line, self._manual = mode, True, 0, manual
        self.image = np.zeros((mode.height, mode.width, 3), dtype=np.uint8)
        self._t0 = t0 + mode.prefix_ms * FS / 1000
        self._rate = 0.0
        self._chroma = {}
        self._locked = False

    # -- picture ------------------------------------------------------------------------------
    def _sync_error(self, c: np.ndarray, expected: float, reach_ms: float) -> float | None:
        """How far (samples) the sync pulse is from where it was expected, or None."""
        m = self.mode
        width = m.sync_ms * FS / 1000
        offs = np.arange(-reach_ms * FS / 1000, reach_ms * FS / 1000 + 1.0, 1.0)
        a = expected - self._base + offs
        if a[0] < 1 or a[-1] + width >= len(c) - 1:
            return None
        level = self._mean(c, a, a + width) - self._tune
        best = int(np.argmin(level))
        if level[best] > 1330:                 # no sync pulse there (fade, or not SSTV)
            return None
        frac = 0.0
        if 0 < best < len(level) - 1:          # parabola through the three lowest points
            a, b, c2 = level[best - 1], level[best], level[best + 1]
            denom = a - 2 * b + c2
            if denom > 1e-9:
                frac = 0.5 * (a - c2) / denom
        return float(offs[best] + frac)

    def _decode_lines(self, events: list) -> None:
        m = self.mode
        per_line = m.line_ms * FS / 1000
        # until the first sync pulse is found, look wide: the header gives the timing only
        # roughly, and some senders leave out Scottie's opening sync pulse
        reach = 2.5 if self._locked else (m.line_ms / 2 if self._manual else 12.0)
        while self.active:
            end = self._t0 + per_line + (reach + 2) * FS / 1000
            if end - self._base >= len(self._f) - 2:
                return
            c = np.concatenate([[0.0], np.cumsum(self._f)])
            err = self._sync_error(c, self._t0 + m.sync_at_ms * FS / 1000, reach)
            if self.line == 0 and not self._manual and m.sync_at_ms == 0:
                # the first sync pulse runs straight on from the header's 1200 Hz stop bit,
                # so its start cannot be found; the header timing is used for this line
                err = None
            if err is not None:
                if not self._locked:
                    self._t0 += err            # first line: take the measured position outright
                    self._locked = True
                    reach = 2.5
                else:
                    self._t0 += 0.5 * err      # then follow gently, and learn the drift rate
                    self._rate += 0.15 * err
            elif self._manual and not self._locked:
                self._t0 += per_line           # no sync pulse in that stretch: keep looking
                continue
            at = self._t0 - self._base
            y = self.line
            stretch = 1 + self._rate / per_line     # the same clock error applies within the line
            for kind, ms, what in m.segments(y):
                n = ms * FS / 1000 * stretch
                if kind == "scan":
                    edges = at + np.arange(m.width + 1) * n / m.width
                    freq = self._mean(c, edges[:-1], edges[1:]) - self._tune
                    values = np.clip((freq - BLACK) / (WHITE - BLACK) * 255.0, 0, 255)
                    # the demodulator smears the sync and porch tones about 0.9 ms into each
                    # end of the scan; hold the nearest clean pixel there instead of showing
                    # a coloured stripe down the picture's edges
                    k = int(np.ceil(0.9 * m.width / ms))
                    values[:k] = values[k]
                    values[-k:] = values[-k - 1]
                    self._store(y, what, values)
                at += n
            self.line += m.rows
            events += [("line", row) for row in range(y, self.line)]
            self._t0 += per_line + self._rate
            if self.line >= m.height:
                self.active = False
                events.append(("done", m.name))
                self._scan_from = int(self._t0)
            drop = int(self._t0 - self._base) - int(0.05 * FS)
            if drop > FS:                      # forget audio that has been turned into picture
                self._f = self._f[drop:]
                self._base += drop

    def _store(self, y: int, channel: str, values: np.ndarray) -> None:
        img, m = self.image, self.mode
        if channel in "RGB":
            img[y, :, "RGB".index(channel)] = np.round(values)
            return
        self._chroma[channel] = values
        if m.kind == "pd":                     # the second brightness scan completes the pair
            if channel == "Y2":
                ch = self._chroma
                img[y] = _yuv_to_rgb(ch["Y"], ch["RY"], ch["BY"])
                img[y + 1] = _yuv_to_rgb(ch["Y2"], ch["RY"], ch["BY"])
            return
        if channel == "Y":
            self._chroma[("Y", y)] = values
            return
        # a chroma line completes this line; an odd line also completes the pair
        ry = self._chroma.get("RY", np.full(m.width, 128.0))
        by = self._chroma.get("BY", np.full(m.width, 128.0))
        for row in ((y - 1, y) if y % 2 else (y,)):
            lum = self._chroma.get(("Y", row))
            if lum is not None and 0 <= row < m.height:
                img[row] = _yuv_to_rgb(lum, ry, by)
        if y % 2:
            self._chroma.pop(("Y", y - 1), None)
            self._chroma.pop(("Y", y), None)


# ==========================================================================================
# Where SSTV is found
# ==========================================================================================
# (name, dial frequency Hz, mode). 80 m to 10 m are the SSTV frequencies in the ARRL band plan
# (arrl.org/band-plan, read 2026-11-23), on the sideband speech uses on that band. 6 m and
# 2 m are not in that plan: they are the ones usually quoted among amateurs, FROM MEMORY.
# The last is where the International Space Station sends pictures during ARISS events
# (FM, mode PD120).
STANDARD = (
    ("80 m", 3_845_000, "LSB"),
    ("40 m", 7_171_000, "LSB"),
    ("20 m", 14_230_000, "USB"),
    ("15 m", 21_340_000, "USB"),
    ("10 m", 28_680_000, "USB"),
    ("6 m", 50_680_000, "USB"),
    ("2 m", 145_500_000, "FM"),
    ("ISS", 145_800_000, "FM"),
)
AUTO_NEVER = ("ISS",)       # only ever chosen by hand


def covered(coverage: str, name: str, mode: str) -> bool:
    """Whether a radio whose model list entry says `coverage` ("HF/6m", "2m/70cm", "any")
    has the band of a standard frequency."""
    parts = {p.strip().lower() for p in coverage.replace(" ", "").split("/")} if coverage else set()
    if not parts or "any" in parts or any("hz" in p for p in parts):
        return True
    band = name.replace(" ", "").lower()
    if band in parts:
        return True
    if band in ("6m", "2m"):
        return "vhf" in parts
    return "hf" in parts and mode != "FM"


def auto_frequency(radio_hz: int, coverage: str = "", fm_only: bool = False) -> tuple:
    """The standard SSTV frequency to go to from where the radio is now: the one on the band
    it is on, else the nearest band that has one (by ratio, as bands go), among those the
    radio covers. (name, Hz, mode)."""
    import math

    usable = [e for e in STANDARD if e[0] not in AUTO_NEVER and covered(coverage, e[0], e[2])
              and (not fm_only or e[2] == "FM")]
    if not usable:
        usable = [e for e in STANDARD if e[0] not in AUTO_NEVER and (e[2] == "FM") == fm_only] or [STANDARD[2]]
    if radio_hz <= 0:
        return next((e for e in usable if e[0] == "20 m"), usable[0])
    return min(usable, key=lambda e: abs(math.log(radio_hz / e[1])))
