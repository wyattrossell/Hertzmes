"""The store of everything heard that says where it is."""

from hertzmes import adsb, ais, ax25, tracks


def _aprs(info: bytes, source="N0ABC-9"):
    return ax25.parse_aprs(ax25.aprs_frame(source, info, []))


def test_aprs_stations_and_their_trails():
    t = tracks.Tracks()
    changed = []
    t.listeners.append(lambda: changed.append(1))
    t.aprs(_aprs(ax25.position_info(38.10, -84.40, "/>", "mobile")), 1000.0)
    t.aprs(_aprs(ax25.position_info(38.11, -84.41, "/>", "mobile")), 1060.0)
    t.aprs(_aprs(ax25.position_info(38.11, -84.41, "/>", "mobile")), 1120.0)     # parked: no new point
    t.aprs(_aprs(ax25.message_info("W1AW", "hello")), 1130.0)                      # no position: ignored
    now = t.current(1200.0)
    assert len(now) == 1 and now[0].key == "aprs:N0ABC-9" and now[0].label == "N0ABC-9"
    assert len(now[0].trail) == 2 and now[0].seen == 1120.0 and now[0].symbol == "/>"
    assert abs(now[0].lat - 38.11) < 0.01 and "N0ABC-9" in now[0].detail and len(changed) == 3


def test_ships_get_their_names_from_static_reports():
    t = tracks.Tracks()
    pos = ais.decode_armored("177KQJ5000G?tO`K>RA1wUbN0TKH")
    t.ship(pos, 1000.0)
    assert t.current(1000.0)[0].label == "477553000" and t.current(1000.0)[0].course == 181
    named = ais.Report(477553000, "static", type=5, name="MT.MITCHELL")
    t.ship(named, 1001.0)                                    # no position of its own: only the name is taken
    assert [x.label for x in t.current(1002.0)] == ["MT.MITCHELL"]
    assert t.current(1000.0 + 3601.0) == []                  # forgotten after an hour


def test_planes_and_forgetting_by_kind():
    t = tracks.Tracks()
    p = adsb.Aircraft("4840D6", callsign="KLM1023 ", altitude=38000, lat=52.25, lon=3.92, speed=450.0, track=90.0)
    nowhere = adsb.Aircraft("ABCDEF", altitude=1000)
    t.planes([p, nowhere], 1000.0)
    t.aprs(_aprs(ax25.position_info(52.0, 4.0)), 1000.0)
    got = {x.kind: x for x in t.current(1010.0)}
    assert set(got) == {tracks.PLANE, tracks.APRS}
    assert got[tracks.PLANE].label == "KLM1023" and got[tracks.PLANE].height == "38,000 ft"
    assert got[tracks.PLANE].speed == "450 kt"
    assert [x.kind for x in t.current(1000.0 + 301.0)] == [tracks.APRS]           # aircraft go after 5 minutes
    assert t.current(1010.0, {tracks.SHIP}) == []


def test_objects_are_kept_by_name_and_removed_when_killed():
    t = tracks.Tracks()
    obj = ax25.Report(source="N0ABC", kind="object", name="FIELD DAY", lat=38.0, lon=-84.0)
    t.aprs(obj, 1000.0)
    assert [x.key for x in t.current(1000.0)] == ["aprs:FIELD DAY"]
    t.aprs(ax25.Report(source="N0ABC", kind="object", name="FIELD DAY", lat=38.0, lon=-84.0, alive=False), 1001.0)
    assert t.current(1001.0) == []


def test_nonsense_positions_are_not_drawn():
    t = tracks.Tracks()
    t.aprs(ax25.Report(source="X", kind="position", lat=0.0, lon=0.0), 1.0)
    t.aprs(ax25.Report(source="Y", kind="position", lat=95.0, lon=10.0), 1.0)
    assert t.current(1.0) == []
