"""Meteor-M LRPT: weather pictures from the Russian Meteor-M N2-3 and N2-4 satellites.

Each satellite sends what its MSU-MR scanner sees as it passes, on 137.9 MHz (137.1 MHz as
the backup), to anyone with an antenna: the LRPT downlink. Here a receiver's complex
samples, centred on the downlink with the Doppler shift roughly taken out, go in at one
end and the picture comes out of the other, entirely offline:

    Demodulator.feed(samples)  ->  soft symbols (two numbers a symbol, near +1 or -1)
    Decoder.feed(soft)         ->  frames, packets, image lines
    Decoder.image()            ->  the picture

or, for a recorded pass, decode_file(path, rate) and picture_from_recording(path, rate).

The downlink, as SatDump's "meteor_m2-x_lrpt" pipeline decodes it (the N2-3 and N2-4 72k
mode): offset QPSK at 72 000 symbols a second, root-raised-cosine pulses; a rate 1/2,
K = 7 convolutional code (the CCSDS one) over NRZ-M coded bits; 1024-byte frames that
start with the sync word 1ACFFC1D; the CCSDS pseudo-random sequence over the rest;
Reed-Solomon (255,223) interleaved four ways; virtual channel 5 carrying CCSDS packets;
MSU-MR packets with APIDs 64 to 69 (channels 1 to 6), 14 blocks of 8 x 8 pixels each,
compressed like baseline JPEG with the standard tables and a quality factor in the packet.
The older QPSK mode (Meteor-M N2) can be asked for with oqpsk=False, nrzm=False.

Receive only. Nothing here has met a real satellite: it is tested against an encoder of
its own (tests/test_meteor.py), written from the same descriptions.
"""

from __future__ import annotations

import cmath
import math

import numpy as np

SYMBOL_RATE = 72_000            # symbols a second
ALPHA = 0.6                     # roll-off of the root-raised-cosine pulse (SatDump uses 0.5; both work)
SPS = 4                         # samples a symbol worked at inside the demodulator
WORK_RATE = SYMBOL_RATE * SPS   # 288 000 samples a second
RATES = (240_000, 288_000, 1_000_000)   # receiver rates tested (any rate above about 160k should do)

ASM = 0x1ACFFC1D                # the sync word at the start of every frame
CADU = 1024                     # bytes in a frame, sync word included
CADU_BITS = CADU * 8
FRAME_SOFT = CADU_BITS * 2      # soft symbols a frame takes on the air (rate 1/2 code)
RS_N, RS_K, RS_DEPTH = 255, 223, 4
VCDU_LEN = RS_K * RS_DEPTH      # 892 bytes of a frame left once the parity is taken off
VCDU_DATA = 882                 # of which packet data (after 6 header, 2 insert zone, 2 M_PDU header)
IMAGE_VCID = 5                  # the virtual channel MSU-MR is sent on
APIDS = tuple(range(64, 70))    # MSU-MR channels 1 to 6
WIDTH = 1568                    # pixels in a line of every channel
MCU_PER_PACKET = 14             # 8 x 8 blocks in one packet: 112 pixels of 8 lines
PACKETS_PER_LINE = 43           # packet counts a line takes: 14 for each of 3 channels and 1 telemetry
MAX_LINES = 2000                # block rows (8 lines each) kept: more than a whole pass

_PRE = 48                       # bits decoded before a frame (for the decoder to settle, and NRZ-M)
_POST = 48                      # and after it
_BATCH = 48                     # frames put through the Viterbi decoder at once
_SYNC_ON = 0.6                  # normalised sync correlation that counts as a sync word heard
_SYNC_KEEP = 0.45               # weaker than this at the expected place counts as a miss
_MISSES = 4                     # frames missed in a row before the sync is searched for afresh


# ---- small signal tools --------------------------------------------------------------------
def rrc_taps(alpha: float = ALPHA, sps: int = SPS, span: int = 8) -> np.ndarray:
    """Root-raised-cosine pulse, `span` symbols long, unit energy."""
    t = (np.arange(span * sps + 1) - span * sps / 2) / sps
    h = np.empty_like(t)
    for i, x in enumerate(t):
        if abs(x) < 1e-9:
            h[i] = 1 - alpha + 4 * alpha / math.pi
        elif abs(abs(x) - 1 / (4 * alpha)) < 1e-9:
            h[i] = alpha / math.sqrt(2) * ((1 + 2 / math.pi) * math.sin(math.pi / (4 * alpha))
                                           + (1 - 2 / math.pi) * math.cos(math.pi / (4 * alpha)))
        else:
            h[i] = ((math.sin(math.pi * x * (1 - alpha))
                     + 4 * alpha * x * math.cos(math.pi * x * (1 + alpha)))
                    / (math.pi * x * (1 - (4 * alpha * x) ** 2)))
    return h / math.sqrt(np.sum(h * h))


def _cubic(buf: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """Values of `buf` at fractional positions (cubic Lagrange through four samples)."""
    i = np.floor(pos).astype(np.int64)
    mu = (pos - i).astype(np.float32)
    x0, x1, x2, x3 = buf[i - 1], buf[i], buf[i + 1], buf[i + 2]
    c0 = -mu * (mu - 1) * (mu - 2) / 6
    c1 = (mu + 1) * (mu - 1) * (mu - 2) / 2
    c2 = -(mu + 1) * mu * (mu - 2) / 2
    c3 = (mu + 1) * mu * (mu - 1) / 6
    return x0 * c0 + x1 * c1 + x2 * c2 + x3 * c3


class _Resampler:
    """Any input rate to the working rate. A short low-pass first when there is more than
    the working rate (it only has to keep the 115 kHz of the signal and stop what would
    fold onto it), then cubic interpolation. `ratio` (input samples an output sample) is
    trimmed by the demodulator to follow the satellite's symbol clock."""

    def __init__(self, rate: float, out_rate: float):
        self.ratio = rate / out_rate
        self.nominal = self.ratio
        if rate > out_rate * 1.05:
            stop = out_rate - 62_000
            ntaps = int(5.5 * rate / (stop - 62_000)) | 1
            n = np.arange(ntaps) - (ntaps - 1) / 2
            h = np.sinc((62_000 + stop) / rate * n) * np.blackman(ntaps)
            self.taps = (h / h.sum()).astype(np.complex64)
        else:
            self.taps = None
        self._tail = np.zeros(0 if self.taps is None else len(self.taps) - 1, np.complex64)
        self._buf = np.zeros(1, np.complex64)     # one sample before the first, for the interpolator
        self._pos = 1.0                           # where the next output falls in _buf

    def feed(self, x: np.ndarray) -> np.ndarray:
        if self.taps is not None:
            ext = np.concatenate((self._tail, x))
            self._tail = ext[len(ext) - len(self._tail):] if len(self._tail) else self._tail
            x = np.convolve(ext, self.taps, "valid").astype(np.complex64) if len(ext) >= len(self.taps) \
                else np.zeros(0, np.complex64)
        buf = np.concatenate((self._buf, x))
        n = int(math.floor((len(buf) - 3 - self._pos) / self.ratio)) + 1
        if n <= 0:
            self._buf = buf
            return np.zeros(0, np.complex64)
        pos = self._pos + np.arange(n) * self.ratio
        out = _cubic(buf, pos).astype(np.complex64)
        nxt = self._pos + n * self.ratio
        keep = int(math.floor(nxt)) - 1
        self._buf = buf[keep:]
        self._pos = nxt - keep
        return out


# ---- demodulator ---------------------------------------------------------------------------
class Demodulator:
    """Complex samples at `rate` -> soft symbols, I and Q of each symbol in turn, scaled so
    a clean symbol is near +1 or -1 (float32).

    The chain: resample to four samples a symbol, matched (root-raised-cosine) filter, then
    symbol timing worked out ahead of the symbols from a whole stretch of signal at once
    (the strength and phase of the symbol-rate line that squaring the signal makes, which
    a frequency offset does not disturb), the symbol clock followed by trimming the
    resampler, an AGC, and a Costas loop for the carrier, helped by a frequency estimate
    from an FFT whenever the loop is far off (a retuned receiver, say). The Costas loop
    is the only part done a symbol at a time in Python."""

    def __init__(self, rate: float, oqpsk: bool = True, symbol_rate: float = SYMBOL_RATE,
                 alpha: float = ALPHA, loop_bw: float = 0.008, timing_span: int = 1024):
        self.rate = float(rate)
        self.oqpsk = oqpsk
        self.symbol_rate = float(symbol_rate)
        self._rs = _Resampler(self.rate, self.symbol_rate * SPS)
        self._rrc = rrc_taps(alpha, SPS).astype(np.complex64)
        self._mf_tail = np.zeros(len(self._rrc) - 1, np.complex64)
        self._buf = np.zeros(0, np.complex64)   # matched-filter output; _buf[0] is sample _b0
        self._b0 = 0
        self._ph = np.zeros(0, np.complex64)    # timing phasor of each group of four samples from _p0
        self._p0 = 0
        self._k = 0                             # next group whose symbol is to be sent out
        self._half = timing_span // 2
        self._tau = None                        # timing phase of the last symbol (unwrapped)
        self._tau_hist: list[tuple[int, float]] = []
        self._power = None
        zeta = 0.707
        theta = loop_bw / (zeta + 1 / (4 * zeta))
        d = 1 + 2 * zeta * theta + theta * theta
        self._ka, self._kb = 4 * zeta * theta / d / 2, 4 * theta * theta / d / 2
        self._phase = 0.0
        self._freq = 0.0                        # radians a symbol
        self._pb = np.zeros(0, np.complex64)    # (OQPSK) the second timing phasor, beside _ph
        self._zacc = 0.0
        self._fft_n = 8192                      # matched-filter samples looked at for the frequency
        self._aid_buf: list[np.ndarray] = []
        self.symbols = 0

    @property
    def offset_hz(self) -> float:
        """The carrier offset the loop is following."""
        return self._freq * self.symbol_rate / (2 * math.pi)

    @property
    def clock_ppm(self) -> float:
        """How far the satellite's symbol clock (and the receiver's) is from the nominal one."""
        return (self._rs.nominal / self._rs.ratio - 1) * 1e6

    def feed(self, iq: np.ndarray) -> np.ndarray:
        iq = np.asarray(iq, np.complex64).ravel()
        # In pieces of about 30 ms, so that what the carrier loop learns (a retuned receiver,
        # say) reaches the timing estimate quickly.
        step = max(4096, int(self.rate * 0.03))
        out = [self._feed(iq[i:i + step]) for i in range(0, len(iq), step)]
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _feed(self, iq: np.ndarray) -> np.ndarray:
        x = self._rs.feed(iq)
        if not len(x):
            return np.zeros(0, np.float32)
        ext = np.concatenate((self._mf_tail, x))
        self._mf_tail = ext[len(ext) - len(self._mf_tail):]
        mf = np.convolve(ext, self._rrc, "valid").astype(np.complex64)
        self._buf = np.concatenate((self._buf, mf))
        self._aid_buf.append(mf)
        if sum(len(a) for a in self._aid_buf) >= self._fft_n:
            self._aid(np.concatenate(self._aid_buf))
            self._aid_buf = []
        self._timing_phasors()
        u, v = self._sample()
        if u is None:
            return np.zeros(0, np.float32)
        u, v = self._agc(u, v)
        return self._costas(u, v)

    def _timing_phasors(self) -> None:
        end = self._b0 + len(self._buf)
        first = self._p0 + len(self._ph)
        last = end // 4
        if last <= first:
            return
        s = self._buf[first * 4 - self._b0: last * 4 - self._b0].reshape(-1, 4)
        w = np.array([1, -1j, -1, 1j], np.complex64)
        if self.oqpsk:
            # Squared, the signal's I^2 - Q^2 part has lines at the symbol rate either side
            # of twice the carrier: their two phases give the timing (modulo half a symbol).
            # Each is turned back by twice the carrier the loop follows and averaged on its
            # own: multiplied symbol by symbol they would mostly measure the signal's own
            # roughness instead.
            z = s * s
            a = z @ w
            b = z @ np.conj(w)
            step = 2 * self._freq
            rot = np.exp(-1j * (self._zacc + step * np.arange(len(a)))).astype(np.complex64)
            self._zacc = (self._zacc + step * len(a)) % (2 * math.pi)
            self._pb = np.concatenate((self._pb, (b * rot).astype(np.complex64)))
            p = a * rot
        else:
            p = (np.abs(s) ** 2) @ w
        self._ph = np.concatenate((self._ph, p.astype(np.complex64)))

    def _sample(self):
        h = self._half
        end = self._b0 + len(self._buf)
        k_end = self._p0 + len(self._ph) - h
        k0 = self._k
        if k_end - k0 < 16:
            return None, None
        lo = max(k0 - h, self._p0)
        hi = k_end + h
        c = np.concatenate(([0], np.cumsum(self._ph[lo - self._p0: hi - self._p0])))
        ks = np.arange(k0, k_end)
        a = np.clip(ks - h, lo, hi) - lo
        b = np.clip(ks + h, lo, hi) - lo
        if self.oqpsk:
            cb = np.concatenate(([0], np.cumsum(self._pb[lo - self._p0: hi - self._p0])))
            arg = np.angle((cb[b] - cb[a]) * np.conj(c[b] - c[a]))
        else:
            arg = np.angle(c[b] - c[a])
        prev = arg[0] if self._tau is None else self._tau
        arg = np.unwrap(np.concatenate(([prev], arg)))[1:]
        if self.oqpsk:
            tau = arg / math.pi             # samples, known modulo 2 (half a symbol)
        else:
            tau = -arg * 2 / math.pi        # samples, modulo 4
        pos = ks * 4.0 + tau - self._b0
        ok = (pos >= 2) & (pos + (2 if self.oqpsk else 0) < len(self._buf) - 3)
        n = int(np.argmin(ok)) if not ok.all() else len(ok)
        if not ok[:n].any():
            if pos[0] < 2:                  # timing moved back before what is kept: skip ahead
                self._k += 1
            return None, None
        start = int(np.argmax(ok))
        pos, arg, ks = pos[start:n], arg[start:n], ks[start:n]
        self._tau = float(arg[-1])
        self._k = int(ks[-1]) + 1
        u = _cubic(self._buf, pos)
        v = _cubic(self._buf, pos + 2) if self.oqpsk else u
        self._clock(ks, (arg / math.pi) if self.oqpsk else (-arg * 2 / math.pi))
        keep = min(int(pos[-1]) - 16, (self._k - h - 2) * 4 - self._b0)
        if keep > 0:
            self._buf = self._buf[keep:]
            self._b0 += keep
        drop = self._k - h - 2 - self._p0
        if drop > 0:
            self._ph = self._ph[drop:]
            self._pb = self._pb[drop:]
            self._p0 += drop
        return u.astype(np.complex64), v.astype(np.complex64)

    def _clock(self, ks: np.ndarray, tau: np.ndarray) -> None:
        """Trim the resampler so the timing phase stops drifting: that is the symbol clock
        followed (100 ppm or more, and the Doppler shift of the clock, are nothing to it)."""
        self._tau_hist += list(zip(ks[::16].tolist(), tau[::16].tolist()))
        if self._tau_hist[-1][0] - self._tau_hist[0][0] < 8000:
            return
        k, t = np.array(self._tau_hist).T
        slope = np.polyfit(k, t, 1)[0] / 4.0          # samples of drift a sample
        self._rs.ratio *= 1 + 0.6 * slope
        self._tau_hist = []

    def _agc(self, u: np.ndarray, v: np.ndarray):
        p = float(np.mean(np.abs(u) ** 2 + np.abs(v) ** 2)) / 2 + 1e-20
        self._power = p if self._power is None else self._power + min(1.0, len(u) / 20000) * (p - self._power)
        g = np.float32(1 / math.sqrt(self._power) * (1.0 if self.oqpsk else math.sqrt(2)))
        return u * g, v * g

    def _aid(self, y: np.ndarray) -> None:
        """Frequency from an FFT of the matched filter's output to the fourth power (which
        strips QPSK and offset QPSK alike down to a line at four times the carrier), with
        the loop's own frequency taken out first; acted on only when the loop is far off."""
        y = y[-self._fft_n:]
        c = y.astype(np.complex128) ** 4 * np.exp(-1j * self._freq * np.arange(len(y)))
        spec = np.abs(np.fft.fft(c, 2 * len(c)))
        i = int(np.argmax(spec))
        if spec[i] < 12 * np.mean(spec):
            return
        a, b, g = spec[i - 1], spec[i], spec[(i + 1) % len(spec)]
        frac = 0.5 * (a - g) / (a - 2 * b + g) if (a - 2 * b + g) else 0.0
        f = (((i + frac) / len(spec) + 0.5) % 1.0 - 0.5) * 2 * math.pi       # radians a sample, x 4
        if abs(f) * self.symbol_rate / (2 * math.pi) > 120:
            self._freq += f

    def _costas(self, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        ph, fr, ka, kb = self._phase, self._freq, self._ka, self._kb
        out = np.empty(2 * len(u), np.float32)
        oq = self.oqpsk
        ul, vl = u.tolist(), v.tolist()
        res = [0.0] * (2 * len(ul))
        exp = cmath.exp
        for i in range(len(ul)):
            r = exp(-1j * ph)
            a = ul[i] * r
            ar, ai = a.real, a.imag
            if oq:
                b = vl[i] * r
                br, bi = b.real, b.imag
                err = (ai if ar > 0 else -ai) - (br if bi > 0 else -br)
                res[2 * i] = ar
                res[2 * i + 1] = bi
            else:
                err = (ai if ar > 0 else -ai) - (ar if ai > 0 else -ar)
                res[2 * i] = ar
                res[2 * i + 1] = ai
            if err > 2.0:
                err = 2.0
            elif err < -2.0:
                err = -2.0
            fr += kb * err
            ph += fr + ka * err
        self._phase = math.fmod(ph, 2 * math.pi)
        self._freq = fr
        out[:] = res
        self.symbols += len(ul)
        return out


# ---- convolutional code -------------------------------------------------------------------
G1, G2 = 0x4F, 0x6D             # CCSDS 171 and 133 (octal), with the newest bit as bit 0


def _parity(x: int) -> int:
    return bin(x).count("1") & 1


def conv_encode(bits, state: int = 0) -> np.ndarray:
    """Rate 1/2, K = 7: two output bits (G1 then G2) for every input bit. No inversion of
    G2: an inverted G2 is one of the phase ambiguities the sync search tries anyway."""
    out = np.empty(2 * len(bits), np.uint8)
    for i, b in enumerate(bits):
        state = ((state << 1) | int(b)) & 0x7F
        out[2 * i] = _parity(state & G1)
        out[2 * i + 1] = _parity(state & G2)
    return out


def _trellis():
    ns = np.arange(64)
    prev = np.stack(((ns >> 1), (ns >> 1) | 32))            # the two states each state is reached from
    e1 = np.zeros((2, 64), np.float32)
    e2 = np.zeros((2, 64), np.float32)
    for x in range(2):
        for s in range(64):
            r = s | (x << 6)
            e1[x, s] = 1.0 if _parity(r & G1) else -1.0
            e2[x, s] = 1.0 if _parity(r & G2) else -1.0
    return prev, e1, e2


_PREV, _E1, _E2 = _trellis()


def viterbi(soft: np.ndarray) -> np.ndarray:
    """Soft symbols (frames x 2n, positive meaning 1, zero meaning not known) -> bits
    (frames x n). All frames go through the trellis side by side, so one Python step
    serves them all."""
    soft = np.atleast_2d(np.asarray(soft, np.float32))
    f, n2 = soft.shape
    n = n2 // 2
    y1 = soft[:, 0::2]
    y2 = soft[:, 1::2]
    p0, p1 = _PREV[0], _PREV[1]
    e10, e11, e20, e21 = _E1[0], _E1[1], _E2[0], _E2[1]
    pm = np.zeros((f, 64), np.float32)
    dec = np.empty((n, f, 64), np.bool_)
    for t in range(n):
        a = y1[:, t:t + 1]
        b = y2[:, t:t + 1]
        m0 = pm[:, p0] + (a * e10 + b * e20)
        m1 = pm[:, p1] + (a * e11 + b * e21)
        d = m1 > m0
        dec[t] = d
        pm = np.where(d, m1, m0)
        if t & 255 == 255:
            pm -= pm.max(axis=1, keepdims=True)
    state = np.argmax(pm, axis=1)
    rows = np.arange(f)
    bits = np.empty((f, n), np.uint8)
    for t in range(n - 1, -1, -1):
        bits[:, t] = state & 1
        state = (state >> 1) | (dec[t, rows, state].astype(np.int64) << 5)
    return bits


# ---- pseudo-random sequence, Reed-Solomon -------------------------------------------------------
def pn_sequence(n: int = 255) -> np.ndarray:
    """CCSDS pseudo-random sequence, h(x) = x^8 + x^7 + x^5 + x^3 + 1, all ones to start:
    FF 48 0E C0 9A ..., repeating every 255 bytes."""
    a = [1] * 8
    while len(a) < 255 * 8:
        k = len(a) - 8
        a.append(a[k + 7] ^ a[k + 5] ^ a[k + 3] ^ a[k])
    seq = np.packbits(np.array(a, np.uint8))
    return np.resize(seq, n)


_PN = pn_sequence(CADU - 4)


def derandomise(data: np.ndarray) -> np.ndarray:
    """The 1020 bytes after the sync word, with the sequence taken off (or put on)."""
    return np.bitwise_xor(np.asarray(data, np.uint8), _PN[:len(data)])


class ReedSolomon:
    """The CCSDS (255,223) code: field polynomial x^8+x^7+x^2+x+1, generator roots
    alpha^(11 j) for j = 112 to 143, corrects 16 wrong bytes in 255. dual=True works in
    Berlekamp's dual basis, as CCSDS 131.0-B lays down; SatDump decodes Meteor LRPT without
    it, so that is the default here."""

    FCR, PRIM, NROOTS = 112, 11, 32

    def __init__(self, dual: bool = False):
        self.dual = dual
        exp = [0] * 255
        x = 1
        for i in range(255):
            exp[i] = x
            x <<= 1
            if x & 0x100:
                x ^= 0x187
        # Work with beta = alpha^11 as the base of the logarithms: the generator's roots are
        # then consecutive powers of it.
        bexp = np.array([exp[(self.PRIM * i) % 255] for i in range(255)], np.int64)
        blog = np.zeros(256, np.int64)
        blog[bexp] = np.arange(255)
        self.exp = np.concatenate((bexp, bexp))
        self.log = blog
        g = [1]
        for j in range(self.NROOTS):
            root = int(bexp[(self.FCR + j) % 255])
            g = [a ^ self._mul(b, root) for a, b in zip(g + [0], [0] + g)]
        self.gen = g[::-1]                  # highest power first, g[0] = 1
        e = np.outer(self.FCR + np.arange(self.NROOTS), 254 - np.arange(RS_N)) % 255
        self._synexp = e
        tal = [0x8D, 0xEF, 0xEC, 0x86, 0xFA, 0x99, 0xAF, 0x7B]
        to_dual = np.zeros(256, np.uint8)
        for i in range(256):
            t = 0
            for k in range(8):
                if i & (1 << k):
                    t ^= tal[7 - k]
            to_dual[i] = t
        from_dual = np.zeros(256, np.uint8)
        from_dual[to_dual] = np.arange(256, dtype=np.uint8)
        self.to_dual, self.from_dual = to_dual, from_dual

    def _mul(self, a: int, b: int) -> int:
        if a == 0 or b == 0:
            return 0
        return int(self.exp[self.log[a] + self.log[b]])

    def _inv(self, a: int) -> int:
        return int(self.exp[(255 - self.log[a]) % 255])

    def encode(self, data) -> np.ndarray:
        """223 data bytes -> the 255-byte codeword (data, then 32 parity bytes)."""
        d = np.asarray(data, np.uint8)
        c = self.from_dual[d] if self.dual else d
        par = [0] * self.NROOTS
        gen = self.gen[1:]
        for byte in c.tolist():
            fb = byte ^ par[0]
            par = par[1:] + [0]
            if fb:
                lf = self.log[fb]
                par = [p ^ (int(self.exp[lf + self.log[gc]]) if gc else 0) for p, gc in zip(par, gen)]
        par = np.array(par, np.uint8)
        return np.concatenate((d, self.to_dual[par] if self.dual else par))

    def syndromes(self, cw: np.ndarray) -> np.ndarray:
        """Codewords (n x 255) -> syndromes (n x 32); all zero for a codeword without error."""
        cw = np.atleast_2d(cw)
        lc = self.log[cw]
        terms = np.where(cw[:, None, :] != 0, self.exp[(lc[:, None, :] + self._synexp[None]) % 255], 0)
        return np.bitwise_xor.reduce(terms, axis=2)

    def decode(self, cw) -> tuple[np.ndarray, int]:
        """One 255-byte codeword -> (corrected codeword, bytes corrected), or -1 for
        "too many errors to put right" (the codeword then comes back as it was)."""
        out, n = self.decode_many(np.asarray(cw, np.uint8)[None])
        return out[0], int(n[0])

    def decode_many(self, cws: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        cws = np.array(cws, np.uint8)
        conv = self.from_dual[cws] if self.dual else cws.copy()
        syn = self.syndromes(conv.astype(np.int64))
        fixed = np.zeros(len(cws), np.int64)
        for i in np.nonzero(syn.any(axis=1))[0]:
            res = self._correct(conv[i], syn[i].tolist())
            if res is None:
                fixed[i] = -1
            else:
                conv[i], fixed[i] = res
        out = self.to_dual[conv] if self.dual else conv
        out[fixed < 0] = cws[fixed < 0]
        return out, fixed

    def _correct(self, c: np.ndarray, s: list[int]):
        mul, inv = self._mul, self._inv
        lam, b, L, m, bb = [1], [1], 0, 1, 1         # Berlekamp-Massey
        for n in range(self.NROOTS):
            d = s[n]
            for i in range(1, L + 1):
                if i < len(lam):
                    d ^= mul(lam[i], s[n - i])
            if d == 0:
                m += 1
                continue
            coef = mul(d, inv(bb))
            t = lam[:]
            shifted = [0] * m + [mul(coef, x) for x in b]
            lam = [x ^ y for x, y in zip(lam + [0] * (len(shifted) - len(lam)),
                                         shifted + [0] * (len(lam) - len(shifted)))]
            if 2 * L <= n:
                L, b, bb, m = n + 1 - L, t, d, 1
            else:
                m += 1
        while len(lam) > 1 and lam[-1] == 0:
            lam.pop()
        if len(lam) - 1 != L or L > self.NROOTS // 2:
            return None
        # Chien search: position i (0 = first byte sent) is wrong if lambda(beta^(i+1)) = 0.
        e = np.arange(RS_N)
        val = np.zeros(RS_N, np.int64)
        for k, lk in enumerate(lam):
            if lk:
                val ^= self.exp[(self.log[lk] + k * (e + 1)) % 255]
        where = np.nonzero(val == 0)[0]
        if len(where) != L:
            return None
        omega = [0] * self.NROOTS
        for i, si in enumerate(s):
            if si:
                for j, lj in enumerate(lam):
                    if i + j < self.NROOTS and lj:
                        omega[i + j] ^= mul(si, lj)
        c = c.copy()
        for pos in where.tolist():
            xinv_log = (pos + 1) % 255                      # log of X^-1, X = beta^(254 - pos)
            num = 0
            for j, oj in enumerate(omega):
                if oj:
                    num ^= int(self.exp[(self.log[oj] + j * xinv_log) % 255])
            den = 0
            for j in range(1, len(lam), 2):
                if lam[j]:
                    den ^= int(self.exp[(self.log[lam[j]] + (j - 1) * xinv_log) % 255])
            if den == 0:
                return None
            xlog = (254 - pos) % 255
            mag = mul(num, inv(den))
            if mag:
                mag = int(self.exp[(self.log[mag] + (1 - self.FCR) * xlog) % 255])
            c[pos] ^= mag
        return c, L


# ---- MSU-MR image compression ---------------------------------------------------------------
QUANT = np.array([16, 11, 10, 16, 24, 40, 51, 61,
                  12, 12, 14, 19, 26, 58, 60, 55,
                  14, 13, 16, 24, 40, 57, 69, 56,
                  14, 17, 22, 29, 51, 87, 80, 62,
                  18, 22, 37, 56, 68, 109, 103, 77,
                  24, 35, 55, 64, 81, 104, 113, 92,
                  49, 64, 78, 87, 103, 121, 120, 101,
                  72, 92, 95, 98, 112, 100, 103, 99], np.int64)     # JPEG luminance table, row by row

ZIGZAG = np.array([0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
                   12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
                   35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
                   58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63], np.int64)

DC_BITS = [0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0]
DC_VALS = list(range(12))
AC_BITS = [0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D]
AC_VALS = ([0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61, 0x07,
            0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xA1, 0x08, 0x23, 0x42, 0xB1, 0xC1, 0x15, 0x52, 0xD1, 0xF0,
            0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0A, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x25, 0x26, 0x27, 0x28,
            0x29, 0x2A, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3A]
           + [r * 16 + s for r in (4, 5, 6, 7, 8) for s in range(3, 11)]
           + [r * 16 + s for r in (9, 10, 11, 12, 13) for s in range(2, 11)]
           + [r * 16 + s for r in (14, 15) for s in range(1, 11)])     # JPEG Annex K.5, luminance


def quant_table(q: int) -> np.ndarray:
    """The quantiser for quality q (1 to 100), in natural order, as meteor_decode works it
    out: the JPEG table scaled by 5000/q below 50 and by 200 - 2q from 50 up."""
    ratio = 5000 // q if q < 50 else 200 - 2 * q
    return np.maximum(1, ((QUANT * ratio // 50) + 1) // 2)


def huffman_codes(bits: list[int], vals: list[int]) -> dict[int, tuple[int, int]]:
    """JPEG's canonical code construction: value -> (code, length)."""
    codes, code, k = {}, 0, 0
    for length in range(1, 17):
        for _ in range(bits[length - 1]):
            codes[vals[k]] = (code, length)
            code += 1
            k += 1
        code <<= 1
    return codes


def _lut(bits, vals) -> list[int]:
    """16-bit look-ahead -> length * 256 + value, or -1 where no code starts."""
    lut = [-1] * 65536
    for val, (code, length) in huffman_codes(bits, vals).items():
        lo = code << (16 - length)
        for w in range(lo, lo + (1 << (16 - length))):
            lut[w] = length * 256 + val
    return lut


_DC_LUT = _lut(DC_BITS, DC_VALS)
_AC_LUT = _lut(AC_BITS, AC_VALS)
_IDCT = np.array([[(math.sqrt(0.5) if u == 0 else 1.0) / 2 * math.cos((2 * x + 1) * u * math.pi / 16)
                   for x in range(8)] for u in range(8)])


def _extend(v: int, size: int) -> int:
    return v if v >= 1 << (size - 1) else v - (1 << size) + 1


def huffman_decode(data: bytes, blocks: int = MCU_PER_PACKET) -> tuple[np.ndarray, int]:
    """Compressed bytes -> (blocks x 64 quantised coefficients in zigzag order, blocks
    decoded). DC is predicted from the block before, starting from 0 in every packet.
    No byte stuffing or markers. Stops at the first code that is not in the tables."""
    raw = np.unpackbits(np.frombuffer(bytes(data), np.uint8))
    nbits = len(raw)
    raw = np.concatenate((raw, np.ones(32, np.uint8))).astype(np.int64)
    weights = 1 << np.arange(15, -1, -1)
    win = np.lib.stride_tricks.sliding_window_view(raw, 16)[:nbits + 1] @ weights
    win = win.tolist()
    dclut, aclut = _DC_LUT, _AC_LUT
    out = np.zeros((blocks, 64), np.int64)
    pos, dc = 0, 0
    for m in range(blocks):
        if pos >= nbits:
            return out, m
        e = dclut[win[pos]]
        if e < 0:
            return out, m
        pos += e >> 8
        cat = e & 255
        if cat:
            if pos > nbits:
                return out, m
            dc += _extend(win[pos] >> (16 - cat), cat)
            pos += cat
        row = [0] * 64
        row[0] = dc
        k = 1
        while k < 64:
            if pos > nbits:
                return out, m
            e = aclut[win[pos]]
            if e < 0:
                return out, m
            pos += e >> 8
            run, size = (e >> 4) & 15, e & 15
            if size == 0:
                if run == 15:
                    k += 16
                    continue
                break                       # end of block
            k += run
            if k > 63:
                return out, m
            row[k] = _extend(win[pos] >> (16 - size), size)
            pos += size
            k += 1
        if pos > nbits:
            return out, m
        out[m] = row
    return out, blocks


def blocks_to_pixels(zz: np.ndarray, q: int) -> np.ndarray:
    """Quantised coefficients (n x 64, zigzag order) -> n x 8 x 8 pixels."""
    nat = np.zeros_like(zz)
    nat[:, ZIGZAG] = zz
    f = (nat * quant_table(q)).reshape(-1, 8, 8).astype(np.float64)
    px = np.einsum("ux,nuv,vy->nxy", _IDCT, f, _IDCT) + 128
    return np.clip(np.rint(px), 0, 255).astype(np.uint8)


# ---- frames, packets, pictures ---------------------------------------------------------------
def _sync_patterns(nrzm: bool):
    """The sync word as it looks on the air after coding, from its seventh bit on (the
    first six coded pairs depend on the frame before), once for each of the four ways the
    pairs can be turned (the other four are these with every sign changed)."""
    a = np.array([(ASM >> (31 - i)) & 1 for i in range(32)], np.uint8)
    if nrzm:
        a = np.bitwise_xor.accumulate(a)
    enc = conv_encode(a).astype(np.float32) * 2 - 1
    g1, g2 = enc[12::2], enc[13::2]
    maps = [np.array([[1, 0], [0, 1]]), np.array([[0, -1], [1, 0]]),
            np.array([[1, 0], [0, -1]]), np.array([[0, 1], [1, 0]])]
    pats = []
    for mtx in maps:
        r = mtx @ np.stack((g1, g2))
        pats.append(np.ravel(r.T).astype(np.float32))
    return maps, pats


class Decoder:
    """Soft symbols -> frames -> packets -> pictures, one channel per MSU-MR APID.

    feed() returns (apid, block row) for every row of 8 lines that a packet added to.
    nrzm: the bits are NRZ-M coded before the convolutional code (N2-3, N2-4).
    dual: Reed-Solomon in the dual basis (see ReedSolomon)."""

    def __init__(self, nrzm: bool = True, dual: bool = False, packets_per_line: int = PACKETS_PER_LINE):
        self.nrzm = nrzm
        self.rs = ReedSolomon(dual)
        self.packets_per_line = packets_per_line
        self._maps, self._pats = _sync_patterns(nrzm)
        self._soft = np.zeros(0, np.float32)
        self._s0 = 0                    # stream index of _soft[0]
        self._next = None               # where the next frame should start, once locked
        self._search = 0                # while not locked: where the search for a sync word goes on from
        self._map = 0                   # which of the eight turns (0-3, +4 = signs changed)
        self._misses = 0
        self._queue: list[tuple[int, int]] = []
        self.frames_ok = 0
        self.frames_corrected = 0       # of frames_ok, those with at least one byte put right
        self.frames_bad = 0
        self.bytes_corrected = 0
        self.packets = 0
        self.vcdu_counts: dict[int, int] = {}
        self._demux: dict[int, _PacketJoiner] = {}
        self._seq_last = None
        self._seq_u = 0
        self._first: dict[int, int] = {}        # APID -> its place in the counter cycle
        self._base_row = None
        self._rows: dict[int, dict[int, np.ndarray]] = {}
        self._quality: dict[int, int] = {}

    # -- sync --
    @property
    def locked(self) -> bool:
        return self._next is not None

    def feed(self, soft: np.ndarray) -> list[tuple[int, int]]:
        self._soft = np.concatenate((self._soft, np.asarray(soft, np.float32)))
        self._find_frames()
        out = []
        while len(self._queue) >= _BATCH or (self._queue and self._ready(len(self._queue))):
            out += self._decode_batch(final=False)
        self._trim()
        return out

    def flush(self) -> list[tuple[int, int]]:
        """Decode what is left (the end of a recording)."""
        self._find_frames()
        out = []
        while self._queue:
            out += self._decode_batch(final=True)
        return out

    def _ready(self, n: int) -> bool:
        last = self._queue[n - 1][0]
        return last + FRAME_SOFT + 2 * _POST <= self._s0 + len(self._soft) and n >= 8

    def _corr_at(self, start: int) -> tuple[float, int]:
        """Best normalised sync correlation for a frame starting at stream index `start`."""
        i = start + 12 - self._s0
        seg = self._soft[i:i + 52]
        if len(seg) < 52:
            return 0.0, 0
        scale = float(np.mean(np.abs(seg))) * 52 + 1e-9
        c = [float(seg @ p) / scale for p in self._pats]
        k = int(np.argmax(np.abs(c)))
        return abs(c[k]), k + (4 if c[k] < 0 else 0)

    def _find_frames(self) -> None:
        end = self._s0 + len(self._soft)
        while True:
            if self._next is None:
                if not self._acquire():
                    return
                continue
            f = self._next
            if f + 64 + 3 > end:
                return
            best, where, mp = 0.0, f, self._map
            for d in (0, -1, 1, -2, 2, -3, 3):
                c, k = self._corr_at(f + d)
                if c > best + 0.02:
                    best, where, mp = c, f + d, k
            if best >= _SYNC_KEEP:
                self._misses = 0
                self._map = mp
                f = where
            else:
                self._misses += 1
                if self._misses > _MISSES:
                    self._next = None
                    self._misses = 0
                    self._search = f            # look again from here on, never further back
                    continue
            self._queue.append((f, self._map))
            self._next = f + FRAME_SOFT

    def _acquire(self) -> bool:
        """Look for two sync words a frame apart in what has arrived since _search."""
        off = max(0, self._search - self._s0)
        x = self._soft[off:]
        if len(x) < FRAME_SOFT + 64:
            return False
        scale = float(np.mean(np.abs(x))) * 52 + 1e-9
        corr = np.max(np.abs(np.stack([np.correlate(x, p, "valid") for p in self._pats])), axis=0) / scale
        n = len(corr) - FRAME_SOFT
        both = (corr[:n] > _SYNC_ON) & (corr[FRAME_SOFT:FRAME_SOFT + n] > _SYNC_ON)
        hits = np.nonzero(both)[0]
        if not len(hits):
            self._search = self._s0 + off + n
            return False
        hits = hits[hits < hits[0] + FRAME_SOFT]
        j = int(hits[np.argmax(corr[hits] + corr[hits + FRAME_SOFT])])
        start = self._s0 + off + j - 12
        _, k = self._corr_at(start)
        self._next, self._map, self._misses = start, k, 0
        return True

    def _trim(self) -> None:
        if self._queue:
            keep_from = self._queue[0][0]
        elif self._next is not None:
            keep_from = self._next
        else:
            keep_from = self._search - 64
        drop = keep_from - 2 * _PRE - self._s0
        if drop > 0:
            self._soft = self._soft[drop:]
            self._s0 += drop

    # -- frames --
    def _decode_batch(self, final: bool) -> list[tuple[int, int]]:
        batch, self._queue = self._queue[:_BATCH], self._queue[_BATCH:]
        n = len(batch)
        length = 2 * (_PRE + CADU_BITS + _POST)
        soft = np.zeros((n, length), np.float32)
        for r, (f, mp) in enumerate(batch):
            a = f - 2 * _PRE - self._s0
            lo, hi = max(a, 0), min(a + length, len(self._soft))
            lo += (lo - a) & 1                  # whole pairs only
            hi -= (hi - lo) & 1
            if hi > lo:
                seg = self._soft[lo:hi].reshape(-1, 2) @ self._maps[mp % 4]      # back to (G1, G2)
                if mp >= 4:
                    seg = -seg
                soft[r, lo - a: hi - a] = seg.ravel()
        bits = viterbi(soft)
        out = []
        for r in range(n):
            b = bits[r, _PRE - 1:_PRE + CADU_BITS]
            data = np.bitwise_xor(b[1:], b[:-1]) if self.nrzm else b[1:]
            out += self._frame(np.packbits(data))
        return out

    def _frame(self, cadu: np.ndarray) -> list[tuple[int, int]]:
        sync = int.from_bytes(cadu[:4].tobytes(), "big")
        if bin(sync ^ ASM).count("1") > 8:
            self.frames_bad += 1
            return []
        body = derandomise(cadu[4:])
        cws = body.reshape(RS_N, RS_DEPTH).T
        fixed_cws, fixed = self.rs.decode_many(cws)
        if (fixed < 0).any():
            self.frames_bad += 1
            return []
        self.frames_ok += 1
        if fixed.sum():
            self.frames_corrected += 1
            self.bytes_corrected += int(fixed.sum())
        vcdu = fixed_cws[:, :RS_K].T.ravel()
        return self._vcdu(vcdu.tobytes())

    def _vcdu(self, v: bytes) -> list[tuple[int, int]]:
        vcid = v[1] & 0x3F
        self.vcdu_counts[vcid] = self.vcdu_counts.get(vcid, 0) + 1
        if vcid == 63:                  # fill
            return []
        counter = int.from_bytes(v[2:5], "big")
        fhp = ((v[8] & 7) << 8) | v[9]
        joiner = self._demux.setdefault(vcid, _PacketJoiner())
        out = []
        for pkt in joiner.feed(counter, fhp, v[10:10 + VCDU_DATA]):
            out += self._packet(vcid, pkt)
        return out

    def _packet(self, vcid: int, p: bytes) -> list[tuple[int, int]]:
        self.packets += 1
        apid = ((p[0] & 7) << 8) | p[1]
        seq = ((p[2] & 0x3F) << 8) | p[3]
        if apid == 2047:
            return []
        if self._seq_last is None:
            self._seq_u = seq
        else:
            d = (seq - self._seq_last) % 16384
            if d > 8192:
                d -= 16384
            self._seq_u += d
        self._seq_last = seq
        if vcid != IMAGE_VCID or apid not in APIDS or len(p) < 6 + 14 + 1:
            return []
        pay = p[6:]
        mcun, qt, tables, q = pay[8], pay[9], pay[10], pay[13]
        if qt != 0 or tables != 0 or q == 0 or mcun % MCU_PER_PACKET or mcun >= WIDTH // 8:
            return []
        zz, nblk = huffman_decode(pay[14:])
        if nblk == 0:
            return []
        px = blocks_to_pixels(zz[:nblk], q)
        m = mcun // MCU_PER_PACKET
        # The packet counter runs on through every channel (14 packets each a line, then
        # telemetry), so the line is the counter divided by the packets a line, once each
        # channel's own place in that cycle is taken off (as SatDump does it).
        u = self._seq_u - m
        per = self.packets_per_line
        if apid not in self._first:
            self._first[apid] = u % per
        row = (u - self._first[apid]) // per
        if self._base_row is None:
            self._base_row = row
        if not -MAX_LINES < row - self._base_row < MAX_LINES:
            return []
        rows = self._rows.setdefault(apid, {})
        img = rows.get(row)
        if img is None:
            img = rows[row] = np.zeros((8, WIDTH), np.uint8)
        x = mcun * 8
        img[:, x:x + 8 * nblk] = px.transpose(1, 0, 2).reshape(8, 8 * nblk)
        self._quality[apid] = q
        return [(apid, row)]

    # -- results --
    def _row_range(self):
        rows = [r for d in self._rows.values() for r in d]
        return (min(rows), max(rows)) if rows else (0, -1)

    def channels(self) -> dict[int, np.ndarray]:
        """APID -> picture (lines x 1568, uint8), all channels over the same lines (a
        block row not received is black)."""
        lo, hi = self._row_range()
        out = {}
        for apid, rows in sorted(self._rows.items()):
            img = np.zeros(((hi - lo + 1) * 8, WIDTH), np.uint8)
            for r, block in rows.items():
                img[(r - lo) * 8:(r - lo + 1) * 8] = block
            out[apid] = img
        return out

    def lines(self) -> dict[int, int]:
        """APID -> lines received (8 for each block row)."""
        return {apid: 8 * len(rows) for apid, rows in sorted(self._rows.items())}

    def image(self, r: int | None = None, g: int | None = None, b: int | None = None) -> np.ndarray | None:
        """A colour composite of channels r, g, b (1 to 6, or APIDs 64 to 69), H x W x 3.
        With none named: channels 1, 2, 3 if all three came, otherwise the highest
        channel there is as grey (H x W). None if no lines came at all."""
        ch = self.channels()
        if not ch:
            return None

        def get(n):
            apid = n if n >= 64 else n + 63
            img = ch.get(apid)
            return img if img is not None else np.zeros_like(next(iter(ch.values())))

        if r is None and g is None and b is None:
            if all(a in ch for a in (64, 65, 66)):
                r, g, b = 1, 2, 3
            else:
                return ch[max(ch)]
        names = [n for n in (r, g, b)]
        names = [n if n is not None else names[0] for n in names]
        return np.stack([get(n) for n in names], axis=2)

    def status(self) -> str:
        lock = "locked" if self.locked else "searching"
        lines = ", ".join(f"ch{apid - 63} {n}" for apid, n in self.lines().items()) or "no lines"
        return (f"{lock}; frames {self.frames_ok} good ({self.frames_corrected} corrected), "
                f"{self.frames_bad} bad; {lines}")


class _PacketJoiner:
    """Puts CCSDS packets together from the data zones of one virtual channel, following
    the first-header pointer; a missing frame (a gap in the counter) drops the packet it
    was carrying a part of."""

    def __init__(self):
        self._buf = bytearray()
        self._synced = False
        self._last = None

    def feed(self, counter: int, fhp: int, data: bytes) -> list[bytes]:
        out = []
        if self._last is None or counter != (self._last + 1) & 0xFFFFFF:
            self._buf = bytearray()
            self._synced = False
        self._last = counter
        if fhp == 0x7FF:
            if self._synced:
                self._buf += data
                out += self._take()
            return out
        if fhp >= len(data):
            self._synced = False
            self._buf = bytearray()
            return out
        if self._synced:
            self._buf += data[:fhp]
            if len(self._buf) >= 6 and len(self._buf) == 7 + ((self._buf[4] << 8) | self._buf[5]):
                out.append(bytes(self._buf))
        self._buf = bytearray(data[fhp:])
        self._synced = True
        out += self._take()
        return out

    def _take(self) -> list[bytes]:
        out = []
        while len(self._buf) >= 6:
            n = 7 + ((self._buf[4] << 8) | self._buf[5])
            if len(self._buf) < n:
                break
            out.append(bytes(self._buf[:n]))
            del self._buf[:n]
        return out


# ---- whole recordings -------------------------------------------------------------------------
def decode_file(path: str, rate: float, progress=None, oqpsk: bool = True, nrzm: bool = True,
                dual: bool = False, chunk: int = 1 << 20) -> Decoder:
    """A recording of complex64 samples (little-endian float32 I, Q, ...) -> Decoder.
    progress(fraction) is called after every chunk."""
    import os
    demod = Demodulator(rate, oqpsk=oqpsk)
    dec = Decoder(nrzm=nrzm, dual=dual)
    size = os.path.getsize(path)
    done = 0
    with open(path, "rb") as fh:
        while True:
            raw = fh.read(chunk * 8)
            if len(raw) < 8:
                break
            raw = raw[:len(raw) // 8 * 8]
            done += len(raw)
            iq = np.frombuffer(raw, "<f4").view(np.complex64)
            dec.feed(demod.feed(iq))
            if progress:
                progress(min(1.0, done / max(size, 1)))
    dec.flush()
    dec.demodulator = demod
    return dec


def picture_from_recording(path: str, rate: int) -> tuple[np.ndarray | None, str]:
    """What the program asks after a pass: (picture, one sentence for the operator). The
    picture is H x W x 3 when channels 1, 2 and 3 came, else one channel as grey (H x W),
    or None when no lines were decoded."""
    try:
        dec = decode_file(path, rate)
    except (OSError, ValueError) as e:
        return None, f"The recording could not be read ({e})."
    img = dec.image()
    lines = dec.lines()
    frames = (f"{dec.frames_ok:,} frames good, {dec.frames_corrected:,} corrected, "
              f"{dec.frames_bad:,} lost.")
    if img is None or not lines:
        if dec.frames_ok:
            return None, f"No picture lines in the recording; {frames}"
        return None, "No Meteor signal was found in the recording."
    chans = sorted(a - 63 for a in lines)
    names = ", ".join(str(c) for c in chans)
    word = "channel" if len(chans) == 1 else "channels"
    return img, f"{img.shape[0]:,} lines from {word} {names}; {frames}"
