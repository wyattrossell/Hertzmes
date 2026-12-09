"""DX spots: reading a cluster node's lines, the store, the marks against the log, the client
against a stand-in node, and the public lists in the layout they really have."""

import calendar
import time

import pytest

from hertzmes import cluster, dxcc, tracker
from hertzmes.cluster import CLUSTER, DX, PARK, POTA, SOTA, SUMMIT, Spot
from hertzmes.logbook import Qso
from tests.cluster_server import FakeCluster

NOW = float(calendar.timegm((2026, 12, 8, 12, 40, 0)))


def wait(what, seconds=6.0):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if what():
            return True
        time.sleep(0.01)
    return bool(what())


# ---- one line -------------------------------------------------------------------------------------
def at(hhmm):
    return float(calendar.timegm((2026, 12, 8, int(hhmm[:2]), int(hhmm[2:]), 0)))


@pytest.mark.parametrize("line, call, hz, by, comment, when, mode", [
    # DX Spider's columns
    ("DX de K1ABC:     14025.0  DL1XYZ       CW 599 up 1                    1234Z", "DL1XYZ", 14_025_000, "K1ABC",
     "CW 599 up 1", "1234", "CW"),
    # with the spotter's locator after the time
    ("DX de EA5WU:     21295.0  5Z4VJ        tnx QSO 59                     1238Z IM99", "5Z4VJ", 21_295_000, "EA5WU",
     "tnx QSO 59", "1238", "SSB?"),
    # a machine listening (the reverse beacon network), two decimals, many spaces
    ("DX de DK9IP-#:    7003.00  EA4EJR       CW    15 dB  20 WPM  CQ       1239Z", "EA4EJR", 7_003_000, "DK9IP-#",
     "CW 15 dB 20 WPM CQ", "1239", "CW"),
    # no decimals, lower case, a portable callsign
    ("dx de g4abc:      7155  ea8/dl1abc/p  59 in london                   1201z", "EA8/DL1ABC/P", 7_155_000, "G4ABC",
     "59 in london", "1201", "SSB?"),
    # a long spotter runs into the frequency column
    ("DX de PA3ABC-12:144300.0  G4XYZ        JO22<TR>IO91 SSB 55            1210Z", "G4XYZ", 144_300_000, "PA3ABC-12",
     "JO22<TR>IO91 SSB 55", "1210", "SSB"),
    # FT8 said in so many words, bells at the end as nodes send them
    ("DX de W3LPL:     14074.0  JA1ZZZ       FT8 -12 dB 1234 Hz             1240Z\a\a", "JA1ZZZ", 14_074_000, "W3LPL",
     "FT8 -12 dB 1234 Hz", "1240", "FT8"),
    # nothing said: the place in the band is the guess
    ("DX de N5XX:      14074.5  VK9XX                                       1230Z", "VK9XX", 14_074_500, "N5XX", "",
     "1230", "FT8?"),
    ("DX de N5XX:      10136.0  T88AA        tnx                            1230Z", "T88AA", 10_136_000, "N5XX", "tnx",
     "1230", "FT8?"),
    ("DX de N5XX:      28450.0  ZS6AA                                       1230Z TX", "ZS6AA", 28_450_000, "N5XX", "",
     "1230", "SSB?"),
    # a time inside the comment is not the spot's time
    ("DX de K2ZZ:       3795.0  ZL1AA        sked 0600Z tmw                 1231Z", "ZL1AA", 3_795_000, "K2ZZ",
     "sked 0600Z tmw", "1231", "SSB?"),
    # RTTY, FM above 28 MHz, and no colon after the spotter
    ("DX de F5AAA:     14083.5  3B8XF        RTTY loud                      1232Z", "3B8XF", 14_083_500, "F5AAA",
     "RTTY loud", "1232", "RTTY"),
    ("DX de W6ZZZ     145500.0  K6ABC        FM simplex                     1233Z", "K6ABC", 145_500_000, "W6ZZZ",
     "FM simplex", "1233", "FM"),
    # microwaves
    ("DX de DL0XX:  10368100.0  DB0YY        beacon                         1234Z", "DB0YY", 10_368_100_000, "DL0XX",
     "beacon", "1234", ""),
])
def test_spot_lines_as_nodes_send_them(line, call, hz, by, comment, when, mode):
    s = cluster.parse_spot(line, NOW)
    assert s is not None, line
    assert (s.call, s.freq, s.spotter, s.comment) == (call, hz, by, comment)
    assert s.when == at(when) and s.mode_text == mode and s.source == CLUSTER


@pytest.mark.parametrize("line", [
    "", "login: ", "N0ABC de TEST-1  8-Dec-2026 1240Z dxspider >",
    "WWV de VE7CC <12>:   SFI=142, A=8, K=2, No Storms -> No Storms",
    "WCY de DK0WCY-1 <12> : K=2 expK=2 A=9 R=101 SFI=142 SA=qui GMF=qui Au=no",
    "To ALL de K1ABC: anyone hearing the 6 m beacon?",
    "DX de K1ABC:     14025.0",                                       # no station
    "DX de K1ABC:        12.0  DL1XYZ       far too low                 1234Z",
    "DX de K1ABC:     14025.0  TEST         not a callsign              1234Z",
    "DX de K1ABC:     14025.0  12345        not a callsign              1234Z",
    "DX de K1ABC:     abcde    DL1XYZ       no frequency                1234Z",
    "Hello N0ABC, DX de nothing at all",
    "\xff\xfb\x01\x07\x07",
])
def test_everything_else_is_ignored(line):
    assert cluster.parse_spot(line, NOW) is None


def test_a_time_of_day_is_the_one_nearest_to_now():
    just_after_midnight = float(calendar.timegm((2026, 12, 9, 0, 2, 0)))
    s = cluster.parse_spot("DX de K1ABC:     14025.0  DL1XYZ       CW                             2358Z", just_after_midnight)
    assert just_after_midnight - s.when == 240                      # yesterday's 2358, four minutes ago
    s = cluster.parse_spot("DX de K1ABC:     14025.0  DL1XYZ       CW                             1245Z", NOW)
    assert s.when == NOW                                            # a node's clock five minutes fast: never in the future
    s = cluster.parse_spot("DX de K1ABC:     14025.0  DL1XYZ       CW and no time at all", NOW)
    assert s.when == NOW and s.comment == "CW and no time at all"


def test_modes_from_words_and_from_the_place_in_the_band():
    assert cluster.mode_of("CQ CQ 22 WPM", 14_030_000) == ("CW", False)
    assert cluster.mode_of("usb big signal", 14_200_000) == ("SSB", False)
    assert cluster.mode_of("FT4", 14_080_000) == ("FT4", False)
    assert cluster.mode_of("heard FM QSO", 14_200_000) == ("SSB", True)       # FM is not believed on 20 m
    assert cluster.mode_of("", 14_010_000) == ("CW", True)
    assert cluster.mode_of("", 14_090_000) == ("DIGI", True)
    assert cluster.mode_of("", 146_520_000) == ("FM", True)
    assert cluster.mode_of("", 9_500_000) == ("", False)                      # not an amateur band: no guess
    assert cluster.mode_of("whatever", 7_150_000, "SSB") == ("SSB", False)    # a list that names the mode
    assert cluster.mode_of("", 7_150_000, "") == ("SSB", True)
    # ... and the radio mode each is heard in
    spot = lambda mode, hz: Spot("K1ABC", hz, mode=mode)
    assert cluster.rig_mode(spot("SSB", 7_150_000)) == "LSB" and cluster.rig_mode(spot("SSB", 14_200_000)) == "USB"
    assert cluster.rig_mode(spot("SSB", 5_357_000)) == "USB"                  # 60 m is upper sideband
    assert cluster.rig_mode(spot("FT8", 7_074_000)) == "DATA-U" and cluster.rig_mode(spot("CW", 7_010_000)) == "CW"
    assert cluster.rig_mode(spot("", 7_010_000)) == ""
    assert cluster.log_mode(spot("PSK", 14_070_000)) == "PSK31" and cluster.log_mode(spot("DIGI", 14_090_000)) == ""


def test_parks_and_summits_named_in_a_cluster_comment():
    assert cluster.reference("POTA US-1234 CQ") == (PARK, "US-1234")
    assert cluster.reference("K-4567 pota") == (PARK, "K-4567")
    assert cluster.reference("cq pota") == (PARK, "")
    assert cluster.reference("POTA DLFF-0123") == (PARK, "DLFF-0123")
    assert cluster.reference("SOTA W4C/CM-001 5w") == (SUMMIT, "W4C/CM-001")
    assert cluster.reference("g/ld-003 59") == (SUMMIT, "G/LD-003")
    assert cluster.reference("IOTA EU-005") == (DX, "")
    assert cluster.reference("599-0012 tnx") == (DX, "")
    s = cluster.parse_spot("DX de K1ABC:     14285.0  W4XYZ/P      POTA US-0680 SSB               1234Z", NOW)
    assert (s.kind, s.ref, s.mode) == (PARK, "US-0680", "SSB")


# ---- the store ---------------------------------------------------------------------------------------
def test_the_store_keeps_the_newest_of_each_station_on_each_band():
    store = cluster.Store()
    seen = []
    store.listeners.append(lambda changed, removed: seen.append(([s.call for s in changed], list(removed))))
    a = Spot("DL1XYZ", 14_025_000, "K1ABC", "CW", NOW - 600)
    assert store.add(a, NOW) and len(store) == 1
    assert not store.add(Spot("DL1XYZ", 14_026_000, "K2AAA", "older", NOW - 900), NOW)      # older: changes nothing
    assert store.get(a.key).freq == 14_025_000
    assert store.add(Spot("DL1XYZ", 14_030_000, "K3BBB", "moved", NOW - 60), NOW)           # newer: takes its place
    assert store.add(Spot("DL1XYZ", 7_010_000, "K3BBB", "", NOW - 30), NOW)                 # another band: kept beside it
    assert store.add(Spot("JA1ZZZ", 14_074_000, "W3LPL", "FT8", NOW - 10), NOW)
    assert [s.call + " " + s.band for s in store.all()] == ["JA1ZZZ 20m", "DL1XYZ 40m", "DL1XYZ 20m"]
    assert not store.add(Spot("ZZ9ZZ", 14_000_000, when=NOW - 4000), NOW)                   # too old to take at all
    assert seen[0] == (["DL1XYZ"], []) and len(seen) == 4
    # the same thing again changes nothing, and nobody is told
    assert not store.add(Spot("JA1ZZZ", 14_074_000, "W3LPL", "FT8", NOW - 10), NOW) and len(seen) == 4


def test_ageing_filters_and_taking_out():
    store = cluster.Store()
    store.update([Spot("DL1XYZ", 14_025_000, when=NOW - 3000, needed=cluster.NEW_BAND),
                  Spot("JA1ZZZ", 14_074_000, when=NOW - 1000, source=POTA, kind=PARK, ref="JP-0001"),
                  Spot("G4ABC", 7_150_000, when=NOW - 100, kind=SUMMIT, ref="G/LD-001"),
                  Spot("VK2AA", 21_300_000, when=NOW - 50, needed=cluster.NEW_COUNTRY)], now=NOW)
    calls = lambda **k: [s.call for s in store.select(now=NOW, **k)]
    assert calls() == ["VK2AA", "G4ABC", "JA1ZZZ", "DL1XYZ"]
    assert calls(band="20m") == ["JA1ZZZ", "DL1XYZ"] and calls(band="15m") == ["VK2AA"] and calls(band="6m") == []
    assert calls(kind=PARK) == ["JA1ZZZ"] and calls(kind=SUMMIT) == ["G4ABC"] and calls(kind=DX) == ["VK2AA", "DL1XYZ"]
    assert calls(max_age_s=900) == ["VK2AA", "G4ABC"] and calls(max_age_s=1800) == ["VK2AA", "G4ABC", "JA1ZZZ"]
    assert calls(needed_only=True) == ["VK2AA", "DL1XYZ"]
    assert calls(band="20m", needed_only=True, max_age_s=3600) == ["DL1XYZ"]
    assert [s.call for s in store.between(14_000_000, 14_100_000)] == ["JA1ZZZ", "DL1XYZ"]
    gone = []
    store.listeners.append(lambda changed, removed: gone.extend(removed))
    assert store.prune(NOW + 700) == 1 and calls() == ["VK2AA", "G4ABC", "JA1ZZZ"]      # an hour old: forgotten
    store.clear(POTA)
    assert [s.call for s in store.all()] == ["VK2AA", "G4ABC"]
    assert gone == [("DL1XYZ", "20m"), ("JA1ZZZ", "20m")]
    store.clear()
    assert len(store) == 0


def test_a_park_stays_a_park_when_someone_spots_it_without_saying_so():
    store = cluster.Store()
    store.add(Spot("W4XYZ", 14_285_000, when=NOW - 300, source=POTA, kind=PARK, ref="US-0680", ref_name="Big South Fork"), NOW)
    store.add(Spot("W4XYZ", 14_285_500, "K1ABC", "59 in MA", NOW - 60), NOW)
    s = store.get(("W4XYZ", "20m"))
    assert (s.kind, s.ref, s.ref_name, s.comment, s.source) == (PARK, "US-0680", "Big South Fork", "59 in MA", CLUSTER)
    store.add(Spot("W4XYZ", 14_200_000, "K1ABC", "now here", NOW - 10), NOW)             # moved 85 kHz: a spot of its own
    assert store.get(("W4XYZ", "20m")).kind == DX
    # the list says the operator has stopped: taken out
    store.add(Spot("W4XYZ", 14_200_000, when=NOW, source=POTA, kind=PARK, gone=True), NOW)
    assert store.get(("W4XYZ", "20m")) is None


# ---- needed, against a small log ----------------------------------------------------------------------
def small_log():
    worked = tracker.Worked(dxcc.load())
    worked.load([Qso("DL1ABC", 14_074_000, "FT8"), Qso("K1ABC", 7_074_000, "FT8"), Qso("K9ZZZ", 14_250_000, "SSB")])
    return worked


def test_new_country_and_new_band_against_the_log():
    worked = small_log()
    assert cluster.needed("DL5XYZ", 14_025_000, worked) == ("", "Fed. Rep. of Germany")          # worked on 20 m
    assert cluster.needed("DL5XYZ", 7_025_000, worked) == (cluster.NEW_BAND, "Fed. Rep. of Germany")
    assert cluster.needed("W1AW", 7_030_000, worked) == ("", "United States")
    assert cluster.needed("W1AW", 21_030_000, worked) == (cluster.NEW_BAND, "United States")
    assert cluster.needed("JA1ZZZ", 14_074_000, worked) == (cluster.NEW_COUNTRY, "Japan")
    assert cluster.needed("JA1ZZZ", 9_500_000, worked) == (cluster.NEW_COUNTRY, "Japan")
    assert cluster.needed("DL5XYZ", 9_500_000, worked) == ("", "Fed. Rep. of Germany")           # no band: no NEW BAND
    assert cluster.needed("K1ABC/MM", 14_025_000, worked) == ("", "")                            # at sea: no country
    assert cluster.needed("JA1ZZZ", 14_074_000, None) == ("", "")
    empty = tracker.Worked(dxcc.load())
    assert cluster.needed("W1AW", 7_030_000, empty)[0] == cluster.NEW_COUNTRY                    # an empty log needs it all


def make_hub(settings, worked=None):
    hub = cluster.Hub(lambda key: cluster.DEFAULTS.get(key) if settings.get(key) is None else settings.get(key),
                      lambda: worked, now=lambda: NOW)
    hub.woken = 0

    def wake():
        hub.woken += 1
    hub.wake = wake
    return hub


def test_the_hub_marks_spots_and_alerts_once_an_hour_for_a_new_country():
    worked = small_log()
    hub = make_hub({}, worked)
    fresh = hub.take([Spot("JA1ZZZ", 14_074_000, "W3LPL", "FT8", NOW - 60, mode="FT8"),
                      Spot("DL5XYZ", 7_010_000, "K1ABC", "CW", NOW - 30, mode="CW"),
                      Spot("K4XYZ", 14_250_000, "K1ABC", "", NOW - 20)])
    assert [(s.call, s.needed, s.country) for s in fresh] == [
        ("JA1ZZZ", cluster.NEW_COUNTRY, "Japan"), ("DL5XYZ", cluster.NEW_BAND, "Fed. Rep. of Germany"),
        ("K4XYZ", "", "United States")]
    due = hub.due_alerts(fresh, NOW)
    assert [s.call for s in due] == ["JA1ZZZ"]
    assert cluster.alert_text(due) == "NEW COUNTRY Japan: JA1ZZZ on 14074.0 kHz FT8"
    assert hub.due_alerts(fresh, NOW + 600) == []                                # the same station: not again so soon
    assert [s.call for s in hub.due_alerts(fresh, NOW + 3700)] == ["JA1ZZZ"]
    # the contact is logged: the mark goes, and those who draw the spots are told which changed
    told = []
    hub.store.listeners.append(lambda changed, removed: told.append([(s.call, s.needed) for s in changed]))
    worked.load([Qso("DL1ABC", 14_074_000, "FT8"), Qso("K1ABC", 7_074_000, "FT8"), Qso("K9ZZZ", 14_250_000, "SSB"),
                 Qso("JA1ZZZ", 14_074_000, "FT8")])
    hub.remark()
    assert told == [[("JA1ZZZ", "")]]
    many = [Spot(f"JA{n}AAA", 14_074_000, mode="FT8", needed=cluster.NEW_COUNTRY, country="Japan") for n in range(5)]
    assert cluster.alert_text(many).endswith("(+2 more)")


# ---- the client against the stand-in node ----------------------------------------------------------------
def fast(client):
    client.retry_s, client.retry_max_s, client.login_s, client.prompt_quiet_s = 0.2, 0.4, 0.6, 0.5
    client.answer_quiet_s = 0.1
    return client


def test_login_spots_and_a_dropped_connection_picked_up_again():
    node = FakeCluster()
    spots, states = [], []
    client = fast(cluster.Client("n0abc/p", node.host, node.port, spots.append, states.append))
    try:
        client.start()
        assert wait(lambda: client.connected and node.online)
        assert node.logins == ["N0ABC"]                                  # the callsign, without the /P, and once
        assert states[:2] == [f"connecting to {node.addr}", f"connected to {node.addr}"]
        node.spot("K1ABC", 14025.0, "DL1XYZ", "CW 599 up 1")
        node.send("WWV de VE7CC <12>:   SFI=142, A=8, K=2, No Storms -> No Storms")
        node.send("To ALL de K1ABC: hello")
        node.spot("W3LPL-#", 7003.0, "EA4EJR", "CW 15 dB 20 WPM CQ")
        node.send("DX de F5AAA:     14205.0  3B8XF        caf\xe9 au lait 59".encode("latin-1") + b"   1232Z\r\n")
        assert wait(lambda: len(spots) == 3), spots
        assert [(s.call, s.freq, s.mode) for s in spots] == [("DL1XYZ", 14_025_000, "CW"), ("EA4EJR", 7_003_000, "CW"),
                                                             ("3B8XF", 14_205_000, "SSB")]
        assert spots[2].comment == "caf\xe9 au lait 59" and client.count == 3
        # the node hangs up: said in words, and it is back by itself
        node.drop()
        assert wait(lambda: any(s.startswith("lost: the node closed the connection") for s in states)), states
        assert wait(lambda: node.connections == 2 and client.connected and node.online), states
        node.spot("K1ABC", 21025.0, "ZS6AA", "CW")
        assert wait(lambda: len(spots) == 4)
        assert node.logins == ["N0ABC", "N0ABC"] and node.others() == []        # nothing but the callsign was ever sent
        # an empty line now and then keeps the connection, and that is all that is ever sent
        client.keepalive_s = 0.3
        assert wait(lambda: node.lines.count("") >= 2)
        assert node.others() == []
        with pytest.raises(ValueError):
            client._send("DX 14025.0 DL1XYZ this must never go out")
        with pytest.raises(ValueError):
            client._send("set/ft8")
    finally:
        client.stop()
        node.close()
    assert client.state == "stopped" and not client.running and states[-1] == "stopped"


def test_a_node_that_asks_on_a_line_of_its_own_and_then_waits():
    node = FakeCluster(greeting="Welcome\r\nPlease enter your call:\r\n", prompt="")
    client = fast(cluster.Client("N0ABC", node.host, node.port))
    try:
        client.start()
        assert wait(lambda: client.connected and node.logins == ["N0ABC"])
    finally:
        client.stop()
        node.close()


def test_something_that_never_asks_for_a_callsign_is_told_nothing():
    node = FakeCluster(greeting="SSH-2.0-OpenSSH_9.6\r\n", prompt="")
    states = []
    client = fast(cluster.Client("N0ABC", node.host, node.port, on_state=states.append))
    client.greeting_s = 0.6
    try:
        client.start()
        assert wait(lambda: any("did not ask for a callsign" in s for s in states)), states
        assert node.raw == b"" and not client.connected
    finally:
        client.stop()
        node.close()


@pytest.mark.parametrize("how, words", [("password", "asks for a password"), ("refuse", "did not accept the callsign N0ABC")])
def test_a_node_that_will_not_have_the_station_is_not_asked_again(how, words):
    node = FakeCluster()
    setattr(node, how, True)
    states = []
    client = fast(cluster.Client("N0ABC", node.host, node.port, on_state=states.append))
    try:
        client.start()
        assert wait(lambda: any(s.startswith("refused: ") and words in s for s in states)), states
        time.sleep(1.0)                                                  # longer than the retry wait
        assert node.connections == 1 and node.logins == ["N0ABC"] and node.others() == []
        assert not client.connected
    finally:
        client.stop()
        node.close()


def test_nothing_listening_is_said_in_words_and_tried_again():
    node = FakeCluster()
    node.close()                                                         # the port is free again: nobody there
    states = []
    client = fast(cluster.Client("N0ABC", "127.0.0.1", node.port, on_state=states.append))
    client.connect_s = 1.0
    try:
        client.start()
        assert wait(lambda: len([s for s in states if s.startswith("lost: ")]) >= 2, 12), states
        assert "trying again in" in states[1]
    finally:
        client.stop()


def test_callsigns_and_addresses():
    assert cluster.login_callsign(" kn4abc/p ") == "KN4ABC" and cluster.login_callsign("PJ4/K1ABC") == "K1ABC"
    for bad in ("", "NOCALL", "12345", "K1", "K1ABC; set/ft8"):
        with pytest.raises(ValueError):
            cluster.login_callsign(bad)
    assert cluster.parse_addr("") == ("dxc.ve7cc.net", 23) and cluster.parse_addr("dxc.example.net") == ("dxc.example.net", 23)
    assert cluster.parse_addr(" 127.0.0.1:7300 ") == ("127.0.0.1", 7300)
    for bad in ("host:port", "bad host:23", ":7300", "host:0", "host:99999", "http://x:1"):
        with pytest.raises(ValueError):
            cluster.parse_addr(bad)


# ---- the hub: switches, the queue from the threads, and the lists ----------------------------------------
POTA_ROWS = [      # as https://api.pota.app/spot/activator answered on 2026-12-08 (callsigns changed)
    {"spotId": 62354847, "activator": "OZ/DL6ZZZ", "frequency": "21044", "mode": "CW", "reference": "DK-0205",
     "parkName": None, "spotTime": "2026-12-08T12:32:20", "spotter": "RN4ZZ-#", "comments": "RBN 7 dB 21 WPM via RN4ZZ-#",
     "source": "RBN", "invalid": None, "name": "Smålandsfarvandet nord for Lolland", "locationDesc": "DK-SL",
     "grid4": "JO54", "grid6": "JO54ws", "latitude": 54.7538, "longitude": 11.8573, "count": 4, "expire": 1426},
    {"spotId": 62354236, "activator": "G4ZZZ/P", "frequency": "7074", "mode": "FT8", "reference": "GB-5102",
     "parkName": None, "spotTime": "2026-12-08T12:09:29", "spotter": "G4ZZZ", "comments": "QRT", "source": "Web",
     "invalid": None, "name": "Castle Hill NNR", "locationDesc": "GB-BNH,GB-ESX", "grid4": "IO90", "grid6": "IO90xu",
     "latitude": 50.8475, "longitude": -0.054591, "count": 10, "expire": 55},
    {"spotId": 62354999, "activator": "K4ZZZ", "frequency": "14268.5", "mode": "", "reference": "US-0680",
     "parkName": None, "spotTime": "2026-12-08T12:37:15", "spotter": "N9ZZZ", "comments": "5x7 in IL", "source": "Web",
     "invalid": None, "name": "Big South Fork National River", "locationDesc": "US-KY,US-TN", "grid4": "EM76",
     "grid6": "EM76cl", "latitude": 36.5, "longitude": -84.7, "count": 2, "expire": 1700},
    {"spotId": 1, "activator": "K5ZZZ", "frequency": "14250", "mode": "SSB", "reference": "US-0001", "invalid": True},
    {"spotId": 2, "activator": "", "frequency": "14250", "mode": "SSB", "reference": "US-0002"},
    {"spotId": 3, "activator": "K6ZZZ", "frequency": "", "mode": "SSB", "reference": "US-0003"},
    "not a row at all",
]
SOTA_ROWS = [      # the layout of the record https://api2.sota.org.uk/api/spots/20/all answered with on 2026-12-08
    {"id": 123, "userID": 9, "timeStamp": "2026-12-08T12:30:05.123", "comments": "cq sota", "callsign": "G4ZZZ",
     "associationCode": "G", "summitCode": "LD-003", "activatorCallsign": "M0ZZZ/P", "activatorName": "A N Other",
     "frequency": "7.032", "mode": "cw", "summitDetails": "Helvellyn, 950m, 10 points", "highlightColor": None},
    # ... and the record itself: the address is withdrawn
    {"id": None, "userID": None, "timeStamp": "2026-12-08T11:38:52", "comments": "This API endpoint is deprecated.",
     "callsign": None, "associationCode": "DEPRECATED", "summitCode": "DEPRECATED", "activatorCallsign": "DEPRECATED",
     "activatorName": None, "frequency": "", "mode": "", "summitDetails": "DEPRECATED", "highlightColor": None},
]


def test_the_parks_list_in_its_real_layout():
    spots = cluster.park_spots(POTA_ROWS, NOW)
    assert [(s.call, s.freq, s.mode_text, s.ref, s.kind, s.source, s.gone) for s in spots] == [
        ("OZ/DL6ZZZ", 21_044_000, "CW", "DK-0205", PARK, POTA, False),
        ("G4ZZZ/P", 7_074_000, "FT8", "GB-5102", PARK, POTA, True),                   # QRT: has stopped
        ("K4ZZZ", 14_268_500, "SSB?", "US-0680", PARK, POTA, False)]                  # no mode given: a guess
    assert spots[0].when == at("1232") + 20 and spots[0].ref_name.startswith("Smålandsfarvandet")
    assert spots[0].spotter == "RN4ZZ-#" and spots[2].comment == "5x7 in IL"
    assert cluster.park_spots({"message": "error"}, NOW) == [] and cluster.park_spots(None, NOW) == []


def test_the_summits_layout_and_the_withdrawn_address():
    spots = cluster.summit_spots(SOTA_ROWS, NOW)
    assert [(s.call, s.freq, s.mode, s.ref, s.kind, s.source, s.spotter) for s in spots] == [
        ("M0ZZZ/P", 7_032_000, "CW", "G/LD-003", SUMMIT, SOTA, "G4ZZZ")]
    assert spots[0].ref_name == "Helvellyn, 950m, 10 points" and spots[0].when == at("1230") + 5
    # nothing reads that list as the program stands: there is no address for it
    assert cluster.SOTA_URL == "" and cluster.DEFAULTS["sota_url"] == ""
    hub = make_hub({"sota_spots": True})
    hub.apply()
    assert hub.pollers == {} and hub.state[SOTA] == "not available" and not hub.active


def test_everything_is_off_until_switched_on_and_gone_when_switched_off(monkeypatch):
    asked = []

    def fetch(url, timeout=20.0):
        asked.append(url)
        return POTA_ROWS
    monkeypatch.setattr(cluster, "fetch_json", fetch)
    node = FakeCluster()
    settings = {"callsign": "N0ABC", "cluster_addr": node.addr}
    hub = make_hub(settings, small_log())
    try:
        hub.apply()                                                      # nothing is switched on: nothing happens
        time.sleep(0.3)
        assert not hub.active and node.connections == 0 and asked == []
        assert hub.state == {CLUSTER: "off", POTA: "off", SOTA: "off"}
        # the cluster
        settings["cluster_on"] = True
        hub.apply()
        fast(hub.client)
        assert wait(lambda: node.online)
        node.spot("K1ABC", 14025.0, "JA1ZZZ", "CW", "1238")
        node.spot("K1ABC", 7010.0, "DL5XYZ", "CW", "1238")
        assert wait(lambda: hub.woken >= 3)                              # the threads only pass the word on
        assert len(hub.store) == 0                                       # ... nothing is in the store until it is drained
        assert wait(lambda: len(hub.drain()) + len(hub.store) >= 2 and len(hub.store) == 2)
        assert hub.state[CLUSTER] == f"connected to {node.addr}"
        assert {s.call: s.needed for s in hub.store.all()} == {"JA1ZZZ": cluster.NEW_COUNTRY, "DL5XYZ": cluster.NEW_BAND}
        # the parks: read once at the start, the one that has stopped left out
        settings["pota_spots"] = True
        hub.apply()
        assert wait(lambda: hub.pollers[POTA].polls == 1)
        fresh = hub.drain()
        assert asked == [cluster.POTA_URL] and sorted(s.call for s in fresh) == ["K4ZZZ", "OZ/DL6ZZZ"]
        assert hub.state[POTA] == "2 on the air at 1240Z", hub.state       # the one that has stopped is not counted
        assert len(hub.store) == 4
        assert hub.pollers[POTA].every_s == 120 and cluster.Poller("x", "u", None, every_s=1).every_s == 60
        # the list no longer names one: it goes, and so does one that says QRT
        hub.take(cluster.park_spots(POTA_ROWS[2:3], NOW), POTA, whole=True)
        assert sorted(s.call for s in hub.store.all() if s.source == POTA) == ["K4ZZZ"]
        # switched off: each takes its own spots with it
        settings["cluster_on"] = False
        hub.apply()
        assert hub.client is None and [s.call for s in hub.store.all()] == ["K4ZZZ"] and hub.state[CLUSTER] == "off"
        assert wait(lambda: not node.online)
        settings["pota_spots"] = False
        hub.apply()
        assert len(hub.store) == 0 and not hub.active and hub.state[POTA] == "off"
        node.spot("K1ABC", 14025.0, "ZS6AA", "CW", "1239")
        time.sleep(0.3)
        assert hub.drain() == [] and len(hub.store) == 0
    finally:
        hub.stop()
        node.close()


def test_a_list_that_cannot_be_read_says_so_and_the_cluster_needs_a_callsign(monkeypatch):
    with pytest.raises(ValueError):
        cluster.fetch_json("file:///c:/windows/win.ini")                 # only web addresses are ever opened

    def fetch(url, timeout=20.0):
        raise TimeoutError
    monkeypatch.setattr(cluster, "fetch_json", fetch)
    settings = {"pota_spots": True, "cluster_on": True, "callsign": ""}
    hub = make_hub(settings)
    try:
        hub.apply()
        assert hub.client is None and "needs the station's callsign" in hub.state[CLUSTER]
        assert wait(lambda: hub.pollers[POTA].polls == 1)
        hub.drain()
        assert hub.state[POTA] == "lost: no answer" and len(hub.store) == 0
        settings.update(callsign="N0ABC", cluster_addr="not an address")
        hub.apply()
        assert hub.client is None and "is not an address" in hub.state[CLUSTER]
    finally:
        hub.stop()


def test_settings_have_defaults_that_switch_everything_off():
    class Settings(dict):
        pass
    s = Settings()
    assert cluster.setting(s, "cluster_on") is False and cluster.setting(s, "pota_spots") is False
    assert cluster.setting(s, "sota_spots") is False and cluster.setting(s, "cluster_alert") is False
    assert cluster.setting(s, "cluster_addr") == cluster.ADDR and cluster.setting(s, "spots_age_min") == 30
    s["cluster_addr"] = "x:1"
    assert cluster.setting(s, "cluster_addr") == "x:1"
