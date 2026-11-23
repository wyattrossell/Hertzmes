"""ADS-B: parity, what the frames say, positions, the table of aircraft, and the demodulator
against frames made by adsb.modulate(). The reference messages and their answers are those
of "The 1090 Megahertz Riddle" (mode-s.org). No receiver is involved."""

import time

import numpy as np
import pytest

from hertzmes import adsb

IDENT = bytes.fromhex("8D4840D6202CC371C32CE0576098")       # KLM1023
EVEN = bytes.fromhex("8D40621D58C382D690C8AC2863A7")        # 38,000 ft, even position frame
ODD = bytes.fromhex("8D40621D58C386435CC412692AD6")         # the odd one of the same aircraft
GROUND_SPEED = bytes.fromhex("8D485020994409940838175B284F")
AIRSPEED = bytes.fromhex("8DA05F219B06B6AF189400CBC33F")
SURFACE_EVEN = bytes.fromhex("8C4841753AAB238733C8CD4020B1")
SURFACE_ODD = bytes.fromhex("8C4841753A8A35323FAEBDAC702D")
SURFACE_ONE = bytes.fromhex("8C4841753A9A153237AEF0F275BE")
ALL = [IDENT, EVEN, ODD, GROUND_SPEED, AIRSPEED, SURFACE_EVEN, SURFACE_ODD, SURFACE_ONE]


def _sealed(body: bytes) -> bytes:
    """The frame with its last three bytes replaced by the right parity."""
    body = body[:-3]
    return body + adsb.crc(body + bytes(3)).to_bytes(3, "big")


def _from(msg: bytes, icao: str) -> bytes:
    """The same message as if another aircraft had sent it."""
    return _sealed(msg[:1] + bytes.fromhex(icao) + msg[4:])


def _random_frame(rng) -> bytes:
    return _sealed(b"\x8d" + rng.bytes(13))


def _noise(rng, n: int, sigma: float) -> np.ndarray:
    """n complex samples of noise; sigma is that of the real and of the imaginary part."""
    return (sigma * rng.standard_normal(2 * n, dtype=np.float32)).view(np.complex64)


def _on_air(rng, frames, n: int, sigma: float, amplitude: float = 0.5, gap: int = 400):
    """n samples of noise with the frames in it at random places, at least `gap` samples
    from one start to the next, each with its own carrier phase. Returns samples, starts."""
    x = _noise(rng, n, sigma)
    slots = rng.choice((n - 2 * gap) // gap, len(frames), replace=False)
    starts = np.sort(slots * gap + rng.integers(0, gap - 250, len(frames)) + 50)
    for start, frame in zip(starts, frames):
        burst = adsb.modulate(frame, amplitude=amplitude)
        x[start:start + len(burst)] += burst * np.exp(2j * np.pi * rng.uniform())
    return x, starts


# ---- parity -------------------------------------------------------------------------------
def test_parity_of_the_reference_messages_is_zero():
    assert all(adsb.crc(m) == 0 for m in ALL)
    assert adsb.crc(_random_frame(np.random.default_rng(1))) == 0


def test_any_flipped_bit_spoils_the_parity_and_can_be_put_right():
    for bit in range(adsb.LONG):
        bad = adsb._flip(EVEN, bit)
        assert adsb.crc(bad) != 0
        # The first five bits say what kind of frame it is: those are never touched.
        assert adsb.correct(bad) == (EVEN if bit >= 5 else None)
    assert adsb.correct(EVEN) == EVEN


def test_two_wrong_bits_are_not_put_right():
    for a, b in ((5, 6), (10, 100), (40, 41), (8, 111), (60, 90)):
        assert adsb.correct(adsb._flip(adsb._flip(IDENT, a), b)) is None
    assert adsb.correct(IDENT[:7]) is None


# ---- what a frame says --------------------------------------------------------------------
def test_identification():
    m = adsb.decode(IDENT)
    assert (m.icao, m.kind, m.df, m.tc) == ("4840D6", "ident", 17, 4)
    assert m.callsign == "KLM1023 "
    assert m.category == "A0"


def test_airborne_position_fields():
    even, odd = adsb.decode(EVEN), adsb.decode(ODD)
    assert (even.icao, even.kind, even.tc) == ("40621D", "position", 11)
    assert even.altitude == odd.altitude == 38000
    assert not even.geometric and not even.on_ground
    assert (even.odd, even.cpr_lat, even.cpr_lon) == (False, 93000, 51372)
    assert (odd.odd, odd.cpr_lat, odd.cpr_lon) == (True, 74158, 50194)


def test_velocity_over_the_ground():
    m = adsb.decode(GROUND_SPEED)
    assert (m.icao, m.kind, m.airspeed) == ("485020", "velocity", "")
    assert m.speed == pytest.approx(159.20, abs=0.005)
    assert m.track == pytest.approx(182.88, abs=0.005)
    assert m.vertical_rate == -832
    assert m.heading is None


def test_velocity_as_airspeed_and_heading():
    m = adsb.decode(AIRSPEED)
    assert (m.icao, m.kind, m.airspeed) == ("A05F21", "velocity", "TAS")
    assert m.speed == 375
    assert m.heading == pytest.approx(243.98, abs=0.005)
    assert m.vertical_rate == -2304
    assert m.track is None


def test_surface_position_fields():
    m = adsb.decode(SURFACE_ONE)
    assert (m.icao, m.kind, m.on_ground) == ("484175", "surface", True)
    assert m.speed == 17 and m.track == pytest.approx(92.8125)
    assert (m.odd, m.cpr_lat, m.cpr_lon) == (True, 39195, 110320)
    assert m.altitude is None


def test_surface_speed_steps():
    assert adsb._movement(0) is None and adsb._movement(125) is None
    assert [adsb._movement(c) for c in (1, 2, 8, 9, 12, 13, 38, 39, 93, 94, 108, 109, 123, 124)] == \
        [0, 0.125, 0.875, 1, 1.75, 2, 14.5, 15, 69, 70, 98, 100, 170, 175]


def test_altitude_in_25_foot_steps():
    assert adsb._altitude(0) is None
    assert adsb._altitude(0xC38) == 38000           # the field of the reference position frames
    assert adsb._altitude(0x010) == -1000
    assert adsb._altitude(0x011) == -975
    assert adsb._altitude(0xFFF) == 2047 * 25 - 1000


def test_altitude_in_the_100_foot_code():
    # Every code that means something stands for one altitude, they run from -1200 ft upward
    # without a gap, and going up 100 ft changes exactly one bit: that is what a Gray code is.
    codes = {}
    for code in range(1, 4096):
        if not code & 0x10:
            feet = adsb._altitude(code)
            if feet is not None:
                assert feet not in codes
                codes[feet] = code
    heights = sorted(codes)
    assert heights[0] == -1200 and heights[-1] == 126700 and len(heights) == 1280
    assert all(b - a == 100 for a, b in zip(heights, heights[1:]))
    assert all(bin(codes[a] ^ codes[b]).count("1") == 1 for a, b in zip(heights, heights[1:]))
    assert codes[-1200] == 0b000010000000            # C4 alone


def test_what_is_not_an_extended_squitter_is_not_decoded():
    assert adsb.decode(adsb._flip(IDENT, 50)) is None          # parity wrong
    assert adsb.decode(IDENT[:7]) is None                      # a short frame
    assert adsb.decode(_sealed(b"\x5d" + IDENT[1:])) is None   # type 11
    other = adsb.decode(_sealed(IDENT[:4] + b"\xf8" + IDENT[5:]))       # type code 31: aircraft status
    assert (other.icao, other.kind, other.tc) == ("4840D6", "other", 31)


def test_type_18_carries_the_same_messages():
    m = adsb.decode(_sealed(b"\x90" + IDENT[1:]))
    assert (m.df, m.kind, m.callsign) == (18, "ident", "KLM1023 ")
    assert adsb.decode(_sealed(b"\x93" + IDENT[1:])).kind == "other"    # coarse TIS-B: another layout


# ---- positions ----------------------------------------------------------------------------
def test_longitude_zones():
    assert adsb.nl(0) == 59
    assert adsb.nl(10.4704) == 59 and adsb.nl(10.4705) == 58
    assert adsb.nl(52.2572) == adsb.nl(-52.2572) == 36
    assert adsb.nl(86.9) == 2 and adsb.nl(87) == 2 and adsb.nl(87.1) == 1 and adsb.nl(90) == 1


def test_position_from_an_even_and_an_odd_frame():
    even, odd = adsb.decode(EVEN), adsb.decode(ODD)
    lat, lon = adsb.cpr_global((even.cpr_lat, even.cpr_lon), (odd.cpr_lat, odd.cpr_lon), latest_is_odd=False)
    assert lat == pytest.approx(52.2572, abs=5e-5)
    assert lon == pytest.approx(3.91937, abs=5e-6)
    # With the odd frame the later one it is the odd frame's own position: close by.
    lat, lon = adsb.cpr_global((even.cpr_lat, even.cpr_lon), (odd.cpr_lat, odd.cpr_lon), latest_is_odd=True)
    assert lat == pytest.approx(52.2658, abs=5e-4) and lon == pytest.approx(3.9389, abs=5e-4)


def test_position_from_one_frame_and_a_place_nearby():
    even = adsb.decode(EVEN)
    lat, lon = adsb.cpr_local(even.cpr_lat, even.cpr_lon, even.odd, 52.258, 3.918)
    assert lat == pytest.approx(52.2572, abs=5e-5)
    assert lon == pytest.approx(3.91937, abs=5e-6)
    # Anywhere within a couple of hundred kilometres does as the reference.
    assert adsb.cpr_local(even.cpr_lat, even.cpr_lon, even.odd, 51.0, 6.0) == pytest.approx((lat, lon))
    assert adsb.cpr_local(even.cpr_lat, even.cpr_lon, even.odd, 53.5, 1.5) == pytest.approx((lat, lon))


def test_positions_south_and_west():
    # A round trip through the encoding, for places where the signs and the wrap matter.
    places = ((-33.9461, 151.1772), (40.6398, -73.7789), (-22.8089, -43.2436), (64.13, -21.94), (0.2, 179.9))
    for lat, lon in places:
        frames = []
        for odd in (0, 1):
            dlat = 360 / (60 - odd)
            yz = int(np.floor(131072 * (lat % dlat) / dlat + 0.5))
            rlat = dlat * (yz / 131072 + np.floor(lat / dlat))
            dlon = 360 / max(adsb.nl(rlat) - odd, 1)
            xz = int(np.floor(131072 * (lon % dlon) / dlon + 0.5))
            frames.append((yz % 131072, xz % 131072))
        for latest_is_odd in (False, True):
            got = adsb.cpr_global(frames[0], frames[1], latest_is_odd)
            assert got == pytest.approx((lat, lon), abs=1e-4)
        assert adsb.cpr_local(*frames[1], True, lat + 0.5, lon - 0.5) == pytest.approx((lat, lon), abs=1e-4)


def test_surface_positions_need_a_place_nearby():
    even, odd, one = adsb.decode(SURFACE_EVEN), adsb.decode(SURFACE_ODD), adsb.decode(SURFACE_ONE)
    assert not even.odd and odd.odd
    pair = ((even.cpr_lat, even.cpr_lon), (odd.cpr_lat, odd.cpr_lon), True)
    where = pytest.approx((52.32061, 4.73473), abs=1e-5)
    assert adsb.cpr_global(*pair, surface=True) is None
    assert adsb.cpr_global(*pair, surface=True, ref=(51.990, 4.375)) == where
    # The same answer with the reference a long way off, as long as it is the right part of the world.
    assert adsb.cpr_global(*pair, surface=True, ref=(40.0, -20.0)) == where
    assert adsb.cpr_local(one.cpr_lat, one.cpr_lon, one.odd, 51.990, 4.375, surface=True) == \
        pytest.approx((52.32056, 4.73573), abs=1e-5)


# ---- the table of aircraft ----------------------------------------------------------------
def test_tracker_places_an_aircraft_from_a_pair():
    tr = adsb.Tracker()
    tr.update(adsb.decode(ODD), 100.0)
    assert tr.aircraft(100.0) == []                 # heard once: not shown yet
    one = tr.aircraft(100.0, min_messages=1)[0]
    assert one.altitude == 38000 and one.lat is None
    tr.update(adsb.decode(EVEN), 101.0)
    (ac,) = tr.aircraft(101.0)
    assert (ac.icao, ac.altitude, ac.messages, ac.seen, ac.pos_time) == ("40621D", 38000, 2, 101.0, 101.0)
    assert ac.lat == pytest.approx(52.2572, abs=5e-5) and ac.lon == pytest.approx(3.91937, abs=5e-6)
    assert ac.summary() == "40621D: 38,000 ft, 52.257N 3.919E"


def test_tracker_wants_the_pair_within_ten_seconds():
    tr = adsb.Tracker()
    tr.update(adsb.decode(ODD), 100.0)
    tr.update(adsb.decode(EVEN), 111.0)
    assert tr.aircraft(111.0)[0].lat is None
    tr.update(adsb.decode(ODD), 112.0)              # now there is a pair a second apart
    assert tr.aircraft(112.0)[0].lat == pytest.approx(52.2658, abs=5e-4)


def test_tracker_follows_from_the_last_position():
    tr = adsb.Tracker()
    tr.update(adsb.decode(ODD), 100.0)
    tr.update(adsb.decode(EVEN), 101.0)
    # A minute on only odd frames arrive: no pair, but it cannot be far from where it was.
    tr.update(adsb.decode(ODD), 160.0)
    (ac,) = tr.aircraft(160.0)
    assert ac.pos_time == 160.0
    assert (ac.lat, ac.lon) == pytest.approx((52.2658, 3.9389), abs=5e-4)


def test_tracker_uses_the_receiver_for_a_first_frame():
    tr = adsb.Tracker(receiver=(52.0, 4.4))
    tr.update(adsb.decode(EVEN), 5.0)
    (ac,) = tr.aircraft(5.0, min_messages=1)
    assert (ac.lat, ac.lon) == pytest.approx((52.2572, 3.91937), abs=5e-5)
    # A receiver on the other side of the world cannot have heard it: the pair's answer is
    # thrown away, and so is the nonsense a single frame gives next to that receiver.
    far = adsb.Tracker(receiver=(-33.9, 151.2))
    far.update(adsb.decode(ODD), 5.0)
    far.update(adsb.decode(EVEN), 6.0)
    assert adsb.distance_km(52.0, 4.4, 52.2572, 3.91937) == pytest.approx(43.7, abs=1.0)
    assert far.aircraft(6.0)[0].messages == 2


def test_tracker_merges_what_one_aircraft_sends():
    tr = adsb.Tracker()
    for when, frame in enumerate((IDENT, ODD, EVEN, GROUND_SPEED)):
        tr.update(adsb.decode(_from(frame, "4840D6")), 10.0 + when)
    tr.update(adsb.decode(AIRSPEED), 14.0)          # somebody else
    tr.update(adsb.decode(AIRSPEED), 14.5)
    klm, other = tr.aircraft(15.0)
    assert (klm.icao, klm.callsign, klm.category, klm.messages) == ("4840D6", "KLM1023", "A0", 4)
    assert klm.speed == pytest.approx(159.2, abs=0.01) and klm.track == pytest.approx(182.88, abs=0.01)
    assert klm.vertical_rate == -832 and klm.first == 10.0 and klm.seen == 13.0
    assert klm.summary() == "KLM1023 (4840D6): 38,000 ft, 159 kt heading 183, 52.257N 3.919E"
    # An aircraft that sends heading and airspeed is shown by those.
    assert other.summary() == "A05F21: 375 kt heading 244"
    # What comes back is a copy: changing it changes nothing in the table.
    klm.callsign = "X"
    assert tr.aircraft(15.0)[0].callsign == "KLM1023"


def test_tracker_ageing():
    tr = adsb.Tracker()
    tr.update(adsb.decode(IDENT), 0.0)
    tr.update(adsb.decode(IDENT), 1.0)
    assert len(tr.aircraft(61.0)) == 1
    assert tr.aircraft(61.5) == []                  # quiet for over a minute: not shown
    assert len(tr.aircraft(61.5, max_age=120)) == 1     # but still remembered
    tr.update(adsb.decode(GROUND_SPEED), 200.0)
    assert len(tr.aircraft(301.0, max_age=1e9, min_messages=1)) == 2
    # Five minutes without a word and it is forgotten.
    assert [a.icao for a in tr.aircraft(301.5, max_age=1e9, min_messages=1)] == ["485020"]
    tr.update(adsb.decode(IDENT), 302.0)            # back again: a new entry, counted from one
    assert tr.aircraft(302.0, min_messages=1)[0].messages == 1


def test_tracker_on_the_ground():
    tr = adsb.Tracker()
    tr.update(adsb.decode(SURFACE_EVEN), 0.0)
    tr.update(adsb.decode(SURFACE_ODD), 1.0)
    (ac,) = tr.aircraft(1.0)
    assert ac.on_ground and ac.lat is None          # nothing says which quarter of the world
    assert ac.summary() == "484175: on the ground, 16 kt heading 098"
    tr = adsb.Tracker(receiver=(51.990, 4.375))
    tr.update(adsb.decode(SURFACE_EVEN), 0.0)
    tr.update(adsb.decode(SURFACE_ODD), 1.0)
    (ac,) = tr.aircraft(1.0)
    assert (ac.lat, ac.lon) == pytest.approx((52.32061, 4.73473), abs=1e-5)
    assert ac.summary() == "484175: on the ground, 16 kt heading 098, 52.321N 4.735E"


def test_summary_south_west_and_bare():
    ac = adsb.Aircraft("C0FFEE", lat=-33.94612, lon=-70.5, altitude=-25, speed=0.0, track=359.7)
    assert ac.summary() == "C0FFEE: -25 ft, 0 kt heading 000, 33.946S 70.500W"
    assert adsb.Aircraft("C0FFEE").summary() == "C0FFEE: no details yet"


# ---- the demodulator ----------------------------------------------------------------------
def test_modulate_makes_the_preamble_and_the_bits():
    burst = adsb.modulate(IDENT)
    assert burst.dtype == np.complex64 and len(burst) == 240
    assert list(np.flatnonzero(burst[:16].real)) == [0, 2, 7, 9]
    assert np.all(burst.imag == 0) and set(np.unique(burst.real)) == {0.0, 0.5}
    # 8D = 1000 1101: a 1 is a pulse in the first half of its microsecond.
    assert list(burst[16:32].real * 2) == [1, 0, 0, 1, 0, 1, 0, 1, 1, 0, 1, 0, 0, 1, 1, 0]
    assert len(adsb.modulate(IDENT, samples_per_us=8, amplitude=1.0)) == 960
    with pytest.raises(ValueError):
        adsb.modulate(IDENT, samples_per_us=3)


def test_a_clean_frame_is_found():
    for lead in (0, 1, 100, adsb.DC_N - 1, adsb.DC_N, adsb.DC_N + 905):
        x = np.concatenate([np.zeros(lead, np.complex64), adsb.modulate(IDENT), np.zeros(50, np.complex64)])
        assert adsb.Demodulator().feed(x) == [IDENT], lead
    # Whatever the phase of its carrier.
    gap = np.zeros(64, np.complex64)
    x = np.concatenate([gap, adsb.modulate(EVEN) * np.exp(2.5j), gap])
    assert adsb.Demodulator(fix_errors=False, dc_block=False, half_sample=False).feed(x) == [EVEN]


def test_all_the_reference_frames_one_after_another():
    gap = np.zeros(37, np.complex64)
    x = np.concatenate([part for frame in ALL for part in (adsb.modulate(frame), gap)])
    d = adsb.Demodulator()
    assert d.feed(x) == ALL
    assert (d.frames, d.fixed) == (len(ALL), 0)


def test_frames_in_noise():
    rng = np.random.default_rng(11)
    frames = [_random_frame(rng) for _ in range(40)]
    x, _ = _on_air(rng, frames, 100_000, sigma=0.05)
    assert adsb.Demodulator(fix_errors=False).feed(x) == frames     # ten times the noise: every one, whole
    # Five times the noise: most arrive whole, and putting one wrong bit right saves most of the rest.
    x, _ = _on_air(rng, frames, 100_000, sigma=0.1)
    whole = adsb.Demodulator(fix_errors=False).feed(x)
    d = adsb.Demodulator()
    fixed = d.feed(x)
    print(f"\nsigma 0.1: {len(whole)} of 40 whole, {len(fixed)} of 40 with one bit put right in {d.fixed}")
    assert set(whole) <= set(fixed) <= set(frames)                  # nothing that was not sent
    assert len(whole) >= 28 and len(fixed) >= 36 and len(fixed) > len(whole)


def test_weak_frames():
    rng = np.random.default_rng(12)
    frames = [_random_frame(rng) for _ in range(20)]
    x, _ = _on_air(rng, frames, 50_000, sigma=0.002, amplitude=0.02)
    assert adsb.Demodulator().feed(x) == frames
    # And strong ones beside the receiver's own carrier, which sits at 0 Hz and is taken away.
    quiet = _noise(rng, adsb.DC_N, 0.002)           # nothing at first, while it is being measured
    x = np.concatenate([quiet, x]) + np.complex64(0.05 + 0.03j)
    assert adsb.Demodulator().feed(x) == frames
    assert len(adsb.Demodulator(dc_block=False).feed(x)) < 10


def test_thirty_frames_in_a_second_of_noise():
    rng = np.random.default_rng(13)
    frames = [_random_frame(rng) for _ in range(30)]
    x, _ = _on_air(rng, frames, adsb.RATE, sigma=0.05)
    assert adsb.Demodulator().feed(x) == frames


def test_nothing_is_found_in_noise():
    rng = np.random.default_rng(14)
    d = adsb.Demodulator()
    for _ in range(4):                              # four seconds of it
        assert d.feed(_noise(rng, adsb.RATE, 0.1)) == []
    assert d.frames == 0


def test_short_frames_are_ignored():
    short = bytes.fromhex("5D4840D6") + adsb.crc(bytes.fromhex("5D4840D6000000")).to_bytes(3, "big")
    assert adsb.crc(short) == 0
    x = np.concatenate([np.zeros(50, np.complex64), adsb.modulate(short), np.zeros(400, np.complex64)])
    assert len(adsb.modulate(short)) == 128
    assert adsb.Demodulator().feed(x) == []


def test_block_sizes_do_not_matter():
    rng = np.random.default_rng(15)
    frames = [_random_frame(rng) for _ in range(25)]
    x, _ = _on_air(rng, frames, 150_000, sigma=0.08)
    x = x + np.complex64(0.01 - 0.02j)
    whole = adsb.Demodulator().feed(x)
    assert len(whole) >= 20
    for sizes in ([1000], [4097], [239, 1, 240, 7, 241], [65536, 13], [77777], [3, 100_000]):
        d, found, at, k = adsb.Demodulator(), [], 0, 0
        while at < len(x):
            size = sizes[k % len(sizes)]
            found += d.feed(x[at:at + size])
            at, k = at + size, k + 1
        assert found == whole, sizes
    d = adsb.Demodulator()
    assert d.feed(x[:0]) == [] and d.feed(x) == whole
    d.reset()
    assert d.feed(x) == whole                       # reset() starts again from nothing


def test_a_frame_split_between_two_calls_is_found_once():
    for cut in (1, 9, 16, 100, 239, 240, 241, 245):
        x = np.concatenate([np.zeros(500, np.complex64), adsb.modulate(ODD), np.zeros(500, np.complex64)])
        d = adsb.Demodulator()
        first, second = d.feed(x[:500 + cut]), d.feed(x[500 + cut:])
        assert first + second == [ODD], cut
        assert first == [] or cut > 240


def test_the_same_frame_twice_in_a_row_is_two_frames():
    x = np.concatenate([np.zeros(20, np.complex64), adsb.modulate(IDENT), adsb.modulate(IDENT),
                        np.zeros(20, np.complex64)])
    assert adsb.Demodulator().feed(x) == [IDENT, IDENT]


def _received(frame: bytes, late: int, offset_hz: float) -> np.ndarray:
    """The frame as a receiver would really sample it: `late` eighths of a sample off the
    sample clock, `offset_hz` off its frequency, and through a 1.75 MHz filter."""
    over = 8
    wave = adsb.modulate(frame, samples_per_us=2 * over).astype(np.complex128)
    wave = np.concatenate([np.zeros(10 * over + late), wave, np.zeros(20 * over)])
    wave *= np.exp(2j * np.pi * offset_hz * np.arange(len(wave)) / (adsb.RATE * over))
    k = np.arange(-48, 49)
    taps = np.sinc(2 * 875e3 / (adsb.RATE * over) * k) * np.hamming(len(k))
    return np.convolve(wave, taps / taps.sum(), mode="same")[::over].astype(np.complex64)


def test_frames_that_fall_between_the_samples():
    # Carriers 150 to 300 kHz off the centre. With the search on the samples as they come
    # alone, the frames that start near half a sample late are lost; the second search, on
    # samples worked out halfway between, gets them back.
    rng = np.random.default_rng(16)
    frames = [_random_frame(rng) for _ in range(24)]
    both, plain = [], []
    gap = np.zeros(1500, np.complex64)
    for late in range(8):
        x = np.concatenate([part for f, hz in zip(frames, (-200e3, 150e3, 300e3) * 8)
                            for part in (_received(f, late, hz), gap)])
        x = x + _noise(rng, len(x), 0.02)
        for counts, d in ((both, adsb.Demodulator()), (plain, adsb.Demodulator(half_sample=False))):
            found = d.feed(x)
            assert set(found) <= set(frames)
            counts.append(len(found))
    print(f"\nof 24 frames, by eighths of a sample late: {both}; without the second search {plain}")
    assert min(both) >= 22
    assert min(plain) <= 2 and sum(plain) < 0.8 * sum(both)


def test_frames_between_the_samples_and_dead_on_frequency():
    # The known limit at 2 MS/s: here the second search cannot help much. Kept as a record
    # of how much is lost, not as a target.
    rng = np.random.default_rng(18)
    frames = [_random_frame(rng) for _ in range(24)]
    counts = []
    gap = np.zeros(1500, np.complex64)
    for late in range(8):
        x = np.concatenate([part for f in frames
                            for part in (_received(f, late, 0.0) * np.exp(2j * np.pi * rng.uniform()), gap)])
        found = adsb.Demodulator().feed(x.astype(np.complex64) + _noise(rng, len(x), 0.02))
        assert set(found) <= set(frames)
        counts.append(len(found))
    print(f"\ndead on frequency, of 24 frames by eighths of a sample late: {counts}")
    assert max(counts) == 24 and sum(counts) >= 0.6 * 8 * 24


def test_speed():
    rng = np.random.default_rng(17)
    frames = [_random_frame(rng) for _ in range(50)]
    x, _ = _on_air(rng, frames, adsb.RATE, sigma=0.05)
    best = 1e9
    for _ in range(3):
        d = adsb.Demodulator()
        t0 = time.perf_counter()
        found = d.feed(x)
        best = min(best, time.perf_counter() - t0)
        assert found == frames
    print(f"\none second of samples (2,000,000) with 50 frames: {best * 1000:.0f} ms")
    assert best < 1.0
