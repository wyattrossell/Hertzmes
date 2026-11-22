"""Storage for passwords and API keys.

On Windows each value is encrypted with DPAPI (CryptProtectData), which ties it
to the logged-in Windows account: the file is useless if copied to another
account or machine. Elsewhere there is no equivalent in the standard library, so
values are only obscured and `SECURE` is False.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

from . import config

SECURE = sys.platform == "win32"

if SECURE:
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(data: bytes) -> "_Blob":
        buf = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    def _crypt(func, data: bytes) -> bytes:
        src, dst = _blob(data), _Blob()
        if not func(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
            raise OSError("Windows could not protect/unprotect the value")
        try:
            return ctypes.string_at(dst.pbData, dst.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(dst.pbData)

    def _protect(data: bytes) -> bytes:
        return _crypt(ctypes.windll.crypt32.CryptProtectData, data)

    def _unprotect(data: bytes) -> bytes:
        return _crypt(ctypes.windll.crypt32.CryptUnprotectData, data)
else:
    def _protect(data: bytes) -> bytes:
        return data[::-1]

    def _unprotect(data: bytes) -> bytes:
        return data[::-1]


class SecretStore:
    def __init__(self, path: Path | None = None):
        self.path = path or config.data_dir() / "secrets.json"
        self._d: dict[str, str] = config.load_json(self.path, {})

    def get(self, name: str) -> str:
        raw = self._d.get(name)
        if not raw:
            return ""
        try:
            return _unprotect(base64.b64decode(raw)).decode("utf-8")
        except (OSError, ValueError):
            return ""                    # written by another account, or damaged

    def set(self, name: str, value: str) -> None:
        if value:
            self._d[name] = base64.b64encode(_protect(value.encode("utf-8"))).decode("ascii")
        else:
            self._d.pop(name, None)
        config.save_json(self.path, self._d)
