"""The SDR receiver: rtl_tcp's protocol, narrow-FM demodulation, and the receiver that keeps
it running for whoever is listening. Everything talks to the stand-in in rtl_server.py."""

import os
import sys
import time

import numpy as np
import pytest

from hertzmes import sdr
from tests.rtl_server import RtlStandIn


@pytest.fixture
def rtl():
    srv = RtlStandIn()
    yield srv
    srv.close()


def _wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def _tone(audio, hz):
    """How much of the audio's power is within 30 Hz of `hz`."""
    spec = np.abs(np.fft.rfft(audio * np.hanning(len(audio)))) ** 2
    f = np.fft.rfftfreq(len(audio), 1 / 12000)
    return float(spec[np.abs(f - hz) < 30].sum() / (spec.sum() + 1e-12))


def _fm(n, offset_hz, tone_hz=1000.0, dev=3000.0, level=0.5, noise=0.03, start=0):
    t = (start + np.arange(n)) / sdr.RATE
    rng = np.random.default_rng(start + 7)
    iq = noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    if level:
        iq = iq + level * np.exp(1j * (2 * np.pi * offset_hz * t + dev / tone_hz * np.sin(2 * np.pi * tone_hz * t)))
    return iq.astype(np.complex64)


# ---- demodulation ------------------------------------------------------------------------
def test_demodulates_a_tone_whatever_the_block_size():
    whole = sdr.NbfmDemod().process(_fm(sdr.RATE, sdr.OFFSET))
    assert abs(len(whole) - 12000) < 40
    assert _tone(whole[2000:], 1000) > 0.95
    pieces, d = [], sdr.NbfmDemod()
    iq = _fm(sdr.RATE, sdr.OFFSET)
    for i in range(0, len(iq), 7001):                   # awkward pieces give the same audio
        pieces.append(d.process(iq[i:i + 7001]))
    joined = np.concatenate(pieces)
    assert len(joined) == len(whole) and np.allclose(joined[3000:], whole[3000:], atol=2e-3)
    assert d.open and -8 < d.level_db < -4              # a carrier at half scale is -6 dB


def test_noise_alone_keeps_the_squelch_shut_and_a_signal_opens_it():
    d = sdr.NbfmDemod()
    for i in range(5):
        d.process(_fm(sdr.CHUNK, sdr.OFFSET, level=0.0, start=i * sdr.CHUNK))
    assert not d.open and d.rough > 2 * sdr.QUIET and d.level_db < -35
    for i in range(5):
        d.process(_fm(sdr.CHUNK, sdr.OFFSET, start=i * sdr.CHUNK))
    assert d.open and d.rough < sdr.QUIET / 1.5
    for i in range(5):                                   # a signal 25 kHz away is not this channel's
        d.process(_fm(sdr.CHUNK, sdr.OFFSET + 25_000, start=i * sdr.CHUNK))
    assert not d.open


def test_full_deviation_fits_and_a_small_frequency_error_is_not_heard_as_dc():
    d = sdr.NbfmDemod()
    a = d.process(_fm(sdr.RATE, sdr.OFFSET + 1500, tone_hz=400.0, dev=5000.0))[4000:]
    assert np.max(np.abs(a)) < 1.0 and abs(float(np.mean(a))) < 0.05 and _tone(a, 400) > 0.9


# ---- rtl_tcp ---------------------------------------------------------------------------------
def test_rtl_tcp_commands_and_samples(rtl):
    src = sdr.RtlTcp("127.0.0.1", rtl.port)
    src.open()
    assert src.tuner == "R820T"
    src.set_rate(240_000)
    src.set_ppm(-3)
    src.set_gain(None)
    src.set_gain(37.2)
    src.set_freq(145_740_000)
    iq = src.read(24_000)
    src.close()
    assert iq.dtype == np.complex64 and len(iq) == 24_000 and np.max(np.abs(iq.real)) <= 1.0
    _wait(lambda: len(rtl.commands) == 6)
    assert rtl.commands == [(2, 240_000), (5, 0xFFFFFFFD), (3, 0), (3, 1), (4, 372), (1, 145_740_000)]


def test_nothing_listening_and_something_else_listening():
    import socket
    with pytest.raises(sdr.SdrError, match="start rtl_tcp"):
        sdr.RtlTcp("127.0.0.1", 9, timeout=0.5).open()
    other = socket.create_server(("127.0.0.1", 0))

    def greet():
        conn, _ = other.accept()
        conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
        time.sleep(0.2)
        conn.close()

    import threading
    threading.Thread(target=greet, daemon=True).start()
    with pytest.raises(sdr.SdrError, match="not as rtl_tcp"):
        sdr.RtlTcp("127.0.0.1", other.getsockname()[1], timeout=2).open()
    other.close()


def test_addresses():
    assert sdr.parse_addr("") == ("127.0.0.1", 1234)
    assert sdr.parse_addr("192.168.1.20:4321") == ("192.168.1.20", 4321)
    assert sdr.parse_addr("shack-pi") == ("shack-pi", 1234)
    with pytest.raises(sdr.SdrError):
        sdr.parse_addr("host:port")


def test_probe_says_what_is_there(rtl):
    text = sdr.probe(rtl.address)
    assert "tuner R820T" in text and rtl.address in text
    with pytest.raises(sdr.SdrError):
        sdr.probe("127.0.0.1:9")


# ---- the receiver --------------------------------------------------------------------------------
def _receiver(rtl, said, cfg=None):
    return sdr.Receiver(lambda: sdr.RtlTcp("127.0.0.1", rtl.port, timeout=1.0),
                        settings=lambda: cfg or {}, on_error=said.append)


def test_receiver_hears_the_station_it_is_tuned_to(rtl):
    said, got = [], []
    rx = _receiver(rtl, said, {"gain": 20.0, "ppm": 2})
    rx.set_freq(145_800_000)
    assert not rx.running and rtl.clients == 0          # nothing happens until somebody listens
    rx.add_sink(got.append)
    _wait(lambda: sum(len(b) for b in got) > 18_000)
    assert rx.connected and rx.tuner == "R820T" and rx.squelch_open and not said
    assert rtl.last(1) == 145_800_000 - sdr.OFFSET       # tuned to one side, clear of the DC spike
    assert rtl.last(2) == sdr.RATE and rtl.last(4) == 200 and rtl.last(5) == 2
    assert _tone(np.concatenate(got)[-12_000:], 1000) > 0.9

    rx.set_freq(446_000_000)                             # elsewhere there is only noise
    _wait(lambda: rtl.last(1) == 446_000_000 - sdr.OFFSET)
    _wait(lambda: not rx.squelch_open)
    rx.set_freq(145_800_000)
    _wait(lambda: rx.squelch_open)

    second = []
    rx.add_sink(second.append)                           # a second listener shares the one connection
    _wait(lambda: len(second) > 2)
    assert rtl.clients == 1
    rx.remove_sink(got.append)
    assert rx.running
    rx.remove_sink(second.append)
    assert not rx.running
    _wait(lambda: not rx.connected)


def test_changed_settings_reach_a_running_receiver(rtl):
    said, got, cfg = [], [], {"gain": None, "ppm": 0}
    rx = sdr.Receiver(lambda: sdr.RtlTcp("127.0.0.1", rtl.port, timeout=1.0), settings=lambda: cfg,
                      on_error=said.append)
    rx.set_freq(145_800_000)
    rx.add_sink(got.append)
    _wait(lambda: got)
    assert rtl.last(3) == 0 and rtl.last(4) is None      # automatic gain
    cfg.update(gain=40.0, ppm=-1)
    rx.retune()
    _wait(lambda: rtl.last(4) == 400 and rtl.last(5) == 0xFFFFFFFF)
    rx.reconnect()                                       # as after a change of address
    _wait(lambda: rtl.clients == 2 and rx.connected)
    rx.stop()
    assert not said


# ---- as the receive side of the program ------------------------------------------------------------
def test_audio_engine_takes_its_receive_audio_from_the_sdr(rtl):
    from hertzmes.audio import AudioEngine

    said, got = [], []
    rx = _receiver(rtl, said)
    rx.set_freq(145_800_000)
    eng = AudioEngine()
    eng.sdr = rx
    eng.sink = got.append
    eng.start(sdr.IN, "")
    assert eng.running and not eng.sim
    _wait(lambda: sum(len(b) for b in got) > 12_000)
    assert _tone(np.concatenate(got)[-8000:], 1000) > 0.9
    assert np.abs(eng.capture(time.time() - 0.5, 0.4)).max() > 0.05    # the slot decoders' buffer has it too
    eng.stop()
    assert not eng.running and not rx.running and not said


def test_voice_link_plays_the_sdr_and_keeps_quiet_between_signals(rtl, monkeypatch):
    import sys

    from hertzmes import voice
    from tests.test_sat import FakeSd

    monkeypatch.setattr(sys, "platform", "linux")
    fake, said = FakeSd(), []
    rx = _receiver(rtl, said)
    rx.set_freq(145_800_000)
    link = voice.VoiceLink(sd=fake)
    link.denoise = False                                 # this test is about routing: the sound must pass unchanged
    link.sdr = rx
    link.error.connect(said.append)
    assert link.start(sdr.IN, "Radio TX") and not said
    assert sorted((s.kind, s.device) for s in fake.streams) == [("in", 0), ("out", 1), ("out", 3)]

    def heard(seconds=0.3):
        _wait(lambda: rx.connected)
        time.sleep(seconds)
        return np.concatenate([fake.pull(1, 4800) for _ in range(3)])

    _wait(lambda: rx.squelch_open)
    a = heard()
    assert np.abs(a).max() > 0.1                         # the station's tone, on the laptop's speaker
    spec = np.abs(np.fft.rfft(a[-4800:] * np.hanning(4800)))
    assert abs(int(np.argmax(spec)) * 10 - 1000) <= 20   # still 1 kHz after being brought up to 48 kHz

    rtl.on_air = False                                   # the station goes away: silence, not hiss
    _wait(lambda: not rx.squelch_open)
    fake.pull(1, 48_000)                                 # what had already been received is played out
    assert np.abs(heard(0.2)).max() == 0.0
    rtl.on_air = True
    _wait(lambda: rx.squelch_open)
    assert np.abs(heard()).max() > 0.1

    link.talk(True)                                      # a transceiver's habit: quiet while talking...
    fake.pull(1, 480)                                    # (the speaker's next request empties what was waiting)
    assert np.abs(heard(0.2)).max() == 0.0
    link.talk(False)
    link.duplex = True                                   # ...unless asked to go on listening
    link.talk(True)
    assert np.abs(heard(0.3)).max() > 0.1
    link.stop()
    assert not rx.running and all(s.closed for s in fake.streams)

    link.squelch = False                                 # squelch off: the noise is heard too
    rtl.on_air = False
    assert link.start(sdr.IN, "Radio TX")
    _wait(lambda: rx.connected and not rx.squelch_open)
    assert np.abs(heard(0.4)).max() > 0.05
    link.stop()


# ---- HackRF, through its own hackrf_transfer program -------------------------------------------------
FAKE = [sys.executable, os.path.join(os.path.dirname(__file__), "fake_hackrf.py")]


@pytest.fixture
def hackrf_log(tmp_path, monkeypatch):
    log = tmp_path / "hackrf_args.txt"
    monkeypatch.setenv("FAKE_HACKRF_LOG", str(log))
    monkeypatch.setenv("FAKE_HACKRF_PACE", "0")
    monkeypatch.delenv("FAKE_HACKRF_FAIL", raising=False)
    monkeypatch.setenv("FAKE_HACKRF_STATION", "145800000")
    return log


def _starts(log):
    return log.read_text().splitlines() if log.exists() else []


def test_hackrf_is_only_ever_started_to_receive_and_is_tuned_in_software(hackrf_log):
    src = sdr.HackRf(FAKE)
    src.open()
    src.set_rate(sdr.RATE)
    src.set_ppm(0)
    src.set_gain(None)
    src.set_freq(145_800_000 - sdr.OFFSET)             # as the receiver asks: the station 60 kHz above centre
    d = sdr.NbfmDemod()
    audio = np.concatenate([d.process(src.read(sdr.CHUNK)) for _ in range(8)])
    assert _tone(audio[-6000:], 1000) > 0.9 and d.open
    hw = 145_800_000 - sdr.OFFSET - sdr.HACKRF_AHEAD
    assert _starts(hackrf_log) == [f"-r - -f {hw} -s 2400000 -a 0 -l 24 -g 20"]

    # a satellite's Doppler shift, or a few hundred kHz: followed without starting it again
    for step in (-2500, -5000, -9500, 250_000, -300_000):
        src.set_freq(145_800_000 - sdr.OFFSET + step)
        src.read(sdr.CHUNK)
    assert src.restarts == 1
    src.set_freq(145_800_000 - sdr.OFFSET - 4000)      # 4 kHz low: the station is no longer in the channel...
    d = sdr.NbfmDemod()
    for _ in range(6):
        off = d.process(src.read(sdr.CHUNK))
    src.set_freq(145_800_000 - sdr.OFFSET)             # ...and back on it
    d = sdr.NbfmDemod()
    on = np.concatenate([d.process(src.read(sdr.CHUNK)) for _ in range(6)])
    assert _tone(on[-6000:], 1000) > 0.9 and src.restarts == 1 and len(off)

    src.set_freq(446_000_000)                          # another band: started again there
    src.read(sdr.CHUNK)
    src.set_gain(37.0)                                 # the LNA goes in steps of 8 dB
    src.set_ppm(-3)
    src.read(sdr.CHUNK)
    src.close()
    lines = _starts(hackrf_log)
    assert len(lines) == 3 and lines[1].startswith(f"-r - -f {446_000_000 - sdr.HACKRF_AHEAD} ")
    assert lines[2].endswith("-a 0 -l 40 -g 20 -C -3")
    assert all(" -t " not in " " + ln + " " and "-x" not in ln and "-a 1" not in ln for ln in lines)


def test_hackrf_keeps_up_with_real_time(hackrf_log):
    src = sdr.HackRf(FAKE)
    src.set_freq(145_800_000 - sdr.OFFSET)
    d = sdr.NbfmDemod()
    d.process(src.read(sdr.CHUNK))                     # starting the program is not what is being timed
    t0 = time.perf_counter()
    for _ in range(10):                                # one second of signal
        d.process(src.read(sdr.CHUNK))
    took = time.perf_counter() - t0
    src.close()
    print(f"one second of HackRF samples handled in {took:.2f} s (stand-in's own work included)")
    assert took < 0.8


def test_hackrf_missing_program_and_missing_radio(hackrf_log, monkeypatch, tmp_path):
    with pytest.raises(sdr.SdrError, match="hackrf_transfer program was not found"):
        sdr.HackRf("").open()
    with pytest.raises(sdr.SdrError, match="hackrf_transfer program was not found"):
        sdr.HackRf(str(tmp_path / "hackrf_transfer.exe")).open()
    assert sdr.find_hackrf(str(tmp_path)) == ""
    exe = tmp_path / ("hackrf_transfer.exe" if os.name == "nt" else "hackrf_transfer")
    exe.write_bytes(b"")
    assert sdr.find_hackrf(str(tmp_path)) == str(exe) == sdr.find_hackrf(str(exe))
    monkeypatch.setenv("FAKE_HACKRF_FAIL", "1")
    src = sdr.HackRf(FAKE)
    src.open()
    src.set_freq(145_740_000)
    with pytest.raises(sdr.SdrError, match="HackRF not found.*plugged in"):
        src.read(sdr.CHUNK)
    src.close()


def test_receiver_with_a_hackrf_follows_without_restarting(hackrf_log, monkeypatch):
    monkeypatch.setenv("FAKE_HACKRF_PACE", "1")
    said, got, made = [], [], []

    def make():
        made.append(sdr.HackRf(FAKE))
        return made[-1]

    rx = sdr.Receiver(make, on_error=said.append)
    rx.set_freq(145_800_000)
    rx.add_sink(got.append)
    _wait(lambda: rx.connected and rx.squelch_open, 8)
    assert rx.tuner == "HackRF One" and not said
    for hz in (145_797_500, 145_795_000, 145_800_000):   # a pass's worth of steps
        rx.set_freq(hz)
        time.sleep(0.3)
    _wait(lambda: rx.squelch_open, 4)
    assert made[0].restarts == 1 and len(made) == 1
    got.clear()                                          # what was heard while off frequency does not count
    _wait(lambda: sum(len(b) for b in got) > 8000, 4)
    assert _tone(np.concatenate(got)[-6000:], 1000) > 0.9
    rx.set_freq(14_074_000)                              # a HackRF does tune HF
    _wait(lambda: made[0].restarts == 2, 5)
    rx.stop()
    assert not rx.running and not said


def test_receiver_says_once_what_is_wrong_and_recovers(rtl, monkeypatch):
    monkeypatch.setattr(sdr, "RETRY_S", 0.2)
    said, got = [], []
    port = {"n": 9}                                      # nothing answers there
    rx = sdr.Receiver(lambda: sdr.RtlTcp("127.0.0.1", port["n"], timeout=0.3), on_error=said.append)
    rx.set_freq(145_800_000)
    rx.add_sink(got.append)
    _wait(lambda: said)
    time.sleep(0.8)                                      # several more attempts
    assert len(said) == 1 and "start rtl_tcp" in said[0] and not got
    port["n"] = rtl.port                                 # rtl_tcp is started: it carries on by itself
    _wait(lambda: got and rx.connected)
    rx.set_freq(14_074_000)                              # a dongle cannot tune HF
    _wait(lambda: len(said) == 2)
    assert "cannot tune 14.0740 MHz" in said[1]
    rx.set_freq(145_800_000)
    n = len(got)
    _wait(lambda: len(got) > n + 2)
    rx.stop()
    assert not rx.running
