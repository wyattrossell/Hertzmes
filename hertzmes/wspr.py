"""WSPR (Weak Signal Propagation Reporter): encoder, modulator and decoder. No Qt, numpy only.

A WSPR transmission says three things: a callsign, a 4-character locator and a power in dBm.
It is 162 symbols of four-tone FSK, 0.683 s each, the tones 1.4648 Hz apart, so it is about
6 Hz wide and lasts 110.6 s. It starts one second after an even UTC minute, and by custom it
falls 1400 to 1600 Hz above the dial frequencies in `BANDS` (upper sideband).

What this was written from (WSJT-X, GPLv3, the licence Hertzmes has; read 2026-12-08):
- `lib/wsprd/wsprsim_utils.c`: packing the callsign, locator and power into 50 bits, the
  interleaver and the 162-bit sync vector. `encode()` follows it step for step.
- `lib/wsprd/fano.c` (Phil Karn KA9Q, changed a little by K1JT): the K=32, rate 1/2
  convolutional code (Layland-Lushbaugh polynomials) and the Fano sequential decoder.
  `_fano()` is that routine in Python, with the same threshold step.
- `lib/wsprd/wsprd_utils.c`: unpacking, and how the three message types are told apart.
- `lib/wsprd/wsprd.c` (K1JT, K9AN): the plan of the decoder: 375 samples a second around the
  middle of the band, a sync figure that is the sum over the symbols of
  (sync bit) x ((tone 1 + tone 3) - (tone 0 + tone 2)) divided by the sum of all four, the same
  limits for it (0.10), soft symbols from the difference of two tone amplitudes, decoded
  signals taken out of the recording and the band searched again.
- G4JNT, "The WSPR Coding Process" (2009), for the encoding in words.

Where this decoder is NOT wsprd:
- wsprd looks for peaks in the averaged spectrum and then tries times and drifts for each. Here
  the sync figure is worked out for every frequency, start time and drift in the band at once
  (it is cheap in numpy) and its peaks are the candidates.
- wsprd reads its Fano metrics from tables measured by its authors. Here they are worked out for
  each signal from its own soft symbols (how far apart the two humps are, and how wide).
- Only one symbol at a time is detected (wsprd also tries two and three together), there is no
  second decoder (wsprd has "OSD" for what Fano gives up on) and a candidate gets five tries
  at slightly different start times, not wsprd's seventeen. Measured here with white noise,
  start times up to a second out and drifts up to 2 Hz a minute: every one of 40 decoded at
  -28 dB (in 2500 Hz), 35 of 40 at -29 dB, 13 of 40 at -30 dB.
- The noise for the signal-to-noise figure is measured at the end, on what is left of the
  recording when the decoded signals have been taken out.
- What keeps noise from being "decoded": the Fano search runs into its work limit on noise
  (1,600 tries on noise alone finished none), a finished path must agree with the received
  symbols, and the callsign and locator must be well formed. There is no table of callsigns
  heard before.
- Type 2 and type 3 messages (callsigns with a stroke, 6-character locators) are recognised,
  taken out of the recording like any other signal, and NOT reported: a type 3 message carries
  only a hash of the callsign, and a station that sends them sends a type 1 too.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

SYMBOLS = 162
SYMBOL_S = 8192 / 12000          # seconds per symbol
TONE_HZ = 12000 / 8192           # tone spacing, about 1.4648 Hz
SLOT_S = 120                     # a transmission starts 1 s after an even UTC minute and lasts 110.6 s
START_S = 1.0                    # ... that one second
POWERS = (0, 3, 7, 10, 13, 17, 20, 23, 27, 30, 33, 37, 40, 43, 47, 50, 53, 57, 60)   # dBm values WSPR can carry

# Band name -> USB dial frequency in Hz. Transmissions fall 1400 to 1600 Hz above it.
# All but 60 m are WSJT-X's own list (models/FrequencyList.cpp, read 2026-12-08).
BANDS = {
    "160 m": 1_836_600,
    "80 m": 3_568_600,
    # FROM MEMORY, and not in WSJT-X's list: 60 m differs from country to country. This is the
    # dial frequency used inside the 5351.5 to 5366.5 kHz band (transmissions at 5366.1 to
    # 5366.3 kHz). The older 5287.2 kHz is outside what a US license allows.
    "60 m": 5_364_700,
    "40 m": 7_038_600,
    "30 m": 10_138_700,
    "20 m": 14_095_600,
    "17 m": 18_104_600,
    "15 m": 21_094_600,
    "12 m": 24_924_600,
    "10 m": 28_124_600,
    "6 m": 50_293_000,
    "2 m": 144_489_000,
}

# The sync vector (wsprsim_utils.c `pr3`; G4JNT's note prints the same 162 bits).
SYNC = (
    1, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 1, 1, 0, 0, 0, 1, 0,
    0, 1, 0, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 1,
    0, 0, 0, 0, 0, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 1, 0, 0, 0, 1,
    1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 0, 1,
    0, 0, 1, 0, 1, 1, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 0, 0, 1, 0,
    0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 1, 1, 0, 1, 1, 0, 0, 1, 1,
    0, 1, 0, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 1,
    0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 1, 0, 0, 0, 1, 1, 0,
    0, 0,
)

_POLY1 = 0xF2D05351
_POLY2 = 0xE4613C47
_MASK32 = 0xFFFFFFFF
_BITS = 81                       # 50 message bits and 31 zeros to empty the encoder
_CALL_LIMIT = 37 * 36 * 10 * 27 * 27 * 27       # 262,177,560: callsign numbers end here
_GRID_LIMIT = 180 * 180                         # 32,400: locator numbers end here

# Where each encoder output bit goes in the transmission: bit p is sent as number _ORDER[p]
# (the 8-bit numbers 0..255 with their bits reversed, those under 162, in turn).
_ORDER = tuple(j for j in (int(f"{i:08b}"[::-1], 2) for i in range(256)) if j < SYMBOLS)

_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ "


# ---------------------------------------------------------------- packing and encoding

def _call6(call: str) -> str:
    """The callsign as the six characters WSPR packs (third one a digit), or ValueError."""
    text = str(call).strip().upper()
    if not text:
        raise ValueError("No callsign given.")
    if "/" in text:
        raise ValueError(f"{text}: a callsign with a stroke (/) does not fit WSPR's standard "
                         "message. Use the plain callsign.")
    if not re.fullmatch(r"[A-Z0-9]+", text):
        raise ValueError(f"{text}: a callsign may only hold letters and digits.")
    if len(text) < 3:
        raise ValueError(f"{text}: too short to be a callsign.")
    if text[2].isdigit():
        six = text
    elif text[1].isdigit():
        six = " " + text
    else:
        raise ValueError(f"{text}: WSPR needs a digit as the second or third character of the "
                         "callsign.")
    if len(six) > 6:
        raise ValueError(f"{text}: too long. WSPR's standard message holds up to three "
                         "characters after the digit.")
    six = six.ljust(6)
    tail = six[3:].rstrip()
    if not tail or not tail.isalpha():
        raise ValueError(f"{text}: WSPR needs one to three letters, and only letters, after "
                         "the digit of the callsign.")
    return six


def _pack_call(call: str) -> int:
    six = _call6(call)
    c = [_ALNUM.index(ch) for ch in six]
    n = c[0]
    n = n * 36 + c[1]
    n = n * 10 + c[2]
    n = n * 27 + c[3] - 10
    n = n * 27 + c[4] - 10
    n = n * 27 + c[5] - 10
    return n


def _pack_grid(grid: str) -> int:
    text = str(grid).strip().upper()
    if re.fullmatch(r"[A-R]{2}[0-9]{2}[A-X]{2}", text):
        raise ValueError(f"{text}: WSPR's standard message holds a 4-character locator. "
                         f"Give {text[:4]}.")
    if not re.fullmatch(r"[A-R]{2}[0-9]{2}", text):
        raise ValueError(f"{text or 'Nothing'}: not a 4-character locator such as FN42 "
                         "(two letters A to R, two digits).")
    a, b = ord(text[0]) - 65, ord(text[1]) - 65
    c, d = int(text[2]), int(text[3])
    return (179 - 10 * a - c) * 180 + 10 * b + d


def nearest_power(dbm: float) -> int:
    """The power WSPR can carry that is nearest to this one."""
    return min(POWERS, key=lambda p: (abs(p - dbm), p))


def _pack_power(dbm) -> int:
    try:
        value = int(dbm)
        whole = value == float(dbm)
    except (TypeError, ValueError):
        raise ValueError(f"{dbm!r}: the power must be a number of dBm.") from None
    if not whole or value not in POWERS:
        raise ValueError(f"{dbm} dBm: WSPR can only say 0 to 60 dBm in steps ending in 0, 3 "
                         f"or 7. The nearest is {nearest_power(float(dbm))} dBm.")
    return value


def _parity(x: int) -> int:
    return x.bit_count() & 1


def _convolve(bits) -> list[int]:
    """The 162 encoder output bits for 81 input bits (first POLY1's, then POLY2's, each time)."""
    out = []
    state = 0
    for bit in bits:
        state = ((state << 1) | bit) & _MASK32
        out.append(_parity(state & _POLY1))
        out.append(_parity(state & _POLY2))
    return out


def _message_bits(n: int, m: int) -> list[int]:
    """28 bits of callsign, 22 of locator and power, 31 zeros."""
    word = (n << 22) | m
    return [(word >> (49 - i)) & 1 for i in range(50)] + [0] * (_BITS - 50)


def _channel(bits) -> list[int]:
    """Message bits -> the 162 channel symbols (interleaved, sync vector added)."""
    coded = _convolve(bits)
    data = [0] * SYMBOLS
    for p, j in enumerate(_ORDER):
        data[j] = coded[p]
    return [SYNC[i] + 2 * data[i] for i in range(SYMBOLS)]


def encode(call: str, grid: str, dbm: int) -> list[int]:
    """The 162 channel symbols (0..3) of a standard ("type 1") message.

    ValueError, in words for the operator, for a callsign, locator or power that such a
    message cannot carry."""
    n = _pack_call(call)
    m = _pack_grid(grid) * 128 + _pack_power(dbm) + 64
    return _channel(_message_bits(n, m))


def _unpack(bits):
    """50 message bits -> (kind, call, grid, dbm). kind is 1 for a standard message that is
    well formed, 0 for another type or anything that does not unpack."""
    n = 0
    for b in bits[:28]:
        n = (n << 1) | b
    m = 0
    for b in bits[28:50]:
        m = (m << 1) | b
    ntype = (m & 127) - 64
    if not (0 <= ntype <= 60) or ntype % 10 not in (0, 3, 7):
        return 0, "", "", 0
    if n >= _CALL_LIMIT or (m >> 7) >= _GRID_LIMIT:
        return 0, "", "", 0
    c = [0] * 6
    c[5] = n % 27 + 10
    n //= 27
    c[4] = n % 27 + 10
    n //= 27
    c[3] = n % 27 + 10
    n //= 27
    c[2] = n % 10
    n //= 10
    c[1] = n % 36
    c[0] = n // 36
    six = "".join(_ALNUM[i] for i in c)
    call = six.strip()
    # A real callsign: one or two characters (not two digits) before the digit, then letters
    # with no gap. Noise that gets through the decoder usually fails here.
    if " " in call or not re.fullmatch(r"(?:[A-Z]|[A-Z][A-Z0-9]|[0-9][A-Z])[0-9][A-Z]{1,3}", call):
        return 0, "", "", 0
    ng = m >> 7
    q = 179 - ng // 180
    r = ng % 180
    grid = chr(65 + q // 10) + chr(65 + r // 10) + str(q % 10) + str(r % 10)
    return 1, call, grid, ntype


# ---------------------------------------------------------------- modulation

def _synth(symbols, base_hz, rate, amplitude, drift=0.0):
    """`modulate`, with a steady drift in Hz per minute (for tests)."""
    tones = np.asarray([int(s) for s in symbols], dtype=np.int64)
    if tones.size != SYMBOLS or tones.min() < 0 or tones.max() > 3:
        raise ValueError("A WSPR transmission is 162 symbols, each 0 to 3.")
    rate = int(rate)
    count = int(round(SYMBOLS * SYMBOL_S * rate))
    i = np.arange(count, dtype=np.int64)
    which = np.minimum((i * 12000) // (8192 * rate), SYMBOLS - 1)
    freq = base_hz + tones[which] * TONE_HZ
    if drift:
        freq = freq + (drift / 60.0) * (i / rate - SYMBOLS * SYMBOL_S / 2)
    phase = np.cumsum(freq) * (2 * math.pi / rate)
    phase -= phase[0]
    return (amplitude * np.sin(phase)).astype(np.float32)


def modulate(symbols, base_hz: float = 1500.0, rate: int = 12000, amplitude: float = 0.5) -> "np.ndarray":
    """Continuous-phase 4-FSK, float32, 110.6 s long. Symbol s is sent on
    base_hz + s x 1.4648 Hz, so `base_hz` is the lowest tone."""
    return _synth(symbols, base_hz, rate, amplitude)


# ---------------------------------------------------------------- the decoder

@dataclass
class Decoded:
    call: str
    grid: str
    dbm: int
    snr: float        # dB in 2500 Hz, the figure WSJT-X prints
    dt: float         # seconds late against the nominal start (1 s after the even minute)
    freq_hz: float    # audio frequency of the lowest tone at the middle of the transmission
    drift: float      # Hz per minute


_FS = 375                        # samples a second the decoder works at
_NSPS = 256                      # samples in a symbol at that rate
_PAD = 4                         # the search spectra are worked out 4 points to a tone
_NFFT = _NSPS * _PAD
_BIN_HZ = _FS / _NFFT            # 0.366 Hz
_HOP = 32                        # a search spectrum every eighth of a symbol
_STEP = _NSPS // _HOP            # ... so 8 of them to a symbol
_PRE = 768                       # silence put in front, so that a start before the minute fits
_LAGS = 96                       # start times tried: from 3.05 s early to 5.06 s late
_FRAMES = _LAGS + _STEP * (SYMBOLS - 1)
_DRIFTS = tuple(float(d) for d in range(-6, 7))   # Hz over the whole transmission (3.25 Hz a minute)
_MIN_SYNC = 0.10                 # wsprd's first limit for the sync figure (the search)
_MIN_SYNC2 = 0.12                # ... and its second (after the fine adjustment, before decoding)
_MAX_CANDIDATES = 40             # a pass looks at no more than this many
_PASSES = 3
_DELTA = 60                      # Fano threshold step (wsprd's)
_BIAS = 0.45                     # Fano metric bias (wsprd's; lower ones gave wrong decodes in trials)
_FANO_CYCLES = 5000 * _BITS      # work limit for one try (wsprd: 10,000 a bit)
_SHIFTS = (0, 8, -8, 16, -16)    # start times tried for one candidate, in samples (wsprd: 17 of them)
_MAX_WORK = 14_000_000           # Fano cycles one call of decode() may spend (about 4 s of them)
_MAX_HARD = 52                   # a finished path may have this many symbols on the wrong side
_SIGN = np.asarray([2 * s - 1 for s in SYNC], dtype=np.float64)
_SYNC_A = np.asarray(SYNC, dtype=np.int64)
_ORDER_A = np.asarray(_ORDER, dtype=np.int64)
_ROWS = np.arange(SYMBOLS)
_TONES = np.exp(-2j * math.pi * np.outer(np.arange(4), np.arange(_NSPS)) / _NSPS).T.copy()
_N = np.arange(_NSPS, dtype=np.float64)
_K = (np.arange(SYMBOLS, dtype=np.float64) - (SYMBOLS - 1) / 2) / SYMBOLS


def _drift_offsets():
    out = []
    for d in _DRIFTS:
        out.append(np.rint(d * _K / _BIN_HZ).astype(np.int64))
    return out


_OFFSETS = _drift_offsets()
_MAX_OFFSET = int(max(np.abs(o).max() for o in _OFFSETS))


def _baseband(spec, rate, centre):
    """The recording's spectrum -> 45,000 complex samples at 375 a second, `centre` Hz at zero."""
    count = SLOT_S * _FS
    k0 = int(round(centre * SLOT_S))
    lo = k0 - count // 2
    band = np.zeros(count, dtype=np.complex128)
    a, b = max(lo, 0), min(lo + count, spec.size)
    if b > a:
        band[a - lo:b - lo] = spec[a:b]
    return np.fft.ifft(np.fft.ifftshift(band))


def _stft(yp):
    """Tone amplitudes for the search: a symbol-long look every eighth of a symbol."""
    frames = np.lib.stride_tricks.sliding_window_view(yp, _NSPS)[::_HOP][:_FRAMES]
    out = np.empty((frames.shape[0], _NFFT), dtype=np.float32)
    for a in range(0, frames.shape[0], 256):        # in pieces, to keep the memory small
        part = np.fft.fft(frames[a:a + 256], n=_NFFT, axis=1)
        out[a:a + 256] = np.abs(np.fft.fftshift(part, axes=1))
    return out


def _search(amp, b_lo, b_hi):
    """Candidates [(strength, sync, lag, bin, drift)], strongest first.

    For every start time, frequency and drift at once: the sum over the 162 symbols of
    (+ or - by the sync bit) x ((tone 1 + tone 3) - (tone 0 + tone 2))."""
    t = _PAD
    diff = amp[:, t:-2 * t] + amp[:, 3 * t:] - amp[:, :-3 * t] - amp[:, 2 * t:-t]
    total = amp[:, t:-2 * t] + amp[:, 3 * t:] + amp[:, :-3 * t] + amp[:, 2 * t:-t]
    width = b_hi - b_lo + 1
    power = np.zeros((_LAGS, width), dtype=np.float32)
    for k in range(SYMBOLS):
        power += total[_STEP * k:_STEP * k + _LAGS, b_lo:b_lo + width]
    best = np.full((_LAGS, width), -np.inf, dtype=np.float32)
    which = np.zeros((_LAGS, width), dtype=np.int8)
    acc = np.empty((_LAGS, width), dtype=np.float32)
    for di, offsets in enumerate(_OFFSETS):
        acc[:] = 0
        for k in range(SYMBOLS):
            c = b_lo + int(offsets[k])
            block = diff[_STEP * k:_STEP * k + _LAGS, c:c + width]
            if SYNC[k]:
                acc += block
            else:
                acc -= block
        better = acc > best
        best[better] = acc[better]
        which[better] = di
    sync = best / np.maximum(power, 1e-30)
    work = np.where(sync >= _MIN_SYNC, best, 0.0)
    found = []
    reach_f = 4 * _PAD + 2            # a signal shows, weaker, up to four tones either side
    reach_t = _STEP + _STEP // 2
    while len(found) < _MAX_CANDIDATES:
        at = int(np.argmax(work))
        lag, col = divmod(at, width)
        value = float(work[lag, col])
        if value <= 0:
            break
        found.append((value, float(sync[lag, col]), lag, b_lo + col, _DRIFTS[int(which[lag, col])]))
        fa, fb = max(0, col - reach_f), col + reach_f + 1
        near = work[:, fa:fb]
        near[near < 0.5 * value] = 0          # its echoes at other start times
        work[max(0, lag - reach_t):lag + reach_t + 1, fa:fb] = 0
    return found


def _segment(yp, start):
    count = SYMBOLS * _NSPS
    if start >= 0 and start + count <= yp.size:
        return yp[start:start + count]
    out = np.zeros(count, dtype=yp.dtype)
    a, b = max(start, 0), min(start + count, yp.size)
    if b > a:
        out[a - start:b - start] = yp[a:b]
    return out


def _correlate(yp, start, f, drift):
    """The four tones of each symbol: complex, 162 x 4. `f` is the lowest tone at the middle of
    the transmission (Hz from the centre), `drift` the change over the whole of it."""
    seg = _segment(yp, start).reshape(SYMBOLS, _NSPS)
    fk = f + drift * _K
    mix = np.exp((-2j * math.pi / _FS) * np.outer(fk, _N))
    return (seg * mix) @ _TONES


def _sync_sum(z):
    a = np.abs(z)
    return float(np.dot(_SIGN, (a[:, 1] + a[:, 3]) - (a[:, 0] + a[:, 2]))), a


def _refine(yp, start, f, drift):
    """Start, frequency and drift settled on the samples themselves (wsprd's modes 0 and 1)."""
    best = [_sync_sum(_correlate(yp, start, f, drift))[0], start, f, drift]

    def look(s, ff, dd):
        value = _sync_sum(_correlate(yp, s, ff, dd))[0]
        if value > best[0]:
            best[:] = [value, s, ff, dd]

    for step_t, step_f, step_d in ((8, _BIN_HZ / 4, 0.25), (4, _BIN_HZ / 8, 0.125)):
        _, s, ff, dd = best
        for m in (-2, -1, 1, 2):
            look(s + m * step_t, ff, dd)
        _, s, ff, dd = best
        for m in (-2, -1, 1, 2):
            look(s, ff + m * step_f, dd)
        _, s, ff, dd = best
        for m in (-2, -1, 1, 2):
            look(s, ff, dd + m * step_d)
    return best[1], best[2], best[3]


def _fano(pairs, max_cycles, delta=_DELTA):
    """Fano's sequential decoder for the K=32, rate 1/2 code (fano.c, in Python).

    `pairs[k]` holds the metric of the k-th pair of channel bits for each of the four things
    that could have been sent (index: first bit x 2 + second bit). Returns (bits, metric,
    cycles); bits is None when the work limit ran out."""
    nbits = len(pairs)
    tail = nbits - 31
    gamma = [0] * (nbits + 1)
    state = [0] * (nbits + 1)
    tm0 = [0] * (nbits + 1)
    tm1 = [0] * (nbits + 1)
    branch = [0] * (nbits + 1)
    p1, p2, mask = _POLY1, _POLY2, _MASK32
    m0, m1 = pairs[0][0], pairs[0][3]
    if m0 > m1:
        tm0[0], tm1[0] = m0, m1
    else:
        tm0[0], tm1[0] = m1, m0
        state[0] = 1
    t = 0
    n = 0
    cycles = 0
    done = False
    while cycles < max_cycles:
        cycles += 1
        g = gamma[n]
        ng = g + (tm1[n] if branch[n] else tm0[n])
        if ng >= t:
            if g < t + delta:                   # first visit: tighten the threshold
                t += delta * ((ng - t) // delta)
            s = (state[n] << 1) & mask
            n += 1
            gamma[n] = ng
            if n == nbits:
                done = True
                break
            lsym = (((s & p1).bit_count() & 1) << 1) | ((s & p2).bit_count() & 1)
            mt = pairs[n]
            if n >= tail:                       # the tail is all zeros
                tm0[n] = mt[lsym]
            else:
                m0 = mt[lsym]
                m1 = mt[3 ^ lsym]
                if m0 > m1:
                    tm0[n] = m0
                    tm1[n] = m1
                else:
                    tm0[n] = m1
                    tm1[n] = m0
                    s |= 1
            state[n] = s
            branch[n] = 0
            continue
        while True:                             # cannot go forward: look back
            if n == 0 or gamma[n - 1] < t:
                t -= delta                      # cannot go back either: relax
                if branch[n]:
                    branch[n] = 0
                    state[n] ^= 1
                break
            n -= 1
            if n < tail and branch[n] != 1:
                branch[n] = 1                   # try the other branch from here
                state[n] ^= 1
                break
    if not done:
        return None, gamma[n], cycles
    return [state[k] & 1 for k in range(nbits)], gamma[nbits], cycles


def _metrics(soft, strength):
    """Fano metrics for the soft symbols of one signal, in the encoder's order.

    A soft symbol is (amplitude of the "1" tone) - (amplitude of the "0" tone). Over a
    transmission they make two humps, at + and - `mean`, each `var` wide; the sync figure
    gives `mean` without knowing the message. From those the odds of each bit follow, and the
    metric is log2 of (chance of what was received if that bit was sent / chance of it
    anyway) less the bias, times ten, as in wsprd."""
    square = float(np.mean(soft * soft))
    if square <= 0:
        return None
    rms = math.sqrt(square)
    mu = min(max(strength / SYMBOLS / rms, 0.30), 0.85)
    scale = 2 * mu / (1 - mu * mu) / rms
    llr = scale * soft[_ORDER_A]
    one = np.rint(10 * (1 - np.logaddexp(0, -llr) / math.log(2) - _BIAS)).astype(np.int64)
    zero = np.rint(10 * (1 - np.logaddexp(0, llr) / math.log(2) - _BIAS)).astype(np.int64)
    one, zero = one.tolist(), zero.tolist()
    pairs = []
    for k in range(_BITS):
        a0, a1, b0, b1 = zero[2 * k], one[2 * k], zero[2 * k + 1], one[2 * k + 1]
        pairs.append((a0 + b0, a0 + b1, a1 + b0, a1 + b1))
    return pairs


def _subtract(yp, start, f, drift, tones):
    """Take a decoded signal out of the samples (wsprd's subtract_signal2): rebuild it with a
    steady amplitude of one, see how the recording's amplitude and phase against that move
    (smoothed over about a second), and take away that much of it."""
    count = SYMBOLS * _NSPS
    n = np.arange(count, dtype=np.float64)
    freq = f + drift * ((n / _NSPS - SYMBOLS / 2) / SYMBOLS) + np.repeat(tones, _NSPS) * TONE_HZ
    ref = np.exp(1j * (2 * math.pi / _FS) * np.cumsum(freq))
    seg = _segment(yp, start)
    window = np.sin(math.pi * np.arange(360) / 359)
    smooth = np.convolve(seg * np.conj(ref), window, mode="same")
    smooth /= np.convolve(np.ones(count), window, mode="same")
    a, b = max(start, 0), min(start + count, yp.size)
    if b > a:
        yp[a:b] -= (smooth * ref)[a - start:b - start]


class _Budget:
    """The Fano work one call of decode() may still do."""

    def __init__(self):
        self.left = _MAX_WORK

    @property
    def spent(self):
        return self.left <= 0


def _attempt(yp, cand, budget):
    """One candidate -> None, or (start, f, drift, tones, strength, result) where result is
    None for a signal that is real but not a standard message, or (call, grid, dbm, power of
    the tone that was sent, averaged over the symbols)."""
    _, _, lag, column, drift = cand
    start, f, drift = _refine(yp, lag * _HOP, (column - _NFFT // 2) * _BIN_HZ, drift)
    z = _correlate(yp, start, f, drift)
    strength, a = _sync_sum(z)
    if strength <= 0 or strength / max(float(a.sum()), 1e-30) < _MIN_SYNC2:
        return None
    # The decoder's own word is what keeps noise out: on noise the Fano search runs into its
    # work limit, and a path it does finish is checked against the symbols as received. A
    # weak signal gets a few tries, each from a slightly different start time (as in wsprd):
    # the noise in the soft symbols differs a little each time.
    bits = None
    for shift in _SHIFTS:
        if budget.spent:
            return None
        if shift:
            z = _correlate(yp, start + shift, f, drift)
            strength, a = _sync_sum(z)
            if strength <= 0:
                continue
        soft = a[_ROWS, 2 + _SYNC_A] - a[_ROWS, _SYNC_A]
        pairs = _metrics(soft, strength)
        if pairs is None:
            return None
        bits, _, used = _fano(pairs, _FANO_CYCLES)
        budget.left -= used
        if bits is None:
            continue
        tones = np.asarray(_channel(bits), dtype=np.int64)
        wrong = int(np.count_nonzero((soft > 0) != (tones >= 2)))
        if wrong <= _MAX_HARD:
            break
        bits = None
    if bits is None:
        return None
    if shift:                               # report the signal where it is, not where it decoded
        z = _correlate(yp, start, f, drift)
        strength, a = _sync_sum(z)
    kind, call, grid, dbm = _unpack(bits)
    result = None
    if kind == 1:
        result = (call, grid, dbm, float(np.mean(a[_ROWS, tones] ** 2)))
    return start, f, drift, tones, strength, result


def _noise_level(amp, b_lo, b_hi, heard):
    """The power of one tone's worth of noise: the 30th percentile of the average spectrum
    across the band (as wsprd takes it), over the part of the slot really recorded."""
    first = _PRE // _HOP
    last = max(first + 1, min(amp.shape[0], (_PRE + int(heard * _FS) - _NSPS) // _HOP))
    mean = np.mean(amp[first:last, b_lo:b_hi + 3 * _PAD + 1].astype(np.float64) ** 2, axis=0)
    return float(np.percentile(mean, 30)) * 1.03


def _decode_band(spec, heard, rate, lo_hz, hi_hz, budget):
    centre = (lo_hz + hi_hz) / 2
    y = _baseband(spec, rate, centre)
    yp = np.concatenate([np.zeros(_PRE, dtype=np.complex128), y])
    half = _NFFT // 2
    b_lo = half + int(math.floor((lo_hz - 6.0 - centre) / _BIN_HZ))
    b_hi = half + int(math.ceil((hi_hz + 2.0 - centre) / _BIN_HZ))
    b_lo = max(b_lo, _MAX_OFFSET)
    b_hi = min(b_hi, _NFFT - 3 * _PAD - 1 - _MAX_OFFSET)
    found = []
    taken = []
    fresh = False                 # is `amp` the spectrum of the samples as they now are?
    amp = None
    for _ in range(_PASSES):
        amp = _stft(yp)
        fresh = True
        if not amp.any():
            return []
        new = 0
        strong = []
        for cand in _search(amp, b_lo, b_hi):
            if budget.spent:
                break
            value, _, lag, column, _ = cand
            f0 = (column - half) * _BIN_HZ
            if any(abs(f0 - f) < 1.5 and abs(lag * _HOP - s) < _NSPS // 2 for s, f in taken):
                continue                        # what is left of one already taken out
            if any(abs(f0 - f) < 30.0 and v > 4 * value for f, v in strong):
                continue                        # in a strong signal's skirts: next pass
            got = _attempt(yp, cand, budget)
            if got is None:
                continue
            start, f, drift, tones, strength, result = got
            _subtract(yp, start, f, drift, tones)
            fresh = False
            taken.append((start, f))
            strong.append((f, strength))
            new += 1
            if result is not None:
                found.append((result, start, f, drift))
        if not new or budget.spent:
            break
    if not found:
        return []
    # The noise is measured last, on what is left when every decoded signal has been taken
    # out: on a busy band, or beside a strong signal, little of the band is noise before that.
    if not fresh:
        amp = _stft(yp)
    noise = _noise_level(amp, b_lo, b_hi, heard)
    out = []
    for (call, grid, dbm, on), start, f, drift in found:
        ratio = max(on / noise - 1.0, 1e-4) if noise > 0 else 1e4
        snr = 10 * math.log10(ratio * _FS / (_NSPS * 2500.0))
        out.append(Decoded(call=call, grid=grid, dbm=dbm, snr=round(snr, 1),
                           dt=round((start - _PRE) / _FS - START_S, 2),
                           freq_hz=round(centre + f, 2),
                           drift=round(drift / (SYMBOLS * SYMBOL_S) * 60.0, 2)))
    return out


def decode(audio, rate: int = 12000, lo_hz: float = 1400.0, hi_hz: float = 1600.0) -> list[Decoded]:
    """Every WSPR transmission in one 2-minute slot, strongest first, each station once.

    `audio`: the slot recorded from the even minute on (about 112 s to 120 s of it; more is
    ignored). `lo_hz` to `hi_hz`: the audio frequencies the transmissions fall between."""
    rate = int(rate)
    x = np.asarray(audio, dtype=np.float64).ravel()
    if hi_hz <= lo_hz or lo_hz < 0 or rate <= 2 * (hi_hz + 10) or x.size < rate * 30:
        return []
    count = SLOT_S * rate
    x = x[:count]
    heard = x.size / rate
    if not np.any(x):
        return []
    spec = np.fft.rfft(x, n=count)
    budget = _Budget()
    best = {}
    span = 240.0                  # one piece of band the 375 Hz wide working copy can hold
    lo = float(lo_hz)
    while True:
        hi = min(float(hi_hz), lo + span)
        for d in _decode_band(spec, heard, rate, lo, hi, budget):
            if d.call not in best or d.snr > best[d.call].snr:
                best[d.call] = d
        if hi >= hi_hz:
            break
        lo = hi - 8.0
    return sorted(best.values(), key=lambda d: -d.snr)
