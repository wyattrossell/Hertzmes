"""When a moving station should send its position: SmartBeaconing.

A tracker that beacons by the clock alone sends too often while parked and too seldom on
the road, and cuts every corner on the map. SmartBeaconing (Tony Arnerich KD7TA and Steve
Bragg KA9MVA, for the HamHUD; nearly every APRS tracker has it now) sets the time between
beacons by the speed, and sends an extra one when the station has turned a corner:

    below the low speed          one beacon every slow rate
    at or above the high speed   one beacon every fast rate
    in between                   every  fast rate x high speed / speed  (twice as slow at half the speed)
    corner pegging               above the low speed only: a beacon as soon as the course differs from the
                                 course at the last beacon by more than
                                     turn minimum + turn slope / speed
                                 provided the last beacon is at least the turn time old

No Qt, no clock of its own: the caller says what time it is (`time.monotonic()` is best)
and tells it when a beacon really went out.

ALL OF THIS IS FROM MEMORY of the HamHUD description and of how APRS trackers set it up;
no page was read while it was written. In particular:
- the usual settings (slow 1800 s, fast 180 s, low 5 mph, high 60 mph, turn minimum
  30 degrees, turn slope 255, turn time 15 s). Speeds are kept in km/h here: 8 and 96.
- THE TURN SLOPE IS IN DEGREES x MILES AN HOUR, as the HamHUD has it and as the number 255
  is always quoted: the speed is turned into miles an hour before the slope is divided by
  it. At 96 km/h (59.7 mph) a turn of more than 30 + 255 / 59.7 = 34.3 degrees pegs a
  corner; at 16 km/h it takes about 56 degrees. (Some trackers scale their slope by ten or
  give it per km/h: a number copied from one of those must be converted first.)
My own choices:
- between the two speeds the time is never longer than the slow rate. The formula as
  written gives 2160 s just above 8 km/h, longer than standing still;
- the very first call is due at once, and so is a call after the clock has gone backwards;
- a beacon sent without a course (parked, or no fix) leaves no course to compare with:
  the first course seen afterwards is taken as the one to compare with.
"""

from __future__ import annotations

MPH = 1.609344                  # km/h in one mile an hour


def turned(a: float, b: float) -> float:
    """The angle between two courses, 0 to 180 degrees."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


class SmartBeacon:
    """Says when a beacon is due. Ask `due()` as often as there is a new fix (once a second
    is usual), send the beacon when it says True, and call `sent()` once it has gone out."""

    def __init__(self, slow_rate_s: float = 1800, fast_rate_s: float = 180, low_speed_kmh: float = 8,
                 high_speed_kmh: float = 96, turn_min_deg: float = 30, turn_slope: float = 255,
                 turn_time_s: float = 15, plain_s: float = 600):
        if not (0 < fast_rate_s <= slow_rate_s and 0 < low_speed_kmh < high_speed_kmh):
            raise ValueError("the fast rate must not be longer than the slow one, nor the low speed above the high")
        if turn_min_deg < 0 or turn_slope < 0 or turn_time_s < 0 or plain_s <= 0:
            raise ValueError("the turn settings may not be negative and the plain time must be more than nothing")
        self.slow_rate_s, self.fast_rate_s = float(slow_rate_s), float(fast_rate_s)
        self.low_speed_kmh, self.high_speed_kmh = float(low_speed_kmh), float(high_speed_kmh)
        self.turn_min_deg, self.turn_slope = float(turn_min_deg), float(turn_slope)   # degrees; degrees x mph
        self.turn_time_s = float(turn_time_s)
        self.plain_s = float(plain_s)           # the time between beacons when speed or course is not known
        self.why = ""                           # why the last due() said yes: "first", "time", "turn"; else ""
        self._last: float | None = None         # when the last beacon went out
        self._course: float | None = None       # the course at that beacon

    def interval(self, speed_kmh: float | None) -> float:
        """Seconds between beacons at this speed, corners aside. No speed: the plain time."""
        if speed_kmh is None:
            return self.plain_s
        if speed_kmh < self.low_speed_kmh:
            return self.slow_rate_s
        if speed_kmh >= self.high_speed_kmh:
            return self.fast_rate_s
        return min(self.slow_rate_s, self.fast_rate_s * self.high_speed_kmh / speed_kmh)

    def turn_threshold(self, speed_kmh: float) -> float:
        """How many degrees the course must have changed at this speed to peg a corner."""
        return self.turn_min_deg + self.turn_slope / max(speed_kmh / MPH, 1e-6)

    def due(self, now: float, speed_kmh: float | None, course_deg: float | None) -> bool:
        """True when a beacon should be sent now. Without a speed or without a course (no
        GPS fix) it is a plain timer: every `plain_s` seconds."""
        self.why = ""
        if self._last is None or now < self._last:
            self.why = "first"
            return True
        since = now - self._last
        if speed_kmh is None or course_deg is None:
            if since >= self.plain_s:
                self.why = "time"
            return bool(self.why)
        if speed_kmh >= self.low_speed_kmh:
            if self._course is None:
                self._course = course_deg % 360.0
            elif turned(course_deg, self._course) > self.turn_threshold(speed_kmh) and since >= self.turn_time_s:
                self.why = "turn"
                return True
        if since >= self.interval(speed_kmh):
            self.why = "time"
        return bool(self.why)

    def sent(self, now: float, course_deg: float | None = None) -> None:
        """A beacon went out at `now`, on this course (None when it was not known)."""
        self._last = now
        self._course = None if course_deg is None else course_deg % 360.0

    def reset(self) -> None:
        """Forget the last beacon: the next `due()` says yes."""
        self._last = self._course = None
        self.why = ""
