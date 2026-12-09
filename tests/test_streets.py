"""Streets for the offline map (hertzmes/streets.py): the list of counties, turning a county's
roads file from the Census Bureau into the program's own, what is held and where, asking for the
lines in a view, fetching several with a stand-in for the internet, and deleting.

Every county here is MADE UP: `made_up_county` writes a small shapefile in the Census Bureau's
layout (a grid of named streets, a freeway, a highway that is also the town's Main Street, an
alley, a track ...) in the middle of the box a real county lies in. Nothing is fetched."""

import io
import math
import zipfile

import numpy as np
import pytest

from hertzmes import basemap, streets

FRANKLIN = "21073"                                   # Franklin County, Kentucky: only its name and box are real
TREES = ["Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Gum", "Hazel", "Ivy"]
ORDINALS = ["1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th"]
BLOCK_M = 110.0


def middle(fips: str) -> tuple[float, float]:
    c = streets.county(fips)
    return (c.south + c.north) / 2, (c.west + c.east) / 2


def made_up_rows(fips: str) -> list:
    """(FULLNAME, RTTYP, MTFCC, [(lon, lat)...]) of a made-up town in the middle of a county's box."""
    lat0, lon0 = middle(fips)
    dlat = BLOCK_M / 111_320.0
    dlon = BLOCK_M / (111_320.0 * math.cos(math.radians(lat0)))

    def at(east: float, north: float) -> tuple[float, float]:        # blocks east and north of the middle
        return lon0 + east * dlon, lat0 + north * dlat

    rows = []
    for k, tree in enumerate(TREES):                                 # streets running north and south
        x = k - 4
        rows.append((f"{tree} St", "M", "S1400", [at(x, n / 4) for n in range(-16, 17)]))       # many points in a line
    for k, nth in enumerate(ORDINALS):                               # avenues running east and west
        y = k - 4
        if y == 0:
            continue                                                 # the middle one is the highway, below
        rows.append((f"{nth} Ave", "M", "S1400", [at(-4, y), at(4, y)]))
    main = [at(-40, 0), at(-4, 0), at(4, 0), at(40, 0)]
    rows.append(("Main St", "M", "S1200", main))                     # one line, two names: the highway through town
    rows.append(("US Hwy 60", "U", "S1200", main))
    rows.append(("I- 64", "I", "S1100", [at(e / 20, 9 + 1.5 * math.sin(e / 40)) for e in range(-800, 801)]))
    rows.append(("", "", "S1630", [at(-6, 9.3), at(-5, 8), at(-4.5, 6)]))                       # a ramp off it
    rows.append(("State Hwy 1211", "S", "S1400", [at(0, -4), at(0.5, -12), at(2, -20), at(6, -30)]))
    rows.append(("Old Mill Rd", "C", "S1400", [at(4, 2), at(8, 3), at(12, 2), at(16, 5)]))
    rows.append(("Elk Aly", "M", "S1730", [at(-3.5, -4), at(-3.5, 4)]))
    rows.append(("", "", "S1740", [at(5, -1), at(5.5, -1.5)]))                                  # somebody's drive
    rows.append(("Quarry Trl", "M", "S1500", [at(8, -6), at(10, -9), at(13, -10)]))
    rows.append(("", "", "S1710", [at(-2, 4.5), at(2, 4.5)]))                                   # a footpath
    rows.append(("", "", "S2000", [at(-40, 0.05), at(40, 0.05)]))                               # a median: not a road
    # a river road: one long bend, for a name that has to bend with it
    rows.append(("River Bend Rd", "M", "S1400",
                 [at(-5 - 6 * math.cos(a), -5 - 6 * math.sin(a)) for a in np.linspace(0.0, math.pi / 2, 30)]))
    return rows


def made_up_county(fips: str) -> bytes:
    """The made-up town as the zip the Census Bureau would send for that county."""
    return streets.write_shapefile(made_up_rows(fips))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(streets, "fetch", made_up_county)
    return streets.store()


def metres(a, b) -> float:
    """Between two world points, near Kentucky."""
    return math.hypot(a[0] - b[0], a[1] - b[1]) * streets.EARTH * math.cos(math.radians(38.2))


# ---- the list of counties ------------------------------------------------------------------------------
def test_the_county_list_knows_every_county_its_state_and_its_box():
    everything = streets.counties()
    assert len(everything) > 3200 and len({c.fips for c in everything}) == len(everything)
    c = streets.county(FRANKLIN)
    assert (c.name, c.state) == ("Franklin County", "KY") and c.kb > 100
    assert c.west < -84.87 < c.east and c.south < 38.2 < c.north
    x0, y0, x1, y1 = c.box
    x, y = basemap.to_world(38.2, -84.87)
    assert x0 < x < x1 and y0 < y < y1
    assert streets.county("99999") is None
    assert ("KY", "Kentucky") in streets.states() and len(streets.states()) >= 51
    names = [s[1] for s in streets.states()]
    assert names == sorted(names)
    assert all(c.kb > 0 and c.west < c.east and c.south < c.north for c in everything)


def test_counties_of_a_state_and_counties_near_a_place():
    ky = streets.counties_of("KY")
    assert len(ky) == 120 and ky == streets.counties_of("Kentucky") == streets.counties_of("ky")
    assert [c.name for c in ky] == sorted(c.name for c in ky) and all(c.state == "KY" for c in ky)
    assert streets.counties_of("Atlantis") == []
    here = (38.2, -84.87)
    at_home = streets.counties_near(*here, 0)
    assert [c.fips for c in at_home][:1] == [FRANKLIN] and len(at_home) <= 2
    rings = [streets.counties_near(*here, km) for km in (25, 50, 100)]
    assert 4 <= len(rings[0]) < len(rings[1]) < len(rings[2]) < 120
    assert {c.fips for c in rings[0]} < {c.fips for c in rings[1]} < {c.fips for c in rings[2]}
    far = [c.distance_km(*here) for c in rings[2]]
    assert far == sorted(far) and far[0] == 0.0 and far[-1] <= 100
    assert any(c.state != "KY" for c in rings[2])                    # Indiana and Ohio are that near
    assert streets.counties_near(30.0, -40.0, 100) == []             # the middle of the Atlantic
    fetch, disk = streets.estimate(ky)
    assert 60e6 < fetch < 150e6 and 0.1 * fetch < disk < 0.4 * fetch
    assert streets.estimate([FRANKLIN]) == streets.estimate([streets.county(FRANKLIN)])
    assert streets.megabytes(23.4e6) == "23 MB" and streets.megabytes(1.26e6) == "1.3 MB"
    assert streets.megabytes(20_000) == "under 0.1 MB"


# ---- reading and converting -----------------------------------------------------------------------------
def test_what_kind_of_line_a_census_code_is():
    assert streets.classify("S1100", "I") == streets.FREEWAY
    assert streets.classify("S1200", "U") == streets.classify("S1200", "M") == streets.HIGHWAY
    assert streets.classify("S1400", "M") == streets.classify("S1400", "") == streets.STREET
    assert streets.classify("S1400", "S") == streets.classify("S1400", "C") == streets.MAIN   # a numbered local road
    assert streets.classify("S1630") == streets.RAMP
    assert {streets.classify(c) for c in ("S1640", "S1730", "S1740", "S1780")} == {streets.SERVICE}
    assert streets.classify("S1500") == streets.TRACK and streets.classify("S1710") == streets.PATH
    assert streets.classify("S2000") is None and streets.classify("") is None
    assert set(streets.CLASS_WORDS) == set(streets.CLASSES)
    assert streets.tidy("I- 64") == "I-64" and streets.tidy("  E  Main St ") == "E Main St"


def test_a_made_up_shapefile_reads_back_as_it_was_written():
    rows = made_up_rows(FRANKLIN)
    data = made_up_county(FRANKLIN)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert any(n.endswith(".shp") for n in zf.namelist()) and any(n.endswith(".dbf") for n in zf.namelist())
    back = list(streets.read_roads(data))
    assert len(back) == len(rows)
    for (name, rttyp, mtfcc, pts), (row, parts) in zip(rows, back):
        assert (row["FULLNAME"], row["RTTYP"], row["MTFCC"]) == (name, rttyp, mtfcc)
        assert len(parts) == 1 and np.allclose(parts[0], np.array(pts))
    with pytest.raises(streets.StreetsError):
        list(streets.read_roads(b"this is a web page saying no"))


def test_a_county_is_converted_with_classes_names_and_true_places(store):
    entry = store.add(FRANKLIN, made_up_county(FRANKLIN), "2026-12-08")
    assert entry["name"] == "Franklin County" and entry["state"] == "KY" and entry["fetched"] == "2026-12-08"
    assert entry["bytes"] == store.path(FRANKLIN).stat().st_size and entry["bytes"] < 20_000
    lay = store.layer(FRANKLIN)
    assert entry["pieces"] == len(lay) and entry["points"] == len(lay.xy) and entry["names"] == len(lay.names)
    assert len(lay.start) == len(lay) + 1 and lay.start[-1] == len(lay.xy)
    by_name = {}
    for i in range(len(lay)):
        by_name.setdefault(lay.name(i), []).append(i)

    def kind(name):
        return {(int(lay.base[i]), bool(lay.alias[i]), int(lay.route[i])) for i in by_name[name]}

    assert kind("I-64") == {(streets.FREEWAY, False, streets.ROUTE_I)}           # and its name is tidied
    assert kind("US Hwy 60") == {(streets.HIGHWAY, False, streets.ROUTE_US)}     # drawn once, as the US highway
    assert kind("Main St") == {(streets.HIGHWAY, True, streets.ROUTE_NONE)}      # its other name: written, not drawn
    assert kind("State Hwy 1211") == {(streets.MAIN, False, streets.ROUTE_STATE)}
    assert kind("Old Mill Rd") == {(streets.MAIN, False, streets.ROUTE_COUNTY)}
    assert kind("Elm St") == {(streets.STREET, False, streets.ROUTE_NONE)}
    assert kind("Elk Aly") == {(streets.SERVICE, False, streets.ROUTE_NONE)}
    assert kind("Quarry Trl") == {(streets.TRACK, False, streets.ROUTE_NONE)}
    unnamed = {int(lay.base[i]) for i in by_name[""]}
    assert unnamed == {streets.RAMP, streets.SERVICE, streets.PATH}              # the median is not there at all
    assert {f"{t} St" for t in TREES} | {f"{n} Ave" for n in ORDINALS if n != "5th"} <= set(by_name)

    # where things are: Elm St runs north and south through the very middle, 8 blocks long
    lat0, lon0 = middle(FRANKLIN)
    elm = lay.line(by_name["Elm St"][0])
    assert len(by_name["Elm St"]) == 1 and len(elm) == 2             # 33 points in a straight line: two are enough
    ends = sorted(basemap.from_world(*p) for p in elm)
    assert ends[0] == pytest.approx((lat0 - 4 * BLOCK_M / 111_320, lon0), abs=6e-6)
    assert ends[1] == pytest.approx((lat0 + 4 * BLOCK_M / 111_320, lon0), abs=6e-6)
    assert metres(elm[0], elm[1]) == pytest.approx(8 * BLOCK_M, abs=1.0)
    # a bend is kept as a bend: nowhere is the river road more than a metre from where it was drawn
    bend = np.concatenate([lay.line(i) for i in by_name["River Bend Rd"]])
    assert len(bend) >= 8
    cx, cy = basemap.to_world(lat0 - 5 * BLOCK_M / 111_320, lon0 - 5 * BLOCK_M / (111_320 * math.cos(math.radians(lat0))))
    radius = [metres(p, (cx, cy)) for p in bend]
    assert max(radius) - min(radius) < 2.5 and 6 * BLOCK_M - 4 < min(radius)
    # a long line is cut into pieces that follow on from one another, each inside its own box
    road = by_name["I-64"]
    assert len(road) >= 2 and all(lay.start[i + 1] - lay.start[i] <= streets.MOST for i in road)
    for a, b in zip(road, road[1:]):
        assert np.allclose(lay.line(a)[-1], lay.line(b)[0])
    for i in road:
        pts, box = lay.line(i), lay.bbox[i]
        assert (pts[:, 0] >= box[0] - 1e-7).all() and (pts[:, 0] <= box[2] + 1e-7).all()
        assert (pts[:, 1] >= box[1] - 1e-7).all() and (pts[:, 1] <= box[3] + 1e-7).all()
    with pytest.raises(streets.StreetsError):
        streets.convert(streets.write_shapefile([("Median", "", "S2000", [(-84.9, 38.2), (-84.8, 38.2)])]))


# ---- what is held ----------------------------------------------------------------------------------------
def test_the_index_says_what_is_held_and_where_and_is_there_after_a_restart(store, tmp_path):
    assert store.held() == [] and store.size() == 0 and store.by_state() == [] and store.generation == 0
    assert streets.store() is store                                  # one store a data folder
    store.get(FRANKLIN, stamp="2026-12-08")                          # through the stand-in for the internet
    ohio = streets.counties_of("OH")[0].fips
    store.get(ohio)
    assert store.generation == 2 and store.has(FRANKLIN) and not store.has("21001")
    held = store.held()
    assert [(e["state"], e["name"]) for e in held] == sorted((e["state"], e["name"]) for e in held)
    assert {e["fips"] for e in held} == {FRANKLIN, ohio}
    assert store.by_state() == [("KY", 1, store.index[FRANKLIN]["bytes"]), ("OH", 1, store.index[ohio]["bytes"])]
    assert store.size() == sum(e["bytes"] for e in held)
    # the box is the town's own, inside the county's
    c = streets.county(FRANKLIN).box
    b = store.index[FRANKLIN]["box"]
    assert c[0] < b[0] < b[2] < c[2] and c[1] < b[1] < b[3] < c[3]
    x, y = basemap.to_world(*middle(FRANKLIN))
    assert store.in_box(x - 1e-5, y - 1e-5, x + 1e-5, y + 1e-5) == [FRANKLIN]
    assert store.in_box(0.9, 0.9, 0.95, 0.95) == []
    again = streets.Store(store.root)                                # the program started again
    assert again.held() == held and again.layer(FRANKLIN) is not None
    (store.root / f"{ohio}.npz").unlink()                            # a file that went missing is not claimed
    assert [e["fips"] for e in streets.Store(store.root).held()] == [FRANKLIN]
    (store.root / "index.json").write_text("not json", encoding="utf-8")
    assert streets.Store(store.root).held() == []                    # a spoiled index is an empty one, not a crash


def test_asking_for_the_lines_in_a_view(store):
    store.get(FRANKLIN)
    lat0, lon0 = middle(FRANKLIN)
    x, y = basemap.to_world(lat0, lon0)
    d = 150 / (streets.EARTH * math.cos(math.radians(lat0)))        # 150 metres each way: the middle crossroads
    lines = store.query(x - d, y - d, x + d, y + d)
    names = {ln.name for ln in lines}
    assert {"Elm St", "Dogwood St", "Fir St", "4th Ave", "6th Ave", "US Hwy 60", "Main St"} <= names
    assert "Alder St" not in names and "I-64" not in names           # four blocks west; nine blocks north
    assert [ln.cls for ln in lines] == sorted(ln.cls for ln in lines)                # the most important first
    assert lines[0].name == "US Hwy 60" and lines[0].route == streets.ROUTE_US and not lines[0].alias
    assert all(ln.fips == FRANKLIN and ln.points.shape[1] == 2 and len(ln.points) >= 2 for ln in lines)
    elm = next(ln for ln in lines if ln.name == "Elm St")
    assert abs(elm.points[:, 0] - x).max() < 2e-8                    # it runs through the middle, north and south
    only = store.query(x - d, y - d, x + d, y + d, classes=(streets.HIGHWAY,))
    assert {ln.name for ln in only} == {"US Hwy 60", "Main St"} and [ln.alias for ln in only].count(True) == 1
    once = store.query(x - d, y - d, x + d, y + d, classes=(streets.HIGHWAY,), aliases=False)
    assert [ln.name for ln in once] == ["US Hwy 60"]
    assert store.query(0.9, 0.9, 0.95, 0.95) == []
    lay = store.layer(FRANKLIN)
    assert set(lay.cls[lay.drawn(x - d, y - d, x + d, y + d)].tolist()) <= set(streets.CLASSES)
    named = lay.named(x - d, y - d, x + d, y + d, (streets.HIGHWAY,))
    assert sorted(lay.name(int(i)) for i in named) == ["Main St", "US Hwy 60"]
    # which road is this? (for a spot tapped on the map)
    near = store.names_near(lat0 + 2 * BLOCK_M / 111_320 + 0.00005, lon0, 40)
    assert near[:2] == ["Elm St", "7th Ave"] or near[:2] == ["7th Ave", "Elm St"]
    assert store.names_near(lat0 + 0.3, lon0, 40) == []


def test_only_the_counties_last_looked_at_stay_in_memory(store):
    some = [c.fips for c in streets.counties_of("KY")[:streets.CACHE + 3]]
    for fips in some:
        store.get(fips)
    assert store.in_memory() == []                                   # fetching reads nothing back
    for fips in some:
        x, y = basemap.to_world(*middle(fips))
        assert store.query(x - 1e-6, y - 1e-6, x + 1e-6, y + 1e-6), fips
    assert len(store.in_memory()) <= streets.CACHE and store.in_memory()[-1] == some[-1]
    assert some[0] not in store.in_memory()
    first = store.layer(some[-1])
    assert store.layer(some[-1]) is first                            # read once, not at every look
    assert store.layer(some[0]) is not None and store.in_memory()[-1] == some[0]     # read again when wanted


def test_deleting_a_county_and_a_whole_state(store):
    ky = [c.fips for c in streets.counties_of("KY")[:3]]
    oh = [c.fips for c in streets.counties_of("OH")[:2]]
    for fips in ky + oh:
        store.get(fips)
    store.layer(ky[0])
    gen = store.generation
    assert store.delete(ky[0]) and not store.has(ky[0]) and not store.path(ky[0]).exists()
    assert store.generation == gen + 1 and ky[0] not in store.in_memory() and store.layer(ky[0]) is None
    assert not store.delete(ky[0]) and store.generation == gen + 1   # it was gone already
    assert store.delete_state("ky") == 2
    assert [e["fips"] for e in store.held()] == oh and store.by_state()[0][:2] == ("OH", 2)
    assert sorted(p.name for p in store.root.iterdir()) == sorted([f"{f}.npz" for f in oh] + ["index.json"])
    assert [e["fips"] for e in streets.Store(store.root).held()] == oh


# ---- fetching several --------------------------------------------------------------------------------------
def test_fetching_several_counties_with_progress_skipping_and_stopping(store, monkeypatch):
    todo = [c.fips for c in streets.counties_near(38.2, -84.87, 25)]
    asked, steps = [], []
    monkeypatch.setattr(streets, "fetch", lambda fips: (asked.append(fips), made_up_county(fips))[1])
    store.get(todo[1])
    asked.clear()
    out = store.get_many(todo, lambda done, total, name: steps.append((done, total, name)), stamp="2026-12-08")
    assert out == {"got": len(todo) - 1, "skipped": 1, "failed": [], "cancelled": False, "offline": False}
    assert asked == [f for f in todo if f != todo[1]]                # the one held already was not fetched again
    assert [s[0] for s in steps] == list(range(len(todo))) + [len(todo)] and steps[0][2] == "Franklin County, KY"
    assert steps[-1] == (len(todo), len(todo), "") and {e["fips"] for e in store.held()} == set(todo)
    assert all(e["fetched"] == "2026-12-08" for e in store.held() if e["fips"] != todo[1])

    # CANCEL: asked before each county; what was fetched is kept
    more = [c.fips for c in streets.counties_of("OH")[:6]]
    out = store.get_many(more, cancelled=lambda: len(asked) >= len(todo) - 1 + 2)
    assert out["cancelled"] and out["got"] == 2 and [store.has(f) for f in more] == [True, True] + [False] * 4

    # one county the server does not have, and one that is not a roads file: the rest still come
    def patchy(fips):
        if fips == more[2]:
            raise streets.StreetsError("the Census Bureau has no roads file for that county")
        if fips == more[3]:
            return b"<html>busy</html>"
        return made_up_county(fips)

    monkeypatch.setattr(streets, "fetch", patchy)
    out = store.get_many(more)
    assert out["got"] == 2 and out["skipped"] == 2 and not out["offline"]
    assert [why for _name, why in out["failed"]] == ["the Census Bureau has no roads file for that county",
                                                     "what came is not a roads file from the Census Bureau"]
    assert streets.county(more[2]).name in out["failed"][0][0]

    # no internet: it stops at once and says so, rather than failing a hundred times
    def dead(fips):
        asked.append(fips)
        raise streets.Offline("The Census Bureau's server could not be reached: is this computer on the internet?")

    monkeypatch.setattr(streets, "fetch", dead)
    asked.clear()
    held = {e["fips"] for e in store.held()}
    out = store.get_many([c.fips for c in streets.counties_of("IN")[:5]])
    assert out["offline"] and out["got"] == 0 and len(asked) == 1 and "could not be reached" in out["failed"][0][1]
    assert {e["fips"] for e in store.held()} == held


# ---- the part of a line that is in the picture (used to place a street's name) ---------------------------
def test_the_part_of_a_line_inside_the_picture():
    # a street far longer than the screen, given by its two ends only: what is seen is the screen's width of it
    xs, ys = streets.in_view(np.array([-5000.0, 9000.0]), np.array([100.0, 100.0]), 800, 400)
    assert xs.tolist() == [0.0, 800.0] and ys.tolist() == [100.0, 100.0]
    xs, ys = streets.in_view(np.array([-5000.0, 9000.0]), np.array([100.0, 100.0]), 800, 400, margin=10)
    assert xs.tolist() == [10.0, 790.0]
    assert streets.in_view(np.array([-50.0, -10.0, -20.0]), np.array([10.0, 50.0, 300.0]), 800, 400) is None
    assert streets.in_view(np.array([-10.0, 900.0]), np.array([-5.0, -5.0]), 800, 400) is None      # along the top, outside
    # in, out and in again: the longer of the two parts, with its points in order
    x = np.array([100.0, 300.0, 300.0, 500.0, 500.0, 780.0])
    y = np.array([50.0, 50.0, -80.0, -80.0, 200.0, 200.0])
    xs, ys = streets.in_view(x, y, 800, 400)
    assert xs.tolist() == [500.0, 500.0, 780.0] and ys.tolist() == [0.0, 200.0, 200.0]
    inside = np.array([10.0, 50.0, 90.0]), np.array([10.0, 80.0, 10.0])
    xs, ys = streets.in_view(*inside, 800, 400)
    assert xs.tolist() == inside[0].tolist() and ys.tolist() == inside[1].tolist()


# ---- what the map draws at each zoom ---------------------------------------------------------------------------
def test_the_map_goes_three_zooms_closer_and_plans_streets_there():
    assert basemap.MAX_ZOOM == 16 and basemap.STREETS_FROM == 13 and basemap.NAMES_FROM == 14
    p = {z: basemap.plan(z) for z in range(basemap.MIN_ZOOM, basemap.MAX_ZOOM + 1)}
    assert all(p[z]["streets"] == () and p[z]["street_names"] == () for z in range(1, 13))       # as it always was
    assert streets.STREET in p[13]["streets"] and streets.HIGHWAY not in p[13]["streets"] and not p[13]["street_names"]
    assert {streets.FREEWAY, streets.HIGHWAY, streets.MAIN, streets.STREET} <= set(p[14]["streets"])
    assert streets.MAIN in p[14]["street_names"] and streets.STREET not in p[14]["street_names"]
    assert streets.STREET in p[15]["street_names"] and set(p[16]["streets"]) == set(streets.CLASSES)
    for z in (14, 15, 16):                                           # and the map that comes with the program stays under it
        assert p[z]["roads"] == "roads_hi" and p[z]["land"] == "land_hi" and p[z]["county_names"]
        assert p[z]["least_population"] == 1000 and set(p[z]["street_names"]) <= set(p[z]["streets"])
    # half a metre a unit is finer than a pixel at the closest zoom
    assert basemap.metres_per_pixel(38.2, 16) > 2 * streets.EARTH * math.cos(math.radians(38.2)) * 2.0 ** -streets.UNIT_EXP
