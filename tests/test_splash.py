"""The start-up picture and the program's icon (hertzmes/ui/splash.py, hertzmes/art/)."""
import os
import struct
import subprocess
import sys
from pathlib import Path

from PySide6.QtGui import QImage

from hertzmes.ui import splash

ROOT = Path(__file__).resolve().parent.parent
app = None          # (no Qt application is made here: the other tests share a QCoreApplication, and windows
                    # and pixmaps need a QApplication, so the part with a window runs as a program of its own)


def test_the_pictures_take_turns():
    seen, i = [], 0
    for _ in range(50):
        now, i = splash.pick(i, 24)
        seen.append(now)
    assert seen[:24] == list(range(24)) and seen[24:48] == list(range(24))      # all of them, then round again
    assert splash.pick(None, 24) == (0, 1) and splash.pick("x", 24) == (0, 1)   # a spoiled setting starts over
    assert splash.pick(30, 24) == (6, 7)                                        # fewer pictures than before
    assert splash.pick(5, 0) == (-1, 0)                                         # none at all: nothing shown


def test_twenty_four_pictures_and_the_icon_are_there():
    files = splash.pictures()
    assert len(files) == 24
    for f in files:
        im = QImage(str(f))
        assert not im.isNull() and im.width() == im.height() and im.width() >= 240, f.name
    big = QImage(str(splash.art_dir() / "icon.png"))
    assert (big.width(), big.height()) == (512, 512) and big.hasAlphaChannel()
    assert big.pixelColor(2, 2).alpha() == 0 and big.pixelColor(256, 256).alpha() == 255     # rounded, clear corners


def test_the_windows_icon_file_holds_every_size():
    data = (splash.art_dir() / "hertzmes.ico").read_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1) and count == 9
    sizes = []
    for k in range(count):
        w, h, _, _, planes, bits, size, offset = struct.unpack("<BBBBHHII", data[6 + 16 * k:22 + 16 * k])
        im = QImage.fromData(data[offset:offset + size])
        assert not im.isNull() and im.width() == im.height() == (w or 256) and bits == 32
        sizes.append(im.width())
    assert sizes == [16, 20, 24, 32, 40, 48, 64, 128, 256]


WINDOWED = """
from PySide6.QtWidgets import QApplication
app = QApplication([])
from hertzmes.ui import splash
assert not splash.icon().isNull()
card = splash.compose(splash.pictures()[0])
assert (card.width(), card.height()) == (splash.WIDTH, splash.HEIGHT)
assert card.width() <= 853 and card.height() <= 533                         # fits the small screen
shown, nxt = splash.show({"splash_next": 23})
assert shown is not None and shown.isVisible() and shown.path.name == "splash_24.jpg" and nxt == 0
shown.close()
off, nxt = splash.show({"splash": False, "splash_next": 4})
assert off is None and nxt == 5                                             # still takes its turn
first, nxt = splash.show({})
assert first.path.name == "splash_01.jpg" and nxt == 1
first.finish_when_ready(None, least_s=0.2)
import time
end = time.monotonic() + 3
while first.isVisible() and time.monotonic() < end:
    app.processEvents()
    time.sleep(0.01)
assert not first.isVisible()                                                # it goes by itself
print("WINDOWED OK")
"""


def test_shown_switched_off_and_closed():
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT))
    done = subprocess.run([sys.executable, "-c", WINDOWED], env=env, cwd=str(ROOT), capture_output=True,
                          text=True, timeout=60)
    assert "WINDOWED OK" in done.stdout, done.stdout + done.stderr
