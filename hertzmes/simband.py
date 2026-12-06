"""Simulated band activity for the SIMULATOR radio.

Lets every digital mode be exercised with no radio: keyboard modes get stations
sending text in a loop; FT8/FT4 get stations keeping real UTC slot timing,
including one that calls CQ and completes a contact when answered and one that
answers your own CQ.
"""

from __future__ import annotations

import math
import time

import numpy as np

from .dsp import FS
from .ft8 import codec
from .ft8.qso import DONE, IDLE, Sequencer, parse
from .modem import psk31, rtty


class KeyboardScene:
    """A repeating stretch of band with two stations sending text."""

    def __init__(self, mode: str):
        if mode == "CW":
            from . import cw

            a = cw.encode("CQ CQ CQ DE K1ABC K1ABC K", wpm=20, tone_hz=700, amplitude=0.08)
            b = cw.encode("W7XYZ DE N4DEF UR RST 579 579 <BK>", wpm=25, tone_hz=1100, amplitude=0.04)
        elif mode == "RTTY":
            a = rtty.modulate("RYRYRY CQ CQ CQ DE K1ABC K1ABC K1ABC PSE K", 1500, 0.06)
            b = rtty.modulate("W7XYZ DE N4DEF UR RST 599 599 NAME PAT QTH OHIO BTU", 2300, 0.03)
        else:
            a = psk31.modulate("CQ CQ CQ de K1ABC K1ABC K1ABC pse k\n", 1000, 0.08)
            b = psk31.modulate("W7XYZ de N4DEF ur rst 599 599 name Pat qth Ohio btu\n", 1750, 0.03)
        gap = int(FS * 1.5)
        self._band = np.zeros(gap + len(a) + 3 * FS + len(b) + 4 * FS, dtype=np.float32)
        self._band[gap:gap + len(a)] += a
        start_b = gap + len(a) + 3 * FS
        self._band[start_b:start_b + len(b)] += b
        self._pos = 0

    def render(self, n: int) -> np.ndarray:
        idx = (self._pos + np.arange(n)) % len(self._band)
        self._pos = (self._pos + n) % len(self._band)
        return self._band[idx]


class SlotScene:
    """FT8/FT4 stations on real UTC slot timing."""

    BACKGROUND = ["CQ G4AAA IO91", "G4AAA DL1BBB JO62", "DL1BBB G4AAA -05",
                  "G4AAA DL1BBB R-11", "DL1BBB G4AAA RR73", "G4AAA DL1BBB 73"]

    def __init__(self, proto: codec.Protocol):
        self.proto = proto
        self._t0: float | None = None
        self._count = 0                        # samples rendered since _t0
        self._last_idx: int | None = None
        self._queue: list[tuple[int, np.ndarray]] = []
        self._heard: list[str] = []            # operator transmissions awaiting a reaction
        self.partner = Sequencer("K1ABC", "FN42")      # calls CQ on even slots
        self.partner.call_cq()
        self.answerer = Sequencer("W9XYZ", "EN37")     # answers the operator's CQ
        self._answer_parity = 0

    def user_sent(self, text: str) -> None:
        """Tell the simulated stations what the operator just transmitted."""
        self._heard.append(text)

    def render(self, n: int) -> np.ndarray:
        if self._t0 is None:
            self._t0 = time.time()
        now = self._t0 + self._count / FS
        idx = math.floor(now / self.proto.slot)
        if idx != self._last_idx:
            self._last_idx = idx
            self._begin_slot(idx)
        out = np.zeros(n, dtype=np.float32)
        keep = []
        for start, wave in self._queue:
            a, b = max(start, self._count), min(start + len(wave), self._count + n)
            if b > a:
                out[a - self._count:b - self._count] += wave[a - start:b - start]
            if start + len(wave) > self._count + n:
                keep.append((start, wave))
        self._queue = keep
        self._count += n
        return out

    def _send(self, idx: int, text: str, freq: float, amp: float, dt: float) -> None:
        start_time = idx * self.proto.slot + self.proto.tx_delay + dt
        start = int(round((start_time - self._t0) * FS))
        self._queue.append((start, codec.modulate(text, freq, self.proto, amp)))

    def _begin_slot(self, idx: int) -> None:
        heard, self._heard = self._heard, []
        for text in heard:
            self.partner.heard(text, -7)
            p = parse(text)
            if p and p.is_cq and self.answerer.state in (IDLE, DONE):
                self.answerer.answer(p.de, p.extra, -9)
                self._answer_parity = idx % 2          # reply in the slots the operator listens
            else:
                self.answerer.heard(text, -9)
        if idx % 2 == 0:
            msg = self.partner.next_tx()
            if msg:
                self._send(idx, msg, 1000, 0.005, 0.1)
                self.partner.sent()
            if self.partner.state in (IDLE, DONE):
                self.partner.call_cq()
        if self.answerer.active and idx % 2 == self._answer_parity:
            msg = self.answerer.next_tx()
            if msg:
                self._send(idx, msg, 1400, 0.004, -0.2)
                self.answerer.sent()
        line = self.BACKGROUND[idx % len(self.BACKGROUND)]
        self._send(idx, line, 1700 if idx % 2 == 0 else 1712, 0.003, 0.3 if idx % 2 else 0.0)
        if idx % 2:
            self._send(idx, "CQ DX JA1XYZ PM95", 2300, 0.0013, 0.4)


class Js8Scene:
    """JS8 stations on real UTC period timing: K1ABC sends heartbeats and answers
    queries, W9XYZ sends a multi-frame bulletin and asks the operator for an SNR
    report, and G4AAA calls CQ at FAST speed."""

    def __init__(self, mycall: str = ""):
        from .js8 import codec as js8
        from .js8.station import Js8Station

        self.js8 = js8
        self.mycall = mycall.upper()
        self._t0: float | None = None
        self._count = 0
        self._last: dict[str, int] = {}
        self._queue: list[tuple[int, np.ndarray]] = []
        self._heard: list[str] = []
        self.k1 = Js8Station("K1ABC", "FN42")
        self.w9 = Js8Station("W9XYZ", "EN37")
        self.g4 = Js8Station("G4AAA", "IO91")
        self._k1_frames: list = []
        self._w9_frames: list = []
        self._w9_round = 0

    def user_sent(self, text: str) -> None:
        self._heard.append(text)

    def render(self, n: int) -> np.ndarray:
        if self._t0 is None:
            self._t0 = time.time()
        now = self._t0 + self._count / FS
        for mode in (self.js8.NORMAL, self.js8.FAST):
            idx = math.floor(now / mode.slot)
            if idx != self._last.get(mode.name):
                self._last[mode.name] = idx
                self._begin(mode, idx)
        out = np.zeros(n, dtype=np.float32)
        keep = []
        for start, wave in self._queue:
            a, b = max(start, self._count), min(start + len(wave), self._count + n)
            if b > a:
                out[a - self._count:b - self._count] += wave[a - start:b - start]
            if start + len(wave) > self._count + n:
                keep.append((start, wave))
        self._queue = keep
        self._count += n
        return out

    def _send(self, mode, idx: int, frame, freq: float, amp: float) -> None:
        start = int(round((idx * mode.slot + mode.tx_delay - self._t0) * FS))
        self._queue.append((start, self.js8.modulate(frame[0], frame[1], freq, mode, amp)))

    def _begin(self, mode, idx: int) -> None:
        if mode is self.js8.FAST:
            if idx % 3 == 0:
                frames, _ = self.g4.frames_for("CQ CQ CQ IO91", normal_speed=False)
                self._send(mode, idx, frames[0], 2200, 0.004)
            return
        heard, self._heard = self._heard, []
        for text in heard:                       # react to what the operator sent
            sender = text.split(":")[0].strip()
            if not sender:
                continue
            reply = None
            if "K1ABC SNR?" in text:
                reply = f"{sender} SNR -07"
            elif "K1ABC GRID?" in text:
                reply = f"{sender} GRID FN42"
            elif "@HB HEARTBEAT" in text:
                reply = f"{sender} HEARTBEAT SNR -05"
            elif ": K1ABC " in text:
                reply = f"{sender} ACK"
            if reply:
                self.mycall = self.mycall or sender
                self._k1_frames = self.k1.frames_for(reply)[0]
        if not self._k1_frames and idx % 4 == 0:
            self._k1_frames = self.k1.frames_for("HB FN42")[0]
        if self._k1_frames:
            self._send(mode, idx, self._k1_frames.pop(0), 900, 0.005)
        if not self._w9_frames and idx % 6 == 1:
            self._w9_round += 1
            if self._w9_round % 2 == 0 and self.mycall:
                self._w9_frames = self.w9.frames_for(f"{self.mycall} SNR?")[0]
            elif self._w9_round % 4 == 3 and self.mycall:        # something for the INBOX
                self._w9_frames = self.w9.frames_for(f"{self.mycall} MSG NET AT 0200Z ON 7078")[0]
            else:
                self._w9_frames = self.w9.frames_for(
                    "@ALLCALL WX REPORT RAIN AND 12C IN CHICAGO")[0]
        if self._w9_frames:
            self._send(mode, idx, self._w9_frames.pop(0), 1500, 0.004)


_GLYPHS = {                                    # 5x7 dot matrix, enough for the sim station's call
    "K": "1...1 1..1. 1.1.. 11... 1.1.. 1..1. 1...1",
    "1": "..1.. .11.. ..1.. ..1.. ..1.. ..1.. .111.",
    "A": ".111. 1...1 1...1 11111 1...1 1...1 1...1",
    "B": "1111. 1...1 1...1 1111. 1...1 1...1 1111.",
    "C": ".111. 1...1 1.... 1.... 1.... 1...1 .111.",
}


def sstv_picture(width: int, height: int, text: str = "K1ABC") -> np.ndarray:
    """A picture a sim station might send: sky, sun, hills, colour strip and its callsign."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    u, v = x / width, y / height
    img = np.stack([40 + 120 * v, 90 + 110 * v, 200 - 20 * v], axis=-1)            # sky
    sun = (x - 0.76 * width) ** 2 + (y - 0.3 * height) ** 2 < (0.11 * height) ** 2
    img[sun] = (255, 225, 90)
    hill = v > 0.68 + 0.07 * np.sin(u * 9.0) + 0.04 * np.sin(u * 23.0)
    img[hill] = np.stack([30 + 40 * u, 110 + 60 * (1 - v), 50 + 0 * u], axis=-1)[hill]
    bars = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255), (255, 0, 0), (0, 0, 255)]
    strip = slice(height - height // 9, height)
    for i, col in enumerate(bars):
        img[strip, i * width // 7:(i + 1) * width // 7] = col
    scale = max(2, width // 64)
    x0, y0 = 4 * scale, 3 * scale
    for ch in text:
        rows = _GLYPHS.get(ch)
        if rows:
            dots = np.array([[c == "1" for c in r] for r in rows.split()])
            dots = np.kron(dots, np.ones((scale, scale), bool))
            block = img[y0:y0 + dots.shape[0], x0:x0 + dots.shape[1]]
            block[dots[:block.shape[0], :block.shape[1]]] = (255, 255, 255)
        x0 += 6 * scale
    return np.clip(img, 0, 255).astype(np.uint8)


class SstvScene:
    """A station that keeps sending a picture, in a fast mode and then a slower one."""

    MODES = ("Robot 36", "Martin M2")
    GAP = 6 * FS

    def __init__(self):
        self._n = 0
        self._audio = np.zeros(2 * FS, dtype=np.float32)     # a short pause before the first picture
        self._pos = 0
        self._quiet = 0.0

    def quiet(self, seconds: float) -> None:
        """The operator is transmitting: stop sending and stay off the air that long."""
        self._quiet = seconds

    def _next(self) -> None:
        from . import sstv

        mode = sstv.MODES[self.MODES[self._n % len(self.MODES)]]
        self._n += 1
        picture = sstv.encode(sstv_picture(mode.width, mode.height), mode, 0.08)
        self._audio = np.concatenate([picture, np.zeros(self.GAP, dtype=np.float32)])
        self._pos = 0

    def render(self, n: int) -> np.ndarray:
        out = np.zeros(n, dtype=np.float32)
        if self._quiet:
            self._audio = np.zeros(int(self._quiet * FS), dtype=np.float32)
            self._pos, self._quiet = 0, 0.0
        done = 0
        while done < n:
            if self._pos >= len(self._audio):
                self._next()
            take = min(n - done, len(self._audio) - self._pos)
            out[done:done + take] = self._audio[self._pos:self._pos + take]
            self._pos += take
            done += take
        return out


def scene_for(mode: str, mycall: str = ""):
    if mode == "SSTV":
        return SstvScene()
    if mode == "JS8":
        return Js8Scene(mycall)
    if mode in codec.PROTOCOLS:
        return SlotScene(codec.PROTOCOLS[mode])
    return KeyboardScene(mode)


class TuningScene:
    """Steady carriers on fixed frequencies of the band, for the RIG page's waterfall on the
    simulated radio: tuning moves them across the picture as it would on a real one. The page
    keeps `dial` and `mode` up to date."""

    def __init__(self, around: float = 14_074_000.0):
        base = round(around / 1000.0) * 1000.0
        self.stations = [base + off for off in (-7300.0, -2600.0, 400.0, 1100.0, 1900.0, 5200.0, 11_700.0)]
        self.dial, self.mode = around, "USB"
        self._phase = np.zeros(len(self.stations))

    def render(self, n: int) -> np.ndarray:
        out = np.zeros(n, dtype=np.float32)
        t = np.arange(n) / FS
        for i, rf in enumerate(self.stations):
            pitch = (self.dial - rf) if self.mode in ("LSB", "DATA-L", "CW-R") else (rf - self.dial)
            if self.mode in ("CW", "CW-R"):
                pitch += 700.0
            if 60.0 < pitch < 2900.0:
                out += (0.05 * np.sin(self._phase[i] + 2 * np.pi * pitch * t)).astype(np.float32)
                self._phase[i] = (self._phase[i] + 2 * np.pi * pitch * n / FS) % (2 * np.pi)
        return out
