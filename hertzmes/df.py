"""Direction finding with a rotator: turn a directional antenna through a full circle while a
receiver measures one signal, and say which way it was strongest.

No Qt and no hardware here: `Survey` is told the time, where the antenna is and how strong
the signal reads, and answers with the next bearing to turn to."""

from __future__ import annotations

import math


class Survey:
    def __init__(self, step: int = 15, settle_s: float = 1.0, dwell_s: float = 1.5, tolerance: float = 4.0,
                 stuck_s: float = 45.0):
        self.bearings = list(range(0, 360, step))
        self.step, self.settle_s, self.dwell_s = step, settle_s, dwell_s
        self.tolerance, self.stuck_s = tolerance, stuck_s
        self.readings: dict[int, float] = {}     # bearing -> signal strength there, dB
        self.state = "idle"                      # idle | turning | settling | measuring | done | failed
        self.problem = ""
        self._i = 0
        self._since = 0.0
        self._power: list[float] = []

    @property
    def target(self) -> int | None:
        return self.bearings[self._i] if self.state in ("turning", "settling", "measuring") else None

    @property
    def progress(self) -> float:
        return len(self.readings) / len(self.bearings)

    def start(self, now: float, az: float) -> int:
        """Begin. Returns the first bearing to turn to: the one nearest where the antenna is,
        so that the circle is made in one sweep."""
        self.readings, self.problem = {}, ""
        first = min(range(len(self.bearings)), key=lambda k: _apart(self.bearings[k], az))
        self.bearings = self.bearings[first:] + self.bearings[:first]
        self._i, self.state, self._since = 0, "turning", now
        return self.bearings[0]

    def update(self, now: float, az: float, level_db: float) -> int | None:
        """Call a few times a second. Returns a bearing when the antenna should be turned to a
        new one, otherwise None. `state` becomes "done" or "failed" at the end."""
        if self.state == "turning":
            if _apart(az, self.bearings[self._i]) <= self.tolerance:
                self.state, self._since = "settling", now
            elif now - self._since > self.stuck_s:
                self.state = "failed"
                self.problem = f"the rotator did not reach {self.bearings[self._i]}° (it is at {az:.0f}°)"
        elif self.state == "settling":
            if now - self._since >= self.settle_s:
                self.state, self._since, self._power = "measuring", now, []
        elif self.state == "measuring":
            self._power.append(10 ** (level_db / 10))
            if now - self._since >= self.dwell_s:
                self.readings[self.bearings[self._i]] = 10 * math.log10(sum(self._power) / len(self._power))
                self._i += 1
                if self._i >= len(self.bearings):
                    self.state = "done"
                else:
                    self.state, self._since = "turning", now
                    return self.bearings[self._i]
        return None

    def result(self) -> tuple[float, float] | None:
        """(bearing of the strongest signal in degrees, how much stronger it was there than in
        the weakest direction, dB). The bearing is found between the measured points by fitting
        a curve through the strongest one and its neighbours. None if nothing was measured."""
        if len(self.readings) < 3:
            return None
        best = max(self.readings, key=self.readings.get)
        a = self.readings.get((best - self.step) % 360)
        c = self.readings.get((best + self.step) % 360)
        b = self.readings[best]
        shift = 0.0
        if a is not None and c is not None and (a - 2 * b + c) < -1e-9:
            shift = 0.5 * (a - c) / (a - 2 * b + c)
        bearing = (best + max(-0.5, min(0.5, shift)) * self.step) % 360
        return bearing, b - min(self.readings.values())


def _apart(a: float, b: float) -> float:
    """Degrees between two bearings, the short way round."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def describe(bearing: float, contrast_db: float) -> str:
    """What a result means, in words an operator can act on."""
    points = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
    name = points[int((bearing + 22.5) % 360 // 45)]
    if contrast_db < 3.0:
        return (f"No clear direction: the signal was within {contrast_db:.0f} dB all the way round. The antenna "
                "may not be directional on this frequency, or the signal is arriving by reflection.")
    sure = "a clear peak" if contrast_db >= 10 else "a weak peak, so take it as a rough guide"
    return f"Strongest toward {bearing:03.0f}° ({name}), {contrast_db:.0f} dB above the weakest direction: {sure}."


def pattern(readings: dict, step: int) -> dict | None:
    """What a full sweep against one steady signal says about the antenna: where it points
    (`peak`), how wide its main beam is between the two bearings 3 dB down (`beamwidth`), and
    how much weaker it hears from behind (`front_to_back`) and from the sides
    (`front_to_side`, the stronger of the two at right angles), all in dB. None until the
    whole circle has been measured."""
    if len(readings) < 360 // step or len(readings) < 8:
        return None
    best = max(readings, key=readings.get)
    top = readings[best]

    def at(bearing: float) -> float:
        """The reading at any bearing, between the measured ones in a straight line."""
        lo = int(bearing // step) * step % 360
        hi = (lo + step) % 360
        f = (bearing % 360 - lo) / step
        return readings[lo] * (1 - f) + readings[hi] * f

    def edge(direction: int) -> float:
        """Degrees from the peak to where the signal has fallen 3 dB, going one way."""
        for k in range(1, 181):
            if at(best + direction * k) <= top - 3.0:
                a, b = at(best + direction * (k - 1)), at(best + direction * k)
                return k - 1 + (a - (top - 3.0)) / max(1e-9, a - b)
        return 180.0

    width = edge(1) + edge(-1)
    return {"peak": float(best), "beamwidth": min(360.0, width), "front_to_back": top - at(best + 180),
            "front_to_side": top - max(at(best + 90), at(best - 90))}


def describe_pattern(p: dict) -> str:
    if p["beamwidth"] >= 300 or p["front_to_back"] < 3:
        return ("The antenna hears about the same all round on this signal: it is not directional here, or the "
                "signal is arriving by reflection.")
    return (f"The antenna's beam is {p['beamwidth']:.0f}° wide (to 3 dB down), {p['front_to_back']:.0f} dB down off "
            f"the back and {p['front_to_side']:.0f} dB down off the sides.")


def north_correction(present: float, measured: float, true_bearing: float) -> float:
    """The correction to use from now on, given the one in use while a transmitter whose true
    bearing is known was found at `measured` (-180 to 180)."""
    return (present + true_bearing - measured + 180.0) % 360.0 - 180.0
