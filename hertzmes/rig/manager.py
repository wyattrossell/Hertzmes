"""RigManager: owns the active radio on a worker thread and reports via Qt signals.

All CAT traffic happens on one thread so the touch UI never blocks on a serial
port. PTT is guarded by a transmit watchdog and is always dropped on disconnect.
"""

from __future__ import annotations

import queue
import threading
import time

from PySide6.QtCore import QObject, Signal

from .base import Mode, Rig, RigError, RigState
from .presets import Preset, build_rig
from .transport import SerialTransport

POLL_INTERVAL = 0.25
MAX_POLL_FAILS = 4
PTT_CONFIRM_S = 1.5          # how long a radio is given to report that it has started transmitting
NOT_TRANSMITTING = ("PTT is on but the radio reports that it is receiving: nothing is going out. "
                    "Check the radio: a menu or tool screen left open (SWR scan, for one), a "
                    "transmit lock, or a protection warning.")


class RigManager(QObject):
    stateChanged = Signal(object)            # RigState
    connectionChanged = Signal(bool, str)    # connected, preset name
    busyChanged = Signal(bool)               # connecting in progress
    error = Signal(str)

    def __init__(self, tx_timeout_s: float = 180, parent=None):
        super().__init__(parent)
        self.tx_timeout_s = tx_timeout_s
        self.state = RigState()
        self.preset: Preset | None = None
        self.connected = False
        self._rig: Rig | None = None
        self._ptt_line = None                # separate SerialTransport for RTS/DTR keying
        self._ptt_on = False
        self._tx_since = 0.0
        self._tx_seen = False                # this radio has reported "transmitting" while keyed
        self._tx_warned = False              # the operator has been told this keying is not going out
        self._want_freq: int | None = None
        self._want_tx: int | None = None
        self._fails = 0
        self._q: queue.Queue = queue.Queue()
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="rig", daemon=True)
        self._thread.start()

    # ---- public API (any thread) -----------------------------------------
    def connect_preset(self, preset: Preset) -> None:
        self._q.put(lambda: self._connect(preset))

    def disconnect_rig(self) -> None:
        self._q.put(lambda: self._disconnect(""))

    def set_freq(self, hz: int) -> None:
        first = self._want_freq is None
        self._want_freq = int(hz)            # coalesce rapid tuning into the newest value
        if first:
            self._q.put(self._apply_freq)

    def set_tx_freq(self, hz: int) -> None:
        """A transmit frequency of its own (split), for radios whose driver has `tx_tune`."""
        first = self._want_tx is None
        self._want_tx = int(hz)
        if first:
            self._q.put(self._apply_tx)

    @property
    def cat(self) -> bool:
        """False when the connected radio is tuned by hand (audio and a keying line only)."""
        return bool(getattr(self._rig, "cat", True))

    @property
    def receive_only(self) -> bool:
        """True when what is connected has no transmitter (an SDR receiver by itself)."""
        return bool(getattr(self._rig, "receive_only", False))

    @property
    def tx_tune(self) -> bool:
        """True when the connected radio can be given a transmit frequency of its own."""
        return bool(getattr(self._rig, "tx_tune", False))

    def set_mode(self, mode: Mode) -> None:
        self._q.put(lambda: self._need_rig().set_mode(mode))

    def set_ptt(self, on: bool) -> None:
        self._q.put(lambda: self._set_ptt(on))

    def split_off(self) -> None:
        """Take the radio out of split (the outcome shows in the next state)."""
        self._q.put(lambda: self._need_rig().split_off())

    def shutdown(self) -> None:
        """Drop PTT, close the port and stop the worker. Safe to call twice."""
        if self._stop:
            return
        self._q.put(lambda: self._disconnect(""))
        self._q.put(self._halt)
        self._thread.join(timeout=3)

    # ---- worker thread ----------------------------------------------------
    def _halt(self) -> None:
        self._stop = True

    def _run(self) -> None:
        last_poll = 0.0
        while not self._stop:
            try:
                job = self._q.get(timeout=POLL_INTERVAL if self._rig else 0.5)
            except queue.Empty:
                job = None
            if job:
                try:
                    job()
                except RigError as e:
                    self.error.emit(str(e))
                except Exception as e:           # a driver bug must not kill the rig thread
                    self.error.emit(f"internal error: {e!r}")
            if self._rig and time.monotonic() - last_poll >= POLL_INTERVAL:
                self._poll()
                last_poll = time.monotonic()

    def _need_rig(self) -> Rig:
        if not self._rig:
            raise RigError("no radio connected")
        return self._rig

    def _connect(self, preset: Preset) -> None:
        self._disconnect("")
        self.busyChanged.emit(True)
        try:
            rig = build_rig(preset)
            rig.open()
            if preset.ptt in ("rts", "dtr") and preset.ptt_port:
                try:
                    self._ptt_line = SerialTransport(preset.ptt_port, 9600)
                except RigError:
                    rig.close()
                    raise
        finally:
            self.busyChanged.emit(False)
        self._rig, self.preset, self._fails = rig, preset, 0
        self._tx_seen = self._tx_warned = False
        self.connected = True
        self.connectionChanged.emit(True, preset.name)

    def _disconnect(self, reason: str) -> None:
        if self._rig:
            if self._ptt_on:
                try:
                    self._key(False)
                except RigError:
                    pass
            try:
                self._rig.close()
            except Exception:
                pass
        if self._ptt_line:
            self._ptt_line.close()
            self._ptt_line = None
        was = self.connected
        self._rig, self._ptt_on, self.connected = None, False, False
        self._want_freq = self._want_tx = None
        if was:
            self.state = RigState()
            self.stateChanged.emit(self.state)
            self.connectionChanged.emit(False, reason)

    def _apply_freq(self) -> None:
        hz, self._want_freq = self._want_freq, None
        if hz is not None:
            self._need_rig().set_freq(hz)

    def _apply_tx(self) -> None:
        hz, self._want_tx = self._want_tx, None
        if hz is not None:
            self._need_rig().set_tx_freq(hz)

    def _key(self, on: bool) -> None:
        if on and getattr(self._rig, "receive_only", False):
            raise RigError("This is a receiver: it cannot transmit.")
        method = self.preset.ptt if self.preset else "cat"
        if method == "cat":
            self._rig.set_ptt(on)
        elif method in ("rts", "dtr"):
            if self._ptt_line:
                self._ptt_line.set_line(method, on)
            else:
                self._rig.set_line(method, on)
        elif on:
            raise RigError("PTT is set to NONE (VOX) for this preset")

    def _set_ptt(self, on: bool) -> None:
        self._need_rig()
        if on == self._ptt_on:
            return
        self._key(on)
        self._ptt_on = on
        self._tx_since = time.monotonic()
        self._tx_warned = False
        self.state.ptt = on
        self.stateChanged.emit(self.state)

    def _poll(self) -> None:
        if self._ptt_on and time.monotonic() - self._tx_since > self.tx_timeout_s:
            try:
                self._set_ptt(False)
            except RigError:
                pass
            self.error.emit(f"TX watchdog: transmitter unkeyed after {int(self.tx_timeout_s)} s")
        try:
            st = self._rig.poll()
        except RigError as e:
            self._fails += 1
            if self._fails >= MAX_POLL_FAILS:
                self.error.emit(f"Lost contact with radio: {e}")
                self._disconnect("link lost")
            return
        self._fails = 0
        if self._ptt_on:
            # A radio can accept the transmit command and still not transmit (a lock, or its
            # own protection). The screen goes on showing what Hertzmes is asking for, so say
            # so, once per keying, when the radio itself reports receive.
            if st.ptt:
                self._tx_seen = True
            elif (not self._tx_warned and time.monotonic() - self._tx_since > PTT_CONFIRM_S
                  and (self._tx_seen or getattr(self._rig, "ptt_readback", False))):
                self._tx_warned = True
                self.error.emit(NOT_TRANSMITTING)
        st.ptt = st.ptt or self._ptt_on
        self.state = st
        self.stateChanged.emit(st)
