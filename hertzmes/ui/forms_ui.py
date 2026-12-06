"""Forms on the MSG page: the FORMS list, CREATE FORM, and the windows a form is filled in with.

A form made here is filled in in a window of this program. Winlink's standard forms are web
pages with script in them: they open in the computer's web browser, as they do in Winlink
Express, and come back by themselves when their Submit button is pressed (`forms.Server`).
Either way the result is handed to the MSG page as a `forms.Built`: an ordinary message with
the form's data file attached."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .. import forms
from ..geo import grid_to_latlon
from .widgets import TouchCombo, button, confirm, field, grid_of, label, restyle, show_text, touch_scroll

ALL, HIDDEN = "\x00all", "\x00hidden"


def open_url(url: str) -> None:
    """Show an address in the computer's web browser."""
    QDesktopServices.openUrl(QUrl(url))


opener = open_url               # fn(address); screen checks put a stand-in here, so no browser is started


def library(ctx) -> forms.Library:
    lib = getattr(ctx, "forms_library", None)
    if lib is None:
        lib = ctx.forms_library = forms.Library(forms.standard_dir(), forms.my_dir())
    return lib


def server(ctx) -> forms.Server:
    """The page server, started the first time a form is opened in the browser."""
    srv = getattr(ctx, "forms_server", None)
    if srv is None:
        srv = ctx.forms_server = forms.Server(library(ctx))
    return srv


def station(ctx) -> forms.Station:
    """What a form may say about this station. The position is the GPS receiver's if it has one;
    otherwise the middle of the grid square, and the form is told that is where it is from."""
    call = (ctx.settings.get("callsign") or "").upper()
    grid = (ctx.settings.get("grid") or "").upper()
    fix = getattr(ctx.time, "gps_fix", None)
    if fix is not None:
        return forms.Station(call, grid, fix[0], fix[1], "GPS", True)
    try:
        lat, lon = grid_to_latlon(grid)
    except ValueError:
        return forms.Station(call, grid)
    return forms.Station(call, grid, lat, lon, "GRID SQUARE", False)


# ----------------------------------------------------------------------------- filling in

class FillDialog(QDialog):
    """A form made here, filled in in a window of this program."""

    def __init__(self, parent, spec: forms.Spec, values: dict[str, str] | None = None, trial: bool = False):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.spec = spec
        start = dict(forms.spec_defaults(spec), **(values or {}))
        self.to = QLineEdit(start.get("msgto", spec.to))
        self.to.setPlaceholderText("Callsign, nickname or e-mail address")
        self.inputs: dict[str, object] = {}
        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(6)
        col.addLayout(field("SEND TO", self.to))
        for f, name in zip(spec.fields, spec.names()):
            words = f.label.strip()
            if f.kind == "heading":
                col.addSpacing(6)
                col.addWidget(label(words.upper(), "title"))
                continue
            if f.kind == "text":
                w = QPlainTextEdit(start.get(name, ""))
                w.setFixedHeight(96)
                w.setTabChangesFocus(True)
            elif f.kind == "choice":
                w = TouchCombo()
                w.addItem("", "")
                for o in f.options:
                    if o.strip():
                        w.addItem(o.strip(), o.strip())
                w.select_data(start.get(name, ""))
            elif f.kind == "check":
                w = QWidget()
                row = QHBoxLayout(w)
                row.setContentsMargins(0, 0, 0, 0)
                w.group = QButtonGroup(w)
                w.group.setExclusive(False)              # so that an answer can be taken back
                for v in ("YES", "NO"):
                    b = button(v, checkable=True)
                    b.setChecked(start.get(name, "") == v)
                    b.clicked.connect(lambda on, b=b, g=w.group: [o.setChecked(False) for o in g.buttons()
                                                                  if on and o is not b])
                    w.group.addButton(b)
                    row.addWidget(b)
                row.addStretch(1)
            else:
                w = QLineEdit(start.get(name, ""))
                if f.kind == "number":
                    w.setPlaceholderText("A number")
                elif f.kind == "datetime":
                    w.setPlaceholderText("YYYY-MM-DD HH:MM")
            self.inputs[name] = w
            col.addLayout(field(words.upper(), w))
        col.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(inner)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        touch_scroll(self.scroll)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label(spec.title.upper() + ("  (TRYING IT OUT)" if trial else ""), "title"))
        lay.addWidget(self.scroll, 1)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        self.ok_btn = button("SEE THE MESSAGE" if trial else "DONE: WRITE THE MESSAGE", "primary", on_click=self.accept)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        host = parent.window()
        self.resize(min(720, host.width() - 40), min(480, host.height() - 40))

    def values(self) -> dict[str, str]:
        out = {"msgto": self.to.text().strip()}
        for name, w in self.inputs.items():
            if isinstance(w, QPlainTextEdit):
                out[name] = w.toPlainText().strip()
            elif isinstance(w, TouchCombo):
                out[name] = w.currentData() or ""
            elif isinstance(w, QLineEdit):
                out[name] = w.text().strip()
            else:
                out[name] = next((b.text() for b in w.group.buttons() if b.isChecked()), "")
        return out


class BrowserWait(QDialog):
    """Shown while a form is open in the web browser; closes when the form comes back."""

    came = Signal(object)            # the fields (from the page server's thread)

    def __init__(self, parent, name: str, address: str):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.address, self.fields = address, None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(label(name.upper(), "title"))
        text = label("The form is open in your web browser. Fill it in there and press its Submit button: it "
                     "comes back here by itself, and you address the message next.")
        text.setWordWrap(True)
        lay.addWidget(text)
        note = label("The page comes from this computer and goes nowhere else: no internet is needed.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        row.addWidget(button("OPEN IT AGAIN", on_click=lambda: opener(self.address)))
        lay.addLayout(row)
        self.setMinimumWidth(min(460, parent.window().width() - 60))
        self.came.connect(self._came)

    def _came(self, fields) -> None:
        self.fields = fields
        self.accept()


class TemplateText(QDialog):
    """The address, subject and text of a form that was not made here, changed by hand."""

    def __init__(self, parent, template: forms.Template):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.to = QLineEdit(template.header("to"))
        self.subject = QLineEdit(template.header("subject") or template.header("subj"))
        self.body = QPlainTextEdit(template.body())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("EDIT FORM: " + template.name.upper(), "title"))
        top = QHBoxLayout()
        top.addLayout(field("USUALLY SENT TO", self.to), 2)
        top.addLayout(field("SUBJECT", self.subject), 3)
        lay.addLayout(top)
        lay.addWidget(self.body, 1)
        how = ("This is one of the standard forms: it is left as it is, and your version is kept in MY FORMS. "
               if not template.mine else "")
        note = label(how + "This is the message the form writes. <var name> is where a field of the form goes; "
                     "the form's own page is not changed here.", "note")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        row.addWidget(button("SAVE", "primary", on_click=self.accept))
        lay.addLayout(row)
        host = parent.window()
        self.resize(min(720, host.width() - 40), min(470, host.height() - 40))


def fill_in(parent, ctx, template: forms.Template, reply=None, values: dict[str, str] | None = None):
    """Have the operator fill a form in and return the message it becomes (`forms.Built`), or
    None if they gave up. `reply`: the message being answered, for a reply form."""
    lib, who = library(ctx), station(ctx)
    spec = forms.load_spec(template)
    try:
        if spec is not None:
            dlg = FillDialog(parent, spec, values)
            if dlg.exec() != QDialog.Accepted:
                return None
            got = dlg.values()
        elif template.input_form:
            srv = server(ctx)
            wait = [None]
            address = srv.offer_fill(template, who, lambda fields: wait[0] is not None and wait[0].came.emit(fields),
                                     values, reply)
            wait[0] = dlg = BrowserWait(parent, template.name, address)
            opener(address)
            done = dlg.exec() == QDialog.Accepted
            wait[0] = None
            if not done:
                srv.forget_fill(address)
                return None
            got = dlg.fields or {}
        else:
            got = dict(values or {})                 # a template of text only: written in the message window
        return forms.build(template, got, who, lib, reply=reply)
    except (forms.FormError, OSError) as e:
        ctx.error(f"Form not filled in: {e}")
        return None


def view(ctx, message) -> bool:
    """Show the form a message carries, filled in, in the web browser. False if it carries none."""
    f = forms.form_file(message)
    if f is None:
        ctx.error("This message carries no form.")
        return False
    try:
        got = forms.parse_xml(f.data)
        page = forms.view_page(got, library(ctx), station(ctx))
        opener(server(ctx).offer_view(page))
    except (forms.FormError, OSError) as e:
        ctx.error(f"The form cannot be shown: {e}")
        return False
    return True


# ----------------------------------------------------------------------------- the FORMS list

class FormsPanel(QWidget):
    """Every form on this computer, to choose one from."""

    built = Signal(object)           # a forms.Built: the MSG page writes the message
    edit_spec = Signal(object)       # a form made here, to be changed in CREATE FORM
    changed = Signal()               # the selection, for the buttons above

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.group = TouchCombo()
        self.group.activated.connect(lambda _: self._group_chosen())
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the forms")
        self.search.textChanged.connect(lambda _: self._list())
        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentItemChanged.connect(lambda *_: self._show())
        self.about = QPlainTextEdit()
        self.about.setReadOnly(True)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.group)
        left.addWidget(self.search)
        left.addWidget(self.list, 1)
        holder = QWidget()
        holder.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        holder.setFixedWidth(270)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(holder)
        lay.addWidget(self.about, 1)
        self.refresh()

    # ---- what is listed --------------------------------------------------------------------
    @property
    def lib(self) -> forms.Library:
        return library(self.ctx)

    def hidden(self) -> list[str]:
        return list(self.ctx.settings.get("forms_hidden") or [])

    def refresh(self, select: str | None = None) -> None:
        """Read the folders again and list them. `select`: the key of the form to end up on."""
        self.lib.scan()
        want = self.group.currentData() or self.ctx.settings.get("forms_group") or ALL
        hidden = set(self.hidden())
        gone = sum(1 for t in self.lib.templates if t.key in hidden)
        self.group.blockSignals(True)
        self.group.clear()
        self.group.addItem("ALL FORMS", ALL)
        for name in self.lib.folders():
            self.group.addItem(name.upper(), name)
        if gone:
            self.group.addItem(f"HIDDEN FORMS ({gone})", HIDDEN)
        if select is not None:
            t = self.lib.by_key(select)
            want = self.lib.group_of(t) if t is not None else want
        if not self.group.select_data(want):
            self.group.select_data(ALL)
        self.group.blockSignals(False)
        self._list(select)

    def _group_chosen(self) -> None:
        self.ctx.settings.set("forms_group", self.group.currentData() if self.group.currentData() != HIDDEN else ALL)
        self._list()

    def shown(self) -> list[forms.Template]:
        group, words = self.group.currentData() or ALL, self.search.text().lower().split()
        hidden = set(self.hidden())
        out = []
        for t in self.lib.templates:
            if (t.key in hidden) != (group == HIDDEN):
                continue
            if group not in (ALL, HIDDEN) and self.lib.group_of(t) != group:
                continue
            hay = f"{t.name} {t.folder}".lower()
            if all(w in hay for w in words):
                out.append(t)
        return out

    def _list(self, select: str | None = None) -> None:
        keep = select or (self.current().key if self.current() else None)
        self.list.blockSignals(True)
        self.list.clear()
        every = self.group.currentData() in (ALL, HIDDEN)
        for t in self.shown():
            where = self.lib.group_of(t)
            item = QListWidgetItem(t.name + (f"\n{where}" if every else ""))
            item.setData(Qt.UserRole, t.key)
            self.list.addItem(item)
            if t.key == keep:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self._show()

    def current(self) -> forms.Template | None:
        item = self.list.currentItem()
        return self.lib.by_key(item.data(Qt.UserRole)) if item else None

    def viewing_hidden(self) -> bool:
        return self.group.currentData() == HIDDEN

    def _show(self) -> None:
        t = self.current()
        if t is None:
            if not self.lib.templates:
                self.about.setPlainText(
                    "No forms are on this computer yet.\n\nCREATE FORM makes one of your own. ADD FORM brings one "
                    "in from a file. Winlink's standard forms (ICS 213 and some 150 others) are used when their "
                    f"folder, {forms.STANDARD}, is beside the program or in the data folder under forms.")
            else:
                self.about.setPlainText("No form matches. Clear the search box or choose another group.")
            self.changed.emit()
            return
        lib = self.lib
        if t.made_here:
            how = "Made here: it is filled in in a window of this program."
        elif t.input_form and lib.input_path(t) is not None:
            how = "It opens in your web browser to be filled in, and comes back here when you press its Submit button."
        elif t.input_form:
            how = f"Its page ({t.input_form}) is NOT on this computer, so it cannot be filled in."
        else:
            how = "Text only: it is filled in in the message window."
        kind = "MY FORMS" if t.mine else f"Winlink standard forms {lib.version()}".strip()
        to, subject = t.header("to"), t.header("subject") or t.header("subj")
        lines = [t.name.upper(), f"{kind}  >  {t.folder}" if t.folder else kind, "", how]
        if t.display_form:
            lines.append(f"Goes out as a message with the form's data attached ({forms.xml_name(t.display_form)}), "
                         "the way Winlink Express sends it: a station with the same form sees it filled in, any "
                         "other reads the text.")
        else:
            lines.append("Goes out as an ordinary message: it has no page to show it on at the other end.")
        if t.reply_template:
            lines.append("It has a reply form: REPLY on a message made with it offers that.")
        lines += ["", "-" * 48, f"To:      {to}" if to else "To:      (you say when you send it)",
                  f"Subject: {subject}", "", t.body().rstrip()]
        self.about.setPlainText("\n".join(lines))
        self.changed.emit()

    # ---- the four buttons ------------------------------------------------------------------
    def use(self) -> None:
        t = self.current()
        if t is None:
            self.ctx.error("Choose a form first.")
            return
        if not (self.ctx.settings.get("callsign") or "").strip():
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return
        made = fill_in(self, self.ctx, t)
        if made is not None:
            self.built.emit(made)

    def add(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self.window(), "A form's template file", str(Path.home()),
                                              "Form templates (*.txt);;All files (*)")
        if path:
            self.add_file(path)

    def add_file(self, path) -> bool:
        try:
            t = self.lib.add(Path(path))
        except (forms.FormError, OSError) as e:
            self.ctx.error(f"Form not added: {e}")
            return False
        self.refresh(select=t.key)
        self.ctx.info(f"{t.name} is in MY FORMS, with the pages it uses.")
        return True

    def edit(self) -> None:
        t = self.current()
        if t is None:
            self.ctx.error("Choose a form first.")
            return
        if t.made_here:
            self.edit_spec.emit(t)
            return
        dlg = TemplateText(self, t)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            new = self.lib.save_text(t, dlg.to.text(), dlg.subject.text(), dlg.body.toPlainText())
        except (forms.FormError, OSError) as e:
            self.ctx.error(f"Form not saved: {e}")
            return
        self.refresh(select=new.key)
        self.ctx.info(f"{new.name} is saved" + ("." if t.mine else " as your own version, in MY FORMS."))

    def delete(self) -> None:
        t = self.current()
        if t is None:
            self.ctx.error("Choose a form first.")
            return
        hidden = self.hidden()
        if self.viewing_hidden():
            self.ctx.settings.set("forms_hidden", [k for k in hidden if k != t.key])
            self.refresh()
            self.ctx.info(f"{t.name} is back in the list.")
        elif t.mine:
            files = self.lib.files_of(t)
            if not confirm(self, f"Delete the form '{t.name}' from this computer? ({len(files)} file"
                                 f"{'s' if len(files) != 1 else ''} in MY FORMS.) Messages already made with it "
                                 "are not touched.", "DELETE"):
                return
            try:
                self.lib.delete(t)
            except forms.FormError as e:
                self.ctx.error(str(e))
                return
            self.refresh()
            self.ctx.info(f"{t.name} is deleted.")
        else:
            if not confirm(self, f"'{t.name}' is one of the standard forms. It is taken off the list, not off the "
                                 "disk: HIDDEN FORMS, at the bottom of the list of groups, brings it back.", "HIDE IT"):
                return
            self.ctx.settings.set("forms_hidden", sorted(set(hidden) | {t.key}))
            self.refresh()


# ----------------------------------------------------------------------------- CREATE FORM

class BuilderPanel(QWidget):
    """Make a form: tap a kind of line, type its words, and so on down the form."""

    saved = Signal(str)              # the key of the form just saved

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.fields: list[forms.Field] = []
        self.editing: forms.Template | None = None
        self._loading = False

        self.title = QLineEdit()
        self.title.setPlaceholderText("Checkpoint report, net check-in, supply request ...")
        self.title.setMaxLength(60)
        self.to = QLineEdit()
        self.to.setPlaceholderText("May be left empty")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(field("1  NAME OF THE FORM", self.title), 3)
        top.addLayout(field("USUALLY SENT TO", self.to), 2)

        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(lambda _: self._selected())
        self.up_btn = button("UP", on_click=lambda: self._move(-1))
        self.down_btn = button("DOWN", on_click=lambda: self._move(1))
        self.remove_btn = button("REMOVE", "danger", on_click=self._remove)
        moves = QHBoxLayout()
        moves.setSpacing(6)
        for b in (self.up_btn, self.down_btn, self.remove_btn):
            moves.addWidget(b)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.setContentsMargins(0, 0, 0, 0)
        left.addWidget(label("THE FORM, LINE BY LINE", "caption"))
        left.addWidget(self.list, 1)
        left.addLayout(moves)
        holder = QWidget()
        holder.setLayout(left)
        holder.setFixedWidth(290)

        self.kind_btns = {}
        for kind, text in forms.KINDS:
            b = button(text, on_click=lambda _=False, k=kind: self.add_line(k))
            self.kind_btns[kind] = b
        self.words = QLineEdit()
        self.words.setPlaceholderText("Tap a kind of line above, then type what it asks")
        self.words.setMaxLength(60)
        self.words.textEdited.connect(self._words_edited)
        self.options = QLineEdit()
        self.options.textEdited.connect(self._options_edited)
        self.subject_btn = button("IN SUBJECT: NO", checkable=True, on_click=self._subject_toggled)
        self.subject_btn.setFixedWidth(150)
        low = QHBoxLayout()
        low.setSpacing(8)
        low.addLayout(field("ITS CHOICES, WITH ; BETWEEN THEM", self.options), 1)
        low.addWidget(self.subject_btn, 0, Qt.AlignBottom)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.addWidget(label("2  ADD A LINE: TAP WHAT IT SHOULD BE", "caption"))
        right.addLayout(grid_of(list(self.kind_btns.values()), 4))
        right.addLayout(field("3  THE WORDS ON THE FORM FOR THE LINE CHOSEN", self.words))
        right.addLayout(low)
        right.addStretch(1)

        mid = QHBoxLayout()
        mid.setSpacing(10)
        mid.addWidget(holder)
        mid.addLayout(right, 1)

        self.status = label("", "status")
        self.status.setWordWrap(True)
        # what it says must never set the width of the page (and with it the window's)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.new_btn = button("START OVER", on_click=self.start_over)
        self.try_btn = button("TRY IT", on_click=self.try_it)
        self.save_btn = button("4  SAVE FORM", "primary", on_click=self.save)
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addWidget(self.status, 1)
        for b in (self.new_btn, self.try_btn, self.save_btn):
            bottom.addWidget(b)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addLayout(mid, 1)
        lay.addLayout(bottom)
        self.title.textEdited.connect(lambda _: self._say())
        self._selected()

    # ---- the form being made ---------------------------------------------------------------
    def spec(self) -> forms.Spec:
        return forms.Spec(self.title.text().strip(), self.to.text().strip(),
                          [forms.Field(f.kind, f.label, list(f.options), f.in_subject) for f in self.fields])

    def load(self, template: forms.Template) -> bool:
        """Open a form made here, to change it."""
        spec = forms.load_spec(template)
        if spec is None:
            return False
        self.editing = template
        self.title.setText(spec.title)
        self.to.setText(spec.to)
        self.fields = list(spec.fields)
        self._relist(0 if self.fields else -1)
        return True

    def start_over(self, ask: bool = True) -> None:
        if ask and self.fields and not confirm(self, "Clear this form and start a new one? Forms already saved "
                                                     "are not touched.", "START OVER"):
            return
        self.editing, self.fields = None, []
        self.title.clear()
        self.to.clear()
        self._relist(-1)

    def _text_of(self, i: int) -> str:
        f = self.fields[i]
        words = f.label.strip() or "(type its words)"
        if f.kind == "heading":
            return f"--- {words.upper()} ---"
        return f"{words}\n{forms.KIND_NAMES[f.kind]}" + ("   + IN SUBJECT" if f.in_subject else "")

    def _relist(self, row: int) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for i in range(len(self.fields)):
            self.list.addItem(self._text_of(i))
        self.list.blockSignals(False)
        self.list.setCurrentRow(row if 0 <= row < len(self.fields) else len(self.fields) - 1)
        self._selected()

    def _row(self) -> int:
        row = self.list.currentRow()
        return row if 0 <= row < len(self.fields) else -1

    def _selected(self) -> None:
        row = self._row()
        f = self.fields[row] if row >= 0 else None
        self._loading = True
        self.words.setEnabled(f is not None)
        self.words.setText(f.label if f else "")
        choice = f is not None and f.kind == "choice"
        self.options.setEnabled(choice)
        self.options.setText("; ".join(f.options) if choice else "")
        self.options.setPlaceholderText("Open; Closed; Unknown" if choice else "Only a CHOICE line has these")
        asks = f is not None and f.kind != "heading"
        self.subject_btn.setEnabled(asks)
        self.subject_btn.setChecked(bool(f and f.in_subject))
        self.subject_btn.setText("IN SUBJECT: YES" if f and f.in_subject else "IN SUBJECT: NO")
        self._loading = False
        for b, on in ((self.up_btn, row > 0), (self.down_btn, 0 <= row < len(self.fields) - 1),
                      (self.remove_btn, row >= 0)):
            b.setEnabled(on)
        self._say()

    def _say(self) -> None:
        why = self.spec().problems()
        name = f"Changing '{self.editing.name}'. " if self.editing is not None else ""
        self.status.setText(name + (why or f"{len(self.fields)} lines. TRY IT shows how it is filled in."))

    def add_line(self, kind: str) -> None:
        if len(self.fields) >= forms.MAX_FIELDS:
            self.ctx.error(f"A form takes {forms.MAX_FIELDS} lines at most.")
            return
        row = self._row()
        at = row + 1 if row >= 0 else len(self.fields)          # after the line chosen
        self.fields.insert(at, forms.Field(kind))
        self._relist(at)
        self.words.setFocus()

    def _words_edited(self, text: str) -> None:
        row = self._row()
        if row < 0 or self._loading:
            return
        self.fields[row].label = text
        self.list.item(row).setText(self._text_of(row))
        self._say()

    def _options_edited(self, text: str) -> None:
        row = self._row()
        if row < 0 or self._loading or self.fields[row].kind != "choice":
            return
        self.fields[row].options = [o.strip() for o in text.replace("\n", ";").split(";") if o.strip()]
        self._say()

    def _subject_toggled(self) -> None:
        row = self._row()
        if row < 0:
            return
        self.fields[row].in_subject = self.subject_btn.isChecked()
        self.subject_btn.setText("IN SUBJECT: YES" if self.fields[row].in_subject else "IN SUBJECT: NO")
        self.list.item(row).setText(self._text_of(row))

    def _move(self, by: int) -> None:
        row = self._row()
        to = row + by
        if row < 0 or not 0 <= to < len(self.fields):
            return
        self.fields[row], self.fields[to] = self.fields[to], self.fields[row]
        self._relist(to)

    def _remove(self) -> None:
        row = self._row()
        if row >= 0:
            del self.fields[row]
            self._relist(min(row, len(self.fields) - 1))

    # ---- trying and saving -------------------------------------------------------------------
    def try_it(self) -> None:
        spec = self.spec()
        why = spec.problems()
        if why:
            self.ctx.error(why)
            return
        dlg = FillDialog(self, spec, trial=True)
        if dlg.exec() != QDialog.Accepted:
            return
        title = forms.safe_file_name(spec.title)
        t = forms.Template(Path(title + ".txt"), Path("."), True, forms.spec_template(spec, title),
                           f"{title} Initial.html", f"{title} Viewer.html")
        made = forms.build(t, dlg.values(), station(self.ctx), sequence=_NoSequence())
        show_text(self, "THE MESSAGE THIS FORM WRITES",
                  f"To: {made.to or '(you say when you send it)'}\nSubject: {made.subject}\n\n{made.body}",
                  "Nothing was sent or saved. A station with this form also sees it filled in; any other "
                  "reads this text.")

    def save(self) -> None:
        spec = self.spec()
        try:
            path = forms.write_spec(spec, forms.my_dir(), replacing=self.editing)
        except (forms.FormError, OSError) as e:
            self.ctx.error(str(e))
            return
        lib = library(self.ctx)
        lib.scan()
        t = next((t for t in lib.templates if t.path == path), None)
        self.ctx.info(f"'{path.stem}' is saved in MY FORMS. USE FORM fills it in.")
        self.start_over(ask=False)
        self.saved.emit(t.key if t is not None else "")


class _NoSequence(forms.Sequence):
    """Trying a form out never counts as a message sent."""

    def __init__(self):
        pass

    def get(self) -> int:
        return 0

    def set(self, n: int) -> int:
        return int(n)


__all__ = ["BrowserWait", "BuilderPanel", "FillDialog", "FormsPanel", "TemplateText", "fill_in", "library",
           "opener", "restyle", "server", "station", "view"]
