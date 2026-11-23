"""1200 baud packet and APRS: frames to bytes, bytes to audio and back through noise, tone
imbalance and clock error, and what APRS packets say. The APRS examples are the ones in the
APRS Protocol Reference 1.0.1; the two Mic-E packets are from Ham::APRS::FAP's tests."""

import time

import numpy as np
import pytest

from hertzmes import ax25
from hertzmes.ax25 import Demodulator, Frame, modulate, parse_aprs
from hertzmes.dsp import FS


def _frame(text: str = "!4903.50N/07201.75W-Test 001234", source: str = "N0ABC-9") -> Frame:
    return ax25.aprs_frame(source, text.encode("latin-1"))


def _tilt(audio: np.ndarray, db: float) -> np.ndarray:
    """A receiver's de-emphasis (db below zero) or a transmitter's pre-emphasis: a steady
    slope that leaves 2200 Hz `db` above 1200 Hz."""
    spec = np.fft.rfft(audio.astype(np.float64))
    f = np.maximum(np.fft.rfftfreq(len(audio), 1 / FS), 300.0)
    gain = 10 ** (db * np.log2(f / 1200) / np.log2(2200 / 1200) / 20)
    return np.fft.irfft(spec * gain, len(audio))


def _noisy(audio: np.ndarray, snr_db: float, seed: int) -> np.ndarray:
    """White noise over the whole 0 to 6 kHz band, so many dB below the signal."""
    rng = np.random.default_rng(seed)
    power = float(np.mean(audio.astype(np.float64) ** 2))
    return audio + rng.normal(0, np.sqrt(power / 10 ** (snr_db / 10)), len(audio))


def _level(audio: np.ndarray, freq: float) -> float:
    n = np.arange(len(audio))
    return float(abs(np.sum(audio * np.exp(-2j * np.pi * freq / FS * n))) * 2 / len(audio))


def _heard(audio: np.ndarray, block: int = 0) -> list[str]:
    demod = Demodulator()
    if not block:
        return [str(f) for f in demod.feed(audio)]
    return [str(f) for p in range(0, len(audio), block) for f in demod.feed(audio[p:p + block])]


# ----------------------------------------------------------------------------- frames

def test_fcs_check_value():
    assert ax25.fcs(b"123456789") == 0x906E
    assert ax25.fcs(b"") == 0


def test_frame_bytes():
    frame = Frame("APRS-1", "N0ABC-9", ["WIDE1-1*", "W2XYZ-15", "WIDE2-1"], b"hello")
    data = frame.encode()
    assert data[:7] == bytes([0x82, 0xA0, 0xA4, 0xA6, 0x40, 0x40, 0xE2])       # "APRS  ", SSID 1
    assert data[7:14] == bytes([0x9C, 0x60, 0x82, 0x84, 0x86, 0x40, 0x72])     # "N0ABC ", SSID 9
    assert data[20] == 0xE2             # WIDE1-1 has repeated it
    assert data[27] == 0x7E             # W2XYZ-15 has not
    assert data[34] == 0x63             # WIDE2-1, and the address field ends here
    assert all(b & 1 == 0 for b in data[:34])
    assert data[35:] == b"\x03\xf0hello"
    assert Frame.decode(data) == frame
    assert str(frame) == "N0ABC-9>APRS-1,WIDE1-1*,W2XYZ-15,WIDE2-1:hello"


def test_frame_round_trips():
    for frame in (Frame("APRS", "N0ABC"),
                  Frame("APZHMZ", "W1AW-15", ["WIDE1-1", "WIDE2-2"], bytes(range(256))),
                  Frame("T7SYWP", "A1A-1", ["N0ABC-3*", "K1ABC*", "WIDE2*"], b"`c51!f?>/"),
                  Frame("ID", "N0ABC-7", ["A", "B", "C", "D", "E", "F", "G", "H-15*"], b"\r")):
        again = Frame.decode(frame.encode())
        assert again == frame
        assert again.control == 0x03 and again.pid == 0xF0
    assert str(Frame("APRS", "N0ABC", [], b"caf\xe9")) == "N0ABC>APRS:caf\xe9"
    assert Frame("aprs", " n0abc-9 ").encode() == Frame("APRS", "N0ABC-9").encode()


def test_frames_without_a_protocol_byte():
    """Connected-mode supervisory frames (here RR) have no PID and no information."""
    data = Frame("N0ABC", "K1ABC-2").encode()[:14] + b"\x11"
    frame = Frame.decode(data)
    assert (frame.control, frame.info) == (0x11, b"")
    assert frame.encode() == data


@pytest.mark.parametrize("bad", [
    Frame("TOOLONGX", "N0ABC"), Frame("APRS", "N0ABC-16"), Frame("APRS", "N0 ABC"), Frame("APRS", ""),
    Frame("APRS", "N0ABC*"), Frame("APRS", "N0ABC", ["WIDE1-1"] * 9), Frame("APRS", "N0ABC", [], bytes(257)),
])
def test_encode_refuses(bad):
    with pytest.raises(ValueError):
        bad.encode()


def test_decode_refuses_garbage():
    good = Frame("APRS", "N0ABC-9", ["WIDE1-1"], b"x").encode()
    for bad in (b"", b"hello", good[:14], good[:21], good[:20],
                bytes([good[0] | 1]) + good[1:],                    # the address field ends inside a callsign
                bytes(b & 0xFE for b in good[:21]) + good[21:] * 9,     # and here it never ends
                b"\x40" * 6 + good[6:],                             # an empty callsign
                bytes([ord("a") << 1]) + good[1:],                  # lower case is not a callsign
                bytes(range(0, 200, 2))):
        with pytest.raises(ValueError):
            Frame.decode(bad)


# ----------------------------------------------------------------------------- audio

def test_modulated_audio():
    frame = _frame()
    audio = modulate(frame, tx_delay_ms=300, amplitude=0.5)
    assert audio.dtype == np.float32
    assert 0.49 < float(np.max(np.abs(audio))) <= 0.5
    bits = len(ax25._line_bits(frame, 300))
    assert len(audio) == bits * 10 and bits >= 45 * 8 + (len(frame.encode()) + 2) * 8 + 16
    # One running phase: no step between samples is bigger than the high tone's own.
    assert float(np.max(np.abs(np.diff(audio)))) <= 0.5 * 2 * np.sin(np.pi * 2200 / FS) + 1e-6
    # Nearly all of the power is around the two tones.
    power = np.abs(np.fft.rfft(audio.astype(np.float64))) ** 2
    f = np.fft.rfftfreq(len(audio), 1 / FS)
    assert power[(f > 900) & (f < 2500)].sum() > 0.95 * power.sum()
    assert power[f < 600].sum() < 0.01 * power.sum() and power[f > 3000].sum() < 0.01 * power.sum()
    assert len(modulate(frame, tx_delay_ms=0)) < len(modulate(frame, tx_delay_ms=100)) < len(audio)
    assert float(np.max(np.abs(modulate(frame, amplitude=0.1)))) == pytest.approx(0.1, rel=0.01)
    assert audio[0] == 0.0


def test_round_trip_clean():
    frame = Frame("APRS-1", "N0ABC-9", ["WIDE1-1*", "WIDE2-1"],
                  b"=4903.50N/07201.75W-clean \xff\x00\x7e\x7e\xff\xff")
    got = Demodulator().feed(modulate(frame))
    assert got == [frame]               # once, although every decoder inside gets it


def test_round_trip_every_byte_value():
    """All ones needs the most stuffed bits; 0x7E in the data must not end the frame."""
    for info in (bytes(range(256)), b"\xff" * 200, b"\x7e" * 60, b"\x00" * 60, b""):
        frame = Frame("APZHMZ", "N0ABC", [], info)
        assert Demodulator().feed(modulate(frame, tx_delay_ms=100)) == [frame]


def test_round_trip_short_tx_delay_and_reset():
    demod = Demodulator()
    frame = _frame()
    assert demod.feed(modulate(frame, tx_delay_ms=40)) == [frame]
    demod.feed(modulate(frame)[:2000])
    demod.reset()
    assert demod.feed(modulate(frame, tx_delay_ms=40)) == [frame]


def test_round_trip_with_noise():
    """Ten frames, each in white noise 10 dB below it over the whole 6 kHz band."""
    for seed in range(10):
        frame = _frame(f"!4903.50N/07201.75W-noise test number {seed}")
        audio = _noisy(modulate(frame), 10.0, seed)
        assert Demodulator().feed(audio) == [frame], seed


def test_round_trip_weaker_noise_margin():
    """Still nearly all of them at 6 dB (measured while writing: half are lost near 3 dB)."""
    good = 0
    for seed in range(20):
        frame = _frame(f"!4903.50N/07201.75W-noise test number {seed}")
        good += Demodulator().feed(_noisy(modulate(frame), 6.0, 100 + seed)) == [frame]
    assert good >= 18


@pytest.mark.parametrize("db", [-6.0, 6.0, -3.0, 3.0, -9.0, 9.0])
def test_round_trip_tone_imbalance(db):
    """-6 is a receiver's de-emphasis (high tone at half the level), +6 a transmitter's pre-emphasis."""
    n = np.arange(FS)
    tones = _tilt(np.sin(2 * np.pi * 1200 / FS * n) + np.sin(2 * np.pi * 2200 / FS * n), db)
    assert 20 * np.log10(_level(tones, 2200) / _level(tones, 1200)) == pytest.approx(db, abs=0.01)
    frame = _frame()
    audio = _tilt(modulate(frame), db)
    assert Demodulator().feed(audio) == [frame]
    assert Demodulator().feed(_noisy(audio, 20.0, 3)) == [frame]


def test_tone_imbalance_needs_the_parallel_decoders():
    """With one tone four times the other, a decoder that weighs both alike loses frames that
    the set of three gets."""
    frames = [_frame(f">status number {n} padded out to a fair length .........") for n in range(12)]
    one = three = 0
    for db in (-12.0, 12.0):
        for frame in frames:
            audio = _tilt(modulate(frame), db)
            one += len(Demodulator(balance=(1.0,)).feed(audio))
            three += len(Demodulator().feed(audio))
    assert three == 24 and one < 24


@pytest.mark.parametrize("amplitude", [0.02, 0.9])
def test_round_trip_audio_level(amplitude):
    frame = _frame()
    audio = modulate(frame, amplitude=amplitude)
    assert float(np.max(np.abs(audio))) == pytest.approx(amplitude, rel=0.01)
    assert Demodulator().feed(audio) == [frame]
    assert Demodulator().feed(_noisy(audio, 10.0, 1)) == [frame]
    assert Demodulator().feed(audio + 0.05) == [frame]         # a steady offset from the sound card


@pytest.mark.parametrize("baud", [1212.0, 1188.0, 1224.0, 1176.0])
def test_round_trip_sender_clock_off(baud):
    """1% fast and slow, and 2% for good measure, with a long frame and with noise."""
    frame = _frame("!4903.50N/07201.75W-" + "the sender's clock is off " * 8)
    audio = modulate(frame, baud=baud)
    assert len(audio) == pytest.approx(len(modulate(frame)) * 1200 / baud, abs=1)
    assert Demodulator().feed(audio) == [frame]
    assert Demodulator().feed(_noisy(audio, 10.0, 2)) == [frame]
    assert Demodulator().feed(_tilt(audio, -6.0)) == [frame]
    assert Demodulator().feed(_tilt(audio, 6.0)) == [frame]


def _three() -> tuple[list[Frame], np.ndarray]:
    frames = [_frame("!4903.50N/07201.75W-first"), _frame(":WU2Z     :Testing{003", "K1ABC"),
              _frame(">third and last", "W1AW-15")]
    quiet = np.zeros(700, dtype=np.float32)
    audio = np.concatenate([modulate(frames[0]), modulate(frames[1], tx_delay_ms=20), quiet,
                            modulate(frames[2], tx_delay_ms=150), quiet])
    return frames, audio


def test_three_frames_in_a_row():
    frames, audio = _three()
    assert Demodulator().feed(audio) == frames
    assert Demodulator().feed(_noisy(audio, 12.0, 4)) == frames
    # The same frame twice is two frames: only the copies from the parallel decoders are merged.
    twice = np.concatenate([modulate(frames[0]), modulate(frames[0], tx_delay_ms=20)])
    assert Demodulator().feed(twice) == [frames[0], frames[0]]


def test_block_size_does_not_matter():
    frames, audio = _three()
    audio = _noisy(audio, 10.0, 5)
    whole = _heard(audio)
    assert whole == [str(f) for f in frames]
    for block in (997, 4096, 64, 7):
        assert _heard(audio, block) == whole, block
    assert _heard(audio.astype(np.float32), 997) == _heard(audio.astype(np.float32))


def test_block_size_does_not_matter_at_the_limit():
    """In noise that loses some frames, the same ones are lost however the audio is cut, and
    the decoders end in exactly the same state."""
    rng = np.random.default_rng(8)
    frames = [_frame(f">frame {n} " + "x" * int(rng.integers(5, 60))) for n in range(16)]
    audio = _noisy(np.concatenate([modulate(f, tx_delay_ms=100) for f in frames]), 3.0, 9)
    whole = Demodulator()
    want = [str(f) for f in whole.feed(audio)]
    assert 0 < len(want) < len(frames)
    for block in (997, 0):
        demod, got, pos = Demodulator(), [], 0
        while pos < len(audio):
            n = block or int(rng.integers(1, 2500))
            got += [str(f) for f in demod.feed(audio[pos:pos + n])]
            pos += n
        assert got == want
        for a, b in zip(demod._slicers, whole._slicers):
            assert (a.t, a.prev, a.ones, a.nbits, a.frame, a.last_x, a.last_d) == \
                   (b.t, b.prev, b.ones, b.nbits, b.frame, b.last_x, b.last_d)


def test_nothing_from_noise_silence_or_tones():
    rng = np.random.default_rng(6)
    assert Demodulator().feed(rng.normal(0, 0.3, FS * 60)) == []
    assert Demodulator().feed(np.zeros(FS * 2, dtype=np.float32)) == []
    assert Demodulator().feed(np.zeros(0, dtype=np.float32)) == []
    n = np.arange(FS * 2)
    for freq in (1200, 2200, 1000):
        assert Demodulator().feed(0.5 * np.sin(2 * np.pi * freq / FS * n)) == []
    assert Demodulator().feed(np.full(1000, np.nan)) == []


def test_a_damaged_frame_is_not_returned():
    """One wrong tone in the middle: the checksum fails and nothing comes out."""
    frame = _frame()
    audio = modulate(frame, tx_delay_ms=100).copy()
    mid = len(audio) // 2 // 10 * 10
    audio[mid:mid + 30] = 0.5 * np.sin(2 * np.pi * 1700 / FS * np.arange(30))
    assert Demodulator().feed(audio) == []
    assert Demodulator().feed(modulate(frame)[:-400]) == []    # cut off before the checksum


def test_demodulation_speed():
    frames = [_frame(f"!4903.50N/07201.75W-speed test frame {n} " + "." * 30) for n in range(12)]
    audio = _noisy(np.concatenate([modulate(f, tx_delay_ms=200) for f in frames]), 12.0, 7)[:10 * FS]
    assert len(audio) == 10 * FS
    start = time.perf_counter()
    got = Demodulator().feed(audio)
    whole = time.perf_counter() - start
    demod = Demodulator()
    start = time.perf_counter()
    pieces = [f for p in range(0, len(audio), 1024) for f in demod.feed(audio[p:p + 1024])]
    split = time.perf_counter() - start
    print(f"\ndemodulating 10 s of audio: {whole * 1000:.0f} ms in one block, "
          f"{split * 1000:.0f} ms in 1024-sample blocks, {len(got)} frames")
    assert len(got) >= 10 and pieces == got
    assert whole < 2.0 and split < 2.0


# ----------------------------------------------------------------------------- APRS, reading

LAT, LON = 49 + 3.50 / 60, -(72 + 1.75 / 60)        # 4903.50N 07201.75W, the specification's favourite


def _report(text: str, dest: str = "APRS", source: str = "N0ABC-9") -> ax25.Report:
    return parse_aprs(Frame(dest, source, ["WIDE1-1"], text.encode("latin-1")))


def test_position_without_timestamp():
    r = _report("!4903.50N/07201.75W-Test 001234")
    assert (r.kind, r.source, r.symbol, r.text) == ("position", "N0ABC-9", "/-", "Test 001234")
    assert r.lat == pytest.approx(LAT, abs=1e-6) and r.lon == pytest.approx(LON, abs=1e-6)
    assert (r.timestamp, r.messaging, r.course, r.speed, r.altitude) == ("", False, None, None, None)
    r = _report("=4903.50N/07201.75W-Test /A=001234")
    assert r.messaging and r.text == "Test"
    assert r.altitude == pytest.approx(1234 * 0.3048)
    r = _report("!4903.50S\\07201.75E#PHG5132\r\n")
    assert r.lat == pytest.approx(-LAT) and r.lon == pytest.approx(-LON)
    assert (r.symbol, r.text) == ("\\#", "PHG5132")


def test_position_with_timestamp():
    r = _report("/092345z4903.50N/07201.75W>Test1234")
    assert (r.kind, r.timestamp, r.symbol, r.text) == ("position", "092345z", "/>", "Test1234")
    assert r.messaging is False
    assert r.lat == pytest.approx(LAT) and r.lon == pytest.approx(LON)
    r = _report("@092345/4903.50N/07201.75W>Test1234")
    assert (r.kind, r.timestamp, r.symbol, r.text) == ("position", "092345/", "/>", "Test1234")
    assert r.messaging is True
    assert r.lat == pytest.approx(LAT) and r.lon == pytest.approx(LON)
    r = _report("/234517h4903.50N/07201.75W>Test1234")
    assert r.timestamp == "234517h" and r.lat == pytest.approx(LAT)


def test_position_with_course_speed_and_altitude():
    r = _report("@092345/4903.50N/07201.75W>088/036")
    assert (r.course, r.text) == (88, "")
    assert r.speed == pytest.approx(36 * 1.852)
    r = _report("=4903.50N/07201.75W>270/030/A=-00100going west")
    assert (r.course, r.text) == (270, "going west")
    assert r.speed == pytest.approx(55.56) and r.altitude == pytest.approx(-30.48)
    assert r.summary() == 'N0ABC-9: position 49.058N 72.029W, 56 km/h heading 270, alt -30 m, "going west"'


def test_position_with_digits_left_out():
    r = _report("!4903.5 N/07201.7 W-")
    assert r.ambiguity == 1
    assert r.lat == pytest.approx(49 + 3.55 / 60) and r.lon == pytest.approx(-(72 + 1.75 / 60))
    r = _report(")G/WB4APR!53  .  N\\002  .  Wd")
    assert (r.kind, r.name, r.ambiguity, r.symbol) == ("item", "G/WB4APR", 4, "\\d")
    assert r.lat == pytest.approx(53.5) and r.lon == pytest.approx(-2.5)


def test_compressed_position():
    r = _report("=/5L!!<*e7>7P[")
    assert (r.kind, r.symbol, r.messaging, r.course, r.text) == ("position", "/>", True, 88, "")
    assert r.lat == pytest.approx(49.5, abs=1e-5) and r.lon == pytest.approx(-72.75, abs=1e-5)
    assert r.speed == pytest.approx(36.2 * 1.852, abs=0.1)
    r = _report("!/5L!!<*e7OS]S comment")
    assert r.altitude == pytest.approx(10004 * 0.3048, abs=0.5) and r.course is None
    assert (r.symbol, r.text) == ("/O", "comment")
    r = _report("@092345z/5L!!<*e7> sTComment")
    assert (r.timestamp, r.course, r.speed, r.altitude, r.text) == ("092345z", None, None, None, "Comment")
    assert r.lat == pytest.approx(49.5, abs=1e-5)


def test_mic_e():
    r = _report("`c51!f?>/]\"3x}=", dest="TQ4W2V", source="OH7LZB-2")
    assert (r.kind, r.symbol, r.course, r.mice, r.text) == ("position", "/>", 35, "En Route", "")
    assert r.lat == pytest.approx(41.7877, abs=5e-5) and r.lon == pytest.approx(-71.4202, abs=5e-5)
    assert r.speed == pytest.approx(105.56, abs=0.01) and r.altitude == 6.0
    assert r.summary() == "OH7LZB-2: position 41.788N 71.420W, 106 km/h heading 35, alt 6 m, En Route"
    r = _report("'I',l \x1c>/]", dest="SX15S6", source="OH7LZB-13")
    assert (r.kind, r.symbol, r.course, r.speed, r.altitude) == ("position", "/>", 0, 0.0, None)
    assert r.lat == pytest.approx(-38.2560, abs=5e-5) and r.lon == pytest.approx(145.1860, abs=5e-5)
    assert r.mice == "En Route"
    # The specification's own destination (33 25.64 N, status M3, no 100 degrees added, west)
    # and its information field (20 knots on 251 degrees, a jeep), as a Yaesu would end it.
    r = _report("`(_fn\"Oj/`Hello_\"", dest="S32U6T")
    assert r.lat == pytest.approx(33 + 25.64 / 60) and r.lon == pytest.approx(-(12 + 7.74 / 60))
    assert (r.mice, r.symbol, r.text) == ("Returning", "/j", "Hello")
    assert (r.course, round(r.speed / 1.852)) == (251, 20)
    assert _report("`c51!f?>/", dest="000000").mice == "Emergency"
    assert _report("`c51!f?>/", dest="APRS").kind == "other"
    assert _report("`c51", dest="TQ4W2V").kind == "other"


def test_messages():
    r = _report(":WU2Z     :Testing{003")
    assert (r.kind, r.addressee, r.text, r.msgid) == ("message", "WU2Z", "Testing", "003")
    assert r.summary() == "N0ABC-9: message to WU2Z: Testing (id 003)"
    r = _report(":WU2Z     :Testing")
    assert (r.kind, r.addressee, r.text, r.msgid) == ("message", "WU2Z", "Testing", "")
    r = _report(":KB2ICI-14:ack003")
    assert (r.kind, r.addressee, r.text, r.msgid) == ("ack", "KB2ICI-14", "", "003")
    assert r.summary() == "N0ABC-9: ack 003 to KB2ICI-14"
    r = _report(":KB2ICI-14:rej003")
    assert (r.kind, r.addressee, r.msgid) == ("rej", "KB2ICI-14", "003")
    r = _report(":BLN3     :Snow expected in Tampa RSN")
    assert (r.kind, r.addressee, r.text) == ("bulletin", "BLN3", "Snow expected in Tampa RSN")
    r = _report(":N0ABC    :a {curly} one, acknowledged{AB}cd")
    assert (r.text, r.msgid) == ("a {curly} one, acknowledged", "AB")
    assert _report(":WU2Z:too short").kind == "other"


def test_status_objects_and_items():
    r = _report(">Net Control Center")
    assert (r.kind, r.text, r.timestamp) == ("status", "Net Control Center", "")
    r = _report(">092345zNet Control Center")
    assert (r.kind, r.text, r.timestamp) == ("status", "Net Control Center", "092345z")
    r = _report(";LEADER   *092345z4903.50N/07201.75W>088/036")
    assert (r.kind, r.name, r.alive, r.timestamp) == ("object", "LEADER", True, "092345z")
    assert (r.symbol, r.course) == ("/>", 88) and r.speed == pytest.approx(36 * 1.852)
    assert r.lat == pytest.approx(LAT) and r.lon == pytest.approx(LON)
    assert r.summary() == "N0ABC-9: object LEADER at 49.058N 72.029W, 67 km/h heading 88"
    r = _report(";LEADER   _092345z4903.50N/07201.75W>088/036")
    assert (r.kind, r.alive) == ("object", False)
    r = _report(")AID #2!4903.50N/07201.75WA")
    assert (r.kind, r.name, r.alive, r.symbol) == ("item", "AID #2", True, "/A")
    assert r.lat == pytest.approx(LAT) and r.lon == pytest.approx(LON)
    assert _report(")AID #2_4903.50N/07201.75WA").alive is False
    assert _report(";LEADER   *092345z/5L!!<*e7>7P[").lat == pytest.approx(49.5, abs=1e-5)


def test_weather():
    for text in ("!4903.50N/07201.75W_220/004g005t077r000p000P000h50b09900wRSW",
                 "_10090556c220s004g005t077r000p000P000h50b09900wRSW"):
        r = _report(text)
        assert (r.kind, r.text) == ("weather", "wRSW")
        w = r.weather
        assert (w["wind_dir"], w["humidity"], w["rain_1h_mm"]) == (220, 50, 0.0)
        assert w["wind_kmh"] == pytest.approx(4 * 1.609344) and w["gust_kmh"] == pytest.approx(5 * 1.609344)
        assert w["temp_c"] == pytest.approx(25.0) and w["pressure_hpa"] == pytest.approx(990.0)
    assert r.timestamp == "10090556" and r.lat is None
    assert r.summary() == 'N0ABC-9: weather, wind 6 km/h from 220, 25 C, 50%, 990.0 hPa, "wRSW"'
    r = _report("@092345z4903.50N/07201.75W_.../...g...t-07r010h00b10132")
    assert r.kind == "weather" and r.lat == pytest.approx(LAT)
    assert "wind_dir" not in r.weather and "gust_kmh" not in r.weather
    assert r.weather["temp_c"] == pytest.approx(-21.67, abs=0.01) and r.weather["humidity"] == 100
    assert r.weather["rain_1h_mm"] == pytest.approx(2.54)
    assert r.weather["pressure_hpa"] == pytest.approx(1013.2)


def test_what_is_not_understood():
    for text in ("T#005,199,000,255,073,123,01101001", "!garbage", "", "!", "/092345z", "=4903.50N/07201.75",
                 "!9903.50N/07201.75W-", "!4963.50N/07201.75W-", "@09234z4903.50N/07201.75W>", ";SHORT",
                 ")X!4903.50N/07201.75WA", "$GPRMC,1,2,3", "}third party", "!!ultimeter", "_no time",
                 "\xff\xfe"):
        r = _report(text)
        assert (r.kind, r.text, r.lat, r.source) == ("other", text, None, "N0ABC-9"), text
    connected = Frame("N0ABC", "K1ABC", [], b"!4903.50N/07201.75W-not APRS", control=0x00, pid=0xF0)
    assert parse_aprs(connected).kind == "other"        # an I frame of a connection, whatever it says
    assert parse_aprs(Frame("APRS", "K1ABC", [], b">x", pid=0xCF)).kind == "other"
    assert _report("T#005,199\r").summary() == "N0ABC-9: T#005,199"
    assert _report("bell \x07 rings").summary() == "N0ABC-9: bell . rings"


def test_summary_lines():
    r = ax25.Report(source="N0ABC-9", kind="position", lat=38.123, lon=-84.456, speed=55, course=270,
                    text="comment")
    assert r.summary() == 'N0ABC-9: position 38.123N 84.456W, 55 km/h heading 270, "comment"'
    assert _report("!4903.50N/07201.75W-").summary() == "N0ABC-9: position 49.058N 72.029W"
    assert _report("!4903.50S/07201.75E-000/000").summary() == "N0ABC-9: position 49.058S 72.029E"
    assert _report(">On the air").summary() == "N0ABC-9: status On the air"
    r = _report(")AID #2_4903.50N/07201.75WA")
    assert r.summary() == "N0ABC-9: item AID #2 at 49.058N 72.029W (removed)"
    assert _report(":BLN3     :Snow").summary() == "N0ABC-9: bulletin BLN3: Snow"


# ----------------------------------------------------------------------------- APRS, writing

def test_position_info():
    assert ax25.position_info(38.1234, -84.4567, "/>", "hello") == b"=3807.40N/08427.40W>hello"
    assert ax25.position_info(-33.8568, 151.2153, messaging=False) == b"!3351.41S/15112.92E-"
    assert ax25.position_info(49.99999, -0.000001) == b"=5000.00N/00000.00W-"       # no "4960.00"
    assert ax25.position_info(90, 180, "\\#") == b"=9000.00N\\18000.00E#"
    for lat, lon, symbol, comment in ((38.1234, -84.4567, "/>", "hello"), (-33.8568, 151.2153, "\\k", ""),
                                      (0.0, 0.0, "/-", "Null Island"),
                                      (-89.99, -179.99, "/[", "café /A=001234")):
        r = parse_aprs(ax25.aprs_frame("N0ABC", ax25.position_info(lat, lon, symbol, comment)))
        assert (r.kind, r.symbol, r.messaging) == ("position", symbol, True)
        assert r.lat == pytest.approx(lat, abs=0.0001) and r.lon == pytest.approx(lon, abs=0.0001)
        if "/A=" in comment:
            assert r.text == "café" and r.altitude == pytest.approx(1234 * 0.3048)
        else:
            assert r.text == comment
    for lat, lon, symbol, comment in ((91, 0, "/-", ""), (0, 181, "/-", ""), (0, 0, "/", ""),
                                      (0, 0, "/-", "x" * 44), (0, 0, "/-", "two\nlines")):
        with pytest.raises(ValueError):
            ax25.position_info(lat, lon, symbol, comment)


def test_message_info():
    assert ax25.message_info("wu2z", "Testing", "003") == b":WU2Z     :Testing{003"
    assert ax25.message_info("KB2ICI-14", "no number") == b":KB2ICI-14:no number"
    assert ax25.ack_info("KB2ICI-14", "003") == b":KB2ICI-14:ack003"
    text = "Grüße: see you at 7?"               # sent as UTF-8, as most APRS programs do now
    r = parse_aprs(ax25.aprs_frame("N0ABC", ax25.message_info("K1ABC-7", text, "A1b")))
    assert (r.kind, r.addressee, r.text, r.msgid) == ("message", "K1ABC-7", text, "A1b")
    r = parse_aprs(ax25.aprs_frame("N0ABC", ax25.message_info("K1ABC", "x" * 67)))
    assert (r.kind, r.text, r.msgid) == ("message", "x" * 67, "")
    r = parse_aprs(ax25.aprs_frame("K1ABC-7", ax25.ack_info("N0ABC", "A1b")))
    assert (r.kind, r.source, r.addressee, r.msgid) == ("ack", "K1ABC-7", "N0ABC", "A1b")
    for addressee, text, msgid in (("", "x", ""), ("TENLETTERS", "x", ""), ("K1ABC", "", ""),
                                   ("K1ABC", "x" * 68, ""), ("K1ABC", "a{b", ""), ("K1ABC", "a|b", ""),
                                   ("K1ABC", "a~b", ""), ("K1ABC", "x", "123456"), ("K1ABC", "x", "1 2")):
        with pytest.raises(ValueError):
            ax25.message_info(addressee, text, msgid)
    for msgid in ("", "123456", "{1"):
        with pytest.raises(ValueError):
            ax25.ack_info("K1ABC", msgid)


def test_aprs_frame_on_the_air():
    frame = ax25.aprs_frame("n0abc-9", ax25.position_info(38.1234, -84.4567, "/>", "Hertzmes"))
    assert (frame.dest, frame.path) == ("APZHMZ", ["WIDE1-1", "WIDE2-1"])
    assert (frame.control, frame.pid) == (0x03, 0xF0)
    assert str(frame) == "n0abc-9>APZHMZ,WIDE1-1,WIDE2-1:=3807.40N/08427.40W>Hertzmes"
    bare = ax25.aprs_frame("N0ABC", b">x", path=(), dest="APRS")
    assert bare.encode() == Frame("APRS", "N0ABC", [], b">x").encode()
    (got,) = Demodulator().feed(_noisy(modulate(frame), 10.0, 1))
    assert str(got) == "N0ABC-9>APZHMZ,WIDE1-1,WIDE2-1:=3807.40N/08427.40W>Hertzmes"
    assert parse_aprs(got).summary() == 'N0ABC-9: position 38.123N 84.457W, "Hertzmes"'
