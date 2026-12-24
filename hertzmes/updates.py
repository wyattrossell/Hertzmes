"""Is there a newer Hertzmes? One question to GitHub about the project's public releases.

The request names the repository and this program's version and nothing else: no callsign, no
settings. It is asked at every start, from app.main (never from Ctx(), so tests and screen
checks never reach the network), and a computer that is offline simply hears nothing.

When there is a newer release the operator is asked (ui/update_ui.py): install it now, or be
reminded tomorrow or in a week. Installing fetches this system's installer from that release
(`asset_for`, `download`: only from the project's own release address, its size and, when GitHub
gives one, its SHA-256 checked) and starts it; nothing is ever installed without that answer.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__

REPO = "wyattrossell/Hertzmes"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases"
FILES = f"https://github.com/{REPO}/releases/download/"       # the only place an installer is fetched from
EVERY_S = 20 * 3600              # (the old once-a-day rule; `due` is kept for whoever wants it)
SNOOZE = {"tomorrow": 24 * 3600, "week": 7 * 24 * 3600}
BIGGEST = 600 * 1024 * 1024      # an installer is about 200 MB: more than this is not one


class UpdateError(Exception):
    pass


@dataclass
class Asset:
    name: str                    # "Hertzmes-0.2.0-Setup.exe"
    url: str                     # where it is fetched from
    size: int = 0
    sha256: str = ""             # as GitHub states it, when it does


@dataclass
class Release:
    tag: str                     # as published, "v0.2.0"
    url: str                     # its page
    name: str = ""
    assets: list = field(default_factory=list)

    @property
    def version(self) -> str:
        return ".".join(str(n) for n in parse(self.tag) or ()) or self.tag


def parse(text: str):
    """(0, 2, 0) from "v0.2.0", "0.2" or "Hertzmes-0.2.0"; None when there is no number in it."""
    m = re.search(r"\d+(?:\.\d+)*", text or "")
    return tuple(int(p) for p in m.group(0).split(".")) if m else None


def newer(tag: str, current: str = __version__) -> bool:
    a, b = parse(tag), parse(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def latest(url: str = "", timeout: float = 8.0):
    """The newest published release, or None when nothing has been published yet."""
    req = urllib.request.Request(url or API, headers={"User-Agent": f"Hertzmes/{__version__}",
                                                      "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read(200_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise UpdateError(f"GitHub answered {e.code}") from None
    except (OSError, ValueError) as e:
        raise UpdateError(f"GitHub could not be reached ({e})") from None
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise UpdateError("GitHub's answer was not a release")
    assets = []
    for a in data.get("assets") or []:
        if isinstance(a, dict) and a.get("name") and a.get("browser_download_url"):
            digest = str(a.get("digest") or "")
            assets.append(Asset(str(a["name"]), str(a["browser_download_url"]), int(a.get("size") or 0),
                                digest[7:].lower() if digest.startswith("sha256:") else ""))
    return Release(str(data["tag_name"]), str(data.get("html_url") or PAGE), str(data.get("name") or ""), assets)


def due(last_ts: float, now: float) -> bool:
    return now - (last_ts or 0) >= EVERY_S


def words(release, current: str = __version__) -> str:
    """What to tell the operator, or "" when this copy is up to date."""
    if release is None or not newer(release.tag, current):
        return ""
    return (f"Hertzmes {release.version} is out (this is {current}). Get it at "
            f"{release.url.replace('https://', '')}")


# ----------------------------------------------------------------------------- asking, and installing

def wanted(release, skip_until: float, now: float, current: str = __version__) -> bool:
    """Should the operator be asked about this release now? Not while a reminder is put off."""
    return release is not None and newer(release.tag, current) and now >= (skip_until or 0)


def installed() -> bool:
    """True for a copy put in place by one of the installers (it has the start script beside the
    package); False for the project folder run with run.bat."""
    return (Path(__file__).resolve().parent.parent / "hertzmes_start.pyw").exists()


def kind(system: str = "", machine: str = "") -> str:
    """Which installer this computer takes: the end of its file name."""
    system = system or sys.platform
    machine = (machine or platform.machine()).lower()
    if system.startswith("win"):
        return "Setup.exe"
    if system == "darwin":
        return "macos-arm64.tar.gz" if machine in ("arm64", "aarch64") else "macos-x86_64.tar.gz"
    if machine in ("aarch64", "arm64"):
        return "linux-aarch64.tar.gz"
    if machine in ("x86_64", "amd64"):
        return "linux-x86_64.tar.gz"
    # any other processor (32-bit ARM, RISC-V...): a name no release file has, so that a package
    # that cannot run there is never offered
    return f"linux-{machine or 'unknown'}.tar.gz"


def asset_for(release, system: str = "", machine: str = ""):
    """This computer's installer among the release's files, or None when it has none."""
    end = kind(system, machine)
    for a in getattr(release, "assets", None) or []:
        if a.name.startswith("Hertzmes-") and a.name.endswith(end):
            return a
    return None


def download(asset, folder, progress=None, cancelled=lambda: False, trusted: str = "", timeout: float = 30.0) -> Path:
    """Fetch the installer into `folder` and check it. `progress(done, total)` is called as it
    comes. Only from the project's own release address (or `trusted`, a stand-in for tests);
    UpdateError, with nothing left behind, for anything else or anything that does not add up."""
    if not (asset.url.startswith(FILES) or (trusted and asset.url.startswith(trusted))):
        raise UpdateError("the installer is not at the project's own release address: not fetched")
    if not re.fullmatch(r"Hertzmes-[\w.]+-[\w.-]+", asset.name) or asset.size > BIGGEST:
        raise UpdateError("that does not look like a Hertzmes installer: not fetched")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path, part = folder / asset.name, folder / (asset.name + ".part")
    sha, done = hashlib.sha256(), 0
    req = urllib.request.Request(asset.url, headers={"User-Agent": f"Hertzmes/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
            while True:
                if cancelled():
                    raise UpdateError("stopped")
                block = r.read(256 * 1024)
                if not block:
                    break
                done += len(block)
                if done > BIGGEST:
                    raise UpdateError("far more arrived than an installer holds")
                sha.update(block)
                f.write(block)
                if progress:
                    progress(done, asset.size)
        if asset.size and done != asset.size:
            raise UpdateError(f"{done} bytes arrived where {asset.size} were promised")
        if asset.sha256 and sha.hexdigest() != asset.sha256:
            raise UpdateError("the file does not match the checksum GitHub gives for it")
        os.replace(part, path)
    except urllib.error.HTTPError as e:
        raise UpdateError(f"GitHub answered {e.code}") from None
    except (OSError, ValueError) as e:
        raise UpdateError(f"the download failed ({e})") from None
    finally:
        try:
            part.unlink()
        except OSError:
            pass
    return path


def start_installer(path) -> bool:
    """Windows: start the Setup program (it asks before it installs, and wants Hertzmes closed:
    the caller quits). True when it was started. Elsewhere there is nothing to start: the package
    is unpacked and its installer run by the operator, and this returns False."""
    if not sys.platform.startswith("win"):
        return False
    try:
        subprocess.Popen([str(path)], close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) |
                         getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except OSError as e:
        raise UpdateError(f"the installer would not start ({e})") from None
    return True


def next_steps(path) -> str:
    """What to do with a Linux or Mac package once it is fetched."""
    name = Path(path).name
    if "macos" in name:
        return (f"The new version is in {path}. Close Hertzmes, double-click that file to unpack it, and open "
                '"Install Hertzmes.command" inside.')
    return f"The new version is in {path}. Close Hertzmes, unpack it (tar xzf {name}) and run ./install.sh inside."
