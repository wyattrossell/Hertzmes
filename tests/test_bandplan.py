"""The band plan the LOG page shows: what each United States licence class may use on each
band, and how the band is shared out by custom."""

import pytest

from hertzmes import bandplan as bp
from hertzmes.bandplan import hz


def rows(band, licence):
    p = bp.plan(band, licence)
    return [(bp.mhz(s.lo), bp.mhz(s.hi), s.label) for s in p.open]


def shut(band, licence):
    return [(bp.mhz(s.lo), bp.mhz(s.hi), bp.owners_text(s.owners)) for s in bp.plan(band, licence).closed]


def test_twenty_metres_for_each_class():
    assert rows("20 m", "extra") == [("14.000", "14.070", "CW"), ("14.070", "14.0995", "DIGITAL"),
                                     ("14.0995", "14.1005", "BEACONS"), ("14.1005", "14.112", "DIGITAL"),
                                     ("14.112", "14.150", "CW / DIGITAL"), ("14.150", "14.350", "PHONE")]
    assert shut("20 m", "extra") == []
    assert rows("20 m", "general") == [("14.025", "14.070", "CW"), ("14.070", "14.0995", "DIGITAL"),
                                       ("14.0995", "14.1005", "BEACONS"), ("14.1005", "14.112", "DIGITAL"),
                                       ("14.112", "14.150", "CW / DIGITAL"), ("14.225", "14.350", "PHONE")]
    assert shut("20 m", "general") == [("14.000", "14.025", "Amateur Extra only"),
                                       ("14.150", "14.175", "Amateur Extra only"),
                                       ("14.175", "14.225", "Advanced and Amateur Extra only")]
    assert rows("20 m", "advanced")[-1] == ("14.175", "14.350", "PHONE")
    for licence in ("novice", "technician"):
        p = bp.plan("20 m", licence)
        assert p.open == () and "no privileges on 20 m" in p.notes[0] and p.spots == ()
        assert shut("20 m", licence)[0] == ("14.000", "14.025", "Amateur Extra only")


def test_the_phone_bands_begin_where_the_rules_say():
    first_phone = {}
    for band in ("80 m", "40 m", "20 m", "15 m"):
        for licence in ("general", "advanced", "extra"):
            first_phone[band, licence] = next(bp.mhz(s.lo) for s in bp.plan(band, licence).open if s.label == "PHONE")
    assert first_phone == {("80 m", "general"): "3.800", ("80 m", "advanced"): "3.700", ("80 m", "extra"): "3.600",
                           ("40 m", "general"): "7.175", ("40 m", "advanced"): "7.125", ("40 m", "extra"): "7.125",
                           ("20 m", "general"): "14.225", ("20 m", "advanced"): "14.175", ("20 m", "extra"): "14.150",
                           ("15 m", "general"): "21.275", ("15 m", "advanced"): "21.225", ("15 m", "extra"): "21.200"}
    for band, lo in (("80 m", "3.525"), ("40 m", "7.025"), ("20 m", "14.025"), ("15 m", "21.025")):
        assert rows(band, "general")[0][0] == lo and rows(band, "extra")[0][0] != lo      # the bottom 25 kHz is Extra's


def test_technician_and_novice_on_hf():
    for licence in ("novice", "technician"):
        assert rows("80 m", licence) == [("3.525", "3.600", "CW")]
        assert rows("40 m", licence) == [("7.025", "7.125", "CW")]
        assert rows("15 m", licence) == [("21.025", "21.200", "CW")]
        assert bp.plan("80 m", licence).open[0].note == "CW only on this license here"
        assert bp.plan("80 m", licence).spots == ()            # FT8 and SSTV there are not theirs to use
        ten = rows("10 m", licence)
        assert ten == [("28.000", "28.070", "CW"), ("28.070", "28.150", "DIGITAL"), ("28.150", "28.190", "CW"),
                       ("28.190", "28.200", "CW / DIGITAL"), ("28.200", "28.300", "BEACONS"),
                       ("28.300", "28.500", "PHONE")]
        assert shut("10 m", licence) == [("28.500", "29.700", "General, Advanced and Amateur Extra only")]
        assert any("SSB only" in n for n in bp.plan("10 m", licence).notes)
        assert any("200 W" in n for n in bp.plan("10 m", licence).notes)
        for band in ("160 m", "60 m", "30 m", "17 m", "12 m"):
            assert bp.plan(band, licence).open == ()
    assert [what for _f, what in bp.plan("10 m", "technician").spots] == ["FT8 (from memory)"]
    assert rows("10 m", "general")[-1] == ("29.610", "29.700", "REPEATERS")


def test_bands_with_no_split_by_class():
    assert rows("30 m", "general") == [("10.100", "10.130", "CW"), ("10.130", "10.150", "DIGITAL")]
    assert "no speech" in bp.plan("30 m", "general").notes[0]
    assert rows("17 m", "general") == [("18.068", "18.100", "CW"), ("18.100", "18.110", "DIGITAL"),
                                       ("18.110", "18.168", "PHONE")]
    assert rows("12 m", "extra") == [("24.890", "24.915", "CW"), ("24.915", "24.930", "DIGITAL"),
                                     ("24.930", "24.990", "PHONE")]
    assert rows("160 m", "general") == [("1.800", "1.810", "DIGITAL"), ("1.810", "1.843", "CW"),
                                        ("1.843", "2.000", "PHONE")]
    assert rows("40 m", "extra")[:2] == [("7.000", "7.070", "CW"), ("7.070", "7.125", "DIGITAL")]


def test_sixty_metres_is_channels():
    p = bp.plan("60 m", "general")
    assert [(bp.mhz(s.lo), bp.mhz(s.hi)) for s in p.open] == [("5.3305", "5.3333"), ("5.3465", "5.3493"),
                                                              ("5.3515", "5.3665"), ("5.3715", "5.3743"),
                                                              ("5.4035", "5.4063")]
    assert "9.15 W ERP" in p.open[2].note and "5332.0" in p.open[0].note
    assert all(bp.owners_text(s.owners) == "not an amateur allocation" for s in p.closed) and len(p.closed) == 4


def test_vhf_and_uhf():
    two = bp.plan("2 m", "technician")
    assert (bp.mhz(two.open[0].lo), bp.mhz(two.open[0].hi), two.open[0].label, two.open[0].allowed) == \
        ("144.000", "144.100", "CW", bp.CW_ONLY)
    simplex = next(s for s in two.open if s.lo <= hz(146.52) <= s.hi)
    assert simplex.label == "FM SIMPLEX" and "146.520" in simplex.note
    assert (hz(146.52), "FM simplex calling") in two.spots and (hz(144.39), "APRS (from memory)") in two.spots
    assert bp.plan("2 m", "novice").open == () and bp.plan("70 cm", "novice").open == ()
    assert bp.plan("1.25 m", "novice").open and "25 W" in bp.plan("1.25 m", "novice").notes[-1]
    six = rows("6 m", "technician")
    assert six[0] == ("50.000", "50.100", "CW") and ("50.300", "50.600", "ALL MODES") in six
    sats = next(s for s in bp.plan("70 cm", "general").open if s.label == "SATELLITES")
    assert (sats.lo, sats.hi) == (hz(435.0), hz(438.0))


@pytest.mark.parametrize("licence", bp.CLASSES + ("",))
def test_every_band_is_covered_once_and_only_once(licence):
    for band in bp.BANDS:
        p = bp.plan(band, licence)
        pieces = sorted(p.open + p.closed, key=lambda s: s.lo)
        assert pieces[0].lo == band.lo and pieces[-1].hi == band.hi, band.name
        assert all(a.hi == b.lo for a, b in zip(pieces, pieces[1:])), band.name
        assert all(s.lo < s.hi for s in pieces)
        assert all(any(s.lo <= f <= s.hi for s in p.open) for f, _ in p.spots)
        for s in p.open:
            assert s.kind in bp.KIND_NAMES and s.allowed in (bp.CW_ONLY, bp.DATA, bp.PHONE, bp.ALL)
        for s in p.closed:
            assert licence not in s.owners


def test_a_class_never_gets_less_than_the_one_below_it():
    def width(band, licence):
        return sum(s.hi - s.lo for s in bp.plan(band, licence).open)

    for band in bp.BANDS:
        w = [width(band, c) for c in bp.CLASSES]
        assert w == sorted(w), (band.name, w)
        assert w[-1] == sum(hz(hi) - hz(lo) for lo, hi, _ in band.rules["extra"])


def test_no_licence_set_shows_everything_and_helpers():
    assert bp.plan("20 m", "").licence == "extra" and bp.plan("20 m", "nonsense").open == bp.plan("20 m", "extra").open
    assert bp.band_of(14_074_000).name == "20 m" and bp.band_of(27_000_000) is None
    assert bp.mhz(hz(14.07)) == "14.070" and bp.mhz(hz(5.3305)) == "5.3305" and bp.mhz(hz(146.52)) == "146.520"
    assert [b.name for b in bp.BANDS] == ["160 m", "80 m", "60 m", "40 m", "30 m", "20 m", "17 m", "15 m", "12 m",
                                          "10 m", "6 m", "2 m", "1.25 m", "70 cm"]
