"""Radio memory channels: the CHIRP CSV reader and writer (made-up rows), the working list, what the TM-V71A can
take, and a round trip through the real driver against the pretend radio."""

import dataclasses

import pytest

from hertzmes import codeplug as cp
from hertzmes import repeaters
from hertzmes.rig import RigError, models
from hertzmes.rig.kenwood_tmv71 import DCS_CODES, Fo, TmV71Rig
from hertzmes.rig.tmv71_sim import SimPort, TmV71Sim

HEAD = "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Comment,RxDtcsCode,CrossMode"
ROWS = [
    '1,"Alphaville ",146.925000,-,0.6,,88.5,88.5,023,NN,FM,5,Alpha,023,Tone->Tone',
    '2,"Alphaville ",147.150000,+,0.6,TSQL,103.5,103.5,023,NN,FM,5,Alpha,023,Tone->Tone',
    '3,"Betatown ",147.120000,+,0.6,Tone,77.0,77.0,23,NN,DV,5,"Beta, town",023,Tone->Tone',
    '4,"Gamma Hill Long Name",444.800000,+,5,DTCS,88.5,88.5,365,NN,FM,5,Gamma,365,Tone->Tone',
    '5,"Deltaville ",147.412500,split,146.4126,,88.5,88.5,023,NN,FM,5,Delta,023,Tone->Tone',
    '6,"Six metres",53.410000,-,0.5,,88.5,88.5,023,NN,FM,5,Six,023,Tone->Tone',
    '7,"Odd split",147.000000,split,146.1234,,88.5,88.5,023,NN,FM,5,Odd,023,Tone->Tone',
    '8,"Cross",146.940000,-,0.6,Cross,100.0,88.5,023,NN,FM,5,Cross,023,DTCS->Tone',
    '9,"Crossok",146.940000,-,0.6,Cross,100.0,88.5,023,NN,FM,5,Cross,023,Tone->Tone',
    'x,"Bad",146.940000,-,0.6,,88.5,88.5,023,NN,FM,5,Bad,023,Tone->Tone',
    '11,"Nofreq",,-,0.6,,88.5,88.5,023,NN,FM,5,Bad,023,Tone->Tone',
    '12,"Offair",146.52,off,0.6,,88.5,88.5,023,NN,AM,5,off,023,Tone->Tone',
]


@pytest.fixture
def table(tmp_path):
    p = tmp_path / "in.csv"
    p.write_text(HEAD + "\n" + "\n".join(ROWS) + "\n", encoding="utf-8")
    return cp.read_csv(p)


def by(table, n):
    return next(c for c in table if c.number == n)


def test_the_reader_copes_with_every_layout_case(table):
    assert [c.number for c in table] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 12]
    assert [l for l, _w in table.skipped] == [11, 12]                     # the row with no number and the one with no frequency
    a = by(table, 1)
    assert (a.name, a.freq, a.duplex, a.offset, a.tone_mode, a.mode) == ("Alphaville", 146_925_000, "-", 600_000, "", "FM")
    assert (by(table, 2).tone_mode, by(table, 2).ctone) == ("TSQL", 103.5)
    assert by(table, 3).mode == "DV" and by(table, 3).dtcs == 23 and by(table, 3).comment == "Beta, town"
    assert (by(table, 4).tone_mode, by(table, 4).dtcs, by(table, 4).offset) == ("DTCS", 365, 5_000_000)
    s = by(table, 5)
    assert (s.duplex, s.offset) == ("split", 146_412_600)
    assert by(table, 6).freq == 53_410_000
    assert by(table, 8).tone_mode == "Cross" and by(table, 9).tone_mode == "Tone"     # Tone->Tone is the plain tone
    assert by(table, 12).duplex == "off" and by(table, 12).mode == "AM"


def test_a_chirp_own_file_in_another_column_order_with_missing_columns(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("Frequency,Location,Name,Skip,Power,Duplex,Offset,Tone,URCALL\n146.52,3,Calling,S,5.0W,,0.600000,,\n",
                 encoding="utf-8-sig")
    (c,) = cp.read_csv(p)
    assert (c.number, c.name, c.freq, c.skip, c.power) == (3, "Calling", 146_520_000, "S", "5.0W")
    assert (c.rtone, c.ctone, c.dtcs, c.rx_dtcs, c.polarity, c.mode, c.step_khz) == (88.5, 88.5, 23, 23, "NN", "FM", 5.0)
    bad = tmp_path / "b.csv"
    bad.write_text("Name,Notes\nx,y\n")
    r = cp.read_csv(bad)
    assert not r and "Frequency" in r.skipped[0][1]


def test_writing_then_reading_gives_the_same_channels(table, tmp_path):
    p = tmp_path / "out" / "w.csv"
    assert cp.write_csv(p, table) == len(table)
    text = p.read_text().splitlines()
    assert text[0].startswith("Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,RxDtcsCode")
    assert text[0].endswith("RPT2CALL,DVCODE")
    assert text[1].startswith("1,Alphaville,146.925000,-,0.600000,,88.5,88.5,023,NN,023,Tone->Tone,FM,5.00")
    back = cp.read_csv(p)
    assert not back.skipped and list(back) == list(table)


def test_the_plug_keeps_its_list(tmp_path):
    f = tmp_path / "codeplug.json"
    plug = cp.Plug(f)
    a = plug.add(cp.Channel(1, "A", 146_520_000))
    b = plug.add(cp.Channel(1, "B", 146_940_000))          # taken: goes to the next free one
    assert (a.number, b.number) == (1, 2) and plug.next_free() == 3
    plug.add(cp.Channel(5, "E", 147_000_000))
    assert plug.move(5, -1) and [(c.number, c.name) for c in plug.items] == [(1, "A"), (2, "E"), (5, "B")]
    assert not plug.move(1, -1) and not plug.move(5, 1)
    plug.replace(2, cp.Channel(2, "E2", 147_030_000))
    plug.remove(1)
    plug.renumber(10)
    again = cp.Plug(f)
    assert [(c.number, c.name) for c in again.items] == [(10, "E2"), (11, "B")]
    assert again.merge([cp.Channel(10, "X", 145_000_000), cp.Channel(20, "Y", 145_100_000)]) == 2
    assert sorted(c.number for c in again.items) == [10, 11, 12, 20]
    again.clear()
    assert cp.Plug(f).items == []


def test_found_repeaters_become_channels():
    book = repeaters.Book.__new__(repeaters.Book)
    book.items = [repeaters.Repeater(146_940_000, -600_000, 88.5, "London"), repeaters.Repeater(147_120_000, 600_000),
                  repeaters.Repeater(444_100_000, 5_000_000, 100.0, "")]
    a, b, c = cp.from_repeaters(book)
    assert (a.number, a.name, a.duplex, a.offset, a.tone_mode, a.rtone) == (1, "London", "-", 600_000, "Tone", 88.5)
    assert (b.duplex, b.tone_mode) == ("+", "")
    assert c.name == "444100" and c.duplex == "+"


@pytest.mark.parametrize("change, word", [
    (dict(number=1000), "0 to 999"),
    (dict(mode="DV"), "digital"),
    (dict(mode="USB"), "not one this radio has"),
    (dict(freq=53_410_000), "outside what this radio receives"),
    (dict(freq=146_942_500), "tuning steps"),
    (dict(duplex="off"), "split off"),
    (dict(duplex="split", offset=146_123_400), "multiple of 50 kHz"),
    (dict(duplex="+", offset=5_000_000), "outside 144-148"),
    (dict(duplex="-", offset=600_300), "multiples of 5 kHz"),
    (dict(tone_mode="Tone", rtone=90.0), "42 tones"),
    (dict(tone_mode="TSQL", ctone=90.0), "42 tones"),
    (dict(tone_mode="DTCS", dtcs=24), "DCS code"),
    (dict(tone_mode="DTCS", dtcs=23, polarity="RN"), "invert"),
    (dict(tone_mode="Cross", cross="DTCS->Tone"), "cross"),
])
def test_what_the_tmv71_cannot_take(change, word):
    ok = cp.Channel(1, "Fine", 146_940_000, "-", 600_000, "Tone", 88.5, 88.5)
    assert cp.TMV71.problem(ok) == "" and cp.FILE.problem(ok) == ""
    bad = dataclasses.replace(ok, **change)
    assert word in cp.TMV71.problem(bad)
    assert cp.FILE.problem(bad) == ""
    with pytest.raises(ValueError):
        cp.to_radio(bad)


def test_the_marked_rows_of_the_made_up_file(table):
    why = {c.number: cp.TMV71.problem(c) for c in table}
    assert [n for n, w in why.items() if not w] == [1, 2, 4, 5, 9]          # 5 is the odd-looking split that is really 1.0 MHz
    assert why[3].startswith("a digital") and "outside what" in why[6] and "odd split" in why[7]
    assert "cross" in why[8] and "split off" in why[12]
    shift, off = cp.split_as_shift(by(table, 5))
    assert (shift, off) == (2, 1_000_000)
    fo, name, lock = cp.to_radio(by(table, 5))
    assert (fo.shift, fo.offset, fo.freq, name) == (2, 1_000_000, 147_412_500, "Deltav")
    assert fo.step in (0, 1)


def test_to_radio_and_back():
    chans = [
        cp.Channel(1, "Simple", 146_520_000, "", 600_000, "", 88.5, 88.5, skip="S"),
        cp.Channel(2, "Tone", 146_940_000, "-", 600_000, "Tone", 100.0, 100.0),
        cp.Channel(3, "Sql", 147_150_000, "+", 600_000, "TSQL", 103.5, 103.5, mode="NFM"),
        cp.Channel(4, "Dcs", 444_800_000, "+", 5_000_000, "DTCS", dtcs=365, rx_dtcs=365, mode="AM"),
        cp.Channel(5, "Odd12", 444_012_500, "+", 5_000_000, "", step_khz=6.25),
    ]
    for c in chans:
        fo, name, lock = cp.to_radio(c)
        assert cp.from_radio(c.number, fo, lock, name) == c
    fo, name, lock = cp.to_radio(chans[2])
    assert (fo.ctcss, fo.tone, fo.dcs, fo.mode, fo.ctcss_no) == (1, 0, 0, 1, 13)
    fo, _n, _l = cp.to_radio(chans[3])
    assert (fo.dcs, fo.dcs_no, fo.mode, fo.step) == (1, DCS_CODES.index(365), 2, 0)
    long = cp.Channel(6, "Mixed Case Name", 146_940_000, "-", 600_000)
    assert cp.to_radio(long)[1] == "Mixed " and cp.to_radio(cp.Channel(7, "A.B*C", 146_520_000))[1] == "ABC"


def test_through_the_real_driver_against_the_pretend_radio(table):
    sim = TmV71Sim()
    rig = TmV71Rig(lambda: SimPort(sim), models.get("kenwood-tmv71a"))
    rig.open()
    want = {}
    for c in table:
        if cp.TMV71.problem(c):
            continue
        fo, name, lock = cp.to_radio(c)
        rig.store_memory(c.number, fo, name, lock)
        want[c.number] = cp.from_radio(c.number, fo, lock, name)
    assert sorted(want) == [1, 2, 4, 5, 9]
    seen = []
    got = rig.read_memories(0, 20, progress=seen.append)
    assert sorted(got) == sorted(want) and seen == list(range(21))
    for n, (fo, lock, name) in got.items():
        assert cp.from_radio(n, fo, lock, name) == want[n]
    assert sim.names[5] == "Deltav" and sim.memories[5][3] == "2" and sim.memories[5][11] == "01000000"
    # the radio refuses something the program let through: the driver says so in words
    with pytest.raises(RigError):
        rig.store_memory(30, Fo(0, 146_522_000, 0), "x")
