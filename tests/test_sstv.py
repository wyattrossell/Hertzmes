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
                    "Scottie S1": 428.22, "Martin M1": 446.446,
                    "PD90": 703.04, "PD120": 508.48, "PD180": 754.24}
    assert {n: m.vis for n, m in sstv.MODES.items()} == {
        "Robot 36": 8, "Martin M2": 40, "Scottie S2": 56, "Scottie S1": 60, "Martin M1": 44,
        "PD90": 99, "PD120": 95, "PD180": 96}
    assert [m.name for m in sstv.by_speed()] == ["Robot 36", "Martin M2", "Scottie S2", "PD90",
                                                 "Scottie S1", "Martin M1", "PD120", "PD180"]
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


# ---- PD modes: two picture lines in every transmitted line -----------------------------------
BARS = np.array([(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255),
                 (255, 0, 0), (0, 0, 255), (0, 0, 0)])


def bar_error(image):
    """Largest error in the middle of the eight colour bars of make_card()."""
    h, w, _ = image.shape
    return np.abs(image[h // 4].reshape(8, w // 8, 3)[:, 12:-12].mean(axis=1) - BARS).max()


def stripes(image):
    """Contrast of the card's fine vertical lines, measured where the card has them: about
    200 on the card itself, and next to nothing if the picture sits 4 pixels to one side."""
    h, w, _ = image.shape
    bright = (np.arange(w) // 8) % 2 == 0
    inner = (np.arange(w) >= 8) & (np.arange(w) < w - 8)
    grey = image[h * 3 // 4 + 4:-4].astype(float).mean(axis=2)
    return grey[:, bright & inner].mean() - grey[:, ~bright & inner].mean()


def mistuned(a, shift):
    size = 1 << (len(a) - 1).bit_length()                               # a quick length for the FFT
    spec = np.fft.fft(a.astype(np.float64), size)
    spec[size // 2:] = 0                                                # analytic signal
    moved = 2 * np.fft.ifft(spec)[:len(a)] * np.exp(2j * np.pi * shift * np.arange(len(a)) / 12000)
    return np.real(moved).astype(np.float32)


def off_rate(a, error):
    t = np.arange(int(len(a) / (1 + error))) * (1 + error)
    return np.interp(t, np.arange(len(a)), a).astype(np.float32)


def test_pd_modes_match_published_timings():
    pd = {n: m for n, m in sstv.MODES.items() if m.kind == "pd"}
    assert {n: (m.width, m.height, m.rows) for n, m in pd.items()} == {
        "PD90": (320, 256, 2), "PD120": (640, 496, 2), "PD180": (640, 496, 2)}
    # pixel times of 532, 190 and 286 microseconds
    assert {n: round(m.scan_ms / m.width * 1000) for n, m in pd.items()} == {
        "PD90": 532, "PD120": 190, "PD180": 286}
    for m in pd.values():
        assert [(k, ms) for k, ms, _ in m.segments(0)[:2]] == [("tone", 20.0), ("tone", 2.08)]
        assert [what for k, _, what in m.segments(0) if k == "scan"] == ["Y", "RY", "BY", "Y2"]
        assert m.sync_ms == 20.0 and m.sync_at_ms == 0.0 and m.prefix_ms == 0.0
    # the picture alone takes 89.989, 126.103 and 187.052 s; the header adds 0.91 s
    assert sstv.MODES["PD90"].seconds == pytest.approx(89.989 + 0.91, abs=0.001)
    assert sstv.MODES["PD120"].seconds == pytest.approx(126.103 + 0.91, abs=0.001)
    assert sstv.MODES["PD180"].seconds == pytest.approx(187.052 + 0.91, abs=0.001)
    assert all(m.rows == 1 for m in sstv.MODES.values() if m.kind != "pd")
    a = audio_for("PD120")
    assert a.dtype == np.float32 and len(a) == pytest.approx(sstv.MODES["PD120"].seconds * 12000, abs=2)


@pytest.mark.parametrize("name,floor", [("PD90", 26.5), ("PD120", 20.5), ("PD180", 22.5)])
def test_pd_round_trip(name, floor):
    m = sstv.MODES[name]
    d, ev = decode(padded(audio_for(name), sigma=0.002))
    kinds = [e[0] for e in ev]
    assert ev[0] == ("start", name) and ev[-1] == ("done", name) and kinds.count("line") == m.height
    # "line" events count picture lines, top to bottom, although they arrive two at a time
    assert [e[1] for e in ev if e[0] == "line"] == list(range(m.height))
    assert not d.active and d.line == m.height and d.image.shape == (m.height, m.width, 3)
    card = make_card(m.width, m.height)
    assert psnr(d.image, card) >= floor
    assert bar_error(d.image) < 12                      # colour order, and the shared colour scans
    assert stripes(d.image) >= 0.7 * stripes(card)      # nothing is displaced sideways


def test_pd_picture_fills_from_the_top_two_lines_at_a_time():
    m = sstv.MODES["PD120"]
    x = padded(audio_for("PD120"))
    d = sstv.Decoder()
    seen = []
    for i in range(0, len(x) // 3, 2048):
        new = [e[1] for e in d.feed(x[i:i + 2048]) if e[0] == "line"]
        assert len(new) % 2 == 0 and d.line % 2 == 0
        seen += new
    assert d.active and d.mode is m and 100 < d.line < m.height and seen == list(range(d.line))
    assert d.image[:d.line].any(axis=(1, 2)).all() and not d.image[d.line:].any()


def test_pd120_built_from_the_published_description():
    """The signal is put together here from the description of the mode alone (the header,
    then 248 lines of sync, porch, Y of the upper line, R-Y, B-Y, Y of the lower line),
    sharing nothing with sstv.encode: the order of the scans is what this is about."""
    def yuv(r, g, b):
        return (16 + (65.738 * r + 129.057 * g + 25.064 * b) / 256,
                128 + (112.439 * r - 94.154 * g - 18.285 * b) / 256,
                128 + (-37.945 * r - 74.494 * g + 112.439 * b) / 256)

    def hz(value):
        return 1500 + value * 800 / 255

    red, blue, green, yellow = (255, 0, 0), (0, 0, 255), (0, 255, 0), (255, 255, 0)
    tones = [(0.3, 1900), (0.01, 1200), (0.3, 1900), (0.03, 1200)]
    bits = [1, 1, 1, 1, 1, 0, 1]                                        # 95, low bit first
    tones += [(0.03, 1100 if b else 1300) for b in bits + [sum(bits) % 2]] + [(0.03, 1200)]
    for line in range(248):
        left, right = (yuv(*red), yuv(*blue)) if line < 124 else (yuv(*green), yuv(*yellow))
        tones += [(0.020, 1200), (0.00208, 1500)]
        for part in (0, 1, 2, 0):                                       # Y, R-Y, B-Y, Y
            tones += [(0.0608, hz(left[part])), (0.0608, hz(right[part]))]
    ends = np.cumsum([s for s, _ in tones])
    which = np.searchsorted(ends, (np.arange(int(ends[-1] * 12000)) + 0.5) / 12000)
    freq = np.array([f for _, f in tones])[np.minimum(which, len(tones) - 1)]
    audio = (0.5 * np.sin(2 * np.pi * np.cumsum(freq) / 12000)).astype(np.float32)
    d, ev = decode(padded(audio))
    assert ev[0] == ("start", "PD120") and ev[-1] == ("done", "PD120")
    for rows, cols, colour in [(slice(8, 240), slice(16, 304), red), (slice(8, 240), slice(336, 624), blue),
                               (slice(256, 488), slice(16, 304), green),
                               (slice(256, 488), slice(336, 624), yellow)]:
        block = d.image[rows, cols].reshape(-1, 3).astype(int)
        assert np.abs(block.mean(axis=0) - colour).max() < 6 and np.abs(block - colour).max() < 30


@pytest.mark.parametrize("name,floor", [("PD120", 18.5), ("PD90", 22.5)])
def test_pd_mistuned_and_noisy(name, floor):
    m = sstv.MODES[name]
    d, ev = decode(padded(mistuned(audio_for(name), 50.0), sigma=0.05))     # about 17 dB SNR
    assert ev[0] == ("start", name) and ev[-1] == ("done", name)
    card = make_card(m.width, m.height)
    assert psnr(d.image, card) >= floor
    assert bar_error(d.image) < 28 and stripes(d.image) >= 0.7 * stripes(card)


@pytest.mark.parametrize("name,error,floor", [("PD120", 0.0005, 20.5), ("PD120", -0.0003, 20.5),
                                              ("PD90", -0.0005, 26.0)])
def test_pd_sound_card_rate_error(name, error, floor):
    m = sstv.MODES[name]
    d, ev = decode(padded(off_rate(audio_for(name), error)))
    assert ev[0] == ("start", name) and ev[-1] == ("done", name)
    card = make_card(m.width, m.height)
    # 500 ppm unfollowed would move the last line of a PD120 picture 330 pixels sideways
    assert psnr(d.image, card) >= floor and bar_error(d.image) < 12
    assert stripes(d.image) >= 0.7 * stripes(card)      # the stripes are in the last lines sent


@pytest.mark.parametrize("name", ["PD120", "PD90"])
def test_pd_start_without_header(name):
    m = sstv.MODES[name]
    a = audio_for(name)
    cut = int((0.91 + 30.3 * m.line_ms / 1000) * 12000)                 # part-way through line pair 30
    d, ev = decode(padded(a[cut:], lead=0), start=name)
    lines = [e[1] for e in ev if e[0] == "line"]
    assert len(lines) >= m.height - 70 and lines == list(range(len(lines)))
    assert not any(e[0] == "start" for e in ev)
    card = make_card(m.width, m.height)
    # the picture is right, displaced by the pairs that were missed: always a whole pair, so
    # every line keeps its own colour
    scores = {off: psnr(d.image[40:m.height // 2 - 70], card[40 + off:m.height // 2 - 70 + off])
              for off in range(56, 70)}
    best = max(scores, key=scores.get)
    assert best in (62, 64) and scores[best] >= 24.0


# ---- where SSTV is found ---------------------------------------------------------------------
def test_standard_frequencies_are_the_band_plans():
    table = {name: (hz, mode) for name, hz, mode in sstv.STANDARD}
    assert table == {"80 m": (3_845_000, "LSB"), "40 m": (7_171_000, "LSB"), "20 m": (14_230_000, "USB"),
                     "15 m": (21_340_000, "USB"), "10 m": (28_680_000, "USB"), "6 m": (50_680_000, "USB"),
                     "2 m": (145_500_000, "FM"), "ISS": (145_800_000, "FM")}


def test_auto_tune_goes_to_the_band_the_radio_is_on_or_the_nearest_that_has_one():
    auto = sstv.auto_frequency
    assert auto(14_074_000, "HF")[:2] == ("20 m", 14_230_000)
    assert auto(7_074_000, "HF/6m") == ("40 m", 7_171_000, "LSB")
    assert auto(3_573_000, "HF")[0] == "80 m" and auto(21_074_000, "HF")[0] == "15 m"
    assert auto(28_074_000, "HF")[0] == "10 m" and auto(50_313_000, "HF/6m")[0] == "6 m"
    assert auto(10_136_000, "HF")[0] == "20 m"            # 30 m has none: the nearest band that has
    assert auto(18_100_000, "HF")[0] == "15 m" and auto(1_840_000, "HF")[0] == "80 m"
    assert auto(50_313_000, "HF")[0] == "10 m"            # a radio with no 6 m is not sent there
    assert auto(146_520_000, "HF/VHF/UHF")[0] == "2 m"
    assert auto(0, "any")[0] == "20 m"                    # nothing known about the radio yet
    # an FM radio is only ever sent to an FM frequency, and never to the space station's by itself
    assert auto(146_520_000, "2m/70cm", fm_only=True) == ("2 m", 145_500_000, "FM")
    assert auto(446_000_000, "10m/6m/2m/70cm", fm_only=True)[0] == "2 m"
    assert auto(145_800_000, "any")[0] == "2 m"
    assert sstv.covered("1 MHz - 6 GHz", "20 m", "USB") and not sstv.covered("2m/70cm", "20 m", "USB")


# ---- the mode named from the line timing, when the header was missed ----------------------------
@pytest.mark.parametrize("name", list(sstv.MODES))
def test_a_picture_joined_part_way_is_recognised_by_its_line_timing(name):
    m = sstv.MODES[name]
    a = audio_for(name)
    cut = int((0.91 + 20.4 * m.line_ms / 1000) * 12000)                 # well past the header, mid line
    d, ev = decode(padded(a[cut:], lead=3000, sigma=0.01))
    assert ("start", name) in ev and ("joined", name) in ev, [e for e in ev if e[0] != "line"][:4]
    assert d.mode is m
    lines = [e for e in ev if e[0] == "line"]
    lost = m.height - len(lines) - 20 * m.rows                           # lines gone by before it was sure
    assert lost <= (LOST := 9 * m.rows), (len(lines), lost)


def test_a_mistuned_picture_joined_part_way_is_still_recognised():
    a = audio_for("Scottie S2")
    spec = np.fft.fft(a)
    spec[len(spec) // 2:] = 0
    moved = np.real(2 * np.fft.ifft(spec) * np.exp(2j * np.pi * 45 * np.arange(len(a)) / 12000))
    cut = int(8.3 * 12000)
    d, ev = decode(padded(moved[cut:].astype(np.float32), lead=0, sigma=0.01))
    assert ("joined", "Scottie S2") in ev and abs(d._tune - 45) < 25


def test_the_header_is_still_what_names_a_picture_heard_from_the_start():
    d, ev = decode(padded(audio_for("Martin M2")))
    assert ev[0] == ("start", "Martin M2") and not any(e[0] == "joined" for e in ev)


def test_line_timing_can_be_switched_off():
    a = audio_for("Robot 36")
    d = sstv.Decoder()
    d.auto = False
    ev = []
    for i in range(int(6 * 12000), len(a), 1024):
        ev += d.feed(a[i:i + 1024])
    assert ev == []


def test_signals_near_the_sync_pitch_are_not_taken_for_a_picture():
    """FT8 a few stations deep round 1200 Hz, and noise through a narrow filter there, gave a false
    start every two seconds before the space between the pulses was looked at."""
    rng = np.random.default_rng(1)
    n = 12000 * 120
    w = rng.normal(0, 0.2, n)
    x = np.zeros(n)
    for base in (1100, 1180, 1230, 1300, 1900):
        fr = np.repeat(base + 6.25 * rng.integers(0, 8, n // 1920 + 1), 1920)[:n]
        x += np.sin(2 * np.pi * np.cumsum(fr) / 12000)
    spec = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1 / 12000)
    spec[(f < 900) | (f > 1500)] = 0
    for sound in ((0.1 * x + 0.3 * w), np.fft.irfft(spec, n)):
        d, ev = decode(sound.astype(np.float32))
        assert ev == []
