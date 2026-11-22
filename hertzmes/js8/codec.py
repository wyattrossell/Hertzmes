"""JS8 signal layer: speeds, CRC, LDPC(174,87) coding, tones, and the decoder.

Port of the signal format from JS8Call (GPLv3). A transmission is 79 symbols of
8-tone FSK: three 7-symbol Costas sync blocks around 29 parity symbols and 29
message symbols. The 87 message bits are twelve 6-bit characters, 3 flag bits
and a 12-bit CRC.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..dsp import FS
from ..ft8 import decoder as ftdec
from ..ft8.codec import synth
from .tables import COSTAS_MODIFIED, COSTAS_ORIGINAL, LDPC_CHECKS, LDPC_PARITY

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-+"
SYNC_POS = tuple(g * 36 + i for g in range(3) for i in range(7))
DATA_POS = tuple(i for i in range(79) if i not in SYNC_POS)       # parity symbols, then message


@dataclass(frozen=True)
class Submode:
    name: str
    letter: str              # JS8Call's one-letter name
    sps: int                 # samples per symbol at 12 kHz
    slot: float              # seconds per transmit period
    tx_delay: float          # start of the signal within the period
    costas: tuple
    tones: int = 8
    nsym: int = 79
    bt: float = 2.0

    @property
    def spacing(self) -> float:
        return FS / self.sps

    @property
    def bandwidth(self) -> float:
        return self.tones * self.spacing

    @property
    def duration(self) -> float:
        return self.nsym * self.sps / FS


NORMAL = Submode("NORMAL", "A", 1920, 15.0, 0.5, COSTAS_ORIGINAL)
FAST = Submode("FAST", "B", 1200, 10.0, 0.2, COSTAS_MODIFIED)
TURBO = Submode("TURBO", "C", 600, 6.0, 0.1, COSTAS_MODIFIED)
SLOW = Submode("SLOW", "E", 3840, 30.0, 0.5, COSTAS_MODIFIED)
SUBMODES = {m.name: m for m in (SLOW, NORMAL, FAST, TURBO)}


def crc12(msg75: int) -> int:
    """CRC of the 72 message bits and 3 flag bits (polynomial 0xC06, then XOR 42)."""
    data = msg75 << 13                         # zero-extended to 88 bits, as JS8Call's 11 bytes
    rem = 0
    for i in range(87, -1, -1):
        rem = (rem << 1) | ((data >> i) & 1)
        if rem & 0x1000:
            rem ^= 0x1C06
    return (rem & 0xFFF) ^ 42


def _msg87(frame: str, flags: int) -> int:
    v = 0
    for ch in frame:
        i = ALPHABET.find(ch)
        if i < 0:
            raise ValueError(f"character {ch!r} cannot appear in a JS8 frame")
        v = (v << 6) | i
    if len(frame) != 12:
        raise ValueError("a JS8 frame is 12 characters")
    m75 = (v << 3) | (flags & 7)
    return (m75 << 12) | crc12(m75)


def tones(frame: str, flags: int, mode: Submode = NORMAL) -> np.ndarray:
    """Channel symbols for a 12-character frame and its 3 flag bits."""
    m87 = _msg87(frame, flags)
    parity = [bin(p & m87).count("1") & 1 for p in LDPC_PARITY]
    bits = parity + [(m87 >> (86 - i)) & 1 for i in range(87)]
    out = np.zeros(79, dtype=np.uint8)
    for g in range(3):
        out[g * 36:g * 36 + 7] = mode.costas[g]
    out[list(DATA_POS)] = [bits[i] * 4 + bits[i + 1] * 2 + bits[i + 2] for i in range(0, 174, 3)]
    return out


def modulate(frame: str, flags: int, f0: float, mode: Submode = NORMAL,
             amplitude: float = 0.5) -> np.ndarray:
    return synth(tones(frame, flags, mode), f0, mode, amplitude)


# ---- decoder ------------------------------------------------------------------------
_TABLES = ftdec.ldpc_tables(LDPC_CHECKS)
_MASK = np.array([[bool((tone >> (2 - b)) & 1) for tone in range(8)] for b in range(3)])


@dataclass
class Decoded:
    frame: str               # 12 characters
    flags: int               # first / last / data bits
    snr: int
    dt: float
    freq: float
    mode: Submode


def decode(x: np.ndarray, mode: Submode = NORMAL, fmin: float = 100.0,
           fmax: float = 3100.0) -> list[Decoded]:
    """Every JS8 frame of one speed found in one period of 12 kHz audio."""
    if len(x) < mode.sps * 20:
        return []
    S = ftdec.spectrogram(x, mode)
    pairs = [(g * 36 + i, mode.costas[g][i]) for g in range(3) for i in range(7)]
    t0, f0, _score = ftdec.find_candidates(S, mode, fmin, fmax, pairs=pairs)
    if not len(t0):
        return []
    llr, E, valid = ftdec._soft_bits(S, mode, t0, f0, DATA_POS, _MASK)
    bits, ok = ftdec.ldpc_decode(llr, tables=_TABLES)
    half_bin = mode.spacing / 2
    noise_db = float(np.median(S[:, int(fmin / half_bin):int(fmax / half_bin)]))
    snr = ftdec._snr(E, valid, noise_db) - ftdec.SNR_OFFSET_DB \
        + 10 * np.log10(0.75 * mode.spacing / 2500) - 0.25
    half_sym = mode.sps / 2 / FS
    best: dict[tuple[str, int], Decoded] = {}
    for i in np.nonzero(ok)[0]:
        m87 = int("".join("1" if b else "0" for b in bits[i, 87:]), 2)
        m75, crc = m87 >> 12, m87 & 0xFFF
        if m75 == 0 or crc12(m75) != crc:
            continue
        v, flags = m75 >> 3, m75 & 7
        frame = "".join(ALPHABET[(v >> (66 - 6 * k)) & 63] for k in range(12))
        d = Decoded(frame, flags, int(round(max(-30.0, min(40.0, float(snr[i]))))),
                    round(t0[i] * half_sym - mode.tx_delay, 1),
                    round(float(f0[i]) * half_bin, 1), mode)
        prev = best.get((frame, flags))
        if prev is None or d.snr > prev.snr:
            best[(frame, flags)] = d
    return sorted(best.values(), key=lambda d: d.freq)
