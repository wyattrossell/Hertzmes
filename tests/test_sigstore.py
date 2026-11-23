"""Bookmarks, the record of signals found, recordings and their playback, decoded text."""

import time
import wave

import numpy as np
import pytest

from hertzmes import sdr, sigstore


def _fm(n, offset_hz, start=0, tone=1000.0, dev=3000.0):
    t = (start + np.arange(n)) / sdr.RATE
    rng = np.random.default_rng(start + 11)
    return (0.5 * np.exp(1j * (2 * np.pi * offset_hz * t + dev / tone * np.sin(2 * np.pi * tone * t)))
            + 0.02 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)


def _tone_share(audio, hz):
    spec = np.abs(np.fft.rfft(audio * np.hanning(len(audio)))) ** 2
    f = np.fft.rfftfreq(len(audio), 1 / 12000)
    return float(spec[np.abs(f - hz) < 40].sum() / (spec.sum() + 1e-12))


def test_bookmarks_are_kept_in_order_and_one_per_frequency(tmp_path):
    path = tmp_path / "bookmarks.json"
    bm = sigstore.Bookmarks(path)
    bm.put("Weather  radio ", 162_475_000, sdr.NFM)
    bm.put("Tower", 118_300_000, sdr.AM)
    bm.put("", 98_100_000, sdr.WFM)
    assert [(b.name, b.freq, b.mode) for b in bm.items] == [("98.1000", 98_100_000, "WFM"),
                                                             ("Tower", 118_300_000, "AM"),
                                                             ("Weather radio", 162_475_000, "NFM")]
    bm.put("NOAA", 162_476_000, sdr.NFM)               # the same channel, a kilohertz off: it replaces
    assert len(bm.items) == 3 and bm.at(162_475_000).name == "NOAA"
    assert bm.at(150_000_000) is None
    again = sigstore.Bookmarks(path)                    # read back from the file
    assert [(b.name, b.freq) for b in again.items] == [(b.name, b.freq) for b in bm.items]
    assert again.remove(118_300_500) and not again.remove(118_300_000) and len(again.items) == 2
    path.write_text('[{"name": "x"}, {"name": "ok", "freq": 7074000, "mode": "USB"}, 5]')
    assert [b.name for b in sigstore.Bookmarks(path).items] == ["ok"]      # a damaged entry costs only itself


def test_activity_keeps_one_entry_per_frequency(tmp_path):
    act = sigstore.Activity(tmp_path / "heard.json")
    act.note(162_474_300, 12_000, 20.0, "NOAA Weather Radio", 1000.0)
    act.note(162_476_100, 13_000, 26.0, "NOAA Weather Radio", 1010.0)      # the same signal, ten seconds on
    act.note(146_520_000, 12_000, 12.0, "Amateur 2 m", 1020.0)
    h = act.items[162_475_000]
    assert (h.count, h.best, h.first, h.last, h.width) == (1, 26.0, 1000.0, 1010.0, 13_000)
    act.note(162_475_000, 12_000, 15.0, "NOAA Weather Radio", 1200.0)      # there again minutes later
    assert act.items[162_475_000].count == 2 and act.items[162_475_000].best == 26.0
    assert [x.freq for x in act.recent(1300.0)] == [162_475_000, 146_520_000]
    assert act.recent(1200.0 + 25 * 3600) == []          # nothing from more than a day ago
    act.save(force=True)
    again = sigstore.Activity(tmp_path / "heard.json")
    assert again.items[162_475_000].count == 2 and again.items[146_520_000].what == "Amateur 2 m"
    again.clear()
    assert not sigstore.Activity(tmp_path / "heard.json").items


def test_activity_forgets_the_oldest_when_full(tmp_path):
    act = sigstore.Activity(tmp_path / "heard.json", keep=3)
    for i in range(5):
        act.note(100_000_000 + i * 25_000, 10_000, 10.0, "x", 1000.0 + i)
    act.save(force=True)
    assert sorted(act.items) == [100_050_000, 100_075_000, 100_100_000]


def test_record_then_play_back_and_decode_again(tmp_path):
    rec = sigstore.Recorder(tmp_path)
    assert not rec.running and rec.stop() is None
    d = sdr.Demod()
    path = rec.start(centre_hz=162_415_000, freq_hz=162_475_000, mode=sdr.NFM, now=1_800_000_000.0)
    for i in range(30):                                 # three seconds
        iq = _fm(sdr.CHUNK, sdr.OFFSET, start=i * sdr.CHUNK)
        rec.samples(iq)
        rec.audio(d.process(iq))
    assert rec.running and 2.9 < rec.seconds < 3.1
    assert rec.stop() == path and not rec.running
    with wave.open(str(path.with_suffix(".wav"))) as w:  # the audio opens in any player
        assert (w.getframerate(), w.getnchannels()) == (12000, 1) and w.getnframes() > 30_000

    found = sigstore.recordings(tmp_path)
    assert len(found) == 1
    r = found[0]
    assert (r.freq, r.mode, r.centre, r.path) == (162_475_000, "NFM", 162_415_000, path) and 2.9 < r.seconds < 3.1
    assert "162.4750 NFM" in r.label and r.label.endswith("3 s")

    play = sigstore.Playback(r, pace=0)
    play.open()
    play.set_rate(sdr.RATE)
    play.set_freq(r.centre)                             # where it was recorded: the tone is heard again
    d = sdr.Demod()
    audio = np.concatenate([d.process(play.read(sdr.CHUNK)) for _ in range(20)])
    assert _tone_share(audio[6000:], 1000) > 0.9 and d.open
    play.set_freq(r.centre + 25_000)                    # tuned 25 kHz up: the station is out of the channel
    d = sdr.Demod()
    for _ in range(8):
        d.process(play.read(sdr.CHUNK))
    assert not d.open
    play.set_freq(r.centre + 5_000_000)                 # nowhere near: silence, not an error
    assert not play.read(sdr.CHUNK).any()
    for _ in range(40):                                 # past the end it starts again
        play.read(sdr.CHUNK)
    assert play.loops >= 1
    play.close()
    with pytest.raises(sdr.SdrError):
        play.read(10)

    assert path.name == "20270115-080000_162475kHz_NFM.iq"         # one name, three suffixes
    assert sigstore.delete_recording(r)
    assert sigstore.recordings(tmp_path) == [] and not list(tmp_path.iterdir())


def test_playback_through_the_receiver_at_real_speed(tmp_path):
    rec = sigstore.Recorder(tmp_path)
    rec.start(162_415_000, 162_475_000, sdr.NFM, 1_800_000_000.0)
    for i in range(20):
        rec.samples(_fm(sdr.CHUNK, sdr.OFFSET, start=i * sdr.CHUNK))
    rec.stop()
    r = sigstore.recordings(tmp_path)[0]
    said, got = [], []
    rx = sdr.Receiver(lambda: sdr.RtlTcp("127.0.0.1", 9, timeout=0.2), on_error=said.append)
    rx.override = lambda: sigstore.Playback(r)          # instead of the receiver (which is not there)
    rx.set_freq(r.freq)
    t0 = time.monotonic()
    rx.add_sink(got.append)
    while sum(len(b) for b in got) < 12_000 and time.monotonic() - t0 < 6:
        time.sleep(0.02)
    took = time.monotonic() - t0
    assert rx.tuner == "recording" and rx.squelch_open and not said
    rx.stop()
    assert 0.8 < took < 2.5                             # a second of audio takes about a second
    assert _tone_share(np.concatenate(got)[-6000:], 1000) > 0.9


def test_a_recording_stops_by_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(sigstore.Recorder, "MAX_SECONDS", 0.25)
    rec = sigstore.Recorder(tmp_path)
    rec.start(100_000_000, 100_060_000, sdr.NFM, 1_800_000_000.0)
    for i in range(5):
        rec.samples(np.zeros(sdr.CHUNK, dtype=np.complex64))
    assert not rec.running and len(sigstore.recordings(tmp_path)) == 1


def test_decoded_text_is_kept_and_written(tmp_path):
    m = sigstore.Messages(tmp_path / "decoded.log", keep=2)
    m.add("APRS", 144_390_000, "N0ABC-9: position", 1_800_000_000.0)
    m.add("SAME", 162_475_000, "Tornado Warning", 1_800_000_060.0)
    m.add("APRS", 144_390_000, "second", 1_800_000_120.0)
    assert [x[3] for x in m.items] == ["Tornado Warning", "second"]
    lines = (tmp_path / "decoded.log").read_text().splitlines()
    assert len(lines) == 3 and lines[0].endswith("Z\tAPRS\t144.3900\tN0ABC-9: position")


def test_squelch_level_can_be_set():
    d = sdr.NbfmDemod()
    rng = np.random.default_rng(4)
    for i in range(5):
        weak = _fm(sdr.CHUNK, sdr.OFFSET, start=i * sdr.CHUNK) * 0.12 + \
            0.05 * (rng.standard_normal(sdr.CHUNK) + 1j * rng.standard_normal(sdr.CHUNK)).astype(np.complex64)
        d.process(weak)
    assert 0.05 < d.rough < 0.6                         # a weak, part-quieted signal
    d.quiet = d.rough * 1.6
    d.rough_now = d.rough
    assert d.open
    d.quiet = d.rough * 0.6
    assert not d.open
