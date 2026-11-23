"""A plain-text record of what was done to the radio: every tuning and PTT event, with the
time (UTC, by the station clock). `radio_events.log` in the data folder; when it reaches a
megabyte the old one is kept once as `radio_events.log.1`.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from . import config, timesync

MAX_BYTES = 1_000_000


class EventLog:
    def __init__(self, path: Path | None = None, max_bytes: int = MAX_BYTES):
        self.path = Path(path) if path else config.data_dir() / "radio_events.log"
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self.recent: list[str] = []          # the last lines written, for the screen

    def write(self, text: str) -> None:
        """Called from the radio's thread. Never raises."""
        now = timesync.now()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now)) + f".{int(now * 10) % 10}Z"
        line = f"{stamp}  {' '.join(str(text).split())}"
        with self._lock:
            self.recent.append(line)
            del self.recent[:-200]
            try:
                if self.path.exists() and self.path.stat().st_size > self.max_bytes:
                    os.replace(self.path, self.path.with_name(self.path.name + ".1"))
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def tail(self, n: int = 20) -> list[str]:
        with self._lock:
            if len(self.recent) >= n:
                return self.recent[-n:]
        try:
            with open(self.path, encoding="utf-8", errors="replace") as f:
                return [ln.rstrip("\n") for ln in f.readlines()[-n:]]
        except OSError:
            return list(self.recent)
