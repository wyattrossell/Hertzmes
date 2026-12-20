"""Sound-card engine.

Receive: device audio (48 kHz) -> 12 kHz -> spectrum rows for the waterfall and
sample blocks for the active modem. Transmit: 12 kHz modem audio -> 48 kHz -> device.

With the simulator radio the engine runs a built-in band instead of a sound card:
noise, two PSK31 stations, and your own transmissions looped back.
"""

from __future__ import annotations

import queue
import sys
import threading
import time

import numpy as np
from PySide6.QtCore import QObject, Signal

from .dsp import FS, FirDecimator, lowpass_taps, upsample
from .sdr import IN as SDR_IN

DEVICE_FS = 48000
RATIO = DEVICE_FS // FS
FFT_N = 4096
HOP = 1024
SPAN_HZ = 3000
SPAN_BINS = int(SPAN_HZ * FFT_N / FS)          # 1024 bins, 2.93 Hz each
RING_SECONDS = 32                              # receive history kept for slot decoders
_RESAMPLE_TAPS = lowpass_taps(95, 4500.0, DEVICE_FS)


def _sd():
    import sounddevice as sd
    return sd


def _hostapi_index(sd) -> int:
    apis = sd.query_hostapis()
    if sys.platform == "win32":
        for i, a in enumerate(apis):
            if "WASAPI" in a["name"]:
                return i
    return sd.default.hostapi


def list_devices() -> tuple[list[str], list[str]]:
    """(input names, output names) for the preferred host API. Empty lists if no audio."""
    try:
        sd = _sd()
        api = _hostapi_index(sd)
        ins, outs = [], []
        for d in sd.query_devices():
            if d["hostapi"] != api:
                continue
            if d["max_input_channels"] > 0 and d["name"] not in ins:
                ins.append(d["name"])
            if d["max_output_channels"] > 0 and d["name"] not in outs:
                outs.append(d["name"])
        return ins, outs
    except Exception:
        return [], []


def default_output() -> str:
    """The name of the device Windows plays its own sounds on ("" when that cannot be told)."""
    try:
        sd = _sd()
        idx = sd.query_hostapis(_hostapi_index(sd))["default_output_device"]
        return sd.query_devices(idx)["name"] if idx >= 0 else ""
    except Exception:
        return ""


def _find_device(sd, name: str, want_input: bool):
    """Device index for name, or the system default when name is blank."""
    api = _hostapi_index(sd)
    key = "max_input_channels" if want_input else "max_output_channels"
    if name:
        for i, d in enumerate(sd.query_devices()):
            if d["hostapi"] == api and d["name"] == name and d[key] > 0:
                return i
        raise RuntimeError(f"audio device not found: {name}")
    info = sd.query_hostapis(api)
    idx = info["default_input_device" if want_input else "default_output_device"]
    if idx < 0:
        raise RuntimeError("no default audio " + ("input" if want_input else "output"))
    return idx


def _extra(sd, device: int, raw: bool = False):
    """Host settings for a stream on `device`.

    `raw` is for a RADIO's sound device. On a shared stream Windows runs its "audio
    enhancements" on a microphone input, noise suppression above all, and that takes a
    receiver's hiss, and the signals in it, for noise: measured on a Digirig on 2026-12-01,
    open-squelch noise at -19 dBFS was faded to below -100 dBFS within three seconds. Asking
    for the raw stream leaves the samples as the sound card gave them. It is never asked for
    the computer's own microphone and speaker, where the processing is wanted.
    """
    api = sd.query_hostapis(sd.query_devices(device)["hostapi"])["name"]
    if "WASAPI" in api:
        settings = sd.WasapiSettings(auto_convert=True)     # let Windows match rate/channels
        if raw:
            try:
                settings._streaminfo.streamOption = sd._lib.eStreamOptionRaw
            except Exception:
                pass                                   # an older sounddevice: as before
        return settings
    return None


def radio_stream(sd, cls, device: int, **kw):
    """Open `cls` (sd.InputStream or sd.OutputStream) on a radio's sound device, raw (see
    `_extra`). A device that will not open that way is opened the ordinary way instead."""
    try:
        return cls(device=device, extra_settings=_extra(sd, device, raw=True), **kw)
    except Exception:
        return cls(device=device, extra_settings=_extra(sd, device), **kw)


class Spectrum:
    """Turns a 12 kHz sample stream into overlapping dB spectra covering 0..SPAN_HZ."""

    def __init__(self):
        self._buf = np.zeros(FFT_N, dtype=np.float32)
        self._fill = 0
        self._win = np.hanning(FFT_N).astype(np.float32)

    def feed(self, x: np.ndarray) -> list[np.ndarray]:
        rows = []
        while len(x):
            take = min(HOP - self._fill, len(x))
            self._buf = np.roll(self._buf, -take)
            self._buf[-take:] = x[:take]
            self._fill += take
            x = x[take:]
            if self._fill == HOP:
                self._fill = 0
                mag = np.abs(np.fft.rfft(self._buf * self._win)[:SPAN_BINS]) / (FFT_N / 4)
                rows.append((20 * np.log10(mag + 1e-9)).astype(np.float32))
        return rows


TX_TAIL_S = 0.12              # silence played after every transmission's sound (see _tx_real)


class AudioEngine(QObject):
    spectrum = Signal(object, float)      # dB row (SPAN_BINS), input peak dBFS
    txChanged = Signal(bool)
    runningChanged = Signal(bool, str)    # running, description
    error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = False
        self.tx_active = False
        self.keep_tx_until = 0.0     # time.monotonic(): until then a transmission in hand outlives a change of page
        self.sim = False
        self.sink = None                  # callable(np.ndarray 12 kHz block), RX thread
        self.scene = None                 # simulated band content (see simband.py)
        self.sdr = None                   # sdr.Receiver, for presets whose receive audio is the SDR
        self.monitors: list = []          # fn(12 kHz block): what the receive audio is also played to (the speaker)
        # fn(block at DEVICE_FS, 48 kHz): the sound card's audio as it came, before it is brought down to
        # 12 kHz, for a mode too fast for that (9600-baud packet). Not called while transmitting.
        self.fast_sink = None
        self._sdr_spec = Spectrum()
        self._ring = np.zeros(RING_SECONDS * FS, dtype=np.float32)
        self._ring_end = 0.0              # wall-clock time of the newest sample in the ring
        self._ring_lock = threading.Lock()
        self._in_name = self._out_name = ""
        self._q: queue.Queue = queue.Queue(maxsize=200)
        self._stop = threading.Event()
        self._abort = threading.Event()
        self._thread: threading.Thread | None = None
        self._stream = None
        self._sim_tx: np.ndarray | None = None
        self._sim_pos = 0

    # ---- lifecycle ---------------------------------------------------------
    def keeping_tx(self) -> bool:
        """A long transmission (a WSPR beacon: 111 s) is going out and must not be cut by a change of page."""
        return self.tx_active and time.monotonic() < self.keep_tx_until

    def start(self, in_name: str = "", out_name: str = "", sim: bool = False) -> None:
        if self.keeping_tx() and self.running and (in_name, out_name, sim) == (self._in_name, self._out_name, self.sim):
            return                   # the same devices, already running, in the middle of that transmission
        self.stop()
        self._in_name, self._out_name, self.sim = in_name, out_name, sim
        self._stop.clear()
        if sim:
            self._thread = threading.Thread(target=self._sim_loop, name="audio-sim", daemon=True)
            desc = "simulated band"
        elif in_name == SDR_IN:
            # receive audio comes from the SDR receiver, already at 12 kHz, on its own thread;
            # transmit audio still goes to the radio's sound device
            if self.sdr is None:
                self.error.emit("No SDR receiver is set up.")
                self.runningChanged.emit(False, "")
                return
            self._sdr_spec = Spectrum()
            self.sdr.add_sink(self._sdr_block)
            self.running = True
            self.runningChanged.emit(True, "SDR receiver")
            return
        else:
            try:
                sd = _sd()
                dev = _find_device(sd, in_name, True)
                self._stream = radio_stream(
                    sd, sd.InputStream, dev, samplerate=DEVICE_FS, channels=1, dtype="float32",
                    blocksize=4096, callback=self._callback)
                self._stream.start()
                desc = sd.query_devices(dev)["name"]
            except Exception as e:
                self._stream = None
                self.error.emit(f"Audio input failed: {e}")
                self.runningChanged.emit(False, "")
                return
            self._thread = threading.Thread(target=self._rx_loop, name="audio-rx", daemon=True)
        self._thread.start()
        self.running = True
        self.runningChanged.emit(True, desc)

    def stop(self) -> None:
        self.abort_tx()
        self._stop.set()
        if self.sdr is not None:
            self.sdr.remove_sink(self._sdr_block)
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self.sim:
            self._tx_done()                    # the simulated band is what ends a sim TX
        while not self._q.empty():
            self._q.get_nowait()
        if self.running:
            self.running = False
            self.runningChanged.emit(False, "")

    # ---- receive -------------------------------------------------------------
    def _sdr_block(self, block: np.ndarray) -> None:      # the SDR receiver's thread
        self._process(block, self._sdr_spec)

    def _callback(self, indata, frames, time_info, status):
        try:
            self._q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass                               # GUI stalled: drop audio rather than block the driver

    def _rx_loop(self):
        decim = FirDecimator(_RESAMPLE_TAPS, RATIO)
        spec = Spectrum()
        while not self._stop.is_set():
            try:
                raw = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            fast = self.fast_sink
            if fast is not None and not self.tx_active:
                try:
                    fast(raw)
                except Exception as e:
                    self.error.emit(f"decoder error: {e!r}")
            self._process(decim.process(raw), spec)

    def _process(self, block: np.ndarray, spec: Spectrum) -> None:
        if not len(block):
            return
        with self._ring_lock:
            k = min(len(block), len(self._ring))
            self._ring = np.roll(self._ring, -k)
            self._ring[-k:] = block[-k:]
            self._ring_end = time.time()
        peak = float(np.max(np.abs(block)))
        peak_db = 20 * np.log10(peak + 1e-9)
        for row in spec.feed(block):
            self.spectrum.emit(row, peak_db)
        for fn in list(self.monitors):           # the speaker, for the operator (it may suppress noise; the
            try:                                 # decoders below get the audio as it came)
                fn(block)
            except Exception:
                pass
        sink = self.sink
        if sink is not None and not self.tx_active:
            try:
                sink(block)
            except Exception as e:             # a modem bug must not stop the audio thread
                self.error.emit(f"decoder error: {e!r}")

    def capture(self, start: float, seconds: float) -> np.ndarray:
        """Received audio for the wall-clock interval [start, start + seconds).
        Parts that are not in the buffer (too old, or not arrived yet) are silence."""
        with self._ring_lock:
            ring, end = self._ring.copy(), self._ring_end
        n = int(seconds * FS)
        first = len(ring) - int(round((end - start) * FS))       # ring index of `start`
        out = np.zeros(n, dtype=np.float32)
        lo, hi = max(first, 0), min(first + n, len(ring))
        if hi > lo:
            out[lo - first:hi - first] = ring[lo:hi]
        return out

    # ---- transmit --------------------------------------------------------------
    def transmit(self, samples: np.ndarray) -> bool:
        """Play 12 kHz samples. Returns False if busy or stopped. txChanged brackets it."""
        if self.tx_active or not self.running:
            return False
        self._abort.clear()
        self.tx_active = True
        self.txChanged.emit(True)
        if self.sim:
            self._sim_pos, self._sim_tx = 0, samples.astype(np.float32)
        else:
            threading.Thread(target=self._tx_real, args=(samples,), name="audio-tx",
                             daemon=True).start()
        return True

    def transmit_fast(self, samples: np.ndarray) -> bool:
        """Play samples that are already at the sound card's own rate (DEVICE_FS): for a mode
        that needs more than the 12 kHz path carries. Otherwise as transmit()."""
        if self.tx_active or not self.running:
            return False
        self._abort.clear()
        self.tx_active = True
        self.txChanged.emit(True)
        if self.sim:                           # the simulated band works at 12 kHz: it stands by for as long
            self._sim_pos, self._sim_tx = 0, np.zeros(len(samples) // RATIO, np.float32)
        else:
            threading.Thread(target=self._tx_real, args=(samples, True), name="audio-tx", daemon=True).start()
        return True

    def abort_tx(self) -> None:
        self._abort.set()

    def _tx_done(self):
        self._sim_tx = None
        if self.tx_active:
            self.tx_active = False
            self.txChanged.emit(False)

    def _tx_real(self, samples: np.ndarray, fast: bool = False):
        try:
            sd = _sd()
            dev = _find_device(sd, self._out_name, False)
            raw = np.asarray(samples, np.float32) if fast else upsample(samples, RATIO, _RESAMPLE_TAPS)
            # Windows drops the last few milliseconds a stream was given when the stream is closed (seen on
            # the air, 2026-12-19: a packet's closing flag never left the radio, 20 ms short, so nothing
            # could decode it). Silence is what gets lost instead.
            raw = np.concatenate([raw, np.zeros(int(TX_TAIL_S * DEVICE_FS), np.float32)])
            out = np.clip(raw, -1.0, 1.0).reshape(-1, 1)
            with radio_stream(sd, sd.OutputStream, dev, samplerate=DEVICE_FS, channels=1,
                              dtype="float32") as stream:
                for i in range(0, len(out), 4800):
                    if self._abort.is_set():
                        stream.abort()
                        break
                    stream.write(out[i:i + 4800])
        except Exception as e:
            self.error.emit(f"Audio output failed: {e}")
        finally:
            self._tx_done()

    # ---- simulated band -------------------------------------------------------------
    def _sim_loop(self):
        rng = np.random.default_rng()
        spec = Spectrum()
        n = HOP
        next_t = time.monotonic()
        while not self._stop.is_set():
            block = 0.004 * rng.standard_normal(n).astype(np.float32)
            scene = self.scene
            if scene is not None:
                try:
                    block += scene.render(n)
                except Exception as e:
                    self.scene = None
                    self.error.emit(f"simulator error: {e!r}")
            tx = self._sim_tx
            if tx is not None:
                if self._abort.is_set() or self._sim_pos >= len(tx):
                    self._tx_done()
                else:
                    chunk = tx[self._sim_pos:self._sim_pos + n]
                    block[:len(chunk)] += 0.3 * chunk
                    self._sim_pos += n
            self._process(block, spec)
            next_t += n / FS
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.monotonic()        # fell behind (debugger, sleep): do not burst
