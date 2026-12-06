"""Mail radio to radio by the built-in packet link: this station (N0ABC, the real UI with the
simulated radio) and a second station (W1AW, the program's own direct-mail and packet-link code
in a folder of its own). Every frame goes through the modem both ways: what N0ABC plays into its
radio is decoded for W1AW, and W1AW's frames are made into sound and fed to N0ABC's receiver.

First N0ABC calls (RADIO TO RADIO: PACKET, SEND / RECEIVE): keys are exchanged, a filled-in form
goes one way with its data file and a message comes back. Then N0ABC answers in the background
while another page shows, and W1AW calls in.

It runs at the real speed of 1200 baud: about three minutes. Run it by itself. Hidden window,
no radio, no network."""
import tempfile
import os, sys, time, traceback, threading

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_packet_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook
threading.excepthook = lambda args: _hook(args.exc_type, args.exc_value, args.exc_traceback)

from hertzmes import ax25, ax25link, direct, forms
from hertzmes.config import Settings
from hertzmes.dsp import FS
from hertzmes.rig.base import Mode
from hertzmes.secretstore import SecretStore
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.winlink import new_message
from hertzmes.winlink.mailbox import INBOX, OUTBOX, SENT

app = QApplication([])
app.setStyle("Fusion")
ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()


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


def said(level, text):
    return any(l == level and text in t for l, t in notes)


ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
win.show_page("MSG")
mp = win.stack.currentWidget()
digi = win.digi_page
pump(0.3)
radio = mp.packet
assert radio is not None and direct.LINK_PACKET in ctx.direct.links
assert radio._heard in ctx.audio.monitors            # the radio's receive sound reaches the packet link
ctx.audio.monitors.remove(radio._heard)              # here W1AW's sound is fed to it by hand instead

# ---- the air between the two stations -----------------------------------------------------------------
far_link = [None]           # W1AW's packet link of the moment
on_air = []                 # (who, what) for every frame, in order
tx_count = {"N0ABC": 0, "W1AW": 0}
really = digi.transmit


def transmit(samples, *a, **k):
    """What N0ABC plays into its radio reaches W1AW when the transmission is over."""
    ok = really(samples, *a, **k)
    if ok:
        tx_count["N0ABC"] += 1
        heard = np.array(samples, dtype=np.float32)

        def deliver():
            time.sleep(0.2)
            while digi.tx_pending or ctx.audio.tx_active:
                time.sleep(0.01)
            for frame in ax25.Demodulator().feed(np.concatenate([heard, np.zeros(2400, np.float32)])):
                on_air.append(("N0ABC", ax25link.describe(frame.control)[0]))
                if far_link[0] is not None:
                    far_link[0].heard(frame)
        threading.Thread(target=deliver, daemon=True).start()
    return ok


digi.transmit = transmit


class FarAir:
    """W1AW's radio: its frames become sound in N0ABC's receiver, at the speed of the air."""

    def __init__(self):
        self.sending = False

    def busy(self):
        return self.sending or digi.tx_pending or ctx.audio.tx_active or ctx.rig.state.ptt

    def send(self, frames):
        self.sending = True
        try:
            tx_count["W1AW"] += 1
            sound = np.concatenate([ax25.modulate(f, 300 if i == 0 else 30, 0.3) for i, f in enumerate(frames)]
                                   + [np.zeros(600, np.float32)])
            for f in frames:
                on_air.append(("W1AW", ax25link.describe(f.control)[0]))
            for i in range(0, len(sound), 512):
                radio._heard(sound[i:i + 512])
                time.sleep(512 / FS)
        finally:
            self.sending = False


far_air = FarAir()


def far_packet():
    far_link[0] = ax25link.Link(far_air)
    return far_link[0]


far_home = Path(out) / "w1aw"
far_home.mkdir()
far_settings = Settings(far_home / "settings.json")
for key, value in {"callsign": "W1AW", "grid": "FN31", "direct_answer": True, "direct_net": "off",
                   "direct_modem": "packet"}.items():
    far_settings.set(key, value)
far_events = []
far = direct.Direct(far_settings, SecretStore(far_home / "secrets.json"), root=far_home / "direct",
                    on_event=lambda t: (far_events.append(t), print("W1AW:", t, flush=True)))
far.links[direct.LINK_PACKET] = far_packet
far.apply()
until(lambda: any("Answering packet calls to W1AW" in e for e in far_events), 5, "W1AW answering on packet")
far.box.save(OUTBOX, new_message("W1AW", ["N0ABC"], "Net tonight", "The net meets at 0100Z on 146.52.\n"))

# ---- with no radio the link says why --------------------------------------------------------------------
mp.link.select_data("d-packet")
mp._link_changed()
assert mp.direct_mode and mp.link.currentText() == "RADIO TO RADIO: PACKET" and mp.keys_btn.isVisible()
assert "no internet, no gateway" in mp.view.placeholderText() and mp.target.placeholderText() == "Callsign to call"
mp.target.setText("W1AW")
mp.target.setModified(True)
mp.go_btn.click()
until(lambda: not mp._busy, 5, "the call given up")
assert said("error", "connect a radio on the RIG page first") and tx_count["N0ABC"] == 0

# ---- N0ABC calls W1AW: a form goes out, a message comes back, the keys are exchanged ---------------------
win.rig_page.connect_selected()
until(lambda: ctx.rig.connected and ctx.rig.state.freq > 0, 3, "simulated radio connected")
ctx.rig.set_freq(145_010_000)
ctx.rig.set_mode(Mode.FM)
until(lambda: ctx.rig.state.mode == Mode.FM, 3, "FM")
spec = forms.Spec("Checkpoint Report", "W1AW", [forms.Field("line", "Checkpoint", in_subject=True),
                                                forms.Field("text", "Notes")])
template = forms.read_template(forms.write_spec(spec, forms.my_dir()), forms.my_dir(), True)
built = forms.build(template, {"msgto": "W1AW", "checkpoint": "CP 7", "notes": "Bridge out.\nSend a truck."},
                    forms.Station("N0ABC", "EM77"))
ctx.direct.box.save(OUTBOX, new_message("N0ABC", [built.to], built.subject, built.body, built.files))
mp.show_folder(OUTBOX)
assert mp.list.count() == 1 and not ctx.audio.running

t0 = time.time()
mp.go_btn.click()
until(lambda: ctx.audio.running and "packet" in ctx._audio_holders, 5, "the radio's sound runs for the link")
until(lambda: not mp._busy, 240, "the contact with W1AW")
print("contact took %.0f s; transmissions N0ABC %d, W1AW %d" % (time.time() - t0, tx_count["N0ABC"], tx_count["W1AW"]),
      flush=True)
log = "\n".join(mp._log)
assert said("info", "Sent 1, received 1."), (notes[-3:], log[-1500:])
assert "Calling W1AW" in log and "Connected to W1AW" in log, log[:600]
kinds = [k for _, k in on_air]
assert kinds[0] == "SABM" and "UA" in kinds and kinds.count("I") > 10 and "DISC" in kinds, kinds
assert ctx.direct.book.get("W1AW") is not None and far.book.get("N0ABC") is not None      # first contact: keys kept
got = far.box.read(INBOX, far.box.list(INBOX)[0].mid)
text = got.text.replace("\r\n", "\n")
assert got.subject == "Checkpoint Report - CP 7" and "Notes:\nBridge out.\nSend a truck." in text, repr(text)
carried = forms.parse_xml(forms.form_file(got).data)                # the form's data file crossed the air whole
assert carried.values["checkpoint"] == "CP 7" and carried.params["senders_callsign"] == "N0ABC"
assert [e.subject for e in ctx.direct.box.list(INBOX)] == ["Net tonight"] and not ctx.direct.box.list(OUTBOX)
assert [e.subject for e in ctx.direct.box.list(SENT)] == ["Checkpoint Report - CP 7"]
assert mp.folder == INBOX and "Net tonight" in mp.list.item(0).text()
until(lambda: "packet" not in ctx._audio_holders and not ctx.audio.running, 5, "the sound let go after the contact")
until(lambda: not ctx.rig.state.ptt, 3, "unkeyed")

# ---- N0ABC answers in the background, on another page, and W1AW calls in ---------------------------------
far_settings.set("direct_answer", False)
far.apply()                                              # W1AW stops answering: it is the caller now
ctx.set("direct_modem", "packet")
ctx.set("direct_answer", True)
ctx.direct.apply()
win.show_page("LOG")
until(lambda: any("Answering packet calls to N0ABC" in e for e in ctx.direct.log), 8, "N0ABC answering on packet")
until(lambda: ctx.audio.running and ctx._audio_holders == {"packet"}, 5, "the sound runs for answering, on any page")
ctx.direct.box.save(OUTBOX, new_message("N0ABC", ["W1AW"], "Roger", "See you on the net.\n"))
far.box.save(OUTBOX, new_message("W1AW", ["N0ABC"], "Second", "Bring the spare battery.\n"))
del on_air[:]
t0 = time.time()
call = ax25link.Link(far_air, on_event=lambda t: print("W1AW link:", t, flush=True))
far_link[0] = call
result = []


def far_calls():
    try:
        call.open()
        call.connect("W1AW", "N0ABC", timeout=60)
        result.append(far.call(call, "N0ABC", timeout=120))
    except Exception as e:
        result.append(e)


threading.Thread(target=far_calls, daemon=True).start()
until(lambda: result, 240, "W1AW's call to N0ABC")
print("answered contact took %.0f s" % (time.time() - t0), flush=True)
res = result[0]
assert not isinstance(res, Exception), res
assert res.ok and len(res.sent) == 1 and len(res.received) == 1, (res.errors, res.sent, res.received)
until(lambda: any("W1AW (key proved): took 1, gave 1." in e for e in ctx.direct.log), 8, "N0ABC's summary")
assert [e.subject for e in ctx.direct.box.list(INBOX)] == ["Second", "Net tonight"] or \
    sorted(e.subject for e in ctx.direct.box.list(INBOX)) == ["Net tonight", "Second"]
assert sorted(e.subject for e in far.box.list(INBOX)) == ["Checkpoint Report - CP 7", "Roger"]
assert said("info", "Direct mail from W1AW") or any("W1AW" in t for _, t in notes)
assert win.width() == 853

# ---- answering off again: the sound is let go --------------------------------------------------------------
ctx.set("direct_answer", False)
ctx.direct.apply()
until(lambda: "packet" not in ctx._audio_holders, 8, "the sound let go when answering stops")

far.stop()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
