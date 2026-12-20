"""The address book's windows: add or change one contact, make and change groups, and the chooser other
pages open to fill in a telephone number, an e-mail address or a callsign (one person, or a whole group).

Nothing here sends anything; the pages that use `pick()` do their own sending."""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .. import aprs_sms, contacts
from .widgets import FormDialog, TouchCombo, button, confirm, field as field_box, label, touch_scroll

EVERYONE = ""                                    # the group filter's first entry
ROW_H = 52                                       # a two-line row: finger sized
WANT = {"phone": ("PHONE NUMBER", "CHOOSE WHO TO TEXT"),
        "email": ("E-MAIL ADDRESS", "CHOOSE WHO TO WRITE TO"),
        "callsign": ("CALLSIGN", "CHOOSE A STATION")}


def book_of(ctx) -> contacts.Book:
    return contacts.for_settings(ctx.settings)


def detail(c: contacts.Contact, want: str) -> str:
    """The wanted detail of a contact ("" when it has none)."""
    return {"phone": c.phone, "email": c.email, "callsign": c.callsign}[want]


def shown(c: contacts.Contact, want: str = "") -> str:
    """A contact as a row: the name, then what is known about it, or only the wanted detail."""
    if want:
        d = detail(c, want)
        return f"{c.name}\n{aprs_sms.pretty(d) if want == 'phone' else d}"
    first = "   ".join(x for x in (c.name, c.callsign) if x)
    second = "   ".join(x for x in (aprs_sms.pretty(c.phone) if c.phone else "", c.email) if x)
    groups = f"[{', '.join(c.groups)}]" if c.groups else ""
    return first + "\n" + "   ".join(x for x in (second, groups) if x)


def fill_list(widget: QListWidget, rows: list[contacts.Contact], want: str = "") -> None:
    widget.clear()
    for c in rows:
        it = QListWidgetItem(shown(c, want))
        it.setData(Qt.UserRole, c.id)
        it.setSizeHint(QSize(0, ROW_H))
        widget.addItem(it)


def group_box(book: contacts.Book, first: str = "EVERYONE") -> TouchCombo:
    box = TouchCombo()
    box.addItem(first, EVERYONE)
    for g in book.groups():
        box.addItem(g, g)
    return box


# ---- one contact ---------------------------------------------------------------------------------------------
class ContactDialog(QDialog):
    """Add or change one contact. ENTER accepts, ESC cancels; what is wrong is said in the window."""

    def __init__(self, parent, book: contacts.Book, contact: contacts.Contact | None = None,
                 group: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.book, self.contact = book, contact
        self.saved: contacts.Contact | None = None
        c = contact
        self.name = QLineEdit(c.name if c else "")
        self.callsign = QLineEdit(c.callsign if c else "")
        self.phone = QLineEdit(aprs_sms.pretty(c.phone) if c and c.phone else "")
        self.email = QLineEdit(c.email if c else "")
        self.notes = QLineEdit(c.notes if c else "")
        self.name.setMaxLength(contacts.NAME_LEN)
        for e in (self.name, self.callsign, self.phone, self.email, self.notes):
            e.returnPressed.connect(self.try_accept)
        self.phone.setPlaceholderText("area code first, such as 606-555-0123")
        self.email.setPlaceholderText("name@example.org")
        self.note = label("", "note")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("CHANGE A CONTACT" if c else "A NEW CONTACT", "title"))
        grid = QGridLayout()
        grid.setSpacing(6)
        grid.addLayout(field_box("NAME", self.name), 0, 0)
        grid.addLayout(field_box("CALLSIGN (IF A HAM)", self.callsign), 0, 1)
        grid.addLayout(field_box("PHONE NUMBER", self.phone), 1, 0)
        grid.addLayout(field_box("E-MAIL", self.email), 1, 1)
        grid.addLayout(field_box("NOTES", self.notes), 2, 0, 1, 2)
        lay.addLayout(grid)
        self.new_group = QLineEdit()             # a group that does not exist yet: made when the contact is saved
        self.new_group.setMaxLength(contacts.GROUP_LEN)
        self.new_group.setPlaceholderText("OR TYPE A NEW GROUP")
        self.new_group.returnPressed.connect(self.try_accept)
        top = QHBoxLayout()
        top.addWidget(label("GROUPS (TAP TO TICK)", "caption"), 1)
        top.addWidget(self.new_group, 1)
        lay.addLayout(top)
        self.group_btns: dict[str, object] = {}
        inner = QWidget()
        g = QGridLayout(inner)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(6)
        have = list(c.groups) if c else ([group] if group else [])
        for i, name in enumerate(book.groups()):
            b = button(name, checkable=True)
            b.setChecked(name in have)
            b.setMinimumWidth(110)
            self.group_btns[name] = b
            g.addWidget(b, i // 4, i % 4)
        for col in range(4):
            g.setColumnStretch(col, 1)
        scroll = QScrollArea()
        scroll.setWidget(inner)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setMaximumHeight(2 * 50 + 4)          # two rows show; more groups scroll
        touch_scroll(scroll)
        lay.addWidget(scroll)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.ok = button("SAVE", "primary", on_click=self.try_accept)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.setMinimumWidth(min(620, parent.window().width() - 40) if parent else 620)

    def chosen_groups(self) -> list[str]:
        new = " ".join(self.new_group.text().split())
        return [n for n, b in self.group_btns.items() if b.isChecked()] + ([new] if new else [])

    def try_accept(self) -> None:
        fields = dict(name=self.name.text(), callsign=self.callsign.text(), phone=self.phone.text(),
                      email=self.email.text(), notes=self.notes.text(), groups=self.chosen_groups())
        try:
            self.saved = (self.book.update(self.contact.id, **fields) if self.contact
                          else self.book.add(**fields))
        except contacts.ContactError as e:
            self.note.setText(str(e))
            return
        self.accept()


# ---- groups --------------------------------------------------------------------------------------------------
class GroupsDialog(QDialog):
    """Make, rename and delete groups. Deleting a group does not delete the people in it."""

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx, self.book = ctx, book_of(ctx)
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.itemDoubleClicked.connect(lambda *_: self.rename())
        self.new_btn = button("NEW GROUP", "primary", on_click=self.new)
        self.rename_btn = button("RENAME", on_click=self.rename)
        self.delete_btn = button("DELETE GROUP", "danger", on_click=self.delete)
        self.close_btn = button("CLOSE", on_click=self.accept)
        note = label("A group is a tag. Tick it on a contact to put that person in it; deleting a group takes the "
                     "tag off, and nobody is removed from the address book.", "note")
        note.setWordWrap(True)
        note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label("GROUPS", "title"))
        lay.addWidget(self.list, 1)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.setSpacing(6)
        for b in (self.new_btn, self.rename_btn, self.delete_btn, self.close_btn):
            row.addWidget(b)
        lay.addLayout(row)
        self.setMinimumWidth(min(560, parent.window().width() - 40) if parent else 560)
        self.setFixedHeight(min(380, parent.window().height() - 60) if parent else 380)
        self._fill()

    def _fill(self, keep: str = "") -> None:
        self.list.clear()
        for g in self.book.groups():
            n = len(self.book.members(g))
            it = QListWidgetItem(f"{g}   ({n} {'PERSON' if n == 1 else 'PEOPLE'})")
            it.setData(Qt.UserRole, g)
            it.setSizeHint(QSize(0, 46))
            self.list.addItem(it)
            if g == keep:
                self.list.setCurrentItem(it)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        for b in (self.rename_btn, self.delete_btn):
            b.setEnabled(self.list.count() > 0)

    def _current(self) -> str:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else ""

    def new(self) -> None:
        v = FormDialog.ask(self, "A NEW GROUP", [("name", f"NAME ({contacts.GROUP_LEN} LETTERS AT MOST)", "", False)],
                           "MAKE IT")
        if v is None:
            return
        try:
            self._fill(self.book.add_group(v["name"]))
        except contacts.ContactError as e:
            self.ctx.error(str(e))

    def rename(self) -> None:
        old = self._current()
        if not old:
            return
        v = FormDialog.ask(self, f"RENAME {old}", [("name", "NEW NAME", old, False)], "RENAME",
                           note="Everyone in the group follows it.")
        if v is None:
            return
        try:
            self._fill(self.book.rename_group(old, v["name"]))
        except contacts.ContactError as e:
            self.ctx.error(str(e))

    def delete(self) -> None:
        g = self._current()
        if not g:
            return
        n = len(self.book.members(g))
        if confirm(self, f"Delete the group {g}?" + (f" The {n} in it stay in the address book, without the tag."
                                                     if n else ""), "DELETE GROUP", width=420):
            self.book.remove_group(g)
            self._fill()


# ---- the chooser ---------------------------------------------------------------------------------------------
@dataclass
class Choice:
    """What the chooser handed back: the contacts that have the wanted detail, and the group's name when a
    whole group was chosen ("" for one person)."""
    contacts: list = field(default_factory=list)
    group: str = ""
    missing: int = 0                              # members of the group that lack the detail (not in `contacts`)


class Chooser(QDialog):
    def __init__(self, parent, ctx, want: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx, self.want, self.book = ctx, want, book_of(ctx)
        self.choice: Choice | None = None
        word, title = WANT[want]
        self.group = group_box(self.book)
        self.search = QLineEdit()
        self.search.setPlaceholderText("SEARCH")
        self.list = QListWidget()
        touch_scroll(self.list)
        self.note = label("", "note")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.group_btn = button("", on_click=self._choose_group)
        self.pick_btn = button("CHOOSE", "primary", on_click=self._choose_one)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        lay.addWidget(label(title, "title"))
        top = QHBoxLayout()
        top.addLayout(field_box("GROUP", self.group), 1)
        top.addLayout(field_box("SEARCH", self.search), 1)
        lay.addLayout(top)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.note)
        lay.addWidget(self.group_btn)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("CANCEL", on_click=self.reject))
        row.addWidget(self.pick_btn)
        lay.addLayout(row)
        self.setMinimumWidth(min(620, parent.window().width() - 40) if parent else 620)
        self.setFixedHeight(min(440, parent.window().height() - 50) if parent else 440)
        self.group.activated.connect(lambda _=0: self._fill())
        self.search.textChanged.connect(lambda _=0: self._fill())
        self.search.returnPressed.connect(self._choose_one)
        self.list.itemDoubleClicked.connect(lambda *_: self._choose_one())
        self._fill()

    def _fill(self) -> None:
        g = self.group.currentData()
        rows = self.book.search(self.search.text())
        if g:
            rows = [c for c in rows if g in c.groups]
        word = WANT[self.want][0]
        have = [c for c in rows if detail(c, self.want)]
        fill_list(self.list, have, self.want)
        if self.list.count():
            self.list.setCurrentRow(0)
        self.pick_btn.setEnabled(bool(have))
        members = [c for c in self.book.members(g)] if g else []
        ready = [c for c in members if detail(c, self.want)]
        lacking = len(members) - len(ready)
        self.group_btn.setVisible(bool(g) and bool(ready))
        if g:
            self.group_btn.setText(f"EVERYONE IN {g} ({len(ready)})")
        words = []
        if not self.book.all():
            words.append("The address book is empty. Add people on the CONTACTS page (MORE > CONTACTS).")
        elif not have:
            words.append(f"Nobody here has a {word.lower()} kept.")
        if g and lacking:
            words.append(f"{lacking} more in {g} {'has' if lacking == 1 else 'have'} no {word.lower()} and "
                         f"{'is' if lacking == 1 else 'are'} left out.")
        self.note.setText(" ".join(words))

    def _choose_one(self) -> None:
        it = self.list.currentItem()
        c = self.book.get(it.data(Qt.UserRole)) if it else None
        if c is None:
            return
        self.choice = Choice([c])
        self.accept()

    def _choose_group(self) -> None:
        g = self.group.currentData()
        members = self.book.members(g)
        ready = [c for c in members if detail(c, self.want)]
        if not ready:
            return
        self.choice = Choice(ready, g, len(members) - len(ready))
        self.accept()


def pick(parent, ctx, want: str) -> Choice | None:
    """Open the chooser. `want` is "phone", "email" or "callsign": only contacts that have it are offered.
    Returns a Choice (one contact, or the members of a group that have the detail), or None."""
    if want not in WANT:
        raise ValueError(want)
    dlg = Chooser(parent, ctx, want)
    return dlg.choice if dlg.exec() == QDialog.Accepted else None
