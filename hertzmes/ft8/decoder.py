"""FT8 / FT4 decoder: finds every signal in one receive period and decodes it.

Pipeline: spectrogram at half-symbol, half-tone resolution -> Costas sync search
-> soft bits for each candidate -> LDPC belief propagation -> CRC -> text.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from ..dsp import FS
from . import codec
from .codec import FT4, FT8, Protocol
from .tables import FT4_COSTAS, FT4_GRAY, FT4_XOR77, FT8_COSTAS, FT8_GRAY, LDPC_CHECKS

MAX_CANDIDATES = 300
LDPC_ITERATIONS = 30
SNR_OFFSET_DB = -27.5         # tone power over per-bin noise -> SNR in 2500 Hz (see _snr)


@dataclass
class Decode:
    text: str
    snr: int                 # dB in 2500 Hz, WSJT-X convention
    dt: float                # seconds late (+) or early (-) relative to the nominal start
    freq: float              # Hz, lowest tone
    payload: int = 0

    def __str__(self) -> str:
        return f"{self.snr:+03d} {self.dt:+4.1f} {self.freq:4.0f}  {self.text}"


# ---- LDPC tables in array form -----------------------------------------------
_PAD = 174


def ldpc_tables(checks):
    """Index arrays for a 174-bit code in which every bit is in exactly three checks.
    Returns (chk, vchk, vpos): the bits of each check (padded), and for each bit
    the checks it is in and its position within each."""
    chk = np.full((len(checks), 7), _PAD, dtype=np.int64)
    vchk = np.zeros((174, 3), dtype=np.int64)
    vpos = np.zeros((174, 3), dtype=np.int64)
    seen = [0] * 174
    for c, row in enumerate(checks):
        chk[c, :len(row)] = row
        for p, v in enumerate(row):
            vchk[v, seen[v]] = c
            vpos[v, seen[v]] = p
            seen[v] += 1
    assert all(s == 3 for s in seen)
    return chk, vchk, vpos


_FT_TABLES = ldpc_tables(LDPC_CHECKS)


def ldpc_decode(llr: np.ndarray, iterations: int = LDPC_ITERATIONS, tables=None):
    """Sum-product decoding of a batch. llr: [B,174], positive = bit 1.
    Returns (bits [B,174] uint8, ok [B] bool)."""
    _CHK, _VCHK, _VPOS = tables or _FT_TABLES
    B = llr.shape[0]
    # The tanh rule below is written for "positive = bit 0"; the padding entries of
    # short checks are then simply a certain 0.
    llr = -llr
    padded = np.concatenate([llr, np.full((B, 1), 40.0)], axis=1)
    pad_mask = _CHK == _PAD
    lq = padded[:, _CHK]                               # bit -> check messages [B,83,7]
    bits = np.zeros((B, 174), dtype=np.uint8)
    ok = np.zeros(B, dtype=bool)
    active = np.arange(B)
    for _ in range(iterations):
        t = np.tanh(np.clip(lq, -30, 30) / 2)
        t[:, pad_mask] = 1.0
        sign = np.where(t < 0, -1.0, 1.0)
        mag = np.log(np.abs(t) + 1e-12)
        ext = sign.prod(axis=2, keepdims=True) * sign * np.exp(mag.sum(axis=2, keepdims=True) - mag)
        lr = 2 * np.arctanh(np.clip(ext, -0.999999, 0.999999))    # check -> bit
        total = llr[active] + lr[:, _VCHK, _VPOS].sum(axis=2)
        hard = (total < 0).astype(np.uint8)
        hp = np.concatenate([hard, np.zeros((len(active), 1), np.uint8)], axis=1)
        good = (hp[:, _CHK].sum(axis=2) % 2 == 0).all(axis=1)
        bits[active] = hard
        ok[active[good]] = True
        keep = ~good
        if not keep.any():
            break
        active = active[keep]
        tp = np.concatenate([total[keep], np.full((len(active), 1), 40.0)], axis=1)
        lq = tp[:, _CHK] - lr[keep]
    return bits, ok


# ---- spectrogram -----------------------------------------------------------------
def spectrogram(x: np.ndarray, proto: Protocol) -> np.ndarray:
    """Power in dB, shape [time, freq]. Row t is centred on a symbol that starts
    t half-symbols into x; column f is f half-tone-spacings above 0 Hz."""
    sps = proto.sps
    nfft, hop = 2 * sps, sps // 2
    xp = np.concatenate([np.zeros(hop, np.float32), x.astype(np.float32),
                         np.zeros(nfft, np.float32)])
    frames = sliding_window_view(xp, nfft)[::hop]
    win = np.hanning(nfft).astype(np.float32)
    spec = np.fft.rfft(frames * win, axis=1)
    power = (spec.real ** 2 + spec.imag ** 2) / (nfft / 4) ** 2
    return (10 * np.log10(power + 1e-12)).astype(np.float32)


def _sync_pairs(proto: Protocol):
    if proto is FT4:
        return [(1 + g * 33 + i, FT4_COSTAS[g][i]) for g in range(4) for i in range(4)]
    return [(g * 36 + i, FT8_COSTAS[i]) for g in range(3) for i in range(7)]


def _bit_masks(proto: Protocol):
    """mask[b, tone] is True where bit b of the Gray-coded symbol is 1."""
    gray = FT4_GRAY if proto is FT4 else FT8_GRAY
    nb = 2 if proto is FT4 else 3
    mask = np.zeros((nb, proto.tones), dtype=bool)
    for value, tone in enumerate(gray):
        for b in range(nb):
            mask[b, tone] = bool((value >> (nb - 1 - b)) & 1)
    return mask


def find_candidates(S: np.ndarray, proto: Protocol, fmin: float, fmax: float,
                    limit: int = MAX_CANDIDATES, pairs=None):
    """Rank (t0, f0) grid positions by how well the sync tones stand out.
    Returns arrays t0 (half-symbols, may be negative), f0 (column), score (dB)."""
    nt, nf = S.shape
    tones = proto.tones
    half_bin = proto.spacing / 2
    f_lo = max(0, int(fmin / half_bin))
    f_hi = min(nf - 2 * tones, int(fmax / half_bin))
    width = f_hi - f_lo
    if width <= 0:
        return np.zeros(0, int), np.zeros(0, int), np.zeros(0)
    # each tone's level relative to the mean of all tones in its symbol
    stack = np.stack([S[:, f_lo + 2 * k:f_lo + 2 * k + width] for k in range(tones)])
    rel = stack - stack.mean(axis=0)
    t_first = -int(round(1.2 * FS / (proto.sps // 2)))                    # 1.2 s early
    t_last = nt - 2 * proto.nsym + int(round(1.0 * FS / (proto.sps // 2)))
    t_last = max(t_last, t_first + 1)
    n_t0 = t_last - t_first
    span = 2 * proto.nsym
    padded = np.zeros((tones, nt + n_t0 + span + 2 * abs(t_first), width), dtype=np.float32)
    base = -t_first
    padded[:, base:base + nt] = rel
    score = np.zeros((n_t0, width), dtype=np.float32)
    pairs = pairs or _sync_pairs(proto)       # (symbol index, tone) of every sync symbol
    for sym, tone in pairs:
        start = base + t_first + 2 * sym
        score += padded[tone, start:start + n_t0]
    score /= len(pairs)
    # keep local maxima only, so one signal does not fill the list with its shoulders
    peak = np.ones_like(score, dtype=bool)
    for dt_, df_ in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, -1), (1, -1), (-1, 1)):
        shifted = np.full_like(score, -1e9)
        src_t = slice(max(0, dt_), n_t0 + min(0, dt_))
        dst_t = slice(max(0, -dt_), n_t0 + min(0, -dt_))
        src_f = slice(max(0, df_), width + min(0, df_))
        dst_f = slice(max(0, -df_), width + min(0, -df_))
        shifted[dst_t, dst_f] = score[src_t, src_f]
        peak &= score >= shifted
    flat = np.where(peak, score, -1e9).ravel()
    order = np.argsort(flat)[::-1][:limit]
    order = order[flat[order] > 1.5]
    ti, fi = np.unravel_index(order, score.shape)
    return ti + t_first, fi + f_lo, flat[order]


def _soft_bits(S: np.ndarray, proto: Protocol, t0: np.ndarray, f0: np.ndarray,
               data_pos=None, mask=None):
    """LLRs [B,174] for candidates, plus tone energies [B,ndata,tones] in dB."""
    if data_pos is None:
        data_pos = codec.FT4_DATA_POS if proto is FT4 else codec.FT8_DATA_POS
    data_pos = np.array(data_pos)
    nt = S.shape[0]
    rows = t0[:, None] + 2 * data_pos[None, :]                      # [B, ndata]
    valid = (rows >= 0) & (rows < nt)
    cols = f0[:, None, None] + 2 * np.arange(proto.tones)[None, None, :]
    E = S[np.clip(rows, 0, nt - 1)[:, :, None], cols]               # [B, ndata, tones]
    amp = 10 ** (E / 20)                                            # amplitude domain
    if mask is None:
        mask = _bit_masks(proto)                                    # [nb, tones]
    one = np.where(mask[None, None], amp[:, :, None, :], 0).max(axis=3)
    zero = np.where(~mask[None, None], amp[:, :, None, :], 0).max(axis=3)
    llr = (one - zero) * valid[:, :, None]
    llr = llr.reshape(len(t0), -1)
    sd = llr.std(axis=1, keepdims=True)
    return llr / np.maximum(sd, 1e-9) * 2.83, E, valid


def _snr(E: np.ndarray, valid: np.ndarray, noise_db: float) -> np.ndarray:
    """SNR in 2500 Hz from the strongest tone in each data symbol against the
    band's median per-bin noise. The offset folds in bin width and window loss."""
    best = E.max(axis=2)
    sig = (10 ** (best / 10) * valid).sum(axis=1) / np.maximum(valid.sum(axis=1), 1)
    noise = 10 ** (noise_db / 10)
    return 10 * np.log10(np.maximum(sig / noise - 1, 1e-3)) + SNR_OFFSET_DB


def decode(x: np.ndarray, proto: Protocol = FT8, hashes: codec.CallHash | None = None,
           fmin: float = 100.0, fmax: float = 3100.0) -> list[Decode]:
    """Decode every message found in one period of 12 kHz audio. x should start
    at the slot boundary so that dt is meaningful."""
    if len(x) < proto.sps * 20:
        return []
    S = spectrogram(x, proto)
    t0, f0, _score = find_candidates(S, proto, fmin, fmax)
    if not len(t0):
        return []
    llr, E, valid = _soft_bits(S, proto, t0, f0)
    bits, ok = ldpc_decode(llr)
    noise_db = float(np.median(S[:, int(fmin / (proto.spacing / 2)):int(fmax / (proto.spacing / 2))]))
    # per-bin noise -> 2500 Hz: Hann noise bandwidth is 1.5 bins of spacing/2 each
    snr = _snr(E, valid, noise_db) - SNR_OFFSET_DB + 10 * np.log10(0.75 * proto.spacing / 2500) - 0.25
    out: dict[int, Decode] = {}
    half_sym = proto.sps / 2 / FS
    for i in np.nonzero(ok)[0]:
        m91 = int("".join("1" if b else "0" for b in bits[i, :91]), 2)
        n77, crc = m91 >> 14, m91 & 0x3FFF
        if codec.crc14(n77) != crc:
            continue
        if proto is FT4:
            n77 ^= FT4_XOR77
        if n77 == 0:
            continue
        try:
            text = codec.unpack(n77, hashes)
        except codec.MessageError:
            continue
        d = Decode(text, int(round(max(-30.0, min(40.0, float(snr[i]))))),
                   round(t0[i] * half_sym - proto.tx_delay, 1),
                   round(float(f0[i]) * proto.spacing / 2, 1), n77)
        prev = out.get(n77)
        if prev is None or d.snr > prev.snr:
            out[n77] = d
    return sorted(out.values(), key=lambda d: d.freq)
