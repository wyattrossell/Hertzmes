import re
import wave
from pathlib import Path

import numpy as np
import pytest

from hertzmes.ft8 import codec, decoder
from hertzmes.ft8.qso import (ANSWERING, CALLING_CQ, DONE, IDLE, SEND_REPORT, Sequencer,
                               base_call, parse)
from hertzmes.ft8.tables import LDPC_CHECKS, LDPC_GENERATOR
from hertzmes.modem import rtty

DATA = Path(__file__).parent / "data" / "ft8"

MESSAGES = [
    "CQ K1ABC FN42", "K1ABC W9XYZ EN37", "W9XYZ K1ABC -11", "K1ABC W9XYZ R-09",
    "W9XYZ K1ABC RRR", "K1ABC W9XYZ RR73", "K1ABC W9XYZ 73", "CQ DX Z33Z KN11",
    "CQ 123 K1ABC FN42", "CQ TEST K1ABC FN42", "G4CUS SP4FCA +10", "K1ABC/R W9XYZ EN37",
    "CQ PJ4/K1ABC", "W9XYZ <PJ4/K1ABC> 73", "TNX BOB 73 GL", "2M0OGG RA6ABO KN96",
    "CQ 3DA0XYZ KG53", "VK3EVE SQ3MZM -24", "A41ZZ YO7CGS R+02",
]


# ---- codec ---------------------------------------------------------------------
@pytest.mark.parametrize("text", MESSAGES)
def test_pack_unpack_roundtrip(text):
    h = codec.CallHash()
    n = codec.pack(text, h)
    assert 0 < n < 1 << 77
    assert codec.unpack(n, h) == text


def test_pack_rejects_what_cannot_be_sent():
    with pytest.raises(codec.MessageError):
        codec.pack("THIS FREE TEXT IS TOO LONG")
    with pytest.raises(codec.MessageError):
        codec.pack("lower_case!")
    assert codec.normalise("cq k1abc fn42") == "CQ K1ABC FN42"


def test_codeword_satisfies_every_parity_check():
    assert len(LDPC_GENERATOR) == 83 and len(LDPC_CHECKS) == 83
    for text in MESSAGES[:6]:
        cw = codec.codeword(codec.pack(text))
        assert len(cw) == 174
        for chk in LDPC_CHECKS:
            assert sum(int(cw[v]) for v in chk) % 2 == 0


def test_reference_tone_sequence():
    # the example printed by WSJT-X's ft8code utility
    t = "".join(map(str, codec.tones(codec.pack("CQ K1ABC FN42"))))
    assert t == ("3140652" "00000000100547670460602153343" "3140652"
                 "73601104751700733474545513354" "3140652")


def test_waveforms():
    w8 = codec.modulate("CQ K1ABC FN42", 1000)
    assert len(w8) == 79 * 1920 and abs(w8).max() <= 0.5 + 1e-6 and abs(w8[0]) < 1e-3
    w4 = codec.modulate("CQ K1ABC FN42", 1000, codec.FT4)
    assert len(w4) == 105 * 576
    spec = np.abs(np.fft.rfft(w8)) ** 2
    f = np.fft.rfftfreq(len(w8), 1 / 12000)
    assert spec[(f > 990) & (f < 1060)].sum() / spec.sum() > 0.99      # 8 tones x 6.25 Hz


# ---- decoder: real off-air recordings ----------------------------------------------
def load(name):
    w = wave.open(str(DATA / name))
    assert w.getframerate() == 12000
    return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768


def expected(name):
    out = []
    for line in (DATA / name).read_text().splitlines():
        m = re.match(r"\d{6}\s+(-?\d+)\s+(-?[\d.]+)\s+(\d+)\s+~\s+(.*)", line)
        if m:
            out.append((int(m.group(1)), float(m.group(2)), int(m.group(3)),
                        m.group(4).split("  ")[0].strip()))
    return out


@pytest.mark.parametrize("name,minimum", [("191111_110615", 18), ("websdr_test5", 16)])
def test_decodes_real_recordings(name, minimum):
    """Recordings and WSJT-X decode lists from ft8_lib's test set."""
    exp = expected(name + ".txt")
    got = {d.text: d for d in decoder.decode(load(name + ".wav"), codec.FT8, codec.CallHash())}
    hits = [e for e in exp if e[3] in got]
    assert len(hits) >= minimum, f"{len(hits)}/{len(exp)}"
    for snr, dt, freq, text in hits:
        d = got[text]
        if sum(1 for e in exp if e[3] == text) == 1:
            assert abs(d.freq - freq) <= 4 and abs(d.dt - dt) <= 0.2, (text, d)
    assert all(re.fullmatch(r"[A-Z0-9/<>.+\- ]+", t) for t in got)      # no garbage decodes


# ---- decoder: synthetic --------------------------------------------------------------
def noisy(sig, start, total, snr_db, rng):
    x = np.zeros(total, np.float32)
    x[start:start + len(sig)] = sig
    sigma = np.sqrt(0.5 / 10 ** (snr_db / 10) * 6000 / 2500)             # SNR in 2500 Hz
    return x + sigma * rng.standard_normal(total).astype(np.float32)


def test_ft8_weak_signal_and_reported_values():
    rng = np.random.default_rng(1)
    sig = codec.modulate("K1ABC W9XYZ R-09", 1234.0, amplitude=1.0)
    x = noisy(sig, int(1.3 * 12000), 180000, -14, rng)
    got = decoder.decode(x, codec.FT8)
    assert [d.text for d in got] == ["K1ABC W9XYZ R-09"]
    d = got[0]
    assert abs(d.freq - 1234) <= 3.2 and abs(d.dt - 0.8) <= 0.1 and abs(d.snr + 14) <= 3
    assert decoder.decode(noisy(sig * 0, 0, 180000, 0, rng), codec.FT8) == []   # noise only


def test_ft8_many_signals_and_hashed_calls():
    rng = np.random.default_rng(3)
    msgs = ["CQ PJ4/K1ABC", "<PJ4/K1ABC> W9XYZ", "CQ G4AAA IO91", "TNX 73 GL"]
    x = np.zeros(180000, np.float32)
    h_tx = codec.CallHash()
    for i, m in enumerate(msgs):
        sig = codec.modulate(m, 500 + 450 * i, amplitude=1.0, hashes=h_tx)
        x[6000 + 400 * i:6000 + 400 * i + len(sig)] += sig
    x += 1.0 * rng.standard_normal(len(x)).astype(np.float32)
    h = codec.CallHash()
    first = [d.text for d in decoder.decode(x, codec.FT8, h)]
    assert "CQ PJ4/K1ABC" in first and "CQ G4AAA IO91" in first and "TNX 73 GL" in first
    # the hashed call is resolved once its owner has been heard in full
    assert "<PJ4/K1ABC> W9XYZ" in [d.text for d in decoder.decode(x, codec.FT8, h)]


def test_ft4_loopback():
    rng = np.random.default_rng(2)
    msgs = ["CQ K1ABC FN42", "K1ABC W9XYZ R-09", "W9XYZ K1ABC RR73", "TNX 73 GL"]
    x = np.zeros(int(7.5 * 12000), np.float32)
    for i, m in enumerate(msgs):
        sig = codec.modulate(m, 600 + i * 500, codec.FT4, 1.0)
        x[6000 + i * 300:6000 + i * 300 + len(sig)] += sig
    sigma = np.sqrt(0.5 / 10 ** (-9 / 10) * 6000 / 2500)
    x += sigma * rng.standard_normal(len(x)).astype(np.float32)
    got = decoder.decode(x, codec.FT4)
    assert sorted(d.text for d in got) == sorted(msgs)
    assert all(abs(d.snr + 9) <= 4 for d in got)
    assert decoder.decode(x, codec.FT8) == []            # FT4 audio is not mistaken for FT8


# ---- contact sequencing ------------------------------------------------------------------
def test_parse():
    assert parse("CQ K1ABC FN42").is_cq and parse("CQ K1ABC FN42").de == "K1ABC"
    p = parse("CQ DX Z33Z KN11")
    assert (p.to, p.de, p.extra) == ("CQ DX", "Z33Z", "KN11")
    assert parse("CQ PJ4/K1ABC").de == "PJ4/K1ABC"
    assert parse("W9XYZ <PJ4/K1ABC> 73").de == "PJ4/K1ABC"
    assert parse("TNX BOB 73 GL") is None
    assert base_call("K1ABC/P") == "K1ABC" and base_call("PJ4/K1ABC") == "K1ABC"


def run_contact(caller: Sequencer, answerer: Sequencer, max_periods=14):
    """Alternate periods between two stations; returns everything sent."""
    sent = []
    for period in range(max_periods):
        tx, rx = (caller, answerer) if period % 2 == 0 else (answerer, caller)
        msg = tx.next_tx()
        if msg:
            sent.append(msg)
            tx.sent()
            rx.heard(msg, -7 if tx is caller else -12)
    return sent


def test_full_contact_both_roles():
    a, b = Sequencer("K1ABC", "FN42"), Sequencer("W9XYZ", "EN37xx")
    a.call_cq()
    assert a.state == CALLING_CQ and a.next_tx() == "CQ K1ABC FN42"
    b.answer("K1ABC", "FN42", snr=-7)
    assert b.state == ANSWERING
    b.heard("CQ K1ABC FN42", -7)                 # the CQ itself does not advance anything
    sent = run_contact(a, b)
    assert sent[:6] == ["CQ K1ABC FN42", "K1ABC W9XYZ EN37", "W9XYZ K1ABC -12",
                        "K1ABC W9XYZ R-07", "W9XYZ K1ABC RR73", "K1ABC W9XYZ 73"]
    assert a.state == DONE and b.state == DONE
    assert len(a.completed) == 1 and len(b.completed) == 1
    qa, qb = a.completed[0], b.completed[0]
    assert (qa.call, qa.grid, qa.sent, qa.rcvd) == ("W9XYZ", "EN37", "-12", "-07")
    assert (qb.call, qb.grid, qb.sent, qb.rcvd) == ("K1ABC", "FN42", "-07", "-12")
    assert a.next_tx() is None and b.next_tx() is None


def test_sequencer_ignores_other_traffic_and_gives_up():
    s = Sequencer("N0CALL", "FN31")
    s.answer("K1ABC", "FN42", -5)
    assert not s.heard("K1ABC W9XYZ EN37", -3)          # not for us
    assert not s.heard("N0CALL G4AAA IO91", -3)         # someone else, mid-contact
    assert not s.heard("TNX BOB 73 GL", -3)
    assert s.state == ANSWERING
    for _ in range(s.max_repeats):
        assert s.next_tx() == "K1ABC N0CALL FN31"
        s.sent()
    assert s.state == IDLE and s.next_tx() is None      # no reply: stop calling
    s.call_cq()
    for _ in range(20):
        s.sent()
    assert s.state == CALLING_CQ                        # CQ repeats until halted
    assert s.heard("N0CALL DL1BBB JO62", -9) and s.state == SEND_REPORT
    assert s.next_tx() == "DL1BBB N0CALL -09"
    s.halt()
    assert s.state == IDLE and not s.completed


def test_report_repeat_does_not_log_twice():
    s = Sequencer("K1ABC", "FN42")
    s.call_cq()
    s.heard("K1ABC W9XYZ EN37", -10)
    s.heard("K1ABC W9XYZ R-05", -10)
    s.heard("K1ABC W9XYZ R-05", -10)
    s.sent()
    s.sent()
    assert s.state == DONE and len(s.completed) == 1


# ---- RTTY ----------------------------------------------------------------------------------
RTTY_MSG = "RYRYRY CQ CQ DE N0CALL N0CALL K\nTHE QUICK BROWN FOX 0123456789 $4.50 (OK) 73!"


def rtty_rx(x, freq=1500.0, block=1024, **kw):
    rx = rtty.RttyRx(freq)
    for k, v in kw.items():
        setattr(rx, k, v)
    return "".join(rx.feed(x[i:i + block]) for i in range(0, len(x), block))


def rtty_sig(sigma=0.0, offset=0.0, reverse=False, seed=4):
    x = rtty.modulate(RTTY_MSG, 1500 + offset, 0.1, reverse=reverse)
    x = np.concatenate([np.zeros(3000, np.float32), x, np.zeros(6000, np.float32)])
    return x + sigma * np.random.default_rng(seed).standard_normal(len(x)).astype(np.float32)


def test_baudot_tables():
    assert len(rtty._LETTERS) == 32 and len(rtty._FIGURES) == 32
    assert rtty._LETTERS[1] == "E" and rtty._LETTERS[3] == "A" and rtty._LETTERS[0x10] == "T"
    assert rtty._FIGURES[0x16] == "0" and rtty._FIGURES[0x17] == "1" and rtty._FIGURES[0x1D] == "/"
    codes = rtty.text_to_codes("AB 12 C")
    body = codes[4:-3]
    assert body == [3, 0x19, 4, rtty.FIGS, 0x17, 0x13, 4, 0x0E]     # unshift on space


@pytest.mark.parametrize("sigma,offset", [(0.0, 0), (0.15, 0), (0.02, 15), (0.02, -20)])
def test_rtty_loopback(sigma, offset):
    assert RTTY_MSG in rtty_rx(rtty_sig(sigma, offset))


def test_rtty_reverse_and_squelch():
    assert RTTY_MSG in rtty_rx(rtty_sig(0.02, reverse=True), reverse=True)
    assert RTTY_MSG not in rtty_rx(rtty_sig(0.02, reverse=True))
    noise = 0.1 * np.random.default_rng(9).standard_normal(12000 * 40).astype(np.float32)
    assert len(rtty_rx(noise)) <= 2
    a, b = rtty_rx(rtty_sig(0.02), block=1024), rtty_rx(rtty_sig(0.02), block=333)
    assert a == b


def test_the_closing_message_goes_out_once_and_then_the_contact_is_over():
    """The operator's wish of 2026-12-19: once a contact is in the log, transmitting is off. RR73 used to be
    sent twice, with TX still enabled after the log window had been dealt with."""
    from hertzmes.ft8.qso import Sequencer
    s = Sequencer("K1ABC", "FN42")
    s.call_cq()
    assert s.heard("K1ABC W9XYZ EN37", -9) and s.next_tx() == "W9XYZ K1ABC -09"
    s.sent()
    assert s.heard("K1ABC W9XYZ R-07", -8) and s.next_tx() == "W9XYZ K1ABC RR73"
    assert len(s.completed) == 1 and s.active            # logged, the RR73 still owed
    s.sent()
    assert not s.active and s.next_tx() is None          # sent once: nothing more goes out
    s = Sequencer("K1ABC", "FN42")
    s.answer("W9XYZ", "EN37", -9); s.sent()
    assert s.heard("K1ABC W9XYZ -05", -9); s.sent()
    assert s.heard("K1ABC W9XYZ RR73", -9) and s.next_tx() == "W9XYZ K1ABC 73" and len(s.completed) == 1
    s.sent()
    assert not s.active
