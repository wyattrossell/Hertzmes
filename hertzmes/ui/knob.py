"""A USB tuning knob and a foot switch.

Cheap USB dials and pedals tell the computer they are a keyboard: a dial usually sends Volume Up and
Volume Down as it turns and Mute when pressed (some send arrow keys), a pedal sends one key that its
maker's tool can set. So nothing here knows any device: the operator LEARNS four keys (one click
right, one click left, the dial pressed, the pedal), and while the feature is switched on those keys
belong to the radio and to nothing else in Hertzmes:

- a click tunes the connected radio by the step (quick turns are added up and sent ten times a second
  at most), exactly as the RIG page's own tuning does, also during a transmission;
- a press steps through the step sizes and says the new one;
- the pedal is push-to-talk for as long as it is held, by the RIG page's own route: `RigManager.set_ptt`
  (so the transmit watchdog applies), `Ctx.speech_ptt` (the callsign reminder) and the VOICE link's
  microphone. The transmitter is let go on the key's release and whenever the release might be missed.

Keys come in by two doors. On Windows a native event filter sees the key messages (and
`WM_APPCOMMAND`) before Qt and before Windows acts on them, which is what keeps a dial's Volume Up
from turning the computer's volume up while Hertzmes is the active program. Everywhere, and for the
tests, an application event filter sees Qt's own key events. Both end in `Knob.key`.

Settings (no defaults in config.py yet, see DEFAULTS): `knob_enabled`, `knob_keys`, `knob_step`.
Devices that are not keyboards (Griffin PowerMate, Contour Shuttle and the like) are not covered.
"""

from __future__ import annotations

import sys
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QGridLayout, QHBoxLayout, QVBoxLayout

from .widgets import TouchCombo, button, field, label

DEFAULTS = {"knob_enabled": False,      # the whole feature: off until the operator switches it on
            "knob_keys": {},            # role -> {"key": Qt key, "vk": Windows key, "name": words}
            "knob_step": 100}           # Hz a click
STEPS = (10, 100, 1000, 5000, 12500, 25000)          # what a press of the dial steps through, Hz
RIGHT, LEFT, PRESS, PEDAL = "right", "left", "press", "pedal"
ROLES = {RIGHT: "ONE CLICK RIGHT (UP)", LEFT: "ONE CLICK LEFT (DOWN)", PRESS: "DIAL PRESSED", PEDAL: "FOOT SWITCH"}
ASK = {RIGHT: "TURN IT ONE CLICK RIGHT", LEFT: "TURN IT ONE CLICK LEFT", PRESS: "PRESS THE DIAL",
       PEDAL: "PRESS THE FOOT SWITCH"}
PACE_MS = 100                           # tuning commands this far apart at the closest
HOLD_S = 1.0                            # after tuning, go by what was asked for until the radio has caught up

WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_APPCOMMAND = 0x0100, 0x0101, 0x0104, 0x0105, 0x0319
APPCOMMAND_VK = {8: 0xAD, 9: 0xAE, 10: 0xAF}         # volume mute, down, up: as the keys Windows names them by
_MODIFIER_VK = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x14, 0x90, 0x91}
_MODIFIER_QT = {Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock,
                Qt.Key_NumLock, Qt.Key_ScrollLock, Qt.Key_Super_L, Qt.Key_Super_R}


def _pairs() -> dict:
    """Windows' key numbers and Qt's for the keys a dial or a pedal is at all likely to send."""
    vk = {0xAF: (Qt.Key_VolumeUp, "Volume Up"), 0xAE: (Qt.Key_VolumeDown, "Volume Down"),
          0xAD: (Qt.Key_VolumeMute, "Mute"), 0xB0: (Qt.Key_MediaNext, "Next Track"),
          0xB1: (Qt.Key_MediaPrevious, "Previous Track"), 0xB2: (Qt.Key_MediaStop, "Media Stop"),
          0xB3: (Qt.Key_MediaPlay, "Play / Pause"), 0x25: (Qt.Key_Left, "Left arrow"), 0x26: (Qt.Key_Up, "Up arrow"),
          0x27: (Qt.Key_Right, "Right arrow"), 0x28: (Qt.Key_Down, "Down arrow"), 0x21: (Qt.Key_PageUp, "Page Up"),
          0x22: (Qt.Key_PageDown, "Page Down"), 0x24: (Qt.Key_Home, "Home"), 0x23: (Qt.Key_End, "End"),
          0x2D: (Qt.Key_Insert, "Insert"), 0x2E: (Qt.Key_Delete, "Delete"), 0x20: (Qt.Key_Space, "Space"),
          0x0D: (Qt.Key_Return, "Enter"), 0x09: (Qt.Key_Tab, "Tab"), 0x08: (Qt.Key_Backspace, "Backspace"),
          0x1B: (Qt.Key_Escape, "Esc"), 0x13: (Qt.Key_Pause, "Pause")}
    for n in range(1, 25):                           # F1 to F24: 13 to 24 are on no keyboard, so nothing else uses them
        vk[0x6F + n] = (Qt.Key_F1 + n - 1, f"F{n}")
    for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        vk[ord(c)] = (ord(c), c)
    return {k: (int(q), name) for k, (q, name) in vk.items()}


VK = _pairs()                                        # Windows key -> (Qt key, name)
QT = {q: (v, name) for v, (q, name) in VK.items()}   # Qt key -> (Windows key, name)
QT[int(Qt.Key_Enter)] = (0x0D, "Enter")
# keys the program itself has a use for: typing, and moving about in lists and text
_BUSY_VK = ({0x20, 0x0D, 0x09, 0x08, 0x1B, 0x2E} | set(range(0x21, 0x29)) | set(range(0x30, 0x5B))
            | set(range(0x60, 0x70)) | set(range(0xBA, 0xE3)))


def setting(ctx, key: str):
    """A stored setting of this feature, or its default while config.py has none."""
    value = ctx.settings.get(key)
    return DEFAULTS[key] if value is None else value


def entry(key: int = 0, vk: int = 0, text: str = "") -> dict:
    """What is remembered of a learned key: Qt's number for it, Windows' and words for the operator."""
    key, vk = int(key or 0), int(vk or 0)
    if not vk and key in QT:
        vk = QT[key][0]
    if not key and vk in VK:
        key = VK[vk][0]
    name = VK[vk][1] if vk in VK else QT[key][1] if key in QT else (text.upper() if text.strip() else
                                                                   f"key {vk:#04x}" if vk else f"key {key:#x}")
    return {"key": key, "vk": vk, "name": name}


def same(e: dict | None, key: int = 0, vk: int = 0) -> bool:
    """Is this key the learned one? Either number will do: a key learned through one door is known at the other."""
    if not e:
        return False
    return bool((vk and int(e.get("vk") or 0) == vk) or (key and int(e.get("key") or 0) == key))


def busy(e: dict) -> bool:
    """True for a key Hertzmes itself uses (a letter, a digit, Space, Enter, the arrows...)."""
    vk, key = int(e.get("vk") or 0), int(e.get("key") or 0)
    return vk in _BUSY_VK or (not vk and 0x20 <= key < 0x100)


def step_text(hz: int) -> str:
    return f"{hz / 1000:g} kHz" if hz >= 1000 else f"{hz} Hz"


class _Native(QAbstractNativeEventFilter):
    """Windows' own key messages, before Qt and before Windows does anything about them."""

    def __init__(self, knob):
        super().__init__()
        self.knob = knob

    def nativeEventFilter(self, kind, message):
        try:
            if bytes(kind) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                return False, 0
            import ctypes.wintypes

            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message not in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_APPCOMMAND):
                return False, 0
            taken = self.knob.native(int(msg.message), int(msg.wParam), int(msg.lParam))
            return bool(taken), 1 if taken else 0        # 1 tells Windows an application command was dealt with
        except Exception:                                # never let a fault here stop the program's messages
            return False, 0


class Knob(QObject):
    """The learned keys and what they do. One for the program, made by `install`."""

    seen = Signal(str)                   # what the program just saw, in words (the window's bottom line)
    changed = Signal()                   # the learned keys, the switch or the learning changed

    def __init__(self, ctx, window):
        super().__init__(window)
        self.ctx, self.window = ctx, window
        self.learning: str | None = None             # the role waiting for its key
        self.note = ""                               # what the last LEARN had to say
        self._held: dict | None = None               # a key just learned, until it is let go
        self._down = self._keyed = False             # the pedal is held; the radio has been seen to transmit
        self._pending = 0                            # clicks not yet sent to the radio
        self._target: int | None = None              # the frequency last asked for
        self._hold = 0.0
        self._radio = None                           # the name of the radio connected, as last told
        self._pace = QTimer(self)
        self._pace.setInterval(PACE_MS)
        self._pace.timeout.connect(self._flush)
        self._native = _Native(self)
        self._native_in = False
        app = QApplication.instance()
        app.installEventFilter(self)
        if hasattr(app, "applicationStateChanged"):
            app.applicationStateChanged.connect(self._app_state)
        ctx.settingsChanged.connect(self._setting)
        ctx.rig.connectionChanged.connect(self._rig_connection)
        ctx.rig.stateChanged.connect(self._rig_state)
        self.destroyed.connect(lambda *_a, n=self._native: _drop_native(n))
        self._sync_native()

    def close(self) -> None:
        """Stop listening (the program is ending, or a test is)."""
        self.let_go("the program is closing")
        self._pace.stop()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
            if self._native_in:
                app.removeNativeEventFilter(self._native)
        self._native_in = False

    # ---- settings -------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(setting(self.ctx, "knob_enabled"))

    def keys(self) -> dict:
        got = setting(self.ctx, "knob_keys")
        return got if isinstance(got, dict) else {}

    def role_of(self, key: int = 0, vk: int = 0) -> str | None:
        return next((role for role, e in self.keys().items() if role in ROLES and same(e, key, vk)), None)

    def step(self) -> int:
        """Hz a click, as chosen."""
        try:
            return max(1, int(setting(self.ctx, "knob_step")))
        except (TypeError, ValueError):
            return DEFAULTS["knob_step"]

    def real_step(self) -> int:
        """Hz a click on the radio connected: one that only tunes onto channels gets its own nearest step."""
        rig, step = self.ctx.rig, self.step()
        steps = tuple(rig.steps) if rig.connected else ()
        return step if not steps or step in steps else int(min(steps, key=lambda s: abs(s - step)))

    def set_enabled(self, on: bool) -> None:
        self.ctx.set("knob_enabled", bool(on))

    def _setting(self, key: str) -> None:
        if key == "knob_enabled":
            if not self.enabled:
                self.let_go("the knob and foot switch were switched off")
                self._pending = 0
            self._sync_native()
        if key in ("knob_enabled", "knob_keys", "knob_step"):
            self.changed.emit()

    def _sync_native(self) -> None:
        """Windows' messages are only looked at while there is something to look for."""
        want = sys.platform == "win32" and (self.enabled or self.learning is not None)
        app = QApplication.instance()
        if want != self._native_in and app is not None:
            self._native_in = want
            (app.installNativeEventFilter if want else app.removeNativeEventFilter)(self._native)

    # ---- learning -------------------------------------------------------------------------
    def learn(self, role: str | None) -> None:
        """Take the next key pressed as this role's (None: stop waiting)."""
        self.learning = role if role in ROLES else None
        self.note = ""
        self._sync_native()
        self.changed.emit()

    def forget(self, role: str) -> None:
        keys = dict(self.keys())
        if keys.pop(role, None) is not None:
            if role == PEDAL:
                self.let_go("the foot switch's key was forgotten")
            self.ctx.set("knob_keys", keys)

    def _learned(self, e: dict) -> None:
        role, keys = self.learning, dict(self.keys())
        note = ""
        for other in [r for r, old in keys.items() if r != role and same(old, e["key"], e["vk"])]:
            keys.pop(other)                          # one key, one job
            note = f"{e['name']} was {ROLES.get(other, other)} until now: that has been forgotten. "
        keys[role] = e
        if busy(e):
            note += (f"{e['name']} is a key Hertzmes uses itself: while the knob and foot switch are ON it will not "
                     "type or move about in Hertzmes any more (the on-screen keyboard still types it). If the maker's "
                     "tool can set the key, choose one nothing else uses, such as F13 to F24.")
        self.learning, self._held = None, e
        self.ctx.set("knob_keys", keys)
        self.note = note
        self._sync_native()
        self.seen.emit(f"Learned: {ROLES[role]} is {e['name']}.")
        self.changed.emit()

    # ---- the two doors ------------------------------------------------------------------------
    def native(self, message: int, wparam: int, lparam: int) -> bool:
        """A Windows message (WM_KEYDOWN and the like, or WM_APPCOMMAND). True = it was the knob's or the
        pedal's and must go no further: not to Qt, and not back to Windows, which would change the volume."""
        if message == WM_APPCOMMAND:
            # what Windows makes of a volume key nobody took. It has no "let go", so it is never the pedal.
            vk = APPCOMMAND_VK.get((lparam >> 16) & 0x0FFF)
            if vk is None:
                return False
            if self.learning:
                self._learned(entry(0, vk))
                self._held = None                    # nothing will say when it is let go
                return True
            if same(self._held, vk=vk):
                return True                          # the key just learned, still held
            role = self.role_of(vk=vk)
            if role is None or not self.enabled:
                return False
            if role == PRESS:
                self.next_step()
            elif role != PEDAL:
                self.turn(1 if role == RIGHT else -1)
            return True
        if message not in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
            return False
        down = message in (WM_KEYDOWN, WM_SYSKEYDOWN)
        return self.key(0, wparam & 0xFF, down, down and bool(lparam & (1 << 30)))

    def eventFilter(self, obj, ev):
        kind = ev.type()
        if kind in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride):
            if self.learning is None and self._held is None and not self.keys():
                return False
            key = int(ev.key())
            if kind == QEvent.ShortcutOverride:
                # Qt asks first whether the key is a shortcut: a learned key is not one while the feature is on
                if self.learning or (self.enabled and self.role_of(key, ev.nativeVirtualKey())):
                    ev.accept()
                    return True
                return False
            if not ev.spontaneous():
                return False             # the on-screen keyboard's own typing: its letters stay letters
            if self.key(key, int(ev.nativeVirtualKey() or 0), kind == QEvent.KeyPress, ev.isAutoRepeat(), ev.text()):
                ev.accept()
                return True
        elif kind == QEvent.WindowDeactivate and self._down:
            self.let_go("the window lost the keyboard")
        return False

    def key(self, key: int, vk: int, down: bool, repeat: bool, text: str = "") -> bool:
        """One key going down or coming up, from either door. True = keep it from everything else."""
        if self._held is not None and same(self._held, key, vk):
            fresh = down and not repeat
            if not down or fresh:
                self._held = None        # the key just learned has been let go: from now on it does its job
            if not fresh:
                return True              # (pressed afresh: its release was missed, and this press counts)
        if self.learning:
            if vk in _MODIFIER_VK or key in _MODIFIER_QT:
                return False
            if down and not repeat:
                if key == Qt.Key_Escape or vk == 0x1B:
                    self._held = entry(key, vk)
                    self.learn(None)
                    self.seen.emit("Learning cancelled.")
                else:
                    self._learned(entry(key, vk, text))
            return True
        role = self.role_of(key, vk)
        if role is None:
            return False
        if not self.enabled:
            if down and not repeat:
                self.seen.emit(f"{ROLES[role]} seen. The knob and foot switch are OFF, so nothing was done.")
            return False
        if role == PEDAL:
            if down and not repeat:
                self._ptt(True)
            elif not down:
                self._ptt(False)
        elif down and role == PRESS:
            if not repeat:
                self.next_step()
        elif down:
            self.turn(1 if role == RIGHT else -1)
        return True

    # ---- tuning -------------------------------------------------------------------------------
    def turn(self, clicks: int) -> None:
        """So many clicks up (or down, negative). The first goes to the radio at once; clicks that
        follow faster than the radio should be asked are added up and sent together."""
        if not self.ctx.rig.connected:
            self.seen.emit("A click of the dial, but no radio is connected.")
            return
        self._pending += clicks
        if not self._pace.isActive():
            self._flush()
            self._pace.start()

    def _flush(self) -> None:
        clicks, self._pending = self._pending, 0
        rig = self.ctx.rig
        if not clicks or not rig.connected:
            self._pace.stop()
            return
        step, now = self.real_step(), time.monotonic()
        base = self._target if self._target is not None and now < self._hold else int(rig.state.freq or 0)
        if base <= 0:
            return
        if rig.steps:
            base = int(round(base / step)) * step    # onto the radio's channels
        new = base + clicks * step
        if not 0 < new <= 9_999_999_999:
            return
        self._target, self._hold = new, now + HOLD_S
        rig.set_freq(new)                            # as the RIG page tunes: the rig manager sends the newest
        self.seen.emit(f"{abs(clicks)} click{'s' if abs(clicks) != 1 else ''} {'up' if clicks > 0 else 'down'}: "
                       f"{new / 1e6:.6f} MHz ({step_text(step)} a click).")

    def next_step(self) -> None:
        """The dial pressed: the next step size, said briefly."""
        rig = self.ctx.rig
        steps = tuple(sorted(rig.steps)) if rig.connected and rig.steps else STEPS
        now = self.real_step()
        new = next((s for s in steps if s > now), steps[0])
        self.ctx.set("knob_step", int(new))
        self.ctx.info(f"KNOB STEP {step_text(new)}")
        self.seen.emit(f"Dial pressed: the step is now {step_text(new)}.")

    # ---- push to talk -----------------------------------------------------------------------------
    @property
    def pedal_down(self) -> bool:
        return self._down

    def _ptt(self, on: bool) -> None:
        ctx, rig = self.ctx, self.ctx.rig
        if on == self._down:
            return
        if on:
            if not rig.connected:
                self.seen.emit("Foot switch down, but no radio is connected.")
                return
            if rig.receive_only:
                self.seen.emit("Foot switch down, but this is a receiver: it cannot transmit.")
                ctx.error("The foot switch cannot key a receiver.")
                return
        self._down, self._keyed = on, False
        if rig.connected:
            rig.set_ptt(on)                          # through the rig manager, so the TX watchdog applies
        ctx.speech_ptt(on)                           # speech: the callsign reminder counts it
        ctx.voice.talk(on)                           # with VOICE on, the computer's microphone goes to the radio
        self.seen.emit("Foot switch down: transmitting." if on else "Foot switch up: receiving.")

    def let_go(self, why: str) -> None:
        """The pedal's release may never be seen: stop transmitting now."""
        if self._down:
            self._ptt(False)
            self.seen.emit(f"Transmitter let go: {why}.")

    def _app_state(self, state) -> None:
        if state != Qt.ApplicationActive:
            self.let_go("another program came to the front")

    def _rig_connection(self, connected: bool, name: str) -> None:
        # the word that a radio is connected can arrive after the first click was already sent to it
        if not connected or self._radio not in (None, name):
            self._target, self._pending = None, 0
        self._radio = name if connected else None
        if not connected and self._down:
            self._down = self._keyed = False         # nothing left to unkey; the microphone is closed all the same
            self.ctx.speech_ptt(False)
            self.ctx.voice.talk(False)
            self.seen.emit("Transmitter let go: the radio is no longer connected.")

    def _rig_state(self, st) -> None:
        if self._down:
            if st.ptt:
                self._keyed = True
            elif self._keyed:                        # unkeyed by something else (the TX watchdog): close the microphone
                self._down = self._keyed = False
                self.ctx.speech_ptt(False)
                self.ctx.voice.talk(False)
                self.seen.emit("The radio stopped transmitting by itself (the transmit time limit?). Let the foot "
                               "switch go and press it again.")


def _drop_native(native) -> None:
    app = QApplication.instance()
    if app is not None:
        app.removeNativeEventFilter(native)


def of(ctx) -> Knob | None:
    return getattr(ctx, "knob", None)


def install(ctx, window) -> Knob:
    """Once, after the main window is made: from then on the learned keys are listened for
    (only while SETUP's switch is on)."""
    knob = of(ctx)
    if knob is None:
        knob = ctx.knob = Knob(ctx, window)
    return knob


class KnobDialog(QDialog):
    """SETUP's window for the knob and the foot switch: the switch, the four keys to learn, the step,
    and a line that says what the program sees while the operator tries them."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        win = parent.window() if parent else None
        self.knob = of(ctx) or install(ctx, win or self)
        self.on_btn = button("", checkable=True)
        self.on_btn.clicked.connect(lambda: self.knob.set_enabled(self.on_btn.isChecked()))
        self.step = TouchCombo()
        self.step.setMinimumWidth(150)
        self.step.activated.connect(lambda _: ctx.set("knob_step", int(self.step.currentData())))
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.on_btn, 1)
        top.addLayout(field("STEP A CLICK", self.step))
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        self.names, self.learn_btns, self.forget_btns = {}, {}, {}
        for row, (role, text) in enumerate(ROLES.items()):
            g.addWidget(label(text, "caption"), row, 0)
            self.names[role] = label("", "value")
            g.addWidget(self.names[role], row, 1)
            self.learn_btns[role] = button("LEARN", on_click=lambda _=False, r=role: self._learn(r))
            self.learn_btns[role].setMinimumWidth(230)
            self.forget_btns[role] = button("FORGET", on_click=lambda _=False, r=role: self.knob.forget(r))
            g.addWidget(self.learn_btns[role], row, 2)
            g.addWidget(self.forget_btns[role], row, 3)
        g.setColumnStretch(1, 1)
        self.warn = label("", "note")
        self.warn.setWordWrap(True)
        self.sees = label("", "status")
        self.sees.setWordWrap(True)
        self.sees.setMinimumHeight(40)
        about = label("For dials and pedals the computer takes for a keyboard (most cheap ones). A Griffin PowerMate, "
                      "a Contour Shuttle and others that are not keyboards are not covered.", "note")
        about.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("TUNING KNOB AND FOOT SWITCH", "title"))
        lay.addLayout(top)
        lay.addLayout(g)
        lay.addWidget(self.warn)
        lay.addWidget(self.sees)
        lay.addWidget(about)
        lay.addWidget(button("CLOSE", on_click=self.accept))
        self.setMinimumWidth(min(700, win.width() - 60) if win else 700)
        if win:
            self.setMaximumHeight(win.height())
        self.knob.changed.connect(self._show)
        self.knob.seen.connect(self.sees.setText)
        ctx.rig.connectionChanged.connect(self._show)
        self.sees.setText("Turn the dial or press the foot switch: what the program sees is shown here.")
        self._show()

    def _learn(self, role: str) -> None:
        self.knob.learn(None if self.knob.learning == role else role)

    def _show(self, *_a) -> None:
        knob, on = self.knob, self.knob.enabled
        keys = knob.keys()
        self.on_btn.setChecked(on)
        self.on_btn.setText("KNOB AND FOOT SWITCH: ON" if on else "KNOB AND FOOT SWITCH: OFF")
        rig = self.ctx.rig
        steps = tuple(sorted(rig.steps)) if rig.connected and rig.steps else STEPS
        want = knob.real_step()
        self.step.blockSignals(True)
        self.step.clear()
        for hz in sorted(set(steps) | {want}):
            self.step.addItem(step_text(hz), hz)
        self.step.select_data(want)
        self.step.blockSignals(False)
        for role in ROLES:
            waiting = knob.learning == role
            e = keys.get(role)
            self.names[role].setText("..." if waiting else e["name"] if e else "not learned")
            self.learn_btns[role].setText(f"{ASK[role]} NOW" if waiting else "LEARN")
            self.learn_btns[role].setEnabled(knob.learning in (None, role))
            self.forget_btns[role].setEnabled(bool(e) and knob.learning is None)
        if knob.learning:
            text = f"{ASK[knob.learning].capitalize()} now, once. Esc, or the button again, stops waiting."
        elif knob.note:
            text = knob.note
        elif on:
            text = ("ON: the learned keys tune and key the radio from any page, and do nothing else in Hertzmes. "
                    "The foot switch transmits for as long as it is held.")
        else:
            text = "OFF: the learned keys are ordinary keys. LEARN each one, then switch this on."
        self.warn.setText(text)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.accept()
        else:
            super().keyPressEvent(e)

    def done(self, result):
        self.knob.learn(None)
        try:
            self.knob.changed.disconnect(self._show)
            self.knob.seen.disconnect(self.sees.setText)
            self.ctx.rig.connectionChanged.disconnect(self._show)
        except (RuntimeError, TypeError):
            pass
        super().done(result)
