"""Hamlib rigctld network client and the built-in simulator."""

from __future__ import annotations

import math
import random
import time

from .base import Mode, Rig, RigError, RigState, TransportRig

TIMEOUT = 1.5

_HL_MODES = {"USB": Mode.USB, "LSB": Mode.LSB, "CW": Mode.CW, "CWR": Mode.CWR,
             "RTTY": Mode.RTTY, "RTTYR": Mode.RTTYR, "AM": Mode.AM, "FM": Mode.FM,
             "WFM": Mode.FM, "FMN": Mode.FM, "PKTUSB": Mode.DATA_U, "PKTLSB": Mode.DATA_L,
             "PKTFM": Mode.DATA_FM}
_HL_NAMES = {Mode.USB: "USB", Mode.LSB: "LSB", Mode.CW: "CW", Mode.CWR: "CWR",
             Mode.RTTY: "RTTY", Mode.RTTYR: "RTTYR", Mode.AM: "AM", Mode.FM: "FM",
             Mode.DATA_U: "PKTUSB", Mode.DATA_L: "PKTLSB", Mode.DATA_FM: "PKTFM"}


class HamlibRig(TransportRig):
    """Talks to `rigctld`, which gives access to every radio Hamlib supports."""

    def __init__(self, open_transport, model=None):
        super().__init__(open_transport, model)
        self._ptt_ok = True
        self._smeter_ok = True

    def _cmd(self, line: str, nlines: int = 1) -> list[str]:
        self.t.flush_input()
        self.t.write(line.encode("ascii") + b"\n")
        out: list[str] = []
        while len(out) < nlines:
            raw = self.t.read_until(b"\n", TIMEOUT)
            if not raw.endswith(b"\n"):
                raise RigError(f"rigctld did not answer '{line}'")
            s = raw.decode("ascii", "replace").strip()
            if s.startswith("RPRT"):
                code = s[4:].strip()
                if code != "0":
                    raise RigError(f"rigctld error {code} for '{line}'")
                break
            out.append(s)
        return out

    def poll(self) -> RigState:
        try:
            st = RigState(freq=int(float(self._cmd("f")[0])))
        except (ValueError, IndexError):
            raise RigError("bad frequency from rigctld") from None
        m = self._cmd("m", 2)
        st.mode = _HL_MODES.get(m[0]) if m else None
        if self._ptt_ok:
            try:
                st.ptt = self._cmd("t")[0] != "0"
            except (RigError, IndexError):
                self._ptt_ok = False
        if not st.ptt and self._smeter_ok:
            try:
                db = float(self._cmd("l STRENGTH")[0])      # dB relative to S9
                st.smeter = max(0.0, 9 + db / 6) if db < 0 else min(15.0, 9 + db / 10)
            except (RigError, IndexError, ValueError):
                self._smeter_ok = False
        return st

    def set_freq(self, hz: int) -> None:
        self._cmd(f"F {hz}")

    def set_mode(self, mode: Mode) -> None:
        self._cmd(f"M {_HL_NAMES[mode]} 0")

    def set_ptt(self, on: bool) -> None:
        self._cmd(f"T {1 if on else 0}")


class SimRig(Rig):
    """A pretend radio so every screen can be exercised with no hardware attached."""

    def __init__(self):
        self.state = RigState(freq=14_074_000, mode=Mode.USB)
        self._t0 = time.monotonic()

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def poll(self) -> RigState:
        s = self.state
        t = time.monotonic() - self._t0
        sm = None if s.ptt else max(0.0, 5 + 3 * math.sin(t / 3) + random.uniform(-0.4, 0.4))
        return RigState(s.freq, s.mode, s.ptt, sm)

    def set_freq(self, hz: int) -> None:
        if not 30_000 <= hz <= 1_300_000_000:
            raise RigError("frequency out of range")
        self.state.freq = hz

    def set_mode(self, mode: Mode) -> None:
        self.state.mode = mode

    def set_ptt(self, on: bool) -> None:
        self.state.ptt = on
