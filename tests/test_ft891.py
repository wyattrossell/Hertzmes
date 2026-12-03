"""A Yaesu on its own USB socket: two serial ports in one (seen on a real FT-891, 2026-12-02)."""

import pytest

from hertzmes.rig import detect
from hertzmes.rig.ascii_cat import YaesuRig
from hertzmes.rig.base import RigError
from hertzmes.rig.presets import Preset, build_rig, resolve_port


class Com:
    """A port as pyserial describes it."""

    def __init__(self, device, description, location=None, vid=0x10C4, pid=0xEA70, serial_number="TESTSER1"):
        self.device, self.description, self.location = device, description, location
        self.vid, self.pid, self.serial_number = vid, pid, serial_number


STANDARD = "Silicon Labs Dual CP2105 USB to UART Bridge: Standard COM Port (%s)"
ENHANCED = "Silicon Labs Dual CP2105 USB to UART Bridge: Enhanced COM Port (%s)"


def ports(monkeypatch, *coms):
    from serial.tools import list_ports as lp

    monkeypatch.setattr(lp, "comports", lambda: list(coms))
    return detect.list_ports()


def test_the_two_ports_are_told_apart_as_the_real_radio_showed_them(monkeypatch):
    # exactly what the system gave: a location for the Standard port, none for the Enhanced one
    found = ports(monkeypatch, Com("COM11", STANDARD % "COM11", "1-1.1:x.1"), Com("COM12", ENHANCED % "COM12"))
    assert [(p.device, p.interface) for p in found] == [("COM11", "1"), ("COM12", "0")]
    # another maker's adapter with no location stays unnamed
    other = ports(monkeypatch, Com("COM3", "USB-SERIAL CH340 (COM3)", vid=0x1A86, pid=0x7523))
    assert other[0].interface == ""


def test_a_preset_follows_the_cat_port_when_windows_renumbers(monkeypatch):
    saved = Preset("FT-891", "yaesu-ft891", port="COM12", baud=38400, port_serial="TESTSER1", port_iface="0")
    now = ports(monkeypatch, Com("COM21", STANDARD % "COM21", "1-1.1:x.1"), Com("COM22", ENHANCED % "COM22"))
    assert resolve_port(saved, now) == "COM22"          # not COM21, although it comes first
    assert resolve_port(saved, ports(monkeypatch, Com("COM11", STANDARD % "COM11", "1-1.1:x.1"),
                                     Com("COM12", ENHANCED % "COM12"))) == "COM12"


def test_the_keying_port_is_refused_as_a_cat_port(monkeypatch):
    ports(monkeypatch, Com("COM11", STANDARD % "COM11", "1-1.1:x.1"), Com("COM12", ENHANCED % "COM12"))
    with pytest.raises(RigError, match="Enhanced COM Port"):
        build_rig(Preset("FT-891", "yaesu-ft891", port="COM11", baud=38400))
    assert isinstance(build_rig(Preset("FT-891", "yaesu-ft891", port="COM12", baud=38400)), YaesuRig)
