"""Common rig abstractions shared by every CAT driver."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum


class Mode(str, Enum):
    LSB = "LSB"
    USB = "USB"
    CW = "CW"
    CWR = "CW-R"
    AM = "AM"
    FM = "FM"
    RTTY = "RTTY"
    RTTYR = "RTTY-R"
    DATA_U = "DATA-U"
    DATA_L = "DATA-L"
    DATA_FM = "DATA-FM"


@dataclass
class RigState:
    freq: int = 0                 # Hz, VFO A
    mode: Mode | None = None
    ptt: bool = False
    smeter: float | None = None   # S-units; 9.0 = S9, 11.0 = S9+20 dB
    split: bool = False           # radio transmits on its other VFO, not on `freq`
    tx_freq: int = 0              # Hz it will transmit on while in split (0 = the radio did not say)
    extra: dict | None = None     # more than one VFO's worth, for a radio with a panel of its own (TM-V71A)


class RigError(Exception):
    """CAT link or protocol failure."""


class Rig(ABC):
    """One connected transceiver. Calls block and are made from the rig worker thread."""

    #: True when the radio can be keyed by a CAT command.
    cat_ptt = True
    #: True when poll() reliably says whether the radio itself is transmitting (checked on
    #: real hardware), so a transmit command that the radio accepted but did not act on
    #: can be noticed straight away. Otherwise that is only noticed once the radio has
    #: been seen to report transmit during this connection.
    ptt_readback = False
    #: False for a radio the computer cannot tune (sound and a keying line only): what it is
    #: "set" to is then only a note of where the operator has put it.
    cat = True
    #: True for a receiver with no transmitter at all (an SDR used by itself).
    receive_only = False
    #: True when set_tx_freq() works: the radio can be given a transmit frequency of its own.
    tx_tune = False
    #: True for a radio that goes on receiving (on its other band) while it transmits.
    full_duplex = False
    #: True when set_tx_tone() works.
    tone_cat = False
    #: The tuning steps, Hz, of a radio that can only be put on channels; empty = tunes freely.
    steps: tuple = ()
    #: True to stop transmitting as soon as the radio stops answering, without waiting for
    #: the link to be given up as lost.
    unkey_on_fault = False
    #: Set by poll(): why the radio must not be transmitting as it now stands ("" = no reason).
    tx_fault = ""
    #: True when send_cw() works: the radio keys real Morse itself from text sent over CAT.
    keys_cw = False

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def poll(self) -> RigState: ...

    @abstractmethod
    def set_freq(self, hz: int) -> None: ...

    @abstractmethod
    def set_mode(self, mode: Mode) -> None: ...

    @abstractmethod
    def set_ptt(self, on: bool) -> None: ...

    def set_line(self, line: str, on: bool) -> None:
        """Drive RTS/DTR on the CAT port (hardware PTT sharing the CAT cable)."""
        raise RigError("this connection has no RTS/DTR lines")

    def check_tx(self, method: str = "cat") -> None:
        """Called before the radio is keyed by any method: raise RigError to forbid it."""

    def send_cw(self, text: str, wpm: int) -> None:
        """Have the radio send text in Morse with its own keyer (real CW, not an audio tone)."""
        raise RigError("this radio cannot be keyed for Morse from here")

    def stop_cw(self) -> None:
        """Stop what send_cw() started, as far as the radio allows."""

    def set_tx_tone(self, hz: float) -> None:
        """The CTCSS tone sent with transmissions (0 = none)."""
        raise RigError("the tone cannot be set from here on this radio: set it on the radio itself")

    def set_tx_freq(self, hz: int) -> None:
        """Transmit on `hz` while still receiving where set_freq() put the radio (split on,
        the other VFO tuned). Satellites need it: the uplink is on another band."""
        raise RigError("this radio type cannot be given a separate transmit frequency from here: "
                       "set the uplink on the radio itself")

    def split_off(self) -> None:
        """Leave split: transmit on the frequency being received again."""
        raise RigError("split cannot be switched off from here on this radio: use the radio's own control")


class TransportRig(Rig):
    """Base for drivers that talk over a byte Transport (serial or TCP)."""

    #: how long to wait for an answer, seconds; None = the driver's own (an old radio may need longer)
    reply_timeout: float | None = None

    def __init__(self, open_transport, model=None):
        self._open_transport = open_transport
        self.model = model
        self.t = None

    def _wait(self, usual: float) -> float:
        return self.reply_timeout or usual

    def open(self) -> None:
        self.t = self._open_transport()
        try:
            self.poll()          # prove the link before reporting "connected"
        except RigError:
            self.close()
            raise

    def close(self) -> None:
        if self.t is not None:
            self.t.close()
            self.t = None

    def set_line(self, line: str, on: bool) -> None:
        if self.t is None:
            raise RigError("not connected")
        self.t.set_line(line, on)


def s_from_scale(raw: float, s9: float, full: float) -> float:
    """Map a raw meter reading to S-units given the raw values for S9 and S9+60 dB."""
    if raw <= s9:
        return max(0.0, raw / s9 * 9.0)
    return 9.0 + min(1.0, (raw - s9) / (full - s9)) * 6.0
