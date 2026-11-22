"""Winlink mailbox on disk: inbox, outbox and sent, one file per message.

Layout and conventions follow the mailbox package of wl2k-go by Martin Hebnes
Pedersen LA5NTA (https://github.com/la5nta/wl2k-go, MIT licence): each message
is stored in the Winlink message format as <MID>.b2f, and an unread message
carries the private header "X-Unread: true" (removed before a message is
handed out or transmitted).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .. import config
from .errors import WinlinkError
from .message import Message

INBOX, OUTBOX, SENT = "inbox", "outbox", "sent"
FOLDERS = (INBOX, OUTBOX, SENT)
EXT = ".b2f"
_UNREAD = "X-Unread"
_PRIVATE = (_UNREAD, "X-P2POnly", "X-FilePath")      # never leave this machine
_DEVICES = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{n}" for p in ("COM", "LPT") for n in range(10)}


def _filename(mid: str) -> str:
    """File name for a MID. A MID comes from the remote station, so it must
    not be able to name anything outside the folder."""
    if not mid:
        raise WinlinkError("message has no MID")
    stem = re.sub(r"[^A-Za-z0-9_-]", lambda m: f"%{ord(m.group()):02X}", mid)[:80]
    if stem.upper() in _DEVICES:
        stem = "_" + stem
    return stem + EXT


@dataclass
class Entry:
    """Summary of one stored message, for list views."""
    mid: str
    folder: str
    subject: str
    sender: str
    to: list[str]
    date: datetime | None
    size: int                        # bytes on disk
    unread: bool
    attachments: list[str] = field(default_factory=list)   # file names
    path: Path | None = None


class Mailbox:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else config.data_dir() / "winlink"
        for f in FOLDERS:
            (self.root / f).mkdir(parents=True, exist_ok=True)

    # -- paths -----------------------------------------------------------------
    def _dir(self, folder: str) -> Path:
        if folder not in FOLDERS:
            raise WinlinkError(f"unknown mailbox folder {folder!r}")
        return self.root / folder

    def _files(self, folder: str) -> list[Path]:
        return sorted(p for p in self._dir(folder).iterdir()
                      if p.is_file() and p.suffix.lower() == EXT and not p.name.startswith("."))

    def _find(self, folder: str, mid: str) -> Path:
        p = self._dir(folder) / _filename(mid)
        if p.is_file():
            return p
        # A file copied in by hand may not be named after its MID.
        for p in self._files(folder):
            try:
                if Message.from_bytes(p.read_bytes()).mid == mid:
                    return p
            except (OSError, WinlinkError):
                pass
        raise WinlinkError(f"no message {mid} in {folder}")

    def exists(self, folder: str, mid: str) -> bool:
        try:
            self._find(folder, mid)
        except WinlinkError:
            return False
        return True

    # -- storing ---------------------------------------------------------------
    @staticmethod
    def _write(path: Path, msg: Message, unread: bool) -> None:
        if unread:
            msg.set(_UNREAD, "true")
        else:
            msg.remove(_UNREAD)
        data = msg.to_bytes()
        msg.remove(_UNREAD)                  # the caller's object stays clean
        # Atomic, so a power loss never leaves half a message.
        tmp = path.with_suffix(path.suffix + ".tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except OSError as e:
            raise WinlinkError(f"cannot store message: {e}") from e

    def save(self, folder: str, msg: Message, unread: bool = False) -> Path:
        """Store msg in folder, replacing any message with the same MID."""
        path = self._dir(folder) / _filename(msg.mid)
        self._write(path, msg, unread)
        return path

    # -- reading ---------------------------------------------------------------
    @staticmethod
    def _load(path: Path) -> tuple[Message, bool]:
        try:
            msg = Message.from_bytes(path.read_bytes())
        except OSError as e:
            raise WinlinkError(f"cannot read message: {e}") from e
        unread = msg.get(_UNREAD) == "true"
        for key in _PRIVATE:
            msg.remove(key)
        return msg, unread

    def list(self, folder: str) -> list[Entry]:
        """Messages in folder, newest first. Unreadable files are left out."""
        out = []
        for p in self._files(folder):
            try:
                msg, unread = self._load(p)
                size = p.stat().st_size
            except (OSError, WinlinkError):
                continue
            out.append(Entry(mid=msg.mid, folder=folder, subject=msg.subject,
                             sender=msg.sender, to=msg.receivers, date=msg.date, size=size,
                             unread=unread, attachments=[f.name for f in msg.files], path=p))
        oldest = datetime.min.replace(tzinfo=timezone.utc)
        out.sort(key=lambda e: e.date or oldest, reverse=True)
        return out

    def read(self, folder: str, mid: str, mark_read: bool = True) -> Message:
        path = self._find(folder, mid)
        msg, unread = self._load(path)
        if unread and mark_read:
            self._write(path, msg, False)
        return msg

    def unread_count(self, folder: str = INBOX) -> int:
        return sum(1 for e in self.list(folder) if e.unread)

    # -- changing --------------------------------------------------------------
    def set_unread(self, folder: str, mid: str, unread: bool) -> None:
        path = self._find(folder, mid)
        msg, was = self._load(path)
        if was != unread:
            self._write(path, msg, unread)

    def move(self, mid: str, src: str, dst: str) -> None:
        path = self._find(src, mid)
        try:
            os.replace(path, self._dir(dst) / path.name)
        except OSError as e:
            raise WinlinkError(f"cannot move message {mid}: {e}") from e

    def delete(self, folder: str, mid: str) -> None:
        try:
            self._find(folder, mid).unlink()
        except OSError as e:
            raise WinlinkError(f"cannot delete message {mid}: {e}") from e
