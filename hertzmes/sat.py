"""Satellite tracking: SGP4 propagation, look angles, Doppler and pass prediction."""

from __future__ import annotations

import math
import re
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sgp4.api import Satrec, jday

from . import config, timesync

TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle"
# weather satellites as well: the Meteor-M satellites send pictures an SDR can receive
TLE_URLS = (TLE_URL, "https://celestrak.org/NORAD/elements/gp.php?GROUP=weather&FORMAT=tle")
C_KM_S = 299_792.458
_A = 6378.137                       # WGS-84 equatorial radius, km
_E2 = 6.69437999014e-3

FM, LINEAR, DOWNLINK = "FM", "LINEAR", "DOWNLINK"


@dataclass(frozen=True)
class Transponder:
    """One way of using a satellite. Frequencies are the satellite's own (no Doppler), in Hz;
    for a linear transponder they are the middle of its passband."""
    names: tuple            # how element sets name the satellite (whole words, any one of them)
    label: str              # shown to the operator
    kind: str               # FM (a repeater with an offset), LINEAR, or DOWNLINK (receive only)
    down: int
    up: int = 0             # 0 = nothing to transmit to
    mode: str = "FM"        # receive mode
    up_mode: str = ""       # transmit mode where it differs (an inverting transponder)
    tone: float = 0.0       # CTCSS tone the uplink needs, Hz
    arm_tone: float = 0.0   # CTCSS tone that switches the satellite on first
    invert: bool = False    # tuning up on the downlink means tuning down on the uplink
    width: int = 0          # passband width, Hz
    note: str = ""
    picture: str = ""       # "lrpt": a digital picture downlink, recorded during the pass and decoded after it

    @property
    def tx_mode(self) -> str:
        return self.up_mode or self.mode

    def describe(self) -> str:
        """Everything about it that is not a frequency, for the operator."""
        bits = []
        if self.tone:
            bits.append(f"Uplink tone {self.tone:g} Hz.")
        if self.arm_tone:
            bits.append(f"Switch it on first with {self.arm_tone:g} Hz for two seconds.")
        if self.kind == LINEAR:
            bits.append(f"Passband {self.width / 1000:g} kHz, "
                        f"{'inverting' if self.invert else 'not inverting'}: "
                        f"transmit {self.tx_mode}, receive {self.mode}.")
        if self.note:
            bits.append(self.note)
        return " ".join(bits)


def _fm(names, down, up, tone=0.0, arm=0.0, note="", label="FM REPEATER"):
    return Transponder(tuple(names), label, FM, int(round(down * 1e6)), int(round(up * 1e6)), "FM",
                       tone=tone, arm_tone=arm, note=note)


def _lin(names, label, up_lo, up_hi, down_lo, down_hi, invert, note=""):
    return Transponder(tuple(names), label, LINEAR, int(round((down_lo + down_hi) * 5e5)),
                       int(round((up_lo + up_hi) * 5e5)), "USB", "LSB" if invert else "USB",
                       invert=invert, width=int(round((down_hi - down_lo) * 1e6)), note=note)


# AMSAT's FM and linear satellite frequency summaries (amsat.org), as they stood on
# 15 November 2026 and 31 October 2026. The two ISS downlinks at the end are ARISS's
# long-standing ones and are not on those pages.
TRANSPONDERS: tuple = (
    _fm(("ISS",), 437.800, 145.990, 67.0, note="Crew schedules decide whether the repeater is on."),
    _fm(("SO-50", "SAUDISAT 1C", "SAUDISAT-1C"), 436.795, 145.850, 67.0, 74.4,
        note="A ten-minute timer: if nothing is heard, arm it again."),
    _fm(("AO-91", "RADFXSAT", "FOX-1B"), 145.960, 435.250,
        note="Not while the satellite is in the Earth's shadow (its battery is failing)."),
    _fm(("AO-123", "ASRTU-1"), 435.400, 145.850, 67.0),
    _fm(("PO-101", "DIWATA-2", "DIWATA-2B"), 145.900, 437.500, 141.3,
        note="Switched on by schedule; reported to be failing."),
    _fm(("IO-86", "LAPAN-A2"), 435.880, 145.880, 88.5,
        note="Only reachable within about 30 degrees of the equator; switched on by schedule."),
    _fm(("CAS-3H", "LILACSAT-2", "LILACSAT 2"), 437.200, 144.350,
        note="No set schedule: when the repeater is off a telemetry beacon is heard instead."),
    _fm(("RS95S", "QMR-KWT-2"), 436.950, 145.920, 67.0, note="On during testing; also sends SSTV pictures."),
    _fm(("SO-131", "UNNE-1B"), 436.888, 145.925, note="Telemetry bursts interrupt the downlink."),
    _fm(("SO-132", "HADES-L"), 436.665, 29.472, note="The uplink is on 10 m."),
    _fm(("TEVEL2", "TEVEL2-1", "TEVEL2-2", "TEVEL2-3", "TEVEL2-4", "TEVEL2-5", "TEVEL2-6", "TEVEL2-7",
         "TEVEL2-8", "TEVEL2-9"), 436.400, 145.970, note="Their owner says the repeaters are not reliable."),
    _lin(("RS-44", "DOSAAF-85"), "LINEAR V/U", 145.935, 145.995, 435.610, 435.670, True,
         "CW beacon 435.605 MHz."),
    _lin(("AO-7", "OSCAR 7"), "LINEAR MODE B", 432.125, 432.175, 145.925, 145.975, True,
         "Only in sunlight; the satellite changes mode by itself. Beacon 29.502 MHz."),
    _lin(("AO-7", "OSCAR 7"), "LINEAR MODE A (10 m)", 145.850, 145.950, 29.400, 29.500, False,
         "Only in sunlight. The downlink is on 10 m: an HF radio can hear it."),
    _lin(("AO-73", "FUNCUBE-1"), "LINEAR U/V", 435.130, 435.150, 145.950, 145.970, True,
         "Telemetry on 145.935 MHz."),
    _lin(("FO-29", "JAS-2", "JAS 2"), "LINEAR V/U", 145.900, 146.000, 435.800, 435.900, True,
         "Switched on by schedule. CW beacon 435.795 MHz."),
    _lin(("JO-97", "JY1SAT"), "LINEAR U/V", 435.100, 435.120, 145.855, 145.875, True),
    _lin(("TO-108", "CAS-6"), "LINEAR U/V", 435.270, 435.290, 145.915, 145.935, True,
         "Reported to cut in and out every few seconds. CW beacon 145.910 MHz."),
    Transponder(("METEOR-M2 3", "METEOR-M2-3", "METEOR-M 2-3", "METEOR M2-3", "METEOR-M2 4", "METEOR-M2-4",
                 "METEOR-M 2-4", "METEOR M2-4"), "WEATHER PICTURES (LRPT)", DOWNLINK, 137_900_000, mode="FM",
                picture="lrpt",
                note="Needs an SDR receiver and an antenna for 137 MHz. AUTO records the pass and makes the "
                     "picture from the recording afterwards. Which satellite is on 137.900 and which on 137.100 "
                     "changes from time to time: check a current list."),
    Transponder(("ISS",), "SSTV PICTURES", DOWNLINK, 145_800_000,
                note="Only during ARISS picture events, in mode PD120. Receive with DIGI > SSTV."),
    Transponder(("ISS",), "PACKET 145.825", FM, 145_825_000, 145_825_000,
                note="1200 baud packet digipeater: same frequency both ways."),
)

_WORD = "A-Z0-9"


def transponders_for(name: str) -> list[Transponder]:
    """Every transponder on file for a satellite, by the name its orbital elements carry."""
    up = name.upper()
    return [t for t in TRANSPONDERS
            if any(re.search(rf"(?<![{_WORD}]){re.escape(n)}(?![{_WORD}])", up) for n in t.names)]


MINE = "MY FREQUENCIES"


def custom(entry: dict | None) -> Transponder | None:
    """The operator's own frequencies for a satellite, as kept in the settings:
    {"down": Hz, "up": Hz (0: receive only), "tone": Hz (0: none), "mode": "FM" | "USB"}."""
    if not entry or not int(entry.get("down") or 0):
        return None
    mode = entry.get("mode") or "FM"
    up = int(entry.get("up") or 0)
    linear = mode != "FM"
    return Transponder(("",), MINE, LINEAR if linear else (FM if up else DOWNLINK), int(entry["down"]), up,
                       "USB" if linear else "FM", "LSB" if linear and entry.get("invert", True) else "",
                       tone=float(entry.get("tone") or 0.0), invert=linear and bool(entry.get("invert", True)),
                       note="Your own frequencies (SAT > the transponder button > MY FREQUENCIES).")


def transponder_for(name: str, label: str = "", mine: dict | None = None) -> Transponder | None:
    """The transponder called `label`, or the satellite's first. `mine` is the operator's own
    entry for this satellite, which comes first."""
    own = custom(mine)
    found = ([own] if own else []) + transponders_for(name)
    return next((t for t in found if t.label == label), found[0] if found else None)


@dataclass
class Tuning:
    """What the radio has to be on for a transponder at one moment."""
    rx: float               # Hz to receive on
    tx: float               # Hz to transmit on (0 = receive only)


def tuning(tp: Transponder, range_rate: float, offset: float = 0.0) -> Tuning:
    """Doppler-corrected frequencies. `range_rate` is km/s, positive when the satellite is
    going away; `offset` moves along a linear transponder's passband (Hz on the downlink).

    The satellite's signal arrives raised while it approaches, so the receiver goes up; the
    transmitter goes down by the same proportion so that it arrives where the satellite listens."""
    k = 1.0 - range_rate / C_KM_S
    up = tp.up + (-offset if tp.invert else offset) if tp.up else 0.0
    return Tuning((tp.down + offset) * k, up / k if up else 0.0)


def dial(hz: float, step: int) -> int:
    """The nearest frequency a radio that tunes in steps can be set to."""
    return int(round(hz / step)) * step


def retune(sent: tuple, rx: int, tx: int, slack: int, may_move_tx: bool = True) -> tuple:
    """What, if anything, to send a computer-tuned radio now, so that it is not sent the same
    thing over and over. `sent` is (receive, transmit) as last given to it (None = never);
    `rx` and `tx` are where it should be; a frequency is sent only when it has moved by
    `slack` Hz or more. Returns (receive to send or None, transmit to send or None, the new
    `sent`)."""
    last_rx, last_tx = sent
    new_rx = rx if last_rx is None or abs(rx - last_rx) >= slack else None
    new_tx = tx if tx and may_move_tx and (last_tx is None or abs(tx - last_tx) >= slack) else None
    return new_rx, new_tx, (last_rx if new_rx is None else new_rx, last_tx if new_tx is None else new_tx)


def compare(want: int, have: int | None, slack: int) -> str:
    """Is the radio where the satellite needs it? "" when nothing is wanted (no uplink, say),
    "unknown" when the radio does not say where it is, "match" when it is within `slack` Hz,
    otherwise "off"."""
    if not want:
        return ""
    if not have:
        return "unknown"
    return "match" if abs(int(have) - int(want)) <= slack else "off"


def off_text(want: int, have: int) -> str:
    """How far the radio is from where it should be, for a caption: "2.5 kHz HIGH"."""
    d = int(have) - int(want)
    size = f"{abs(d) / 1e6:.3f} MHz" if abs(d) >= 1e6 else f"{abs(d) / 1e3:.1f} kHz" if abs(d) >= 1000 else f"{abs(d)} Hz"
    return f"{size} {'HIGH' if d > 0 else 'LOW'}"


HAND_TX_BELOW = 160_000_000       # Hz: FM uplinks under this are left alone on a hand-tuned radio


def hand_tuning(tp: Transponder, range_rate: float, step: int) -> tuple[int, int]:
    """(receive, transmit) for a radio tuned by hand in steps of `step` Hz.

    The receiver follows the Doppler shift to the nearest step. An FM uplink on 2 m is not
    moved at all: it is never more than about 3.5 kHz off, which an FM satellite's receiver
    takes, and leaving it alone is the usual practice (five memories for SO-50, not fifteen).
    An uplink on 70 cm shifts three times as far and is stepped like the receiver."""
    tn = tuning(tp, range_rate)
    if not tn.tx:
        return dial(tn.rx, step), 0
    still = tp.kind == FM and tp.up < HAND_TX_BELOW
    return dial(tn.rx, step), dial(tp.up if still else tn.tx, step)


@dataclass
class DialStep:
    """One line of a tuning plan: from `at`, have the radio on these two frequencies."""
    at: datetime
    rx: int
    tx: int
    el: float


def dial_plan(sat: Satrec, obs: Observer, p: "Pass", tp: Transponder, step: int = 5000,
              every_s: float = 2.0) -> list[DialStep]:
    """For a radio the computer cannot tune: which frequencies to set, and when, to stay as
    close as its tuning step allows through one pass."""
    plan: list[DialStep] = []
    t = p.aos
    while t <= p.los:
        try:
            lk = look(sat, obs, t)
        except ValueError:
            break
        rx, tx = hand_tuning(tp, lk.range_rate, step)
        if not plan or (rx, tx) != (plan[-1].rx, plan[-1].tx):
            plan.append(DialStep(t, rx, tx, lk.el))
        t += timedelta(seconds=every_s)
    return plan


def utcnow() -> datetime:
    """Current UTC from the station clock."""
    return datetime.fromtimestamp(timesync.now(), timezone.utc)


@dataclass
class Observer:
    lat: float
    lon: float
    alt_m: float = 0.0


@dataclass
class Look:
    az: float
    el: float
    range_km: float
    range_rate: float      # km/s, positive = receding

    def doppler(self, freq_hz: float) -> float:
        """Shift to add to a downlink frequency (subtract it from an uplink)."""
        return -freq_hz * self.range_rate / C_KM_S


@dataclass
class Pass:
    aos: datetime
    los: datetime
    tca: datetime
    max_el: float
    aos_az: float
    los_az: float


def parse_tle(text: str) -> dict[str, Satrec]:
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    sats: dict[str, Satrec] = {}
    i = 0
    while i + 1 < len(lines):
        if lines[i].startswith("1 ") and lines[i + 1].startswith("2 "):
            name, l1, l2, i = lines[i][2:7], lines[i], lines[i + 1], i + 2
        elif i + 2 < len(lines) and lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
            name, l1, l2, i = lines[i].strip(), lines[i + 1], lines[i + 2], i + 3
        else:
            i += 1
            continue
        try:
            sats[name] = Satrec.twoline2rv(l1, l2)
        except Exception:
            continue
    return sats


def elements_age_days(sat: Satrec, when: datetime | None = None) -> float:
    """Age of the orbital elements. Predictions drift badly after a couple of weeks."""
    if hasattr(sat, "azel"):            # the Moon or the Sun: nothing to go stale
        return 0.0
    when = (when or utcnow()).astimezone(timezone.utc)
    jd, fr = jday(when.year, when.month, when.day, when.hour, when.minute, when.second)
    return (jd + fr) - (sat.jdsatepoch + sat.jdsatepochF)


def gmst(jd: float, fr: float = 0.0) -> float:
    """Greenwich mean sidereal time in radians (IAU 1982)."""
    t = ((jd - 2451545.0) + fr) / 36525.0
    sec = 67310.54841 + (876600.0 * 3600 + 8640184.812866) * t + 0.093104 * t * t - 6.2e-6 * t ** 3
    return math.radians((sec % 86400.0) / 240.0)


def _observer_ecef(obs: Observer):
    lat, lon = math.radians(obs.lat), math.radians(obs.lon)
    n = _A / math.sqrt(1 - _E2 * math.sin(lat) ** 2)
    h = obs.alt_m / 1000.0
    return ((n + h) * math.cos(lat) * math.cos(lon),
            (n + h) * math.cos(lat) * math.sin(lon),
            (n * (1 - _E2) + h) * math.sin(lat))


def _azel(sat: Satrec, obs: Observer, when: datetime):
    when = when.astimezone(timezone.utc)
    if hasattr(sat, "azel"):            # the Moon or the Sun (moonsun.Body) in place of orbital elements
        return sat.azel(obs, when)
    jd, fr = jday(when.year, when.month, when.day, when.hour, when.minute,
                  when.second + when.microsecond / 1e6)
    err, r, _ = sat.sgp4(jd, fr)
    if err:
        raise ValueError(f"SGP4 error {err} (elements too old?)")
    g = gmst(jd, fr)
    x = math.cos(g) * r[0] + math.sin(g) * r[1]
    y = -math.sin(g) * r[0] + math.cos(g) * r[1]
    ox, oy, oz = _observer_ecef(obs)
    dx, dy, dz = x - ox, y - oy, r[2] - oz
    lat, lon = math.radians(obs.lat), math.radians(obs.lon)
    south = math.sin(lat) * math.cos(lon) * dx + math.sin(lat) * math.sin(lon) * dy - math.cos(lat) * dz
    east = -math.sin(lon) * dx + math.cos(lon) * dy
    up = math.cos(lat) * math.cos(lon) * dx + math.cos(lat) * math.sin(lon) * dy + math.sin(lat) * dz
    rng = math.sqrt(dx * dx + dy * dy + dz * dz)
    return math.degrees(math.atan2(east, -south)) % 360.0, math.degrees(math.asin(up / rng)), rng


def look(sat: Satrec, obs: Observer, when: datetime | None = None) -> Look:
    when = when or utcnow()
    az, el, rng = _azel(sat, obs, when)
    half = timedelta(seconds=0.5)
    rate = _azel(sat, obs, when + half)[2] - _azel(sat, obs, when - half)[2]
    return Look(az, el, rng, rate)


def next_passes(sat: Satrec, obs: Observer, start: datetime | None = None, hours: float = 24,
                min_el: float = 5.0, limit: int = 6) -> list[Pass]:
    """Passes whose peak elevation reaches min_el. AOS/LOS are horizon crossings."""
    start = (start or utcnow()).astimezone(timezone.utc)
    slow = getattr(sat, "pass_step_s", 0)          # the Moon and the Sun cross the sky in hours
    step = timedelta(seconds=slow or 30)

    def el(t):
        return _azel(sat, obs, t)[1]

    def crossing(lo, hi):          # el(lo) and el(hi) straddle the horizon
        rising = el(hi) > 0
        for _ in range(12):
            mid = lo + (hi - lo) / 2
            if (el(mid) > 0) == rising:
                hi = mid
            else:
                lo = mid
        return hi

    passes: list[Pass] = []
    t, end = start, start + timedelta(hours=hours)
    late = end + timedelta(hours=25)               # the Moon or the Sun, up when the search ends, is followed until it sets
    try:
        prev = el(t)
        aos = t if prev > 0 else None
        peak, peak_t = (prev, t) if prev > 0 else (-90.0, t)
        while (t < end or slow and aos is not None and t < late) and len(passes) < limit:
            nxt = t + step
            cur = el(nxt)
            if prev <= 0 < cur:
                aos, peak, peak_t = crossing(t, nxt), cur, nxt
            elif cur > 0 and cur > peak:
                peak, peak_t = cur, nxt
            if prev > 0 >= cur and aos is not None:
                los = crossing(t, nxt)
                if peak >= min_el:
                    passes.append(Pass(aos, los, peak_t, peak, _azel(sat, obs, aos)[0],
                                       _azel(sat, obs, los)[0]))
                aos, peak = None, -90.0
            prev, t = cur, nxt
        if slow and aos is not None and peak >= min_el and len(passes) < limit:
            # still up a day after that (a polar summer): all that can be said is "up until then"
            passes.append(Pass(aos, t, peak_t, peak, _azel(sat, obs, aos)[0], _azel(sat, obs, t)[0]))
    except ValueError:
        pass
    return passes


def tle_cache_path():
    return config.data_dir() / "tle_amateur.txt"


def fetch_tle(url: str | tuple = TLE_URLS, timeout: float = 15) -> str:
    """Download current amateur and weather satellite elements and cache them for offline use."""
    parts = []
    for one in ((url,) if isinstance(url, str) else url):
        req = urllib.request.Request(one, headers={"User-Agent": "Hertzmes"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parts.append(resp.read().decode("ascii", "replace"))
    text = "\n".join(parts)
    if not parse_tle(text):
        raise ValueError("server did not return orbital elements")
    tle_cache_path().write_text(text, encoding="ascii")
    return text


def load_cached_tle() -> dict[str, Satrec]:
    try:
        return parse_tle(tle_cache_path().read_text(encoding="ascii"))
    except OSError:
        return {}
