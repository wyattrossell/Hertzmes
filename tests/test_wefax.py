"""HF weather fax: charts through made-up receiver audio and back."""

from __future__ import annotations

import time

import numpy as np
import pytest

from hertzmes import wefax
from hertzmes.dsp import FS

W = wefax.pixels_across(576)


def decode(audio: np.ndarray, **kw) -> tuple[list[tuple], np.ndarray | None]:
    dec = wefax.Decoder(**kw)
    events = []
    for i in range(0, len(audio), FS):
        events += dec.feed(audio[i:i + FS])
    done = [e[1] for e in events if e[0] == "done"]
    return events, (done[0] if done else None)


def noisy(audio: np.ndarray, sigma: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (audio + rng.normal(0, sigma, len(audio))).astype(np.float32)


def diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a.astype(int) - b.astype(int)).mean())


def bar_column(img: np.ndarray, rows: slice) -> float:
    """Where the right-hand vertical bar (4 px at W - 200) is, from its darkness."""
    part = 255.0 - img[rows, W - 240:W - 160].astype(float)
    weight = part.mean(axis=0)
    return W - 240 + float((weight * np.arange(len(weight))).sum() / weight.sum())


CHART = wefax.test_chart(240)


def test_clean_round_trip():
    events, img = decode(wefax.encode(CHART))
    kinds = [e[0] for e in events]
    assert kinds[0] == "start" and events[0][1] == 576
    assert ("phasing", 0.0) in events or abs(dict(e for e in events if e[0] == "phasing")["phasing"]) < 2
    assert kinds.count("done") == 1 and kinds[-1] == "done"
    assert img.shape == (240, W) and img.dtype == np.uint8
    assert diff(img, CHART) < 2.0
    assert abs(bar_column(img, slice(10, 35)) - (W - 198.5)) < 1.0


@pytest.mark.parametrize("ppm", [150.0, -150.0])
def test_clock_error_is_measured_and_the_chart_is_not_slanted(ppm):
    chart = wefax.test_chart(480)                   # four minutes
    events, img = decode(wefax.encode(chart, ppm=ppm))
    measured = dict(e for e in events if e[0] == "phasing")["phasing"]
    assert abs(measured - ppm) < 3.0
    assert img.shape == (480, W)
    top, bottom = bar_column(img, slice(10, 35)), bar_column(img, slice(450, 475))
    assert abs(top - bottom) < 2.0, (top, bottom)
    assert diff(img, chart) < 3.0
    # without the measurement the same chart would lean by far more than that
    _, slanted = decode(wefax.encode(chart, ppm=ppm, phasing_s=0.0))
    assert diff(slanted[:len(chart)], chart[:len(slanted)]) > 20.0


def test_mistuned_20_hz():
    for offset in (20.0, -20.0):
        _, img = decode(wefax.encode(CHART, offset_hz=offset))
        assert img.shape == (240, W)
        assert diff(img, CHART) < 2.5


def test_noisy():
    # 0.5 tone, 0.15 rms noise over 6 kHz: about 11 dB in the 2.4 kHz a receiver passes.
    _, img = decode(noisy(wefax.encode(CHART, ppm=80.0, offset_hz=10.0), 0.15, seed=3))
    assert img.shape == (240, W)
    assert diff(img, CHART) < 18.0
    assert abs(bar_column(img, slice(10, 35)) - bar_column(img, slice(210, 235))) < 2.0


def test_ioc_288_and_other_speeds():
    small = wefax.test_chart(60, ioc=288)
    events, img = decode(wefax.encode(small, ioc=288, phasing_s=10.0), ioc=576)
    assert ("start", 288) in events
    assert img.shape == (60, wefax.pixels_across(288)) == (60, 904)
    assert diff(img, small) < 3.0
    for lpm in (60, 90, 240):
        chart = wefax.test_chart(48)
        _, img = decode(wefax.encode(chart, lpm=lpm, phasing_s=10.0), lpm=lpm)
        assert img.shape == (48, W), lpm
        assert diff(img, chart) < (5.0 if lpm == 240 else 3.0), lpm


def test_start_and_stop_tones():
    audio = wefax.encode(CHART, start_s=5.0, stop_s=5.0)
    dec = wefax.Decoder()
    seen = []
    for i in range(0, len(audio), FS // 10):
        for e in dec.feed(audio[i:i + FS // 10]):
            seen.append((e[0], (i + FS // 10) / FS))
    start = next(t for k, t in seen if k == "start")
    done = next(t for k, t in seen if k == "done")
    assert 0.5 + 1.4 < start < 0.5 + 2.0           # 1.5 s into the start tone
    picture_end = 0.5 + 5 + 30 + 120
    assert picture_end + 2.4 < done < picture_end + 3.2
    assert dec.state == "idle"
    lines = [k for k, _ in seen if k == "line"]
    assert len(lines) >= 240                        # lines of the stop tone are dropped at the end


def test_manual_start_and_stop():
    audio = wefax.encode(CHART[:60], start_s=0.0, phasing_s=0.0, stop_s=0.0, black_s=0.0,
                         lead_s=1.0)
    dec = wefax.Decoder()
    events = dec.feed(audio[:FS])                   # the lead, silence
    assert events == []
    dec.start()
    events = dec.feed(audio[FS:])
    assert sum(e[0] == "line" for e in events) >= 60
    events = dec.stop()
    assert events[0][0] == "done"
    img = events[0][1][:60]
    # Started by hand there is no phasing to say where a line begins: it begins where the
    # button was pressed, which here is right (but for the filter's few samples).
    best = min(diff(np.roll(img, dx, axis=1)[:, 20:-20], CHART[:60, 20:-20]) for dx in range(-10, 11))
    assert best < 3.0
    assert dec.stop() == []


def test_awkward_block_sizes():
    audio = noisy(wefax.encode(CHART[:80], ppm=-90.0, phasing_s=15.0), 0.1, seed=5)
    _, whole = decode(audio)
    dec = wefax.Decoder()
    rng = np.random.default_rng(8)
    events = []
    i = 0
    while i < len(audio):
        n = int(rng.choice([1, 7, 1199, 1200, 1201, 6000, 33333]))
        events += dec.feed(audio[i:i + n])
        i += n
    done = [e[1] for e in events if e[0] == "done"]
    assert len(done) == 1
    assert done[0].shape == whole.shape
    assert np.abs(done[0].astype(int) - whole.astype(int)).max() <= 1


def test_noise_alone_gives_nothing():
    rng = np.random.default_rng(1)
    events, img = decode(rng.normal(0, 0.3, 60 * FS).astype(np.float32))
    assert events == [] and img is None


def test_speed_ten_minute_chart():
    chart = wefax.test_chart(1200)                  # ten minutes at 120 lines a minute
    audio = wefax.encode(chart, ppm=40.0)
    seconds = len(audio) / FS
    start = time.perf_counter()
    events, img = decode(audio)
    took = time.perf_counter() - start
    assert img.shape == (1200, W)
    assert diff(img, chart) < 3.0
    assert took < seconds / 20, (took, seconds)
