"""NAVTEX: SITOR-B round trips through made-up receiver audio."""

from __future__ import annotations

import time

import numpy as np
import pytest

from hertzmes import navtex
from hertzmes.dsp import FS

FORECAST = ("BOSTON MARINE FORECAST\n"
            "GULF OF MAINE: SW WINDS 15 TO 20 KT. SEAS 4 TO 6 FT.\n"
            "TONIGHT (SUNDAY) VSBY 1/2 NM OR LESS IN FOG, 22-NOV-2026.")


def decode(audio: np.ndarray) -> tuple[navtex.Decoder, list[navtex.Message]]:
    dec = navtex.Decoder()
    msgs = dec.feed(audio) + dec.flush()
    return dec, msgs


def noisy(audio: np.ndarray, sigma: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (audio + rng.normal(0, sigma, len(audio))).astype(np.float32)


def test_clean_round_trip():
    audio = navtex.encode(FORECAST, "F", "E", 1, phasing_s=4.0)
    dec, msgs = decode(audio)
    assert len(msgs) == 1
    m = msgs[0]
    assert (m.station, m.subject, m.serial) == ("F", "E", 1)
    assert m.subject_name == "Meteorological forecast"
    assert m.text == FORECAST
    assert m.errors == 0 and m.complete
    assert m.ident == "FE01"
    assert m.summary() == "NAVTEX FE01 station F: Meteorological forecast. BOSTON MARINE FORECAST"
    assert FORECAST in dec.text.replace("\r", "")
    assert dec.partial() == ""


@pytest.mark.parametrize("center,reverse", [(1000.0, False), (1030.0, False), (970.0, True),
                                            (1900.0, False), (650.0, True)])
def test_tone_position_and_shift_direction(center, reverse):
    audio = navtex.encode(FORECAST, "A", "B", 12, phasing_s=4.0, center=center, reverse=reverse)
    _, msgs = decode(audio)
    assert [(m.ident, m.text) for m in msgs] == [("AB12", FORECAST)]


def test_noisy():
    # Noise of 0.35 rms over the whole 6 kHz against a 0.5 tone: about 13 dB in 300 Hz.
    audio = noisy(navtex.encode(FORECAST, "K", "A", 37, phasing_s=6.0, center=1010.0,
                                ppm=80.0), 0.35, seed=1)
    _, msgs = decode(audio)
    assert len(msgs) == 1
    m = msgs[0]
    assert m.ident == "KA37"
    assert m.subject_name == "Navigational warning"
    wrong = sum(a != b for a, b in zip(m.text, FORECAST)) + abs(len(m.text) - len(FORECAST))
    assert wrong <= 3


def test_one_copy_of_every_character_destroyed():
    codes = navtex.characters(navtex.frame(FORECAST, "D", "D", 5))
    seq = navtex.slots(codes, phasing=30)
    first = 2 * 30                          # the first message character's DX place
    for j in range(len(codes)):
        dx = first + 2 * j
        rx = dx + 5
        seq[dx if j % 2 else rx] = 0x00     # alternately the DX and the RX copy
    _, msgs = decode(navtex.modulate(seq))
    assert len(msgs) == 1
    assert msgs[0].text == FORECAST and msgs[0].errors == 0
    assert msgs[0].subject_name == "Search and rescue information"


def test_phasing_signals_the_other_way_round():
    codes = navtex.characters(navtex.frame(FORECAST, "F", "E", 1))
    dx = [navtex.RQ] * 60 + codes + [navtex.ALPHA] * 20
    rx = [navtex.ALPHA] * 60 + codes + [navtex.ALPHA] * 20
    seq = []
    for j, ch in enumerate(dx):
        seq += [ch, rx[j - 2] if j >= 2 else navtex.ALPHA]
    _, msgs = decode(navtex.modulate(seq))
    assert [(m.ident, m.text) for m in msgs] == [("FE01", FORECAST)]


def test_both_copies_destroyed_is_counted():
    codes = navtex.characters(navtex.frame("ABCDEFGH IJKL", "D", "A", 1))
    seq = navtex.slots(codes, phasing=30)
    j = codes.index(navtex._ENCODE_LTRS["C"], 10)
    dx = 2 * 30 + 2 * j
    seq[dx] = seq[dx + 5] = 0x7F
    _, msgs = decode(navtex.modulate(seq))
    assert msgs[0].text == "AB*DEFGH IJKL"
    assert msgs[0].errors == 1


def test_letters_and_figures():
    text = "POSITION 42-21.5N 070-58.3W (APPROX). WIND 270/25, SEAS 2M? YES = OK +1"
    codes = navtex.characters(text)
    assert codes.count(navtex.FIGS) >= 5 and codes.count(navtex.LTRS) >= 5
    _, msgs = decode(navtex.encode(text, "N", "A", 0, phasing_s=3.0))
    assert msgs[0].text == text
    assert msgs[0].serial == 0


def test_two_messages_back_to_back_and_partial():
    first = navtex.characters(navtex.frame("FIRST ONE", "S", "E", 10))
    second = navtex.characters(navtex.frame("SECOND ONE", "S", "B", 11))
    phasing = [navtex.ALPHA] * 36           # five seconds between them
    seq = navtex.slots(first + phasing + second, phasing=40)
    audio = navtex.modulate(seq)
    dec = navtex.Decoder()
    msgs, seen = [], []
    for i in range(0, len(audio), FS // 2):
        msgs += dec.feed(audio[i:i + FS // 2])
        seen.append((len(msgs), dec.partial()))
    msgs += dec.flush()
    assert (1, "SECOND") in [(n, p[:6]) for n, p in seen]      # under way, after the first
    assert [(m.ident, m.text, m.subject_name) for m in msgs] == [
        ("SE10", "FIRST ONE", "Meteorological forecast"),
        ("SB11", "SECOND ONE", "Meteorological warning")]


def test_cut_off_message_is_reported_incomplete():
    audio = navtex.encode("THIS MESSAGE IS CUT OFF IN THE MIDDLE OF IT", "T", "T", 3,
                          phasing_s=3.0)
    audio = audio[: int(len(audio) * 0.75)]
    rng = np.random.default_rng(2)
    audio = np.concatenate((audio, rng.normal(0, 0.3, 5 * FS).astype(np.float32)))
    _, msgs = decode(audio)
    assert len(msgs) == 1
    m = msgs[0]
    assert not m.complete and m.ident == "TT03"
    assert m.text.startswith("THIS MESSAGE IS")
    assert "incomplete" in m.summary()


def test_subject_names():
    assert navtex.subject_name("A") == "Navigational warning"
    assert navtex.subject_name("B") == "Meteorological warning"
    assert navtex.subject_name("D") == "Search and rescue information"
    assert navtex.subject_name("E") == "Meteorological forecast"
    assert navtex.subject_name("Z") == "No message on hand"
    assert navtex.subject_name("Q") == "Reserved subject"
    assert navtex.MUST_PRINT == {"A", "B", "D", "L"}


def test_code_table():
    assert len(navtex.VALID) == 35
    assert all(bin(c).count("1") == 4 for c in navtex.VALID)
    assert len({*navtex.LETTERS.values()}) == 26


def test_noise_alone_gives_nothing():
    rng = np.random.default_rng(9)
    dec, msgs = decode(rng.normal(0, 0.3, 30 * FS).astype(np.float32))
    assert msgs == [] and dec.text == "" and dec.partial() == ""


def test_awkward_block_sizes_give_the_same_result():
    audio = noisy(navtex.encode(FORECAST, "F", "E", 2, phasing_s=4.0, center=1234.0), 0.2, 4)
    whole_dec, whole = decode(audio)
    dec = navtex.Decoder()
    rng = np.random.default_rng(3)
    msgs = []
    i = 0
    while i < len(audio):
        n = int(rng.choice([1, 7, 119, 120, 121, 5999, 6001, 20_000]))
        msgs += dec.feed(audio[i:i + n])
        i += n
    msgs += dec.flush()
    assert [(m.ident, m.text, m.errors) for m in msgs] == [(m.ident, m.text, m.errors) for m in whole]
    assert dec.text == whole_dec.text


def test_speed():
    text = "\n".join([FORECAST] * 14)       # about two minutes on the air
    audio = navtex.encode(text, "F", "E", 3)
    seconds = len(audio) / FS
    assert seconds > 100
    dec = navtex.Decoder()
    start = time.perf_counter()
    msgs = []
    for i in range(0, len(audio), FS):
        msgs += dec.feed(audio[i:i + FS])
    took = time.perf_counter() - start
    assert msgs and msgs[0].text == text
    assert took < seconds / 20, took
