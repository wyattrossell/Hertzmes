"""Everything at once, in the real UI: how the pages get on with each other and with one radio.

Part 1, the simulated radio:
- every page shown with no radio, then with the radio connected, forwards and backwards: the window
  stays 853x533, nothing is said in red, the radio is never keyed, and the sound engine runs exactly
  while some page holds it;
- every theme, on a few pages each;
- WSPR RECEIVE left on while every other page shows, then off: the sound stops with the last holder;
- a transmission begun on the DIGI page stops when that page is left; one that must outlast a page
  change (as the WSPR beacon's does) carries on across pages that restart the sound, and a second
  transmission asked for meanwhile is refused;
- the radio taken away while pages are using its sound, and connected again.

Part 2, a pretend QMX (the CAT emulator the driver tests use, with the simulated band for its sound):
- connected through the stored preset; every page shown; no transmit command reaches it by itself;
- WSPR BAND puts it on each band's WSPR frequency in its DIGI mode (MD6, never plain USB);
- BEACON's conditions are met there; a transmission keys it with TX and lets it go with RX;
- Morse from its own keyer (KS, KY) while it is in CW; split is seen and ended with SP0;
- the radio falling silent: unkeyed, let go, said once.

Nothing leaves this computer and no real port or sound device is opened. About two minutes."""
import os, sys, tempfile, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")
print("output folder:", out, flush=True)
home = os.path.join(out, "home_all_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

from hertzmes import winsound, wspr, wsprspots
from hertzmes.rig import Mode, cm108, presets
from hertzmes.rig.presets import Preset
from hertzmes.ui import theme
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
wsprspots.fetch_text = lambda *a, **k: '{"meta": [], "data": [], "rows": 0}'      # never the real database

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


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
    raise AssertionError("timed out: " + (what() if callable(what) else what))


def reds(since=0):
    return [t for l, t in notes[since:] if l == "error"]


def size_ok(what):
    assert (win.width(), win.height()) == (853, 533), (what, win.width(), win.height(),
                                                         win.minimumSizeHint().width(), win.minimumSizeHint().height())


PAGES = [n for n in win.page_index if n != "SECURE"]          # (hidden while secured messaging is off)
print("pages:", " ".join(PAGES), flush=True)
assert len(PAGES) >= 22, PAGES


def sound_consistent(what):
    """The engine runs exactly while a page holds it."""
    until(lambda: bool(ctx._audio_holders) == bool(ctx.audio.running), 3,
          lambda: f"{what}: holders {sorted(ctx._audio_holders)} but running={ctx.audio.running}")


def walk(names, what, wait=0.35, quiet=True):
    for name in names:
        mark = len(notes)
        win.show_page(name)
        pump(wait)
        size_ok(f"{what}: {name}")
        if quiet:
            assert not reds(mark), (what, name, reds(mark))
        assert not ctx.rig.state.ptt, (what, name, "keyed")
        if ctx.rig.connected:
            sound_consistent(f"{what}: {name}")
    win.stack.setCurrentIndex(win.more_index)
    pump(wait)
    size_ok(what + ": MORE")


# ---- Part 1: the simulated radio --------------------------------------------------------------------------------
walk(PAGES, "no radio")
assert not ctx.audio.running and not ctx._audio_holders

win.show_page("RIG")
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "simulated radio connected")
walk(PAGES, "radio connected")
walk(PAGES[::-1], "radio connected, backwards")
win.show_page("LOG")
until(lambda: not ctx.audio.running and not ctx._audio_holders, 3, "the LOG page needs no sound")
print("pages walked with the simulated radio", flush=True)

for i, name in enumerate(theme.THEMES):
    ctx.set("theme", name)
    pump(0.25)
    walk([PAGES[(i * 5 + k * 7) % len(PAGES)] for k in range(4)], "theme " + name, wait=0.2)
ctx.set("theme", "tactical")
pump(0.3)
print("themes walked", flush=True)

# WSPR RECEIVE stays on under every other page
wp = win.extra["WSPR"]
win.show_page("WSPR")
pump(0.3)
wp.rx_btn.click()
until(lambda: wp.rx_btn.isChecked() and ctx.audio.running and "wspr" in ctx._audio_holders, 5, "WSPR RECEIVE on")
mark = len(notes)
walk(PAGES, "WSPR receiving", quiet=False)
assert wp.rx_btn.isChecked() and ctx.audio.running and "wspr" in ctx._audio_holders
bad = [t for t in reds(mark)]
assert not bad, bad
win.show_page("WSPR")
pump(0.3)
wp.rx_btn.click()
win.show_page("LOG")
until(lambda: not ctx.audio.running and not ctx._audio_holders, 3, "sound stops with its last holder")

# a DIGI transmission ends when the page is left
digi = win.digi_page
tone = (0.3 * np.sin(2 * np.pi * 1500 * np.arange(12000 * 6) / 12000)).astype(np.float32)
win.show_page("DIGI")
until(lambda: ctx.audio.running, 5, "DIGI page's sound")
assert digi.transmit(tone)
until(lambda: ctx.rig.state.ptt and ctx.audio.tx_active, 3, "keyed from DIGI")
mark = len(notes)
win.show_page("MAP")
until(lambda: not ctx.rig.state.ptt and not ctx.audio.tx_active, 3, "leaving DIGI unkeys")
pump(0.5)

# one that must outlast page changes does, and nothing else may start meanwhile
win.show_page("DIGI")
until(lambda: ctx.audio.running, 5, "DIGI page's sound again")
ctx.hold_audio("check")                       # (as the WSPR page holds it for its beacon)
assert digi.transmit(tone)
ctx.audio.keep_tx_until = time.monotonic() + 9.0
until(lambda: ctx.rig.state.ptt and ctx.audio.tx_active, 3, "keyed again")
for name in ("RIG", "MAP", "SCAN", "FOX", "CONTEST", "ALE", "LOG", "RIG"):
    win.show_page(name)
    pump(0.45)
    assert ctx.rig.state.ptt and ctx.audio.tx_active, (f"the transmission was cut on going to {name}", ctx.rig.state.ptt, ctx.audio.tx_active, ctx.audio.running, sorted(ctx._audio_holders), [t for l, t in notes[-4:]])
    size_ok("transmitting: " + name)
mark = len(notes)
assert not digi.transmit(tone) and any("Already transmitting" in t for t in reds(mark))
until(lambda: not ctx.rig.state.ptt and not ctx.audio.tx_active, 8, "it ends by itself and unkeys")
ctx.audio.keep_tx_until = 0.0
ctx.release_audio("check")
print("transmissions and page changes agree", flush=True)

# the radio taken away under pages that use its sound
for name in ("RIG", "DIGI", "MAP", "SCAN", "FOX"):
    win.show_page(name)
    until(lambda: ctx.audio.running, 5, f"{name}: sound")
    ctx.rig.disconnect_rig()
    until(lambda: not ctx.rig.connected, 5, "disconnected")
    pump(0.6)
    size_ok("radio gone on " + name)
    win.show_page("LOG")
    until(lambda: not ctx.audio.running, 3, f"sound stops after the radio went, from {name}")
    win.show_page("RIG")
    win.rig_page.connect_selected()
    until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 5, "connected again")
ctx.rig.disconnect_rig()
until(lambda: not ctx.rig.connected, 5, "disconnected at the end of part 1")
win.show_page("LOG")
pump(0.5)
print("part 1 done", flush=True)

# ---- Part 2: a pretend QMX --------------------------------------------------------------------------------------
from tests.emulators import EmuTransport
from tests.test_qrplabs import QmxEmu

emu = QmxEmu()
silent = {"on": False}


class Port(EmuTransport):
    def write(self, data):
        if not silent["on"]:
            super().write(data)


presets.serial_port = lambda preset, port, **kw: Port(emu)
real_start = ctx.audio.start
ctx.audio.start = lambda a="", b="", sim=False: real_start(a, b, sim=True)      # its sound: the simulated band
ctx.settings.set("tx_timeout_s", 130)
qmx = Preset("QMX", "qrplabs-qmx", port="COM99", ptt="cat", audio_in="QMX in", audio_out="QMX out")
ctx.presets.put(qmx)
ctx.rig.connect_preset(qmx)
until(lambda: ctx.rig.connected and ctx.rig.state.freq == 14_074_000, 5, "pretend QMX connected")
assert ctx.rig.state.mode == Mode.DATA_U and ctx.rig.state.smeter is None
walk(PAGES, "QMX")
assert not any(c.startswith("TX") for c in emu.log) and emu.tx == "0", "a page keyed the radio by itself"
assert emu.freq == 14_074_000 and emu.mode == "6", ("a page retuned the radio by itself", emu.freq, emu.mode)
print("pages walked with the pretend QMX", flush=True)

win.show_page("WSPR")
pump(0.3)
for band in ("40 m", "30 m", "20 m"):
    assert wp.tune(band)
    until(lambda: emu.freq == wspr.BANDS[band] and ctx.rig.state.freq == wspr.BANDS[band], 3, "QMX on " + band)
    until(lambda: ctx.rig.state.mode == Mode.DATA_U, 3, "QMX in its DIGI mode")
    assert emu.mode == "6", emu.mode
assert "MD2" not in emu.log, "the QMX was taken out of DIGI into plain USB"
until(lambda: wp.radio_band() == "20 m", 3, "the page knows the band")
assert wp.cannot_beacon() == "", wp.cannot_beacon()

# a transmission through the page the beacon uses: TX, sound, RX
wp.rx_btn.click()
until(lambda: ctx.audio.running, 5, "QMX sound")
emu.log.clear()
assert digi.transmit(tone[:12000 * 3])
ctx.audio.keep_tx_until = time.monotonic() + 5.0
until(lambda: emu.tx == "1" and ctx.rig.state.ptt, 3, "QMX keyed by CAT")
win.show_page("RIG")
pump(1.0)
assert emu.tx == "1", "cut short by a page change"
until(lambda: emu.tx == "0" and not ctx.rig.state.ptt, 6, "QMX let go")
assert [c for c in emu.log if c.startswith("TX") or c == "RX"][:2] == ["TX", "RX"] or \
       [c[:2] for c in emu.log if c[:2] in ("TX", "RX")][:2] == ["TX", "RX"], emu.log
ctx.audio.keep_tx_until = 0.0
win.show_page("WSPR")
pump(0.3)
wp.rx_btn.click()

# split seen, said, ended
emu.ft = "1"
until(lambda: ctx.rig.state.split and ctx.rig.state.tx_freq == emu.freq_b, 3, "split seen")
assert "SPLIT" in wp.cannot_beacon()
ctx.rig.do("split_off") if hasattr(ctx.rig, "do") else None
until(lambda: not ctx.rig.state.split, 3, "split ended")
assert "SP0" in emu.log

# Morse from the radio's own keyer, in CW
ctx.rig.set_mode(Mode.CW)
until(lambda: ctx.rig.state.mode == Mode.CW and emu.mode == "3", 3, "QMX in CW")
ctx.rig.send_cw("TEST", 20, 3.0)
until(lambda: getattr(emu, "keyed", []) == ["TEST"], 3, "KY sent")
assert getattr(emu, "wpm", 0) == 20
until(lambda: not ctx.rig.state.ptt, 6, "keyer time over")
ctx.rig.set_mode(Mode.DATA_U)
until(lambda: emu.mode == "6", 3, "back in DIGI")

# the radio falls silent in mid transmission
win.show_page("DIGI")
until(lambda: ctx.audio.running, 5, "DIGI sound with the QMX")
assert digi.transmit(tone)
until(lambda: emu.tx == "1", 3, "keyed before the silence")
mark = len(notes)
silent["on"] = True
until(lambda: not ctx.rig.connected, 8, "a silent radio is let go")
pump(0.5)
lost = [t for t in reds(mark) if "contact" in t.lower() or "lost" in t.lower() or "answer" in t.lower()]
assert lost, reds(mark)
assert not any("no radio connected" in t for t in reds(mark)), reds(mark)      # said once, not twice
assert not ctx.audio.tx_active and not digi.tx_pending, "still sending sound to a radio that is gone"
size_ok("QMX gone")
walk(PAGES, "after the QMX went", quiet=False)

ctx.shutdown()
print("OK", flush=True)
sys.exit(0)
