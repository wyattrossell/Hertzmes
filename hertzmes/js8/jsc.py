"""JSC: JS8's dictionary compression. Port of jsc.cpp from JS8Call (GPLv3).

Text is split into dictionary entries (262,144 words, word fragments and single
characters, ordered by how common they are); each entry's number is written as
a variable-length code of 4-bit groups, so common words cost very few bits.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

SIZE = 262144
_B, _S = 4, 7
_C = 16 - _S

_base = [0, _S]
for _ in range(6):
    _base.append(_base[-1] + _S * _C ** (len(_base) - 1))


class _Dictionary:
    def __init__(self):
        raw = zlib.decompress((Path(__file__).parent / "jsc.bin").read_bytes())
        n_words, n_sizes, n_order, n_pre = struct.unpack_from("<IIII", raw, 0)
        p = 16
        lens = raw[p:p + SIZE]
        text = raw[p + SIZE:p + n_words].decode("latin-1")
        p += n_words
        self.map_size = raw[p:p + SIZE]              # characters JS8Call consumes per entry
        list_size = raw[p + SIZE:p + n_sizes]
        p += n_sizes
        self.order = struct.unpack_from(f"<{SIZE}I", raw, p)     # search order -> entry number
        p += n_order
        chars = raw[p:p + 103].decode("latin-1")
        nums = struct.unpack_from("<206I", raw, p + 103)
        self.prefix = {ch: (nums[2 * i], nums[2 * i + 1]) for i, ch in enumerate(chars)}
        self.words = []
        at = 0
        for n in lens:
            self.words.append(text[at:at + n])
            at += n
        # what each search position compares against -> the positions holding it
        self.key_pos: dict[str, list[int]] = {}
        self.exact_pos: dict[str, list[int]] = {}
        for pos, index in enumerate(self.order):
            word, size = self.words[index], list_size[pos]
            if size <= len(word):
                self.key_pos.setdefault(word[:size], []).append(pos)
            else:                                    # compares past the end: whole word only
                self.exact_pos.setdefault(word, []).append(pos)
        self.chars = "".join(self.prefix)


_dict: _Dictionary | None = None


def dictionary() -> _Dictionary:
    global _dict
    if _dict is None:
        _dict = _Dictionary()
    return _dict


def lookup(w: str) -> int | None:
    """Entry number of the dictionary entry that JS8Call would match at the start
    of w: the first one, in its search order, that w begins with."""
    d = dictionary()
    pre = d.prefix.get(w[0])
    if pre is None:
        return None
    count, start = pre
    if count == 1:
        return d.order[start]
    best = None
    for k in range(1, len(w) + 1):
        for pos in d.key_pos.get(w[:k], ()):
            if start <= pos < start + count and (best is None or pos < best):
                best = pos
    for pos in d.exact_pos.get(w, ()):
        if start <= pos < start + count and (best is None or pos < best):
            best = pos
    return None if best is None else d.order[best]


def _bits(value: int, width: int) -> list[int]:
    n = max(width, value.bit_length())
    return [(value >> (n - 1 - i)) & 1 for i in range(n)]


def codeword(index: int, separate: bool) -> list[int]:
    out = _bits(((index % _S) << 1) + int(separate), _B + 1)
    x = index // _S
    while x > 0:
        x -= 1
        out = _bits((x % _C) + _S, _B) + out
        x //= _C
    return out


def compress(text: str) -> list[tuple[list[int], int]]:
    """[(bits, characters of text consumed)] for each dictionary entry used."""
    d = dictionary()
    out = []
    words = text.split(" ")
    for i, w in enumerate(words):
        last_word = i == len(words) - 1
        is_space = False
        if not w and not last_word:
            w, is_space = " ", True
        while w:
            index = lookup(w)
            if index is None:
                break
            size = d.map_size[index]
            w = w[size:]
            space = (not w) and not is_space and not last_word
            out.append((codeword(index, space), size + (1 if space else 0)))
    return out


def decompress(bits: list[int]) -> str:
    d = dictionary()
    groups: list[int] = []
    separators: list[int] = []
    i, count = 0, len(bits)
    while i + 4 <= count:
        v = (bits[i] << 3) | (bits[i + 1] << 2) | (bits[i + 2] << 1) | bits[i + 3]
        groups.append(v)
        i += 4
        if v < _S:
            if count - i > 0 and bits[i]:
                separators.append(len(groups) - 1)
            i += 1
    out = []
    start = 0
    while start < len(groups):
        k = j = 0
        while start + k < len(groups) and groups[start + k] >= _S:
            j = j * _C + (groups[start + k] - _S)
            k += 1
        if j >= SIZE or start + k >= len(groups) or k >= len(_base):
            break
        j = j * _S + groups[start + k] + _base[k]
        if j >= SIZE:
            break
        out.append(d.words[j])
        if separators and separators[0] == start + k:
            out.append(" ")
            separators.pop(0)
        start += k + 1
    return "".join(out)


def valid_chars() -> str:
    """Every character the dictionary can encode."""
    return dictionary().chars
