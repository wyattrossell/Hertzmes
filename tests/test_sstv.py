import wave
from pathlib import Path

import numpy as np
import pytest

from hertzmes import sstv
from hertzmes.modem import psk31, rtty

DATA = Path(__file__).parent / "data" / "sstv"


def make_card(w, h):
    """Colour bars, a grey ramp, fine vertical lines and a diagonal: slant, colour
    order and sideways shifts all show up as large errors."""
    img = np.zeros((h, w, 3), np.uint8)
    bars = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255),
            (255, 0, 0), (0, 0, 255), (0, 0, 0)]
    for i, col in enumerate(bars):
        img[: h // 2, i * w // 8:(i + 1) * w // 8] = col
    img[h // 2: h * 3 // 4] = np.linspace(0, 255, w)[None, :, None]
    x = np.arange(w)
    img[h * 3 // 4:, :, :] = np.where((x // 8) % 2 == 0, 230, 30)[None, :, None]
    for yy in range(h):
        img[yy, (yy * w // h) % w] = (255, 128, 0)
    return img


def psnr(a, b):
    mse = np.mean((a.astype(float) - b.astype(float)) ** 2)
    return 99.0 if mse == 0 else 10 * np.log10(255 ** 2 / mse)


def decode(audio, block=1024, start=None):
    d = sstv.Decoder()
    if start:
        d.start(start)
    events = []
    for i in range(0, len(audio), block):
        events += d.feed(audio[i:i + block])
    return d, events


def padded(audio, lead=6000, tail=12000, sigma=0.0, seed=1):
    x = np.concatenate([np.zeros(lead, np.float32), audio, np.zeros(tail, np.float32)])
    if sigma:
        x = x + sigma * np.random.default_rng(seed).standard_normal(len(x)).astype(np.float32)
    return x


_AUDIO = {}


def audio_for(name):
    if name not in _AUDIO:
        m = sstv.MODES[name]
        _AUDIO[name] = sstv.encode(make_card(m.width, m.height), m)
    return _AUDIO[name]


# ---- modes and encoder -----------------------------------------------------------
def test_mode_table_matches_published_timings():
    line = {n: round(m.line_ms, 3) for n, m in sstv.MODES.items()}
    assert line == {"Robot 36": 150.0, "Martin M2": 226.798, "Scottie S2": 277.692,
                    "Scottie S1": 428.22, "Martin M1": 446.446}
    assert {n: m.vis for n, m in sstv.MODES.items()} == {
        "Robot 36": 8, "Martin M2": 40, "Scottie S2": 56, "Scottie S1": 60, "Martin M1": 44}
    assert [m.name for m in sstv.by_speed()] == ["Robot 36", "Martin M2", "Scottie S2",
                                                 "Scottie S1", "Martin M1"]
    assert sstv.MODES["Robot 36"].seconds == pytest.approx(36.9, abs=0.1)
    assert sstv.MODES["Martin M1"].seconds == pytest.approx(115.2, abs=0.1)


def test_encoder_output_and_validation():
    m = sstv.MODES["Robot 36"]
    a = audio_for("Robot 36")
    assert a.dtype == np.float32 and len(a) == pytest.approx(m.seconds * 12000, abs=2)
    assert np.abs(a).max() <= 0.5 + 1e-6 and abs(a[0]) < 1e-3 and abs(a[-1]) < 0.02
    spec = np.abs(np.fft.rfft(a[: 12000 // 4]))                 # the leader is a 1900 Hz tone
    assert abs(np.argmax(spec) * 4 - 1900) <= 4
    with pytest.raises(ValueError):
        sstv.encode(np.zeros((240, 300, 3), np.uint8), m)
    with pytest.raises(ValueError):
        sstv.encode(np.zeros((240, 320, 3), np.float32), m)


# ---- round trip ----------------------------------------------------------------------
@pytest.mark.parametrize("name,floor", [("Robot 36", 19.0), ("Martin M2", 21.0), ("Scottie S2", 21.5),
                                        ("Scottie S1", 25.0), ("Martin M1", 26.5)])
def test_round_trip(name, floor):
    m = sstv.MODES[name]
    d, ev = decode(padded(audio_for(name), sigma=0.002))
    kinds = [e[0] for e in ev]
    assert ev[0] == ("start", name) and ev[-1] == ("done", name) and kinds.count("line") == m.height
    assert [e[1] for e in ev if e[0] == "line"] == list(range(m.height))
    assert not d.active and d.image.shape == (m.height, m.width, 3)
    assert psnr(d.image, make_card(m.width, m.height)) >= floor
    # the eight colour bars come out as the right colours (colour order and channel timing)
    row = d.image[m.height // 4].reshape(8, m.width // 8, 3)[:, 12:-12].mean(axis=1)
    want = np.array([(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255),
                     (255, 0, 0), (0, 0, 255), (0, 0, 0)])
    assert np.abs(row - want).max() < 28


def test_decodes_independent_encoder():
    """tests/data/sstv/Martin_M2.wav was produced by PySSTV, an unrelated encoder."""
    w = wave.open(str(DATA / "Martin_M2.wav"))
    audio = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    d, ev = decode(padded(audio))
    assert ev[0] == ("start", "Martin M2") and ev[-1][0] == "done"
    card = np.repeat(make_card(160, 256), 2, axis=1)            # PySSTV's M2 is 160 pixels wide
    assert psnr(d.image, card) >= 23.0


def test_result_does_not_depend_on_block_size():
    x = padded(audio_for("Robot 36"))
    a, _ = decode(x, block=1024)
    b, _ = decode(x, block=701)
    assert np.abs(a.image.astype(int) - b.image.astype(int)).max() <= 2


# ---- real-world imperfections -------------------------------------------------------------
@pytest.mark.parametrize("error", [0.001, -0.001])
def test_sound_card_rate_error_does_not_slant_the_picture(error):
    a = audio_for("Martin M1")
    t = np.arange(int(len(a) / (1 + error))) * (1 + error)
    skewed = np.interp(t, np.arange(len(a)), a).astype(np.float32)
    d, ev = decode(padded(skewed))
    assert ev[-1][0] == "done"
    card = make_card(320, 256)
    # 0.1 % is ten times worse than a typical sound card. Once the drift has been learned
    # (the first few dozen lines) the picture is as good as with a perfect clock: no slant.
    assert psnr(d.image[60:250], card[60:250]) >= 24.0
    assert psnr(d.image, card) >= 20.0


def test_noise():
    d, ev = decode(padded(audio_for("Martin M1"), sigma=0.08))          # about 13 dB SNR
    assert ev[0] == ("start", "Martin M1") and ev[-1][0] == "done"
    assert psnr(d.image, make_card(320, 256)) >= 17.0


@pytest.mark.parametrize("shift", [40.0, -40.0])
def test_mistuned_signal(shift):
    a = audio_for("Scottie S2").astype(np.float64)
    spec = np.fft.fft(a)
    spec[len(a) // 2:] = 0                                              # analytic signal
    moved = np.real(2 * np.fft.ifft(spec) * np.exp(2j * np.pi * shift * np.arange(len(a)) / 12000))
    d, ev = decode(padded(moved.astype(np.float32)))
    assert ev[0] == ("start", "Scottie S2") and ev[-1][0] == "done"
    assert psnr(d.image, make_card(320, 256)) >= 19.5


def test_start_without_header():
    m = sstv.MODES["Martin M1"]
    a = audio_for("Martin M1")
    cut = int((0.91 + 30.3 * m.line_ms / 1000) * 12000)                 # join part-way through line 30
    d, ev = decode(padded(a[cut:], lead=0), start="Martin M1")
    lines = [e for e in ev if e[0] == "line"]
    assert len(lines) >= 200 and not any(e[0] == "start" for e in ev)
    card = make_card(320, 256)
    # the picture is right, just displaced vertically by the lines that were missed
    best = max(psnr(d.image[40:100], card[40 + off:100 + off]) for off in range(25, 36))
    assert best >= 24.0


@pytest.mark.parametrize("kind", ["noise", "psk31", "rtty", "tone"])
def test_no_false_start(kind):
    n = 12000 * 30
    rng = np.random.default_rng(3)
    if kind == "noise":
        x = 0.2 * rng.standard_normal(n).astype(np.float32)
    elif kind == "psk31":
        x = psk31.modulate("CQ CQ de N0ABC " * 12, 1900, 0.3)[:n]
    elif kind == "rtty":
        x = rtty.modulate("RYRYRY CQ CQ DE N0ABC " * 8, 1200, 0.3)[:n]
    else:
        x = (0.3 * np.sin(2 * np.pi * 1900 * np.arange(n) / 12000)).astype(np.float32)
    d, ev = decode(x + 0.01 * rng.standard_normal(len(x)).astype(np.float32))
    assert ev == [] and not d.active


# ---- simulated station ------------------------------------------------------------------------
def test_simulated_station_sends_pictures_that_decode():
    from hertzmes import simband

    scene = simband.scene_for("SSTV")
    d = sstv.Decoder()
    events, first = [], None
    for _ in range(int(48 * 12000 / 512)):                              # 48 s of band
        new = d.feed(scene.render(512))
        if ("done", "Robot 36") in new:
            first = d.image.copy()
        events += new
    assert events[0] == ("start", "Robot 36") and first is not None
    assert psnr(first, simband.sstv_picture(320, 240)) >= 22.0
    assert events[-1][0] == "line" and d.mode.name == "Martin M2"       # the next one is under way
    scene.quiet(5)                                                      # the operator transmits
    assert not scene.render(512).any() and not scene.render(4 * 12000).any()


def test_picture_edges_are_clean():
    """The sync and porch tones must not leave a coloured stripe down either side."""
    for name, m in sstv.MODES.items():
        grey = np.full((m.height, m.width, 3), 128, np.uint8)
        d, _ = decode(padded(sstv.encode(grey, m)))
        assert np.abs(d.image[8:-8].astype(int) - 128).max() <= 16, name     # was over 100 at the edge
