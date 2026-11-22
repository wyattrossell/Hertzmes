import math
import time
from datetime import datetime, timedelta, timezone

import pytest

from hertzmes import secure
from hertzmes.geo import band_for, grid_to_latlon
from hertzmes.logbook import Logbook
from hertzmes.rotor import Gs232Rotor, RotctldRotor, SimRotor
from hertzmes.sat import Observer, gmst, look, next_passes, parse_tle

from .emulators import EmuTransport


# ---- secure -------------------------------------------------------------------
def test_encrypt_roundtrip_and_armor():
    key = secure.generate_key()
    msg = "MOVE TO RALLY POINT BRAVO AT 0600Z. Ünïcode ok."
    arm = secure.encrypt(key, msg, now=1_800_000_000)
    assert arm.startswith("FDX") and arm == arm.upper() and arm.isalnum()
    # survives lower-casing and line wrapping by a text mode
    mangled = "de n0call " + " \n".join(arm[i:i + 20].lower() for i in range(0, len(arm), 20))
    out = secure.decrypt({"NET": key}, mangled)
    assert (out.text, out.timestamp, out.key_name) == (msg, 1_800_000_000, "NET")
    assert out.stale
    assert secure.encrypt(key, msg) != secure.encrypt(key, msg)      # fresh nonce every time
    assert not secure.decrypt({"NET": key}, secure.encrypt(key, msg)).stale


def test_decrypt_failures():
    key, other = secure.generate_key(), secure.generate_key()
    arm = secure.encrypt(key, "hello")
    with pytest.raises(secure.SecureError, match="no loaded key"):
        secure.decrypt({"X": other}, arm)
    flipped = arm[:-1] + ("A" if arm[-1] != "A" else "B")
    with pytest.raises(secure.SecureError):
        secure.decrypt({"K": key}, arm[:40] + ("B" if arm[40] != "B" else "C") + arm[41:])
    with pytest.raises(secure.SecureError):
        secure.decrypt({"K": key}, flipped[:-8])
    with pytest.raises(secure.SecureError, match="no encrypted block"):
        secure.decrypt({"K": key}, "CQ CQ CQ")


def test_passphrase_key_is_shared():
    a = secure.derive_key("correct horse battery", "alpha net")
    b = secure.derive_key("correct horse battery", " ALPHA NET ")
    assert a == b and len(a) == 32
    assert a != secure.derive_key("correct horse battery", "BRAVO")
    assert secure.key_from_text(secure.key_to_text(a).lower()) == a
    with pytest.raises(secure.SecureError):
        secure.derive_key("short", "x")


def test_auth_sign_verify():
    key = secure.generate_key()
    signed = secure.sign(key, "Net control is W1ABC, QSY 7.200", now=1_800_000_000)
    assert signed.startswith("Net control is W1ABC, QSY 7.200 FDA")
    ok = secure.verify({"NET": key}, signed.upper())         # upper-case-only modes
    assert ok.timestamp == 1_800_000_000 and ok.key_name == "NET"
    with pytest.raises(secure.SecureError, match="AUTH FAILED"):
        secure.verify({"NET": key}, signed.replace("7.200", "7.250"))
    with pytest.raises(secure.SecureError, match="AUTH FAILED"):
        secure.verify({"NET": secure.generate_key()}, signed)


def test_keystore(tmp_path):
    ks = secure.KeyStore(tmp_path / "ks.json")
    assert not ks.exists
    ks.create("master-passphrase")
    key = secure.generate_key()
    ks.add("alpha", key)
    raw = (tmp_path / "ks.json").read_bytes()
    assert key not in raw and secure.b32(key).encode() not in raw
    ks2 = secure.KeyStore(tmp_path / "ks.json")
    with pytest.raises(secure.SecureError, match="wrong passphrase"):
        ks2.unlock("nope-nope-nope")
    assert not ks2.unlocked
    ks2.unlock("master-passphrase")
    assert ks2.keys == {"ALPHA": key}
    ks2.remove("ALPHA")
    ks2.lock()
    assert ks2.keys == {}
    with pytest.raises(secure.SecureError):
        ks2.add("x", key)


# ---- geo / log ------------------------------------------------------------------
def test_geo():
    assert band_for(14_074_000) == "20m" and band_for(146_520_000) == "2m"
    assert band_for(13_000_000) == ""
    lat, lon = grid_to_latlon("FN31pr")
    assert lat == pytest.approx(41.729, abs=0.01) and lon == pytest.approx(-72.708, abs=0.01)
    assert grid_to_latlon("JJ00") == pytest.approx((0.5, 1.0))
    for bad in ("", "ZZ99", "FN3", "FN31zz"):
        with pytest.raises(ValueError):
            grid_to_latlon(bad)


def test_logbook(tmp_path):
    log = Logbook(tmp_path / "log.db")
    log.add("w1aw", 14_074_000, "FT8", "-10", "-12", "fn31", ts=1_700_000_000)
    log.add("K7ABC", 146_520_000, "FM", "59", "57", notes="simplex", ts=1_700_000_100)
    assert [r[2] for r in log.recent()] == ["K7ABC", "W1AW"]
    n = log.export_adif(tmp_path / "out.adi", "n0call", "em12")
    text = (tmp_path / "out.adi").read_text()
    assert n == 2 and text.count("<EOR>") == 2
    assert "<CALL:4>W1AW" in text and "<BAND:3>20M" in text and "<FREQ:9>14.074000" in text
    assert "<QSO_DATE:8>20231114" in text and "<TIME_ON:6>221320" in text
    assert "<STATION_CALLSIGN:6>N0CALL" in text
    log.delete(log.recent()[0][0])
    assert log.count() == 1
    with pytest.raises(ValueError):
        log.add(" ", 1, "CW")


# ---- satellites -------------------------------------------------------------------
ISS = """ISS (ZARYA)
1 25544U 98067A   24001.50000000  .00016717  00000-0  10270-3 0  9009
2 25544  51.6400 208.9163 0006317  69.9862  25.2906 15.49560000 30005
"""


def test_gmst_reference():
    # J2000.0 epoch: GMST = 18h 41m 50.548s
    assert math.degrees(gmst(2451545.0)) == pytest.approx(280.4606, abs=1e-3)


def test_iss_tracking():
    sats = parse_tle(ISS)
    assert list(sats) == ["ISS (ZARYA)"]
    sat = sats["ISS (ZARYA)"]
    obs = Observer(41.7, -72.7, 50)
    t0 = datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc)
    passes = next_passes(sat, obs, t0, hours=24, min_el=5)
    assert 2 <= len(passes) <= 7
    for p in passes:
        assert p.aos < p.tca < p.los
        assert timedelta(minutes=2) < p.los - p.aos < timedelta(minutes=12)
        assert 5 <= p.max_el <= 90
        assert abs(look(sat, obs, p.aos).el) < 0.2 and abs(look(sat, obs, p.los).el) < 0.2
        top = look(sat, obs, p.tca)
        # at closest approach the range is near minimum and slant range fits a ~420 km orbit
        assert 380 < top.range_km < 2500 and abs(top.range_rate) < 1.5
        rising = look(sat, obs, p.aos + timedelta(seconds=20))
        assert -8 < rising.range_rate < -2                      # approaching at AOS
        assert 2500 < rising.doppler(145_800_000) < 3800        # classic 2 m ISS Doppler
    overhead = max(passes, key=lambda p: p.max_el)
    assert look(sat, obs, overhead.tca).range_km < 420 / math.sin(math.radians(overhead.max_el)) + 60


# ---- rotators -----------------------------------------------------------------------
class Gs232Emu:
    baud = 9600

    def __init__(self, elevation=True, style="B"):
        self.az, self.el, self.elevation, self.style, self.cmds = 123, 45, elevation, style, []

    def feed(self, data):
        cmd = data.decode().strip()
        self.cmds.append(cmd)
        if cmd == "C2" and self.elevation:
            return (b"AZ=%03d  EL=%03d\r\n" if self.style == "B" else b"+0%03d+0%03d\r\n") % (self.az, self.el)
        if cmd == "C":
            return (b"AZ=%03d\r\n" if self.style == "B" else b"+0%03d\r\n") % self.az
        if cmd == "C2":
            return b"?>\r\n"
        return b"\r"


@pytest.mark.parametrize("style", ["A", "B"])
def test_gs232(style):
    emu = Gs232Emu(style=style)
    r = Gs232Rotor(lambda: EmuTransport(emu))
    r.open()
    assert r.position() == (123.0, 45.0)
    r.goto(271.4, 30)
    r.goto(5)
    r.stop()
    assert emu.cmds[-3:] == ["W271 030", "M005", "S"]


def test_gs232_azimuth_only():
    emu = Gs232Emu(elevation=False)
    r = Gs232Rotor(lambda: EmuTransport(emu))
    r.open()
    assert r.position() == (123.0, None)
    r.goto(90, 45)
    assert emu.cmds[-1] == "M090"


def test_rotctld():
    class Emu:
        baud = 0
        log = []

        def feed(self, data):
            line = data.decode().strip()
            self.log.append(line)
            return b"181.5\n12.0\n" if line == "p" else b"RPRT 0\n"

    emu = Emu()
    r = RotctldRotor(lambda: EmuTransport(emu))
    r.open()
    assert r.position() == (181.5, 12.0)
    r.goto(370, 20)
    r.stop()
    assert emu.log[-2:] == ["P 10.0 20.0", "S"]


def test_sim_rotor_moves():
    r = SimRotor()
    r.goto(3, 2)
    time.sleep(0.4)
    assert r.position() == (3.0, 2.0)
