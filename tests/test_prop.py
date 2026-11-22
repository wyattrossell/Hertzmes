import math
import time
import calendar

import pytest

from hertzmes import prop

# The example in the README of David Mills's minimuf 3.5 program: 5 March, solar flux 90,
# 100 W, University of Delaware to WWV Fort Collins. Columns: UTC hour, path MUF, sun
# elevation at the midpoint, then for 2.5 / 5 / 10 / 15 / 20 MHz the signal in dB over the
# receiver sensitivity with day-night letter, hops and flag ("" = no path).
REFERENCE = """
 0 18.8  -4  34j2m  34j2   33j2   30j2m  -
 1 15.0 -15  36x2   36x2   33x2m  -      -
 2 12.7 -26  36n2   36n2   33n2m  -      -
 3 11.8 -36  36n2   36n2   33n2m  -      -
 4 11.1 -45  36n2   36n2   -      -      -
 5 10.5 -52  36n2   36n2   -      -      -
 6 10.0 -55  36n2   36n2   -      -      -
 7  9.6 -52  36n2   36n2   -      -      -
 8  9.3 -46  36n2   36n2   -      -      -
 9  9.0 -37  36n2   36n2   -      -      -
10  8.8 -26  36n2   36n2   -      -      -
11  8.7 -15  36x2   36x2   -      -      -
12 15.5  -4  34j2m  35j2   33j2   -      -
13 19.0   7  22j2   29j2m  31j2   29j2   -
14 21.0  18   3j2   19j2   27j2   28j2   -
15 22.3  28  -      10j2   24j2   26j2   -
16 23.2  36  -       3j2   21j2   25j2   -
17 23.8  41  -      -2j2s  19j2   24j2   24j2
18 24.0  43  -      -3j2s  19j2   23j2   24j2
19 24.0  41  -      -2j2s  19j2   24j2   24j2
20 23.7  36  -       3j2   21j2   25j2   25j2
21 23.2  28  -      10j2   24j2   26j2   -
22 22.2  18   3j2   19j2   27j2   28j2   -
23 20.9   8  22j2   28j2m  31j2   29j2   -
"""
FREQS = (2.5, 5.0, 10.0, 15.0, 20.0)
UDEL, WWV = (39.68005, -75.75085), (40.6803, -105.0408)


def describe(mode):
    if mode is None:
        return "-"
    flag = "s" if mode.margin < 0 else ("m" if mode.multipath else "")
    return f"{mode.margin:.0f}{mode.light}{mode.hops}{flag}"


def test_matches_the_reference_program():
    path = prop.Path(*UDEL, *WWV)
    assert round(path.km) == 2479 and path.hop == 2
    assert round(math.degrees(path.b1)) == 282 and round(math.degrees(path.b2)) == 83
    assert round(prop.spots(90)) == 36
    worst = 0.0
    for line in REFERENCE.strip().splitlines():
        w = line.split()
        hour, muf, sun, want = int(w[0]), float(w[1]), int(w[2]), w[3:]
        got = path.predict(90, 3, 5, hour, 100, FREQS)
        assert got.muf == pytest.approx(muf, abs=0.051), hour
        assert got.sun == pytest.approx(sun, abs=0.6), hour
        for freq, expect in zip(FREQS, want):
            mine = describe(got.modes[freq])
            # The reference marks multipath ("m") from signal levels left over from the
            # previous frequency when a higher-hop path is closed at this one; this port
            # only compares paths that exist. So "m" may be missing here, never added.
            assert not (mine.endswith("m") and not expect.endswith("m")), (hour, freq, mine, expect)
            mine, expect = mine.rstrip("m"), expect.rstrip("m")
            if mine == expect:
                continue
            # a printed value may sit on a rounding boundary: allow 1 dB, nothing else
            assert expect != "-" and mine != "-", (hour, freq, mine, expect)
            num = lambda s: int(s.rstrip("s")[:-2])
            assert abs(num(mine) - num(expect)) <= 1 and mine.lstrip("-0123456789") == expect.lstrip("-0123456789"), \
                (hour, freq, mine, expect)
            worst += 1
    assert worst <= 3                                                 # of 120 cells


def test_model_behaves_sensibly():
    path = prop.Path(*UDEL, 51.5, -0.1)                               # east coast to London, 3 hops
    assert 5500 < path.km < 5800 and path.hop >= 2
    quiet = [h.muf for h in path.day(70, 6, 21, 100, [14.1])]
    active = [h.muf for h in path.day(200, 6, 21, 100, [14.1])]
    assert all(a > q for a, q in zip(active, quiet))                  # more sunspots, higher MUF
    assert max(quiet) > 1.3 * min(quiet)                              # a daily swing
    lo, hi = path.predict(150, 3, 21, 15, 5, [14.1]), path.predict(150, 3, 21, 15, 1500, [14.1])
    assert hi.modes[14.1].margin - lo.modes[14.1].margin == pytest.approx(10 * math.log10(300), abs=0.01)
    # 80 m across the Atlantic at local noon is absorbed; at night it is not
    noon, night = path.predict(150, 3, 21, 15, 100, [3.6]).modes[3.6], path.predict(150, 3, 21, 3, 100, [3.6]).modes[3.6]
    assert night is not None and (noon is None or noon.margin < night.margin - 20)
    assert prop.grade(None) == "closed" and prop.grade(prop.Mode(25, 2, "j")) == "good"
    assert prop.grade(prop.Mode(5, 2, "j")) == "fair" and prop.grade(prop.Mode(-4, 2, "j")) == "weak"


def test_every_path_on_earth_gives_finite_numbers():
    places = [(-89.0, 0.0), (89.0, 100.0), (0.0, 0.0), (0.0, 179.9), (0.0, -179.9), (45.0, 90.0),
              (-33.9, 151.2), (35.7, 139.7), (64.1, -21.9), (-54.8, -68.3), (1.3, 103.8)]
    for a in places:
        for b in places:
            try:
                path = prop.Path(*a, *b)
            except ValueError:
                continue                                              # same place, or exact antipodes
            for month, hour in ((1, 0), (6, 12), (9, 18), (12, 6)):
                h = path.predict(120, month, 15, hour, 100, [f for _, f in prop.HF_BANDS])
                assert math.isfinite(h.muf) and 1.0 < h.muf < 100.0, (a, b, month, hour, h.muf)
                assert all(m is None or math.isfinite(m.margin) for m in h.modes.values())
    with pytest.raises(ValueError):
        prop.Path(40.0, -75.0, 40.1, -75.1)
    with pytest.raises(ValueError):
        prop.Path(40.0, -75.0, -40.0, 105.0)


def test_long_path():
    short, long = prop.Path(*UDEL, *WWV), prop.Path(*UDEL, *WWV, long_path=True)
    assert long.km == pytest.approx(2 * math.pi * prop.R_EARTH - short.km) and long.hop > short.hop
    assert math.degrees(long.b1) == pytest.approx((math.degrees(short.b1) + 180) % 360)
    assert round(math.degrees(long.b1)) == 102 and round(math.degrees(long.b2)) == 263
    # the building blocks: a bearing, and walking along it, in the model's west-positive radians
    r = math.radians
    b = prop._bearing(r(UDEL[0]), -r(UDEL[1]), r(WWV[0]), -r(WWV[1]))
    assert b % (2 * math.pi) == pytest.approx(short.b1, abs=1e-9)
    lat, lon = prop._along(r(UDEL[0]), -r(UDEL[1]), b, short.d)
    assert (math.degrees(lat), -math.degrees(lon)) == pytest.approx(WWV, abs=1e-6)
    lat, lon = prop._along(r(UDEL[0]), -r(UDEL[1]), b + math.pi, long.d)       # the other way round arrives too
    assert math.degrees(lat) == pytest.approx(WWV[0], abs=1e-6)
    assert (-math.degrees(lon) - WWV[1]) % 360 == pytest.approx(0, abs=1e-6) or \
        (-math.degrees(lon) - WWV[1]) % 360 == pytest.approx(360, abs=1e-6)
    # the sun angle along the path: the long-path arithmetic agrees with the reference's on a short path
    for a, z in ((UDEL, WWV), (UDEL, (51.5, -0.1)), ((-33.9, 151.2), (35.7, 139.7)), ((64.1, -21.9), (-54.8, -68.3))):
        p = prop.Path(*a, *z)
        for frac in (0.1, 0.5, 0.9):
            for lats, lons in ((0.2, 1.0), (-0.4, 4.0)):
                want = p._zenith(p.d * frac, lats, lons)
                p.long = True
                got = p._zenith(p.d * frac, lats, lons)
                p.long = False
                assert got == pytest.approx(want, abs=1e-7), (a, z, frac)
    # the middle of the long path is opposite the middle of the short one: the sun there is mirrored
    for hour in (0, 7, 15):
        s, l = short.predict(120, 3, 5, hour, 100, [14.1]), long.predict(120, 3, 5, hour, 100, [14.1])
        assert l.sun == pytest.approx(-s.sun, abs=1e-6)
        assert 1.0 < l.muf < 100.0
    # going the long way costs signal: more hops, more distance
    day_s = short.day(150, 3, 21, 100, [14.1])
    day_l = long.day(150, 3, 21, 100, [14.1])
    best = lambda day: max((h.modes[14.1].margin for h in day if h.modes[14.1]), default=None)
    assert best(day_s) is not None and (best(day_l) is None or best(day_l) < best(day_s) - 20)
    assert all(h.modes[14.1] is None or h.modes[14.1].hops >= long.hop for h in day_l)
    # every pair of places, the long way
    places = [(-89.0, 0.0), (89.0, 100.0), (0.0, 0.0), (0.0, 179.9), (45.0, 90.0), (-33.9, 151.2), (35.7, 139.7),
              (64.1, -21.9), (-54.8, -68.3), (1.3, 103.8)]
    for a in places:
        for z in places:
            try:
                p = prop.Path(*a, *z, long_path=True)
            except ValueError:
                continue
            assert p.km > math.pi * prop.R_EARTH
            for month, hour in ((1, 0), (6, 12), (12, 6)):
                h = p.predict(120, month, 15, hour, 100, [f for _, f in prop.HF_BANDS])
                assert math.isfinite(h.muf) and 1.0 < h.muf < 100.0, (a, z, month, hour, h.muf)
                assert all(m is None or math.isfinite(m.margin) for m in h.modes.values())
    # drawing it: same ends, through the point opposite the short path's middle
    pts = prop.great_circle(*UDEL, *WWV, 64, long_path=True)
    mid_short = prop.great_circle(*UDEL, *WWV, 64)[32]
    assert pts[0] == pytest.approx(UDEL) and pts[-1] == pytest.approx(WWV)
    assert pts[32][0] == pytest.approx(-mid_short[0]) and abs(abs(pts[32][1] - mid_short[1]) - 180) < 1e-6


def ts(y, mo, d, h=0, mi=0):
    return calendar.timegm((y, mo, d, h, mi, 0))


def test_sun_position():
    lat, lon = prop.subsolar(ts(2026, 3, 20, 12))                     # near the March equinox
    assert abs(lat) < 0.6 and abs(lon - 1.9) < 0.5                    # sun slow by ~7.5 min: 1.9 deg east
    lat, lon = prop.subsolar(ts(2026, 6, 21, 12))
    assert lat == pytest.approx(23.44, abs=0.05) and abs(lon - 0.45) < 0.4
    lat, lon = prop.subsolar(ts(2026, 12, 21, 0))
    assert lat == pytest.approx(-23.44, abs=0.05) and abs(abs(lon) - 180) < 1.0
    lat, lon = prop.subsolar(ts(2026, 11, 3, 18))                     # equation of time +16.4 min
    assert lon == pytest.approx(-90 - 4.1, abs=0.3)
    assert prop.sun_elevation(lat, lon, ts(2026, 11, 3, 18)) == pytest.approx(90, abs=0.01)
    # London, 21 June 2026: sunrise 03:43 UTC, sunset 20:21 UTC
    rise, sset = prop.sun_times(51.5, -0.13, ts(2026, 6, 21, 12))
    assert rise == pytest.approx(3 + 43 / 60, abs=0.06) and sset == pytest.approx(20 + 21 / 60, abs=0.06)
    assert prop.sun_times(78.2, 15.6, ts(2026, 6, 21)) == (None, None)        # Svalbard: midnight sun
    # the day/night line is where the sun sits on the horizon
    line, night_north = prop.terminator(ts(2026, 12, 21, 12))
    assert night_north and len(line) == 181
    assert all(abs(prop.sun_elevation(la, lo, ts(2026, 12, 21, 12))) < 0.01 for lo, la in line[::10])


def test_great_circle_and_bearings():
    km, bearing = prop.distance_bearing(*UDEL, *WWV)
    assert km == pytest.approx(2479, abs=2) and bearing == pytest.approx(282, abs=0.6)
    km, bearing = prop.distance_bearing(0, 0, 0, 90)
    assert km == pytest.approx(math.pi / 2 * prop.R_EARTH) and bearing == pytest.approx(90)
    pts = prop.great_circle(40, -75, 35.7, 139.7, 32)                 # New York area to Tokyo goes over the Arctic
    assert pts[0] == pytest.approx((40, -75)) and pts[-1] == pytest.approx((35.7, 139.7))
    assert max(p[0] for p in pts) > 65


def test_heard_log():
    log = prop.HeardLog()
    now = 1_800_000_000.0
    log.add("K1ABC", "FN42", -7, 14_074_000, "FT8", now - 100)
    log.add("K1ABC", "FN42", -3, 14_074_000, "FT8", now - 10)          # same station, same band: replaced
    log.add("<JA1XYZ>", "PM95", -18, 14_074_000, "FT8", now - 20)
    log.add("G4AAA", "IO91", -12, 7_074_000, "FT8", now - 5000)
    log.add("W1AW", "RR73", 0, 14_074_000, "FT8", now - 15)            # not a locator: heard, but not placed
    log.add("W1AW", "", 0, 14_074_000, "FT8", now - 15)
    log.add("W1AW", "ZZ99", 0, 14_074_000, "FT8", now - 15)
    assert sorted(s.call for s in log.recent(now)) == ["JA1XYZ", "K1ABC"]         # what the maps draw
    assert sorted(s.call for s in log.recent(now, located=False)) == ["JA1XYZ", "K1ABC", "W1AW"]
    assert [s.snr for s in log.recent(now) if s.call == "K1ABC"] == [-3]
    assert [s.call for s in log.recent(now, 7200, "40m")] == ["G4AAA"]
    log.prune(now + 6 * 3600 - 12)
    assert [s.call for s in log.spots.values()] == ["K1ABC"]


# ---- solar numbers ------------------------------------------------------------------------------
ALERT = """:Product: Geophysical Alert Message wwv.txt
:Issued: 2026 Nov 21 1810 UTC
# Prepared by the US Dept. of Commerce, NOAA, Space Weather Prediction Center
#
#          Geophysical Alert Message
#
Solar-terrestrial indices for 20 November follow.
Solar flux 103 and estimated planetary A-index 4.
The estimated planetary K-index at 1800 UTC on 21 November was 1.67.

No space weather storms were observed for the past 24 hours.
"""


def test_geophysical_alert_message():
    from hertzmes import spaceweather

    ind = spaceweather.parse_wwv(ALERT)                                  # a real message, as served by NOAA
    assert (ind.sfi, ind.a, ind.k) == (103, 4, 1.67)
    assert ind.issued == ts(2026, 11, 21, 18, 10)
    ind = spaceweather.parse_wwv("Solar flux 72 and estimated planetary A-index 12.")
    assert (ind.sfi, ind.a, ind.k, ind.issued) == (72, 12, None, 0)
    for bad in ("", "<html>maintenance</html>", "Solar flux 9999 and", "Solar flux and A-index 4"):
        with pytest.raises(ValueError):
            spaceweather.parse_wwv(bad)
    assert spaceweather.k_text(1.67) == "quiet" and "storm" in spaceweather.k_text(6) and spaceweather.k_text(None) == ""


def test_map_outline_is_present_and_sane():
    import json
    from pathlib import Path

    rings = json.loads((Path(prop.__file__).parent / "land110.json").read_text("utf-8"))["rings"]
    assert len(rings) > 100 and sum(len(r) for r in rings) // 2 > 4000
    for r in rings:
        assert len(r) % 2 == 0 and all(-180 <= x <= 180 for x in r[0::2]) and all(-90 <= y <= 90 for y in r[1::2])
