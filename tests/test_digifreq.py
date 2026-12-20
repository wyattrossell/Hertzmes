"""Where each sound-card mode is usually worked (the DIGI page's tuning window)."""
from hertzmes import digifreq


def test_every_frequency_is_inside_its_band_and_low_enough_for_the_signal_to_fit():
    for mode, table in digifreq.DIALS.items():
        assert digifreq.bands(mode) == tuple(b for b in digifreq.BANDS if b in table)
        for band, hz in table.items():
            lo, hi = digifreq.EDGES[band]
            assert lo <= hz and hz + 3000 <= hi, (mode, band, hz)
            assert digifreq.band_of(hz) == band


def test_the_frequencies_everybody_knows():
    assert digifreq.dial("FT8", "20 m") == 14_074_000 and digifreq.dial("FT8", "40 m") == 7_074_000
    assert digifreq.dial("FT4", "20 m") == 14_080_000 and digifreq.dial("JS8", "20 m") == 14_078_000
    assert digifreq.dial("PSK31", "20 m") == 14_070_000
    assert digifreq.dial("FT8", "60 m") == 0 and digifreq.dial("SSTV", "20 m") == 0 and digifreq.bands("PKT") == ()


def test_morse_is_listed_by_where_the_signal_goes():
    assert digifreq.dial("CW", "20 m") == 14_060_000
    assert digifreq.dial("CW", "20 m", 700) == 14_059_300           # a 700 Hz tone in upper sideband lands on 14.060
    assert digifreq.dial("FT8", "20 m", 700) == 14_074_000           # the pitch matters to Morse only
    assert digifreq.on_frequency("CW", 14_059_300, 700) and not digifreq.on_frequency("CW", 14_059_300)


def test_which_band_is_offered_first():
    assert digifreq.nearest_band("FT8", 14_200_000) == "20 m"        # the band the radio is on
    assert digifreq.nearest_band("FT8", 0) == "20 m"                 # radio's frequency not known
    assert digifreq.nearest_band("RTTY", 1_900_000) == "80 m"        # RTTY has nothing on 160 m: the nearest
    assert digifreq.nearest_band("FT8", 5_357_000) in ("80 m", "40 m")
    assert digifreq.nearest_band("SSTV", 14_200_000) == ""
    assert digifreq.on_frequency("FT8", 14_074_000) and digifreq.on_frequency("FT8", 14_074_030)
    assert not digifreq.on_frequency("FT8", 14_077_000) and not digifreq.on_frequency("FT8", 5_000_000)
