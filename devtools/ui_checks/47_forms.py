"""Forms on the MSG page: the FORMS and CREATE FORM tabs. A form is made line by line, tried,
saved, filled in and put in the outbox with its data file attached; a web-page form (laid out
like Winlink's standard ones, in a made-up tree) is "filled in" by a stand-in for the web
browser; a received form is shown and answered with its reply form; forms are changed, hidden,
shown again, deleted and brought in from a file. Hidden window. No browser is started, nothing
leaves this computer, and the real standard forms are not touched."""
import tempfile
import os, sys, time, traceback, threading
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")      # screenshots and scratch data
print("output folder:", out, flush=True)
home = os.path.join(out, "home_forms_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPlainTextEdit, QPushButton

errors = []
def _hook(*a):
    errors.append("".join(traceback.format_exception(*a)))
    print(errors[-1], flush=True)
    os._exit(1)
sys.excepthook = _hook
threading.excepthook = lambda args: _hook(args.exc_type, args.exc_value, args.exc_traceback)

# ---- a made-up tree of "standard" forms in the scratch data folder (found before the real one) ----
std = Path(home) / "forms" / "Standard_Forms" / "Drill Forms"
std.mkdir(parents=True)
(std.parent / "Standard_Forms_Version.dat").write_text("9.9.9.9\r\n")
(std / "Drill.txt").write_bytes(
    b"Form: Drill_Initial.html,Drill_Viewer.html\r\nReplyTemplate: Drill_Reply.0\r\nTo: <var MsgTo>\r\n"
    b"Subject: DRILL: <var Subjectline>\r\nMsg:\r\n1. Incident: <var inc_name>\r\n2. Message:\r\n<var Message>\r\n"
    b"Sent by <MsgSender>\r\n")
(std / "Drill_Initial.html").write_text(
    "<html><body><form method=\"post\" enctype=\"multipart/form-data\" action=\"http://{FormServer}:{FormPort}\">"
    "<input name=\"MsgTo\"><input name=\"Subjectline\"><input name=\"inc_name\"><textarea name=\"Message\"></textarea>"
    "<input type=\"submit\" name=\"Submit\" value=\"Submit\"></form>{MsgSender}</body></html>")
(std / "Drill_Viewer.html").write_text("<html><body>VIEW <b>{var inc_name}</b> <pre>{var message}</pre></body></html>")
(std / "Drill_Reply.0").write_bytes(b"Form: Drill_Reply.html,Drill_Reply_Viewer.html\r\nTo: <MsgOriginalSender>\r\n"
                                    b"Subject: RE DRILL\r\nMsg:\r\nReply: <var Reply>\r\n")
(std / "Drill_Reply.html").write_text(
    "<html><body>ANSWERING {var inc_name}<form method=\"post\" enctype=\"multipart/form-data\" "
    "action=\"http://{FormServer}:{FormPort}\"><input name=\"Reply\"></form></body></html>")
(std / "Drill_Reply_Viewer.html").write_text("<html>REPLY {var reply}</html>")
(std / "Net Note.txt").write_text("To: W1AW\nSubject: Net note\nMsg:\nNote from <Callsign>:\n")

from hertzmes import forms
from hertzmes.ui import forms_ui
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_msg import ComposeDialog
from hertzmes.winlink import new_message
from hertzmes.winlink.mailbox import INBOX, OUTBOX

# ---- the stand-in for the web browser: it fetches the page and, when told what to type, posts it ----
opened, typing = [], []


def post(url, fields, boundary="----check"):
    body = b"".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode() + v.encode("utf-8")
                    + b"\r\n" for k, v in fields.items()) + f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    urllib.request.urlopen(req, timeout=5).read()


def browser(url):
    opened.append(url)
    assert url.startswith("http://127.0.0.1:"), url

    def go():
        with urllib.request.urlopen(url, timeout=5) as r:
            page = r.read().decode()
        opened.append(page)
        if "/f/" in url and typing:
            time.sleep(0.3)
            post(page.split('action="')[1].split('"')[0], typing.pop(0))
    threading.Thread(target=go, daemon=True).start()


forms_ui.opener = browser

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


def shot(name, w=None):
    pump(0.2)
    (w or win).grab().save(os.path.join(out, f"{name}.png"))


def in_dialog(fn, delay=300, kind=QDialog):
    def go():
        dlg = next((w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible()), None)
        assert dlg is not None, f"no {kind.__name__} opened"
        fn(dlg)
    QTimer.singleShot(delay, go)


def find_button(root, text):
    return next(b for b in root.findChildren(QPushButton) if b.text() == text)


def said(level, text):
    return any(l == level and text in t for l, t in notes)


def fits(what):
    """The window is still the size of the small screen, and every button showing is inside the page."""
    pump(0.1)
    if (win.width(), win.height()) != (853, 533):
        print("TOO BIG", what, win.width(), win.height(), "page needs", mp.minimumSizeHint().width(), "views need",
              [mp.stack.widget(i).minimumSizeHint().width() for i in range(3)],
              [(b.text(), b.minimumSizeHint().width()) for b in mp.findChildren(QPushButton) if b.isVisible()],
              "window needs", win.minimumSizeHint().width(),
              [(win.stack.widget(i).__class__.__name__, win.stack.widget(i).minimumSizeHint().width())
               for i in range(win.stack.count())], flush=True)
    assert (win.width(), win.height()) == (853, 533), (what, win.width(), win.height())
    for b in mp.findChildren(QPushButton):
        if b.isVisible():
            r = b.geometry()
            right = b.mapTo(mp, r.bottomRight() - r.topLeft()).x()
            assert right <= mp.width() and b.height() >= 44 and b.width() >= 44, (what, b.text(), right, mp.width(),
                                                                                  b.width(), b.height())


ctx.set("callsign", "N0ABC")
ctx.set("grid", "EM77")
win.show_page("MSG")
mp = win.stack.currentWidget()
pump(0.3)
fits("mail")
shot("47_mail")
texts = lambda: [b.text() for b in mp.findChildren(QPushButton) if b.isVisible()]
assert texts()[:5] == ["INBOX", "OUTBOX", "SENT", "FORMS", "CREATE FORM"], texts()
assert "NEW" in texts() and "USE FORM" not in texts() and "VIEW FORM" not in texts()

# ---- FORMS: the made-up standard forms are listed, with what each one does ----------------------
mp.forms_tab.click()
pump(0.2)
fits("forms")
assert mp.stack.currentWidget() is mp.forms and mp.forms_tab.isChecked() and not mp.folder_btns[INBOX].isChecked()
assert texts()[5:] == ["USE FORM", "ADD FORM", "EDIT FORM", "DELETE FORM"], texts()
assert not mp.go_btn.isVisible()                     # the link and SEND / RECEIVE belong to the mail
fp = mp.forms
assert [fp.list.item(i).text().split("\n")[0] for i in range(fp.list.count())] == ["Drill", "Net Note"]
about = fp.about.toPlainText()
assert "DRILL" in about and "Winlink standard forms 9.9.9.9" in about and "opens in your web browser" in about
assert "RMS_Express_Form_Drill_Viewer.xml" in about and "It has a reply form" in about and "1. Incident: <var inc_name>" in about
fp.search.setText("note")
assert fp.list.count() == 1 and "Text only" in fp.about.toPlainText()
fp.search.setText("")
shot("47_forms")

# ---- CREATE FORM: tap a kind of line, type its words ----------------------------------------------
mp.create_tab.click()
pump(0.2)
fits("create")
bp = mp.builder
assert mp.stack.currentWidget() is bp and not any(t in texts() for t in ("NEW", "USE FORM"))
assert "Give the form a name" in bp.status.text() and not bp.words.isEnabled()
bp.save_btn.click()
assert said("error", "Give the form a name")
bp.title.setText("Checkpoint Report")
bp.title.textEdited.emit("Checkpoint Report")
bp.to.setText("W1AW")
for kind, words in (("line", "Checkpoint"), ("choice", "Status"), ("check", "Need help?"), ("text", "Notes")):
    bp.kind_btns[kind].click()
    assert bp.words.isEnabled() and bp.words.text() == ""
    assert bp.options.isEnabled() == (kind == "choice")
    bp.words.setText(words)
    bp.words.textEdited.emit(words)
assert "'Status' needs at least two choices" in bp.status.text()
bp.list.setCurrentRow(1)
bp.options.setText("Open; Closed;  ; Unknown")
bp.options.textEdited.emit(bp.options.text())
assert bp.fields[1].options == ["Open", "Closed", "Unknown"]
bp.list.setCurrentRow(0)
bp.subject_btn.click()
assert bp.fields[0].in_subject and bp.subject_btn.text() == "IN SUBJECT: YES" and "+ IN SUBJECT" in bp.list.item(0).text()
bp.kind_btns["heading"].click()                       # goes in after the line chosen ...
bp.words.setText("At the checkpoint")
bp.words.textEdited.emit("At the checkpoint")
bp.up_btn.click()                                     # ... and is moved to the top
assert [f.kind for f in bp.fields] == ["heading", "line", "choice", "check", "text"]
assert bp.list.item(0).text() == "--- AT THE CHECKPOINT ---" and not bp.subject_btn.isEnabled()
assert not bp.up_btn.isEnabled() and bp.down_btn.isEnabled()
bp.kind_btns["number"].click()
bp.remove_btn.click()                                 # a line added by mistake
assert len(bp.fields) == 5 and "5 lines" in bp.status.text()
fits("create filled")
shot("47_create")

# TRY IT: the form as it will be filled in, then the message it writes; nothing is saved
seen = {}


def try_fill(dlg):
    assert isinstance(dlg, forms_ui.FillDialog) and dlg.to.text() == "W1AW"
    assert list(dlg.inputs) == ["checkpoint", "status", "need_help", "notes"]
    dlg.inputs["checkpoint"].setText("CP 4")
    dlg.inputs["status"].select_data("Open")
    find_button(dlg, "NO").click()
    dlg.inputs["notes"].setPlainText("All well.")
    shot("47_fill", dlg)
    assert dlg.width() <= 853 and dlg.height() <= 533
    in_dialog(lambda d: (seen.setdefault("trial", d.findChildren(type(bp.status))[1].text()), d.accept()))
    dlg.accept()


in_dialog(try_fill)
bp.try_btn.click()
pump(0.3)
assert "Subject: Checkpoint Report - CP 4" in seen["trial"] and "Status: Open" in seen["trial"], seen
assert "Need help?: NO" in seen["trial"] and not list(forms.my_dir().iterdir())

bp.save_btn.click()
pump(0.3)
assert said("info", "'Checkpoint Report' is saved in MY FORMS")
assert sorted(p.name for p in forms.my_dir().iterdir()) == [
    "Checkpoint Report Initial.html", "Checkpoint Report Viewer.html", "Checkpoint Report.form.json",
    "Checkpoint Report.txt"]
assert mp.stack.currentWidget() is fp and fp.current().name == "Checkpoint Report" and fp.current().made_here
assert fp.group.currentData() == forms.MINE and "filled in in a window of this program" in fp.about.toPlainText()
assert bp.fields == [] and bp.title.text() == ""
fits("forms after save")

# ---- USE FORM: filled in here, then the message window, then the outbox with the data attached ------
def use_fill(dlg):
    dlg.to.setText("K1ABC")
    dlg.inputs["checkpoint"].setText("CP 7")
    dlg.inputs["status"].select_data("Closed")
    find_button(dlg, "YES").click()
    dlg.inputs["notes"].setPlainText("Bridge out.\nSend a truck.")

    def compose(c):
        assert isinstance(c, ComposeDialog) and c.to.text() == "K1ABC", c
        assert c.subject.text() == "Checkpoint Report - CP 7" and "Need help?: YES" in c.body.toPlainText()
        assert "RMS_Express_Form_Checkpoint Report Viewer.xml" in c.files_note.text()
        shot("47_compose", c)
        c.accept()
    in_dialog(compose, kind=ComposeDialog)
    dlg.accept()


in_dialog(use_fill)
find_button(mp, "USE FORM").click()
pump(0.4)
assert mp.tab == OUTBOX and mp.stack.currentIndex() == 0 and mp.list.count() == 1
msg = mp._current()
assert msg.to == ["K1ABC"] and [f.name for f in msg.files] == ["RMS_Express_Form_Checkpoint Report Viewer.xml"]
sent = forms.parse_xml(msg.files[0].data)
assert sent.values["checkpoint"] == "CP 7" and sent.values["notes"] == "Bridge out.\nSend a truck."
assert sent.params["senders_callsign"] == "N0ABC" and sent.params["grid_square"] == "EM77"
assert "Form:    Checkpoint Report Viewer  (VIEW FORM shows it filled in)" in mp.view.toPlainText()
assert "VIEW FORM" in texts()
fits("outbox with a form")
shot("47_outbox")
mp.view_btn.click()
until(lambda: len(opened) >= 2, 5, "the form shown in the browser")
assert "/v/" in opened[-2] and '<div class="v">CP 7</div>' in opened[-1] and "Send a truck." in opened[-1]

# ---- a web-page form: it goes to the browser, and comes back when its Submit is pressed -------------
mp.forms_tab.click()
fp.group.select_data("Drill Forms")
fp._group_chosen()
fp.list.setCurrentRow(0)
assert fp.current().name == "Drill" and mp.del_form_btn.text() == "DELETE FORM"
del opened[:]
typing.append({"MsgTo": "W1AW", "Subjectline": "Flood", "inc_name": "River <b>", "Message": "Water rising", "Submit": "Submit"})


def drill_compose(c):
    assert c.to.text() == "W1AW" and c.subject.text() == "DRILL: Flood", (c.to.text(), c.subject.text())
    assert c.body.toPlainText().startswith("1. Incident: River <b>\n2. Message:\nWater rising\nSent by N0ABC")
    c.accept()


in_dialog(drill_compose, delay=1500, kind=ComposeDialog)
find_button(mp, "USE FORM").click()
pump(0.3)
assert "/f/" in opened[0] and "N0ABC</body>" in opened[1] and "{FormServer}" not in opened[1]
assert mp.tab == OUTBOX and mp.list.count() == 2
drill = next(m for m in (mp.box.read(OUTBOX, e.mid) for e in mp.box.list(OUTBOX)) if m.subject == "DRILL: Flood")
assert [f.name for f in drill.files] == ["RMS_Express_Form_Drill_Viewer.xml"]
assert forms.parse_xml(drill.files[0].data).reply_template == "Drill_Reply.0"

# giving up in the middle leaves nothing behind
mp.forms_tab.click()
in_dialog(lambda d: (isinstance(d, forms_ui.BrowserWait) or 1 / 0, d.reject()))
find_button(mp, "USE FORM").click()
pump(0.3)
assert mp.tab == "forms" and len(mp.box.list(OUTBOX)) == 2
assert not forms_ui.server(ctx)._fills

# ---- a form that came in: shown, and answered with its reply form ------------------------------------
inbound = new_message("K1ABC", ["N0ABC"], "DRILL: Fire", "1. Incident: Mill fire\n",
                      [("RMS_Express_Form_Drill_Viewer.xml", forms.form_xml(
                          {"display_form": "Drill_Viewer.html", "reply_template": "Drill_Reply.0",
                           "senders_callsign": "K1ABC"}, {"inc_name": "Mill fire", "message": "Smoke <i>seen</i>"}))])
mp.box.save(INBOX, inbound, unread=True)
mp.show_folder(INBOX)
mp.list.setCurrentRow(0)
pump(0.2)
assert "VIEW FORM" in texts() and "Form:    Drill_Viewer" in mp.view.toPlainText()
del opened[:]
mp.view_btn.click()
until(lambda: len(opened) >= 2, 5, "the received form shown")
assert "VIEW <b>Mill fire</b> <pre>Smoke &lt;i&gt;seen&lt;/i&gt;</pre>" in opened[1]     # its text never becomes page

del opened[:]
typing.append({"Reply": "Engine on the way"})


def reply_compose(c):
    assert c.to.text() == "K1ABC" and c.subject.text() == "RE DRILL", (c.to.text(), c.subject.text())
    assert c.body.toPlainText().startswith("Reply: Engine on the way\n--- ") and ">1. Incident: Mill fire" in c.body.toPlainText()
    c.accept()


in_dialog(lambda d: (find_button(d, "REPLY FORM").click(), in_dialog(reply_compose, delay=1500, kind=ComposeDialog)))
find_button(mp, "REPLY").click()
pump(0.3)
assert "ANSWERING Mill fire" in opened[1]                   # the reply page had the first form's fields
answer = next(m for m in (mp.box.read(OUTBOX, e.mid) for e in mp.box.list(OUTBOX)) if m.subject == "RE DRILL")
got = forms.parse_xml(answer.files[0].data)
assert answer.files[0].name == "RMS_Express_Form_Drill_Reply_Viewer.xml" and got.values["msgisreply"] == "True"
assert got.values["reply"] == "Engine on the way" and got.values["msgoriginalbody"].startswith("1. Incident: Mill fire")

# an ordinary message has no VIEW FORM, and REPLY on it is the ordinary reply
mp.box.save(INBOX, new_message("K9ZZZ", ["N0ABC"], "Hello", "Just words.\n"), unread=True)
mp.show_folder(INBOX)
row = next(i for i in range(mp.list.count()) if "Hello" in mp.list.item(i).text())
mp.list.setCurrentRow(row)
pump(0.2)
assert "VIEW FORM" not in texts()
fits("inbox")

# ---- EDIT FORM: one made here goes back to CREATE FORM; any other has its text changed ----------------
mp.forms_tab.click()
fp.group.select_data(forms.MINE)
fp._group_chosen()
assert fp.current().name == "Checkpoint Report"
find_button(mp, "EDIT FORM").click()
pump(0.2)
assert mp.stack.currentWidget() is bp and bp.title.text() == "Checkpoint Report" and len(bp.fields) == 5
assert "Changing 'Checkpoint Report'" in bp.status.text() and bp.fields[2].options == ["Open", "Closed", "Unknown"]
bp.title.setText("Checkpoint Report 2")
bp.save_btn.click()
pump(0.2)
assert fp.current().name == "Checkpoint Report 2" and len(list(forms.my_dir().iterdir())) == 4

fp.group.select_data("Drill Forms")
fp._group_chosen()
fp.list.setCurrentRow(0)


def edit_text(d):
    assert isinstance(d, forms_ui.TemplateText) and d.subject.text() == "DRILL: <var Subjectline>"
    assert "one of the standard forms" in " ".join(l.text() for l in d.findChildren(type(bp.status)))
    d.to.setText("W1AW")
    d.body.setPlainText("Short: <var inc_name>\n")
    shot("47_edit_text", d)
    d.accept()


in_dialog(edit_text)
find_button(mp, "EDIT FORM").click()
pump(0.3)
mine = fp.current()
assert mine.mine and mine.name == "Drill" and mine.header("to") == "W1AW" and fp.group.currentData() == forms.MINE
assert (std / "Drill.txt").read_bytes().startswith(b"Form: Drill_Initial.html")          # the standard one is as it was
assert b"<var MsgTo>" in (std / "Drill.txt").read_bytes()

# ---- DELETE FORM: one of mine is deleted; a standard one is hidden and can be shown again -------------
in_dialog(lambda d: find_button(d, "DELETE").click())
find_button(mp, "DELETE FORM").click()
pump(0.2)
assert not (forms.my_dir() / "Drill.txt").exists() and (std / "Drill_Initial.html").exists()
fp.group.select_data("Drill Forms")
fp._group_chosen()
fp.list.setCurrentRow(1)
assert fp.current().name == "Net Note"
in_dialog(lambda d: find_button(d, "HIDE IT").click())
find_button(mp, "DELETE FORM").click()
pump(0.2)
assert ctx.settings.get("forms_hidden") == ["Standard_Forms/Drill Forms/Net Note.txt"] and (std / "Net Note.txt").exists()
assert [fp.list.item(i).text() for i in range(fp.list.count())] == ["Drill"]
assert fp.group.itemText(fp.group.count() - 1) == "HIDDEN FORMS (1)"
fp.group.select_data(forms_ui.HIDDEN)
fp._group_chosen()
pump(0.1)
assert fp.current().name == "Net Note" and mp.del_form_btn.text() == "SHOW AGAIN"
mp.del_form_btn.click()
pump(0.2)
assert ctx.settings.get("forms_hidden") == [] and mp.del_form_btn.text() == "DELETE FORM"
assert fp.group.findData(forms_ui.HIDDEN) < 0

# ---- ADD FORM: a form from somewhere else comes in with its pages ---------------------------------
usb = Path(out) / "usb"
usb.mkdir()
for name in ("Drill_Initial.html", "Drill_Viewer.html"):
    (usb / name).write_bytes((std / name).read_bytes())
(usb / "Club Drill.txt").write_text("Form: Drill_Initial.html,Drill_Viewer.html\nTo: \nSubject: CLUB <var Subjectline>\nMsg:\n<var Message>\n")
(usb / "notes.txt").write_text("not a form\n")
assert not fp.add_file(usb / "notes.txt") and said("error", "Form not added: notes.txt is not a form template")
assert fp.add_file(usb / "Club Drill.txt") and fp.current().name == "Club Drill" and fp.current().mine
assert sorted(p.name for p in forms.my_dir().iterdir() if "Checkpoint" not in p.name) == [
    "Club Drill.txt", "Drill_Initial.html", "Drill_Viewer.html"]

# ---- a text-only form goes straight to the message window; direct mail takes a form too ---------------
fp.group.select_data("Drill Forms")
fp._group_chosen()
fp.list.setCurrentRow(1)
mp.link.select_data("d-net")
mp._link_changed()
assert mp.tab == "forms"                              # changing the link does not take the forms away


def note_compose(c):
    assert c.to.text() == "W1AW" and c.subject.text() == "Net note" and c.body.toPlainText() == "Note from N0ABC:\n"
    assert c.files_note is None
    c.accept()


in_dialog(note_compose, kind=ComposeDialog)
find_button(mp, "USE FORM").click()
pump(0.3)
assert mp.direct_mode and [e.subject for e in ctx.direct.box.list(OUTBOX)] == ["Net note"]
mp.link.select_data("telnet")
mp._link_changed()

# ---- every theme: the two tabs still fit the small screen ---------------------------------------------
from hertzmes.ui import theme
for name in theme.THEMES:
    ctx.set("theme", name)
    pump(0.15)
    for tab in (mp.forms_tab, mp.create_tab, mp.folder_btns[INBOX]):
        tab.click()
        fits(f"{name} {tab.text()}")
ctx.set("theme", "tactical")

ctx.shutdown()
print("ERRORS", len(errors))
print("OK", flush=True)
