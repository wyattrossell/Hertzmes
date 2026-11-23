"""RDS / RBDS: round trips through a made-up FM multiplex, and the PI to call letters rules."""

from __future__ import annotations

import datetime as dt
import time

import numpy as np
import pytest

from hertzmes import rds

PI = rds.pi_for("WXYZ")


# ---- an encoder for the groups and a multiplex to carry them ----------------------------
def group_0a(pi: int, ps: str, seg: int, pty: int = 6, tp: int = 1, ta: int = 0,
             af: tuple[int, int] = (205, 205)) -> list[int]:
    ps = ps.ljust(8)[:8]
    b = (0 << 12) | (tp << 10) | (pty << 5) | (ta << 4) | (1 << 3) | seg
    c = af[0] << 8 | af[1]
    d = ord(ps[2 * seg]) << 8 | ord(ps[2 * seg + 1])
    return rds.encode_group(pi, b, c, d)


def rt_segments(text: str) -> int:
    return min(16, (len(text) + 1 + 3) // 4) if len(text) < 64 else 16


def group_2a(pi: int, text: str, seg: int, ab: int, pty: int = 6, tp: int = 1) -> list[int]:
    full = (text + "\r").ljust(64)[:64] if len(text) < 64 else text[:64]
    chars = [ord(ch) for ch in full[4 * seg:4 * seg + 4]]
    b = (2 << 12) | (tp << 10) | (pty << 5) | (ab << 4) | seg
    return rds.encode_group(pi, b, chars[0] << 8 | chars[1], chars[2] << 8 | chars[3])


def group_4a(pi: int, utc: dt.datetime, halves: int, pty: int = 6, tp: int = 1) -> list[int]:
    mjd = (utc.date() - dt.date(1858, 11, 17)).days
    b = (4 << 12) | (tp << 10) | (pty << 5) | (mjd >> 15)
    c = ((mjd & 0x7FFF) << 1) | (utc.hour >> 4)
    d = ((utc.hour & 15) << 12) | (utc.minute << 6) | ((1 if halves < 0 else 0) << 5) | abs(halves)
    return rds.encode_group(pi, b, c, d)


def program(pi: int, ps: str, text: str, ab: int = 0, rounds: int = 3,
            utc: dt.datetime | None = None, af: tuple[int, int] = (205, 205)) -> list[int]:
    """Groups the way a station sends them: PS and RT segments interleaved, a clock now and then."""
    bits: list[int] = []
    nrt = rt_segments(text)
    rt = 0
    for _ in range(rounds):
        for seg in range(4):
            bits += group_0a(pi, ps, seg, af=af)
            bits += group_2a(pi, text, rt % nrt, ab)
            rt += 1
        if utc is not None:
            bits += group_4a(pi, utc, -10)
    return bits


def modulate_mpx(bits: list[int], rate: int = rds.RATE, ppm: float = 0.0, phase: float = 0.0,
                 level: float = 0.06, noise: float = 0.0, audio: bool = True, seed: int = 0,
                 lead_s: float = 0.2) -> np.ndarray:
    """The discriminator output of an FM station: mono and stereo audio, pilot and RDS.

    `ppm` runs the whole transmitter clock (pilot, subcarrier and bit rate) that much fast,
    which is what a receiver whose sample clock is off sees. Deviation is in radians a
    sample: 75 kHz at 240 kS/s is about 1.96."""
    rng = np.random.default_rng(seed)
    scale = 1 + ppm * 1e-6
    br = rds.BITRATE * scale
    n = int((len(bits) / br + 2 * lead_s) * rate)
    t = np.arange(n) / rate
    e = np.bitwise_xor.accumulate(np.asarray(bits, dtype=np.int64))
    sym = np.r_[2.0 * e - 1, 0.0]
    pos = (t - lead_s) * br
    k = np.floor(pos).astype(np.int64)
    inside = (k >= 0) & (k < len(bits))
    half = np.where(pos - np.floor(pos) < 0.5, 1.0, -1.0)
    wave = np.where(inside, sym[np.clip(k, 0, len(bits))] * half, 0.0)
    spec = np.fft.rfft(wave)
    f = np.fft.rfftfreq(n, 1 / rate)
    spec *= np.where(f < 2 * br, np.cos(np.pi * f / (4 * br)), 0.0)
    wave = np.fft.irfft(spec, n)
    carrier = np.cos(2 * np.pi * rds.SUBCARRIER * scale * t + phase)
    out = level * wave / max(1e-9, np.abs(wave).max()) * carrier
    pilot = 2 * np.pi * 19_000 * scale * t + 0.7
    out += 0.17 * np.cos(pilot)
    if audio:
        mono = 0.5 * np.sin(2 * np.pi * 1000 * t) + 0.3 * np.sin(2 * np.pi * 437 * t)
        side = 0.3 * np.sin(2 * np.pi * 3100 * t) + 0.1 * np.sin(2 * np.pi * 14_000 * t)
        out += mono + side * np.cos(2 * pilot)
    if noise:
        out += rng.normal(0, noise, n)
    return out


# A group the decoder ignores (type 8A), sent first so it is in step before what matters.
FILLER = rds.encode_group(PI, (8 << 12) | (6 << 5), 0, 0)


def decode(disc: np.ndarray, **kw) -> tuple[rds.Decoder, list[rds.Event]]:
    dec = rds.Decoder(**kw)
    events = dec.feed(disc) + dec.flush()
    return dec, events


# ---- round trips ---------------------------------------------------------------------------
UTC = dt.datetime(2026, 11, 22, 14, 35, tzinfo=dt.timezone.utc)
TEXT = "Now playing: Boston - More Than a Feeling"


def test_clean_round_trip():
    bits = program(PI, "ROCK 98", TEXT, utc=UTC, af=(rds_af(98.1), rds_af(101.5)))
    dec, events = decode(modulate_mpx(bits), freq_mhz=98.1)
    kinds = {e.kind for e in events}
    assert {"sync", "pi", "pty", "ps", "radiotext", "clock", "af"} <= kinds
    assert dec.pi == PI and dec.callsign == "WXYZ"
    assert dec.ps == "ROCK 98 "
    assert dec.radiotext == TEXT
    assert dec.pty_name == "Classic Rock"
    assert dec.tp and not dec.ta
    assert dec.af == [98.1, 101.5]
    assert dec.clock == UTC
    assert dec.clock.utcoffset() == dt.timedelta(hours=-5)
    assert (dec.clock.hour, dec.clock.minute) == (9, 35)
    assert dec.summary() == f'WXYZ 98.1  "ROCK 98 " - Classic Rock - {TEXT}'
    assert dec.groups >= len(bits) // 104 - 2       # all but the first while it gets in step


def rds_af(mhz: float) -> int:
    return round((mhz - 87.5) * 10)


@pytest.mark.parametrize("phase", [0.0, 1.1, 2.9, -2.0])
def test_noisy_arbitrary_phase_and_clock_100ppm(phase):
    bits = program(PI, "KOOL FM", TEXT, rounds=6)
    disc = modulate_mpx(bits, ppm=100.0, phase=phase, noise=0.09, seed=int(abs(phase) * 10) + 7)
    dec, _ = decode(disc)
    assert dec.ps == "KOOL FM "
    assert dec.radiotext == TEXT
    assert dec.callsign == "WXYZ"


def test_slow_clock_and_mono_station():
    bits = program(PI, "TALK 610", "News at the top of the hour", rounds=4)
    dec, _ = decode(modulate_mpx(bits, ppm=-100.0, phase=0.4, audio=False))
    assert dec.ps == "TALK 610"
    assert dec.radiotext == "News at the top of the hour"


def test_ps_and_rt_assembled_over_groups_only_when_complete():
    bits = FILLER * 4
    for seg in range(3):                    # three of the four PS segments
        bits += group_0a(PI, "ABCDEFGH", seg)
    for seg in range(5):
        bits += group_2a(PI, "x" * 30, seg, 0)
    dec, events = decode(modulate_mpx(bits))
    assert dec.ps == ""                     # not all four segments
    assert dec.radiotext == ""
    assert dec.partial_radiotext == "x" * 20
    bits += group_0a(PI, "ABCDEFGH", 3)
    for seg in range(5, 8):
        bits += group_2a(PI, "x" * 30, seg, 0)
    dec, events = decode(modulate_mpx(bits))
    assert dec.ps == "ABCDEFGH"
    assert dec.radiotext == "x" * 30
    assert [e.value for e in events if e.kind == "ps"] == ["ABCDEFGH"]


def test_ab_flag_change_clears_the_text():
    old = "This is the old text and it is quite long, longer than the new"
    bits = program(PI, "STATION", old, ab=0, rounds=5)
    for seg in range(2):                    # only the start of a new one, flag flipped
        bits += group_2a(PI, "Brand new text that is not finished yet........", seg, 1)
    dec, events = decode(modulate_mpx(bits))
    assert [e.value for e in events if e.kind == "radiotext"] == [old]
    assert dec.radiotext == old             # the last complete one stays reported
    assert dec.partial_radiotext == "Brand ne"
    assert "old" not in dec.partial_radiotext


def test_radiotext_version_b_and_ps_version_b():
    pi = rds.pi_for("KZZY")
    bits = []
    for _ in range(3):
        for seg in range(4):
            ps = "BEE 2B  "
            b = (0 << 12) | (1 << 11) | (1 << 10) | (9 << 5) | (1 << 3) | seg
            bits += rds.encode_group(pi, b, pi, ord(ps[2 * seg]) << 8 | ord(ps[2 * seg + 1]))
        text = "Short B\r"
        for seg in range(4):
            b = (2 << 12) | (1 << 11) | (9 << 5) | seg
            bits += rds.encode_group(pi, b, pi, ord(text[2 * seg]) << 8 | ord(text[2 * seg + 1]))
    dec, _ = decode(modulate_mpx(bits, phase=0.3))
    assert dec.pi == 0x54A6 and dec.callsign == "KZZY"
    assert dec.ps == "BEE 2B  "
    assert dec.radiotext == "Short B"
    assert dec.pty_name == "Top 40"


def test_awkward_block_sizes_give_the_same_events():
    bits = program(PI, "ROCK 98", TEXT, utc=UTC, rounds=3)
    disc = modulate_mpx(bits, ppm=60.0, phase=1.3, noise=0.05, seed=3)
    _, whole = decode(disc)
    dec = rds.Decoder()
    rng = np.random.default_rng(5)
    events = []
    i = 0
    while i < len(disc):
        n = int(rng.choice([1, 3, 79, 80, 81, 1000, 4097, 33333]))
        events += dec.feed(disc[i:i + n])
        i += n
    events += dec.flush()
    simple = lambda evs: [(e.kind, e.value) for e in evs]
    assert simple(events) == simple(whole)


def test_noise_alone_gives_nothing():
    rng = np.random.default_rng(11)
    disc = modulate_mpx([], lead_s=2.0) + rng.normal(0, 0.1, int(4.0 * rds.RATE))
    dec, events = decode(disc)
    assert events == []
    assert dec.pi is None and dec.summary() == "No RDS"


def test_speed_ten_seconds():
    bits = program(PI, "ROCK 98", TEXT, utc=UTC, rounds=30)
    disc = modulate_mpx(bits)[: 10 * rds.RATE]
    assert len(disc) == 10 * rds.RATE
    dec = rds.Decoder()
    start = time.perf_counter()
    for i in range(0, len(disc), 24_000):
        dec.feed(disc[i:i + 24_000])
    took = time.perf_counter() - start
    assert dec.ps == "ROCK 98 "
    assert took < 3.0, took


# ---- the tables ----------------------------------------------------------------------------
def test_pi_to_call_letters():
    # NRSC-4-B annex D: K is 4096 + 676*L2 + 26*L3 + L4 (A = 0) up to 21671, W from 21672.
    assert rds.callsign(0x54A6) == "KZZY"   # 0x54A6 - 4096 = 17574 = 25*676 + 25*26 + 24
    assert rds.callsign(0x54A7) == "KZZZ"
    assert rds.callsign(0x54A8) == "WAAA"
    assert rds.callsign(0x1000) == "KAAA"
    assert rds.callsign(0x994F) == "WZZZ"
    assert rds.pi_for("WXYZ") == 0x93ED    # 21672 + 23*676 + 24*26 + 25
    assert rds.callsign(0x93ED) == "WXYZ"
    assert rds.pi_for("KEXP") == 0x1CF5    # 4096 + 4*676 + 23*26 + 15
    assert rds.callsign(0x9950) == "KEX"
    assert rds.callsign(0x9989) == "WWL"
    assert rds.callsign(0xA123) == "KABJ"  # A b c d -> b 0 c d = 0x1023
    assert rds.callsign(0xAF12) == "KATS"  # A F x y -> x y 0 0 = 0x1200
    assert rds.callsign(0xB201) == "NPR-1"
    assert rds.callsign(0x0123) == ""
    for call in ("KAAA", "KQED", "WNYC", "WZZZ"):
        assert rds.callsign(rds.pi_for(call)) == call


def test_checkwords_and_correction():
    group = rds.encode_group(0x1234, 0x0408, 0xE0CD, 0x4142)
    word = int("".join(map(str, group[:26])), 2)
    assert rds._syndrome(word) == rds.OFFSETS["A"]
    # every one- and two-adjacent-bit error has its own syndrome
    assert len(rds._CORRECT) == 26 + 25


def test_corrects_a_two_bit_burst_in_flight():
    bits = program(PI, "FIXED IT", "Error test", rounds=4)
    for g in range(8, len(bits) // 104, 3):
        at = g * 104 + 40
        bits[at] ^= 1
        bits[at + 1] ^= 1
    dec, _ = decode(modulate_mpx(bits))
    assert dec.ps == "FIXED IT" and dec.radiotext == "Error test"


def test_pty_tables():
    assert len(rds.PTY_RBDS) == len(rds.PTY_RDS) == 32
    assert rds.PTY_RBDS[6] == "Classic Rock" and rds.PTY_RDS[6] == "Drama"
    dec = rds.Decoder(rbds=False)
    dec.pty = 10
    assert dec.pty_name == "Pop Music"
