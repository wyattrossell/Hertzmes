"""Message protection: AES-256-GCM encryption, HMAC authentication, key storage.

Two services:

* ENCRYPT - hides the message. Output is "FDX" + Base32, which survives
  upper-case-only digital modes. Overhead is 31 bytes per message.
* AUTH    - message stays readable; a short tag proves who sent it and that it
  was not altered. Because the meaning is not obscured this is usable where
  encryption is not permitted.

Both embed a UTC timestamp so replayed traffic can be recognised.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import struct
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import config, timesync

ENC_PREFIX = "FDX"
AUTH_PREFIX = "FDA"
_VERSION = 0x10
_FLAG_DEFLATE = 0x01
REPLAY_WINDOW_S = 15 * 60


class SecureError(Exception):
    pass


@dataclass
class Opened:
    text: str
    timestamp: int
    key_name: str

    @property
    def age_s(self) -> float:
        return timesync.now() - self.timestamp

    @property
    def stale(self) -> bool:
        """True when the timestamp is outside the replay window (old, or clock skew)."""
        return abs(self.age_s) > REPLAY_WINDOW_S


# The labels below carry the program's first name, FieldDeck, and must stay exactly as they
# are: they are mixed into every derived key, key number, fingerprint and signature, and into
# the keystore check. Changing them would make existing keystores unopenable and stations on
# an older copy unable to read or verify anything sent by a newer one.
_LABEL = b"FieldDeck"


def _scrypt(secret: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(secret.encode("utf-8"))


def generate_key() -> bytes:
    return os.urandom(32)


def derive_key(passphrase: str, net: str) -> bytes:
    """Shared key from a passphrase. Every station entering the same net name and
    passphrase gets the same key, so it can be agreed by voice or on paper."""
    if len(passphrase) < 8:
        raise SecureError("passphrase must be at least 8 characters")
    return _scrypt(passphrase, _LABEL + b"/psk/v1/" + net.strip().upper().encode("utf-8"))


def key_id(key: bytes) -> bytes:
    return hashlib.sha256(_LABEL + b"/id" + key).digest()[:2]


def fingerprint(key: bytes) -> str:
    """Short value two operators can read to each other to confirm they hold the same key."""
    return hashlib.sha256(_LABEL + b"/fp" + key).hexdigest()[:8].upper()


def b32(data: bytes) -> str:
    return base64.b32encode(data).decode("ascii").rstrip("=")


def unb32(text: str) -> bytes:
    try:
        return base64.b32decode(text + "=" * (-len(text) % 8))
    except ValueError:
        raise SecureError("damaged message (not valid Base32)") from None


def key_to_text(key: bytes) -> str:
    s = b32(key)
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


def key_from_text(text: str) -> bytes:
    key = unb32("".join(text.upper().split()))
    if len(key) != 32:
        raise SecureError("a key is 52 Base32 characters")
    return key


# ---- encryption ------------------------------------------------------------
def encrypt(key: bytes, text: str, now: float | None = None) -> str:
    raw = text.encode("utf-8")
    packed = zlib.compress(raw, 9)
    flags = 0
    if len(packed) < len(raw):
        raw, flags = packed, _FLAG_DEFLATE
    header = bytes([_VERSION | flags]) + key_id(key)
    nonce = os.urandom(12)
    stamp = struct.pack(">I", int(timesync.now() if now is None else now))
    return ENC_PREFIX + b32(header + nonce + AESGCM(key).encrypt(nonce, stamp + raw, header))


def decrypt(keys: dict[str, bytes], armored: str) -> Opened:
    s = "".join(armored.upper().split())
    m = re.search(ENC_PREFIX + r"([A-Z2-7]{50,})", s)
    if not m:
        raise SecureError("no encrypted block found (it starts with FDX)")
    blob = unb32(m.group(1))
    header, nonce, ct = blob[:3], blob[3:15], blob[15:]
    if header[0] & 0xF0 != _VERSION:
        raise SecureError("unsupported message version")
    candidates = [(n, k) for n, k in keys.items() if key_id(k) == header[1:3]]
    if not candidates:
        raise SecureError("no loaded key matches this message")
    for name, key in candidates:
        try:
            pt = AESGCM(key).decrypt(nonce, ct, header)
        except InvalidTag:
            continue
        body = pt[4:]
        if header[0] & _FLAG_DEFLATE:
            body = zlib.decompress(body)
        return Opened(body.decode("utf-8", "replace"), struct.unpack(">I", pt[:4])[0], name)
    raise SecureError("message failed authentication (corrupted in transit or wrong key)")


# ---- authentication (clear text + tag) ---------------------------------------
def _normalise(text: str) -> bytes:
    return " ".join(text.upper().split()).encode("utf-8")


def _tag(key: bytes, stamp: bytes, text: str) -> bytes:
    auth_key = hmac.new(key, _LABEL + b"/auth", hashlib.sha256).digest()
    return hmac.new(auth_key, stamp + _normalise(text), hashlib.sha256).digest()[:8]


def sign(key: bytes, text: str, now: float | None = None) -> str:
    stamp = struct.pack(">I", int(timesync.now() if now is None else now))
    return f"{text.strip()} {AUTH_PREFIX}{b32(stamp + _tag(key, stamp, text))}"


def verify(keys: dict[str, bytes], signed: str) -> Opened:
    m = re.search(r"^(.*?)\s+" + AUTH_PREFIX + r"([A-Za-z2-7]{20})\s*$", signed.strip(), re.S)
    if not m:
        raise SecureError("no authentication tag found (it ends with FDA...)")
    text = m.group(1)
    blob = unb32(m.group(2).upper())
    stamp, tag = blob[:4], blob[4:]
    for name, key in keys.items():
        if hmac.compare_digest(tag, _tag(key, stamp, text)):
            return Opened(text, struct.unpack(">I", stamp)[0], name)
    raise SecureError("AUTH FAILED - message altered, or signed with a key you do not hold")


# ---- received traffic -----------------------------------------------------------
@dataclass
class Finding:
    kind: str                 # "decrypted" | "authentic" | "failed" | "locked"
    text: str
    opened: Opened | None = None


def inspect_line(keys: dict[str, bytes], line: str) -> Finding | None:
    """Look for protected traffic in one received line of text."""
    packed = "".join(line.upper().split())
    if re.search(ENC_PREFIX + r"[A-Z2-7]{50,}", packed):
        if not keys:
            return Finding("locked", "encrypted message received - unlock the keystore "
                                     "on the SECURE page to read it")
        try:
            o = decrypt(keys, line)
        except SecureError as e:
            return Finding("failed", str(e))
        return Finding("decrypted", o.text, o)
    if re.search(r"\s" + AUTH_PREFIX + r"[A-Za-z2-7]{20}\s*$", line):
        if not keys:
            return Finding("locked", "signed message received - unlock the keystore "
                                     "on the SECURE page to check it")
        try:
            o = verify(keys, line)
        except SecureError as e:
            return Finding("failed", str(e))
        return Finding("authentic", o.text, o)
    return None


# ---- key storage ---------------------------------------------------------------
class KeyStore:
    """Keys on disk, each wrapped with a master key derived from the operator's passphrase."""

    _CHECK = _LABEL + b" keystore"

    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "keystore.json"
        self._master: bytes | None = None
        self.keys: dict[str, bytes] = {}

    @property
    def exists(self) -> bool:
        return self.path.exists()

    @property
    def unlocked(self) -> bool:
        return self._master is not None

    def _wrap(self, data: bytes) -> str:
        nonce = os.urandom(12)
        return base64.b64encode(nonce + AESGCM(self._master).encrypt(nonce, data, None)).decode()

    def _unwrap(self, text: str, master: bytes) -> bytes:
        blob = base64.b64decode(text)
        return AESGCM(master).decrypt(blob[:12], blob[12:], None)

    def create(self, passphrase: str) -> None:
        if self.exists:
            raise SecureError("a keystore already exists")
        if len(passphrase) < 8:
            raise SecureError("passphrase must be at least 8 characters")
        self._salt = os.urandom(16)
        self._master = _scrypt(passphrase, self._salt)
        self.keys = {}
        self._save()

    def unlock(self, passphrase: str) -> None:
        d = config.load_json(self.path, None)
        if not d:
            raise SecureError("no keystore found")
        salt = base64.b64decode(d["salt"])
        master = _scrypt(passphrase, salt)
        try:
            if self._unwrap(d["check"], master) != self._CHECK:
                raise InvalidTag
            keys = {n: self._unwrap(w, master) for n, w in d.get("keys", {}).items()}
        except InvalidTag:
            raise SecureError("wrong passphrase") from None
        self._salt, self._master, self.keys = salt, master, keys

    def lock(self) -> None:
        self._master = None
        self.keys = {}

    def _save(self) -> None:
        if not self.unlocked:
            raise SecureError("keystore is locked")
        config.save_json(self.path, {
            "v": 1,
            "salt": base64.b64encode(self._salt).decode(),
            "check": self._wrap(self._CHECK),
            "keys": {n: self._wrap(k) for n, k in self.keys.items()},
        })

    def add(self, name: str, key: bytes) -> None:
        name = name.strip().upper()
        if not name:
            raise SecureError("give the key a name")
        if len(key) != 32:
            raise SecureError("key must be 32 bytes")
        if not self.unlocked:
            raise SecureError("keystore is locked")
        self.keys[name] = key
        self._save()

    def remove(self, name: str) -> None:
        if self.keys.pop(name, None) is not None:
            self._save()
