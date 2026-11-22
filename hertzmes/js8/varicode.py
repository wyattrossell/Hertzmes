"""JS8 frame packing. Port of varicode.cpp and decodedtext.cpp from JS8Call (GPLv3).

Every transmission carries 72 bits, written here as the 12-character string
JS8Call uses internally (6 bits per character), plus 3 flag bits sent beside it.
A message is one or more frames:

    heartbeat / CQ       callsign + grid
    compound             long or unusual callsign (+ grid or command)
    directed             from-call, to-call, command (SNR?, GRID?, MSG, ...)
    data                 free text, Huffman or dictionary compressed
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import jsc
from .tables import BASECALLS, CQS, DIRECTED_CMDS, HUFFMAN

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ+-./?"             # checksums
ALPHABET72 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-+/?."
ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ /@"                   # callsigns and grids

# flag bits sent with each frame
FLAG_FIRST, FLAG_LAST, FLAG_DATA = 1, 2, 4
# frame types (first three bits of a non-data frame)
HEARTBEAT, COMPOUND, COMPOUND_DIRECTED, DIRECTED, DATA, DATA_COMPRESSED = 0, 1, 2, 3, 4, 6

NBASECALL = 37 * 36 * 10 * 27 * 27 * 27
NBASEGRID = 180 * 180
NUSERGRID = NBASEGRID + 10
NMAXGRID = (1 << 15) - 1
_BASECALL_NUM = {name: NBASECALL + n for name, n in BASECALLS.items()}
_BASECALL_NAME = {v: k for k, v in _BASECALL_NUM.items()}
_CMD_NAME: dict[int, str] = {}
for _k in sorted(DIRECTED_CMDS):                    # first spelling in sort order, as QMap::key
    _CMD_NAME.setdefault(DIRECTED_CMDS[_k], _k)
_SNR_CMDS = {25, 29}
_BUFFERED_CMDS = {5, 9, 10, 11, 12, 13, 15, 24}
_CHECKSUM_CMDS = {5: 16, 9: 16, 10: 16, 11: 16, 12: 16, 13: 16, 15: 0, 24: 16}
AUTOREPLY_CMDS = {0, 2, 3, 4, 6, 9, 10, 11, 12, 13, 14, 16, 30}
_HUFF_DECODE = {v: k for k, v in HUFFMAN.items()}

_GRID = r"(?P<grid>[A-X]{2}[0-9]{2}(?:[A-X]{2}(?:[0-9]{2})?)*)+"
_BASE_CALL = (r"(?P<callsign>\b(?P<base>([0-9A-Z])?([0-9A-Z])([0-9])([A-Z])?([A-Z])?([A-Z])?)"
              r"(?P<portable>[/][P])?\b)")
_COMPOUND_CALL = (r"(?P<callsign>(?:[@]?|\b)(?P<extended>[A-Z0-9\/@][A-Z0-9\/]{0,2}[\/]?"
                  r"[A-Z0-9\/]{0,3}[\/]?[A-Z0-9\/]{0,3})\b)")
_PACK_CALL = re.compile(r"([0-9A-Z ])([0-9A-Z])([0-9])([A-Z ])([A-Z ])([A-Z ])")
_CALL = r"(?P<callsign>[@]?[A-Z0-9/]+)"
_CMD = (r"(?P<cmd>\s?(?:AGN[?]|QSL[?]|HW CPY[?]|MSG TO[:]|SNR[?]|INFO[?]|GRID[?]|STATUS[?]|"
        r"QUERY MSGS[?]|HEARING[?]|(?:(?:STATUS|HEARING|QUERY CALL|QUERY MSGS|QUERY|CMD|MSG|NACK|"
        r"ACK|73|YES|NO|HEARTBEAT SNR|SNR|QSL|RR|SK|FB|INFO|GRID|DIT DIT)(?=[ ]|$))|[?> ]))?")
_OPT_GRID = r"(?P<grid>\s?[A-R]{2}[0-9]{2})?"
_NUM = r"(?P<num>(?<=SNR)\s?[-+]?(?:3[01]|[0-2]?[0-9]))?"
_DIRECTED_RE = re.compile("^" + _CALL + _CMD + _NUM)
_HEARTBEAT_RE = re.compile(
    r"^\s*(?P<callsign>[@](?:ALLCALL|HB)\s+)?(?P<type>CQ CQ CQ|CQ DX|CQ QRP|CQ CONTEST|CQ FIELD|"
    r"CQ FD|CQ CQ|CQ|HB|HEARTBEAT(?!\s+SNR))(?:\s(?P<grid>[A-R]{2}[0-9]{2}))?\b")
_COMPOUND_RE = re.compile(r"^\s*[`]" + _CALL + "(?P<extra>" + _OPT_GRID + _CMD + _NUM + ")")
_HAS_CALL_SHAPE = re.compile(r"[0-9][A-Z]|[A-Z][0-9]")


# ---- 72-bit frames as 12 characters ---------------------------------------------
def pack72(value: int) -> str:
    return "".join(ALPHABET72[(value >> (66 - 6 * i)) & 63] for i in range(12))


def unpack72(text: str) -> int | None:
    v = 0
    for ch in text:
        i = ALPHABET72.find(ch)
        if i < 0 or i > 63:
            return None
        v = (v << 6) | i
    return v if len(text) == 12 else None


def _to_bits(value: int, width: int) -> list[int]:
    return [(value >> (width - 1 - i)) & 1 for i in range(width)]


def _from_bits(bits) -> int:
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return v


# ---- checksums ----------------------------------------------------------------------
def _crc16_kermit(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc


def _pack16(v: int) -> str:
    return ALPHABET[v // (41 * 41)] + ALPHABET[(v // 41) % 41] + ALPHABET[v % 41]


def checksum16(text: str) -> str:
    return _pack16(_crc16_kermit(text.encode("latin-1", "replace")))


def checksum16_valid(checksum: str, text: str) -> bool:
    return checksum16(text) == checksum


# ---- callsigns -------------------------------------------------------------------------
def pack_callsign(value: str) -> tuple[int, bool]:
    """28-bit standard callsign. Returns (number, portable); number 0 = cannot pack."""
    call = value.upper().strip()
    if call in _BASECALL_NUM:
        return _BASECALL_NUM[call], False
    portable = False
    if call.endswith("/P"):
        call, portable = call[:-2], True
    if call.startswith("3DA0"):
        call = "3D0" + call[4:]
    if call.startswith("3X") and len(call) > 2 and "A" <= call[2] <= "Z":
        call = "Q" + call[2:]
    n = len(call)
    if n < 2 or n > 6:
        return 0, portable
    perms = [call]
    if n == 2:
        perms.append(" " + call + "   ")
    elif n == 3:
        perms += [" " + call + "  ", call + "   "]
    elif n == 4:
        perms += [" " + call + " ", call + "  "]
    elif n == 5:
        perms += [" " + call, call + " "]
    matched = ""
    for p in perms:
        m = _PACK_CALL.search(p)
        if m:
            matched = m.group(0)
    if len(matched) < 6:
        return 0, portable
    v = ALNUM.index(matched[0])
    v = 36 * v + ALNUM.index(matched[1])
    v = 10 * v + ALNUM.index(matched[2])
    for ch in matched[3:]:
        v = 27 * v + ALNUM.index(ch) - 10
    return v, portable


def unpack_callsign(value: int, portable: bool) -> str:
    if value in _BASECALL_NAME:
        return _BASECALL_NAME[value]
    w = [""] * 6
    for i in (5, 4, 3):
        w[i] = ALNUM[value % 27 + 10]
        value //= 27
    w[2] = ALNUM[value % 10]
    value //= 10
    w[1] = ALNUM[value % 36]
    value //= 36
    w[0] = ALNUM[value] if value < len(ALNUM) else " "
    call = "".join(w)
    if call.startswith("3D0"):
        call = "3DA0" + call[3:]
    if call.startswith("Q") and "A" <= call[1] <= "Z":
        call = "3X" + call[1:]
    if portable:
        call = call.strip() + "/P"
    return call.strip()


def pack_alnum50(value: str) -> int:
    """Up to 11 characters of callsign with '/' allowed at two fixed places."""
    word = re.sub(r"[^A-Z0-9 /@]", "", value)
    if len(word) > 3 and word[3] != "/":
        word = word[:3] + " " + word[3:]
    if len(word) > 7 and word[7] != "/":
        word = word[:7] + " " + word[7:]
    word = word.ljust(11)
    idx = [ALNUM.index(ch) for ch in word[:11]]
    v = idx[0]
    v = v * 38 + idx[1]
    v = v * 38 + idx[2]
    v = v * 2 + (word[3] == "/")
    v = v * 38 + idx[4]
    v = v * 38 + idx[5]
    v = v * 38 + idx[6]
    v = v * 2 + (word[7] == "/")
    v = v * 38 + idx[8]
    v = v * 38 + idx[9]
    v = v * 38 + idx[10]
    return v


def unpack_alnum50(packed: int) -> str:
    w = [""] * 11
    for i in (10, 9, 8):
        w[i] = ALNUM[packed % 38]
        packed //= 38
    w[7] = "/" if packed % 2 else " "
    packed //= 2
    for i in (6, 5, 4):
        w[i] = ALNUM[packed % 38]
        packed //= 38
    w[3] = "/" if packed % 2 else " "
    packed //= 2
    for i in (2, 1):
        w[i] = ALNUM[packed % 38]
        packed //= 38
    w[0] = ALNUM[packed % 39]
    return "".join(w).replace(" ", "")


def _valid_compound(call: str) -> bool:
    if len(call) - call.count("/") > 9:
        return False
    if "/" in call:
        return call[:call.index("/")] not in _BASECALL_NUM
    if call.startswith("@"):
        return True
    return len(call) > 2 and bool(_HAS_CALL_SHAPE.search(call))


def _full(pattern: str, call: str):
    m = re.search(pattern, call)
    return m if m and len(m.group(0)) == len(call) else None


def is_valid_callsign(call: str) -> tuple[bool, bool]:
    """(valid, is_compound)"""
    if call in _BASECALL_NUM:
        return True, False
    if _full(_BASE_CALL, call):
        return len(call) > 2 and bool(_HAS_CALL_SHAPE.search(call)), False
    m = _full("^" + _COMPOUND_CALL, call)
    if m:
        ok = _valid_compound(m.group(0))
        return ok, ok
    return False, False


def is_compound_callsign(call: str) -> bool:
    if call in _BASECALL_NUM and not call.startswith("@"):
        return False
    if _full(_BASE_CALL, call):
        return False
    m = _full("^" + _COMPOUND_CALL, call)
    return bool(m) and _valid_compound(m.group(0))


def parse_callsigns(text: str) -> list[str]:
    out = []
    for m in re.finditer(_COMPOUND_CALL, text):
        call = m.group("callsign").strip()
        if is_valid_callsign(call)[0] and not re.search(_GRID, call):
            out.append(call)
    return out


# ---- grids ----------------------------------------------------------------------------
def _deg2grid(dlong: float, dlat: float) -> str:
    if dlong < -180:
        dlong += 360
    if dlong > 180:
        dlong -= 360
    nlong = int(60.0 * (180.0 - dlong) / 5)
    n1 = nlong // 240
    n2 = (nlong - 240 * n1) // 24
    nlat = int(60.0 * (dlat + 90) / 2.5)
    m1 = nlat // 240
    m2 = (nlat - 240 * m1) // 24
    return chr(65 + n1) + chr(65 + m1) + chr(48 + n2) + chr(48 + m2)


def pack_grid(value: str) -> int:
    g = value.strip().upper()
    if len(g) < 4:
        return NMAXGRID
    dlong = (180 - 20 * (ord(g[0]) - 65)) - 2 * (ord(g[2]) - 48) - 5 * 12.5 / 60.0
    dlat = -90 + 10 * (ord(g[1]) - 65) + (ord(g[3]) - 48) + 2.5 * 12.5 / 60.0
    return ((int(dlong) + 180) // 2) * 180 + int(dlat + 90)


def unpack_grid(value: int) -> str:
    if value > NBASEGRID:
        return ""
    return _deg2grid(float(value // 180 * 2 - 180 + 2), float(value % 180 - 90))


# ---- commands ---------------------------------------------------------------------------
def format_snr(snr: int) -> str:
    if snr < -60 or snr > 60:
        return ""
    return f"+{snr:02d}" if snr >= 0 else f"-{-snr:02d}"


def _pack_num(num: str) -> tuple[int, bool]:
    num = num.strip()
    if not re.fullmatch(r"[-+]?\d+", num):
        return 0, False
    return max(-30, min(int(num), 31)) + 31, True


def _pack_cmd(cmd: int, num: int) -> int:
    name = _CMD_NAME.get(cmd, "")
    if DIRECTED_CMDS.get(name) in _SNR_CMDS:
        return ((2 | (name == " HEARTBEAT SNR")) << 6) + (num & 63)
    return cmd & 127


def _unpack_cmd(value: int) -> tuple[int, int]:
    if value & 0x80:
        return (29 if value & 0x40 else 25), value & 63
    return value & 127, 0


def is_buffered(cmd: str) -> bool:
    return cmd in DIRECTED_CMDS and (" " in cmd or DIRECTED_CMDS[cmd] in _BUFFERED_CMDS)


# ---- frames: heartbeat and compound ---------------------------------------------------------
def _pack_compound_frame(call: str, ftype: int, num: int, bits3: int) -> str:
    packed = pack_alnum50(call)
    if packed == 0:
        return ""
    return pack72((ftype << 69) | (packed << 19) | ((num & 0xFFFF) << 3) | (bits3 & 7))


def _unpack_compound_frame(text: str):
    v = unpack72(text)
    if v is None:
        return None
    ftype = v >> 69
    if ftype in (DATA, DIRECTED) or ftype > 3:
        return None
    return ftype, unpack_alnum50((v >> 19) & ((1 << 50) - 1)), (v >> 3) & 0xFFFF, v & 7


def pack_heartbeat(text: str, mycall: str) -> tuple[str, int]:
    """Returns (frame, characters of text consumed)."""
    m = _HEARTBEAT_RE.match(text)
    if not m or not mycall:
        return "", 0
    grid, kind = m.group("grid") or "", m.group("type")
    extra = pack_grid(grid) if len(grid) == 4 else NMAXGRID
    number = 0
    if kind.startswith("CQ"):
        extra |= 1 << 15
        number = next((k for k, v in CQS.items() if v == kind), 0)
    frame = _pack_compound_frame(mycall, HEARTBEAT, extra, number)
    return (frame, len(m.group(0))) if frame else ("", 0)


def pack_compound(text: str) -> tuple[str, int]:
    m = _COMPOUND_RE.match(text)
    if not m or not m.group("callsign"):
        return "", 0
    cmd, grid, num = m.group("cmd") or "", m.group("grid") or "", (m.group("num") or "").strip()
    ftype, extra = COMPOUND, NMAXGRID
    if cmd and cmd in DIRECTED_CMDS:
        extra = NUSERGRID + _pack_cmd(DIRECTED_CMDS[cmd], _pack_num(num)[0])
        ftype = COMPOUND_DIRECTED
    elif grid:
        extra = pack_grid(grid)
    return _pack_compound_frame(m.group("callsign"), ftype, extra, 0), len(m.group(0))


# ---- frames: directed ---------------------------------------------------------------------------
@dataclass
class DirectedInfo:
    to: str = ""
    to_compound: bool = False
    cmd: str = ""
    num: str = ""


def pack_directed(text: str, mycall: str) -> tuple[str, int, DirectedInfo]:
    info = DirectedInfo()
    m = _DIRECTED_RE.match(text)
    if not m:
        return "", 0, info
    sender = "<....>" if is_compound_callsign(mycall) else mycall
    to, cmd, num = m.group("callsign"), m.group("cmd") or "", m.group("num") or ""
    if not cmd:
        return "", 0, info
    valid, to_compound = is_valid_callsign(to)
    if to == mycall or not valid:
        return "", 0, info
    info.to, info.to_compound = to, to_compound
    if to_compound:
        to = "<....>"
    if cmd not in DIRECTED_CMDS and cmd.strip() not in DIRECTED_CMDS:
        return "", 0, info
    inum, num_ok = _pack_num(num)
    if num_ok:
        info.num = num
    packed_from, portable_from = pack_callsign(sender)
    packed_to, portable_to = pack_callsign(to)
    if packed_from == 0 or packed_to == 0:
        return "", 0, info
    cmd_out, packed_cmd = "", 0
    if cmd in DIRECTED_CMDS:
        cmd_out, packed_cmd = cmd, DIRECTED_CMDS[cmd]
    if cmd.strip() in DIRECTED_CMDS:
        cmd_out, packed_cmd = cmd.strip(), DIRECTED_CMDS[cmd.strip()]
    info.cmd = cmd_out
    extra = (int(portable_from) << 7) + (int(portable_to) << 6) + inum
    v = (DIRECTED << 69) | (packed_from << 41) | (packed_to << 13) | ((packed_cmd % 32) << 8) | extra
    return pack72(v), len(m.group(0)), info


# ---- frames: data ----------------------------------------------------------------------------------
def _fill(bits: list[int]) -> str:
    """Pad to 72 bits with a 0 then 1s, so the receiver can find the end."""
    pad = 72 - len(bits)
    bits = bits + [0] + [1] * (pad - 1) if pad else bits
    return pack72(_from_bits(bits))


def _pack_huff(text: str, prefix: list[int]) -> tuple[str, int]:
    if any(ch.upper() not in HUFFMAN for ch in text):
        return "", 0
    bits, used = list(prefix), 0
    for ch in text:
        code = HUFFMAN.get(ch)
        if code is None:               # not upper case: JS8Call skips it without counting
            continue
        if len(bits) + len(code) < 72:
            bits += [int(b) for b in code]
            used += 1
            continue
        break
    return _fill(bits), used


def _pack_jsc(text: str, prefix: list[int]) -> tuple[str, int]:
    bits, used = list(prefix), 0
    for code, chars in jsc.compress(text):
        if len(bits) + len(code) < 72:
            bits += code
            used += chars
            continue
        break
    return _fill(bits), used


def pack_data(text: str) -> tuple[str, int]:
    """Normal-speed data frame: whichever of Huffman or dictionary packs more text."""
    huff, n_huff = _pack_huff(text, [1, 0])
    comp, n_comp = _pack_jsc(text, [1, 1])
    return (huff, n_huff) if n_huff > n_comp else (comp, n_comp)


def pack_fast_data(text: str) -> tuple[str, int]:
    """Data frame for the other speeds: all 72 bits are dictionary-compressed text."""
    return _pack_jsc(text, [])


def _huff_decode(bits: list[int]) -> str:
    out, code = [], ""
    for b in bits:
        code += "1" if b else "0"
        if code in _HUFF_DECODE:
            out.append(_HUFF_DECODE[code])
            code = ""
        elif len(code) > 8:
            break
    return "".join(out)


def unpack_data(text: str) -> str:
    v = unpack72(text)
    if v is None:
        return ""
    bits = _to_bits(v, 72)
    if not bits[0]:
        return ""
    bits = bits[1:]
    compressed = bits[0]
    n = len(bits) - 1 - bits[::-1].index(0) if 0 in bits else -1
    payload = bits[1:n] if n > 0 else []
    return jsc.decompress(payload) if compressed else _huff_decode(payload)


def unpack_fast_data(text: str) -> str:
    v = unpack72(text)
    if v is None:
        return ""
    bits = _to_bits(v, 72)
    n = len(bits) - 1 - bits[::-1].index(0) if 0 in bits else 0
    return jsc.decompress(bits[:n])


# ---- received frames -----------------------------------------------------------------------------------
@dataclass
class Frame:
    """One decoded transmission, interpreted (JS8Call's DecodedText)."""
    raw: str
    flags: int
    kind: int | None = None           # frame type, or None if it could not be interpreted
    message: str = ""
    is_heartbeat: bool = False
    is_alt: bool = False              # CQ rather than heartbeat
    compound: str = ""                # sender's call when carried by this frame
    extra: str = ""
    directed: list[str] = field(default_factory=list)     # [from, to, cmd, num?]

    @property
    def first(self) -> bool:
        return bool(self.flags & FLAG_FIRST)

    @property
    def last(self) -> bool:
        return bool(self.flags & FLAG_LAST)


def decode_frame(raw: str, flags: int) -> Frame:
    f = Frame(raw, flags, message=raw)
    if len(raw) < 12 or " " in raw:
        return f
    is_data_flag = bool(flags & FLAG_DATA)
    if is_data_flag:
        text = unpack_fast_data(raw)
        if text:
            f.kind, f.message = DATA, text
        return f
    text = unpack_data(raw)
    if text:
        f.kind, f.message = DATA, text
        return f
    comp = _unpack_compound_frame(raw)
    if comp and comp[0] == HEARTBEAT:
        _, call, num, bits3 = comp
        f.kind, f.is_heartbeat, f.compound = HEARTBEAT, True, call
        f.is_alt = bool(num & 0x8000)
        f.extra = unpack_grid(num & 0x7FFF)
        what = f"@ALLCALL {CQS.get(bits3, '')}" if f.is_alt else "@HB HEARTBEAT"
        f.message = f"{call}: {what} {f.extra} "
        return f
    if comp and comp[0] in (COMPOUND, COMPOUND_DIRECTED):
        ftype, call, extra, _bits3 = comp
        parts: list[str] = []
        if extra <= NBASEGRID:
            parts.append(" " + unpack_grid(extra))
        elif NUSERGRID <= extra < NMAXGRID:
            cmd, num = _unpack_cmd(extra - NUSERGRID)
            name = _CMD_NAME.get(cmd, "")
            parts.append(name)
            if cmd in _SNR_CMDS:
                parts.append(format_snr(num - 31))
        f.kind, f.compound, f.extra = ftype, call, " ".join(parts)
        if ftype == COMPOUND:
            f.message = f"{call}: "
        else:
            f.message = f"{call}{f.extra} "
            f.directed = ["<....>", call] + parts
        return f
    v = unpack72(raw)
    if v is not None and v >> 69 == DIRECTED:
        extra = v & 0xFF
        sender = unpack_callsign((v >> 41) & 0xFFFFFFF, bool(extra & 0x80))
        to = unpack_callsign((v >> 13) & 0xFFFFFFF, bool(extra & 0x40))
        cmd = (v >> 8) & 31
        name = _CMD_NAME.get(cmd, "")
        parts = [sender, to, name]
        num = extra % 64
        if num:
            parts.append(format_snr(num - 31) if cmd in _SNR_CMDS else str(num - 31))
        f.kind, f.directed = DIRECTED, parts
        f.message = f"{sender}: {to}{' '.join(parts[2:])} "
    return f


# ---- outgoing messages -----------------------------------------------------------------------------------
def build_frames(mycall: str, mygrid: str, selected: str, text: str, *, normal_speed: bool,
                 force_identify: bool = True, force_data: bool = False) -> list[tuple[str, int]]:
    """Split a message into frames: [(12-character frame, flag bits)].

    selected is the station currently being worked; the text is addressed to it
    unless it already starts with a callsign, a group or CQ/HB.
    """
    line = text
    my_compound = is_compound_callsign(mycall)
    frames: list[tuple[str, int]] = []
    has_directed, has_data = False, False
    if force_data:
        force_identify, has_data = False, True
    if line.startswith(mycall + ":") or line.startswith(mycall + " "):
        line = line[len(mycall) + 1:].lstrip()
    if selected and not line.startswith(selected) and not line.startswith("`") and not force_data:
        base = line.startswith("@ALLCALL") or any(line.startswith(c) for c in CQS.values()) \
            or line.startswith("HB")
        calls = parse_callsigns(line)
        standard = bool(calls) and line.startswith(calls[0]) and len(calls[0]) > 3
        if not (base or standard):
            line = selected + ("" if line.startswith(" ") else " ") + line
    guard = 0
    while line:
        guard += 1
        if guard > 400:
            break
        bcn, l = pack_heartbeat(line, mycall)
        cmp_, o = pack_compound(line)
        dir_, n, info = pack_directed(line, mycall)
        likely_data = not frames and not selected and not info.to and l == 0 and o == 0
        if force_identify and likely_data and mycall not in line:
            line = f"{mycall}: {line}"
        dat, m = pack_data(line) if normal_speed else pack_fast_data(line)
        if not has_directed and not has_data and l > 0:
            frames.append((bcn, 0))
            line = line[l:]
        elif not has_directed and not has_data and o > 0:
            frames.append((cmp_, 0))
            line = line[o:]
        elif not has_directed and not has_data and n > 0:
            has_directed = True
            if my_compound or info.to_compound:
                # long calls do not fit a directed frame: send who we are, then the command
                de, _ = pack_compound(f"`{mycall} {mygrid}")
                if de:
                    frames.append((de, 0))
                to, _ = pack_compound(f"`{info.to}{info.cmd}{info.num}")
                if to:
                    frames.append((to, 0))
            else:
                frames.append((dir_, 0))
            line = line[n:]
            if is_buffered(info.cmd) and line:
                line = line.lstrip()
                if _CHECKSUM_CMDS.get(DIRECTED_CMDS.get(info.cmd, -99)) == 16:
                    line = line + " " + checksum16(line)
        elif m > 0:
            has_data = True
            frames.append((dat, 0 if normal_speed else FLAG_DATA))
            line = line[m:]
        else:
            break                       # a character that cannot be sent: stop rather than loop
    if frames:
        frames[0] = (frames[0][0], frames[0][1] | FLAG_FIRST)
        frames[-1] = (frames[-1][0], frames[-1][1] | FLAG_LAST)
    return frames


def clean_text(text: str) -> str:
    """Upper-case and drop what JS8 cannot carry."""
    ok = set(jsc.valid_chars())
    return "".join(ch for ch in text.upper() if ch in ok)
