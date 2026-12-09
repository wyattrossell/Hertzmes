"""Yaesu 5-byte binary CAT: FT-817/818, FT-857D, FT-897D."""

from __future__ import annotations

from .base import Mode, RigError, RigState, TransportRig

TIMEOUT = 0.6

MODES = {0x00: Mode.LSB, 0x01: Mode.USB, 0x02: Mode.CW, 0x03: Mode.CWR, 0x04: Mode.AM,
         0x06: Mode.FM, 0x08: Mode.FM, 0x0A: Mode.DATA_U, 0x0C: Mode.DATA_FM,
         0x82: Mode.CW, 0x83: Mode.CWR, 0x88: Mode.FM}
_CODES = {Mode.LSB: 0x00, Mode.USB: 0x01, Mode.CW: 0x02, Mode.CWR: 0x03, Mode.AM: 0x04,
          Mode.FM: 0x08, Mode.DATA_U: 0x0A, Mode.DATA_L: 0x0A, Mode.RTTY: 0x0A,
          Mode.RTTYR: 0x0A, Mode.DATA_FM: 0x0C}

READ_FREQ = b"\x00\x00\x00\x00\x03"


def parse_freq_mode(r: bytes) -> tuple[int, int]:
    """5-byte reply -> (Hz, mode byte). Raises ValueError if it is not valid BCD."""
    if len(r) != 5:
        raise ValueError("short reply")
    return int(r[:4].hex()) * 10, r[4]


class YaesuLegacyRig(TransportRig):
    def _cmd(self, data: bytes, nreply: int) -> bytes:
        self.t.flush_input()
        self.t.write(data)
        r = self.t.read_exact(nreply, self._wait(TIMEOUT))
        if len(r) < nreply:
            raise RigError("no reply from radio (check port, CAT RATE menu and cable)")
        return r

    def poll(self) -> RigState:
        try:
            freq, mode = parse_freq_mode(self._cmd(READ_FREQ, 5))
        except ValueError:
            raise RigError("garbled frequency reply (wrong baud rate?)") from None
        st = RigState(freq=freq, mode=MODES.get(mode))
        st.ptt = not (self._cmd(b"\x00\x00\x00\x00\xf7", 1)[0] & 0x80)
        if not st.ptt:
            st.smeter = float(self._cmd(b"\x00\x00\x00\x00\xe7", 1)[0] & 0x0F)
        return st

    def set_freq(self, hz: int) -> None:
        if not 0 <= hz < 1_000_000_000:
            raise RigError("frequency out of range")
        self._cmd(bytes.fromhex(f"{hz // 10:08d}") + b"\x01", 1)

    def set_mode(self, mode: Mode) -> None:
        self._cmd(bytes([_CODES[mode], 0, 0, 0, 0x07]), 1)

    def set_ptt(self, on: bool) -> None:
        self._cmd(b"\x00\x00\x00\x00" + (b"\x08" if on else b"\x88"), 1)
