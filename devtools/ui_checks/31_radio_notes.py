"""Notes for each radio: written in SETUP > RADIOS, kept with the preset, shown by NOTES on the RIG page,
and given once per connection when the DIGI page is opened."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_notes_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes.rig.presets import PresetStore
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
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


def told(word):
    return [t for l, t in notes if l == "info" and word in t]


TEXT = "Menu 31 DATA SPEED 1200; squelch fully open; power 10 W."
rp = win.rig_page
assert not rp.notes_btn.isEnabled()                  # no notes yet
tl = rp.notes_btn.mapTo(win, QPoint(0, 0))
assert rp.notes_btn.height() >= 44 and tl.y() >= m and tl.x() + rp.notes_btn.width() <= win.width() - m

# ---- written in SETUP > RADIOS ---------------------------------------------------------------------------------
win.show_page("SETUP")
radios = win.setup_page.tabs.widget(0)
win.setup_page.tabs.setCurrentIndex(0)
radios.list.setCurrentRow(0)
pump(0.3)
assert radios.notes.isVisible() and radios.notes.toPlainText() == ""
tl = radios.notes.mapTo(win, QPoint(0, 0))
assert tl.y() + radios.notes.height() <= win.height() - m, "the notes box runs off the screen"
for b in (radios.scan_btn,):
    bl = b.mapTo(win, QPoint(0, 0))
    assert bl.y() + b.height() <= win.height() - m, "the SAVE row was pushed off the screen"
radios.notes.setPlainText(TEXT)
radios._save()
assert PresetStore().get("SIMULATOR").notes == TEXT
win.grab().save(os.path.join(out, "radio_notes_setup.png"))
radios.list.setCurrentRow(-1)
radios.list.setCurrentRow(0)
pump(0.2)
assert radios.notes.toPlainText() == TEXT            # shown again when the radio is chosen

# ---- NOTES on the RIG page -------------------------------------------------------------------------------------
win.show_page("RIG")
pump(0.2)
assert rp.notes_btn.isEnabled()
seen = {}


def read_it():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
    from PySide6.QtWidgets import QLabel
    seen["text"] = " ".join(l.text() for l in dlg.findChildren(QLabel))
    dlg.grab().save(os.path.join(out, "radio_notes_rig.png"))
    dlg.accept()


QTimer.singleShot(300, read_it)
rp.notes_btn.click()
assert TEXT in seen["text"] and "NOTES: SIMULATOR" in seen["text"], seen

# ---- once per connection on the DIGI page ------------------------------------------------------------------------
rp.connect_selected()
until(lambda: ctx.rig.connected, 3, "connected")
win.show_page("DIGI")
until(lambda: told("Before digital modes on SIMULATOR"), 3, "the reminder")
assert told(TEXT)
win.show_page("RIG")
win.show_page("DIGI")
pump(0.5)
assert len(told("Before digital modes")) == 1        # not every time the page is opened
rp._toggle_connect()
until(lambda: not ctx.rig.connected, 3, "disconnected")
rp.connect_selected()
until(lambda: ctx.rig.connected, 3, "connected again")
win.show_page("DIGI")
until(lambda: len(told("Before digital modes")) == 2, 3, "the reminder again for the new connection")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
