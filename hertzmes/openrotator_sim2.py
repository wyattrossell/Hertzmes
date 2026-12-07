"""A pretend Open Rotator V2 controller (firmware 2.x, the carrier board with MT6701 encoders,
GPS, IMU and battery monitor), for tests and for trying the screens with no hardware.

It is the V1 pretend controller with the V2 firmware's settings, its `$TLM` telemetry line and
its other new commands, plus `SimTlmServer`, a stand-in for the controller's telemetry port
(4534). The motion model is the V1 one: what the V2 firmware does differently when an encoder
is missing (it runs that axis on its step count instead of stopping) is NOT modelled here.

The words and the keys are held to firmware/OpenRotatorV2/OpenRotatorV2.ino by
tests/test_rotator_v2.py."""

from __future__ import annotations

import json
import socket
import threading
import time

from .openrotator_sim import SimController

V2_VERSION = "2.0.0"
WHOLE = {"az_mdir", "el_mdir", "az_edir", "el_edir", "cal", "enc_check", "batt_sign", "hdg_dir", "gps_baud",
         "led_bright", "led_idle", "led_client", "led_low", "led_fault"}


class SimControllerV2(SimController):
    AZ_SPEED, EL_SPEED = 10.0, 15.0
    BATT_MIN = 12.8                          # batt_cut
    _ATTR = {"az_vmax": "AZ_SPEED", "el_vmax": "EL_SPEED", "az_min": "AZ_MIN", "az_max": "AZ_MAX",
             "el_min": "EL_MIN", "el_max": "EL_MAX", "timeout_s": "WATCHDOG_S", "batt_cut": "BATT_MIN", "cal": "cal"}
    _ORDER = ("az_spd", "el_spd", "az_mdir", "el_mdir", "az_edir", "el_edir", "az_zero", "el_zero", "az_vmax",
              "el_vmax", "az_min", "az_max", "el_min", "el_max", "accel", "jog_v", "stall_deg", "timeout_s",
              "cal", "enc_check", "batt_warn", "batt_cut", "batt_hyst", "batt_full", "batt_empty", "batt_sign",
              "batt_mohm", "shunt_mohm", "hdg_off", "hdg_dir", "gps_baud", "led_bright", "led_idle", "led_client",
              "led_low", "led_fault")
    _DEFAULT = {"az_spd": 124.44, "el_spd": 22.2222, "az_mdir": 1.0, "el_mdir": 1.0, "az_edir": 1.0, "el_edir": 1.0,
                "az_zero": 0.0, "el_zero": 0.0, "az_vmax": 10.0, "el_vmax": 15.0, "az_min": -180.0, "az_max": 540.0,
                "el_min": 0.0, "el_max": 90.0, "accel": 60.0, "jog_v": 6.0, "stall_deg": 4.0, "timeout_s": 5.0,
                "cal": 0.0, "enc_check": 1.0, "batt_warn": 13.6, "batt_cut": 12.8, "batt_hyst": 0.3,
                "batt_full": 16.8, "batt_empty": 12.8, "batt_sign": 1.0, "batt_mohm": 0.0, "shunt_mohm": 10.0,
                "hdg_off": 0.0, "hdg_dir": -1.0, "gps_baud": 9600.0, "led_bright": 40.0, "led_idle": float(0x00FF00),
                "led_client": float(0x0000FF), "led_low": float(0xFF8000), "led_fault": float(0xFF0000)}

    def __init__(self, version: str | None = None, clock=time.monotonic):
        super().__init__(version or V2_VERSION, clock)
        for name, value in self._DEFAULT.items():
            if name not in self._ATTR:
                self.p[name] = value
        self.mech["az_spd"] = 124.44
        self.batt = 15.8
        # the sensors: change these in a test to see the program follow
        self.gps = {"ok": True, "fix": True, "sats": 9, "lat": 37.128900, "lon": -84.083300, "alt": 380.0,
                    "hdop": 0.9, "pps": True}
        self.gps_time = time.time            # what the GPS says the time is
        self.imu = {"ok": True, "hdg": 100.0, "roll": 0.4, "pitch": -0.2, "acc": 3, "accdeg": 2.0}
        self.batt_ok = True
        self.batt_amps = -0.35               # positive = charging
        self.clients = 1
        self.led: int | None = None          # a colour forced with $LED, None = showing the state
        self.started = clock()

    # -- telemetry -------------------------------------------------------------------------
    def faults(self) -> list:
        out = []
        if "az" in self.enc_dead:
            out.append("enc_az")
        if "el" in self.enc_dead:
            out.append("enc_el")
        if not self.imu["ok"]:
            out.append("imu")
        if not self.batt_ok:
            out.append("ina226")
        if not self.gps["ok"]:
            out.append("gps")
        if self.fault in ("STALL_AZ", "STALL_EL"):
            out.append(self.fault.lower())
        if self.batt_ok and self.batt < self.BATT_MIN:
            out.append("batt_cut")
        return out

    def tlm(self) -> dict:
        self.tick() if hasattr(self, "tick") else None
        g, i = self.gps, self.imu
        utc = ""
        if g["ok"] and g["fix"]:
            now = self.gps_time()
            utc = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int((now % 1) * 1000):03d}Z"
        low = self.batt_ok and self.batt < self.p["batt_warn"]
        cut = self.batt_ok and self.batt < self.BATT_MIN
        return {
            "t": "tlm", "fw": self.version, "name": self.name, "up": int(self._clock() - self.started),
            "state": self.state(), "cal": self.cal, "az": round(self.azu % 360.0, 1), "azu": round(self.azu, 1),
            "el": round(self.el, 1), "taz": round(self.tazu, 1), "tel": round(self.tel, 1),
            "enc": {"az": "missing" if "az" in self.enc_dead else "ok",
                    "el": "missing" if "el" in self.enc_dead else "ok",
                    "azd": round((self.azu + self.enc_off["az"]) % 360.0, 1),
                    "eld": round(self.el + self.enc_off["el"], 1)},
            "gps": {"ok": int(g["ok"]), "fix": int(g["ok"] and g["fix"]), "sats": g["sats"], "lat": g["lat"],
                    "lon": g["lon"], "alt": g["alt"], "hdop": g["hdop"], "utc": utc,
                    "pps": int(bool(utc) and g["pps"]), "age": 0.4 if g["fix"] else -1.0},
            "imu": {"ok": int(i["ok"]), "hdg": i["hdg"], "roll": i["roll"], "pitch": i["pitch"], "acc": i["acc"],
                    "accdeg": i["accdeg"]},
            "batt": {"ok": int(self.batt_ok), "v": round(self.batt, 2), "a": round(self.batt_amps, 3),
                     "w": round(self.batt * self.batt_amps, 2), "soc": self.soc(),
                     "chg": int(self.batt_ok and self.batt_amps > 0.05), "low": int(low), "cut": int(cut)},
            "clients": self.clients, "faults": self.faults(), "warn": ["batt_low"] if low else [],
        }

    def soc(self) -> int:
        level = (self.batt - self.p["batt_empty"]) / (self.p["batt_full"] - self.p["batt_empty"])
        return int(round(100 * max(0.0, min(1.0, level))))       # the firmware uses a curve; a line will do here

    def tlm_line(self) -> str:
        return json.dumps(self.tlm(), separators=(",", ":"))

    # -- "$" commands -------------------------------------------------------------------------
    def _show(self, name: str) -> str:
        v = self.get_param(name)
        return f"{name}={int(round(v))}" if name in WHOLE else f"{name}={v:g}"

    def _dollar(self, line: str) -> str:
        word, _, arg = line.partition(" ")
        cmd, arg = word.upper(), arg.strip()
        if cmd == "$TLM":
            return self.tlm_line()
        if cmd == "$GET":
            return "\r\n".join(self._show(name) for name in self.names())
        if cmd == "$SET" and arg:
            reply = super()._dollar(line)
            name = arg.partition(" ")[0]
            return "OK " + self._show(name) if reply.startswith("OK") and name in self.names() else reply
        if cmd == "$ENC":
            parts = ["ENC"]
            for axis, here in (("AZ", self.azu + self.enc_off["az"]), ("EL", self.el + self.enc_off["el"])):
                if axis.lower() in self.enc_dead:
                    parts.append(f"{axis} raw=ERR use=missing")
                else:
                    raw = here % 360.0
                    parts.append(f"{axis} raw={raw:.2f} count={int(raw / 360.0 * 16384)} use=ok")
            return " ".join(parts)
        if cmd == "$GPS":
            g = self.gps
            return (f"GPS ok={int(g['ok'])} bytes=1234 sentences=56 bad=0 fix={int(g['fix'])} quality=1 "
                    f"sats={g['sats']} lat={g['lat']:.6f} lon={g['lon']:.6f} alt={g['alt']:.1f} hdop={g['hdop']:.1f} "
                    f"utc=- pps={int(g['pps'])} pulses=60 baud={int(self.p['gps_baud'])}")
        if cmd == "$IMU":
            i = self.imu
            return (f"IMU ok={int(i['ok'])} addr=4B hdg={i['hdg']:.1f} roll={i['roll']:.1f} pitch={i['pitch']:.1f} "
                    f"acc={i['acc']} accdeg={i['accdeg']:.1f} int=1 starts=1 (hdg is magnetic)")
        if cmd == "$BATT":
            return (f"BATT ok={int(self.batt_ok)} id=5449/2260 v={self.batt:.2f} a={self.batt_amps:.3f} "
                    f"w={self.batt * self.batt_amps:.2f} shunt_uV={self.batt_amps * 10000:.1f} soc={self.soc()} "
                    f"chg={int(self.batt_amps > 0.05)} low={int(self.batt < self.p['batt_warn'])} "
                    f"cut={int(self.batt < self.BATT_MIN)}")
        if cmd == "$SCAN":
            if self._moving():
                return "ERR stop first"
            bus0 = ([] if "az" in self.enc_dead else ["06"]) + (["4B"] if self.imu["ok"] else [])
            bus1 = ([] if "el" in self.enc_dead else ["06"]) + (["40"] if self.batt_ok else [])
            return "\r\n".join([
                "I2C bus0 (SDA 21, SCL 22: expect 06 and 4A or 4B): " + (" ".join(bus0) or "nothing answered"),
                "I2C bus1 (SDA 32, SCL 33: expect 06 and 40): " + (" ".join(bus1) or "nothing answered"),
                self._dollar("$ENC"), self._dollar("$IMU"), self._dollar("$BATT"), self._dollar("$GPS"),
                f"LED shows 00FF00  faults {len(self.faults()):02X}  clients {self.clients}", "OK"])
        if cmd == "$LED" and arg:
            if arg.upper() == "AUTO":
                self.led = None
                return "OK"
            try:
                self.led = int(arg, 16)
            except ValueError:
                return "ERR usage: $LED rrggbb | AUTO"
            return "OK - $LED AUTO gives it back"
        if cmd == "$ETH":
            return "ERR unknown - try $HELP"
        return super()._dollar(line)

    # -- the telemetry port's commands ----------------------------------------------------------
    def tlm_command(self, line: str) -> str:
        try:
            d = json.loads(line)
        except ValueError:
            return '{"t":"ack","ok":0,"err":"not understood"}'
        if "set" in d:
            if not isinstance(d["set"], dict) or not d["set"]:
                return '{"t":"ack","ok":0,"err":"nothing to set"}'
            for name, value in d["set"].items():
                if name not in self.names():
                    return '{"t":"ack","ok":0,"err":"no such setting ($GET lists them)"}'
                reply = self._dollar(f"$SET {name} {float(value):g}")
                if not reply.startswith("OK"):
                    return json.dumps({"t": "ack", "ok": 0, "err": reply[4:]}, separators=(",", ":"))
            return '{"t":"ack","ok":1}'
        if d.get("get") == "settings":
            out = {"t": "settings"}
            for name in self.names():
                v = self.get_param(name)
                out[name] = int(round(v)) if name in WHOLE else v
            return json.dumps(out, separators=(",", ":"))
        if d.get("get") == "tlm":
            return self.tlm_line()
        if d.get("cmd") == "clear":
            self._dollar("$CLEAR")
            return '{"t":"ack","ok":1}'
        return '{"t":"ack","ok":0,"err":"not understood"}'


class SimTlmServer:
    """The V2 controller's telemetry port on 127.0.0.1: a line every `period` seconds to each
    client, and its JSON commands."""

    def __init__(self, controller: SimControllerV2, period: float = 1.0):
        self.c, self.period = controller, period
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port = self._sock.getsockname()[1]
        self.address = f"127.0.0.1:{self.port}"
        self.clients = 0
        self._stop = False
        threading.Thread(target=self._accept, name="openrotator-sim-tlm", daemon=True).start()

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn) -> None:
        self.clients += 1
        buf = b""
        next_line = time.monotonic()
        conn.settimeout(0.05)
        try:
            while not self._stop:
                if time.monotonic() >= next_line:
                    next_line = time.monotonic() + self.period
                    conn.sendall(self.c.tlm_line().encode("ascii") + b"\n")
                try:
                    data = conn.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    return
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        conn.sendall(self.c.tlm_command(line.decode("ascii", "replace")).encode("ascii") + b"\n")
        except OSError:
            return
        finally:
            self.clients -= 1
            try:
                conn.close()
            except OSError:
                pass

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
