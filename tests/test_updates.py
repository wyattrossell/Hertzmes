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

    def do_GET(self):
        _Git.seen.append(dict(self.headers))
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


def test_the_program_tells_the_operator_once(git, tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path))
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    from hertzmes.ui.context import Ctx
    ctx = Ctx()
    try:
        said = []
        ctx.notify.connect(lambda text, kind: said.append((text, kind)))
        ctx.settings.set("update_url", git)
        _Git.answer = (200, {"tag_name": "v9.1.0", "html_url": "https://github.com/wyattrossell/Hertzmes/releases"})
        assert ctx.check_updates() is True
        end = time.time() + 5
        while time.time() < end and not said:
            app.processEvents()
            time.sleep(0.02)
        assert said and "9.1.0" in said[0][0] and said[0][1] == "info"
        assert ctx.check_updates() is False                    # not again today
        ctx.settings.set("update_checked_ts", 0)
        ctx.settings.set("update_check", False)
        assert ctx.check_updates() is False                    # switched off
    finally:
        ctx.shutdown()
