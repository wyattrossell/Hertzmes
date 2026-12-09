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
        self._split_on = False
        self._tx_hz = 0
        #: rigctld was started here and told to work the RTS / DTR keying line on the radio's port
        self.keys_line = False
        #: where this radio may transmit, if the model says (a radio opened up beyond the amateur bands)
        self.tx_bands = tuple(getattr(model, "tx_bands", ()) or ())

    def _cmd(self, line: str, nlines: int = 1) -> list[str]:
        self.t.flush_input()
        self.t.write(line.encode("ascii") + b"\n")
        out: list[str] = []
        while len(out) < nlines:
            raw = self.t.read_until(b"\n", self._wait(TIMEOUT))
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

    def set_line(self, line: str, on: bool) -> None:
        """Keying by RTS or DTR on the port rigctld holds: rigctld has the line, so ask it."""
        if not self.keys_line:
            raise RigError("this radio is reached through rigctld: choose CAT as the PTT method, or a "
                           "separate PTT PORT for RTS / DTR keying")
        self._cmd(f"T {1 if on else 0}")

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
        if on:
            self.check_tx()
        self._cmd(f"T {1 if on else 0}")

    tx_tune = True

    def set_tx_freq(self, hz: int) -> None:
        if self.tx_bands and not any(lo < hz < hi for lo, hi in self.tx_bands):
            raise RigError(f"TRANSMIT FREQUENCY REFUSED: {hz / 1e6:.4f} MHz is outside this radio's amateur bands.")
        if not self._split_on:
            self._cmd("S 1 VFOB")            # split on, transmitting on the other VFO
            self._split_on = True
        self._cmd(f"I {hz}")
        self._tx_hz = int(hz)

    def split_off(self) -> None:
        self._cmd("S 0 VFOA")
        self._split_on = False

    def check_tx(self, method: str = "cat") -> None:
        """For a model with transmit limits: refuse outside them. All that can be gone by is
        the frequency rigctld reports (or the transmit frequency this program gave it)."""
        if not self.tx_bands:
            return
        try:
            hz = self._tx_hz if self._split_on and self._tx_hz else int(float(self._cmd("f")[0]))
        except (ValueError, IndexError):
            raise RigError("TRANSMIT REFUSED: rigctld did not say what frequency the radio is on") from None
        if not any(lo < hz < hi for lo, hi in self.tx_bands):
            text = " and ".join(f"{lo / 1e6:g}-{hi / 1e6:g}" for lo, hi in self.tx_bands)
            raise RigError(f"TRANSMIT REFUSED: {hz / 1e6:.4f} MHz is outside {text} MHz.")


class ManualRig(Rig):
    """A radio with no computer control at all: a handheld or any FM set on a sound-card
    interface (a Digirig, say), keyed by the interface's RTS or DTR line. The operator tunes
    it; the frequency and mode held here are only a note of where it has been put, so that
    the log and the other screens know the band."""

    cat = False
    cat_ptt = False

    def __init__(self, open_transport=None):
        self._open_transport = open_transport      # None: no keying line either (VOX)
        self.t = None
        self.state = RigState(mode=Mode.FM)

    def open(self) -> None:
        if self._open_transport is not None:
            self.t = self._open_transport()

    def close(self) -> None:
        if self.t is not None:
            self.t.close()
            self.t = None

    def poll(self) -> RigState:
        return RigState(self.state.freq, self.state.mode)

    def set_freq(self, hz: int) -> None:
        self.state.freq = hz

    def set_mode(self, mode: Mode) -> None:
        self.state.mode = mode

    def set_ptt(self, on: bool) -> None:
        raise RigError("this radio has no CAT: choose RTS or DTR as its PTT method")

    def set_line(self, line: str, on: bool) -> None:
        if self.t is None:
            raise RigError("no serial port is set for keying this radio")
        self.t.set_line(line, on)


class SdrRig(Rig):
    """An SDR receiver by itself: tuned by the computer, and never able to transmit. The
    frequency and mode kept here are what the receiver is given (see Ctx)."""

    cat_ptt = False
    receive_only = True

    def __init__(self):
        self.state = RigState(freq=146_520_000, mode=Mode.FM)

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def poll(self) -> RigState:
        return RigState(self.state.freq, self.state.mode)

    def set_freq(self, hz: int) -> None:
        if not 1_000_000 <= hz <= 6_000_000_000:
            raise RigError("frequency out of range for an SDR receiver")
        self.state.freq = hz

    def set_mode(self, mode: Mode) -> None:
        self.state.mode = mode

    def set_ptt(self, on: bool) -> None:
        if on:
            raise RigError("This is a receiver: it cannot transmit.")

    def set_line(self, line: str, on: bool) -> None:
        if on:
            raise RigError("This is a receiver: it cannot transmit.")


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
        return RigState(s.freq, s.mode, s.ptt, sm, s.split, s.tx_freq if s.split else 0)

    def set_freq(self, hz: int) -> None:
        if not 30_000 <= hz <= 1_300_000_000:
            raise RigError("frequency out of range")
        self.state.freq = hz

    def set_mode(self, mode: Mode) -> None:
        self.state.mode = mode

    def set_ptt(self, on: bool) -> None:
        self.state.ptt = on

    tx_tune = True

    def set_tx_freq(self, hz: int) -> None:
        if not 30_000 <= hz <= 1_300_000_000:
            raise RigError("frequency out of range")
        self.state.split, self.state.tx_freq = True, hz

    def split_off(self) -> None:
        self.state.split = False
