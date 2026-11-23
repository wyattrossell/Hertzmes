"""Noise suppression for the speaker."""

import time

import numpy as np
import pytest

from hertzmes import denoise


def _db(x):
    return 10 * np.log10(np.mean(np.asarray(x, dtype=np.float64) ** 2) + 1e-20)


def _speechlike(n, rate, seed=0):
    """Bursts of a few harmonics with a moving pitch, half a second on and a quarter off: like talking."""
    t = np.arange(n) / rate
    pitch = 160 + 40 * np.sin(2 * np.pi * 0.7 * t)
    phase = 2 * np.pi * np.cumsum(pitch) / rate
    voice = sum((0.5 / k) * np.sin(k * phase) for k in range(1, 9))
    on = ((t % 0.75) < 0.5).astype(float)
    return (0.3 * voice * on).astype(np.float32), on


@pytest.mark.parametrize("rate", [48000, 12000])
def test_static_alone_is_turned_down_a_lot(rate):
    rng = np.random.default_rng(1)
    noise = (0.05 * rng.standard_normal(rate * 4)).astype(np.float32)
    d = denoise.Denoiser(rate)
    out = d.process(noise)
    late = slice(2 * rate, None)                                     # once it has learnt the noise
    assert _db(out[late]) < _db(noise[late]) - 15


@pytest.mark.parametrize("rate", [48000, 12000])
def test_speech_stays_and_the_noise_between_words_goes(rate):
    n = rate * 6
    voice, on = _speechlike(n, rate)
    rng = np.random.default_rng(2)
    noise = (0.04 * rng.standard_normal(n)).astype(np.float32)
    d = denoise.Denoiser(rate)
    out = d.process(voice + noise)
    lag = d.n                                                        # the suppressor's fixed delay
    out = np.concatenate([out[lag:], np.zeros(lag, np.float32)])
    late = np.arange(n) >= 2 * rate
    talking = late & (on > 0)
    quiet = late & (on == 0)
    quiet = quiet & np.roll(quiet, rate // 20) & np.roll(quiet, -rate // 20)   # away from the edges of words
    assert abs(_db(out[talking]) - _db((voice + noise)[talking])) < 3.0          # the voice is as loud as it was
    assert _db(out[quiet]) < _db(noise[quiet]) - 12                              # the gaps are far quieter
    # and what is left in the words is mostly voice: the error against the clean voice is smaller than the noise
    assert _db(out[talking] - voice[talking]) < _db(noise[talking]) - 3


def test_keyed_morse_is_kept_and_a_steady_whistle_is_not():
    rate = 12000
    t = np.arange(rate * 6) / rate
    keyed = ((t % 0.5) < 0.3).astype(np.float32)                    # on and off, as Morse is
    tone = (0.2 * np.sin(2 * np.pi * 800 * t)).astype(np.float32)
    rng = np.random.default_rng(3)
    noise = (0.02 * rng.standard_normal(len(t))).astype(np.float32)
    d = denoise.Denoiser(rate)
    out = d.process(tone * keyed + noise)
    out = np.concatenate([out[d.n:], np.zeros(d.n, np.float32)])
    marks = (t >= 2) & (keyed > 0)
    assert abs(_db(out[marks]) - _db((tone * keyed)[marks])) < 2.0
    # a whistle that never stops (a heterodyne) is part of the background to this method, and goes
    out = denoise.Denoiser(rate).process(tone + noise)
    assert _db(out[3 * rate:]) < _db(tone[3 * rate:]) - 10


def test_block_size_does_not_matter_and_length_is_kept():
    rate = 12000
    rng = np.random.default_rng(4)
    x = (0.05 * rng.standard_normal(rate * 3)).astype(np.float32)
    whole = denoise.Denoiser(rate).process(x)
    d, parts = denoise.Denoiser(rate), []
    for size in (1, 7, 100, 511, 4096, 333) * 40:
        if not len(x):
            break
        parts.append(d.process(x[:size]))
        assert len(parts[-1]) == len(x[:size])
        x = x[size:]
    got = np.concatenate(parts)
    assert np.allclose(got, whole[:len(got)], atol=1e-5)


def test_fast_enough_for_the_speaker():
    rate = 48000
    rng = np.random.default_rng(5)
    x = (0.05 * rng.standard_normal(rate * 10)).astype(np.float32)
    d = denoise.Denoiser(rate)
    t0 = time.perf_counter()
    for i in range(0, len(x), 1024):
        d.process(x[i:i + 1024])
    took = time.perf_counter() - t0
    print(f"10 s of 48 kHz audio in {took:.2f} s")
    assert took < 2.0


# ---- only what reaches the speaker -------------------------------------------------------------
@pytest.fixture
def fake_sd(monkeypatch):
    import sys

    from tests.test_sat import FakeSd

    monkeypatch.setattr(sys, "platform", "linux")      # no WASAPI look-up in the device helpers
    return FakeSd()


def _run(fake, device_in, device_out, seconds, seed):
    """Push noise into one device and collect what comes out of another, 10 ms at a time."""
    rng = np.random.default_rng(seed)
    sent, got = [], []
    for _ in range(int(seconds * 100)):
        block = (0.05 * rng.standard_normal(480)).astype(np.float32)
        sent.append(block)
        fake.push(device_in, 0.0, 480) if False else fake.stream("in", device_in).callback(
            block.reshape(-1, 1), 480, None, None)
        got.append(fake.pull(device_out, 480))
    return np.concatenate(sent), np.concatenate(got)


def test_the_speaker_gets_quiet_and_the_radio_gets_the_microphone_untouched(fake_sd):
    from hertzmes import voice

    link = voice.VoiceLink(sd=fake_sd)
    assert link.denoise                                   # on unless switched off
    assert link.start("Radio RX", "Radio TX")
    sent, heard = _run(fake_sd, 2, 1, 4.0, 1)             # the radio's noise, to the laptop's speaker
    assert _db(heard[2 * 48000:]) < _db(sent[2 * 48000:]) - 15
    link.talk(True)                                       # the microphone, to the radio: exactly as it came
    sent, to_radio = _run(fake_sd, 0, 3, 1.0, 2)
    assert np.array_equal(sent, to_radio)
    link.talk(False)
    link.denoise = False                                  # switched off: the speaker hears it as it came, at once
    sent, heard = _run(fake_sd, 2, 1, 1.0, 3)
    assert np.array_equal(sent, heard)
    link.denoise = True                                   # and on again
    sent, heard = _run(fake_sd, 2, 1, 4.0, 4)
    assert _db(heard[2 * 48000:]) < _db(sent[2 * 48000:]) - 15
    link.stop()


class _Receiver:
    """Enough of sdr.Receiver for the speaker pipe: listeners, and a squelch that is open."""

    def __init__(self):
        self.sinks, self.squelch_open = [], True

    def add_sink(self, fn):
        self.sinks.append(fn)

    def remove_sink(self, fn):
        self.sinks.remove(fn)


def test_sdr_speaker_is_quiet_but_every_other_listener_gets_the_audio_as_it_came(fake_sd):
    from hertzmes import voice

    rx = _Receiver()
    decoder_heard = []
    rx.add_sink(decoder_heard.append)                     # a decoder, listening beside the speaker
    link = voice.VoiceLink(sd=fake_sd)
    link.sdr = rx
    link.squelch = False
    assert link.start("", "", listen_only=True)
    rng = np.random.default_rng(5)
    sent, heard = [], []
    for _ in range(400):                                  # 4 s, 10 ms at a time
        block = (0.05 * rng.standard_normal(120)).astype(np.float32)
        sent.append(block)
        for fn in list(rx.sinks):
            fn(block)
        heard.append(fake_sd.pull(1, 480))
    sent, heard = np.concatenate(sent), np.concatenate(heard)
    assert np.array_equal(np.concatenate(decoder_heard), sent)          # untouched for the decoder
    assert _db(heard[2 * 48000:]) < _db(sent[2 * 12000:]) - 15          # quiet for the person
    link.stop()
