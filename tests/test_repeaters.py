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
