"""The REPEATERS page's offline directory in the real UI: the RepeaterBook button, importing a list the
operator exported (made-up files here, in RepeaterBook's field names and in CHIRP's layout), searching
it by town, callsign, frequency and band with the nearest first, and keeping one in MY LIST. No browser
is opened, nothing is fetched, and the real data folder is not touched."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_rpt_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QFileDialog

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import rptdir, winsound
from hertzmes.rig import cm108
from hertzmes.ui import pages_repeaters
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests import test_rptdir as samples

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77xd")                           # London, Kentucky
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


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def rows():
    return [rp.list.item(i).text() for i in range(rp.list.count())]


def write(name, text):
    path = os.path.join(out, name)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


win.show_page("REPEATERS")
rp = win.stack.currentWidget()
pump(0.4)
opened = []
rp.open_url = opened.append

# ---- MY LIST is what the page opens on, as before; the two new buttons are there ------------------------------------------
assert not rp.in_directory() and not rp.search.isVisible() and rp.name_btn.text() == "NAME"
for w, what in ((rp.view, "which list"), (rp.web_btn, "REPEATERBOOK"), (rp.import_btn, "IMPORT A FILE"),
                (rp.find_btn, "FIND REPEATERS"), (rp.write_btn, "WRITE TO THE RADIO"), (rp.clear_btn, "FORGET ALL")):
    inside(w, what)
assert (win.width(), win.height()) == (853, 533)

# ---- REPEATERBOOK opens the website: nothing about the operator is in the address -------------------------------------------
rp.web_btn.click()
assert opened == ["https://www.repeaterbook.com/"], opened
assert told("EXPORT (CSV or CHIRP), then IMPORT A FILE") and told("may not be passed on")

# ---- the directory before anything is imported says how to fill it --------------------------------------------------------
rp.view.select_data(pages_repeaters.DIRECTORY)
rp.view.activated.emit(rp.view.currentIndex())
assert rp.in_directory() and rp.search.isVisible() and rows() == [] and "sign in" in rp.status.text()
assert rp.name_btn.text() == "KEEP IN MY LIST" and rp.clear_btn.text() == "EMPTY IT" and not rp.del_btn.isEnabled()

# ---- IMPORT A FILE: a list in RepeaterBook's field names, with places ---------------------------------------------------
picks = [write("not a list.csv", "hello\nworld\n"), write("kentucky.csv", samples.BOOK)]
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (picks.pop(0), ""))
rp.import_btn.click()                                    # something that is not a repeater list: refused in plain words
assert told("Not imported", "error") and rows() == []
rp.import_btn.click()
got = rows()
print("\n".join(got), flush=True)
assert len(got) == 3 and told("3 repeaters added and 0 brought up to date from kentucky.csv")
assert told("Data courtesy of RepeaterBook.com")
assert got[0].split()[0] == "146.9400" and "KY4LC" in got[0] and "London" in got[0]      # the nearest first: it is in town
assert "W4ABC" in got[1] and "N4XYZ" in got[2]           # then Corbin (20 km), then Somerset (46 km)
assert all(len(t) <= 60 for t in got) and "mi" in got[1] and "km" in got[1]
assert "3 repeaters from kentucky.csv (3)" in rp.status.text()
for w, what in ((rp.search, "the search box"), (rp.dir_band, "the band box")):
    inside(w, what, least=40)
assert (win.width(), win.height()) == (853, 533)
win.grab().save(os.path.join(out, "repeater_directory.png"))

# ---- looking one up: by town, callsign, frequency and band ----------------------------------------------------------------
rp.search.setText("corbin")
assert len(rows()) == 1 and "W4ABC" in rows()[0]
rp.list.setCurrentRow(0)
text = rp.status.text()
print(text, flush=True)
assert "W4ABC on 444.1000 MHz, shift +5.000 MHz" in text and "DCS 023" in text and "Corbin, Whitley, Kentucky" in text
assert "away toward" in text and "CLOSED" in text and "From kentucky.csv" in text
rp.search.setText("n4x")
assert len(rows()) == 1 and "N4XYZ" in rows()[0]
rp.search.setText("146.94")
assert len(rows()) == 1 and "KY4LC" in rows()[0]
rp.search.setText("")
rp.dir_band.select_data("70 cm")
rp.dir_band.activated.emit(rp.dir_band.currentIndex())
assert len(rows()) == 1 and "444.1000" in rows()[0]
rp.dir_band.select_data("")
rp.dir_band.activated.emit(0)
assert len(rows()) == 3

# ---- a second file (CHIRP's layout): the same repeater is brought up to date, not doubled --------------------------------
picks.append(write("chirp export.csv", samples.CHIRP))
rp.import_btn.click()
assert told("brought up to date from chirp export.csv (CHIRP layout)"), [t for _, t in notes][-1]
calls = [t for t in rows() if "KY4LC" in t]
assert len(calls) == 1, calls                            # still one KY4LC on 146.940
assert len(rp.directory.items) > 3 and len(rp.directory.sources()) == 2
# it is all still there when the program is started again
assert len(rptdir.Directory().items) == len(rp.directory.items)

# ---- KEEP IN MY LIST: from there it can be written to a radio or saved for a handheld ----------------------------------------
rp.search.setText("ky4lc")
rp.list.setCurrentRow(0)
rp.name_btn.click()
assert [(r.out, r.offset, r.tone, r.name) for r in rp.book.items] == [(146_940_000, -600_000, 100.0, "KY4LC")]
assert told("is in MY LIST now, with its shift and tone 100.0 Hz")
rp.name_btn.click()                                      # twice: still one
assert len(rp.book.items) == 1
rp.view.select_data(pages_repeaters.MINE)
rp.view.activated.emit(rp.view.currentIndex())
assert len(rows()) == 1 and "146.9400" in rows()[0] and not rp.search.isVisible() and rp.del_btn.isEnabled()

# ---- EMPTY IT removes what was imported (the files themselves are the operator's) -----------------------------------------
rp.view.select_data(pages_repeaters.DIRECTORY)
rp.view.activated.emit(rp.view.currentIndex())
pages_repeaters.confirm = lambda *a, **k: True
rp.clear_btn.click()
assert rows() == [] and not rptdir.Directory().items and os.path.exists(os.path.join(out, "kentucky.csv"))
assert len(rp.book.items) == 1                           # MY LIST is not the directory: it stays

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
