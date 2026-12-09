"""WSPR: the encoder against published symbol lists, packing, the Fano decoder, and whole
transmissions through `modulate` and `decode` in noise."""
import math

import numpy as np
import pytest

from hertzmes import wspr

RATE = 12000


def _numbers(text):
    return [int(v) for v in text.replace("\n", " ").split()]


# From the tests of the public Rust crate `wspr` (docs.rs/wspr, src/lib.rs, read 2026-12-08):
# written by someone else, from WSJT-X's own encoder.
PUBLISHED = {
    ("K1A", "FN34", 33): _numbers("""
        3 3 0 0 2 2 0 0 1 2 0 0 1 1 1 0 2 0 3 0 0 3 0 1 1 3 3 0 0 0 0 2 0 2 1 0 0 3 2 1 2 0
        2 0 0 0 3 0 1 3 0 2 3 1 2 3 0 2 0 3 3 0 1 2 2 0 0 1 3 2 1 0 3 2 3 2 1 0 0 3 2 2 1 2
        1 1 0 0 0 1 1 0 3 2 3 2 2 2 3 0 2 2 0 0 1 2 2 1 2 0 1 3 1 2 3 3 0 0 1 1 2 3 2 2 0 3
        1 3 2 2 0 2 0 3 0 3 2 0 1 1 2 2 0 0 2 2 2 1 3 2 3 2 3 1 2 0 0 3 1 2 2 2"""),
    ("N6AB", "CM87", 0): _numbers("""
        3 1 0 0 2 2 0 2 1 0 2 0 1 3 3 0 2 0 3 0 0 1 2 1 3 1 1 2 0 2 0 0 0 2 3 2 0 1 0 3 2 0
        0 0 0 2 1 0 1 3 2 0 3 1 2 1 2 0 2 3 3 0 3 0 2 2 2 3 3 0 3 2 3 2 3 2 3 0 2 1 2 2 1 0
        1 3 2 2 0 1 1 0 1 2 1 0 2 2 1 0 0 2 2 0 1 0 2 3 0 2 1 1 1 0 3 3 2 0 3 1 0 3 2 0 0 3
        3 1 2 2 2 2 2 3 0 1 2 0 1 1 0 2 2 0 2 2 2 3 3 2 1 2 1 3 0 0 0 3 1 0 2 2"""),
    ("G1ABC", "IO83", 37): _numbers("""
        3 3 0 0 0 2 0 0 1 0 2 0 1 1 3 2 2 2 3 2 2 1 0 1 1 3 1 2 2 2 0 0 0 0 3 0 0 1 0 3 0 2
        2 2 0 2 3 2 1 3 2 2 3 3 0 1 0 0 0 1 3 2 3 2 2 2 0 1 1 2 3 0 3 0 1 0 3 0 0 1 2 2 3 2
        3 3 0 0 2 3 1 2 1 0 1 2 2 2 1 0 2 0 2 2 3 2 0 1 0 0 3 1 1 2 3 3 2 2 1 1 2 1 2 0 0 1
        3 3 2 0 0 2 2 1 2 3 2 0 1 1 2 2 2 2 2 0 2 3 3 2 1 2 1 3 0 2 2 3 3 2 2 0"""),
    ("KA1BCD", "AA00", 33): _numbers("""
        3 3 2 2 0 2 0 2 3 2 0 2 1 1 1 0 0 2 1 0 2 3 2 1 1 1 1 0 0 2 0 2 2 0 3 2 2 3 2 3 2 2
        2 0 2 0 3 0 3 1 0 2 3 1 0 3 2 2 0 1 3 2 1 2 0 2 0 3 3 0 3 2 1 2 1 0 3 0 2 3 0 0 3 0
        3 3 2 0 2 1 1 0 3 0 3 2 2 0 3 2 0 0 2 0 3 2 0 1 2 2 1 3 1 2 1 3 2 0 1 1 2 3 0 0 2 1
        3 3 2 0 2 2 2 3 0 1 2 2 1 1 0 2 0 0 0 0 2 3 1 2 1 2 3 3 2 2 2 3 1 2 0 2"""),
}

# "K1ABC FN42 37", the example of the WSPR 2.0 user's guide. NOT CHECKED AGAINST THE PRINTED
# LIST: neither that guide nor a worked example in G4JNT's note could be fetched (the note as
# fetched has none). This is what the encoder gives; it is here so that a change shows.
K1ABC = _numbers("""
    3 3 0 0 2 0 0 0 1 0 2 0 1 3 1 2 2 2 1 0 0 3 2 3 1 3 3 2 2 0 2 0 0 0 3 2 0 1 2 3 2 2 0 0
    2 2 3 2 1 1 0 2 3 3 2 1 0 2 2 1 3 2 1 2 2 2 0 3 3 0 3 0 3 0 1 2 1 0 2 1 2 0 3 2 1 3 2 0
    0 3 3 2 3 0 3 2 2 0 3 0 2 0 2 0 1 0 2 3 0 2 1 1 1 2 3 3 0 2 3 1 2 1 2 2 2 1 3 3 2 0 0 0
    0 1 0 3 2 0 1 3 2 2 2 2 2 0 2 3 3 2 3 2 3 3 2 0 0 3 1 2 2 2""")


def _slot(signals, seed=1, seconds=120, rate=RATE):
    """White noise of unit variance with transmissions in it.
    signals: (symbols, snr in dB in 2500 Hz, seconds late, drift in Hz a minute, lowest tone)."""
    rng = np.random.default_rng(seed)
    x = rng.normal(0.0, 1.0, seconds * rate)
    for symbols, snr, late, drift, base in signals:
        amplitude = math.sqrt(2 * 10 ** (snr / 10) * 2500 / (rate / 2))
        tx = wspr._synth(symbols, base, rate, amplitude, drift)
        at = int(round((wspr.START_S + late) * rate))
        a, b = max(at, 0), min(at + tx.size, x.size)
        x[a:b] += tx[a - at:b - at]
    return x


def _bits(call, grid, dbm):
    return wspr._message_bits(wspr._pack_call(call), wspr._pack_grid(grid) * 128 + dbm + 64)


# ------------------------------------------------------------------ what the page builds on

def test_the_numbers_of_the_mode():
    assert wspr.SYMBOLS == 162
    assert wspr.SYMBOL_S == pytest.approx(0.68267, abs=1e-5)
    assert wspr.TONE_HZ == pytest.approx(1.46484, abs=1e-5)
    assert wspr.SLOT_S == 120
    assert wspr.POWERS[0] == 0 and wspr.POWERS[-1] == 60 and len(wspr.POWERS) == 19
    assert all(p % 10 in (0, 3, 7) for p in wspr.POWERS)
    names = list(wspr.BANDS)
    assert names[0] == "160 m" and names[-1] == "2 m"
    assert wspr.BANDS["20 m"] == 14_095_600 and wspr.BANDS["40 m"] == 7_038_600
    assert all(isinstance(hz, int) for hz in wspr.BANDS.values())
    assert list(wspr.BANDS.values()) == sorted(wspr.BANDS.values())


# ------------------------------------------------------------------ encoding

@pytest.mark.parametrize("message", list(PUBLISHED))
def test_encoder_gives_the_published_symbols(message):
    assert wspr.encode(*message) == PUBLISHED[message]


def test_the_user_guide_example_stays_as_it_is():
    got = wspr.encode("K1ABC", "FN42", 37)
    assert got == K1ABC
    assert wspr.encode(" k1abc ", "fn42", 37) == K1ABC          # typed carelessly


def test_every_symbol_carries_its_sync_bit():
    symbols = wspr.encode("VK2XYZ", "QF56", 23)
    assert len(symbols) == 162 and len(wspr.SYNC) == 162
    assert [s & 1 for s in symbols] == list(wspr.SYNC)
    assert set(symbols) <= {0, 1, 2, 3}


@pytest.mark.parametrize("call", [
    "K1A", "W1AW", "N6AB", "K1ABC",          # one letter, a digit: packed behind a space
    "AA1A", "KA1BC", "KA1BCD", "VK2XYZ",     # two letters, a digit
    "9A1A", "3D2AG", "2E0ABC", "4X1RF",      # a digit first
    "A61AB", "E73M", "T77C",                 # a digit second
    "G4JNT", "DL1ABC", "JA1XYZ",
])
def test_callsigns_of_every_shape_pack_and_unpack(call):
    bits = _bits(call, "JO65", 23)
    assert len(bits) == 81 and not any(bits[50:])
    assert wspr._unpack(bits) == (1, call, "JO65", 23)


@pytest.mark.parametrize("dbm", wspr.POWERS)
def test_every_power_packs_and_unpacks(dbm):
    assert wspr._unpack(_bits("K1ABC", "FN42", dbm)) == (1, "K1ABC", "FN42", dbm)


@pytest.mark.parametrize("grid", ["AA00", "RR99", "AR09", "RA90", "FN42", "IO90", "QF56", "EM77"])
def test_locators_pack_and_unpack(grid):
    assert wspr._unpack(_bits("W1AW", grid, 30)) == (1, "W1AW", grid, 30)


def test_the_packed_numbers_are_the_documented_ones():
    # G4JNT's note: AA00 is 32220 and RR99 is 179; the crate above: KA1BCD is 143706369.
    assert wspr._pack_grid("AA00") == 32220
    assert wspr._pack_grid("RR99") == 179
    assert wspr._pack_call("KA1BCD") == 143706369


@pytest.mark.parametrize("call, grid, dbm, word", [
    ("PJ4/K1ABC", "FK52", 37, "stroke"),
    ("K1ABC/P", "FN42", 37, "stroke"),
    ("KA1ABCD", "FN42", 37, "too long"),
    ("K1ABCD", "FN42", 37, "too long"),
    ("ABCDEF", "FN42", 37, "digit"),
    ("K1", "FN42", 37, "short"),
    ("K12", "FN42", 37, "letters"),
    ("K1AB2", "FN42", 37, "letters"),
    ("K1 AB", "FN42", 37, "letters and digits"),
    ("", "FN42", 37, "callsign"),
    ("K1ABC", "FN42AB", 37, "4-character"),
    ("K1ABC", "SN42", 37, "locator"),
    ("K1ABC", "FN4", 37, "locator"),
    ("K1ABC", "", 37, "locator"),
    ("K1ABC", "FN42", 38, "nearest is 37"),
    ("K1ABC", "FN42", 61, "nearest is 60"),
    ("K1ABC", "FN42", -3, "nearest is 0"),
    ("K1ABC", "FN42", 36.5, "dBm"),
    ("K1ABC", "FN42", "loud", "number"),
])
def test_what_a_standard_message_cannot_carry_is_refused_in_words(call, grid, dbm, word):
    with pytest.raises(ValueError) as said:
        wspr.encode(call, grid, dbm)
    assert word in str(said.value)


def test_nearest_power():
    assert wspr.nearest_power(36) == 37
    assert wspr.nearest_power(5) == 3 and wspr.nearest_power(5.1) == 7
    assert wspr.nearest_power(99) == 60 and wspr.nearest_power(-10) == 0


def test_other_message_types_and_nonsense_do_not_unpack():
    n = wspr._pack_call("K1ABC")
    grid = wspr._pack_grid("FN42")
    assert wspr._unpack(wspr._message_bits(n, grid * 128 + 38 + 64))[0] == 0       # type 2
    assert wspr._unpack(wspr._message_bits(n, grid * 128 - 38 + 64))[0] == 0       # type 3
    assert wspr._unpack(wspr._message_bits(wspr._CALL_LIMIT, grid * 128 + 37 + 64))[0] == 0
    assert wspr._unpack(wspr._message_bits(n, 32400 * 128 + 37 + 64))[0] == 0
    # a "callsign" with a gap in it, which no encoder makes: characters K, 1, A, space, C
    gap = ((((36 * 36 + 20) * 10 + 1) * 27 + 0) * 27 + 26) * 27 + 2
    assert wspr._unpack(wspr._message_bits(gap, grid * 128 + 37 + 64))[0] == 0


# ------------------------------------------------------------------ modulation

def test_modulate_makes_110_seconds_of_four_tones_without_a_break():
    symbols = wspr.encode("K1ABC", "FN42", 37)
    audio = wspr.modulate(symbols)
    assert audio.dtype == np.float32
    assert audio.size == 162 * 8192                      # 110.6 s at 12,000 samples a second
    assert float(np.abs(audio).max()) == pytest.approx(0.5, abs=0.01)
    # each symbol is one tone: the lowest on base_hz, the others 1.4648 Hz apart
    for k in (0, 1, 4, 13, 161):
        spectrum = np.abs(np.fft.rfft(audio[k * 8192:(k + 1) * 8192]))
        assert int(np.argmax(spectrum)) == 1024 + symbols[k]     # bin 1024 is 1500 Hz
    # continuous phase: no jump between samples is bigger than the tones allow
    assert float(np.abs(np.diff(audio)).max()) < 0.5 * 2 * math.pi * 1505 / RATE * 1.01
    other = wspr.modulate(symbols, base_hz=1400.0, rate=8000, amplitude=0.25)
    assert abs(other.size - round(110.592 * 8000)) <= 1
    assert float(np.abs(other).max()) == pytest.approx(0.25, abs=0.01)
    with pytest.raises(ValueError):
        wspr.modulate(symbols[:100])
    with pytest.raises(ValueError):
        wspr.modulate([4] * 162)


# ------------------------------------------------------------------ the Fano decoder

def _pairs_for(symbols, wrong=()):
    """Metrics as from a clean signal, with some symbols received the wrong way round."""
    soft = np.asarray([1.0 if s >= 2 else -1.0 for s in symbols])
    for i in wrong:
        soft[i] = -soft[i]
    return wspr._metrics(soft, 162 * 0.6)


def test_fano_recovers_the_message_from_clean_and_from_damaged_symbols():
    want = _bits("G4JNT", "IO90", 30)
    symbols = wspr.encode("G4JNT", "IO90", 30)
    bits, metric, cycles = wspr._fano(_pairs_for(symbols), wspr._FANO_CYCLES)
    assert bits == want and cycles == 81 and metric > 0
    rng = np.random.default_rng(4)
    wrong = rng.choice(162, size=10, replace=False)
    bits, _, cycles = wspr._fano(_pairs_for(symbols, wrong), wspr._FANO_CYCLES)
    assert bits == want and cycles > 81


def test_fano_gives_up_on_noise_within_its_work_limit():
    rng = np.random.default_rng(8)
    soft = rng.normal(0, 1, 162)
    bits, _, cycles = wspr._fano(wspr._metrics(soft, 162 * 0.3), 20000)
    assert bits is None and cycles == 20000


# ------------------------------------------------------------------ whole transmissions

@pytest.mark.parametrize("snr, late, drift, base", [
    (-10.0, 0.0, 0.0, 1500.0),
    (-20.0, 1.0, 2.0, 1423.7),
    (-24.0, -1.0, -2.0, 1577.2),
    (-26.0, 0.6, 1.2, 1461.9),
])
def test_one_transmission_in_noise(snr, late, drift, base):
    audio = _slot([(wspr.encode("K1ABC", "FN42", 37), snr, late, drift, base)], seed=int(-snr))
    got = wspr.decode(audio)
    assert [(d.call, d.grid, d.dbm) for d in got] == [("K1ABC", "FN42", 37)]
    d = got[0]
    assert d.snr == pytest.approx(snr, abs=1.5)
    assert d.dt == pytest.approx(late, abs=0.12)
    assert d.freq_hz == pytest.approx(base, abs=0.3)
    assert d.drift == pytest.approx(drift, abs=0.4)


def test_minus_24_db_is_decoded_every_time():
    rng = np.random.default_rng(24)
    symbols = wspr.encode("VK2XYZ", "QF56", 23)
    for trial in range(6):
        late, drift = float(rng.uniform(-1, 1)), float(rng.uniform(-2, 2))
        base = float(rng.uniform(1405, 1590))
        got = wspr.decode(_slot([(symbols, -24.0, late, drift, base)], seed=240 + trial))
        assert [(d.call, d.grid, d.dbm) for d in got] == [("VK2XYZ", "QF56", 23)], trial


def test_three_stations_in_one_slot_strongest_first_each_once():
    k1 = wspr.encode("K1ABC", "FN42", 37)
    signals = [
        (wspr.encode("G4JNT", "IO90", 30), -19.0, -0.6, 1.0, 1503.0),
        (k1, -6.0, 0.2, 0.0, 1450.0),
        (wspr.encode("VK2XYZ", "QF56", 23), -24.0, 0.9, -1.5, 1571.0),
        (k1, -15.0, 0.2, 0.0, 1530.0),                  # the first station again, weaker
    ]
    got = wspr.decode(_slot(signals, seed=5))
    assert [(d.call, d.grid, d.dbm) for d in got] == [
        ("K1ABC", "FN42", 37), ("G4JNT", "IO90", 30), ("VK2XYZ", "QF56", 23)]
    assert [d.freq_hz for d in got] == pytest.approx([1450.0, 1503.0, 1571.0], abs=0.3)
    assert [d.snr for d in got] == pytest.approx([-6.0, -19.0, -24.0], abs=1.5)
    assert all(isinstance(d, wspr.Decoded) for d in got)


def test_a_weak_station_beside_a_strong_one():
    signals = [
        (wspr.encode("W1AW", "FN31", 40), 10.0, 0.1, 0.0, 1500.0),
        (wspr.encode("G4JNT", "IO90", 30), -22.0, -0.3, 0.0, 1509.0),
    ]
    got = wspr.decode(_slot(signals, seed=11))
    assert [d.call for d in got] == ["W1AW", "G4JNT"]
    assert [d.snr for d in got] == pytest.approx([10.0, -22.0], abs=1.5)


@pytest.mark.parametrize("seed", [100, 101, 102])
def test_noise_alone_gives_nothing(seed):
    assert wspr.decode(_slot([], seed=seed)) == []


def test_silence_and_scraps_give_nothing():
    assert wspr.decode(np.zeros(120 * RATE)) == []
    assert wspr.decode(np.ones(10 * RATE)) == []
    assert wspr.decode([]) == []
    assert wspr.decode(_slot([], seed=3, seconds=60), rate=2000) == []      # rate too low for 1600 Hz


def test_other_message_types_are_dropped_and_do_not_hide_a_real_one():
    n = wspr._pack_call("K1ABC")
    type3 = wspr._channel(wspr._message_bits(wspr._pack_call("N42AX"), 12345 * 128 - 38 + 64))
    type2 = wspr._channel(wspr._message_bits(n, 1000 * 128 + 38 + 64))
    signals = [
        (type3, -10.0, 0.0, 0.0, 1450.0),
        (type2, -10.0, 0.0, 0.0, 1500.0),
        (wspr.encode("G4JNT", "IO90", 30), -22.0, 0.1, 0.0, 1454.0),     # under the type 3 one
    ]
    got = wspr.decode(_slot(signals, seed=7))
    assert [(d.call, d.grid, d.dbm) for d in got] == [("G4JNT", "IO90", 30)]


def test_a_short_recording_of_whole_numbers_at_another_rate():
    signals = [(wspr.encode("9A1A", "JN75", 27), -20.0, 0.4, -0.8, 1490.0)]
    audio = _slot(signals, seed=9, seconds=113, rate=8000)
    samples = np.round(audio * 2000).astype(np.int16)
    got = wspr.decode(samples, rate=8000)
    assert [(d.call, d.grid, d.dbm) for d in got] == [("9A1A", "JN75", 27)]
    assert got[0].snr == pytest.approx(-20.0, abs=1.5)
    assert got[0].dt == pytest.approx(0.4, abs=0.12)


def test_the_band_asked_for_is_the_band_searched():
    signals = [
        (wspr.encode("K1ABC", "FN42", 37), -18.0, 0.0, 0.0, 1320.0),
        (wspr.encode("G4JNT", "IO90", 30), -18.0, 0.0, 0.0, 1690.0),
    ]
    audio = _slot(signals, seed=13)
    assert wspr.decode(audio) == []                                     # 1400 to 1600 Hz
    got = wspr.decode(audio, lo_hz=1300.0, hi_hz=1700.0)
    assert sorted(d.call for d in got) == ["G4JNT", "K1ABC"]
