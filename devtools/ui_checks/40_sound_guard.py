"""Windows' default speaker and microphone kept off the radio, in the real UI: the computer's own
devices remembered, the default put back when Windows gives it to a radio's interface, the window that
asks when nothing is remembered, the pickers and the switch in SETUP > STATION, and a radio's sound
devices filled in by AUTO-DETECT. Windows itself, the sound devices, the interface and the serial ports
are all stand-ins: nothing on this computer is read or changed."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_sound_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])       # before the tests' stand-ins are imported: they would start Qt without a screen
app.setStyle("Fusion")

from hertzmes import audio, winsound
from hertzmes.rig import cm108, detect
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.sound_ui import OwnSoundDialog
from tests import test_cm108, test_winsound as tw

# ---- the stand-ins, in place before anything of the program runs -----------------------------------------------------
system = tw.System(tw.ALL, out=tw.SPK, mic=tw.MIC)
winsound.backend = system
interface = cm108.Device("hid-digirig", 0x0D8C, 0x0012, "box-digirig", (tw.RIG_IN.name, tw.RIG_OUT.name))
cm108.backend = test_cm108.System(interface)
detect.list_ports = lambda: []
audio.list_devices = lambda: ([e.name for e in tw.ALL if e.flow == tw.IN], [e.name for e in tw.ALL if e.flow == tw.OUT])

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


def in_dialog(body, after=300):
    """Run body(dialog) once the window that asks has opened (it blocks until answered)."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, OwnSoundDialog) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


pump(0.3)
assert not ctx._sound_on and not system.changes      # nothing is looked at until the program says so

# ---- the program is up: a sane default is remembered, nothing changed -----------------------------------------------
ctx.apply_sound_guard()
assert ctx.settings.get("own_speaker") == tw.SPK.name and ctx.settings.get("own_microphone") == tw.MIC.name
assert not system.changes and not notes

# ---- SETUP > STATION: the pickers and the switch ---------------------------------------------------------------------
win.show_page("SETUP")
tabs = win.setup_page.tabs
station = next(tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i) == "STATION")
tabs.setCurrentWidget(station)
pump(0.3)
spk, mic = station.own[tw.OUT], station.own[tw.IN]
assert spk.currentData() == tw.SPK.name and mic.currentData() == tw.MIC.name
shown = [spk.itemData(i) for i in range(spk.count())]
assert shown == ["", tw.SPK.name, tw.STEAM.name], shown              # never the radio's interface; real ones first
assert station.guard.isChecked()
for w, what in ((spk, "THIS COMPUTER'S SPEAKER"), (mic, "THIS COMPUTER'S MICROPHONE"), (station.guard, "WINDOWS SOUND"),
                (station.license, "LICENSE CLASS")):
    inside(w, what)
assert (win.width(), win.height()) == (853, 533)
win.grab().save(os.path.join(out, "station_sound.png"))

# ---- the interface is plugged in and Windows makes it the default: put back, and said --------------------------------
system.defaults.update({tw.OUT: tw.RIG_OUT.id, tw.IN: tw.RIG_IN.id})
ctx.sound_guard()
assert system.changes == [tw.SPK.name, tw.MIC.name]
assert told("default speaker. Hertzmes has put it back to " + tw.SPK.name) and told("default microphone")
notes.clear()
ctx.sound_guard()
assert not notes and len(system.changes) == 2        # nothing more to do or say

# ---- nothing remembered: the operator is asked, once ----------------------------------------------------------------
ctx.set("own_speaker", "")
system.defaults[tw.OUT] = tw.RIG_OUT.id
seen = {}


def answer(dlg):
    seen["rows"] = [dlg.list.item(i).text() for i in range(dlg.list.count())]
    seen["fits"] = dlg.width() <= win.width() and dlg.height() <= win.height() and dlg.ok.height() >= 44
    dlg.grab().save(os.path.join(out, "which_speaker.png"))
    dlg.ok.click()


in_dialog(answer)
ctx.sound_guard()                                    # opens the window and waits for the answer
assert seen["rows"] == [tw.SPK.name, tw.STEAM.name] and seen["fits"], seen
assert ctx.settings.get("own_speaker") == tw.SPK.name and system.changes[-1] == tw.SPK.name
assert told("is now this computer's speaker")
ctx.sound_guard()                                    # the next look (the timer's) finds it settled
# "NOT NOW" leaves everything as it is, and it is not asked again while nothing has changed
ctx.set("own_speaker", "")
system.defaults[tw.OUT] = tw.RIG_OUT.id
before = len(system.changes)
in_dialog(lambda dlg: dlg.reject())
ctx.sound_guard()
ctx.sound_guard()                                    # no second window (it would hang this check)
assert len(system.changes) == before and not ctx.settings.get("own_speaker")

# ---- the picker in SETUP does the same by hand -----------------------------------------------------------------------
station._fill_own()
spk.select_data(tw.STEAM.name)
station._own_chosen(tw.OUT)
assert system.changes[-1] == tw.STEAM.name and ctx.settings.get("own_speaker") == tw.STEAM.name
spk.select_data(tw.SPK.name)
station._own_chosen(tw.OUT)
assert winsound.default(tw.OUT) == tw.SPK and spk.currentData() == tw.SPK.name

# ---- switched off: only a warning ------------------------------------------------------------------------------------
notes.clear()
station.guard.click()
assert not ctx.settings.get("sound_guard") and told("leaves Windows' default sound devices alone")
system.defaults[tw.OUT] = tw.RIG_OUT.id
before = len(system.changes)
ctx.sound_guard()
assert len(system.changes) == before and told("KEEP OFF THE RADIO", "error")
station.guard.click()                                # and on again: it is put right at once
assert ctx.settings.get("sound_guard") and system.changes[-1] == tw.SPK.name and winsound.default(tw.OUT) == tw.SPK

# ---- VOICE and the like use the computer's own devices by name -------------------------------------------------------
assert ctx.own_sound(tw.OUT) == tw.SPK.name and ctx.own_sound(tw.IN) == tw.MIC.name
ctx.set("own_microphone", "Headset (not plugged in)")
assert ctx.own_sound(tw.IN) == ""                    # not there: whatever Windows' default is

# ---- SETUP > RADIOS: a radio found by AUTO-DETECT gets the interface's sound devices ---------------------------------
radios = tabs.widget(0)
tabs.setCurrentWidget(radios)
pump(0.2)
radios._scan_done([detect.Detection("COM98", "yaesu", 38400, "yaesu-ft891", "Yaesu FT-891", 0, "stand-in", "X1", "0")])
assert radios.model.currentData() == "yaesu-ft891" and radios.ptt.currentData() == "cat"
assert radios.audio_in.currentData() == tw.RIG_IN.name and radios.audio_out.currentData() == tw.RIG_OUT.name
assert "sound devices are filled in" in radios.status.text(), radios.status.text()
pump(0.2)
assert (win.width(), win.height()) == (853, 533)
inside(radios.scan_btn, "AUTO-DETECT")
win.grab().save(os.path.join(out, "radios_sound_filled.png"))
# with two interfaces connected nothing is guessed
cm108.backend.devs.append(cm108.Device("hid-other", 0x0D8C, 0x0012, "box-other", ("Microphone (2- USB Audio Device)",)))
radios._scan_done([detect.Detection("COM98", "yaesu", 38400, "yaesu-ft891", "Yaesu FT-891", 0, "stand-in", "X1", "0")])
assert not radios.audio_in.currentData() and "Choose its two sound devices" in radios.status.text()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
