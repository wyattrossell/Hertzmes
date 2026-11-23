"""PICTURES page: every picture the program has received, in one place, newest first: weather
fax charts, Meteor weather satellite images and SSTV pictures. Tap one to see it; drag to
move about in it; the buttons zoom. Nothing here needs the internet."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QSizePolicy, QVBoxLayout, QWidget

from .. import config
from .widgets import button, confirm, label, touch_scroll

KINDS = {"fax": "WEATHER FAX", "meteor": "METEOR", "sstv": "SSTV"}


@dataclass
class Picture:
    path: Path
    kind: str                # "fax", "meteor" or "sstv"
    when: float              # the file's time

    @property
    def label(self) -> str:
        return f"{time.strftime('%d %b %H:%M', time.localtime(self.when))}  {KINDS[self.kind]}"


def sstv_folder() -> Path:
    return Path.home() / "Documents" / "Hertzmes" / "sstv"


def find(folders: dict | None = None) -> list[Picture]:
    """All the pictures, newest first. `folders` (kind -> folder) is for checks."""
    data = config.data_dir()
    folders = folders or {"fax": data / "pictures", "meteor": data / "recordings", "sstv": sstv_folder()}
    found = []
    for kind, folder in folders.items():
        try:
            for f in Path(folder).glob("*.png"):
                found.append(Picture(f, kind, f.stat().st_mtime))
        except OSError:
            continue
    found.sort(key=lambda p: -p.when)
    return found


class Viewer(QWidget):
    """A picture fitted to the space, or bigger; dragged with a finger."""

    def __init__(self, colors: dict):
        super().__init__()
        self.colors = colors
        self.image: QImage | None = None
        self.zoom = 1.0                      # 1 = fitted to the space
        self.centre = QPointF(0.5, 0.5)      # the point of the picture in the middle, as fractions
        self._press = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(200, 150)

    def show_image(self, image: QImage | None) -> None:
        self.image, self.zoom, self.centre = image, 1.0, QPointF(0.5, 0.5)
        self.update()

    def _scale(self) -> float:
        if self.image is None or self.image.isNull():
            return 1.0
        return min(self.width() / self.image.width(), self.height() / self.image.height()) * self.zoom

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self.colors["bg"]))
        if self.image is None or self.image.isNull():
            p.setPen(QColor(self.colors["dim"]))
            p.drawText(self.rect(), Qt.AlignCenter, "No picture chosen.")
            return
        s = self._scale()
        w, h = self.image.width() * s, self.image.height() * s
        x = self.width() / 2 - self.centre.x() * w
        y = self.height() / 2 - self.centre.y() * h
        p.setRenderHint(QPainter.SmoothPixmapTransform, s < 1.0)
        p.drawImage(QPointF(x, y), self.image.scaled(int(w), int(h), Qt.IgnoreAspectRatio,
                                                     Qt.SmoothTransformation if s < 1 else Qt.FastTransformation))

    def mousePressEvent(self, e):
        self._press = (e.position(), QPointF(self.centre))

    def mouseMoveEvent(self, e):
        if self._press is None or self.image is None:
            return
        start, centre = self._press
        s = self._scale()
        d = e.position() - start
        self.centre = QPointF(min(1.0, max(0.0, centre.x() - d.x() / (self.image.width() * s))),
                              min(1.0, max(0.0, centre.y() - d.y() / (self.image.height() * s))))
        self.update()

    def mouseReleaseEvent(self, e):
        self._press = None


class PicturesPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.folders = None                  # kind -> folder, set by checks
        self.pictures: list[Picture] = []
        self.view = Viewer(ctx.colors)
        zoom = QHBoxLayout()
        zoom.setSpacing(6)
        for text, factor in (("-", 0.5), ("+", 2.0)):
            b = button(text, on_click=lambda _=False, f=factor: self._zoom(f))
            b.setFixedWidth(48)
            zoom.addWidget(b)
        zoom.addWidget(button("FIT", on_click=lambda: self._zoom(0)))
        self.info = label("", "status")
        zoom.addWidget(self.info, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.view, 1)
        left.addLayout(zoom)

        self.list = QListWidget()
        touch_scroll(self.list)
        self.list.currentRowChanged.connect(self._chosen)
        self.delete_btn = button("DELETE", "danger", on_click=self._delete)
        self.folder_btn = button("OPEN FOLDER", on_click=self._open_folder)
        right = QVBoxLayout()
        right.setSpacing(6)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(label("RECEIVED PICTURES", "caption"))
        right.addWidget(self.list, 1)
        right.addWidget(self.folder_btn)
        right.addWidget(self.delete_btn)
        rw = QWidget()
        rw.setLayout(right)
        rw.setFixedWidth(230)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(left, 1)
        lay.addWidget(rw)
        ctx.settingsChanged.connect(lambda k: k == "theme" and setattr(self.view, "colors", ctx.colors))
        self.timer = QTimer(self)            # a picture that arrives while the page is open is listed
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self.timer.start(5000)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def refresh(self) -> None:
        keep = self.pictures[self.list.currentRow()].path if 0 <= self.list.currentRow() < len(self.pictures) else None
        found = find(self.folders)
        if [p.path for p in found] == [p.path for p in self.pictures]:
            return
        self.pictures = found
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([p.label for p in found])
        row = next((i for i, p in enumerate(found) if p.path == keep), 0 if found else -1)
        self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        self._chosen(row)

    def _chosen(self, row: int) -> None:
        if not 0 <= row < len(self.pictures):
            self.view.show_image(None)
            self.info.setText("Weather fax charts, Meteor pictures and SSTV pictures appear here."
                              if not self.pictures else "")
            return
        pic = self.pictures[row]
        img = QImage(str(pic.path))
        self.view.show_image(img)
        self.info.setText(f"{img.width()} x {img.height()}  {pic.path.name}")

    def _zoom(self, factor: float) -> None:
        self.view.zoom = 1.0 if factor == 0 else min(16.0, max(1.0, self.view.zoom * factor))
        self.view.update()

    def _delete(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.pictures):
            return
        pic = self.pictures[row]
        if not confirm(self, f"Delete the picture {pic.label}?", "DELETE"):
            return
        try:
            os.remove(pic.path)
        except OSError as e:
            self.ctx.error(f"It could not be deleted: {e}")
        self.refresh()

    def _open_folder(self) -> None:
        row = self.list.currentRow()
        folder = self.pictures[row].path.parent if 0 <= row < len(self.pictures) else config.data_dir()
        try:
            os.startfile(str(folder))        # Windows: the folder in Explorer
        except (OSError, AttributeError) as e:
            self.ctx.error(f"The folder could not be opened: {e}")
