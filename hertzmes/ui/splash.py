"""The picture shown while the program starts, and the program's icon.

There are twenty-four pictures (hertzmes/art/splash_01.jpg to splash_24.jpg, cut from the operator's
artwork by devtools/make_art.py). Each start shows the next one in turn; setting `splash_next` remembers
which. Setting `splash` (on) switches it off. A tap or a key closes it early."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QSplashScreen

from .. import __version__

MIN_SHOWN_S = 2.0                # the least time it stays up, however quickly the program starts
PICTURE = 400                    # the picture's side on screen (the files are about 290: that is all the artwork has)
WIDTH, HEIGHT = 440, 486         # fits a 853 x 533 screen with room to spare
BACK, EDGE, INK, DIM = "#101a2b", "#c9a24a", "#f2f2f2", "#9fb0c8"


def art_dir() -> Path:
    """Where the pictures are: inside a packaged program, or beside this package."""
    packed = getattr(sys, "_MEIPASS", "")
    if packed and (Path(packed) / "hertzmes" / "art").is_dir():
        return Path(packed) / "hertzmes" / "art"
    return Path(__file__).resolve().parent.parent / "art"


def pictures() -> list:
    return sorted(art_dir().glob("splash_*.jpg"))


def pick(index, count: int) -> tuple:
    """(which picture to show now, what to remember for the next start)."""
    if count <= 0:
        return -1, 0
    try:
        i = int(index) % count
    except (TypeError, ValueError):
        i = 0
    return i, (i + 1) % count


def icon() -> QIcon:
    """The program's icon: the helmet alone at small sizes, the whole emblem at large ones."""
    out = QIcon()
    for name in ("icon_48.png", "icon.png"):
        path = art_dir() / name
        if path.is_file():
            out.addFile(str(path))
    return out


def set_app_icon(app: QApplication) -> None:
    app.setWindowIcon(icon())
    if sys.platform == "win32":          # or the task bar shows Python's icon and groups us with other Python programs
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Hertzmes.HamRadio")
        except Exception:
            pass


def compose(path: Path, note: str = "") -> QPixmap:
    """The picture on a dark card with the program's name and version under it."""
    card = QPixmap(WIDTH, HEIGHT)
    card.fill(QColor(BACK))
    p = QPainter(card)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    left, top = (WIDTH - PICTURE) // 2, 20
    art = QPixmap(str(path))
    if not art.isNull():
        p.drawPixmap(left, top, art.scaled(PICTURE, PICTURE, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    p.setPen(QColor(EDGE))
    p.drawRect(left - 1, top - 1, PICTURE + 1, PICTURE + 1)
    p.drawRect(0, 0, WIDTH - 1, HEIGHT - 1)
    font = QFont()
    font.setPixelSize(20)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor(INK))
    p.drawText(QRect(left, top + PICTURE + 8, PICTURE, 28), Qt.AlignLeft | Qt.AlignVCenter, f"HERTZMES  {__version__}")
    font.setPixelSize(13)
    font.setBold(False)
    p.setFont(font)
    p.setPen(QColor(DIM))
    p.drawText(QRect(left, top + PICTURE + 8, PICTURE, 28), Qt.AlignRight | Qt.AlignVCenter, note or "Starting...")
    p.end()
    return card


class Splash(QSplashScreen):
    def __init__(self, path: Path):
        super().__init__(compose(path), Qt.WindowStaysOnTopHint)
        self.path = path
        self.since = time.monotonic()
        self._window = None

    def keyPressEvent(self, e):          # (a tap closes it already: that is QSplashScreen's own)
        self.close()

    def finish_when_ready(self, window, least_s: float = MIN_SHOWN_S) -> None:
        """Close once `window` is up, but not before the picture has been seen for `least_s`."""
        self._window = window
        left = least_s - (time.monotonic() - self.since)
        QTimer.singleShot(max(0, int(left * 1000)), self._done)

    def _done(self) -> None:
        if self.isVisible():
            self.finish(self._window)


def show(stored: dict) -> tuple:
    """Show this start's picture. `stored` is the settings as last saved (read before the program's own
    parts exist). Returns (the splash or None, the value to store as `splash_next`)."""
    files = pictures()
    i, nxt = pick(stored.get("splash_next", 0), len(files))
    if i < 0 or stored.get("splash", True) is False:
        return None, nxt if i >= 0 else 0
    s = Splash(files[i])
    s.show()
    QApplication.processEvents()         # painted before the slow part of the start begins
    return s, nxt
