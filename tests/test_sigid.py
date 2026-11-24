"""The signal identification database (the one Artemis uses): reading its files, fetching it
with a stand-in for the internet, and matching a signal found against it."""

import json

import pytest

from hertzmes import sigid

SSB = {"pageid": "102", "title": "Single Sideband Voice", "added_since": 65,
       "spectrum": {"filename": "SSB_Voice.jpg", "url": "https://example.invalid/x.jpg"},
       "audio": {"filename": "USB_Sound.mp3", "url": "https://example.invalid/x.mp3"},
       "category": ["Analogue", "Amateur Radio"],
       "frequency": [{"value": 3000000, "description": ""}, {"value": 30000000, "description": ""}],
       "bandwidth": [{"value": 1900, "description": ""}], "acf": [],
       "modulation": [{"value": "AM", "description": "Amplitude Modulation"}],
       "mode": [{"value": "SSB", "description": ""}], "location": [{"value": "Worldwide", "description": ""}],
       "short description": "Single-sideband voice is a subtype of AM voice modulation.",
       "description": "**Single-sideband voice** is a subtype of amplitude-modulated voice."}
FT8 = dict(SSB, pageid="7001", title="FT8", category=["Amateur Radio", "Digital"],
           frequency=[{"value": 1840000}, {"value": 50313000}], bandwidth=[{"value": 50}],
           modulation=[{"value": "FSK"}], mode=[{"value": "USB"}], spectrum={},
           **{"short description": "A weak-signal digital mode with fifteen-second transmissions."})
NOAA = dict(SSB, pageid="88", title="NOAA Weather Radio", category=["Analogue", "Utility"],
            frequency=[{"value": 162400000}, {"value": 162550000}], bandwidth=[{"value": 16000}],
            modulation=[{"value": "FM"}], mode=[{"value": "NFM"}], location=[{"value": "United States"}],
            **{"short description": "Continuous weather broadcasts."})
WWV = dict(SSB, pageid="12", title="WWV Time Signal", category=["Time"], frequency=[{"value": 10000000}],
           bandwidth=[{"value": 10000}], modulation=[{"value": "AM"}], mode=[{"value": "AM"}],
           **{"short description": "Time and frequency standard."})
FILES = {"102": SSB, "7001": FT8, "88": NOAA, "12": WWV}


def fake_fetch(fail=()):
    asked = []

    def fetch(url, timeout=20.0):
        asked.append(url)
        assert url.startswith(sigid.BASE)
        rest = url[len(sigid.BASE):]
        if rest == "index.json":
            return json.dumps({k: {"title": v["title"], "added_in_db": 65} for k, v in FILES.items()}).encode()
        pageid, _, name = rest.partition("/")
        if pageid in fail:
            raise OSError("not found")
        if name == "signal.json":
            return json.dumps(FILES[pageid]).encode()
        if name == "media/1.png":
            return b"\x89PNG\r\n\x1a\n-not-really-a-picture"
        raise OSError("no such file")
    fetch.asked = asked
    return fetch


def test_a_signals_own_file_is_read():
    s = sigid.Signal.from_artemis(SSB)
    assert (s.pageid, s.title, s.freq, s.bandwidth) == ("102", "Single Sideband Voice", [3e6, 30e6], [1900.0])
    assert s.modulation == ["AM"] and s.mode == ["SSB"] and s.location == ["Worldwide"] and s.picture
    assert s.freq_text() == "3 MHz to 30 MHz" and s.width_text() == "1.9 kHz" and "Single Sideband Voice" in s.line()
    assert sigid.Signal.from_artemis({"pageid": 5, "title": "Odd"}).freq == []           # missing fields are not fatal
    assert not sigid.Signal.from_artemis(FT8).picture
    assert sigid.hz_text(162_550_000) == "162.6 MHz" and sigid.hz_text(50) == "50 Hz"


def test_the_database_is_fetched_once_and_kept(tmp_path):
    db = sigid.Database(tmp_path / "sigid")
    assert db.signals == [] and db.match(14.2e6, 2500) == []
    fetch, seen = fake_fetch(), []
    assert db.download(lambda done, total: seen.append((done, total)), fetch, stamp="2026-11-23") == 4
    assert seen[-1] == (4, 4) and fetch.asked[0] == sigid.BASE + "index.json" and len(fetch.asked) == 5
    again = sigid.Database(tmp_path / "sigid")                   # from the folder: no internet
    assert len(again.signals) == 4 and again.version == "2026-11-23"
    assert {s.title for s in again.signals} == {"Single Sideband Voice", "FT8", "NOAA Weather Radio", "WWV Time Signal"}
    # one signal's file missing: the rest are kept
    part = sigid.Database(tmp_path / "part")
    assert part.download(fetch=fake_fetch(fail=("88",))) == 3
    # nothing at all: an error, and what was there before is not lost

    def dead(url, timeout=20.0):
        raise OSError("no internet")
    with pytest.raises(OSError):
        again.download(fetch=dead)
    assert len(sigid.Database(tmp_path / "sigid").signals) == 4


def test_matching_by_frequency_and_width(tmp_path):
    db = sigid.Database(tmp_path / "sigid")
    db.download(fetch=fake_fetch())
    best = db.match(162_475_000, 15_000)
    assert best[0][0].title == "NOAA Weather Radio" and len(best) == 1          # nothing else is found up there
    hf = [s.title for s, _ in db.match(14_230_000, 2400)]
    assert hf[0] == "Single Sideband Voice" and "NOAA Weather Radio" not in hf
    narrow = [s.title for s, _ in db.match(14_074_000, 50)]
    assert narrow[0] == "FT8"                                                    # the width tells them apart
    assert db.match(10_000_000, 9000)[0][0].title == "WWV Time Signal"           # a single listed frequency, hit
    assert "WWV Time Signal" not in [s.title for s, _ in db.match(10_400_000, 9000)]
    words = db.match(text="weather")
    assert [s.title for s, _ in words] == ["NOAA Weather Radio"]
    assert [s.title for s, _ in db.match(text="amateur fsk")] == ["FT8"]
    assert db.match(text="no such thing") == []
    assert len(db.match()) == 4                                                  # nothing asked: everything, by name


def test_pictures_are_fetched_when_looked_at_and_kept(tmp_path):
    db = sigid.Database(tmp_path / "sigid")
    fetch = fake_fetch()
    db.download(fetch=fetch)
    ssb = next(s for s in db.signals if s.title == "Single Sideband Voice")
    n = len(fetch.asked)
    path = db.picture(ssb, fetch)
    assert path.exists() and path.name == "102.png" and len(fetch.asked) == n + 1
    assert db.picture(ssb, fetch) == path and len(fetch.asked) == n + 1          # the second look needs no internet
    assert db.picture(next(s for s in db.signals if s.title == "FT8"), fetch) is None     # it has none
    assert sigid.Database(tmp_path / "x").picture(ssb, fake_fetch(fail=("102",))) is None
