"""Icom CI-V."""

from __future__ import annotations

import time

from .base import Mode, RigError, RigState, TransportRig, s_from_scale

PRE = b"\xfe\xfe"
END = b"\xfd"
CTRL = 0xE0          # controller (this program) address
TIMEOUT = 0.6

_MODES = {0x00: Mode.LSB, 0x01: Mode.USB, 0x02: Mode.AM, 0x03: Mode.CW, 0x04: Mode.RTTY,
          0x05: Mode.FM, 0x06: Mode.FM, 0x07: Mode.CWR, 0x08: Mode.RTTYR}
_CODES = {Mode.LSB: 0x00, Mode.USB: 0x01, Mode.AM: 0x02, Mode.CW: 0x03, Mode.RTTY: 0x04,
          Mode.FM: 0x05, Mode.CWR: 0x07, Mode.RTTYR: 0x08}
_DATA_BASE = {Mode.DATA_U: Mode.USB, Mode.DATA_L: Mode.LSB, Mode.DATA_FM: Mode.FM}
_DATA_OF = {v: k for k, v in _DATA_BASE.items()}


def freq_to_bcd(hz: int) -> bytes:
    """10 BCD digits, least-significant pair first."""
    if not 0 <= hz <= 9_999_999_999:
        raise RigError("frequency out of range")
    return bytes.fromhex(f"{hz:010d}")[::-1]


def bcd_to_freq(b: bytes) -> int:
    try:
        return int(b[::-1].hex())
    except ValueError:
        raise RigError(f"bad BCD frequency {b.hex()}") from None


def frames(buf: bytes):
    """Yield (to, frm, payload) for each complete CI-V frame in buf."""
    for chunk in buf.split(END)[:-1]:
        i = chunk.rfind(PRE)
        if i < 0:
            continue
        body = chunk[i + 2:]
        if len(body) >= 3:
            yield body[0], body[1], body[2:]


class NoReply(RigError):
    """The radio said nothing at all (as opposed to refusing the command)."""


class IcomRig(TransportRig):
    mode_filter = False              # the set-mode command must name a filter (see XieguRig)
    unsupported: tuple = ()          # modes the radio acknowledges but does not have

    def __init__(self, open_transport, model=None, civ: int | None = None):
        super().__init__(open_transport, model)
        self.addr = civ or (model.civ if model else 0x94)
        # the IC-735 (and the IC-731) send and take frequencies as four bytes, not five
        self.freq_bytes = 4 if model is not None and "civ4" in getattr(model, "quirks", ()) else 5
        self.has_data = bool(model.data_mode) if model else True
        self.cat_ptt = bool(model.cat_ptt) if model else True
        self._ptt_read_ok = self.cat_ptt
        self._smeter_ok = True
        self._split_ok = True
        self._txf_ok = True
        self._split = False
        self._filter = 1            # filter number last reported with the mode

    def _xfer(self, cmd: bytes, data: bytes = b"") -> bytes:
        self.t.flush_input()
        self.t.write(PRE + bytes([self.addr, CTRL]) + cmd + data + END)
        deadline = time.monotonic() + self._wait(TIMEOUT)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            raw = self.t.read_until(END, left)
            if not raw.endswith(END):
                break
            for to, frm, payload in frames(raw):
                if to != CTRL or frm != self.addr:
                    continue                 # our own echo, or another device on the bus
                if payload[:1] == b"\xfb":
                    return b""
                if payload[:1] == b"\xfa":
                    raise RigError(f"radio rejected CI-V command {cmd.hex()}")
                if payload.startswith(cmd):
                    return payload[len(cmd):]
        raise NoReply(
            f"no CI-V reply from address {self.addr:02X}h (check port, baud rate and CI-V address)"
        )

    def poll(self) -> RigState:
        st = RigState(freq=bcd_to_freq(self._xfer(b"\x03")[:5]))
        m = self._xfer(b"\x04")
        st.mode = _MODES.get(m[0]) if m else None
        if len(m) > 1 and 1 <= m[1] <= 3:
            self._filter = m[1]
        if self.has_data and st.mode in _DATA_OF:
            try:
                d = self._xfer(b"\x1a\x06")
                if d[:1] == b"\x01":
                    st.mode = _DATA_OF[st.mode]
            except RigError:
                self.has_data = False
        if self._ptt_read_ok:
            try:
                st.ptt = self._xfer(b"\x1c\x00")[:1] == b"\x01"
            except RigError:
                self._ptt_read_ok = False
        if not st.ptt and self._smeter_ok:
            try:
                st.smeter = s_from_scale(int(self._xfer(b"\x15\x02")[:2].hex()), 120, 241)
            except (RigError, ValueError):
                self._smeter_ok = False
        if self._split_ok:
            try:
                st.split = self._xfer(b"\x0f")[:1] == b"\x01"      # 10h-12h are simplex / duplex
                self._split = st.split
            except RigError:
                self._split_ok = False                             # older radios cannot be asked
        if st.split and self._txf_ok:
            try:                                                   # the VFO not in use is the transmit one
                st.tx_freq = bcd_to_freq(self._xfer(b"\x25\x01")[:5])
            except RigError:
                self._txf_ok = False                               # radios without command 25h
        return st

    def set_freq(self, hz: int) -> None:
        if self.freq_bytes == 4 and hz > 99_999_999:
            raise RigError("frequency out of range for this radio")
        self._xfer(b"\x05", freq_to_bcd(hz)[:self.freq_bytes])

    def set_mode(self, mode: Mode) -> None:
        if mode in self.unsupported:
            raise RigError(f"this radio has no {mode.value} mode")
        base = _DATA_BASE.get(mode, mode)
        code = bytes([_CODES[base]])
        if not self.mode_filter:
            try:
                self._xfer(b"\x06", code)
            except NoReply:
                self.mode_filter = True      # a CI-V look-alike that ignores the short form
        if self.mode_filter:
            self._xfer(b"\x06", code + bytes([self._filter]))
        if self.has_data:
            on = bytes([0x01, self._filter if self.mode_filter else 0x01])
            self._xfer(b"\x1a\x06", on if mode in _DATA_BASE else b"\x00\x00")

    def set_ptt(self, on: bool) -> None:
        if not self.cat_ptt:
            raise RigError("this radio has no CAT PTT command - use RTS or DTR keying")
        self._xfer(b"\x1c\x00", b"\x01" if on else b"\x00")

    tx_tune = True

    def set_tx_freq(self, hz: int) -> None:
        """The VFO not in use is the transmit one (command 25h, which older radios lack).
        Not tried on a radio with a satellite band."""
        self._xfer(b"\x25\x01", freq_to_bcd(hz))
        if not self._split:
            self._xfer(b"\x0f", b"\x01")
            self._split = True

    def split_off(self) -> None:
        self._xfer(b"\x0f", b"\x00")     # answered with "OK" by a real X6100
        self._split = False


class XieguRig(IcomRig):
    """Xiegu X6100. It answers at the IC-705's address (A4h, 19200 baud) on the second
    of the two serial ports its USB socket provides; the first is the radio's own
    system console and must be left alone.

    Differences from an Icom, found on a real radio (2026-11-21):
    - "set mode" is ignored, with no reply at all, unless it names a filter (1-3);
    - RTTY and RTTY-R are acknowledged but select LSB: the radio has no RTTY mode;
    - the data flag (1A 06) is kept across mode changes and its second byte selects
      the filter, so the filter in use is sent back rather than a fixed 1.
    """

    mode_filter = True
    unsupported = (Mode.RTTY, Mode.RTTYR)

    @property
    def ptt_readback(self) -> bool:
        """1C 00 reads 01 while this radio transmits and 00 when it has accepted the transmit
        command but stayed in receive (both seen on a real radio)."""
        return self._ptt_read_ok
