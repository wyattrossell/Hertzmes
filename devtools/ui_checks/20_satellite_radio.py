"""Satellite radio work in the real UI: the transponder on file, Doppler for a radio with CAT (receive
and transmit frequencies of their own), dial prompts and a pass plan for a radio tuned by hand, and
speech through the computer (LISTEN / TALK). Simulated radio, a stand-in keying line and stand-in
sound devices: nothing is keyed and no sound device is opened."""
import tempfile
import os, sys, time, traceback
from datetime import timedelta, datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_sat_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import audio, sat
from hertzmes.rig import Mode
from hertzmes.rig import cm108
from hertzmes.rig import manager as mgr_mod
from hertzmes.rig.other import ManualRig
from hertzmes.rig.presets import Preset
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_track import SatRadio
from tests.test_sat import ISS_TLE, FakeSd, Line

sat.tle_cache_path().write_text(ISS_TLE)
cm108.backend = cm108._Nowhere()       # a Digirig Lite left plugged in must not change what the form offers

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM76")
obs = ctx.observer()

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


def pick(sp, name):
    row = next(i for i in range(sp.list.count()) if sp.list.item(i).text() == name)
    sp.list.setCurrentRow(row)
    pump(0.2)


def with_dialog(action, body):
    """Run `action` (which opens the RADIO window and blocks) and `body(dialog)` inside it."""
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, SatRadio) and w.isVisible())
        body(dlg)
        dlg.accept()
    QTimer.singleShot(300, run)
    action()


def told(word, level="info"):
    return [t for l, t in notes if l == level and word in t]


rp = win.rig_page
rp.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
sim = ctx.rig._rig

# ---- the SAT page: the transponder, and both frequencies ------------------------------------------------------
win.show_page("SAT")
sp = win.stack.currentWidget()
pump(0.3)
assert sp.list.item(0).text() == "ISS (ZARYA)"                  # satellites with frequencies on file come first
pick(sp, "SO-50")
assert sp.tp.label == "FM REPEATER" and sp.radio_btn.text() == "FM REPEATER   TONE 67", sp.radio_btn.text()
tp = sp.tp
lk = sat.look(so50, obs)
assert lk.el > 0 and lk.range_rate < -1, lk             # up, and still coming towards us
rx, tx = float(sp.vals["rx"].text()) * 1e6, float(sp.vals["tx"].text()) * 1e6
print("receive", sp.vals["rx"].text(), "transmit", sp.vals["tx"].text(), sp.passes_cap.text(), flush=True)
assert tp.down + 3000 < rx < tp.down + 11_000, rx       # heard high while it approaches
assert tp.up - 4000 < tx < tp.up - 800, tx              # so transmit low
assert "RANGE" in sp.passes_cap.text() and "NOW" in sp.passes_lbl.text(), sp.passes_lbl.text()
for w, what in ((sp.radio_btn, "transponder button"), (sp.track_btn, "ROTOR TRACK"), (sp.doppler_btn, "DOPPLER"),
                (sp.listen_btn, "LISTEN"), (sp.talk_btn, "TALK"), (sp.update_btn, "UPDATE ELEMENTS")):
    inside(w, what)
assert sp.doppler_btn.text() == "DOPPLER > RIG" and not sp.talk_btn.isEnabled()
assert sp.passes_lbl.height() >= 60, sp.passes_lbl.height()      # room for the pass list is left
win.grab().save(os.path.join(out, "sat_so50.png"))

# ---- DOPPLER > RIG with a radio that has CAT: receive tuned, transmit on the other VFO -------------------------------
sp.doppler_btn.click()
until(lambda: ctx.rig.state.split and ctx.rig.state.mode == Mode.FM, 4, "radio tuned")
want = sat.tuning(tp, sat.look(so50, obs).range_rate)
st = ctx.rig.state
print("radio", st.freq, "tx", st.tx_freq, "wanted", round(want.rx), round(want.tx), flush=True)
assert abs(st.freq - want.rx) < 400 and abs(st.tx_freq - want.tx) < 400
pump(0.4)
assert "SPLIT: TX 145.84" in win.freq_lbl.text(), win.freq_lbl.text()
# it follows as the satellite moves on...
clock["base"] += timedelta(seconds=120)
before = st.freq
until(lambda: ctx.rig.state.freq < before - 500, 4, "followed the Doppler shift down")
before_tx = st.tx_freq          # (the transmit side is read back a poll later: wait for it too, or the
until(lambda: ctx.rig.state.tx_freq > before_tx + 100, 4, "the uplink followed too")      # next step sees it "move")
# ...but never in the middle of a transmission
ctx.rig.set_ptt(True)
until(lambda: ctx.rig.state.ptt, 2, "keyed")
held = (ctx.rig.state.freq, ctx.rig.state.tx_freq)
clock["base"] += timedelta(seconds=60)
pump(2.5)
assert (ctx.rig.state.freq, ctx.rig.state.tx_freq) == held
ctx.rig.set_ptt(False)
until(lambda: not ctx.rig.state.ptt and ctx.rig.state.freq < held[0] - 500, 4, "followed again after the over")
sp.doppler_btn.click()
until(lambda: not ctx.rig.state.split, 3, "split given back")
at = ctx.rig.state.freq
pump(1.5)
assert ctx.rig.state.freq == at and not sp.doppler_btn.isChecked()       # and the radio is left alone again

# ---- the RADIO window: what the transponder needs, and the plan for a radio tuned in steps -------------------------
def so50_window(dlg):
    assert dlg.pick.count() == 1 and dlg.width() <= win.width() - 40 and dlg.height() <= win.height() - 40
    text = dlg.info.text()
    print(text, "|", dlg.plan_cap.text(), flush=True)
    assert "Downlink 436.7950 MHz FM, uplink 145.8500 MHz FM" in text
    assert "Uplink tone 67 Hz" in text and "74.4 Hz for two seconds" in text
    five = [dlg.rows.item(i).text() for i in range(dlg.rows.count())]
    print("\n".join(five), flush=True)
    assert "5 PAIRS TO STORE AS MEMORIES" in dlg.plan_cap.text() and f"TO {the_pass.los:%H:%M:%S}" in dlg.plan_cap.text()
    # the pass had begun when the page worked it out, so the plan runs from then
    assert len(five) == 5 and five[0].startswith(f"{dlg.next_pass.aos:%H:%M:%S}   receive 436.8050")
    assert all("transmit 145.8500" in r for r in five)          # a 2 m FM uplink stays put
    assert "receive 436.7950" in five[2] and "receive 436.7850" in five[-1]
    for w in (dlg.pick, dlg.step):
        assert w.height() >= 44, w.height()
    dlg.grab().save(os.path.join(out, "sat_radio_window.png"))
    dlg.step.select_data(2500)
    dlg.step.activated.emit(dlg.step.currentIndex())
    assert dlg.rows.count() > len(five) and ctx.settings.get("sat_step") == 2500
    dlg.step.select_data(5000)
    dlg.step.activated.emit(dlg.step.currentIndex())
    assert dlg.rows.count() == len(five)

with_dialog(sp._radio, so50_window)

# the ISS has three; choosing its picture downlink is remembered and there is nothing to transmit on
pick(sp, "ISS (ZARYA)")
assert sp.radio_btn.text() == "FM REPEATER   TONE 67"

def iss_window(dlg):
    assert [dlg.pick.itemText(i) for i in range(dlg.pick.count())] == ["FM REPEATER", "SSTV PICTURES",
                                                                       "PACKET 145.825"]
    dlg.pick.select_data("SSTV PICTURES")
    dlg.pick.activated.emit(dlg.pick.currentIndex())
    assert "Downlink 145.8000 MHz FM. " in dlg.info.text() and "DIGI > SSTV" in dlg.info.text(), dlg.info.text()

with_dialog(sp._radio, iss_window)
assert sp.tp.label == "SSTV PICTURES" and sp.radio_btn.text() == "SSTV PICTURES"
assert ctx.settings.get("sat_radio") == {"ISS (ZARYA)": "SSTV PICTURES"}
pump(1.2)
assert sp.vals["tx"].text() == "--" and sp.vals["rx"].text().startswith("145.")
pick(sp, "SO-50")
pick(sp, "ISS (ZARYA)")
assert sp.tp.label == "SSTV PICTURES"                           # still chosen after looking elsewhere

# ---- a radio tuned by hand (a handheld on a sound interface): prompts instead of tuning --------------------------
line = Line()
real_build = mgr_mod.build_rig
mgr_mod.build_rig = lambda preset: ManualRig(lambda: line) if preset.model_id == "manual" else real_build(preset)
ht = Preset("HANDHELD", "manual", port="COM99", ptt="rts", audio_in="Radio RX", audio_out="Radio TX")
ctx.presets.put(ht)
ctx.presetsChanged.emit()
ctx.rig.connect_preset(ht)
until(lambda: ctx.rig.connected and ctx.rig.preset.name == "HANDHELD", 3, "handheld connected")
pump(0.3)
assert not ctx.rig.cat and sp.doppler_btn.text() == "DIAL PROMPTS" and not sp.doppler_btn.isChecked()
clock["base"] = the_pass.aos + timedelta(seconds=60)
clock["t0"] = time.time()
pick(sp, "SO-50")
pump(1.2)
shown = float(sp.vals["rx"].text()) * 1e6
assert round(shown) % 5000 == 0 and round(float(sp.vals["tx"].text()) * 1e6) % 5000 == 0, sp.vals["rx"].text()
notes.clear()
sp.doppler_btn.click()
until(lambda: told("DIAL NOW"), 3, "first dial prompt")
first = told("DIAL NOW")[0]
assert told("tuned by hand"), notes
assert first == f"DIAL NOW: receive {shown / 1e6:.4f}, transmit 145.8500 MHz", first
until(lambda: ctx.rig.state.freq == round(shown), 2, "the frequency is noted for the log")
assert "70cm" in win.freq_lbl.text() or "436.8" in win.freq_lbl.text(), win.freq_lbl.text()
pump(2.2)
assert len(told("DIAL NOW")) == 1                               # said once, not every second
clock["base"] += timedelta(seconds=240)                         # later in the pass the radio has to come down
until(lambda: len(told("DIAL NOW")) == 2, 4, "second dial prompt")
second = float(told("DIAL NOW")[1].split("receive ")[1].split(",")[0]) * 1e6
assert second < shown and round(second) % 5000 == 0, told("DIAL NOW")
until(lambda: ctx.rig.state.freq == round(second), 2, "the note of the frequency follows")
pump(0.3)
assert f"{second / 1e6:.5f}" in win.freq_lbl.text(), win.freq_lbl.text()
win.grab().save(os.path.join(out, "sat_dial_prompt.png"))
sp.doppler_btn.click()

# ---- speech through the computer -------------------------------------------------------------------------------------
fake = FakeSd()
audio._hostapi_index = lambda sd: 0
ctx.voice._sd = fake
sp.listen_btn.click()
until(lambda: ctx.voice.running, 2, "voice running")
assert sp.listen_btn.isChecked() and sp.talk_btn.isEnabled() and len(fake.streams) == 4
QTest.mousePress(sp.talk_btn, Qt.LeftButton)
until(lambda: ("rts", True) in line.lines and ctx.rig.state.ptt, 2, "keyed by the RTS line")
assert ctx.voice.talking and sp.talk_btn.text() == "ON AIR"
pump(0.6)
assert f"{second / 1e6:.5f} FM" in win.freq_lbl.text(), win.freq_lbl.text()     # still where it was dialled
win.grab().save(os.path.join(out, "sat_talking.png"))
QTest.mouseRelease(sp.talk_btn, Qt.LeftButton)
until(lambda: line.lines[-1] == ("rts", False) and not ctx.rig.state.ptt, 2, "unkeyed")
assert not ctx.voice.talking and sp.talk_btn.text() == "TALK"
# the TX watchdog still rules: when it unkeys the radio the microphone closes and the button says so
ctx.rig.tx_timeout_s = 1
QTest.mousePress(sp.talk_btn, Qt.LeftButton)
until(lambda: ctx.rig.state.ptt and ctx.voice.talking, 2, "keyed for the watchdog")
until(lambda: told("TX watchdog", "error"), 4, "watchdog")
until(lambda: not ctx.voice.talking and sp.talk_btn.text() == "TALK", 2, "microphone closed by the watchdog")
assert line.lines[-1] == ("rts", False)
QTest.mouseRelease(sp.talk_btn, Qt.LeftButton)
ctx.rig.tx_timeout_s = 180
pump(0.3)
# leaving the page in the middle of an over lets go
QTest.mousePress(sp.talk_btn, Qt.LeftButton)
until(lambda: ctx.rig.state.ptt, 2, "keyed again")
win.show_page("RIG")
until(lambda: not ctx.rig.state.ptt and line.lines[-1] == ("rts", False), 2, "unkeyed on leaving the page")
pump(0.5)
assert not ctx.voice.talking and ctx.voice.running
# a transmission keyed by something else (a digital mode, the mail gateway) never gets the microphone
ctx.rig.set_ptt(True)
until(lambda: ctx.rig.state.ptt, 2, "keyed from elsewhere")
pump(0.5)
assert not ctx.voice.talking
ctx.rig.set_ptt(False)
until(lambda: not ctx.rig.state.ptt, 2, "unkeyed")
# the RIG page has the same switch, and its PTT carries the microphone while VOICE is on
pump(0.3)
inside(rp.voice_btn, "VOICE")
assert rp.voice_btn.isChecked() and rp.ptt.height() >= 120
QTest.mousePress(rp.ptt, Qt.LeftButton)
until(lambda: ctx.rig.state.ptt and ctx.voice.talking, 2, "RIG page PTT opens the microphone")
QTest.mouseRelease(rp.ptt, Qt.LeftButton)
until(lambda: not ctx.rig.state.ptt and not ctx.voice.talking, 2, "and closes it")
win.grab().save(os.path.join(out, "rig_voice.png"))
rp.voice_btn.click()
until(lambda: not ctx.voice.running, 2, "voice off")
assert all(s.closed for s in fake.streams)
win.show_page("SAT")
pump(0.3)
assert not sp.listen_btn.isChecked() and not sp.talk_btn.isEnabled()
# disconnecting the radio ends it
sp.listen_btn.click()
until(lambda: ctx.voice.running, 2, "voice on again")
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected and not ctx.voice.running, 3, "voice ends with the connection")
assert not sp.listen_btn.isChecked() and sp.doppler_btn.text() == "DOPPLER > RIG"
# a preset with no sound devices of its own cannot be listened to: it would be the laptop's own microphone
notes.clear()
bare = Preset("BARE", "manual", port="COM99", ptt="rts")
ctx.rig.connect_preset(bare)
until(lambda: ctx.rig.connected, 3, "second handheld connected")
sp.listen_btn.click()
pump(0.3)
assert told("SETUP > RADIOS", "error") and not sp.listen_btn.isChecked() and not ctx.voice.running
# and the simulator has none at all (the RIG page's list shows whichever radio is connected, so choose it)
rp.preset.select_data("SIMULATOR")
rp.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.preset.model_id == "sim", 3, "simulator again")
sp.listen_btn.click()
pump(0.3)
assert told("simulator", "error") and not sp.listen_btn.isChecked()

# ---- SETUP > RADIOS: the form for a radio with no CAT ----------------------------------------------------------------
win.show_page("SETUP")
tab = win.setup_page.tabs.widget(0)
tab.list.setCurrentRow(ctx.presets.names().index("HANDHELD"))
pump(0.2)
assert tab.model.currentData() == "manual" and tab.ptt.currentData() == "rts"
assert not tab.baud.isEnabled() and not tab.civ.isEnabled() and tab.port.isEnabled() and tab.audio_in.isEnabled()
tab._new()
tab.maker.select_data("Generic")
tab._maker_changed(select="manual")
tab._model_changed(apply_defaults=True)
assert "RTS line keys the radio" in tab.status.text() and tab.ptt.currentData() == "rts"
tab.name.setText("HT2")
notes.clear()
assert tab._form_preset() is None and told("serial port", "error")       # RTS keying needs a port
tab.ptt.select_data("cat")
assert tab._form_preset() is None and told("no CAT", "error")
tab.ptt.select_data("none")
p = tab._form_preset()
assert p is not None and p.model_id == "manual" and p.ptt == "none"      # VOX needs none
win.grab().save(os.path.join(out, "setup_manual_radio.png"))

mgr_mod.build_rig = real_build
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
