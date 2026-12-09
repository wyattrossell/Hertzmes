"""WSPR spots: the store, its time windows, repeats, what is said about each station, the spot
database's answer (in the layout it really has), great-circle paths, the slot recorder and the
beacon's choice of slots. Nothing here reaches the internet."""

import json
import math
import random

import numpy as np
import pytest

from hertzmes import wsprspots as ws
from hertzmes.wsprspots import ACTIVITY, HEARD, HEARS_ME, Spot

T0 = 1_800_000_000 - 1_800_000_000 % 120          # an even minute


def spot(tx="K1ABC", rx="G4AAA", when=T0, band="20 m", snr=-20, km=5000, source=ACTIVITY,
         tx_at=(42.5, -71.0), rx_at=(51.5, -1.0), dbm=37):
    return Spot(when, band, 14_097_100, tx, "FN42", tx_at[0] if tx_at else None, tx_at[1] if tx_at else None,
                rx, "IO91", rx_at[0] if rx_at else None, rx_at[1] if rx_at else None, snr, dbm, km, 0, source)


# ---- bands and power --------------------------------------------------------------------------------
def test_bands_by_name_number_and_frequency():
    assert ws.band_name(14) == "20 m" and ws.band_name(-1) == "2200 m" and ws.band_name(77) == "77 MHz"
    assert ws.band_number("40 m") == 7 and ws.band_number("11 m") is None
    assert ws.dial("20 m") == 14_095_600
    assert ws.band_for(14_097_142) == "20 m" and ws.band_for(7_040_090) == "40 m"
    assert ws.band_for(5_366_200) == "60 m"            # the other 60 metre frequency
    assert ws.band_for(14_300_000) == "" and ws.band_for(0) == ""
    assert ws.on_dial(14_095_600) == "20 m" and ws.on_dial(14_095_610) == "20 m" and ws.on_dial(14_074_000) == ""
    assert ws.on_dial(1_000_000, {"test": 1_000_010}) == "test"


def test_power_in_watts():
    assert ws.power_text(37) == "37 dBm = 5 W" and ws.power_text(30) == "30 dBm = 1 W"
    assert ws.power_text(23) == "23 dBm = 200 mW" and ws.power_text(0) == "0 dBm = 1 mW"
    assert ws.power_text(33) == "33 dBm = 2 W" and ws.power_text(50) == "50 dBm = 100 W"
    assert ws.power_text(27) == "27 dBm = 501 mW" or ws.power_text(27) == "27 dBm = 500 mW"


# ---- the store --------------------------------------------------------------------------------------
def test_store_keeps_one_of_each_and_answers_by_age_band_and_source(tmp_path):
    st = ws.Store(tmp_path / "s.json")
    a = spot(when=T0)
    assert st.add([a, spot(when=T0 + 30)]) == 1        # the same slot, band and pair: one spot
    assert st.add([spot(when=T0 - 120), spot(tx="W9XYZ", when=T0 - 600, band="40 m"),
                   spot(rx="DL1BBB", when=T0 - 7200, source=HEARS_ME)]) == 3
    now = T0 + 100
    assert [s.when for s in st.query(now, 900)] == [T0, T0 - 120, T0 - 600]       # newest first
    assert len(st.query(now, 86400)) == 4 and len(st.query(now, 300)) == 2
    assert [s.tx for s in st.query(now, 3600, band="40 m")] == ["W9XYZ"]
    assert [s.rx for s in st.query(now, 86400, source=HEARS_ME)] == ["DL1BBB"]
    assert st.bands(now, 900) == ["40 m", "20 m"] and st.bands(now, 300) == ["20 m"]
    assert st.query(T0 - 1000, 900) == []              # a clock put back does not show spots "from the future"


def test_one_heard_here_replaces_the_same_one_from_the_internet(tmp_path):
    st = ws.Store(tmp_path / "s.json")
    v = st.version
    assert st.add([spot(rx="N0ABC", source=ACTIVITY)]) == 1
    assert st.add([spot(rx="N0ABC", source=HEARD, snr=-11)]) == 0
    got = st.query(T0, 900)
    assert len(got) == 1 and got[0].source == HEARD and got[0].snr == -11
    assert st.add([spot(rx="N0ABC", source=ACTIVITY, snr=-30)]) == 0 and st.query(T0, 900)[0].snr == -11
    assert st.version > v


def test_old_spots_go_and_the_store_is_capped(tmp_path):
    st = ws.Store(tmp_path / "s.json", keep_s=3600, cap=5)
    st.add([spot(when=T0 - 5000), spot(when=T0 - 600)], now=T0)
    assert [s.when for s in st.query(T0, 1e9)] == [T0 - 600]
    st.add([spot(when=T0 - 120 * i, tx=f"K{i}AA") for i in range(1, 9)], now=T0)
    kept = st.query(T0, 1e9)
    assert len(kept) == 5 and min(s.when for s in kept) == T0 - 600      # the oldest went first


def test_store_is_kept_between_starts(tmp_path):
    st = ws.Store(tmp_path / "wspr_spots.json")
    st.add([spot(), spot(tx="VK2XYZ", when=T0 - 240, tx_at=None, km=-1), spot(when=T0 - 90000)])
    assert st.save()
    again = ws.Store(tmp_path / "wspr_spots.json")
    assert again.load(now=T0) == 2                     # the one more than a day old is not taken back
    got = again.query(T0, 86400)
    assert got[0] == spot() and got[1].tx_lat is None and not got[1].placed()
    (tmp_path / "wspr_spots.json").write_text("{ not json", encoding="utf-8")
    assert ws.Store(tmp_path / "wspr_spots.json").load() == 0             # a spoiled file is not the end
    (tmp_path / "wspr_spots.json").write_text(json.dumps({"spots": [{"when": 1, "other": 2}]}), encoding="utf-8")
    assert ws.Store(tmp_path / "wspr_spots.json").load() == 0


def test_what_the_spots_say_about_each_station():
    spots = [spot("K1ABC", "G4AAA", snr=-20, km=5000), spot("K1ABC", "DL1BBB", snr=-9, km=6000, when=T0 + 120,
                                                             band="40 m", rx_at=(52.5, 13.4)),
             spot("W9XYZ", "G4AAA", snr=-25, km=6400, tx_at=(44.0, -90.0)),
             spot("K1ABC", "G4AAA", snr=-15, km=5000, when=T0 - 120)]
    st = ws.stations(spots)
    k1 = st["K1ABC"]
    assert k1.heard_by == {"G4AAA", "DL1BBB"} and k1.best_snr == -9 and k1.best_km == 6000
    assert k1.band == "40 m" and k1.last == T0 + 120 and (k1.lat, k1.lon) == (42.5, -71.0) and not k1.heard
    g4 = st["G4AAA"]
    assert g4.heard == {"K1ABC", "W9XYZ"} and g4.best_snr is None and g4.best_km == 6400 and not g4.heard_by
    # the lines: one for each pair and band, the newest
    lines = ws.paths(spots)
    assert sorted((s.tx, s.rx, s.band) for s in lines) == [("K1ABC", "DL1BBB", "40 m"), ("K1ABC", "G4AAA", "20 m"),
                                                          ("W9XYZ", "G4AAA", "20 m")]
    assert next(s for s in lines if (s.tx, s.rx) == ("K1ABC", "G4AAA")).when == T0
    assert ws.paths([spot(tx_at=None)]) == [] and ws.paths([spot(tx_at=(51.5, -1.0))]) == []


def test_a_decode_made_here_becomes_a_spot():
    s = ws.heard_spot(T0 + 115.0, 14_097_061.4, "k1abc", "FN42", 37, -17.6, 0.4, "n0abc", "EM77")
    assert (s.when, s.band, s.freq, s.tx, s.rx, s.snr, s.dbm, s.drift, s.source) == \
        (T0, "20 m", 14_097_061, "K1ABC", "N0ABC", -18, 37, 0, HEARD)
    assert abs(s.tx_lat - 42.5) < 1e-6 and abs(s.rx_lon + 85.0) < 1e-6 and 1200 < s.km < 1400
    bare = ws.heard_spot(T0, 7_040_100, "PJ4/K1ABC", "", 30, -20, 0, "N0ABC", "EM77")
    assert bare.tx_lat is None and bare.km == -1 and bare.band == "40 m" and not bare.placed()


# ---- the spot database's answer ---------------------------------------------------------------------
# Two rows exactly as db1.wspr.live gave them on 2026-12-08 (all twenty columns), and its "meta" part cut short.
LIVE = r'''{
	"meta": [{"name": "id", "type": "UInt64"}, {"name": "time", "type": "DateTime"}],
	"data":
	[
		{"id": 13826360619, "time": "2026-12-08 11:38:00", "band": 7, "rx_sign": "DL2NL\/1", "rx_lat": 51.479,
		 "rx_lon": 6.958, "rx_loc": "JO31", "tx_sign": "DL2NL", "tx_lat": 51.479, "tx_lon": 6.958, "tx_loc": "JO31",
		 "distance": 0, "azimuth": 0, "rx_azimuth": 0, "frequency": 7040090, "power": 23, "snr": 1, "drift": 0,
		 "version": "", "code": 1},
		{"id": 13826359912, "time": "2026-12-08 11:38:00", "band": 14, "rx_sign": "MM9SQL", "rx_lat": 57.646,
		 "rx_lon": -3.208, "rx_loc": "IO87jp", "tx_sign": "SM4OSU", "tx_lat": 59.479, "tx_lon": 14.958,
		 "tx_loc": "JO79", "distance": 1070, "azimuth": 267, "rx_azimuth": 71, "frequency": 14097142, "power": 23,
		 "snr": -21, "drift": 0, "version": "DXFabric 0", "code": 1},
		{"time": "not a time", "band": 14},
		{"time": "2026-12-08 11:36:00", "band": 14, "rx_sign": "G4AAA", "rx_lat": 51.5, "rx_lon": -1.0,
		 "rx_loc": "IO91", "tx_sign": "PJ4\/K1ABC", "tx_lat": 0, "tx_lon": 0, "tx_loc": "", "distance": 0,
		 "frequency": 14097001, "power": 30, "snr": -27, "drift": -1}
	],
	"rows": 4,
	"statistics": {"elapsed": 0.02, "rows_read": 61884, "bytes_read": 1064502}
}'''


def test_the_spot_database_answer_is_read():
    spots = ws.parse_live(LIVE, ACTIVITY)
    assert len(spots) == 3                             # the row that is not a spot is passed over
    a, b, c = spots
    assert (a.tx, a.rx, a.band, a.freq, a.snr, a.dbm, a.km) == ("DL2NL", "DL2NL/1", "40 m", 7_040_090, 1, 23, 0)
    assert (b.tx, b.rx, b.band, b.rx_loc, b.km, b.snr, b.source) == ("SM4OSU", "MM9SQL", "20 m", "IO87jp", 1070, -21,
                                                                     ACTIVITY)
    assert b.when == 1796729880 and b.when % 120 == 0 and abs(b.tx_lat - 59.479) < 1e-6 and abs(b.rx_lon + 3.208) < 1e-6
    assert c.tx == "PJ4/K1ABC" and c.tx_lat is None and c.km == -1 and c.drift == -1 and not c.placed()
    for wrong in ("", "<html>busy</html>", "Code: 62. DB::Exception: Syntax error", '{"rows": 0}', '{"data": 5}'):
        with pytest.raises(ValueError):
            ws.parse_live(wrong, ACTIVITY)
    assert ws.parse_live('{"data": []}', HEARS_ME) == []


def test_the_questions_asked_of_the_spot_database():
    q = ws.activity_query("20 m", 20, 300)
    assert "FROM wspr.rx" in q and "band = 14" in q and "subtractMinutes(now(), 20)" in q and q.endswith("LIMIT 300")
    assert "sign = '" not in q                         # nothing about anybody in particular
    with pytest.raises(ValueError):
        ws.activity_query("11 m")
    q = ws.hears_me_query(" n0abc ", 6)
    assert "tx_sign = 'N0ABC'" in q and "subtractHours(now(), 6)" in q and "band IN (-1, 0, 1, 3" in q
    assert "tx_sign = 'PJ4/K1ABC'" in ws.hears_me_query("PJ4/K1ABC")
    for bad in ("", "  ", "N0ABC' OR 1=1 --", "N0 ABC", "N0ABC;DROP"):
        with pytest.raises(ValueError):
            ws.hears_me_query(bad)
    url = ws.query_url(ws.activity_query("40 m"), "http://127.0.0.1:9/")
    assert url.startswith("http://127.0.0.1:9/?query=SELECT%20time%2C%20band") and url.endswith("FORMAT%20JSON")
    assert " " not in url


def test_questions_are_kept_apart():
    t = [1000.0]
    p = ws.Pacer(150, clock=lambda: t[0])
    assert p.due() and p.wait() == 0
    p.mark()
    t[0] += 149
    assert not p.due() and p.wait() == 1
    t[0] += 1
    assert p.due()
    assert ws.MIN_FETCH_S >= 120                       # never more often than every two minutes


# ---- the way round the globe ------------------------------------------------------------------------
def test_distance_and_bearing():
    assert abs(ws.distance_km(51.5, -0.1, 40.7, -74.0) - 5570) < 30       # London to New York
    assert abs(ws.bearing_deg(51.5, -0.1, 40.7, -74.0) - 288) < 2
    assert ws.distance_km(10, 20, 10, 20) == 0 and abs(ws.bearing_deg(0, 0, 10, 0)) < 1e-9
    assert abs(ws.bearing_deg(0, 0, 0, 10) - 90) < 1e-9
    assert ws.place_of("EM77") == (37.5, -85.0) and ws.place_of("") is None and ws.place_of("ZZ99") is None


def test_great_circle_points_lie_on_the_shortest_way():
    pts = ws.great_circle(51.5, -0.1, 40.7, -74.0)
    assert pts[0] == (51.5, -0.1) and pts[-1] == (40.7, -74.0) and 15 <= len(pts) <= 48
    assert max(la for la, _lo in pts) > 52.5           # it bows to the north of both ends
    total = sum(ws.distance_km(*pts[i], *pts[i + 1]) for i in range(len(pts) - 1))
    assert abs(total - ws.distance_km(51.5, -0.1, 40.7, -74.0)) < 1.0
    steps = [ws.distance_km(*pts[i], *pts[i + 1]) for i in range(len(pts) - 1)]
    assert max(steps) - min(steps) < 1.0 and max(steps) <= 300.5
    assert ws.great_circle(10, 20, 10, 20) == [(10, 20), (10, 20)]
    assert ws.great_circle(0, 0, 0, 180) == [(0, 0), (0, 180)]            # opposite ends: no one way is shortest
    assert len(ws.great_circle(35.0, 139.0, -33.9, 18.4)) == 48           # never more points than that


def test_a_path_over_the_date_line_is_cut_at_the_edge():
    pts = ws.great_circle(35.7, 139.7, 37.8, -122.4)           # Tokyo to San Francisco
    pieces = ws.split_date_line(pts)
    assert len(pieces) == 2
    west, east = pieces
    assert west[0] == (35.7, 139.7) and east[-1] == (37.8, -122.4)
    assert west[-1][1] == 180.0 and east[0][1] == -180.0 and west[-1][0] == east[0][0]
    assert 40 < west[-1][0] < 52                       # it crosses well north of both ends
    assert all(lo > 0 for _la, lo in west) and all(lo < 0 for _la, lo in east)
    for piece in pieces:                               # no piece jumps across the map
        assert all(abs(piece[i + 1][1] - piece[i][1]) < 30 for i in range(len(piece) - 1))
    back = ws.split_date_line(list(reversed(pts)))     # and the other way round
    assert len(back) == 2 and back[0][-1][1] == -180.0 and back[1][0][1] == 180.0
    one = ws.great_circle(51.5, -0.1, 40.7, -74.0)
    assert ws.split_date_line(one) == [one]            # a path that stays on the map is left whole
    assert ws.split_date_line([]) == [] and ws.split_date_line([(1.0, 2.0)]) == [[(1.0, 2.0)]]


# ---- two-minute slots of sound ------------------------------------------------------------------------
class Tape:
    """A clock and a recorder fed from it, a second of sound at a time."""

    def __init__(self, start, keep_s=114.0):
        self.t, self.slots = float(start), []
        self.rec = ws.SlotRecorder(lambda: self.t, lambda *a: self.slots.append(a), keep_s=keep_s)

    def run(self, seconds, value=None, block=12000):
        n = int(round(seconds * 12000))
        while n > 0:
            k = min(block, n)
            self.t += k / 12000
            # each sample says when it was heard, so that where it ends up can be checked
            first = self.t - k / 12000
            x = np.full(k, value, np.float32) if value is not None else \
                ((first - T0) + np.arange(k) / 12000).astype(np.float32)
            self.rec.feed(x)
            n -= k


def test_a_slot_is_handed_over_once_with_each_sample_in_its_place():
    tape = Tape(T0 - 3.0)
    tape.run(2.5)
    assert tape.slots == [] and tape.rec.progress()[0] == T0 - 120
    tape.run(110)
    assert tape.slots == []                            # 109.5 s into the slot: a transmission may still be running
    tape.run(5)
    assert len(tape.slots) == 1
    start, sound, first = tape.slots[0]
    assert start == T0 and len(sound) == 114 * 12000 and first == 0.0
    when = np.arange(len(sound)) / 12000
    assert np.max(np.abs(sound - when)) < 2e-3         # sample n of the slot was heard n / 12000 s after the minute
    tape.run(125)
    assert len(tape.slots) == 2 and tape.slots[1][0] == T0 + 120 and tape.slots[1][2] == 0.0
    assert abs(tape.slots[1][1][12000] - 121.0) < 2e-3


def test_a_slot_begun_late_says_so_and_lost_sound_leaves_a_gap():
    tape = Tape(T0 + 30.0)
    tape.run(40, value=1.0, block=1024)
    tape.t += 5.0                                      # the sound engine was restarted: five seconds never came
    tape.run(60, value=2.0, block=1024)
    assert len(tape.slots) == 1
    start, sound, first = tape.slots[0]
    assert start == T0 and abs(first - 30.0) < 0.01
    assert not sound[:30 * 12000 - 10].any()           # nothing was heard before it was switched on
    assert sound[31 * 12000] == 1.0 and sound[69 * 12000] == 1.0
    assert not sound[70 * 12000 + 1100:75 * 12000 - 1100].any()           # the gap is silence
    assert sound[76 * 12000] == 2.0 and sound[-1] == 2.0                  # and what followed is where it belongs
    tape.rec.reset()
    assert tape.rec.progress() == (None, 0.0)


def test_small_jitter_in_the_clock_does_not_move_the_sound():
    slots = []
    t = [T0 - 1.0]
    rec = ws.SlotRecorder(lambda: t[0] + random.Random(int(t[0] * 50)).uniform(-0.1, 0.1), lambda *a: slots.append(a))
    for i in range(int(116 * 12000 / 1024)):
        t[0] += 1024 / 12000
        rec.feed(np.full(1024, float(i), np.float32))
    assert len(slots) == 1
    sound = slots[0][1]
    steps = np.flatnonzero(np.diff(sound))             # the blocks follow each other without a hole or an overlap
    assert len(steps) > 1300 and set(np.diff(steps)) == {1024}


# ---- the beacon's slots -------------------------------------------------------------------------------
def test_the_beacon_takes_its_share_of_slots_and_never_two_running():
    sch = ws.Schedule(random.Random(7))
    sent = [T0 + 120 * i for i in range(3000) if sch.decide(T0 + 120 * i, 20)]
    assert 0.14 < len(sent) / 3000 < 0.20              # a fifth of the slots it is allowed (never straight after one)
    assert all(b - a > 120 for a, b in zip(sent, sent[1:]))
    always = ws.Schedule(random.Random(1))
    assert [always.decide(T0 + 120 * i, 100) for i in range(6)] == [True, False, True, False, True, False]
    assert not always.decide(T0 + 600, 100)            # asked again about the slot it chose: not twice
    never = ws.Schedule(random.Random(1))
    assert not any(never.decide(T0 + 120 * i, 0) for i in range(200))
    assert math.isclose(ws.watts(30), 1.0)
