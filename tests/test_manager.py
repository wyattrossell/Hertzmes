import time

from PySide6.QtCore import QCoreApplication

from hertzmes.rig import RigError, manager as mgr_mod
from hertzmes.rig.manager import RigManager
from hertzmes.rig.other import SimRig
from hertzmes.rig.presets import Preset


app = QCoreApplication.instance() or QCoreApplication([])


def wait(cond, timeout=4.0):
    """Poll cond while delivering the manager's cross-thread signals."""
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_tx_watchdog_unkeys():
    m = RigManager(tx_timeout_s=0.4)
    errors = []
    m.error.connect(errors.append)
    try:
        m.connect_preset(Preset("s", "sim"))
        assert wait(lambda: m.connected)
        m.set_ptt(True)
        assert wait(lambda: m._rig.state.ptt)
        assert wait(lambda: not m._rig.state.ptt), "watchdog did not unkey"
        assert wait(lambda: any("watchdog" in e for e in errors))
    finally:
        m.shutdown()


def test_ptt_dropped_on_disconnect_and_link_loss(monkeypatch):
    class Flaky(SimRig):
        dead = False
        closed = False

        def poll(self):
            if self.dead:
                raise RigError("no reply")
            return super().poll()

        def set_ptt(self, on):
            if self.dead:
                raise RigError("no reply")
            super().set_ptt(on)

        def close(self):
            self.closed = True

    rigs = []
    monkeypatch.setattr(mgr_mod, "build_rig", lambda p: rigs.append(Flaky()) or rigs[-1])
    m = RigManager()
    events = []
    m.connectionChanged.connect(lambda c, n: events.append(c))
    try:
        m.connect_preset(Preset("a", "sim"))
        assert wait(lambda: m.connected)
        m.set_ptt(True)
        assert wait(lambda: rigs[0].state.ptt)
        m.disconnect_rig()
        assert wait(lambda: not m.connected)
        assert rigs[0].state.ptt is False and rigs[0].closed     # unkeyed before closing

        m.connect_preset(Preset("b", "sim"))
        assert wait(lambda: m.connected)
        rigs[1].dead = True
        assert wait(lambda: not m.connected), "dead link was not detected"
        assert rigs[1].closed
        assert wait(lambda: events == [True, False, True, False]), events
    finally:
        m.shutdown()


def test_operator_is_told_when_the_radio_accepts_ptt_but_does_not_transmit(monkeypatch):
    """Seen on a real X6100: the transmit command is acknowledged and the radio stays in receive."""
    class Inhibited(SimRig):
        ptt_readback = True
        inhibit = True

        def set_ptt(self, on):
            if not (on and self.inhibit):
                super().set_ptt(on)

    class Unverified(Inhibited):
        ptt_readback = False                     # a driver whose transmit report has not been proven
        inhibit = False

    rigs = [Inhibited(), Unverified()]
    monkeypatch.setattr(mgr_mod, "build_rig", lambda p: rigs[0] if p.name == "a" else rigs[1])
    monkeypatch.setattr(mgr_mod, "PTT_CONFIRM_S", 0.3)
    m = RigManager()
    errors = []
    m.error.connect(errors.append)
    told = lambda: [e for e in errors if "nothing is going out" in e]
    try:
        m.connect_preset(Preset("a", "sim"))
        assert wait(lambda: m.connected)
        m.set_ptt(True)
        assert wait(lambda: len(told()) == 1), errors
        assert m.state.ptt is True and rigs[0].state.ptt is False        # still asking; the radio is not doing it
        assert not wait(lambda: len(told()) > 1, 0.8)                    # said once, not every poll
        m.set_ptt(False)
        assert wait(lambda: not m.state.ptt)
        m.set_ptt(True)
        assert wait(lambda: len(told()) == 2)                            # a new attempt is reported again
        m.set_ptt(False)
        rigs[0].inhibit = False                                          # the lock is cleared: no complaint
        m.set_ptt(True)
        assert wait(lambda: rigs[0].state.ptt) and not wait(lambda: len(told()) > 2, 0.8)
        m.set_ptt(False)
        assert wait(lambda: not m.state.ptt)

        # a driver that has not been proven to report transmit: no warning until it has been seen to
        errors.clear()
        m.connect_preset(Preset("b", "sim"))
        assert wait(lambda: m.connected and m._rig is rigs[1])
        rigs[1].inhibit = True
        m.set_ptt(True)
        assert not wait(lambda: told(), 0.8)
        m.set_ptt(False)
        assert wait(lambda: not m.state.ptt)
        rigs[1].inhibit = False
        m.set_ptt(True)
        assert wait(lambda: rigs[1].state.ptt and m._tx_seen)            # now it has shown that it can
        m.set_ptt(False)
        assert wait(lambda: not rigs[1].state.ptt)
        rigs[1].inhibit = True
        m.set_ptt(True)
        assert wait(lambda: len(told()) == 1), errors
    finally:
        m.shutdown()


def test_rts_ptt_uses_cat_port_lines(monkeypatch):
    class LineRig(SimRig):
        lines = {}

        def set_line(self, line, on):
            self.lines[line] = on

    rig = LineRig()
    monkeypatch.setattr(mgr_mod, "build_rig", lambda p: rig)
    m = RigManager()
    try:
        m.connect_preset(Preset("r", "sim", ptt="rts"))
        assert wait(lambda: m.connected)
        m.set_ptt(True)
        assert wait(lambda: rig.lines.get("rts") is True)
        assert rig.state.ptt is False            # keyed by the line, not by CAT
        m.set_ptt(False)
        assert wait(lambda: rig.lines.get("rts") is False)
    finally:
        m.shutdown()
