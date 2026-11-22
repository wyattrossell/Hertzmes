import pytest

from hertzmes.ui.pages_msg import safe_name


@pytest.mark.parametrize("name,expected", [
    ("report.txt", "report.txt"),
    ("..\\..\\evil.exe", "evil.exe"),
    ("../../etc/passwd", "passwd"),
    ("C:\\Windows\\x.dll", "x.dll"),
    ("a.txt:stream", "a.txt_stream"),
    ("..", "file"),
    ("   ", "file"),
    (".hidden", "hidden"),
    ("x" * 200, "x" * 80),
])
def test_safe_name(name, expected):
    """Attachment names and message IDs come from the remote station."""
    out = safe_name(name)
    assert out == expected
    assert "/" not in out and "\\" not in out and ":" not in out and out not in ("", ".", "..")
