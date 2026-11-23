"""Meteor-M LRPT: every stage against an encoder written here, then whole passes made of
samples (noise, Doppler drift, retuning steps, a wrong sample clock) back to the picture.

The encoder in this file is written separately from hertzmes/meteor.py (its own
convolutional encoder, zigzag order, Huffman codes and DCT), from the same descriptions.
Nothing here is an off-air recording."""

from __future__ import annotations

import math
import time

import numpy as np
import pytest

from hertzmes import meteor

SEED = 1234


# ---- the test encoder ---------------------------------------------------------------------
def zigzag_order() -> list[int]:
    """Raster index of each zigzag position, worked out by walking the diagonals."""
    order = []
    for s in range(15):
        diag = [(y, s - y) for y in range(8) if 0 <= s - y < 8]
        if s % 2 == 0:
            diag.reverse()                     # going up and to the right
        order += [y * 8 + x for y, x in diag]
    return order


ZZ = zigzag_order()
STD_Q = [16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56,
         14, 17, 22, 29, 51, 87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
         49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99]
DC_BITS = [0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0]
AC_BITS = [0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D]
AC_VALS = bytes.fromhex(
    "01020300041105122131410613516107227114328191a1082342b1c11552d1f0"
    "2433627282090a161718191a25262728292a3435363738393a434445464748494a"
    "535455565758595a636465666768696a737475767778797a838485868788898a"
    "92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6"
    "c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa")


def canonical(bits, vals):
    codes, code, k = {}, 0, 0
    for length in range(1, 17):
        for _ in range(bits[length - 1]):
            codes[vals[k]] = (code, length)
            code += 1
            k += 1
        code <<= 1
    return codes


DC_CODES = canonical(DC_BITS, list(range(12)))
AC_CODES = canonical(AC_BITS, list(AC_VALS))


def qtable(q):
    ratio = 5000 // q if q < 50 else 200 - 2 * q
    return [max(1, ((v * ratio // 50) + 1) // 2) for v in STD_Q]


def dct_matrix():
    return np.array([[(1 / math.sqrt(2) if u == 0 else 1.0) / 2 * math.cos((2 * x + 1) * u * math.pi / 16)
                      for x in range(8)] for u in range(8)])


D = dct_matrix()


class BitWriter:
    def __init__(self):
        self.bits = []

    def put(self, value, n):
        self.bits += [(value >> (n - 1 - i)) & 1 for i in range(n)]

    def bytes(self):
        b = self.bits + [1] * (-len(self.bits) % 8)
        return np.packbits(np.array(b, np.uint8)).tobytes()


def magnitude(v):
    size = abs(v).bit_length()
    return size, (v if v >= 0 else v + (1 << size) - 1)


def encode_blocks(zz_blocks) -> bytes:
    """Quantised blocks (zigzag order) -> the packet's compressed bytes."""
    w = BitWriter()
    prev = 0
    for blk in zz_blocks:
        size, bits = magnitude(int(blk[0]) - prev)
        prev = int(blk[0])
        w.put(*DC_CODES[size])
        w.put(bits, size)
        last = max([i for i in range(1, 64) if blk[i]] or [0])
        run = 0
        for i in range(1, last + 1):
            v = int(blk[i])
            if v == 0:
                run += 1
                continue
            while run > 15:
                w.put(*AC_CODES[0xF0])
                run -= 16
            size, bits = magnitude(v)
            w.put(*AC_CODES[run * 16 + size])
            w.put(bits, size)
            run = 0
        if last < 63:
            w.put(*AC_CODES[0x00])
    return w.bytes()


def quantise(pixels, q):
    """8 x 8 pixels -> zigzag coefficients."""
    f = D @ (pixels.astype(np.float64) - 128) @ D.T
    qt = np.array(qtable(q)).reshape(8, 8)
    nat = np.rint(f / qt).astype(np.int64).ravel()
    return np.array([nat[ZZ[i]] for i in range(64)])


def reconstruct(zz, q):
    """What a decoder should make of the coefficients, by the textbook sums."""
    qt = qtable(q)
    nat = [0] * 64
    for i in range(64):
        nat[ZZ[i]] = zz[i] * qt[ZZ[i]]
    out = np.zeros((8, 8))
    for y in range(8):
        for x in range(8):
            s = 0.0
            for v in range(8):
                for u in range(8):
                    cu = 1 / math.sqrt(2) if u == 0 else 1
                    cv = 1 / math.sqrt(2) if v == 0 else 1
                    s += cu * cv * nat[v * 8 + u] * math.cos((2 * x + 1) * u * math.pi / 16) \
                        * math.cos((2 * y + 1) * v * math.pi / 16)
            out[y, x] = s / 4 + 128
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


_BASIS = np.array([[[[(1 / math.sqrt(2) if u == 0 else 1) * (1 / math.sqrt(2) if v == 0 else 1) / 4
                      * math.cos((2 * x + 1) * u * math.pi / 16) * math.cos((2 * y + 1) * v * math.pi / 16)
                      for u in range(8)] for v in range(8)] for x in range(8)]
                    for y in range(8)]).reshape(64, 64)


def reconstruct_fast(zz, q):
    """The same sums as reconstruct(), as one product with the 64 basis pictures."""
    qt = qtable(q)
    nat = np.zeros(64)
    for i in range(64):
        nat[ZZ[i]] = zz[i] * qt[ZZ[i]]
    return np.clip(np.rint(_BASIS @ nat + 128), 0, 255).astype(np.uint8).reshape(8, 8)


def make_picture(rows, channels=(1, 2, 3)):
    h = rows * 8
    y, x = np.mgrid[0:h, 0:1568].astype(np.float64)
    pics = {}
    for c in channels:
        p = (110 + 60 * np.sin(x / (90 + 25 * c)) * np.cos(y / (9 + c)) + 40 * np.sin((x + 3 * y) / 400.0 * c)
             + 30 * ((x // 200 + y // 16 + c) % 2))
        pics[c] = np.clip(p, 0, 255).astype(np.uint8)
    return pics


def packet(apid, seq, payload):
    head = bytes([0x08 | (apid >> 8), apid & 0xFF, 0xC0 | (seq >> 8 & 0x3F), seq & 0xFF,
                  (len(payload) - 1) >> 8, (len(payload) - 1) & 0xFF])
    return head + payload


def msumr_packets(pics, q=80):
    """Packets for the pictures, 14 a line for each channel then one telemetry packet, with
    one packet counter shared by all of them. Also what a decoder should show."""
    rows = next(iter(pics.values())).shape[0] // 8
    seq = 0
    pkts = []
    expect = {c: np.zeros_like(p) for c, p in pics.items()}
    for r in range(rows):
        for c, pic in pics.items():
            for k in range(14):
                mcun = k * 14
                zz = []
                for b in range(14):
                    x = (mcun + b) * 8
                    zz.append(quantise(pic[r * 8:r * 8 + 8, x:x + 8], q))
                    expect[c][r * 8:r * 8 + 8, x:x + 8] = reconstruct_fast(zz[-1], q)
                body = encode_blocks(zz)
                time_code = (r * 1234).to_bytes(8, "big")
                pay = time_code + bytes([mcun, 0, 0, 0xFF, 0xF0, q]) + body
                pkts.append(packet(63 + c, seq, pay))
                seq = (seq + 1) % 16384
        pkts.append(packet(70, seq, bytes(range(57))))
        seq = (seq + 1) % 16384
    return pkts, expect


def vcdus(pkts, vcid=5, fill_before=6, fill_after=3):
    """Packets -> 892-byte VCDUs (the packet zone 882 bytes), with fill frames around."""
    out = []
    counters = {}

    def vcdu(vc, fhp, zone):
        n = counters.get(vc, 0)
        counters[vc] = n + 1
        head = bytes([0x40, (1 << 6) | vc]) + n.to_bytes(3, "big") + bytes([0])
        return head + bytes(2) + bytes([fhp >> 8, fhp & 0xFF]) + zone

    for _ in range(fill_before):
        out.append(vcdu(63, 0x7FF, bytes(882)))
    stream = b"".join(pkts)
    starts = set()
    p = 0
    for pk in pkts:
        starts.add(p)
        p += len(pk)
    stream += packet(2047, 0, bytes(882 * 2))          # idle packet to finish the last zone
    pos = 0
    while pos < len(stream) - 882 * 2:
        first = next((s - pos for s in sorted(starts) if pos <= s < pos + 882), 0x7FF)
        out.append(vcdu(vcid, first, stream[pos:pos + 882]))
        pos += 882
        if pos > max(starts) + 882:
            break
    for _ in range(fill_after):
        out.append(vcdu(63, 0x7FF, bytes(882)))
    return out


def conv(bits):
    """CCSDS rate 1/2 K = 7 encoder, written the textbook way (newest bit at the top)."""
    reg = 0
    out = []
    for b in bits:
        reg = (reg >> 1) | (int(b) << 6)
        out.append(bin(reg & 0o171).count("1") & 1)
        out.append(bin(reg & 0o133).count("1") & 1)
    return np.array(out, np.uint8)


def pn(n):
    reg = [1] * 8
    seq = []
    for _ in range(n * 8):
        seq.append(reg[0])
        reg = reg[1:] + [reg[0] ^ reg[3] ^ reg[5] ^ reg[7]]
    return np.packbits(np.array(seq, np.uint8))


def cadus(vc_list, dual=False):
    rs = meteor.ReedSolomon(dual)
    out = []
    rand = pn(1020)
    for v in vc_list:
        v = np.frombuffer(v, np.uint8)
        cws = [rs.encode(v[j::4]) for j in range(4)]
        body = np.stack(cws, axis=1).ravel()
        out.append(np.concatenate((np.frombuffer(bytes.fromhex("1ACFFC1D"), np.uint8), body ^ rand)))
    return out


def coded_bits(frames, nrzm=True):
    bits = np.unpackbits(np.concatenate(frames))
    if nrzm:
        bits = np.bitwise_xor.accumulate(bits)
    return conv(bits)


def rrc(alpha, sps, span):
    t = (np.arange(span * sps + 1) - span * sps / 2) / sps
    h = np.zeros_like(t)
    for i, x in enumerate(t):
        if x == 0:
            h[i] = 1 - alpha + 4 * alpha / np.pi
        elif abs(abs(x) - 1 / (4 * alpha)) < 1e-9:
            h[i] = alpha / np.sqrt(2) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * alpha))
                                         + (1 - 2 / np.pi) * np.cos(np.pi / (4 * alpha)))
        else:
            h[i] = (np.sin(np.pi * x * (1 - alpha)) + 4 * alpha * x * np.cos(np.pi * x * (1 + alpha))) \
                / (np.pi * x * (1 - (4 * alpha * x) ** 2))
    return h


def modulate(code, rate, *, oqpsk=True, ebn0=None, offset=0.0, drift=0.0, steps=(), ppm=0.0,
             timing=0.3, phase=1.0, seed=SEED, alpha=0.6):
    """Coded bits -> complex samples at `rate`: OQPSK (Q half a symbol late) or QPSK, RRC
    pulses, then the receiver's view: a carrier offset (Hz, plus drift Hz/s, plus steps
    [(time, Hz)]), a symbol clock `ppm` off, a timing offset (symbols), a phase, noise."""
    rng = np.random.default_rng(seed)
    sym = code.astype(np.float64) * 2 - 1
    i_s, q_s = sym[0::2], sym[1::2]
    os_ = 20
    n = len(i_s)
    base = np.zeros(n * os_ + 2 * os_, np.complex128)
    base[0:n * os_:os_] += i_s
    base[(os_ // 2 if oqpsk else 0):n * os_:os_][:n] += 1j * q_s
    h = rrc(alpha, os_, 10)
    wave = np.convolve(base, h)
    lead = len(h) // 2
    fs_os = meteor.SYMBOL_RATE * os_ * (1 + ppm * 1e-6)
    dur = (len(wave) - 2 * lead) / fs_os
    t = np.arange(int(dur * rate)) / rate
    src = (t + timing / meteor.SYMBOL_RATE) * fs_os
    src = np.clip(src, 0, len(wave) - 2)
    grid = np.arange(len(wave))
    sig = np.interp(src, grid, wave.real) + 1j * np.interp(src, grid, wave.imag)
    f = offset + drift * t
    for at, df in steps:
        f = f + np.where(t >= at, df, 0.0)
    ph = 2 * np.pi * np.cumsum(f) / rate + phase
    sig = sig * np.exp(1j * ph)
    if ebn0 is not None:
        p = np.mean(np.abs(sig) ** 2)
        esn0 = 10 ** (ebn0 / 10)            # rate 1/2 code on QPSK: one data bit a symbol
        sigma2 = p * rate / (meteor.SYMBOL_RATE * esn0)
        sig = sig + rng.normal(0, np.sqrt(sigma2 / 2), (len(sig), 2)) @ np.array([1, 1j])
    return sig.astype(np.complex64)


def psnr(a, b):
    mse = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return 99.0 if mse == 0 else 10 * np.log10(255 ** 2 / mse)


def make_test_signal(rows=4, rate=1_000_000, q=80, channels=(1, 2, 3), **kw):
    pics = make_picture(rows, channels)
    pkts, expect = msumr_packets(pics, q)
    vc = vcdus(pkts)
    frames = cadus(vc)
    sig = modulate(coded_bits(frames), rate, **kw)
    n_image = sum(1 for v in vc if v[1] & 0x3F == 5)
    return sig, pics, expect, n_image


def matched(dec: meteor.Decoder, expect):
    """Decoded channels against what the encoder made, packet by packet (112 x 8 pixels):
    (packets that came, packets sent, worst PSNR of those that came)."""
    ch = dec.channels()
    good = total = 0
    worst = 99.0
    for c, exp in expect.items():
        img = ch.get(63 + c)
        assert img is not None, f"channel {c} missing"
        assert img.shape[1] == 1568
        rows = exp.shape[0] // 8
        total += rows * 14
        for r in range(min(rows, img.shape[0] // 8)):
            for k in range(14):
                got = img[r * 8:r * 8 + 8, k * 112:(k + 1) * 112]
                if got.any():
                    good += 1
                    worst = min(worst, psnr(got, exp[r * 8:r * 8 + 8, k * 112:(k + 1) * 112]))
    return good, total, worst


# ---- stages -----------------------------------------------------------------------------------
def test_pn_sequence():
    assert meteor.pn_sequence(10).tobytes().hex() == "ff480ec09a0d70bc8e2c"
    assert np.array_equal(meteor.pn_sequence(1020), pn(1020))
    data = np.arange(1020, dtype=np.uint32).astype(np.uint8)
    assert np.array_equal(meteor.derandomise(meteor.derandomise(data)), data)


@pytest.mark.parametrize("dual", [False, True])
def test_reed_solomon(dual):
    rs = meteor.ReedSolomon(dual)
    assert rs.gen == rs.gen[::-1]            # roots in reciprocal pairs: a palindrome, as in CCSDS
    assert len(set(rs.to_dual.tolist())) == 256
    rng = np.random.default_rng(5)
    for trial in range(6):
        data = rng.integers(0, 256, 223, dtype=np.uint8)
        cw = rs.encode(data)
        assert np.array_equal(cw[:223], data)
        conv_cw = rs.from_dual[cw] if dual else cw
        assert not rs.syndromes(conv_cw.astype(np.int64)).any()
        for nerr in (1, 8, 16):
            bad = cw.copy()
            where = rng.choice(255, nerr, replace=False)
            bad[where] ^= rng.integers(1, 256, nerr, dtype=np.uint8)
            fixed, n = rs.decode(bad)
            assert n == nerr and np.array_equal(fixed, cw)
        bad = cw.copy()
        where = rng.choice(255, 17, replace=False)
        bad[where] ^= rng.integers(1, 256, 17, dtype=np.uint8)
        fixed, n = rs.decode(bad)
        assert n == -1 and np.array_equal(fixed, bad)


def test_viterbi():
    rng = np.random.default_rng(7)
    bits = rng.integers(0, 2, (3, 2000), dtype=np.uint8)
    code = np.stack([conv(b) for b in bits]).astype(np.float32) * 2 - 1
    assert np.array_equal(meteor.viterbi(code), bits)
    assert np.array_equal(meteor.conv_encode(bits[0]), conv(bits[0]))
    hard = code.copy()
    flip = rng.random(hard.shape) < 0.03
    hard[flip] *= -1
    assert np.array_equal(meteor.viterbi(hard)[:, :-10], bits[:, :-10])
    noisy = code + rng.normal(0, 1 / math.sqrt(2 * 10 ** 0.4), code.shape)     # Eb/N0 4 dB
    errs = np.count_nonzero(meteor.viterbi(noisy)[:, :-10] != bits[:, :-10])
    assert errs < 0.002 * bits.size


def test_sync_in_every_ambiguity():
    """Frames given to the decoder in each of the eight ways a QPSK demodulator can hand
    them over (four turns, mirrored or not), and starting on an odd soft symbol."""
    rng = np.random.default_rng(9)
    vc = [bytes([0x40, 0x40 | 63]) + i.to_bytes(3, "big") + bytes(5) + rng.bytes(882) for i in range(4)]
    soft = coded_bits(cadus(vc)).astype(np.float32) * 2 - 1
    pairs = soft.reshape(-1, 2)
    maps = [lambda a, b: (a, b), lambda a, b: (-b, a), lambda a, b: (-a, -b), lambda a, b: (b, -a),
            lambda a, b: (a, -b), lambda a, b: (b, a), lambda a, b: (-a, b), lambda a, b: (-b, -a)]
    for k, mp in enumerate(maps):
        a, b = mp(pairs[:, 0], pairs[:, 1])
        s = np.stack((a, b), axis=1).ravel()
        for lead in (100, 101):
            x = np.concatenate((rng.normal(0, 1, lead).astype(np.float32), s,
                                rng.normal(0, 1, 300).astype(np.float32)))
            dec = meteor.Decoder()
            for part in np.array_split(x, 7):
                dec.feed(part)
            dec.flush()
            assert dec.frames_ok >= 3, (k, lead, dec.status())
            assert dec.vcdu_counts.get(63, 0) >= 3


def test_block_codec():
    rng = np.random.default_rng(11)
    blocks = []
    for i in range(14):
        zz = np.zeros(64, np.int64)
        zz[0] = rng.integers(-60, 60)
        for j in rng.choice(np.arange(1, 64), 6 + i, replace=False):
            zz[j] = rng.integers(-12, 13)
        blocks.append(zz)
    blocks[3][1:] = 0                        # a block with nothing but DC
    blocks[5][40:] = 0
    blocks[5][63] = 3                        # long run of zeros (ZRL), coefficient in the last place
    blocks[5][17:40] = 0
    data = encode_blocks(blocks)
    zz, n = meteor.huffman_decode(data)
    assert n == 14
    assert np.array_equal(zz, np.array(blocks))
    for q in (30, 50, 80, 95):
        px = meteor.blocks_to_pixels(zz[:4], q)
        for b in range(4):
            want = reconstruct(blocks[b], q)
            assert np.abs(px[b].astype(int) - want.astype(int)).max() <= 1
    assert meteor.quant_table(50).tolist() == STD_Q
    assert meteor.ZIGZAG.tolist() == ZZ
    # A broken stream stops at the first code not in the tables, keeping what came before.
    zz2, n2 = meteor.huffman_decode(data[:len(data) // 2] + b"\xff" * 4)
    assert 0 < n2 < 14 and np.array_equal(zz2[:n2 - 1], np.array(blocks[:n2 - 1]))


def test_packets_to_picture_without_radio():
    """VCDUs straight into the decoder (no modulation): the picture comes back exactly as
    the encoder's own reconstruction of it."""
    pics = make_picture(2)
    pkts, expect = msumr_packets(pics, q=70)
    dec = meteor.Decoder()
    for v in vcdus(pkts):
        dec._vcdu(v)
    good, total, worst = matched(dec, expect)
    assert good == total and worst >= 45
    for c in (1, 2, 3):
        assert psnr(dec.channels()[63 + c], pics[c]) > 28
    img = dec.image()
    assert img.shape == (16, 1568, 3)
    assert dec.image(r=3, g=3, b=3).shape == (16, 1568, 3)
    # Channel 2's first line lost (and channel 1's first packet): every channel still lands on
    # its own line, going by the packet counter they all share.
    kept = [p for p in pkts if not (p[1] == 65 and p[3] < 29) and p[3] != 0]
    dec = meteor.Decoder()
    for v in vcdus(kept):
        dec._vcdu(v)
    ch = dec.channels()
    def close(a, b):                         # rounding in the two inverse DCTs may differ by one
        return np.abs(a.astype(int) - b.astype(int)).max() <= 1

    assert not ch[65][:8].any() and close(ch[65][8:], expect[2][8:])
    assert not ch[64][:8, :112].any() and close(ch[64][:, 112:], expect[1][:, 112:])
    assert close(ch[66], expect[3])


# ---- whole chain --------------------------------------------------------------------------------
def run_chain(sig, rate, chunk=1 << 18, **kw):
    demod = meteor.Demodulator(rate, **kw)
    dec = meteor.Decoder(nrzm=True)
    t0 = time.perf_counter()
    t_dem = 0.0
    for i in range(0, len(sig), chunk):
        a = time.perf_counter()
        soft = demod.feed(sig[i:i + chunk])
        t_dem += time.perf_counter() - a
        dec.feed(soft)
    dec.flush()
    total = time.perf_counter() - t0
    return demod, dec, t_dem, total


def test_whole_chain_1msps_noise_doppler_clock():
    sig, pics, expect, n_image = make_test_signal(rows=4, rate=1_000_000, ebn0=4.5, offset=3000.0,
                                                  drift=40.0, ppm=100.0, timing=0.37, phase=2.2)
    demod, dec, t_dem, total = run_chain(sig, 1_000_000)
    secs = len(sig) / 1e6
    print(f"\n1 MS/s, {secs:.1f} s of signal: demodulator {len(sig) / t_dem:,.0f} samples/s, "
          f"whole chain {len(sig) / total:,.0f} samples/s (real time needs 1,000,000); "
          f"{dec.status()}; offset {demod.offset_hz:.0f} Hz, clock {demod.clock_ppm:.0f} ppm")
    good, rows, worst = matched(dec, expect)
    assert dec.frames_ok >= 0.8 * n_image, dec.status()
    assert good >= 0.9 * rows, (good, rows)
    assert worst > 40                        # identical to the encoder's own reconstruction, near enough
    assert abs(demod.clock_ppm + 100) < 15 or abs(demod.clock_ppm - 100) < 15


def test_recording_240k_with_retuning_steps(tmp_path):
    steps = [(0.8, 250.0), (1.6, -250.0), (2.4, 250.0)]
    sig, pics, expect, n_image = make_test_signal(rows=4, rate=240_000, ebn0=5.0, offset=-400.0,
                                                  steps=steps, ppm=-30.0, timing=0.81, phase=-0.7, seed=3)
    path = tmp_path / "pass.cf32"
    sig.astype("<c8").tofile(path)
    seen = []
    t0 = time.perf_counter()
    dec = meteor.decode_file(str(path), 240_000, progress=seen.append, chunk=1 << 17)
    took = time.perf_counter() - t0
    print(f"\n240 kS/s, {len(sig) / 240e3:.1f} s of signal decoded at {len(sig) / took:,.0f} samples/s: "
          f"{dec.status()}")
    assert seen and seen[-1] == pytest.approx(1.0) and seen == sorted(seen)
    assert dec.frames_ok >= 0.7 * n_image, dec.status()
    good, rows, worst = matched(dec, expect)
    assert good >= 0.75 * rows and worst > 40, (good, rows, worst)
    img, status = meteor.picture_from_recording(str(path), 240_000)
    assert img is not None and img.dtype == np.uint8 and img.ndim == 3 and img.shape[1:] == (1568, 3)
    assert img.shape[0] >= 8
    assert status.startswith(f"{img.shape[0]:,} lines from channels 1, 2, 3; ") and "frames good" in status


def test_picture_from_recording_single_channel_and_nothing(tmp_path):
    sig, pics, expect, n_image = make_test_signal(rows=2, rate=240_000, channels=(4,), ebn0=7.0, seed=4)
    path = tmp_path / "ir.cf32"
    sig.tofile(path)
    img, status = meteor.picture_from_recording(str(path), 240_000)
    assert img is not None and img.ndim == 2 and img.shape[1] == 1568 and img.shape[0] >= 8
    assert "from channel 4;" in status
    noise = (np.random.default_rng(1).normal(0, 1, (240_000, 2)) @ np.array([1, 1j])).astype(np.complex64)
    path2 = tmp_path / "empty.cf32"
    noise.tofile(path2)
    img, status = meteor.picture_from_recording(str(path2), 240_000)
    assert img is None and status == "No Meteor signal was found in the recording."
    img, status = meteor.picture_from_recording(str(tmp_path / "missing.cf32"), 240_000)
    assert img is None and "could not be read" in status


def test_qpsk_mode_288k():
    pics = make_picture(1)
    pkts, expect = msumr_packets(pics)
    frames = cadus(vcdus(pkts))
    sig = modulate(coded_bits(frames, nrzm=False), 288_000, oqpsk=False, ebn0=6.0, offset=-1500.0, ppm=50.0)
    demod = meteor.Demodulator(288_000, oqpsk=False)
    dec = meteor.Decoder(nrzm=False)
    dec.feed(demod.feed(sig))
    dec.flush()
    good, rows, worst = matched(dec, expect)
    assert good == rows and worst > 40, dec.status()


def test_speed_of_each_stage():
    """Not a pass/fail test beyond "it runs": prints how fast each stage is here."""
    sig, pics, expect, n_image = make_test_signal(rows=1, rate=1_000_000, ebn0=8.0)
    sig = sig[:1_000_000]
    rs = meteor._Resampler(1_000_000, meteor.WORK_RATE)
    t = time.perf_counter()
    x = rs.feed(sig)
    t_rs = time.perf_counter() - t
    demod = meteor.Demodulator(1_000_000)
    t = time.perf_counter()
    soft = demod.feed(sig)
    t_dem = time.perf_counter() - t
    rng = np.random.default_rng(2)
    frames = rng.normal(0, 1, (16, 2 * (8192 + 96))).astype(np.float32)
    t = time.perf_counter()
    meteor.viterbi(frames)
    t_vit = time.perf_counter() - t
    rsc = meteor.ReedSolomon()
    cws = np.stack([rsc.encode(rng.integers(0, 256, 223, dtype=np.uint8)) for _ in range(36)])
    cws[:, :10] ^= 1
    t = time.perf_counter()
    rsc.decode_many(cws)
    t_rsc = time.perf_counter() - t
    per_s = meteor.SYMBOL_RATE * 2 / meteor.FRAME_SOFT       # frames a second on the air (8.8)
    print(f"\nresampler 1 MS/s -> 288 kS/s: {len(sig) / t_rs:,.0f} samples/s; "
          f"demodulator: {len(sig) / t_dem:,.0f} samples/s ({len(soft) // 2:,} symbols); "
          f"Viterbi, 16 frames at once: {16 / t_vit:.1f} frames/s (needed {per_s:.1f}); "
          f"Reed-Solomon, 10 errors each: {36 / 4 / t_rsc:.1f} frames/s")
    assert len(x) == pytest.approx(288_000, abs=10)
