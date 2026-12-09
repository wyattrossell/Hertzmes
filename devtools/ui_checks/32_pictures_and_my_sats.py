"""The PICTURES page (fax, Meteor and SSTV pictures in one list, shown, zoomed, deleted) and MY FREQUENCIES
for a satellite in the SAT page's transponder window."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_pics_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import sat
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_track import SatRadio
from hertzmes.ui.widgets import FormDialog
from tests.test_sat import ISS_TLE

sat.tle_cache_path().write_text(ISS_TLE)
app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("grid", "EM76")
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


def answer(action, fill=None, button_text=None):
    def press():
        shown = [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()]
        # the form opened over the transponder window when there is one, else whatever asks (DELETE?)
        dlg = next((w for w in shown if isinstance(w, FormDialog)), shown[0]) if fill else shown[0]
        if fill:
            for key, text in fill.items():
                dlg.edits[key].setText(text)
        dlg.accept()
    QTimer.singleShot(300, press)
    action()


# ---- pictures, from the three places they are kept -----------------------------------------------------------
folders = {k: Path(out) / k for k in ("fax", "meteor", "sstv")}
for i, (kind, colour, size) in enumerate((("fax", "#808080", (1809, 300)), ("meteor", "#3a6ea5", (1568, 400)),
                                          ("sstv", "#c0392b", (320, 256)))):
    folders[kind].mkdir()
    img = QImage(*size, QImage.Format_RGB32)
    img.fill(QColor(colour))
    path = folders[kind] / f"{kind}.png"
    img.save(str(path))
    os.utime(path, (1_800_000_000 + i * 60, 1_800_000_000 + i * 60))     # sstv newest, fax oldest
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["PICTURES"])
assert tile.isVisible() and tile.height() >= 56
last = win.nav.button(win.page_index["SETUP"])
assert last.mapTo(win, QPoint(0, 0)).y() + last.height() <= win.height() - m, "a MORE tile runs off the screen"
pp = win.pictures_page
pp.folders = folders
tile.click()
pump(0.4)
rows = [pp.list.item(i).text() for i in range(pp.list.count())]
print(rows, "|", pp.info.text(), flush=True)
assert len(rows) == 3 and rows[0].endswith("SSTV") and rows[1].endswith("METEOR") and rows[2].endswith("WEATHER FAX")
assert pp.info.text().startswith("320 x 256") and pp.view.image is not None
for b in (pp.delete_btn, pp.folder_btn):
    p = b.mapTo(win, QPoint(0, 0))
    assert b.height() >= 44 and p.y() + b.height() <= win.height() - m
pp.list.setCurrentRow(1)
pump(0.2)
assert pp.info.text().startswith("1568 x 400")
pp._zoom(2.0)
pp._zoom(2.0)
assert pp.view.zoom == 4.0
pp._zoom(0)
assert pp.view.zoom == 1.0
win.grab().save(os.path.join(out, "pictures.png"))
pp.list.setCurrentRow(2)
pump(0.2)
answer(pp.delete_btn.click)
pump(0.2)
assert not (folders["fax"] / "fax.png").exists() and pp.list.count() == 2

# ---- my own frequencies for a satellite -----------------------------------------------------------------------
win.show_page("SAT")
sp = win.stack.currentWidget()
row = next(i for i in range(sp.list.count()) if sp.list.item(i).text() == "SO-50")
sp.list.setCurrentRow(row)
pump(0.3)
assert sp.tp.label == "FM REPEATER"


def in_the_window(fill):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, SatRadio) and w.isVisible())
        answer(lambda: next(b for b in dlg.findChildren(type(sp.radio_btn)) if b.text() == "MY FREQUENCIES").click(),
               fill)
        assert dlg.chosen is not None and (dlg.chosen.label == sat.MINE) == bool(fill["down"]), dlg.chosen
        print(dlg.info.text(), flush=True)
        dlg.accept()
    return run


QTimer.singleShot(300, in_the_window({"down": "436.8000", "up": "145.8550", "tone": "88.5", "mode": "FM"}))
sp._radio()
pump(0.3)
assert ctx.settings.get("sat_custom")["SO-50"] == {"down": 436_800_000, "up": 145_855_000, "tone": 88.5, "mode": "FM"}
assert sp.tp.label == sat.MINE and sp.radio_btn.text() == "MY FREQUENCIES   TONE 88.5"
pump(1.2)
assert sp.vals["rx"].text().startswith("436.") and sp.vals["tx"].text().startswith("145.8")
QTimer.singleShot(300, in_the_window({"down": "", "up": "", "tone": "", "mode": "FM"}))     # forget them
sp._radio()
pump(0.3)
assert "SO-50" not in (ctx.settings.get("sat_custom") or {}) and sp.tp.label == "FM REPEATER"

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
