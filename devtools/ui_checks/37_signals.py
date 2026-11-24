"""MORE > SIGNALS: the signal identification database (the one Artemis uses). Fetched with a stand-in
for the internet (nothing leaves this computer), then searched by frequency and width, by a signal
chosen on the SCAN page, and by words; a signal's waterfall picture is fetched when it is looked at."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_sig_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QBuffer, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import scan, sigid
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests import test_sigid

# a real picture for the stand-in to serve
img = QImage(400, 200, QImage.Format_RGB32)
img.fill(QColor("#204080"))
buf = QBuffer()
buf.open(QBuffer.WriteOnly)
img.save(buf, "PNG")
PNG = bytes(buf.data())
plain = test_sigid.fake_fetch()


def fetch(url, timeout=20.0):
    return PNG if url.endswith("media/1.png") else plain(url, timeout)


app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t[:140], flush=True)))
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


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def press(action, accept=True):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
        dlg.accept() if accept else dlg.reject()
    QTimer.singleShot(300, run)
    action()


# ---- ten tiles behind MORE still fit, and the page with nothing fetched yet ------------------------------------------
assert win.size().toTuple() == (853, 533)
win.more_btn.click()
pump(0.3)
for name in ("PROP", "GRID", "MAP", "PICTURES", "FOX", "REPEATERS", "SIGNALS", "ROTOR", "SETUP"):
    b = win.nav.button(win.page_index[name])
    p = b.mapTo(win, QPoint(0, 0))
    assert b.isVisible() and b.height() >= 44 and p.y() + b.height() <= win.height() - m, (name, p, b.size())
win.grab().save(os.path.join(out, "more_tiles.png"))
win.nav.button(win.page_index["SIGNALS"]).click()
pump(0.4)
sp = win.signals_page
sp.fetch = fetch                                     # nothing in this check reaches the internet
assert win.stack.currentWidget() is sp
for w in sp.findChildren(QPushButton) + sp.findChildren(QLineEdit):
    p = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible() and w.height() >= 44 and p.x() >= m and p.x() + w.width() <= win.width() - m \
        and p.y() + w.height() <= win.height() - m, (getattr(w, "text", lambda: "")(), p, w.size())
assert sp.get_btn.text() == "GET THE DATABASE" and "not on this computer yet" in sp.status.text()
sp.freq.setText("14.230")
sp.search()
assert sp.list.count() == 0                          # nothing to search yet

# ---- fetching it: asked first, and declining does nothing -----------------------------------------------------------------
press(sp.get_btn.click, accept=False)
pump(0.3)
assert not plain.asked and sp.db.signals == []
press(sp.get_btn.click)
until(lambda: len(sp.db.signals) == 4, 5, "the database was fetched")
pump(0.3)
assert told("Signal database fetched: 4 kinds of signal") and sp.get_btn.text() == "UPDATE THE DATABASE"
assert "4 kinds of signal" in sp.status.text() and "Signal Identification Wiki" in sp.status.text()
assert os.path.exists(os.path.join(home, "sigid", "signals.json"))

# ---- by frequency and width ----------------------------------------------------------------------------------------------
assert sp.list.count() == 2                          # 14.230 was still typed: two kinds of signal are found there
sp.width.setText("2.4")                              # its width tells them apart
sp.search()
assert sp.list.count() == 1 and sp.list.item(0).text().startswith("Single Sideband Voice")
assert "Found on: 3 MHz to 30 MHz" in sp.detail.toPlainText() and "Modulation: AM" in sp.detail.toPlainText()
until(lambda: sp.picture.pixmap() is not None and not sp.picture.pixmap().isNull(), 4, "its waterfall picture")
assert os.path.exists(os.path.join(home, "sigid", "pictures", "102.png"))
win.grab().save(os.path.join(out, "signals.png"))
sp.freq.setText("14.074")
sp.width.setText("0.05")
sp.search()
assert sp.list.item(0).text().startswith("FT8")
pump(0.3)
assert "No picture of this one" in sp.picture.text()
sp.freq.setText("abc")
sp.search()
assert told("as numbers", "error")

# ---- from the SCAN page's chosen signal, from the radio, and by words -------------------------------------------------------
sp.from_scan()
assert told("Nothing is chosen on the SCAN page", "error")
win.scan_page.selected = scan.Signal(162_475_000.0, 15_000.0, -40.0, 30.0)
sp.from_scan()
assert sp.freq.text() == "162.4750" and sp.width.text() == "15.0" and sp.list.count() == 1
assert sp.list.item(0).text().startswith("NOAA Weather Radio") and "Where: United States" in sp.detail.toPlainText()
sp.from_radio()
assert told("No radio is connected", "error")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
sp.width.setText("")
sp.from_radio()
assert sp.freq.text() == "14.0740" and sp.list.count() >= 2
sp.freq.setText("")
sp.words.setText("time")
sp.search()
assert [sp.list.item(i).text().split("   ")[0] for i in range(sp.list.count())] == ["WWV Time Signal"]
sp.words.setText("zzzz")
sp.search()
assert sp.list.count() == 0 and "Nothing in the database fits" in sp.detail.toPlainText()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
