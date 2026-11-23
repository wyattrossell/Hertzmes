"""Software-defined receivers as a source of receive audio.

An SDR is tuned by the computer, so it can follow a satellite's Doppler shift exactly, and
it goes on receiving while the station's transceiver transmits. Here its samples are turned
into the same 12 kHz audio that the decoders, the waterfall and the voice link take from a
sound card, so everything that listens to a radio can listen to an SDR instead.

Only narrow FM is demodulated so far, and only one kind of receiver is driven: an RTL-SDR
dongle through `rtl_tcp`, the small server that comes with the RTL-SDR tools. Anything
else (a HackRF, say) needs a class with RtlTcp's five methods and nothing more.
"""

from __future__ import annotations

import re
import socket
import struct
import threading
import time

import numpy as np

from .dsp import FS, FirDecimator, lowpass_taps

IN = "sdr"                      # a preset's "audio from radio" when it is the SDR receiver
RATE = 240_000                  # samples a second asked of the receiver
OFFSET = RATE // 4              # it is tuned this far below the wanted signal, clear of its own DC spike
CHUNK = RATE // 10              # samples handled at a time (a tenth of a second)
DEVIATION = 5000.0              # Hz: full deviation of amateur narrow FM
DC_N = 240                      # audio samples (20 ms) whose mean is taken away as a steady offset
QUIET = 0.35                    # discriminator roughness (rad^2) under which a signal is there
RETRY_S = 3.0
DEFAULT_ADDR = "127.0.0.1:1234"
TUNERS = {1: "E4000", 2: "FC0012", 3: "FC0013", 4: "FC2580", 5: "R820T", 6: "R828D"}
MIN_HZ, MAX_HZ = 24_000_000, 1_766_000_000      # what the common R820T dongle tunes


class SdrError(Exception):
    pass


class RtlTcp:
    """Client of rtl_tcp. It only ever asks for samples: nothing here can transmit."""

    def __init__(self, host: str = "127.0.0.1", port: int = 1234, timeout: float = 3.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.tuner = ""
        self._sock: socket.socket | None = None

    def open(self) -> None:
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            head = self._recv(12)
        except OSError as e:
            self.close()
            raise SdrError(f"no rtl_tcp answering at {self.host}:{self.port} ({e}). Plug in the RTL-SDR "
                           "and start rtl_tcp: see SETUP > SDR.") from None
        if head[:4] != b"RTL0":
            self.close()
            raise SdrError(f"{self.host}:{self.port} answered, but not as rtl_tcp")
        self.tuner = TUNERS.get(struct.unpack(">I", head[4:8])[0], "unknown tuner")

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _recv(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            part = self._sock.recv(n - len(buf))
            if not part:
                raise OSError("the connection was closed")
            buf += part
        return bytes(buf)

    def _cmd(self, code: int, value: int) -> None:
        if self._sock is None:
            raise SdrError("the receiver is not connected")
        try:
            self._sock.sendall(struct.pack(">BI", code, int(value) & 0xFFFFFFFF))
        except OSError as e:
            raise SdrError(f"lost the connection to rtl_tcp: {e}") from None

    def set_freq(self, hz: int) -> None:
        self._cmd(0x01, hz)

    def set_rate(self, hz: int) -> None:
        self._cmd(0x02, hz)

    def set_gain(self, db: float | None) -> None:
        """None = the tuner's own automatic gain."""
        if db is None:
            self._cmd(0x03, 0)
        else:
            self._cmd(0x03, 1)
            self._cmd(0x04, int(round(db * 10)))

    def set_ppm(self, ppm: int) -> None:
        self._cmd(0x05, ppm)

    def read(self, n: int) -> np.ndarray:
        """n complex samples, each part between -1 and 1."""
        if self._sock is None:
            raise SdrError("the receiver is not connected")
        try:
            raw = np.frombuffer(self._recv(2 * n), dtype=np.uint8)
        except OSError as e:
            raise SdrError(f"lost the connection to rtl_tcp: {e}") from None
        v = (raw.astype(np.float32) - 127.5) / 127.5
        return (v[0::2] + 1j * v[1::2]).astype(np.complex64)


HACKRF_RATE = 10 * RATE         # 2.4 MS/s from the HackRF, brought down to RATE here
HACKRF_AHEAD = 600_000          # Hz: the HackRF is tuned this far below what is wanted (clear of its DC spike)
HACKRF_WINDOW = (150_000, 950_000)   # how far above its own centre the wanted signal may sit before it is retuned
HACKRF_VGA = 20                 # dB of baseband gain, fixed; the gain setting moves the LNA


def find_hackrf(path: str = "") -> str:
    """Where hackrf_transfer is: the path given (the program or its folder), else the PATH,
    else radioconda's usual places. '' if it is nowhere."""
    import os
    import shutil

    exe = "hackrf_transfer.exe" if os.name == "nt" else "hackrf_transfer"
    path = (path or "").strip().strip('"')
    if path:
        full = os.path.join(path, exe) if os.path.isdir(path) else path
        return full if os.path.isfile(full) else ""
    found = shutil.which("hackrf_transfer")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA", "")
    places = [os.path.join(local, "Hertzmes-tools", "hackrf", "Library", "bin")] if local else []
    places += [os.path.join(root, "radioconda", "Library", "bin")
               for root in (os.path.expanduser("~"), os.environ.get("ProgramData", ""), local) if root]
    for place in places:
        full = os.path.join(place, exe)
        if os.path.isfile(full):
            return full
    return ""


class HackRf:
    """A HackRF One, received through its own `hackrf_transfer` program writing samples to a
    pipe. It is only ever started with -r (receive): nothing here can make it transmit.

    hackrf_transfer cannot change frequency while it runs, so the HackRF is left on one
    centre frequency and the wanted signal is picked out of the 2.4 MHz it delivers here,
    in software. Following a satellite's Doppler shift, or moving a few hundred kHz, costs
    nothing; only a bigger move restarts the program (about a second)."""

    min_hz, max_hz = 1_000_000, 6_000_000_000
    tuner = "HackRF One"

    def __init__(self, program):
        """program: path of hackrf_transfer, or a whole command line as a list (tests)."""
        self._argv = [program] if isinstance(program, str) else list(program)
        self._proc = None
        self._errors: list[str] = []
        self._want = 0               # Hz the caller asked to be centred on
        self._hw = 0                 # Hz the running hackrf_transfer was started on
        self._lna, self._ppm = 24, 0
        self._dirty = True           # something changed that needs the program started again
        self._phase = 0.0
        self._shift = None
        self._turn = None
        self._front = FirDecimator(lowpass_taps(81, 120_000.0, HACKRF_RATE), 10, dtype=np.complex64)
        self.restarts = 0
        self.last_wide = None        # (samples, centre Hz, rate) of the last block as the HackRF sent it

    def open(self) -> None:
        import os

        if not self._argv or not self._argv[0] or not (os.path.isfile(self._argv[0]) or len(self._argv) > 1):
            raise SdrError("the hackrf_transfer program was not found. Install the HackRF tools (radioconda "
                           "has them) and give the program's place in SETUP > SDR.")

    def close(self) -> None:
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
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except Exception:
                    pass
        self._dirty = True

    def set_rate(self, hz: int) -> None:
        if hz != RATE:
            raise SdrError(f"the HackRF source delivers {RATE} samples a second only")

    def set_ppm(self, ppm: int) -> None:
        if int(ppm) != self._ppm:
            self._ppm, self._dirty = int(ppm), True

    def set_gain(self, db: float | None) -> None:
        """None = a middling 24 dB. The value sets the LNA (0 to 40 dB in steps of 8); the
        RF amplifier is never switched on."""
        lna = 24 if db is None else int(min(40, max(0, 8 * round(db / 8))))
        if lna != self._lna:
            self._lna, self._dirty = lna, True

    def set_freq(self, hz: int) -> None:
        self._want = int(hz)
        lo, hi = HACKRF_WINDOW
        if not lo <= self._want - self._hw <= hi:
            self._dirty = True       # out of what the running program is delivering

    def _start(self) -> None:
        import subprocess
        import sys

        self.close()
        self._hw = self._want - HACKRF_AHEAD
        argv = self._argv + ["-r", "-", "-f", str(self._hw), "-s", str(HACKRF_RATE), "-a", "0",
                             "-l", str(self._lna), "-g", str(HACKRF_VGA)]
        if self._ppm:
            argv += ["-C", str(self._ppm)]
        self._errors = []
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            self._proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            raise SdrError(f"the HackRF's program (hackrf_transfer) could not be started: {e}") from None
        threading.Thread(target=self._drain, args=(self._proc,), name="hackrf-stderr", daemon=True).start()
        self._front.reset()
        self._dirty = False
        self.restarts += 1

    def _drain(self, proc) -> None:
        """hackrf_transfer reports on stderr once a second; keep what looks like a complaint."""
        try:
            for raw in proc.stderr:
                line = raw.decode("ascii", "replace").strip()
                if line and ("fail" in line.lower() or "error" in line.lower() or "couldn't" in line.lower()):
                    self._errors.append(line)
        except (OSError, ValueError):
            pass

    def read(self, n: int) -> np.ndarray:
        """n complex samples at RATE, centred on the frequency last asked for."""
        if self._dirty or self._proc is None:
            self._start()
        need = 2 * 10 * n
        try:
            raw = self._proc.stdout.read(need)
        except (OSError, ValueError) as e:
            raise SdrError(f"the HackRF's program (hackrf_transfer) was lost: {e}") from None
        if len(raw) < need:
            time.sleep(0.2)          # let its last words arrive
            why = self._errors[-1] if self._errors else "it stopped without saying why"
            raise SdrError(f"the HackRF's program (hackrf_transfer) stopped: {why}. Is the HackRF plugged in, "
                           "and free of other programs?")
        iq = (np.frombuffer(raw, dtype=np.int8).astype(np.float32) / 128.0).view(np.complex64)
        self.last_wide = (iq, self._hw, HACKRF_RATE)
        shift =(self._want - self._hw) / HACKRF_RATE            # turns per sample to bring it to the centre
        if shift != self._shift or self._turn is None or len(self._turn) != len(iq):
            self._shift = shift
            self._turn = np.exp(-2j * np.pi * ((shift * np.arange(len(iq))) % 1.0)).astype(np.complex64)
        start = np.complex64(np.exp(-2j * np.pi * self._phase))
        self._phase = (self._phase + shift * len(iq)) % 1.0
        return self._front.process(iq * (self._turn * start))


class HackRfRaw:
    """Everything a HackRF delivers around one frequency, just as it comes: for signals too
    wide or too quick for the listening chain (aircraft transponders, for one). It is only
    ever started with -r (receive), the RF amplifier off."""

    def __init__(self, program, freq_hz: int, rate: int = 2_000_000, lna: int = 32, vga: int = 30):
        self._argv = ([program] if isinstance(program, str) else list(program)) + [
            "-r", "-", "-f", str(int(freq_hz)), "-s", str(int(rate)), "-a", "0", "-l", str(lna), "-g", str(vga)]
        self.rate = rate
        self._proc = None
        self._errors: list[str] = []

    def open(self) -> None:
        import subprocess
        import sys

        if not self._argv[0]:
            raise SdrError("the hackrf_transfer program was not found: see SETUP > SDR")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            self._proc = subprocess.Popen(self._argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            raise SdrError(f"the HackRF's program (hackrf_transfer) could not be started: {e}") from None
        threading.Thread(target=HackRf._drain, args=(self, self._proc), name="hackrf-stderr", daemon=True).start()

    def read(self, n: int) -> np.ndarray:
        if self._proc is None:
            raise SdrError("the HackRF is not open")
        try:
            raw = self._proc.stdout.read(2 * n)
        except (OSError, ValueError) as e:
            raise SdrError(f"the HackRF's program (hackrf_transfer) was lost: {e}") from None
        if len(raw) < 2 * n:
            time.sleep(0.2)
            why = self._errors[-1] if self._errors else "it stopped without saying why"
            raise SdrError(f"the HackRF's program (hackrf_transfer) stopped: {why}. Is the HackRF plugged in, "
                           "and free of other programs?")
        return (np.frombuffer(raw, dtype=np.int8).astype(np.float32) / 128.0).view(np.complex64)

    def close(self) -> None:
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
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except Exception:
                    pass


def hackrf_info(transfer_path: str, timeout: float = 8.0) -> str:
    """What `hackrf_info` (beside hackrf_transfer) says is plugged in, in one line."""
    import os
    import subprocess
    import sys

    folder, name = os.path.split(transfer_path)
    exe = os.path.join(folder, name.replace("hackrf_transfer", "hackrf_info"))
    if not os.path.isfile(exe):
        raise SdrError(f"hackrf_info was not found beside {transfer_path}")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        done = subprocess.run([exe], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=flags)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SdrError(f"hackrf_info did not answer: {e}") from None
    text = (done.stdout + done.stderr).decode("ascii", "replace")
    board = re.search(r"Board ID Number:\s*\d+\s*\(([^)]+)\)", text)
    firmware = re.search(r"Firmware Version:\s*(\S+)", text)
    if done.returncode != 0 or not board:
        last = next((ln.strip() for ln in reversed(text.splitlines()) if ln.strip()), "it said nothing")
        raise SdrError(f"No HackRF found: {last}")
    return f"{board.group(1)} found" + (f", firmware {firmware.group(1)}." if firmware else ".")


NFM, AM, WFM, USB, LSB = "NFM", "AM", "WFM", "USB", "LSB"
MODES = (NFM, AM, WFM, USB, LSB)
SSB_MID = 1500.0                # Hz: middle of the sideband that is kept (300 to 2700 Hz)


def offset_for(mode: str) -> int:
    """How far below the wanted frequency the receiver is centred for a mode. Broadcast FM is
    as wide as what is received, so it has to sit in the middle; everything else is kept to
    one side, clear of the receiver's own centre spike."""
    return 0 if mode == WFM else OFFSET


def spectrum(iq: np.ndarray, nfft: int = 2048, most: int = 16) -> np.ndarray:
    """Power spectrum in dB (lowest frequency first) of a block of samples, averaged over up
    to `most` stretches of it."""
    n = min(most, len(iq) // nfft)
    if n < 1:
        return np.full(nfft, -120.0, dtype=np.float32)
    step = (len(iq) - nfft) // max(1, n - 1) if n > 1 else 0
    win = np.hanning(nfft).astype(np.float32)
    p = np.zeros(nfft)
    for i in range(n):
        seg = iq[i * step:i * step + nfft]
        p += np.abs(np.fft.fft(seg * win)) ** 2
    p = np.fft.fftshift(p) / (n * float(np.sum(win ** 2)))
    return (10 * np.log10(p + 1e-15)).astype(np.float32)


class Demod:
    """Samples at RATE to 12 kHz audio, in any of MODES. `mode` may be changed at any time."""

    def __init__(self, mode: str = NFM):
        self.nfm = NbfmDemod()
        self.mode = mode
        self.on_wfm = None           # fn(discriminator output at RATE): broadcast FM's station text (RDS)
        self._wide = FirDecimator(lowpass_taps(61, 15_000.0, RATE), 5)          # broadcast FM audio, to 48 kHz
        self._ssb = FirDecimator(lowpass_taps(161, 1250.0, 48000), 4, dtype=np.complex64)
        self._audio = FirDecimator(lowpass_taps(95, 4500.0, 48000), 4)
        self.reset()

    def reset(self) -> None:
        self.nfm.reset()
        for f in (self._wide, self._ssb, self._audio):
            f.reset()
        self._wprev = 0j
        self._n48 = self._n12 = 0
        self._gain = 1.0
        self._dc = np.zeros(DC_N - 1)
        self.level_db = -120.0

    @property
    def open(self) -> bool:
        """The squelch: only narrow FM has one (noise in the other modes is quiet anyway)."""
        return self.nfm.open if self.mode == NFM else True

    def _steady(self, out: np.ndarray) -> np.ndarray:
        run = np.concatenate([self._dc, out])
        c = np.concatenate([[0.0], np.cumsum(run)])
        self._dc = run[-(DC_N - 1):]
        return out - (c[DC_N:] - c[:-DC_N])[-len(out):] / DC_N

    def _agc(self, a: np.ndarray, target: float = 0.2) -> np.ndarray:
        """Bring speech and tones to a steady loudness: quick to turn down, slow to turn up."""
        rms = float(np.sqrt(np.mean(a ** 2))) + 1e-9
        want = min(target / rms, 3000.0)
        self._gain = want if want < self._gain else self._gain + 0.2 * (want - self._gain)
        return np.clip(a * self._gain, -1.0, 1.0)

    def process(self, iq: np.ndarray) -> np.ndarray:
        if not len(iq):
            return np.zeros(0, dtype=np.float32)
        mode = self.mode
        if mode == NFM:
            out = self.nfm.process(iq)
            self.level_db = self.nfm.level_db
            return out
        if mode == WFM:                          # the signal is in the middle and fills what is received
            self.level_db = float(10 * np.log10(np.mean(np.abs(iq) ** 2) + 1e-12))
            d = np.angle(iq * np.conj(np.concatenate([[self._wprev], iq[:-1]])))
            self._wprev = iq[-1]
            if self.on_wfm is not None:
                self.on_wfm(d)
            a = self._audio.process(self._wide.process((d * (RATE / (2 * np.pi * 75_000.0))).astype(np.float32)))
            return np.clip(self._steady(a), -1.0, 1.0).astype(np.float32) if len(a) else a
        y = self.nfm.channel(iq)                 # +-8 kHz around the wanted frequency, at 48 kHz
        if not len(y):
            return np.zeros(0, dtype=np.float32)
        self.level_db = float(10 * np.log10(np.mean(np.abs(y) ** 2) + 1e-12))
        if mode == AM:
            a = self._audio.process(np.abs(y).astype(np.float32))
            return self._agc(self._steady(a)).astype(np.float32) if len(a) else a
        # single sideband: slide the wanted sideband's middle to zero, keep +-1.25 kHz, slide it back
        sign = 1.0 if mode == USB else -1.0
        t = (self._n48 + np.arange(len(y))) / 48000.0
        self._n48 += len(y)
        z = self._ssb.process((y * np.exp(-2j * np.pi * sign * SSB_MID * t)).astype(np.complex64))
        if not len(z):
            return np.zeros(0, dtype=np.float32)
        t = (self._n12 + np.arange(len(z))) / float(FS)
        self._n12 += len(z)
        return self._agc(2.0 * np.real(z * np.exp(2j * np.pi * sign * SSB_MID * t))).astype(np.float32)


class NbfmDemod:
    """Samples at RATE, with the wanted signal OFFSET above the centre, to 12 kHz audio."""

    def channel(self, iq: np.ndarray) -> np.ndarray:
        """The wanted channel alone (8 kHz either side), brought to the centre, at 48 kHz."""
        n = len(iq)
        turn = np.array([1, -1j, -1, 1j], dtype=np.complex64)[(self._phase + np.arange(n)) % 4]
        self._phase = (self._phase + n) % 4
        return self._channel.process(iq * turn)

    def __init__(self):
        self.level_db = -120.0       # strength of what is in the channel, dB below full scale
        self.rough = 3.0             # how noisy the discriminator output is: small when a signal is there
        self.quiet = QUIET           # the squelch opens under this roughness (smaller = needs a better signal)
        self.on_disc = None          # fn(discriminator output, radians a sample at 48 kHz): for fast data (AIS)
        self._channel = FirDecimator(lowpass_taps(121, 8000.0, RATE), 5, dtype=np.complex64)   # to 48 kHz
        self._audio = FirDecimator(lowpass_taps(95, 4500.0, 48000), 4)                       # to 12 kHz
        a = 1.0 - np.exp(-1.0 / (FS * 530e-6))                  # de-emphasis from 300 Hz, as an FM receiver has
        self._deemph = (a * (1.0 - a) ** np.arange(48))[::-1]
        self.reset()

    def reset(self) -> None:
        self._channel.reset()
        self._audio.reset()
        self._phase = 0
        self._prev = 0j
        self._tail = np.zeros(len(self._deemph) - 1)
        self._dc = np.zeros(DC_N - 1)
        self.rough = self.rough_now = 3.0

    @property
    def open(self) -> bool:
        """True while a carrier is quieting the receiver (what a squelch goes by). It takes a
        few tenths of a second of signal to open and shuts on the first noisy tenth."""
        return self.rough < self.quiet and self.rough_now < 1.5 * self.quiet

    def process(self, iq: np.ndarray) -> np.ndarray:
        n = len(iq)
        if not n:
            return np.zeros(0, dtype=np.float32)
        # bring the signal down from +OFFSET: a quarter of the sample rate is a turn of 1, -j, -1, j
        y = self.channel(iq)
        if not len(y):
            return np.zeros(0, dtype=np.float32)
        self.level_db = float(10 * np.log10(np.mean(np.abs(y) ** 2) + 1e-12))
        d = np.angle(y * np.conj(np.concatenate([[self._prev], y[:-1]])))
        self._prev = y[-1]
        if self.on_disc is not None:
            self.on_disc(d)
        self.rough_now = float(np.mean((d - np.mean(d)) ** 2))
        self.rough = 0.5 * self.rough + 0.5 * self.rough_now
        a = self._audio.process((d * (48000 / (2 * np.pi * DEVIATION))).astype(np.float32))
        if not len(a):
            return a
        buf = np.concatenate([self._tail, a])
        self._tail = buf[-(len(self._deemph) - 1):]
        out = np.convolve(buf, self._deemph, mode="valid")
        # being a little off frequency shows as a steady level: take away the mean of the last 20 ms
        run = np.concatenate([self._dc, out])
        c = np.concatenate([[0.0], np.cumsum(run)])
        mean = (c[DC_N:] - c[:-DC_N])[-len(out):] / DC_N
        self._dc = run[-(DC_N - 1):]
        return np.clip(out - mean, -1.0, 1.0).astype(np.float32)


class Receiver:
    """Keeps the SDR running while anything is listening, and hands every listener the audio.

    `make_source` returns an unopened source (RtlTcp or a stand-in) each time a connection
    is wanted; `settings()` returns {"gain": dB or None, "ppm": int}."""

    def __init__(self, make_source, settings=None, on_error=None, on_state=None):
        self._make, self._settings = make_source, settings or (lambda: {})
        self._on_error, self._on_state = on_error or (lambda text: None), on_state or (lambda: None)
        self.freq = 0                 # Hz being received
        self.tuner = ""               # what the receiver said it is, once connected
        self.connected = False
        self.demod = Demod()
        self.wide = None              # fn(samples, centre Hz, rate): everything the receiver delivers, for a waterfall
        self.tap = None               # fn(samples at RATE): what is being listened to, before it is demodulated
        self.override = None          # a source to use instead of the receiver (a recording being played back)
        self.passive: list = []       # fn(audio) called like the listeners, without keeping the receiver running
        self._sinks: list = []
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._retune = threading.Event()
        self._reopen = threading.Event()
        self._src = None
        self._centre = 0

    # ---- listeners --------------------------------------------------------------------
    def add_sink(self, fn) -> None:
        """fn(block of 12 kHz float32 audio) is called on the receiver's thread."""
        with self._lock:
            if fn not in self._sinks:
                self._sinks.append(fn)
            if self._thread is None:
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name="sdr", daemon=True)
                self._thread.start()

    def remove_sink(self, fn) -> None:
        with self._lock:
            if fn in self._sinks:
                self._sinks.remove(fn)
            thread = None if self._sinks else self._thread
            if thread is not None:
                self._thread = None
                self._stop.set()
        self._end(thread)

    def stop(self) -> None:
        with self._lock:
            self._sinks.clear()
            thread, self._thread = self._thread, None
            self._stop.set()
        self._end(thread)

    def _end(self, thread) -> None:
        if thread is None or thread is threading.current_thread():
            return
        thread.join(timeout=1.5)
        src = self._src
        if thread.is_alive() and src is not None:
            src.close()              # it is waiting for samples that are not coming: take the source away
            thread.join(timeout=3)

    @property
    def running(self) -> bool:
        return self._thread is not None

    @property
    def level_db(self) -> float:
        return self.demod.level_db

    @property
    def squelch_open(self) -> bool:
        return self.connected and self.demod.open

    @property
    def centre(self) -> int:
        """The frequency in the middle of the samples being listened to (what a recording keeps)."""
        return self._centre

    def set_freq(self, hz: int) -> None:
        hz = int(hz)
        if hz != self.freq:
            self.freq = hz
            self._retune.set()

    @property
    def mode(self) -> str:
        return self.demod.mode

    def set_mode(self, mode: str) -> None:
        if mode in MODES and mode != self.demod.mode:
            self.demod.mode = mode
            self._retune.set()        # broadcast FM is received centred, the rest to one side

    def retune(self) -> None:
        """Apply changed settings (gain, correction) to a running receiver."""
        self._retune.set()

    def reconnect(self) -> None:
        """Drop the connection and make it again (the address was changed)."""
        self._reopen.set()
        self._retune.set()

    # ---- the receiver's thread --------------------------------------------------------
    def _apply(self, src) -> None:
        cfg = self._settings()
        src.set_ppm(int(cfg.get("ppm") or 0))
        src.set_gain(cfg.get("gain"))
        self._centre = self.freq - offset_for(self.demod.mode)
        src.set_freq(self._centre)

    def _in_range(self, src) -> None:
        lo, hi = getattr(src, "min_hz", MIN_HZ), getattr(src, "max_hz", MAX_HZ)
        if not self.freq:
            raise SdrError("the SDR receiver has no frequency to listen on yet: set one on the RIG page")
        if not lo <= self.freq <= hi:
            raise SdrError(f"the SDR receiver cannot tune {self.freq / 1e6:.4f} MHz "
                           f"(it covers {lo / 1e6:.0f} to {hi / 1e6:.0f} MHz)")

    def _run(self) -> None:
        told = ""
        while not self._stop.is_set():
            src = None
            try:
                src = self._src = (self.override or self._make)()
                if not self.freq:                  # just connected: the radio's frequency is on its way
                    self._retune.wait(2.0)
                self._in_range(src)
                src.open()
                src.set_rate(RATE)
                self._retune.clear()
                self.demod.reset()
                self._apply(src)
                self.tuner, self.connected, told = getattr(src, "tuner", ""), True, ""
                self._on_state()
                self._reopen.clear()
                while not self._stop.is_set() and not self._reopen.is_set():
                    if self._retune.is_set():
                        self._retune.clear()
                        self._in_range(src)
                        self._apply(src)
                    iq = src.read(CHUNK)
                    wide = self.wide
                    if wide is not None:
                        # a HackRF delivers ten times more than is listened to: show all of it
                        wide(*(getattr(src, "last_wide", None) or (iq, self._centre, RATE)))
                    tap = self.tap
                    if tap is not None:
                        tap(iq)
                    audio = self.demod.process(iq)
                    if len(audio):
                        with self._lock:
                            sinks = list(self._sinks)
                        for fn in sinks:
                            fn(audio)
                        for fn in list(self.passive):
                            fn(audio)
            except SdrError as e:
                if str(e) != told:                 # said once, not every few seconds while it stays so
                    told = str(e)
                    self._on_error(told)
            except Exception as e:                 # a bug here must not take the program down
                self._on_error(f"SDR receiver error: {e!r}")
            finally:
                self._src = None
                if src is not None:
                    src.close()
                if self.connected:
                    self.connected = False
                    self._on_state()
            end = time.monotonic() + RETRY_S       # try again in a little while, sooner if retuned
            while not self._stop.is_set() and time.monotonic() < end and not self._retune.is_set():
                time.sleep(0.05)


def parse_addr(text: str) -> tuple[str, int]:
    """'host:port' (either part may be left out) -> (host, port)."""
    text = (text or "").strip() or DEFAULT_ADDR
    host, sep, port = text.rpartition(":")
    if not sep:
        return text, 1234
    try:
        return host or "127.0.0.1", int(port)
    except ValueError:
        raise SdrError(f"'{text}' is not an address: write it as host:port, such as {DEFAULT_ADDR}") from None


def probe(addr: str, hz: int = 145_800_000) -> str:
    """Connect once, read a little, and say what is there (raises SdrError if nothing is)."""
    host, port = parse_addr(addr)
    src = RtlTcp(host, port)
    src.open()
    try:
        src.set_rate(RATE)
        src.set_gain(None)
        src.set_freq(hz)
        iq = src.read(RATE // 5)
    finally:
        src.close()
    level = 10 * np.log10(float(np.mean(np.abs(iq) ** 2)) + 1e-12)
    return f"RTL-SDR found at {host}:{port}: tuner {src.tuner}, {level:.0f} dB of full scale coming in."
