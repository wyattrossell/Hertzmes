"""RigManager: owns the active radio on a worker thread and reports via Qt signals.

All CAT traffic happens on one thread so the touch UI never blocks on a serial
port. PTT is guarded by a transmit watchdog and is always dropped on disconnect.
"""

from __future__ import annotations

import queue
import threading
import time

from PySide6.QtCore import QObject, Signal

from . import cm108
from .base import Mode, Rig, RigError, RigState
from .presets import Preset, build_rig
from .transport import SerialTransport

POLL_INTERVAL = 0.25
MAX_POLL_FAILS = 4
PTT_CONFIRM_S = 1.5          # how long a radio is given to report that it has started transmitting
PASS_STALL_S = 3.0           # a satellite pass being worked must say it is still running this often
# A radio that reports its SWR meter while transmitting (0 to 255; a Yaesu does): at or above
# SWR_STOP on SWR_POLLS looks running, a transmission this program started is stopped, and for
# SWR_HOLD_S nothing keys the radio again, so that something sending by itself (the mail gateway,
# a beacon, a contact in progress) does not go on hammering a transmitter that has no antenna.
# 255 is what an FT-891 read while its own screen showed HI-SWR (2026-12-02). 200 is my choice:
# far above what a usable antenna reads on Yaesu's scale (about 3:1 is said to be near 77 to 126;
# NOT checked), so that a poor but workable antenna is never cut off.
SWR_STOP = 200
SWR_POLLS = 2
SWR_HOLD_S = 15.0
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
        self.swr_protect = True              # stop transmitting into an antenna the radio says is not there
        self.swr_hold_s = SWR_HOLD_S
        self._swr_bad = 0                    # looks running with the SWR meter at the top
        self._swr_until = 0.0                # no keying before then: the last transmission was stopped for SWR
        self.state = RigState()
        self.preset: Preset | None = None
        self.connected = False
        self._rig: Rig | None = None
        self._ptt_line = None                # separate SerialTransport for RTS/DTR keying
        self._ptt_on = False
        self.ptt_asked = 0.0                 # when PTT was last asked for (the state says so a moment later)
        self._keyed_by = ""                  # the method the radio was keyed by, so it is unkeyed the same way
        self._fault_told = False             # this keying's fault has been reported
        self._tx_logged = True               # this keying's frequency has been written to the event log
        self._cw_until = 0.0                 # the radio is keying Morse by itself until then
        self._alive_until = 0.0              # a pass is being worked: transmit only while this keeps moving on
        self.on_event = None                 # called with a line of text for every tuning and PTT event
        self._tx_since = 0.0
        self._rx_since = 0.0                 # when a keyed radio was first seen reporting receive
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

    @property
    def full_duplex(self) -> bool:
        """True when the connected radio goes on receiving while it transmits (two bands)."""
        return bool(getattr(self._rig, "full_duplex", False))

    @property
    def tone_cat(self) -> bool:
        """True when the connected radio's uplink tone can be set from here."""
        return bool(getattr(self._rig, "tone_cat", False))

    @property
    def steps(self) -> tuple:
        """The tuning steps of a radio that can only be put on channels (empty: tunes freely)."""
        return tuple(getattr(self._rig, "steps", ()) or ())

    def set_mode(self, mode: Mode) -> None:
        self._q.put(lambda: self._need_rig().set_mode(mode))

    def do(self, name: str, *args) -> None:
        """Something only some radios' drivers have (a band's power, which band transmits...)."""
        def job():
            fn = getattr(self._need_rig(), name, None)
            if fn is None:
                raise RigError("this radio cannot do that from here")
            fn(*args)
            self._event(f"{name} {' '.join(str(a) for a in args)}".strip())
        self._q.put(job)

    def ask(self, name: str, *args, done=None, **kwargs) -> None:
        """Like `do`, for something that gives an answer (reading a radio's memories): `done(result,
        error)` is called ON THE RIG THREAD when it is over, with error "" when it worked. Whoever
        asks passes the answer to the screen through a signal of its own."""
        def job():
            try:
                fn = getattr(self._need_rig(), name, None)
                if fn is None:
                    raise RigError("this radio cannot do that from here")
                result = fn(*args, **kwargs)
            except RigError as e:
                if done is not None:
                    done(None, str(e))
                raise
            if done is not None:
                done(result, "")
        self._q.put(job)

    @property
    def keys_cw(self) -> bool:
        """True when the connected radio can key real Morse itself from text."""
        return bool(getattr(self._rig, "keys_cw", False))

    def send_cw(self, text: str, wpm: int, seconds: float) -> None:
        """Have the radio key text in Morse with its own keyer. `seconds` is how long it will
        take: it is held to the TX watchdog's limit like every other transmission."""
        self._q.put(lambda: self._send_cw(text, int(wpm), float(seconds)))

    def _send_cw(self, text: str, wpm: int, seconds: float) -> None:
        rig = self._need_rig()
        if getattr(rig, "receive_only", False):
            raise RigError("This is a receiver: it cannot transmit.")
        if seconds > self.tx_timeout_s:
            raise RigError(f"That takes {seconds:.0f} s to send in Morse, longer than the TX watchdog allows. "
                           "Shorten it or raise the watchdog in SETUP.")
        check = getattr(rig, "check_tx", None)
        if check is not None:
            check("cat")
        rig.send_cw(text, wpm)
        self._cw_until = time.monotonic() + seconds + 0.5
        self._event(f"CW by the radio's keyer, {wpm} WPM, {seconds:.0f} s: {text}")

    def stop_tx(self) -> None:
        """Stop transmitting now, by every means there is, whatever this program believes
        the radio is doing."""
        self._q.put(self._force_unkey)

    def pass_alive(self, within: float = PASS_STALL_S) -> None:
        """Said by the satellite page on every update while it is steering the radio. If it
        stops saying so while the radio is keyed, the radio is unkeyed (see _poll)."""
        self._alive_until = time.monotonic() + within

    def pass_done(self) -> None:
        self._alive_until = 0.0

    def set_ptt(self, on: bool) -> None:
        if on:
            self.ptt_asked = time.monotonic()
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
                    self._event(f"REFUSED / FAILED: {e}")
                    self.error.emit(str(e))
                except Exception as e:           # a driver bug must not kill the rig thread
                    self.error.emit(f"internal error: {e!r}")
            if self._rig and time.monotonic() - last_poll >= POLL_INTERVAL:
                self._poll()
                last_poll = time.monotonic()

    def _event(self, text: str) -> None:
        if self.on_event is not None:
            try:
                self.on_event(text)
            except Exception:
                pass                             # a full disk must not stop the radio being unkeyed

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
            try:
                if preset.ptt in ("rts", "dtr") and preset.ptt_port:
                    self._ptt_line = SerialTransport(preset.ptt_port, 9600)
                elif preset.ptt == "cm108":
                    # a pin of the sound interface's own chip (a Digirig Lite): the interface
                    # is the one this preset's sound devices belong to
                    self._ptt_line = cm108.Line(cm108.find(preset.audio_out, preset.audio_in))
            except RigError:
                rig.close()
                raise
        finally:
            self.busyChanged.emit(False)
        self._rig, self.preset, self._fails = rig, preset, 0
        self._tx_seen = self._tx_warned = False
        self.connected = True
        self._event(f"CONNECTED {preset.name} [{preset.model.label}] PTT by {preset.ptt}")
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
        self._keyed_by, self._alive_until, self._cw_until = "", 0.0, 0.0
        self._swr_bad, self._swr_until = 0, 0.0
        self._want_freq = self._want_tx = None
        if was:
            self._event(f"DISCONNECTED{': ' + reason if reason else ''}")
            self.state = RigState()
            self.stateChanged.emit(self.state)
            self.connectionChanged.emit(False, reason)

    def _apply_freq(self) -> None:
        hz, self._want_freq = self._want_freq, None
        if hz is not None:
            self._need_rig().set_freq(hz)
            self._event(f"RECEIVE {hz / 1e6:.6f} MHz")

    def _apply_tx(self) -> None:
        hz, self._want_tx = self._want_tx, None
        if hz is not None:
            self._need_rig().set_tx_freq(hz)
            self._event(f"TRANSMIT FREQUENCY {hz / 1e6:.6f} MHz")

    def _key(self, on: bool) -> None:
        if on and getattr(self._rig, "receive_only", False):
            raise RigError("This is a receiver: it cannot transmit.")
        if on and time.monotonic() < self._swr_until:
            raise RigError(f"Not transmitting: the last transmission was stopped {self._swr_ago():.0f} s ago because "
                           "the radio's SWR meter was at the top of its scale. Check the antenna, its cable and "
                           f"plugs. It can be tried again in {self._swr_until - time.monotonic():.0f} s.")
        method = self.preset.ptt if self.preset else "cat"
        if not on and self._keyed_by:
            method = self._keyed_by              # unkey the way it was keyed, whatever the preset says now
        if on:
            check = getattr(self._rig, "check_tx", None)
            if check is not None:
                check(method)                    # a radio that must not transmit where it is says so here
        if method == "cat":
            self._rig.set_ptt(on)
        elif method in ("rts", "dtr"):
            if self._ptt_line:
                self._ptt_line.set_line(method, on)
            else:
                self._rig.set_line(method, on)
        elif method == "cm108":
            if self._ptt_line:
                self._ptt_line.set_line(method, on)
            elif on:
                raise RigError("the sound interface's keying pin is not open")
        elif on:
            raise RigError("PTT is set to NONE (VOX) for this preset")
        self._keyed_by = method if on else ""

    def _swr_ago(self) -> float:
        return self.swr_hold_s - (self._swr_until - time.monotonic())

    def _swr_watch(self, st) -> bool:
        """Stop a transmission of ours that the radio's own SWR meter says is going nowhere.
        True when it has just been stopped."""
        ours = self._ptt_on or time.monotonic() < self._cw_until
        swr = (st.extra or {}).get("swr") if st.ptt and ours else None
        if swr is None or swr < SWR_STOP:
            self._swr_bad = 0
            return False
        self._swr_bad += 1
        if self._swr_bad < SWR_POLLS or not self.swr_protect:
            return False
        self._swr_bad = 0
        self._swr_until = time.monotonic() + self.swr_hold_s
        why = (f"TRANSMISSION STOPPED: the radio's SWR meter is at the top of its scale ({swr} of 255). The "
               "antenna, its cable or a plug is not connected or has failed. Nothing is sent for "
               f"{self.swr_hold_s:.0f} s; check the antenna before trying again.")
        if self._cw_until:
            self._cw_until = 0.0
            try:
                self._rig.stop_cw()              # the radio was keying Morse by itself
            except RigError:
                pass
        if self._ptt_on:
            self._drop(why)
        else:
            self._event(why)
            self.error.emit(why)
        return True

    def _set_ptt(self, on: bool) -> None:
        self._need_rig()
        if on == self._ptt_on:
            return
        self._key(on)
        self._ptt_on = on
        self._tx_since = time.monotonic()
        self._rx_since = 0.0
        self._tx_warned = self._fault_told = False
        self._tx_logged = not on                 # where it is transmitting is written down at the next look
        self._event(f"PTT ON by {self._keyed_by}" if on else "PTT OFF")
        self.state.ptt = on
        self.stateChanged.emit(self.state)

    def _force_unkey(self) -> None:
        rig = self._need_rig()
        failed = None
        if self._cw_until:
            self._cw_until = 0.0
            try:
                rig.stop_cw()
            except RigError as e:
                failed = e
        try:
            self._key(False)
        except RigError as e:
            failed = e
        if getattr(rig, "cat_ptt", False):
            try:
                rig.set_ptt(False)               # and by CAT as well, however it was keyed
            except RigError as e:
                failed = failed or e
        for line in ("rts", "dtr", "cm108"):
            try:
                (self._ptt_line or rig).set_line(line, False)
            except RigError:
                pass                             # no such lines on this connection
        self._ptt_on, self._keyed_by = False, ""
        self._event("STOP TX" + (f" (the radio did not confirm: {failed})" if failed else ""))
        self.state.ptt = False
        self.stateChanged.emit(self.state)
        if failed:
            raise RigError(f"STOP TX was sent, but the radio did not confirm it: {failed}")

    def _drop(self, why: str) -> None:
        """Unkey because something is wrong, and say so once for this keying."""
        told = self._fault_told
        try:
            self._set_ptt(False)
        except RigError:
            pass                                 # tried again at the next poll, and on disconnect
        if not told:
            self._fault_told = True
            self._event(why)
            self.error.emit(why)

    def _poll(self) -> None:
        if self._ptt_on and time.monotonic() - self._tx_since > self.tx_timeout_s:
            try:
                self._set_ptt(False)
            except RigError:
                pass
            self._event(f"TX watchdog: unkeyed after {int(self.tx_timeout_s)} s")
            self.error.emit(f"TX watchdog: transmitter unkeyed after {int(self.tx_timeout_s)} s")
        if self._ptt_on and self._alive_until and time.monotonic() > self._alive_until:
            self._alive_until = 0.0
            self._drop("Pass watchdog: the satellite page stopped updating while the radio was transmitting. "
                       "The transmitter has been unkeyed.")
        if hasattr(self._rig, "data_keying") and self.preset is not None:
            # a two-band radio transmits on a different band when keyed through its DATA socket
            self._rig.data_keying = (self._keyed_by or self.preset.ptt) in ("rts", "dtr", "cm108")
        try:
            st = self._rig.poll()
        except RigError as e:
            self._fails += 1
            if self._ptt_on and self._fails >= 2 and getattr(self._rig, "unkey_on_fault", False):
                self._drop("The radio stopped answering while it was transmitting: PTT released.")
            if self._fails >= MAX_POLL_FAILS:
                self.error.emit(f"Lost contact with radio: {e}")
                self._disconnect("link lost")
            return
        self._fails = 0
        if self._ptt_on:
            # the operator turned the radio's own knob to somewhere it must not transmit
            fault = getattr(self._rig, "tx_fault", "")
            if self._keyed_by != "cat":
                fault = getattr(self._rig, "tx_fault_data", fault)
            if fault:
                self._drop(f"TRANSMISSION STOPPED: {fault}.")
        if self._ptt_on:
            # A radio can accept the transmit command and still not transmit (a lock, or its
            # own protection). The screen goes on showing what Hertzmes is asking for, so say
            # so, once per keying, when the radio itself reports receive.
            # The report has to stay at "receive" for PTT_CONFIRM_S: a QMX goes back to receive by itself
            # the moment the sound ends, a fraction of a second before it is unkeyed, and that one look
            # used to raise this warning at the end of every good transmission.
            now = time.monotonic()
            if st.ptt:
                self._tx_seen = True
                self._rx_since = 0.0
            elif not self._rx_since:
                self._rx_since = now
            elif (not self._tx_warned and now - self._tx_since > PTT_CONFIRM_S
                  and now - self._rx_since > PTT_CONFIRM_S
                  and (self._tx_seen or getattr(self._rig, "ptt_readback", False))):
                self._tx_warned = True
                self.error.emit(NOT_TRANSMITTING)
        if self._swr_watch(st):
            st.ptt = False                       # this look was taken while it was still sending
        st.ptt = st.ptt or self._ptt_on or time.monotonic() < self._cw_until
        if self._ptt_on and not self._tx_logged:
            self._tx_logged = True               # read from the radio itself, just after it was keyed
            hz = st.tx_freq if st.split and st.tx_freq else st.freq
            if self.cat:
                self._event(f"TRANSMITTING ON {hz / 1e6:.6f} MHz")
            else:
                # tuned by hand: the program cannot know where it is, only what was noted here
                self._event("TRANSMITTING (tuned by hand: "
                            + (f"noted as {hz / 1e6:.6f} MHz)" if hz else "frequency not noted)"))
        self.state = st
        self.stateChanged.emit(st)
