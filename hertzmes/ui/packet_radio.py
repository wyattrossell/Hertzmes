"""The connected radio and the program's own 1200-baud modem, as the "air" of a packet link.

`ax25link.Link` knows the rules of a packet connection and nothing about radios. This is the
other half: frames it wants sent are made into sound and played through the DIGI page's
transmit path (so the radio is keyed by `RigManager` and the TX watchdog applies), and the
radio's receive sound is searched for frames and for the sign of somebody else transmitting.

A link needs the sound-card engine whether or not a page that uses it is showing, so while one
is open this holds the engine (as "packet") and starts it for the connected radio."""

from __future__ import annotations

import threading
import time

import numpy as np
from PySide6.QtCore import QObject, Signal

from .. import ax25, ax25link
from ..carrier import Carrier
from ..dsp import FS
from ..rig.base import RigError

TX_DELAY_MS = 400            # flags before the first frame, unless the setting packet_txdelay_ms says otherwise
BETWEEN_MS = 30              # flags between frames of one transmission
LEAD_MS = 80                 # keyed this long before the sound starts (the flags do the rest)
HOLDER = "packet"


class _RadioLink(ax25link.Link):
    """A packet link that tells the radio's side when it is in use."""

    def __init__(self, radio: PacketRadio, on_event):
        super().__init__(radio, on_event=on_event, tx_delay=radio.tx_delay_ms() / 1000)
        self._radio = radio

    def open(self) -> None:
        why = self._radio.cannot()
        if why:
            raise ax25link.LinkError(why)
        self._radio._opened(self)
        super().open()

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._radio._closed(self)


class PacketRadio(QObject):
    _sync = Signal()                 # links came or went: see to the sound engine (on the Qt thread)
    _play = Signal(object)           # samples to transmit (on the Qt thread)

    def __init__(self, ctx, digi):
        """`digi`: the DIGI page, whose `transmit` keys the radio and plays the sound."""
        super().__init__()
        self.ctx, self.digi = ctx, digi
        self._links: list[_RadioLink] = []
        self._lock = threading.Lock()
        self._dem = ax25.Demodulator()
        self.carrier = Carrier()
        self._holding = False
        self._started = threading.Event()
        self._accepted = False
        self._sync.connect(self._see_to_sound)
        self._play.connect(self._play_now)
        ctx.audio.monitors.append(self._heard)
        ctx.rig.connectionChanged.connect(lambda *_: self._see_to_sound())

    # ---- for whoever wants a link ---------------------------------------------------------------
    def cannot(self) -> str:
        """Why a packet link cannot be used now, in words for the operator; "" when it can."""
        rig = self.ctx.rig
        if not rig.connected or rig.preset is None:
            return "connect a radio on the RIG page first: packet goes out through it"
        if rig.receive_only:
            return "the radio connected is a receiver: a packet link needs a transceiver"
        p = rig.preset
        if p.model.protocol != "sim" and not (p.rx_in and p.audio_out):
            return "the radio's preset names no sound devices (SETUP > RADIOS): packet is sound both ways"
        return ""

    def tx_delay_ms(self) -> float:
        try:
            return min(1500.0, max(100.0, float(self.ctx.settings.get("packet_txdelay_ms") or TX_DELAY_MS)))
        except (TypeError, ValueError):
            return float(TX_DELAY_MS)

    def link(self, on_event=lambda text: None) -> ax25link.Link:
        """A packet link through the connected radio. `open()` it before use."""
        return _RadioLink(self, on_event)

    # ---- links coming and going ------------------------------------------------------------------
    def _opened(self, link) -> None:
        with self._lock:
            self._links.append(link)
            self._dem.reset()
            self.carrier.reset()
        self._sync.emit()

    def _closed(self, link) -> None:
        with self._lock:
            if link in self._links:
                self._links.remove(link)
        self._sync.emit()

    def _see_to_sound(self) -> None:
        ctx, rig = self.ctx, self.ctx.rig
        want = bool(self._links) and not self.cannot()
        if want:
            p = rig.preset
            if not self._holding:
                ctx.hold_audio(HOLDER)
                self._holding = True
            if not ctx.audio.running:
                ctx.audio.scene = None
                ctx.audio.start(p.rx_in, p.audio_out, sim=p.model.protocol == "sim")
        elif self._holding:
            self._holding = False
            ctx.release_audio(HOLDER)

    # ---- the air, as ax25link wants it -----------------------------------------------------------
    def _heard(self, block) -> None:                 # the sound engine's thread
        if not self._links:
            return
        with self._lock:                             # (the link's thread resets the decoder after sending)
            self.carrier.feed(block)
            frames = self._dem.feed(block)
            links = list(self._links)
        for frame in frames:
            for link in links:
                link.heard(frame)

    def busy(self) -> bool:
        return self._sending() or self.carrier.busy()

    def _sending(self) -> bool:
        return bool(self.digi.tx_pending or self.ctx.audio.tx_active or self.ctx.rig.state.ptt)

    def _play_now(self, samples) -> None:
        self._accepted = bool(self.digi.transmit(samples, lead_ms=LEAD_MS))
        self._started.set()

    def send(self, frames) -> None:                  # the link's own thread
        """Transmit the frames in one transmission and return when it is over."""
        if not frames:
            return
        level = 0.9 * int(self.ctx.settings.get("tx_level")) / 100
        first = self.tx_delay_ms()
        parts = [ax25.modulate(f, first if i == 0 else BETWEEN_MS, level) for i, f in enumerate(frames)]
        samples = np.concatenate(parts)
        self._started.clear()
        self._play.emit(samples)
        if not self._started.wait(5.0):
            raise RigError("the program did not start the transmission")
        if not self._accepted:
            raise RigError("the radio could not be keyed for a packet (see the message on screen)")
        end = time.monotonic() + LEAD_MS / 1000 + len(samples) / FS + 6.0
        while self._sending():
            if time.monotonic() > end:
                raise RigError("a packet transmission did not end when it should have")
            time.sleep(0.01)
        with self._lock:
            self._dem.reset()                        # nothing of our own sound is left to be taken for a frame
