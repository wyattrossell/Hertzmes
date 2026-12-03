"""A handheld on a sound interface that keys by its own chip (a Digirig Lite) in the real UI: what
SETUP > RADIOS offers for it, AUTO-DETECT finding it, and the RIG page's PTT moving the interface's pin.
The interface, the sound devices and the serial ports are all stand-ins: nothing connected to this
computer is listed, opened or keyed."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_lite_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])       # before the tests' stand-ins are imported: they would start Qt without a screen
app.setStyle("Fusion")

from hertzmes import audio
from hertzmes.rig import cm108, detect
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_setup import LITE_HINT, MANUAL_HINT
from tests.test_cm108 import LITE, MOBILE, OFF, System

# ---- the stand-ins, in place before anything of the program runs -----------------------------------------------------
lite = cm108.Device(LITE.path, LITE.vid, LITE.pid, LITE.container, ("Microphone (LITE STAND-IN)", "Speakers (LITE STAND-IN)"))
mobile = cm108.Device(MOBILE.path, MOBILE.vid, MOBILE.pid, MOBILE.container,
                      ("Microphone (MOBILE STAND-IN)", "Speakers (MOBILE STAND-IN)"))
system = System(lite)
cm108.backend = system
ports = []                                           # the serial ports "connected"
detect.list_ports = lambda: list(ports)
detect.scan = lambda progress=lambda s: None, cancel=lambda: False: []       # nothing answers CAT
audio.list_devices = lambda: (["Laptop mic", "Microphone (MOBILE STAND-IN)", "Microphone (LITE STAND-IN)"],
                              ["Laptop speaker", "Speakers (MOBILE STAND-IN)", "Speakers (LITE STAND-IN)"])

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")

win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
m = int(ctx.settings.get("edge_margin"))


def pump(sec=0.2):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def until(cond, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out: " + what)


def inside(w, what):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= 44, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


pump(0.3)
assert (win.width(), win.height()) == (853, 533), (win.width(), win.height())

# ---- SETUP > RADIOS: a new handheld, with the interface connected ----------------------------------------------------
win.show_page("SETUP")
tab = win.setup_page.tabs.widget(0)
tab._new()
tab.maker.select_data("Generic")
tab._maker_changed(select="handheld-k1")
tab._model_changed(apply_defaults=True)
pump(0.2)
assert tab.ptt.currentData() == "cm108", tab.ptt.currentData()      # the interface has no serial port: its own pin
assert tab.status.text() == LITE_HINT
assert tab.audio_in.currentData() == "Microphone (LITE STAND-IN)" and tab.audio_out.currentData() == "Speakers (LITE STAND-IN)"
assert not tab.port.isEnabled() and not tab.ptt_port.isEnabled() and not tab.baud.isEnabled()
assert (win.width(), win.height()) == (853, 533), "the hint made the window grow"
for w, what in ((tab.ptt, "PTT METHOD"), (tab.audio_in, "AUDIO FROM RADIO"), (tab.audio_out, "AUDIO TO RADIO"),
                (tab.scan_btn, "AUTO-DETECT")):
    inside(w, what)
tab.name.setText("HT")
p = tab._form_preset()
assert p is not None and (p.model_id, p.ptt, p.port, p.ptt_port) == ("handheld-k1", "cm108", "", "")
win.grab().save(os.path.join(out, "setup_lite.png"))

# RTS keying is still on offer (a Digirig Mobile), and then it wants its port
tab.ptt.select_data("rts")
tab._ptt_changed()
assert tab.port.isEnabled() and tab.ptt_port.isEnabled()
notes.clear()
assert tab._form_preset() is None and told("serial port", "error")
# the pin without the sound devices: which interface would it be?
tab.ptt.select_data("cm108")
tab._ptt_changed()
tab.audio_in.select_data("")
tab.audio_out.select_data("")
notes.clear()
assert tab._form_preset() is None and told("two sound devices", "error")

# with a Digirig Mobile's serial chip connected nothing is assumed: RTS as before
ports.append(detect.PortInfo("COM98", "CP210x", "X", 0x10C4, 0xEA60))
system.devs.append(mobile)
tab._new()
tab.maker.select_data("Generic")
tab._maker_changed(select="handheld-k1")
tab._model_changed(apply_defaults=True)
assert tab.ptt.currentData() == "rts" and tab.status.text() == MANUAL_HINT
ports.clear()
system.devs.remove(mobile)

# ---- AUTO-DETECT: no radio answers CAT, but the interface is there ---------------------------------------------------
tab._scan()
until(lambda: "keys by itself" in tab.status.text(), 5, "auto-detect offers the handheld")
assert tab.name.text() == "HANDHELD" and tab.model.currentData() == "handheld-k1" and tab.ptt.currentData() == "cm108"
assert tab.audio_in.currentData() == "Microphone (LITE STAND-IN)" and tab.audio_out.currentData() == "Speakers (LITE STAND-IN)"
assert "LITE STAND-IN" in tab.status.text()
pump(0.2)
assert (win.width(), win.height()) == (853, 533), "the auto-detect message made the window grow"
inside(tab.scan_btn, "AUTO-DETECT after the message")
win.grab().save(os.path.join(out, "setup_lite_found.png"))
assert not system.wrote, "looking for the interface wrote to it"

# ---- SAVE + CONNECT, and the RIG page's PTT moves the pin -------------------------------------------------------------
audio.default_output = lambda: "Speakers (LITE STAND-IN)"     # Windows has made the interface its own speaker
notes.clear()
tab._save(True)
until(lambda: ctx.rig.connected and ctx.rig.preset.name == "HANDHELD", 4, "handheld connected")
until(lambda: told("default speaker", "error"), 2, "warned that Windows' sounds go to the radio")
assert "keys the radio by itself" in told("default speaker", "error")[0]
audio.default_output = lambda: "Laptop speaker"
assert system.wrote == [(lite.path, OFF)]            # opened with the pin low
assert "HANDHELD" in ctx.presets.names() and ctx.presets.get("HANDHELD").ptt == "cm108"
win.show_page("RIG")
rp = win.rig_page
pump(0.3)
shown = [n for n, b in rp.band_btns.items() if b.isEnabled()]
assert shown == ["2m", "70cm"], shown                # a handheld's bands only
rp.band_btns["2m"].click()
until(lambda: 144_000_000 <= ctx.rig.state.freq <= 148_000_000, 3, "2 m noted")
rp.ptt.pressed.emit()
until(lambda: system.pin(lite.path) and ctx.rig.state.ptt, 3, "pin high with PTT")
pump(0.3)
assert rp.ptt.text() == "ON AIR"
win.grab().save(os.path.join(out, "rig_lite_tx.png"))
rp.ptt.released.emit()
until(lambda: not system.pin(lite.path) and not ctx.rig.state.ptt, 3, "pin low again")
# keyed, then the radio is disconnected: never left keyed
rp.ptt.pressed.emit()
until(lambda: system.pin(lite.path), 3, "keyed again")
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected and not system.pin(lite.path) and system.handles[-1].closed, 3, "unkeyed on disconnect")
rp.ptt.released.emit()
pump(0.2)

# ---- the interface is unplugged: connecting says so -------------------------------------------------------------------
system.devs.clear()
notes.clear()
ctx.rig.connect_preset(ctx.presets.get("HANDHELD"))
until(lambda: told("No sound interface", "error"), 4, "missing interface reported")
assert not ctx.rig.connected

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
