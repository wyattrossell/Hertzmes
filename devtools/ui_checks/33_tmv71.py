"""Kenwood TM-V71A in the real UI, against the pretend radio (a preset whose port is SIM): its panel on
the RIG page (both bands, which transmits, power, PTT method, STOP TX, EVENTS), the refusal to key
outside the amateur bands, a satellite pass worked on both bands at once from the SAT page's one update
(twice a second for the radio, once a second for the rotator), the pass watchdog, and the callsign
reminder. No real radio and no serial port are touched."""
import tempfile
import os, sys, time, traceback
from datetime import timedelta, datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_v71_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import sat
from hertzmes.rig import tmv71_sim
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.panel_tmv71 import EventsDialog
from hertzmes.ui.widgets import FormDialog
from tests.test_sat import ISS_TLE

sat.tle_cache_path().write_text(ISS_TLE)

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM76")
obs = ctx.observer()
ctx.presets.put(Preset("TM-V71A", "kenwood-tmv71a", port="SIM", ptt="cat"))
ctx.set("last_preset", "TM-V71A")
ctx.presetsChanged.emit()
radio = tmv71_sim.shared                            # the pretend radio that preset connects to

# the clock the SAT page goes by: a minute and a half into a good SO-50 pass
so50 = sat.parse_tle(ISS_TLE)["SO-50"]
T0 = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
the_pass = sat.next_passes(so50, obs, start=T0, hours=48, min_el=30, limit=1)[0]
clock = {"base": the_pass.aos + timedelta(seconds=90), "t0": time.time()}
sat.utcnow = lambda: clock["base"] + timedelta(seconds=time.time() - clock["t0"])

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


def answer(action, kind, fill=None, look=None):
    """Run `action`, which opens a window of `kind` and blocks; fill it in or look at it, then close it."""
    def press():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        for key, text in (fill or {}).items():
            dlg.edits[key].setText(text)
        if look:
            look(dlg)
        dlg.accept()
    QTimer.singleShot(300, press)
    action()


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


def pick(sp, name):
    row = next(i for i in range(sp.list.count()) if sp.list.item(i).text() == name)
    sp.list.setCurrentRow(row)
    pump(0.2)


# ---- connecting: the panel takes the place of the HF bands and modes ------------------------------------------
rp = win.rig_page
tb = rp.two_band
assert rp.hf_box.isVisible() and not tb.isVisible()
assert rp.preset.currentData() == "TM-V71A"
rp.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.extra, 3, "pretend TM-V71A connected")
pump(0.5)
assert tb.isVisible() and not rp.hf_box.isVisible()
for w, what in ((tb.band_btns[0], "band A"), (tb.band_btns[1], "band B"), (tb.main_btn, "MAIN"), (tb.tx_btn, "TX"),
                (tb.power_btn, "PWR"), (tb.ptt_btn, "PTT method"), (tb.dual_btn, "DUAL"), (tb.events_btn, "EVENTS"),
                (tb.stop_btn, "STOP TX"), (rp.ptt, "PTT"), (rp.connect_btn, "CONNECT")):
    inside(w, what)
print(repr(tb.band_btns[0].text()), repr(tb.band_btns[1].text()), flush=True)
assert tb.band_btns[0].text().startswith("A   146.5200 FM\nMAIN + TRANSMIT") and "quiet" in tb.band_btns[0].text()
assert tb.band_btns[1].text().startswith("B   446.0000 FM\nSECOND RECEIVER")
assert (tb.main_btn.text(), tb.tx_btn.text(), tb.power_btn.text(), tb.ptt_btn.text(), tb.dual_btn.text()) == \
    ("MAIN: A", "TX: A", "PWR: HIGH", "PTT: MIC", "DUAL")
assert "146.52000" in win.freq_lbl.text() and "SPLIT" not in win.freq_lbl.text()
radio.busy[1] = 1
until(lambda: "BUSY" in tb.band_btns[1].text(), 2, "band B squelch open shown")
radio.busy[1] = 0
win.grab().save(os.path.join(out, "v71_rig.png"))

# ---- the panel's controls ------------------------------------------------------------------------------------------
answer(tb.band_btns[1].click, FormDialog, {"mhz": "446.1001"})
until(lambda: radio.fo[1][1] == 446_100_000, 2, "band B set from the panel, to the nearest channel")
answer(tb.band_btns[0].click, FormDialog, {"mhz": "seven"})
pump(0.3)
assert told("A frequency in MHz", "error") and radio.fo[0][1] == 146_520_000
tb.power_btn.click()
until(lambda: radio.power[0] == 1 and tb.power_btn.text() == "PWR: MEDIUM", 5, "power stepped down")
tb.dual_btn.click()
until(lambda: radio.single == 1 and tb.dual_btn.text() == "ONE BAND", 5, "one band showing")
tb.dual_btn.click()
until(lambda: radio.single == 0 and tb.dual_btn.text() == "DUAL", 5, "both bands again")
tb.ptt_btn.click()
pump(0.2)
assert ctx.rig.preset.ptt == "rts" and ctx.presets.get("TM-V71A").ptt == "rts" and tb.ptt_btn.text() == "PTT: DATA"
assert told("DATA socket")
rp._ptt_pressed()                                   # keyed through the DATA socket: no TX command is sent
until(lambda: radio.data_tx and ctx.rig.state.ptt, 2, "keyed by the DATA socket's line")
assert radio.sent == [("data", 146_520_000)] and "TX" not in radio.log
tb.ptt_btn.click()                                  # not while transmitting
pump(0.2)
assert told("Stop transmitting before", "error") and ctx.rig.preset.ptt == "rts"
rp._ptt_released()
until(lambda: not radio.data_tx and not ctx.rig.state.ptt, 2, "unkeyed")
tb.ptt_btn.click()
pump(0.2)
assert ctx.rig.preset.ptt == "cat" and tb.ptt_btn.text() == "PTT: MIC"

# ---- it will not be keyed outside the amateur bands ---------------------------------------------------------------
radio.fo[0][1] = 151_820_000                        # the knob was turned to where this radio WOULD transmit
until(lambda: "NO TX HERE" in tb.band_btns[0].text(), 2, "the panel says band A may not transmit there")
notes.clear()
n_sent = len(radio.sent)
rp._ptt_pressed()
until(lambda: told("TRANSMIT REFUSED", "error"), 2, "keying refused")
print(told("TRANSMIT REFUSED", "error")[0], flush=True)
rp._ptt_released()
pump(0.4)
assert len(radio.sent) == n_sent and not radio.tx and "TX" not in radio.log and rp.ptt.text() == "PTT"
win.grab().save(os.path.join(out, "v71_refused.png"))
radio.fo[0][1] = 146_520_000
until(lambda: "NO TX HERE" not in tb.band_btns[0].text(), 2, "back inside")

# ---- PTT by CAT, STOP TX, and the callsign reminder ------------------------------------------------------------------
ctx.set("id_reminder_min", 0.05)                    # three seconds, for this check
notes.clear()
rp._ptt_pressed()
until(lambda: radio.tx and "ON AIR" in tb.band_btns[0].text() and rp.ptt.text() == "ON AIR", 2, "keyed by CAT")
assert radio.sent[-1] == ("cat", 146_520_000)
until(lambda: told("STATION ID"), 4, "callsign reminder")
print(told("STATION ID")[0], flush=True)
assert "(N0ABC)" in told("STATION ID")[0]
ctx.set("id_reminder_min", 10)
QTest.mouseClick(tb.stop_btn, Qt.LeftButton)
until(lambda: not radio.tx and not ctx.rig.state.ptt and rp.ptt.text() == "PTT", 2, "STOP TX")
rp._ptt_released()

# ---- a satellite pass: both bands from the one update, twice a second --------------------------------------------------
win.show_page("SAT")
sp = win.stack.currentWidget()
pump(0.3)
pick(sp, "SO-50")
assert sp.tp.label == "FM REPEATER" and sp.timer.interval() == 500
seen = {"rotor": 0}
real_active = ctx.rotor.set_pass_active
ctx.rotor.set_pass_active = lambda on: (seen.__setitem__("rotor", seen["rotor"] + 1), real_active(on))[1]
t0, n0 = time.time(), sp._ticks
pump(3.0)
ticks, rotor = sp._ticks - n0, seen["rotor"]
print("updates in 3 s:", ticks, " rotator seen to:", rotor, flush=True)
assert 5 <= ticks <= 7 and 2 <= rotor <= 4, (ticks, rotor)      # the radio twice a second, the rotator once
notes.clear()
sp.doppler_btn.setChecked(True)
lk = sat.look(so50, obs)
tn = sat.tuning(sp.tp, lk.range_rate)
until(lambda: radio.ptt == 1 and radio.fo[1][5] == 1, 3, "PTT moved to band B with the uplink tone")
pump(0.6)
print("band A", radio.fo[0][1], "band B", radio.fo[1][1], "true", round(tn.rx), round(tn.tx), flush=True)
assert abs(radio.fo[0][1] - tn.rx) <= 2600 and radio.fo[0][1] % 5000 == 0       # the downlink, to the nearest step
assert abs(radio.fo[1][1] - tn.tx) <= 2600 and radio.fo[1][1] % 5000 == 0       # the uplink, corrected before any PTT
assert radio.fo[1][8] == 0 and radio.fo[1][3] == 0                              # tone 67.0, no repeater shift
assert sp.vals["rx"].text() == f"{radio.fo[0][1] / 1e6:.4f}" and sp.vals["tx"].text() == f"{radio.fo[1][1] / 1e6:.4f}"
until(lambda: "SPLIT: TX 145.8" in win.freq_lbl.text(), 2, "status strip names the uplink")
writes = [ln for ln in radio.log if ln.startswith("FO ") and "," in ln]
pump(2.5)                                           # five more updates: nothing has moved, so nothing is sent
assert [ln for ln in radio.log if ln.startswith("FO ") and "," in ln] == writes
win.grab().save(os.path.join(out, "v71_sat.png"))

# keyed: the downlink goes on being followed, the uplink is left alone until the over ends
ctx.rig.set_ptt(True)
until(lambda: radio.tx, 2, "keyed on the uplink")
assert radio.sent[-1] == ("cat", radio.fo[1][1])
before = (radio.fo[0][1], radio.fo[1][1])
clock.update(base=the_pass.tca + timedelta(seconds=60), t0=time.time())     # the satellite has moved on: it has passed
until(lambda: radio.fo[0][1] < before[0], 3, "downlink followed during the transmission")
pump(0.6)
assert radio.fo[1][1] == before[1] and radio.tx
ctx.rig.set_ptt(False)
until(lambda: not radio.tx and radio.fo[1][1] > before[1], 3, "uplink corrected once unkeyed")
assert not told("", "error"), notes

# the pass watchdog: the page's update stops while the radio is keyed
ctx.rig.set_ptt(True)
until(lambda: radio.tx, 2, "keyed again")
pump(1.5)
assert radio.tx                                     # updating: it stays keyed
sp.timer.stop()                                     # the pass engine stalls
until(lambda: not radio.tx, 5, "pass watchdog released PTT")
until(lambda: told("Pass watchdog", "error"), 2, "and said so")
sp.timer.start(500)
pump(0.6)

# DOPPLER off gives the radio back: transmit on the band it receives on
sp.doppler_btn.setChecked(False)
until(lambda: radio.ptt == 0 and "SPLIT" not in win.freq_lbl.text(), 3, "PTT back on band A")

# ---- the event log -----------------------------------------------------------------------------------------------------
win.show_page("RIG")
pump(0.3)
rows = []
answer(tb.events_btn.click, EventsDialog,
       look=lambda d: (rows.extend(d.rows.item(i).text() for i in range(d.rows.count())),
                       d.grab().save(os.path.join(out, "v71_events.png"))))
text = "\n".join(rows)
print(rows[-3:], flush=True)
for word in ("PTT ON by cat", "PTT ON by rts", "TRANSMITTING ON 145.8", "PTT OFF", "STOP TX", "REFUSED / FAILED: TRANSMIT REFUSED",
             "Pass watchdog", "set_tx_tone 67.0", "TRANSMIT FREQUENCY 145.8"):
    assert word in text, word
assert all(r[4] == "-" and "Z  " in r for r in rows)
on_disk = open(os.path.join(home, "radio_events.log"), encoding="utf-8").read()
assert "CONNECTED TM-V71A [Kenwood TM-V71A]" in on_disk and "Pass watchdog" in on_disk

# ---- which band is the receiver, and disconnecting while keyed ---------------------------------------------------------
tb.main_btn.click()
until(lambda: tb.main_btn.text() == "MAIN: B" and ctx.rig.state.freq == radio.fo[1][1], 2, "band B is the main receiver")
assert ctx.settings.get("tmv71_rx_band") == "B"
tb.main_btn.click()
until(lambda: tb.main_btn.text() == "MAIN: A", 2, "and back")
tb.tx_btn.click()
until(lambda: radio.ptt == 1 and tb.tx_btn.text() == "TX: B", 2, "TX moved to band B")
tb.tx_btn.click()
until(lambda: radio.ptt == 0, 2, "and back")
rp._ptt_pressed()
until(lambda: radio.tx, 2, "keyed")
rp._toggle_connect()
until(lambda: not ctx.rig.connected, 3, "disconnected")
pump(0.3)
assert not radio.tx and radio.log[-1] == "RX"       # never left keyed
assert rp.hf_box.isVisible() and not tb.isVisible()

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
