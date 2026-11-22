import time

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication

from hertzmes import secure
from hertzmes.audio import SPAN_BINS, SPAN_HZ, AudioEngine, Spectrum
from hertzmes.dsp import FS, FirDecimator, lowpass_taps, upsample
from hertzmes.modem import psk31
from hertzmes.modem.psk31 import VARICODE, Psk31Rx, modulate

app = QCoreApplication.instance() or QCoreApplication([])
MSG = "CQ CQ de N0CALL N0CALL pse k\nThe quick brown fox 0123456789 !?/.,-\n"


def rx_text(samples, freq, block=1024, **kw):
    rx = Psk31Rx(freq)
    for k, v in kw.items():
        setattr(rx, k, v)
    return "".join(rx.feed(samples[i:i + block]) for i in range(0, len(samples), block)), rx


def padded(sig, sigma=0.0, seed=1):
    x = np.concatenate([np.zeros(3000, np.float32), sig, np.zeros(6000, np.float32)])
    if sigma:
        x = x + sigma * np.random.default_rng(seed).standard_normal(len(x)).astype(np.float32)
    return x


# ---- varicode ----------------------------------------------------------------
def test_varicode_table_is_well_formed():
    assert len(VARICODE) == 128 and len(set(VARICODE)) == 128
    for code in VARICODE:
        assert code[0] == "1" and code[-1] == "1" and "00" not in code and len(code) <= 10
    # spot checks against the published table
    assert VARICODE[ord(" ")] == "1" and VARICODE[ord("e")] == "11" and VARICODE[ord("t")] == "101"
    assert VARICODE[ord("E")] == "1110111" and VARICODE[ord("0")] == "10110111"
    assert VARICODE[10] == "11101" and VARICODE[13] == "11111"


# ---- modem ---------------------------------------------------------------------
def test_psk31_signal_shape():
    sig = modulate("test", 1000, 0.5)
    assert sig.dtype == np.float32 and len(sig) % psk31.SPS == 0
    assert np.max(np.abs(sig)) <= 0.5 + 1e-6
    assert abs(sig[0]) < 1e-3 and abs(sig[-1]) < 1e-2          # ramps up and down, no clicks
    # energy stays inside +/-100 Hz of the carrier
    spec = np.abs(np.fft.rfft(sig)) ** 2
    f = np.fft.rfftfreq(len(sig), 1 / FS)
    assert spec[np.abs(f - 1000) < 100].sum() / spec.sum() > 0.999


@pytest.mark.parametrize("offset", [0, 3, -3, 6, -6])
def test_psk31_loopback_with_frequency_error(offset):
    out, rx = rx_text(padded(modulate(MSG, 1000 + offset, 0.1)), 1000)
    assert MSG in out
    assert abs(rx.offset - offset) < 1.0                       # AFC pulled onto the signal


def test_psk31_in_noise_and_block_size_independent():
    x = padded(modulate(MSG, 1500, 0.1), sigma=0.12)           # about 18 dB SNR in 31 Hz
    a, _ = rx_text(x, 1500, block=1024)
    b, _ = rx_text(x, 1500, block=317)
    assert MSG in a and a == b


def test_psk31_squelch_keeps_noise_quiet():
    noise = 0.1 * np.random.default_rng(5).standard_normal(FS * 40).astype(np.float32)
    out, rx = rx_text(noise, 1000)
    assert len(out) <= 2 and not rx.dcd
    out_open, _ = rx_text(noise, 1000, squelch=False)
    assert len(out_open) > 20                                  # squelch off prints garbage


def test_psk31_ignores_adjacent_signal():
    mix = padded(modulate(MSG, 1000, 0.1)) + padded(modulate("zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
                                                             "zzzzzzzzzzzzzzzzzzzzz", 1150, 0.1))[
        :len(padded(modulate(MSG, 1000, 0.1)))]
    out, _ = rx_text(mix, 1000)
    assert MSG in out and "zz" not in out


def test_set_freq_retunes():
    x = padded(modulate("first\n", 800, 0.1))
    y = padded(modulate("second\n", 2000, 0.1))
    rx = Psk31Rx(800)
    out = rx.feed(x)
    rx.set_freq(2000)
    out += rx.feed(y)
    assert "first\n" in out and "second\n" in out


# ---- dsp / spectrum -----------------------------------------------------------------
def test_decimator_matches_direct_filtering():
    rng = np.random.default_rng(2)
    x = rng.standard_normal(5000).astype(np.float32)
    taps = lowpass_taps(95, 4500, 48000)
    whole = FirDecimator(taps, 4).process(x)
    d = FirDecimator(taps, 4)
    parts = np.concatenate([d.process(x[i:i + n]) for i, n in ((0, 7), (7, 1200), (1207, 3), (1210, 3790))])
    assert np.allclose(whole, parts, atol=1e-6)
    assert np.allclose(whole, np.convolve(x, taps, "valid")[::4], atol=1e-5)


def test_resampling_preserves_tone():
    n = np.arange(FS)
    tone = np.cos(2 * np.pi * 1500 * n / FS).astype(np.float32)
    up = upsample(tone, 4, lowpass_taps(95, 4500, 48000))
    back = FirDecimator(lowpass_taps(95, 4500, 48000), 4).process(up)
    spec = np.abs(np.fft.rfft(back[200:200 + 8192] * np.hanning(8192)))
    assert abs(np.argmax(spec) * FS / 8192 - 1500) < 2
    assert 0.9 < np.max(np.abs(back[500:-500])) < 1.1


def test_spectrum_locates_signal():
    n = np.arange(FS * 2)
    x = (0.1 * np.cos(2 * np.pi * 1234 * n / FS)).astype(np.float32)
    rows = Spectrum().feed(x)
    assert len(rows) == len(x) // 1024 and rows[-1].shape == (SPAN_BINS,)
    assert abs(np.argmax(rows[-1]) * SPAN_HZ / SPAN_BINS - 1234) < 3
    assert rows[-1].max() == pytest.approx(-20, abs=1.0)        # 0.1 amplitude = -20 dBFS


# ---- audio engine on the simulated band ------------------------------------------------
def wait(cond, timeout):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_engine_sim_receive_and_transmit():
    eng = AudioEngine()
    rows, tx_events, blocks = [], [], []
    eng.spectrum.connect(lambda row, peak: rows.append(peak))
    eng.txChanged.connect(tx_events.append)
    eng.sink = blocks.append
    try:
        assert not eng.transmit(np.zeros(100, np.float32))      # refused while stopped
        eng.start(sim=True)
        assert eng.running
        assert wait(lambda: len(rows) >= 6 and len(blocks) >= 6, 3)
        n_before = len(blocks)
        assert eng.transmit(psk31.tone(1000, 0.6))
        assert not eng.transmit(psk31.tone(1000, 0.6))          # one transmission at a time
        assert wait(lambda: tx_events == [True, False], 4), tx_events
        assert not eng.tx_active
        # receiver was muted while transmitting, then resumed
        assert wait(lambda: len(blocks) > n_before, 2)
        assert eng.transmit(psk31.tone(1000, 30))
        eng.abort_tx()
        assert wait(lambda: not eng.tx_active, 2)
        assert eng.transmit(psk31.tone(1000, 30))
    finally:
        eng.stop()                                              # stopping mid-TX must end it
    assert not eng.running and not eng.tx_active
    assert wait(lambda: tx_events[-1] is False, 1)


# ---- protected traffic in a received text stream -----------------------------------------
def test_inspect_line():
    key = secure.generate_key()
    keys = {"NET": key}
    assert secure.inspect_line(keys, "cq cq de n0call") is None
    enc = secure.encrypt(key, "move now").lower()
    f = secure.inspect_line(keys, "x#" + enc)
    assert f.kind == "decrypted" and f.text == "move now" and f.opened.key_name == "NET"
    assert secure.inspect_line({}, enc).kind == "locked"
    assert secure.inspect_line({"OTHER": secure.generate_key()}, enc).kind == "failed"
    signed = secure.sign(key, "net control is N0CALL")
    assert secure.inspect_line(keys, signed).kind == "authentic"
    assert secure.inspect_line(keys, signed.replace("N0CALL", "N0EVIL")).kind == "failed"
    assert secure.inspect_line({}, signed).kind == "locked"


def test_encrypted_message_survives_psk31():
    key = secure.generate_key()
    payload = secure.encrypt(key, "Rally at grid FN31 at 0600Z").lower()
    out, _ = rx_text(padded(modulate("\n" + payload + "\n", 1200, 0.1), sigma=0.08), 1200)
    lines = [secure.inspect_line({"K": key}, ln) for ln in out.split("\n")]
    found = [f for f in lines if f]
    assert len(found) == 1 and found[0].kind == "decrypted"
    assert found[0].text == "Rally at grid FN31 at 0600Z"
