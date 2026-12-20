"""MORE > CONTACTS: the address book. A contact is added, changed and deleted through the real windows, groups are
made, renamed and deleted, the chooser hands back one person or a whole group, and TEXT A PHONE and a new message
fill their address boxes from it. The window must stay exactly 853x533 throughout. Nothing is transmitted (the text
window gets a stand-in page that only writes down what it was asked to send); every number and address is made up."""
import tempfile
import os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
out = tempfile.mkdtemp(prefix="hertzmes_ui_")
print("output folder:", out, flush=True)
home = os.path.join(out, "home_contacts_%d" % os.getpid())
os.makedirs(home)
os.environ["HERTZMES_HOME"] = home
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton


def _hook(*a):
    print("".join(traceback.format_exception(*a)), flush=True)
    os._exit(1)
sys.excepthook = _hook

from hertzmes import contacts, winsound
from hertzmes.rig import cm108
cm108.backend = cm108._Nowhere()
winsound.backend = winsound._Nowhere()
from hertzmes.ui import contacts_ui
from hertzmes.ui.aprs_ui import TextDialog
from hertzmes.ui.context import Ctx
from hertzmes.ui.main_window import MainWindow
from hertzmes.ui.pages_contacts import ContactsPage
from hertzmes.ui.pages_msg import ComposeDialog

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


def size_ok(what):
    assert win.size().toTuple() == (853, 533), (what, win.size().toTuple())


def fits(w, what):
    p = w.mapTo(win, QPoint(0, 0))
    assert w.isVisible() and w.height() >= 44 and w.width() >= 44 and p.x() >= m and p.y() >= m \
        and p.x() + w.width() <= win.width() - m and p.y() + w.height() <= win.height() - m, (what, p, w.size())


def later(fn, ms=300):
    QTimer.singleShot(ms, fn)


def top_dialog(kind=QDialog):
    return next(w for w in app.topLevelWidgets() if isinstance(w, kind) and w.isVisible() and w is not win)


def small_enough(dlg, what):
    assert dlg.width() <= 853 and dlg.height() <= 533, (what, dlg.size())
    for b in dlg.findChildren(QPushButton):
        if b.isVisible():
            assert b.height() >= 44, (what, b.text(), b.height())


def press(text, tries=60):
    def run():
        # the window on top first: GROUPS has a DELETE GROUP button of its own under the question's
        tops = [app.activeModalWidget()] + list(app.topLevelWidgets())
        dlg = next((w for w in tops if isinstance(w, QDialog) and w.isVisible() and w is not win
                    and any(b.text() == text for b in w.findChildren(QPushButton))), None)
        if dlg is None:
            assert tries > 0, "no dialog with a " + text + " button"
            QTimer.singleShot(100, press(text, tries - 1))
            return
        next(b for b in dlg.findChildren(QPushButton) if b.text() == text).click()
    return run


def book_names():
    return [c.name for c in book.all()]


size_ok("start")
book = contacts.for_settings(ctx.settings)
assert book.groups() == ["FAMILY", "TAC GROUP", "EMERGENCY"] and len(book) == 0
assert os.path.exists(os.path.join(home, "contacts.json"))

# ---- the page is reached from MORE -------------------------------------------------------------------------------------
win.more_btn.click()
pump(0.3)
tile = win.nav.button(win.page_index["CONTACTS"])
fits(tile, "CONTACTS tile")
assert "ADDRESS BOOK AND GROUPS" in tile.text()
win.show_page("CONTACTS")
pump(0.3)
page = win.extra["CONTACTS"]
assert isinstance(page, ContactsPage)
size_ok("page shown")
for b in (page.add_btn, page.edit_btn, page.del_btn, page.groups_btn, page.group, page.search):
    fits(b, b.text() if hasattr(b, "text") and b.text() else "box")
assert "empty" in page.status.text() and not page.edit_btn.isEnabled()
win.grab().save(os.path.join(out, "contacts_empty.png"))


# ---- ADD: a refusal in words, then the contact ----------------------------------------------------------------------
def add_dana():
    d = top_dialog(contacts_ui.ContactDialog)
    small_enough(d, "contact dialog")
    size_ok("contact dialog")
    d.grab().save(os.path.join(out, "contact_dialog.png"))
    d.name.setText("Dana Smith")
    d.phone.setText("606-555")
    d.try_accept()
    assert d.isVisible() and "digits" in d.note.text(), d.note.text()
    d.phone.setText("606-555-0123")
    d.email.setText("dana@example")
    d.try_accept()
    assert d.isVisible() and "e-mail" in d.note.text(), d.note.text()
    d.email.setText("dana@example.org")
    d.group_btns["FAMILY"].click()
    d.try_accept()
    assert not d.isVisible()


later(add_dana)
page.add_btn.click()
assert book_names() == ["Dana Smith"] and book.all()[0].groups == ["FAMILY"] and book.all()[0].phone == "6065550123"
assert page.list.count() == 1 and "606-555-0123" in page.list.item(0).text() and "[FAMILY]" in page.list.item(0).text()
assert page.list.item(0).sizeHint().height() >= 44 and page.edit_btn.isEnabled()
size_ok("added")


def add_lee():
    d = top_dialog(contacts_ui.ContactDialog)
    d.name.setText("Lee Ortiz")
    d.callsign.setText("k1abc-9")
    d.email.setText("lee@example.org")
    d.group_btns["TAC GROUP"].click()
    d.name.returnPressed.emit()                    # ENTER does the obvious thing
    assert not d.isVisible()


later(add_lee)
page.add_btn.click()


def add_max():
    d = top_dialog(contacts_ui.ContactDialog)
    d.name.setText("Max Reyes")
    d.phone.setText("(606) 555-0199")
    d.group_btns["FAMILY"].click()
    d.try_accept()


later(add_max)
page.add_btn.click()
assert book_names() == ["Dana Smith", "Lee Ortiz", "Max Reyes"], book_names()
assert book.find("lee ortiz").callsign == "K1ABC-9"
size_ok("three added")

# ---- the group filter and the search --------------------------------------------------------------------------------------
page.group.select_data("FAMILY")
page._fill()
assert [page.list.item(i).text().split("\n")[0] for i in range(page.list.count())] == ["Dana Smith", "Max Reyes"]
page.group.select_data("")
page.search.setText("k1abc")
assert page.list.count() == 1 and page.list.item(0).text().startswith("Lee Ortiz")
page.search.setText("")
assert page.list.count() == 3

# ---- EDIT: a double tap / the button; the same screen filled in ------------------------------------------------------------
page.list.setCurrentRow(1)
assert page.current_id() == book.find("Lee Ortiz").id


def edit_lee():
    d = top_dialog(contacts_ui.ContactDialog)
    assert d.name.text() == "Lee Ortiz" and d.group_btns["TAC GROUP"].isChecked() and not d.group_btns["FAMILY"].isChecked()
    d.phone.setText("606 555 0155")
    d.notes.setText("net control on Tuesdays")
    d.group_btns["EMERGENCY"].click()
    d.try_accept()


later(edit_lee)
page.edit_btn.click()
lee = book.find("Lee Ortiz")
assert lee.phone == "6065550155" and lee.groups == ["TAC GROUP", "EMERGENCY"] and lee.notes.startswith("net control")
size_ok("edited")

# ---- DELETE asks first -------------------------------------------------------------------------------------------------------
page.list.setCurrentRow(2)
assert page.current_id() == book.find("Max Reyes").id
later(press("CANCEL"))
page.del_btn.click()
assert len(book) == 3
later(press("DELETE"))
page.del_btn.click()
assert book_names() == ["Dana Smith", "Lee Ortiz"], book_names()
book.add("Max Reyes", phone="606-555-0199", groups=["FAMILY"])
size_ok("deleted")

# ---- GROUPS: make one, rename it, tag a contact, delete it; the people stay -------------------------------------------------
def groups_window():
    g = top_dialog(contacts_ui.GroupsDialog)
    small_enough(g, "groups dialog")
    size_ok("groups dialog")
    assert g.list.count() == 3 and "FAMILY   (2 PEOPLE)" in g.list.item(0).text()
    g.grab().save(os.path.join(out, "groups_dialog.png"))

    def fill(text):
        def run():
            f = top_dialog(contacts_ui.FormDialog)
            f.edits["name"].setText(text)
            f.accept()
        return run
    later(fill("Church choir"))
    g.new_btn.click()
    assert "CHURCH CHOIR" in book.groups()
    g.list.setCurrentRow(g.list.count() - 1)
    later(fill("Choir"))
    g.rename_btn.click()
    assert "CHOIR" in book.groups() and "CHURCH CHOIR" not in book.groups()
    book.update(book.find("Dana Smith").id, groups=["FAMILY", "CHOIR"])
    g._fill("CHOIR")
    assert "CHOIR   (1 PERSON)" in g.list.currentItem().text()
    later(fill("family"))                           # a name already taken is refused, in words
    g.list.setCurrentRow(0)
    g.new_btn.click()
    assert [t for l, t in notes if l == "error" and "already a group" in t], notes
    g._fill("CHOIR")
    later(press("DELETE GROUP"), 600)
    g.delete_btn.click()
    assert "CHOIR" not in book.groups()
    g.accept()


later(groups_window)
page.groups_btn.click()
assert book.find("Dana Smith").groups == ["FAMILY"] and len(book) == 3
size_ok("groups")


# ---- the chooser: one person --------------------------------------------------------------------------------------------------
def choose_one():
    c = top_dialog(contacts_ui.Chooser)
    small_enough(c, "chooser")
    size_ok("chooser")
    assert c.list.count() == 3 and c.group_btn.isHidden()              # everybody here has a number
    c.search.setText("lee")
    assert c.list.count() == 1 and "606-555-0155" in c.list.item(0).text()
    c.search.setText("")
    c.list.setCurrentRow(2)
    c.grab().save(os.path.join(out, "chooser.png"))
    c.pick_btn.click()


later(choose_one)
got = contacts_ui.pick(win, ctx, "phone")
assert got.group == "" and [c.name for c in got.contacts] == ["Max Reyes"]
size_ok("one chosen")


# ---- ... a whole group, and what is left out -----------------------------------------------------------------------------------
def choose_group_email():
    c = top_dialog(contacts_ui.Chooser)
    assert c.list.count() == 2                                          # Max has no e-mail address
    c.group.select_data("FAMILY")
    c._fill()
    assert c.list.count() == 1 and not c.group_btn.isHidden()
    assert c.group_btn.text() == "EVERYONE IN FAMILY (1)", c.group_btn.text()
    assert "1 more in FAMILY has no e-mail address and is left out" in c.note.text(), c.note.text()
    fits_dialog = [b for b in c.findChildren(QPushButton) if b.isVisible()]
    assert all(b.height() >= 44 for b in fits_dialog)
    c.group_btn.click()


later(choose_group_email)
got = contacts_ui.pick(win, ctx, "email")
assert got.group == "FAMILY" and [c.name for c in got.contacts] == ["Dana Smith"] and got.missing == 1
later(press("CANCEL"))
assert contacts_ui.pick(win, ctx, "callsign") is None


# ---- TEXT A PHONE fills from a contact ----------------------------------------------------------------------------------------------
class FakePage:
    def __init__(self):
        self.ctx = ctx
        self.sent = []

    def send_text(self, to, text):
        self.sent.append((to, text))
        return True


fake = FakePage()
t = TextDialog(win, fake)
t.show()
pump(0.2)
small_enough(t, "text dialog")
assert t.contacts_btn.height() >= 44
t.grab().save(os.path.join(out, "text_dialog.png"))


def pick_lee():
    c = top_dialog(contacts_ui.Chooser)
    c.search.setText("lee")
    c.pick_btn.click()


later(pick_lee)
t.contacts_btn.click()
assert t.to.text() == "606-555-0155" and t.name.text() == "Lee Ortiz", (t.to.text(), t.name.text())
assert "To Lee Ortiz (606-555-0155)" in t.goes.text(), t.goes.text()
t.text.setText("on my way")
t._send()
assert fake.sent == [("6065550155", "on my way")], fake.sent
assert book.by_phone("6065550155").name == "Lee Ortiz" and len(book) == 3     # the name typed there is kept in the book

fake.sent.clear()
t = TextDialog(win, fake)
t.show()


def pick_family():
    c = top_dialog(contacts_ui.Chooser)
    c.group.select_data("FAMILY")
    c._fill()
    assert c.group_btn.text() == "EVERYONE IN FAMILY (2)", c.group_btn.text()
    c.group_btn.click()


later(pick_family)
t.contacts_btn.click()
assert t.to.text() == "EVERYONE IN FAMILY (2)" and not t.name.isEnabled(), t.to.text()
assert "Dana Smith, Max Reyes" in t.goes.text(), t.goes.text()
t.text.setText("the power is out here")
notes.clear()
t._send()
assert fake.sent == [("6065550123", "the power is out here"), ("6065550199", "the power is out here")], fake.sent
assert [x for l, x in notes if "2 of 2 texts" in x], notes
size_ok("text sent")

# typing over a group's words goes back to one telephone
t = TextDialog(win, fake)
later(pick_family)
t.contacts_btn.click()
t.to.setText("606-555-0111")
assert t.name.isEnabled() and not t._group and "606-555-0111" in t.goes.text()
t.reject()

# ---- a new message: e-mail addresses are added to TO, callsigns for direct mail -------------------------------------------------
cd = ComposeDialog(win, ctx)
cd.show()
pump(0.2)
small_enough(cd, "compose dialog")
cd.to.setText("someone@example.net")


def pick_all_email():
    c = top_dialog(contacts_ui.Chooser)
    c.group.select_data("")
    c._fill()
    c.list.setCurrentRow(1)
    c.pick_btn.click()


later(pick_all_email)
cd.contacts_btn.click()
assert cd.to.text() == "someone@example.net; lee@example.org", cd.to.text()


def pick_dana_group():
    c = top_dialog(contacts_ui.Chooser)
    c.group.select_data("FAMILY")
    c._fill()
    c.group_btn.click()


later(pick_dana_group)
cd.contacts_btn.click()
assert cd.to.text() == "someone@example.net; lee@example.org; dana@example.org", cd.to.text()
later(pick_dana_group)
cd.contacts_btn.click()
assert cd.to.text().count("dana@example.org") == 1                  # nobody twice
cd.reject()

cd = ComposeDialog(win, ctx, direct_mail=True)


def pick_callsign():
    c = top_dialog(contacts_ui.Chooser)
    assert c.list.count() == 1 and "K1ABC-9" in c.list.item(0).text()
    c.pick_btn.click()


later(pick_callsign)
cd.contacts_btn.click()
assert cd.to.text() == "K1ABC-9"
cd.reject()
size_ok("messages")

# ---- the book on the page, as left; themes ----------------------------------------------------------------------------------------
win.show_page("CONTACTS")
pump(0.3)
page._changed()
assert page.list.count() == 3
win.grab().save(os.path.join(out, "contacts_end.png"))
for theme in ("night", "tactical"):
    ctx.set("theme", theme)
    pump(0.3)
    size_ok("theme " + theme)
    fits(page.add_btn, "ADD in " + theme)
# ---- a group that does not exist yet, typed in the contact window ----------------------------------------------------------
def add_with_new_group():
    d = top_dialog(contacts_ui.ContactDialog)
    small_enough(d, "contact window")
    d.name.setText("Sam Poole")
    d.email.setText("sam@example.org")
    d.new_group.setText("search team")
    d.try_accept()


later(add_with_new_group)
page.add_btn.click()
assert "SEARCH TEAM" in book.groups() and book.find("Sam Poole").groups == ["SEARCH TEAM"], book.groups()
size_ok("new group typed")
assert not [t for l, t in notes if "Traceback" in t]
ctx.shutdown()
print("OK")
