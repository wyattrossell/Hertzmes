"""Telling a packet signal from hiss, speech-like sound and silence (`hertzmes/carrier.py`)."""

import numpy as np

from hertzmes import ax25
from hertzmes.carrier import Carrier
from hertzmes.dsp import FS


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def hiss(seconds, level=0.1, seed=1):
    """Receiver noise as an FM set's speaker gives it with the squelch open: most of it low."""
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(int(seconds * FS))
    spec = np.fft.rfft(white)
    f = np.fft.rfftfreq(len(white), 1 / FS)
    spec /= np.sqrt(1 + (f / 400.0) ** 2)                 # de-emphasis
    x = np.fft.irfft(spec, len(white))
    return (level * x / np.sqrt(np.mean(x * x))).astype(np.float32)


def feed(c, clock, x, block=512):
    """Feed sound at the speed it would arrive; returns for how much of it the channel was busy."""
    busy = 0
    for i in range(0, len(x), block):
        c.feed(x[i:i + block])
        clock.t += block / FS
        busy += c.busy()
    return busy / max(1, len(x) // block)


def test_a_packet_is_a_carrier_and_hiss_speech_and_silence_are_not():
    clock = Clock()
    c = Carrier(clock=clock)
    assert feed(c, clock, hiss(3.0)) == 0 and c.last_share < 0.4
    assert feed(c, clock, np.zeros(FS, np.float32)) == 0
    voice = sum(a * np.sin(2 * np.pi * f * np.arange(2 * FS) / FS) for f, a in ((220, 0.3), (440, 0.2), (700, 0.1)))
    assert feed(c, clock, voice.astype(np.float32)) == 0
    frame = ax25.aprs_frame("N0ABC", b">a status line long enough to last a moment", path=())
    packet = ax25.modulate(frame, 300, 0.3)
    assert feed(c, clock, packet) > 0.9
    # in the noise of an open squelch too, at a level a handheld really gives
    c.reset()
    noisy = packet + hiss(len(packet) / FS, 0.05, seed=2)[:len(packet)]
    assert feed(c, clock, noisy) > 0.9
    # and it lets go a moment after the signal ends
    quiet = hiss(1.0, 0.05, seed=3)
    assert feed(c, clock, quiet[:FS // 2]) < 0.6 and not c.busy()


def test_a_very_weak_trace_of_tone_under_the_floor_is_not_a_carrier():
    clock = Clock()
    c = Carrier(clock=clock)
    whisper = (1e-4 * np.sin(2 * np.pi * 1700 * np.arange(FS) / FS)).astype(np.float32)
    assert feed(c, clock, whisper) == 0
