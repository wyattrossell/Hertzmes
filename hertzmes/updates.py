"""Is there a newer Hertzmes? One question to GitHub about the project's public releases.

The request names the repository and this program's version and nothing else: no callsign, no
settings. It is asked at most once a day, from app.main (never from Ctx(), so tests and screen
checks never reach the network), and a computer that is offline simply hears nothing.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import __version__

REPO = "wyattrossell/Hertzmes"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases"
EVERY_S = 20 * 3600              # asked again no sooner than this


class UpdateError(Exception):
    pass


@dataclass
class Release:
    tag: str                     # as published, "v0.2.0"
    url: str                     # its page
    name: str = ""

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
    return Release(str(data["tag_name"]), str(data.get("html_url") or PAGE), str(data.get("name") or ""))


def due(last_ts: float, now: float) -> bool:
    return now - (last_ts or 0) >= EVERY_S


def words(release, current: str = __version__) -> str:
    """What to tell the operator, or "" when this copy is up to date."""
    if release is None or not newer(release.tag, current):
        return ""
    return (f"Hertzmes {release.version} is out (this is {current}). Get it at "
            f"{release.url.replace('https://', '')}")
