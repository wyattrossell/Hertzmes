"""The repeater directory: reading the files an operator exports (CHIRP's CSV, other CSV files with
a header row, GPX waypoints), telling one repeater from another, searching by place, band and text,
and keeping it all in one file. Every file here is made up; nothing is fetched and the real data
folder is never touched (a Directory is always given its path)."""

import json

import pytest

from hertzmes import config, repeaters
from hertzmes import rptdir as rd

HOME = (37.1290, -84.0830)          # London, Kentucky

CHIRP = '''Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Comment,URCALL,RPT1CALL,RPT2CALL,DVCODE
1,"KY4LC",146.94000,-,0.60000,Tone,100.0,88.5,023,NN,FM,5,,"London",,,,
2,W4ABC,147.120000,+,0.600000,TSQL,88.5,123.0,023,NN,FM,5.00,,"Corbin, Pine Mountain",,,,
3,K4DMR,444.100000,+,5.000000,DTCS,88.5,88.5,131,NN,DMR,25.00,,,,,,

4,SIMPLX,146.520000,,0.600000,,88.5,88.5,023,NN,FM,5.00,,calling,,,,
5,W4ODD,145.230000,split,144.630000,Tone,77.0,88.5,023,NN,NFM,5.00,,,,,,
6,Mt Top,145.470000,-,0.600000,Tone,91.5,88.5,023,NN,FM,5.00,,"N4XYZ near Somerset, Pulaski County, Kentucky OPEN Linked to the state net",,,,
7,K4DV,145.340000,-,0.600000,,88.5,88.5,023,NN,DV,5.00,,,CQCQCQ,,,
8,KQ4OFF,442.500000,off,5.000000,Cross,103.5,107.2,023,NN,FM,25.00,,,,,,
'''

# the field names of RepeaterBook's own records, as a table
BOOK = '''"State ID","Rptr ID","Frequency","Input Freq","PL","TSQ","Nearest City","Landmark","County","State","Country","Lat","Long","Precise","Callsign","Use","Operational Status","FM Analog","DMR","D-Star","System Fusion","Notes"
"21","101","146.94000","146.34000","100.0","100.0","London","","Laurel","Kentucky","United States","37.1290","-84.0830","1","KY4LC","OPEN","On-air","Yes","No","No","No","Wide area"
"21","102","444.10000","449.10000","D023","","Corbin","Pine Mountain","Whitley","Kentucky","United States","36.9487","-84.0969","0","W4ABC","CLOSED","Off-air","No","Yes","No","Yes",""
"21","103","224.36000","222.76000","CSQ","","Somerset","","Pulaski","Kentucky","United States","37.0920","-84.6041","1","N4XYZ","OPEN","On-air","Yes","No","No","No",""
'''

ODD = '''call_sign;OUTPUT FREQ (MHz);Shift;Offset Dir;Access Tone;Tone Out;Town;county name;ST/PR;latitude;LONGITUDE;Digital Modes;Remarks
ky4lc;146,940;0,600;-;100,0;;London;Laurel;KY;37,129;-84,083;;wide area
W4ABC/R;444.100;5;+;PL 123.0 Hz;123.0;Corbin;Whitley;KY;36.9487 N;84.0969 W;DMR, Fusion;"club; members only"
n4xyz;53.010;-1 MHz;;D114;;Somerset;Pulaski;KY;;;;
'''

GPX = '''<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="made up" xmlns="http://www.topografix.com/GPX/1/1">
  <wpt lat="37.1290" lon="-84.0830"><ele>146.2</ele><name>KY4LC 146.940-</name><desc>London, KY. Tone: 100.0 OPEN</desc><sym>Radio Beacon</sym></wpt>
  <wpt lat="36.9487" lon="-84.0969"><name>W4ABC</name><cmt>444.100 MHz Offset: +5.000 MHz PL 123.0 DMR</cmt></wpt>
  <wpt lat="37.0920" lon="-84.6041"><name>Somerset 145.470</name><desc>N4XYZ D023</desc></wpt>
  <wpt lat="37.5" lon="-84.5"><name>Picnic area</name><desc>Nice view from 37.5000 -84.5000, 146.2 m up</desc></wpt>
</gpx>
'''


def put(tmp_path, name, text, encoding="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(encoding))
    return p


def by_call(entries):
    return {e.call: e for e in entries}


# ------------------------------------------------------------------------------------------ files

def test_a_chirp_file_is_read_as_chirp_wrote_it(tmp_path):
    found = rd.read(put(tmp_path, "chirp export.csv", CHIRP))
    assert found.layout == "CHIRP" and len(found) == 8 and found.skipped == 0 and not found.truncated
    e = by_call(found)
    k = e["KY4LC"]
    assert (k.out, k.offset, k.tone, k.tsq, k.dcs, k.mode) == (146_940_000, -600_000, 100.0, 0.0, "", "FM")
    assert k.place == "London" and k.lat is None and k.lon is None and k.source == "chirp export.csv"
    assert (e["W4ABC"].offset, e["W4ABC"].tone, e["W4ABC"].tsq) == (600_000, 123.0, 123.0)      # TSQL: both ways
    assert e["W4ABC"].place == "Corbin, Pine Mountain"
    assert (e["K4DMR"].offset, e["K4DMR"].dcs, e["K4DMR"].tone, e["K4DMR"].mode) == (5_000_000, "131", 0.0, "DMR")
    assert (e["SIMPLX"].offset, e["SIMPLX"].tone, e["SIMPLX"].notes) == (0, 0.0, "calling")      # no duplex: simplex
    assert (e["W4ODD"].offset, e["W4ODD"].tone, e["W4ODD"].mode) == (-600_000, 77.0, "FM")       # split: offset = TX
    n = e["N4XYZ"]                                       # the comment CHIRP's own RepeaterBook query writes
    assert (n.place, n.county, n.state, n.use) == ("Somerset", "Pulaski", "Kentucky", "OPEN")
    assert n.notes == "Mt Top Linked to the state net" and n.tone == 91.5
    assert e["K4DV"].mode == "D-STAR" and e["K4DV"].tone == 0.0
    assert (e["KQ4OFF"].offset, e["KQ4OFF"].tone) == (0, 0.0)                                    # "off", a cross mode not named


def test_a_bom_and_semicolons_do_not_matter(tmp_path):
    plain = rd.read(put(tmp_path, "a.csv", CHIRP))
    with_bom = rd.read(put(tmp_path, "b.csv", CHIRP, "utf-8-sig"))
    semi = rd.read(put(tmp_path, "c.csv", CHIRP.replace(",", ";").replace('"Corbin; Pine', '"Corbin, Pine')))
    wide = rd.read(put(tmp_path, "d.txt", CHIRP.replace(",", "\t"), "utf-16"))       # a spreadsheet's "Unicode text"
    for other in (with_bom, semi, wide):
        assert other.layout == "CHIRP"
        assert [(e.out, e.offset, e.tone, e.call) for e in other] == [(e.out, e.offset, e.tone, e.call) for e in plain]


def test_repeaterbook_s_field_names_with_coordinates(tmp_path):
    found = rd.read(put(tmp_path, "book.csv", BOOK))
    assert found.layout == "CSV" and len(found) == 3
    e = by_call(found)
    k = e["KY4LC"]
    assert (k.out, k.offset, k.tone, k.tsq, k.dcs) == (146_940_000, -600_000, 100.0, 100.0, "")
    assert (k.place, k.county, k.state, k.use, k.mode, k.notes) == ("London", "Laurel", "Kentucky", "OPEN", "FM", "Wide area")
    assert (k.lat, k.lon) == (37.129, -84.083)
    w = e["W4ABC"]
    assert (w.offset, w.tone, w.dcs, w.use, w.mode) == (5_000_000, 0.0, "023", "CLOSED", "DMR+C4FM")
    assert w.notes == "Off-air Pine Mountain"            # not on the air, and the landmark
    n = e["N4XYZ"]
    assert (n.out, n.offset, n.tone, n.dcs, n.band) == (224_360_000, -1_600_000, 0.0, "", "1.25 m")      # CSQ: no tone


def test_columns_are_found_by_keywords_whatever_they_are_called(tmp_path):
    found = rd.read(put(tmp_path, "club list.csv", ODD))
    assert found.layout == "CSV" and len(found) == 3
    e = by_call(found)
    k = e["KY4LC"]                                       # decimal commas, a size and a direction in two columns
    assert (k.out, k.offset, k.tone, k.tsq) == (146_940_000, -600_000, 100.0, 0.0)
    assert (k.place, k.county, k.state, k.lat, k.lon, k.notes) == ("London", "Laurel", "KY", 37.129, -84.083, "wide area")
    w = e["W4ABC/R"]
    assert (w.out, w.offset, w.tone, w.tsq, w.mode) == (444_100_000, 5_000_000, 123.0, 123.0, "DMR+C4FM")
    assert (w.lat, w.lon) == (36.9487, -84.0969) and w.notes == "club; members only"
    n = e["N4XYZ"]
    assert (n.out, n.offset, n.dcs, n.tone, n.lat, n.band) == (53_010_000, -1_000_000, "114", 0.0, None, "6 m")


def test_frequencies_and_offsets_however_they_are_written(tmp_path):
    text = ("Callsign\tDOWNLINK_FREQUENCY\tUPLINK_FREQUENCY\tOFFSET\tUPLINK_CTCSS\tNEAR_CITY\tACCESS\tDMR\tANALOG_FM_WIDE\n"
            "W1AAA\t146940000\t146340000\t-\t100.0\tOne\tO\t0\t1\n"          # Hz, the input frequency given
            "W1BBB\t147120\t\t+\t\tTwo\tC\t1\t0\n"                           # kHz, only a direction: the usual size
            "W1CCC\t446.000\t446.000\tX\t\tThree\tP\t0\t1\n"                 # simplex
            "W1DDD\t442.500 MHz\t\t\t023\tFour\t\t1\t1\n"                    # nothing said about the input
            "W1EEE\t1292.100\t\t-\t\tFive\t\t0\t1\n"
            "W1FFF\t29.640\t\t-100 kHz\t\tSix\t\t0\t1\n"
            "W1GGG\t927.5125\t902.5125\tS\t\tSeven\t\t0\t1\n")
    e = by_call(rd.read(put(tmp_path, "exchange.tsv", text)))
    assert [(c, x.out, x.offset) for c, x in e.items()] == [
        ("W1AAA", 146_940_000, -600_000), ("W1BBB", 147_120_000, 600_000), ("W1CCC", 446_000_000, 0),
        ("W1DDD", 442_500_000, 0), ("W1EEE", 1_292_100_000, -12_000_000), ("W1FFF", 29_640_000, -100_000),
        ("W1GGG", 927_512_500, -25_000_000)]
    assert (e["W1AAA"].use, e["W1BBB"].use, e["W1CCC"].use) == ("OPEN", "CLOSED", "PRIVATE")
    assert (e["W1AAA"].mode, e["W1BBB"].mode, e["W1DDD"].mode) == ("FM", "DMR", "FM+DMR")
    assert e["W1DDD"].dcs == "023" and e["W1DDD"].tone == 0.0            # three digits that are no tone: a DCS code
    assert (e["W1GGG"].band, e["W1EEE"].band, e["W1FFF"].band) == ("33 cm", "23 cm", "10 m")


def test_a_programming_package_s_layout_with_a_tone_mode_column(tmp_path):
    text = ("Channel Number,Receive Frequency,Transmit Frequency,Offset Frequency,Offset Direction,Operating Mode,Name,"
            "Tone Mode,CTCSS,DCS,Comment\n"
            "1,146.94000,146.34000,600 kHz,Minus,FM,KY4LC,Tone,100.0 Hz,023,London\n"
            "2,147.12000,147.72000,600 kHz,Plus,FM,W4ABC,T Sql,123.0 Hz,023,\n"
            "3,444.10000,449.10000,5.00000 MHz,Plus,FM,K4DMR,DCS,88.5 Hz,131,\n"
            "4,146.52000,146.52000,,Simplex,FM,Calling,None,88.5 Hz,023,\n")
    found = rd.read(put(tmp_path, "rt.csv", text))
    assert [(e.call, e.offset, e.tone, e.tsq, e.dcs) for e in found] == [
        ("KY4LC", -600_000, 100.0, 0.0, ""), ("W4ABC", 600_000, 123.0, 123.0, ""), ("K4DMR", 5_000_000, 0.0, 0.0, "131"),
        ("", 0, 0.0, 0.0, "")]
    assert found[3].place == "Calling" and found[0].notes == "London"


def test_gpx_waypoints_give_the_place_and_whatever_else_can_be_found(tmp_path):
    found = rd.read(put(tmp_path, "near me.gpx", GPX))
    assert found.layout == "GPX" and len(found) == 3 and found.skipped == 1      # the picnic area has no frequency
    e = by_call(found)
    k = e["KY4LC"]                                       # the height (146.2) is not taken for anything
    assert (k.out, k.offset, k.tone, k.use, k.lat, k.lon) == (146_940_000, -600_000, 100.0, "OPEN", 37.129, -84.083)
    assert k.notes == "London, KY. Tone: 100.0 OPEN" and k.source == "near me.gpx"
    w = e["W4ABC"]
    assert (w.out, w.offset, w.tone, w.mode, w.lat) == (444_100_000, 5_000_000, 123.0, "DMR", 36.9487)
    n = e["N4XYZ"]
    assert (n.out, n.offset, n.dcs, n.tone, n.place) == (145_470_000, -600_000, "023", 0.0, "Somerset")
    assert "assumed" in n.notes                          # the file did not say which way it shifts


def test_a_waypoint_s_words_however_they_are_put(tmp_path):
    names = ["147.120 (+) PL 123.0", "W4ABC-146.760 Offset: 0.6", "Input 147.720 147.120", "GMRS 462.550",
             "52.525 simplex", "K4DV 145.340- D-Star Winston-Salem", "N4XYZ 444.100 MHz +5 MHz T 100 TSQ 100.0",
             "Lookout at 37.1290 -84.0830", "146.2", "Tower 146.2 MHz " + chr(0x2212) + "600 kHz DCS 114"]     # a real minus sign
    body = "".join(f'<wpt lat="37.{i}" lon="-84.{i}"><name>{n}</name></wpt>' for i, n in enumerate(names, 1))
    found = rd.read(put(tmp_path, "words.gpx", f'<gpx version="1.0">{body}</gpx>'))
    assert found.skipped == 2                            # coordinates written out, and a bare tone: no frequency
    assert [(e.out, e.offset, e.tone, e.dcs, e.call, e.place) for e in found] == [
        (147_120_000, 600_000, 123.0, "", "", ""),
        (146_760_000, -600_000, 0.0, "", "W4ABC", ""),          # a size with no direction: the band plan's
        (147_120_000, 600_000, 0.0, "", "", ""),                # the other number is where it listens
        (462_550_000, 0, 0.0, "", "", "GMRS"),                  # not an amateur band, but too big to be a longitude
        (52_525_000, 0, 0.0, "", "", ""),
        (145_340_000, -600_000, 0.0, "", "K4DV", "Winston-Salem"),
        (444_100_000, 5_000_000, 100.0, "", "N4XYZ", ""),
        (146_200_000, -600_000, 0.0, "114", "", "Tower")]
    assert found[1].notes == "(shift direction assumed)" and found[5].mode == "D-STAR" and found[6].tsq == 100.0
    assert (found[0].lat, found[0].lon) == (37.1, -84.1)


def test_bad_rows_are_left_out_and_counted(tmp_path):
    text = ("Call,Frequency,Offset,Tone,City\n"
            "W1AAA,146.940,-0.6,100.0,One\n"
            "W1BAD,n/a,-0.6,100.0,Two\n"
            ",,,,\n"
            "# a remark someone left in the file\n"
            "W1BAD,,+5,,Three\n"
            "W1BAD,0,+5,,Four\n"
            "W1BAD,-146.94,,,Five\n"
            "W1BAD,=cmd|' /C calc'!A0,,,Six\n"
            "W1BBB,444.100,+5,D023,Seven\n"
            "W1CCC,146.52\n")
    found = rd.read(put(tmp_path, "rough.csv", text))
    assert [e.call for e in found] == ["W1AAA", "W1BBB", "W1CCC"] and found.skipped == 5
    assert (found[1].offset, found[1].dcs) == (5_000_000, "023") and found[2].offset == 0


def test_what_is_not_a_repeater_list_is_refused_in_plain_words(tmp_path):
    junk = {
        "prose.csv": "Dear all,\nthe club meets on Tuesday; bring a dish.\nNo frequencies were harmed.\n",
        "empty.csv": "",
        "header only.csv": "Call,Frequency,Offset\n",
        "all bad.csv": "Call,Frequency\nW1AAA,soon\nW1BBB,\n",
        "map.kml": '<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document/></kml>',
        "page.html": "<html><body><table><tr><td>146.940</td></tr></table></body></html>",
        "broken.gpx": "<gpx><wpt lat='1' lon='2'><name>W1AAA 146.940</name></gpx>",
        "no freq.gpx": "<gpx><wpt lat='1' lon='2'><name>A hill</name></wpt></gpx>",
        "tricky.gpx": '<!DOCTYPE gpx [<!ENTITY a "146.940">]><gpx><wpt lat="1" lon="2"><name>W1AAA &a;</name></wpt></gpx>',
    }
    for name, text in junk.items():
        with pytest.raises(ValueError) as err:
            rd.read(put(tmp_path, name, text))
        assert name in str(err.value) and "Traceback" not in str(err.value), name
    (tmp_path / "sheet.xlsx").write_bytes(b"PK\x03\x04\x14\x00\x00\x00\x08\x00" + bytes(range(256)) * 4)
    with pytest.raises(ValueError, match="not a text file"):
        rd.read(tmp_path / "sheet.xlsx")
    with pytest.raises(ValueError, match="could not be opened"):
        rd.read(tmp_path / "not there.csv")
    assert "2 rows" in str(pytest.raises(ValueError, rd.read, tmp_path / "all bad.csv").value)


def test_a_file_too_long_or_too_big_is_cut_or_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(rd, "MAX_ROWS", 3)
    found = rd.read(put(tmp_path, "long.csv", CHIRP))
    assert len(found) == 3 and found.truncated
    assert len(rd.read(put(tmp_path, "long.gpx", GPX))) == 3 and rd.read(tmp_path / "long.gpx").truncated     # 4 waypoints
    assert not rd.read(put(tmp_path, "short.csv", BOOK)).truncated                                            # exactly 3 rows
    monkeypatch.setattr(rd, "MAX_BYTES", 100)
    with pytest.raises(ValueError, match="too big"):
        rd.read(tmp_path / "long.csv")


# -------------------------------------------------------------------------------------- one entry

def test_band_and_line(tmp_path):
    E = rd.Entry
    assert [E(hz).band for hz in (29_640_000, 53_010_000, 146_520_000, 224_360_000, 446_000_000, 927_500_000,
                                  1_292_000_000, 162_550_000)] == ["10 m", "6 m", "2 m", "1.25 m", "70 cm", "33 cm", "23 cm", ""]
    e = E(146_940_000, -600_000, 100.0, call="KY4LC", place="London", state="KY", lat=37.129, lon=-84.083)
    assert e.line() == " 146.9400 -0.6    100.0  KY4LC   London, KY"
    there = (37.129, -84.283)                            # 17.7 km to the west
    assert e.line(there) == " 146.9400 -0.6    100.0  KY4LC   London        11.0mi 17.7km"
    assert E(446_000_000, call="W1AW", place="Newington").line(there).endswith("simplex        W1AW    Newington")
    far = E(1_292_100_000, -12_000_000, dcs="023", call="VE3ABC/R", place="A very long place name indeed, Ontario",
            lat=45.0, lon=-75.0)
    assert far.line(HOME).split()[:4] == ["1292.1000", "-12", "D023", "VE3ABC/"] and "mi " in far.line(HOME)
    assert "DMR" in E(444_100_000, 5_000_000, mode="DMR", call="K4DMR").line()
    every = [far, e]
    for name, text in (("a.csv", CHIRP), ("b.csv", BOOK), ("c.csv", ODD), ("d.gpx", GPX)):
        every += rd.read(put(tmp_path, name, text))
    for x in every:
        for home in (None, HOME, (-33.9, 151.2)):
            assert len(x.line(home)) <= 60 and "\n" not in x.line(home), x
            assert x.line(home).split()[0] == f"{x.out / 1e6:.4f}"
    assert all(len(x.line(HOME)) == 60 for x in every if x.lat is not None)      # the distances line up on the right


def test_to_found_hands_an_entry_to_the_memory_and_chirp_code(tmp_path):
    entries = rd.read(put(tmp_path, "book.csv", BOOK))
    r = rd.to_found(by_call(entries)["KY4LC"])
    assert isinstance(r, repeaters.Repeater)
    assert (r.out, r.offset, r.tone, r.name, r.band, r.heard) == (146_940_000, -600_000, 100.0, "KY4LC", "2 m", 0)
    assert rd.to_found(rd.Entry(146_520_000, place="Calling frequency")).name == "Calling freq"
    book = repeaters.Book(tmp_path / "found.json")
    book.items = [rd.to_found(e) for e in entries]
    assert book.export_chirp(tmp_path / "out" / "for the radio.csv") == 3
    back = rd.read(tmp_path / "out" / "for the radio.csv")                       # and what it writes can be read here
    assert back.layout == "CHIRP"
    assert [(e.out, e.offset, e.tone, e.call) for e in back] == [(e.out, e.offset, e.tone, e.call) for e in entries]


def test_the_website_address_says_nothing_about_the_operator():
    assert rd.website_url() == "https://www.repeaterbook.com/"
    url = rd.website_url(37.12903, -84.08301, band="2 m", state="Kentucky")
    assert url.startswith("https://www.repeaterbook.com/")
    assert "37.129" not in url and "84.083" not in url and "call" not in url.lower()


# ---------------------------------------------------------------------------------- the directory

def test_the_same_repeater_is_brought_up_to_date_not_listed_twice(tmp_path):
    d = rd.Directory(tmp_path / "dir.json")
    assert d.add(rd.read(put(tmp_path, "book.csv", BOOK)), "book.csv") == (3, 0)
    assert d.add(rd.read(tmp_path / "book.csv"), "book.csv") == (0, 3) and len(d.items) == 3     # the same file again
    # a CHIRP file knows the same three (and five more) but no coordinates: those are kept
    assert d.add(rd.read(put(tmp_path, "chirp.csv", CHIRP)), r"C:\Users\someone\Downloads\chirp.csv") == (7, 1)
    k = next(e for e in d.items if e.call == "KY4LC")
    assert (k.lat, k.lon, k.county, k.source, k.tone) == (37.129, -84.083, "Laurel", "chirp.csv", 100.0)
    assert d.sources() == {"chirp.csv": 8, "book.csv": 2}
    E = rd.Entry
    # same frequency and within 2 km, whatever it is called: the same repeater
    assert d.add([E(146_940_400, -600_000, 123.0, call="W4NEW", lat=37.139, lon=-84.083)], "new.csv") == (0, 1)
    assert (k.call, k.tone, k.out, k.lat, k.place) == ("W4NEW", 123.0, 146_940_400, 37.139, "London")
    # same frequency, another callsign, 30 km off (or no coordinates at all): another repeater
    assert d.add([E(146_940_000, -600_000, call="W4FAR", lat=37.4, lon=-84.083), E(146_940_000, -600_000, call="W4ELSE")],
                 "new.csv") == (2, 0)
    # one callsign on one frequency at two sites a hundred kilometres apart: two repeaters
    assert d.add([E(146_940_000, -600_000, call="W4NEW/R", lat=38.1, lon=-84.083)], "new.csv") == (1, 0)
    # ... but the same callsign 20 km off, or with no place given, is the one already here
    assert d.add([E(146_940_000, -600_000, call="w4new", lat=37.3, lon=-84.083), E(146_940_900, call="W4FAR")],
                 "new.csv") == (0, 2)
    # 2 kHz away is another channel
    assert d.add([E(146_942_500, -600_000, call="W4NEW", lat=37.3, lon=-84.083)], "new.csv") == (1, 0)
    # no callsign and no coordinates: the same only when place and shift agree
    assert d.add([E(147_000_000, 600_000, place="Berea", state="KY"), E(147_000_000, 600_000, place="Berea", state="KY"),
                  E(147_000_000, -600_000, place="Berea", state="KY"), E(147_000_000, 600_000)], "new.csv") == (3, 1)
    assert len(d.items) == 17 and d.items == sorted(d.items, key=lambda e: e.out)
    # a DCS code from a newer file ends the old tone
    assert d.add([E(146_940_000, -600_000, dcs="023", call="W4ELSE")], "newer.csv") == (0, 1)
    w = next(e for e in d.items if e.call == "W4ELSE")
    assert (w.tone, w.dcs, w.source) == (0.0, "023", "newer.csv")


def test_search_nearest_first_and_by_band_text_and_mode(tmp_path):
    d = rd.Directory(tmp_path / "dir.json")
    d.add(rd.read(put(tmp_path, "book.csv", BOOK)), "book.csv")
    d.add(rd.read(put(tmp_path, "chirp.csv", CHIRP)), "chirp.csv")
    calls = lambda found: [e.call for e in found]        # noqa: E731
    # from London: London, Corbin (20 km), Somerset (46 km), then those with no coordinates by frequency
    near = d.search(home=HOME)
    assert calls(near) == ["KY4LC", "W4ABC", "N4XYZ", "W4ODD", "K4DV", "N4XYZ", "SIMPLX", "W4ABC", "KQ4OFF", "K4DMR"]
    assert [e.out for e in near[3:]] == sorted(e.out for e in near[3:])
    assert calls(d.search(home=(37.09, -84.60))) [:3] == ["N4XYZ", "KY4LC", "W4ABC"]      # from Somerset
    assert calls(d.search()) == calls(sorted(d.items, key=lambda e: e.out))                # no place: by frequency
    assert calls(d.search(home=HOME, within_km=30)) == ["KY4LC", "W4ABC"]
    assert calls(d.search(home=HOME, within_km=1)) == ["KY4LC"] and d.search(within_km=1) == d.search()
    assert calls(d.search(home=HOME, limit=2)) == ["KY4LC", "W4ABC"] and len(d.search(limit=0)) == 10
    assert calls(d.search(home=HOME, band="2 m")) == ["KY4LC", "W4ODD", "K4DV", "N4XYZ", "SIMPLX", "W4ABC"]
    assert d.search(band="2m") == d.search(band="2 M") and calls(d.search(band="1.25 m")) == ["N4XYZ"]
    assert calls(d.search(band="70 cm")) == ["KQ4OFF", "K4DMR", "W4ABC"] and d.search(band="6 m") == []
    assert calls(d.search(text="146.94")) == ["KY4LC"] and calls(d.search(text="146.9400")) == ["KY4LC"]
    assert calls(d.search(text="444.1")) == ["K4DMR", "W4ABC"] and calls(d.search(text="145")) == ["W4ODD", "K4DV", "N4XYZ"]
    assert calls(d.search(text="ky4lc")) == ["KY4LC"] and calls(d.search(text="somerset")) == ["N4XYZ", "N4XYZ"]
    assert calls(d.search(text="whitley")) == ["W4ABC"] and len(d.search(text="KENTUCKY")) == 4
    assert calls(d.search(text="state net")) == ["N4XYZ"] and calls(d.search(text="corbin 147")) == ["W4ABC"]
    assert d.search(text="nowhere") == [] and calls(d.search(text="pulaski", band="2 m")) == ["N4XYZ"]
    assert calls(d.search(mode="DMR")) == ["K4DMR", "W4ABC"] and calls(d.search(mode="fusion")) == ["W4ABC"]
    assert calls(d.search(mode="dstar")) == ["K4DV"] and len(d.search(mode="FM")) == 7
    assert calls(d.search(mode="DMR + Fusion")) == ["W4ABC"] and d.search(mode="P25") == []


def test_it_is_kept_in_the_one_file_it_was_given(tmp_path, monkeypatch):
    elsewhere = tmp_path / "the real data folder"
    elsewhere.mkdir()
    monkeypatch.setenv("HERTZMES_HOME", str(elsewhere))
    monkeypatch.setattr(config, "data_dir", lambda: pytest.fail("the data folder was asked for"))
    where = tmp_path / "mine" / "deeper"
    files = tmp_path / "exports"
    files.mkdir()
    d = rd.Directory(where / "dir.json")
    assert d.items == [] and d.sources() == {} and not where.exists()                # looking writes nothing
    d.add(rd.read(put(files, "book.csv", BOOK)), "book.csv")
    d.add(rd.read(put(files, "club list.csv", ODD)), "club list.csv")
    d.add(rd.read(put(files, "near me.gpx", GPX)), "near me.gpx")
    d.add([rd.Entry(145_000_000, lat=0.0, lon=10.0, call="ON0EQ", notes="on the equator")], "made up")
    again = rd.Directory(where / "dir.json")
    assert again.items == d.items and again.sources() == d.sources() and len(again.items) == 6
    assert next(e for e in again.items if e.call == "ON0EQ").lat == 0.0
    assert sorted(p.name for p in where.iterdir()) == ["dir.json"]
    assert list(elsewhere.iterdir()) == [] and sorted(p.name for p in files.iterdir()) == ["book.csv", "club list.csv", "near me.gpx"]
    kept = json.loads((where / "dir.json").read_text("utf-8"))
    assert all("out" in row for row in kept) and "source" in kept[0] and "tsq" not in kept[-1]
    assert again.remove_source("near me.gpx") == sum(1 for e in d.items if e.source == "near me.gpx") > 0
    assert "near me.gpx" not in rd.Directory(where / "dir.json").sources()
    again.clear()
    assert rd.Directory(where / "dir.json").items == [] and sorted(p.name for p in where.iterdir()) == ["dir.json"]


def test_a_spoiled_file_does_not_stop_it(tmp_path):
    p = tmp_path / "dir.json"
    p.write_text(json.dumps([{"out": 146_940_000, "call": "KY4LC", "lat": 37.1, "lon": -84.1, "extra": 1},
                             {"out": "not a number"}, {"call": "NOFREQ"}, "a string", None, {"out": -5},
                             {"out": 444_100_000, "lat": 300, "lon": 5, "tone": "123.0", "call": "x" * 500}]), "utf-8")
    d = rd.Directory(p)
    assert [(e.out, e.lat, e.tone) for e in d.items] == [(146_940_000, 37.1, 0.0), (444_100_000, None, 123.0)]
    assert len(d.items[1].call) == 12
    p.write_text('{"not": "a list"}', "utf-8")
    assert rd.Directory(p).items == []
    p.write_text("{{{ not json", "utf-8")
    assert rd.Directory(p).items == []
