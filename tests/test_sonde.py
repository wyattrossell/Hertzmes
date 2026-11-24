"""The RS41 radiosonde decoder: against the real frames printed in rs1729's notes, then
against its own encoder through the air (offsets, noise, wrong bytes, odd block sizes) and
through the program's FM receiver."""

import calendar
import dataclasses
import math

import numpy as np
import pytest

from hertzmes import sdr, sonde

# Real frames, from github.com/rs1729/RS rs41/rs41.txt as read on 2026-11-23 ("Frame 320=5x64
# byte", "2 Beispiele" and the [RS-DECODER] runs there), put here by a script, not by hand.
# The first is as received, the mask still on, and its position is printed there. The second
# is clean, mask off. The other two are 518-byte frames as they were received (mask off),
# each with the frame rs1729's decoder made of it.
ON_AIR = bytes.fromhex(
    "10b6ca11229612f804a1eaac92622978c044887a4ace6ba0a35822fc5f447f349d9ba3603b69b89197656c6875b40a2624e5"
    "ae26788ccdfc7717131ea9307df8a5b30c688252089833055902f944c6262652ee0f476cf4bbeb7b9dd6e25ed8993611d762"
    "6be38846d57e1965f74add635db1bc5410ad393d708208ac957d4e9a65813e51b14908983205590ef944c62621e717966755"
    "6ac1fab340130bf5a9e8017c0c71d39b55206864e7655aef2e9ed043b4358bd7ad58595a3a51e27522cea36bc0bfbbf10bac"
    "17fa790ef9442483defd0eb867ca545e45b0511f758e5ccc7c518e3df3665c76a77a092ff5388691c65e60b60b5a9c34786e"
    "3baebf7b4cc196833e51b14908983205590ef944c6266d2fb9ff2f84e9b8f032260b90b403eac7756786f09baa2e82894215"
    "e4102e61d0bcb4b606aaf423786e3baebf7ba006")
REAL = bytes.fromhex(
    "8635f44093df1a602c87e0fa0521e8943d9cef4c7a67393f6d39fb546461f2111b6447ab79a746c80350cda5344157f8c0c1"
    "2234f46902220f792816174b313933303239331a00000300000a00002f0007322ce53e31991abf12dada3eb68468c16755d5"
    "1c7a2a15310216060245f302000d08a31607821e08bb210219060243f302000000000000000000000000000000220d7c1e08"
    "07d03cdc071fd81ddb19d70a8d0eb602b60cb518d40692ff00ff00ff001c277d59b8d83301ff0f881f0f38f4fe18b2830387"
    "35ff000000003eb8ff4947201e6e3aff55415f13fc6e005440440cf100009e9f7406f85800832b631719d70010bebc172a8b"
    "00000000000000000000000000000000000000000000a48b7b15366181193ef05d07e1245b1be0f721f801f60804107b0b76"
    "110000000000000000000000000000000000ecc7")
LONG_HURT = bytes.fromhex(         # two wrong bytes, both in the parity
    "8635f44093df1a608f9b1025bf8ec9e28ad68413c31788307e9881c5cb2f37f754fa09b711c5c39977ed8fbf22377b3e5e1c"
    "ee59fc644b19f0792896134b343032303234341c00000100000c00007a0007320f00000000008920bac20000000000000092"
    "697a2ae9030226fd015de502363208522a075f330874040228fd015de502000000000000000000000000000000e7917c1e4d"
    "0750f1921703fb01f8068d1fd811f70bd604d50afa17f913d90c8b20f9a16a7d5921103501ff440000006c1f00cd977e059a"
    "b7009566fd191d1affd82fbf143fb8ff5277180991faff9ca1d10d441b01927bf211dd190190999f0553a1ff9120b10c3847"
    "ff06eeee0e571301a2c0891c000000cddd1a0882d10011167b153c154217941930005fc50b1eb9fde107d2050902115a537e"
    "a6ed343030313030303120313037393020202033312e37203036373520303334392030373030203132383636203630303520"
    "3133393331203630313420313430383220353838302037383134203830323720313030392039303920393536313536322039"
    "3530383932322034323838333931363338203239333538363620353934323820333532343920363639392033373833203436"
    "3837203637303120363930312037393939049a762d0000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000f35a")
LONG_FIXED = bytes.fromhex(
    "8635f44093df1a608f9b1025bf8ec9e28ad68413c31788307e9881c5cb2f37f754fa49b711c5c39977ed8fbf22377b3e5e1c"
    "ee59bc644b19f0792896134b343032303234341c00000100000c00007a0007320f00000000008920bac20000000000000092"
    "697a2ae9030226fd015de502363208522a075f330874040228fd015de502000000000000000000000000000000e7917c1e4d"
    "0750f1921703fb01f8068d1fd811f70bd604d50afa17f913d90c8b20f9a16a7d5921103501ff440000006c1f00cd977e059a"
    "b7009566fd191d1affd82fbf143fb8ff5277180991faff9ca1d10d441b01927bf211dd190190999f0553a1ff9120b10c3847"
    "ff06eeee0e571301a2c0891c000000cddd1a0882d10011167b153c154217941930005fc50b1eb9fde107d2050902115a537e"
    "a6ed343030313030303120313037393020202033312e37203036373520303334392030373030203132383636203630303520"
    "3133393331203630313420313430383220353838302037383134203830323720313030392039303920393536313536322039"
    "3530383932322034323838333931363338203239333538363620353934323820333532343920363639392033373833203436"
    "3837203637303120363930312037393939049a762d0000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000f35a")
OTHER_HURT = bytes.fromhex(        # three wrong bytes in the data
    "8635f44093df1a60421080e56396389c102cf6db9276308a11f9f8792cb620beae0662688bba0eb2c0bdfa3bd10f0368c07a"
    "d0ac33c77046f0792888134b343032303234341c00000100000d00007a000732013230323434254e00002c011205b43ca475"
    "537a2a95050229fd015be502d931084d2a075b3308ed060228fd015de50200000000000000000000000000000061d67c1e4d"
    "07a0ba92170e9003fa01f813b40c921ed811fa0bf504d20af920fa17f765137d59950b3501ffc43086200a11014200000005"
    "21008f527605b1b600faa7e10e3b1301acce8e1c78c5ff0de3c41479b6ff48781a09dcfdffa2f1c30d51190151e0e4113d17"
    "01e27da60504a4ffdb2511085bd1003f05bd0c8346ffda787b156d2f421735a22f00f88b0b1ea7fe220b23030902112a417e"
    "a5d0343030333030303120313036313320202033312e36203036373320303335322030373030203132323531203338303020"
    "3133343036203535333920313430353820353239332037383030203830323120373334203931392039353533383738203937"
    "3238393738203432383833383533323620323930323136312035393130392033353035392036373030203337383520343638"
    "38203636393920363839392038303030c8e4762e000000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000bf08")
OTHER_FIXED = bytes.fromhex(
    "8635f44093df1a60421080e56396389c102cf6db9276308a11f9f8792cb620beae0662688bba0eb2c0bdfa3bd10f0368c07a"
    "d0ac33c77046f0792888134b343032303234341c00000100000d00007a000732013230323434254e00002c011205b43ca475"
    "537a2a95050229fd015be502d931084d2a075b3308ed060228fd015de50200000000000000000000000000000061d67c1e4d"
    "07a0ba92170e9003fa01f813b40c921fd811fa0bf504d20af920fa17f765137d59950b3501ffc43086200a11014200000005"
    "21008f527605b1b600faa7e10e3b1301acce8e1c78c5ff0de3c41479b6ff48781a09dcfdffa2f1c30d51190150e0e4113d17"
    "01e27da60504a4ffdb2511085bd1003f05bd0c8346ffda787b156d2f421735a22f00f88b0b1ea7fe220b23030902112a417e"
    "a5d0343030313030303120313036313320202033312e36203036373320303335322030373030203132323531203338303020"
    "3133343036203535333920313430353820353239332037383030203830323120373334203931392039353533383738203937"
    "3238393738203432383833383533323620323930323136312035393130392033353035392036373030203337383520343638"
    "38203636393920363839392038303030c8e4762e000000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000bf08")

T0 = calendar.timegm((2026, 11, 23, 12, 0, 0))
PLACES = [  # serial, frame, lat, lon, height, speed, heading, climb
    ("S1234567", 3120, 37.1234, -84.5678, 12345.0, 14.0, 75.0, 5.1),        # Kentucky
    ("T2330456", 1, -33.8688, 151.2093, 31000.5, 31.0, 310.0, -12.4),       # Sydney, coming down
    ("U0510077", 65535, -54.8019, -68.3030, 250.0, 3.0, 181.0, 4.9),        # Ushuaia: south and west
    ("V4720311", 7200, 78.2232, 15.6267, 38112.0, 61.5, 359.5, 0.3),        # Svalbard, near burst height
    ("W1110002", 42, 0.0004, -0.0004, 3.0, 0.0, 0.0, 0.0),                  # where the equator meets Greenwich
    ("X9999999", 600, 21.3069, -157.8583, 16000.0, 40.0, 92.0, 6.0),        # Honolulu
]


def _frame(k=0, **more):
    return sonde.encode(*PLACES[k], time_utc=T0 + k + 0.125, **more)


def _is(rep, k, time=True):
    """The report says what PLACES[k] went in as: within half a metre and 0.05 m/s."""
    serial, frame, lat, lon, alt, speed, heading, climb = PLACES[k]
    assert (rep.serial, rep.frame) == (serial, frame)
    assert math.dist(sonde.to_ecef(rep.lat, rep.lon, rep.alt_m), sonde.to_ecef(lat, lon, alt)) < 0.5
    assert abs(rep.lat - lat) < 1e-5 and abs(rep.lon - lon) < 1e-5 and abs(rep.alt_m - alt) < 0.5
    east, north = (rep.speed_ms * f(math.radians(rep.heading)) for f in (math.sin, math.cos))
    assert abs(east - speed * math.sin(math.radians(heading))) < 0.05
    assert abs(north - speed * math.cos(math.radians(heading))) < 0.05
    assert abs(rep.climb_ms - climb) < 0.05 and abs(rep.speed_ms - speed) < 0.05
    if time:
        assert abs(rep.time_utc - (T0 + k + 0.125)) < 0.006


def _air(frames, noise=0.0, between=0.8, seed=1, turn=1.0, **how):
    """What the receiver gives for frames sent a second apart: the frames (with `noise` under
    them), and its own much louder noise while the sonde's transmitter is off."""
    rng = np.random.default_rng(seed)
    parts = [rng.normal(0, between, 9000)]
    for f in frames:
        d = turn * sonde.modulate(f, **how).astype(np.float64)
        parts += [d + rng.normal(0, noise, len(d)), rng.normal(0, between, max(3000, sonde.RATE - len(d)))]
    return np.concatenate(parts)


def _hear(sig, sizes=(4800,), rate=sonde.RATE):
    dem, got, i, k = sonde.Demodulator(rate), [], 0, 0
    while i < len(sig):
        n = sizes[k % len(sizes)]
        got += dem.feed(sig[i:i + n])
        i, k = i + n, k + 1
    return got + dem.flush()


# ---- against the reference ----------------------------------------------------------------
def test_the_constants_are_the_reference_ones():
    assert sonde.whiten(sonde.HEADER).hex() == "10b6ca11229612f8"          # the header as it is on the air
    assert sonde.whiten(sonde.whiten(REAL)) == REAL
    m = sonde.MASK                                                          # rs41mod.c: "LFSR: ab i=8 (mod 64)"
    assert len(m) == 64 and all(m[(16 + i) % 64] == m[i] ^ m[i + 2] ^ m[i + 4] ^ m[i + 6] for i in range(8, 56))
    assert sonde.crc16(bytes(17)) == 0xC7EC                                 # rs41mod.c writes EC C7 after 76 11 and zeros
    # rs41.txt: X^24 + 0x7A X^23 + ... + 0x90 X + 0x75
    assert bytes(reversed(sonde._GEN)).hex() == "017a76a946b2edd8667396e549" "82483d2bce01edf77fd99075"
    bits = "".join(str(b) for b in sonde.frame_bits(sonde.HEADER))          # the header string of rs41mod.c
    assert bits == "0000100001101101010100111000100001000100011010010100100000011111"
    assert sonde.is_extended(0xF0) and not sonde.is_extended(0x0F) and sonde.is_extended(0xF1)
    assert not sonde.is_extended(0x8F)


def test_a_real_frame_and_its_published_position():
    """rs41.txt, under the frame: "[ 5808] (K1930293) Mo 2014-07-07 12:36:12 (W 1800)  lat: 46.04934
    lon: 16.13034  h: 32347.21". The time printed is GPS time, 16 seconds ahead of UTC in 2014."""
    assert len(ON_AIR) == sonde.STD_LEN and ON_AIR[:8].hex() == "10b6ca11229612f8"
    rep = sonde.decode(sonde.whiten(ON_AIR))
    assert (rep.serial, rep.frame, rep.corrected, rep.extended) == ("K1930293", 5808, 0, False)
    assert round(rep.lat, 5) == 46.04934 and round(rep.lon, 5) == 16.13034 and round(rep.alt_m, 2) == 32347.21
    assert rep.time_utc == calendar.timegm((2014, 7, 7, 12, 36, 12)) - 16
    got = _hear(_air([sonde.whiten(ON_AIR)], turn=-1.0))                    # and off the air, as recordings have it
    assert got == [rep]


def test_another_real_frame():
    assert len(REAL) == sonde.STD_LEN and REAL[:8] == sonde.HEADER
    for k, word in enumerate(sonde._codewords(REAL)):                       # its parity is what we would send
        assert sonde.rs_parity(word[24:]) == REAL[8 + 24 * k:32 + 24 * k]
    at, kinds = sonde.STATUS_AT, []
    while at < len(REAL):                                                   # every block's check holds
        assert sonde._block_ok(REAL, at)
        kinds.append(REAL[at:at + 2].hex())
        at += REAL[at + 1] + 4
    assert kinds == ["7928", "7a2a", "7c1e", "7d59", "7b15", "7611"]
    rep = sonde.decode(REAL)
    assert (rep.serial, rep.frame, rep.corrected, rep.extended, rep.sats) == ("K1930293", 5910, 0, False, 8)
    # the same flight as ON_AIR, 102 frames and 102 seconds later, and near where that one was
    assert rep.time_utc + 16 == calendar.timegm((2014, 7, 7, 12, 36, 12)) + (5910 - 5808)
    assert abs(rep.lat - 46.04934) < 0.005 and abs(rep.lon - 16.13034) < 0.03
    # by now it has burst and is falling: what this module made of it (not printed anywhere)
    assert abs(rep.alt_m - 28410.0) < 1 and abs(rep.climb_ms + 36.2) < 0.1 and rep.alt_m < 32347.21
    assert abs(rep.speed_ms - 13.6) < 0.1 and abs(rep.heading - 272.7) < 0.5
    assert rep.summary() == "K1930293 frame 5910: 46.0503N 16.1108E 28,410 m, falling 36.2 m/s, moving 14 m/s toward 273"


def test_real_frames_with_wrong_bytes_are_put_right():
    for hurt, fixed, wrong, counter in ((LONG_HURT, LONG_FIXED, 2, 5014), (OTHER_HURT, OTHER_FIXED, 3, 5000)):
        assert len(hurt) == len(fixed) == sonde.EXT_LEN
        assert sum(a != b for a, b in zip(hurt, fixed)) == wrong
        f = bytearray(hurt)
        assert sonde.repair(f) == wrong and bytes(f) == fixed
        rep = sonde.decode(hurt)
        assert (rep.serial, rep.frame, rep.corrected, rep.extended) == ("K4020244", counter, wrong, True)
        assert rep == dataclasses.replace(sonde.decode(fixed), corrected=wrong)
        assert rep.lat is not None and 0 < rep.alt_m < 40000 and rep.time_utc is not None
    a, b = sonde.decode(LONG_HURT), sonde.decode(OTHER_HURT)                 # fourteen frames of one flight apart
    assert abs(a.time_utc - b.time_utc - 14) < 0.01 and abs(a.lat - b.lat) < 0.01 and abs(a.lon - b.lon) < 0.01


# ---- the frame, without the air -----------------------------------------------------------
def test_what_goes_in_comes_out():
    for k in range(len(PLACES)):
        for new in (False, True):
            frame = _frame(k, new_gnss=new)
            assert len(frame) == sonde.STD_LEN and frame[:8] == sonde.HEADER
            rep = sonde.decode(frame)
            _is(rep, k)
            assert rep.corrected == 0 and not rep.extended and not rep.encrypted
            assert rep.sats == (None if new else 9)


def test_reed_solomon_to_its_limit():
    rng = np.random.default_rng(7)
    frame = _frame(1, xdata=bytes(range(200)))
    assert len(frame) == sonde.EXT_LEN
    word = sonde._codewords(frame)[0]
    for wrong in (1, 5, 12):
        bad = bytearray(word)
        for i in rng.choice(255, wrong, replace=False):
            bad[i] ^= int(rng.integers(1, 256))
        assert sonde.rs_correct(bad) == wrong and bad == word
    bad = bytearray(word)
    for i in rng.choice(255, 13, replace=False):
        bad[i] ^= int(rng.integers(1, 256))
    before = bytes(bad)
    assert sonde.rs_correct(bad) == -1 and bytes(bad) == before            # one too many: left alone
    short = sonde._codewords(_frame(1))[1]                                  # a 320-byte frame uses 156 symbols:
    bad = bytearray(short)
    bad[200] ^= 0x40                                                        # an error where nothing was sent
    assert sonde.rs_correct(bad, used=156) == -1


def test_wrong_bytes_in_a_frame():
    frame = _frame(0)
    bad = bytearray(frame)
    for i in list(range(60, 300, 22)) + list(range(63, 300, 22)) + [8, 33]:  # 11 at even places, 11 at odd, and one
        bad[i] ^= 0xFF                                                      # parity byte of each: all that can be mended
    rep = sonde.decode(bytes(bad))
    assert rep.corrected == 24
    _is(rep, 0)
    bad = bytearray(frame)
    for i in range(274, 299, 2):                                            # 13 in one codeword, all in the position block
        bad[i] ^= 0xA5
    rep = sonde.decode(bytes(bad))
    assert (rep.serial, rep.frame, rep.corrected) == ("S1234567", 3120, -1)
    assert rep.lat is None and rep.lon is None and rep.alt_m is None and rep.speed_ms is None
    assert abs(rep.time_utc - (T0 + 0.125)) < 0.006                          # the time block was not touched
    assert rep.summary() == "S1234567 frame 3120: no position yet."
    for i in range(57, 101, 2):                                             # and the status block as well: nothing
        bad[i] ^= 0x11
    assert sonde.decode(bytes(bad)) is None
    assert sonde.decode(frame[:100]) is None and sonde.decode(bytes(320)) is None


def test_before_the_first_fix_and_other_frames():
    rep = sonde.decode(sonde.encode("S1234567", 12))
    assert (rep.serial, rep.frame, rep.lat, rep.alt_m, rep.time_utc, rep.sats) == ("S1234567", 12, None, None, None, 0)
    assert rep.summary() == "S1234567 frame 12: no position yet."
    rep = sonde.decode(_frame(5))
    assert rep.summary() == "X9999999 frame 600: 21.3069N 157.8583W 16,000 m, climbing 6.0 m/s, moving 40 m/s toward 092"
    assert sonde.decode(_frame(2)).summary().startswith("U0510077 frame 65535: 54.8019S 68.3030W 250 m, climbing 4.9")
    down = dataclasses.replace(rep, heading=359.7, climb_ms=-3.3)
    assert down.summary().endswith("falling 3.3 m/s, moving 40 m/s toward 000")
    with pytest.raises(ValueError):
        sonde.encode("S123", 1)
    with pytest.raises(ValueError):
        sonde.encode("S1234567", 1, xdata=bytes(212))
    with pytest.raises(ValueError):
        sonde.Demodulator(9600)


def test_ecef_both_ways():
    for lat, lon, alt in ((0, 0, 0), (90, 0, 100), (-90, 0, 0), (45, 180, 40000), (-33.9, -70.6, 520.25),
                          (89.9999, -135, 20000)):
        back = sonde.from_ecef(*sonde.to_ecef(lat, lon, alt))
        assert abs(back[0] - lat) < 1e-9 and abs(back[2] - alt) < 1e-6
        assert abs(lat) > 89.99 or abs((back[1] - lon + 180) % 360 - 180) < 1e-9
    assert sonde.to_ecef(0, 0, 0) == pytest.approx((6378137.0, 0, 0))
    assert sonde.to_ecef(90, 0, 0)[2] == pytest.approx(6356752.3142, abs=1e-3)


# ---- through the air ----------------------------------------------------------------------
def test_frames_a_second_apart_from_all_over():
    frames = [_frame(k) for k in range(len(PLACES))]
    got = _hear(_air(frames, noise=0.03))
    assert len(got) == len(PLACES)
    for k, rep in enumerate(got):
        _is(rep, k)
        assert rep.corrected == 0
    quiet = np.concatenate([np.concatenate([np.zeros(20000), sonde.modulate(f)]) for f in frames[:3]])
    got = _hear(quiet)                                                      # dead silence between them instead
    assert [r.frame for r in got] == [3120, 1, 65535]


def test_off_frequency_upside_down_and_any_scale():
    frame = _frame(0)
    for how in ({"offset_hz": 3000.0}, {"offset_hz": -3000.0}, {"turn": -1.0}, {"turn": -1.0, "offset_hz": 2500.0},
                {"turn": 8000.0, "offset_hz": -1000.0}, {"deviation_hz": 1900.0, "preamble": 40}):
        got = _hear(_air([frame], noise=0.05 * abs(how.get("turn", 1.0)), between=0.8 * abs(how.get("turn", 1.0)), **how))
        assert len(got) == 1, how
        _is(got[0], 0)


def test_under_noise():
    frames = [_frame(k) for k in range(4)]
    got = _hear(_air(frames, noise=0.2, seed=5))                            # two thirds of the deviation, each sample
    assert [r.frame for r in got] == [3120, 1, 65535, 7200]
    for k, rep in enumerate(got):
        _is(rep, k)
    assert all(r.corrected >= 0 for r in got) and sum(r.corrected for r in got) > 0     # it took Reed-Solomon


def test_any_block_size_gives_the_same():
    sig = _air([_frame(0), _frame(1, xdata=b"ozone" * 20), _frame(2)], noise=0.1, seed=3).astype(np.float32)
    whole = sonde.Demodulator()
    want = whole.feed(sig) + whole.flush()
    assert [r.frame for r in want] == [3120, 1, 65535]
    for sizes in ((1000,), (4096,), (7,), (1, 2400, 4799, 13, 48001)):
        assert _hear(sig, sizes) == want, sizes
    dem = sonde.Demodulator()                                               # reset() forgets half a frame
    dem.feed(sig[:20000])
    dem.reset()
    assert [r.frame for r in dem.feed(sig[20000:]) + dem.flush()] == [1, 65535]


def test_wrong_bytes_on_the_air():
    frame = _frame(0)
    bad = bytearray(frame)
    for i in (9, 40, 58, 61, 120, 150, 275, 276, 290, 310):                 # ten, some in the position block
        bad[i] ^= 0x3C
    got = _hear(_air([bytes(bad)]))
    assert len(got) == 1 and got[0].corrected == 10
    _is(got[0], 0)
    bad = bytearray(frame)
    for i in list(range(181, 240)) + list(range(274, 299)):                 # far too many, the position block among them
        bad[i] ^= 0x5A
    got = _hear(_air([bytes(bad)]))
    assert len(got) == 1 and got[0].corrected == -1 and got[0].serial == "S1234567"
    assert got[0].lat is None and got[0].alt_m is None and got[0].speed_ms is None
    for i in range(59, 99):                                                 # and the serial number's block: not a frame
        bad[i] ^= 0x5A
    assert _hear(_air([bytes(bad)])) == []


def test_the_long_frame_and_the_newer_one():
    long = _frame(1, xdata=bytes(range(166)))
    new = _frame(2, new_gnss=True)
    got = _hear(_air([long, new, _frame(3)], noise=0.1, seed=2))
    assert [(r.frame, r.extended) for r in got] == [(1, True), (65535, False), (7200, False)]
    for rep, k in zip(got, (1, 2, 3)):
        _is(rep, k)
    hurt = bytearray(long)
    hurt[sonde.TYPE_AT] = 0x00                                              # the length byte itself: F0 is put back
    for i in (330, 401, 517):
        hurt[i] ^= 0xFF
    hurt = bytearray(long)
    hurt[sonde.TYPE_AT] = 0x00                                              # the length byte wiped out: read as a short
    got = _hear(_air([bytes(hurt)]))                                        # frame, which Reed-Solomon cannot mend,
    assert len(got) == 1 and got[0].corrected == -1 and not got[0].extended   # but its blocks still check out
    _is(got[0], 1)
    hurt[sonde.TYPE_AT] = 0xE0                                              # one bit wrong: still taken as long
    for i in (330, 401, 517):
        hurt[i] ^= 0xFF
    got = _hear(_air([bytes(hurt)]))
    assert len(got) == 1 and got[0].extended and got[0].corrected == 4
    _is(got[0], 1)


def test_clocks_that_differ():
    long = sonde.modulate(_frame(1, xdata=bytes(200)), preamble=40).astype(np.float64)
    rng = np.random.default_rng(4)
    for ppm in (200, -200):                                                 # far more than a sonde and a receiver differ
        n = int(len(long) * (1 + ppm * 1e-6))
        slow = np.interp(np.arange(n) / (1 + ppm * 1e-6), np.arange(len(long)), long)
        got = _hear(np.concatenate([rng.normal(0, 0.8, 5000), slow, rng.normal(0, 0.8, 5000)]))
        assert len(got) == 1 and got[0].corrected == 0, ppm
        _is(got[0], 1)


def test_another_sample_rate():
    for rate in (24000, 96000):
        d = sonde.modulate(_frame(5), rate=rate, offset_hz=1500.0)
        assert len(d) == 320 * 8 * rate // 4800
        got = _hear(np.concatenate([np.zeros(rate // 10), d, np.zeros(rate // 10)]), rate=rate)
        assert len(got) == 1
        _is(got[0], 5)


def test_nothing_from_nothing():
    rng = np.random.default_rng(9)
    n = 20 * sonde.RATE
    t = np.arange(n // 10) / sonde.RATE
    data = np.repeat(rng.integers(0, 2, n // 40) * 0.6 - 0.3, 10)           # someone else's 4800 baud data
    alternating = np.tile(np.repeat([0.3, -0.3], 10), 4000)                 # a preamble that never ends
    for sig in (rng.normal(0, 0.8, n), np.zeros(n // 10), 0.3 * np.sin(2 * np.pi * 2400 * t), data, alternating,
                rng.normal(0, 0.02, n // 10) + 0.4):
        assert _hear(sig) == []


def test_through_the_fm_receiver():
    """The frame as radio: a carrier that is only there while the sonde sends, 2 kHz off where
    the receiver is tuned, noise all the time, through the program's own FM receiver."""
    disc = sonde.modulate(_frame(0)).astype(np.float64)
    phase = np.cumsum(np.repeat(disc, 5) / 5.0)
    gap = 60000
    iq = np.zeros(len(phase) + 2 * gap, dtype=np.complex128)
    iq[gap:gap + len(phase)] = 0.5 * np.exp(1j * phase)
    iq *= np.exp(2j * np.pi * (sdr.OFFSET + 2000.0) * np.arange(len(iq)) / sdr.RATE)
    rng = np.random.default_rng(6)
    iq = (iq + 0.3 * (rng.standard_normal(len(iq)) + 1j * rng.standard_normal(len(iq)))).astype(np.complex64)
    fm, dem, got = sdr.NbfmDemod(), sonde.Demodulator(), []
    fm.on_disc = lambda d: got.extend(dem.feed(d))
    for i in range(0, len(iq), sdr.CHUNK):
        fm.process(iq[i:i + sdr.CHUNK])
    got += dem.flush()
    assert len(got) == 1 and got[0].corrected >= 0
    _is(got[0], 0)
