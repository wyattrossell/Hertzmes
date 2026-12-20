"""Backup, and moving to another computer: the data folder in one file, and back again. No Qt.

    made = make(dest, passphrase)            # one .zip: manifest.json, data/..., secrets.locked
    info = inspect(path)                     # what a backup holds (raises BackupError with plain words)
    restore(path, passphrase)                # checks it and STAGES it; the running program is not touched
    done = apply_pending()                   # first thing at the next start, before anything is opened

What a backup holds
  Everything in the data folder (config.data_dir(): settings, radios, the log, the keystore, nicknames,
  mail, forms made here, inboxes, bookmarks, plans, nets ...) EXCEPT:
    DOWNLOADS   never: they are fetched again when wanted and are large (the signal database, terrain,
                street maps, LoTW's list of users)
    MEDIA       only with include_media: recordings, clips and pictures
    WORKING     never: half-written and set-aside files, an earlier restore's folders
  A file that is new to this module is therefore INCLUDED: add a download to DOWNLOADS when one appears.

Passwords
  secrets.json is locked by Windows for this login (see secretstore.py) and is useless anywhere else. So
  the passwords are opened here and locked again with a key made from the operator's passphrase: scrypt
  (n 32768, r 8, p 1) and AES-256-GCM, both from the `cryptography` package. With no passphrase they are
  left out, and missing_words() says what will have to be typed in again. A wrong passphrase is told from
  a damaged file by a check value made from the same key and by the file's hash in the manifest.
  NOTHING ELSE IN THE ARCHIVE IS ENCRYPTED: the log, the settings and the mail are readable by anyone
  who has the file. (The keystore of secured messaging is locked by its own passphrase, as always.)

Restoring
  restore() never touches the data in use: it checks every file against the manifest and puts them in
  `restore-pending` inside the data folder, the passwords already locked for THIS Windows login (they
  are never written to disk unlocked). apply_pending() then moves what the data folder holds into
  `before-restore-<date-time>` (never deleted), moves the staged files into place, and if anything
  cannot be moved (a second copy of the program has a file open) puts everything back as it was.
  Downloads stay where they are, and so do recordings and pictures when the backup holds none.
  A backup made on ANOTHER computer has three settings changed while it is staged, because COM port
  numbers differ between computers and opening the wrong port can key a transmitter: no radio is
  connected by itself at the first start, a rotator on a serial port is set to "none", and a clock
  that follows a GPS receiver on a serial port goes back to the computer's clock. The notes say so.
  "Another computer" is told by a salted hash of the computer's name; the name itself is not stored.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import __version__, config, logsync, secretstore

FORMAT = 1                               # of the archive; a higher number is from a newer program
APP = "Hertzmes"
MANIFEST = "manifest.json"
LOCKED = "secrets.locked"
DATA = "data/"
STAGING = "restore-pending"              # inside the data folder: a restore waiting for the next start
READY = "ready.json"                     # written last into STAGING: without it nothing is applied
ASIDE = "before-restore-"                # ... what the data folder held before a restore
LAST = "last_restore.json"               # what the last restore did (for the window)
SECRETS = "secrets.json"
MIN_PASSPHRASE = 8
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
_AAD = b"Hertzmes/backup/secrets/v1"
_CHECK = b"Hertzmes/backup/check/v1"

# name in the data folder -> what it is, in the operator's words
DOWNLOADS = {"sigid": "the signal database (SIGNALS page)", "terrain": "terrain downloads",
             "streets": "street map downloads", "lotw_users.csv": "LoTW's list of users",
             "updates": "a fetched installer of a newer version"}
MEDIA = {"recordings": "recordings", "clips": "clips kept on the SCAN page", "pictures": "pictures received"}


class BackupError(Exception):
    """Something the operator has to be told (the words are for them)."""


class WrongPassphrase(BackupError):
    pass


class Damaged(BackupError):
    pass


class TooNew(BackupError):
    pass


class NeedPassphrase(BackupError):
    pass


@dataclass
class Made:
    path: Path
    manifest: dict
    size: int = 0


@dataclass
class Info:
    """What a backup file holds."""
    path: Path
    manifest: dict

    @property
    def has_secrets(self) -> bool:
        return bool((self.manifest.get("secrets") or {}).get("included"))

    @property
    def secret_names(self) -> list:
        return list((self.manifest.get("secrets") or {}).get("names") or [])

    @property
    def same_computer(self) -> bool:
        return same_computer(self.manifest)


@dataclass
class Applied:
    ok: bool
    aside: Path | None = None            # where the data that was here went
    made: float = 0.0                    # when the backup was made
    notes: list = field(default_factory=list)
    problem: str = ""
    other_computer: bool = False         # the backup came from another computer: connect nothing by itself

    @property
    def text(self) -> str:
        """One message for the operator after the start."""
        if not self.ok:
            return f"The backup was NOT restored: {self.problem} Nothing was changed. It will be tried again at " \
                   "the next start; RESTORE in SETUP can also cancel it."
        day = time.strftime("%d %b %Y", time.gmtime(self.made)) if self.made else "the backup"
        return (f"Restored from the backup of {day}. What this computer held before is kept in the folder "
                f"{self.aside.name if self.aside else ''} in the data folder. " + " ".join(self.notes)).strip()


# ---- small helpers ------------------------------------------------------------------------------------------
def _home(home=None) -> Path:
    return Path(home) if home is not None else config.data_dir()


def version_tuple(text: str) -> tuple:
    parts = []
    for p in str(text or "0").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _computer_mark(salt: str) -> str:
    return hashlib.sha256((salt + "|" + platform.node().lower()).encode("utf-8")).hexdigest()[:20]


def same_computer(manifest: dict) -> bool:
    """Was this backup made on this computer? (A salted hash of the computer's name is compared.)"""
    c = manifest.get("computer") or {}
    return bool(c.get("salt")) and c.get("mark") == _computer_mark(str(c["salt"]))


def default_folder() -> Path:
    return Path.home() / "Documents" / APP / "backups"


def default_name(now: float | None = None) -> str:
    return time.strftime("hertzmes-backup-%Y-%m-%d-%H%M.zip", time.gmtime(time.time() if now is None else now))


def _working(name: str) -> bool:
    """Files and folders that are never part of a backup and never moved by a restore."""
    return name == STAGING or name.startswith(ASIDE) or name == LAST


def _skipped_file(name: str) -> bool:
    return name.endswith((".tmp", ".corrupt", ".part", "-journal", "-wal", "-shm"))


def survey(home=None, include_media: bool = False) -> tuple[list, list]:
    """(files to back up as paths relative to the data folder, [(name, what it is, bytes)] left out)."""
    home = _home(home)
    files, left = [], []
    for entry in sorted(home.iterdir(), key=lambda p: p.name.lower()):
        name = entry.name
        if _working(name) or name == SECRETS or (entry.is_file() and _skipped_file(name)):
            continue
        what = DOWNLOADS.get(name) or (None if include_media else MEDIA.get(name))
        if what:
            left.append((name, what, _size(entry)))
        elif entry.is_dir():
            files += [p.relative_to(home) for p in sorted(entry.rglob("*"))
                      if p.is_file() and not _skipped_file(p.name)]
        elif entry.is_file():
            files.append(entry.relative_to(home))
    return files, left


def _size(path: Path) -> int:
    try:
        if path.is_file():
            return path.stat().st_size
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    except OSError:
        return 0


def size_text(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{max(1, n // 1000)} kB"


def _json(path: Path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def counts(home=None) -> dict:
    """How much of each kind of thing the data folder holds (what cannot be counted is left out)."""
    home = _home(home)
    out: dict[str, int] = {}
    log = home / "log.db"
    if log.is_file():
        try:
            db = sqlite3.connect(log.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                out["contacts"] = db.execute("SELECT COUNT(*) FROM qso").fetchone()[0]
            finally:
                db.close()
        except sqlite3.Error:
            pass
    for key, name, pick in (("radios", "presets.json", len), ("nicknames", "nicknames.json", len),
                            ("repeaters", "repeaters.json", len),
                            ("secure_keys", "keystore.json", lambda d: len(d.get("keys") or {})),
                            ("station_keys", "direct/keys.json", len)):
        data = _json(home / name)
        try:
            if data is not None:
                out[key] = int(pick(data))
        except (TypeError, AttributeError):
            pass
    mail = sum(1 for box in ("winlink", "direct") if (home / box).is_dir()
               for p in (home / box).rglob("*.b2f"))
    if mail:
        out["messages"] = mail
    forms = home / "forms" / "My Forms"
    if forms.is_dir():
        out["forms"] = sum(1 for p in forms.glob("*.txt"))
    return {k: v for k, v in out.items() if v or k in ("contacts", "radios")}


_COUNT_WORDS = (("contacts", "contact in the log", "contacts in the log"), ("radios", "radio", "radios"),
                ("nicknames", "nickname", "nicknames"), ("messages", "mail message", "mail messages"),
                ("forms", "form made here", "forms made here"), ("repeaters", "repeater", "repeaters"),
                ("secure_keys", "key for secured messaging", "keys for secured messaging"),
                ("station_keys", "other station's direct-mail key", "other stations' direct-mail keys"))


def counts_text(found: dict) -> str:
    parts = [f"{found[k]:,} {one if found[k] == 1 else many}" for k, one, many in _COUNT_WORDS if k in found]
    return ", ".join(parts) if parts else "nothing yet"


# ---- passwords --------------------------------------------------------------------------------------------
def secret_words(name: str) -> str:
    """A stored password's name in the operator's words."""
    if name.startswith("log."):
        _log, _, rest = name.partition(".")
        key, _, fld = rest.partition(".")
        svc = logsync.SERVICES.get(key)
        if svc is not None:
            caption = next((f.label for f in svc.fields if f.key == fld), fld)
            return f"{svc.name}: {caption.lower()}"
    return {"gateway_mail_password": "mail gateway: the mail account's password",
            "gateway_password": "mail gateway: the station password",
            "direct_private": "direct mail: this station's own key (without it a new key is made, and the "
                              "stations you exchange mail with must FORGET the old one)"}.get(name, name)


def read_secrets(home=None) -> tuple[dict, list]:
    """({name: value} of every password this Windows login can open, [names it cannot])."""
    path = _home(home) / SECRETS
    if not path.is_file():
        return {}, []
    store = secretstore.SecretStore(path)
    good, bad = {}, []
    for name in sorted(getattr(store, "_d", {})):
        value = store.get(name)
        if value:
            good[name] = value
        else:
            bad.append(name)
    return good, bad


def missing_words(names) -> str:
    """What will have to be typed in again when these passwords are not in a backup."""
    return "; ".join(secret_words(n) for n in names)


def _key(passphrase: str, salt: bytes) -> bytes:
    text = unicodedata.normalize("NFC", passphrase).encode("utf-8")
    return Scrypt(salt=salt, length=64, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(text)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def lock(secrets: dict, passphrase: str) -> bytes:
    """The passwords locked with a key made from the passphrase (the bytes of secrets.locked)."""
    salt, nonce = os.urandom(16), os.urandom(12)
    key = _key(passphrase, salt)
    data = AESGCM(key[:32]).encrypt(nonce, json.dumps(secrets, sort_keys=True).encode("utf-8"), _AAD)
    return json.dumps({"v": 1, "kdf": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": _b64(salt),
                       "check": _b64(hashlib.sha256(_CHECK + key[32:]).digest()[:16]),
                       "cipher": "AES-256-GCM", "nonce": _b64(nonce), "data": _b64(data)}).encode("ascii")


def unlock(blob: bytes, passphrase: str) -> dict:
    """The passwords again. WrongPassphrase or Damaged when they cannot be opened."""
    try:
        d = json.loads(blob.decode("ascii"))
        salt, nonce, data, check = (base64.b64decode(d[k], validate=True) for k in ("salt", "nonce", "data", "check"))
        n, r, p = int(d["n"]), int(d["r"]), int(d["p"])
        if d.get("kdf") != "scrypt" or d.get("cipher") != "AES-256-GCM" or not (2 ** 10 <= n <= 2 ** 20) \
                or r > 32 or p > 16 or len(salt) < 8 or len(nonce) != 12:
            raise ValueError
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise Damaged("The passwords in this backup are damaged and cannot be opened.") from None
    text = unicodedata.normalize("NFC", passphrase).encode("utf-8")
    key = Scrypt(salt=salt, length=64, n=n, r=r, p=p).derive(text)
    if hashlib.sha256(_CHECK + key[32:]).digest()[:16] != check:
        raise WrongPassphrase("That is not the passphrase this backup was made with.")
    try:
        out = json.loads(AESGCM(key[:32]).decrypt(nonce, data, _AAD).decode("utf-8"))
    except (InvalidTag, ValueError):
        raise Damaged("The passphrase is right, but the passwords in this backup are damaged.") from None
    if not isinstance(out, dict):
        raise Damaged("The passwords in this backup are damaged.")
    return {str(k): str(v) for k, v in out.items()}


# ---- making a backup ------------------------------------------------------------------------------------------
def _db_copy(src: Path, dst: Path) -> None:
    """A database copied the way SQLite itself does it, so a write going on meanwhile cannot tear it."""
    a = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        b = sqlite3.connect(str(dst))
        try:
            a.backup(b)
        finally:
            b.close()
    finally:
        a.close()


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_passphrase(passphrase: str, again: str | None = None) -> str:
    """"" when the passphrase will do, else what is wrong with it."""
    if again is not None and passphrase != again:
        return "The two passphrases are not the same."
    if passphrase and len(passphrase) < MIN_PASSPHRASE:
        return f"A passphrase needs at least {MIN_PASSPHRASE} characters: it is all that protects your passwords " \
               "in the backup file."
    return ""


def make(dest, passphrase: str = "", include_media: bool = False, home=None, progress=None,
         now: float | None = None) -> Made:
    """Write a backup of the data folder to `dest` (a file; its folder is made). progress(done, total)
    is called with files. With no passphrase the passwords are left out."""
    home, dest = _home(home), Path(dest)
    now = time.time() if now is None else now
    problem = check_passphrase(passphrase)
    if problem:
        raise BackupError(problem)
    files, left = survey(home, include_media)
    secrets, unreadable = read_secrets(home)
    salt = os.urandom(8).hex()
    manifest = {"app": APP, "format": FORMAT, "version": __version__, "made_ts": int(now),
                "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                "computer": {"salt": salt, "mark": _computer_mark(salt)},
                "media": bool(include_media), "counts": counts(home),
                "left_out": [{"name": n, "what": w, "bytes": b} for n, w, b in left], "files": [],
                "not_read": [],                          # files that could not be read while the backup was made
                "secrets": {"included": bool(passphrase and secrets), "names": sorted(secrets),
                            "unreadable": unreadable}}
    part = dest.with_name(dest.name + ".part")
    scratch = dest.with_name(dest.name + ".db-copy")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for n, rel in enumerate(files):
                src = home / rel
                try:
                    if src.suffix.lower() == ".db":
                        _db_copy(src, scratch)
                        src = scratch
                    entry = {"path": rel.as_posix(), "size": src.stat().st_size, "sha256": _sha(src)}
                    z.write(src, DATA + rel.as_posix())
                except FileNotFoundError:
                    continue                             # gone since the folder was looked at (a scratch file)
                except (PermissionError, sqlite3.Error):
                    manifest["not_read"].append(rel.as_posix())      # held by something else: said, not hidden
                    continue
                finally:
                    scratch.unlink(missing_ok=True)
                manifest["files"].append(entry)
                if progress is not None:
                    progress(n + 1, len(files))
            if manifest["secrets"]["included"]:
                blob = lock(secrets, passphrase)
                manifest["secrets"]["sha256"] = hashlib.sha256(blob).hexdigest()
                z.writestr(LOCKED, blob)
            z.writestr(MANIFEST, json.dumps(manifest, indent=1))
        os.replace(part, dest)
    except (OSError, sqlite3.Error, zipfile.BadZipFile) as e:
        part.unlink(missing_ok=True)
        scratch.unlink(missing_ok=True)
        raise BackupError(f"The backup could not be written: {getattr(e, 'strerror', None) or e}.") from None
    return Made(dest, manifest, dest.stat().st_size)


# ---- reading a backup -----------------------------------------------------------------------------------------
def safe_path(text) -> PurePosixPath:
    """A path from inside an archive, if it can only land inside the data folder. Raises Damaged."""
    bad = Damaged("This file is not a backup Hertzmes can trust: it names a file that would land outside the "
                  f"data folder ({str(text)[:60]!r}). Nothing was restored.")
    if not isinstance(text, str) or not text or "\\" in text or ":" in text or "\x00" in text or text.startswith("/"):
        raise bad
    parts = text.split("/")
    if any(p in ("", ".", "..") or p != p.strip() or p.endswith(".") for p in parts):
        raise bad
    if _working(parts[0]) or parts[0].lower() in (SECRETS, STAGING) or parts[0].lower().startswith(ASIDE):
        raise bad
    return PurePosixPath(*parts)


def inspect(path) -> Info:
    """What a backup holds, after checking that it is one, that it is whole enough to read, that it is
    not from a newer Hertzmes and that every file in it would land inside the data folder."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if MANIFEST not in names:
                raise BackupError("This is not a Hertzmes backup (it has no list of contents).")
            try:
                manifest = json.loads(z.read(MANIFEST).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise Damaged("This backup is damaged: its list of contents cannot be read.") from None
    except FileNotFoundError:
        raise BackupError("That file is not there any more.") from None
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError):
        raise Damaged("This file is damaged, or it is not a Hertzmes backup: it cannot be opened.") from None
    if not isinstance(manifest, dict) or manifest.get("app") != APP or not isinstance(manifest.get("files"), list):
        raise BackupError("This is not a Hertzmes backup.")
    try:
        newer = int(manifest.get("format") or 0) > FORMAT \
            or version_tuple(manifest.get("version")) > version_tuple(__version__)
    except (TypeError, ValueError):
        raise Damaged("This backup is damaged: its list of contents cannot be read.") from None
    if newer:
        raise TooNew(f"This backup was made by Hertzmes {manifest.get('version')}, which is newer than the "
                     f"Hertzmes on this computer ({__version__}). Update Hertzmes here first, then restore.")
    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            raise Damaged("This backup is damaged: its list of contents cannot be read.")
        rel = safe_path(entry.get("path"))
        if DATA + rel.as_posix() not in names:
            raise Damaged(f"This backup is damaged: {rel.as_posix()} is missing from it.")
    for name in names:
        if name.endswith("/"):
            continue                                     # a folder's own entry (another zip program adds them)
        if name.startswith(DATA):
            safe_path(name[len(DATA):])
        elif name not in (MANIFEST, LOCKED):
            raise Damaged("This file is not a backup Hertzmes can trust: it holds something that does not "
                          f"belong in one ({name[:60]!r}). Nothing was restored.")
    if (manifest.get("secrets") or {}).get("included") and LOCKED not in names:
        raise Damaged("This backup is damaged: the passwords it should hold are missing.")
    return Info(path, manifest)


def contents(info: Info) -> list[str]:
    """What a backup holds, in lines for the operator."""
    m = info.manifest
    when = time.strftime("%d %b %Y at %H:%M UTC", time.gmtime(int(m.get("made_ts") or 0)))
    lines = [f"Made on {when} by Hertzmes {m.get('version', '?')}, on "
             + ("this computer." if info.same_computer else "another computer."),
             "It holds: " + counts_text(m.get("counts") or {}) + ", and the settings."]
    names = info.secret_names
    if info.has_secrets:
        lines.append(f"Passwords: {len(names)}, locked with the passphrase ({missing_words(names)}).")
    elif names:
        lines.append("NO PASSWORDS are in it (it was made without a passphrase). After the restore these have to "
                     "be typed in again: " + missing_words(names) + ".")
    else:
        lines.append("No passwords: none were stored when it was made.")
    lines.append("Recordings and pictures are in it." if m.get("media")
                 else "Recordings and pictures are not in it: those on this computer stay as they are.")
    return lines


def _wipe(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _adjust_for_this_computer(staged: Path) -> list[str]:
    """Settings that would open a serial port by its number at the next start, made safe (see the top)."""
    path = staged / "settings.json"
    d = _json(path)
    if not isinstance(d, dict):
        return []
    notes = []
    if d.get("last_preset"):
        d["last_preset"] = ""
        notes.append("No radio is connected by itself this time: check each radio's COM port and sound devices "
                     "in SETUP > RADIOS, then connect on the RIG page.")
    rotor = d.get("rotor")
    if isinstance(rotor, dict) and (rotor.get("type") == "gs232" or (
            rotor.get("type") == "openrotator" and rotor.get("or_link", "usb") in ("usb", "bt"))):
        d["rotor"] = dict(rotor, type="none")
        notes.append("The rotator is set to none: choose its type and port again in SETUP > ROTATOR.")
    if d.get("time_source") == "gps":
        d["time_source"] = "system"
        notes.append("The clock follows the computer, not the GPS receiver: choose its port again in SETUP > TIME.")
    if notes:
        config.save_json(path, d)
    return notes


def restore(path, passphrase: str = "", home=None, without_passwords: bool = False, progress=None) -> Info:
    """Check a backup and stage it for the next start. Nothing in use is changed. Raises BackupError
    (WrongPassphrase, Damaged, TooNew, NeedPassphrase) with nothing staged."""
    home = _home(home)
    info = inspect(path)
    m = info.manifest
    secrets = None
    staging = home / STAGING
    _wipe(staging)                                       # an earlier restore that was never applied
    try:
        with zipfile.ZipFile(info.path) as z:
            if info.has_secrets and not without_passwords:
                if not passphrase:
                    raise NeedPassphrase("This backup holds passwords locked with a passphrase: type it, or choose "
                                         "to restore without the passwords.")
                blob = z.read(LOCKED)
                want = (m.get("secrets") or {}).get("sha256")
                if want and hashlib.sha256(blob).hexdigest() != want:
                    raise Damaged("This backup is damaged: the passwords in it have been changed since it was made.")
                secrets = unlock(blob, passphrase)
            data = staging / "data"
            data.mkdir(parents=True)
            base = data.resolve()
            total = len(m["files"])
            for n, entry in enumerate(m["files"]):
                rel = safe_path(entry["path"])
                target = (data / Path(*rel.parts)).resolve()
                if base != target and base not in target.parents:
                    raise Damaged("This file is not a backup Hertzmes can trust. Nothing was restored.")
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                with z.open(DATA + rel.as_posix()) as src, open(target, "wb") as dst:
                    for block in iter(lambda: src.read(1 << 20), b""):
                        h.update(block)
                        dst.write(block)
                if h.hexdigest() != entry.get("sha256"):
                    raise Damaged(f"This backup is damaged: {rel.as_posix()} is not as it was when the backup was "
                                  "made. Nothing was restored.")
                if progress is not None:
                    progress(n + 1, total)
        if secrets:
            store = secretstore.SecretStore(data / SECRETS)      # locked for this Windows login as they land
            for name, value in secrets.items():
                store.set(name, value)
        other = not info.same_computer
        notes = _adjust_for_this_computer(data) if other else []
        if info.secret_names and secrets is None:
            notes.append("Passwords were not restored; type these in again: " + missing_words(info.secret_names) + ".")
        config.save_json(staging / READY, {"manifest": {k: v for k, v in m.items() if k != "files"},
                                           "staged_ts": int(time.time()), "notes": notes, "other_computer": other,
                                           "passwords": bool(secrets), "from": info.path.name})
    except BackupError:
        _wipe(staging)
        raise
    except (zipfile.BadZipFile, EOFError, RuntimeError, KeyError, NotImplementedError):
        _wipe(staging)
        raise Damaged("This backup is damaged: a file in it cannot be read. Nothing was restored.") from None
    except OSError as e:
        _wipe(staging)
        raise BackupError(f"The backup could not be unpacked: {e.strerror or e}. Nothing was restored.") from None
    return info


def pending(home=None) -> dict | None:
    """The restore that is waiting for the next start (what ready.json holds), or None."""
    d = _json(_home(home) / STAGING / READY)
    return d if isinstance(d, dict) else None


def cancel_pending(home=None) -> bool:
    """Forget a restore that is waiting. True if there was one."""
    staging = _home(home) / STAGING
    there = staging.exists()
    _wipe(staging)
    return there


def last_restore(home=None) -> dict | None:
    d = _json(_home(home) / LAST)
    return d if isinstance(d, dict) else None


def _stays(name: str, has_media: bool) -> bool:
    """Is this left where it is by a restore? Downloads always; recordings and pictures when the backup has none."""
    return _working(name) or name in DOWNLOADS or (name in MEDIA and not has_media)


def apply_pending(home=None, now: float | None = None) -> Applied | None:
    """Put a staged restore in place. Call this first thing at a start, BEFORE the settings, the log or
    anything else in the data folder is opened. None when nothing is waiting (the usual case); otherwise
    what was done, or (ok False) why it could not be done, with everything left as it was."""
    home = _home(home)
    staging = home / STAGING
    ready = pending(home)
    data = staging / "data"
    if ready is None or not data.is_dir():
        return None
    now = time.time() if now is None else now
    m = ready.get("manifest") or {}
    aside = home / (ASIDE + time.strftime("%Y%m%d-%H%M%S", time.gmtime(now)))
    n = 1
    while aside.exists():
        n += 1
        aside = home / (ASIDE + time.strftime("%Y%m%d-%H%M%S", time.gmtime(now)) + f"-{n}")
    moved, placed = [], []
    try:
        aside.mkdir()
        incoming = {p.name for p in data.iterdir()}
        for entry in sorted(home.iterdir()):
            if _working(entry.name) or (entry.name not in incoming and _stays(entry.name, bool(m.get("media")))):
                continue
            os.replace(entry, aside / entry.name)
            moved.append(entry.name)
        for entry in sorted(data.iterdir()):
            os.replace(entry, home / entry.name)
            placed.append(entry.name)
    except OSError as e:
        # put everything back exactly as it was; the restore stays staged for another try
        for name in reversed(placed):
            try:
                os.replace(home / name, data / name)
            except OSError:
                pass
        for name in reversed(moved):
            try:
                os.replace(aside / name, home / name)
            except OSError:
                pass
        try:
            aside.rmdir()
        except OSError:
            pass
        return Applied(False, problem=f"a file in the data folder could not be moved ({e.strerror or e}; is another "
                                      "copy of Hertzmes running?).", made=float(m.get("made_ts") or 0))
    notes = [str(x) for x in ready.get("notes") or []]
    done = Applied(True, aside, float(m.get("made_ts") or 0), notes, other_computer=bool(ready.get("other_computer")))
    try:
        config.save_json(home / LAST, {"applied_ts": int(now), "made_ts": int(done.made), "aside": aside.name,
                                       "version": m.get("version"), "notes": notes, "from": ready.get("from")})
    except OSError:
        pass
    _wipe(staging)
    return done


def replaced_words(home=None) -> str:
    """What a restore would set aside: what this computer's data folder holds now."""
    return counts_text(counts(home))
