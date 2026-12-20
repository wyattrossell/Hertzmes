"""A newer version has been published: the window that asks, in the real UI. REMIND ME TOMORROW and IN A
WEEK put the reminder off; INSTALL NOW fetches the installer, shows how far it is, and starts it (a
stand-in: nothing is run) and Hertzmes closes; a file that is not what the release described is refused;
nothing is asked over another window or during a transmission. GitHub is a stand-in on this computer:
the real one is never asked."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_update_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook

app = QApplication([])
app.setStyle("Fusion")

import threading
from http.server import HTTPServer

from hertzmes import updates
from hertzmes.ui import update_ui
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from tests import test_updates as tu

srv = HTTPServer(("127.0.0.1", 0), tu._Git)
threading.Thread(target=srv.serve_forever, daemon=True).start()
git = f"http://127.0.0.1:{srv.server_address[1]}/latest"
base, body = tu._release(git, body=b"pretend installer " * 60000)       # about a megabyte
updates.installed = lambda: True                 # as a copy put in place by Setup
updates.kind = lambda system="", machine="": "Setup.exe"      # whatever computer the check runs on
started = []
update_ui.starter = lambda path: (started.append(path), True)[1]
update_ui.WAIT_MS = 100

ctx = Ctx()
notes = []
ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
ctx.settings.set("prop_auto", False)
ctx.set("callsign", "N0ABC")
ctx.settings.set("update_url", git)
ctx.settings.set("update_files", base)
win = MainWindow(ctx)
win.setAttribute(Qt.WA_DontShowOnScreen)
win.resize(853, 533)
win.show()
closed = []
win.close = lambda: closed.append(True)          # the check goes on after "Hertzmes closes"
update_ui.install(ctx, win)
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


def dialog():
    d = QApplication.activeModalWidget()
    return d if isinstance(d, update_ui.UpdateDialog) else None


def with_dialog(fn, timeout=8.0):
    """Start a look for a newer version, and run fn(dialog) once the window is up. Returns after it shut."""
    done, t0 = [], time.time()

    def look():
        d = dialog()
        if d is None:
            if time.time() - t0 > timeout:
                done.append("no window")
                return
            QTimer.singleShot(50, look)
            return
        try:
            fn(d)
        finally:
            done.append("ok")
    QTimer.singleShot(50, look)
    assert ctx.check_updates() is True
    until(lambda: done and dialog() is None, timeout + 20, "the update window opening and shutting")
    assert done == ["ok"], done


def fits(d):
    assert d.width() <= 853 - 2 * m and d.height() <= 533 - 2 * m, (d.width(), d.height())
    for b in (d.tomorrow, d.week, d.go):
        assert b.isVisible() and b.height() >= 44, (b.text(), b.height())


# ---- 1. the window, and REMIND ME TOMORROW ---------------------------------------------------------------------------
def first(d):
    fits(d)
    assert "9.1.0" in d.note.text() and updates.__version__ in d.note.text() and "1 MB" in d.note.text(), d.note.text()
    assert "not touched" in d.note.text()
    d.grab().save(os.path.join(out, "update_window.png"))
    win.grab().save(os.path.join(out, "update_over_window.png"))
    d.tomorrow.click()
with_dialog(first)
left = ctx.settings.get("update_snooze_until") - time.time()
assert 86000 < left <= 86400, left
assert ctx.check_updates() is True               # the next start: looked, and nothing asked
pump(1.0)
assert dialog() is None and not started

# ---- 2. the reminder is due again: REMIND ME IN A WEEK ---------------------------------------------------------------
ctx.settings.set("update_snooze_until", int(time.time()) - 5)
with_dialog(lambda d: d.week.click())
left = ctx.settings.get("update_snooze_until") - time.time()
assert 6.9 * 86400 < left <= 7 * 86400, left
ctx.settings.set("update_snooze_until", 0)

# ---- 3. not during a transmission ------------------------------------------------------------------------------------
ctx.rig.state.ptt = True
assert ctx.check_updates() is True
pump(1.2)
assert dialog() is None                          # waiting for the transmission to end
seen = []
def after_tx(d):
    seen.append(True)
    d.reject()                                   # shut without choosing: asked again at the next start
QTimer.singleShot(100, lambda: setattr(ctx.rig.state, "ptt", False))
done3 = []
def look3():
    d = dialog()
    if d is None:
        QTimer.singleShot(50, look3)
        return
    after_tx(d)
    done3.append(True)
QTimer.singleShot(150, look3)
until(lambda: done3 and dialog() is None, 8, "the window after the transmission")
assert ctx.settings.get("update_snooze_until") == 0

# ---- 4. a file that is not what the release described is refused -----------------------------------------------------
tu._release(git, body=b"pretend installer " * 60000, digest="0" * 64)
def bad(d):
    d.go.click()
    until(lambda: not d._busy, 15, "the bad download ending")
    assert "checksum" in d.status.text() and d.go.isVisible() and not d.stop.isVisible(), d.status.text()
    assert not started and not os.listdir(str(update_ui.folder()))
    d.grab().save(os.path.join(out, "update_refused.png"))
    d.reject()
with_dialog(bad)

# ---- 5. INSTALL NOW --------------------------------------------------------------------------------------------------
tu._release(git, body=body)
def good(d):
    d.go.click()
    assert d.stop.isVisible() and not d.go.isVisible() and d.bar.isVisible()
    until(lambda: not d._busy, 15, "the download")
with_dialog(good)
assert len(started) == 1 and started[0].name == "Hertzmes-9.1.0-Setup.exe", started
assert open(started[0], "rb").read() == body
pump(0.3)
assert closed == [True], closed                  # Hertzmes closes so that Setup can replace its files
assert (win.width(), win.height()) == (853, 533)
assert not [n for n in notes if n[0] == "error"], notes

# ---- 6. a copy run from its project folder is told, and offered nothing to install -----------------------------------
updates.installed = lambda: False
def dev(d):
    assert not d.go.isVisible() and "git pull" in d.note.text(), d.note.text()
    d.tomorrow.click()
with_dialog(dev)
assert len(started) == 1

srv.shutdown()
ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
