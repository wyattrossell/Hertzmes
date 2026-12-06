"""Turning what an SDR receiver hears into text, with no internet: packet / APRS and NOAA
weather alerts out of narrow-FM audio, ship positions (AIS) out of the FM discriminator on
the two AIS channels, Morse out of single-sideband audio, and aircraft positions (ADS-B)
from a HackRF listening on 1090 MHz.

The decoders run on a thread of their own, so a slow one never holds the receiver up; if
they fall behind, audio is dropped rather than queued without end."""

from __future__ import annotations

import queue
import threading
import time

import numpy as np

from . import sdr

AIS_CHANNELS = (161_975_000, 162_025_000)
SONDE_BAND = (400_000_000, 406_100_000)      # weather balloons (radiosondes)
ADSB_HZ = 1_090_000_000
ADSB_RATE = 2_000_000


class Bank:
    """Listens to a receiver (without keeping it running) and calls
    `on_text(kind, frequency_hz, text)` from its own thread for everything decoded.
    kind is "APRS", "PACKET", "ALERT" (a weather alert), "WX" (its end), "SHIP", "MORSE", "RDS"
    (broadcast FM's station text), "NAVTEX" or "FAX" (a weather chart; the picture itself goes to
    `on_report("fax", image)`)."""

    def __init__(self, receiver, on_text, morse=lambda: False, on_report=None):
        self.rx, self._on_text, self._morse = receiver, on_text, morse
        self._on_report = on_report or (lambda kind, report: None)     # positions, for the map
        self._q: queue.Queue = queue.Queue(maxsize=60)
        self._thread: threading.Thread | None = None
        self._stop = False
        self._key = None                 # (frequency, mode) the decoders were last started for
        self._dec: dict = {}
        self._cw_text, self._cw_since = "", 0.0
        self._last: dict[str, float] = {}
        self.dropped = 0
        self.fast_packet = lambda: False     # True while 9600-baud packet is wanted (the PKT panel's speed)
        self.disc_listeners: list = []       # fn(discriminator block at 48 kHz), on the receiver's thread

    def attach(self) -> None:
        self.rx.passive.append(self._audio)
        self.rx.demod.nfm.on_disc = self._disc
        self.rx.demod.on_wfm = self._wfm

    def stop(self) -> None:
        self._stop = True
        if self._audio in self.rx.passive:
            self.rx.passive.remove(self._audio)
        self.rx.demod.nfm.on_disc = None
        self.rx.demod.on_wfm = None
        thread, self._thread = self._thread, None
        if thread is not None:
            self._put(None)
            thread.join(timeout=2)

    # ---- the receiver's thread: hand the work over and return at once ----------------------
    def _put(self, item) -> None:
        if self._thread is None and item is not None:
            self._stop = False
            self._thread = threading.Thread(target=self._run, name="decoders", daemon=True)
            self._thread.start()
        try:
            self._q.put_nowait(item)
        except queue.Full:
            self.dropped += 1

    def _audio(self, block: np.ndarray) -> None:
        self._put(("audio", self.rx.freq, self.rx.mode, block))

    def heard(self, block: np.ndarray, freq: int, mode: str) -> None:
        """Audio from somewhere other than the SDR (a radio's sound card), said where it was heard."""
        self._put(("audio", int(freq), mode, block))

    def _wfm(self, d: np.ndarray) -> None:
        self._put(("wfm", self.rx.freq, self.rx.mode, d.astype(np.float32)))

    def _disc(self, d: np.ndarray) -> None:
        for fn in list(self.disc_listeners):
            fn(d)
        freq = self.rx.freq
        if any(abs(freq - ch) <= 6000 for ch in AIS_CHANNELS):
            self._put(("disc", freq, self.rx.mode, d.astype(np.float32)))
        elif SONDE_BAND[0] <= freq <= SONDE_BAND[1]:
            self._put(("sonde", freq, self.rx.mode, d.astype(np.float32)))
        elif self.fast_packet():
            self._put(("fast", freq, self.rx.mode, d.astype(np.float32)))

    # ---- the decoders' thread ---------------------------------------------------------------
    def _fresh(self, freq: int, mode: str) -> None:
        """New decoders when the receiver has moved: half a frame from one frequency must not
        be joined to half a frame from another."""
        from . import ais, ax25, cw, navtex, rds, same, wefax

        self._dec = {"ax25": ax25.Demodulator(), "same": same.Decoder(), "ais": ais.Demodulator(),
                     "cw": cw.Decoder(), "rds": rds.Decoder(freq_mhz=freq / 1e6), "navtex": navtex.Decoder(),
                     "fax": wefax.Decoder()}
        for name, module in (("sonde", "sonde"), ("fast", "g3ruh")):       # the fast-data decoders
            try:
                self._dec[name] = __import__(f"hertzmes.{module}", fromlist=["Demodulator"]).Demodulator()
            except Exception:
                self._dec.pop(name, None)
        self._key, self._cw_text = (freq, mode), ""

    def _say(self, kind: str, freq: int, text: str, again_s: float = 30.0) -> None:
        now = time.monotonic()
        if now - self._last.get(text, -1e9) < again_s:      # a digipeater repeating it is not news
            return
        self._last[text] = now
        if len(self._last) > 400:
            self._last = {t: w for t, w in self._last.items() if now - w < again_s}
        self._on_text(kind, int(freq), text)

    def _run(self) -> None:
        from . import ais, ax25

        while not self._stop:
            try:
                item = self._q.get(timeout=1.0)
            except queue.Empty:
                self._flush_cw(force=True)
                continue
            if item is None:
                break
            what, freq, mode, data = item
            if self._key is None or abs(freq - self._key[0]) > 3000 or mode != self._key[1]:
                self._flush_cw(force=True)
                self._fresh(freq, mode)
            try:
                if what == "wfm":
                    if mode == sdr.WFM:
                        dec = self._dec["rds"]
                        if any(e.kind in ("ps", "radiotext") for e in dec.feed(data)) and dec.ps.strip():
                            self._say("RDS", freq, dec.summary(), again_s=600.0)
                elif what == "disc":
                    for payload in self._dec["ais"].feed(data):
                        rep = ais.decode(payload)
                        if rep is not None:
                            self._on_report("ship", rep)
                            self._say("SHIP", freq, rep.summary(), again_s=5.0)
                elif what == "sonde":
                    if "sonde" in self._dec:
                        for rep in self._dec["sonde"].feed(data):
                            self._on_report("balloon", rep)
                            if rep.lat is not None:
                                self._say("SONDE", freq, rep.summary()[:9] + " " + rep.summary()[9:], again_s=30.0)
                elif what == "fast":
                    if "fast" in self._dec:
                        for frame in self._dec["fast"].feed(data):
                            rep = ax25.parse_aprs(frame)
                            known = getattr(rep, "kind", "other") != "other"
                            if rep.lat is not None:
                                self._on_report("aprs", rep)
                            elif rep.kind in ("message", "ack", "rej"):
                                self._on_report("aprs-msg", rep)
                            self._say("APRS" if known else "PACKET", freq,
                                      (rep.summary() if known else str(frame)) + "  (9600)")
                elif mode == sdr.NFM:
                    for frame in self._dec["ax25"].feed(data):
                        rep = ax25.parse_aprs(frame)
                        known = getattr(rep, "kind", "other") != "other"
                        if rep.lat is not None:
                            self._on_report("aprs", rep)
                        elif rep.kind in ("message", "ack", "rej"):
                            self._on_report("aprs-msg", rep)
                        self._say("APRS" if known else "PACKET", freq, rep.summary() if known else str(frame))
                    for alert in self._dec["same"].feed(data):
                        if getattr(alert, "kind", "alert") == "end":     # the voice message that follows is over
                            self._say("WX", freq, "End of the weather alert message.", again_s=20.0)
                        else:
                            self._say("ALERT", freq, alert.summary(), again_s=120.0)
                elif mode in (sdr.USB, sdr.LSB):
                    for msg in self._dec["navtex"].feed(data):
                        body = " ".join(msg.text.split())
                        self._say("NAVTEX", freq, f"{msg.summary()} | {body}" if body else msg.summary(),
                                  again_s=3600.0)
                    for event in self._dec["fax"].feed(data):
                        if event[0] == "start":
                            self._say("FAX", freq, "Weather fax: a chart is starting.", again_s=60.0)
                        elif event[0] == "done" and len(event[1]):
                            self._on_report("fax", event[1])
                            self._say("FAX", freq, f"Weather fax chart received: {len(event[1])} lines.",
                                      again_s=5.0)
                    if self._morse():
                        text = self._dec["cw"].feed(data)
                        if text:
                            self._cw_text += text
                            self._cw_since = time.monotonic()
                        self._flush_cw()
            except Exception as e:           # a decoder's bug must not end the decoding of everything else
                self._say("PACKET", freq, f"(decoder error: {e!r})", again_s=300.0)

    def _flush_cw(self, force: bool = False) -> None:
        """Morse comes a letter at a time: hand it on by the line, or when the sender pauses."""
        text = self._cw_text
        if not text.strip():
            self._cw_text = ""
            return
        paused = time.monotonic() - self._cw_since > 4.0
        if len(text) >= 60 or (paused and len(text.strip()) >= 3) or (force and len(text.strip()) >= 3):
            cut = text.rfind(" ", 0, 60) if len(text) >= 60 and not paused else len(text)
            cut = cut if cut > 20 else len(text)
            self._cw_text = text[cut:].lstrip()
            freq = self._key[0] if self._key else 0
            wpm = getattr(self._dec.get("cw"), "wpm", 0) or 0
            self._on_text("MORSE", int(freq), f"{text[:cut].strip()}   ({wpm:.0f} wpm)" if wpm else text[:cut].strip())


class Aircraft:
    """A HackRF on 1090 MHz, decoded into a table of the aircraft in range. `on_table(list of
    adsb.Aircraft)` is called about once a second from its thread; `on_error(text)` if the
    HackRF cannot be had."""

    def __init__(self, make_source, on_table, on_error, receiver_pos=None):
        self._make, self._on_table, self._on_error = make_source, on_table, on_error
        self._pos = receiver_pos
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._src = None
        self.frames = 0                  # good frames so far

    @property
    def running(self) -> bool:
        return self._thread is not None

    def start(self) -> None:
        self.stop()
        self._stop.clear()
        self.frames = 0
        self._thread = threading.Thread(target=self._run, name="adsb", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        thread, self._thread = self._thread, None
        self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)
            src = self._src
            if thread.is_alive() and src is not None:
                src.close()
                thread.join(timeout=3)

    def _run(self) -> None:
        from . import adsb

        demod, table = adsb.Demodulator(), adsb.Tracker(self._pos)
        src, told = None, 0.0
        try:
            src = self._src = self._make()
            src.open()
            while not self._stop.is_set():
                iq = src.read(ADSB_RATE // 10)
                now = time.time()
                for msg in demod.feed(iq):
                    m = adsb.decode(msg)
                    if m is not None:
                        self.frames += 1
                        table.update(m, now)
                if now - told >= 1.0:
                    told = now
                    self._on_table(table.aircraft(now))
        except sdr.SdrError as e:
            if not self._stop.is_set():
                self._on_error(str(e)[:1].upper() + str(e)[1:])
        except Exception as e:
            self._on_error(f"Aircraft decoder error: {e!r}")
        finally:
            self._src = None
            if src is not None:
                src.close()
