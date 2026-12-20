"""Radio memory channels, the way the CHIRP programming software keeps them (no Qt).

`Channel` is one memory. `read_csv` / `write_csv` read and write CHIRP's CSV files (also the CHIRP-layout
exports of RepeaterBook: columns are found by their names, in any order, and missing ones take CHIRP's
defaults). `Plug` is the working list, kept as `codeplug.json` in the data folder. A `Profile` says what one
kind of radio can take: for the Kenwood TM-V71A (and TM-D710) `problem()` says in plain words why a channel
cannot be written, and `to_radio` / `from_radio` turn a channel into what the driver stores and back.

FROM MEMORY: the order of CHIRP's own columns when writing (Location, Name, Frequency, Duplex, Offset, Tone,
rToneFreq, cToneFreq, DtcsCode, DtcsPolarity, RxDtcsCode, CrossMode, Mode, TStep, Skip, Power, Comment, URCALL,
RPT1CALL, RPT2CALL, DVCODE). The reader does not depend on it.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from . import config
from .rig.kenwood_tmv71 import (DCS_CODES, HAM_TEXT, MODE_AM, MODE_FM, MODE_NFM, NAME_LEN, SHIFT_DOWN, SHIFT_NONE,
                                SHIFT_UP, STEPS, TONES, Fo, in_ham_band, nearest_channel)

DUPLEX = ("", "+", "-", "split", "off")
TONE_MODES = ("", "Tone", "TSQL", "DTCS", "Cross")
MODES = ("FM", "NFM", "AM")
CROSS_DEFAULT = "Tone->Tone"
SPLIT_SLACK_HZ = 200            # a split whose gap is this close to a whole 50 kHz is taken as that (typing slips)
RADIO_RX = (118_000_000, 524_000_000)
COLUMNS = ("Location", "Name", "Frequency", "Duplex", "Offset", "Tone", "rToneFreq", "cToneFreq", "DtcsCode",
           "DtcsPolarity", "RxDtcsCode", "CrossMode", "Mode", "TStep", "Skip", "Power", "Comment", "URCALL",
           "RPT1CALL", "RPT2CALL", "DVCODE")


@dataclass
class Channel:
    number: int
    name: str = ""
    freq: int = 0                   # Hz
    duplex: str = ""                # "", "+", "-", "split", "off"
    offset: int = 0                 # Hz; for "split" the TRANSMIT frequency in Hz
    tone_mode: str = ""             # "", "Tone", "TSQL", "DTCS", "Cross"
    rtone: float = 88.5
    ctone: float = 88.5
    dtcs: int = 23
    rx_dtcs: int = 23
    polarity: str = "NN"
    cross: str = CROSS_DEFAULT
    mode: str = "FM"
    step_khz: float = 5.0
    skip: str = ""                  # "" or "S"
    power: str = ""
    comment: str = ""

    # ---- words for the table ------------------------------------------------------------------------------
    def duplex_text(self) -> str:
        if self.duplex in ("+", "-"):
            return f"{self.duplex}{self.offset / 1e6:g}"
        if self.duplex == "split":
            return f"TX {self.offset / 1e6:.4f}"
        return "OFF" if self.duplex == "off" else "simplex"

    def tone_text(self) -> str:
        m = self.tone_mode
        if m == "Tone":
            return f"T {self.rtone:g}"
        if m == "TSQL":
            return f"TSQL {self.ctone:g}"
        if m == "DTCS":
            return f"DCS {self.dtcs:03d}"
        return "CROSS" if m == "Cross" else ""

    def tx_freq(self) -> int:
        if self.duplex == "+":
            return self.freq + self.offset
        if self.duplex == "-":
            return self.freq - self.offset
        return self.offset if self.duplex == "split" else self.freq


class Channels(list):
    """What `read_csv` gives: the channels, and `skipped` = [(line number, why)] for rows that could not be read."""

    def __init__(self, items=()):
        super().__init__(items)
        self.skipped: list[tuple[int, str]] = []


# ==========================================================================================
# CHIRP CSV
# ==========================================================================================
def _num(text, default: float) -> float:
    try:
        return float(str(text).strip())
    except ValueError:
        return default


def _hz(text) -> int:
    return int(round(float(str(text).strip()) * 1e6))


def _int(text, default: int) -> int:
    try:
        return int(float(str(text).strip()))
    except ValueError:
        return default


def read_csv(path) -> Channels:
    """Channels from a CHIRP-style CSV file. A row that cannot be read is skipped and named in `.skipped`."""
    out = Channels()
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        rows = csv.reader(f)
        try:
            head = [h.strip().lower() for h in next(rows)]
        except StopIteration:
            out.skipped.append((1, "the file is empty"))
            return out
        if "frequency" not in head:
            out.skipped.append((1, "this is not a CHIRP channel file: there is no Frequency column"))
            return out
        for line, row in enumerate(rows, 2):
            if not any(c.strip() for c in row):
                continue

            def cell(name, default=""):
                try:
                    v = row[head.index(name)].strip()
                except (ValueError, IndexError):
                    return default
                return v if v != "" else default
            try:
                out.append(_row(cell))
            except (ValueError, TypeError) as e:
                out.skipped.append((line, str(e) or "the row cannot be read"))
    return out


def _row(cell) -> Channel:
    try:
        number = int(cell("location"))
    except ValueError:
        raise ValueError("no channel number (Location)") from None
    if not cell("frequency"):
        raise ValueError("no frequency")
    try:
        freq = _hz(cell("frequency"))
    except ValueError:
        raise ValueError(f"the frequency {cell('frequency')!r} is not a number") from None
    if freq <= 0:
        raise ValueError("the frequency is not above zero")
    duplex = cell("duplex").lower()
    if duplex not in DUPLEX:
        duplex = ""
    try:
        offset = _hz(cell("offset", "0"))
    except ValueError:
        if duplex in ("+", "-", "split"):
            raise ValueError(f"the offset {cell('offset')!r} is not a number") from None
        offset = 0
    tone = cell("tone").lower()
    tone_mode = {"tone": "Tone", "tsql": "TSQL", "tsql-r": "TSQL", "dtcs": "DTCS", "dtcs-r": "DTCS",
                 "cross": "Cross"}.get(tone, "")
    cross = cell("crossmode", CROSS_DEFAULT)
    if tone_mode == "Cross" and cross.replace(" ", "").lower() == "tone->tone":
        tone_mode = "Tone"                       # a transmit tone and a receive tone is the usual tone, here
    dtcs = _int(cell("dtcscode", "23"), 23)
    return Channel(
        number=number, name=cell("name"), freq=freq, duplex=duplex, offset=offset, tone_mode=tone_mode,
        rtone=_num(cell("rtonefreq", "88.5"), 88.5), ctone=_num(cell("ctonefreq", "88.5"), 88.5),
        dtcs=dtcs, rx_dtcs=_int(cell("rxdtcscode", str(dtcs)), dtcs),
        polarity=(cell("dtcspolarity", "NN") or "NN").upper(), cross=cross,
        mode=(cell("mode", "FM") or "FM").upper(), step_khz=_num(cell("tstep", "5.00"), 5.0),
        skip=cell("skip").upper()[:1], power=cell("power"), comment=cell("comment"))


def write_csv(path, channels) -> int:
    """Write a CHIRP CSV file. Returns how many channels were written."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        for c in channels:
            w.writerow([c.number, c.name, f"{c.freq / 1e6:.6f}", c.duplex, f"{c.offset / 1e6:.6f}", c.tone_mode,
                        f"{c.rtone:.1f}", f"{c.ctone:.1f}", f"{c.dtcs:03d}", c.polarity, f"{c.rx_dtcs:03d}",
                        c.cross, c.mode, f"{c.step_khz:.2f}", c.skip, c.power, c.comment, "", "", "", ""])
            n += 1
    return n


# ==========================================================================================
# The working list
# ==========================================================================================
class Plug:
    """The list being worked on, kept in `codeplug.json` in the data folder."""

    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "codeplug.json"
        self.items: list[Channel] = []
        known = {f.name for f in fields(Channel)}
        for d in config.load_json(self.path, []):
            try:
                self.items.append(Channel(**{k: v for k, v in d.items() if k in known}))
            except TypeError:
                continue
        self.items.sort(key=lambda c: c.number)

    def save(self) -> None:
        config.save_json(self.path, [asdict(c) for c in self.items])

    def get(self, number: int) -> Channel | None:
        return next((c for c in self.items if c.number == number), None)

    def next_free(self, start: int = 1) -> int:
        taken = {c.number for c in self.items}
        n = max(0, start)
        while n in taken:
            n += 1
        return n

    def add(self, ch: Channel) -> Channel:
        """Put a channel on the list under its own number, or under the next free one when that is taken."""
        if self.get(ch.number) is not None or ch.number < 0:
            ch.number = self.next_free(max(ch.number, 0))
        self.items.append(ch)
        self.items.sort(key=lambda c: c.number)
        self.save()
        return ch

    def replace(self, number: int, ch: Channel) -> None:
        """Change the channel that has this number (the new one may have another number, if it is free)."""
        i = next((i for i, c in enumerate(self.items) if c.number == number), None)
        if i is None:
            self.add(ch)
            return
        if ch.number != number and self.get(ch.number) is not None:
            ch.number = number
        self.items[i] = ch
        self.items.sort(key=lambda c: c.number)
        self.save()

    def remove(self, number: int) -> bool:
        before = len(self.items)
        self.items = [c for c in self.items if c.number != number]
        self.save()
        return len(self.items) != before

    def move(self, number: int, direction: int) -> bool:
        """Swap this channel's number with the neighbour above (-1) or below (+1) in the list."""
        i = next((i for i, c in enumerate(self.items) if c.number == number), None)
        j = None if i is None else i + (1 if direction > 0 else -1)
        if i is None or j is None or not 0 <= j < len(self.items):
            return False
        a, b = self.items[i], self.items[j]
        a.number, b.number = b.number, a.number
        self.items.sort(key=lambda c: c.number)
        self.save()
        return True

    def renumber(self, start: int = 1) -> None:
        for n, c in enumerate(self.items, start):
            c.number = n
        self.save()

    def clear(self) -> None:
        self.items = []
        self.save()

    def replace_all(self, channels) -> None:
        self.items = sorted(channels, key=lambda c: c.number)
        self.save()

    def merge(self, channels) -> int:
        """Add channels to the list; one whose number is taken goes in the next free place."""
        n = 0
        for c in channels:
            self.items.append(c) if self.get(c.number) is None else self.add(c)
            n += 1
        self.items.sort(key=lambda c: c.number)
        self.save()
        return n


def from_repeaters(book, start: int = 1) -> list[Channel]:
    """A channel for each repeater the REPEATERS page has found (duplex from the sign of its offset)."""
    out = []
    n = start
    for r in book.items:
        name = (r.name or f"{r.out / 1e3:.0f}"[-6:]).strip()
        c = Channel(n, name, int(r.out), "+" if r.offset > 0 else "-" if r.offset < 0 else "",
                    abs(int(r.offset)), "Tone" if r.tone else "", r.tone or 88.5, r.tone or 88.5,
                    mode="FM", step_khz=5.0 if r.out % 5000 == 0 else 12.5)
        out.append(c)
        n += 1
    return out


# ==========================================================================================
# Radio profiles
# ==========================================================================================
@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    memories: int
    name_len: int
    can_transfer: bool          # channels can be read from and written to the radio from here
    first: int = 0
    short: str = ""            # a shorter name for a narrow box

    def problem(self, ch: Channel) -> str:
        """"" when the channel can be written to this radio; else why not, in plain words."""
        if self.key == "tmv71":
            return _tmv71_problem(ch)
        return ""


TMV71 = Profile("tmv71", "Kenwood TM-V71A / TM-D710, by its PC cable", 1000, NAME_LEN, True, 0, "KENWOOD TM-V71A / D710")
FILE = Profile("file", "Any radio CHIRP knows: file only", 1000, 16, False, 0, "ANY RADIO: FILE ONLY")
PROFILES = (TMV71, FILE)


def profile_of(key: str) -> Profile:
    return next((p for p in PROFILES if p.key == key), FILE)


def split_as_shift(ch: Channel):
    """(shift code, offset Hz) for a channel; for a split, the shift that gives the same transmit frequency, or
    None when the gap is not a whole multiple of 50 kHz (the radio refuses every other split)."""
    if ch.duplex == "+":
        return SHIFT_UP, ch.offset
    if ch.duplex == "-":
        return SHIFT_DOWN, ch.offset
    if ch.duplex == "split":
        gap = ch.offset - ch.freq
        whole = round(abs(gap) / 50_000) * 50_000
        if whole == 0 or abs(abs(gap) - whole) > SPLIT_SLACK_HZ:
            return None
        return (SHIFT_UP if gap > 0 else SHIFT_DOWN), whole
    return SHIFT_NONE, ch.offset


def _tmv71_problem(ch: Channel) -> str:
    if not 0 <= ch.number <= 999:
        return f"channel {ch.number}: this radio has memories 0 to 999"
    if ch.mode not in MODES:
        digital = ch.mode in ("DV", "DIG", "DMR", "DSTAR", "C4FM", "P25", "NXDN")
        return ("a digital channel (" + ch.mode + "): this radio only does analog FM and AM" if digital
                else f"mode {ch.mode} is not one this radio has (FM, narrow FM and AM only)")
    if not RADIO_RX[0] <= ch.freq <= RADIO_RX[1]:
        return f"{ch.freq / 1e6:.4f} MHz is outside what this radio receives (118 to 524 MHz)"
    if nearest_channel(ch.freq)[0] != ch.freq:
        return f"{ch.freq / 1e6:.5f} MHz does not fit this radio's 5 and 6.25 kHz tuning steps"
    if ch.duplex == "off":
        return "this radio cannot switch the repeater split off for one channel"
    if ch.duplex in ("+", "-", "split"):
        got = split_as_shift(ch)
        if got is None:
            return ("an odd split (transmit " + f"{ch.offset / 1e6:.4f} MHz): the radio only takes a shift "
                    "that is a whole multiple of 50 kHz")
        _shift, off = got
        if off % 5_000 or off > 99_995_000:
            return f"a shift of {off / 1e6:.4f} MHz: the radio takes multiples of 5 kHz up to 99.995 MHz"
        tx = ch.freq + off if _shift == SHIFT_UP else ch.freq - off
        if not in_ham_band(tx):
            return f"it would transmit on {tx / 1e6:.4f} MHz, outside {HAM_TEXT}"
    if ch.tone_mode == "Cross":
        return f"the cross tone mode {ch.cross} is not one this radio has"
    if ch.tone_mode == "Tone" and not _in(TONES, ch.rtone):
        return f"{ch.rtone:g} Hz is not one of this radio's 42 tones"
    if ch.tone_mode == "TSQL" and not _in(TONES, ch.ctone):
        return f"{ch.ctone:g} Hz is not one of this radio's 42 tones"
    if ch.tone_mode == "DTCS":
        if ch.dtcs not in DCS_CODES:
            return f"DCS code {ch.dtcs:03d} is not one this radio has"
        if ch.polarity not in ("NN", ""):
            return f"DCS polarity {ch.polarity}: this radio cannot invert a DCS code"
    return ""


def _in(table, hz: float) -> bool:
    return any(abs(t - hz) < 0.05 for t in table)


def _tone_index(hz: float) -> int:
    return next(i for i, t in enumerate(TONES) if abs(t - hz) < 0.05)


def clean_name(name: str, length: int = NAME_LEN) -> str:
    """The name as the driver will store it: letters, figures, space - and /, cut to the radio's length."""
    return "".join(c for c in name.strip() if c.isalnum() or c in " -/")[:length]


def to_radio(ch: Channel):
    """(Fo, name, lockout) for the TM-V71A's driver. Raises ValueError when `problem` says it cannot."""
    why = TMV71.problem(ch)
    if why:
        raise ValueError(why)
    shift, off = split_as_shift(ch)
    if ch.duplex not in ("+", "-", "split"):
        off = ch.offset if (0 < ch.offset <= 99_995_000 and ch.offset % 5_000 == 0) else 600_000
    freq, step = nearest_channel(ch.freq)
    tone = ctcss = dcs = 0
    tone_no = ctcss_no = 8
    dcs_no = 0
    if ch.tone_mode == "Tone":
        tone, tone_no = 1, _tone_index(ch.rtone)
        ctcss_no = tone_no
    elif ch.tone_mode == "TSQL":
        ctcss, ctcss_no = 1, _tone_index(ch.ctone)
        tone_no = ctcss_no
    elif ch.tone_mode == "DTCS":
        dcs, dcs_no = 1, DCS_CODES.index(ch.dtcs)
        tone_no = ctcss_no = 8
    mode = {"FM": MODE_FM, "NFM": MODE_NFM, "AM": MODE_AM}[ch.mode]
    fo = Fo(0, freq, step, shift, 0, tone, ctcss, dcs, tone_no, ctcss_no, dcs_no, off, mode)
    return fo, clean_name(ch.name), 1 if ch.skip == "S" else 0


def from_radio(number: int, fo: Fo, lockout: int, name: str) -> Channel:
    duplex = "+" if fo.shift == SHIFT_UP else "-" if fo.shift == SHIFT_DOWN else ""
    mode_name = ("FM", "NFM", "AM")[fo.mode] if 0 <= fo.mode <= 2 else "FM"
    mode, rt, ct, dtcs = "", 88.5, 88.5, 23
    if fo.dcs:
        mode = "DTCS"
        dtcs = DCS_CODES[fo.dcs_no] if 0 <= fo.dcs_no < len(DCS_CODES) else 23
    elif fo.ctcss:
        mode = "TSQL"
        rt = ct = TONES[fo.ctcss_no] if 0 <= fo.ctcss_no < len(TONES) else 88.5
    elif fo.tone:
        mode = "Tone"
        rt = ct = TONES[fo.tone_no] if 0 <= fo.tone_no < len(TONES) else 88.5
    step = STEPS[fo.step] / 1000 if 0 <= fo.step < len(STEPS) else 5.0
    return Channel(number, name.strip(), fo.freq, duplex, fo.offset, mode, rt, ct, dtcs, dtcs, "NN", CROSS_DEFAULT,
                   mode_name, step, "S" if lockout else "", "", "")
