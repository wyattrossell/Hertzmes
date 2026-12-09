"""Comm plan (PACE): a schedule of windows, each with a PRIMARY, ALTERNATE, CONTINGENCY and
EMERGENCY way of getting through.

A window has a name ("MORNING NET"), a time it starts (every day, on chosen weekdays, or on one
date), how long it lasts, and four lines. A line is a frequency, a mode and a short note; a note
alone ("cell phone", "runner") is a line too, because not every step of a PACE plan is a radio.
Each step is given a number of minutes before the next one is due.

Nothing here touches a radio or the screen: the PLAN page asks this module what is on now, what
is next, which step the clock says, and which reminders are due, and does the rest itself. Every
function takes the time it is asked about, so tests bring their own clock.

Kept in `commplan.json` in the data folder.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config

STEPS = ("primary", "alternate", "contingency", "emergency")
NAMES = {"primary": "PRIMARY", "alternate": "ALTERNATE", "contingency": "CONTINGENCY", "emergency": "EMERGENCY"}
LETTERS = {"primary": "P", "alternate": "A", "contingency": "C", "emergency": "E"}
LOCAL, UTC = "local", "utc"
DAILY, DAYS, ONCE = "daily", "days", "once"
DAY_NAMES = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
MODES = ("", "USB", "LSB", "CW", "AM", "FM", "DATA-U", "DATA-L", "DATA-FM")      # "" = leave the radio's mode alone
MOST_MINUTES = 24 * 60                   # a window lasts a day at most
GRACE_S = 90.0                           # a reminder not given within this long of its moment is not given late
KEEP_S = 2 * 86400.0                     # how long "this one has been said" is remembered


# ---- what the operator types -----------------------------------------------------------------------------
def parse_freq(text: str) -> int:
    """A frequency as typed, in megahertz ("7.230", "146,520", "146.52 MHz"), in Hz. Empty = 0 (no
    frequency). ValueError if it is neither."""
    t = (text or "").strip().lower().replace("mhz", "").replace(",", ".").strip()
    if not t:
        return 0
    hz = int(round(float(t) * 1e6))
    if not 100_000 <= hz <= 6_000_000_000:
        raise ValueError("out of range")
    return hz


def freq_text(hz: int) -> str:
    """7.230 for 7230000, 146.5625 for 146562500: megahertz, three decimals at least."""
    s = f"{hz / 1e6:.6f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(3, '0')}"


def parse_time(text: str) -> int:
    """A time of day as typed ("07:30", "7.30", "0730", "19") in minutes after midnight."""
    t = (text or "").strip().lower().rstrip("z").replace(".", ":").replace(" ", "")
    if ":" in t:
        h, _, m = t.partition(":")
    elif len(t) in (3, 4) and t.isdigit():
        h, m = t[:-2], t[-2:]
    else:
        h, m = t, "0"
    if not (h.isdigit() and m.isdigit()) or not (0 <= int(h) <= 23 and 0 <= int(m) <= 59):
        raise ValueError("not a time of day")
    return int(h) * 60 + int(m)


def time_text(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_date(text: str) -> str:
    """A date as typed (2026-12-24, 2026/12/24, 12/24/2026) as YYYY-MM-DD."""
    t = (text or "").strip().replace("/", "-").replace(".", "-")
    parts = t.split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError("not a date")
    a, b, c = (int(p) for p in parts)
    y, m, d = (a, b, c) if a > 31 else (c, a, b)          # year first, or the US month/day/year
    return date(y, m, d).isoformat()


# ---- the plan ------------------------------------------------------------------------------------------
@dataclass
class Line:
    """One step of a window: where to be, or what to do instead."""
    freq: int = 0                        # Hz; 0 = this step is not a radio frequency
    mode: str = ""                       # one of MODES
    note: str = ""

    @property
    def empty(self) -> bool:
        return not self.freq and not self.note.strip()

    def text(self) -> str:
        """"7.230 MHz USB, the usual net" / "cell phone" / "" for an empty line."""
        where = f"{freq_text(self.freq)} MHz" + (f" {self.mode}" if self.mode else "") if self.freq else ""
        return ", ".join(x for x in (where, self.note.strip()) if x)

    def to_dict(self) -> dict:
        return {"freq": int(self.freq), "mode": self.mode, "note": self.note}

    @staticmethod
    def from_dict(d) -> "Line":
        if not isinstance(d, dict):
            return Line()
        try:
            freq = max(0, int(d.get("freq") or 0))
        except (TypeError, ValueError):
            freq = 0
        mode = str(d.get("mode") or "")
        return Line(freq, mode if mode in MODES else "", str(d.get("note") or "")[:80])


def _lines() -> dict:
    return {s: Line() for s in STEPS}


@dataclass
class Window:
    name: str = ""
    start: int = 0                       # minutes after midnight, on the plan's clock
    minutes: int = 60                    # how long it lasts
    repeat: str = DAILY                  # DAILY | DAYS | ONCE
    days: list = field(default_factory=list)       # for DAYS: 0 = Monday ... 6 = Sunday
    date: str = ""                       # for ONCE: YYYY-MM-DD
    step_min: int = 10                   # minutes given to each step before the next (0 = no moving on)
    lines: dict = field(default_factory=_lines)
    uid: str = ""

    def __post_init__(self):
        if not self.uid:
            self.uid = uuid.uuid4().hex[:12]
        for s in STEPS:
            self.lines.setdefault(s, Line())

    def filled(self) -> list:
        """The steps that have something in them, in order."""
        return [s for s in STEPS if not self.lines[s].empty]

    def on_day(self, day: date) -> bool:
        """Does an occurrence of this window START on that day (of the plan's clock)?"""
        if self.repeat == DAILY:
            return True
        if self.repeat == DAYS:
            return day.weekday() in self.days
        return day.isoformat() == self.date

    def when_text(self) -> str:
        """"EVERY DAY 07:30" / "MON WED FRI 19:00" / "2026-12-24 07:30"."""
        if self.repeat == DAYS:
            which = " ".join(DAY_NAMES[d] for d in sorted(set(self.days)) if 0 <= d <= 6) or "NO DAY CHOSEN"
        elif self.repeat == ONCE:
            which = self.date or "NO DATE"
        else:
            which = "EVERY DAY"
        return f"{which} {time_text(self.start)}"

    def to_dict(self) -> dict:
        return {"uid": self.uid, "name": self.name, "start": self.start, "minutes": self.minutes,
                "repeat": self.repeat, "days": sorted(set(self.days)), "date": self.date,
                "step_min": self.step_min, "lines": {s: self.lines[s].to_dict() for s in STEPS}}

    @staticmethod
    def from_dict(d) -> "Window | None":
        """A window from the stored file; None for something that is not one."""
        if not isinstance(d, dict):
            return None
        try:
            start = int(d.get("start") or 0)
            minutes = int(d.get("minutes") or 60)
            step = int(d.get("step_min") or 0)
            days = [int(x) for x in (d.get("days") or []) if 0 <= int(x) <= 6]
        except (TypeError, ValueError):
            return None
        repeat = d.get("repeat") if d.get("repeat") in (DAILY, DAYS, ONCE) else DAILY
        when = str(d.get("date") or "")
        if repeat == ONCE:
            try:
                when = parse_date(when)
            except ValueError:
                return None
        raw = d.get("lines") if isinstance(d.get("lines"), dict) else {}
        return Window(name=str(d.get("name") or "")[:40], start=min(max(start, 0), 1439),
                      minutes=min(max(minutes, 1), MOST_MINUTES), repeat=repeat, days=days, date=when,
                      step_min=min(max(step, 0), MOST_MINUTES), lines={s: Line.from_dict(raw.get(s)) for s in STEPS},
                      uid=str(d.get("uid") or ""))


@dataclass
class Occurrence:
    """One time a window happens: from `start` up to, not including, `end` (station clock, seconds)."""
    window: Window
    start: float
    end: float

    def step(self, now: float) -> str:
        """The step the clock says the operator should be on ("" if the window has no lines): the
        first one that is filled in, then the next after each `step_min` minutes, staying on the last."""
        filled = self.window.filled()
        if not filled:
            return ""
        return filled[min(self.step_number(now), len(filled) - 1)]

    def step_number(self, now: float) -> int:
        """How many whole steps' time has gone by since the start (0 during the first)."""
        every = self.window.step_min * 60
        return int(max(0.0, now - self.start) // every) if every > 0 else 0

    def step_ends(self, now: float) -> float | None:
        """When the clock moves on from the step it says now; None if it stays there."""
        filled = self.window.filled()
        k = self.step_number(now)
        if self.window.step_min <= 0 or k >= len(filled) - 1:
            return None
        t = self.start + (k + 1) * self.window.step_min * 60
        return t if t < self.end else None


@dataclass
class Reminder:
    kind: str                            # "soon" (it starts in a few minutes) | "start" | "step" (move on)
    occ: Occurrence
    step: str                            # the step it is about
    text: str


class Plan:
    """The windows, and the clock their times are on (LOCAL = this computer's time zone, or UTC)."""

    def __init__(self, path: Path | str | None = None, tz=None):
        self.path = Path(path) if path else config.data_dir() / "commplan.json"
        self.tz = tz                     # a time zone to use as "local" in place of the computer's (tests)
        self.clock = LOCAL
        self.windows: list[Window] = []
        self.load()

    # ---- storage ---------------------------------------------------------------------------------------
    def load(self) -> None:
        data = config.load_json(self.path, {})
        if not isinstance(data, dict):
            data = {}
        self.clock = UTC if data.get("clock") == UTC else LOCAL
        stored = data.get("windows") if isinstance(data.get("windows"), list) else []
        self.windows = [w for w in map(Window.from_dict, stored) if w is not None]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        config.save_json(self.path, {"clock": self.clock, "windows": [w.to_dict() for w in self.windows]})

    def add(self, window: Window) -> Window:
        self.windows.append(window)
        self.sort()
        self.save()
        return window

    def replace(self, old: Window, new: Window) -> Window:
        new.uid = old.uid
        self.windows[self.windows.index(old)] = new
        self.sort()
        self.save()
        return new

    def remove(self, window: Window) -> None:
        self.windows.remove(window)
        self.save()

    def set_clock(self, clock: str) -> None:
        self.clock = UTC if clock == UTC else LOCAL
        self.save()

    def sort(self) -> None:
        """By time of day, the dated ones after the repeating ones."""
        self.windows.sort(key=lambda w: (w.repeat == ONCE, w.date if w.repeat == ONCE else "", w.start, w.name))

    # ---- the plan's clock ------------------------------------------------------------------------------
    def _zone(self):
        return timezone.utc if self.clock == UTC else self.tz

    def wall(self, ts: float) -> datetime:
        """What the plan's clock shows at that moment (a date and time without a zone)."""
        zone = self._zone()
        if zone is None:
            return datetime.fromtimestamp(ts)                    # the computer's own zone, summer time and all
        return datetime.fromtimestamp(ts, zone).replace(tzinfo=None)

    def stamp(self, wall: datetime) -> float:
        """The moment the plan's clock shows that date and time."""
        zone = self._zone()
        return wall.timestamp() if zone is None else wall.replace(tzinfo=zone).timestamp()

    def clock_name(self) -> str:
        return "UTC" if self.clock == UTC else "LOCAL"

    # ---- what happens when -----------------------------------------------------------------------------
    def occurrences(self, window: Window, now: float, ahead_days: int = 8) -> list:
        """The times this window happens from yesterday (one may still be running, or run past
        midnight) to a week ahead; a dated window's one time whenever it is."""
        today = self.wall(now).date()
        if window.repeat == ONCE:
            try:
                days = [date.fromisoformat(window.date)]
            except ValueError:
                days = []
        else:
            days = [today + timedelta(days=k) for k in range(-1, ahead_days + 1)]
        out = []
        for day in days:
            if window.on_day(day):
                start = self.stamp(datetime(day.year, day.month, day.day) + timedelta(minutes=window.start))
                out.append(Occurrence(window, start, start + window.minutes * 60))
        return out

    def on(self, now: float) -> list:
        """Every window that is on at that moment, the one that began last first."""
        found = [o for w in self.windows for o in self.occurrences(w, now) if o.start <= now < o.end]
        return sorted(found, key=lambda o: -o.start)

    def current(self, now: float) -> Occurrence | None:
        found = self.on(now)
        return found[0] if found else None

    def next(self, now: float) -> Occurrence | None:
        """The next window to begin after that moment (None: nothing in the week ahead, and no
        dated window still to come)."""
        coming = [o for w in self.windows for o in self.occurrences(w, now) if o.start > now]
        return min(coming, key=lambda o: o.start) if coming else None

    def span_text(self, occ: Occurrence) -> str:
        """"07:30 to 08:30 LOCAL"."""
        a, b = self.wall(occ.start), self.wall(occ.end)
        return f"{a:%H:%M} to {b:%H:%M} {self.clock_name()}"

    # ---- the plan as a table ----------------------------------------------------------------------------
    def table(self, now: float, station: str = "") -> str:
        """The whole plan as text, a table in the spirit of an ICS-205: for each window its four
        steps with frequency, mode and remarks."""
        made = datetime.fromtimestamp(now, timezone.utc)
        zone = "UTC" if self.clock == UTC else "LOCAL time (this computer's clock)"
        head = ["COMMUNICATIONS PLAN (PACE)" + (f"   STATION {station}" if station else ""),
                f"Window times are {zone}. Prepared {made:%Y-%m-%d %H:%M} UTC.",
                "P = PRIMARY, A = ALTERNATE, C = CONTINGENCY, E = EMERGENCY: try them in that order.", ""]
        cols = f"  {'STEP':<15}{'FREQUENCY MHz':<15}{'MODE':<9}REMARKS"
        rule = "-" * 78
        out = head
        if not self.windows:
            out.append("No windows in the plan yet.")
        for w in self.windows:
            move = f", {w.step_min} MIN A STEP" if w.step_min else ""
            out += [rule, f"{w.name or 'WINDOW'}:  {w.when_text()} {self.clock_name()}, {w.minutes} MIN{move}", cols]
            for s in STEPS:
                ln = w.lines[s]
                freq = freq_text(ln.freq) if ln.freq else "-"
                out.append(f"  {LETTERS[s] + ' ' + NAMES[s]:<15}{freq:<15}{(ln.mode or '-') if ln.freq else '-':<9}"
                           f"{ln.note.strip()}".rstrip())
        out.append(rule)
        return "\n".join(out) + "\n"

    def export(self, path: Path | str, now: float, station: str = "") -> Path:
        """Write the table to a file (the folder is made if need be). OSError if it cannot be."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.table(now, station), encoding="utf-8")
        return path


# ---- reminders ---------------------------------------------------------------------------------------------
def _minutes_word(n: int) -> str:
    return f"{n} minute" + ("" if n == 1 else "s")


class Reminders:
    """Which reminders are due, each given once: a few minutes before a window, at its start, and
    when the minutes of a step are up. Ask `due()` every second or so. One whose moment went by
    more than GRACE_S ago (the program was not running, or the window was only just added) is
    not given late."""

    def __init__(self, plan: Plan):
        self.plan = plan
        self._said: dict = {}            # (window, start, kind, step number) -> when its moment was

    def _once(self, key: tuple, moment: float) -> bool:
        if key in self._said:
            return False
        self._said[key] = moment
        return True

    def due(self, now: float, remind_min: float = 5) -> list:
        """What there is to say at this moment (usually nothing). "soon": a window starts within
        `remind_min` minutes (0 = no such warning). "start": one starts now. "step": the minutes of
        a step are up and the next one is due."""
        self._said = {k: t for k, t in self._said.items() if now - t < KEEP_S}
        plan, out = self.plan, []
        warn = max(0.0, float(remind_min or 0)) * 60
        for w in plan.windows:
            filled = w.filled()
            first = filled[0] if filled else ""
            line = f" {NAMES[first]}: {w.lines[first].text()}." if first else ""
            name = w.name or "A window"
            for o in plan.occurrences(w, now):
                if o.start - warn <= now < o.start:
                    if self._once((w.uid, o.start, "soon", 0), o.start):
                        left = max(1, math.ceil((o.start - now) / 60))
                        out.append(Reminder("soon", o, first, f"COMM PLAN: {name} starts in {_minutes_word(left)} "
                                            f"({plan.wall(o.start):%H:%M} {plan.clock_name()}).{line}"))
                elif o.start <= now < o.end:
                    if now < o.start + GRACE_S and self._once((w.uid, o.start, "start", 0), o.start):
                        out.append(Reminder("start", o, first, f"COMM PLAN: {name} starts now.{line}"))
                    k = o.step_number(now)
                    moment = o.start + k * w.step_min * 60
                    late = now - moment >= GRACE_S
                    if 1 <= k < len(filled) and not late and self._once((w.uid, o.start, "step", k), moment):
                        was, to = filled[k - 1], filled[k]
                        out.append(Reminder("step", o, to, f"COMM PLAN: {name}: the {_minutes_word(w.step_min)} for "
                                            f"{NAMES[was]} are up. If you are not through, go to {NAMES[to]}: "
                                            f"{w.lines[to].text()}."))
        return out
