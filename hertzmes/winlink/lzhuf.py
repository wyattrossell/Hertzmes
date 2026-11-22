"""LZHUF compression as used by the binary FBB protocol B2 (Winlink B2F).

Port of the lzhuf package of wl2k-go by Martin Hebnes Pedersen LA5NTA
(https://github.com/la5nta/wl2k-go, MIT licence), which is itself a port of
the lzhuf.c found in JNOS 2 (Yoshizaki / Okumura LZHUF).

Wire layout of a B2 compressed block::

    crc16 (2 bytes, little endian)  CRC of everything that follows
    size  (4 bytes, little endian)  length of the uncompressed data
    LZSS + adaptive Huffman bit stream

The compressor reproduces the reference encoder byte for byte, including its
habit of filling the look-ahead buffer one byte at a time; a different but
still valid match choice would decode fine yet no longer equal the reference
test vectors.
"""

from __future__ import annotations

import struct

from .errors import WinlinkError

_N = 2048                          # ring buffer size
_F = 60                            # look-ahead size (longest match)
_THRESHOLD = 2                     # matches must be longer than this
_NIL = _N                          # "no node" marker in the search tree
_N_CHAR = 256 - _THRESHOLD + _F    # literals plus one code per match length
_T = _N_CHAR * 2 - 1               # size of the Huffman table
_R = _T - 1                        # position of the root
_MAX_FREQ = 0x8000                 # the tree is rebuilt when the root reaches this

# Code for the upper 6 bits of a match position: value and length in bits.
_P_CODE = bytes([
    0x00, 0x20, 0x30, 0x40, 0x50, 0x58, 0x60, 0x68,
    0x70, 0x78, 0x80, 0x88, 0x90, 0x94, 0x98, 0x9C,
    0xA0, 0xA4, 0xA8, 0xAC, 0xB0, 0xB4, 0xB8, 0xBC,
    0xC0, 0xC2, 0xC4, 0xC6, 0xC8, 0xCA, 0xCC, 0xCE,
    0xD0, 0xD2, 0xD4, 0xD6, 0xD8, 0xDA, 0xDC, 0xDE,
    0xE0, 0xE2, 0xE4, 0xE6, 0xE8, 0xEA, 0xEC, 0xEE,
    0xF0, 0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7,
    0xF8, 0xF9, 0xFA, 0xFB, 0xFC, 0xFD, 0xFE, 0xFF,
])
_P_LEN = bytes([
    0x03, 0x04, 0x04, 0x04, 0x05, 0x05, 0x05, 0x05,
    0x05, 0x05, 0x05, 0x05, 0x06, 0x06, 0x06, 0x06,
    0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06,
    0x07, 0x07, 0x07, 0x07, 0x07, 0x07, 0x07, 0x07,
    0x07, 0x07, 0x07, 0x07, 0x07, 0x07, 0x07, 0x07,
    0x07, 0x07, 0x07, 0x07, 0x07, 0x07, 0x07, 0x07,
    0x08, 0x08, 0x08, 0x08, 0x08, 0x08, 0x08, 0x08,
    0x08, 0x08, 0x08, 0x08, 0x08, 0x08, 0x08, 0x08,
])


def _decode_tables() -> tuple[bytes, bytes]:
    """The reference's d_code/d_len tables are the inverse of p_code/p_len:
    every byte that starts with code i maps back to i and its length."""
    d_code, d_len = bytearray(256), bytearray(256)
    for i in range(64):
        for b in range(_P_CODE[i], _P_CODE[i] + (1 << (8 - _P_LEN[i]))):
            d_code[b], d_len[b] = i, _P_LEN[i]
    return bytes(d_code), bytes(d_len)


_D_CODE, _D_LEN = _decode_tables()


def _crc_table() -> list[int]:
    table = []
    for i in range(256):
        c = i << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) if c & 0x8000 else (c << 1)
        table.append(c & 0xFFFF)
    return table


_CRC_TAB = _crc_table()


def crc16(data: bytes) -> int:
    """CRC-CCITT (XModem flavour) with two zero bytes pushed through at the end."""
    tab = _CRC_TAB
    s = 0
    for c in data:
        s = ((s << 8) & 0xFF00) ^ tab[s >> 8] ^ c
    for _ in range(2):
        s = ((s << 8) & 0xFF00) ^ tab[s >> 8]
    return s


class _Huffman:
    """Adaptive Huffman tree shared by the encoder and the decoder."""

    def __init__(self) -> None:
        self.freq = [0] * (_T + 1)
        self.prnt = [0] * (_T + _N_CHAR)   # [T..] locate the leaf of each code
        self.son = [0] * _T
        for i in range(_N_CHAR):
            self.freq[i] = 1
            self.son[i] = i + _T
            self.prnt[i + _T] = i
        i = 0
        for j in range(_N_CHAR, _R + 1):
            self.freq[j] = self.freq[i] + self.freq[i + 1]
            self.son[j] = i
            self.prnt[i] = self.prnt[i + 1] = j
            i += 2
        self.freq[_T] = 0xFFFF             # sentinel, never exceeded
        self.prnt[_R] = 0

    def _reconst(self) -> None:
        freq, son, prnt = self.freq, self.son, self.prnt
        # Collect the leaves in the first half of the table, halving their counts.
        j = 0
        for i in range(_T):
            if son[i] >= _T:
                freq[j] = (freq[i] + 1) // 2
                son[j] = son[i]
                j += 1
        # Rebuild the internal nodes, keeping the table sorted by frequency.
        i = 0
        for j in range(_N_CHAR, _T):
            f = freq[i] + freq[i + 1]
            freq[j] = f
            k = j
            while f < freq[k - 1]:
                k -= 1
            freq[k + 1:j + 1] = freq[k:j]
            freq[k] = f
            son[k + 1:j + 1] = son[k:j]
            son[k] = i
            i += 2
        for i in range(_T):
            k = son[i]
            prnt[k] = i
            if k < _T:
                prnt[k + 1] = i

    def update(self, c: int) -> None:
        """Count one more use of code c and restore the frequency ordering."""
        freq, son, prnt = self.freq, self.son, self.prnt
        if freq[_R] == _MAX_FREQ:
            self._reconst()
        c = prnt[c + _T]
        while True:
            freq[c] += 1
            k = freq[c]
            if c < _R and k > freq[c + 1]:
                # Out of order: swap with the last node of the lower count.
                n = c + 1
                while k > freq[n + 1]:
                    n += 1
                freq[c] = freq[n]
                freq[n] = k
                i = son[c]
                prnt[i] = n
                if i < _T:
                    prnt[i + 1] = n
                j = son[n]
                son[n] = i
                prnt[j] = c
                if j < _T:
                    prnt[j + 1] = c
                son[c] = j
                c = n
            c = prnt[c]
            if c == 0:
                return


class _Encoder:
    def __init__(self) -> None:
        self.h = _Huffman()
        self.text = bytearray(_N + _F - 1)
        self.text[:_N - _F] = b" " * (_N - _F)
        self.dad = [_NIL] * (_N + 1)
        self.lson = [0] * (_N + 1)
        self.rson = [0] * (_N + 257)
        for i in range(_N + 1, _N + 257):
            self.rson[i] = _NIL            # one tree root per first byte
        self.match_len = 0
        self.match_pos = 0
        self.out = bytearray()
        self._acc = 0                      # bits not yet written out
        self._nbits = 0

    # -- binary search trees over the ring buffer ------------------------
    def insert(self, r: int) -> None:
        """Add the string at r to the tree and note the longest match found."""
        text, dad, lson, rson = self.text, self.dad, self.lson, self.rson
        cmp = 1
        p = _N + 1 + text[r]
        rson[r] = lson[r] = _NIL
        match_len = 0
        match_pos = self.match_pos
        while True:
            if cmp >= 0:
                if rson[p] != _NIL:
                    p = rson[p]
                else:
                    rson[p] = r
                    dad[r] = p
                    self.match_len, self.match_pos = match_len, match_pos
                    return
            else:
                if lson[p] != _NIL:
                    p = lson[p]
                else:
                    lson[p] = r
                    dad[r] = p
                    self.match_len, self.match_pos = match_len, match_pos
                    return
            i = 1
            cmp = 0
            while i < _F:
                cmp = text[r + i] - text[p + i]
                if cmp:
                    break
                i += 1
            if i > _THRESHOLD:
                if i > match_len:
                    match_pos = ((r - p) & (_N - 1)) - 1
                    match_len = i
                    if match_len >= _F:
                        break
                if i == match_len:
                    c = ((r - p) & (_N - 1)) - 1
                    if c < match_pos:
                        match_pos = c
        self.match_len, self.match_pos = match_len, match_pos
        # A full-length match: the new string replaces the old one in the tree.
        dad[r] = dad[p]
        lson[r] = lson[p]
        rson[r] = rson[p]
        dad[lson[p]] = r
        dad[rson[p]] = r
        if rson[dad[p]] == p:
            rson[dad[p]] = r
        else:
            lson[dad[p]] = r
        dad[p] = _NIL

    def delete(self, p: int) -> None:
        dad, lson, rson = self.dad, self.lson, self.rson
        if dad[p] == _NIL:
            return                         # not in the tree
        if rson[p] == _NIL:
            q = lson[p]
        elif lson[p] == _NIL:
            q = rson[p]
        else:
            q = lson[p]
            if rson[q] != _NIL:
                while rson[q] != _NIL:
                    q = rson[q]
                rson[dad[q]] = lson[q]
                dad[lson[q]] = dad[q]
                lson[q] = lson[p]
                dad[lson[p]] = q
            rson[q] = rson[p]
            dad[rson[p]] = q
        dad[q] = dad[p]
        if rson[dad[p]] == p:
            rson[dad[p]] = q
        else:
            lson[dad[p]] = q
        dad[p] = _NIL

    # -- bit output ----------------------------------------------------------
    def put(self, nbits: int, code: int) -> None:
        """Append the low nbits of code, most significant bit first."""
        acc = (self._acc << nbits) | code
        n = self._nbits + nbits
        while n >= 8:
            n -= 8
            self.out.append((acc >> n) & 0xFF)
        self._acc = acc & ((1 << n) - 1)
        self._nbits = n

    def put_end(self) -> None:
        if self._nbits:
            self.out.append((self._acc << (8 - self._nbits)) & 0xFF)

    def encode_char(self, c: int) -> None:
        # Walk from the leaf to the root; an odd node is the "1" branch. The
        # reference keeps the code in 16 bits and would garble a longer one;
        # here any length is written correctly (identical output up to 16).
        prnt = self.h.prnt
        code = nbits = 0
        k = prnt[c + _T]
        while True:
            code |= (k & 1) << nbits
            nbits += 1
            k = prnt[k]
            if k == _R:
                break
        self.put(nbits, code)
        self.h.update(c)

    def encode_position(self, pos: int) -> None:
        i = pos >> 6
        self.put(_P_LEN[i], _P_CODE[i] >> (8 - _P_LEN[i]))   # upper 6 bits by table
        self.put(6, pos & 0x3F)                              # lower 6 bits verbatim


def compress(data: bytes) -> bytes:
    """Compress data into a B2 block (crc16 + length + LZHUF stream)."""
    e = _Encoder()
    text = e.text
    r = _N - _F
    s = 0
    length = 0                 # bytes waiting in the look-ahead buffer
    last_match = 0
    n = 0
    size = len(data)

    def encode() -> int:
        if length == 0:
            return last_match
        if e.match_len > length:
            e.match_len = length
        if e.match_len <= _THRESHOLD:
            e.match_len = 1
            e.encode_char(text[r])
        else:
            e.encode_char(255 - _THRESHOLD + e.match_len)
            e.encode_position(e.match_pos)
        return e.match_len

    # Pre-fill the look-ahead buffer, registering a string of the initial
    # space padding for each byte taken (this is what the reference does).
    while n < size and length < _F:
        text[r + length] = data[n]
        n += 1
        length += 1
        e.insert(r - length)
        last_match = 1

    # Steady state: one byte in, one byte out of the look-ahead buffer; then
    # drain what is left once the input is exhausted.
    while length > 0:
        if n < size:
            c = data[n]
            n += 1
            text[s] = c
            if s < _F - 1:
                text[s + _N] = c       # mirror so comparisons need not wrap
            length += 1
        e.insert(r)
        last_match -= 1
        if last_match == 0:
            last_match = encode()
        e.delete(s)
        s = (s + 1) & (_N - 1)
        r = (r + 1) & (_N - 1)
        length -= 1
    e.put_end()

    body = struct.pack("<i", size) + bytes(e.out)
    return struct.pack("<H", crc16(body)) + body


def decompress(data: bytes) -> bytes:
    """Unpack a B2 block, checking its CRC and declared length."""
    if len(data) < 6:
        raise WinlinkError("compressed data is too short")
    (crc,) = struct.unpack_from("<H", data, 0)
    (size,) = struct.unpack_from("<i", data, 2)
    if crc != crc16(data[2:]):
        raise WinlinkError("compressed data failed its checksum")
    if size < 0:
        raise WinlinkError("compressed data has a bad length header")

    h = _Huffman()
    son, update = h.son, h.update
    text = bytearray(b" " * _N)
    r = _N - _F
    out = bytearray()
    bp = 6 * 8                 # bit position in data
    try:
        while len(out) < size:
            c = son[_R]
            while c < _T:      # root to leaf: bit 0 = smaller child
                c = son[c + ((data[bp >> 3] >> (7 - (bp & 7))) & 1)]
                bp += 1
            c -= _T
            update(c)
            if c < 256:
                out.append(c)
                text[r] = c
                r = (r + 1) & (_N - 1)
                continue
            # A match: 8 bits pick the upper part of the position from the
            # table, the remaining bits of that code plus 6 more follow.
            i = 0
            for _ in range(8):
                i = (i << 1) | ((data[bp >> 3] >> (7 - (bp & 7))) & 1)
                bp += 1
            upper = _D_CODE[i] << 6
            for _ in range(_D_LEN[i] - 2):
                i = (i << 1) | ((data[bp >> 3] >> (7 - (bp & 7))) & 1)
                bp += 1
            src = r - (upper | (i & 0x3F)) - 1
            for k in range(c - 255 + _THRESHOLD):
                b = text[(src + k) & (_N - 1)]
                out.append(b)
                text[r] = b
                r = (r + 1) & (_N - 1)
    except IndexError:
        raise WinlinkError("compressed data ends too early") from None
    if len(out) != size:
        raise WinlinkError("compressed data does not match its length header")
    return bytes(out)
