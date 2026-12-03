"""A transmission is stopped when the radio's own SWR meter is at the top of its scale.

Seen on a real FT-891 on 2026-12-02: with a bad load its SWR meter read 255 of 255 over CAT
for the whole of two transmissions while its screen showed HI-SWR, and the program went on
sending. Now the program stops, says why, and does not key again for a while."""

import time

import pytest
from PySide6.QtCore import QCoreApplication

from hertzmes.rig import manager as mgr_mod
from hertzmes.rig.base import Mode, Rig, RigState
from hertzmes.rig.manager import SWR_STOP, RigManager
from hertzmes.rig.presets import Preset

app = QCoreApplication.instance() or QCoreApplication([])


class Radio(Rig):
    """A radio that reports its meters while it transmits, as a Yaesu does."""

    keys_cw = True

    def __init__(self):
        self.tx = False
        self.swr, self.power = 10, 35
        self.meters = True
        self.keyed, self.cw, self.cw_stopped = [], [], 0

    def open(self):
        pass

    def close(self):
        pass

    def poll(self):
        st = RigState(14_074_000, Mode.DATA_U, self.tx)
        if self.tx and self.meters:
            st.extra = {"alc": 5, "power": self.power, "swr": self.swr}
        return st

    def set_freq(self, hz):
        pass

    def set_mode(self, mode):
        pass

    def set_ptt(self, on):
        self.tx = on
        self.keyed.append(on)

    def send_cw(self, text, wpm):
        self.tx = True
        self.cw.append(text)

    def stop_cw(self):
        self.tx = False
        self.cw_stopped += 1


def wait(cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    app.processEvents()
    return bool(cond())


@pytest.fixture
def station(monkeypatch):
    made = []

    def make(hold=0.8, protect=True):
        radio = Radio()
        monkeypatch.setattr(mgr_mod, "build_rig", lambda p: radio)
        m = RigManager(tx_timeout_s=30)
        m.swr_hold_s, m.swr_protect = hold, protect
        errors, events = [], []
        m.error.connect(errors.append)
        m.on_event = events.append
        m.connect_preset(Preset("FT-891", "yaesu-ft891", port="COM99"))
        assert wait(lambda: m.connected)
        made.append(m)
        return m, radio, errors, events
    yield make
    for m in made:
        m.shutdown()


def test_a_good_antenna_is_left_alone(station):
    m, radio, errors, _ = station()
    radio.swr = SWR_STOP - 1                          # poor, but the radio is putting power into it
    m.set_ptt(True)
    assert wait(lambda: radio.tx)
    time.sleep(1.2)
    app.processEvents()
    assert radio.tx and m.state.ptt and not errors


def test_the_meter_at_the_top_stops_the_transmission_and_says_why(station):
    m, radio, errors, events = station()
    radio.swr = 255                                   # what the FT-891 read with HI-SWR on its screen
    m.set_ptt(True)
    assert wait(lambda: any("TRANSMISSION STOPPED" in e for e in errors))
    assert wait(lambda: not radio.tx and not m.state.ptt)
    text = errors[-1]
    assert "SWR meter is at the top of its scale (255 of 255)" in text and "antenna" in text
    assert radio.keyed == [True, False]
    assert any("TRANSMISSION STOPPED" in e for e in events) and "PTT OFF" in events
    assert len([e for e in errors if "TRANSMISSION STOPPED" in e]) == 1       # said once


def test_nothing_keys_the_radio_again_until_the_hold_is_over(station):
    m, radio, errors, _ = station(hold=1.0)
    radio.swr = 255
    m.set_ptt(True)
    assert wait(lambda: any("TRANSMISSION STOPPED" in e for e in errors))
    radio.swr = 10                                    # even if the antenna were mended at once
    m.set_ptt(True)                                   # the mail gateway trying again, say
    assert wait(lambda: any("Not transmitting: the last transmission was stopped" in e for e in errors))
    assert radio.keyed == [True, False] and not m.state.ptt
    time.sleep(1.1)
    m.set_ptt(True)
    assert wait(lambda: radio.keyed == [True, False, True] and m.state.ptt)
    time.sleep(0.8)
    app.processEvents()
    assert radio.tx                                   # and with a good reading it stays on the air
    m.set_ptt(False)
    assert wait(lambda: not radio.tx)


def test_one_wild_reading_stops_nothing(station):
    m, radio, errors, _ = station()
    m.set_ptt(True)
    assert wait(lambda: radio.tx and m.state.ptt)
    m._swr_watch(RigState(14_074_000, Mode.DATA_U, True, extra={"swr": 255}))   # one look only
    radio.swr = 10
    time.sleep(0.8)
    app.processEvents()
    assert radio.tx and not errors


def test_switched_off_it_only_watches(station):
    m, radio, errors, _ = station(protect=False)
    radio.swr = 255
    m.set_ptt(True)
    assert wait(lambda: radio.tx)
    time.sleep(1.2)
    app.processEvents()
    assert radio.tx and not errors


def test_the_operators_own_transmission_is_not_touched(station):
    m, radio, errors, _ = station()
    radio.swr, radio.tx = 255, True                   # keyed at the radio (its microphone), not by the program
    assert wait(lambda: m.state.ptt)
    time.sleep(1.2)
    app.processEvents()
    assert radio.tx and not errors and radio.keyed == []


def test_a_radio_with_no_swr_meter_over_cat_is_as_before(station):
    m, radio, errors, _ = station()
    radio.meters = False
    m.set_ptt(True)
    assert wait(lambda: radio.tx)
    time.sleep(1.0)
    app.processEvents()
    assert radio.tx and not errors


def test_morse_from_the_radios_own_keyer_is_stopped_too(station):
    m, radio, errors, _ = station()
    radio.swr = 255
    m.send_cw("CQ CQ DE N0ABC", 20, 6.0)
    assert wait(lambda: radio.cw == ["CQ CQ DE N0ABC"])
    assert wait(lambda: radio.cw_stopped == 1 and any("TRANSMISSION STOPPED" in e for e in errors))
    assert wait(lambda: not m.state.ptt)
