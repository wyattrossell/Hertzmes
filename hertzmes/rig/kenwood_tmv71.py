"""Kenwood TM-V71A (and TM-D710, which takes the same commands): the dual-band FM mobile,
through its PC socket.

EVERY COMMAND THIS PROGRAM SENDS TO THE RADIO IS WRITTEN IN THE FIRST SECTION BELOW AND
NOWHERE ELSE, so that the exact wording can be checked, and corrected, in one place.

Where the wording comes from (both read on 2026-11-23):
  * LA3QMA's command reference, revision 11 (github.com/LA3QMA/TM-V71_TM-D710-Kenwood):
    which commands exist, the order of their fields, and the tables of codes.
  * Hamlib's driver for the same radios (rigs/kenwood/tmd710.c): the exact width of each
    field of the FO line, and that every line ends with a carriage return.
Neither says what the radio answers to TX and RX, so any answer beginning with the same two
letters is taken as "done".

TRIED ON A REAL TM-V71A (type K, firmware 1.00 / 2.10) ON 2026-12-01, at 9600 baud through a
Digirig changed to RS-232 levels: ID, TY, FO (read and set, both sides), VM, BC, BY, PC, DL, MU,
TX and RX. What it showed:
  * TX answers "TX 1" (keyed with band B as the PTT band); RX answers a bare "RX", also while
    already receiving.
  * It goes on answering every question while it transmits, keyed either way.
  * While a band transmits, its BY reads 0 and the other band's is unchanged.
  * Band A took 137.9125 MHz and refused 435 MHz; band B refused 145.8 MHz: each side stays
    on the band it is on. Both sides took 5 kHz and 6.25 kHz steps.
  * A short exchange takes about 32 ms and an FO line about 86 ms (read) or 122 ms (set) at
    9600 baud, so one poll is about 270 ms.
Memories on the real radio (2026-12-20): ME read, write and clear (`ME nnn,C`) and MN work as written here;
a frequency that does not fit the step sent with it is refused, and so is everything tried with a
transmit frequency in the fourteenth field (an odd split): such a channel is stored as a shift with its
own offset instead. Names: six characters, capitals and small letters kept. Not tried: DCS on the air, the D710.

The radio has no command that reads its S-meter: all it will say is whether each band's
squelch is open (BY).

The two sides of the radio are band A (0) and band B (1). It receives on both at once and
transmits on the one chosen as its PTT band, which is what lets it listen to a satellite on
one band while talking to it on the other.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .base import Mode, RigError, RigState, TransportRig

# ==========================================================================================
# The commands, all of them
# ==========================================================================================
EOL = b"\r"                 # ends every line, both ways
REFUSED = "N"               # the radio understood but will not (not in VFO mode, frequency outside the band)
NOT_UNDERSTOOD = "?"        # the radio did not understand the line

A, B = 0, 1
NAMES = ("A", "B")

# FO: one band's VFO. Thirteen fields, in this order and of these widths:
#   band(1) , frequency Hz(10) , step(1, a code) , shift(1) , reverse(1) , tone on(1) ,
#   CTCSS on(1) , DCS on(1) , tone number(2) , CTCSS number(2) , DCS number(3) ,
#   repeater offset Hz(8) , mode(1)
# e.g.  FO 0,0145850000,0,0,0,1,0,0,00,08,000,00600000,0
FO_FIELDS = 13
STEPS = (5000, 6250, 8330, 10000, 12500, 15000, 20000, 25000, 30000, 50000, 100000)   # code 0 .. A
SHIFT_NONE, SHIFT_UP, SHIFT_DOWN = 0, 1, 2
MODE_FM, MODE_NFM, MODE_AM = 0, 1, 2
VFO_MODE = 0                # VM: 0 VFO, 1 memory, 2 call channel, 3 weather
POWER = ("HIGH", "MEDIUM", "LOW")           # PC: 0, 1, 2 (the reference calls 1 "low" and 2 "EL")
# the 42 tones, numbered 00 to 41 (the reference's table, with its misprint at 09 put right)
TONES = (67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5,
         107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7,
         162.2, 167.9, 173.8, 179.9, 186.2, 192.8, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1,
         233.6, 241.8, 250.3, 254.1)


@dataclass(frozen=True)
class Fo:
    """One band's VFO, as the FO line gives it."""
    band: int
    freq: int
    step: int = 0
    shift: int = 0
    reverse: int = 0
    tone: int = 0           # 1 = a tone is sent with the transmission
    ctcss: int = 0          # 1 = tone squelch (sent, and needed to open the receiver)
    dcs: int = 0
    tone_no: int = 8
    ctcss_no: int = 8
    dcs_no: int = 0
    offset: int = 600_000
    mode: int = MODE_FM


def cmd_id() -> str:
    return "ID"                                     # answer: ID TM-V71


def cmd_type() -> str:
    return "TY"                                     # answer: TY K,0,0,1,0 (market and options)


def cmd_fo_read(band: int) -> str:
    return f"FO {band}"


def cmd_fo_set(fo: Fo) -> str:
    return (f"FO {fo.band},{fo.freq:010d},{fo.step:X},{fo.shift},{fo.reverse},{fo.tone},{fo.ctcss},"
            f"{fo.dcs},{fo.tone_no:02d},{fo.ctcss_no:02d},{fo.dcs_no:03d},{fo.offset:08d},{fo.mode}")


def cmd_vm_read(band: int) -> str:
    return f"VM {band}"                             # answer: VM band,mode


def cmd_vm_set(band: int, mode: int) -> str:
    return f"VM {band},{mode}"


def cmd_bc_read() -> str:
    return "BC"                                     # answer: BC control band,PTT band


def cmd_bc_set(ctrl: int, ptt: int) -> str:
    return f"BC {ctrl},{ptt}"


def cmd_tx() -> str:
    return "TX"                                     # transmit (the microphone's sound), on the PTT band


def cmd_rx() -> str:
    return "RX"                                     # back to receive


def cmd_busy(band: int) -> str:
    return f"BY {band}"                             # answer: BY band,0 (squelch shut) or ,1 (open)


def cmd_power_read(band: int) -> str:
    return f"PC {band}"                             # answer: PC band,level


def cmd_power_set(band: int, level: int) -> str:
    return f"PC {band},{level}"


def cmd_dual_read() -> str:
    return "DL"                                     # answer: DL 0 (both bands) or DL 1 (one band)


def cmd_dual_set(single: bool) -> str:
    return f"DL {1 if single else 0}"


def cmd_menu_read() -> str:
    # MU: the radio's menu settings, 42 fields. Only ever READ here: sent with fields it would
    # rewrite the whole menu. Field 38 is the band the DATA socket works on (the radio's menu
    # 517) and field 39 its speed (menu 518); the PC socket's own speed (menu 519) is not in it.
    # e.g.  MU 1,4,0,1,0,4,1,0,10,0,0,0,0,0,0,2,0,0,0,0,2,0,1,0,0,8,0,0,00,02,14,0D,0C,0E,0,0,0,1,0,4,1,1
    return "MU"


MENU_FIELDS = 42
MENU_DATA_BAND = 38         # counted from 1, as the reference numbers them
MENU_DATA_SPEED = 39
#: MU field 38 -> (the band the DATA socket transmits on, the band whose sound it carries)
DATA_BANDS = {0: (A, A), 1: (B, B), 2: (A, B), 3: (B, A)}
DATA_SPEEDS = {0: 1200, 1: 9600}


def parse_menu_data(payload: str) -> tuple[int, int, int] | None:
    """(DATA transmit band, DATA receive band, DATA speed in baud) from an MU answer, or None
    when the answer is not the 42 fields the reference describes: then nothing is assumed."""
    p = [x.strip() for x in payload.split(",")]
    if len(p) != MENU_FIELDS:
        return None
    try:
        tx, rx = DATA_BANDS[int(p[MENU_DATA_BAND - 1])]
        return tx, rx, DATA_SPEEDS.get(int(p[MENU_DATA_SPEED - 1]), 0)
    except (ValueError, KeyError):
        return None


def cmd_me_set(channel: int, fo: Fo, lockout: int = 0) -> str:
    # ME: one memory channel. Sixteen fields: channel(3), then the same twelve as FO after its band
    # (frequency, step, shift, reverse, tone, CTCSS, DCS, tone no, CTCSS no, DCS no, offset, mode),
    # then transmit frequency Hz(10, sent as zero: the radio refused every odd split tried), transmit
    # step(1), lock-out(1). The widths are Hamlib's (tmd710.c, push_me). ON THE RADIO 2026-12-20: taken
    # and read back the same, except that the transmit step comes back 0.
    return (f"ME {channel:03d},{fo.freq:010d},{fo.step:X},{fo.shift},{fo.reverse},{fo.tone},{fo.ctcss},{fo.dcs},"
            f"{fo.tone_no:02d},{fo.ctcss_no:02d},{fo.dcs_no:03d},{fo.offset:08d},{fo.mode},{0:010d},{fo.step:X},"
            f"{lockout}")


def cmd_me_read(channel: int) -> str:
    return f"ME {channel:03d}"                       # answer: the sixteen fields, or N for an empty channel


def cmd_me_clear(channel: int) -> str:
    return f"ME {channel:03d},C"                     # answer: ME nnn (N when it was empty already)


def cmd_mn_set(channel: int, name: str) -> str:
    return f"MN {channel:03d},{name}"                # a memory's name: six characters (the radio cuts a longer one)


def cmd_mn_read(channel: int) -> str:
    return f"MN {channel:03d}"                       # answer: MN nnn,name (N for an empty channel)


def parse_me(payload: str) -> tuple[int, Fo, int]:
    """(channel, what is stored, lock-out) from the part of an ME answer after "ME "."""
    p = [x.strip() for x in payload.split(",")]
    if len(p) != 16:
        raise RigError(f"the radio's ME answer has {len(p)} fields, not 16: {payload!r}")
    try:
        fo = Fo(0, int(p[1]), int(p[2], 16), int(p[3]), int(p[4]), int(p[5]), int(p[6]), int(p[7]),
                int(p[8]), int(p[9]), int(p[10]), int(p[11]), int(p[12]))
        return int(p[0]), fo, int(p[15])
    except ValueError:
        raise RigError(f"the radio's ME answer is not numbers: {payload!r}") from None


# The 104 standard DCS codes, in the order radios number them (0 = 023). FROM MEMORY of the usual
# list (Hamlib's common_dcs_list has the same); the radio took number 101 on 2026-12-20.
DCS_CODES = (23, 25, 26, 31, 32, 36, 43, 47, 51, 53, 54, 65, 71, 72, 73, 74, 114, 115, 116, 122, 125, 131, 132,
             134, 143, 145, 152, 155, 156, 162, 165, 172, 174, 205, 212, 223, 225, 226, 243, 244, 245, 246, 251,
             252, 255, 261, 263, 265, 266, 271, 274, 306, 311, 315, 325, 331, 332, 343, 346, 351, 356, 364, 365,
             371, 411, 412, 413, 423, 431, 432, 445, 446, 452, 454, 455, 462, 464, 465, 466, 503, 506, 516, 523,
             526, 532, 546, 565, 606, 612, 624, 627, 631, 632, 654, 662, 664, 703, 712, 723, 731, 732, 734, 743,
             754)
MEMORIES = 1000             # channels 0 to 999
NAME_LEN = 6


def parse_fo(payload: str) -> Fo:
    """The part of an FO answer after "FO "."""
    p = [x.strip() for x in payload.split(",")]
    if len(p) != FO_FIELDS:
        raise RigError(f"the radio's FO answer has {len(p)} fields, not {FO_FIELDS}: {payload!r}")
    try:
        return Fo(int(p[0]), int(p[1]), int(p[2], 16), int(p[3]), int(p[4]), int(p[5]), int(p[6]),
                  int(p[7]), int(p[8]), int(p[9]), int(p[10]), int(p[11]), int(p[12]))
    except ValueError:
        raise RigError(f"the radio's FO answer cannot be read: {payload!r}") from None


def parse_pair(payload: str, what: str) -> tuple[int, int]:
    """Answers of two numbers: BC, VM, BY, PC."""
    try:
        a, b = payload.split(",")
        return int(a), int(b, 16)
    except ValueError:
        raise RigError(f"the radio's {what} answer cannot be read: {payload!r}") from None


# ==========================================================================================
# Where it may transmit
# ==========================================================================================
# The amateur bands this radio is for. A radio opened up for MARS / CAP will transmit well
# outside them, so the program itself refuses: nothing is keyed, and no transmit frequency
# is set, unless it lies inside one of these.
HAM_TX = ((144_000_000, 148_000_000), (430_000_000, 450_000_000))
HAM_TEXT = "144-148 and 430-450 MHz"


def in_ham_band(hz: int) -> bool:
    return any(lo < hz < hi for lo, hi in HAM_TX)


def transmit_freqs(fo: Fo) -> list[int]:
    """Every frequency this band could transmit on as it is set: its own, and the one a
    repeater shift moves it to (with REVERSE on, which of the two is not something the FO
    line says, so both count)."""
    out = [fo.freq]
    if fo.shift == SHIFT_UP:
        out.append(fo.freq + fo.offset)
    elif fo.shift == SHIFT_DOWN:
        out.append(fo.freq - fo.offset)
    return out if fo.reverse else out[-1:]


def nearest_channel(hz: int) -> tuple[int, int]:
    """The radio tunes in steps and takes only a frequency that fits the step sent with it:
    (the nearest frequency it can be given, the step code to send)."""
    if hz >= 470_000_000:                       # up there the radio's finest steps are 10 and 12.5 kHz
        choices = ((10000, 3), (12500, 4))
    else:
        choices = ((5000, 0), (6250, 1))
    best = min(choices, key=lambda c: (abs(round(hz / c[0]) * c[0] - hz), c[1]))
    return int(round(hz / best[0])) * best[0], best[1]


def tone_number(hz: float) -> int:
    for i, t in enumerate(TONES):
        if abs(t - hz) < 0.05:
            return i
    raise RigError(f"{hz:g} Hz is not one of this radio's tones")


# ==========================================================================================
# The driver
# ==========================================================================================
TIMEOUT = 0.6


class RadioRefused(RigError):
    """The radio answered N: it understood the line and will not do it."""


class TmV71Rig(TransportRig):
    tx_tune = True
    #: receives on one band while transmitting on the other
    full_duplex = True
    #: the uplink tone can be set from here
    tone_cat = True
    #: tunes only in channel steps (5 and 6.25 kHz)
    steps = (5000, 6250)
    #: stop transmitting at the second unanswered poll, not the fourth
    unkey_on_fault = True

    def __init__(self, open_transport, model=None):
        super().__init__(open_transport, model)
        self.rx_band = A                # the band that is "the radio's frequency": the downlink in satellite work
        self.tone: float | None = None  # uplink tone asked for (None: leave the radio's own setting alone)
        self.ident = ""                 # what the radio said it is
        self.kind = ""                  # its TY answer
        self.tx_fault = ""              # why it must not be transmitting now ("" = no reason)
        self.tx_fault_data = ""         # the same, for a transmission keyed through the DATA socket
        # what the DATA socket is set to in the radio's menu, when the radio will say:
        # (the band it transmits on, the band whose sound it carries, its speed), else None
        self.data: tuple[int, int, int] | None = None
        # True when the program keys this radio through the DATA socket (told by the manager from
        # the preset's PTT method): the band that transmits is then the DATA band, not the PTT band
        self.data_keying = False
        self._keyed = False
        self._power: list = [None, None]
        self._dual: bool | None = None
        self._busy_ok = True
        self._polls = 0

    @property
    def tx_band(self) -> int:
        return B if self.rx_band == A else A

    # ---- one exchange -----------------------------------------------------------------
    def _ask(self, cmd: str) -> str:
        """Send one line; return what follows the command's two letters in the answer."""
        if self.t is None:
            raise RigError("not connected")
        head = cmd[:2]
        self.t.flush_input()
        self.t.write(cmd.encode("ascii") + EOL)
        for _ in range(4):                       # anything else that turns up first is passed over
            raw = self.t.read_until(EOL, TIMEOUT)
            if not raw.endswith(EOL):
                break
            s = raw[:-1].decode("ascii", "replace").strip("\n\x00 ")
            if s == REFUSED:
                raise RadioRefused(f"the radio refused '{cmd}'")
            if s == NOT_UNDERSTOOD:
                raise RigError(f"the radio did not understand '{cmd}'")
            if s.startswith(head):
                return s[2:].strip()
        raise RigError(f"no answer to '{cmd}' (check the port, the baud rate against the radio's menu 519, "
                       "and the cable to the PC socket)")

    def _fo(self, band: int) -> Fo:
        fo = parse_fo(self._ask(cmd_fo_read(band)))
        if fo.band != band:
            raise RigError(f"asked for band {NAMES[band]} and was answered for another: {fo!r}")
        return fo

    def _put(self, fo: Fo) -> None:
        """Give a band its VFO. A band on a memory or the call channel refuses, so it is put
        in VFO mode and asked once more."""
        try:
            self._ask(cmd_fo_set(fo))
        except RadioRefused as first:
            try:
                if parse_pair(self._ask(cmd_vm_read(fo.band)), "VM")[1] == VFO_MODE:
                    raise first
                self._ask(cmd_vm_set(fo.band, VFO_MODE))
                self._ask(cmd_fo_set(fo))
            except RigError:
                raise RigError(f"the radio will not take {fo.freq / 1e6:.4f} MHz on band {NAMES[fo.band]}: "
                               "that side of the radio may not cover it, or may have to be put on that "
                               "band (F, BAND SEL) on the radio itself first") from None

    def _read_data(self) -> tuple[int, int, int] | None:
        """Ask the radio which band its DATA socket works on. None if it will not say."""
        try:
            self.data = parse_menu_data(self._ask(cmd_menu_read()))
        except RigError:
            self.data = None
        return self.data

    def _bc(self) -> tuple[int, int]:
        ctrl, ptt = parse_pair(self._ask(cmd_bc_read()), "BC")
        if ctrl not in (A, B) or ptt not in (A, B):
            raise RigError(f"the radio's BC answer makes no sense: {ctrl},{ptt}")
        return ctrl, ptt

    # ---- connection ---------------------------------------------------------------------
    def open(self) -> None:
        self.t = self._open_transport()
        try:
            self.ident = self._ask(cmd_id())
            if not self.ident.upper().startswith(("TM-V71", "TM-D710")):
                raise RigError(f"this is not a TM-V71 or TM-D710: it calls itself {self.ident!r}")
            try:
                self._ask(cmd_rx())              # a program that died while keying must not leave it keyed
            except RigError:
                pass                             # some radios refuse RX while already receiving
            try:
                self.kind = self._ask(cmd_type())
            except RigError:
                self.kind = ""
            self._read_data()
            self.poll()
        except RigError:
            self.close()
            raise

    def close(self) -> None:
        if self.t is not None:
            try:
                self.t.write(cmd_rx().encode("ascii") + EOL)     # whatever else happened, do not leave it keyed
            except Exception:
                pass
        self._keyed = False
        super().close()

    # ---- state --------------------------------------------------------------------------
    def poll(self) -> RigState:
        fos = [self._fo(A), self._fo(B)]
        ctrl, ptt = self._bc()
        busy: list = [None, None]
        if self._busy_ok:
            try:
                for b in (A, B):
                    busy[b] = bool(parse_pair(self._ask(cmd_busy(b)), "BY")[1])
            except RigError:
                self._busy_ok = False            # carry on without it
        if self._polls % 12 == 0:                # every three seconds or so is plenty for these
            for b in (A, B):
                try:
                    self._power[b] = parse_pair(self._ask(cmd_power_read(b)), "PC")[1]
                except RigError:
                    self._power[b] = None
            try:
                self._dual = self._ask(cmd_dual_read()).strip() == "0"
            except RigError:
                self._dual = None
            if self._polls:                      # (open() has just asked)
                self._read_data()                # the operator may have changed the menu
        self._polls += 1
        tx = transmit_freqs(fos[ptt])
        bad = [f for f in tx if not in_ham_band(f)]
        self.tx_fault = (f"band {NAMES[ptt]}, the one that transmits, is on {bad[0] / 1e6:.4f} MHz, "
                         f"outside {HAM_TEXT}") if bad else ""
        data_bands = (self.data[0],) if self.data else (A, B)
        off = [(b, f) for b in data_bands for f in transmit_freqs(fos[b]) if not in_ham_band(f)]
        self.tx_fault_data = (f"band {NAMES[off[0][0]]} is on {off[0][1] / 1e6:.4f} MHz, outside {HAM_TEXT}, and "
                              f"the DATA socket {'transmits' if self.data else 'may be transmitting'} on it"
                              ) if off else ""
        rx = fos[self.rx_band]
        st = RigState(freq=rx.freq, mode=Mode.AM if rx.mode == MODE_AM else Mode.FM, ptt=self._keyed)
        sends = self.data[0] if self.data_keying and self.data else ptt      # the band the program's keying uses
        st.split = sends != self.rx_band
        st.tx_freq = transmit_freqs(fos[sends])[-1] if st.split else 0
        st.extra = {
            "radio": self.ident, "ctrl": ctrl, "ptt": ptt, "tx": sends, "rx": self.rx_band, "dual": self._dual,
            # the DATA socket (a sound interface): the band it transmits on, the band it hears,
            # its speed; None when the radio would not say
            "data_tx": self.data[0] if self.data else None,
            "data_rx": self.data[1] if self.data else None,
            "data_speed": self.data[2] if self.data else None,
            "bands": [{
                "freq": fo.freq,
                "mode": ("FM", "FM-N", "AM")[fo.mode] if 0 <= fo.mode <= 2 else "?",
                "busy": busy[b],
                "tone": TONES[fo.tone_no] if fo.tone and fo.tone_no < len(TONES) else 0.0,
                "ctcss": TONES[fo.ctcss_no] if fo.ctcss and fo.ctcss_no < len(TONES) else 0.0,
                "shift": ("", "+", "-")[fo.shift] if 0 <= fo.shift <= 2 else "",
                "offset": fo.offset,
                "tx_ok": all(in_ham_band(f) for f in transmit_freqs(fo)),
                "power": self._power[b],
            } for b, fo in enumerate(fos)],
        }
        return st

    # ---- tuning --------------------------------------------------------------------------
    def _tune(self, band: int, hz: int, **changes) -> int:
        hz, step = nearest_channel(int(hz))
        fo = self._fo(band)
        new = replace(fo, freq=hz, step=step, **changes)
        if new != fo:
            self._put(new)
        return hz

    def set_freq(self, hz: int) -> None:
        self._tune(self.rx_band, hz)

    def set_band_freq(self, band: int, hz: int) -> None:
        """Either side's frequency, from the radio panel."""
        if band not in (A, B):
            raise RigError("band A or band B")
        self._tune(band, hz)

    def set_mode(self, mode: Mode) -> None:
        if mode in (Mode.FM, Mode.DATA_FM):
            code = MODE_FM
        elif mode == Mode.AM:
            code = MODE_AM
        else:
            raise RigError(f"this radio does FM (and receives AM): it has no {mode.value}")
        fo = self._fo(self.rx_band)
        if fo.mode != code and not (code == MODE_FM and fo.mode == MODE_NFM):
            self._put(replace(fo, mode=code))

    def set_tx_freq(self, hz: int) -> None:
        """The other band becomes the transmitter, on `hz`: no repeater shift, the uplink tone
        if one was asked for, and the radio's PTT moved to that band."""
        hz, _ = nearest_channel(int(hz))
        if not in_ham_band(hz):
            raise RigError(f"TRANSMIT FREQUENCY REFUSED: {hz / 1e6:.4f} MHz is outside {HAM_TEXT}.")
        band = self.tx_band
        changes = dict(shift=SHIFT_NONE, reverse=0)
        if self.tone is not None:
            changes.update(self._tone_fields())
        self._tune(band, hz, **changes)
        ctrl, ptt = self._bc()
        if ptt != band:
            self._ask(cmd_bc_set(ctrl, band))
        if self._dual is False:                  # one band showing: the downlink would not be heard
            self._ask(cmd_dual_set(False))
            self._dual = True

    def _tone_fields(self) -> dict:
        if not self.tone:
            return dict(tone=0, ctcss=0, dcs=0)
        return dict(tone=1, ctcss=0, dcs=0, tone_no=tone_number(self.tone))

    def set_tx_tone(self, hz: float) -> None:
        """The tone sent with transmissions on the transmit band (0 = none)."""
        hz = float(hz or 0.0)
        if hz:
            tone_number(hz)                      # refuse a tone the radio does not have before anything is sent
        self.tone = hz
        fo = self._fo(self.tx_band)
        new = replace(fo, **self._tone_fields())
        if new != fo:
            self._put(new)

    def write_memory(self, channel: int, out_hz: int, offset_hz: int, tone_hz: float = 0.0, name: str = "") -> None:
        """Store a repeater (or a simplex frequency) in one of the radio's memory channels:
        what it transmits on, which way and how far its input is, and the tone to send."""
        if not 0 <= int(channel) <= 999:
            raise RigError("memory channels are 0 to 999")
        hz, step = nearest_channel(int(out_hz))
        tone = dict(tone=1, tone_no=tone_number(tone_hz)) if tone_hz else dict(tone=0)
        fo = Fo(0, hz, step, SHIFT_UP if offset_hz > 0 else SHIFT_DOWN if offset_hz < 0 else SHIFT_NONE,
                offset=abs(int(offset_hz)) or 600_000, **tone)
        for f in transmit_freqs(fo):
            if not in_ham_band(f):
                raise RigError(f"memory {channel} not written: it would transmit on {f / 1e6:.4f} MHz, outside "
                               f"{HAM_TEXT}")
        self._ask(cmd_me_set(int(channel), fo))
        label = "".join(ch for ch in name.upper() if ch.isalnum() or ch in " -/")[:6]
        if label:
            try:
                self._ask(cmd_mn_set(int(channel), label))
            except RigError:
                pass                             # the frequency is stored; a name is a nicety

    def read_memory(self, channel: int):
        """What is in a memory channel: (Fo, lock-out, name), or None when it is empty."""
        try:
            _ch, fo, lock = parse_me(self._ask(cmd_me_read(int(channel))))
        except RadioRefused:
            return None
        try:
            name = self._ask(cmd_mn_read(int(channel))).partition(",")[2]
        except RigError:
            name = ""
        return fo, lock, name

    def read_memories(self, first: int, last: int, progress=None) -> dict:
        """Every memory from `first` to `last` that holds something: {channel: (Fo, lock-out, name)}.
        `progress(channel)` is called as it goes and may return True to stop."""
        out = {}
        for ch in range(int(first), int(last) + 1):
            got = self.read_memory(ch)
            if got is not None:
                out[ch] = got
            if progress is not None and progress(ch):
                break
        return out

    def store_memory(self, channel: int, fo: Fo, name: str = "", lockout: int = 0) -> None:
        """Write a memory channel exactly as given (the frequency must fit the step in it). One
        that could transmit outside the amateur bands is refused here, before the radio is asked."""
        if not 0 <= int(channel) < MEMORIES:
            raise RigError("memory channels are 0 to 999")
        for f in transmit_freqs(fo)[1:]:         # (a receive-only frequency may be stored: only a shift is checked)
            if not in_ham_band(f):
                raise RigError(f"memory {channel} not written: it would transmit on {f / 1e6:.4f} MHz, outside "
                               f"{HAM_TEXT}")
        try:
            self._ask(cmd_me_set(int(channel), fo, 1 if lockout else 0))
        except RadioRefused:
            raise RigError(f"the radio would not take memory {channel} ({fo.freq / 1e6:.4f} MHz): outside what "
                           "it receives, or off its tuning steps") from None
        label = "".join(ch for ch in name if ch.isalnum() or ch in " -/")[:NAME_LEN]
        if label:
            try:
                self._ask(cmd_mn_set(int(channel), label))
            except RigError:
                pass                             # the frequency is stored; a name is a nicety

    def clear_memory(self, channel: int) -> None:
        try:
            self._ask(cmd_me_clear(int(channel)))
        except RadioRefused:
            pass                                 # it was empty already

    def split_off(self) -> None:
        """Transmit on the band that is being received again."""
        self._ask(cmd_bc_set(self.rx_band, self.rx_band))

    def set_rx_band(self, band: int) -> None:
        """Which side counts as the receiver (the downlink); the other is then the uplink."""
        if band not in (A, B):
            raise RigError("band A or band B")
        self.rx_band = band

    def set_ptt_band(self, band: int) -> None:
        """Which side transmits (and is worked from the radio's own front panel)."""
        if band not in (A, B):
            raise RigError("band A or band B")
        if self._keyed:
            raise RigError("stop transmitting before changing the band that transmits")
        self._ask(cmd_bc_set(band, band))

    def set_power(self, level: int, band: int | None = None) -> None:
        if level not in (0, 1, 2):
            raise RigError("power is HIGH, MEDIUM or LOW")
        if band is None:
            band = self._bc()[1]
        self._ask(cmd_power_set(band, level))
        self._power[band] = level

    def set_dual(self, both: bool) -> None:
        self._ask(cmd_dual_set(not both))
        self._dual = bool(both)

    # ---- transmitting ----------------------------------------------------------------------
    def check_tx(self, method: str = "cat") -> None:
        """Raise unless a transmission started now would be inside the amateur bands. Asked of
        the radio afresh each time: the operator may have turned its knob since the last look.

        Keyed by CAT, the radio transmits on its PTT band. Keyed through the DATA socket (a
        sound interface's RTS line), it transmits on its DATA BAND (menu 517), whatever the
        PTT band is (seen on the radio, 2026-12-01). The radio is asked which that is; if it
        will not say, both bands have to be inside."""
        if method == "cat":
            bands: tuple = (self._bc()[1],)
            why = ""
        else:
            data = self._read_data()
            bands = (data[0],) if data else (A, B)
            why = (" Keying through the DATA socket transmits on the radio's DATA BAND (menu 517)" +
                   (f", which is band {NAMES[data[0]]}." if data else
                    ", which this radio would not tell the computer, so both bands have to be inside."))
        for band in bands:
            for f in transmit_freqs(self._fo(band)):
                if not in_ham_band(f):
                    raise RigError(f"TRANSMIT REFUSED: band {NAMES[band]} is on {f / 1e6:.4f} MHz, outside "
                                   f"{HAM_TEXT}.{why}")

    def set_ptt(self, on: bool) -> None:
        if on:
            self.check_tx("cat")
            self._ask(cmd_tx())
            self._keyed = True
        else:
            try:
                self._ask(cmd_rx())
            except RadioRefused:
                pass                             # it was not transmitting
            self._keyed = False
