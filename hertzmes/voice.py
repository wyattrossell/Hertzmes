"""Speech through the computer.

A radio on a sound-card interface (a Digirig, say) has its speaker and microphone sockets
taken by the interface, so the operator hears and speaks through the computer instead:
the radio's receive audio is played on the computer's speaker, and while transmitting the
computer's microphone is passed to the radio. The microphone reaches the radio only between
talk(True) and talk(False); keying is not done here (it goes through RigManager).
"""

from __future__ import annotations

import collections
import threading

import numpy as np
from PySide6.QtCore import QObject, Signal

from . import audio
from .denoise import Denoiser

FS = 48000
MAX_BUFFER = int(0.25 * FS)       # two sound cards never run at quite the same rate: drop, do not lag


class VoiceError(Exception):
    pass


class _Quieter:
    """Noise suppression for a pipe that ends at the speaker, switched by its link's `denoise`
    (read on every block, so the switch takes effect at once)."""

    def __init__(self, link, rate: int):
        self._link, self._rate = link, rate
        self._d: Denoiser | None = None

    def __call__(self, block: np.ndarray) -> np.ndarray:
        if self._link is None or not self._link.denoise:
            self._d = None                     # off: the audio as it came; on again: start afresh
            return block
        if self._d is None:
            self._d = Denoiser(self._rate)
        return self._d.process(block)


class _Pipe:
    """Samples from one device to another, passed only while `gate` is set. `link` is given
    for a pipe to the speaker only: its noise suppression switch then applies. `radio` says
    which end is the radio's sound device ("in" or "out"): that end is opened raw, so that
    Windows does not run its own sound processing on the radio's audio."""

    def __init__(self, sd, src: int, dst: int, link=None, radio: str = ""):
        self._quiet = _Quieter(link, FS)
        self.gate = False
        self.peak = 0.0
        self._q: collections.deque = collections.deque()
        self._have = 0
        self._rest = np.zeros(0, dtype=np.float32)
        self._lock = threading.Lock()
        kw = dict(samplerate=FS, channels=1, dtype="float32")
        if radio == "in":
            self._in = audio.radio_stream(sd, sd.InputStream, src, callback=self._take, **kw)
        else:
            self._in = sd.InputStream(device=src, callback=self._take,
                                      extra_settings=audio._extra(sd, src), **kw)
        try:
            if radio == "out":
                self._out = audio.radio_stream(sd, sd.OutputStream, dst, callback=self._give, **kw)
            else:
                self._out = sd.OutputStream(device=dst, callback=self._give,
                                            extra_settings=audio._extra(sd, dst), **kw)
        except Exception:
            self._in.close()
            raise

    def start(self) -> None:
        self._in.start()
        self._out.start()

    def close(self) -> None:
        for s in (self._in, self._out):
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    def _take(self, indata, frames, time_info, status) -> None:
        if not self.gate:
            return
        block = indata[:, 0].copy()
        self.peak = max(self.peak, float(np.max(np.abs(block))) if len(block) else 0.0)
        block = self._quiet(block)
        with self._lock:
            self._q.append(block)
            self._have += len(block)
            while self._have > MAX_BUFFER and len(self._q) > 1:
                self._have -= len(self._q.popleft())

    def _give(self, outdata, frames, time_info, status) -> None:
        out = self._rest
        with self._lock:
            if not self.gate:                  # closed: forget what was waiting
                self._q.clear()
                self._have = 0
                out = out[:0]
            while len(out) < frames and self._q:
                block = self._q.popleft()
                self._have -= len(block)
                out = np.concatenate([out, block])
        n = min(frames, len(out))
        outdata[:n, 0] = out[:n]
        outdata[n:, 0] = 0.0
        self._rest = out[n:]


class _SdrPipe:
    """The SDR receiver's 12 kHz audio to the computer's speaker, silent while its squelch is shut."""

    def __init__(self, sd, receiver, dst: int, squelch: bool, link=None):
        self._quiet = _Quieter(link, 12000)
        self.gate = False
        self.peak = 0.0
        self.squelch = squelch
        self._rx = receiver
        self._taps = audio._RESAMPLE_TAPS * audio.RATIO
        self._up = np.zeros(len(self._taps) - 1)
        self._q: collections.deque = collections.deque()
        self._have = 0
        self._rest = np.zeros(0, dtype=np.float32)
        self._lock = threading.Lock()
        self._out = sd.OutputStream(device=dst, samplerate=FS, channels=1, dtype="float32",
                                    callback=self._give, extra_settings=audio._extra(sd, dst))

    def start(self) -> None:
        self._out.start()
        self._rx.add_sink(self._take)

    def close(self) -> None:
        self._rx.remove_sink(self._take)
        try:
            self._out.stop()
            self._out.close()
        except Exception:
            pass

    def _take(self, block: np.ndarray) -> None:          # the receiver's thread
        if not self.gate or (self.squelch and not self._rx.squelch_open):
            self._up[:] = 0.0
            return
        block = self._quiet(block)
        up = np.zeros(len(block) * audio.RATIO)
        up[::audio.RATIO] = block
        buf = np.concatenate([self._up, up])
        self._up = buf[-(len(self._taps) - 1):]
        out = np.convolve(buf, self._taps, mode="valid").astype(np.float32)
        with self._lock:
            self._q.append(out)
            self._have += len(out)
            while self._have > 2 * MAX_BUFFER and len(self._q) > 1:
                self._have -= len(self._q.popleft())

    _give = _Pipe._give


class _EngineTap:
    """The sound-card engine's receive audio, looked at the way a speaker pipe looks at a receiver."""

    squelch_open = True

    def __init__(self, engine):
        self._engine = engine

    def add_sink(self, fn) -> None:
        self._engine.monitors.append(fn)

    def remove_sink(self, fn) -> None:
        if fn in self._engine.monitors:
            self._engine.monitors.remove(fn)


class VoiceLink(QObject):
    runningChanged = Signal(bool)
    error = Signal(str)

    def __init__(self, sd=None, parent=None):
        super().__init__(parent)
        self._sd = sd                          # a stand-in for the sounddevice module, in tests
        self.sdr = None                        # sdr.Receiver, for presets that receive through the SDR
        self.squelch = True                    # SDR receive: silence instead of noise between signals
        self.duplex = False                    # SDR receive: go on listening while talking (headphones!)
        # static and hiss taken out of what reaches the SPEAKER only; nothing the computer decodes
        # is touched, and the microphone's way to the radio is not either
        self.denoise = True
        self._monitor = None                   # the sound-card engine's audio, also on the speaker
        self.running = False
        self.talking = False
        self._listen = None
        self._talk: _Pipe | None = None

    def start(self, radio_in: str, radio_out: str, mic: str = "", speaker: str = "",
              listen_only: bool = False) -> bool:
        """Open the four sound devices. Returns False (and says why) if that cannot be done.
        `listen_only` (an SDR receiver by itself): only the speaker is opened."""
        self.stop()
        try:
            if listen_only:
                if self.sdr is None:
                    raise VoiceError("No SDR receiver is set up.")
                sd = self._sd or audio._sd()
                self._listen = _SdrPipe(sd, self.sdr, audio._find_device(sd, speaker, False), self.squelch, self)
                self._listen.gate = True
                self._listen.start()
                self.running = True
                self.runningChanged.emit(True)
                return True
            if not radio_in or not radio_out:
                raise VoiceError("This radio's preset uses the computer's own sound devices. Choose the "
                                 "radio's sound device (AUDIO FROM RADIO and AUDIO TO RADIO) in "
                                 "SETUP > RADIOS first.")
            sd = self._sd or audio._sd()
            from_sdr = radio_in == audio.SDR_IN
            if from_sdr and self.sdr is None:
                raise VoiceError("No SDR receiver is set up.")
            r_in = -1 if from_sdr else audio._find_device(sd, radio_in, True)
            r_out = audio._find_device(sd, radio_out, False)
            m_in = audio._find_device(sd, mic, True)
            s_out = audio._find_device(sd, speaker, False)
            if m_in == r_in or s_out == r_out:
                # the radio would be fed its own audio, or the speaker would be the radio
                raise VoiceError("Windows is using the radio's sound device as the computer's own "
                                 "microphone or speaker. Make the laptop's microphone and speaker the "
                                 "default devices in the Windows sound settings.")
            self._listen = (_SdrPipe(sd, self.sdr, s_out, self.squelch, self) if from_sdr
                            else _Pipe(sd, r_in, s_out, self, radio="in"))
            self._talk = _Pipe(sd, m_in, r_out, radio="out")
            self._listen.gate = True
            self._listen.start()
            self._talk.start()
        except Exception as e:
            self._close()
            self.error.emit(str(e) if isinstance(e, VoiceError) else f"Voice audio failed: {e}")
            return False
        self.running = True
        self.runningChanged.emit(True)
        return True

    def monitor(self, engine, on: bool, radio_out: str = "", speaker: str = "") -> bool:
        """Also play what the sound-card engine receives on the computer's speaker (noise reduction
        applies there, never to what the engine hands its decoders). Returns False and says why if
        it cannot be done."""
        if self._monitor is not None:
            self._monitor.close()
            self._monitor = None
        if not on:
            return True
        try:
            sd = self._sd or audio._sd()
            s_out = audio._find_device(sd, speaker, False)
            if radio_out and s_out == audio._find_device(sd, radio_out, False):
                raise VoiceError("Windows is using the radio's sound device as the computer's own speaker. "
                                 "Make the laptop's speaker the default device in the Windows sound settings.")
            pipe = _SdrPipe(sd, _EngineTap(engine), s_out, squelch=False, link=self)
            pipe.gate = True
            pipe.start()
        except Exception as e:
            self.error.emit(str(e) if isinstance(e, VoiceError) else f"The speaker could not be opened: {e}")
            return False
        self._monitor = pipe
        return True

    @property
    def monitoring(self) -> bool:
        return self._monitor is not None

    def stop(self) -> None:
        self._close()
        self.talking = False
        if self.running:
            self.running = False
            self.runningChanged.emit(False)

    def _close(self) -> None:
        for p in (self._listen, self._talk):
            if p is not None:
                p.close()
        self._listen = self._talk = None

    def talk(self, on: bool) -> None:
        """Pass the microphone to the radio (and silence the speaker) while `on`."""
        if not self.running or self._talk is None or on == self.talking:
            return
        self.talking = on
        self._talk.peak = 0.0
        self._talk.gate = on
        # a transceiver hears nothing while it transmits; an SDR does, and with `duplex` the
        # operator goes on hearing the satellite's downlink (their own voice included)
        self._listen.gate = not on or (self.duplex and isinstance(self._listen, _SdrPipe))

    def mic_peak(self) -> float:
        """Loudest microphone sample of the present transmission (0 to 1)."""
        return self._talk.peak if self._talk is not None else 0.0
