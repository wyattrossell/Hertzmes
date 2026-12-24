"""The look for a newer version: against a stand-in for GitHub on this computer, never the real one."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from hertzmes import updates


class _Git(BaseHTTPRequestHandler):
    answer = (200, {"tag_name": "v9.1.0", "html_url": "https://github.com/wyattrossell/Hertzmes/releases/tag/v9.1.0"})
    seen: list = []
    files: dict = {}             # name -> bytes, served under /files/

    def do_GET(self):
        _Git.seen.append(dict(self.headers))
        if self.path.startswith("/files/"):
            body = _Git.files.get(self.path[7:])
            self.send_response(200 if body is not None else 404)
            self.end_headers()
            self.wfile.write(body or b"")
            return
        code, body = _Git.answer
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def git():
    srv = HTTPServer(("127.0.0.1", 0), _Git)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Git.seen = []
    yield f"http://127.0.0.1:{srv.server_address[1]}/latest"
    srv.shutdown()


def test_versions_compare_by_number():
    assert updates.parse("v0.2.0") == (0, 2, 0) and updates.parse("Hertzmes-1.10") == (1, 10)
    assert updates.parse("nightly") is None
    assert updates.newer("v0.2.0", "0.1.0") and updates.newer("0.10.0", "0.9.9") and updates.newer("1.0.1", "1.0")
    assert not updates.newer("v0.1.0", "0.1.0") and not updates.newer("0.1", "0.1.0") and not updates.newer("x", "0.1.0")


def test_a_newer_release_is_named_and_only_the_program_is_named_in_the_question(git):
    _Git.answer = (200, {"tag_name": "v9.1.0", "html_url": "https://github.com/wyattrossell/Hertzmes/releases/tag/v9.1.0"})
    rel = updates.latest(git)
    assert rel.version == "9.1.0"
    text = updates.words(rel, "0.1.0")
    assert "9.1.0" in text and "0.1.0" in text and "github.com/wyattrossell/Hertzmes/releases" in text
    sent = {k.lower(): v for k, v in _Git.seen[0].items()}
    assert sent["user-agent"].startswith("Hertzmes/")
    assert set(sent) <= {"user-agent", "accept", "accept-encoding", "host", "connection"}


def test_same_version_no_release_yet_and_trouble(git):
    _Git.answer = (200, {"tag_name": "v0.1.0"})
    assert updates.words(updates.latest(git), "0.1.0") == ""
    _Git.answer = (404, {"message": "Not Found"})
    assert updates.latest(git) is None and updates.words(None) == ""
    _Git.answer = (500, {})
    with pytest.raises(updates.UpdateError):
        updates.latest(git)
    with pytest.raises(updates.UpdateError):
        updates.latest("http://127.0.0.1:9/nothing", timeout=2)


def test_once_a_day():
    assert updates.due(0, 1_000_000) and not updates.due(1_000_000, 1_000_000 + 3600)
    assert updates.due(1_000_000, 1_000_000 + 21 * 3600)


def _release(git, body=b"pretend installer " * 4000, name="Hertzmes-9.1.0-Setup.exe", digest=None, size=None):
    import hashlib
    base = git.rsplit("/", 1)[0] + "/files/"
    _Git.files = {name: body}
    asset = {"name": name, "browser_download_url": base + name, "size": len(body) if size is None else size,
             "digest": "sha256:" + (digest or hashlib.sha256(body).hexdigest())}
    others = [{"name": f"Hertzmes-9.1.0-{end}", "browser_download_url": base + "x", "size": 1}
              for end in ("windows-x64.zip", "linux-x86_64.tar.gz", "linux-aarch64.tar.gz", "macos-arm64.tar.gz",
                          "macos-x86_64.tar.gz")]
    _Git.answer = (200, {"tag_name": "v9.1.0", "html_url": "https://github.com/wyattrossell/Hertzmes/releases",
                         "assets": [asset] + others})
    return base, body


def test_each_kind_of_computer_gets_its_own_installer(git):
    _release(git)
    rel = updates.latest(git)
    assert len(rel.assets) == 6
    assert updates.asset_for(rel, "win32", "AMD64").name == "Hertzmes-9.1.0-Setup.exe"
    assert updates.asset_for(rel, "linux", "x86_64").name.endswith("linux-x86_64.tar.gz")
    assert updates.asset_for(rel, "linux", "aarch64").name.endswith("linux-aarch64.tar.gz")
    assert updates.asset_for(rel, "linux", "arm64").name.endswith("linux-aarch64.tar.gz")
    assert updates.asset_for(rel, "linux", "armv7l") is None          # nothing that cannot run there is offered
    assert updates.asset_for(rel, "linux", "riscv64") is None
    assert updates.asset_for(rel, "darwin", "arm64").name.endswith("macos-arm64.tar.gz")
    assert updates.asset_for(rel, "darwin", "x86_64").name.endswith("macos-x86_64.tar.gz")
    assert updates.asset_for(updates.Release("v9", "u"), "win32") is None
    assert "install.sh" in updates.next_steps("/tmp/Hertzmes-9.1.0-linux-x86_64.tar.gz")
    assert "Install Hertzmes.command" in updates.next_steps("/tmp/Hertzmes-9.1.0-macos-arm64.tar.gz")


def test_the_installer_is_fetched_checked_and_only_from_the_project(git, tmp_path):
    base, body = _release(git)
    asset = updates.asset_for(updates.latest(git), "win32")
    seen = []
    path = updates.download(asset, tmp_path, lambda done, total: seen.append((done, total)), trusted=base)
    assert path.read_bytes() == body and seen[-1] == (len(body), len(body))
    sent = {k.lower(): v for k, v in _Git.seen[-1].items()}
    assert sent["user-agent"].startswith("Hertzmes/")
    assert set(sent) <= {"user-agent", "accept", "accept-encoding", "host", "connection"}
    with pytest.raises(updates.UpdateError, match="own release address"):       # the stand-in is not GitHub
        updates.download(asset, tmp_path / "a")
    assert not (tmp_path / "a" / asset.name).exists()
    elsewhere = updates.Asset(asset.name, "https://github.com/someone/else/releases/download/v9/" + asset.name)
    with pytest.raises(updates.UpdateError, match="own release address"):
        updates.download(elsewhere, tmp_path / "a")
    odd = updates.Asset("..\\evil.exe", asset.url, asset.size)
    with pytest.raises(updates.UpdateError, match="does not look like"):
        updates.download(odd, tmp_path / "a", trusted=base)

    _release(git, digest="0" * 64)                                               # not the file GitHub described
    with pytest.raises(updates.UpdateError, match="checksum"):
        updates.download(updates.asset_for(updates.latest(git), "win32"), tmp_path / "b", trusted=base)
    assert list((tmp_path / "b").iterdir()) == []
    _release(git, size=12)
    with pytest.raises(updates.UpdateError, match="promised"):
        updates.download(updates.asset_for(updates.latest(git), "win32"), tmp_path / "c", trusted=base)
    assert list((tmp_path / "c").iterdir()) == []
    _release(git)
    with pytest.raises(updates.UpdateError, match="stopped"):
        updates.download(updates.asset_for(updates.latest(git), "win32"), tmp_path / "d", trusted=base,
                         cancelled=lambda: True)
    assert list((tmp_path / "d").iterdir()) == []


def test_a_reminder_put_off_is_not_given_early():
    rel = updates.Release("v9.1.0", "u")
    assert updates.wanted(rel, 0, 1000, "0.1.0") and not updates.wanted(rel, 2000, 1000, "0.1.0")
    assert updates.wanted(rel, 2000, 2000, "0.1.0")
    assert not updates.wanted(updates.Release("v0.1.0", "u"), 0, 1000, "0.1.0") and not updates.wanted(None, 0, 1)
    assert updates.SNOOZE["tomorrow"] == 86400 and updates.SNOOZE["week"] == 7 * 86400


def test_the_program_asks_at_every_start_unless_put_off(git, tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path))
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    from hertzmes.ui.context import Ctx
    ctx = Ctx()

    def spin(seconds, until=lambda: False):
        end = time.time() + seconds
        while time.time() < end and not until():
            app.processEvents()
            time.sleep(0.02)

    try:
        found, said = [], []
        ctx.updateFound.connect(found.append)
        ctx.notify.connect(lambda text, kind: said.append((text, kind)))
        ctx.settings.set("update_url", git)
        _release(git)
        assert ctx.check_updates() is True
        spin(5, lambda: found)
        assert found and found[0].version == "9.1.0" and len(found[0].assets) == 6
        assert ctx.check_updates() is True                     # and again at the next start
        spin(5, lambda: len(found) == 2)
        assert len(found) == 2
        ctx.settings.set("update_snooze_until", int(time.time()) + 3600)      # REMIND ME TOMORROW
        assert ctx.check_updates() is True
        spin(1.0)
        assert len(found) == 2 and not said                    # looked, and kept quiet
        assert ctx.check_updates(force=True) is True           # asked for by hand: the reminder does not hide it
        spin(5, lambda: len(found) == 3)
        assert len(found) == 3
        ctx.settings.set("update_snooze_until", 0)
        ctx.settings.set("update_check", False)
        assert ctx.check_updates() is False                    # switched off
    finally:
        ctx.shutdown()
