"""A stand-in for rtl_tcp on 127.0.0.1: the 12-byte greeting, the five-byte commands, and a
stream of 8-bit samples. One FM station carrying a steady tone is "on the air" at
`station_hz`; anywhere else there is only noise."""

from __future__ import annotations

import socket
import struct
import threading
import time

import numpy as np


class RtlStandIn:
    def __init__(self, station_hz: int = 145_800_000, tone_hz: float = 1000.0, deviation: float = 3000.0,
                 pace: float = 0.0, tuner: int = 5):
        self.station_hz, self.tone_hz, self.deviation = station_hz, tone_hz, deviation
        self.pace = pace                  # 1.0 = real time; 0 = as fast as the client takes it
        self.on_air = True
        self.commands: list[tuple[int, int]] = []
        self.clients = 0
        self.freq = self.rate = 0
        self._tuner = tuner
        self._n = 0
        self._rng = np.random.default_rng(1)
        self._srv = socket.create_server(("127.0.0.1", 0))
        self.port = self._srv.getsockname()[1]
        self.address = f"127.0.0.1:{self.port}"
        self._stop = False
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass

    def last(self, code: int):
        return next((v for c, v in reversed(self.commands) if c == code), None)

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            self.clients += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        threading.Thread(target=self._commands, args=(conn,), daemon=True).start()
        try:
            conn.sendall(b"RTL0" + struct.pack(">II", self._tuner, 29))
            while not self._stop:
                if not self.rate:
                    time.sleep(0.01)
                    continue
                n = self.rate // 20
                conn.sendall(self._samples(n))
                if self.pace:
                    time.sleep(n / self.rate / self.pace)
        except OSError:
            pass
        finally:
            conn.close()

    def _commands(self, conn: socket.socket) -> None:
        buf = b""
        try:
            while not self._stop:
                part = conn.recv(64)
                if not part:
                    return
                buf += part
                while len(buf) >= 5:
                    code, value = struct.unpack(">BI", buf[:5])
                    buf = buf[5:]
                    self.commands.append((code, value))
                    if code == 1:
                        self.freq = value
                    elif code == 2:
                        self.rate = value
        except OSError:
            pass

    def _samples(self, n: int) -> bytes:
        t = (self._n + np.arange(n)) / self.rate
        self._n += n
        iq = 0.03 * (self._rng.standard_normal(n) + 1j * self._rng.standard_normal(n))
        off = self.station_hz - self.freq
        if self.on_air and abs(off) < self.rate / 2 - 10_000:
            phase = 2 * np.pi * off * t + self.deviation / self.tone_hz * np.sin(2 * np.pi * self.tone_hz * t)
            iq = iq + 0.5 * np.exp(1j * phase)
        raw = np.empty(2 * n, dtype=np.uint8)
        raw[0::2] = np.clip(np.round(iq.real * 127.5 + 127.5), 0, 255)
        raw[1::2] = np.clip(np.round(iq.imag * 127.5 + 127.5), 0, 255)
        return raw.tobytes()
