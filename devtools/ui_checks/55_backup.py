"""BACKUP in the real UI: one computer's worth of data (a contact, a radio, a nickname, a stored
password), BACK UP NOW through the window (refused passphrases first), then a second, empty data
folder standing for the new computer: RESTORE FROM A BACKUP through the window (a wrong passphrase
first), the restore that waits, CLOSE HERTZMES NOW, backup.apply_pending() as the start-up would do
it, and a third start that shows the contact and the radio and can read the password. A restore that
is cancelled is tried too. Everything is in scratch folders: no file window opens, nothing goes to the
real Documents folder, no radio, no sound device."""
import tempfile
import os, sys, time, traceback, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STAGES = ("old", "new", "after")                   # each start of the program is a process of its own, as in life
if len(sys.argv) < 3:
    import subprocess
    out = tempfile.mkdtemp(prefix="hertzmes_ui_")  # screenshots and scratch data
    print("output folder:", out, flush=True)
    for stage in STAGES:
        code = subprocess.call([sys.executable, "-u", os.path.abspath(__file__), stage, out])
        if code != 0:
            print("stage", stage, "ended with exit code", code, flush=True)
            sys.exit(1)
    print("OK", flush=True)
    sys.exit(0)

stage, out = sys.argv[1], sys.argv[2]
home_a = os.path.join(out, "home_old")
home_b = os.path.join(out, "home_new")
stick = os.path.join(out, "usb stick")
for d in (home_a, home_b, stick):
    os.makedirs(d, exist_ok=True)
os.environ["HERTZMES_HOME"] = home_a if stage == "old" else home_b
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer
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

from pathlib import Path

from hertzmes import backup, winsound
from hertzmes.logbook import Qso
from hertzmes.rig import cm108
from hertzmes.rig.presets import Preset
from hertzmes.ui import backup_ui
from hertzmes.ui.backup_ui import BackupDialog
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow

cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()

asked, closed = [], []
backup_ui.default_folder = lambda: Path(out) / "documents" / "backups"      # never the real Documents folder
backup_ui.folder_chooser = lambda parent, start: (asked.append(("folder", start)), stick)[1]
backup_ui.file_chooser = lambda parent, start: (asked.append(("file", start)), chosen[0])[1]
backup_ui.closer = lambda window: closed.append(window)                     # the check closes the window itself
chosen = [""]
PASS = "correct horse 42"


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


def start():
    """One start of the program on the data folder HERTZMES_HOME names."""
    ctx = Ctx()
    ctx.settings.set("prop_auto", False)
    notes = []
    ctx.notify.connect(lambda t, l: (notes.append((l, t)), print("NOTE", l, t, flush=True)))
    win = MainWindow(ctx)
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.resize(853, 533)
    win.show()
    pump(0.3)
    return ctx, win, notes


def in_dialog(kind, body, after=300):
    def run():
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible())
        body(dlg)
    QTimer.singleShot(after, run)


def press_confirm(text, after=300):
    """Press a button of the small yes / no window when it opens."""
    def run():
        for w in app.topLevelWidgets():
            if isinstance(w, QDialog) and w.isVisible() and not isinstance(w, BackupDialog):
                for b in w.findChildren(QPushButton):
                    if b.text() == text:
                        asked.append(("confirm", text))
                        QTest.mouseClick(b, Qt.LeftButton)
                        return
        raise AssertionError("no window with a button " + text)
    QTimer.singleShot(after, run)


def fits(dlg, win, what):
    assert dlg.width() <= win.width() and dlg.height() <= win.height(), f"{what} is {dlg.width()}x{dlg.height()}"
    for b in dlg.findChildren(QPushButton):
        if b.isVisible():
            assert b.height() >= 44 and b.width() >= 44, f"{what}: {b.text()!r} is {b.width()}x{b.height()}"


def lines_of(w):
    return [w.item(i).text() for i in range(w.count())]


# ---- the old computer ---------------------------------------------------------------------------------------
def old():
    ctx, win, notes = start()
    ctx.set("callsign", "N0ABC")
    ctx.set("grid", "FN31pr")
    ctx.log.save(Qso("K1XYZ", 14_074_000, "FT8", "-05", "-11", "FN42", "Ann", "first one", 1_780_000_000))
    ctx.log.save(Qso("DL1BBB", 7_030_000, "CW", "599", "599", "JO62", "Hans", "", 1_780_100_000))
    ctx.presets.put(Preset("FIELD RADIO", "yaesu-ft891", port="COM77", baud=38400))
    ctx.settings.set("last_preset", "FIELD RADIO")
    ctx.nicknames.set("K1XYZ", "Annie")
    ctx.secrets.set("log.qrz.key", "QRZ-SECRET-KEY")
    os.makedirs(os.path.join(home_a, "sigid"))
    with open(os.path.join(home_a, "sigid", "index.json"), "w") as fh:
        fh.write("[]" + " " * 5000)
    os.makedirs(os.path.join(home_a, "pictures"))
    with open(os.path.join(home_a, "pictures", "one.png"), "wb") as fh:
        fh.write(b"picture")
    steps = []


    def make_one(dlg):
        pump(0.3)
        fits(dlg, win, "the backup window")
        assert dlg.stack.currentIndex() == 0 and dlg.go.text() == "BACK UP NOW" and dlg.go.isDefault()
        assert not dlg.cancel_btn.isVisible() and not dlg.quit_btn.isVisible()
        text = " ".join(lines_of(dlg.holds))
        assert "2 contacts in the log" in text and "1 nickname" in text, text
        assert "NO PASSPHRASE" in text and "QRZ" in text, text            # says exactly what would have to be retyped
        assert "signal database" in text and "pictures received" in text, text
        assert "Only the passwords are locked" in text, text
        assert "No backup has been made from here yet." == dlg.status.text(), dlg.status.text()
        assert str(Path(out) / "documents" / "backups") in dlg.folder.text(), dlg.folder.text()
        dlg.grab().save(os.path.join(out, "backup_window.png"))
        QTest.mouseClick(dlg.folder_btn, Qt.LeftButton)                   # the "USB stick"
        assert asked[-1][0] == "folder" and stick in dlg.folder.text(), dlg.folder.text()
        # a passphrase that is too short, then two that differ: nothing is written
        dlg.passphrase.setFocus()
        QTest.keyClicks(dlg.passphrase, "short")
        QTest.keyClicks(dlg.again, "short")
        QTest.mouseClick(dlg.go, Qt.LeftButton)
        assert "at least 8 characters" in dlg.status.text(), dlg.status.text()
        dlg.passphrase.clear(); dlg.again.clear()
        QTest.keyClicks(dlg.passphrase, PASS)
        assert "locked with your passphrase" in " ".join(lines_of(dlg.holds))
        QTest.keyClicks(dlg.again, PASS + "x")
        QTest.keyClick(dlg.again, Qt.Key_Return)
        assert dlg.status.text() == "The two passphrases are not the same.", dlg.status.text()
        assert not os.listdir(stick)
        dlg.again.clear()
        QTest.keyClicks(dlg.again, PASS)
        dlg.grab().save(os.path.join(out, "backup_window_passphrase.png"))
        QTest.keyClick(dlg.again, Qt.Key_Return)                          # ENTER does the obvious thing
        until(lambda: dlg.made is not None, 60, "the backup")
        assert dlg.status.text().startswith("Backup written:") and "locked with your passphrase" in dlg.status.text()
        assert dlg.passphrase.text() == "" and dlg.again.text() == ""
        fits(dlg, win, "the backup window afterwards")
        dlg.grab().save(os.path.join(out, "backup_window_done.png"))
        steps.append(str(dlg.made.path))
        QTest.keyClick(dlg, Qt.Key_Escape)                                # ESC closes


    in_dialog(BackupDialog, make_one)
    BackupDialog(win, ctx).exec()
    assert len(steps) == 1, steps
    made = steps[0]
    assert os.path.dirname(made) == stick and os.listdir(stick) == [os.path.basename(made)], os.listdir(stick)
    assert not (Path(out) / "documents").exists()
    assert ctx.settings.get("backup_folder") == stick and ctx.settings.get("backup_last_ts") > 0
    with zipfile.ZipFile(made) as z:
        names = z.namelist()
        blob = b"".join(z.read(n) for n in names)
    assert "data/log.db" in names and "data/presets.json" in names and "secrets.locked" in names, names
    assert not any(n.startswith(("data/sigid", "data/pictures", "data/secrets")) for n in names), names
    assert b"QRZ-SECRET-KEY" not in blob                                  # the password is nowhere in clear
    assert any("Backup written" in t for _l, t in notes), notes
    assert (win.width(), win.height()) == (853, 533), (win.width(), win.height())
    return ctx


# ---- the new computer: an empty data folder -----------------------------------------------------------------
def new():
    steps = []
    made = os.path.join(stick, os.listdir(stick)[0])
    assert backup.apply_pending() is None                                 # the usual start: nothing waits
    ctx, win, notes = start()
    assert ctx.log.count() == 0 and ctx.presets.get("FIELD RADIO") is None and ctx.secrets.get("log.qrz.key") == ""
    ctx.log.save(Qso("W9OLD", 3_573_000, "FT8", "", "", "", "", "made on the new computer", 1_780_200_000))
    chosen[0] = made


    def cancelled(dlg):
        """Stage a restore without the passwords, then think better of it."""
        pump(0.3)
        QTest.mouseClick(dlg.tab_restore, Qt.LeftButton)
        assert dlg.stack.currentIndex() == 1 and not dlg.go.isEnabled() and dlg.go.text() == "RESTORE THIS BACKUP"
        assert not dlg.unlock.isVisible() and not dlg.without.isVisible()
        QTest.mouseClick(dlg.file_btn, Qt.LeftButton)
        until(lambda: dlg.info is not None, 30, "the look at the file")
        text = " ".join(lines_of(dlg.lines))
        assert "2 contacts in the log" in text and "locked with the passphrase" in text and "this computer" in text, text
        assert "RESTORING REPLACES" in text and "1 contact in the log" in text, text
        assert dlg.unlock.isVisible() and dlg.without.isVisible() and dlg.go.isEnabled()
        fits(dlg, win, "the restore page")
        dlg.grab().save(os.path.join(out, "restore_window_file.png"))
        QTest.mouseClick(dlg.go, Qt.LeftButton)                           # no passphrase typed: asked for, nothing staged
        assert "Type the passphrase" in dlg.status.text() and backup.pending() is None
        QTest.keyClicks(dlg.unlock, "not the passphrase")
        press_confirm("RESTORE")
        QTest.mouseClick(dlg.go, Qt.LeftButton)
        until(lambda: "not the passphrase" in dlg.status.text(), 60, "the wrong passphrase refused")
        assert backup.pending() is None and dlg.go.isEnabled() and dlg.unlock.text() == ""
        press_confirm("CANCEL")                                           # the question answered with CANCEL
        QTest.mouseClick(dlg.without, Qt.LeftButton)
        QTest.mouseClick(dlg.go, Qt.LeftButton)
        pump(0.6)
        assert backup.pending() is None and asked[-1] == ("confirm", "CANCEL")
        press_confirm("RESTORE")
        QTest.mouseClick(dlg.go, Qt.LeftButton)
        until(lambda: dlg.staged is not None, 60, "the restore staged")
        waiting = backup.pending()
        assert waiting and waiting["passwords"] is False, waiting
        assert dlg.cancel_btn.isVisible() and dlg.quit_btn.isVisible() and not dlg.go.isVisible()
        text = " ".join(lines_of(dlg.lines))
        assert "IS READY" in text and "type these in again" in text and "QRZ" in text, text
        fits(dlg, win, "the restore that waits")
        dlg.grab().save(os.path.join(out, "restore_window_waiting.png"))
        QTest.mouseClick(dlg.cancel_btn, Qt.LeftButton)
        assert backup.pending() is None and "cancelled" in dlg.status.text() and dlg.go.isVisible()
        steps.append("cancelled")
        QTest.mouseClick(dlg.close_btn, Qt.LeftButton)


    in_dialog(BackupDialog, cancelled)
    BackupDialog(win, ctx).exec()
    assert steps[-1] == "cancelled" and backup.apply_pending() is None and ctx.log.count() == 1


    def restored(dlg):
        pump(0.3)
        assert dlg.stack.currentIndex() == 1                              # opened on the RESTORE page when asked to
        QTest.mouseClick(dlg.file_btn, Qt.LeftButton)
        until(lambda: dlg.info is not None, 30, "the look at the file")
        QTest.keyClicks(dlg.unlock, PASS)
        press_confirm("RESTORE")
        QTest.keyClick(dlg.unlock, Qt.Key_Return)
        until(lambda: dlg.staged is not None, 60, "the restore staged")
        assert backup.pending()["passwords"] is True
        assert ctx.log.count() == 1 and ctx.presets.get("FIELD RADIO") is None     # nothing in use has changed
        steps.append("staged")
        QTest.mouseClick(dlg.quit_btn, Qt.LeftButton)


    in_dialog(BackupDialog, restored)
    BackupDialog(win, ctx, restore=True).exec()
    assert steps[-1] == "staged" and closed == [win], closed
    assert any("close Hertzmes and start it again" in t for _l, t in notes), notes
    staged = Path(home_b) / backup.STAGING
    assert not any(b"QRZ-SECRET-KEY" in p.read_bytes() for p in staged.rglob("*") if p.is_file())


    def reopened(dlg):
        """Opened again before the restart: it shows the restore that waits."""
        pump(0.3)
        assert dlg.stack.currentIndex() == 1 and dlg.cancel_btn.isVisible() and dlg.quit_btn.isVisible()
        assert "IS READY" in lines_of(dlg.lines)[0] and not dlg.file_btn.isEnabled()
        steps.append("waiting")
        QTest.mouseClick(dlg.close_btn, Qt.LeftButton)


    in_dialog(BackupDialog, reopened)
    BackupDialog(win, ctx).exec()
    assert steps[-1] == "waiting"
    assert (win.width(), win.height()) == (853, 533), (win.width(), win.height())
    return ctx


# ---- the next start: the restore is put in place before anything is opened ------------------------------------
def after():
    staged = Path(home_b) / backup.STAGING
    done = backup.apply_pending()
    assert done is not None and done.ok, done
    print("START", done.text, flush=True)
    assert done.aside is not None and (done.aside / "log.db").is_file() and not staged.exists()
    assert backup.pending() is None and backup.apply_pending() is None
    ctx, win, notes = start()
    assert ctx.log.count() == 2, ctx.log.count()
    assert sorted(q.call for q in ctx.log.entries()) == ["DL1BBB", "K1XYZ"]
    p = ctx.presets.get("FIELD RADIO")
    assert p is not None and p.model_id == "yaesu-ft891" and p.port == "COM77", p
    assert ctx.secrets.get("log.qrz.key") == "QRZ-SECRET-KEY"            # readable by this login again
    assert ctx.settings.get("callsign") == "N0ABC" and ctx.nicknames.get("K1XYZ") == "Annie"
    assert ctx.settings.get("last_preset") == "FIELD RADIO"               # the same computer: nothing was made safe
    win.show_page("LOG")
    lp = win.stack.currentWidget()
    pump(0.4)
    cells = {lp.table.item(r, c).text() for r in range(lp.table.rowCount()) for c in range(lp.table.columnCount())
             if lp.table.item(r, c) is not None}
    assert any("K1XYZ" in c or "Annie" in c for c in cells) and any("DL1BBB" in c for c in cells), cells
    win.grab().save(os.path.join(out, "restore_log_page.png"))
    win.show_page("RIG")
    rp = win.stack.currentWidget()
    pump(0.3)
    assert any("FIELD RADIO" in rp.preset.itemText(i) for i in range(rp.preset.count()))
    assert (win.width(), win.height()) == (853, 533), (win.width(), win.height())

    # ---- the window in the red night colours, for the eye ----------------------------------------------------------
    ctx.set("theme", "night")
    pump(0.3)
    in_dialog(BackupDialog, lambda dlg: (pump(0.3), dlg.grab().save(os.path.join(out, "backup_window_night.png")),
                                         QTest.mouseClick(dlg.close_btn, Qt.LeftButton)))
    BackupDialog(win, ctx).exec()

    return ctx


ctx = {'old': old, 'new': new, 'after': after}[stage]()
ctx.shutdown()
print('ERRORS', len(errors))
print('STAGE', stage, 'OK', flush=True)
