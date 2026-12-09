"""The USB tuning knob and the foot switch (hertzmes/ui/knob.py): keys learned, clicks added up and
paced, the pedal as push-to-talk through the real rig manager and its simulated radio, and Windows'
key messages handed to the filter as made-up messages. No key press is injected into Windows and the
computer's volume is never touched. The real window is driven by devtools/ui_checks/62_knob_pedal.py."""

import sys
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent

from hertzmes.rig.manager import RigManager
from hertzmes.rig.presets import Preset
from hertzmes.ui import knob as knob_mod
from hertzmes.ui.knob import LEFT, PEDAL, PRESS, RIGHT, WM_APPCOMMAND, WM_KEYDOWN, WM_KEYUP, Knob

app = QCoreApplication.instance() or QCoreApplication([])

VK_UP, VK_DOWN, VK_MUTE, VK_F13, VK_B = 0xAF, 0xAE, 0xAD, 0x7C, 0x42
REPEAT = 1 << 30                          # lParam of a key held down: "it was down already"


def wait(cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class FakeCtx(QObject):
    """What the knob needs of the program: settings, the banner, the rig manager (a real one, with the
    simulated radio), the speech marker and the VOICE link's microphone."""
    settingsChanged = Signal(str)

    def __init__(self, tx_timeout_s=180):
        super().__init__()
        self.values, self.said, self.speech, self.mic = {}, [], [], []
        self.settings = SimpleNamespace(get=self.values.get)
        self.voice = SimpleNamespace(talk=self.mic.append)
        self.rig = RigManager(tx_timeout_s=tx_timeout_s)
        self.rig.error.connect(lambda t: self.said.append(("rig", t)))

    def set(self, key, value):
        self.values[key] = value
        self.settingsChanged.emit(key)

    def info(self, text):
        self.said.append(("info", text))

    def error(self, text):
        self.said.append(("error", text))

    def speech_ptt(self, on):
        self.speech.append(on)


@pytest.fixture
def station():
    made = []

    def make(connect=True, tx_timeout_s=180):
        ctx = FakeCtx(tx_timeout_s)
        k = Knob(ctx, None)
        seen = []
        k.seen.connect(seen.append)
        made.append((ctx, k))
        if connect:
            ctx.rig.connect_preset(Preset("s", "sim"))
            assert wait(lambda: ctx.rig.connected and ctx.rig.state.freq > 0)
        return ctx, k, seen

    yield make
    for ctx, k in made:
        k.close()
        ctx.rig.shutdown()


def learn_all(k):
    """A dial that sends the volume keys and Mute, a pedal set to F13, learned through Windows' door."""
    for role, vk in ((RIGHT, VK_UP), (LEFT, VK_DOWN), (PRESS, VK_MUTE), (PEDAL, VK_F13)):
        k.learn(role)
        assert k.native(WM_KEYDOWN, vk, 0) is True and k.learning is None
        assert k.native(WM_KEYUP, vk, 0) is True


def tap(k, vk):
    return k.native(WM_KEYDOWN, vk, 0), k.native(WM_KEYUP, vk, 0)


# ---- the keys themselves -----------------------------------------------------------------------------------

def test_a_key_is_known_by_either_number_and_has_a_name():
    up = knob_mod.entry(int(Qt.Key_VolumeUp))
    assert up == {"key": int(Qt.Key_VolumeUp), "vk": VK_UP, "name": "Volume Up"} and up == knob_mod.entry(vk=VK_UP)
    f13 = knob_mod.entry(vk=VK_F13)
    assert f13["key"] == int(Qt.Key_F13) and f13["name"] == "F13" and knob_mod.entry(int(Qt.Key_F24))["vk"] == 0x87
    assert knob_mod.same(up, vk=VK_UP) and knob_mod.same(up, key=int(Qt.Key_VolumeUp)) and not knob_mod.same(up, vk=VK_DOWN)
    assert not knob_mod.same(None, vk=VK_UP) and not knob_mod.same(up)
    assert knob_mod.entry(0x1234567, text="q")["name"] == "Q" and knob_mod.entry(vk=0xE9)["name"] == "key 0xe9"
    # typing keys and the arrows are the program's own; the volume keys and F13 to F24 are nobody's
    for vk in (VK_B, 0x35, 0x20, 0x0D, 0x25, 0x27):
        assert knob_mod.busy(knob_mod.entry(vk=vk)), hex(vk)
    for vk in (VK_UP, VK_DOWN, VK_MUTE, VK_F13, 0x87):
        assert not knob_mod.busy(knob_mod.entry(vk=vk)), hex(vk)
    assert knob_mod.busy(knob_mod.entry(int(Qt.Key_B))) and knob_mod.busy(knob_mod.entry(int(Qt.Key_Enter)))
    assert [knob_mod.step_text(s) for s in knob_mod.STEPS] == ["10 Hz", "100 Hz", "1 kHz", "5 kHz", "12.5 kHz", "25 kHz"]
    assert knob_mod.DEFAULTS == {"knob_enabled": False, "knob_keys": {}, "knob_step": 100}


def test_four_keys_are_learned_one_at_a_time(station):
    ctx, k, seen = station(connect=False)
    assert not k.enabled and k.keys() == {} and k.step() == 100          # off until asked for
    assert k.native(WM_KEYDOWN, VK_UP, 0) is False                       # nothing learned: every key is an ordinary key
    k.learn(RIGHT)
    assert k.native(WM_KEYDOWN, 0x10, 0) is False and k.learning == RIGHT       # Shift by itself is not a key to learn
    assert k.native(WM_KEYDOWN, VK_UP, 0) is True and k.learning is None
    assert k.keys()[RIGHT] == {"key": int(Qt.Key_VolumeUp), "vk": VK_UP, "name": "Volume Up"} and not k.note
    assert "Learned: ONE CLICK RIGHT (UP) is Volume Up." in seen
    k.learn(LEFT)
    assert k.key(int(Qt.Key_VolumeDown), 0, True, False) is True         # the other door: a Qt key event
    assert k.keys()[LEFT]["vk"] == VK_DOWN
    k.learn(PEDAL)
    assert k.key(int(Qt.Key_B), 0, True, False, "b") is True
    assert k.keys()[PEDAL]["name"] == "B" and "F13 to F24" in k.note and "will not type" in k.note      # a letter: warned
    k.learn(PEDAL)
    assert k.native(WM_KEYDOWN, VK_F13, 0) is True and k.keys()[PEDAL]["name"] == "F13" and not k.note
    # Esc stops the waiting and is not learned; the same key twice moves it to its new job
    k.learn(PRESS)
    assert k.native(WM_KEYDOWN, 0x1B, 0) is True and k.learning is None and PRESS not in k.keys()
    assert k.native(WM_KEYUP, 0x1B, 0) is True                           # ... and that Esc closes no window
    k.learn(PRESS)
    assert k.native(WM_KEYDOWN, VK_F13, 0) is True
    assert k.keys()[PRESS]["name"] == "F13" and PEDAL not in k.keys() and "FOOT SWITCH until now" in k.note
    k.forget(PRESS)
    assert PRESS not in k.keys() and set(k.keys()) == {RIGHT, LEFT}


def test_switched_off_the_learned_keys_are_ordinary_keys(station):
    ctx, k, seen = station()
    learn_all(k)
    start = ctx.rig.state.freq
    seen.clear()
    assert tap(k, VK_UP) == (False, False) and tap(k, VK_F13) == (False, False)
    assert k.native(WM_APPCOMMAND, 0, 10 << 16) is False                 # Windows goes on changing its volume
    time.sleep(0.3)
    app.processEvents()
    assert ctx.rig.state.freq == start and not ctx.rig._rig.state.ptt and not k.pedal_down
    assert any("OFF" in s for s in seen)                                 # ... and the window's line says why
    assert not k._native_in                                              # Windows' messages are not even looked at


# ---- tuning --------------------------------------------------------------------------------------------------

def test_a_click_tunes_by_the_step_and_quick_turns_add_up(station):
    ctx, k, seen = station()
    learn_all(k)
    k.set_enabled(True)
    sim = ctx.rig._rig
    sent, real = [], sim.set_freq
    sim.set_freq = lambda hz: (sent.append((time.monotonic(), hz)), real(hz))[1]
    start = ctx.rig.state.freq
    assert tap(k, VK_UP) == (True, True)
    assert wait(lambda: sim.state.freq == start + 100)
    assert tap(k, VK_DOWN) == (True, True) and tap(k, VK_DOWN) == (True, True)
    assert wait(lambda: sim.state.freq == start - 100)
    assert wait(lambda: not k._pace.isActive(), 2)
    # a quick spin: thirty clicks in a moment arrive as a few commands, and none is lost
    sent.clear()
    base = sim.state.freq
    for _ in range(30):
        tap(k, VK_UP)
    assert wait(lambda: sim.state.freq == base + 3000), (sim.state.freq, base)
    assert wait(lambda: not k._pace.isActive(), 2)
    assert 1 <= len(sent) <= 4 and sent[-1][1] == base + 3000, sent
    assert all(b[0] - a[0] > 0.06 for a, b in zip(sent, sent[1:])), sent          # a steady pace, not a flood
    # a slow turn against a radio that has not answered yet still adds up
    for _ in range(5):
        tap(k, VK_UP)
        wait(lambda: False, 0.12)
    assert wait(lambda: sim.state.freq == base + 3500)
    assert any("click" in s and "MHz" in s for s in seen)
    # Windows' own word for an untaken volume key counts as a click too, and is kept from Windows
    assert wait(lambda: not k._pace.isActive(), 2)
    assert k.native(WM_APPCOMMAND, 0, 9 << 16) is True
    assert wait(lambda: sim.state.freq == base + 3400)
    assert k.native(WM_APPCOMMAND, 0, 46 << 16) is False                 # some other application command: not ours


def test_a_press_steps_through_the_step_sizes(station):
    ctx, k, seen = station()
    learn_all(k)
    k.set_enabled(True)
    got = []
    for _ in range(7):
        assert tap(k, VK_MUTE) == (True, True)
        got.append(k.step())
    assert got == [1000, 5000, 12500, 25000, 10, 100, 1000]
    assert [t for kind, t in ctx.said if kind == "info"][:2] == ["KNOB STEP 1 kHz", "KNOB STEP 5 kHz"]
    k.native(WM_KEYDOWN, VK_MUTE, 0)
    k.native(WM_KEYDOWN, VK_MUTE, REPEAT)                                # held down: one step, not a run of them
    k.native(WM_KEYUP, VK_MUTE, 0)
    assert k.step() == 5000
    start = ctx.rig._rig.state.freq
    tap(k, VK_DOWN)
    assert wait(lambda: ctx.rig._rig.state.freq == start - 5000)


def test_a_radio_that_tunes_in_channels_gets_its_own_steps(station):
    ctx, k, seen = station()
    learn_all(k)
    k.set_enabled(True)
    sim = ctx.rig._rig
    sim.steps = (5000, 6250, 12500, 25000)
    ctx.rig.set_freq(146_521_000)                                        # off the channels, as a radio might be found
    assert wait(lambda: ctx.rig.state.freq == 146_521_000)
    assert k.step() == 100 and k.real_step() == 5000                     # 100 Hz is not a step this radio has
    tap(k, VK_UP)
    assert wait(lambda: sim.state.freq == 146_525_000)                   # onto a channel, then one step up
    tap(k, VK_MUTE)
    assert k.step() == 6250                                              # the press steps through the radio's own


# ---- the foot switch ---------------------------------------------------------------------------------------------

def test_the_pedal_is_push_to_talk_for_as_long_as_it_is_held(station):
    ctx, k, seen = station()
    learn_all(k)
    k.set_enabled(True)
    sim = ctx.rig._rig
    events = []
    ctx.rig.on_event = events.append
    assert k.native(WM_KEYDOWN, VK_F13, 0) is True
    assert wait(lambda: sim.state.ptt) and k.pedal_down
    assert ctx.speech == [True] and ctx.mic == [True]                    # counted as speech; the microphone opens
    for _ in range(5):
        assert k.native(WM_KEYDOWN, VK_F13, REPEAT) is True              # the keyboard's auto-repeat
    assert ctx.speech == [True] and sim.state.ptt
    assert k.native(WM_KEYUP, VK_F13, 0) is True
    assert wait(lambda: not sim.state.ptt) and not k.pedal_down
    assert ctx.speech == [True, False] and ctx.mic == [True, False]
    assert [e for e in events if e.startswith("PTT")] == ["PTT ON by cat", "PTT OFF"]     # the rig manager did the keying
    assert "Foot switch down: transmitting." in seen and "Foot switch up: receiving." in seen
    assert k.native(WM_APPCOMMAND, 0, 8 << 16) is True and not sim.state.ptt


def test_the_transmit_watchdog_applies_to_the_pedal(station):
    ctx, k, seen = station(tx_timeout_s=0.5)
    learn_all(k)
    k.set_enabled(True)
    sim = ctx.rig._rig
    k.native(WM_KEYDOWN, VK_F13, 0)
    assert wait(lambda: sim.state.ptt)
    assert wait(lambda: not sim.state.ptt, 4), "the watchdog did not unkey"
    assert wait(lambda: not k.pedal_down) and ctx.speech[-1] is False and ctx.mic[-1] is False
    assert any("watchdog" in t for kind, t in ctx.said if kind == "rig")
    k.native(WM_KEYUP, VK_F13, 0)                                        # letting go afterwards changes nothing
    k.native(WM_KEYDOWN, VK_F13, 0)                                      # ... and a new press keys again
    assert wait(lambda: sim.state.ptt)
    k.native(WM_KEYUP, VK_F13, 0)
    assert wait(lambda: not sim.state.ptt)


def test_the_transmitter_is_let_go_when_the_release_might_be_missed(station):
    ctx, k, seen = station()
    learn_all(k)
    k.set_enabled(True)
    sim = ctx.rig._rig

    def down():
        k.native(WM_KEYDOWN, VK_F13, 0)
        assert wait(lambda: sim.state.ptt) and k.pedal_down

    def let_go():
        assert wait(lambda: not sim.state.ptt) and not k.pedal_down and ctx.speech[-1] is False and ctx.mic[-1] is False

    down()
    k.eventFilter(None, QEvent(QEvent.WindowDeactivate))                 # the window loses the keyboard
    let_go()
    k.native(WM_KEYUP, VK_F13, 0)
    down()
    k._app_state(Qt.ApplicationInactive)                                 # another program comes to the front
    let_go()
    down()
    k.set_enabled(False)                                                 # the feature is switched off
    let_go()
    assert k.native(WM_KEYUP, VK_F13, 0) is False
    k.set_enabled(True)
    down()
    k.forget(PEDAL)                                                      # its key is forgotten
    let_go()
    k.learn(PEDAL)
    tap(k, VK_F13)
    down()
    ctx.rig.disconnect_rig()                                             # the radio goes
    assert wait(lambda: not ctx.rig.connected)
    assert wait(lambda: not k.pedal_down) and ctx.speech[-1] is False and ctx.mic[-1] is False
    k.native(WM_KEYUP, VK_F13, 0)
    seen.clear()
    assert k.native(WM_KEYDOWN, VK_F13, 0) is True and not k.pedal_down  # no radio: taken, but nothing to key
    assert any("no radio" in s for s in seen)
    tap(k, VK_UP)
    assert any("no radio" in s for s in seen[1:])


def test_never_with_a_receiver(station):
    ctx, k, seen = station()
    learn_all(k)
    k.set_enabled(True)
    ctx.rig._rig.receive_only = True
    asked = []
    ctx.rig._rig.set_ptt = asked.append
    assert k.native(WM_KEYDOWN, VK_F13, 0) is True
    wait(lambda: False, 0.3)
    assert not k.pedal_down and not asked and ctx.speech == [] and ctx.mic == []
    assert ("error", "The foot switch cannot key a receiver.") in ctx.said
    tap(k, VK_UP)                                                        # it can still be tuned
    assert wait(lambda: ctx.rig._rig.state.freq == 14_074_100)


# ---- the two doors ---------------------------------------------------------------------------------------------

def test_a_key_just_learned_does_nothing_until_it_is_let_go(station):
    ctx, k, seen = station()
    k.set_enabled(True)
    start = ctx.rig._rig.state.freq
    k.learn(RIGHT)
    assert k.native(WM_KEYDOWN, VK_UP, 0) is True
    for _ in range(4):
        assert k.native(WM_KEYDOWN, VK_UP, REPEAT) is True               # still held: these are not clicks
    assert k.native(WM_APPCOMMAND, 0, 10 << 16) is True
    assert k.native(WM_KEYUP, VK_UP, 0) is True
    wait(lambda: False, 0.3)
    assert ctx.rig._rig.state.freq == start
    tap(k, VK_UP)
    assert wait(lambda: ctx.rig._rig.state.freq == start + 100)
    # learned from Windows' application command alone (no key message came): the next one is a click
    assert wait(lambda: not k._pace.isActive(), 2)
    k.learn(LEFT)
    assert k.native(WM_APPCOMMAND, 0, 9 << 16) is True and k.keys()[LEFT]["name"] == "Volume Down"
    assert k.native(WM_APPCOMMAND, 0, 9 << 16) is True
    assert wait(lambda: ctx.rig._rig.state.freq == start)


def test_qt_key_events_and_the_on_screen_keyboards_typing(station):
    ctx, k, seen = station()
    k.learn(PEDAL)
    k.key(int(Qt.Key_B), 0, True, False, "b")
    k.key(int(Qt.Key_B), 0, False, False, "b")
    k.set_enabled(True)
    # the on-screen keyboard sends its letters itself (not from the system): they stay letters
    typed = QKeyEvent(QEvent.KeyPress, Qt.Key_B, Qt.NoModifier, "b")
    assert not typed.spontaneous() and k.eventFilter(None, typed) is False and not k.pedal_down
    # Qt asks first whether a key is a shortcut: a learned key is not one while the feature is on
    ask = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_B, Qt.NoModifier, "b")
    ask.ignore()
    assert k.eventFilter(None, ask) is True and ask.isAccepted()
    other = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_C, Qt.NoModifier, "c")
    other.ignore()
    assert k.eventFilter(None, other) is False and not other.isAccepted()
    k.set_enabled(False)
    ask.ignore()
    assert k.eventFilter(None, ask) is False and not ask.isAccepted()
    # the key itself, as the system would send it
    k.set_enabled(True)
    assert k.key(int(Qt.Key_B), 0, True, False, "b") is True
    assert wait(lambda: ctx.rig._rig.state.ptt)
    assert k.key(int(Qt.Key_B), 0, True, True, "b") is True and k.key(int(Qt.Key_B), 0, False, False, "b") is True
    assert wait(lambda: not ctx.rig._rig.state.ptt)
    assert k.key(int(Qt.Key_C), 0, True, False, "c") is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' message filter")
def test_windows_messages_through_the_real_filter(station):
    """Made-up MSG structures handed to the native filter, as Qt hands it real ones."""
    import ctypes
    import ctypes.wintypes

    import shiboken6

    ctx, k, seen = station()

    def hand(message, wparam, lparam=0, kind=b"windows_generic_MSG"):
        msg = ctypes.wintypes.MSG()
        msg.message, msg.wParam, msg.lParam = message, wparam, lparam
        return k._native.nativeEventFilter(kind, shiboken6.VoidPtr(ctypes.addressof(msg), ctypes.sizeof(msg)))

    assert not k._native_in
    k.learn(RIGHT)
    assert k._native_in                                                  # looked at while a key is waited for
    assert hand(WM_KEYDOWN, VK_UP) == (True, 1) and hand(WM_KEYUP, VK_UP) == (True, 1)
    assert not k._native_in and k.keys()[RIGHT]["name"] == "Volume Up"
    assert hand(WM_KEYDOWN, VK_UP) == (False, 0)                         # switched off: Windows keeps its volume key
    k.set_enabled(True)
    assert k._native_in
    start = ctx.rig._rig.state.freq
    assert hand(WM_KEYDOWN, VK_UP) == (True, 1) and hand(WM_KEYUP, VK_UP) == (True, 1)
    assert hand(WM_APPCOMMAND, 0, 10 << 16) == (True, 1)                 # "dealt with": no change of volume
    assert wait(lambda: ctx.rig._rig.state.freq == start + 200)
    assert hand(WM_APPCOMMAND, 0, 9 << 16) == (False, 0)                 # Volume Down was never learned: Windows' own
    assert hand(WM_KEYDOWN, VK_B) == (False, 0)                          # any other key
    assert hand(0x0200, 0) == (False, 0)                                 # a mouse move
    assert hand(WM_KEYDOWN, VK_UP, 0, b"xcb_generic_event_t") == (False, 0)      # not a Windows message at all
    k.set_enabled(False)
    assert not k._native_in
