"""Bench survey of a finished Open Rotator. THIS MOVES BOTH MOTORS, A LOT.

Records everything a later change to the firmware or to Hertzmes needs to be judged
against: the link's timing, both encoders at rest with the drivers off and on, the real
steps per degree and direction of each axis, the encoder against the step count round a
whole turn, backlash and repeatability, how fast each axis can go before it loses steps,
and how it follows a slow tracking target.

    .venv\\Scripts\\python.exe -u devtools\\rotor_survey.py COM7 OUT_FOLDER [phases]
    .venv\\Scripts\\python.exe -u devtools\\rotor_survey.py 192.168.1.50:4533 OUT_FOLDER [phases]

A serial port (USB or Bluetooth) is spoken to in GS-232, an address in rotctld; the
'$' commands are the same on both. Phases (default: all, in this order):

    look     identity, settings, network, link timing                 (no movement)
    rest     both encoders at rest, drivers off then on               (no movement)
    scale    steps per degree and direction of each axis              (moves)
    turn     encoder against step count round a whole turn            (moves)
    repeat   backlash and repeatability                               (moves)
    speed    top speed before steps are lost                          (moves)
    track    a slow moving target, one a second                       (moves)
    timeout  a move with nobody talking must stop by itself           (moves)
    jog      the four jog commands (serial links only)                (moves)

Every '$STAT' answer is written to samples.csv with the time and the phase; what was
found goes to summary.json and is printed. The controller's settings are read at the
start and PUT BACK at the end (--keep leaves the measured steps per degree in place).
It always sends stop on the way out. --el-turn lets elevation go round a whole turn in
'turn' (otherwise it sweeps 0 to 90 from where it stands).
"""
from __future__ import annotations

import csv
import json
import pathlib
import socket
import statistics
import sys
import time

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
FLAGS = {a for a in sys.argv[1:] if a.startswith("--")}
if len(ARGS) < 2:
    raise SystemExit(__doc__)
WHERE, OUT = ARGS[0], pathlib.Path(ARGS[1])
PHASES = ARGS[2:] or ["look", "rest", "scale", "turn", "repeat", "speed", "track", "timeout", "jog"]
OUT.mkdir(parents=True, exist_ok=True)

BOTH = ("az", "el")
# --el-only / --az-only: the other axis has no working encoder. The controller is then
# told to use this one's encoder alone (enc_check 3 or 2) and the other runs on its count.
AXES = ("el",) if "--el-only" in FLAGS else ("az",) if "--az-only" in FLAGS else BOTH
ENC_MODE = 3 if "--el-only" in FLAGS else 2 if "--az-only" in FLAGS else 1
STAT_KEYS = ("STATE", "FAULT", "CAL", "AZ", "AZU", "EL", "TAZ", "TEL", "ENCAZ", "ENCEL", "BATT")


def wrap180(x: float) -> float:
    return (x + 180.0) % 360.0 - 180.0


# ------------------------------------------------------------------ the link
class Link:
    """One line out, lines back. Serial = GS-232, address = rotctld."""

    def __init__(self, where: str):
        self.tcp = ":" in where or where.count(".") == 3
        self.where = where
        self.buf = b""
        self.sent = 0
        if self.tcp:
            host, _, port = where.partition(":")
            self.sock = socket.create_connection((host, int(port or 4533)), timeout=5)
            self.sock.settimeout(0.02)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.end = b"\n"
        else:
            import serial
            self.ser = serial.Serial(where, 9600, timeout=0.02, write_timeout=3)
            self.end = b"\r"
        time.sleep(0.4)
        self.flush()

    def _read(self) -> None:
        try:
            if self.tcp:
                d = self.sock.recv(4096)
            else:
                d = self.ser.read(self.ser.in_waiting or 1)
        except (socket.timeout, TimeoutError, BlockingIOError):
            d = b""
        if d:
            self.buf += d

    def flush(self) -> None:
        """Throw away whatever has arrived and was not asked for."""
        if self.tcp:
            self.sock.settimeout(0.0)
            try:
                while self.sock.recv(4096):
                    pass
            except (BlockingIOError, socket.timeout, TimeoutError):
                pass
            self.sock.settimeout(0.02)
        else:
            self.ser.reset_input_buffer()
        self.buf = b""

    def send(self, cmd: str) -> None:
        data = cmd.encode() + self.end
        self.sent += 1
        if self.tcp:
            self.sock.sendall(data)
        else:
            self.ser.write(data)

    def lines(self, wait: float, first_only: bool = True, quiet: float = 0.6) -> list[str]:
        """Complete lines that arrive within `wait`; with first_only, return at the first."""
        end = time.perf_counter() + wait
        last = time.perf_counter()
        got: list[str] = []
        while time.perf_counter() < end:
            before = len(self.buf)
            self._read()
            if len(self.buf) != before:
                last = time.perf_counter()
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                text = line.decode(errors="replace").strip()
                if text:
                    got.append(text)
            if got and first_only:
                return got
            if got and not first_only and time.perf_counter() - last > quiet:
                return got
        return got

    def ask(self, cmd: str, wait: float = 2.0, many: bool = False) -> str:
        self.flush()
        self.send(cmd)
        return "\n".join(self.lines(wait, first_only=not many))

    def tell(self, cmd: str) -> str:
        """A motion command: GS-232 answers nothing when it agrees, rotctld answers RPRT."""
        self.flush()
        self.send(cmd)
        got = self.lines(1.0 if self.tcp else 0.25)
        return got[0] if got else ""

    def close(self) -> None:
        try:
            (self.sock if self.tcp else self.ser).close()
        except Exception:
            pass


link = Link(WHERE)
T0 = time.perf_counter()
phase = "start"
summary: dict = {"where": WHERE, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "phases": PHASES}
csv_file = open(OUT / "samples.csv", "w", newline="", encoding="utf-8")
rows = csv.writer(csv_file)
rows.writerow(["t", "phase", "note", "rt_ms", *STAT_KEYS])
log_file = open(OUT / "log.txt", "w", encoding="utf-8")
missed = 0
motion_ready = False
last_stat = 0.0


def say(text: str = "") -> None:
    print(text, flush=True)
    log_file.write(text + "\n")
    log_file.flush()


def stat(note: str = "") -> dict:
    """One $STAT, written to the samples file. Numbers are floats; {} when it did not answer."""
    global missed
    global last_stat
    gap = time.perf_counter() - last_stat
    if gap < 0.04:                       # no more than 25 a second, however quick the link
        time.sleep(0.04 - gap)
    t = last_stat = time.perf_counter()
    text = link.ask("$STAT", wait=1.5)
    rt = (time.perf_counter() - t) * 1000.0
    d: dict = {}
    for part in text.split():
        if "=" in part:
            k, v = part.split("=", 1)
            d[k] = v
    if "STATE" not in d or "ENCEL" not in d:
        missed += 1
        rows.writerow([f"{t - T0:.3f}", phase, note + " NO ANSWER: " + text[:60], f"{rt:.0f}"])
        return {}
    for k in ("AZ", "AZU", "EL", "TAZ", "TEL", "ENCAZ", "ENCEL"):
        d[k] = float(d[k])
    d["BATT"] = float(str(d["BATT"]).rstrip("V"))
    d["t"] = t - T0
    d["rt"] = rt
    rows.writerow([f"{t - T0:.3f}", phase, note, f"{rt:.0f}", *[d.get(k, "") for k in STAT_KEYS]])
    return d


def good_stat(note: str = "") -> dict:
    for _ in range(5):
        d = stat(note)
        if d:
            return d
    raise RuntimeError("the controller stopped answering $STAT")


def get_params() -> dict:
    out: dict = {}
    for _ in range(4):
        text = link.ask("$GET", wait=5.0, many=True)
        out = {}
        for line in text.splitlines():
            if "=" in line and not line.startswith("STATE"):
                k, v = line.split("=", 1)
                try:
                    out[k.strip()] = float(v)
                except ValueError:
                    pass
        if "enc_check" in out and "az_spd" in out and len(out) >= 21:
            return out
        time.sleep(0.5)
    return out


def set_param(name: str, value) -> str:
    r = link.ask(f"$SET {name} {value:g}" if isinstance(value, float) else f"$SET {name} {value}", wait=3.0)
    if not r.startswith("OK"):
        say(f"   $SET {name} {value} -> {r!r}")
    if ENC_MODE != 1 and motion_ready and name != "enc_check":
        # with one encoder out of use every $SET forgets the calibration: say again where it is
        d = good_stat("after set")
        link.ask(f"$AZ={d['AZ']:g}", wait=3)
        link.ask(f"$EL={d['EL']:g}", wait=3)
    return r


def stop() -> None:
    link.tell("S")


def clear() -> None:
    link.ask("$CLEAR", wait=3.0)


def goto(az: float | None, el: float | None) -> str:
    """Send a target. Azimuth is the bearing 0..360 (the controller picks the turn)."""
    if link.tcp:
        d = good_stat()
        a = d["AZ"] if az is None else az % 360.0
        e = d["EL"] if el is None else el
        return link.tell(f"P {a:.2f} {e:.2f}")
    if el is None:
        return link.tell(f"M{int(round(az % 360.0)):03d}")
    if az is None:
        az = good_stat()["AZ"]
    return link.tell(f"W{int(round(az % 360.0)):03d} {int(round(el)):03d}")


def run_until_still(note: str, limit: float, keep_alive=None, every: float = 0.0) -> list[dict]:
    """Sample until the controller says it is no longer moving (or a fault). keep_alive is
    called about once a second so the command timeout does not end the move."""
    out = []
    t_end = time.perf_counter() + limit
    t_keep = time.perf_counter() + 1.0
    still = 0
    while time.perf_counter() < t_end:
        d = stat(note)
        if d:
            out.append(d)
            if d["STATE"] != "MOVING":
                still += 1
                if still >= 3 or d["STATE"] == "FAULT":
                    break
            else:
                still = 0
        if keep_alive and time.perf_counter() > t_keep:
            keep_alive()
            t_keep = time.perf_counter() + 1.0
        if every:
            time.sleep(every)
    return out


def rest(note: str, seconds: float) -> list[dict]:
    out = []
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        d = stat(note)
        if d:
            out.append(d)
    return out


def spread(vals: list[float]) -> dict:
    if not vals:
        return {}
    base = vals[0]
    rel = [wrap180(v - base) for v in vals]
    return {"n": len(vals), "first": round(base, 2), "span": round(max(rel) - min(rel), 2),
            "sd": round(statistics.pstdev(rel), 3) if len(rel) > 1 else 0.0,
            "mean_off": round(statistics.fmean(rel), 3)}


def unwrap(vals: list[float]) -> list[float]:
    out, total, prev = [], 0.0, None
    for v in vals:
        if prev is not None:
            total += wrap180(v - prev)
        prev = v
        out.append(total)
    return out


def fit(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Least squares y = a + b x; returns (b, residual rms)."""
    n = len(xs)
    if n < 3:
        return 0.0, 0.0
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, 0.0
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    res = [(y - (a + b * x)) for x, y in zip(xs, ys)]
    return b, (sum(r * r for r in res) / n) ** 0.5


# ------------------------------------------------------------------ phases
def do_look() -> None:
    say("== look: who it is and how the link behaves")
    summary["ver"] = link.ask("$VER")
    summary["net"] = link.ask("$NET", wait=2.5, many=True)
    summary["help"] = link.ask("$HELP", wait=2.5, many=True)
    say("   " + summary["ver"])
    for line in summary["net"].splitlines():
        say("   " + line)
    d = good_stat("first")
    say("   " + " ".join(f"{k}={d[k]}" for k in STAT_KEYS))
    summary["first_stat"] = {k: d[k] for k in STAT_KEYS}
    times = []
    for _ in range(60):
        d = stat("timing")
        if d:
            times.append(d["rt"])
    if times:
        times.sort()
        summary["stat_round_trip_ms"] = {"n": len(times), "min": round(times[0]), "median": round(times[len(times) // 2]),
                                         "p90": round(times[int(len(times) * 0.9)]), "max": round(times[-1]),
                                         "missed": missed}
        say(f"   $STAT round trip: {summary['stat_round_trip_ms']}")
    t = time.perf_counter()
    link.ask("$VER")
    summary["ver_round_trip_ms"] = round((time.perf_counter() - t) * 1000)


def do_rest() -> None:
    say("== rest: the encoders with the drivers off, then on (nothing moves)")
    out = {}
    stop()
    link.ask("$MOTORS OFF")
    time.sleep(0.5)
    s = rest("drivers off", 8)
    out["off"] = {"az": spread([d["ENCAZ"] for d in s]), "el": spread([d["ENCEL"] for d in s]),
                  "faults": sorted({d["FAULT"] for d in s}), "batt": spread([d["BATT"] for d in s])}
    link.ask("$MOTORS ON")
    time.sleep(0.5)
    s = rest("drivers on", 8)
    out["on"] = {"az": spread([d["ENCAZ"] for d in s]), "el": spread([d["ENCEL"] for d in s]),
                 "faults": sorted({d["FAULT"] for d in s}), "batt": spread([d["BATT"] for d in s])}
    summary["rest"] = out
    for k in ("off", "on"):
        say(f"   drivers {k:<3}: az {out[k]['az']}  el {out[k]['el']}  faults {out[k]['faults']}")


def prepare_for_motion(p0: dict) -> None:
    """No battery check, both encoders used, faults cleared, calibrated where it stands."""
    if p0.get("batt_min", 0) != 0:
        set_param("batt_min", 0)
    global motion_ready
    if p0.get("enc_check", 1) != ENC_MODE:
        set_param("enc_check", ENC_MODE)
    motion_ready = True
    link.ask("$MOTORS ON")
    clear()
    time.sleep(1.5)
    d = good_stat("after clear")
    if d["FAULT"] != "NONE":
        raise RuntimeError(f"a fault will not clear: {d['FAULT']} (encoder not reading?)")


def calibrate_here(az: float, el: float) -> None:
    a = link.ask(f"$AZ={az:g}", wait=3)
    b = link.ask(f"$EL={el:g}", wait=3)
    if not (a.startswith("OK") and b.startswith("OK")):
        raise RuntimeError(f"calibration refused: {a!r} / {b!r}")


def do_scale(p: dict) -> dict:
    """Step count against encoder on a long move each way, stall detection out of the way."""
    say("== scale: steps per degree and direction of each axis")
    found = {}
    set_param("stall_deg", 400)
    for name in AXES:
        i = BOTH.index(name)
        spd = p[f"{name}_spd"]
        res = {"spd_before": spd}
        # A wide travel for the test, slow, and "here" declared as the middle of it.
        set_param("az_min", -3420); set_param("az_max", 3780)   # middle = 180, where "here" is declared
        set_param("el_min", -3600); set_param("el_max", 3600)
        set_param(f"{name}_vmax", 20)
        calibrate_here(180, 0)
        legs = []
        for direction in (+1, -1):
            d0 = good_stat(f"{name} leg start")
            enc0 = d0["ENCAZ" if i == 0 else "ENCEL"]
            pos0 = d0["AZU" if i == 0 else "EL"]
            # Ask for a big move in counts; the true move is smaller if the scale is too low.
            want = pos0 + direction * 150
            cmd = (lambda w=want: goto(w, None)) if i == 0 else (lambda w=want: goto(None, max(0, min(180, w))))
            if i == 1:
                want = max(0, min(180, want))
                if direction < 0 and abs(want - pos0) < 5:
                    continue
            r = cmd()
            if "?" in r or "RPRT -" in r:
                say(f"   {name}: move refused ({r!r}) {good_stat()}")
                break
            s = [d0] + run_until_still(f"{name} scale {direction:+d}", 60, keep_alive=cmd)
            moving = [d for d in s if d["STATE"] in ("MOVING", "IDLE", "TIMEOUT")]
            pos = [d["AZU" if i == 0 else "EL"] for d in moving]
            enc = unwrap([d["ENCAZ" if i == 0 else "ENCEL"] for d in moving])
            # the last sample may be after the controller took the encoder's word: leave the tail out
            keep = [k for k, d in enumerate(moving) if d["STATE"] == "MOVING"]
            if len(keep) >= 4:
                xs = [pos[k] for k in keep]
                ys = [enc[k] for k in keep]
                slope, rms = fit(xs, ys)
            else:
                slope, rms = 0.0, 0.0
            counted = (pos[keep[-1]] - pos[keep[0]]) if keep else 0.0
            turned = (enc[keep[-1]] - enc[keep[0]]) if keep else 0.0
            legs.append({"dir": direction, "samples": len(keep), "counted_deg": round(counted, 2),
                         "encoder_deg": round(turned, 2), "slope": round(slope, 5), "fit_rms_deg": round(rms, 3),
                         "state_end": s[-1]["STATE"], "fault_end": s[-1]["FAULT"]})
            say(f"   {name} {direction:+d}: counted {counted:+.1f}, encoder {turned:+.1f}, "
                f"encoder per count {slope:+.4f} (fit rms {rms:.2f})")
            if s[-1]["FAULT"] != "NONE":
                clear()
            time.sleep(1.2)       # let it take the encoder's word before the next leg
        res["legs"] = legs
        good = [l for l in legs if l["samples"] >= 4 and abs(l["slope"]) > 0.01 and abs(l["counted_deg"]) > 1]
        if good:
            m = sum(l["slope"] * abs(l["counted_deg"]) for l in good) / sum(abs(l["counted_deg"]) for l in good)
            res["encoder_per_count"] = round(m, 5)
            res["same_direction"] = m > 0
            res["spd_measured"] = round(spd / abs(m), 3)
            say(f"   {name}: steps per degree should be {res['spd_measured']} (is {spd:g}); "
                f"motor and encoder {'agree' if m > 0 else 'DISAGREE'} on direction")
        found[name] = res
    summary["scale"] = found
    return found


def apply_scale(found: dict, p: dict) -> dict:
    """Put the measured steps per degree in (and turn the encoder round if it disagrees)."""
    new = {}
    for name in AXES:
        r = found.get(name, {})
        if "spd_measured" in r and 5 < r["spd_measured"] < 2000:
            new[f"{name}_spd"] = r["spd_measured"]
            if not r["same_direction"]:
                new[f"{name}_edir"] = -p[f"{name}_edir"]
    for k, v in new.items():
        set_param(k, float(v))
    summary["applied"] = new
    say(f"   applied for the rest of the survey: {new}")
    return new


def normal_motion(az_v: float = 10, el_v: float = 10) -> None:
    set_param("stall_deg", 4)
    set_param("az_vmax", az_v)
    set_param("el_vmax", el_v)
    set_param("az_min", -3420); set_param("az_max", 3780)
    set_param("el_min", -720); set_param("el_max", 720)
    clear()
    time.sleep(1.0)
    calibrate_here(180, 0 if "--el-turn" not in FLAGS else 90)


def move_and_wait(az, el, note: str, limit: float = 90) -> list[dict]:
    cmd = lambda: goto(az, el)
    r = cmd()
    if "?" in r or "RPRT -" in r:
        raise RuntimeError(f"move refused ({r!r}): {good_stat()}")
    return run_until_still(note, limit, keep_alive=cmd)


def settle(note: str, seconds: float = 1.0) -> dict:
    s = rest(note, seconds)
    return s[-1] if s else good_stat(note)


def do_turn() -> None:
    """Stop every 10 degrees round a whole turn, both ways: encoder minus step count."""
    say("== turn: the encoder against the step count, stopping every 10 degrees")
    out = {}
    set_param("stall_deg", 30)           # an off-centre magnet may read several degrees out
    for name in AXES:
        i = BOTH.index(name)
        if i == 0:
            stops = [180 + k * 10 for k in range(0, 37)] + [180 + k * 10 for k in range(35, -1, -1)]
        elif "--el-turn" in FLAGS:
            stops = [90 + k * 10 for k in range(0, 10)] + [90 + k * 10 for k in range(8, -1, -1)]
        else:
            stops = [k * 10 for k in range(0, 10)] + [k * 10 for k in range(8, -1, -1)]
        d = settle(f"{name} turn start")
        enc_key, pos_key = ("ENCAZ", "AZU") if i == 0 else ("ENCEL", "EL")
        table = []
        # At rest for half a second the controller takes the encoder's word and re-bases
        # its count, so the motor's travel is added up here leg by leg: the count just
        # before each move against the count on the first sample after it stops.
        motor = 0.0
        enc_prev, enc_total = d[enc_key], 0.0
        for target in stops:
            before = good_stat(f"{name} before {target}")
            s = move_and_wait(target if i == 0 else None, None if i == 0 else target, f"{name} to {target}")
            last = s[-1] if s else good_stat()
            if last["FAULT"] != "NONE":
                say(f"   {name}: fault {last['FAULT']} going to {target}")
                table.append({"target": target, "fault": last["FAULT"]})
                clear()
                time.sleep(1.0)
                d = good_stat()
                enc_total += wrap180(d[enc_key] - enc_prev)
                enc_prev = d[enc_key]
                motor = enc_total            # the count was lost with the fault: start again from here
                continue
            first_still = next((x for x in s if x["STATE"] != "MOVING"), last)
            motor += first_still[pos_key] - before[pos_key]
            time.sleep(0.25)                 # mechanics settle, still before the re-base
            after = good_stat(f"{name} at {target}")
            enc_total += wrap180(after[enc_key] - enc_prev)
            enc_prev = after[enc_key]
            table.append({"target": target, "motor_deg": round(motor, 2), "encoder_deg": round(enc_total, 2),
                          "encoder": after[enc_key], "leg_counted": round(first_still[pos_key] - before[pos_key], 2),
                          "at_stop": round(wrap180(first_still[enc_key] - first_still[pos_key]), 2),
                          "enc_minus_count": round(enc_total - motor, 2)})
        errs = [t["enc_minus_count"] for t in table if "enc_minus_count" in t]
        out[name] = {"stops": table,
                     "error_span": round(max(errs) - min(errs), 2) if errs else None,
                     "error_sd": round(statistics.pstdev(errs), 3) if len(errs) > 1 else None}
        say(f"   {name}: encoder minus count over the sweep: span {out[name]['error_span']} deg, "
            f"sd {out[name]['error_sd']}; faults {sum(1 for t in table if 'fault' in t)}")
        say("      " + " ".join(f"{t.get('enc_minus_count', 'F')}" for t in table))
    summary["turn"] = out
    set_param("stall_deg", 4)
    clear()
    time.sleep(1.0)


def do_elturn(legs: int = 40, size: int = 10) -> None:
    """Elevation round more than a whole turn and back, a stop every 10 degrees. The
    commands only reach 0 to 180, so the place is declared again whenever the next
    stop would be outside that; the motor's travel is added up leg by leg."""
    say(f"== elturn: elevation {legs} stops of {size} degrees up, then the same down")
    set_param("stall_deg", 45)
    d = settle("elturn start")
    motor, enc_prev, enc_total = 0.0, d["ENCEL"], 0.0
    table = []
    for direction in (+1, -1):
        for k in range(legs):
            before = good_stat("elturn before")
            target = round(before["EL"]) + size * direction
            if target > 170 or target < 5:
                link.ask("$EL=10" if direction > 0 else "$EL=170", wait=3)
                moved = wrap180(before["ENCEL"] - enc_prev)     # anything since the last stop
                before = good_stat("elturn declared again")
                enc_total += moved
                enc_prev = before["ENCEL"]                      # the encoder's zero has just been moved
                target = round(before["EL"]) + size * direction
            s = move_and_wait(None, target, f"elturn {direction:+d} {k}")
            last = s[-1] if s else good_stat()
            if last["FAULT"] != "NONE":
                say(f"   fault {last['FAULT']} on leg {direction:+d} {k}")
                table.append({"dir": direction, "leg": k, "fault": last["FAULT"]})
                clear()
                time.sleep(1.0)
                d = good_stat()
                enc_total += wrap180(d["ENCEL"] - enc_prev)
                enc_prev = d["ENCEL"]
                continue
            first_still = next((x for x in s if x["STATE"] != "MOVING"), last)
            motor += first_still["EL"] - before["EL"]
            time.sleep(0.25)
            after = good_stat("elturn at stop")
            enc_total += wrap180(after["ENCEL"] - enc_prev)
            enc_prev = after["ENCEL"]
            table.append({"dir": direction, "leg": k, "motor_deg": round(motor, 2), "encoder_deg": round(enc_total, 2),
                          "leg_counted": round(first_still["EL"] - before["EL"], 2),
                          "enc_minus_count": round(enc_total - motor, 2)})
    ok = [t for t in table if "motor_deg" in t]
    up = [t for t in ok if t["dir"] > 0]
    out = {"stops": table, "spd_now": get_spd("el")}
    # whole turns of the encoder are exact whatever its error inside a turn: the scale from 36 legs
    if len(up) >= 37:
        a, b = up[0], up[36]
        ratio = (b["encoder_deg"] - a["encoder_deg"]) / (b["motor_deg"] - a["motor_deg"])
        out["encoder_per_count_whole_turn"] = round(ratio, 5)
        out["spd_from_whole_turn"] = round(get_spd("el") / ratio, 3)
    errs = [t["enc_minus_count"] for t in ok]
    out["error_span"] = round(max(errs) - min(errs), 2) if errs else None
    summary["elturn"] = out
    say(f"   whole turn: {out.get('encoder_per_count_whole_turn')} encoder degrees per counted degree; "
        f"steps per degree should be {out.get('spd_from_whole_turn')} (is {out['spd_now']})")
    say("   up:   " + " ".join(f"{t.get('enc_minus_count', 'F')}" for t in table if t["dir"] > 0))
    say("   down: " + " ".join(f"{t.get('enc_minus_count', 'F')}" for t in table if t["dir"] < 0))
    set_param("stall_deg", 4)


def do_count(name: str = "el") -> None:
    """Backlash, top speed and acceleration of one axis ON ITS STEP COUNT ALONE (enc_check 0),
    so that an encoder that is several degrees out round the turn cannot raise a stall or
    re-base the count. The encoder is only read at rest, at the same place each time: if it
    reads the same after a trip out and back, no steps were lost."""
    global ENC_MODE
    i = BOTH.index(name)
    enc_key = "ENCAZ" if i == 0 else "ENCEL"
    read_mode = 2 + i
    say(f"== count: {name} on its step count; the encoder read only at rest")
    was_mode = ENC_MODE
    ENC_MODE = 0
    place = {"az": 180.0, "el": 20.0}

    def declare() -> None:
        link.ask(f"$AZ={place['az']:g}", wait=3)
        link.ask(f"$EL={place['el']:g}", wait=3)

    def read_enc() -> float:
        link.ask(f"$SET enc_check {read_mode}", wait=3)
        time.sleep(0.4)
        vals = [good_stat(f"{name} read at rest")[enc_key] for _ in range(6)]
        link.ask("$SET enc_check 0", wait=3)
        link.ask("$CLEAR", wait=3)
        declare()
        base = vals[0]
        return base + statistics.fmean(wrap180(v - base) for v in vals)

    def go(target: float, note: str) -> float:
        t = time.perf_counter()
        if i == 0:
            move_and_wait(target, None, note)
        else:
            move_and_wait(None, target, note)
        place[name] = target
        return time.perf_counter() - t

    link.ask("$SET enc_check 0", wait=3)
    link.ask("$CLEAR", wait=3)
    declare()
    lo, mid, hi = (place[name], place[name] + 40, place[name] + 80)
    out: dict = {}
    # backlash: the same count reached from below and from above
    set_param(f"{name}_vmax", 10)
    declare()
    up, down = [], []
    for _ in range(4):
        go(lo, "backlash"); go(mid, "backlash from below"); time.sleep(0.4); up.append(read_enc())
        go(hi, "backlash"); go(mid, "backlash from above"); time.sleep(0.4); down.append(read_enc())
    back = statistics.fmean(wrap180(d - up[0]) for d in down) - statistics.fmean(wrap180(u - up[0]) for u in up)
    out["backlash"] = {"from_below": [round(v, 2) for v in up], "from_above": [round(v, 2) for v in down],
                       "backlash_deg": round(back, 2)}
    say(f"   from below {out['backlash']['from_below']}")
    say(f"   from above {out['backlash']['from_above']}")
    say(f"   backlash {back:+.2f} deg (encoder degrees at that place)")
    # speed: out 140 degrees and back; the encoder must read what it read before
    go(hi, "speed start"); go(lo, "speed start")
    spd = get_params()[f"{name}_spd"]
    table = []
    best = 10
    for v in (10, 15, 20, 30, 45, 60, 90, 120):
        if v * spd > 9500:
            table.append({"vmax": v, "skipped": "over the step generator's ceiling"})
            break
        set_param(f"{name}_vmax", 10)
        declare()
        go(lo + 30, "speed settle"); go(lo, "speed settle")        # always arrive from above
        ref = read_enc()
        set_param(f"{name}_vmax", v)
        declare()
        t_out = go(lo + 140, f"speed {v} out")
        time.sleep(0.3)
        t_back = go(lo, f"speed {v} back")
        time.sleep(0.4)
        now = read_enc()
        drift = wrap180(now - ref)
        row = {"vmax": v, "out_s": round(t_out, 2), "back_s": round(t_back, 2), "drift_deg": round(drift, 2)}
        table.append(row)
        say(f"   {v:>3} deg/s: {row}")
        if abs(drift) > 1.0:
            row["lost_steps"] = True
            break
        best = v
    out["speed"] = table
    out["best_vmax"] = best
    # acceleration, at a speed known to be safe
    acc0 = get_params()["accel"]
    atable = []
    for acc in (60, 120, 240, 480):
        set_param(f"{name}_vmax", 10)
        set_param("accel", acc0)
        declare()
        go(lo + 30, "accel settle"); go(lo, "accel settle")
        ref = read_enc()
        set_param(f"{name}_vmax", best)
        set_param("accel", acc)
        declare()
        t_out = go(lo + 140, f"accel {acc} out")
        time.sleep(0.3)
        t_back = go(lo, f"accel {acc} back")
        time.sleep(0.4)
        drift = wrap180(read_enc() - ref)
        row = {"accel": acc, "vmax": best, "out_s": round(t_out, 2), "back_s": round(t_back, 2), "drift_deg": round(drift, 2)}
        atable.append(row)
        say(f"   accel {acc:>3}: {row}")
        if abs(drift) > 1.0:
            row["lost_steps"] = True
            break
    out["accel"] = atable
    set_param("accel", acc0)
    set_param(f"{name}_vmax", 10)
    summary[f"count_{name}"] = out
    ENC_MODE = was_mode
    link.ask(f"$SET enc_check {was_mode}", wait=3)
    link.ask("$CLEAR", wait=3)


def do_repeat() -> None:
    """Come to one place from each side, five times: where the encoder says it ended."""
    say("== repeat: backlash and repeatability")
    out = {}
    for name in AXES:
        i = BOTH.index(name)
        enc_key = "ENCAZ" if i == 0 else "ENCEL"
        base = good_stat()["AZU" if i == 0 else "EL"]
        if i == 0:
            here, lo, hi = base + 40, base + 10, base + 70
        else:
            here, lo, hi = 40, 10, 70
        up, down = [], []
        for _ in range(5):
            for start, bucket in ((lo, up), (hi, down)):
                move_and_wait(start if i == 0 else None, None if i == 0 else start, f"{name} repeat away")
                time.sleep(0.3)
                s = move_and_wait(here if i == 0 else None, None if i == 0 else here, f"{name} repeat back")
                d = settle(f"{name} repeat settled", 1.5)
                if d.get("FAULT", "NONE") != "NONE":
                    clear()
                    time.sleep(1)
                    continue
                bucket.append(d[enc_key])
        ru, rd = spread(up), spread(down)
        back = round(wrap180(statistics.fmean([wrap180(v - up[0]) for v in down]) -
                             statistics.fmean([wrap180(v - up[0]) for v in up])), 2) if up and down else None
        out[name] = {"from_below": ru, "from_above": rd, "from_below_vals": up, "from_above_vals": down,
                     "backlash_deg": back}
        say(f"   {name}: from below {up}\n   {name}: from above {down}\n   {name}: backlash {back} deg")
    summary["repeat"] = out


def do_speed(p: dict) -> None:
    """Raise the top speed until the encoder says steps were lost."""
    say("== speed: how fast before it loses steps")
    out = {}
    for name in AXES:
        i = BOTH.index(name)
        enc_key, pos_key = ("ENCAZ", "AZU") if i == 0 else ("ENCEL", "EL")
        table = []
        for v in (5, 10, 15, 20, 30, 45, 60, 90):
            spd = get_spd(name)
            if v * spd > 9500:           # the step generator's ceiling is 10,000 a second
                table.append({"vmax": v, "skipped": "over the step generator's ceiling"})
                break
            set_param(f"{name}_vmax", v)
            base = good_stat()[pos_key]
            ok = True
            row = {"vmax": v}
            for k, delta in enumerate((+90, -90)):
                if i == 1 and "--el-turn" not in FLAGS:
                    target = 80 if k == 0 else 0
                else:
                    target = base + (delta if k == 0 else 0)
                t = time.perf_counter()
                s = move_and_wait(target if i == 0 else None, None if i == 0 else target, f"{name} v{v}")
                took = time.perf_counter() - t
                last = s[-1] if s else good_stat()
                moving = [x for x in s if x["STATE"] == "MOVING"]
                worst = max((abs(wrap180(x[enc_key] - x[pos_key])) for x in moving), default=0.0)
                peak = 0.0
                for a, b in zip(moving, moving[1:]):
                    dt = b["t"] - a["t"]
                    if dt > 0.05:
                        peak = max(peak, abs(wrap180(b[enc_key] - a[enc_key])) / dt)
                row[f"leg{k}"] = {"s": round(took, 2), "worst_lag_deg": round(worst, 2),
                                  "peak_enc_deg_s": round(peak, 1), "fault": last["FAULT"]}
                if last["FAULT"] != "NONE":
                    ok = False
                    clear()
                    time.sleep(1.5)
                    break
                time.sleep(0.8)
            table.append(row)
            say(f"   {name} {v:>3} deg/s: " + "  ".join(f"{k}={row[k]}" for k in row if k != "vmax"))
            if not ok:
                break
        out[name] = table
        set_param(f"{name}_vmax", 10)
    summary["speed"] = out


_spd_cache: dict = {}


def get_spd(name: str) -> float:
    if name not in _spd_cache:
        _spd_cache.update({k: v for k, v in get_params().items() if k.endswith("_spd")})
    return _spd_cache[f"{name}_spd"]


def do_track() -> None:
    """A target that creeps, one a second, as the SAT page sends it: how well the encoder follows."""
    say("== track: a creeping target, one a second for a minute")
    base = good_stat()
    az0, el0 = base["AZU"], (base["EL"] if "--el-turn" in FLAGS else 10.0)
    move_and_wait(az0, el0, "track start")
    errs_az, errs_el, rts = [], [], []
    t_start = time.perf_counter()
    for k in range(60):
        az = az0 + 0.5 * k             # half a degree a second
        el = el0 + 0.3 * k
        r = goto(az, el)
        end = t_start + k + 1
        while time.perf_counter() < end:
            d = stat("tracking")
            if d:
                errs_az.append(wrap180(d["ENCAZ"] - (az % 360)))
                errs_el.append(d["ENCEL"] - el)
                rts.append(d["rt"])
                if d["FAULT"] != "NONE":
                    say(f"   fault while tracking: {d['FAULT']} at step {k}")
                    clear()
                    summary["track"] = {"fault": d["FAULT"], "at": k}
                    return
            time.sleep(0.1)
    summary["track"] = {
        "note": "encoder minus the WHOLE-DEGREE target on a serial link (GS-232 has no decimals)",
        "az_err": {"mean": round(statistics.fmean(errs_az), 2), "sd": round(statistics.pstdev(errs_az), 2),
                   "min": round(min(errs_az), 2), "max": round(max(errs_az), 2)},
        "el_err": {"mean": round(statistics.fmean(errs_el), 2), "sd": round(statistics.pstdev(errs_el), 2),
                   "min": round(min(errs_el), 2), "max": round(max(errs_el), 2)},
    }
    say(f"   az error {summary['track']['az_err']}\n   el error {summary['track']['el_err']}")


def do_timeout() -> None:
    """Start a long move and say nothing: it must stop by itself after timeout_s."""
    say("== timeout: a move with nobody talking must stop by itself")
    p = get_params()
    set_param("az_vmax", 5)
    a = good_stat("timeout start")
    goto(a["AZU"] + 170, None)
    t = time.perf_counter()
    time.sleep(p.get("timeout_s", 5) + 2.5)       # nothing is sent: any line would feed the timeout
    b = good_stat("timeout after silence")
    time.sleep(0.6)
    c = good_stat("timeout after silence 2")
    summary["timeout"] = {"timeout_s": p.get("timeout_s"), "silent_s": round(b["t"] - a["t"], 1),
                          "state": b["STATE"], "moved_deg": round(b["AZU"] - a["AZU"], 1),
                          "still_moving_after": abs(c["AZU"] - b["AZU"]) > 0.2}
    say(f"   {summary['timeout']}")
    stop()
    set_param("az_vmax", 10)


def do_jog() -> None:
    """The four jog commands, two seconds each (serial links only)."""
    say("== jog: R L U D for two seconds each")
    if link.tcp:
        summary["jog"] = "not on a network link: rotctld has no jog command"
        say("   " + summary["jog"])
        return
    out = {}
    for cmd, key, enc in (("R", "AZU", "ENCAZ"), ("L", "AZU", "ENCAZ"), ("U", "EL", "ENCEL"), ("D", "EL", "ENCEL")):
        a = good_stat(f"jog {cmd} start")
        r = link.tell(cmd)
        s = rest(f"jog {cmd}", 2.0)
        stop()
        time.sleep(0.3)
        b = good_stat(f"jog {cmd} end")
        out[cmd] = {"answer": r, "counted": round(b[key] - a[key], 2), "encoder": round(wrap180(b[enc] - a[enc]), 2),
                    "state_during": sorted({d["STATE"] for d in s}), "fault": b["FAULT"]}
        say(f"   {cmd}: {out[cmd]}")
        if b["FAULT"] != "NONE":
            clear()
        time.sleep(0.8)
    summary["jog"] = out


# ------------------------------------------------------------------ run
RESTORE = ("az_spd", "el_spd", "az_mdir", "el_mdir", "az_edir", "el_edir", "az_vmax", "el_vmax",
           "az_min", "az_max", "el_min", "el_max", "accel", "jog_v", "stall_deg", "timeout_s",
           "batt_min", "enc_check", "az_zero", "el_zero", "cal")
p0: dict = {}
applied: dict = {}
try:
    p0 = get_params()
    if "az_spd" not in p0:
        raise SystemExit(f"the controller did not answer $GET on {WHERE}: {p0}")
    summary["settings_found"] = p0
    (OUT / "settings_found.json").write_text(json.dumps(p0, indent=1), encoding="utf-8")
    say(f"Settings as found: {p0}")
    moving_phases = [x for x in PHASES if x not in ("look", "rest")]
    for phase in PHASES:
        if phase == "look":
            do_look()
        elif phase == "rest":
            do_rest()
        else:
            if phase == moving_phases[0]:
                prepare_for_motion(p0)
            if phase == "scale":
                found = do_scale(get_params())
                applied = apply_scale(found, p0)
                _spd_cache.clear()
                normal_motion()
            else:
                if phase == moving_phases[0]:
                    normal_motion()
                if phase == "turn":
                    do_turn()
                elif phase == "elturn":
                    do_elturn()
                elif phase == "count":
                    for name in AXES:
                        do_count(name)
                elif phase == "repeat":
                    do_repeat()
                elif phase == "speed":
                    do_speed(p0)
                elif phase == "track":
                    do_track()
                elif phase == "timeout":
                    do_timeout()
                elif phase == "jog":
                    do_jog()
        summary["missed_answers"] = missed
        (OUT / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
except KeyboardInterrupt:
    say("stopped by hand")
    summary["ended"] = "stopped by hand"
except Exception as e:                          # noqa: BLE001
    say(f"STOPPED: {type(e).__name__}: {e}")
    summary["ended"] = f"{type(e).__name__}: {e}"
finally:
    phase = "end"
    motion_ready = False
    try:
        stop()
        time.sleep(1.0)
        if p0:
            keep = set(applied) if "--keep" in FLAGS else set()
            now = get_params()
            for k in RESTORE:
                if k in keep or k not in p0:
                    continue
                if k in now and abs(now[k] - p0[k]) < 1e-4 and k not in ("az_zero", "el_zero", "cal"):
                    continue
                set_param(k, float(p0[k]))
            summary["settings_left"] = get_params()
            say(f"Settings left: {summary['settings_left']}")
        d = stat("final")
        summary["final_stat"] = {k: d.get(k) for k in STAT_KEYS} if d else None
        say(f"Final: {summary['final_stat']}")
    except Exception as e:                      # noqa: BLE001
        say(f"could not put the settings back: {e}")
        summary["restore_failed"] = str(e)
    summary["missed_answers"] = missed
    summary["commands_sent"] = link.sent
    summary["seconds"] = round(time.perf_counter() - T0, 1)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    csv_file.close()
    log_file.close()
    link.close()
