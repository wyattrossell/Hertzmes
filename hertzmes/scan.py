"""Finding signals: sweeping a band with a HackRF, picking the signals out of a spectrum, and
saying what each one probably is. Everything here works with no internet: the list of who
uses which frequencies is part of the program.

Sweeping uses the HackRF's own `hackrf_sweep` program, which only receives.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from dataclasses import dataclass

import numpy as np

from . import sdr

# ---- who uses what (United States; a guide, not a licence database) ------------------------
# (from MHz, to MHz, what is there, how it is usually sent, what Hertzmes can do with it)
_LISTEN, _DIGI = "Listen", "Tune it in USB, then DIGI decodes FT8, FT4, JS8, PSK31, RTTY and SSTV; Morse too if switched on"
_FAX = "Tune 1.9 kHz below in USB: weather fax charts are decoded and saved (see MESSAGES DECODED)"
_NAVTEX = "Tune 1 kHz below in USB: its messages are decoded (see MESSAGES DECODED)"
BANDPLAN = [
    (0.4895, 0.4905, "NAVTEX 490 kHz: marine safety messages in local languages", sdr.USB, _NAVTEX),
    (0.5175, 0.5185, "NAVTEX 518 kHz: marine safety messages", sdr.USB, _NAVTEX),
    (0.530, 1.705, "AM broadcast", sdr.AM, _LISTEN),
    (1.8, 2.0, "Amateur 160 m", sdr.LSB, _DIGI),
    (2.3, 2.495, "Shortwave broadcast (120 m)", sdr.AM, _LISTEN),
    (2.4995, 2.5005, "WWV / WWVH time signal", sdr.AM, _LISTEN),
    (3.5, 4.0, "Amateur 80 m", sdr.LSB, _DIGI),
    (4.2090, 4.2100, "NAVTEX 4209.5 kHz", sdr.USB, _NAVTEX),
    (4.2340, 4.2370, "Weather fax (US Coast Guard, Boston)", sdr.USB, _FAX),
    (4.3450, 4.3480, "Weather fax (US Coast Guard, Point Reyes)", sdr.USB, _FAX),
    (4.9995, 5.0005, "WWV / WWVH time signal", sdr.AM, _LISTEN),
    (5.9, 6.2, "Shortwave broadcast (49 m)", sdr.AM, _LISTEN),
    (6.3395, 6.3425, "Weather fax (US Coast Guard, Boston)", sdr.USB, _FAX),
    (7.0, 7.3, "Amateur 40 m", sdr.LSB, _DIGI),
    (8.6815, 8.6845, "Weather fax (US Coast Guard, Point Reyes and New Orleans)", sdr.USB, _FAX),
    (9.1095, 9.1125, "Weather fax (US Coast Guard, Boston)", sdr.USB, _FAX),
    (7.3, 7.6, "Shortwave broadcast (41 m)", sdr.AM, _LISTEN),
    (9.4, 9.9, "Shortwave broadcast (31 m)", sdr.AM, _LISTEN),
    (9.9995, 10.0005, "WWV / WWVH time signal", sdr.AM, _LISTEN),
    (10.1, 10.15, "Amateur 30 m", sdr.USB, _DIGI),
    (11.6, 12.1, "Shortwave broadcast (25 m)", sdr.AM, _LISTEN),
    (12.7495, 12.7525, "Weather fax (US Coast Guard, Boston)", sdr.USB, _FAX),
    (12.7855, 12.7885, "Weather fax (US Coast Guard, Point Reyes and New Orleans)", sdr.USB, _FAX),
    (14.0, 14.35, "Amateur 20 m", sdr.USB, _DIGI),
    (14.9995, 15.0005, "WWV / WWVH time signal", sdr.AM, _LISTEN),
    (15.1, 15.8, "Shortwave broadcast (19 m)", sdr.AM, _LISTEN),
    (18.068, 18.168, "Amateur 17 m", sdr.USB, _DIGI),
    (21.0, 21.45, "Amateur 15 m", sdr.USB, _DIGI),
    (24.89, 24.99, "Amateur 12 m", sdr.USB, _DIGI),
    (26.965, 27.405, "Citizens band (CB)", sdr.AM, _LISTEN),
    (28.0, 29.7, "Amateur 10 m", sdr.USB, _DIGI),
    (29.3, 29.51, "Amateur 10 m satellites", sdr.USB, _LISTEN),
    (29.51, 29.7, "Amateur 10 m FM and repeaters", sdr.NFM, _LISTEN),
    (30.0, 50.0, "VHF low band: land mobile, military", sdr.NFM, _LISTEN),
    (50.0, 54.0, "Amateur 6 m", sdr.USB, _DIGI),
    (54.0, 88.0, "Television, channels 2 to 6", "DIGITAL", "Digital television: not decoded"),
    (88.0, 108.0, "FM broadcast", sdr.WFM, "Listen in WFM; the station's name and text (RDS) are decoded"),
    (108.0, 117.975, "Aircraft navigation beacons (VOR, ILS)", sdr.AM, "Listen (a beacon's identifier in Morse)"),
    (117.975, 137.0, "Aircraft voice", sdr.AM, _LISTEN),
    (121.45, 121.55, "Aircraft emergency, 121.5", sdr.AM, _LISTEN),
    (137.0, 138.0, "Weather satellites (Meteor LRPT)", "DIGITAL", "Not decoded yet"),
    (138.0, 144.0, "Military and federal land mobile", sdr.NFM, _LISTEN),
    (144.0, 148.0, "Amateur 2 m", sdr.NFM, _LISTEN),
    (144.38, 144.40, "APRS, 144.390: amateur position and message packets", sdr.NFM,
     "Its packets are decoded: see MESSAGES DECODED"),
    (145.80, 146.0, "Amateur satellites and the space station", sdr.NFM, "Listen; the SAT page follows them"),
    (148.0, 150.8, "Military and federal", sdr.NFM, _LISTEN),
    (150.8, 156.0, "VHF high band: business, public safety, paging", sdr.NFM, _LISTEN),
    (156.0, 162.025, "Marine VHF", sdr.NFM, _LISTEN),
    (156.775, 156.825, "Marine channel 16: distress and calling", sdr.NFM, _LISTEN),
    (160.2, 161.6, "Railroads", sdr.NFM, _LISTEN),
    (161.96, 162.04, "AIS: ship positions (161.975 and 162.025)", sdr.NFM,
     "On either channel, ship positions are decoded: see MESSAGES DECODED"),
    (162.3875, 162.5625, "NOAA Weather Radio", sdr.NFM,
     "Listen; its alert bursts are decoded and shown as they are sent"),
    (162.5625, 174.0, "Federal land mobile", sdr.NFM, _LISTEN),
    (174.0, 216.0, "Television, channels 7 to 13", "DIGITAL", "Digital television: not decoded"),
    (216.0, 222.0, "Maritime, telemetry, wildlife tracking", sdr.NFM, _LISTEN),
    (222.0, 225.0, "Amateur 1.25 m", sdr.NFM, _LISTEN),
    (225.0, 400.0, "Military aircraft", sdr.AM, _LISTEN),
    (242.9, 243.1, "Military aircraft emergency, 243.0", sdr.AM, _LISTEN),
    (400.15, 406.0, "Weather balloons (radiosondes) and weather satellites", sdr.NFM,
     "Tune it in NFM: a Vaisala RS41 balloon is decoded, shown on the MAP page and its landing place worked out"),
    (406.0, 406.1, "Emergency beacons (EPIRB, ELT)", "DIGITAL", "Not decoded yet"),
    (406.1, 420.0, "Federal land mobile", sdr.NFM, _LISTEN),
    (420.0, 450.0, "Amateur 70 cm", sdr.NFM, _LISTEN),
    (435.0, 438.0, "Amateur satellites", sdr.NFM, "Listen; the SAT page follows them"),
    (450.0, 470.0, "UHF land mobile: business, public safety", sdr.NFM, _LISTEN),
    (462.55, 462.73, "FRS and GMRS", sdr.NFM, _LISTEN),
    (467.55, 467.73, "FRS and GMRS", sdr.NFM, _LISTEN),
    (470.0, 608.0, "Television, channels 14 to 36", "DIGITAL", "Digital television: not decoded"),
    (614.0, 698.0, "Mobile phones (600 MHz)", "DIGITAL", "Not decoded"),
    (698.0, 806.0, "Mobile phones and public safety (700 MHz)", "DIGITAL", "Not decoded"),
    (806.0, 902.0, "Mobile phones, trunked public safety (800 MHz)", "DIGITAL", "Not decoded"),
    (902.0, 928.0, "Licence-free devices (meters, LoRa) and amateur 33 cm", "DIGITAL", "Not decoded"),
    (929.0, 932.0, "Paging", "DIGITAL", "Not decoded"),
    (960.0, 1215.0, "Aircraft navigation and transponders", "DIGITAL", "Not decoded yet"),
    (1089.0, 1091.0, "ADS-B: aircraft positions, 1090", "DIGITAL", "Choose AIRCRAFT at the top of this page"),
    (1240.0, 1300.0, "Amateur 23 cm", sdr.NFM, _LISTEN),
    (1559.0, 1610.0, "Satellite navigation (GPS L1, Galileo, GLONASS)", "DIGITAL", "Not decoded"),
    (1700.0, 2200.0, "Mobile phones", "DIGITAL", "Not decoded"),
    (2300.0, 2400.0, "Amateur 13 cm and mobile data", "DIGITAL", "Not decoded"),
    (2400.0, 2483.5, "Wi-Fi, Bluetooth and other licence-free devices", "DIGITAL", "Not decoded"),
    (5150.0, 5850.0, "Wi-Fi (5 GHz)", "DIGITAL", "Not decoded"),
]


@dataclass
class Guess:
    what: str               # who is probably there
    mode: str               # how to listen: one of sdr.MODES, or "" when it cannot be listened to
    can: str                # what Hertzmes can do with it
    shape: str              # what the signal's own width suggests


def shape_of(width_hz: float) -> tuple[str, str]:
    """(what a signal this wide usually is, the mode that fits), from its width alone."""
    if width_hz <= 0:
        return "", ""
    if width_hz < 600:
        return "a bare carrier, Morse, or a slow data mode", sdr.USB
    if width_hz < 3500:
        return "single-sideband voice or a narrow data mode", sdr.USB
    if width_hz < 9000:
        return "AM voice or narrow FM", sdr.AM
    if width_hz < 30_000:
        return "narrow FM voice or data", sdr.NFM
    if width_hz < 300_000:
        return "broadcast FM, or a wide data signal", sdr.WFM
    return "a wide digital signal (television, phones, Wi-Fi)", ""


CLOCK_HZ = 10_000_000           # a HackRF's own clock: its multiples leak into what it receives


def own_clock(freq_hz: float, slack_hz: float = 15_000.0) -> bool:
    """True for a frequency that is a multiple of the HackRF's 10 MHz clock, give or take."""
    return abs(freq_hz - round(freq_hz / CLOCK_HZ) * CLOCK_HZ) <= slack_hz


def identify(freq_hz: float, width_hz: float = 0.0, hackrf: bool = False, slack_hz: float = 15_000.0) -> Guess:
    """Who is probably transmitting there and how to hear it. The narrowest entry of the
    list that covers the frequency wins (a calling channel over the band it is in).
    With `hackrf`, a narrow signal on a multiple of 10 MHz is put down to the receiver itself."""
    if hackrf and own_clock(freq_hz, slack_hz) and width_hz < 100_000:
        return Guess("HackRF's own clock? An exact multiple of 10 MHz is probably the receiver itself, not a signal",
                     sdr.NFM, "Nothing to decode", "")
    mhz = freq_hz / 1e6
    hits = [b for b in BANDPLAN if b[0] <= mhz <= b[1]]
    shape, by_shape = shape_of(width_hz)
    if not hits:
        return Guess("Nothing on file for this frequency", by_shape or sdr.NFM, "Listen", shape)
    lo, hi, what, mode, can = min(hits, key=lambda b: b[1] - b[0])
    if mode not in sdr.MODES:
        mode = ""
    elif width_hz and mode in (sdr.NFM, sdr.AM) and by_shape in (sdr.NFM, sdr.AM):
        mode = by_shape     # voice bands hold both: go by what the signal looks like
    return Guess(what, mode, can, shape)


# ---- signals in a spectrum ------------------------------------------------------------------
@dataclass
class Signal:
    freq: float             # Hz, the middle of it
    width: float            # Hz
    db: float               # its strongest point
    snr: float              # dB above the noise around it


def noise_floor(db: np.ndarray, block: int = 128) -> np.ndarray:
    """The level of the noise under a spectrum: the median of each stretch, joined up."""
    n = len(db)
    if n <= block:
        return np.full(n, float(np.median(db)))
    edges = np.arange(0, n, block)
    meds = np.array([np.median(db[a:a + block]) for a in edges])
    meds = np.minimum(meds, np.median(meds) + 6.0)      # a stretch full of signal is not the floor
    return np.interp(np.arange(n), edges + block / 2, meds)


def detect(db: np.ndarray, f_lo: float, bin_hz: float, min_snr: float = 8.0, limit: int = 60) -> list[Signal]:
    """The signals standing out of a spectrum (dB per bin, from f_lo upwards), strongest first."""
    db = np.asarray(db, dtype=np.float64)
    over = db - noise_floor(db)
    hot = over > min_snr                     # what makes something a signal
    warm = over > min_snr / 2                # how far it reaches once it is one
    found: list[Signal] = []
    i, n = 0, len(db)
    while i < n:
        if not warm[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and (warm[j + 1] or (j + 2 < n and warm[j + 2])):   # one-bin gaps do not split a signal
            j += 1
        if not hot[i:j + 1].any():
            i = j + 1
            continue
        seg = slice(i, j + 1)
        power = 10 ** (db[seg] / 10)
        centre = float((np.arange(i, j + 1) * power).sum() / power.sum())
        found.append(Signal(f_lo + (centre + 0.5) * bin_hz, (j - i + 1) * bin_hz, float(db[seg].max()),
                            float(over[seg].max())))
        i = j + 1
    found.sort(key=lambda s: -s.snr)
    return found[:limit]


# ---- sweeping -------------------------------------------------------------------------------
def remove_spurs(rows: list[np.ndarray]) -> None:
    """A HackRF sweep is made of equal slices, and the receiver's own spikes sit at the same
    place in every slice. Where one place stands out in most slices, flatten it (in place)."""
    if len(rows) < 3 or len({len(r) for r in rows}) != 1:
        return
    stack = np.vstack(rows)
    typical = np.median(stack, axis=0)                  # per place in the slice, across slices
    floor = np.median(typical)
    for k in np.nonzero(typical > floor + 6.0)[0]:
        for r in rows:
            r[k] = np.median(r)


class Sweep:
    """Runs hackrf_sweep over a range again and again, handing each finished pass to
    `on_sweep(db, f_lo_hz, bin_hz)` on its own thread."""

    def __init__(self, program, on_sweep, on_error=None):
        """program: path of hackrf_sweep, or a whole command line as a list (tests)."""
        self._argv = [program] if isinstance(program, str) else list(program)
        self._on_sweep, self._on_error = on_sweep, on_error or (lambda text: None)
        self._proc = None
        self._thread: threading.Thread | None = None
        self.lo = self.hi = 0.0          # MHz
        self.bin_hz = 0.0
        self.every_s = 0.25              # how often an averaged pass is handed on
        self._acc, self._count, self._since = None, 0, 0.0

    @property
    def running(self) -> bool:
        return self._proc is not None

    def start(self, lo_mhz: float, hi_mhz: float, lna: int = 32) -> None:
        self.stop()
        lo, hi = int(lo_mhz), int(np.ceil(hi_mhz))
        if not self._argv or not self._argv[0]:
            raise sdr.SdrError("the hackrf_sweep program was not found: see SETUP > SDR")
        if not 1 <= lo < hi <= 7250:
            raise sdr.SdrError("a sweep runs between 1 and 7250 MHz")
        # about three thousand points across the range, as fine as the program allows
        width = int(min(5_000_000, max(2445, (hi - lo) * 1e6 / 3000)))
        argv = self._argv + ["-f", f"{lo}:{hi}", "-w", str(width), "-a", "0", "-l", str(int(lna)), "-g", "20", "-n"]
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            raise sdr.SdrError(f"the HackRF's sweep program could not be started: {e}") from None
        self.lo, self.hi, self._proc, self._acc = float(lo), float(hi), proc, None
        self._thread = threading.Thread(target=self._read, args=(proc,), name="hackrf-sweep", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)

    def _read(self, proc) -> None:
        stamp, slices = None, []
        try:
            for raw in proc.stdout:
                parts = raw.decode("ascii", "replace").split(",")
                if len(parts) < 7:
                    continue
                try:
                    lo, hi, width = float(parts[2]), float(parts[3]), float(parts[4])
                    values = np.array(parts[6:], dtype=np.float64)
                except ValueError:
                    continue
                if stamp is not None and (parts[0], parts[1]) != stamp and slices:
                    self._pass(slices)
                    slices = []
                stamp = (parts[0], parts[1])
                slices.append((lo, hi, width, values))
        except (OSError, ValueError):
            pass
        if self._proc is proc:               # it ended by itself: say why
            try:
                err = proc.stderr.read().decode("ascii", "replace")
            except (OSError, ValueError):
                err = ""
            last = next((ln.strip() for ln in reversed(err.splitlines())
                         if "fail" in ln.lower() or "error" in ln.lower() or "not found" in ln.lower()), "")
            self._proc = None
            self._on_error("The HackRF's sweep stopped" + (f": {last}" if last else
                           ". Is the HackRF plugged in, and free of other programs?"))

    def _pass(self, slices) -> None:
        """One pass is in. A HackRF makes twenty and more a second over a narrow band: they are
        averaged (which steadies the noise) and handed on a few times a second."""
        import time

        db = self._assemble(slices)
        if db is None:
            return
        power = 10 ** (db / 10)
        if self._acc is None or len(self._acc) != len(power):
            self._acc, self._count, self._since = power, 1, time.monotonic()
        else:
            self._acc = self._acc + power
            self._count += 1
        if time.monotonic() - self._since >= self.every_s:
            out = 10 * np.log10(self._acc / self._count)
            self._acc = None
            self._on_sweep(out, self.lo * 1e6, self.bin_hz)

    def _assemble(self, slices):
        remove_spurs([s[3] for s in slices])
        width = slices[0][2]
        f_lo, f_hi = self.lo * 1e6, self.hi * 1e6
        n = int(round((f_hi - f_lo) / width))
        if n < 2:
            return None
        db = np.full(n, np.nan)
        for lo, _hi, w, values in slices:
            idx = np.round((lo + (np.arange(len(values)) + 0.5) * w - f_lo) / width - 0.5).astype(int)
            ok = (idx >= 0) & (idx < n)
            db[idx[ok]] = values[ok]
        if np.isnan(db).all():
            return None
        db[np.isnan(db)] = np.nanmedian(db)
        self.bin_hz = width
        return db


def sweep_program(transfer_path: str) -> str:
    """hackrf_sweep lives beside hackrf_transfer."""
    import os

    folder, name = os.path.split(transfer_path or "")
    full = os.path.join(folder, name.replace("hackrf_transfer", "hackrf_sweep"))
    return full if transfer_path and os.path.isfile(full) else ""


# ---- a transceiver stepped across a band ------------------------------------------------------------
# A radio heard through a sound card delivers about 3 kHz at a time. To see more of a band with
# it, it is tuned step by step, a moment on each, and what was heard on each step is put side by
# side. Slow beside an SDR (a hundred kilohertz takes about twenty seconds) and the radio cannot
# be listened to meanwhile, but it needs nothing the station does not already have.
STEP_TRUST = (300.0, 2700.0)    # Hz of each step's sound that is used (inside any SSB filter)
STEP_BIN = 50.0                 # Hz per point of the picture put together


class Stepper:
    """Steps an SSB radio (in upper sideband) from `lo` to `hi` Hz and builds one spectrum of
    the whole stretch from the sound of each step. Feed it every spectrum row of the sound;
    it says where to tune next. Each step is levelled to its own noise, because the radio's
    automatic gain makes every step differently loud: what comes out is dB over the noise."""

    def __init__(self, lo: float, hi: float, span_hz: float, bins: int, settle_s: float = 0.3, rows: int = 2):
        self.lo, self.hi = float(lo), float(hi)
        self._bin_in = span_hz / bins            # the sound's spectrum: Hz per point
        self._use = slice(int(STEP_TRUST[0] / self._bin_in), int(STEP_TRUST[1] / self._bin_in))
        width = STEP_TRUST[1] - STEP_TRUST[0]
        n = max(1, int(np.ceil((self.hi - self.lo) / width)))
        self.dials = [int(round(self.lo - STEP_TRUST[0] + k * width)) for k in range(n)]
        self.db = np.full(int(np.ceil(n * width / STEP_BIN)), np.nan)
        self.settle_s, self.rows = settle_s, rows
        self.i, self.passes = 0, 0
        self._ready_at: float | None = None      # when the radio will have settled on this step
        self._got: list = []

    @property
    def dial(self) -> int:
        return self.dials[self.i]

    @property
    def pass_s(self) -> float:
        """About how long one pass takes (a sound row is about a twelfth of a second)."""
        return len(self.dials) * (self.settle_s + self.rows * 0.085 + 0.1)

    def feed(self, row: np.ndarray, now: float, tuned: int) -> int | None:
        """One spectrum row of the radio's sound. `tuned` is where the radio says it is. Returns
        the dial frequency to go to next when this step is done, otherwise None."""
        if tuned != self.dial:
            self._ready_at, self._got = None, []         # not there yet
            return None
        if self._ready_at is None:
            self._ready_at = now + self.settle_s
            return None
        if now < self._ready_at:
            return None
        self._got.append(np.asarray(row, dtype=np.float64)[self._use])
        if len(self._got) < self.rows:
            return None
        heard = np.mean(self._got, axis=0)
        heard = heard - np.median(heard)                 # dB over this step's own noise
        per = int(round(STEP_BIN / self._bin_in))
        pts = np.maximum.reduceat(heard, np.arange(0, len(heard) - per + 1, per))
        a = int(round(self.i * (STEP_TRUST[1] - STEP_TRUST[0]) / STEP_BIN))
        pts = pts[:len(self.db) - a]
        self.db[a:a + len(pts)] = pts
        self._ready_at, self._got = None, []
        self.i += 1
        if self.i >= len(self.dials):
            self.i, self.passes = 0, self.passes + 1
        return self.dial

    def spectrum(self) -> tuple[np.ndarray, float, float]:
        """(dB over the noise, lowest Hz, Hz per point) of the stretch so far; steps not yet
        visited are flat noise."""
        return np.where(np.isnan(self.db), 0.0, self.db), self.lo, STEP_BIN


class MeterStepper:
    """Steps a radio channel by channel and keeps the reading of its signal meter (or of its
    squelch: open or shut) on each: for FM radios, whose sound says nothing about the band."""

    def __init__(self, lo: float, hi: float, step_hz: int, settle_s: float = 0.3):
        self.lo, self.step = float(lo), int(step_hz)
        self.dials = [int(lo + k * step_hz) for k in range(max(1, int((hi - lo) // step_hz) + 1))]
        self.db = np.full(len(self.dials), np.nan)
        self.settle_s = settle_s
        self.i, self.passes = 0, 0
        self._ready_at: float | None = None

    @property
    def dial(self) -> int:
        return self.dials[self.i]

    @property
    def pass_s(self) -> float:
        return len(self.dials) * (self.settle_s + 0.35)

    def feed(self, level_db: float | None, now: float, tuned: int) -> int | None:
        if tuned != self.dial or level_db is None:
            self._ready_at = None
            return None
        if self._ready_at is None:
            self._ready_at = now + self.settle_s
            return None
        if now < self._ready_at:
            return None
        self.db[self.i] = level_db
        self._ready_at = None
        self.i += 1
        if self.i >= len(self.dials):
            self.i, self.passes = 0, self.passes + 1
        return self.dial

    def spectrum(self) -> tuple[np.ndarray, float, float]:
        seen = self.db[~np.isnan(self.db)]
        floor = float(np.min(seen)) if len(seen) else 0.0
        return np.where(np.isnan(self.db), floor, self.db) - floor, self.lo - self.step / 2, float(self.step)


def step_range(freq: float, what: str, bands) -> tuple[float, float]:
    """The stretch to step across: `what` is a width in Hz around the frequency, or "band" for
    the whole amateur band it is in (`bands` is (name, low Hz, high Hz) of each); outside every
    band that means 500 kHz around it."""
    if what == "band":
        for _name, lo, hi in bands:
            if lo <= freq <= hi:
                return float(lo), float(hi)
        what = 500_000
    half = float(what) / 2
    return max(100_000.0, freq - half), freq + half
