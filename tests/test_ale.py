"""ALE (2G, MIL-STD-188-141B Appendix A): the code, the words, the sound, the station's rules and
what is remembered about channels. Nothing here uses a radio, a sound device or real time."""

import itertools

import numpy as np
import pytest

from hertzmes import ale
from hertzmes.ale import CMD, DATA, REP, TIS, TO, TWAS, Word


# ---- Golay (24,12) ------------------------------------------------------------------------------------
def test_golay_check_bits_are_the_reference_decoder_s():
    # the first and last rows of gr-ale's encode_table (from G4GUO's LinuxALE), and its row for 0x800
    assert [int(v) for v in ale.GOLAY_CHECK[:8]] == [0x000, 0x5C7, 0xB8D, 0xE4A, 0x2DE, 0x719, 0x953, 0xC94]
    assert [int(v) for v in ale.GOLAY_CHECK[24:32]] == [0xEC4, 0xB03, 0x549, 0x08E, 0xC1A, 0x9DD, 0x797, 0x250]
    assert int(ale.GOLAY_CHECK[4095]) == 0xFFF                   # all ones is a code word
    assert int(ale.GOLAY_CHECK[1]) >> 1 == 0x2E3                 # x^11 mod the standard's polynomial


def test_golay_code_words_are_eight_bits_apart():
    words = [ale.golay_encode(1 << i) for i in range(12)]
    for n in (1, 2, 3):
        for rows in itertools.combinations(words, n):
            x = 0
            for r in rows:
                x ^= r
            assert bin(x).count("1") >= 8                        # linear: the weight of any sum is the distance


def test_golay_puts_right_up_to_three_bits_and_says_so_beyond():
    rng = np.random.default_rng(7)
    for _ in range(300):
        data = int(rng.integers(0, 4096))
        code = ale.golay_encode(data)
        assert ale.golay_decode(code) == (data, 0)
        for n in (1, 2, 3):
            flipped = code
            for bit in rng.choice(24, n, replace=False):
                flipped ^= 1 << int(bit)
            assert ale.golay_decode(flipped) == (data, n)
        four = code
        for bit in rng.choice(24, 4, replace=False):
            four ^= 1 << int(bit)
        assert ale.golay_decode(four) == (None, 4)               # four wrong: known to be beyond repair


# ---- words ----------------------------------------------------------------------------------------------
def test_a_word_is_three_preamble_bits_and_three_seven_bit_characters():
    w = Word(TO, "SAM")
    assert w.value == (0b010 << 21) | (ord("S") << 14) | (ord("A") << 7) | ord("M")
    assert Word.of(w.value) == w and str(w) == "TO SAM"
    assert [ale.PREAMBLES[i] for i in range(8)] == ["DATA", "THRU", "TO", "TWAS", "FROM", "TIS", "CMD", "REP"]
    with pytest.raises(ValueError):
        Word(TO, "SAMU")


def test_the_bits_of_a_word_as_they_are_sent():
    w = Word(TIS, "JOE")
    bits = ale.word_bits(w)
    assert len(bits) == 49 and bits[48] == 0                     # the stuff bit
    a = int("".join(map(str, bits[0:48:2])), 2)                  # A1 B1 A2 B2 ...
    b = int("".join(map(str, bits[1:48:2])), 2)
    assert a == ale.golay_encode(w.value >> 12)
    assert b == ale.golay_encode(w.value & 0xFFF) ^ 0xFFF        # the second half's check bits inverted
    assert ale.bits_word(bits) == (w, 0)


def test_a_word_with_three_bits_wrong_in_each_half_is_still_read():
    rng = np.random.default_rng(3)
    for w in (Word(TO, "W1A"), Word(DATA, "W@@"), Word(CMD, "HI "), Word(REP, "?_%"), Word(TWAS, "N0A")):
        for _ in range(40):
            bits = ale.word_bits(w)[:48]
            for half in (0, 1):
                for i in rng.choice(24, 3, replace=False):
                    bits[2 * int(i) + half] ^= 1
            assert ale.bits_word(bits) == (w, 6)
    bits = ale.word_bits(Word(TO, "W1A"))[:48]
    for i in (0, 2, 4, 6):
        bits[i] ^= 1                                             # four in one half
    assert ale.bits_word(bits)[0] is None


def test_tones_carry_three_bits_each_in_the_standard_s_order():
    assert ale.TONES == (750, 1000, 1250, 1500, 1750, 2000, 2250, 2500)
    assert ale.TONE_BITS == (0b000, 0b001, 0b011, 0b010, 0b110, 0b111, 0b101, 0b100)
    w = Word(TO, "SAM")
    tones = ale.word_symbols(w)
    assert len(tones) == 49
    bits = []
    for t in tones:
        bits += [ale.TONE_BITS[t] >> 2 & 1, ale.TONE_BITS[t] >> 1 & 1, ale.TONE_BITS[t] & 1]
    assert bits == ale.word_bits(w) * 3                          # the 49 bits, three times over
    assert ale.TRW == pytest.approx(0.392)


# ---- addresses and frames -------------------------------------------------------------------------------
def test_addresses_are_filled_with_the_stuff_symbol():
    assert ale.address_words("MIAMI", TO) == [Word(TO, "MIA"), Word(DATA, "MI@")]        # the standard's example
    assert ale.address_words("w1aw", TIS) == [Word(TIS, "W1A"), Word(DATA, "W@@")]
    assert ale.address_words("KN4VFF/P", TWAS) == [Word(TWAS, "KN4"), Word(DATA, "VFF")]
    assert [w.preamble for w in ale.address_words("ABCDEFGHIJKLMNO", TO)] == [TO, DATA, REP, DATA, REP]
    assert ale.address("n0abc-7") == "N0ABC"
    for bad in ("", "AB?", "ABCDEFGHIJKLMNOP", "A B"):
        with pytest.raises(ValueError):
            ale.address(bad)


def test_frames_are_built_as_the_standard_draws_them():
    assert [str(w) for w in ale.call_frame("JOE", "SAM")] == ["TO JOE", "TO JOE", "TIS SAM"]
    assert [str(w) for w in ale.call_frame("JOE", "SAM", 4)] == ["TO JOE"] * 6 + ["TIS SAM"]
    call = ale.call_frame("W1AW", "N0ABC", 3)
    assert [str(w) for w in call] == ["TO W1A"] * 3 + ["TO W1A", "DATA W@@"] * 2 + ["TIS N0A", "DATA BC@"]
    assert [str(w) for w in ale.response_frame("SAM", "JOE")] == ["TO SAM", "TO SAM", "TIS JOE"]
    assert [str(w) for w in ale.end_frame("JOE", "SAM")] == ["TO JOE", "TO JOE", "TWAS SAM"]
    assert [str(w) for w in ale.sound_frame("SAM")] == ["TWAS SAM", "TWAS SAM"]
    assert [str(w) for w in ale.sound_frame("N0ABC", 5, twas=False)] == ["TIS N0A", "DATA BC@"] * 5


def test_a_text_message_is_cmd_then_data_and_rep_filled_with_spaces():
    assert [str(w) for w in ale.amd_words("HELLO BOB")] == ["CMD HEL", "DATA LO ", "REP BOB"]
    assert [str(w) for w in ale.amd_words("QRV?")] == ["CMD QRV", "DATA ?  "]
    assert [w.preamble for w in ale.amd_words("X" * 90)] == [CMD] + [DATA, REP] * 14 + [DATA]
    assert "capital letters" in ale.amd_problem("hello") and "h" in ale.amd_problem("hello")
    assert "90 characters" in ale.amd_problem("X" * 91)
    assert ale.amd_problem("") and not ale.amd_problem("ANT 3 EL / 5W @ 14.109 [OK]")
    with pytest.raises(ValueError):
        ale.amd_words("lower case")
    frame = ale.call_frame("JOE", "SAM", 0, "HI")
    assert [str(w) for w in frame] == ["TO JOE", "TO JOE", "CMD HI ", "TIS SAM"]


def test_the_scanning_call_follows_from_the_list_and_the_time_on_each_channel():
    assert ale.scanning_words(1, 1.0) == 0                       # nobody is scanning: no scanning call
    nine = ale.scanning_words(9, 1.0)
    assert nine * ale.TRW >= 9.0 and (nine - 2) * ale.TRW < 9.0  # just over the nine seconds a round takes
    assert ale.scanning_words(18, 1.0) > 2 * nine - 3
    assert ale.scanning_words(9, 0.2) * ale.TRW >= 9 * 2 * ale.TRW       # never less than two words a channel
    assert ale.scanning_words(200, 2.0) * ale.TRW <= ale.SCAN_CALL_MOST_S + 2 * ale.TRW


# ---- the sound ------------------------------------------------------------------------------------------
def _shifted(x, hz):
    """Every tone moved by `hz`, as a receiver off tune hears it."""
    spec = np.fft.fft(x)
    spec[len(x) // 2:] = 0
    return (2 * np.fft.ifft(spec) * np.exp(2j * np.pi * hz * np.arange(len(x)) / ale.FS)).real.astype(np.float32)


def _in_noise(x, snr_db, rng, lead=4321):
    """With noise `snr_db` below the signal, both measured in 3 kHz."""
    sigma = np.sqrt(2 * np.mean(x ** 2) / 10 ** (snr_db / 10))   # the noise fills 6 kHz: twice that of 3 kHz
    y = np.concatenate([np.zeros(lead, np.float32), x, np.zeros(ale.FS, np.float32)])
    return (y + sigma * rng.standard_normal(len(y))).astype(np.float32)


def _through(sound, block=1024):
    d = ale.Demodulator()
    out = []
    for i in range(0, len(sound), block):
        out += d.feed(sound[i:i + block])
    return out


def test_modulated_sound_is_the_right_length_and_level():
    words = ale.call_frame("JOE", "SAM")
    x = ale.modulate(words, 0.5)
    assert x.dtype == np.float32 and len(x) == 3 * 49 * 96 and abs(float(np.max(np.abs(x))) - 0.5) < 1e-3
    # 750 Hz for 8 ms is six whole cycles starting at a peak: tone changes are smooth, at the peaks
    first = ale.word_symbols(words[0])[0]
    cycles = ale.TONES[first] * 0.008
    assert cycles == int(cycles)
    assert len(ale.modulate([])) == 0


def test_clean_sound_comes_back_word_for_word_and_the_end_is_seen():
    words = ale.call_frame("KN4VFF", "N0ABC", 5, "TEST 123")
    heard = ale.demodulate(np.concatenate([np.zeros(777, np.float32), ale.modulate(words)]))
    assert [h.word for h in heard[:-1]] == words and heard[-1].word is None
    assert all(h.errors == 0 and h.votes == 0 and h.snr > 15 and h.offset == 0 for h in heard[:-1])


def test_blocks_of_any_size_give_the_same_words():
    words = ale.call_frame("W1AW", "N0ABC", 2, "ANY SIZE")
    x = np.concatenate([np.zeros(1000, np.float32), ale.modulate(words), np.zeros(ale.FS, np.float32)])
    rng = np.random.default_rng(11)
    for size in (1, 96, 100, 4096, 50_000):
        d = ale.Demodulator()
        got, pos = [], 0
        while pos < len(x):
            n = size if size > 1 else int(rng.integers(1, 700))
            got += d.feed(x[pos:pos + n])
            pos += n
        assert [h.word for h in got if h.word] == words, size
        assert sum(1 for h in got if h.word is None) == 1


@pytest.mark.parametrize("snr_db, offset_hz", [(6, 0), (0, 0), (0, 60), (0, -85), (3, 30)])
def test_words_are_read_in_noise_and_off_tune(snr_db, offset_hz):
    rng = np.random.default_rng(100 + snr_db + offset_hz)
    words = ale.call_frame("W1AW", "N0ABC", 6, "HELLO THERE")
    x = ale.modulate(words, 0.4)
    heard = _through(_in_noise(_shifted(x, offset_hz) if offset_hz else x, snr_db, rng))
    got = [h for h in heard if h.word]
    assert [h.word for h in got] == words
    assert abs(np.mean([h.snr for h in got]) - snr_db) < 2.0             # the quality figure is honest
    assert abs(np.mean([h.offset for h in got]) - offset_hz) <= 25
    assert heard[-1].word is None


def test_weak_sound_costs_votes_and_corrected_bits():
    rng = np.random.default_rng(5)
    words = ale.sound_frame("N0ABC", 20)
    strong = [h for h in _through(_in_noise(ale.modulate(words), 12, rng)) if h.word]
    weak = [h for h in _through(_in_noise(ale.modulate(words), -5, rng)) if h.word]
    assert len(strong) == len(words) and len(weak) >= len(words) - 4
    assert sum(h.votes for h in strong) < 0.1 * sum(h.votes for h in weak)
    assert np.mean([h.snr for h in weak]) < np.mean([h.snr for h in strong]) - 10


def test_noise_and_other_signals_give_no_words():
    rng = np.random.default_rng(9)
    d = ale.Demodulator()
    noise = (0.1 * rng.standard_normal(60 * ale.FS)).astype(np.float32)
    assert d.feed(noise) == [] and not d.busy and not d.reading
    t = np.arange(10 * ale.FS) / ale.FS
    carrier = (0.3 * np.cos(2 * np.pi * 1000 * t)).astype(np.float32)             # somebody tuning up
    rtty = (0.3 * np.cos(2 * np.pi * np.where((t * 45.45).astype(int) % 2, 1275, 1445) * t)).astype(np.float32)
    assert ale.Demodulator().feed(carrier + noise[:len(t)] * 0.1) == []
    assert ale.Demodulator().feed(rtty + noise[:len(t)] * 0.1) == []


def test_the_channel_is_seen_to_be_busy_while_tones_are_on_it():
    words = ale.sound_frame("N0ABC", 10)
    x = ale.modulate(words, 0.3)
    rng = np.random.default_rng(2)
    d = ale.Demodulator()
    d.feed((0.01 * rng.standard_normal(ale.FS)).astype(np.float32))
    assert not d.busy
    d.feed(x[:3000] + (0.01 * rng.standard_normal(3000)).astype(np.float32))      # a quarter of a second of it
    assert d.busy and not d.reading                                               # tones, though no word yet
    d.feed(x[3000:9000])
    assert d.reading
    d.reset()
    assert not d.busy and not d.reading
    assert d.feed(x[9000:9000 + 4704 * 2 + 500])                                  # after a retune: words again


def test_a_clock_that_runs_fast_or_slow_is_followed():
    words = ale.call_frame("KN4VFF", "N0ABC", 50)
    x = ale.modulate(words, 0.3)
    for ppm in (-400, 400):
        t = np.arange(int(len(x) / (1 + ppm * 1e-6))) * (1 + ppm * 1e-6)
        y = np.interp(t, np.arange(len(x)), x).astype(np.float32)
        assert [h.word for h in ale.demodulate(y) if h.word] == words


# ---- reading a transmission -----------------------------------------------------------------------------
def _read(words):
    r = ale.Reader()
    for w in words:
        r.add(w, 1, 4, 10.0)
    return r.end()


def test_a_call_is_read_for_who_it_is_to_and_from():
    f = _read(ale.call_frame("W1AW", "N0ABC", 7, "HELLO"))
    assert f.sender == "N0ABC" and f.to[-1] == "W1AW" and not f.twas and f.texts == ["HELLO"]
    assert f.called("W1AW") and not f.called("W1A") and not f.called("N0ABC")
    assert f.words == 7 + 4 + 2 + 2 and f.errors == 1 and f.votes == 4 and f.snr == 10.0
    assert 0 < f.score < 100
    short = _read(ale.call_frame("W1A", "N0ABC", 7))
    assert short.called("W1A") and not short.called("W1AW")


def test_a_call_with_a_word_lost_is_still_for_this_station():
    words = ale.call_frame("W1AW", "N0ABC", 4)
    lost_tail = [w for i, w in enumerate(words) if i != len(words) - 3]          # the second DATA W@@
    assert _read(lost_tail).called("W1AW")
    lost_first = words[3:]                                                       # arrived late in the call
    assert _read(lost_first).called("W1AW")
    no_end = words[:-2]
    assert _read(no_end).sender == "" and _read(no_end).called("W1AW")


def test_a_sounding_and_other_traffic_are_read():
    f = _read(ale.sound_frame("KN4VFF", 9))
    assert f.sender == "KN4VFF" and f.twas and f.to == [] and not f.called("KN4VFF")
    f = _read(ale.sound_frame("JOE", 3, twas=False))
    assert f.sender == "JOE" and not f.twas
    # a command this program does not speak (the real recording's data message): passed over
    other = ale.address_words("USMANQ7", TO) * 2 + [Word(CMD, "dwy"), Word(DATA, "WE "), Word(REP, "ALS")] \
        + ale.address_words("SHAEENQ2", TIS)
    f = _read(other)
    assert f.to == ["USMANQ7", "USMANQ7"] and f.sender == "SHAEENQ2" and f.texts == []
    assert _read([]) is None
    assert ale.score(0, 0, 25) == 100 and ale.score(6, 48, -10) == 0 and ale.score(1, 6, 3) in range(50, 80)


# ---- two stations ---------------------------------------------------------------------------------------
class Air:
    """Two stations wired back to back: what one sends the other hears, a word every 392 ms of
    a pretend clock."""

    def __init__(self):
        self.t = 0.0
        self.queue = []
        self.log = []                # (who sent, what, the words)
        self.events = {"A": [], "B": []}
        self.skip = 0                # words of the next transmission that are not heard (the listener was elsewhere)
        self.deaf = False            # nothing gets through

    def station(self, name, call, **kw):
        s = ale.Station(call, lambda words, what: (self.queue.append((name, words, what)), True)[1],
                        clock=lambda: self.t, on_event=lambda kind, info: self.events[name].append((kind, info)),
                        **kw)
        setattr(self, name, s)
        return s

    def run(self):
        while self.queue:
            name, words, what = self.queue.pop(0)
            src, dst = (self.A, self.B) if name == "A" else (self.B, self.A)
            self.log.append((name, what, [str(w) for w in words]))
            skip, self.skip = self.skip, 0
            for i, w in enumerate(words):
                self.t += ale.TRW
                if i >= skip and not self.deaf:
                    dst.heard(w, 0, 1, 12.0)
            src.transmitted()
            self.t += 0.1
            dst.frame_end()
            self.A.tick()
            self.B.tick()

    def wait(self, seconds):
        for _ in range(int(seconds * 4)):
            self.t += 0.25
            self.A.tick()
            self.B.tick()
        self.run()

    def kinds(self, name):
        return [k for k, _ in self.events[name]]

    def last(self, name, kind):
        return next(info for k, info in reversed(self.events[name]) if k == kind)


def test_two_stations_link_exchange_texts_and_end_the_link():
    air = Air()
    a = air.station("A", "N0ABC")
    b = air.station("B", "W1AW", answer=True)
    a.scan = b.scan = (9, 1.0)
    air.skip = 17                    # B was on other channels for the first seven seconds of the call
    assert a.call("w1aw") == ""
    assert a.state == ale.CALLING and a.sending == "call" and a.call("K1ABC") != ""
    air.run()
    assert [(who, what) for who, what, _ in air.log] == [("A", "call"), ("B", "response"), ("A", "ack")]
    call, response, ack = (words for _, _, words in air.log)
    scan = ale.scanning_words(9, 1.0)
    assert call == ["TO W1A"] * scan + ["TO W1A", "DATA W@@"] * 2 + ["TIS N0A", "DATA BC@"]
    assert response == ["TO N0A", "DATA BC@"] * 2 + ["TIS W1A", "DATA W@@"]
    assert ack == ["TO W1A", "DATA W@@"] * 2 + ["TIS N0A", "DATA BC@"]
    assert a.state == b.state == ale.LINKED and a.peer == "W1AW" and b.peer == "N0ABC"
    assert air.kinds("A") == ["calling", "sent", "heard", "answered", "linked", "sent"]
    assert air.kinds("B") == ["heard", "call", "sent", "heard", "linked"]
    assert air.last("A", "calling")["seconds"] == pytest.approx((scan + 6) * ale.TRW)
    assert air.last("B", "call") == {"station": "N0ABC", "answering": True, "busy": False}
    assert air.last("B", "heard")["station"] == "N0ABC" and air.last("B", "heard")["score"] > 50

    # a text each way: nothing comes back for it, and the link stays
    assert a.message("ANT IS A DIPOLE, 5 W") == ""
    air.run()
    assert air.log[-1][:2] == ("A", "text") and air.last("B", "message") == {"station": "N0ABC",
                                                                             "text": "ANT IS A DIPOLE, 5 W"}
    assert b.message("FB. 73") == ""
    air.run()
    assert air.last("A", "message") == {"station": "W1AW", "text": "FB. 73"}
    assert len(air.log) == 5 and a.state == b.state == ale.LINKED
    assert "capital letters" in a.message("lower case") and len(air.log) == 5

    # ending it: TWAS, and both are free again
    assert b.end_link() == ""
    assert b.state == ale.IDLE and air.last("B", "ended") == {"station": "N0ABC", "why": "you"}
    air.run()
    assert air.log[-1] == ("B", "end", ["TO N0A", "DATA BC@"] * 2 + ["TWAS W1A", "DATA W@@"])
    assert a.state == ale.IDLE and air.last("A", "ended") == {"station": "W1AW", "why": "they"}
    assert a.message("TOO LATE") != "" and a.end_link() != ""


def test_a_call_is_not_answered_unless_answering_is_switched_on():
    air = Air()
    a = air.station("A", "N0ABC")
    b = air.station("B", "W1AW")                 # answer=False is how a station starts
    assert a.call("W1AW", "ARE YOU THERE") == ""
    air.run()
    assert [(who, what) for who, what, _ in air.log] == [("A", "call")]
    assert air.last("B", "call") == {"station": "N0ABC", "answering": False, "busy": False}
    assert air.last("B", "message")["text"] == "ARE YOU THERE"          # the text in the call is shown all the same
    assert b.state == ale.IDLE and a.state == ale.CALLING
    air.wait(20)
    assert a.state == ale.IDLE and air.last("A", "no-answer") == {"station": "W1AW"}


def test_a_call_to_somebody_else_is_noted_and_left_alone():
    air = Air()
    a = air.station("A", "N0ABC")
    b = air.station("B", "W1AW", answer=True)
    a.call("W1A")                                # a shorter address that begins the same
    air.run()
    assert len(air.log) == 1 and "call" not in air.kinds("B")
    heard = air.last("B", "heard")
    assert heard["station"] == "N0ABC" and heard["to"] == "W1A" and not heard["sound"]
    air.wait(20)
    a.sound()
    air.run()
    heard = air.last("B", "heard")
    assert heard["sound"] and heard["twas"] and air.log[-1][1] == "sound" and b.state == ale.IDLE
    assert len(air.log[-1][2]) == 4              # one channel: the address twice, no more


def test_no_answer_and_an_answer_that_is_never_acknowledged():
    air = Air()
    a = air.station("A", "N0ABC")
    b = air.station("B", "W1AW", answer=True)
    air.deaf = True
    a.call("W1AW")
    air.run()
    assert a.state == ale.CALLING
    air.wait(4)
    assert a.state == ale.CALLING                # still inside the wait for an answer
    air.wait(8)
    assert a.state == ale.IDLE and air.kinds("A")[-1] == "no-answer"
    # B answers a call but the acknowledgment never comes
    air.deaf = False
    b._frame(ale.Frame(["W1AW"], "K1XYZ", False, [], 3, 0, 0, 20))
    assert b.state == ale.ANSWERING and b.peer == "K1XYZ"
    air.deaf = True
    air.run()
    air.wait(12)
    assert b.state == ale.IDLE and air.last("B", "ended") == {"station": "K1XYZ", "why": "no-ack"}


def test_a_link_with_nothing_on_it_is_let_go_and_a_fresh_call_on_a_link_is_answered():
    air = Air()
    a = air.station("A", "N0ABC", timing=ale.Timing(link_idle_s=60))
    b = air.station("B", "W1AW", answer=True, timing=ale.Timing(link_idle_s=0))
    a.call("W1AW")
    air.run()
    assert a.state == b.state == ale.LINKED
    air.wait(50)
    a.activity()                                 # the operator spoke: the link is in use
    air.wait(50)
    assert a.state == ale.LINKED
    air.wait(70)
    assert a.state == ale.IDLE and air.last("A", "ended") == {"station": "W1AW", "why": "idle"}
    assert len(air.log) == 3                     # letting go sends nothing
    assert b.state == ale.LINKED                 # B never lets go by itself (0 = never)
    a.call("W1AW")                               # A, free again, calls: B answers afresh, no endless answering
    air.run()
    assert [(who, what) for who, what, _ in air.log[3:]] == [("A", "call"), ("B", "response"), ("A", "ack")]
    assert a.state == b.state == ale.LINKED


def test_a_transmission_that_cannot_start_or_never_ends():
    events = []
    s = ale.Station("N0ABC", lambda words, what: False, clock=lambda: 0.0, on_event=lambda k, i: events.append(k))
    assert s.call("W1AW") == "the call could not be sent" and s.state == ale.IDLE and events == ["failed"]
    assert s.call("N0ABC") and s.call("not a call!")
    now = [0.0]
    s = ale.Station("N0ABC", lambda words, what: True, clock=lambda: now[0], on_event=lambda k, i: events.append(k))
    assert s.call("W1AW") == "" and s.sending == "call"
    s.heard(Word(TO, "N0A"))                     # its own sound, were it to come back: not listened to
    now[0] = 500.0
    s.tick()
    assert s.sending == "" and s.state == ale.IDLE and events[-1] == "failed"


# ---- the sound and the station together ------------------------------------------------------------------
def test_a_whole_handshake_through_the_sound():
    """Each transmission modulated, put in noise and off tune, demodulated, and given to the other."""
    rng = np.random.default_rng(42)
    air = Air()
    a = air.station("A", "KN4VFF")
    b = air.station("B", "W1AW", answer=True)
    a.scan = (4, 1.0)
    a.call("W1AW", "GOOD MORNING")
    while air.queue:
        name, words, what = air.queue.pop(0)
        src, dst = (a, b) if name == "A" else (b, a)
        sound = _in_noise(_shifted(ale.modulate(words, 0.3), 45.0), 2.0, rng)
        src.transmitted()
        for h in _through(sound, 512):
            if h.word is None:
                dst.frame_end()
            else:
                dst.heard(h.word, h.errors, h.votes, h.snr)
    assert a.state == b.state == ale.LINKED
    assert air.last("B", "message")["text"] == "GOOD MORNING"
    assert 20 < air.last("A", "heard")["score"] < 90         # 2 dB in 3 kHz: a middling channel


# ---- channels and what was heard on them ----------------------------------------------------------------
def test_the_list_starts_as_hflink_s_and_is_kept(tmp_path):
    path = tmp_path / "ale.json"
    store = ale.Store(path)
    assert [c.freq for c in store.channels] == [1_843_000, 3_596_000, 7_102_000, 10_145_500, 14_109_000,
                                                18_106_000, 21_096_000, 24_926_000, 28_146_000]
    assert not path.exists()
    ch = store.add_channel("net night", 5_357_000)
    assert ch.name == "NET NIGHT" and [c.freq for c in store.channels][2] == 5_357_000 and path.exists()
    with pytest.raises(ValueError):
        store.add_channel("AGAIN", 5_357_010)                # the same channel, near enough
    with pytest.raises(ValueError):
        store.add_channel("NONSENSE", 12)
    store.change_channel(ch, "", 5_371_500)
    assert ch.name == "5371.5" and store.channel_at(5_371_510) is ch and store.channel_at(5_372_000) is None
    store.delete_channel(store.channels[0])
    again = ale.Store(path)
    assert [(c.name, c.freq) for c in again.channels] == [(c.name, c.freq) for c in store.channels]
    assert len(again.channels) == 9 and again.channels[0].freq == 3_596_000
    for c in list(again.channels):
        again.delete_channel(c)
    assert ale.Store(path).channels == []                    # an emptied list stays empty


def test_what_was_heard_picks_the_channel_to_call_on(tmp_path):
    store = ale.Store(tmp_path / "ale.json")
    now = 1_800_000_000.0
    assert store.best_channel("W1AW", now) is None and store.heard_list() == []
    store.note("W1AW", 7_102_000, 55, now - 600, snr=4.0)
    store.note("W1AW", 14_109_004, 80, now - 300, snr=11.0)      # the radio a few hertz off the channel
    store.note("K1ABC", 14_109_000, 90, now - 100)
    store.note("W1AW", 9_999_000, 99, now - 50)                  # not on a channel of the list
    assert store.best_channel("W1AW", now).freq == 14_109_000
    assert store.best_channel("K1ABC", now).freq == 14_109_000 and store.best_channel("N0NE", now) is None
    # hours later the old report from 20 m counts for less than a fresh, poorer one from 40 m
    store.note("W1AW", 7_102_000, 45, now + 5 * 3600)
    assert store.best_channel("W1AW", now + 5 * 3600 + 60).freq == 7_102_000
    assert store.heard["W1AW"][7_102_000].count == 2
    when, station, score = store.on_channel(14_109_000, now)
    assert (when, station, score) == (now - 100, "K1ABC", 90)
    assert store.on_channel(3_596_000, now) is None
    rows = store.heard_list()
    assert [(s, f) for s, f, _ in rows[:2]] == [("W1AW", 7_102_000), ("W1AW", 9_999_000)]
    again = ale.Store(tmp_path / "ale.json")
    assert again.heard["W1AW"][14_109_000].score == 80 and again.heard["W1AW"][14_109_000].snr == 11.0
    assert again.best_channel("W1AW", now).freq == 14_109_000
    # a channel taken off the list is no longer offered
    again.delete_channel(again.channel_at(14_109_000))
    assert again.best_channel("W1AW", now).freq == 7_102_000
    again.forget()
    assert ale.Store(tmp_path / "ale.json").heard == {}


def test_a_damaged_file_does_not_stop_the_program(tmp_path):
    path = tmp_path / "ale.json"
    path.write_text('{"channels": [{"name": "OK", "freq": 7102000}, {"nonsense": 1}], "heard": {"W1AW": 5}}')
    store = ale.Store(path)
    assert [(c.name, c.freq) for c in store.channels] == [("OK", 7_102_000)] and store.heard == {}
    path.write_text("not json at all")
    assert len(ale.Store(path).channels) == 9
