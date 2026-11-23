import time

import numpy as np
import pytest

from hertzmes import cw

TEXT = "CQ CQ DE N0ABC N0ABC K"
LONG = "THE QUICK BROWN FOX JUMPS OVER THE LAZY DOG 0123456789 <AR> UR RST 599 5NN, QTH PARIS? TU 73 <SK>"


def padded(audio, lead=0.5, tail=1.5):
    """A stretch of silence either side, as the band has between transmissions."""
    return np.concatenate([np.zeros(int(lead * 12000), np.float32), audio,
                           np.zeros(int(tail * 12000), np.float32)])


def in_noise(audio, snr_db, amplitude=0.5, seed=1, lead=1.0, tail=2.0):
    """White noise under the signal: a tone of this amplitude is snr_db stronger than the
    noise that falls within 100 Hz."""
    sigma = np.sqrt(amplitude ** 2 / 2 / 10 ** (snr_db / 10) * 6000 / 100)
    x = padded(audio, lead, tail)
    return (x + sigma * np.random.default_rng(seed).standard_normal(len(x))).astype(np.float32)


def decode(x, block=1024, tone_hz=None):
    d = cw.Decoder(tone_hz)
    text = "".join(d.feed(x[i:i + block]) for i in range(0, len(x), block))
    return text, d


def errors(got, sent):
    """Characters to change, add or take away to turn one text into the other."""
    row = list(range(len(sent) + 1))
    for i, a in enumerate(got, 1):
        new = [i]
        for j, b in enumerate(sent, 1):
            new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (a != b)))
        row = new
    return row[-1]


# ---- encoder ------------------------------------------------------------------------
def units(text, wpm=20):
    """The keying in units, marks positive and gaps negative."""
    return [round(s / (1.2 / wpm), 6) * (1 if down else -1) for down, s in cw.timing(text, wpm)]


def test_timing_follows_the_standard():
    unit = 1.2 / 20
    assert units("E T") == [1, -7, 3] and units("AN") == [1, -1, 3, -3, 3, -1, 1]
    assert units("AN", 13) == units("AN") and cw.timing("E", 20) == [(True, pytest.approx(0.06))]
    # PARIS is the standard word: 50 units with the gap that follows it, so 20 of them a minute
    assert sum(s for _, s in cw.timing("PARIS PARIS", 20)) == pytest.approx((100 - 7) * unit)
    assert sum(s for _, s in cw.timing("PARIS", 10)) == pytest.approx(43 * 1.2 / 10)
    assert cw.timing("paris", 20) == cw.timing("PARIS", 20)
    assert cw.timing("A#B  C", 20) == cw.timing("AB C", 20)             # no pattern: left out
    assert cw.timing("", 20) == [] and cw.timing("# ~", 20) == []


def test_prosigns_are_sent_as_one_character():
    assert cw.timing("<AR>", 20) == cw.timing("+", 20)                  # .-.-. either way
    assert cw.timing("<BT>", 20) == cw.timing("=", 20)
    assert units("<SK>") == [1, -1, 1, -1, 1, -1, 3, -1, 1, -1, 3]      # ...-.- with no gap inside
    assert units("SK") == [1, -1, 1, -1, 1, -3, 3, -1, 1, -1, 3]
    assert units("<VE>") == units("<SN>")                               # any letters can be run together
    assert units("TU <SK>")[:9] == [3, -3, 1, -1, 1, -1, 3, -7, 1]
    codes = list(cw.MORSE.values())
    assert len(set(codes)) == len(codes) and all(set(c) <= set(".-") for c in codes)


def test_encoder_output():
    a = cw.encode(TEXT, 20, 700, 0.5)
    seconds = sum(s for _, s in cw.timing(TEXT, 20))
    assert a.dtype == np.float32 and len(a) == pytest.approx(seconds * 12000 + 120, abs=2)
    assert 0.49 < np.abs(a).max() <= 0.5 + 1e-6 and abs(a[0]) < 1e-3 and abs(a[-1]) < 1e-3
    spec = np.abs(np.fft.rfft(a)) ** 2
    hz = np.fft.rfftfreq(len(a), 1 / 12000)
    assert abs(hz[np.argmax(spec)] - 700) < 2
    # shaped edges: no key clicks. A hard-keyed tone has about a hundred times more out there.
    assert spec[np.abs(hz - 700) > 300].sum() < 2e-4 * spec.sum()
    b = cw.encode(TEXT, 20, 450, 0.1)
    assert np.abs(b).max() == pytest.approx(0.1, abs=0.003) and len(b) == len(a)
    assert len(cw.encode("", 20)) == 0 and len(cw.encode(TEXT, 40)) < 0.51 * len(a)


# ---- round trips ------------------------------------------------------------------------
@pytest.mark.parametrize("wpm", [10, 18, 25, 35])
def test_round_trip(wpm):
    text, d = decode(padded(cw.encode(LONG, wpm)))
    assert text.strip() == LONG
    assert d.locked and d.wpm == pytest.approx(wpm, rel=0.04) and d.tone_hz == pytest.approx(700, abs=3)


@pytest.mark.parametrize("wpm", [8, 40])
def test_the_ends_of_the_speed_range(wpm):
    text, d = decode(padded(cw.encode(TEXT, wpm)))
    assert text.strip() == TEXT and d.wpm == pytest.approx(wpm, rel=0.04)


@pytest.mark.parametrize("tone", [320, 505, 840, 1180])
def test_finds_the_tone(tone):
    text, d = decode(padded(cw.encode(TEXT, 22, tone, 0.2)))
    assert text.strip() == TEXT and d.tone_hz == pytest.approx(tone, abs=3)


def test_every_character_and_prosign():
    sent = ("ABCDEFGHIJKLM NOPQRSTUVWXYZ 0123456789 .,?'!/)-_\"$@:; "
            "<AR> <AS> <BT> <KA> <KN> <SK> <SN> <HH> <SOS>")
    text, _ = decode(padded(cw.encode(sent, 24)))
    assert text.strip() == sent
    # four punctuation marks sound exactly like prosigns, and are printed as those
    text, _ = decode(padded(cw.encode("A + B = C ( D & E", 24)))
    assert text.strip() == "A <AR> B <BT> C <KN> D <AS> E"
    # a pattern that is no character is shown as such, not guessed at
    odd = cw.timing("K", 24) + [(False, 0.15)] + cw.timing("5", 24) + [(False, 0.05)] + cw.timing("5 K", 24)
    text, _ = decode(padded(cw.render(odd)))
    assert text.strip() == "K" + cw.UNKNOWN + " K"


def test_strongest_tone_is_taken_and_a_pinned_one_kept():
    weak, strong = cw.encode("WEAK ONE HERE TEST", 20, 606, 0.1), cw.encode("STRONG SIGNAL", 20, 900, 0.4)
    both = np.zeros(max(len(weak), len(strong)), np.float32)
    both[:len(weak)] += weak
    both[:len(strong)] += strong
    text, d = decode(padded(both))
    assert text.strip() == "STRONG SIGNAL" and d.tone_hz == pytest.approx(900, abs=3)
    text, d = decode(padded(both), tone_hz=600)                         # pinned: follows within 25 Hz
    assert text.strip() == "WEAK ONE HERE TEST" and d.tone_hz == pytest.approx(606, abs=3)
    waiting = cw.Decoder(tone_hz=600)
    assert waiting.tone_hz == 600 and not waiting.locked and waiting.wpm == 0
    text, d = decode(padded(strong), tone_hz=600)                       # nothing on the pinned tone
    assert text == "" and not d.locked


def test_one_tone_after_another():
    x = np.concatenate([padded(cw.encode("FIRST ONE", 16, 500)), np.zeros(5 * 12000, np.float32),
                        padded(cw.encode("THEN ANOTHER", 28, 950))])
    d = cw.Decoder()
    text, seen = "", []
    for i in range(0, len(x), 1024):
        text += d.feed(x[i:i + 1024])
        if d.locked and d.wpm:
            seen.append((round(d.tone_hz, -1), round(d.wpm)))
    assert text.strip() == "FIRST ONE THEN ANOTHER"
    assert (500, 16) in seen and seen[-1] == (950, 28)


# ---- the real world ------------------------------------------------------------------------
@pytest.mark.parametrize("wpm,seed", [(12, 1), (18, 2), (20, 3), (25, 4)])
def test_noise(wpm, seed):
    """10 dB above the noise in 100 Hz: by ear a clear signal with a loud hiss behind it. In
    the 2.4 kHz of a sideband receiver that is 4 dB BELOW the noise."""
    text, d = decode(in_noise(cw.encode(LONG, wpm), 10, seed=seed))
    assert errors(text.strip(), LONG) <= 1
    assert d.wpm == pytest.approx(wpm, rel=0.08) and d.tone_hz == pytest.approx(700, abs=4)


def test_weaker_signal_still_mostly_read():
    text, _ = decode(in_noise(cw.encode(LONG, 16), 8, seed=5))
    assert errors(text.strip(), LONG) <= 5


@pytest.mark.parametrize("first,second", [(15, 25), (28, 14), (12, 30)])
def test_speed_change_in_the_middle_of_a_message(first, second):
    x = np.concatenate([cw.encode(TEXT, first), np.zeros(int(7 * 1.2 / first * 12000), np.float32),
                        cw.encode(LONG, second)])
    d = cw.Decoder()
    half = len(cw.encode(TEXT, first))
    text = d.feed(padded(x)[:half])
    assert d.wpm == pytest.approx(first, rel=0.04)
    text += "".join(d.feed(block) for block in np.array_split(padded(x)[half:], 200))
    assert text.strip() == TEXT + " " + LONG
    assert d.wpm == pytest.approx(second, rel=0.04)


def test_gradual_speed_change():
    keying = cw.timing(LONG + " " + LONG, 16)
    faster = np.linspace(1.0, 16 / 30, len(keying))                     # 16 wpm sliding up to 30
    text, d = decode(padded(cw.render([(down, s * f) for (down, s), f in zip(keying, faster)])))
    assert text.strip() == LONG + " " + LONG and d.wpm == pytest.approx(30, rel=0.08)


@pytest.mark.parametrize("wpm,floor,period", [(20, 0.2, 8.0), (13, 0.1, 10.0), (30, 0.1, 5.0)])
def test_fading(wpm, floor, period):
    a = cw.encode(LONG + " " + LONG, wpm)
    t = np.arange(len(a)) / 12000
    a = a * (floor + (1 - floor) * (0.5 + 0.5 * np.cos(2 * np.pi * t / period)))    # down to 14 or 20 dB
    text, _ = decode(in_noise(a.astype(np.float32), 40))
    assert text.strip() == LONG + " " + LONG


def test_fading_in_noise():
    a = cw.encode(LONG, 18)
    t = np.arange(len(a)) / 12000
    a = a * (0.625 + 0.375 * np.cos(2 * np.pi * t / 9.0))               # 12 dB of fading
    text, _ = decode(in_noise(a.astype(np.float32), 22, seed=6))        # 10 dB left in the troughs
    assert errors(text.strip(), LONG) <= 2


@pytest.mark.parametrize("wpm,seed", [(14, 1), (22, 2), (32, 3)])
def test_irregular_fist(wpm, seed):
    rng = np.random.default_rng(seed)
    keying = [(down, s * (1 + rng.uniform(-0.15, 0.15))) for down, s in cw.timing(LONG, wpm)]
    text, d = decode(padded(cw.render(keying)))                         # dots, dashes and gaps all vary
    assert text.strip() == LONG and d.wpm == pytest.approx(wpm, rel=0.08)


def test_irregular_fist_in_noise():
    rng = np.random.default_rng(7)
    keying = [(down, s * (1 + rng.uniform(-0.15, 0.15)) if down else s) for down, s in cw.timing(LONG, 20)]
    text, _ = decode(in_noise(cw.render(keying), 13, seed=7))
    assert errors(text.strip(), LONG) <= 1


# ---- streaming ------------------------------------------------------------------------------
def test_result_does_not_depend_on_block_size():
    x = in_noise(cw.encode(LONG, 28), 14)
    one, d = decode(x, block=len(x))
    assert errors(one.strip(), LONG) <= 1
    for block in (37, 511, 512, 513, 4096, 50021):
        text, other = decode(x, block=block)
        assert text == one and other.wpm == d.wpm and other.tone_hz == d.tone_hz, block
    short = x[:5 * 12000]
    assert decode(short, block=1)[0] == decode(short, block=len(short))[0] != ""
    d = cw.Decoder()                                                    # other kinds of input
    text = d.feed(list(short[:3000])) + d.feed(short[3000:].astype(np.float64)) + d.feed(np.zeros(0))
    assert text == decode(short)[0]


def test_text_arrives_as_it_is_sent():
    a = padded(cw.encode(LONG, 20))
    d = cw.Decoder()
    late = []
    for i in range(0, len(a), 600):
        text = d.feed(a[i:i + 600])
        if text.strip():
            sent_by_now = (i + 600) / 12000 - 0.5
            late.append(sent_by_now)
    # the text comes a character at a time while the message is sent, not all at its end
    assert len(late) >= 60 and late[0] < 4.0 and np.diff(late).max() < 2.5


def test_flush_gives_the_last_character_at_once():
    a = cw.encode(TEXT, 20)                                             # ends with the last mark
    d = cw.Decoder()
    text = d.feed(np.concatenate([np.zeros(3000, np.float32), a]))
    assert text.strip() == TEXT[:-2]                                    # K is not over yet for all it knows
    assert d.flush() == "K" and not d.locked and d.wpm == 0
    assert d.feed(np.zeros(12000, np.float32)) == "" and d.flush() == ""
    assert d.feed(padded(cw.encode("R R", 30))).strip() == "R R"        # and it is ready for the next


@pytest.mark.parametrize("level", [0.001, 0.2, 1.0])
def test_noise_alone_prints_nothing(level):
    x = (level * np.random.default_rng(4).standard_normal(60 * 12000)).astype(np.float32)
    for tone_hz in (None, 700):
        text, d = decode(x, tone_hz=tone_hz)
        assert text == "" and not d.locked and d.wpm == 0
        assert d.flush() == ""


def test_what_is_not_morse_prints_nothing():
    t = np.arange(20 * 12000) / 12000
    rng = np.random.default_rng(8)
    hiss = 0.02 * rng.standard_normal(len(t))
    for x in (np.zeros(len(t)), 0.3 * np.sin(2 * np.pi * 800 * t) + hiss,          # silence, a carrier,
              0.3 * np.sin(2 * np.pi * 100 * t) + hiss,                            # mains hum,
              hiss * (1 + 20 * (rng.random(len(t)) < 0.0005))):                    # clicks
        text, d = decode(x.astype(np.float32))
        assert text + d.flush() == ""


def test_noise_after_a_message_adds_nothing():
    text, d = decode(in_noise(cw.encode(TEXT, 20), 12, tail=45.0))
    assert text.strip() == TEXT and not d.locked


def test_fast_enough():
    x = in_noise(cw.encode((LONG + " ") * 3, 25)[:57 * 12000], 15, lead=1.0, tail=2.0)     # 60 s of audio
    start = time.perf_counter()
    text, _ = decode(x)
    took = time.perf_counter() - start
    assert errors(text[:len(LONG)], LONG) <= 1 and len(text) > 120
    assert took < 2.5                                                   # about 0.6 s on a laptop
