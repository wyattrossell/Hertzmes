"""Hearing again what has just gone by: the half minute kept, and the clips saved from it."""

import time

import numpy as np
import pytest

from hertzmes import capture, sdr
from hertzmes.dsp import FS


def fm(rate, seconds, offset_hz, tone_hz, t0=0.0, dev=3000.0, level=0.3, noise=0.01, seed=1):
    """An FM station `offset_hz` from the middle of what is received, carrying a steady tone."""
    n = int(rate * seconds)
    t = t0 + np.arange(n) / rate
    phase = 2 * np.pi * offset_hz * t + (dev / tone_hz) * np.sin(2 * np.pi * tone_hz * t)
    rng = np.random.default_rng(seed)
    x = level * np.exp(1j * phase) + noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    return x.astype(np.complex64)


def pitch(audio):
    a = audio - audio.mean()
    spec = np.abs(np.fft.rfft(a * np.hanning(len(a))))
    return float(np.argmax(spec[5:]) + 5) * FS / len(a)


def filled(rate, centre, station, tones, block_s=0.1, each_s=2.0, end=1_000_000.0):
    """A ring that heard a station sending one tone after another, `each_s` of each, ending at `end`."""
    ring = capture.Ring(30.0)
    total = each_s * len(tones)
    t = 0.0
    for tone in tones:
        for k in range(int(each_s / block_s)):
            ring.add(fm(rate, block_s, station - centre, tone, t0=t), centre, rate, now=end - total + t + block_s)
            t += block_s
    return ring


@pytest.mark.parametrize("rate", [sdr.RATE, sdr.HACKRF_RATE])
def test_a_transmission_that_is_over_is_heard_again_from_what_was_kept(rate):
    centre, station = 146_460_000.0, 146_520_000.0
    ring = filled(rate, centre, station, [1000.0, 600.0])
    held = ring.freeze()
    assert abs(held.end - 1_000_000.0) < 1e-6 and abs(held.start - (1_000_000.0 - 4.0)) < 0.01
    assert abs(ring.held_s - 4.0) < 0.01
    first = held.audio(station, sdr.NFM, held.start, 1.5)
    assert 1.2 * FS < len(first) <= 1.5 * FS and abs(pitch(first[FS // 4:]) - 1000) < 12
    later = held.audio(station, sdr.NFM, held.end - 1.5, 5.0)        # from a later moment to the end of what is kept
    assert 1.1 * FS < len(later) < 1.7 * FS and abs(pitch(later[FS // 4:]) - 600) < 12
    assert float(np.sqrt(np.mean(first[FS // 4:] ** 2))) > 0.05     # a tone, not silence
    # the ring goes on while the frozen half minute stays as it was
    ring.add(fm(rate, 0.1, 0.0, 400.0), centre, rate, now=2_000_000.0)
    assert held.end < 1_500_000.0 and abs(ring.held_s - 0.1) < 0.01  # and the old blocks have gone from the ring


def test_only_what_was_being_received_can_be_heard_again():
    centre = 146_460_000.0
    held = filled(sdr.RATE, centre, 146_520_000.0, [1000.0], each_s=1.0).freeze()
    assert held.covers(146_520_000.0, held.end - 0.5) and held.covers(146_400_000.0, held.end - 0.5)
    assert not held.covers(146_900_000.0, held.end - 0.5)            # outside the 240 kHz
    assert not held.covers(146_575_000.0, held.end - 0.5)            # too near the edge to demodulate
    assert len(held.audio(146_900_000.0, sdr.NFM, held.start)) == 0
    empty = capture.Ring().freeze()
    assert not empty.covers(146_520_000.0, 0.0) and len(empty.audio(146_520_000.0, sdr.NFM, 0.0)) == 0


def test_a_stretch_ends_where_the_receiver_was_moved():
    ring = capture.Ring(30.0)
    for k in range(10):
        ring.add(fm(sdr.RATE, 0.1, 60_000.0, 1000.0, t0=k * 0.1), 146_460_000.0, sdr.RATE, now=100.0 + (k + 1) * 0.1)
    for k in range(10):
        ring.add(fm(sdr.RATE, 0.1, 60_000.0, 700.0, t0=k * 0.1), 440_000_000.0, sdr.RATE, now=101.0 + (k + 1) * 0.1)
    held = ring.freeze()
    a = held.audio(146_520_000.0, sdr.NFM, held.start, 5.0)
    assert 0.7 * FS < len(a) < 1.1 * FS                              # the first second only
    assert held.span_at(101.5)[0] == 440_000_000.0 - sdr.RATE / 2


def test_other_ways_of_listening_work_on_what_was_kept():
    rate, centre = sdr.RATE, 14_000_000.0
    n = int(rate * 1.5)
    t = np.arange(n) / rate
    carrier = (0.2 * np.exp(2j * np.pi * 61_000.0 * t)).astype(np.complex64)    # 1 kHz above 14.060 MHz
    ring = capture.Ring()
    for i in range(0, n, rate // 10):
        ring.add(carrier[i:i + rate // 10], centre, rate, now=50.0 + (i + rate // 10) / rate)
    held = ring.freeze()
    usb = held.audio(14_060_000.0, sdr.USB, held.start, 1.5)
    assert abs(pitch(usb[FS // 3:]) - 1000) < 15                     # heard as a 1 kHz whistle in upper sideband
    lsb = held.audio(14_062_000.0, sdr.LSB, held.start, 1.5)
    assert abs(pitch(lsb[FS // 3:]) - 1000) < 15                     # and 1 kHz below 14.062 in lower


def test_only_the_ten_newest_clips_are_kept_and_one_can_be_copied_out(tmp_path):
    clips = capture.Clips(tmp_path / "clips")
    tone = (0.3 * np.sin(2 * np.pi * 800 * np.arange(FS) / FS)).astype(np.float32)
    assert clips.save(tone[:100], 146.52e6, "NFM", 0.0) is None      # too short to be anything
    for k in range(13):
        c = clips.save(tone, 146.52e6 + 1000 * k, "NFM", 1_800_000_000.0 + 60 * k)
        assert c is not None
    kept = clips.items()
    assert len(kept) == 10 and kept[0].path == c.path                # newest first; the three oldest made way
    assert "146.5320 NFM" in kept[0].label and kept[0].label.endswith("1 s")
    again = clips.save(tone, 146.532e6, "NFM", 1_800_000_000.0 + 60 * 12)    # the same moment twice: both kept
    assert again.path != c.path and len(clips.items()) == 10
    audio, rate = kept[0].read()
    assert rate == FS and abs(pitch(audio) - 800) < 5
    out = clips.export(kept[0], tmp_path / "mine")
    assert out.read_bytes() == kept[0].path.read_bytes() and out.parent == tmp_path / "mine"
    assert clips.export(kept[0], tmp_path / "mine") != out           # exported again: neither is overwritten
    assert capture.Clips(tmp_path / "none").items() == []
