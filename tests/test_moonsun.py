"""The Sun and the Moon (hertzmes/moonsun.py): Meeus' own worked examples, positions from JPL's Horizons
system and rise and set times from the US Naval Observatory for a made-up place (40 N, 75 W; both
fetched on 2026-12-08), and the Moon and the Sun handed to the satellite code in place of orbital
elements."""

import math
from datetime import datetime, timedelta, timezone

import pytest

from hertzmes import moonsun, sat
from hertzmes.moonsun import MOON, SUN

PLACE = sat.Observer(40.0, -75.0, 0.0)


def utc(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)


def apart(az1, el1, az2, el2) -> float:
    """Degrees between two directions in the sky."""
    a1, e1, a2, e2 = (math.radians(v) for v in (az1, el1, az2, el2))
    return math.degrees(math.acos(min(1.0, math.sin(e1) * math.sin(e2) + math.cos(e1) * math.cos(e2) * math.cos(a1 - a2))))


# ---- Meeus' worked examples ------------------------------------------------------------------------------

def test_moon_is_meeus_example_47a():
    t = (2448724.5 - 2451545.0) / 36525.0                  # 1992 April 12, 0h dynamical time
    lp, sl, sb, sr = moonsun.moon_sums(t)
    assert lp % 360 == pytest.approx(134.290182, abs=1e-6)
    assert (round(sl), round(sb), round(sr)) == (-1127527, -3229126, -16590875)        # the book's three sums, to the unit
    lon, lat, dist = moonsun.moon(t)
    assert lon == pytest.approx(133.162655, abs=1e-6) and lat == pytest.approx(-3.229126, abs=1e-6)
    assert dist == pytest.approx(368409.7, abs=0.05)
    ra, dec, _ = moonsun.moon_place(t)                     # the book uses the long nutation series: 0.1" apart
    assert ra == pytest.approx(134.688470, abs=5e-5) and dec == pytest.approx(13.768368, abs=2e-5)
    assert len(moonsun._MOON_LR) == 60 and len(moonsun._MOON_B) == 60


def test_sun_is_meeus_example_25a():
    t = (2448908.5 - 2451545.0) / 36525.0                  # 1992 October 13, 0h dynamical time
    lon, eps, r = moonsun.sun(t)
    assert lon == pytest.approx(199.90895, abs=1e-5) and eps == pytest.approx(23.43999, abs=1e-5)
    assert r == pytest.approx(0.99766, abs=1e-5)
    ra, dec, km = moonsun.sun_place(t)
    assert ra == pytest.approx(198.38083, abs=1e-5) and dec == pytest.approx(-7.78507, abs=1e-5)
    assert km == pytest.approx(0.99766 * moonsun.AU_KM, rel=1e-5)


def test_sidereal_time_and_nutation_are_meeus_examples():
    # example 12.a: 1987 April 10, 0h UT: 13h 10m 46.3668s
    assert moonsun.sidereal(2446895.5) / 15 == pytest.approx(13 + 10 / 60 + 46.3668 / 3600, abs=1e-7)
    # example 22.a: 1987 April 10, 0h TD: -3.788" and +9.443"; the short series is good to half a second of arc
    dpsi, deps = moonsun.nutation((2446895.5 - 2451545.0) / 36525.0)
    assert dpsi * 3600 == pytest.approx(-3.788, abs=0.5) and deps * 3600 == pytest.approx(9.443, abs=0.1)
    assert moonsun.mean_obliquity((2446895.5 - 2451545.0) / 36525.0) == pytest.approx(23 + 26 / 60 + 27.407 / 3600, abs=1e-6)


# ---- against JPL Horizons, for an observer on the ground -------------------------------------------------
# azimuth, elevation (no air), distance in km and its rate in km/s from 40 N 75 W at sea level
JPL_MOON = (("2026-12-08 00:00", 266.841147, -39.588580, 406893.03655, 0.2891670),
            ("2026-12-08 14:00", 146.351991, 13.934535, 402365.18401, -0.1633439),
            ("2026-12-08 21:00", 233.362828, -0.936156, 404483.75555, 0.2946405),
            ("2026-12-11 19:00", 178.813980, 24.458663, 403640.05590, -0.0141548),
            ("2026-12-15 14:00", 78.973385, -26.967494, 400927.65836, -0.3539283),
            ("2026-12-19 09:00", 306.196838, -19.095891, 378972.40136, 0.1834271),
            ("2026-12-23 04:00", 178.364165, 77.267414, 351860.88901, -0.0297864),
            ("2026-12-26 23:00", 47.578378, -19.588937, 365105.29575, -0.1802405),
            ("2026-12-30 18:00", 276.275817, -18.953636, 386720.66224, 0.3959015),
            ("2027-01-03 13:00", 170.512771, 24.322416, 398792.10056, -0.0154854))
JPL_SUN = (("2026-12-08 00:00", 262.169957, -27.106187, 147384093.35),
           ("2026-12-11 19:00", 211.015354, 20.389966, 147307924.67),
           ("2026-12-15 14:00", 138.912807, 14.704354, 147245304.63),
           ("2026-12-19 09:00", 91.154735, -36.796430, 147196981.83),
           ("2026-12-23 04:00", 318.739970, -69.293353, 147157224.81),
           ("2026-12-26 23:00", 251.601262, -14.614520, 147124806.90),
           ("2026-12-30 18:00", 194.620452, 25.465881, 147105666.55),
           ("2027-01-03 13:00", 125.862499, 5.280052, 147104056.87))


@pytest.mark.parametrize("when,az,el,km,rate", JPL_MOON)
def test_moon_from_the_ground_agrees_with_jpl(when, az, el, km, rate):
    lk = MOON.look(PLACE, utc(when))
    assert apart(lk.az, lk.el, az, el) < 0.005             # measured over a month: 0.0023 degree at worst
    assert lk.range_km == pytest.approx(km, abs=60)        # ... 40 km
    assert lk.range_rate == pytest.approx(rate, abs=0.0004)        # ... 0.00014 km/s: about 1 Hz of echo at 1296 MHz


@pytest.mark.parametrize("when,az,el,km", JPL_SUN)
def test_sun_from_the_ground_agrees_with_jpl(when, az, el, km):
    lk = SUN.look(PLACE, utc(when))
    assert apart(lk.az, lk.el, az, el) < 0.008             # measured over a month: 0.0038 degree at worst
    assert lk.range_km == pytest.approx(km, rel=1e-4)


def test_the_observers_place_on_the_earth_moves_the_moon_by_up_to_a_degree():
    """On the horizon the Moon stands nearly a degree lower than it would from the Earth's centre;
    overhead it is where it would be, only nearer."""
    when = utc("2026-12-08 21:00")                         # JPL: 0.94 degrees below this observer's horizon
    t = moonsun.centuries(when)
    ra, dec, dist = moonsun.moon_place(t)
    hour = math.radians(moonsun.sidereal(moonsun.julian_day(when)) + PLACE.lon - ra)
    lat, d = math.radians(PLACE.lat), math.radians(dec)
    centre_el = math.degrees(math.asin(math.sin(lat) * math.sin(d) + math.cos(lat) * math.cos(d) * math.cos(hour)))
    lk = MOON.look(PLACE, when)
    assert 0.85 < centre_el - lk.el < 1.0, (centre_el, lk.el)
    assert lk.range_km > dist - 200                        # on the horizon it is no nearer than the Earth's centre is
    high = MOON.look(PLACE, utc("2026-12-23 04:00"))       # 77 degrees up
    assert moonsun.moon(moonsun.centuries(utc("2026-12-23 04:00")))[2] - high.range_km > 6000


# ---- rises and sets ----------------------------------------------------------------------------------------
# US Naval Observatory, "Sun and Moon data for one day", 40 N 75 W, times in UTC to the minute
USNO = (("2026-12-10", SUN, "12:11", "21:35"), ("2026-12-10", MOON, "13:48", "22:45"),
        ("2026-12-21", SUN, "12:18", "21:38"), ("2026-12-21", MOON, "19:07", "09:37"),
        ("2027-01-03", SUN, "12:22", "21:47"), ("2027-01-03", MOON, "08:57", "18:16"))


@pytest.mark.parametrize("day,body,rise,set_", USNO)
def test_rises_and_sets_agree_with_the_almanac(day, body, rise, set_):
    start = utc(day + " 00:00")
    horizon = moonsun.ALMANAC_SUN if body is SUN else moonsun.ALMANAC_MOON
    found = moonsun.rises_sets(body, PLACE, start, 24, horizon)
    assert sorted(e.rise for e in found) == [False, True]
    for e in found:
        printed = utc(f"{day} {rise if e.rise else set_}")
        assert abs((e.when - printed).total_seconds()) <= 45, (e, printed)      # measured: 30 s at worst (they round)
    # the SAT page counts the middle of the disc on the true horizon, as for a satellite: some minutes inside those
    true = moonsun.rises_sets(body, PLACE, start, 24)
    for e, a in zip(true, found):
        late = (e.when - a.when).total_seconds() * (1 if e.rise else -1)
        assert 240 < late < 420, late
    up = next(e for e in found if e.rise)
    assert 50 < up.az < 130                                # it comes up in the east


# ---- in place of a satellite's orbital elements ----------------------------------------------------------------

def test_the_satellite_code_takes_the_moon_and_the_sun():
    start = utc("2026-12-12 00:00")
    for body in (MOON, SUN):
        passes = sat.next_passes(body, PLACE, start=start, hours=72, min_el=5, limit=3)
        assert passes == body.passes(PLACE, start) and len(passes) == 3
        for p in passes:
            assert timedelta(hours=7) < p.los - p.aos < timedelta(hours=16)      # hours, not a satellite's minutes
            assert p.aos < p.tca < p.los and 20 < p.max_el < 60 and 40 < p.aos_az < 140 and 220 < p.los_az < 320
            assert abs(sat.look(body, PLACE, p.aos).el) < 0.01 and abs(sat.look(body, PLACE, p.los).el) < 0.01
            assert sat.look(body, PLACE, p.tca).el == pytest.approx(p.max_el, abs=0.01)
        assert sat.elements_age_days(body) == 0.0            # nothing to go stale
    # the same crossings as the module's own search
    mine = [e.when for e in moonsun.rises_sets(MOON, PLACE, start, 100)]
    for p in MOON.passes(PLACE, start):
        for t in (p.aos, p.los):
            assert t == start or min(abs((t - m).total_seconds()) for m in mine) < 1.0
    # still up when the three days end: followed until it really sets, not cut off at the end of the search
    assert passes == sat.next_passes(SUN, PLACE, start=start, hours=72) and MOON.passes(PLACE, start)[2].los > start + timedelta(hours=72)
    # up when the search begins: that pass starts "now"
    up = utc("2026-12-12 20:00")
    assert MOON.look(PLACE, up).el > 5 and MOON.passes(PLACE, up)[0].aos == up
    assert set(moonsun.BODIES) == {"MOON", "SUN"} and list(moonsun.BODIES)[0] == "MOON"
    assert moonsun.is_body(MOON) and not moonsun.is_body(object())


def test_a_satellite_is_worked_out_exactly_as_before():
    from tests.test_sat import ISS_TLE

    so50 = sat.parse_tle(ISS_TLE)["SO-50"]
    start = datetime(2024, 1, 2, tzinfo=timezone.utc)
    passes = sat.next_passes(so50, PLACE, start=start, hours=24)
    assert passes and all(p.los - p.aos < timedelta(minutes=25) for p in passes)
    assert not hasattr(so50, "azel") and not hasattr(so50, "pass_step_s")
    assert -1 < sat.elements_age_days(so50, start) < 2


def test_the_midnight_sun_and_the_polar_night():
    north = sat.Observer(80.0, 20.0)
    summer = utc("2026-06-10 00:00")
    always = SUN.passes(north, summer)
    assert len(always) == 1 and always[0].aos == summer and always[0].los == summer + timedelta(hours=72 + 25)
    assert 25 < always[0].max_el < 35
    assert SUN.passes(north, utc("2026-12-10 00:00")) == []
    assert moonsun.rises_sets(SUN, north, summer, 72) == []


# ---- moonbounce ---------------------------------------------------------------------------------------------

def test_echo_delay_shift_and_path():
    assert moonsun.echo_delay(384_400.0) == pytest.approx(2.564, abs=0.001)
    lk = MOON.look(PLACE, utc("2026-12-08 14:00"))             # rising: coming towards us at 163 m/s
    one_way = lk.doppler(1_296_100_000)
    assert moonsun.echo_doppler(1_296_100_000, lk.range_rate) == pytest.approx(2 * one_way)
    assert moonsun.echo_doppler(1_296_100_000, lk.range_rate) == pytest.approx(1412, abs=5)
    assert moonsun.echo_doppler(144_100_000, 0.2946405) == pytest.approx(-283.2, abs=0.2)       # setting: lower
    assert moonsun.path_db(moonsun.MOON_BEST_KM) == 0.0
    assert moonsun.path_db(2 * moonsun.MOON_BEST_KM) == pytest.approx(12.04, abs=0.01)   # twice as far: a sixteenth
    assert 2.0 < moonsun.path_db(moonsun.MOON_FARTHEST_KM) < 2.7


def test_the_path_is_never_better_than_at_its_closest():
    """Four years, every three hours, from the ground: the distance stays inside the limits the page's
    "dB worse" is counted from."""
    t, low, high = utc("2025-01-01 00:00"), 1e9, 0.0
    for _ in range(4 * 365 * 8):
        km = MOON.azel(PLACE, t)[2]
        low, high = min(low, km), max(high, km)
        t += timedelta(hours=3)
    assert moonsun.MOON_BEST_KM < low < 352_500 and 411_000 < high < moonsun.MOON_FARTHEST_KM + 6400
    assert moonsun.path_db(low) >= 0 and moonsun.path_db(high) < 3.0


def test_the_moons_line_on_the_sat_page():
    lk = sat.Look(146.4, 13.9, 402_365.2, -0.1633439)
    with_freq = moonsun.moon_line(lk, 144_100_000)
    assert with_freq == ("402,365 km: own echo after 2.68 s, +157 Hz. Path 2.4 dB worse than at its closest.")
    none = moonsun.moon_line(lk)
    assert "Hz" not in none and "set MY FREQUENCIES" in none and "2.68 s" in none
    assert MOON.tunable and not SUN.tunable and "mirror" in MOON.about and "noise" in SUN.about
