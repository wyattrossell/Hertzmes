"""SECURE page."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout, QHeaderView,
                               QLineEdit, QListWidget, QPlainTextEdit, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import secure
from ..logbook import LOG_MODES, log_mode_for
from .widgets import (FormDialog, TouchCombo, button, confirm, field, label, restyle,
                      show_text, touch_scroll)


# --------------------------------------------------------------------------
class SecurePage(QWidget):
    WARNING = ("Outgoing messages will be ENCRYPTED with key '{key}'. Stations without "
               "this key cannot read them.\n\n"
               "Encrypted transmissions are prohibited on amateur frequencies in normal "
               "operation (FCC 97.113 and equivalent rules elsewhere). Enable encryption "
               "only on a service, and under an authority, that permits it.\n\n"
               "An ENCRYPTION ON indicator stays at the top of every screen until you "
               "return to CLEAR. Encryption is always off when the program starts.")
    MODES = (("clear", "CLEAR"), ("sign", "SIGNED"), ("encrypt", "ENCRYPTED"))

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        ks = ctx.keystore
        self.stack = QStackedWidget()

        # ---- locked view ----
        locked = QWidget()
        self.lock_title = label("", "title")
        self.lock_note = label("", "note")
        self.lock_note.setWordWrap(True)
        self.passphrase = QLineEdit()
        self.passphrase.setEchoMode(QLineEdit.Password)
        self.passphrase.setPlaceholderText("Keystore passphrase")
        self.passphrase.returnPressed.connect(self._unlock)
        self.unlock_btn = button("UNLOCK", "primary", on_click=self._unlock)
        ll = QVBoxLayout(locked)
        ll.setContentsMargins(60, 20, 60, 20)
        ll.addStretch(1)
        ll.addWidget(self.lock_title)
        ll.addWidget(self.lock_note)
        ll.addWidget(self.passphrase)
        ll.addWidget(self.unlock_btn)
        ll.addStretch(2)

        # ---- unlocked view ----
        main = QWidget()
        self.keys = QListWidget()
        self.keys.setFixedWidth(170)
        touch_scroll(self.keys)
        kcol = QVBoxLayout()
        kcol.setSpacing(6)
        kcol.addWidget(label("KEYS (select one to send)", "caption"))
        kcol.addWidget(self.keys, 1)
        r1 = QHBoxLayout()
        r1.addWidget(button("NEW", on_click=self._new_key))
        r1.addWidget(button("SHOW", on_click=self._show_key))
        kcol.addLayout(r1)
        r2 = QHBoxLayout()
        r2.addWidget(button("DEL", "danger", on_click=self._delete_key))
        r2.addWidget(button("LOCK", on_click=self._lock))
        kcol.addLayout(r2)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Type a message, or paste received traffic here")
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Result")
        self.result = label("", "status")
        self.result.setWordWrap(True)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addWidget(button("ENCRYPT", "primary", on_click=self._encrypt))
        actions.addWidget(button("DECRYPT", on_click=self._decrypt))
        actions.addWidget(button("SIGN", "primary", on_click=self._sign))
        actions.addWidget(button("VERIFY", on_click=self._verify))
        tools = QHBoxLayout()
        tools.setSpacing(6)
        tools.addWidget(button("PASTE", on_click=self._paste))
        tools.addWidget(button("CLEAR", on_click=self._clear))
        tools.addWidget(button("COPY RESULT", on_click=self._copy))
        self.prot_btns = {}
        prow = QHBoxLayout()
        prow.setSpacing(6)
        prow.addWidget(label("OUTGOING\nTRAFFIC", "caption"))
        for mode, text in self.MODES:
            b = button(text, checkable=True)
            b.clicked.connect(lambda _=False, m=mode: self._arm(m))
            self.prot_btns[mode] = b
            prow.addWidget(b, 1)
        mcol = QVBoxLayout()
        mcol.setSpacing(6)
        mcol.addLayout(prow)
        mcol.addWidget(self.input, 3)
        mcol.addLayout(actions)
        mcol.addWidget(self.output, 3)
        mcol.addWidget(self.result)
        mcol.addLayout(tools)
        ml = QHBoxLayout(main)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(10)
        ml.addLayout(kcol)
        ml.addLayout(mcol, 1)

        self.stack.addWidget(locked)
        self.stack.addWidget(main)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stack)
        self.keys.currentTextChanged.connect(self._key_selected)
        ctx.protectionChanged.connect(self._sync_protection)
        ctx.settingsChanged.connect(self._setting)
        self._refresh()
        self._sync_protection()

    def _setting(self, key: str) -> None:
        if key == "secure_enabled":            # switched off in SETUP: the keystore was locked
            self._clear()
            self._refresh()

    # ---- outgoing protection -------------------------------------------------
    def _arm(self, mode: str) -> bool:
        """Switch outgoing protection. Turning encryption on needs explicit confirmation."""
        ctx = self.ctx
        if mode == "clear":
            ctx.set_protection("clear")
            return True
        name, key = self._key()
        ok = key is not None
        if ok and mode == "encrypt" and ctx.protect != "encrypt":
            ok = confirm(self, self.WARNING.format(key=name), "ENABLE ENCRYPTION",
                         title="ENABLE ENCRYPTION?")
        if ok:
            ctx.set_protection(mode, name)
        self._sync_protection()
        return ok

    def _sync_protection(self):
        for mode, b in self.prot_btns.items():
            on = mode == self.ctx.protect
            b.setChecked(on)
            kind = "enc" if on and mode == "encrypt" else ""
            if b.property("kind") != kind:
                b.setProperty("kind", kind)
                restyle(b)

    def _key_selected(self, name):
        if name and self.ctx.protect != "clear":
            self.ctx.set_protection(self.ctx.protect, name)

    # ---- lock state -----------------------------------------------------------
    def _refresh(self):
        ks = self.ctx.keystore
        if ks.unlocked:
            current = self.keys.currentItem().text() if self.keys.currentItem() else None
            self.keys.clear()
            names = sorted(ks.keys)
            self.keys.addItems(names)
            if names:
                self.keys.setCurrentRow(names.index(current) if current in names else 0)
            self.stack.setCurrentIndex(1)
        else:
            if ks.exists:
                self.lock_title.setText("KEYSTORE LOCKED")
                self.lock_note.setText("Enter your passphrase to load the stored keys.")
                self.unlock_btn.setText("UNLOCK")
            else:
                self.lock_title.setText("CREATE KEYSTORE")
                self.lock_note.setText(
                    "Choose a passphrase of at least 8 characters. It protects the keys stored "
                    "on this device and cannot be recovered if forgotten.")
                self.unlock_btn.setText("CREATE")
            self.stack.setCurrentIndex(0)

    def _unlock(self):
        ks, phrase = self.ctx.keystore, self.passphrase.text()
        self.passphrase.clear()
        try:
            if ks.exists:
                ks.unlock(phrase)
            else:
                ks.create(phrase)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return
        self._refresh()

    def _lock(self):
        self.ctx.set_protection("clear")
        self.ctx.keystore.lock()
        self._clear()
        self._refresh()

    # ---- keys -----------------------------------------------------------------
    def _key(self):
        item = self.keys.currentItem()
        if not item:
            self.ctx.error("Create or select a key first.")
            return None, None
        return item.text(), self.ctx.keystore.keys[item.text()]

    def _new_key(self):
        v = FormDialog.ask(
            self, "NEW KEY",
            [("name", "KEY / NET NAME", "", False),
             ("phrase", "SHARED PASSPHRASE (blank = random key)", "", True),
             ("text", "OR PASTE AN EXPORTED KEY", "", False)],
            "ADD KEY",
            "Every station that enters the same net name and passphrase gets the same key. "
            "A random key is stronger: SHOW it and copy it to the other stations in person.")
        if not v:
            return
        try:
            if v["text"].strip():
                key = secure.key_from_text(v["text"])
            elif v["phrase"]:
                key = secure.derive_key(v["phrase"], v["name"])
            else:
                key = secure.generate_key()
            self.ctx.keystore.add(v["name"], key)
        except secure.SecureError as e:
            self.ctx.error(str(e))
            return
        self._refresh()
        names = sorted(self.ctx.keystore.keys)
        self.keys.setCurrentRow(names.index(v["name"].strip().upper()))
        self.ctx.info(f"Key added. Fingerprint {secure.fingerprint(key)}")

    def _show_key(self):
        name, key = self._key()
        if key:
            show_text(self, f"KEY  {name}", secure.key_to_text(key),
                      f"Fingerprint {secure.fingerprint(key)} - read it aloud to confirm both "
                      "stations hold the same key. Never send the key itself over the air.")

    def _delete_key(self):
        name, key = self._key()
        if key and confirm(self, f"Delete key '{name}'? Messages sent with it can no longer "
                                 "be read on this device.", "DELETE"):
            self.ctx.keystore.remove(name)
            self.ctx.set_protection(self.ctx.protect, self.ctx.protect_key)   # drops to CLEAR
            self._refresh()

    # ---- operations ---------------------------------------------------------------
    def _done(self, text: str, status: str, error: bool = False):
        self.output.setPlainText(text)
        c = self.ctx.colors
        self.result.setStyleSheet(f"color: {c['tx'] if error else c['ok']};")
        self.result.setText(status)

    def _text(self) -> str | None:
        t = self.input.toPlainText().strip()
        if not t:
            self.ctx.error("Nothing to process: the message box is empty.")
            return None
        return t

    def _encrypt(self):
        text = self._text()
        if not text or (self.ctx.protect != "encrypt" and not self._arm("encrypt")):
            return
        name, key = self._key()
        if key:
            out = secure.encrypt(key, text)
            self._done(out, f"ENCRYPTED with {name}: {len(out)} characters to send")

    def _sign(self):
        text, (name, key) = self._text(), self._key()
        if text and key:
            self._done(secure.sign(key, text), f"SIGNED with {name}: text stays readable")

    def _opened(self, verb: str, o: secure.Opened):
        when = time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(o.timestamp))
        if o.stale:
            self._done(o.text, f"{verb} with {o.key_name}, BUT timestamp {when} is outside "
                               "the 15 min window: possible replay, or a clock is wrong", True)
        else:
            self._done(o.text, f"{verb} with {o.key_name}, sent {when}")

    def _decrypt(self):
        text = self._text()
        if text:
            try:
                self._opened("DECRYPTED", secure.decrypt(self.ctx.keystore.keys, text))
            except secure.SecureError as e:
                self._done("", str(e), True)

    def _verify(self):
        text = self._text()
        if text:
            try:
                self._opened("AUTHENTIC: signed", secure.verify(self.ctx.keystore.keys, text))
            except secure.SecureError as e:
                self._done("", str(e), True)

    def _paste(self):
        self.input.setPlainText(QApplication.clipboard().text())

    def _clear(self):
        self.input.clear()
        self.output.clear()
        self.result.clear()

    def _copy(self):
        if self.output.toPlainText():
            QApplication.clipboard().setText(self.output.toPlainText())
            self.ctx.info("Result copied to clipboard.")
