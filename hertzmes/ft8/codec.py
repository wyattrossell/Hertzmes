"""FT8 / FT4 message packing, error-correction coding and waveform synthesis.

Follows the published WSJT-X protocol; packing rules ported from ft8_lib by
Karlis Goba (MIT licence). A message is 77 bits, plus a 14-bit CRC, expanded to
174 bits by an LDPC code and sent as 8-tone (FT8) or 4-tone (FT4) GFSK.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

from ..dsp import FS
from .tables import (FT4_COSTAS, FT4_GRAY, FT4_XOR77, FT8_COSTAS, FT8_GRAY, LDPC_GENERATOR)

NTOKENS = 2063592
MAX22 = 4194304
MAXGRID4 = 32400

A_FULL = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ+-./?"       # free text, 42 symbols
A_CALL = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ/"           # hashed calls, 38 symbols
A_SP_ALNUM = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
A_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
A_NUM = "0123456789"
A_SP_LET = " ABCDEFGHIJKLMNOPQRSTUVWXYZ"


@dataclass(frozen=True)
class Protocol:
    name: str
    slot: float              # seconds per transmit/receive period
    sps: int                 # samples per symbol at 12 kHz
    tones: int
    nsym: int                # channel symbols
    bt: float                # GFSK shaping
    tx_delay: float          # nominal start of the signal within the slot

    @property
    def spacing(self) -> float:
        return FS / self.sps

    @property
    def duration(self) -> float:
        return self.nsym * self.sps / FS

    @property
    def bandwidth(self) -> float:
        return self.tones * self.spacing


FT8 = Protocol("FT8", 15.0, 1920, 8, 79, 2.0, 0.5)
FT4 = Protocol("FT4", 7.5, 576, 4, 105, 1.0, 0.5)
PROTOCOLS = {"FT8": FT8, "FT4": FT4}

# symbol index -> role, for both directions
FT8_SYNC_POS = tuple(g * 36 + i for g in range(3) for i in range(7))
FT8_DATA_POS = tuple(i for i in range(79) if i not in FT8_SYNC_POS)
FT4_SYNC_POS = tuple(1 + g * 33 + i for g in range(4) for i in range(4))
FT4_DATA_POS = tuple(i for i in range(1, 104) if i not in FT4_SYNC_POS)


class MessageError(ValueError):
    pass


# ---- callsign hashing -------------------------------------------------------
class CallHash:
    """Remembers callsigns heard so hashed references to them can be shown in full."""

    def __init__(self):
        self._by22: dict[int, str] = {}

    @staticmethod
    def n22(call: str) -> int:
        n58 = 0
        for ch in call[:11].ljust(11):
            j = A_CALL.find(ch)
            if j < 0:
                raise MessageError(f"bad character in callsign {call!r}")
            n58 = n58 * 38 + j
        return ((47055833459 * n58) >> (64 - 22)) & 0x3FFFFF

    def save(self, call: str) -> None:
        try:
            self._by22[self.n22(call)] = call
        except MessageError:
            pass

    def lookup(self, value: int, bits: int) -> str:
        if bits == 22:
            call = self._by22.get(value)
        else:
            call = next((c for h, c in self._by22.items() if h >> (22 - bits) == value), None)
        return f"<{call}>" if call else "<...>"


# ---- field packing -------------------------------------------------------------
def _pack_basecall(call: str) -> int:
    n = len(call)
    c6 = None
    if n > 2:
        if call.startswith("3DA0") and 4 < n <= 7:
            c6 = "3D0" + call[4:]
        elif call.startswith("3X") and call[2].isalpha() and n <= 7:
            c6 = "Q" + call[2:]
        elif call[2].isdigit() and n <= 6:
            c6 = call
        elif call[1].isdigit() and n <= 5:
            c6 = " " + call
    if c6 is None:
        return -1
    c6 = c6.ljust(6)
    idx = [A_SP_ALNUM.find(c6[0]), A_ALNUM.find(c6[1]), A_NUM.find(c6[2]),
           A_SP_LET.find(c6[3]), A_SP_LET.find(c6[4]), A_SP_LET.find(c6[5])]
    if min(idx) < 0:
        return -1
    v = idx[0]
    for i, base in zip(idx[1:], (36, 10, 27, 27, 27)):
        v = v * base + i
    return v


def _pack28(call: str, hashes: CallHash | None) -> tuple[int, int]:
    """Returns (n28, ip) where ip flags a /R or /P suffix."""
    if call == "DE":
        return 0, 0
    if call == "QRZ":
        return 1, 0
    if call == "CQ":
        return 2, 0
    if call.startswith("CQ ") and len(call) < 8:
        mod = call[3:]
        if re.fullmatch(r"\d{3}", mod):
            return 3 + int(mod), 0
        if re.fullmatch(r"[A-Z]{1,4}", mod):
            m = 0
            for ch in mod:
                m = 27 * m + (ord(ch) - 64)
            return 3 + 1000 + m, 0
        raise MessageError(f"bad CQ modifier {mod!r}")
    ip, base = 0, call
    if call.endswith(("/P", "/R")):
        ip, base = 1, call[:-2]
    n = _pack_basecall(base)
    if n >= 0:
        if hashes:
            hashes.save(call)
        return NTOKENS + MAX22 + n, ip
    if 3 <= len(call) <= 11:
        if hashes:
            hashes.save(call)
        return NTOKENS + CallHash.n22(call), 0
    raise MessageError(f"cannot encode callsign {call!r}")


def _unpack28(n28: int, ip: int, i3: int, hashes: CallHash | None) -> str:
    if n28 < NTOKENS:
        if n28 <= 2:
            return ("DE", "QRZ", "CQ")[n28]
        if n28 <= 1002:
            return f"CQ {n28 - 3:03d}"
        if n28 <= 532443:
            n, s = n28 - 1003, ""
            for _ in range(4):
                s = A_SP_LET[n % 27] + s
                n //= 27
            return "CQ " + s.strip()
        raise MessageError("bad token")
    n28 -= NTOKENS
    if n28 < MAX22:
        return hashes.lookup(n28, 22) if hashes else "<...>"
    n = n28 - MAX22
    c = [""] * 6
    for i, alpha in ((5, A_SP_LET), (4, A_SP_LET), (3, A_SP_LET), (2, A_NUM), (1, A_ALNUM),
                     (0, A_SP_ALNUM)):
        c[i] = alpha[n % len(alpha)]
        n //= len(alpha)
    raw = "".join(c)
    if raw.startswith("3D0") and raw[3] != " ":
        call = "3DA0" + raw[3:].strip()
    elif raw[0] == "Q" and raw[1].isalpha():
        call = "3X" + raw[1:].strip()
    else:
        call = raw.strip()
    if len(call) < 3 or " " in call:
        raise MessageError("bad callsign")
    if ip:
        if i3 == 1:
            call += "/R"
        elif i3 == 2:
            call += "/P"
        else:
            raise MessageError("bad suffix flag")
    if hashes:
        hashes.save(call)
    return call


def _pack_grid(extra: str) -> tuple[int, int]:
    """Returns (ir, g15)."""
    if not extra:
        return 0, MAXGRID4 + 1
    special = {"RRR": 2, "RR73": 3, "73": 4}
    if extra in special:
        return 0, MAXGRID4 + special[extra]
    if re.fullmatch(r"[A-R]{2}\d{2}", extra):
        return 0, ((ord(extra[0]) - 65) * 18 + ord(extra[1]) - 65) * 100 + int(extra[2:])
    m = re.fullmatch(r"(R?)([+-]\d{1,2})", extra)
    if m and -30 <= int(m.group(2)) <= 32:
        return (1 if m.group(1) else 0), MAXGRID4 + 35 + int(m.group(2))
    raise MessageError(f"cannot encode {extra!r} as grid or report")


def _unpack_grid(g15: int, ir: int) -> str:
    if g15 <= MAXGRID4:
        n, d = divmod(g15, 100)
        grid = chr(65 + n // 18) + chr(65 + n % 18) + f"{d:02d}"
        return ("R " if ir else "") + grid
    irpt = g15 - MAXGRID4
    if irpt in (1, 2, 3, 4):
        return ("", "RRR", "RR73", "73")[irpt - 1]
    return ("R" if ir else "") + f"{irpt - 35:+03d}"


# ---- whole messages --------------------------------------------------------------
_STD = re.compile(r"^(CQ(?: [A-Z0-9]{1,4})?|[A-Z0-9/<>]+) ([A-Z0-9/<>]+)(?: (\S+))?$")


def pack(text: str, hashes: CallHash | None = None) -> int:
    """Message text -> 77-bit payload. Tries a standard message, then a
    non-standard-callsign message, then 13-character free text."""
    text = " ".join(text.upper().split())
    m = _STD.match(text)
    if m:
        to, de, extra = m.group(1), m.group(2), m.group(3) or ""
        try:
            return _pack_std(to, de, extra, hashes)
        except MessageError:
            pass
        try:
            return _pack_nonstd(to, de, extra, hashes)
        except MessageError:
            pass
    return _pack_free(text)


def _pack_std(to: str, de: str, extra: str, hashes) -> int:
    to_b, de_b = to.strip("<>"), de.strip("<>")
    n28a, ipa = _pack28(to_b, hashes)
    n28b, ipb = _pack28(de_b, hashes)
    i3 = 2 if to_b.endswith("/P") or de_b.endswith("/P") else 1
    if i3 == 2 and (to_b.endswith("/R") or de_b.endswith("/R")):
        raise MessageError("cannot mix /P and /R")
    if n28b < NTOKENS + MAX22 and n28b >= NTOKENS and to_b.startswith("CQ"):
        raise MessageError("CQ with a non-standard call needs a type 4 message")
    ir, g15 = _pack_grid(extra)
    return ((n28a << 1 | ipa) << 48) | ((n28b << 1 | ipb) << 19) | (ir << 18) | (g15 << 3) | i3


def _pack58(call: str) -> int:
    n = 0
    for ch in call:
        j = A_CALL.find(ch)
        if j < 0:
            raise MessageError(f"bad character in callsign {call!r}")
        n = n * 38 + j
    return n


def _pack_nonstd(to: str, de: str, extra: str, hashes) -> int:
    icq = 1 if to == "CQ" or to.startswith("CQ ") else 0
    to_b, de_b = to.strip("<>"), de.strip("<>")
    if len(de_b) < 3 or len(de_b) > 11 or (not icq and not 3 <= len(to_b) <= 11):
        raise MessageError("callsign length")
    if icq:
        iflip, n12, call58 = 0, 0, de_b
    else:
        iflip = 1 if de.startswith("<") else 0
        call12, call58 = (de_b, to_b) if iflip else (to_b, de_b)
        n12 = CallHash.n22(call12) >> 10
        if hashes:
            hashes.save(call12)
    if hashes:
        hashes.save(call58)
    nrpt = 0 if icq else {"RRR": 1, "RR73": 2, "73": 3}.get(extra, 0)
    if extra and not nrpt:
        raise MessageError("type 4 messages cannot carry a grid or report")
    return (n12 << 65) | (_pack58(call58) << 7) | (iflip << 6) | (nrpt << 4) | (icq << 3) | 4


def _pack_free(text: str) -> int:
    if len(text) > 13:
        raise MessageError("free text is limited to 13 characters")
    n = 0
    for ch in text.ljust(13):
        j = A_FULL.find(ch)
        if j < 0:
            raise MessageError(f"character {ch!r} cannot be sent in free text")
        n = n * 42 + j
    return n << 6


def unpack(n77: int, hashes: CallHash | None = None) -> str:
    """77-bit payload -> message text. Raises MessageError for invalid contents."""
    i3 = n77 & 7
    n3 = (n77 >> 3) & 7
    if i3 == 0:
        if n3 == 0:
            n, s = n77 >> 6, ""
            for _ in range(13):
                s = A_FULL[n % 42] + s
                n //= 42
            if n:
                raise MessageError("free text overflow")
            return s.strip()
        if n3 == 5:
            return f"<telemetry {n77 >> 6:018X}>"
        raise MessageError(f"unsupported message type 0.{n3}")
    if i3 in (1, 2):
        n29a, n29b = n77 >> 48, (n77 >> 19) & 0x1FFFFFFF
        to = _unpack28(n29a >> 1, n29a & 1, i3, hashes)
        de = _unpack28(n29b >> 1, n29b & 1, i3, hashes)
        if de in ("DE", "QRZ") or de.startswith("CQ"):
            raise MessageError("token in sender position")
        extra = _unpack_grid((n77 >> 3) & 0x7FFF, (n77 >> 18) & 1)
        return f"{to} {de} {extra}".strip()
    if i3 == 4:
        n58 = (n77 >> 7) & ((1 << 58) - 1)
        s = ""
        for _ in range(11):
            s = A_CALL[n58 % 38] + s
            n58 //= 38
        plain = s.strip()
        if len(plain) < 3 or " " in plain:
            raise MessageError("bad callsign")
        if hashes:
            hashes.save(plain)
        iflip, nrpt, icq = (n77 >> 6) & 1, (n77 >> 4) & 3, (n77 >> 3) & 1
        if icq:
            return f"CQ {plain}"
        hashed = hashes.lookup(n77 >> 65, 12) if hashes else "<...>"
        to, de = (plain, hashed) if iflip else (hashed, plain)
        return f"{to} {de} {('', 'RRR', 'RR73', '73')[nrpt]}".strip()
    raise MessageError(f"unsupported message type {i3}")


# ---- CRC and LDPC -------------------------------------------------------------------
def crc14(n77: int) -> int:
    """CRC over the message zero-extended to 82 bits."""
    rem = 0
    data = n77 << 5
    for i in range(81, -1, -1):
        top = ((rem >> 13) ^ (data >> i)) & 1
        rem = (rem << 1) & 0x3FFF
        if top:
            rem ^= 0x2757
    return rem


def codeword(n77: int) -> np.ndarray:
    """174 code bits (0/1) for a 77-bit payload."""
    m91 = (n77 << 14) | crc14(n77)
    bits = [(m91 >> (90 - i)) & 1 for i in range(91)]
    bits += [bin(g & m91).count("1") & 1 for g in LDPC_GENERATOR]
    return np.array(bits, dtype=np.uint8)


def tones(n77: int, proto: Protocol = FT8) -> np.ndarray:
    """Channel symbols (tone numbers) for a payload."""
    if proto is FT4:
        cw = codeword(n77 ^ FT4_XOR77)          # whitening avoids long runs in CQ messages
        out = np.zeros(105, dtype=np.uint8)
        for g in range(4):
            out[1 + g * 33:5 + g * 33] = FT4_COSTAS[g]
        pairs = cw.reshape(87, 2)
        out[list(FT4_DATA_POS)] = [FT4_GRAY[a * 2 + b] for a, b in pairs]
        return out
    cw = codeword(n77)
    out = np.zeros(79, dtype=np.uint8)
    for g in range(3):
        out[g * 36:g * 36 + 7] = FT8_COSTAS
    triples = cw.reshape(58, 3)
    out[list(FT8_DATA_POS)] = [FT8_GRAY[a * 4 + b * 2 + c] for a, b, c in triples]
    return out


# ---- waveform -------------------------------------------------------------------------
def synth(symbols: np.ndarray, f0: float, proto: Protocol = FT8, amplitude: float = 0.5) -> np.ndarray:
    """GFSK audio at 12 kHz with tone 0 at f0 Hz."""
    sps, n = proto.sps, len(symbols)
    t = np.arange(3 * sps) / sps - 1.5
    k = math.pi * math.sqrt(2 / math.log(2)) * proto.bt
    erf = np.vectorize(math.erf)
    pulse = (erf(k * (t + 0.5)) - erf(k * (t - 0.5))) / 2
    dphi = np.full((n + 2) * sps, 2 * np.pi * f0 / FS)
    peak = 2 * np.pi / sps
    for i, s in enumerate(symbols):
        if s:
            dphi[i * sps:(i + 3) * sps] += peak * s * pulse
    # dummy symbols before and after keep the first and last tones steady
    dphi[:2 * sps] += peak * symbols[0] * pulse[sps:]
    dphi[n * sps:] += peak * symbols[-1] * pulse[:2 * sps]
    phase = np.concatenate([[0.0], np.cumsum(dphi[sps:sps + n * sps - 1])])
    sig = np.sin(phase)
    ramp = sps // 8
    env = (1 - np.cos(np.pi * np.arange(ramp) / ramp)) / 2
    sig[:ramp] *= env
    sig[-ramp:] *= env[::-1]
    return (amplitude * sig).astype(np.float32)


def modulate(text: str, f0: float, proto: Protocol = FT8, amplitude: float = 0.5,
             hashes: CallHash | None = None) -> np.ndarray:
    return synth(tones(pack(text, hashes), proto), f0, proto, amplitude)


def normalise(text: str, hashes: CallHash | None = None) -> str:
    """The text as the far end will read it (or MessageError if it cannot be sent)."""
    return unpack(pack(text, hashes), hashes)
