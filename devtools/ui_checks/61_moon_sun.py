"""The Moon and the Sun on the SAT page, in the real UI: they head the list before any satellite
elements are fetched, show where they are, their rises and sets (hours long), the Moon's distance and
what one's own echo does, MY FREQUENCIES and DOPPLER for the Moon, and ROTOR TRACK with the turn to the
rise bearing beforehand. What does not apply says so in words (AUTO, the dial plan, tuning the Sun).
Simulated radio, simulated rotator controller, a clock of the check's own: nothing real is moved or keyed."""
import tempfile
import os, re, sys, time, traceback
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_moon_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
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

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import moonsun, sat, winsound
from hertzmes.rig import Mode, cm108
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_track import SatRadio
from hertzmes.ui.widgets import FormDialog
from tests.test_sat import ISS_TLE

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM76")
obs = ctx.observer()

# the clock the SAT page goes by: an hour after the Moon has risen (it is still coming towards us)
T0 = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)
moon_pass = next(p for p in moonsun.MOON.passes(obs, T0) if p.aos > T0)        # the first one that rises after T0
assert moon_pass.aos > T0 and moon_pass.los - moon_pass.aos > timedelta(hours=6), moon_pass
clock = {"base": moon_pass.aos + timedelta(hours=1), "t0": time.time()}
sat.utcnow = lambda: clock["base"] + timedelta(seconds=time.time() - clock["t0"])


def set_clock(when):
    clock["base"], clock["t0"] = when, time.time()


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


def inside(w, what, least=44):
    tl = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible(), what + " is not shown"
    assert w.height() >= least, f"{what} is {w.height()} px high"
    assert tl.x() >= m and tl.y() >= m, f"{what} is at {tl.x()},{tl.y()}"
    assert tl.x() + w.width() <= win.width() - m and tl.y() + w.height() <= win.height() - m, \
        f"{what} reaches {tl.x() + w.width()},{tl.y() + w.height()} of {win.width()}x{win.height()}"


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def same_size(where):
    assert win.width() == 853 and win.height() == 533, f"{where}: the window is {win.width()}x{win.height()}"


def all_shown(lbl, what):
    """Nothing of a wrapped label's text is cut off."""
    need = lbl.heightForWidth(lbl.width())
    assert need <= lbl.height(), f"{what} needs {need} px and has {lbl.height()}: {lbl.text()!r}"


def pick(lst, name):
    row = next(i for i in range(lst.count()) if lst.item(i).text() == name)
    if lst.currentRow() == row:
        return
    r = lst.visualItemRect(lst.item(row))
    QTest.mouseClick(lst.viewport(), Qt.LeftButton, pos=r.center())     # as a finger would
    pump(0.3)


# ---- no satellite elements at all: the Moon and the Sun are there, and the Moon is shown ----------------------------
win.show_page("SAT")
sp = win.stack.currentWidget()
pump(0.6)
same_size("SAT page")
assert [sp.sky.item(i).text() for i in range(sp.sky.count())] == ["MOON", "SUN"] and sp.list.count() == 0
assert sp.current == "MOON" and sp.sky.currentRow() == 0
tl_sky, tl_list = sp.sky.mapTo(win, QPoint(0, 0)), sp.list.mapTo(win, QPoint(0, 0))
assert tl_sky.y() + sp.sky.height() <= tl_list.y() and tl_sky.y() >= m and tl_sky.x() >= m      # above the satellites
for i in range(2):
    assert sp.sky.visualItemRect(sp.sky.item(i)).height() >= 40, "the Moon's and the Sun's rows are finger sized"
assert sp.sky.height() >= 80 and sp.sky.height() <= 2 * sp.sky.sizeHintForRow(0) + 8             # both rows, no more
lk = moonsun.MOON.look(obs, sat.utcnow())
assert 5 < lk.el < 30 and lk.range_rate < -0.1, lk
assert abs(float(sp.vals["az"].text().rstrip("°")) - lk.az) < 0.3 and abs(float(sp.vals["el"].text().rstrip("°")) - lk.el) < 0.3
assert sp.passes_cap.text() == "RISES AND SETS (UTC)", sp.passes_cap.text()
text = sp.passes_lbl.text()
print(text, flush=True)
first = text.split("\n")
km = float(re.match(r"([\d,]+) km", first[0]).group(1).replace(",", ""))
assert abs(km - lk.range_km) < 5 and 350_000 < km < 410_000
delay = float(re.search(r"own echo after ([\d.]+) s", first[0]).group(1))
assert abs(delay - 2 * km / 299_792.458) < 0.006 and 2.3 < delay < 2.8
assert "set MY FREQUENCIES" in first[0]                               # no frequency yet: no shift to give
worse = float(re.search(r"Path ([\d.]+) dB worse", first[0]).group(1))
assert abs(worse - moonsun.path_db(km)) < 0.06 and 0 <= worse < 3
rows = [ln for ln in first[1:] if re.search(r"\d\d:\d\d-\d\d:\d\d", ln)]
assert 2 <= len(rows) <= 3 and rows[0].startswith("NOW"), rows       # it is up: the pass in hand comes first
assert f"{moon_pass.los:%H:%M} max {moon_pass.max_el:2.0f}°" in rows[0], (rows[0], moon_pass)
assert re.match(r"in +\d+h ", rows[1]), rows[1]                       # the next rise is most of a day away
assert "No satellites yet" in text and "UPDATE ELEMENTS" in text
all_shown(sp.passes_lbl, "the rises and sets")
# the sky picture's track is the rest of this pass: hours of it, not a satellite's minutes
assert 60 <= len(sp.view.track) <= 100 and max(e for _, e in sp.view.track) > moon_pass.max_el - 1
assert sp.view.target is not None and abs(sp.view.target[1] - lk.el) < 0.3
assert sp.radio_btn.text() == "MY FREQUENCIES: NOT SET" and sp.tp is None
for w, what in ((sp.radio_btn, "frequencies button"), (sp.track_btn, "ROTOR TRACK"), (sp.doppler_btn, "DOPPLER"),
                (sp.listen_btn, "LISTEN"), (sp.auto_btn, "AUTO"), (sp.update_btn, "UPDATE ELEMENTS")):
    inside(w, what)
win.grab().save(os.path.join(out, "moon_no_elements.png"))

# what does not apply says so
notes.clear()
sp.auto_btn.click()
pump(0.2)
assert not sp.auto_btn.isChecked() and told("not for the Moon", "error"), notes
sp.doppler_btn.click()
pump(0.2)
assert not sp.doppler_btn.isChecked() and told("Set MY FREQUENCIES for the Moon", "error"), notes

# ---- the Sun ---------------------------------------------------------------------------------------------------------
pick(sp.sky, "SUN")
assert sp.current == "SUN" and sp.radio_btn.text() == "NOTHING TO TUNE" and sp.tp is None
sun = moonsun.SUN.look(obs, sat.utcnow())
assert abs(float(sp.vals["az"].text().rstrip("°")) - sun.az) < 0.3 and abs(float(sp.vals["el"].text().rstrip("°")) - sun.el) < 0.3
text = sp.passes_lbl.text()
print(text, flush=True)
assert "echo" not in text and sp.passes_cap.text() == "RISES AND SETS (UTC)"      # nothing extra for the Sun
assert len(re.findall(r"\d\d:\d\d-\d\d:\d\d max", text)) == 3
all_shown(sp.passes_lbl, "the Sun's rises and sets")
notes.clear()
sp._radio()                                                           # no window: one line saying why
pump(0.2)
assert told("nothing to tune") and not [w for w in app.topLevelWidgets() if isinstance(w, SatRadio) and w.isVisible()]
sp.doppler_btn.click()
pump(0.2)
assert not sp.doppler_btn.isChecked() and told("nothing to tune", "error")
sp.auto_btn.click()
pump(0.2)
assert not sp.auto_btn.isChecked() and told("not for the Sun", "error")
same_size("the Sun")
win.grab().save(os.path.join(out, "sun.png"))

# ---- the Moon: MY FREQUENCIES, and no dial plan ---------------------------------------------------------------------
rp = win.rig_page
rp.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
pick(sp.sky, "MOON")
seen = {}


def in_the_window():
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, SatRadio) and w.isVisible())
    assert dlg.chosen is None and "mirror" in dlg.info.text() and dlg.pick.count() == 0, dlg.info.text()
    assert dlg.width() <= win.width() and dlg.height() <= win.height()
    dlg.grab().save(os.path.join(out, "moon_radio_empty.png"))

    def fill():
        form = next(w for w in app.topLevelWidgets() if isinstance(w, FormDialog) and w.isVisible())
        seen["form"] = (form.width(), form.height())
        seen["mode"] = form.edits["mode"].text()
        form.grab().save(os.path.join(out, "moon_my_frequencies.png"))
        for key, value in (("down", "144.1000"), ("up", "144.1000"), ("tone", ""), ("mode", "USB")):
            form.edits[key].setText(value)
        form.accept()
    QTimer.singleShot(300, fill)
    next(b for b in dlg.findChildren(QPushButton) if b.text() == "MY FREQUENCIES").click()
    assert dlg.chosen is not None and dlg.chosen.label == sat.MINE and dlg.chosen.tx_mode == "USB", dlg.chosen
    assert "Receive on 144.1000 MHz USB, transmit on 144.1000 MHz USB" in dlg.info.text(), dlg.info.text()
    assert "Passband" not in dlg.info.text() and "mirror" in dlg.info.text()
    assert "No list of frequencies" in dlg.plan_cap.text() and dlg.plan == [] and not dlg.rows.isVisible()
    pump(0.2)
    assert dlg.width() <= win.width() and dlg.height() <= win.height()
    all_shown(dlg.info, "what the window says about the Moon")
    all_shown(dlg.plan_cap, "why there is no dial plan")
    dlg.grab().save(os.path.join(out, "moon_radio.png"))
    seen["done"] = True
    dlg.accept()


QTimer.singleShot(300, in_the_window)
sp._radio()
pump(0.3)
assert seen.get("done") and seen["mode"] == "USB" and seen["form"][0] <= 853 and seen["form"][1] <= 533, seen
assert ctx.settings.get("sat_custom")["MOON"] == {"down": 144_100_000, "up": 144_100_000, "tone": 0.0, "mode": "USB",
                                                  "invert": False}
assert sp.tp.label == sat.MINE and sp.radio_btn.text() == "MY FREQUENCIES"
pump(1.2)
lk = moonsun.MOON.look(obs, sat.utcnow())
one_way = -144_100_000 * lk.range_rate / sat.C_KM_S
assert 30 < one_way < 250, one_way                                    # rising: heard a little high
assert abs(float(sp.vals["rx"].text()) * 1e6 - (144_100_000 + one_way)) <= 60, sp.vals["rx"].text()
assert abs(float(sp.vals["tx"].text()) * 1e6 - (144_100_000 - one_way)) <= 60, sp.vals["tx"].text()
line = sp.passes_lbl.text().split("\n")[0]
print(line, flush=True)
echo = float(re.search(r"s, ([+-][\d,]+) Hz", line).group(1).replace(",", ""))
assert abs(echo - 2 * one_way) <= 2, (echo, one_way)                  # there and back: twice the one-way shift
all_shown(sp.passes_lbl, "the Moon's lines with a frequency set")
same_size("the Moon with frequencies")
win.grab().save(os.path.join(out, "moon_frequencies.png"))

# DOPPLER follows the one-way figure, as for a satellite
sp.doppler_btn.click()
until(lambda: sp.radio_match == ("match", "match"), 6, f"radio on the Moon's frequencies: {sp.radio_match}")
st = ctx.rig.state
assert st.mode == Mode.USB and abs(st.freq - (144_100_000 + one_way)) < 40, (st.mode, st.freq)
assert st.split and abs(st.tx_freq - (144_100_000 - one_way)) < 40, (st.split, st.tx_freq)
sp.doppler_btn.click()
pump(0.3)

# ---- the rotator: turned to the rise bearing beforehand, then following for as long as the Moon is up ---------------
ctx.rotor.connect_rotor({"type": "openrotator", "or_link": "sim"})
until(lambda: ctx.rotor.connected, 5, "simulated rotator controller connected")
sim = ctx.rotor._rotor.sim
nxt = next(p for p in sp.passes if p.aos > sat.utcnow())              # tomorrow's rise
set_clock(nxt.aos - timedelta(minutes=20))
pump(1.2)
assert float(sp.vals["el"].text().rstrip("°")) < 0
sim.commands.clear()
notes.clear()
sp.track_btn.click()
pump(2.5)
assert not any(c.startswith("W") for c in sim.commands), sim.commands  # twenty minutes early: left where it is
set_clock(nxt.aos - timedelta(minutes=2))
want = f"W{round(nxt.aos_az) % 360:03d} 000"
until(lambda: want in sim.commands, 5, f"turned to the rise bearing ({want}): {sim.commands}")
assert told(f"UTC rise of the Moon") and told(f"Rotator turning to {nxt.aos_az:03.0f}°"), notes
assert not ctx.rotor.pass_active
pump(2.5)
assert sim.commands.count(want) == 1                                  # once, not every second
set_clock(nxt.aos + timedelta(hours=3))                               # well up
sim.commands.clear()
until(lambda: ctx.rotor.pass_active, 4, "the Moon is up: tracking")
pump(3.5)
lk = moonsun.MOON.look(obs, sat.utcnow())
targets = [c for c in sim.commands if c.startswith("W")]
print("targets with the Moon up:", targets, f"(Moon at {lk.az:.1f} / {lk.el:.1f})", flush=True)
assert len(targets) >= 2 and lk.el > 20
az, el = int(targets[-1][1:4]), int(targets[-1][5:8])
assert abs((az - lk.az + 180) % 360 - 180) <= 1 and abs(el - lk.el) <= 1, (targets[-1], lk)
until(lambda: abs((ctx.rotor.az - lk.az + 180) % 360 - 180) < 3 and abs((ctx.rotor.el or 0) - lk.el) < 3, 60,
      "the antenna is on the Moon")
assert sp.view.heading is not None
win.grab().save(os.path.join(out, "moon_tracking.png"))
set_clock(nxt.los + timedelta(minutes=5))                             # it has set: the pass is over
until(lambda: not ctx.rotor.pass_active, 4, "the Moon has set: no pass")
sp.track_btn.click()
pump(0.3)
assert not sim.timed_out
same_size("tracking")

# ---- satellites arrive: they go under the Moon and the Sun, and one row is chosen at a time ---------------------------
set_clock(moon_pass.aos + timedelta(hours=1))
sp.sats = sat.parse_tle(ISS_TLE)
sp._fill()
pump(0.4)
assert sp.current == "MOON" and sp.sky.currentRow() == 0 and sp.list.currentRow() == -1      # the Moon stays chosen
assert sp.list.count() == len(sp.sats) and sp.list.item(0).text() == "ISS (ZARYA)"
assert "No satellites yet" not in sp.passes_lbl.text()
pick(sp.list, "SO-50")
assert sp.current == "SO-50" and sp.sky.currentRow() == -1 and not sp.sky.selectedItems()
assert sp.tp.label == "FM REPEATER" and sp.passes_cap.text().startswith("NEXT PASSES (UTC)")
assert "echo" not in sp.passes_lbl.text()
pick(sp.sky, "MOON")
assert sp.current == "MOON" and sp.list.currentRow() == -1 and not sp.list.selectedItems()
assert sp.tp.label == sat.MINE and "own echo" in sp.passes_lbl.text()
same_size("with satellites")
win.grab().save(os.path.join(out, "moon_with_satellites.png"))

# a fresh start with elements stored: the first satellite is chosen, as it always was
sat.tle_cache_path().write_text(ISS_TLE)
from hertzmes.ui.pages_track import SatPage
fresh = SatPage(ctx)
assert fresh.current == "ISS (ZARYA)" and fresh.list.currentRow() == 0 and fresh.sky.currentRow() == -1
fresh.timer.stop()
fresh.deleteLater()

# ---- every theme: the two rows can be read ------------------------------------------------------------------------------
ctx.set("theme", "night")
pump(0.4)
same_size("night theme")
win.grab().save(os.path.join(out, "moon_night.png"))

ctx.rotor.disconnect_rotor()
ctx.rig.disconnect_rig()
pump(0.5)
win.close()
ctx.shutdown()
print("OK")
