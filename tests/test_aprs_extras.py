"""APRS objects written, packets read from an internet feed's lines, and the symbol table.
The Mic-E line is the packet Ham::APRS::FAP is tested with (as in test_ax25.py); the others
are made up for these tests."""

import calendar

import pytest

from hertzmes import aprs_symbols, ax25
from hertzmes.ax25 import Frame, parse_aprs, parse_tnc2

LAT, LON = 49 + 3.50 / 60, -(72 + 1.75 / 60)        # 4903.50N 07201.75W
WHEN = calendar.timegm((2026, 12, 9, 23, 45, 30))   # the 9th at 23:45 UTC


# ----------------------------------------------------------------------------- objects

def test_an_object_is_written_as_the_specification_has_it():
    info = ax25.object_info("LEADER", LAT, LON, "/>", "088/036", when=WHEN)
    assert info == b";LEADER   *092345z4903.50N/07201.75W>088/036"
    assert ax25.object_info("LEADER", LAT, LON, "/>", alive=False, when=WHEN) == \
        b";LEADER   _092345z4903.50N/07201.75W>"


def test_an_object_comes_back_through_the_reader():
    info = ax25.object_info("Check 3", 37.1289, -84.0833, "/A", "water and first aid", when=WHEN)
    r = parse_aprs(ax25.aprs_frame("N0ABC", info))
    assert (r.kind, r.name, r.alive, r.symbol, r.text) == ("object", "Check 3", True, "/A", "water and first aid")
    assert (r.source, r.timestamp) == ("N0ABC", "092345z")
    assert r.lat == pytest.approx(37.1289, abs=1e-4) and r.lon == pytest.approx(-84.0833, abs=1e-4)
    r = parse_aprs(ax25.aprs_frame("N0ABC", ax25.object_info("Check 3", 37.1289, -84.0833, alive=False)))
    assert (r.kind, r.name, r.alive) == ("object", "Check 3", False)
    assert r.symbol == "//" and aprs_symbols.shape(r.symbol) == "dot"       # the symbol when none is given
    assert len(r.timestamp) == 7 and r.timestamp.endswith("z")              # now, UTC
    # south and east, a name of nine characters, a name that is one character
    r = parse_aprs(ax25.aprs_frame("N0ABC", ax25.object_info("123456789", -33.5, 151.25, "\\L", "light")))
    assert (r.name, r.symbol, r.text) == ("123456789", "\\L", "light")
    assert r.lat == pytest.approx(-33.5) and r.lon == pytest.approx(151.25)
    assert parse_aprs(ax25.aprs_frame("N0ABC", ax25.object_info(" x ", 1.0, 1.0))).name == "x"
    # the frame an object travels in can go on the air
    assert Frame.decode(ax25.aprs_frame("N0ABC", info).encode()).info == info


def test_an_object_that_cannot_be_written_is_refused():
    for name in ("", "   ", "1234567890", "café", "a\tb", "a\x7fb"):
        with pytest.raises(ValueError):
            ax25.object_info(name, LAT, LON)
    with pytest.raises(ValueError):
        ax25.object_info("X", 91.0, 0.0)
    with pytest.raises(ValueError):
        ax25.object_info("X", LAT, LON, "/")
    with pytest.raises(ValueError):
        ax25.object_info("X", LAT, LON, comment="x" * 44)


# ----------------------------------------------------------------------------- lines from the internet

def test_a_line_heard_on_the_air_and_gated():
    f = parse_tnc2("N0ABC-9>APZHMZ,WIDE1-1,KY4DIG*,WIDE2-1,qAR,N0GATE:!4903.50N/07201.75W>Test\r\n")
    assert (f.source, f.dest, f.path) == ("N0ABC-9", "APZHMZ", ["WIDE1-1", "KY4DIG*", "WIDE2-1"])
    assert f.info == b"!4903.50N/07201.75W>Test" and (f.control, f.pid) == (ax25.UI, ax25.NO_LAYER_3)
    r = parse_aprs(f)
    assert (r.kind, r.source, r.symbol, r.text) == ("position", "N0ABC-9", "/>", "Test")
    assert r.lat == pytest.approx(LAT) and r.lon == pytest.approx(LON)
    assert Frame.decode(f.encode()) == f                 # what is left is a frame a radio could send


def test_what_the_internet_added_to_the_path_is_dropped():
    f = parse_tnc2("K1ABC>APRS,TCPIP*,qAC,T2TEST:>on the internet only")
    assert f.path == [] and parse_aprs(f).kind == "status" and parse_aprs(f).text == "on the internet only"
    assert Frame.decode(f.encode()) == f
    assert parse_tnc2("K1ABC>APRS,TCPXX*,qAX,T2TEST:>x").path == []
    assert parse_tnc2("K1ABC>APRS,qAS,N0GATE:>x").path == []
    # a trace after qAI, a lower-case hop, and things no radio path could hold
    f = parse_tnc2("K1ABC>APRS,wide2-2,NOT_A_CALL,TOOLONGCALL,W1XYZ-16,qAI,K1ABC,T2A,T2B:>x")
    assert f.path == ["WIDE2-2"]
    f = parse_tnc2("K1ABC>APRS," + ",".join(f"DIGI{n}*" for n in range(12)) + ",qAR,N0GATE:>x")
    assert len(f.path) == ax25.MAX_DIGIS and Frame.decode(f.encode()) == f


def test_the_information_is_kept_whatever_it_holds():
    f = parse_tnc2("N0ABC>APRS,qAR,N0GATE::K1ABC    :a:b>c,d{12")
    r = parse_aprs(f)                                    # colons, commas and > after the first colon are text
    assert (r.kind, r.addressee, r.text, r.msgid) == ("message", "K1ABC", "a:b>c,d", "12")
    line = "OH7LZB-2>TQ4W2V,WIDE2-1,qAo,OH7LZB:`c51!f?>/]\"3x}="
    r = parse_aprs(parse_tnc2(line))                     # Mic-E: the destination holds the latitude
    assert (r.kind, r.symbol, r.course, r.mice) == ("position", "/>", 35, "En Route")
    assert r.lat == pytest.approx(41.7877, abs=5e-5) and r.lon == pytest.approx(-71.4202, abs=5e-5)
    # UTF-8 text, whichever way the line was turned into characters
    raw = "N0ABC>APRS,qAR,N0GATE:>café €5".encode("utf-8")
    for line in (raw.decode("latin-1"), raw.decode("utf-8")):
        assert parse_tnc2(line).info == raw.split(b":", 1)[1]
        assert parse_aprs(parse_tnc2(line)).text == "café €5"
    # a byte that is not UTF-8 is read as Latin-1, as on the air
    assert parse_aprs(parse_tnc2("N0ABC>APRS:>caf\xe9")).text == "café"
    # names only the internet allows are kept for the reader, though no radio could send them
    f = parse_tnc2("N0ABC-AB>APRS,qAC,T2TEST:>hello")
    assert parse_aprs(f).source == "N0ABC-AB"
    with pytest.raises(ValueError):
        f.encode()
    assert parse_aprs(parse_tnc2("N0ABC>APRS:")).kind == "other"
    r = parse_aprs(parse_tnc2("N0ABC>APRS:}K1ABC>APRS,TCPIP,N0ABC*:>inside"))      # a packet inside a packet is opened
    assert (r.kind, r.source, r.gate, r.text) == ("status", "K1ABC", "N0ABC", "inside")


def test_an_object_written_here_is_read_from_a_feed_line():
    info = ax25.object_info("NET", 37.1289, -84.0833, comment="Tuesday 8 pm", when=WHEN)
    r = parse_aprs(parse_tnc2("N0ABC>APZHMZ,TCPIP*,qAC,T2TEST:" + info.decode("ascii")))
    assert (r.kind, r.name, r.alive, r.text, r.timestamp) == ("object", "NET", True, "Tuesday 8 pm", "092345z")


def test_what_is_not_a_packet_is_refused():
    for line in ("", "\r\n", "   ", "# aprsc 2.1.19 3 Dec 2026 12:00:00 GMT T2TEST 127.0.0.1:14580",
                 "# logresp N0ABC unverified, server T2TEST", "no packet here", "N0ABC>APRS no colon",
                 "N0ABC:>APRS", ">APRS:x", "N0ABC>:x", "N0 ABC>APRS:x", "N0ABC>AP RS:x", "TOOLONGNAME>APRS:x",
                 " N0ABC>APRS:x"):
        with pytest.raises(ValueError):
            parse_tnc2(line)


# ----------------------------------------------------------------------------- symbols

def test_the_everyday_symbols_have_names_and_shapes():
    want = {"/>": ("Car", "car"), "/-": ("House", "house"), "/[": ("Person on foot", "person"),
            "/#": ("Digipeater", "digi"), "/_": ("Weather station", "weather"), "/k": ("Truck", "car"),
            "/v": ("Van", "car"), "/b": ("Bicycle", "person"), "/s": ("Power boat, ship", "boat"),
            "/Y": ("Sailing boat", "boat"), "/'": ("Small aircraft", "air"), "/^": ("Large aircraft", "air"),
            "/X": ("Helicopter", "air"), "/O": ("Balloon", "balloon"), "/r": ("Repeater", "digi"),
            "/j": ("Jeep", "car"), "//": ("Red dot", "dot"), "\\&": ("Gateway (igate)", "digi"),
            "\\_": ("Weather station with a digipeater", "weather"), "\\t": ("Tornado", "weather")}
    for symbol, (name, kind) in want.items():
        assert (aprs_symbols.describe(symbol), aprs_symbols.shape(symbol)) == (name, kind), symbol


def test_a_symbol_with_a_character_written_over_it():
    assert aprs_symbols.describe("S#") == "Digipeater (alternate), marked S"
    assert aprs_symbols.shape("S#") == "digi"
    assert aprs_symbols.describe("3>") == "Car (alternate), marked 3" and aprs_symbols.shape("3>") == "car"
    assert aprs_symbols.describe("Z~") == "" and aprs_symbols.shape("Z~") == "dot"


def test_a_symbol_nobody_knows_is_a_dot_without_a_name():
    for symbol in ("", "/", "/>>", "/~", "\\~", "a>", "$>", "é>", None, 7):
        assert aprs_symbols.describe(symbol) == "" and aprs_symbols.shape(symbol) == "dot", symbol


def test_the_table_and_the_choices_hang_together():
    assert set(aprs_symbols.SHAPES) == {"car", "house", "person", "digi", "weather", "boat", "air", "balloon", "dot"}
    for symbol, (name, kind) in aprs_symbols._TABLE.items():
        assert len(symbol) == 2 and symbol[0] in "/\\" and "!" <= symbol[1] <= "~"
        assert name and kind in aprs_symbols.SHAPES
    assert {kind for _, kind in aprs_symbols._TABLE.values()} == set(aprs_symbols.SHAPES)
    choices = aprs_symbols.CHOICES
    assert 10 <= len(choices) <= 16 and len({s for s, _ in choices}) == len(choices)
    assert choices[0] == ("/-", "House") and ("/>", "Car") in choices and ("/[", "Person on foot") in choices
    for symbol, name in choices:
        assert symbol[0] == "/" and aprs_symbols.describe(symbol) == name
        ax25.position_info(1.0, 1.0, symbol)             # every choice can be sent


# ---- whose message is it: whole callsigns, suffix and all (KN4VFF-3 to KN4VFF did not arrive, 2026-12-20) ----
def _station(callsign, ssid=""):
    from types import SimpleNamespace as NS
    from hertzmes.ui.context import Ctx
    said = []
    me = NS(settings={"callsign": callsign, "aprs_ssid": ssid}, aprs_mail=[], _aprs_seen={}, same_aprs=Ctx.same_aprs,
            inspect=lambda text: None, play_alert=lambda kind: None, info=said.append,
            nicknames=NS(named=lambda call: call), aprsInbox=NS(emit=lambda: None), acks=[])
    me.aprsAckWanted = NS(emit=lambda call, msgid: me.acks.append((call, msgid)))
    me.notes = []
    me.aprs_note = me.notes.append
    me.aprs_call = lambda: Ctx.aprs_call(me)
    return me, said, lambda line: Ctx.aprs_heard(me, ax25.parse_aprs(ax25.parse_tnc2(line)))


def test_a_message_from_the_operators_other_station_arrives_and_one_for_it_is_not_taken():
    me, said, hear = _station("N0ABC")
    assert hear("N0ABC-3>APRS,WIDE1-1::N0ABC    :hello from the telephone{7")       # same callsign, another station
    assert me.aprs_mail[-1]["call"] == "N0ABC-3" and "hello from the telephone" in said[-1]
    assert not hear("K1ABC>APRS::N0ABC-3  :for the telephone, not for this station{8")
    assert not hear("N0ABC>APRS,K4DIG*::N0ABC    :my own, repeated back{9")
    assert hear("K1ABC>APRS::N0ABC-0  :dash nought is the plain callsign{10")
    assert len(me.aprs_mail) == 2
    # each numbered message for this station asks for its answer, and asks again when it is repeated
    assert me.acks == [("N0ABC-3", "7"), ("K1ABC", "10")]
    assert not hear("N0ABC-3>APRS,WIDE1-1::N0ABC    :hello from the telephone{7")
    assert me.acks[-1] == ("N0ABC-3", "7") and len(me.acks) == 3 and len(me.aprs_mail) == 2
    # an acknowledgement counts only from the station the message went to
    me.aprs_mail.append({"when": 0, "dir": "out", "call": "N0ABC-3", "text": "x", "msgid": "42", "via": "radio",
                         "acked": False})
    hear("N0ABC-5>APRS::N0ABC    :ack42")
    assert not me.aprs_mail[-1]["acked"]
    hear("N0ABC-3>APRS::N0ABC    :ack42")
    assert me.aprs_mail[-1]["acked"]
    # a station that sends under a suffix is that station, not the plain callsign
    me, said, hear = _station("N0ABC", "-9")
    assert not hear("K1ABC>APRS::N0ABC    :for the plain callsign{1")
    assert hear("K1ABC>APRS::N0ABC-9  :for this one{2")


def test_a_message_put_on_the_air_by_a_gateway_is_opened_and_reply_acks_are_understood():
    # the telephone's message, as an internet gateway transmits it: a packet inside a packet
    me, said, hear = _station("N0ABC")
    assert hear("K4GATE-10>APRS,WIDE1-1:}N0ABC-3>APDR16,TCPIP,K4GATE-10*::N0ABC    :from the internet{12")
    assert me.aprs_mail[-1]["call"] == "N0ABC-3" and me.acks == [("N0ABC-3", "12")]
    assert "via gateway K4GATE-10" in me.notes[-1]
    me.aprs_mail.append({"when": 0, "dir": "out", "call": "N0ABC-3", "text": "x", "msgid": "7", "via": "radio",
                         "acked": False})
    hear("K4GATE-10>APRS:}N0ABC-3>APDR16,TCPIP,K4GATE-10*::N0ABC    :ack7")
    assert me.aprs_mail[-1]["acked"]
    rep = ax25.parse_aprs(ax25.parse_tnc2("K4GATE-10>APRS:}W4XYZ>APRS,TCPIP,K4GATE-10*:!3710.00N/08402.00W-home"))
    assert rep.kind == "position" and rep.source == "W4XYZ" and rep.gate == "K4GATE-10"
    assert ax25.parse_aprs(ax25.parse_tnc2("K4GATE-10>APRS:}not a packet")).kind == "other"
    # reply-acks, as a handheld with APRS built in sends them: the number field is repeated whole in the
    # answer, and "}07" says it has our message 07
    me, said, hear = _station("N0ABC")
    me.aprs_mail.append({"when": 0, "dir": "out", "call": "N0ABC-7", "text": "x", "msgid": "07", "via": "radio",
                         "acked": False})
    assert hear("N0ABC-7>APK004::N0ABC    :first{AB}")
    assert me.acks[-1] == ("N0ABC-7", "AB}") and not me.aprs_mail[0]["acked"]
    assert hear("N0ABC-7>APK004::N0ABC    :second{AC}07")
    assert me.acks[-1] == ("N0ABC-7", "AC}07") and me.aprs_mail[0]["acked"] and me.aprs_mail[-1]["text"] == "second"
    assert not hear("N0ABC-7>APK004::N0ABC    :second{AC}07")              # the same message again, whatever follows
    assert ax25.ack_info("N0ABC-7", "AC}07") == b":N0ABC-7  :ackAC}07"
    me.aprs_mail.append({"when": 0, "dir": "out", "call": "N0ABC-7", "text": "y", "msgid": "8", "via": "radio",
                         "acked": False})
    hear("N0ABC-7>APK004::N0ABC    :ack8}AC")                              # an answer in the old style to a new number
    assert me.aprs_mail[-1]["acked"]
