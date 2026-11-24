"""9600 baud packet (G3RUH): the scrambler against what its polynomial must give, the bits on
the air against Dire Wolf's order of things, and frames to audio and back through noise, a
radio's audio path, clock error, offsets and the program's own FM receiver."""

import math

import numpy as np
import pytest

from hertzmes import ax25, g3ruh, sdr
from hertzmes.ax25 import Frame
from hertzmes.g3ruh import BAUD, RATE, Demodulator, modulate

PER_BIT = RATE // BAUD


def _frame(text: str = "!4903.50N/07201.75W-Test 001234", source: str = "N0ABC-9") -> Frame:
    return ax25.aprs_frame(source, text.encode("latin-1"))


def _longest() -> Frame:
    """As long as a frame may be: eight digipeaters and 256 bytes, every byte value among them."""
    return Frame("APZHMZ", "W1AW-15", [f"WIDE{n}-{n}" for n in range(1, 8)] + ["N0ABC-7*"], bytes(range(256)))


def _numbered(count: int, size: int = 60) -> list[Frame]:
    """Frames of the size of a long APRS packet (92 bytes with addresses), all different."""
    rng = np.random.default_rng(99)
    return [ax25.aprs_frame("N0ABC-9", bytes(rng.integers(32, 127, size).tolist())) for _ in range(count)]


def _noisy(audio: np.ndarray, ebn0_db: float, rng) -> np.ndarray:
    """White noise over the whole 0 to 24 kHz. Eb is the audio's power divided by 9600, N0 the
    noise power in each Hz: so Eb/N0 is 4 dB more than signal over noise in the full band."""
    power = float(np.mean(audio.astype(np.float64) ** 2))
    sigma = math.sqrt(power * RATE / (2 * BAUD) / 10 ** (ebn0_db / 10))
    return audio + rng.normal(0, sigma, len(audio))


def _radio(audio: np.ndarray, high_pass: float = 20.0, low_pass: float = 7000.0) -> np.ndarray:
    """A radio's audio path at its simplest: one RC high-pass and one RC low-pass."""
    x = np.concatenate([audio.astype(np.float64), np.zeros(RATE // 10)])
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    response = (1j * f / high_pass) / (1 + 1j * f / high_pass) / (1 + 1j * f / low_pass)
    return np.fft.irfft(np.fft.rfft(x) * response, len(x))[:len(audio)]


def _heard(audio: np.ndarray, block: int = 0, rate: int = RATE) -> list[Frame]:
    demod = Demodulator(rate)
    if not block:
        return demod.feed(audio)
    return [f for p in range(0, len(audio), block) for f in demod.feed(audio[p:p + block])]


# ----------------------------------------------------------------------------- scrambler

def _impulse_response(n: int) -> int:
    """Dividing by 1 + x^12 + x^17 is multiplying by 1 + (x^12 + x^17) + (x^12 + x^17)^2 + ...,
    so bit n of the answer to a single one is how many ways n is a sum of twelves and
    seventeens, order counting, odd or even."""
    ways = sum(math.comb((n - 17 * b) // 12 + b, b) for b in range(n // 17 + 1) if (n - 17 * b) % 12 == 0)
    return ways & 1


def test_scrambler_answers_a_single_one_as_its_polynomial_says():
    assert [n for n in range(64) if _impulse_response(n)] == [0, 12, 17, 24, 34, 36, 41, 46, 48, 51, 60]
    one = np.zeros(600, dtype=np.uint8)
    one[0] = 1
    assert g3ruh.scramble(one).tolist() == [_impulse_response(n) for n in range(600)]


def test_scrambler_running_free_is_the_longest_sequence_17_bits_can_give():
    # nothing but zeros in, one bit in the register: 1 + x^12 + x^17 then repeats only after
    # 2^17 - 1 bits (that number is prime, so any shorter repeat would be no change at all),
    # and such a sequence has one more one than zeros
    period = 2 ** 17 - 1
    out = g3ruh.scramble(np.zeros(period + 200, dtype=np.uint8), state=1)
    assert np.nonzero(out[:17])[0].tolist() == [11, 16]     # the one comes round 12 and 17 places on
    assert np.array_equal(out[period:], out[:200])
    assert int(out[:period].sum()) == 2 ** 16
    assert not g3ruh.scramble(np.zeros(100, dtype=np.uint8)).any()     # an empty register stays empty


def test_descrambler_undoes_it_and_finds_its_own_way_in():
    bits = np.random.default_rng(5).integers(0, 2, 2000).astype(np.uint8)
    sent = g3ruh.scramble(bits)
    assert np.array_equal(g3ruh.descramble(sent), bits)
    assert not np.array_equal(sent, bits)
    late = g3ruh.descramble(sent[300:], state=0x1ABCD)                  # joined late, register full of rubbish
    assert np.array_equal(late[17:], bits[317:])
    both = g3ruh.scramble(bits[:900], state=0x155)                      # a state handed in is carried on from
    assert np.array_equal(g3ruh.descramble(both, state=0x155), bits[:900])
    hit = sent.copy()
    hit[1000] ^= 1                                                      # one wrong bit on the air: three wrong after
    assert np.nonzero(g3ruh.descramble(hit) != bits)[0].tolist() == [1000, 1012, 1017]


# ----------------------------------------------------------------------------- on the air

def _dire_wolf_descramble(levels: list[int]) -> list[int]:
    """descramble() of Dire Wolf's demod_9600.h, line for line."""
    state, out = 0, []
    for bit in levels:
        out.append((bit ^ (state >> 16) ^ (state >> 11)) & 1)
        state = (state << 1) | (bit & 1)
    return out


def _hdlc_bits(frame: Frame, lead: int, tail: int) -> list[int]:
    """Flags, the frame low bit first with a zero after every five ones, its checksum, flags."""
    body = frame.encode()
    crc = ax25.fcs(body)
    flag = [0, 1, 1, 1, 1, 1, 1, 0]
    bits, ones = flag * lead, 0
    for byte in body + bytes([crc & 0xFF, crc >> 8]):
        for k in range(8):
            bit = byte >> k & 1
            bits.append(bit)
            ones = ones + 1 if bit else 0
            if ones == 5:
                bits.append(0)
                ones = 0
    return bits + flag * tail


def test_bits_on_the_air_are_nrzi_first_and_scrambled_second():
    frame = _longest()
    audio = modulate(frame, tx_delay_ms=10, tail_flags=3)
    assert len(audio) % PER_BIT == 1
    levels = (audio[PER_BIT:-1:PER_BIT] > 0).astype(int).tolist()      # where each bit ends it is at its level
    assert np.allclose(np.abs(audio[PER_BIT:-1:PER_BIT]), 0.5, atol=1e-6)
    clear = _dire_wolf_descramble(levels)
    data = [int(now == before) for before, now in zip([0] + clear, clear)]     # hdlc_rec.c: same level, a one
    assert data == _hdlc_bits(frame, lead=12, tail=3)                   # 10 ms is twelve flags
    # scrambled before NRZI instead would not read back
    wrong = [int(now == before) for before, now in zip([0] + levels, levels)]
    assert _dire_wolf_descramble(wrong) != data


def test_transmit_audio_is_rounded_and_within_its_amplitude():
    frame = _frame()
    audio = modulate(frame)
    assert audio.dtype == np.float32
    assert audio[0] == 0 and audio[-1] == 0
    assert float(np.abs(audio).max()) == pytest.approx(0.5, abs=1e-6)
    assert float(np.abs(np.diff(audio)).max()) < 0.5 * 0.62             # no jumps: a full swing takes five samples
    spectrum = np.abs(np.fft.rfft(audio.astype(np.float64))) ** 2
    f = np.fft.rfftfreq(len(audio), 1 / RATE)
    assert spectrum[f > 9600].sum() < 0.001 * spectrum.sum()            # 30 dB down beyond the bit rate
    assert spectrum[f > 14400].sum() < 0.0001 * spectrum.sum()          # and 40 dB beyond one and a half times
    assert abs(float(audio.mean())) < 0.05                              # the scrambler leaves no steady level to speak of
    loud = modulate(frame, amplitude=0.9)
    assert np.allclose(loud, audio * 1.8, atol=1e-6)
    # 100 ms of flags is 120 of them; each more millisecond of delay is 9.6 bits more
    bits = (len(audio) - 1) // PER_BIT - 1
    assert bits == len(_hdlc_bits(frame, lead=120, tail=2))
    assert len(modulate(frame, tx_delay_ms=300)) - len(audio) == 240 * 8 * PER_BIT
    assert len(modulate(frame, tail_flags=10)) - len(audio) == 8 * 8 * PER_BIT


# ----------------------------------------------------------------------------- round trips

def test_short_and_longest_frames_come_back():
    for frame in (_frame(), Frame("APRS", "N0ABC"), _longest()):
        assert _heard(modulate(frame)) == [frame]
    assert len(_longest().encode()) == 14 + 7 * 8 + 2 + 256


def test_other_sample_rates():
    for rate in (96000, 44100, 192000):
        for frame in (_frame(), _longest()):
            assert _heard(modulate(frame, rate=rate), rate=rate) == [frame]
    with pytest.raises(ValueError):
        Demodulator(16000)


def test_frames_back_to_back_and_apart():
    frames = [_frame(f"!4903.50N/07201.75W-number {n}", f"N{n}ABC") for n in range(5)] + [_longest()]
    assert _heard(modulate(frames)) == frames                           # one transmission, a flag between
    rng = np.random.default_rng(11)
    one_by_one = [modulate(f, tx_delay_ms=30) for f in frames]
    assert _heard(np.concatenate(one_by_one)) == frames                 # nothing at all between
    quiet = np.zeros(RATE // 20, dtype=np.float32)
    assert _heard(np.concatenate([part for a in one_by_one for part in (quiet, a)])) == frames
    # an FM receiver with no signal gives noise far bigger than the signal
    parts = [part for a in one_by_one for part in (rng.normal(0, 2.0, RATE // 20), a)]
    assert _heard(np.concatenate(parts + [rng.normal(0, 2.0, RATE // 20)])) == frames


def test_a_frame_is_given_once():
    frame = _frame()
    audio = np.concatenate([modulate(frame, tail_flags=40), np.zeros(RATE // 10)])
    assert _heard(audio) == [frame]
    assert _heard(np.concatenate([audio, audio])) == [frame, frame]     # sent twice is heard twice


def test_upside_down():
    for frame in (_frame(), _longest()):
        assert _heard(-modulate(frame)) == [frame]


def test_steady_offset():
    audio = modulate(_longest())                                        # peak 0.5
    for offset in (0.15, -0.15, 2.0, -40.0):                            # 30% of the signal, and far more
        assert _heard(audio + offset) == [_longest()]


def test_weak_and_strong():
    frame = _longest()
    audio = modulate(frame)
    assert _heard(audio * 0.05) == [frame]
    assert _heard(audio * 4) == [frame]
    assert _heard(audio * 1e-4) == [frame]
    assert _heard((audio * 20000).astype(np.int16)) == [frame]          # a sound card's whole numbers
    # a strong station, and 20 ms later one 26 dB weaker on another offset
    other = _frame("!4903.50N/07201.75W-weak one", "W2XYZ")
    gap = np.zeros(RATE // 50)
    both = np.concatenate([audio * 2, gap, modulate(other, tx_delay_ms=30) * 0.1 + 0.2, gap])
    assert _heard(both) == [frame, other]


def test_clock_fast_and_slow():
    # audio made for 48,010 or 47,990 samples a second and read as 48,000 is the same audio
    # from a transmitter whose clock is 208 parts in a million slow or fast; a percent is still read
    frame = _longest()
    for rate in (48010, 47990, 48480, 47520):
        assert _heard(modulate(frame, rate=rate)) == [frame]


def test_through_noise():
    # Eb/N0 10 dB (signal 6 dB over the noise in the whole 24 kHz). Frames of this length
    # are lost about 1 in 200 here, 1 in 20 at 9 dB, 1 in 5 at 8 dB and every second one at 7 dB.
    frames = _numbered(50)
    rng = np.random.default_rng(2026)
    demod = Demodulator()
    got = []
    for frame in frames:
        audio = np.concatenate([np.zeros(200), modulate(frame, tx_delay_ms=20), np.zeros(200)])
        got += demod.feed(_noisy(audio, 10.0, rng))
    assert all(f in frames for f in got) and len(got) == len(set(map(str, got)))
    assert len(got) >= 48
    # and at 13 dB none at all is lost
    demod.reset()
    clean = [f for frame in frames[:25] for f in demod.feed(_noisy(modulate(frame, tx_delay_ms=20), 13.0, rng))]
    assert clean == frames[:25]


def test_through_a_radio():
    frames = [_frame(), _longest()]
    audio = _radio(np.concatenate([np.zeros(2000), modulate(frames), np.zeros(2000)]))
    assert _heard(audio) == frames
    assert _heard(-0.2 * audio + 0.1) == frames
    assert _heard(_radio(modulate(frames), high_pass=100.0, low_pass=5000.0)) == frames     # a poorer one
    # and with noise as well: Eb/N0 12 dB, where about 1 frame in 500 is lost
    rng = np.random.default_rng(7)
    many = _numbered(20)
    demod = Demodulator()
    got = [f for frame in many for f in demod.feed(_noisy(_radio(modulate(frame, tx_delay_ms=20)), 12.0, rng))]
    assert len(got) >= 19 and all(f in many for f in got)


def test_blocks_of_any_size():
    frames = [_frame(), _longest()]
    rng = np.random.default_rng(3)
    audio = _noisy(np.concatenate([modulate(f, tx_delay_ms=40) for f in frames]), 16.0, rng).astype(np.float32)
    for block in (7, 1000, 4096):
        assert _heard(audio, block) == frames
    short = audio[:len(modulate(frames[0], tx_delay_ms=40))]            # a sample at a time: the short one will do
    assert _heard(short, 1) == frames[:1]
    demod, got, pos = Demodulator(), [], 0
    while pos < len(audio):                                             # and of every size in turn
        size = int(rng.integers(0, 700))
        got += demod.feed(audio[pos:pos + size])
        pos += size
    assert got == frames


def test_reset_forgets():
    frame = _frame()
    audio = modulate(frame)
    demod = Demodulator()
    cut = len(audio) - 1000                                             # in the middle of the frame itself
    assert demod.feed(audio[:cut]) == []
    demod.reset()
    assert demod.feed(audio[cut:]) == []                                # the end of a frame is no frame
    assert Demodulator().feed(audio[:cut]) + Demodulator().feed(audio[cut:]) == []
    assert demod.feed(audio) == [frame]


def test_noise_alone_gives_nothing():
    rng = np.random.default_rng(1)
    demod = Demodulator()
    assert demod.feed(rng.normal(0, 0.3, 5 * RATE)) == []
    assert demod.feed(np.zeros(RATE)) == []
    assert demod.feed(np.full(1000, np.nan)) == []
    assert demod.feed(np.zeros(0)) == []
    assert demod.feed(modulate(_frame())) == [_frame()]                 # and it still works afterwards


def test_a_wrong_bit_is_caught_by_the_checksum(monkeypatch):
    first, bad, last = _frame("first"), _frame("!4903.50N/07201.75W-the one that is hit"), _frame("last")
    parts = [modulate(f, tx_delay_ms=30) for f in (first, bad, last)]
    assert _heard(np.concatenate(parts)) == [first, bad, last]
    hit = parts[1].copy()
    at = len(hit) // 2 // PER_BIT * PER_BIT                             # where one bit ends: turn that bit over
    hit[at - 2:at + 3] *= -1
    assert _heard(np.concatenate([parts[0], hit, parts[2]])) == [first, last]
    # and a frame sent with a checksum that is not its own (Dire Wolf's bad_fcs test)
    right = ax25.fcs
    monkeypatch.setattr(ax25, "fcs", lambda data: right(data) ^ 0x0100)
    wrong = modulate(bad, tx_delay_ms=30)
    monkeypatch.undo()
    assert len(wrong) == len(parts[1]) and not np.array_equal(wrong, parts[1])
    assert _heard(np.concatenate([parts[0], wrong, parts[2]])) == [first, last]


# ----------------------------------------------------------------------------- the program's FM receiver

def test_through_the_fm_receiver():
    """The frames as FM (3 kHz deviation, the usual for 9600) on the air as the SDR delivers
    it, 1.5 kHz off tune, carrier 15 dB over the noise in 16 kHz, nothing but noise between
    them: through sdr.NbfmDemod, whose discriminator output is what feed() is given."""
    frames = [_frame(), _longest(), _frame("!4903.50N/07201.75W-third", "W2XYZ-1")]
    rng = np.random.default_rng(4)
    gap = np.zeros(sdr.RATE // 25, dtype=complex)
    parts = [gap]
    for frame in frames:
        audio = modulate(frame, rate=sdr.RATE, tx_delay_ms=50, amplitude=1.0).astype(np.float64)
        parts += [np.exp(2j * np.pi * 3000.0 / sdr.RATE * np.cumsum(audio)), gap]
    iq = np.concatenate(parts)
    iq = iq * np.exp(2j * np.pi * (sdr.OFFSET + 1500.0) / sdr.RATE * np.arange(len(iq)))
    sigma = math.sqrt(sdr.RATE / 16000 / 10 ** 1.5 / 2)
    iq = (iq + rng.normal(0, sigma, len(iq)) + 1j * rng.normal(0, sigma, len(iq))).astype(np.complex64)
    receiver, demod, got = sdr.NbfmDemod(), Demodulator(), []
    receiver.on_disc = lambda d: got.extend(demod.feed(d))
    for pos in range(0, len(iq), 24000):
        receiver.process(iq[pos:pos + 24000])
    assert got == frames
