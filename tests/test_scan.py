"""Finding and naming signals: the offline frequency guide, picking signals out of a spectrum,
sweeping (against the stand-in for hackrf_sweep), the SDR's listening modes, and the SDR as a
receive-only radio."""

import os
import sys
import time

import numpy as np
import pytest

from hertzmes import scan, sdr
from hertzmes.rig import Mode
from hertzmes.rig.base import RigError
from hertzmes.rig.other import SdrRig
from hertzmes.rig.presets import Preset, build_rig

FAKE_SWEEP = [sys.executable, os.path.join(os.path.dirname(__file__), "fake_hackrf.py"), "--sweep"]


def _wait(cond, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


# ---- who is probably there ---------------------------------------------------------------
def test_the_guide_names_services_and_the_narrowest_entry_wins():
    g = scan.identify(162_475_000, 12_000)
    assert g.what == "NOAA Weather Radio" and g.mode == sdr.NFM and "narrow FM" in g.shape
    assert scan.identify(98_100_000, 180_000).mode == sdr.WFM
    assert scan.identify(121_500_000, 7_000).what.startswith("Aircraft emergency")
    assert scan.identify(124_350_000, 7_000).mode == sdr.AM
    assert "APRS" in scan.identify(144_390_000, 12_000).what          # not just "Amateur 2 m"
    assert scan.identify(146_520_000, 12_000).what == "Amateur 2 m"
    assert scan.identify(14_074_000, 2_500).mode == sdr.USB and "FT8" in scan.identify(14_074_000).can
    assert scan.identify(7_074_000).mode == sdr.LSB
    tv = scan.identify(600_000_000, 5_000_000)
    assert tv.mode == "" and "not decoded" in tv.can and "wide digital" in tv.shape
    nothing = scan.identify(3_300_000_000, 12_000)
    assert "Nothing on file" in nothing.what and nothing.mode == sdr.NFM


def test_a_hackrfs_own_clock_is_not_taken_for_a_signal():
    spur = scan.identify(160_000_300, 25_000, hackrf=True)
    assert spur.what.startswith("HackRF's own clock?") and spur.can == "Nothing to decode"
    assert scan.identify(160_000_300, 25_000).what == "Marine VHF"             # another receiver: no such guess
    assert scan.identify(160_025_000, 12_000, hackrf=True).what == "Marine VHF"   # the next channel is a real one
    assert scan.identify(100_000_000, 180_000, hackrf=True).what == "FM broadcast"  # a broadcast station is wide
    assert scan.own_clock(440_000_700) and not scan.own_clock(446_000_000)


def test_the_signals_own_width_settles_voice_bands():
    assert scan.identify(155_000_000, 6_000).mode == sdr.AM            # looks like AM
    assert scan.identify(155_000_000, 12_500).mode == sdr.NFM
    assert scan.identify(155_000_000, 0).mode == sdr.NFM               # nothing measured: the band's usual
    assert scan.shape_of(300)[1] == sdr.USB and scan.shape_of(0) == ("", "")


def test_every_entry_of_the_guide_is_sane():
    for lo, hi, what, mode, can in scan.BANDPLAN:
        assert 0 < lo < hi <= 6000 and what and can and (mode in sdr.MODES or mode == "DIGITAL"), what


# ---- signals in a spectrum ------------------------------------------------------------------
def _spectrum(n=2000, seed=0):
    rng = np.random.default_rng(seed)
    return -70.0 + rng.normal(0, 1.2, n)


def test_detect_finds_signals_strongest_first_with_their_width():
    db = _spectrum()
    db[400:405] += 25          # 5 bins wide
    db[1200] += 17             # one bin
    db[1500:1580] += 10        # a wide one
    found = scan.detect(db, 144_000_000, 2500)
    assert [round(s.freq / 1e4) for s in found] == [14_501, 14_700, 14_785]         # strongest first
    assert abs(found[0].freq - 145_006_250) < 1300 and abs(found[2].freq - 147_850_000) < 5000
    assert found[0].width <= 20_000 and found[1].width <= 7_500 and 195_000 <= found[2].width <= 215_000
    assert 23 < found[0].snr < 28 and found[0].db > -48
    assert scan.detect(_spectrum(seed=3), 144_000_000, 2500) == []      # noise alone: nothing


def test_detect_copes_with_a_sloping_floor_and_a_gap_in_a_signal():
    db = _spectrum() + np.linspace(0, 20, 2000)                          # the floor rises 20 dB across
    db[300:306] += 14
    db[303] -= 14                                                        # a hole in the middle of it
    db[1700:1704] += 14
    found = scan.detect(db, 0.0, 1000.0)
    assert len(found) == 2 and sorted(round(s.freq / 1e3) for s in found) == [303, 1702]
    assert max(s.width for s in found) == 6000.0


def test_spurs_at_the_same_place_in_every_slice_are_flattened():
    rows = [_spectrum(200, seed=i) for i in range(5)]
    for r in rows:
        r[40] += 20                                                      # the receiver's own spike
    rows[2][120:123] += 20                                               # a real signal, in one slice only
    scan.remove_spurs(rows)
    assert all(r[40] < -66 for r in rows) and rows[2][121] > -55
    two = [_spectrum(200, seed=9), _spectrum(200, seed=8)]
    two[0][40] += 20
    scan.remove_spurs(two)                                               # too few slices to judge: left alone
    assert two[0][40] > -55


# ---- sweeping ---------------------------------------------------------------------------------
def test_sweep_assembles_passes_and_only_receives(monkeypatch, tmp_path):
    log = tmp_path / "args.txt"
    monkeypatch.setenv("FAKE_HACKRF_LOG", str(log))
    monkeypatch.setenv("FAKE_HACKRF_STATIONS", "146520000,162475000/15000,150100000/200000")
    monkeypatch.delenv("FAKE_HACKRF_FAIL", raising=False)
    got, said = [], []
    sw = scan.Sweep(FAKE_SWEEP, lambda db, lo, w: got.append((db, lo, w)), said.append)
    sw.start(136, 174)
    assert sw.running
    _wait(lambda: len(got) >= 6)
    sw.stop()
    assert not sw.running and not said
    db, lo, width = got[-1]
    assert lo == 136e6 and len(db) == round(38e6 / width) and not np.isnan(db).any()
    avg = np.mean([g[0] for g in got[-6:]], axis=0)                      # as the page averages passes
    found = scan.detect(avg, lo, width)
    assert sorted(round(s.freq / 1e5) / 10 for s in found) == [146.5, 150.1, 162.5], found
    assert all(abs(s.freq - want) < width for s, want in
               zip(sorted(found, key=lambda s: s.freq), (146_520_000, 150_100_000, 162_475_000)))
    line = log.read_text().splitlines()[0]
    assert line.startswith("--sweep -f 136:174 -w ") and line.endswith("-a 0 -l 32 -g 20 -n")
    assert " -t" not in line and "-a 1" not in line


def test_sweep_says_when_the_hackrf_is_not_there(monkeypatch):
    monkeypatch.setenv("FAKE_HACKRF_FAIL", "1")
    got, said = [], []
    sw = scan.Sweep(FAKE_SWEEP, lambda *a: got.append(a), said.append)
    sw.start(144, 148)
    _wait(lambda: said)
    assert "HackRF not found" in said[0] and not sw.running and not got
    with pytest.raises(sdr.SdrError, match="hackrf_sweep program was not found"):
        scan.Sweep("", lambda *a: None).start(144, 148)
    with pytest.raises(sdr.SdrError, match="between 1 and 7250"):
        scan.Sweep(FAKE_SWEEP, lambda *a: None).start(148, 144)
    assert scan.sweep_program("") == "" and scan.sweep_program(r"X:\nowhere\hackrf_transfer.exe") == ""


# ---- listening modes ------------------------------------------------------------------------------
def _tone_share(audio, hz):
    spec = np.abs(np.fft.rfft(audio * np.hanning(len(audio)))) ** 2
    f = np.fft.rfftfreq(len(audio), 1 / 12000)
    return float(spec[np.abs(f - hz) < 40].sum() / (spec.sum() + 1e-12))


def _carrier(n, hz, start=0):
    return np.exp(2j * np.pi * hz * (start + np.arange(n)) / sdr.RATE)


def _noise(n, seed=1, level=0.01):
    rng = np.random.default_rng(seed)
    return level * (rng.standard_normal(n) + 1j * rng.standard_normal(n))


def test_am_voice():
    n = sdr.RATE
    t = np.arange(n) / sdr.RATE
    iq = (0.4 * (1 + 0.6 * np.sin(2 * np.pi * 800 * t)) * _carrier(n, sdr.OFFSET + 300) + _noise(n)).astype(np.complex64)
    d = sdr.Demod(sdr.AM)
    audio = np.concatenate([d.process(iq[i:i + sdr.CHUNK]) for i in range(0, n, sdr.CHUNK)])
    assert _tone_share(audio[4000:], 800) > 0.9 and d.open and -10 < d.level_db < -6
    assert 0.1 < np.sqrt(np.mean(audio[6000:] ** 2)) < 0.4               # brought to a steady loudness


def test_single_sideband_keeps_its_own_side():
    n = sdr.RATE
    upper = (0.3 * _carrier(n, sdr.OFFSET + 1000) + _noise(n)).astype(np.complex64)     # 1 kHz above the dial
    lower = (0.3 * _carrier(n, sdr.OFFSET - 700) + _noise(n)).astype(np.complex64)      # 700 Hz below it

    def hear(mode, iq, level=False):
        d = sdr.Demod(mode)
        if level:
            d._agc = lambda a, target=0.2: a                             # loudness as received, to compare
        return np.concatenate([d.process(iq[i:i + sdr.CHUNK]) for i in range(0, n, sdr.CHUNK)])[4000:]

    def rms(a):
        return float(np.sqrt(np.mean(a ** 2)))

    assert _tone_share(hear(sdr.USB, upper), 1000) > 0.9
    assert _tone_share(hear(sdr.LSB, lower), 700) > 0.9
    # the other side is not heard: forty decibels down at the least
    assert rms(hear(sdr.USB, lower, True)) < 0.01 * rms(hear(sdr.USB, upper, True))
    assert rms(hear(sdr.LSB, upper, True)) < 0.01 * rms(hear(sdr.LSB, lower, True))


def test_broadcast_fm_sits_in_the_middle():
    n = sdr.RATE
    t = np.arange(n) / sdr.RATE
    iq = (0.5 * np.exp(1j * (75_000 / 1000 * 0.6) * np.sin(2 * np.pi * 1000 * t)) + _noise(n)).astype(np.complex64)
    d = sdr.Demod(sdr.WFM)
    audio = np.concatenate([d.process(iq[i:i + sdr.CHUNK]) for i in range(0, n, sdr.CHUNK)])
    assert _tone_share(audio[4000:], 1000) > 0.9 and 0.2 < np.max(np.abs(audio[4000:])) < 0.8
    assert sdr.offset_for(sdr.WFM) == 0 and sdr.offset_for(sdr.NFM) == sdr.OFFSET == sdr.offset_for(sdr.USB)


def test_changing_mode_on_a_running_demodulator():
    d = sdr.Demod()
    iq = (0.4 * _carrier(sdr.CHUNK, sdr.OFFSET) + _noise(sdr.CHUNK)).astype(np.complex64)
    for mode in sdr.MODES * 2:
        d.mode = mode
        out = d.process(iq)
        assert out.dtype == np.float32 and 1100 <= len(out) <= 1212 and np.all(np.abs(out) <= 1.0), mode


def test_spectrum_puts_a_carrier_in_the_right_bin():
    iq = (0.1 * _carrier(48_000, 30_000) + _noise(48_000, level=0.001)).astype(np.complex64)
    db = sdr.spectrum(iq, 2048, 8)
    assert len(db) == 2048
    hz = (int(np.argmax(db)) - 1024) * sdr.RATE / 2048
    assert abs(hz - 30_000) <= sdr.RATE / 2048 and db.max() - np.median(db) > 40
    assert len(sdr.spectrum(iq[:100], 2048)) == 2048                     # too short: a floor, not an error


# ---- the SDR as a radio by itself ---------------------------------------------------------------------
def test_sdr_radio_is_tuned_freely_and_cannot_transmit():
    rig = build_rig(Preset("HACKRF", "sdr-receiver"))
    assert isinstance(rig, SdrRig) and rig.receive_only and rig.cat and not rig.tx_tune
    rig.open()
    rig.set_freq(162_475_000)
    rig.set_mode(Mode.AM)
    st = rig.poll()
    assert (st.freq, st.mode, st.ptt) == (162_475_000, Mode.AM, False)
    with pytest.raises(RigError, match="cannot transmit"):
        rig.set_ptt(True)
    with pytest.raises(RigError, match="cannot transmit"):
        rig.set_line("rts", True)
    rig.set_ptt(False)                                                   # letting go is never an error
    with pytest.raises(RigError):
        rig.set_freq(500_000)
    assert Preset("HACKRF", "sdr-receiver", audio_in="whatever").rx_in == sdr.IN
    assert Preset("QMX", "qrplabs-qmx", audio_in="USB Audio").rx_in == "USB Audio"
