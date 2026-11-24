"""What is this signal? The signal identification database that the program Artemis uses
(github.com/AresValley/Artemis-Database, itself taken from the Signal Identification Wiki,
sigidwiki.com): some five hundred kinds of signal, each with the frequencies it is found
on, its bandwidth, modulation, where in the world, a description and a waterfall picture.

The database is NOT shipped with Hertzmes. It is fetched once, when the operator asks (and
again whenever they ask), into the data folder (`sigid\\signals.json`), and everything after
that works with no internet. A signal's waterfall picture is fetched the first time it is
looked at and kept (`sigid\\pictures`). Nothing about the operator or the station is sent:
these are plain downloads of public files.

No Qt here."""

from __future__ import annotations

import json
import math
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import config

BASE = "https://raw.githubusercontent.com/AresValley/Artemis-Database/main/static/"
CREDIT = "Signal data: the Signal Identification Wiki (sigidwiki.com), as packaged for Artemis by AresValley"


def folder() -> Path:
    return config.data_dir() / "sigid"


def _fetch(url: str, timeout: float = 20.0) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as r:      # the library's own plain name
        return r.read()


def _values(items) -> list:
    return [x.get("value") for x in (items or []) if isinstance(x, dict) and x.get("value") not in (None, "")]


@dataclass
class Signal:
    pageid: str
    title: str
    category: list = field(default_factory=list)
    freq: list = field(default_factory=list)        # Hz: the frequencies given (often the two ends of a range)
    bandwidth: list = field(default_factory=list)   # Hz
    modulation: list = field(default_factory=list)
    mode: list = field(default_factory=list)
    location: list = field(default_factory=list)
    short: str = ""
    description: str = ""
    picture: bool = False                           # the database has a waterfall picture of it

    @classmethod
    def from_artemis(cls, d: dict) -> "Signal":
        """From one of the database's own signal.json files."""
        nums = lambda items: sorted(float(v) for v in _values(items) if isinstance(v, (int, float)))    # noqa: E731
        return cls(str(d.get("pageid", "")), str(d.get("title", "")), [str(c) for c in d.get("category") or []],
                   nums(d.get("frequency")), nums(d.get("bandwidth")), [str(v) for v in _values(d.get("modulation"))],
                   [str(v) for v in _values(d.get("mode"))], [str(v) for v in _values(d.get("location"))],
                   str(d.get("short description") or ""), str(d.get("description") or ""),
                   bool((d.get("spectrum") or {}).get("filename")))

    def freq_text(self) -> str:
        if not self.freq:
            return "any frequency"
        lo, hi = self.freq[0], self.freq[-1]
        return hz_text(lo) if lo == hi else f"{hz_text(lo)} to {hz_text(hi)}"

    def width_text(self) -> str:
        if not self.bandwidth:
            return ""
        lo, hi = self.bandwidth[0], self.bandwidth[-1]
        return hz_text(lo) if lo == hi else f"{hz_text(lo)} to {hz_text(hi)}"

    def line(self) -> str:
        bits = [self.title, self.freq_text()]
        if self.bandwidth:
            bits.append(self.width_text() + " wide")
        if self.modulation:
            bits.append("/".join(self.modulation[:3]))
        return "   ".join(bits)


def hz_text(hz: float) -> str:
    for unit, size in (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3)):
        if abs(hz) >= size:
            return f"{hz / size:.4g} {unit}"
    return f"{hz:.0f} Hz"


def score(sig: Signal, freq_hz: float = 0.0, width_hz: float = 0.0) -> float:
    """How well a kind of signal fits what was found: higher is better, 0 and below means it
    does not fit. Frequency counts most (a signal outside the range the database gives is
    marked down hard), then how close the bandwidth is."""
    s = 1.0
    if freq_hz > 0 and sig.freq:
        lo, hi = sig.freq[0], sig.freq[-1]
        if lo == hi:                                 # one frequency given: near it, as these things go
            off = abs(math.log(freq_hz / lo)) if lo > 0 else 9.0
            s += 4.0 if off < 0.002 else 1.0 if off < 0.01 else -4.0
        elif lo <= freq_hz <= hi:
            s += 3.0 + (1.0 if hi / max(lo, 1.0) < 3 else 0.0)        # a narrow range that fits says more than "HF"
        elif lo * 0.9 <= freq_hz <= hi * 1.1:
            s += 0.5
        else:
            s -= 6.0
    if width_hz > 0 and sig.bandwidth:
        lo, hi = sig.bandwidth[0], sig.bandwidth[-1]
        if lo * 0.7 <= width_hz <= hi * 1.4:
            s += 3.0
        else:
            off = min(abs(math.log(width_hz / lo)), abs(math.log(width_hz / hi))) if lo > 0 else 9.0
            s += 1.0 if off < 0.7 else -1.0 if off < 1.6 else -4.0
    return s


class Database:
    def __init__(self, path: Path | None = None):
        self.dir = Path(path) if path else folder()
        self.signals: list[Signal] = []
        self.version = ""
        self.load()

    @property
    def path(self) -> Path:
        return self.dir / "signals.json"

    def load(self) -> None:
        data = config.load_json(self.path, {})
        known = set(Signal.__dataclass_fields__)
        self.signals = []
        for d in data.get("signals", []) if isinstance(data, dict) else []:
            try:
                self.signals.append(Signal(**{k: v for k, v in d.items() if k in known}))
            except TypeError:
                continue
        self.version = str(data.get("fetched", "")) if isinstance(data, dict) else ""

    def download(self, progress=lambda done, total: None, fetch=_fetch, stop=lambda: False, stamp: str = "") -> int:
        """Fetch the whole database (the index, then each signal's own file). Blocking: call it
        from a worker thread. Returns how many signals were stored; raises OSError when the
        index cannot be had. A signal whose file fails is left out and the rest are kept."""
        index = json.loads(fetch(BASE + "index.json").decode("utf-8"))
        ids = sorted(index, key=lambda k: int(k) if str(k).isdigit() else 0)
        got: list[Signal] = []
        for n, pageid in enumerate(ids):
            if stop():
                raise OSError("stopped")
            try:
                got.append(Signal.from_artemis(json.loads(fetch(f"{BASE}{pageid}/signal.json").decode("utf-8"))))
            except (OSError, ValueError):
                pass
            progress(n + 1, len(ids))
        if not got:
            raise OSError("the database's index was read, but none of its signals could be")
        self.dir.mkdir(parents=True, exist_ok=True)
        from dataclasses import asdict

        config.save_json(self.path, {"fetched": stamp, "signals": [asdict(s) for s in got]})
        self.signals, self.version = got, stamp
        return len(got)

    def match(self, freq_hz: float = 0.0, width_hz: float = 0.0, text: str = "", most: int = 60) -> list:
        """The kinds of signal that fit, best first: [(Signal, score)]. `text` narrows it to
        those with every word of it in their name, category, modulation or description."""
        words = [w for w in text.lower().split() if w]
        out = []
        for sig in self.signals:
            if words:
                hay = " ".join([sig.title, " ".join(sig.category), " ".join(sig.modulation), " ".join(sig.mode),
                                sig.short]).lower()
                if not all(w in hay for w in words):
                    continue
            sc = score(sig, freq_hz, width_hz)
            if sc > 0 or (words and not freq_hz and not width_hz):
                out.append((sig, sc))
        out.sort(key=lambda p: (-p[1], p[0].title.lower()))
        return out[:most]

    def picture(self, sig: Signal, fetch=_fetch) -> Path | None:
        """The waterfall picture of a kind of signal: from the folder if it has been fetched
        before, else fetched now and kept. None when there is none or it cannot be had."""
        if not sig.picture:
            return None
        path = self.dir / "pictures" / f"{sig.pageid}.png"
        if path.exists():
            return path
        try:
            data = fetch(f"{BASE}{sig.pageid}/media/1.png")
        except (OSError, ValueError):
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path
