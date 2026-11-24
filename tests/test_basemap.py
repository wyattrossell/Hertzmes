"""The offline base map behind the MAP page: where things land, what each zoom draws, and that
the data shipped with the program holds what the operator expects to see (towns, counties,
highways) in the right places."""

import math

import numpy as np
import pytest

from hertzmes import basemap

LONDON_KY = (37.129, -84.083)


def near(layer_name, lat, lon, km, classes=None):
    """Pieces of a layer within `km` of a place."""
    lay = basemap.layer(layer_name)
    x, y = basemap.to_world(lat, lon)
    d = km * 1000 / (40_075_017 * math.cos(math.radians(lat)))
    return lay, lay.pieces(x - d, y - d, x + d, y + d, classes)


def test_world_coordinates_are_those_of_a_street_map():
    assert basemap.to_world(0.0, 0.0) == pytest.approx((0.5, 0.5))
    assert basemap.to_world(0.0, -180.0)[0] == pytest.approx(0.0)
    x, y = basemap.to_world(*LONDON_KY)
    want_y = 0.5 - math.asinh(math.tan(math.radians(LONDON_KY[0]))) / (2 * math.pi)     # the same, another way round
    assert (x, y) == pytest.approx(((LONDON_KY[1] + 180) / 360, want_y), abs=1e-9) and 0.38 < y < 0.39
    assert basemap.from_world(x, y) == pytest.approx(LONDON_KY, abs=1e-9)
    assert basemap.to_world(89.9, 0.0)[1] == basemap.to_world(85.0, 0.0)[1]      # the poles are cut off
    # at zoom 10 a pixel is about 120 m at this latitude
    assert basemap.metres_per_pixel(LONDON_KY[0], 10) == pytest.approx(121.9, abs=0.5)


def test_every_layer_is_there_and_sound():
    assert basemap.available()
    for name in ("land_lo", "land_hi", "coast_lo", "coast_hi", "lakes_lo", "lakes_hi", "shore_lo", "shore_hi",
                 "rivers_lo", "rivers_hi", "urban", "admin", "roads_lo", "roads_mid", "roads_hi"):
        lay = basemap.layer(name)
        assert lay is not None and len(lay) > 400, name
        assert len(lay.start) == len(lay) + 1 and lay.start[-1] == len(lay.xy)
        assert (lay.bbox[:, 0] <= lay.bbox[:, 2]).all() and (lay.bbox[:, 1] <= lay.bbox[:, 3]).all()
        assert lay.bbox.min() >= -0.001 and lay.bbox.max() <= 1.001, name
        ring = lay.rings(len(lay) // 2)[0]                 # a piece's points lie inside its own box
        b = lay.bbox[len(lay) // 2]
        assert (ring[:, 0] >= b[0] - 1e-6).all() and (ring[:, 0] <= b[2] + 1e-6).all()
        assert (ring[:, 1] >= b[1] - 1e-6).all() and (ring[:, 1] <= b[3] + 1e-6).all()
    assert basemap.layer("no_such_layer") is None


def test_the_interstate_runs_past_london_kentucky():
    lay, idx = near("roads_hi", *LONDON_KY, 8, (basemap.ROAD_FREEWAY,))
    names = {lay.name(int(i)) for i in idx}
    assert "I|75" in names, names
    # and it is where it should be: it passes a few kilometres west of the middle of the town
    x, y = basemap.to_world(*LONDON_KY)
    pts = np.concatenate([r for i in idx if lay.name(int(i)) == "I|75" for r in lay.rings(int(i))])
    nearest = pts[np.hypot(pts[:, 0] - x, pts[:, 1] - y).argmin()]
    km = float(np.hypot(*(nearest - (x, y)))) * 40_075.017 * math.cos(math.radians(LONDON_KY[0]))
    assert nearest[0] < x and 1.0 < km < 6.0, km
    for layer_name in ("roads_mid", "roads_lo"):           # the coarser copies have it too
        lay2, idx2 = near(layer_name, *LONDON_KY, 12, (basemap.ROAD_FREEWAY,))
        assert "I|75" in {lay2.name(int(i)) for i in idx2}, layer_name


def test_us_and_state_highways_are_there_and_classed():
    lay, idx = near("roads_hi", *LONDON_KY, 10)
    by_class = {}
    for i in idx:
        by_class.setdefault(int(lay.cls[i]), set()).add(lay.name(int(i)))
    assert "U|25" in by_class[basemap.ROAD_US]
    assert {"S|80", "S|192"} <= by_class[basemap.ROAD_STATE]
    assert basemap.shield("I|75") == ("I", "75") and basemap.shield("U|25E") == ("U", "25E")
    assert basemap.shield("M|Hal Rogers Pkwy") == ("M", "Hal Rogers Pkwy") and basemap.shield("") == ("", "")
    lay, idx = near("roads_mid", *LONDON_KY, 10)           # state highways are left out of the middle copy
    assert basemap.ROAD_STATE not in {int(c) for c in lay.cls[idx]}


def test_county_and_state_lines_and_their_names():
    lay, idx = near("admin", *LONDON_KY, 30)
    kinds = {int(c) for c in lay.cls[idx]}
    assert basemap.ADMIN_COUNTY in kinds and basemap.ADMIN_STATE not in kinds      # deep inside Kentucky
    lay, idx = near("admin", 36.59, -84.1, 12)             # the Tennessee line, south of Williamsburg
    assert basemap.ADMIN_STATE in {int(c) for c in lay.cls[idx]}
    marks = basemap.labels()
    counties = {c[0]: c for c in marks["counties"]}
    assert len(marks["counties"]) > 3100 and {"Laurel", "Whitley", "Clay", "Fayette"} <= set(counties)
    states = {s[0]: s for s in marks["states"]}
    assert {"Kentucky", "Tennessee", "Alaska", "Hawaii"} <= set(states)
    lat, lon = basemap.from_world(states["Kentucky"][1], states["Kentucky"][2])
    assert 37.0 < lat < 38.2 and -86.5 < lon < -84.0       # the name sits in the middle of the state


def test_towns_come_largest_first_and_by_zoom():
    towns = basemap.places()
    x, y = basemap.to_world(*LONDON_KY)
    d = 0.004                                              # about 60 km each way
    all_here = towns.within(x - d, y - d, x + d, y + d, 1000)
    names = [t[0] for t in all_here]
    assert {"London", "Corbin", "Somerset", "Manchester", "Williamsburg"} <= set(names), names
    pops = [t[3] for t in all_here]
    assert pops == sorted(pops, reverse=True)
    big = towns.within(x - d, y - d, x + d, y + d, basemap.least_population(9))
    assert {t[0] for t in big} <= set(names) and "London" not in {t[0] for t in big} and len(big) < len(all_here)
    world = towns.within(0, 0, 1, 1, basemap.least_population(2))
    assert {"Tokyo", "Delhi", "Shanghai"} <= {t[0] for t in world} and len(world) < 200
    assert "Meads" not in {t[0] for t in towns.within(0.25, 0.37, 0.28, 0.40, 100_000)}     # GeoNames' slip left out
    lon_lat = basemap.from_world(*next(t for t in all_here if t[0] == "London")[1:3])
    assert lon_lat == pytest.approx(LONDON_KY, abs=0.02)


def test_what_is_drawn_grows_with_the_zoom():
    p = {z: basemap.plan(z) for z in range(basemap.MIN_ZOOM, basemap.MAX_ZOOM + 1)}
    assert p[2]["roads"] is None and p[2]["admin"] == (basemap.ADMIN_COUNTRY,) and not p[2]["urban"]
    assert p[5]["roads"] == "roads_lo" and p[5]["road_classes"] == (basemap.ROAD_FREEWAY,)
    assert p[5]["state_names"] and not p[5]["county_names"] and p[5]["land"] == "land_lo"
    assert p[9]["roads"] == "roads_mid" and basemap.ROAD_US in p[9]["road_classes"]
    assert basemap.ADMIN_COUNTY in p[8]["admin"] and p[9]["county_names"] and p[9]["land"] == "land_hi"
    assert p[11]["roads"] == "roads_hi" and basemap.ROAD_STATE in p[11]["road_classes"]
    least = [p[z]["least_population"] for z in sorted(p)]
    assert least == sorted(least, reverse=True) and least[-1] == 1000


def test_land_sea_and_lakes_are_where_they_should_be():
    def covered(layer_name, lat, lon):
        """Whether a filled layer covers a point (odd-even over the rings of the pieces there)."""
        lay = basemap.layer(layer_name)
        x, y = basemap.to_world(lat, lon)
        inside = False
        for i in lay.pieces(x, y, x, y):
            for r in lay.rings(int(i)):
                x0, y0 = r[:, 0], r[:, 1]
                x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
                cross = ((y0 > y) != (y1 > y)) & (x < (x1 - x0) * (y - y0) / np.where(y1 == y0, 1, y1 - y0) + x0)
                inside ^= bool(cross.sum() % 2)
        return inside

    for layer_name in ("land_lo", "land_hi"):
        assert covered(layer_name, *LONDON_KY) and covered(layer_name, 48.85, 2.35)        # Kentucky, Paris
        assert not covered(layer_name, 30.0, -40.0) and not covered(layer_name, 25.0, -90.0)   # Atlantic, the Gulf
    assert covered("lakes_hi", 44.0, -87.0) and covered("lakes_lo", 44.0, -87.0)           # Lake Michigan
    assert not covered("lakes_hi", *LONDON_KY)
    assert covered("urban", 38.25, -85.76) and not covered("urban", 37.5, -83.3)           # Louisville; the hills
