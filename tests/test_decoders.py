"""The decoders as the program runs them: through the FM receiver chain (not just on the
audio their own modulators make), handed on by the decoder bank, and the aircraft view."""

import threading
import time

import numpy as np
import pytest

from hertzmes import adsb, ais, ax25, decoders, same, sdr


def _wait(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def _fm_from_audio(audio, deviation=3000.0, noise=0.02, seed=1):
    """A narrow-FM transmitter: 12 kHz audio (peak 1 = full deviation) to samples at sdr.RATE,
    placed where the receiver chain expects the wanted signal (OFFSET above the centre)."""
    up = np.interp(np.arange(len(audio) * 20) / 20.0, np.arange(len(audio)), audio)
    t = np.arange(len(up)) / sdr.RATE
    phase = 2 * np.pi * np.cumsum(up) * deviation / sdr.RATE
    rng = np.random.default_rng(seed)
    iq = 0.5 * np.exp(1j * (phase + 2 * np.pi * sdr.OFFSET * t))
    return (iq + noise * (rng.standard_normal(len(up)) + 1j * rng.standard_normal(len(up)))).astype(np.complex64)


def _fm_from_disc(disc48, hz_per_unit=2400.0, noise=0.02, seed=2):
    """The same for a data signal given as frequency against time at 48 kHz (AIS)."""
    up = np.repeat(disc48, 5)
    t = np.arange(len(up)) / sdr.RATE
    phase = 2 * np.pi * np.cumsum(up) * hz_per_unit / sdr.RATE
    rng = np.random.default_rng(seed)
    iq = 0.5 * np.exp(1j * (phase + 2 * np.pi * sdr.OFFSET * t))
    return (iq + noise * (rng.standard_normal(len(up)) + 1j * rng.standard_normal(len(up)))).astype(np.complex64)


def _chunks(x, n=sdr.CHUNK):
    return [x[i:i + n] for i in range(0, len(x), n)]


POSITION = ax25.aprs_frame("N0ABC-9", ax25.position_info(38.123, -84.456, "/>", "on the road"))
HEADER = "ZCZC-WXR-TOR-021095-021119-021193+0045-1231432-KJKL/NWS-"


# ---- through the receiver chain ---------------------------------------------------------------
def test_packet_survives_the_fm_receiver():
    audio = np.concatenate([np.zeros(3000, np.float32), ax25.modulate(POSITION, amplitude=0.6), np.zeros(3000, np.float32)])
    for noise in (0.02, 0.08):                       # a strong signal and a middling one
        d, dem, got = sdr.NbfmDemod(), ax25.Demodulator(), []
        for iq in _chunks(_fm_from_audio(audio / 0.6 * 0.8, noise=noise)):
            got += dem.feed(d.process(iq))
        assert [str(f) for f in got] == [str(POSITION)], (noise, got)
    rep = ax25.parse_aprs(got[0])
    assert rep.kind == "position" and abs(rep.lat - 38.123) < 0.01 and abs(rep.lon + 84.456) < 0.01


def test_weather_alert_survives_the_fm_receiver():
    audio = np.concatenate([np.zeros(6000, np.float32), same.encode(HEADER, 0.8), np.zeros(48_000, np.float32)])
    d, dec, got = sdr.NbfmDemod(), same.Decoder(), []
    for iq in _chunks(_fm_from_audio(audio, noise=0.05)):
        got += dec.feed(d.process(iq))
    got += dec.flush()
    assert len(got) == 1 and got[0].event == "TOR" and got[0].station == "KJKL/NWS"
    assert got[0].summary().startswith("Tornado Warning from the National Weather Service")


def test_ship_position_survives_the_fm_receiver():
    payload = ais.unarmor("177KQJ5000G?tO`K>RA1wUbN0TKH")
    disc = np.concatenate([np.zeros(4800, np.float32), ais.modulate(payload), np.zeros(4800, np.float32),
                           ais.modulate(payload), np.zeros(9600, np.float32)])
    d, dem, got = sdr.NbfmDemod(), ais.Demodulator(), []
    d.on_disc = lambda x: got.extend(dem.feed(x.astype(np.float32)))
    for iq in _chunks(_fm_from_disc(disc)):
        d.process(iq)
    got += dem.flush()
    assert got and all(p == payload for p in got), got
    rep = ais.decode(got[0])
    assert rep.mmsi == 477553000 and abs(rep.lat - 47.5828) < 0.001 and "477553000" in rep.summary()


# ---- the bank ---------------------------------------------------------------------------------
class FakeReceiver:
    def __init__(self, freq, mode=sdr.NFM):
        self.freq, self.mode = freq, mode
        self.passive = []
        self.demod = sdr.Demod(mode)


def _push(bank, fn, audio, n=1200):
    """Hand audio over no faster than the decoders take it (a receiver delivers it in real time)."""
    for block in _chunks(audio, n):
        while bank._q.qsize() > 30:
            time.sleep(0.005)
        fn(block)


def test_bank_hands_on_what_is_decoded_once_each():
    rx = FakeReceiver(144_390_000)
    said = []
    bank = decoders.Bank(rx, lambda kind, freq, text: said.append((kind, freq, text)))
    bank.attach()
    assert rx.passive and rx.demod.nfm.on_disc is not None
    packet = np.concatenate([ax25.modulate(POSITION), np.zeros(2400, np.float32)])
    other = ax25.modulate(ax25.Frame("ID", "W1AW", [], b"hello there"))
    _push(bank, rx.passive[0], np.concatenate([packet, packet, other, np.zeros(6000, np.float32)]))
    _wait(lambda: len(said) >= 2)
    time.sleep(0.3)
    assert [k for k, _, _ in said] == ["APRS", "PACKET"]            # the repeat of the first is not said twice
    assert said[0][1] == 144_390_000 and said[0][2].startswith("N0ABC-9") and "38.123" in said[0][2]
    assert said[1][2] == "W1AW>ID:hello there"

    rx.freq = 162_475_000                                            # moved: weather radio
    _push(bank, rx.passive[0], np.concatenate([same.encode(HEADER), same.encode_eom(), np.zeros(60_000, np.float32)]))
    _wait(lambda: [k for k, _, _ in said][2:] == ["ALERT", "WX"], 10)
    assert said[2][1] == 162_475_000 and "Tornado Warning" in said[2][2] and "Kentucky" in said[2][2]

    rx.mode = sdr.AM                                                 # packet tones in AM are not looked at
    n = len(said)
    _push(bank, rx.passive[0], np.concatenate([other, np.zeros(6000, np.float32)]))
    time.sleep(0.5)
    assert len(said) == n and bank.dropped == 0
    bank.stop()
    assert not rx.passive and rx.demod.nfm.on_disc is None


def test_bank_decodes_ships_only_on_the_ais_channels():
    payload = ais.unarmor("177KQJ5000G?tO`K>RA1wUbN0TKH")
    disc = np.concatenate([np.zeros(2400, np.float32), ais.modulate(payload), np.zeros(9600, np.float32)])
    heard = {}
    for freq in (162_025_000, 156_800_000):
        rx = FakeReceiver(freq)
        said = heard[freq] = []
        bank = decoders.Bank(rx, lambda kind, f, text, said=said: said.append((kind, f, text)))
        bank.attach()
        _push(bank, rx.demod.nfm.on_disc, disc, 4800)
        time.sleep(0.6)
        bank.stop()
    assert len(heard[162_025_000]) == 1 and heard[156_800_000] == []      # marine channel 16 is voice, not AIS
    kind, freq, text = heard[162_025_000][0]
    assert kind == "SHIP" and freq == 162_025_000 and "477553000" in text


def test_bank_morse_only_when_asked():
    from hertzmes import cw

    audio = np.concatenate([np.zeros(6000, np.float32), cw.encode("CQ CQ DE N0ABC K", wpm=20), np.zeros(72_000, np.float32)])
    for wanted in (False, True):
        rx = FakeReceiver(7_030_000, sdr.USB)
        said = []
        bank = decoders.Bank(rx, lambda kind, f, text: said.append((kind, f, text)), morse=lambda: wanted)
        bank.attach()
        _push(bank, rx.passive[0], audio)
        if wanted:
            _wait(lambda: said, 12)
            time.sleep(0.5)
        else:
            time.sleep(1.0)
        bank.stop()
        text = " ".join(t for _, _, t in said)
        assert ("CQ CQ DE N0ABC" in text and said[0][0] == "MORSE") if wanted else not said, said


def test_bank_does_not_hold_the_receiver_up_or_keep_it_running(tmp_path):
    rx = sdr.Receiver(lambda: sdr.RtlTcp("127.0.0.1", 9, timeout=0.2))
    bank = decoders.Bank(rx, lambda *a: None)
    bank.attach()
    assert not rx.running                                           # listening in does not start the receiver
    t0 = time.perf_counter()
    for _ in range(200):                                            # far more than the decoders can take at once
        rx.passive[0](np.zeros(1200, np.float32))
    assert time.perf_counter() - t0 < 0.5
    bank.stop()


# ---- aircraft ---------------------------------------------------------------------------------
REFERENCE = ("8D4840D6202CC371C32CE0576098", "8D40621D58C382D690C8AC2863A7", "8D40621D58C386435CC412692AD6",
             "8D485020994409940838175B284F")


class PlaneSource:
    """Stands in for a HackRF on 1090 MHz: noise with the reference messages in it, over and over."""

    def __init__(self, fail=False):
        self.fail, self.closed, self.n = fail, False, 0
        self.rng = np.random.default_rng(7)

    def open(self):
        if self.fail:
            raise sdr.SdrError("the hackrf_transfer program was not found: see SETUP > SDR")

    def read(self, n):
        if self.closed:
            raise sdr.SdrError("closed")
        time.sleep(0.02)
        iq = (0.03 * (self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n))).astype(np.complex64)
        at = 20_000
        for hexmsg in REFERENCE:
            burst = adsb.modulate(bytes.fromhex(hexmsg))
            iq[at:at + len(burst)] += burst
            at += 30_000
        self.n += 1
        return iq

    def close(self):
        self.closed = True


def test_aircraft_view_builds_the_table():
    tables, said = [], []
    air = decoders.Aircraft(PlaneSource, tables.append, said.append, receiver_pos=(52.0, 4.4))
    air.start()
    assert air.running
    _wait(lambda: tables and len(tables[-1]) >= 3, 10)
    air.stop()
    assert not air.running and not said and air.frames >= 8
    by = {p.icao: p for p in tables[-1]}
    assert by["4840D6"].callsign.strip() == "KLM1023"
    # the even and the odd frame keep alternating: the position is the newer one's, a kilometre apart at most
    assert by["40621D"].altitude == 38000 and abs(by["40621D"].lat - 52.2615) < 0.006 and abs(by["40621D"].lon - 3.929) < 0.012
    assert abs(by["485020"].speed - 159.2) < 0.1 and "kt heading 183" in by["485020"].summary()


def test_aircraft_view_says_when_there_is_no_hackrf():
    tables, said = [], []
    air = decoders.Aircraft(lambda: PlaneSource(fail=True), tables.append, said.append)
    air.start()
    _wait(lambda: said)
    assert "hackrf_transfer program was not found" in said[0] and said[0][0] == "T" and not tables
    air.stop()


# ---- broadcast FM's station text, NAVTEX and weather fax --------------------------------------------
def test_bank_reads_a_broadcast_stations_text():
    from hertzmes import rds
    from tests.test_rds import modulate_mpx, program

    rx = FakeReceiver(98_100_000, sdr.WFM)
    said = []
    bank = decoders.Bank(rx, lambda kind, f, text: said.append((kind, f, text)))
    bank.attach()
    assert rx.demod.on_wfm is not None
    pi = rds.pi_for("WXYZ")
    disc = modulate_mpx(program(pi, "ROCK 98 ", "Now playing: test", rounds=4))
    _push(bank, rx.demod.on_wfm, disc.astype(np.float32), 24_000)
    _wait(lambda: any(k == "RDS" and "Now playing: test" in t for k, _, t in said), 10)
    kind, freq, text = next(x for x in said if "Now playing" in x[2])
    assert freq == 98_100_000 and text.startswith("WXYZ 98.1") and '"ROCK 98 "' in text
    n = len(said)
    _push(bank, rx.demod.on_wfm, disc.astype(np.float32), 24_000)      # the same text again: not news
    time.sleep(1.0)
    assert len(said) == n
    rx.mode = sdr.NFM                                                   # only broadcast FM is looked at for it
    bank.stop()
    assert rx.demod.on_wfm is None


def test_bank_reads_navtex_and_fax_from_a_radios_sound_card():
    from hertzmes import navtex, wefax

    rx = FakeReceiver(0, sdr.USB)                       # the SDR is not what is heard here
    said, reports = [], []
    bank = decoders.Bank(rx, lambda kind, f, text: said.append((kind, f, text)),
                         on_report=lambda kind, r: reports.append((kind, r)))
    bank.attach()
    audio = navtex.encode("GALE WARNING NORTH SEA. WINDS SW 8 TO 9.", station="A", subject="B", serial=7)
    for i in range(0, len(audio), 1200):
        while bank._q.qsize() > 30:
            time.sleep(0.005)
        bank.heard(audio[i:i + 1200], 518_000, sdr.USB)
    _wait(lambda: any(k == "NAVTEX" for k, _, _ in said), 15)
    kind, freq, text = next(x for x in said if x[0] == "NAVTEX")
    assert freq == 518_000 and "AB07" in text and "GALE WARNING NORTH SEA" in text, text

    chart = wefax.test_chart(60)
    audio = wefax.encode(chart, phasing_s=10, start_s=5, stop_s=5, black_s=2)
    for i in range(0, len(audio), 1200):
        while bank._q.qsize() > 30:
            time.sleep(0.005)
        bank.heard(audio[i:i + 1200], 8_682_000, sdr.USB)
    bank.heard(np.zeros(24_000, np.float32), 8_682_000, sdr.USB)
    _wait(lambda: reports, 30)
    kind, image = reports[0]
    assert kind == "fax" and image.shape[1] == chart.shape[1] and abs(image.shape[0] - chart.shape[0]) <= 3
    assert any(k == "FAX" and "starting" in t for k, _, t in said)
    assert any(k == "FAX" and "received" in t for k, _, t in said)
    bank.stop()


# ---- weather balloons and 9600-baud packet: the fast data that comes off the discriminator -------------
def test_a_balloon_survives_the_fm_receiver_and_reaches_the_map():
    from hertzmes import sonde, tracks

    frames = [sonde.encode("S1234567", 3100 + k, 37.2001 + k * 2e-4, -84.5002, 12_345.0 + 5.0 * k, 14.0, 75.0, 5.0,
                           1_795_000_000.0 + k) for k in range(3)]
    gap = np.zeros(22_400, np.float32)                               # a sonde sends one frame a second
    disc = np.concatenate([gap] + [x for f in frames for x in (sonde.modulate(f), gap)])
    d, dem, got = sdr.NbfmDemod(), sonde.Demodulator(), []
    d.on_disc = lambda x: got.extend(dem.feed(x))
    for iq in _chunks(_fm_from_disc(disc, hz_per_unit=48_000 / (2 * np.pi), noise=0.05)):
        d.process(iq)
    assert [r.frame for r in got] == [3100, 3101, 3102] and got[0].serial == "S1234567"
    assert abs(got[0].lat - 37.2001) < 1e-4 and abs(got[0].lon + 84.5002) < 1e-4 and abs(got[0].alt_m - 12_345) < 5
    assert abs(got[0].climb_ms - 5.0) < 0.2 and abs(got[0].speed_ms - 14.0) < 0.2 and abs(got[0].heading - 75.0) < 1

    # through the bank: only in the balloons' band, and each report goes to the map
    heard = {}
    for freq in (403_500_000, 446_000_000):
        rx = FakeReceiver(freq)
        said, reports = [], []
        heard[freq] = (said, reports)
        bank = decoders.Bank(rx, lambda kind, f, text, said=said: said.append((kind, f, text)),
                             on_report=lambda kind, rep, reports=reports: reports.append((kind, rep)))
        bank.attach()
        _push(bank, rx.demod.nfm.on_disc, disc, 4800)
        if freq < 410_000_000:
            _wait(lambda: len(reports) >= 3, 4)
        else:
            time.sleep(0.8)                              # nothing is to come: only see that nothing does
        bank.stop()
    said, reports = heard[403_500_000]
    assert [k for k, _ in reports] == ["balloon"] * 3 and heard[446_000_000] == ([], [])
    assert said and said[0][0] == "SONDE" and "S1234567" in said[0][2]
    store = tracks.Tracks()
    for _kind, rep in reports:
        store.sonde(rep, 100.0)
    t = store.current(101.0)[0]
    assert t.kind == tracks.BALLOON and abs(t.alt_m - 12_355) < 10 and "climbing" in t.detail


def test_9600_baud_packet_through_the_fm_receiver_only_when_asked_for():
    from hertzmes import g3ruh

    audio = np.concatenate([np.zeros(4800, np.float32), g3ruh.modulate(POSITION), np.zeros(9600, np.float32)])
    heard = {}
    for wanted in (True, False):
        rx = FakeReceiver(145_825_000)
        said, reports = [], []
        heard[wanted] = (said, reports)
        bank = decoders.Bank(rx, lambda kind, f, text, said=said: said.append((kind, f, text)),
                             on_report=lambda kind, rep, reports=reports: reports.append(kind))
        bank.fast_packet = lambda wanted=wanted: wanted
        bank.attach()
        # as the receiver's discriminator would deliver it: the transmitter's audio is its frequency deviation
        _push(bank, rx.demod.nfm.on_disc, audio * 0.8, 4800)
        if wanted:
            _wait(lambda: len(said) >= 1, 3)
        else:
            time.sleep(0.8)
        bank.stop()
    said, reports = heard[True]
    assert len(said) == 1 and said[0][0] == "APRS" and said[0][2].startswith("N0ABC-9") and said[0][2].endswith("(9600)")
    assert reports == ["aprs"] and heard[False] == ([], [])
    # and the listeners that measure a repeater's tone get the same discriminator blocks
    rx = FakeReceiver(146_940_000)
    bank = decoders.Bank(rx, lambda *a: None)
    seen = []
    bank.disc_listeners.append(lambda d: seen.append(len(d)))
    bank.attach()
    rx.demod.nfm.on_disc(np.zeros(4800, np.float32))
    bank.stop()
    assert seen == [4800]
