"""MSG page: radio mail (inbox / outbox / sent, compose, send-receive), two kinds of it.

WINLINK: e-mail through the Winlink system or the operator's own gateway.
DIRECT: mail straight from this station to another Hertzmes station (`hertzmes/direct.py`),
kept in a mailbox of its own, with the stations' keys under KEYS.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .. import direct, forms, secure, tnc
from ..gateway import base_call
from ..rig.transport import parse_hostport
from ..winlink import Mailbox, WinlinkError, new_message, telnet
from ..winlink.mailbox import INBOX, OUTBOX, SENT
from . import forms_ui
from .widgets import FormDialog, TouchCombo, button, confirm, field, label, restyle, touch_scroll

# The first three reach the Winlink system or a gateway. The RADIO TO RADIO ones reach another
# station and nothing else: no internet and no gateway. PACKET is the program's own modem (1200
# baud, any FM radio); VARA and ARDOP need their own modem program running beside this one.
LINKS = [("telnet", "INTERNET (TELNET)"), ("vara", "RADIO: VARA"), ("ardop", "RADIO: ARDOP"),
         ("d-packet", "RADIO TO RADIO: PACKET"), ("d-vara", "RADIO TO RADIO: VARA"),
         ("d-ardop", "RADIO TO RADIO: ARDOP"), ("d-net", "DIRECT: INTERNET")]
DEFAULT_SERVER = f"{telnet.CMS_HOST}:{telnet.CMS_PORT}"
TEST_SERVER = f"cms-z.winlink.org:{telnet.CMS_PORT}"
# Seen from the real server on 2026-11-22: "*** Unknown client types are not allowed on production
# servers -- use cms-z.winlink.org - Disconnecting". The main servers admit only programs that
# Winlink's developers know; anything else is sent to their test server.
UNKNOWN_CLIENT = "unknown client types"
UNKNOWN_CLIENT_HELP = (
    "Winlink's main server only admits programs its developers have registered, and Hertzmes is "
    "not one yet. It names its test server for programs like this one: put " + TEST_SERVER +
    " in the server box to try that. Mail on the main system needs Hertzmes to be accepted by "
    "the Winlink development team first. Your own gateway needs nobody's leave: SETUP > GATEWAY.")
FOLDER_NAMES = {INBOX: "INBOX", OUTBOX: "OUTBOX", SENT: "SENT"}
FORMS, CREATE = "forms", "create"          # the two tabs after the folders


def safe_name(name: str) -> str:
    """File or folder name built from text the remote station chose. Keeps only
    harmless characters so it cannot leave the folder, name a device, or hide a
    stream; the caller adds a prefix so the result is never a reserved name."""
    base = re.split(r"[\\/]", name)[-1]
    clean = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    return clean[:80] or "file"


def looks_sealed(text: str) -> bool:
    """True if the text holds an encrypted block (it starts with FDX)."""
    return bool(re.search(secure.ENC_PREFIX + r"[A-Z2-7]{50,}", "".join(text.upper().split())))


class DirectDialog(QDialog):
    """Direct mail: whether this station answers calls, and the keys of the stations met."""

    NETS = [("off", "INTERNET: OFF"), ("local", "INTERNET: THIS COMPUTER"), ("lan", "INTERNET: MY NETWORK")]
    MODEMS = [("none", "RADIO: NOT ANSWERING"), ("packet", "RADIO: PACKET (BUILT IN)"),
              ("vara", "RADIO MODEM: VARA"), ("ardop", "RADIO MODEM: ARDOP")]

    def __init__(self, parent, ctx):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx, self.d = ctx, ctx.direct
        s = ctx.settings
        try:
            mine = direct.spaced(self.d.identity().fingerprint)
        except direct.DirectError as e:
            mine = str(e)
        self.mine = label(f"THIS STATION'S KEY   {mine}", "status")
        self.answer_btn = button("", checkable=True, on_click=self._answer)
        self.net = TouchCombo()
        for key, text in self.NETS:
            self.net.addItem(text, key)
        self.net.select_data(s.get("direct_net") or "local")
        self.net.activated.connect(lambda _: self._apply())
        self.port = QLineEdit(str(s.get("direct_port") or direct.DEFAULT_PORT))
        self.port.setFixedWidth(90)
        self.port.editingFinished.connect(self._apply)
        self.modem = TouchCombo()
        for key, text in self.MODEMS:
            self.modem.addItem(text, key)
        self.modem.select_data(s.get("direct_modem") or "none")
        self.modem.activated.connect(lambda _: self._apply())
        self.state = label("", "note")
        self.state.setWordWrap(True)
        self.rows = QListWidget()
        touch_scroll(self.rows)
        note = label("A station's key is kept at the first contact with it and never replaced. Compare the "
                     "fingerprint with its operator by voice, then mark it CHECKED. FORGET removes a key: the "
                     "next contact with that station is a first contact again.", "note")
        note.setWordWrap(True)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.answer_btn, 2)
        row.addWidget(self.net, 3)
        row.addWidget(self.port)
        row.addWidget(self.modem, 3)
        btns = QHBoxLayout()
        btns.setSpacing(6)
        btns.addWidget(button("CHECKED", on_click=self._checked))
        btns.addWidget(button("FORGET", "danger", on_click=self._forget))
        btns.addStretch(1)
        btns.addWidget(button("CLOSE", "primary", on_click=self.accept))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("DIRECT MAIL", "title"))
        lay.addWidget(self.mine)
        lay.addLayout(row)
        lay.addWidget(self.state)
        lay.addWidget(label("STATIONS MET", "caption"))
        lay.addWidget(self.rows, 1)
        lay.addWidget(note)
        lay.addLayout(btns)
        host = parent.window()
        self.resize(min(760, host.width() - 30), min(470, host.height() - 40))
        ctx.directEvent.connect(self._event)
        self._show()

    def done(self, result):
        try:
            self.ctx.directEvent.disconnect(self._event)
        except (RuntimeError, TypeError):
            pass
        super().done(result)

    def _event(self, text: str) -> None:
        self.state.setText(text)
        self._list()

    def _show(self) -> None:
        on = bool(self.ctx.settings.get("direct_answer"))
        self.answer_btn.setChecked(on)
        self.answer_btn.setText("ANSWERING: ON" if on else "ANSWERING: OFF")
        self.state.setText(self.d.log[-1] if self.d.log else
                           "Off: this station calls others, and is not there when they call it." if not on else "")
        self._list()

    def _list(self) -> None:
        keep = self._current()
        self.rows.clear()
        for p in sorted(self.d.book.peers.values(), key=lambda p: p.call):
            mark = "CHECKED" if p.checked else "not checked"
            item = QListWidgetItem(f"{self.ctx.nicknames.named(p.call)}   {direct.spaced(p.fingerprint)}   {mark}\n"
                                   f"first contact {p.added}   last {p.seen}")
            item.setData(Qt.UserRole, p.call)
            item.setSizeHint(QSize(0, 50))
            self.rows.addItem(item)
            if p.call == keep:
                self.rows.setCurrentItem(item)

    def _current(self) -> str:
        item = self.rows.currentItem()
        return item.data(Qt.UserRole) if item else ""

    def _answer(self) -> None:
        self.ctx.set("direct_answer", self.answer_btn.isChecked())
        self._apply()

    def _apply(self) -> None:
        s = self.ctx
        s.set("direct_net", self.net.currentData())
        s.set("direct_modem", self.modem.currentData())
        try:
            port = int(self.port.text())
            if not 1 <= port <= 65535:
                raise ValueError
            s.set("direct_port", port)
        except ValueError:
            self.port.setText(str(s.settings.get("direct_port") or direct.DEFAULT_PORT))
        self.d.apply()
        self._show()

    def _checked(self) -> None:
        call = self._current()
        if not call:
            self.ctx.error("Select a station first.")
            return
        self.d.book.set_checked(call, not self.d.book.get(call).checked)
        self._list()

    def _forget(self) -> None:
        call = self._current()
        if not call:
            self.ctx.error("Select a station first.")
            return
        if confirm(self, f"Forget {call}'s key? Messages sealed with it can no longer be read, and the next "
                         f"contact with {call} is a first contact again.", "FORGET", width=460):
            self.d.book.forget(call)
            self._list()


class ComposeDialog(QDialog):
    def __init__(self, parent, ctx, to: str = "", subject: str = "", body: str = "", direct_mail: bool = False,
                 files=(), form: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.files = list(files)                 # (name, bytes): a form's data file
        self.to = QLineEdit(to)
        self.to.setPlaceholderText("Callsign or nickname; separate several with ;" if direct_mail else
                                   "Callsign, nickname or e-mail address; separate several with ;")
        # Direct mail is sealed for its station only when secured messaging is switched on in
        # SETUP > SECURITY, and then says so here every time; ENCRYPT can be put off for one message.
        self.seal_btn = None
        if direct_mail and ctx.secure_enabled and ctx.protect == "clear":
            self.seal_btn = button("ENCRYPT: ON", "enc", checkable=True, on_click=self._seal_changed)
            self.seal_btn.setChecked(True)
        self.subject = QLineEdit(subject)
        self.body = QPlainTextEdit(body)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        what = f": {form.upper()}" if form else ""
        lay.addWidget(label(("NEW DIRECT MESSAGE" if direct_mail else "NEW MESSAGE") + what, "title"))
        self.direct_mail = direct_mail
        self.contacts_btn = button("CONTACTS", on_click=self._contacts)
        self.contacts_btn.setMinimumWidth(100)
        to_row = QWidget()
        h = QHBoxLayout(to_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(self.to, 1)
        h.addWidget(self.contacts_btn)
        top = QHBoxLayout()
        top.addLayout(field("TO", to_row), 3)
        top.addLayout(field("SUBJECT", self.subject), 2)
        lay.addLayout(top)
        lay.addWidget(self.body, 1)
        if self.seal_btn is not None:
            note = label("Secured messaging is on: the text is ENCRYPTED for each station with the key shared "
                         "with it. Addresses and subject always travel in clear.", "note")
            note.setWordWrap(True)
            lay.addWidget(note)
        self.files_note = None
        if self.files:
            names = ", ".join(f"{n} ({len(d)} bytes)" for n, d in self.files)
            self.files_note = label("", "note")
            self.files_note.setWordWrap(True)
            self._files_text = (f"Attached: {names}. A station with this form sees it filled in; any other "
                                "reads the text above.")
            lay.addWidget(self.files_note)
            self._say_files()
        if ctx.protect != "clear":
            how = "ENCRYPTED" if ctx.protect == "encrypt" else "SIGNED"
            note = label(f"The message text will be {how} with key {ctx.protect_key}. "
                         "Addresses and subject always travel in clear.", "note")
            note.setWordWrap(True)
            lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        if self.seal_btn is not None:
            row.addWidget(self.seal_btn)
        self.ok_btn = button("PUT IN OUTBOX", "enc" if ctx.protect == "encrypt" or self.seal_btn else "primary",
                             on_click=self.accept)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        host = parent.window()
        self.resize(min(720, host.width() - 40), min(460, host.height() - 50))

    def _contacts(self) -> None:
        """Add the address book's choice to TO: an e-mail address for each person (every member of a group),
        or their callsigns for direct mail. Whatever is typed already stays; nobody is added twice."""
        from . import contacts_ui

        want = "callsign" if self.direct_mail else "email"
        got = contacts_ui.pick(self, self.ctx, want)
        if got is None:
            return
        have = [a.strip() for a in self.to.text().replace(",", ";").split(";") if a.strip()]
        for c in got.contacts:
            a = contacts_ui.detail(c, want)
            if a and a.lower() not in (x.lower() for x in have):
                have.append(a)
        self.to.setText("; ".join(have))

    @property
    def sealed(self) -> bool:
        return self.seal_btn is not None and self.seal_btn.isChecked()

    @property
    def files_to_send(self) -> list:
        """The files that go with the message. None when the text is encrypted: a form's data file
        holds the same words in clear, and attached files are never encrypted."""
        return [] if self.sealed or self.ctx.protect == "encrypt" else list(self.files)

    def _say_files(self) -> None:
        if self.files_note is not None:
            self.files_note.setText(
                self._files_text if self.files_to_send or not self.files else
                "The text is being ENCRYPTED, so the form's data file is LEFT OUT (attached files are never "
                "encrypted, and it holds the same words). The other station reads the text.")

    def _seal_changed(self) -> None:
        self._say_files()
        on = self.seal_btn.isChecked()
        self.seal_btn.setText("ENCRYPT: ON" if on else "ENCRYPT: OFF")
        for w, kind in ((self.seal_btn, "enc" if on else ""), (self.ok_btn, "enc" if on else "primary")):
            w.setProperty("kind", kind)
            restyle(w)


class MsgPage(QWidget):
    event = Signal(str, str)          # kind, text (from the session thread)
    finished = Signal(object)         # SessionResult or Exception

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._winlink_box = Mailbox()
        self.folder = INBOX
        self._password = ""           # kept in memory for this run only, never written to disk
        self._busy = False
        self._cancel = False
        self._transport = None
        self._log: list[str] = []
        self._has_form = False        # the message on show carries a form
        # the built-in packet link: made once the window is whole (it plays through the DIGI page);
        # direct mail is told how to get one for answering calls
        self.packet = None
        ctx.direct.links[direct.LINK_PACKET] = self._packet_link
        QTimer.singleShot(0, self._make_packet)

        self.folder_btns = {}
        top = QHBoxLayout()
        top.setSpacing(4)
        for f in (INBOX, OUTBOX, SENT):
            b = button(FOLDER_NAMES[f], "seg", checkable=True)
            b.clicked.connect(lambda _=False, f=f: self.show_folder(f))
            self.folder_btns[f] = b
            top.addWidget(b)
        self.forms_tab = button("FORMS", "seg", checkable=True, on_click=lambda: self.show_tab(FORMS))
        self.create_tab = button("CREATE FORM", "seg", checkable=True, on_click=lambda: self.show_tab(CREATE))
        top.addWidget(self.forms_tab)
        top.addWidget(self.create_tab)
        top.addStretch(1)
        # the buttons on the right belong to what is showing: mail, or the list of forms
        self.view_btn = button("VIEW FORM", "primary", on_click=self.view_form)
        self.mail_btns = [button("NEW", "primary", on_click=self.compose), button("REPLY", on_click=self.reply),
                          self.view_btn, button("FILES", on_click=self.save_files),
                          button("DELETE", "danger", on_click=self.delete)]
        self.forms = forms_ui.FormsPanel(ctx)
        self.builder = forms_ui.BuilderPanel(ctx)
        self.del_form_btn = button("DELETE FORM", "danger", on_click=self.forms.delete)
        self.form_btns = [button("USE FORM", "primary", on_click=self.forms.use),
                          button("ADD FORM", on_click=self.forms.add),
                          button("EDIT FORM", on_click=self.forms.edit), self.del_form_btn]
        for b in self.mail_btns + self.form_btns:
            if not b.property("kind"):
                b.setProperty("kind", "seg")         # the narrow kind: nine buttons share this row
            top.addWidget(b)
        for b in list(self.folder_btns.values()) + [self.forms_tab, self.create_tab] + self.mail_btns + self.form_btns:
            b.setMinimumWidth(52)                    # a finger's width, however short the word
        self.tab = INBOX

        self.list = QListWidget()
        self.list.setFixedWidth(270)
        touch_scroll(self.list)
        self.list.currentItemChanged.connect(lambda *_: self._show_message())
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setPlaceholderText("Select a message, or tap NEW to write one.\n\n"
                                     "SEND / RECEIVE exchanges mail with the Winlink system "
                                     "over the internet or through a radio modem.")
        mail = QWidget()
        mid = QHBoxLayout(mail)
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(8)
        mid.addWidget(self.list)
        mid.addWidget(self.view, 1)
        self.stack = QStackedWidget()
        for w in (mail, self.forms, self.builder):
            self.stack.addWidget(w)
        self.forms.built.connect(self.compose_form)
        self.forms.edit_spec.connect(self._edit_form)
        self.forms.changed.connect(self._form_chosen)
        self.builder.saved.connect(self._form_saved)

        self.link = TouchCombo()
        for key, text in LINKS:
            self.link.addItem(text, key)
        self.link.select_data(ctx.settings.get("winlink_link") or "telnet")
        self.link.setFixedWidth(210)
        self.link.activated.connect(lambda _: self._link_changed())
        self.target = QLineEdit()                # server address or gateway callsign: see _show_box
        self.target.setFixedWidth(190)
        self.target.editingFinished.connect(self._box_edited)
        self.keys_btn = button("KEYS", on_click=self._keys)       # direct mail only
        self.keys_btn.setFixedWidth(76)
        self.go_btn = button("SEND / RECEIVE", "primary", on_click=self.toggle_session)
        self.go_btn.setMinimumWidth(170)
        self.status = label("", "status")
        # what it says must never set the width of the page: a long line after a failed session
        # used to push the window wider than the small screen
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.session_row = QWidget()             # the link and SEND / RECEIVE: shown with the mail
        bottom = QHBoxLayout(self.session_row)
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(6)
        bottom.addWidget(self.link)
        bottom.addWidget(self.target)
        bottom.addWidget(self.keys_btn)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.go_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addWidget(self.stack, 1)
        lay.addWidget(self.session_row)

        self.event.connect(self._on_event)
        self.finished.connect(self._on_finished)
        ctx.directMail.connect(lambda *_: self.direct_mode and not self._busy and self._refresh())
        self._link_changed()
        self.show_folder(INBOX)

    # ---- the built-in packet link -------------------------------------------------
    def _make_packet(self) -> None:
        from .packet_radio import PacketRadio

        digi = getattr(self.window(), "digi_page", None)
        if self.packet is None and digi is not None:
            self.packet = PacketRadio(self.ctx, digi)

    def _packet_link(self, on_event=lambda text: None):
        """A packet link through the connected radio (called from session threads too)."""
        if self.packet is None:
            raise direct.RigError("the packet link is not ready yet")
        return self.packet.link(on_event)

    # ---- the two kinds of mail ---------------------------------------------------
    @property
    def direct_mode(self) -> bool:
        return (self.link.currentData() or "").startswith("d-")

    @property
    def box(self) -> Mailbox:
        """The mailbox on show: direct mail has one of its own."""
        return self.ctx.direct.box if self.direct_mode else self._winlink_box

    def _refresh(self) -> None:
        if self.tab in (FORMS, CREATE):          # the mail is listed afresh when its folder is tapped
            return
        item = self.list.currentItem()
        self.show_folder(self.folder, keep=item.data(Qt.UserRole) if item else None)

    def _keys(self) -> None:
        DirectDialog(self, self.ctx).exec()

    # ---- folders -----------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self._refresh()
        if not self.target.isModified():
            self._show_box()

    def show_tab(self, tab: str) -> None:
        """FORMS or CREATE FORM in place of the mail."""
        self.tab = tab
        for b in self.folder_btns.values():
            b.setChecked(False)
        self.forms_tab.setChecked(tab == FORMS)
        self.create_tab.setChecked(tab == CREATE)
        if tab == FORMS:
            self.forms.refresh()
        self.stack.setCurrentIndex(1 if tab == FORMS else 2)
        self._buttons()

    def _buttons(self) -> None:
        """Only the buttons of what is showing; VIEW FORM only for a message that carries a form."""
        mail = self.tab not in (FORMS, CREATE)
        want = [(b, mail and (b is not self.view_btn or self._has_form)) for b in self.mail_btns]
        want += [(b, self.tab == FORMS) for b in self.form_btns] + [(self.session_row, mail)]
        for b, on in want:                       # first what goes, then what comes: with both sets
            if not on:                           # showing for a moment the row is wider than the
                b.setVisible(False)              # small screen, and the window would grow to fit it
        for b, on in want:
            if on:
                b.setVisible(True)
        self.del_form_btn.setText("SHOW AGAIN" if self.forms.viewing_hidden() else "DELETE FORM")

    def _form_chosen(self) -> None:
        self.del_form_btn.setText("SHOW AGAIN" if self.forms.viewing_hidden() else "DELETE FORM")

    def _edit_form(self, template) -> None:
        if self.builder.load(template):
            self.show_tab(CREATE)

    def _form_saved(self, key: str) -> None:
        self.show_tab(FORMS)
        self.forms.refresh(select=key or None)

    def show_folder(self, folder: str, keep: str | None = None) -> None:
        self.folder = self.tab = folder
        self.forms_tab.setChecked(False)
        self.create_tab.setChecked(False)
        self.stack.setCurrentIndex(0)
        self._has_form = False
        self._buttons()
        for f, b in self.folder_btns.items():
            n = len(self.box.list(f)) if f == OUTBOX else self.box.unread_count(f)
            b.setText(f"{FOLDER_NAMES[f]} ({n})" if n else FOLDER_NAMES[f])
            b.setChecked(f == folder)
        self.list.blockSignals(True)
        self.list.clear()
        entries = sorted(self.box.list(folder), key=lambda e: e.date.timestamp() if e.date else 0,
                         reverse=True)
        for e in entries:
            nick = self.ctx.nicknames
            who = ", ".join(nick.get(a) or a for a in e.to) if folder != INBOX \
                else (nick.get(e.sender) or e.sender)
            when = e.date.strftime("%m-%d %H:%M") if e.date else ""
            clip = "  [files]" if e.attachments else ""
            item = QListWidgetItem(f"{'* ' if e.unread else ''}{who[:22]}  {when}\n"
                                   f"{e.subject[:34]}{clip}")
            item.setData(Qt.UserRole, e.mid)
            item.setSizeHint(QSize(0, 54))
            if e.unread:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            self.list.addItem(item)
        self.list.blockSignals(False)
        mids = [e.mid for e in entries]
        if keep in mids:
            self.list.setCurrentRow(mids.index(keep))
        elif not self._busy:
            self.view.clear()

    def _current(self):
        item = self.list.currentItem()
        if not item:
            return None
        try:
            return self.box.read(self.folder, item.data(Qt.UserRole))
        except (WinlinkError, OSError) as e:
            self.ctx.error(f"Cannot open message: {e}")
            return None

    def _show_message(self) -> None:
        msg = self._current()
        if msg is None:
            return
        named = self.ctx.nicknames.named
        lines = [f"From:    {named(msg.sender)}", f"To:      {', '.join(named(a) for a in msg.to)}"]
        if msg.cc:
            lines.append(f"Cc:      {', '.join(msg.cc)}")
        if msg.date:
            lines.append(f"Date:    {msg.date:%Y-%m-%d %H:%M} UTC")
        lines.append(f"Subject: {msg.subject}")
        if msg.files:
            lines.append("Files:   " + ", ".join(f"{f.name} ({f.size} bytes)" for f in msg.files))
        carried = forms.form_file(msg)
        self._has_form = carried is not None
        if carried is not None:
            name = carried.name[len(forms.XML_PREFIX):-len(forms.XML_SUFFIX)]
            lines.append(f"Form:    {name}  (VIEW FORM shows it filled in)")
        self._buttons()
        body = msg.text
        finding = self.ctx.inspect(body)
        if finding and finding.opened:
            o = finding.opened
            when = time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(o.timestamp))
            tag = "DECRYPTED" if finding.kind == "decrypted" else "AUTHENTIC, signed"
            lines.append(f">> {tag} with key {o.key_name}, {when}")
            body = finding.text
        elif finding:
            lines.append(f">> {finding.text.upper() if finding.kind == 'failed' else finding.text}")
        elif looks_sealed(body) and not self.ctx.secure_enabled:
            lines.append(">> ENCRYPTED. Switch on secured messaging (SETUP > SECURITY) to read it.")
        self.view.setPlainText("\n".join(lines) + "\n" + "-" * 48 + "\n" + body)
        item = self.list.currentItem()
        if item and item.text().startswith("* "):
            self.show_folder(self.folder, keep=msg.mid)        # clear the unread mark

    # ---- writing --------------------------------------------------------------------
    def _mycall(self) -> str:
        return (self.ctx.settings.get("callsign") or "").upper()

    def compose_form(self, built, reply_to: str = "") -> None:
        """The message a filled-in form became: to the window where it is addressed and sent."""
        if self.tab in (FORMS, CREATE):
            self.show_folder(OUTBOX)
        self.compose(built.to or reply_to, built.subject, built.body, files=built.files, form=built.form)

    def view_form(self) -> None:
        msg = self._current()
        if msg is not None:
            forms_ui.view(self.ctx, msg)

    def compose(self, to: str = "", subject: str = "", body: str = "", files=(), form: str = "") -> None:
        if not self._mycall():
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return
        if self.direct_mode:
            self._compose_direct(to, subject, body, files, form)
            return
        dlg = ComposeDialog(self, self.ctx, to or "", subject or "", body or "", files=files, form=form)
        while dlg.exec() == QDialog.Accepted:
            # a nickname typed as an address becomes the callsign it stands for
            to_list = [self.ctx.nicknames.resolve(a.strip())
                       for a in dlg.to.text().replace(",", ";").split(";") if a.strip()]
            text = dlg.body.toPlainText().strip()
            if not to_list or not dlg.subject.text().strip() or not text:
                self.ctx.error("A message needs an address, a subject and some text.")
                continue
            try:
                text = self.ctx.protect_text(text)
                msg = new_message(self._mycall(), to_list, dlg.subject.text().strip(), text, dlg.files_to_send)
                msg.validate()
                self.box.save(OUTBOX, msg)
            except (WinlinkError, secure.SecureError, OSError) as e:
                self.ctx.error(f"Message not queued: {e}")
                continue
            self.ctx.info("Message is in the outbox. Tap SEND / RECEIVE to deliver it.")
            self.show_folder(OUTBOX, keep=msg.mid)
            return

    def _compose_direct(self, to: str = "", subject: str = "", body: str = "", files=(), form: str = "") -> None:
        """A direct message: one copy for each station named, sealed for it when ENCRYPT is on."""
        d = self.ctx.direct
        dlg = ComposeDialog(self, self.ctx, to or "", subject or "", body or "", direct_mail=True,
                            files=files, form=form)
        while dlg.exec() == QDialog.Accepted:
            calls = [self.ctx.nicknames.resolve(a.strip()).upper()
                     for a in dlg.to.text().replace(",", ";").split(";") if a.strip()]
            text = dlg.body.toPlainText().strip()
            if not calls or not dlg.subject.text().strip() or not text:
                self.ctx.error("A message needs a callsign, a subject and some text.")
                continue
            bad = [c for c in calls if "@" in c or ":" in c or not any(ch.isdigit() for ch in base_call(c))]
            if bad:
                self.ctx.error(f"Direct mail goes to a station, by its callsign: {bad[0]} is not one. "
                               "E-mail addresses belong to the Winlink links.")
                continue
            if any(base_call(c) == base_call(self._mycall()) for c in calls):
                self.ctx.error("That is this station's own callsign.")
                continue
            if dlg.sealed:
                missing = [c for c in calls if d.message_key(c) is None]
                if missing:
                    self.ctx.error(f"No key is held for {missing[0]} yet, so nothing can be encrypted for it. "
                                   f"Make a first contact (SEND / RECEIVE to {missing[0]}): the keys are "
                                   "exchanged then. Or put ENCRYPT off to send this message in clear.")
                    continue
            try:
                queued = []
                for call in dict.fromkeys(calls):
                    if dlg.sealed:
                        sealed = d.encrypt_for(call, text)
                    else:
                        sealed = self.ctx.protect_text(text)     # whatever is armed on the SECURE page, if anything
                    msg = new_message(self._mycall(), [call], dlg.subject.text().strip(), sealed,
                                      dlg.files_to_send)
                    msg.validate()
                    queued.append(msg)
                for msg in queued:
                    self.box.save(OUTBOX, msg)
            except (WinlinkError, secure.SecureError, direct.DirectError, OSError) as e:
                self.ctx.error(f"Message not queued: {e}")
                continue
            how = "ENCRYPTED and in the outbox." if dlg.sealed else "In the outbox."
            self.ctx.info(f"{how} It goes when {' / '.join(dict.fromkeys(calls))} is reached: "
                          "tap SEND / RECEIVE to call.")
            self.show_folder(OUTBOX, keep=queued[-1].mid)
            return

    def reply(self) -> None:
        msg = self._current()
        if msg is None:
            self.ctx.error("Select a message to reply to.")
            return
        carried = forms.form_file(msg)
        if carried is not None and self._reply_form(msg, carried):
            return
        subject = msg.subject if msg.subject.lower().startswith("re:") else "Re: " + msg.subject
        quoted = "\n".join("> " + ln for ln in msg.text.strip().splitlines()[:12])
        self.compose(msg.sender, subject, "\n\n" + quoted)

    def _reply_form(self, msg, carried) -> bool:
        """Answer a form with the reply form it names, if it is on this computer and the operator
        wants that. False: write an ordinary reply."""
        try:
            got = forms.parse_xml(carried.data)
        except forms.FormError:
            return False
        template = forms_ui.library(self.ctx).reply_for(got.reply_template)
        if template is None or not template.input_form:
            return False
        if not confirm(self, f"This message is a form, and it has a reply form ({template.name}). Answer with "
                             "that? CANCEL writes an ordinary reply.", "REPLY FORM", danger=False):
            return False
        built = forms_ui.fill_in(self, self.ctx, template, reply=msg, values=got.values)
        if built is not None:
            if not built.subject:
                built.subject = msg.subject if msg.subject.lower().startswith("re:") else "Re: " + msg.subject
            self.compose_form(built, reply_to=msg.sender)
        return True

    def delete(self) -> None:
        msg = self._current()
        if msg and confirm(self, f"Delete '{msg.subject}'?", "DELETE"):
            self.box.delete(self.folder, msg.mid)
            self.show_folder(self.folder)

    def save_files(self) -> None:
        msg = self._current()
        if msg is None or not msg.files:
            self.ctx.error("This message has no attached files.")
            return
        folder = Path.home() / "Documents" / "Hertzmes" / "attachments" / safe_name(msg.mid)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for i, f in enumerate(msg.files):
                (folder / f"{i + 1:02d}_{safe_name(f.name)}").write_bytes(f.data)
        except OSError as e:
            self.ctx.error(f"Could not save files: {e}")
            return
        self.ctx.info(f"Saved {len(msg.files)} file(s) to {folder}")

    # ---- session ----------------------------------------------------------------------
    def _link_changed(self) -> None:
        self.ctx.settings.set("winlink_link", self.link.currentData())
        self.keys_btn.setVisible(self.direct_mode)
        self.view.setPlaceholderText(
            "Select a message, or tap NEW to write one.\n\nRADIO TO RADIO and DIRECT mail go straight to "
            "another station: no internet, no gateway. SEND / RECEIVE calls the station named below and both "
            "hand over what they hold for each other. PACKET uses this program's own modem through the radio "
            "on the RIG page (FM, both stations on the same frequency); VARA and ARDOP need their modem "
            "program. KEYS: answering other stations' calls, and the keys of the stations met."
            if self.direct_mode else
            "Select a message, or tap NEW to write one.\n\nSEND / RECEIVE exchanges mail with the Winlink "
            "system over the internet or through a radio modem.")
        self._show_box()
        if not self._busy:
            self._refresh()

    def _show_box(self) -> None:
        """The box beside the link: the server's address for the internet link, the gateway's
        callsign for a radio link; for direct mail the station to call (with its address after
        an @ for the internet link)."""
        s = self.ctx.settings
        if self.direct_mode:
            call = s.get("direct_target") or ""
            host = self.ctx.direct.host_for(call) if call else ""
            net = self.link.currentData() == "d-net"
            self.target.setText(f"{call}@{host}" if net and call and host else call)
            self.target.setPlaceholderText("CALLSIGN@host:port" if net else "Callsign to call")
        elif self.link.currentData() == "telnet":
            self.target.setText(s.get("winlink_host") or DEFAULT_SERVER)
            self.target.setPlaceholderText("Server (host:port)")
        else:
            self.target.setText(s.get("winlink_target") or "")
            self.target.setPlaceholderText("Gateway callsign")
        self.target.setModified(False)

    def _box_edited(self) -> None:
        if not self.target.isModified():
            return
        text = self.target.text().strip()
        if self.direct_mode:
            call, _, host = text.partition("@")
            self.ctx.settings.set("direct_target", call.strip().upper())
            if host.strip() and call.strip():
                self.ctx.direct.remember_host(call.strip().upper(), host.strip())
            self.target.setModified(False)
        elif self.link.currentData() == "telnet":
            self.ctx.settings.set("winlink_host", text or DEFAULT_SERVER)   # emptied: back to the usual one
            self._show_box()
        else:
            self.ctx.settings.set("winlink_target", text.upper())
            self.target.setModified(False)

    def toggle_session(self) -> None:
        if self._busy:
            self._cancel = True
            self.status.setText("Cancelling...")
            t = self._transport
            if t is not None:
                threading.Thread(target=t.close, daemon=True).start()
            return
        self._box_edited()                       # what was just typed in the box counts
        mycall, link = self._mycall(), self.link.currentData()
        target = "" if link == "telnet" else self.target.text().strip().upper()
        if not mycall:
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return
        if self.direct_mode:
            target = (self.ctx.settings.get("direct_target") or "").upper()
            if not any(ch.isdigit() for ch in base_call(target)) or base_call(target) == base_call(mycall):
                self.ctx.error("Enter the callsign of the station to call.")
                return
            if link == "d-net" and not self.ctx.direct.host_for(target):
                self.ctx.error(f"Enter {target}'s internet address after its callsign, as in "
                               f"{target}@192.168.1.20:{direct.DEFAULT_PORT}.")
                return
        elif link != "telnet" and not target:
            self.ctx.error("Enter the callsign of the gateway to call.")
            return
        if not self._password and not self.direct_mode:
            v = FormDialog.ask(self, "WINLINK PASSWORD", [("pw", "PASSWORD", "", True)], "CONNECT",
                               "Your Winlink account password or, when calling your own gateway, its "
                               "station password. It is kept in memory until the program closes and "
                               "is never saved to disk.")
            if not v or not v["pw"]:
                return
            self._password = v["pw"]
        if link != "telnet" and not self.direct_mode:
            self.ctx.settings.set("winlink_target", target)
        self._busy, self._cancel, self._log = True, False, []
        self.go_btn.setText("CANCEL")
        self.go_btn.setProperty("kind", "danger")
        self.go_btn.style().unpolish(self.go_btn)
        self.go_btn.style().polish(self.go_btn)
        self.view.setPlainText("")
        grid = self.ctx.settings.get("grid") or ""
        threading.Thread(target=self._work, args=(link, mycall, grid, self._password, target),
                         daemon=True).start()

    def _key_radio(self, on: bool) -> None:
        rig = self.ctx.rig
        if rig.connected and rig.preset and rig.preset.ptt != "none":
            rig.set_ptt(on)

    def _work_direct(self, link, mycall, grid, target) -> None:           # session thread
        """Call another Hertzmes station and exchange direct mail with it."""
        say = self.event.emit
        d = self.ctx.direct
        t = None
        radio = link != "d-net"
        try:
            if radio:
                d.hold_modem(True)                   # if this station is answering on that modem, it lets go
                s = self.ctx.settings
                if link == "d-packet":
                    t = self._packet_link(lambda text: say("link", text))
                else:
                    cmd_port, data_port = s.get("vara_ports" if link == "d-vara" else "ardop_ports")
                    if link == "d-vara":
                        cls, kw = tnc.VaraTnc, {"bandwidth": str(s.get("vara_bandwidth"))}
                    else:
                        cls, kw = tnc.ArdopTnc, {"grid": grid}
                    t = cls(s.get("tnc_host"), int(cmd_port), int(data_port),
                            on_ptt=self._key_radio, on_event=lambda text: say("link", text), **kw)
                self._transport = t
                t.open()
                t.connect(mycall, target, cancel=lambda: self._cancel)
            else:
                say("link", f"Connecting to {target}...")
                t = d.connect_net(target, d.host_for(target))
            self._transport = t
            result = d.call(t, target, on_event=say)
        except Exception as e:
            result = e
            if t is not None:
                try:
                    t.close()
                except Exception:
                    pass
        finally:
            if radio:
                d.hold_modem(False)
        self._transport = None
        self.finished.emit(result)

    def _work(self, link, mycall, grid, password, target) -> None:        # session thread
        if link.startswith("d-"):
            self._work_direct(link, mycall, grid, target)
            return
        say = self.event.emit
        t = None
        try:
            if link == "telnet":
                say("link", "Connecting to the Winlink server...")
                host, port = parse_hostport(self.ctx.settings.get("winlink_host") or "",
                                            telnet.CMS_PORT)
                t = telnet.connect_cms(mycall, password, host, port)
                target = ""
            else:
                s = self.ctx.settings
                cmd_port, data_port = s.get("vara_ports" if link == "vara" else "ardop_ports")
                if link == "vara":
                    cls, kw = tnc.VaraTnc, {"bandwidth": str(s.get("vara_bandwidth"))}
                else:
                    cls, kw = tnc.ArdopTnc, {"grid": grid}
                t = cls(s.get("tnc_host"), int(cmd_port), int(data_port),
                        on_ptt=self._key_radio, on_event=lambda text: say("link", text), **kw)
                self._transport = t
                t.open()
                t.connect(mycall, target, cancel=lambda: self._cancel)
            self._transport = t
            result = telnet.exchange(t, self.box, mycall, grid, password, target=target,
                                     on_event=say)
        except Exception as e:
            result = e
            if t is not None:
                try:
                    t.close()
                except Exception:
                    pass
        self._transport = None
        self.finished.emit(result)

    def _on_event(self, kind: str, text: str) -> None:
        if kind in ("rx", "tx"):
            text = ("< " if kind == "rx" else "> ") + text
        self._log.append(text)
        self.status.setText(text[:60])
        self.view.setPlainText("SESSION LOG\n" + "\n".join(self._log[-200:]))
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def _on_finished(self, result) -> None:
        self._busy = False
        self.go_btn.setText("SEND / RECEIVE")
        self.go_btn.setProperty("kind", "primary")
        self.go_btn.style().unpolish(self.go_btn)
        self.go_btn.style().polish(self.go_btn)
        self._key_radio(False)
        if isinstance(result, Exception):
            text = "Cancelled." if self._cancel else f"Session failed: {result}"
            self.status.setText(text[:60])
            (self.ctx.info if self._cancel else self.ctx.error)(text)
        else:
            # The password is kept only once a session has run to its end with it. After any
            # other outcome it is asked for again: a mistyped one would otherwise be used, unseen,
            # for every later attempt until the program was restarted.
            if result.login_failed or not result.completed:
                self._password = ""
            summary = f"Sent {len(result.sent) + len(result.rejected)}, " \
                      f"received {len(result.received)}."
            if result.errors and not self._cancel:
                why = result.errors[0]
                if UNKNOWN_CLIENT in why.lower():
                    self._log.append(UNKNOWN_CLIENT_HELP)
                    why = UNKNOWN_CLIENT_HELP
                self.ctx.error(f"{summary} Problem: {why}")
            else:
                self.ctx.info("Cancelled." if self._cancel else summary)
            self.status.setText(summary)
        self.show_folder(INBOX if not isinstance(result, Exception) and result.received
                         else self.folder)
        outcome = (f"Session failed: {result}" if isinstance(result, Exception)
                   else "; ".join(result.errors) or "no errors")
        self._keep_log(outcome)
        if self._log:
            self.view.setPlainText("SESSION LOG\n" + "\n".join(self._log[-200:]))

    def _keep_log(self, outcome: str) -> None:
        """Leave the last session where it can be read afterwards (`winlink/last_session.txt`).
        The answer to the server's login challenge is left out: it is made from the password."""
        lines = [time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
                 f"link: {self.link.currentData()}"]
        lines += ["> ;PR: (not kept)" if ln.startswith("> ;PR") else ln for ln in self._log]
        lines.append("outcome: " + ("cancelled" if self._cancel else outcome))
        try:
            # (direct mail keeps the last call apart from the last call it answered)
            name = "last_call.txt" if self.direct_mode else "last_session.txt"
            (self.box.root / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass                                     # a diagnostic only: never worth an error
