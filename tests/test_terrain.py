"""Terrain: squares of heights, a path's profile, sight lines over a curved earth, Fresnel
clearance and coverage, all on made-up ground. Nothing here touches the internet: the function
that fetches a square is always a stand-in."""

import gzip
import math
import urllib.error

import numpy as np
import pytest

from hertzmes import terrain
from hertzmes.terrain import SIDE, Terrain

ORIGIN = (37.5, -84.5)                               # the middle of square N37W085
EAST_M = 111_195.0 * math.cos(math.radians(37.5))    # metres in a degree of longitude there
NORTH_M = 111_195.0


def square(name: str, fn, side: int = SIDE) -> np.ndarray:
    """A square of heights made from fn(lats, lons)."""
    lat0, lon0 = terrain.tile_corner(name)
    lats = lat0 + 1 - np.arange(side) / (side - 1)
    lons = lon0 + np.arange(side) / (side - 1)
    return np.rint(fn(lats[:, None], lons[None, :]) + np.zeros((side, side))).astype(np.int16)


def hgt_gz(a: np.ndarray) -> bytes:
    """A square as the terrain store sends it."""
    return gzip.compress(a.astype(">i2").tobytes(), 1)


def flat(lats, lons):
    return 300.0


def ridge_country(lats, lons):
    """Flat ground at 300 m, a hill 200 m high at ORIGIN, and a ridge 150 m high running north
    and south 5 km east of it."""
    x, y = (lons - ORIGIN[1]) * EAST_M, (lats - ORIGIN[0]) * NORTH_M
    return 300.0 + 200.0 * np.exp(-(x ** 2 + y ** 2) / 400.0 ** 2) + 150.0 * np.exp(-((x - 5000.0) / 300.0) ** 2)


def east(metres: float, north: float = 0.0) -> tuple:
    return ORIGIN[0] + north / NORTH_M, ORIGIN[1] + metres / EAST_M


def held(tmp_path, fn, names=("N37W085",)) -> Terrain:
    t = Terrain(tmp_path / "terrain", fetch=lambda *a, **k: pytest.fail("the internet was asked"))
    for name in names:
        t.store(name, square(name, fn))
    return t


# ---- squares ------------------------------------------------------------------------------------------
def test_squares_are_named_after_their_south_west_corner():
    assert terrain.tile_name(37.129, -84.083) == "N37W085"
    assert terrain.tile_name(-0.5, 0.5) == "S01E000"
    assert terrain.tile_name(51.5, -0.1) == "N51W001"
    assert terrain.tile_name(-33.9, 151.2) == "S34E151"
    assert terrain.tile_corner("N37W085") == (37, -85) and terrain.tile_corner("S34E151") == (-34, 151)
    for wrong in ("N37W85", "X37W085", "N3aW085", "", "N37W085.hgt"):
        with pytest.raises(ValueError):
            terrain.tile_corner(wrong)


@pytest.mark.parametrize("km", [100, 200, 400])
def test_the_squares_for_a_radius_are_those_any_part_of_which_is_within_it(km):
    place = (37.129, -84.083)
    names = terrain.tiles_for(*place, km)
    assert names[0] == "N37W085" and len(names) == len(set(names))
    edge = np.linspace(0.0, 1.0, 41)
    for la in range(30, 45):
        for lo in range(-93, -76):
            lats = np.concatenate([la + edge, la + edge, np.full(41, la), np.full(41, la + 1.0)])
            lons = np.concatenate([np.full(41, lo), np.full(41, lo + 1.0), lo + edge, lo + edge])
            nearest = float(terrain._away(place, lats, lons)[0].min())
            name = terrain.tile_name(la + 0.5, lo + 0.5)
            if nearest < km * 1000.0 - 2000.0:
                assert name in names, (name, nearest)
            elif nearest > km * 1000.0 + 2000.0:
                assert name not in names, (name, nearest)


def test_how_many_squares_and_megabytes_a_radius_comes_to():
    counts = [len(terrain.tiles_for(37.129, -84.083, km)) for km in terrain.RADII_KM]
    assert counts[0] < counts[1] < counts[2] and 6 <= counts[0] <= 12 and 50 <= counts[2] <= 90, counts
    down, kept = terrain.estimate(counts[0])
    assert down == counts[0] * terrain.DOWNLOAD_MB and kept < down / 4


# ---- a square as it arrives, made three times coarser ---------------------------------------------------
def test_a_square_is_reduced_to_every_third_sample_each_the_mean_of_the_nine_round_it():
    rows, cols = np.indices((3601, 3601))
    ramp = (100 + rows // 7 + 2 * (cols // 5)).astype(np.int16)
    small = terrain.reduce(ramp.astype(">i2").tobytes())
    assert small.shape == (SIDE, SIDE) and small.dtype == np.int16
    for r, c in ((1, 1), (600, 17), (1199, 1199), (333, 1000)):
        assert small[r, c] == round(float(ramp[3 * r - 1:3 * r + 2, 3 * c - 1:3 * c + 2].mean()))
    assert small[0, 0] == ramp[0, 0] and small[-1, -1] == ramp[-1, -1]             # the corners as they came
    assert small[0, 10] == round(float(ramp[0, 29:32].mean()))                      # an edge: along itself only
    assert small[10, -1] == round(float(ramp[29:32, -1].mean()))


def test_a_spike_is_spread_and_a_sample_without_a_height_is_left_out():
    a = np.full((3601, 3601), 200, np.int16)
    a[300, 300] = 1100                               # one sample 900 m higher: a ninth of it is left
    a[600, 601] = terrain.VOID                       # a neighbour with no height: the other eight decide
    a[898:905, 898:905] = terrain.VOID               # no height anywhere round this one
    small = terrain.reduce(a.astype(">i2").tobytes())
    assert small[100, 100] == 300 and small[200, 200] == 200 and small[300, 300] == terrain.VOID


def test_two_reduced_squares_still_agree_where_they_meet():
    rng = np.random.default_rng(5)
    both = rng.integers(100, 900, (3601, 7201)).astype(np.int16)        # two squares side by side, sharing a column
    west, east_ = terrain.reduce(both[:, :3601].astype(">i2").tobytes()), terrain.reduce(both[:, 3600:].astype(">i2").tobytes())
    assert np.array_equal(west[:, -1], east_[:, 0])
    assert not np.array_equal(west[:, -2], east_[:, 1])


def test_a_square_already_at_three_arc_seconds_is_taken_as_it_is_and_anything_else_refused():
    a = square("N37W085", ridge_country)
    assert np.array_equal(terrain.reduce(a.astype(">i2").tobytes()), a)
    for wrong in (b"", b"<html>please log in</html>", bytes(2 * 1200 * 1200)):
        with pytest.raises(ValueError):
            terrain.reduce(wrong)


# ---- the store ------------------------------------------------------------------------------------------
def test_squares_are_kept_listed_counted_and_deleted(tmp_path):
    t = Terrain(tmp_path / "terrain")
    assert t.held() == [] and t.size_bytes() == 0 and "No terrain is held" in t.held_text()
    assert t.height(37.5, -84.5) is None
    t.store("N37W085", square("N37W085", ridge_country))
    t.store("N36W085", square("N36W085", flat))
    t.store("N37W084", None)                         # the store has no such square: sea
    (tmp_path / "terrain" / "notes.txt").write_text("not a square")
    assert t.held() == ["N36W085", "N37W084", "N37W085"]
    assert (tmp_path / "terrain" / "N37W085.hgt.gz").stat().st_size < 400_000       # compressed
    assert t.size_bytes() == sum(f.stat().st_size for f in (tmp_path / "terrain").iterdir() if f.name != "notes.txt")
    assert "3 squares of terrain held" in t.held_text() and "between 36°N and 38°N, 85°W and 83°W" in t.held_text()
    assert t.missing(["N37W085", "N38W085", "N37W084"]) == ["N38W085"]
    assert t.height(37.5, -83.5) == 0.0              # the sea square reads as sea level
    again = Terrain(tmp_path / "terrain")            # another start of the program finds them
    assert again.held() == t.held() and again.height(*ORIGIN) == pytest.approx(500.0, abs=1.0)
    assert t.delete(["N36W085"]) == 1 and t.height(36.5, -84.5) is None
    assert t.delete() == 2 and t.held() == [] and t.height(*ORIGIN) is None
    assert (tmp_path / "terrain" / "notes.txt").exists()
    with pytest.raises(ValueError):
        t.store("N37W085", np.zeros((100, 100)))


def test_the_sea_floor_and_samples_without_a_height_read_as_sea_level(tmp_path):
    a = np.full((SIDE, SIDE), -40, np.int16)
    a[:600, :] = terrain.VOID
    a[1000:, :] = 25
    t = Terrain(tmp_path)
    t.store("N30W050", a)
    assert t.height(30.9, -49.5) == 0.0 and t.height(30.4, -49.5) == 0.0 and t.height(30.05, -49.5) == 25.0


def test_a_damaged_file_is_as_good_as_none(tmp_path):
    t = held(tmp_path, flat)
    (tmp_path / "terrain" / "N36W085.hgt.gz").write_bytes(b"this is not gzip")
    assert t.height(36.5, -84.5) is None and t.height(37.5, -84.5) == 300.0


# ---- heights --------------------------------------------------------------------------------------------
def plane(lats, lons):
    return 1000.0 + 600.0 * (lats - 37.0) + 250.0 * (lons + 85.0)


def test_the_height_between_samples_is_bilinear(tmp_path):
    t = held(tmp_path, lambda la, lo: 100.0 * (np.rint((la - 37) * 1200) % 2) + 10.0 * (np.rint((lo + 85) * 1200) % 2))
    step = 1 / 1200
    at = lambda r, c: t.height(38 - r * step, -85 + c * step)          # noqa: E731
    near = lambda v: pytest.approx(v, abs=1e-5)                        # noqa: E731
    assert at(4, 6) == near(0.0) and at(5, 6) == near(100.0) and at(4, 7) == near(10.0) and at(5, 7) == near(110.0)
    assert at(4.5, 6) == near(50.0) and at(4, 6.25) == near(2.5)
    assert at(4.5, 6.5) == near(55.0) and at(4.75, 6.25) == near(77.5)
    many = t.heights(np.array([[38 - 4.5 * step, 50.0], [38 - 5 * step, 38 - 4 * step]]),
                     np.array([[-85 + 6 * step, 10.0], [-85 + 7 * step, -85 + 7 * step]]))
    assert many.shape == (2, 2) and many[0, 0] == near(50.0) and np.isnan(many[0, 1])
    assert many[1, 0] == near(110.0) and many[1, 1] == near(10.0)


def test_heights_run_smoothly_from_one_square_into_the_next(tmp_path):
    t = held(tmp_path, plane, ("N37W085", "N38W085", "N37W084"))
    for lat, lon in ((37.99996, -84.4321), (38.0, -84.4321), (38.00004, -84.4321),      # across the northern edge
                     (37.4321, -84.00003), (37.4321, -84.0), (37.4321, -83.99997),      # across the eastern edge
                     (37.99999, -84.00001), (38.00001, -84.3), (37.2, -83.2)):
        assert t.height(lat, lon) == pytest.approx(plane(lat, lon), abs=0.5), (lat, lon)
    assert t.height(38.5, -83.5) is None             # the square to the north-east is not held


def test_a_place_exactly_on_the_edge_is_found_in_whichever_square_is_held(tmp_path):
    t = held(tmp_path, plane)                        # only N37W085: its north and east edges belong, by name, to others
    assert t.height(38.0, -84.5) == pytest.approx(plane(38.0, -84.5), abs=0.5)
    assert t.height(37.5, -84.0) == pytest.approx(plane(37.5, -84.0), abs=0.5)
    assert t.height(38.0, -84.0) == pytest.approx(plane(38.0, -84.0), abs=0.5)
    assert t.height(38.0001, -84.5) is None and t.height(37.5, -83.9999) is None


# ---- a path ---------------------------------------------------------------------------------------------
def test_a_profile_runs_from_one_end_to_the_other_along_the_great_circle(tmp_path):
    t = held(tmp_path, ridge_country)
    a, b = east(-3000.0), east(9000.0)
    p = t.profile(a, b, 121)
    assert len(p.dist) == len(p.ground) == 121 and p.dist[0] == 0.0
    assert p.distance_m == pytest.approx(12_000.0, rel=0.002) and p.dist[-1] == p.distance_m
    assert (p.lats[0], p.lons[0]) == a and (p.lats[-1], p.lons[-1]) == b
    assert np.allclose(np.diff(p.dist), 100.0, rtol=0.003)
    assert p.ground[0] == pytest.approx(300.0, abs=1.0) and p.ground[30] == pytest.approx(500.0, abs=3.0)      # the hill
    assert p.ground[80] == pytest.approx(450.0, abs=6.0) and p.ground[60] == pytest.approx(300.0, abs=1.0)     # the ridge
    assert p.gaps() == [] and p.missing_m == 0.0
    assert 50 <= len(t.profile(a, b).dist) <= 4000 and len(t.profile(a, a).dist) >= 2
    far, bearing = terrain.distance_bearing((37.0, -85.0), (38.0, -85.0))
    assert far == pytest.approx(111_195.0, rel=1e-4) and bearing == pytest.approx(0.0)
    assert terrain.distance_bearing(ORIGIN, east(5000.0))[1] == pytest.approx(90.0, abs=0.05)


def test_a_profile_says_where_no_terrain_is_held(tmp_path):
    t = held(tmp_path, flat)                         # N37W085 only
    p = t.profile((37.5, -84.2), (37.5, -83.6), 61)  # runs out of it to the east
    assert np.isnan(p.ground[-1]) and not np.isnan(p.ground[0])
    (start, end), = p.gaps()
    assert start == pytest.approx(p.distance_m / 3, rel=0.06) and end == p.distance_m
    assert p.missing_m == pytest.approx(p.distance_m * 2 / 3, rel=0.06)
    t.store("N37W083", square("N37W083", flat))      # held again beyond a missing square: a gap in the middle
    p = t.profile((37.5, -84.2), (37.5, -82.8), 141)
    (start, end), = p.gaps()
    assert start == pytest.approx(p.distance_m / 7, rel=0.1) and end == pytest.approx(p.distance_m * 6 / 7, rel=0.02)


# ---- can one antenna see the other ----------------------------------------------------------------------
def test_a_ridge_between_two_stations_blocks_the_sight_line(tmp_path):
    t = held(tmp_path, ridge_country)
    a, b = east(2000.0), east(8000.0)                # either side of the ridge, clear of the hill
    s = t.line_of_sight(a, 10.0, b, 10.0, 146e6)
    assert s.state == "blocked" and s.clear is False and s.fresnel_clear is False and s.complete
    assert s.worst_at_m == pytest.approx(3000.0, abs=100.0)          # the ridge, 3 km from A
    assert s.worst_m == pytest.approx(-140.0, abs=6.0)               # 150 m of ridge less the 10 m masts
    assert terrain.distance_bearing(s.worst_place, east(5000.0))[0] < 120.0
    assert s.first_block_m == pytest.approx(2600.0, abs=250.0)       # the foot of it, on A's side
    assert "BLOCKED" in s.verdict() and "above the sight line" in s.verdict() and "from A" in s.verdict()
    assert "A to B 3.7 mi (6.0 km), toward 090°" in s.numbers() and "antenna 33 ft above it" in s.numbers()
    # antennas tall enough to look over it
    tall = t.line_of_sight(a, 170.0, b, 170.0, 146e6)
    assert tall.clear and tall.state in ("clear", "marginal") and tall.worst_m == pytest.approx(20.0, abs=6.0)
    # and with no ridge in the way: the same side of it
    near = t.line_of_sight(east(1500.0), 10.0, east(3500.0), 10.0, 10e9)
    assert near.state == "clear" and near.worst_m == pytest.approx(10.0, abs=1.5) and near.first_block_m is None


def test_the_hilltop_sees_over_the_ridge_only_far_beyond_it(tmp_path):
    t = held(tmp_path, ridge_country)
    # from the hill (200 m up, 10 m mast) the ridge 5 km off hides the ground for a long way behind it
    assert t.line_of_sight(ORIGIN, 10.0, east(8000.0), 2.0, 446e6).state == "blocked"
    assert t.line_of_sight(ORIGIN, 10.0, east(-8000.0), 2.0, 10e9).state == "clear"
    assert t.line_of_sight(ORIGIN, 10.0, east(5000.0), 2.0, 10e9).clear          # the crest itself


def test_the_curve_of_the_earth_blocks_a_long_flat_path(tmp_path):
    t = held(tmp_path, flat)
    a, b = (37.2, -84.9), (37.74, -84.9)             # 60 km of perfectly flat ground
    s = t.line_of_sight(a, 10.0, b, 10.0, 146e6)
    total = s.profile.distance_m
    bulge = total ** 2 / (8 * (4 / 3) * terrain.EARTH_M)             # the earth's hump half way: about 53 m
    assert total == pytest.approx(60_045.0, rel=0.002) and float(s.bulge.max()) == pytest.approx(bulge, rel=0.001)
    assert s.bulge[0] == 0.0 and s.bulge[-1] == pytest.approx(0.0, abs=1e-6)
    assert s.state == "blocked" and s.worst_m == pytest.approx(10.0 - bulge, abs=0.2)
    assert s.worst_at_m == pytest.approx(total / 2, rel=0.01)
    # a flat earth (k enormous) would not block it, the real earth (k = 1) blocks it more than 4/3 does
    level = t.line_of_sight(a, 10.0, b, 10.0, 146e6, k=1e9)
    assert level.clear and level.worst_m == pytest.approx(10.0, abs=0.01)
    assert t.line_of_sight(a, 10.0, b, 10.0, 146e6, k=1.0).worst_m == pytest.approx(10.0 - bulge * 4 / 3, abs=0.3)
    # masts higher than the hump clear it; one high and one low does too, only just
    assert t.line_of_sight(a, 60.0, b, 60.0, 146e6).clear
    high_low = t.line_of_sight(a, 215.0, b, 1.0, 146e6)
    assert high_low.clear and 0.0 <= high_low.worst_m < 3.0
    assert not t.line_of_sight(a, 150.0, b, 1.0, 146e6).clear        # its horizon is 50 km off, the other's 4 km


def test_sixty_percent_of_the_first_fresnel_zone(tmp_path):
    t = held(tmp_path, flat)
    a, b = (37.3, -84.9), (37.3 + 20_000.0 / NORTH_M, -84.9)         # 20 km, masts 30 m: the line clears by about 24 m
    vhf = t.line_of_sight(a, 30.0, b, 30.0, 146e6)
    total = vhf.profile.distance_m
    radius = math.sqrt(terrain.LIGHT / 146e6 * total / 4)            # the zone's radius half way: about 101 m
    assert float(vhf.fresnel.max()) == pytest.approx(radius, rel=0.001) and vhf.fresnel[0] == 0.0
    clearance = 30.0 - total ** 2 / (8 * (4 / 3) * terrain.EARTH_M)
    assert vhf.clear and vhf.worst_m == pytest.approx(clearance, abs=0.1)
    assert vhf.state == "marginal" and vhf.fresnel_clear is False    # 24 m is far short of 60 percent of 101 m
    assert vhf.fresnel_worst == pytest.approx(clearance / radius, rel=0.02)
    assert vhf.fresnel_need_m == pytest.approx(0.6 * radius, rel=0.02)
    assert "ONLY JUST: 6.2 mi (10.0 km) from A the line is 79 ft (24 m) above the ground" in vhf.verdict()
    assert "wants 199 ft (61 m) clear there" in vhf.verdict() and "146.000 MHz" in vhf.verdict()
    micro = t.line_of_sight(a, 30.0, b, 30.0, 10e9)                  # at 10 GHz the zone is 12 m: clear
    assert micro.state == "clear" and micro.fresnel_clear and micro.fresnel_worst > 0.6
    assert "CLEAR: the line clears the ground by 79 ft (24 m) at its closest, 6.2 mi (10.0 km) from A" in micro.verdict()
    assert "60 percent of the first Fresnel zone at 10000.000 MHz is clear" in micro.verdict()
    assert t.line_of_sight(a, 80.0, b, 80.0, 146e6).state == "clear"             # and high enough masts do it at VHF


def test_the_fresnel_zone_is_judged_over_the_middle_of_the_path_not_beside_the_antennas(tmp_path):
    t = held(tmp_path, flat)
    a, b = (37.3, -84.9), (37.3 + 3000.0 / NORTH_M, -84.9)          # 3 km: a 150 m tower and a hand-held at 1.5 m
    s = t.line_of_sight(a, 150.0, b, 1.5, 146e6)
    # sixty metres from the hand-held the line is 4 m up and the zone wants 6 m: judged there, never clear
    near_b = s.ray[-2] - s.profile.ground[-2] - s.bulge[-2]
    assert near_b < terrain.FRESNEL_SHARE * s.fresnel[-2]
    assert s.state == "clear" and s.fresnel_clear and s.worst_m == pytest.approx(near_b, abs=0.01)
    assert 0.1 * s.profile.distance_m <= s.fresnel_at_m <= 0.9 * s.profile.distance_m
    assert "CLEAR: nothing stands in the line (it is nearest the ground beside B's own antenna)" in s.verdict()
    # the sight line itself is judged all the way: a bank just in front of the hand-held still blocks
    bank = lambda la, lo: 300.0 + 20.0 * np.exp(-(((la - 37.3) * NORTH_M - 2900.0) / 150.0) ** 2)     # noqa: E731
    t.store("N37W085", square("N37W085", bank))
    assert t.line_of_sight(a, 150.0, b, 1.5, 146e6).state == "blocked"


def test_what_is_said_when_terrain_is_missing(tmp_path):
    t = held(tmp_path, flat)
    nothing = t.line_of_sight((37.5, -84.5), 10.0, (37.5, -83.5), 10.0, 146e6)   # B is in a square not held
    assert nothing.state == "unknown" and nothing.clear is None and nothing.ray is None
    assert "no terrain is held at B" in nothing.verdict() and "GET TERRAIN" in nothing.verdict()
    assert "B: ground height not held" in nothing.numbers()
    t.store("N37W083", square("N37W083", flat))      # both ends held, a whole square between them is not
    part = t.line_of_sight((37.5, -84.02), 300.0, (37.5, -82.98), 300.0, 146e6)
    assert part.state == "clear" and not part.complete
    assert "BUT NO TERRAIN IS HELD for" in part.verdict() and "may be wrong" in part.verdict()
    assert Terrain(tmp_path / "empty").line_of_sight((1.0, 1.0), 5.0, (1.1, 1.1), 5.0, 146e6).state == "unknown"


# ---- where a hilltop can see ----------------------------------------------------------------------------
def test_coverage_stops_behind_a_ridge(tmp_path):
    t = held(tmp_path, ridge_country)
    c = t.coverage(ORIGIN, 10.0, 15.0, 2.0)
    assert c.ground_m == pytest.approx(500.0, abs=1.0) and c.seen.shape == c.known.shape == (720, len(c.dists))
    assert c.known.all() and c.known_share == pytest.approx(1.0)
    assert c.at(*east(-8000.0)) is True and c.at(*east(0.0, 9000.0)) is True and c.at(*east(3000.0)) is True
    assert c.at(*east(5000.0)) is True               # the crest of the ridge
    for behind in (6500.0, 8000.0, 11_000.0, 14_000.0):
        assert c.at(*east(behind)) is False, behind  # its shadow: 5 km x 210 / 60 = out to 17 km
        assert c.at(*east(behind, 3000.0)) is False
    assert c.at(*ORIGIN) is True and c.at(*east(16_000.0)) is None       # beyond the radius
    share = c.share
    assert 0.6 < share < 0.75                        # all of the west half, and the east as far as the ridge
    assert c.furthest_m() == pytest.approx(15_000.0, abs=100.0)
    # every answer is the sight line's own answer
    for metres, north in ((7000.0, 500.0), (-6000.0, 2000.0), (4000.0, -7000.0), (9000.0, 9000.0), (5600.0, 0.0)):
        place = east(metres, north)
        assert c.at(*place) == t.line_of_sight(ORIGIN, 10.0, place, 2.0, 10e9, n=400).clear, (metres, north)
    # a station with its antenna high enough is seen over the ridge
    assert t.coverage(ORIGIN, 10.0, 15.0, 120.0).at(*east(8000.0)) is True
    grid = c.lookup(np.array([[ORIGIN[0]], [ORIGIN[0] + 0.5]]), np.array([[ORIGIN[1] - 0.05, ORIGIN[1] + 0.09]]))
    assert grid.tolist() == [[terrain.SEEN, terrain.HIDDEN], [terrain.OUTSIDE, terrain.OUTSIDE]]
    text = c.text()
    assert "FROM A (ground 1,640 ft (500 m), antenna 33 ft above it)" in text and "out to 9.3 mi (15.0 km)" in text
    assert "NO TERRAIN" not in text


def test_coverage_says_what_it_does_not_know(tmp_path):
    t = held(tmp_path, ridge_country)
    c = t.coverage(east(30_000.0), 10.0, 30.0, 2.0)              # 14 km from the square's east edge
    assert c.at(*east(20_000.0)) is not None and c.at(*east(50_000.0)) is None
    assert not c.known.all() and 0.3 < c.known_share < 0.8
    assert int(c.lookup(np.array([east(50_000.0)[0]]), np.array([east(50_000.0)[1]]))[0]) == terrain.UNKNOWN
    assert "NO TERRAIN IS HELD for" in c.text() and "hatched" in c.text()
    nowhere = t.coverage((40.5, -84.5), 10.0, 20.0, 2.0)
    assert nowhere.ground_m is None and not nowhere.seen.any() and nowhere.share is None
    assert "no terrain is held where A stands" in nowhere.text()


def test_coverage_for_thirty_miles_takes_a_moment_not_minutes(tmp_path):
    import time
    names = terrain.tiles_for(*ORIGIN, 50)
    t = held(tmp_path, ridge_country, names)
    t.height(*ORIGIN)
    started = time.perf_counter()
    c = t.coverage(ORIGIN, 10.0, 50.0, 2.0)
    took = time.perf_counter() - started
    assert c.known.all() and c.seen.size > 300_000 and took < 8.0, took          # a second or so, unloaded


# ---- fetching -------------------------------------------------------------------------------------------
def test_get_fetches_only_what_is_not_held_reduces_it_and_keeps_it(tmp_path):
    asked, told = [], []
    big = square("N37W085", ridge_country, side=3601)            # as the store sends them: one arc second

    def fetch(name, stop=None, part=None):
        asked.append(name)
        if name == "N36W085":
            return None                                          # the store has no such square
        if part:
            part(1000, 2000)
        return hgt_gz(big if name == "N37W085" else square(name, flat))

    t = Terrain(tmp_path / "terrain", fetch=fetch)
    t.store("N38W085", square("N38W085", flat))
    got = t.get(["N37W085", "N38W085", "N36W085", "N37W084"], lambda *a: told.append(a))
    assert asked == ["N37W085", "N36W085", "N37W084"]
    assert (got.new, got.sea, got.already, got.stopped, got.error) == (2, 1, 1, False, "")
    assert got.text() == "3 squares of terrain fetched (1 held already)."
    assert t.held() == ["N36W085", "N37W084", "N37W085", "N38W085"]
    assert told[0] == (0, 3, "N37W085", 0, 0) and (0, 3, "N37W085", 1000, 2000) in told and told[-1] == (3, 3, "", 0, 0)
    assert t.height(*ORIGIN) == pytest.approx(500.0, abs=2.0) and t.height(36.5, -84.5) == 0.0
    assert t.height(*east(5000.0)) == pytest.approx(450.0, abs=8.0)
    assert (tmp_path / "terrain" / "N37W085.hgt.gz").stat().st_size < 400_000
    assert len(gzip.decompress((tmp_path / "terrain" / "N37W085.hgt.gz").read_bytes())) == 2 * SIDE * SIDE
    asked.clear()
    assert t.get(["N37W085", "N36W085"]).text() == "No terrain fetched (2 held already)." and asked == []


def test_get_ends_at_the_first_failure_and_says_why_in_plain_words(tmp_path):
    def no_internet(name, stop=None, part=None):
        if name == "N37W084":
            raise urllib.error.URLError("getaddrinfo failed")
        return hgt_gz(square(name, flat))

    t = Terrain(tmp_path / "a", fetch=no_internet)
    got = t.get(["N37W085", "N37W084", "N37W083"])
    assert got.new == 1 and "N37W084: the internet could not be reached" in got.error
    assert "It ended early" in got.text() and t.held() == ["N37W085"]            # what came before is kept
    t = Terrain(tmp_path / "b", fetch=lambda name, stop=None, part=None: b"<html>Please log in to the hotel WiFi</html>")
    got = t.get(["N37W085"])
    assert got.new == 0 and "was not terrain data" in got.error and t.held() == []
    t = Terrain(tmp_path / "c", fetch=lambda name, stop=None, part=None: gzip.compress(b"short"))
    assert "was not terrain data" in t.get(["N37W085"]).error and t.held() == []
    assert "error 503" in terrain.why(urllib.error.HTTPError("u", 503, "busy", None, None))


def test_get_can_be_stopped_between_squares_and_in_the_middle_of_one(tmp_path):
    done = []

    def fetch(name, stop=None, part=None):
        if name == "N37W083" and stop is not None and stop():
            raise terrain.Stopped()
        done.append(name)
        return hgt_gz(square(name, flat))

    t = Terrain(tmp_path / "a", fetch=fetch)
    got = t.get(["N37W085", "N37W084", "N37W083"], stop=lambda: len(done) >= 1)
    assert got.stopped and got.new == 1 and not got.error and t.held() == ["N37W085"]
    assert "stopped at your word" in got.text()
    done.clear()
    t = Terrain(tmp_path / "b", fetch=fetch)
    flag = []
    got = t.get(["N37W083", "N37W085"], progress=lambda *a: flag.append(1) if a[2] == "N37W083" else None,
                stop=lambda: bool(flag) and not done)                    # pressed once the first one is on its way
    assert got.stopped and got.new == 0 and t.held() == []


def test_the_real_fetch_asks_for_the_square_by_name_and_nothing_else(monkeypatch):
    seen = {}

    class Reply:
        headers = {"Content-Length": "6"}

        def __init__(self):
            self.left = [b"abc", b"def", b""]

        def read(self, n):
            return self.left.pop(0)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(request, timeout=None):
        seen["url"], seen["headers"] = request.full_url, dict(request.header_items())
        if "N00E000" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)
        return Reply()

    monkeypatch.setattr(terrain.urllib.request, "urlopen", urlopen)
    parts = []
    assert terrain._fetch("N37W085", None, lambda got, size: parts.append((got, size))) == b"abcdef"
    assert seen["url"] == "https://s3.amazonaws.com/elevation-tiles-prod/skadi/N37/N37W085.hgt.gz"
    assert seen["headers"] == {} and parts == [(3, 6), (6, 6)]
    assert terrain._fetch("N00E000") is None                     # no such square: not an error
    with pytest.raises(terrain.Stopped):
        terrain._fetch("N37W085", lambda: True)


def test_one_terrain_is_shared_by_every_page(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path))

    class Ctx:
        pass

    ctx = Ctx()
    t = terrain.shared(ctx)
    assert terrain.shared(ctx) is t and ctx.terrain is t and t.folder == tmp_path / "terrain"
    assert not (tmp_path / "terrain").exists()       # nothing is made until something is kept


def test_distances_and_heights_in_the_words_the_other_pages_use():
    assert terrain.miles_text(20_000.0) == "12.4 mi (20.0 km)" and terrain.miles_text(100_000.0) == "62 mi (100 km)"
    assert terrain.miles_text(120.0) == "394 ft (120 m)" and terrain.feet_text(378.0) == "1,240 ft (378 m)"
    assert terrain.place_text(37.129, -84.083) == "37.1290N 84.0830W"
    assert "not reckoned" in terrain.CAVEAT and "further" in terrain.CAVEAT
