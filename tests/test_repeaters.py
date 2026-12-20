"""The repeater finder: where repeaters are in each band, picking carriers out of a spectrum,
measuring a CTCSS tone under speech, the list that is kept, the file for a handheld's
programming software, and the TM-V71A's memory channels."""

import csv

import numpy as np
import pytest

from hertzmes import repeaters as rp
from hertzmes.rig import RigError, models
from hertzmes.rig.kenwood_tmv71 import TmV71Rig
from hertzmes.rig.tmv71_sim import SimPort, TmV71Sim


def test_offsets_follow_the_band_plan():
    off = rp.standard_offset
    assert off(146_940_000) == -600_000 and off(147_120_000) == 600_000 and off(145_230_000) == -600_000
    assert off(444_100_000) == 5_000_000 and off(449_500_000) == -5_000_000
    assert off(224_000_000) == -1_600_000 and off(53_010_000) is None and off(53_600_000) == -500_000
    assert off(29_640_000) == -100_000
    assert off(146_520_000) is None and off(144_390_000) is None and off(446_000_000) is None      # simplex, APRS
    assert rp.snap(146_940_300) == 146_940_000 and rp.snap(444_012_000) == 444_012_500
    assert rp.snap(442_074_000) == 442_075_000


def test_windows_cover_every_segment():
    wide = rp.windows(["2 m", "70 cm"], 2_400_000)
    for name, lo, hi, _off in rp.SEGMENTS:
        if name in ("2 m", "70 cm"):
            for f in np.arange(lo * 1e6, hi * 1e6, 50_000):
                assert any(abs(f - c) <= 2_400_000 * 0.4 + 1 for c in wide), f
    assert len(wide) <= 8
    narrow = rp.windows(["2 m"], 240_000)                # an RTL-SDR's narrower view: more, smaller pieces
    assert len(narrow) > len(rp.windows(["2 m"], 2_400_000)) and all(145.2e6 <= c <= 147.39e6 for c in narrow)


def test_carriers_are_picked_out_of_a_spectrum():
    n, centre, rate = 2048, 146_900_000.0, 2_400_000.0
    rng = np.random.default_rng(1)
    db = -90.0 + rng.normal(0, 1.0, n)

    def put(hz, level):
        db[int(round((hz - centre) / (rate / n) + n / 2))] = level

    put(146_940_000, -50.0)                              # a strong repeater
    put(147_120_000, -70.0)                              # a weaker one
    put(146_520_000, -45.0)                              # the simplex calling frequency: not a repeater channel
    put(146_800_000, -84.0)                              # too weak to count
    put(centre, -30.0)                                   # the receiver's own centre spike
    found = rp.carriers(db, centre, rate)
    assert [ch for ch, _ in found] == [146_940_000, 147_120_000]
    assert found[0][1] == pytest.approx(40, abs=2) and found[1][1] == pytest.approx(20, abs=2)
    assert rp.carriers(-90.0 + rng.normal(0, 1.0, n), centre, rate) == []


def fm_audio(seconds, tone_hz=0.0, tone_dev=600.0, speech=True, noise=0.02, seed=3):
    """A discriminator's output for FM speech-like audio (300 to 3000 Hz) with a CTCSS tone under it."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(48_000 * seconds)) / 48_000
    hz = np.zeros(len(t))
    if speech:
        for f, a in ((310, 900), (475, 700), (760, 800), (1210, 600), (1900, 500), (2650, 300)):
            hz += a * np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28)) * (0.5 + 0.5 * np.sin(2 * np.pi * 3.1 * t + f))
    if tone_hz:
        hz += tone_dev * np.sin(2 * np.pi * tone_hz * t)
    return (2 * np.pi * hz / 48_000 + rng.normal(0, noise, len(t))).astype(np.float32)


@pytest.mark.parametrize("tone", [67.0, 69.3, 88.5, 100.0, 141.3, 203.5, 254.1])
def test_the_tone_under_speech_is_measured(tone):
    m = rp.ToneMeter()
    assert m.result() is None                            # nothing heard yet
    d = fm_audio(2.6, tone)
    for i in range(0, len(d), 4096):                     # in pieces, as the receiver delivers it
        m.feed(d[i:i + 4096])
    assert m.seconds == pytest.approx(2.6, abs=0.01) and m.result() == tone


def test_no_tone_means_none_is_reported():
    for d in (fm_audio(2.6, 0.0), fm_audio(2.6, 0.0, speech=False), fm_audio(2.6, 60.0),        # mains hum is not a tone
              fm_audio(2.6, 96.1)):                                                              # between two tones
        m = rp.ToneMeter()
        m.feed(d)
        assert m.result() == 0.0
    weak = rp.ToneMeter()
    weak.feed(fm_audio(2.6, 88.5, tone_dev=250.0, noise=0.05))       # a low tone under a noisy signal still reads
    assert weak.result() == 88.5


def test_the_list_is_kept_and_a_tone_once_heard_stays(tmp_path):
    book = rp.Book(tmp_path / "repeaters.json")
    r = book.note(146_940_000, 0.0, 22.0, 1000.0)
    assert (r.offset, r.tone, r.heard, r.band) == (-600_000, 0.0, 1, "2 m")
    book.note(146_940_000, 88.5, 30.0, 2000.0)
    book.note(146_940_000, None, 12.0, 3000.0)           # it dropped before the tone could be measured
    book.note(444_100_000, 100.0, 15.0, 3100.0)
    again = rp.Book(tmp_path / "repeaters.json")
    assert [(r.out, r.tone, r.heard, r.snr) for r in again.items] == [(146_940_000, 88.5, 3, 30.0),
                                                                      (444_100_000, 100.0, 1, 15.0)]
    assert again.items[0].line().split()[:4] == ["146.9400", "-0.6", "88.5", "Hz"]
    assert "+5" in again.items[1].line()
    again.remove(444_100_000)
    assert len(rp.Book(tmp_path / "repeaters.json").items) == 1
    again.clear()
    assert rp.Book(tmp_path / "repeaters.json").items == []


def test_the_file_for_a_handhelds_programming_software(tmp_path):
    book = rp.Book(tmp_path / "repeaters.json")
    book.note(146_940_000, 88.5, 30.0, 1000.0)
    book.note(147_120_000, 0.0, 20.0, 1000.0)
    book.note(444_012_500, 100.0, 20.0, 1000.0)
    book.items[0].name = "LONDON"
    assert book.export_chirp(tmp_path / "out" / "repeaters.csv") == 3
    rows = list(csv.DictReader(open(tmp_path / "out" / "repeaters.csv", encoding="utf-8")))
    assert [r["Location"] for r in rows] == ["1", "2", "3"]
    assert (rows[0]["Name"], rows[0]["Frequency"], rows[0]["Duplex"], rows[0]["Offset"], rows[0]["Tone"],
            rows[0]["rToneFreq"], rows[0]["Mode"]) == ("LONDON", "146.940000", "-", "0.600000", "Tone", "88.5", "FM")
    assert (rows[1]["Duplex"], rows[1]["Tone"]) == ("+", "") and "not heard" in rows[1]["Comment"]
    assert (rows[2]["Duplex"], rows[2]["Offset"], rows[2]["TStep"]) == ("+", "5.000000", "12.50")


def test_tmv71a_memory_channels():
    sim = TmV71Sim()
    rig = TmV71Rig(lambda: SimPort(sim), models.get("kenwood-tmv71a"))
    rig.open()
    rig.write_memory(100, 146_940_000, -600_000, 88.5, "London")
    assert sim.log[-2] == "ME 100,0146940000,0,2,0,1,0,0,08,08,000,00600000,0,0000000000,0,0"
    assert sim.log[-1] == "MN 100,LONDON" and sim.names[100] == "LONDON"
    rig.write_memory(101, 444_012_500, 5_000_000, 0.0)
    assert sim.memories[101][:4] == ["101", "0444012500", "1", "1"] and sim.memories[101][5] == "0"     # 6.25 kHz step, +, no tone
    rig.write_memory(102, 146_520_000, 0, 0.0, "CALL")
    assert sim.memories[102][3] == "0"
    with pytest.raises(RigError, match="outside 144-148"):
        rig.write_memory(103, 147_900_000, 600_000)      # its input would be at 148.5: never stored
    with pytest.raises(RigError, match="outside 144-148"):
        rig.write_memory(103, 162_550_000, 0)
    with pytest.raises(RigError, match="0 to 999"):
        rig.write_memory(1000, 146_940_000, -600_000)
    with pytest.raises(RigError, match="not one of this radio's tones"):
        rig.write_memory(104, 146_940_000, -600_000, 90.0)
    assert 103 not in sim.memories and 104 not in sim.memories and not sim.sent


def test_the_carriers_exact_frequency_comes_from_listening_to_it():
    m = rp.ToneMeter()
    assert m.offset_hz == 0.0
    d = fm_audio(2.0, 88.5) + np.float32(2 * np.pi * 2400 / 48_000)      # the carrier is 2.4 kHz above where we tuned
    m.feed(d)
    assert m.offset_hz == pytest.approx(2400, abs=30) and m.result() == 88.5
    assert rp.snap(146_937_500 + m.offset_hz) == 146_940_000             # which settles which channel it is on


# ---- finding with a radio that is stepped channel by channel (no spectrum) -------------------------------
def _drive(finder, air, seconds, tone_of=None):
    """Play the part of the radio and the page: `air` is {channel Hz: True while it transmits}."""
    found, now, tuned = [], 0.0, 0
    rng = np.random.default_rng(1)
    while now < seconds and not finder.open_squelch:
        tuned = finder.want                                  # the radio goes where it is asked
        busy = any(abs(tuned - hz) <= reach for hz, reach in air.items())
        if busy:                                             # somebody talking: louder and softer by turns
            t = np.arange(1200) / 12_000 + now
            talk = (0.05 + 0.3 * abs(np.sin(2 * np.pi * 1.7 * now))) * rng.normal(0, 1, 1200)
            finder.sound((talk + (0.2 * np.sin(2 * np.pi * tone_of * t) if tone_of else 0)).astype(np.float32))
        got = finder.tick(now, tuned, busy)
        if got:
            found.append(got)
        now += 0.1
    return found


def test_channels_are_the_repeater_parts_of_the_band_on_its_raster():
    two = rp.channels(["2 m"])
    assert two[0] == 145_200_000 and two[-1] == 147_390_000 and 146_940_000 in two and 146_520_000 not in two
    assert all(hz % 5_000 == 0 for hz in two)
    seventy = rp.channels(["70 cm"])
    assert 444_125_000 in seventy and 442_012_500 in seventy
    assert rp.channels(["2 m", "70 cm"], covers=[(144e6, 148e6)]) == two


def test_a_stepped_radio_finds_a_repeater_in_the_middle_of_its_busy_channels_and_reads_its_tone():
    f = rp.RadioFinder(rp.channels(["2 m"]))
    # a strong repeater opens the squelch 5 kHz either side as well; a weak one only on its own channel
    found = _drive(f, {146_940_000: 5_000, 147_120_000: 0}, 400.0, tone_of=100.0)
    assert (146_940_000, 100.0, True) in found and (147_120_000, 100.0, False) in found
    assert {hz for hz, _t, _s in found} == {146_940_000, 147_120_000}
    assert f.passes >= 1 and not f.open_squelch


def test_a_stepped_radio_with_no_tone_to_hear_says_none_and_an_open_squelch_is_noticed():
    f = rp.RadioFinder(rp.channels(["2 m"]))
    assert _drive(f, {145_310_000: 0}, 120.0)[0] == (145_310_000, 0.0, False)
    f = rp.RadioFinder(rp.channels(["2 m"]))
    assert _drive(f, {146_000_000: 5_000_000}, 120.0) == [] and f.open_squelch


def test_the_tone_is_found_in_a_radio_s_sound_that_is_weak_at_low_pitch():
    rng = np.random.default_rng(3)
    t = np.arange(12_000 * 3) / 12_000
    hiss = rng.normal(0, 0.05, len(t))
    spec = np.fft.rfft(hiss)
    hz = np.fft.rfftfreq(len(t), 1 / 12_000)
    spec *= np.minimum(1.0, (hz / 300.0) ** 2)               # the radio's own filter: 12 dB an octave below 300 Hz
    x = np.fft.irfft(spec, len(t)) + 0.004 * np.sin(2 * np.pi * 88.5 * t)
    m = rp.ToneMeter(12_000)
    m.feed(x.astype(np.float32))
    assert m.result() == 88.5
    m = rp.ToneMeter(12_000)
    m.feed(np.fft.irfft(spec, len(t)).astype(np.float32))
    assert m.result() == 0.0


def test_a_station_that_stops_while_it_is_listened_to_is_kept_if_its_tone_was_heard():
    f = rp.RadioFinder(rp.channels(["2 m"]))
    found, now, up_until = [], 0.0, None
    while now < 60 and not found:
        tuned = f.want
        if tuned == 145_310_000 and up_until is None:
            up_until = now + 2.0                             # a two-second tail, from the moment it is met
        busy = tuned == 145_310_000 and up_until is not None and now < up_until
        if busy:
            t = np.arange(1200) / 12_000 + now
            f.sound((0.2 * np.sin(2 * np.pi * 79.7 * t)).astype(np.float32))
        got = f.tick(now, tuned, busy)
        if got:
            found.append(got)
        now += 0.1
    assert found == [(145_310_000, 79.7, False)]


def test_a_squelch_that_opens_on_hiss_is_not_a_station():
    rng = np.random.default_rng(5)
    hiss = rng.normal(0, 0.1, 12_000 * 3)
    assert rp.steady_noise(hiss)
    t = np.arange(len(hiss)) / 12_000
    assert not rp.steady_noise(hiss * (0.2 + abs(np.sin(2 * np.pi * 2 * t))))        # speech rises and falls
    assert not rp.steady_noise(0.01 * hiss + 0.2 * np.sin(2 * np.pi * 1000 * t))     # a steady tone
    assert not rp.steady_noise(np.concatenate([hiss[:12_000] * 0.02, np.zeros(24_000)]) +
                               np.where((t * 8).astype(int) % 2, 0.2 * np.sin(2 * np.pi * 800 * t), 0))   # Morse
    f = rp.RadioFinder(rp.channels(["2 m"]))
    found, now = [], 0.0
    while now < 60:
        busy = f.want == 145_310_000
        if busy:
            f.sound(rng.normal(0, 0.1, 1200).astype(np.float32))
        got = f.tick(now, f.want, busy)
        found += [got] if got else []
        now += 0.1
    assert found == [] and f.noise == 1


def test_a_repeater_tail_under_a_second_is_enough_for_its_tone():
    # as the Radcliff repeater did on 2026-12-20: three quarters of a second of quiet carrier with the
    # tone under it, a crash as the squelch shuts, then the radio's dead silence
    rng = np.random.default_rng(9)
    t = np.arange(int(12_000 * 0.75)) / 12_000
    tail = 0.004 * np.sin(2 * np.pi * 141.3 * t) + rng.normal(0, 0.001, len(t))
    tail[-240:] += rng.normal(0, 0.1, 240)
    sound = np.concatenate([np.zeros(6_000), tail, np.zeros(12_000 * 5)]).astype(np.float32)
    f = rp.RadioFinder([146_925_000] * 100)
    now, found = 0.0, []
    while now < 5.0:
        i = int(now * 12_000)
        block = sound[i:i + 1200]
        f.sound(block)
        got = f.tick(now, f.want, bool(np.abs(block).max() > 1e-4))
        found += [got] if got else []
        now += 0.1
    assert found == [(146_925_000, 141.3, False)]
