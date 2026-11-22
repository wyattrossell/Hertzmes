import wave
from pathlib import Path

import numpy as np
import pytest

from hertzmes.js8 import codec, jsc
from hertzmes.js8 import varicode as v
from hertzmes.js8.station import Js8Station
from hertzmes.js8.tables import LDPC_CHECKS, LDPC_PARITY

DATA = Path(__file__).parent / "data" / "js8"


def load(name):
    w = wave.open(str(DATA / name))
    assert w.getframerate() == 12000
    return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768


def texts(name, mode):
    return [v.decode_frame(d.frame, d.flags).message for d in codec.decode(load(name), mode)]


# ---- JS8Call's own test recordings ------------------------------------------------
def test_decodes_js8call_recording_normal_speed():
    """media/tests/A_2_9.wav from JS8Call: its decoder finds 9 frames at depth 2."""
    got = texts("A_2_9.wav", codec.NORMAL)
    assert len(got) >= 8
    for expected in ("K4BYN: K0EIA HEARTBEAT SNR +05 ", "KB1CTC: K0EIA HEARTBEAT SNR +06 ",
                     "KX4XT: K0EIA HEARTBEAT SNR -10 ", "WP4OH: K0EIA HEARTBEAT SNR -03 "):
        assert expected in got


def test_decodes_dictionary_text_and_heartbeat_grid():
    got = texts("A_2_6.wav", codec.NORMAL)
    assert "W HIDING OUT IN A " in got                      # dictionary-compressed free text
    assert "KB1CTC: AC9BA HEARTBEAT SNR -17 " in got
    assert len(got) >= 4


def test_decodes_js8call_recording_slow_speed():
    ds = codec.decode(load("E_1_1.wav"), codec.SLOW)
    assert len(ds) == 1 and ds[0].flags == 7                # first + last + data
    assert v.decode_frame(ds[0].frame, ds[0].flags).message == "KN4CRD: TEST"
    assert codec.decode(load("E_1_1.wav")[:180000], codec.NORMAL) == []   # not mistaken for NORMAL


# ---- coding ---------------------------------------------------------------------------
def test_ldpc_tables_agree():
    assert len(LDPC_PARITY) == 87 and len(LDPC_CHECKS) == 87
    for frame, flags in (("SKflsHSNwzqH", 3), ("TrMcT8++++++", 7), ("000000000000", 0)):
        t = codec.tones(frame, flags)
        assert list(t[:7]) == [4, 2, 5, 6, 1, 3, 0] and list(t[36:43]) == list(t[:7])
        bits = []
        for s in t[list(codec.DATA_POS)]:
            bits += [(int(s) >> 2) & 1, (int(s) >> 1) & 1, int(s) & 1]
        for chk in LDPC_CHECKS:
            assert sum(bits[i] for i in chk) % 2 == 0
    fast = codec.tones("SKflsHSNwzqH", 3, codec.FAST)
    assert list(fast[:7]) == [0, 6, 2, 3, 5, 4, 1] and list(fast[72:]) == [2, 5, 0, 6, 4, 1, 3]
    with pytest.raises(ValueError):
        codec.tones("bad frame!!!", 0)


@pytest.mark.parametrize("mode,snr", [(codec.NORMAL, -12), (codec.FAST, -10), (codec.TURBO, -8),
                                      (codec.SLOW, -18)])
def test_signal_loopback_every_speed(mode, snr):
    rng = np.random.default_rng(5)
    frames = [("SKflsHSNwzqH", 3), ("u3ipItc4eML+", 0), ("TrMcT8++++++", 7)]
    n = int(mode.slot * 12000)
    x = np.zeros(n, np.float32)
    for i, (f, flags) in enumerate(frames):
        sig = codec.modulate(f, flags, 600 + i * 700, mode, 1.0)
        st = int(mode.tx_delay * 12000) + i * 200
        x[st:st + len(sig)] += sig[:n - st]
    x += np.sqrt(0.5 / 10 ** (snr / 10) * 6000 / 2500) * rng.standard_normal(n).astype(np.float32)
    got = codec.decode(x, mode)
    assert sorted((d.frame, d.flags) for d in got) == sorted(frames)
    for d in got:
        assert abs(d.snr - snr) <= 3 and abs(d.dt) <= 0.15


# ---- dictionary compression ----------------------------------------------------------------
def test_jsc_dictionary_and_round_trip():
    d = jsc.dictionary()
    assert len(d.words) == 262144 and d.words[:5] == ["E", "T", "A", "O", "I"]
    assert jsc.codeword(0, False) == [0, 0, 0, 0, 0] and jsc.codeword(0, True) == [0, 0, 0, 0, 1]
    for text in ("HELLO WORLD", "THE QUICK BROWN FOX JUMPS OVER THE LAZY DOG 0123456789",
                 "MEET AT THE BRIDGE AT 0600Z", "A  B", "QTH? 73!", "N0ABC: K1ABC SNR -07"):
        pairs = jsc.compress(text)
        assert sum(n for _, n in pairs) == len(text)
        bits = [b for code, _ in pairs for b in code]
        assert jsc.decompress(bits) == text
    assert len(jsc.compress("HELLO")) == 1 and len(jsc.compress("THERE")) == 1   # whole words
    assert len(jsc.compress("THE")) == 3      # JS8Call's dictionary has no "THE": sent as letters


# ---- frame fields -------------------------------------------------------------------------------
def test_crc16_reference_value():
    assert v._crc16_kermit(b"123456789") == 0x2189               # standard CRC-16/KERMIT check


def test_grids_round_trip():
    for a in range(18):
        for b in range(18):
            for n in range(0, 100, 7):
                g = chr(65 + a) + chr(65 + b) + f"{n:02d}"
                assert v.unpack_grid(v.pack_grid(g)) == g
    assert v.unpack_grid(v.NMAXGRID) == ""


@pytest.mark.parametrize("call", ["KN4CRD", "K1ABC", "N0ABC", "G4AAA", "3DA0XY", "KN4CRD/P", "J1Y",
                                  "VK2ABC", "9A1A", "@ALLCALL", "@HB", "@APRSIS"])
def test_callsign_round_trip(call):
    n, portable = v.pack_callsign(call)
    assert n and v.unpack_callsign(n, portable) == call


def test_compound_callsigns():
    for call in ("KN4CRD/MM", "VE3/KN4CRD", "KN4CRD/QRP", "@GROUP42"):
        assert v.unpack_alnum50(v.pack_alnum50(call)) == call
        assert v.is_compound_callsign(call)
    assert not v.is_compound_callsign("KN4CRD") and v.is_valid_callsign("KN4CRD") == (True, False)
    assert v.is_valid_callsign("HELLO")[0] is False


# ---- whole messages ------------------------------------------------------------------------------
def rebuilt(mycall, text, selected="", normal=True):
    frames = v.build_frames(mycall, "FN31", selected, v.clean_text(text), normal_speed=normal)
    for i, (f, flags) in enumerate(frames):
        assert len(f) == 12 and v.unpack72(f) is not None
        assert bool(flags & v.FLAG_FIRST) == (i == 0)
        assert bool(flags & v.FLAG_LAST) == (i == len(frames) - 1)
        assert bool(flags & v.FLAG_DATA) == (not normal and v.decode_frame(f, flags).kind == v.DATA)
    return frames, "".join(v.decode_frame(f, flags).message for f, flags in frames)


@pytest.mark.parametrize("text,expect,count", [
    ("HB FN31", "N0ABC: @HB HEARTBEAT FN31 ", 1),
    ("CQ CQ CQ FN31", "N0ABC: @ALLCALL CQ CQ CQ FN31 ", 1),
    ("KN4CRD SNR?", "N0ABC: KN4CRD SNR? ", 1),
    ("KN4CRD SNR -12", "N0ABC: KN4CRD SNR -12 ", 1),
    ("KN4CRD HEARTBEAT SNR +05", "N0ABC: KN4CRD HEARTBEAT SNR +05 ", 1),
    ("hello world this is a test of free text 123",
     "N0ABC: HELLO WORLD THIS IS A TEST OF FREE TEXT 123", 4),
    ("VE3/KN4CRD ACK", "N0ABC: VE3/KN4CRD ACK ", 2),
])
def test_message_frames(text, expect, count):
    frames, out = rebuilt("N0ABC", text)
    assert out == expect and len(frames) == count


def test_selected_station_and_fast_frames():
    for normal in (True, False):
        _, out = rebuilt("N0ABC", "hello jordan how are you today?", "KN4CRD", normal)
        assert out == "N0ABC: KN4CRD  HELLO JORDAN HOW ARE YOU TODAY?"
    _, out = rebuilt("N0ABC/P", "KN4CRD SNR?")
    assert out == "N0ABC/P: KN4CRD SNR? "
    assert v.build_frames("N0ABC", "FN31", "", "", normal_speed=True) == []


def test_station_assembles_messages_and_replies():
    a, b = Js8Station("K1ABC", "FN42"), Js8Station("N0ABC", "FN31")

    def deliver(text, selected="", snr=-9, freq=1000.0, mode=codec.NORMAL, t=1000.0):
        frames, _ = a.frames_for(text, selected, mode is codec.NORMAL)
        msg = None
        for i, (f, flags) in enumerate(frames):
            frame, m = b.on_frame(codec.Decoded(f, flags, snr, 0.1, freq, mode), t + i * mode.slot)
            assert (m is not None) == (i == len(frames) - 1)
            msg = m or msg
        return msg

    hb = deliver("HB FN42")
    assert hb.heartbeat and (hb.sender, hb.to, hb.grid) == ("K1ABC", "@HB", "FN42")
    assert b.heard["K1ABC"].grid == "FN42" and b.reply_for(hb) is None

    q = deliver("N0ABC SNR?")
    assert (q.sender, q.to, q.cmd) == ("K1ABC", "N0ABC", " SNR?") and q.is_for("N0ABC")
    assert b.reply_for(q) == "K1ABC SNR -09"
    assert b.reply_for(deliver("N0ABC GRID?")) == "K1ABC GRID FN31"
    assert b.reply_for(deliver("N0ABC INFO?")) is None            # nothing configured to say
    assert b.reply_for(deliver("N0ABC HEARING?")) == "K1ABC HEARING K1ABC"
    assert b.reply_for(deliver("W9XYZ SNR?")) is None             # not addressed to us

    long = deliver("the weather here is fine and the antenna is up", "N0ABC", mode=codec.FAST)
    assert long.to == "N0ABC" and long.body == "THE WEATHER HERE IS FINE AND THE ANTENNA IS UP"
    assert long.mode == "FAST"

    plain = deliver("general call to everyone listening")
    assert plain.sender == "K1ABC" and plain.to == "" and not plain.is_for("N0ABC")
    assert plain.body == "GENERAL CALL TO EVERYONE LISTENING"

    stored = deliver("N0ABC MSG MEET AT THE BRIDGE AT 0600Z")
    assert stored.cmd == " MSG" and stored.checksum_ok is True
    assert stored.body == "MEET AT THE BRIDGE AT 0600Z"

    group = deliver("@ALLCALL QTC 1 EMERGENCY TRAFFIC")
    assert group.to == "@ALLCALL" and group.is_for("N0ABC") and "EMERGENCY" in group.body


def test_station_keeps_simultaneous_senders_apart_and_flags_partial_messages():
    a, c, b = Js8Station("K1ABC", "FN42"), Js8Station("W9XYZ", "EN37"), Js8Station("N0ABC", "FN31")
    fa, _ = a.frames_for("one two three four five six seven eight")
    fc, _ = c.frames_for("alpha bravo charlie delta echo foxtrot golf")
    done = []
    for i in range(max(len(fa), len(fc))):
        for frames, freq in ((fa, 800.0), (fc, 1600.0)):
            if i < len(frames):
                _, m = b.on_frame(codec.Decoded(*frames[i], -5, 0.0, freq + (i % 2) * 3, codec.NORMAL),
                                  1000.0 + 15 * i)
                if m:
                    done.append(m)
    assert sorted(m.body for m in done) == ["ALPHA BRAVO CHARLIE DELTA ECHO FOXTROT GOLF",
                                            "ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT"]
    # joining in the middle of someone's message: shown, but marked incomplete and never auto-answered
    q, _ = a.frames_for("N0ABC SNR? ")
    tail, _ = a.frames_for("N0ABC hello there old friend")
    m = None
    for i, fr in enumerate(tail[1:]):
        _, m = b.on_frame(codec.Decoded(*fr, -5, 0.0, 2400.0, codec.NORMAL), 5000.0 + 15 * i)
    assert m is not None and m.complete is False and b.reply_for(m) is None
