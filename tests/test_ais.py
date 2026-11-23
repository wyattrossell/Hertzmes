"""AIS: what the messages say (against a published example and messages built here field by
field), and the demodulator against the module's own modulator, spoiled in the ways a
receiver spoils a signal. Nothing here has heard a real ship."""

import time

import numpy as np
import pytest

from hertzmes import ais

EXAMPLE = "177KQJ5000G?tO`K>RA1wUbN0TKH"         # the type 1 example of the usual AIVDM write-ups
PAD = np.zeros(2 * ais.CHUNK)


# ---- building messages, independently of the module's reader -----------------------------
def _pack(*fields):
    """(value, width) pairs, most significant bit first, zero-padded to whole bytes."""
    bits = "".join(format(v & ((1 << w) - 1), f"0{w}b") for v, w in fields)
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _six(text, chars):
    """Six-bit letters, padded with @."""
    return [((ord(ch) - 64 if ord(ch) >= 64 else ord(ch)), 6) for ch in text.ljust(chars, "@")]


def _deg(degrees):
    return int(round(degrees * 600000))


def _type1(mmsi=366123456, status=0, sog=123, lon=-74.0445, lat=40.6892, cog=2715, hdg=270, kind=1):
    return _pack((kind, 6), (0, 2), (mmsi, 30), (status, 4), (0, 8), (sog, 10), (1, 1), (_deg(lon), 28),
                 (_deg(lat), 27), (cog, 12), (hdg, 9), (30, 6), (0, 2), (0, 3), (0, 1), (0x1ABCD, 19))


def _type18(mmsi=338234567, sog=62, lon=151.2153, lat=-33.8568, cog=900, hdg=511):
    return _pack((18, 6), (0, 2), (mmsi, 30), (0, 8), (sog, 10), (0, 1), (_deg(lon), 28), (_deg(lat), 27),
                 (cog, 12), (hdg, 9), (12, 6), (0, 2), (1, 1), (0, 1), (1, 1), (1, 1), (0, 1), (0, 1), (0, 1),
                 (0xE0006, 20))


def _type5(mmsi=353136000, name="EVER GIVEN", callsign="H3RC", dest="ROTTERDAM", ship_type=71):
    return _pack((5, 6), (0, 2), (mmsi, 30), (0, 2), (9811000, 30), *_six(callsign, 7), *_six(name, 20),
                 (ship_type, 8), (220, 9), (180, 9), (30, 6), (29, 6), (1, 4), (3, 4), (23, 5), (7, 5),
                 (40, 6), (157, 8), *_six(dest, 20), (0, 1), (0, 1))


def _type24a(mmsi=338234567, name="WANDERER"):
    return _pack((24, 6), (0, 2), (mmsi, 30), (0, 2), *_six(name, 20))


def _type24b(mmsi=338234567, callsign="WDA1234", ship_type=36):
    return _pack((24, 6), (0, 2), (mmsi, 30), (1, 2), (ship_type, 8), *_six("GRM", 3), (2, 4), (12345, 20),
                 *_six(callsign, 7), (7, 9), (5, 9), (2, 6), (2, 6), (0, 6))


def _type4(mmsi=3669702, when=(2026, 11, 22, 14, 32, 5), lon=-122.4648, lat=37.7943):
    y, mo, d, h, mi, s = when
    return _pack((4, 6), (0, 2), (mmsi, 30), (y, 14), (mo, 4), (d, 5), (h, 5), (mi, 6), (s, 6), (1, 1),
                 (_deg(lon), 28), (_deg(lat), 27), (7, 4), (0, 10), (0, 1), (0x12345, 19))


def _type21(mmsi=993672072, name="SF APPROACH BUOY", aid=29, lon=-122.6917, lat=37.75, more=""):
    return _pack((21, 6), (0, 2), (mmsi, 30), (aid, 5), *_six(name, 20), (0, 1), (_deg(lon), 28),
                 (_deg(lat), 27), (0, 9), (0, 9), (0, 6), (0, 6), (1, 4), (60, 6), (0, 1), (0, 8), (0, 1),
                 (0, 1), (0, 1), (0, 1), *_six(more, len(more)))


EVERY = [_type1(), _type1(kind=2), _type1(kind=3), _type18(), _type5(), _type24a(), _type24b(), _type4(),
         _type21()]


# ---- what the messages say ---------------------------------------------------------------
def test_the_published_example():
    r = ais.decode_armored(EXAMPLE)
    assert (r.mmsi, r.kind, r.type) == (477553000, "position", 1)
    assert (r.status, r.status_name) == (5, "moored")
    assert abs(r.lat - 47.5828) < 1e-4 and abs(r.lon + 122.3458) < 1e-4
    assert (r.speed, r.course, r.heading) == (0.0, 51.0, 181)
    assert r.summary() == ("Ship 477553000: moored, 0.0 knots, course 51.0, heading 181, "
                           "at 47.5828 N 122.3458 W.")
    assert ais.decode_armored(f"!AIVDM,1,1,,A,{EXAMPLE},0*5C") == r
    assert ais.decode(ais.unarmor(EXAMPLE)) == r


def test_more_published_examples():
    """Sentences quoted in the public write-ups of the format (gpsd's AIVDM document and the
    like), written down here from memory with what those say they mean. The names coming out
    readable is a check in itself: no wrong bit position would give them."""
    r = ais.decode_armored("55P5TL01VIaAL@7WKO@mBplU@<PDhh000000001S;AJ::4A80?4i@E53" + "1@0000000000000")
    assert (r.mmsi, r.type, r.name, r.callsign, r.destination) == (369190000, 5, "MT.MITCHELL", "WDA9674",
                                                                   "SEATTLE")
    assert (r.imo, r.ship_type, r.length, r.beam, r.draught) == (6710932, 99, 180, 20, 6.0)
    r = ais.decode_armored("!AIVDM,1,1,,A,B52K>;h00Fc>jpUlNV@ikwpUoP06,0*4C")
    assert (r.mmsi, r.kind, r.speed, r.course, r.heading) == (338087471, "position_b", 0.1, 79.6, None)
    assert abs(r.lat - 40.68454) < 1e-5 and abs(r.lon + 74.07213) < 1e-5
    r = ais.decode_armored("403OviQuMGCqWrRO9>E6fE700@GO")
    assert (r.mmsi, r.kind, r.time) == (3669702, "base", "2007-05-14 19:57:39")
    assert abs(r.lat - 36.8838) < 1e-4 and abs(r.lon + 76.3524) < 1e-4
    a = ais.decode_armored("H42O55i18tMET00000000000000")
    b = ais.decode_armored("H42O55lti4hhhilD3nink000?050")
    assert (a.mmsi, a.part, a.name) == (271041815, "A", "PROGUY")
    assert (b.mmsi, b.part, b.callsign, b.ship_type) == (271041815, "B", "TC6163", 60)
    r = ais.decode_armored("E>jHC=c6:W2h22R`@1:WdP00000Opa@H?KTcP10888e?N0")
    assert (r.mmsi, r.kind, r.name, r.aid_type_name) == (992351030, "aton", "LUNE DEEP BUOY",
                                                         "cardinal mark south")
    assert abs(r.lat - 53.9347) < 1e-4 and abs(r.lon + 3.2136) < 1e-4


def test_armoring():
    payload = ais.unarmor(EXAMPLE)
    assert len(payload) == 21 and payload[0] == 1 << 2               # type 1, no repeats
    assert ais.armor(payload) == EXAMPLE
    assert ais.unarmor("0") == b"" and ais.unarmor("w0") == bytes([0xFC])
    assert ais.unarmor("W`") == bytes([0b10011110])                  # W is 39, ` is 40
    for message in EVERY:
        letters = ais.armor(message)
        fill = 6 * len(letters) - 8 * len(message)
        assert ais.unarmor(letters, fill) == message and ais.unarmor(letters) == message
    with pytest.raises(ValueError):
        ais.unarmor("17X")                                           # X to _ are not used
    assert ais.decode_armored("17 7") is None and ais.decode_armored("") is None
    first_of_two = "!AIVDM,2,1,3,B,55P5TL01VIaAL@7WKO@mBplU@<PDhh000000001S;AJ::4A80?4i@E53,0*3E"
    assert ais.decode_armored(first_of_two) is None


def test_class_a_position():
    r = ais.decode(_type1())
    assert (r.mmsi, r.kind, r.type, r.status, r.status_name) == (366123456, "position", 1, 0,
                                                                 "under way using engine")
    assert (r.speed, r.course, r.heading) == (12.3, 271.5, 270)
    assert abs(r.lon + 74.0445) < 1e-6 and abs(r.lat - 40.6892) < 1e-6
    assert r.summary() == ("Ship 366123456: under way using engine, 12.3 knots, course 271.5, heading 270, "
                           "at 40.6892 N 74.0445 W.")
    assert [ais.decode(_type1(kind=k)).type for k in (2, 3)] == [2, 3]
    assert ais.decode(_type1(kind=3)).kind == "position"
    south = ais.decode(_type1(lon=18.4241, lat=-33.9249, status=1))
    assert south.summary().endswith("at 33.9249 S 18.4241 E.") and south.status_name == "at anchor"


def test_values_marked_not_available_are_left_out():
    r = ais.decode(_type1(status=15, sog=1023, lon=181, lat=91, cog=3600, hdg=511))
    assert (r.speed, r.lon, r.lat, r.course, r.heading) == (None, None, None, None, None)
    assert r.status == 15 and r.status_name == ""
    assert r.summary() == "Ship 366123456: position not given."


def test_class_b_position():
    r = ais.decode(_type18())
    assert (r.mmsi, r.kind, r.type, r.status) == (338234567, "position_b", 18, None)
    assert (r.speed, r.course, r.heading) == (6.2, 90.0, None)
    assert abs(r.lon - 151.2153) < 1e-6 and abs(r.lat + 33.8568) < 1e-6
    assert r.summary() == "Small craft 338234567 (class B): 6.2 knots, course 90.0, at 33.8568 S 151.2153 E."


def test_static_report_of_two_slots():
    message = _type5()
    assert len(message) * 8 == 424
    r = ais.decode(message)
    assert (r.mmsi, r.kind, r.type) == (353136000, "static", 5)
    assert (r.name, r.callsign, r.destination) == ("EVER GIVEN", "H3RC", "ROTTERDAM")
    assert (r.ship_type, r.ship_type_name, r.imo) == (71, "cargo ship", 9811000)
    assert (r.length, r.beam, r.draught, r.eta) == (400, 59, 15.7, "03-23 07:40")
    assert r.summary() == ("Ship 353136000 is EVER GIVEN: callsign H3RC, cargo ship, 400 m long, "
                           "bound for ROTTERDAM.")
    assert ais.decode(message[:21]) is None                         # only its first slot
    full = ais.decode(_type5(name="ABCDEFGHIJKLMNOPQRST", callsign="1234567", dest="0123456789 <>?:;=()/"))
    assert (full.name, full.callsign, full.destination) == ("ABCDEFGHIJKLMNOPQRST", "1234567",
                                                            "0123456789 <>?:;=()/")


def test_class_b_static_report_in_two_parts():
    a, b = ais.decode(_type24a()), ais.decode(_type24b())
    assert (a.kind, a.type, a.part, a.name, a.mmsi) == ("static_b", 24, "A", "WANDERER", 338234567)
    assert (b.kind, b.part, b.callsign, b.ship_type, b.ship_type_name) == ("static_b", "B", "WDA1234", 36,
                                                                           "sailing vessel")
    assert (b.length, b.beam) == (12, 4)
    assert a.summary() == "Small craft 338234567 (class B) is WANDERER."
    assert b.summary() == "Small craft 338234567 (class B): callsign WDA1234, sailing vessel, 12 m long."
    tender = ais.decode(_type24b(mmsi=982341234))
    assert tender.length is None and tender.callsign == "WDA1234"


def test_base_station():
    r = ais.decode(_type4())
    assert (r.mmsi, r.kind, r.type, r.time) == (3669702, "base", 4, "2026-11-22 14:32:05")
    assert r.summary() == "Base station 003669702 at 37.7943 N 122.4648 W, clock 2026-11-22 14:32:05 UTC."
    assert ais.decode(_type4(when=(0, 0, 0, 24, 60, 60))).time == ""


def test_aid_to_navigation():
    r = ais.decode(_type21())
    assert (r.mmsi, r.kind, r.type, r.name) == (993672072, "aton", 21, "SF APPROACH BUOY")
    assert (r.aid_type, r.aid_type_name) == (29, "safe water")
    assert r.summary() == ("Aid to navigation 993672072, SF APPROACH BUOY (safe water), "
                           "at 37.7500 N 122.6917 W.")
    longer = ais.decode(_type21(name="A VERY LONG NAME FOR", more=" A BUOY"))
    assert longer.name == "A VERY LONG NAME FOR A BUOY"


def test_what_is_not_read_is_none():
    assert ais.decode(b"") is None and ais.decode(bytes(4)) is None
    assert ais.decode(_pack((8, 6), (0, 2), (366123456, 30), (0, 130))) is None      # a binary broadcast
    assert ais.decode(_type1()[:20]) is None
    assert ais.decode(_pack((24, 6), (0, 2), (338234567, 30), (2, 2), (0, 120))) is None


def test_tables():
    assert ais.STATUS[5] == "moored" and ais.STATUS[7] == "engaged in fishing"
    assert [ais.ship_type_name(c) for c in (30, 37, 52, 60, 69, 70, 84, 99)] == [
        "fishing vessel", "pleasure craft", "tug", "passenger ship", "passenger ship", "cargo ship", "tanker",
        "other type of ship"]
    assert ais.ship_type_name(0) == "" and ais.ship_type_name(None) == "" and ais.ship_type_name(255) == ""
    assert len(ais.AID_TYPES) == 32
    assert [ais.AID_TYPES[k] for k in (2, 20, 29)] == ["RACON", "cardinal mark north", "safe water"]
    assert set(ais.KINDS) == {1, 2, 3, 4, 5, 18, 21, 24}


# ---- the frame ---------------------------------------------------------------------------
def _textbook_check(bits):
    """The frame check as the HDLC books define it: the bits through a shift register in the
    order they are sent, register preset to ones, the inverted remainder sent high term first."""
    reg = 0xFFFF
    for bit in bits:
        top = reg >> 15
        reg = (reg << 1) & 0xFFFF
        if top ^ int(bit):
            reg ^= 0x1021
    return [(~reg >> k) & 1 for k in range(15, -1, -1)]


def _unstuff(bits):
    out, ones = [], 0
    for bit in bits:
        if ones == 5:
            assert bit == 0
            ones = 0
            continue
        out.append(int(bit))
        ones = ones + 1 if bit else 0
    return out


def test_frame_check_and_bit_order():
    assert ais.fcs(b"123456789") == 0x906E                           # the X.25 check value
    payload = ais.unarmor(EXAMPLE)
    bits = ais.frame_bits(payload).tolist()
    assert bits[:24] == [0, 1] * 12 and tuple(bits[24:32]) == ais.FLAG == tuple(bits[-8:])
    body = _unstuff(bits[32:-8])
    assert len(body) == 168 + 16
    # Each payload byte goes out low bit first: type 1 is 000001 00 in the first byte.
    assert body[:8] == [0, 0, 1, 0, 0, 0, 0, 0]
    assert body[:168] == [(byte >> k) & 1 for byte in payload for k in range(8)]
    assert body[168:] == _textbook_check(body[:168])


def test_stuffing_keeps_six_ones_for_the_flags():
    for payload in (bytes([0xFF] * 21), bytes([0x7E] * 21), bytes(21), bytes([0xF8, 0x3E, 0x1F] * 7)):
        bits = ais.frame_bits(payload)
        inside = "".join(map(str, bits[32:-8].tolist()))
        assert "111111" not in inside
        assert _unstuff(bits[32:-8].tolist())[:168] == [(byte >> k) & 1 for byte in payload for k in range(8)]
        assert _hear(np.concatenate([ais.modulate(payload), PAD])) == [payload]


# ---- the demodulator ---------------------------------------------------------------------
def _hear(signal, block=None):
    d = ais.Demodulator()
    out = []
    for i in range(0, len(signal), block or len(signal)):
        out += d.feed(signal[i:i + (block or len(signal))])
    return out


def _noisy(signal, sigma, seed=1):
    return signal + sigma * np.random.default_rng(seed).standard_normal(len(signal))


def _stretch(signal, ratio):
    """The same signal from a receiver whose sample clock runs `ratio` times fast."""
    n = int(len(signal) * ratio)
    return np.interp(np.arange(n) / ratio, np.arange(len(signal)), signal)


def _stream(messages, gap=0):
    slots = [np.concatenate([ais.modulate(m), np.zeros(gap)]) for m in messages]
    return np.concatenate([np.zeros(700)] + slots + [PAD])


def test_modulator_gives_one_slot_of_rounded_levels():
    x = ais.modulate(_type1())
    assert x.dtype == np.float32 and abs(len(x) - 256 * ais.SPB) < 6 * ais.SPB
    assert abs(x.max() - 1) < 0.01 and abs(x.min() + 1) < 0.01
    assert np.all(x[:20] == 0) and np.all(x[-90:] == 0)
    training = x[8 * ais.SPB + 2::ais.SPB][2:22]                    # two bits one way, two the other
    assert np.all(np.sign(training[:-2]) == -np.sign(training[2:])) and np.abs(training).min() > 0.7


def test_clean_round_trip_of_every_kind():
    for message in EVERY:
        assert _hear(_stream([message])) == [message]
    assert ais.decode(_hear(_stream([_type5()]))[0]).name == "EVER GIVEN"


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_noisy(seed):
    signal = _stream(EVERY)                                 # the levels are +-1: this is about 12 dB
    assert _hear(_noisy(signal, 0.25, seed)) == EVERY


def test_upside_down():
    assert _hear(_noisy(-_stream(EVERY), 0.2)) == EVERY


@pytest.mark.parametrize("offset", [0.15, -0.3, 25.0])
def test_receiver_off_the_channel(offset):
    assert _hear(_noisy(_stream(EVERY) + offset, 0.2)) == EVERY      # 0.15 of 2400 Hz is 360 Hz off


@pytest.mark.parametrize("scale", [1e-4, 0.03, 40.0, 3e4])
def test_any_scale(scale):
    assert _hear(scale * _noisy(_stream(EVERY), 0.2)) == EVERY
    assert _hear(scale * (_stream(EVERY) - 0.2)) == EVERY


@pytest.mark.parametrize("ratio", [0.997, 1.003])
def test_sample_clock_a_third_of_a_percent_off(ratio):
    assert _hear(_noisy(_stretch(_stream(EVERY), ratio), 0.2)) == EVERY


@pytest.mark.parametrize("shift", [0.25, 0.5, 0.75])
def test_bits_that_fall_between_samples(shift):
    signal = _stream(EVERY)
    moved = np.interp(np.arange(len(signal)) + shift, np.arange(len(signal)), signal)
    assert _hear(_noisy(moved, 0.2)) == EVERY


def test_frames_one_after_another_with_loud_noise_between():
    rng = np.random.default_rng(4)
    parts = [3.0 * rng.standard_normal(900)]            # no carrier: a discriminator roars
    for message in EVERY * 3:
        x = ais.modulate(message, lead=2, tail=2)
        parts += [x + 0.1 * rng.standard_normal(len(x)), 3.0 * rng.standard_normal(rng.integers(0, 400))]
    assert _hear(np.concatenate(parts + [PAD])) == EVERY * 3


def test_training_that_begins_with_a_one():
    bits = ais.frame_bits(_type1())
    bits[:24] ^= 1
    level = np.where(np.cumsum(bits == 0) % 2 == 1, -1.0, 1.0)
    signal = np.convolve(np.concatenate([np.zeros(40), np.repeat(level, 5), np.zeros(120)]), ais._TX, "same")
    assert _hear(np.concatenate([_noisy(signal, 0.2), PAD])) == [_type1()]


def test_any_block_size_gives_what_one_block_gives():
    signal = _noisy(_stream(EVERY, gap=37), 0.2).astype(np.float32)
    whole = _hear(signal)
    assert whole == EVERY
    for block in (1, 7, 479, 2400, 4801, 10007):
        assert _hear(signal, block) == whole, block


def test_flush_finishes_a_recording_that_ends_with_the_frame():
    signal = np.concatenate([np.zeros(333), ais.modulate(_type1(), tail=1)])
    d = ais.Demodulator()
    assert d.feed(signal) == [] and d.flush() == [_type1()] and d.flush() == []


def test_a_damaged_frame_is_dropped():
    bits = ais.frame_bits(_type1())
    bits[100] ^= 1
    level = np.where(np.cumsum(bits == 0) % 2 == 1, -1.0, 1.0)
    bad = np.convolve(np.concatenate([np.zeros(40), np.repeat(level, 5), np.zeros(120)]), ais._TX, "same")
    assert _hear(np.concatenate([bad, ais.modulate(_type18()), PAD])) == [_type18()]


def test_noise_and_nothing_give_nothing():
    rng = np.random.default_rng(6)
    t = np.arange(96000) / ais.RATE
    for signal in (rng.standard_normal(10 * ais.RATE), 1e-3 * rng.standard_normal(96000) + 4.0,
                   np.zeros(96000), np.full(96000, -2.5), np.sin(2 * np.pi * 2400 * t),
                   np.sign(np.sin(2 * np.pi * 4800 * t)),
                   np.sin(2 * np.pi * 1200 * t) + 0.2 * rng.standard_normal(96000)):
        d = ais.Demodulator()
        assert d.feed(signal) == [] and d.flush() == []


def test_ten_seconds_take_far_less_than_five():
    rng = np.random.default_rng(8)
    slot = [np.concatenate([ais.modulate(m), np.zeros(10)]) for m in EVERY]
    signal = np.concatenate([slot[i % len(slot)] for i in range(400)])[:10 * ais.RATE]     # every slot taken
    signal = (signal + 0.2 * rng.standard_normal(len(signal))).astype(np.float32)
    t0 = time.perf_counter()
    got = _hear(signal, block=4800)
    took = time.perf_counter() - t0
    assert len(got) > 300 and all(m in EVERY for m in got)
    assert took < 2.0, took
    t0 = time.perf_counter()
    assert _hear(rng.standard_normal(10 * ais.RATE).astype(np.float32), block=4800) == []
    assert time.perf_counter() - t0 < 2.0
