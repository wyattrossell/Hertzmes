"""MSG page: Winlink radio e-mail (inbox / outbox / sent, compose, send-receive)."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QVBoxLayout, QWidget)

from .. import secure, tnc
from ..rig.transport import parse_hostport
from ..winlink import Mailbox, WinlinkError, new_message, telnet
from ..winlink.mailbox import INBOX, OUTBOX, SENT
from .widgets import FormDialog, TouchCombo, button, confirm, field, label, touch_scroll

LINKS = [("telnet", "INTERNET (TELNET)"), ("vara", "RADIO: VARA"), ("ardop", "RADIO: ARDOP")]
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


def safe_name(name: str) -> str:
    """File or folder name built from text the remote station chose. Keeps only
    harmless characters so it cannot leave the folder, name a device, or hide a
    stream; the caller adds a prefix so the result is never a reserved name."""
    base = re.split(r"[\\/]", name)[-1]
    clean = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    return clean[:80] or "file"


class ComposeDialog(QDialog):
    def __init__(self, parent, ctx, to: str = "", subject: str = "", body: str = ""):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModal)
        self.ctx = ctx
        self.to = QLineEdit(to)
        self.to.setPlaceholderText("Callsign, nickname or e-mail address; separate several with ;")
        self.subject = QLineEdit(subject)
        self.body = QPlainTextEdit(body)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(label("NEW MESSAGE", "title"))
        top = QHBoxLayout()
        top.addLayout(field("TO", self.to), 3)
        top.addLayout(field("SUBJECT", self.subject), 2)
        lay.addLayout(top)
        lay.addWidget(self.body, 1)
        if ctx.protect != "clear":
            how = "ENCRYPTED" if ctx.protect == "encrypt" else "SIGNED"
            note = label(f"The message text will be {how} with key {ctx.protect_key}. "
                         "Addresses and subject always travel in clear.", "note")
            note.setWordWrap(True)
            lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(button("CANCEL", on_click=self.reject))
        row.addWidget(button("PUT IN OUTBOX", "enc" if ctx.protect == "encrypt" else "primary",
                             on_click=self.accept))
        lay.addLayout(row)
        host = parent.window()
        self.resize(min(720, host.width() - 40), min(460, host.height() - 50))


class MsgPage(QWidget):
    event = Signal(str, str)          # kind, text (from the session thread)
    finished = Signal(object)         # SessionResult or Exception

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.box = Mailbox()
        self.folder = INBOX
        self._password = ""           # kept in memory for this run only, never written to disk
        self._busy = False
        self._cancel = False
        self._transport = None
        self._log: list[str] = []

        self.folder_btns = {}
        top = QHBoxLayout()
        top.setSpacing(6)
        for f in (INBOX, OUTBOX, SENT):
            b = button(FOLDER_NAMES[f], checkable=True)
            b.clicked.connect(lambda _=False, f=f: self.show_folder(f))
            self.folder_btns[f] = b
            top.addWidget(b)
        top.addStretch(1)
        top.addWidget(button("NEW", "primary", on_click=self.compose))
        top.addWidget(button("REPLY", on_click=self.reply))
        top.addWidget(button("SAVE FILES", on_click=self.save_files))
        top.addWidget(button("DELETE", "danger", on_click=self.delete))

        self.list = QListWidget()
        self.list.setFixedWidth(270)
        touch_scroll(self.list)
        self.list.currentItemChanged.connect(lambda *_: self._show_message())
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setPlaceholderText("Select a message, or tap NEW to write one.\n\n"
                                     "SEND / RECEIVE exchanges mail with the Winlink system "
                                     "over the internet or through a radio modem.")
        mid = QHBoxLayout()
        mid.setSpacing(8)
        mid.addWidget(self.list)
        mid.addWidget(self.view, 1)

        self.link = TouchCombo()
        for key, text in LINKS:
            self.link.addItem(text, key)
        self.link.select_data(ctx.settings.get("winlink_link") or "telnet")
        self.link.setFixedWidth(210)
        self.link.activated.connect(lambda _: self._link_changed())
        self.target = QLineEdit()                # server address or gateway callsign: see _show_box
        self.target.setFixedWidth(190)
        self.target.editingFinished.connect(self._box_edited)
        self.go_btn = button("SEND / RECEIVE", "primary", on_click=self.toggle_session)
        self.go_btn.setMinimumWidth(170)
        self.status = label("", "status")
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addWidget(self.link)
        bottom.addWidget(self.target)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.go_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addLayout(mid, 1)
        lay.addLayout(bottom)

        self.event.connect(self._on_event)
        self.finished.connect(self._on_finished)
        self._link_changed()
        self.show_folder(INBOX)

    # ---- folders -----------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.show_folder(self.folder)
        if not self.target.isModified():
            self._show_box()

    def show_folder(self, folder: str, keep: str | None = None) -> None:
        self.folder = folder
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
        self.view.setPlainText("\n".join(lines) + "\n" + "-" * 48 + "\n" + body)
        item = self.list.currentItem()
        if item and item.text().startswith("* "):
            self.show_folder(self.folder, keep=msg.mid)        # clear the unread mark

    # ---- writing --------------------------------------------------------------------
    def _mycall(self) -> str:
        return (self.ctx.settings.get("callsign") or "").upper()

    def compose(self, to: str = "", subject: str = "", body: str = "") -> None:
        if not self._mycall():
            self.ctx.error("Set your callsign in SETUP > STATION first.")
            return
        dlg = ComposeDialog(self, self.ctx, to or "", subject or "", body or "")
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
                msg = new_message(self._mycall(), to_list, dlg.subject.text().strip(), text)
                msg.validate()
                self.box.save(OUTBOX, msg)
            except (WinlinkError, secure.SecureError, OSError) as e:
                self.ctx.error(f"Message not queued: {e}")
                continue
            self.ctx.info("Message is in the outbox. Tap SEND / RECEIVE to deliver it.")
            self.show_folder(OUTBOX, keep=msg.mid)
            return

    def reply(self) -> None:
        msg = self._current()
        if msg is None:
            self.ctx.error("Select a message to reply to.")
            return
        subject = msg.subject if msg.subject.lower().startswith("re:") else "Re: " + msg.subject
        quoted = "\n".join("> " + ln for ln in msg.text.strip().splitlines()[:12])
        self.compose(msg.sender, subject, "\n\n" + quoted)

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
        self._show_box()

    def _show_box(self) -> None:
        """The box beside the link: the server's address for the internet link, the gateway's
        callsign for a radio link."""
        s = self.ctx.settings
        if self.link.currentData() == "telnet":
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
        if self.link.currentData() == "telnet":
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
        if link != "telnet" and not target:
            self.ctx.error("Enter the callsign of the gateway to call.")
            return
        if not self._password:
            v = FormDialog.ask(self, "WINLINK PASSWORD", [("pw", "PASSWORD", "", True)], "CONNECT",
                               "Your Winlink account password or, when calling your own gateway, its "
                               "station password. It is kept in memory until the program closes and "
                               "is never saved to disk.")
            if not v or not v["pw"]:
                return
            self._password = v["pw"]
        if link != "telnet":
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

    def _work(self, link, mycall, grid, password, target) -> None:        # session thread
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
            (self.box.root / "last_session.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass                                     # a diagnostic only: never worth an error
