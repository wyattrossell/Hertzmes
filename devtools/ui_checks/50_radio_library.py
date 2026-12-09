"""The radio library, favourites, and the settings for old and unusual radios, in the real UI.

SETUP > RADIOS: FIND RADIO searches several hundred radios; a radio only Hamlib knows is
connected through a rigctld the program starts (here a stand-in: tests/fake_rigctld.py, on a
serial port that does not exist); ADVANCED holds what an old radio needs; a radio that has
connected can be made a favourite and then heads every list, on the RIG page too.
No serial port is opened and no real rigctld is run.
"""
import json
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_radios_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
LOG = os.path.join(out, "rigctld.log")
os.environ["FAKE_RIGCTLD_LOG"] = LOG
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import winsound
from hertzmes.rig import cm108, detect, hamlib_run, models
from hertzmes.rig.presets import PresetStore
from hertzmes.ui import radio_ui
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

cm108.backend = cm108._Nowhere()                 # a radio interface left plugged in is none of this check's business
winsound.backend = winsound._Nowhere()
detect.list_ports = lambda: [detect.PortInfo("COM98", "a port that does not exist", "S98")]   # the form's port list
FAKE = os.path.join(ROOT, "tests", "fake_rigctld.py")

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
STAR = radio_ui.STAR


def pump(sec=0.3):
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


def click(dlg, text):
    QTest.mouseClick(next(b for b in dlg.findChildren(QPushButton) if b.text().startswith(text) and b.isVisible()),
                     Qt.LeftButton)


def fits(dlg, name):
    assert dlg.width() <= 853 - 2 * m and dlg.height() <= 533 - 2 * m, (name, dlg.width(), dlg.height())
    for b in dlg.findChildren(QPushButton):
        if b.isVisible():
            assert b.height() >= 44 and b.width() >= 44, (name, b.text(), b.width(), b.height())
            tl = b.mapTo(dlg, QPoint(0, 0))
            assert tl.x() >= 0 and tl.x() + b.width() <= dlg.width() and tl.y() + b.height() <= dlg.height(), \
                (name, b.text())


def dialog(kind, script):
    """Run `script` on the window of that kind that is about to open."""
    def act():
        script(next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible()))
    QTimer.singleShot(300, act)


def rows(lst):
    return [lst.item(i).text() for i in range(lst.count())]


def items(combo):
    return [combo.itemText(i) for i in range(combo.count())]


seen = {}
win.show_page("SETUP")
radios = win.setup_page.tabs.widget(0)
win.setup_page.tabs.setCurrentWidget(radios)
pump(0.3)
rp = win.rig_page
assert (win.width(), win.height()) == (853, 533)
for b in radios.findChildren(QPushButton):       # every button of the form is a touch target inside the window
    if b.isVisible():
        assert b.height() >= 44 and b.width() >= 44, (b.text(), b.width(), b.height())
        right = b.mapTo(win, QPoint(0, 0)).x() + b.width()
        assert right <= 853 - m, (b.text(), right)
c = models.counts()
assert c["all"] >= 370 and len(items(radios.maker)) == c["makers"] and items(radios.maker)[0] == "Icom"

# ---- a radio that has never connected cannot be a favourite ------------------------------------------------
assert rows(radios.list) == ["SIMULATOR"] and not radios.fav_btn.isChecked()
QTest.mouseClick(radios.fav_btn, Qt.LeftButton)
assert not radios.fav_btn.isChecked() and "has not connected yet" in radios.status.text()
assert not ctx.presets.get("SIMULATOR").favorite

# ---- it connects (on the RIG page), and then it can be: there, with the star beside the list ------------------
win.show_page("RIG")
pump(0.2)
assert rp.fav_btn.isVisible() and rp.fav_btn.width() >= 44 and not rp.fav_btn.isChecked()
QTest.mouseClick(rp.fav_btn, Qt.LeftButton)      # not yet
assert not rp.fav_btn.isChecked() and any("has not connected yet" in t for _, t in notes)
QTest.mouseClick(rp.connect_btn, Qt.LeftButton)
until(lambda: ctx.rig.connected, 5, "the simulator connects")
until(lambda: ctx.presets.get("SIMULATOR").connected == time.strftime("%Y-%m-%d"), 3, "the day is noted")
QTest.mouseClick(rp.fav_btn, Qt.LeftButton)
until(lambda: ctx.presets.get("SIMULATOR").favorite, 3, "made a favourite on the RIG page")
assert rp.fav_btn.isChecked() and rp.preset.currentText().startswith(STAR + "SIMULATOR")
assert rp.preset.currentData() == "SIMULATOR" and ctx.rig.connected          # choosing a star did not disconnect
assert (win.width(), win.height()) == (853, 533)
win.grab().save(os.path.join(out, "rig_page_favorite.png"))

# ---- SETUP: the favourite is marked, and heads the maker list ---------------------------------------------------
win.show_page("SETUP")
pump(0.3)
assert rows(radios.list) == [STAR + "SIMULATOR"] and radios.fav_btn.isChecked()
assert items(radios.maker)[0] == STAR + "FAVORITES" and items(radios.maker)[1] == "Icom"
radios.maker.select_data("*favorites")
radios.maker.activated.emit(radios.maker.currentIndex())
assert items(radios.model) == [STAR + "Generic Simulator (no radio)"]
radios.maker.select_data("Generic")
radios.maker.activated.emit(radios.maker.currentIndex())
assert items(radios.model)[0] == STAR + "Simulator (no radio)"               # first under its own maker too
radios.list.setCurrentRow(-1)
radios.list.setCurrentRow(0)

# ---- FIND RADIO: the library, searched by typing -----------------------------------------------------------------
click(radios, "NEW")
pump(0.2)


def find_script(dlg):
    fits(dlg, "find radio")
    assert f"{c['all']} of {c['all']} radios" in dlg.info.text()
    assert dlg.list.item(0).text().startswith(STAR + "Generic Simulator")    # the favourite is first, and marked
    dlg.search.setText("ft 847")
    names = rows(dlg.list)
    assert names and names[0].startswith("Yaesu FT-847  (Hamlib)") and "[through Hamlib]" in names[0], names
    assert "rig number is 1001" in dlg.info.text() and "rigctld" in dlg.info.text()
    dlg.search.setText("ts 440")
    assert rows(dlg.list)[0].startswith("Kenwood TS-440S") and "[Kenwood CAT]" in rows(dlg.list)[0]
    assert "two stop bits" in dlg.info.text()
    dlg.search.setText("no such radio at all")
    assert dlg.list.count() == 0 and not dlg.use_btn.isEnabled() and "GENERIC" in dlg.info.text()
    dlg.search.setText("")
    dlg.maker.select_data("Ten-Tec")
    dlg.maker.activated.emit(dlg.maker.currentIndex())
    assert dlg.list.count() >= 10 and all(r.startswith("Ten-Tec") for r in rows(dlg.list))
    dlg.maker.select_data("")
    dlg.maker.activated.emit(dlg.maker.currentIndex())
    dlg.search.setText("ft 847")
    dlg.grab().save(os.path.join(out, "find_radio.png"))
    seen["find"] = True
    click(dlg, "USE THIS RADIO")


dialog(radio_ui.RadioPicker, find_script)
QTest.mouseClick(radios.find_btn, Qt.LeftButton)
assert seen.get("find")
assert radios.maker.currentData() == "Yaesu" and radios.model.currentData() == "hamlib-1001"
assert radios.name.text() == "FT-847" and "rig number is 1001" in radios.status.text()
assert radios.port.isEnabled() and radios.baud.isEnabled() and radios.host.isEnabled()      # a serial radio, via Hamlib
assert (win.width(), win.height()) == (853, 533)

# ---- ADVANCED: what an old radio needs ------------------------------------------------------------------------------
radios.port.select_data("COM98")
radios.baud.select_data(57600)
radios.ptt.select_data("rts")
radios.ptt.activated.emit(radios.ptt.currentIndex())
assert radios.adv_btn.text() == "ADVANCED"


def adv_script(dlg):
    fits(dlg, "advanced")
    assert "TWO STOP BITS" in dlg.ABOUT and dlg.stopbits.currentText() == "USUAL (1)"
    assert dlg.hamlib_id.placeholderText() == "1001"
    dlg.stopbits.select_data(2)
    dlg.timeout.select_data(2000)
    dlg.rts.select_data("high")                  # held on: but RTS is also the keying line (caught at SAVE)
    dlg.hamlib_id.setText("many")
    click(dlg, "OK")
    assert "whole number" in dlg.status.text() and dlg.isVisible()
    dlg.hamlib_id.setText("")
    dlg.hamlib_dir.setText(os.path.join(out, "no hamlib here"))
    click(dlg, "FIND HAMLIB")
    until(lambda: dlg.status.text() == "Not found in that folder.", 6, "rigctld not there")
    dlg.hamlib_dir.setText(FAKE)                 # the stand-in
    click(dlg, "FIND HAMLIB")
    until(lambda: "Hamlib 4.6.2 (stand-in" in dlg.status.text(), 8, "rigctld found and asked its version")
    dlg.grab().save(os.path.join(out, "advanced.png"))
    seen["adv"] = True
    click(dlg, "OK")


dialog(radio_ui.AdvancedDialog, adv_script)
QTest.mouseClick(radios.adv_btn, Qt.LeftButton)
assert seen.get("adv")
assert radios.adv_btn.text().startswith("ADVANCED ") and radios.adv_btn.text() != "ADVANCED"
assert "2 stop bits" in radios.status.text() and "RTS held on" in radios.status.text() and "waits 2 s" in radios.status.text()
assert ctx.settings.get("hamlib_dir") == FAKE and hamlib_run.where == FAKE
click(radios, "SAVE + CONNECT")                  # RTS held on AND the keying line: refused, in words
assert any("would transmit" in t for _, t in notes) and ctx.presets.get("FT-847") is None


def adv_fix(dlg):
    assert dlg.rts.currentData() == "high" and dlg.stopbits.currentData() == 2          # it opens as it was left
    dlg.rts.select_data("")
    dlg.dtr.select_data("high")
    click(dlg, "OK")


dialog(radio_ui.AdvancedDialog, adv_fix)
QTest.mouseClick(radios.adv_btn, Qt.LeftButton)
assert "DTR held on" in radios.status.text() and "RTS held on" not in radios.status.text()

# ---- it connects through a rigctld the program starts ----------------------------------------------------------------
click(radios, "SAVE + CONNECT")
until(lambda: ctx.rig.connected and ctx.rig.preset is not None and ctx.rig.preset.name == "FT-847", 15,
      "connected through rigctld")
p = ctx.presets.get("FT-847")
assert (p.model_id, p.port, p.baud, p.ptt, p.stopbits, p.timeout_ms, p.dtr, p.rts) == \
    ("hamlib-1001", "COM98", 57600, "rts", 2, 2000, "high", "")
log = [json.loads(line) for line in open(LOG, encoding="utf-8")]
argv = next(e["argv"] for e in log if "argv" in e)
assert argv[:6] == ["-m", "1001", "-r", "COM98", "-s", "57600"], argv
assert "--set-conf=stop_bits=2,dtr_state=ON" in argv and argv[argv.index("-P"):argv.index("-P") + 4] == \
    ["-P", "RTS", "-p", "COM98"], argv
until(lambda: ctx.rig.state.freq == 7_074_000, 4, "the radio's frequency is read")
ctx.rig.set_freq(14_074_000)
until(lambda: ctx.rig.state.freq == 14_074_000, 4, "tuned through rigctld")
until(lambda: p.connected != "", 3, "noted as connected")

# ---- and now it can be a favourite too: the lists put both first ------------------------------------------------------
radios.list.setCurrentRow(rows(radios.list).index("FT-847"))
QTest.mouseClick(radios.fav_btn, Qt.LeftButton)
until(lambda: ctx.presets.get("FT-847").favorite, 3, "made a favourite in SETUP")
assert rows(radios.list) == [STAR + "SIMULATOR", STAR + "FT-847"] and "is a favorite" in radios.status.text()
radios.maker.select_data("Yaesu")
radios.maker.activated.emit(radios.maker.currentIndex())
assert items(radios.model)[0] == STAR + "FT-847  (Hamlib)" and not items(radios.model)[1].startswith(STAR)
radios.maker.select_data("*favorites")
radios.maker.activated.emit(radios.maker.currentIndex())
assert items(radios.model) == [STAR + "Generic Simulator (no radio)", STAR + "Yaesu FT-847  (Hamlib)"]
click(radios, "NEW")                             # a third radio, saved but never connected, stays below them
radios.name.setText("AAA OLD RIG")
radios.maker.select_data("Kenwood")
radios.maker.activated.emit(radios.maker.currentIndex())
radios.model.select_data("kenwood-ts440s")
radios.model.activated.emit(radios.model.currentIndex())
assert radios.baud.currentData() == 4800 and "two stop bits" in radios.status.text()
radios.port.select_data("COM98")
click(radios, "SAVE")
assert rows(radios.list) == [STAR + "SIMULATOR", STAR + "FT-847", "AAA OLD RIG"]
win.grab().save(os.path.join(out, "radios_favorites.png"))
assert (win.width(), win.height()) == (853, 533)

win.show_page("RIG")
pump(0.3)
assert [t.split("   ")[0] for t in items(rp.preset)] == [STAR + "SIMULATOR", STAR + "FT-847", "AAA OLD RIG"]
assert rp.preset.currentData() == "FT-847" and rp.fav_btn.isChecked()
QTest.mouseClick(rp.fav_btn, Qt.LeftButton)      # and off again, from the RIG page
until(lambda: not ctx.presets.get("FT-847").favorite, 3, "no longer a favourite")
assert [t.split("   ")[0] for t in items(rp.preset)] == [STAR + "SIMULATOR", "FT-847", "AAA OLD RIG"]
QTest.mouseClick(rp.fav_btn, Qt.LeftButton)
until(lambda: ctx.presets.get("FT-847").favorite, 3, "a favourite again")

# ---- letting the radio go stops the rigctld that was started for it --------------------------------------------------
proc = ctx.rig._rig.t.proc
assert proc.poll() is None
QTest.mouseClick(rp.connect_btn, Qt.LeftButton)
until(lambda: not ctx.rig.connected, 5, "disconnected")
until(lambda: proc.poll() is not None, 5, "rigctld stopped")

# ---- the favourites are there when the program is next opened ----------------------------------------------------------
again = PresetStore(ctx.presets.path)
assert [(q.name, q.favorite) for q in again.ordered()] == [("SIMULATOR", True), ("FT-847", True), ("AAA OLD RIG", False)]
assert (win.width(), win.height()) == (853, 533)

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
