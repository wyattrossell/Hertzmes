"""AX.25 connected mode: a reliable stream of bytes between two stations over packet radio.

`ax25.py` sends and receives single frames. This is the layer a packet TNC puts on top of
them so that two stations can hold a conversation in which nothing is lost, repeated or out
of order: one station calls (SABM), the other accepts (UA), data travels in numbered
information frames that the other side acknowledges, and either side ends it (DISC, UA).
Winlink's mail protocol is carried over it between two stations with no internet.

How it is put together:
- `Link` is a `Transport` with the same calls as the VARA / ARDOP links in `tnc.py`
  (`connect`, `listen`, `wait_call`, `write`, `read_some`, `close`, `peer`, `on_event`), so
  the mail code can use either.
- The radio is an object handed in (`Air`): `send(frames)` transmits frames in one
  transmission and `busy()` says whether the channel is in use. Every frame decoded off the
  air is given to `Link.heard()`.
- One worker thread owns the timers and does all the transmitting. `heard`, `write`,
  `read_some`, `connect` and `close` may be called from any thread.

The rules are those of AX.25 version 2.0, modulo 8, written from memory of the 2.0 and 2.2
link-layer specifications (the 2.2 state diagrams where 2.0 is vague) and of how Dire Wolf
and the Linux kernel behave. Nothing was fetched while writing it, and it has only ever
talked to itself: see the tests.

Getting an acknowledgement: the plain T1 method. Information frames are sent as commands
WITHOUT the poll bit, as many as the window allows in one transmission. The other station
acknowledges after a short wait (T2, so that a whole transmission gets one RR), or with the
N(R) of information frames of its own. If nothing has acknowledged them when T1 runs out,
an RR command WITH the poll bit asks "what have you got?" and the answer (final bit set)
says where to go on from; N2 unanswered polls end the link. This was chosen over putting the
poll bit on the last information frame because it is what the TNCs this has to work with do
themselves (TNC-2 firmware, Dire Wolf, Linux), and because a lost acknowledgement then
costs one 15-byte frame to recover from, not a second copy of the data.

Timing, all in seconds at 1200 baud (constructor arguments):
- T1 = 6 s after the transmission has ended (longer by whatever part of the transmission
  `Air.send` did not wait for). It stands still while the channel is busy, so somebody
  else's long transmission does not count as silence from the other station. Six seconds
  because a Linux station by default waits three (its T2) before it acknowledges, and its
  transmitter then needs a moment before anything can be heard of it.
- T2 = 0.5 s between the last information frame received and its RR.
- T3 = 180 s of nothing at all before an idle link is checked with a poll.
- N2 = 10 retries. Window 4 frames, 128 bytes of information in each.
- Before every transmission: wait for a clear channel, then in each 100 ms slot transmit
  with probability 0.25 (p-persistent CSMA), acknowledgements included.
- close() gives what is still queued 30 s to go out (`linger`) before it disconnects.

Choices where the specification leaves room, or where this departs from it on purpose:
- A second SABM from the station already connected is answered with UA and the counters
  start again at zero, as the rules say; but frames this side had sent and not had
  acknowledged are sent AGAIN (the same frames, numbered from zero), not thrown away. The
  usual cause is that the first UA was lost, the caller never saw the link come up and
  ignored what followed, and Winlink's answering side speaks first: throwing the queue away
  would lose its greeting. A station that really starts a link again in the middle of a
  transfer can still lose or repeat bytes: nothing at this layer can know.
- SABME (the 2.2 call for modulo 128) is answered with DM. Dire Wolf and Linux both take
  that as "this station only speaks 2.0" and call again with SABM.
- A UA that nobody asked for while connected is ignored (2.2 would set the link up again).
- An N(R) that acknowledges frames never sent ends the link (2.0 would send FRMR, 2.2
  would set the link up again; either loses the place in a stream of bytes).
- An information frame behind the one expected by up to four is taken as a repeat and
  acknowledged; anything else out of turn is answered with one REJ.
- While waiting for the answer to a poll no information frames are sent. A poll that has
  not gone out yet is dropped if the acknowledgement it was going to ask for arrives.
- The answer to a poll should be a response with the final bit; any supervisory frame with
  that bit set is taken as the answer, since it says what was received just the same.
- The protocol identifier of information frames that arrive is not looked at.
- If `Air.send` raises, the link ends at once with that reason: an operator whose radio
  will not key should hear of it now and not after ten silent retries.
- A SABM that arrived through digipeaters is refused with DM sent back along the same
  digipeaters; nothing else that came through a digipeater is acted on.

Left out: modulo 128 (SABME), SREJ, XID, TEST, segmentation, connections through
digipeaters, sending FRMR (frames that make no sense are ignored), and working out T1 from
measured round trips.
"""

from __future__ import annotations

import random
import threading
import time
from collections import deque
from typing import Callable, Iterable, Protocol

from . import ax25
from .ax25 import Frame
from .rig.base import RigError
from .rig.transport import Transport

MODULO = 8
PID = ax25.NO_LAYER_3           # information frames carry plain bytes: no layer 3
POLL = 0x10                     # the poll / final bit in every control field

# Control fields with the poll / final bit clear
SABM, SABME, DISC, DM, UA, FRMR = 0x2F, 0x6F, 0x43, 0x0F, 0x63, 0x87
RR, RNR, REJ, SREJ = 0x01, 0x05, 0x09, 0x0D

_UNNUMBERED = {SABM: "SABM", SABME: "SABME", DISC: "DISC", DM: "DM", UA: "UA", FRMR: "FRMR",
               ax25.UI: "UI", 0xAF: "XID", 0xE3: "TEST"}
_SUPERVISORY = {RR: "RR", RNR: "RNR", REJ: "REJ", SREJ: "SREJ"}

DOWN, CALLING, UP, CLOSING = "down", "calling", "up", "closing"

DISC_TRIES = 2                  # a DISC that gets no UA is repeated this often, then the link is just dropped
CHANNEL_WAIT = 10.0             # seconds of a busy channel before the operator is told what the wait is for
_REPEAT = MODULO // 2           # an information frame this far behind, or less, is a repeat


class LinkError(RigError):
    pass


class Air(Protocol):
    """The radio as the link sees it. The real one modulates the frames and keys the
    transmitter through RigManager; the tests use a pretend channel."""

    def send(self, frames: list[Frame]) -> None:
        """Transmit these frames in ONE transmission, in order. Blocks until they have gone
        out. May raise RigError."""

    def busy(self) -> bool:
        """True while the channel is in use: a signal is being received, or this station
        is transmitting."""


# ----------------------------------------------------------------------------- frames

def u_frame(dest: str, source: str, control: int, pf: bool = False, command: bool = True,
            path: Iterable[str] = ()) -> Frame:
    """An unnumbered frame: SABM and DISC are commands, UA and DM responses."""
    return Frame(dest, source, list(path), b"", control | (POLL if pf else 0), PID, command)


def s_frame(dest: str, source: str, kind: int, nr: int, pf: bool = False, command: bool = False) -> Frame:
    """A supervisory frame (RR, RNR or REJ): "the next frame I expect from you is nr"."""
    return Frame(dest, source, [], b"", (nr % MODULO) << 5 | (POLL if pf else 0) | kind, PID, command)


def i_frame(dest: str, source: str, ns: int, nr: int, info: bytes, poll: bool = False) -> Frame:
    """An information frame: number ns of mine, and the next one I expect of yours is nr."""
    control = (nr % MODULO) << 5 | (POLL if poll else 0) | (ns % MODULO) << 1
    return Frame(dest, source, [], bytes(info), control, PID, True)


def describe(control: int) -> tuple[str, int, int, bool]:
    """A control field as (kind, N(S), N(R), poll / final). Kind is "I", "RR", "RNR", "REJ",
    "SREJ", "SABM", "SABME", "DISC", "DM", "UA", "FRMR", "UI", "XID", "TEST" or "?"."""
    pf = bool(control & POLL)
    if control & 1 == 0:
        return "I", (control >> 1) & 7, (control >> 5) & 7, pf
    if control & 3 == 1:
        return _SUPERVISORY.get(control & 0x0F, "?"), 0, (control >> 5) & 7, pf
    return _UNNUMBERED.get(control & ~POLL & 0xFF, "?"), 0, 0, pf


def airtime(frames: Iterable[Frame], baud: float = ax25.BAUD, tx_delay: float = 0.3) -> float:
    """About how long one transmission of these frames lasts, in seconds."""
    return tx_delay + sum((len(f.encode()) + 4) * 8 for f in frames) / baud


def callsign(text: str) -> str:
    """A callsign as frames carry it: capitals, and no "-0". LinkError if packet cannot carry it."""
    text = str(text).strip().upper()
    try:
        ax25._pack_address(text, 0)
    except ValueError:
        raise LinkError(f"{text or 'nothing'} is not a callsign packet can carry") from None
    return _plain(text)


def _plain(text: str) -> str:
    base, _, ssid = text.strip().upper().rstrip("*").partition("-")
    return f"{base}-{int(ssid)}" if ssid.isdigit() and int(ssid) else base


# ----------------------------------------------------------------------------- the link

class Link(Transport):
    """One station's end of a connected-mode link. See the module's notes for the rules.

    `on_event` gets one line of progress at a time. It is called from the link's own thread,
    a moment after what it reports: connect() may already have returned or raised.
    `mycall` may be left out: connect() and listen() both say who this station is. Given
    here, callers are refused (DM) from open() on, before either has been called.
    connect() and listen() begin afresh: bytes of an earlier link not yet read are dropped.
    `speed` is for tests: the link's own clocks (T1, T2, T3, the slots, the linger at close)
    run that many times faster. The timeouts the caller gives stay in real seconds."""

    name = "packet"

    def __init__(self, air: Air, on_event: Callable[[str], None] = lambda text: None, *,
                 mycall: str = "", window: int = 4, paclen: int = 128, t1: float = 6.0, t2: float = 0.5,
                 t3: float = 180.0, n2: int = 10, slot: float = 0.1, persist: float = 0.25,
                 baud: float = ax25.BAUD, tx_delay: float = 0.3, backlog: int = 0,
                 rx_limit: int = 16384, linger: float = 30.0, speed: float = 1.0,
                 rng: random.Random | None = None):
        if not 1 <= window <= MODULO - 1:
            raise ValueError("the window is 1 to 7 frames")
        if not 1 <= paclen <= ax25.MAX_INFO:
            raise ValueError(f"1 to {ax25.MAX_INFO} bytes in a frame")
        self.air, self.on_event = air, on_event
        self.window, self.paclen = window, paclen
        self.t1, self.t2, self.t3, self.n2 = t1, t2, t3, n2
        self.slot, self.persist = slot, persist
        self.baud, self.tx_delay = baud, tx_delay
        self.backlog = backlog or 4 * window * paclen       # bytes write() lets wait before it blocks
        self.rx_limit, self.linger, self.speed = rx_limit, linger, speed
        self.peer = ""
        self._rng = rng or random.Random()
        self._lock = threading.Condition()
        self._wake = threading.Event()                      # something for the worker to look at
        self._thread: threading.Thread | None = None
        self._stop = False
        self._pending = b""                                 # Transport.read_until keeps its spare bytes here
        self._mycall = callsign(mycall) if mycall else ""
        self._events: list[str] = []
        self._urgent: list[Frame] = []                      # UA and DM waiting to go out
        self._state = DOWN
        self._listening = False
        self._answered = False                              # a call has been accepted since listen()
        self._ended = False                                 # a link or a call has ended since it began
        self._fail = ""
        self._rx = bytearray()
        self._out = bytearray()
        self._last = 0.0
        self._clear()

    # ---- lifecycle ---------------------------------------------------------------------
    def open(self) -> None:
        """Start the worker. Nothing is transmitted until connect() or listen()."""
        with self._lock:
            if self._thread is not None:
                return
            self._stop = False
            self._state, self._listening, self.peer = DOWN, False, ""
            self._urgent.clear()
            self._events.clear()
            self._fresh()
            self._last = self._now()
            self._thread = threading.Thread(target=self._run, name="ax25link", daemon=True)
            self._thread.start()

    def close(self) -> None:
        """End the link if there is one (what is queued goes out first, within `linger`),
        then stop the worker. Safe to call twice, and with no link."""
        thread = self._thread
        if thread is None:
            return
        own = thread is threading.current_thread()          # called from inside on_event: cannot wait
        with self._lock:
            if not own:
                self._wait(lambda: self._state != UP or not (self._out or self._unacked), self.linger)
            if self._state == UP:
                self._out.clear()
                self._clear()
                self._state, self._disc_due = CLOSING, True
            elif self._state == CALLING:
                self._down("cancelled")
            self._poke()
            if not own:
                self._wait(lambda: self._state != CLOSING, self.linger)
                self._wait(lambda: not self._urgent, 2 * self.t1)   # a UA or DM still owed
            if self._state != DOWN:
                self._down("Disconnected")
            self._stop = True
            self._ended = True
            self._fail = self._fail or "link closed"
            self._poke()
        if not own:
            thread.join(timeout=15)
        self._thread = None

    # ---- calling and answering ---------------------------------------------------------
    def connect(self, mycall: str, target: str, timeout: float = 120.0,
                cancel: Callable[[], bool] = lambda: False) -> None:
        """Call target and wait for the link. LinkError if it does not come up."""
        me, to = callsign(mycall), callsign(target)
        if me == to:
            raise LinkError(f"{to} is this station's own callsign: one end needs another SSID")
        with self._lock:
            self._must_be_idle()
            self._mycall, self.peer, self._listening = me, to, False
            self._fresh()
            self._state, self._rc, self._sabm_due = CALLING, 0, True
            self._say(f"Calling {to}...")
            self._poke()
        deadline = time.perf_counter() + timeout
        while True:
            with self._lock:
                if self._state == CALLING:
                    self._lock.wait(0.05)
                if self._state != CALLING:
                    break
            cancelled = cancel()
            if cancelled or time.perf_counter() > deadline:
                with self._lock:
                    if self._state == CALLING:
                        self._down("cancelled" if cancelled else f"no answer from {to}" if self._on_air
                                   else f"the channel was never clear to call {to}")
                break
        with self._lock:
            if self._state != UP:
                raise LinkError(self._fail or f"no answer from {to}")

    def listen(self, mycall: str) -> None:
        """Answer the next station that calls mycall. Then use wait_call(). One call is
        answered for each listen(): after that link ends, callers are refused until the next."""
        me = callsign(mycall)
        with self._lock:
            self._must_be_idle()
            self._mycall, self.peer = me, ""
            self._fresh()
            self._listening = True
            self._say(f"Listening for calls to {me} via {self.name}")
            self._poke()

    def wait_call(self, timeout: float) -> str:
        """The callsign of a station that has connected since listen(), or "" if none did
        within timeout. LinkError if the link has been closed."""
        with self._lock:
            self._wait(lambda: self._answered or self._thread is None or self._stop, timeout, real=True)
            if self._thread is None or self._stop:
                raise LinkError(self._fail or "link closed")
            return (self.peer or "?") if self._answered else ""

    # ---- the stream ----------------------------------------------------------------------
    def write(self, data: bytes) -> None:
        """Queue bytes for the other station. Blocks while more than a few transmissions'
        worth is already waiting. LinkError if the link is down."""
        data, at = bytes(data), 0
        with self._lock:
            while True:
                if self._state != UP:
                    raise LinkError(self._fail or "link closed")
                room = self.backlog - len(self._out)
                if room > 0:
                    self._out += data[at:at + room]
                    at += room
                    self._poke()
                if at >= len(data):
                    return
                self._lock.wait(0.25)

    def read_some(self, timeout: float) -> bytes:
        """Bytes from the other station, in order; b"" if none came within timeout.
        LinkError once the link is down and everything received has been handed over."""
        deadline = time.perf_counter() + max(0.0, timeout)
        with self._lock:
            while True:
                if self._rx:
                    data = bytes(self._rx)
                    self._rx.clear()
                    self._poke()                            # there is room again: the worker may have to say so
                    return data
                if self._ended or self._thread is None:
                    raise LinkError(self._fail or "link closed")
                left = deadline - time.perf_counter()
                if left <= 0:
                    return b""
                self._lock.wait(left)

    def flush_input(self) -> None:
        pass                                                # a stream link must never discard received data

    # ---- from the radio --------------------------------------------------------------------
    def heard(self, frame: Frame) -> None:
        """Every frame decoded off the air comes here, whoever it was for."""
        with self._lock:
            if self._thread is None or self._stop or not self._mycall:
                return
            try:
                self._handle(frame, self._now())
            except Exception as e:                          # never let a strange frame stop the decoder's thread
                self._say(f"{self.name}: error handling a frame: {e!r}")
            self._poke()

    # ---- small helpers (all with the lock held) -------------------------------------------------
    def _now(self) -> float:
        """Link time. Not time.monotonic(): on Windows that one moves in steps of 16 ms, which
        with fast clocks is seconds of link time and makes both ends' timers run out together."""
        return time.perf_counter() * self.speed

    def _poke(self) -> None:
        self._wake.set()
        self._lock.notify_all()

    def _say(self, text: str) -> None:
        self._events.append(text)

    def _wait(self, done: Callable[[], bool], seconds: float, real: bool = False) -> None:
        """Wait, lock held, until done() or until that long has passed (link time unless real)."""
        deadline = time.perf_counter() + max(0.0, seconds if real else seconds / self.speed)
        while not done():
            left = deadline - time.perf_counter()
            if left <= 0:
                return
            self._lock.wait(min(left, 0.25))

    def _must_be_idle(self) -> None:
        if self._thread is None or self._stop:
            raise LinkError(f"the {self.name} link is not open")
        if self._state != DOWN:
            raise LinkError(f"the {self.name} link is in use" + (f" with {self.peer}" if self.peer else ""))

    def _clear(self) -> None:
        """The counters and timers of a link that is just beginning."""
        self._va = 0                                        # the oldest frame of mine not yet acknowledged
        self._vr = 0                                        # the next frame I expect
        self._unacked: deque[bytes] = deque()               # frames va, va + 1, ... as sent
        self._next = 0                                      # which of those goes out next; V(S) is va + next
        self._peer_busy = False                             # it said RNR
        self._rnr_sent = False                              # I said RNR
        self._rej_sent = False
        self._rej_due = self._final = self._poll_due = False
        self._sabm_due = self._disc_due = False
        self._recovery = False                              # a poll of mine has not been answered yet
        self._rc = 0
        self._ack_at: float | None = None                   # T2
        self._t1_at: float | None = None
        self._t3_at: float | None = None

    def _fresh(self) -> None:
        """Nothing left over from an earlier link."""
        self._clear()
        self._out.clear()
        self._rx.clear()
        self._pending = b""
        self._answered = self._ended = False
        self._on_air = False                                # something has been transmitted since
        self._fail = ""

    def _down(self, why: str) -> None:
        self._state, self._listening = DOWN, False
        self._ended = True
        self._fail = self._fail or why
        self._out.clear()
        self._clear()
        self._say(why)
        self._poke()

    def _owe(self, frame: Frame) -> None:
        if frame not in self._urgent:
            self._urgent.append(frame)

    def _reply(self, to: str, control: int, pf: bool) -> None:
        self._owe(u_frame(to, self._mycall, control, pf, command=False))

    def _too_full(self) -> bool:
        return len(self._rx) >= self.rx_limit

    # ---- what a frame does -----------------------------------------------------------------
    def _handle(self, frame: Frame, now: float) -> None:
        kind, ns, nr, pf = describe(frame.control)
        src = _plain(frame.source)
        if kind == "UI" or _plain(frame.dest) != self._mycall or src == self._mycall:
            return
        if frame.path:
            if all(hop.endswith("*") for hop in frame.path) and kind in ("SABM", "SABME"):
                back = [hop.rstrip("*") for hop in reversed(frame.path)]
                self._owe(u_frame(src, self._mycall, DM, pf, command=False, path=back))
            return
        if self._state == DOWN or src != self.peer:
            self._stranger(src, kind, pf, frame.command, now)
        elif self._state == CALLING:
            self._while_calling(kind, pf, now)
        elif self._state == CLOSING:
            self._while_closing(kind, pf, frame.command)
        else:
            self._while_up(frame, kind, ns, nr, pf, now)

    def _stranger(self, src: str, kind: str, pf: bool, command: bool, now: float) -> None:
        """A frame for this station from one it has no link with."""
        if kind == "SABM" and self._state == DOWN and self._listening:
            self.peer, self._listening, self._answered = src, False, True
            self._clear()
            self._state = UP
            self._t3_at = now + self.t3
            self._reply(src, UA, pf)
            self._say(f"Connected to {src}")
        elif kind in ("SABM", "SABME", "DISC"):
            self._reply(src, DM, pf)
        elif kind in ("I", "RR", "RNR", "REJ") and command and pf:
            self._reply(src, DM, True)                      # "there is no link": it stops asking

    def _while_calling(self, kind: str, pf: bool, now: float) -> None:
        if kind == "UA":
            self._clear()
            self._state = UP
            self._t3_at = now + self.t3
            self._say(f"Connected to {self.peer}")
        elif kind == "DM":
            self._down(f"{self.peer} is not accepting calls")
        elif kind == "SABM":
            self._reply(self.peer, UA, pf)                  # both called at once: each accepts the other
        elif kind in ("SABME", "DISC"):
            self._reply(self.peer, DM, pf)

    def _while_closing(self, kind: str, pf: bool, command: bool) -> None:
        if kind in ("UA", "DM"):
            self._down("Disconnected")
        elif kind == "DISC":
            self._reply(self.peer, UA, pf)
        elif kind in ("SABM", "SABME") or (kind in ("I", "RR", "RNR", "REJ") and command and pf):
            self._reply(self.peer, DM, pf)

    def _while_up(self, frame: Frame, kind: str, ns: int, nr: int, pf: bool, now: float) -> None:
        peer = self.peer
        if kind == "SABM":                                  # it is starting again: usually my UA was lost
            again = self._unacked                           # sent, never acknowledged: these go out again,
            self._clear()                                   # cut as they were, numbered from zero
            self._unacked = again
            self._t3_at = now + self.t3
            self._reply(peer, UA, pf)
        elif kind == "SABME":
            self._reply(peer, DM, pf)
            self._down(f"{peer} started the link again in a way this program does not speak")
        elif kind == "DISC":
            self._reply(peer, UA, pf)
            self._down("Disconnected")
        elif kind == "DM":
            self._down(f"{peer} dropped the link")
        elif kind == "FRMR":
            self._owe(u_frame(peer, self._mycall, DISC, True))      # the textbook answer; no UA is waited for
            self._down(f"{peer} reported a protocol error")
        elif kind in ("I", "RR", "RNR", "REJ"):
            self._numbered(frame, kind, ns, nr, pf, now)

    def _numbered(self, frame: Frame, kind: str, ns: int, nr: int, pf: bool, now: float) -> None:
        """An information or supervisory frame on a link that is up."""
        acked = (nr - self._va) % MODULO
        if acked > len(self._unacked):
            self._reply(self.peer, DM, False)
            self._down(f"protocol error on the link with {self.peer}")
            return
        for _ in range(acked):
            self._unacked.popleft()
        self._va, self._next = nr, max(0, self._next - acked)
        if acked:
            self._lock.notify_all()
        if kind != "I":
            self._peer_busy = kind == "RNR"
        if self._recovery and self._poll_due and not self._unacked and not self._peer_busy:
            self._recovery = self._poll_due = False         # what the poll was going to ask has just been said
            self._rc = 0
        # The answer to my poll. A response with the final bit is what the rules ask for; any
        # supervisory frame with that bit is taken, since it says what was received just the same.
        answered = self._recovery and kind != "I" and pf
        if answered:
            self._recovery, self._rc = False, 0
        if kind == "REJ" or answered:
            self._next = 0                                  # go back: send again from the frame it wants
        if kind == "I":
            self._take(frame.info, ns, pf, now)
        elif frame.command and pf:
            self._final = True
        if self._recovery:
            pass                                            # T1 runs on until the poll is answered
        elif self._peer_busy:
            if self._t1_at is None:
                self._t1_at = now + self.t1                 # ask again later whether it has room
        elif not self._unacked or kind == "REJ" or answered:
            self._t1_at = None                              # nothing outstanding, or about to be sent again
        elif acked:
            self._t1_at = now + self.t1
        if self._t1_at is None:
            self._t3_at = now + self.t3

    def _take(self, info: bytes, ns: int, poll: bool, now: float) -> None:
        if poll:
            self._final = True                              # a poll is answered at once, whatever else
        if self._too_full():
            self._ack_at = now                              # not taken: RNR says why
        elif ns == self._vr:
            self._rx += info
            self._vr = (self._vr + 1) % MODULO
            self._rej_sent = False
            self._ack_at = now + self.t2
        elif (self._vr - ns) % MODULO <= _REPEAT:
            self._ack_at = now + self.t2                    # had it already: say so again, keep nothing
        elif not self._rej_sent:
            self._rej_due = self._rej_sent = True           # one is missing: ask once for it and what follows

    # ---- timers ------------------------------------------------------------------------------
    def _tick(self, now: float, busy: bool) -> None:
        if busy and self._t1_at is not None:
            self._t1_at += now - self._last                 # T1 stands still while the channel is in use
        self._last = now
        if self._t1_at is not None and now >= self._t1_at and not busy:
            self._t1_at = None
            self._t1_ran_out()
        if (self._state == UP and self._t1_at is None and self._t3_at is not None and now >= self._t3_at
                and not self._recovery):
            self._t3_at = None
            self._recovery, self._rc, self._poll_due = True, 0, True       # idle too long: is it still there?

    def _t1_ran_out(self) -> None:
        peer = self.peer
        if self._state == CALLING:
            if self._rc >= self.n2:
                self._down(f"no answer from {peer}")
                return
            self._rc += 1
            self._sabm_due = True
            self._say(f"{peer} is not answering (try {self._rc} of {self.n2})")
        elif self._state == CLOSING:
            if self._rc >= min(DISC_TRIES, self.n2):
                self._down("Disconnected")
                return
            self._rc += 1
            self._disc_due = True
        elif self._state == UP:
            if not self._recovery:
                self._recovery, self._rc = True, 0
            elif self._rc >= self.n2:
                self._reply(peer, DM, False)
                self._down(f"link lost: {peer} stopped answering")
                return
            else:
                self._rc += 1
                self._say(f"{peer} is not answering (try {self._rc} of {self.n2})")
            self._poll_due = True

    def _pause(self, now: float) -> float:
        """How long the worker may sleep, in link seconds."""
        if self._state == DOWN:
            return self.speed                               # one real second: anything new wakes it
        due = [t for t in (self._t1_at, self._t3_at, self._ack_at) if t is not None]
        wait = min([self.slot] + [t - now for t in due])
        return wait if wait > 0 else self.slot              # overdue only because the channel is busy

    # ---- transmitting ------------------------------------------------------------------------
    def _data_waiting(self) -> bool:
        if self._state != UP or self._peer_busy or self._recovery:
            return False
        return self._next < len(self._unacked) or (bool(self._out) and len(self._unacked) < self.window)

    def _want(self, now: float) -> bool:
        if self._urgent or self._sabm_due or self._disc_due:
            return True
        if self._state != UP:
            return False
        return (self._poll_due or self._rej_due or self._final or self._data_waiting()
                or (self._ack_at is not None and now >= self._ack_at)
                or (self._rnr_sent and not self._too_full()))

    def _build(self) -> tuple[list[Frame], bool]:
        """The frames of the next transmission, and whether it asks for an answer (T1)."""
        me, peer = self._mycall, self.peer
        out, self._urgent = self._urgent, []
        asks = False
        if self._state == CALLING and self._sabm_due:
            out.append(u_frame(peer, me, SABM, True))
            asks = True
        elif self._state == CLOSING and self._disc_due:
            out.append(u_frame(peer, me, DISC, True))
            asks = True
        self._sabm_due = self._disc_due = False
        if self._state != UP:
            return out, asks
        full = self._too_full()
        ready = RNR if full else RR
        said = 0                                            # the supervisory frame already in this transmission
        if self._rej_due:
            out.append(s_frame(peer, me, REJ, self._vr, self._final))
            said = REJ
        elif self._final:
            out.append(s_frame(peer, me, ready, self._vr, True))
            said = ready
        if self._poll_due:
            out.append(s_frame(peer, me, ready, self._vr, True, command=True))
            said, asks = ready, True
        self._rej_due = self._final = self._poll_due = False
        data = False
        while self._data_waiting():
            if self._next == len(self._unacked):
                self._unacked.append(bytes(self._out[:self.paclen]))
                del self._out[:self.paclen]
                self._lock.notify_all()                     # room for a writer
            ns = (self._va + self._next) % MODULO
            out.append(i_frame(peer, me, ns, self._vr, self._unacked[self._next]))
            self._next += 1
            data = asks = True
        # An RR of its own when nothing above carries the acknowledgement, and whenever the
        # other station has to be told to stop (RNR) or that it may go on again (RR).
        if ((self._ack_at is not None and not data and not said) or (full and said != RNR)
                or (not full and self._rnr_sent and said not in (RR, REJ))):
            out.append(s_frame(peer, me, ready, self._vr))
            said = ready
        if said or data:
            self._ack_at = None
        if said:
            self._rnr_sent = said == RNR
        return out, asks

    def _sent(self, frames: list[Frame], asks: bool, started: float, now: float, error: str) -> None:
        if error:
            if self._state == DOWN:
                self._say(f"cannot transmit: {error}")
            else:
                self._down(f"cannot transmit: {error}")
            return
        self._on_air = True
        waiting = (self._state in (CALLING, CLOSING)
                   or (self._state == UP and (self._recovery or bool(self._unacked))))
        if asks and waiting:
            unheard = max(0.0, airtime(frames, self.baud, self.tx_delay) - (now - started))
            self._t1_at = now + self.t1 + unheard           # counted from the end of the transmission
            self._t3_at = None
        elif self._t1_at is not None:
            self._t1_at += now - started                    # no answer could come while this station was sending
        self._last = now

    def _run(self) -> None:
        held: float | None = None                           # since when something has waited for a clear channel
        told = False
        while True:
            self._wake.clear()
            try:
                busy = bool(self.air.busy())
            except Exception:
                busy = False
            with self._lock:
                if self._stop:
                    break
                now = self._now()
                self._tick(now, busy)
                want = self._want(now)
                pause = self._pause(now)
                if not (want and busy):
                    held, told = None, False
                elif held is None:
                    held = now
                elif now - held >= CHANNEL_WAIT and not told:
                    told = True
                    self._say("Waiting for a clear channel")
                events, self._events = self._events, []
            self._tell(events)
            if not want:
                self._nap(pause)
                continue
            if busy or self._rng.random() >= self.persist:
                time.sleep(max(self.slot / self.speed, 0.0002))     # channel in use, or not this slot
                continue
            with self._lock:
                frames, asks = self._build()
            if not frames:
                continue
            started, error = self._now(), ""
            try:
                self.air.send(frames)
            except Exception as e:
                error = str(e) or type(e).__name__
            with self._lock:
                self._sent(frames, asks, started, self._now(), error)
        with self._lock:
            events, self._events = self._events, []
        self._tell(events)

    def _nap(self, seconds: float) -> None:
        """Sleep that long in link time. Long waits end early when something happens; short
        ones (tests run the clocks fast) use the plain sleep, which keeps better time."""
        real = seconds / self.speed
        if real >= 0.02:
            self._wake.wait(real)
        else:
            time.sleep(max(real, 0.0002))

    def _tell(self, events: list[str]) -> None:
        for text in events:
            try:
                self.on_event(text)
            except Exception:
                pass
