"""MORE > PROGRAM: radio memory channels, the way CHIRP works. A made-up CHIRP file is opened, a channel the radio
cannot take is marked, one is edited through the dialog, the list is written to the pretend TM-V71A, emptied and
read back from it, and saved as a file that reads back the same. The window must stay 853x533 throughout.
Nothing real is opened, keyed or written; files go to a scratch folder."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")
print("output folder:", out, flush=True)
home = os.path.join(out, "home_program_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from pathlib import Path
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton


def _hook(*a):
    print("".join(traceback.format_exception(*a)), flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import codeplug
from hertzmes.rig import cm108, tmv71_sim
from hertzmes import winsound
cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_program import ChannelDialog, ProgramPage

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: notes.append((l, t)))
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


def size_ok(what):
    assert win.width() == 853 and win.height() == 533, (what, win.width(), win.height())


def fits(w, what):
    p = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible() and w.height() >= 44 and p.x() >= m and p.x() + w.width() <= win.width() - m \
        and p.y() + w.height() <= win.height() - m, (what, p, w.size())


def later(fn, ms=300):
    QTimer.singleShot(ms, fn)


def top_dialog(kind=QDialog):
    return next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible() and w is not win)


def press(text, tries=60):
    def run():
        dlg = next((w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible() and w is not win
                    and any(b.text() == text for b in w.findChildren(QPushButton))), None)
        if dlg is None:
            assert tries > 0, "no dialog with a " + text + " button"
            QTimer.singleShot(100, press(text, tries - 1))
            return
        assert dlg.width() <= 853 and dlg.height() <= 533, ("dialog size", dlg.size())
        next(b for b in dlg.findChildren(QPushButton) if b.text() == text).click()
    return run


size_ok("start")
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["PROGRAM"])
fits(tile, "PROGRAM tile")
win.show_page("PROGRAM")
pump(0.3)
page = win.extra["PROGRAM"]
assert isinstance(page, ProgramPage)
page.folder = Path(out) / "docs"
size_ok("page shown")

# ---- a made-up CHIRP file (RepeaterBook's layout) ------------------------------------------------------------------
src = Path(out) / "made_up.csv"
src.write_text(
    "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Comment,RxDtcsCode,CrossMode\n"
    '1,"Alphaville ",146.925000,-,0.6,,88.5,88.5,023,NN,FM,5,Alpha,023,Tone->Tone\n'
    '2,"Alphaville ",147.150000,+,0.6,TSQL,103.5,103.5,023,NN,FM,5,Alpha,023,Tone->Tone\n'
    '3,"Betatown ",147.120000,+,0.6,Tone,77.0,77.0,23,NN,DV,5,Beta,023,Tone->Tone\n'
    '4,"Gamma Hill Long Name",444.800000,+,5,DTCS,88.5,88.5,365,NN,FM,5,Gamma,365,Tone->Tone\n'
    '5,"Deltaville ",147.412500,split,146.4126,,88.5,88.5,023,NN,FM,5,Delta,023,Tone->Tone\n'
    '6,"Six metres",53.410000,-,0.5,,88.5,88.5,023,NN,FM,5,Six,023,Tone->Tone\n', encoding="utf-8")
assert page.open_file(str(src), True) == 6
pump(0.2)
size_ok("file opened")
assert page.table.rowCount() == 6 and page.table.item(2, 2).text() == "Betatown"
assert page.table.item(0, 5).text() == "" and page.table.item(1, 5).text() == "TSQL 103.5"
assert page.table.item(3, 5).text() == "DCS 365" and page.table.item(1, 4).text() == "+0.6"
win.grab().save(os.path.join(out, "program_file.png"))

# ---- a hand-tuned profile marks what the TM-V71A cannot take ------------------------------------------------------------
page.profile.select_data("tmv71")
page._refresh()
marked = [page.table.item(r, 0).text() == "!" for r in range(6)]
assert marked == [False, False, True, False, False, True], marked
page.table.selectRow(2)
assert "digital" in page.status.text() and page.status.text().startswith("!")
page.table.selectRow(5)
assert "outside what this radio receives" in page.status.text()
page.profile.select_data("file")
page._refresh()
assert not any(page.problems.values())
size_ok("profile")

# ---- not connected: reading and writing say what is needed -------------------------------------------------------------
notes.clear()
page.read_from_radio()
page.write_to_radio()
assert sum(1 for l, t in notes if l == "error" and "TM-V71A" in t) == 2, notes

# ---- the pretend TM-V71A ------------------------------------------------------------------------------------------------
v71 = Preset("TM-V71A", "kenwood-tmv71a", port="SIM", ptt="cat")
ctx.presets.put(v71)
ctx.rig.connect_preset(v71)
until(lambda: ctx.rig.connected and ctx.rig.state.extra, 4, "pretend TM-V71A connected")
win.show_page("LOG")
pump(0.2)
win.show_page("PROGRAM")
pump(0.3)
assert page.prof.key == "tmv71", "the TM-V71 profile is chosen by itself"
size_ok("radio connected")
for b in (page.open_btn, page.save_btn, page.read_btn, page.write_btn, page.add_btn, page.edit_btn, page.del_btn,
          page.rep_btn, page.up_btn, page.down_btn, page.empty_btn, page.profile):
    fits(b, b.text() if hasattr(b, "text") else "profile")

# ---- edit channel 1 through the dialog: a bad frequency is refused with words, then a good one is kept -------------------
page.table.selectRow(0)


def edit_it():
    dlg = top_dialog(ChannelDialog)
    assert dlg.width() <= 853 and dlg.height() <= 533, dlg.size()
    size_ok("edit dialog")
    dlg.grab().save(os.path.join(out, "program_edit.png"))
    dlg.freq.setText("abc")
    dlg.try_accept()
    assert dlg.isVisible() and "number in MHz" in dlg.note.text()
    dlg.freq.setText("146.94")
    dlg.number.setText("2")
    dlg.try_accept()
    assert dlg.isVisible() and "already on the list" in dlg.note.text()
    dlg.number.setText("1")
    dlg.name.setText("London")
    dlg.tone_mode.select_data("Tone")
    dlg.tone.select_data(100.0)
    dlg.try_accept()
    assert not dlg.isVisible()


later(edit_it)
page.edit_btn.click()
c1 = page.plug.get(1)
assert (c1.name, c1.freq, c1.tone_mode, c1.rtone) == ("London", 146_940_000, "Tone", 100.0)
assert page.table.item(0, 2).text() == "London" and page.table.item(0, 5).text() == "T 100"
size_ok("edited")

# ---- ADD a channel, then UP / DOWN / DELETE -------------------------------------------------------------------------------
def add_it():
    dlg = top_dialog(ChannelDialog)
    assert dlg.number.text() == "7"
    dlg.name.setText("Simplex")
    dlg.freq.setText("146.52")
    dlg.try_accept()


later(add_it)
page.add_btn.click()
assert page.plug.get(7).freq == 146_520_000 and page.table.rowCount() == 7
page.table.selectRow(6)
page.up_btn.click()
assert page.plug.get(6).name == "Simplex" and page.plug.get(7).name == "Six metres"
page.down_btn.click()
assert page.plug.get(7).name == "Simplex"
page.table.selectRow(6)
page.del_btn.click()
assert page.plug.get(7) is None and page.table.rowCount() == 6
size_ok("add and delete")

# ---- WRITE TO RADIO: the confirm says what will happen; the memories appear in the pretend radio ------------------------
radio = tmv71_sim.shared
assert not radio.memories
page._refresh()
later(press("WRITE THEM"))
page.write_btn.click()
until(lambda: not page._busy and len(radio.memories) == 4, 8, "four channels written")
assert sorted(radio.memories) == [1, 2, 4, 5], sorted(radio.memories)
assert radio.names[1] == "London" and radio.memories[1][3] == "2" and radio.memories[1][5] == "1" and radio.memories[1][8] == "12"
assert radio.names[4] == "Gamma " or radio.names[4] == "Gamma"
assert radio.memories[5][3] == "2" and radio.memories[5][11] == "01000000" and radio.memories[5][1] == "0147412500"
assert "4 channels written" in page.status.text(), page.status.text()
assert not radio.sent, radio.sent                                      # nothing was ever keyed
size_ok("written")

# ---- EMPTY THE LIST, then READ FROM RADIO brings the same channels back ------------------------------------------------
before = [(c.number, c.freq, c.duplex, c.offset, c.tone_mode, c.mode) for c in page.plug.items if c.number in (1, 2, 4, 5)]
later(press("EMPTY IT"))
page.empty_btn.click()
assert page.table.rowCount() == 0
size_ok("emptied")


def ask_range():
    dlg = top_dialog()
    dlg.edits["first"].setText("0")
    dlg.edits["last"].setText("9")
    dlg.accept()


later(ask_range)
page.read_btn.click()
until(lambda: not page._busy and page.table.rowCount() == 4, 8, "read back")
after = [(c.number, c.freq, c.duplex, c.offset, c.tone_mode, c.mode) for c in page.plug.items]
before[3] = (5, 147_412_500, "-", 1_000_000, "", "FM")       # the odd-looking split is a shift of 1.0 MHz
assert after == before, (after, before)
assert page.plug.get(5).duplex == "-" and page.plug.get(1).name == "London"      # the split came back as a shift
assert "4 channels read" in page.status.text(), page.status.text()
win.grab().save(os.path.join(out, "program_read.png"))
size_ok("read back")

# ---- reading again with a list: the question has three answers ------------------------------------------------------------
later(ask_range)
later(press("ADD TO THE LIST"), 900)
page.read_btn.click()
until(lambda: not page._busy and page._status_text.startswith("4 channels read"), 8, "second read")
assert page.table.rowCount() == 8, page.table.rowCount()
page.plug.replace_all(page.plug.items[:4])
page._fill(keep=-1)

# ---- a write refused while the radio transmits -------------------------------------------------------------------------------
ctx.rig.state.ptt = True
notes.clear()
page.write_to_radio()
assert any("transmitting" in t for l, t in notes), notes
ctx.rig.state.ptt = False

# ---- SAVE FILE, and the file reads back the same -------------------------------------------------------------------------------
def name_it():
    dlg = top_dialog()
    dlg.edits["name"].setText("my channels")
    dlg.accept()


later(name_it)
page.save_btn.click()
saved = Path(out) / "docs" / "my channels.csv"
assert saved.exists()
back = codeplug.read_csv(saved)
assert list(back) == page.plug.items and not back.skipped
# nothing was written outside the scratch folder
assert page.folder == Path(out) / "docs"
size_ok("saved")

# ---- opening another file asks replace or add, and ADD keeps both -----------------------------------------------------------
page.ask_how = lambda text: "add"
assert page.open_file(str(src), False) == 6
assert page.table.rowCount() == 10 and len({c.number for c in page.plug.items}) == 10
size_ok("added file")

# ---- the theme changes: the page repaints and stays readable ------------------------------------------------------------------
for theme in ("night", "tactical"):
    ctx.set("theme", theme)
    pump(0.3)
    size_ok("theme " + theme)
win.grab().save(os.path.join(out, "program_end.png"))
assert not [t for l, t in notes if "Traceback" in t]
ctx.shutdown()
print("OK")
