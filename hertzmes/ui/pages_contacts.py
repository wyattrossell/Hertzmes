"""CONTACTS page: the address book. The people the operator texts and writes to, with a number, an e-mail
address and a callsign each, tagged into groups (FAMILY, TAC GROUP, EMERGENCY ...). Everything stays on this
computer; nothing on this page sends anything. The TEXT A PHONE and NEW MESSAGE windows have a CONTACTS button
that fills in from here."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from . import contacts_ui
from .widgets import TouchCombo, button, confirm, field, label, touch_scroll


class ContactsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.book = contacts_ui.book_of(ctx)
        self.group = TouchCombo()
        self.search = QLineEdit()
        self.search.setPlaceholderText("NAME, CALLSIGN, NUMBER ...")
        self.list = QListWidget()
        touch_scroll(self.list)
        self.status = label("", "status")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.add_btn = button("ADD", "primary", on_click=self.add)
        self.edit_btn = button("EDIT", on_click=self.edit)
        self.del_btn = button("DELETE", "danger", on_click=self.delete)
        self.groups_btn = button("GROUPS", on_click=self.groups)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("GROUP", self.group), 1)
        top.addLayout(field("SEARCH", self.search), 1)
        lay.addLayout(top)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.setSpacing(6)
        for b in (self.add_btn, self.edit_btn, self.del_btn, self.groups_btn):
            row.addWidget(b)
        lay.addLayout(row)

        self.group.activated.connect(lambda _=0: self._fill())
        self.search.textChanged.connect(lambda _=0: self._fill())
        self.list.itemDoubleClicked.connect(lambda *_: self.edit())
        self.list.currentItemChanged.connect(lambda *_: self._buttons())
        self.book.listeners.append(self._changed)
        self._fill_groups()
        self._fill()

    # ---- showing -----------------------------------------------------------------------------
    def _changed(self) -> None:
        """The book changed (here, or by another page): show it as it is now."""
        try:
            self._fill_groups()
            self._fill()
        except RuntimeError:                       # the page has gone
            pass

    def _fill_groups(self) -> None:
        keep = self.group.currentData() or ""
        self.group.blockSignals(True)
        self.group.clear()
        self.group.addItem("EVERYONE", "")
        for g in self.book.groups():
            self.group.addItem(f"{g} ({len(self.book.members(g))})", g)
        self.group.select_data(keep)
        self.group.blockSignals(False)

    def _fill(self, keep: str = "") -> None:
        g = self.group.currentData() or ""
        rows = self.book.search(self.search.text())
        if g:
            rows = [c for c in rows if g in c.groups]
        keep = keep or self.current_id()
        contacts_ui.fill_list(self.list, rows)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == keep:
                self.list.setCurrentRow(i)
                break
        else:
            if self.list.count():
                self.list.setCurrentRow(0)
        if not len(self.book):
            self.status.setText("The address book is empty. ADD puts the first person in. Kept on this computer only.")
        elif not rows:
            self.status.setText("Nobody matches.")
        else:
            self.status.setText(f"{len(rows)} OF {len(self.book)} SHOWN" if len(rows) != len(self.book)
                                else f"{len(self.book)} IN THE BOOK. KEPT ON THIS COMPUTER ONLY.")
        self._buttons()

    def _buttons(self) -> None:
        have = self.list.currentItem() is not None
        self.edit_btn.setEnabled(have)
        self.del_btn.setEnabled(have)

    def current_id(self) -> str:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else ""

    # ---- actions -----------------------------------------------------------------------------
    def add(self) -> None:
        dlg = contacts_ui.ContactDialog(self, self.book, group=self.group.currentData() or "")
        if dlg.exec() == QDialog.Accepted and dlg.saved:
            self._fill(dlg.saved.id)

    def edit(self) -> None:
        c = self.book.get(self.current_id())
        if c is None:
            return
        dlg = contacts_ui.ContactDialog(self, self.book, c)
        if dlg.exec() == QDialog.Accepted and dlg.saved:
            self._fill(dlg.saved.id)

    def delete(self) -> None:
        c = self.book.get(self.current_id())
        if c is not None and confirm(self, f"Delete {c.name} from the address book?", "DELETE", width=420):
            self.book.remove(c.id)

    def groups(self) -> None:
        contacts_ui.GroupsDialog(self, self.ctx).exec()
        self._changed()

    def showEvent(self, e):
        super().showEvent(e)
        self._changed()
