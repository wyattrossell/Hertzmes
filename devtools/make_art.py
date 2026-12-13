"""Make the program's icon and its start-up pictures from the artwork in art/.

    .venv\\Scripts\\python.exe devtools\\make_art.py

Reads   art/icon_source.png        the emblem (a rounded square with the name under it)
        art/Gemini_*.jpeg          three sheets of eight pictures each (1344 x 756)
Writes  hertzmes/art/splash_01.jpg ... splash_24.jpg     one picture each, cut out of its sheet
        hertzmes/art/icon.png                            512 px, clear corners (Linux, and the window's icon)
        hertzmes/art/icon_48.png                         the emblem alone, for small sizes
        hertzmes/art/hertzmes.ico                        Windows: 16 to 256 px in one file
        packaging/hertzmes.desktop                       Linux menu entry (the installer fills in the paths)

Small sizes (48 px and under) use the helmet alone: the lettering cannot be read that small.
Needs nothing but PySide6. Run it again whenever the artwork changes."""
import os
import struct
import sys

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ART = os.path.join(ROOT, "art")
OUT = os.path.join(ROOT, "hertzmes", "art")

# Where each picture sits on its sheet: (left, top, right, bottom) in the sheet's own pixels.
ROWS_COLS = {
    "Gemini_Generated_Image_leibsxleibsxleib.jpeg": (          # the dark-blue sheet that begins with the app icon
        [(50, 344), (407, 701)], [(42, 336), (363, 658), (686, 980), (1008, 1302)]),
    "Gemini_Generated_Image_l3n7d1l3n7d1l3n7.jpeg": (          # the numbered sheet
        # (each picture on this sheet has a number badge on its top left corner: the boxes begin inside it)
        [(66, 332), (432, 700)], [(64, 326), (391, 648), (719, 983), (1049, 1305)]),
    "Gemini_Generated_Image_dnjgepdnjgepdnjg.jpeg": (          # pixel art, Bauhaus, linocut ...
        [(42, 333), (395, 688)], [(37, 329), (362, 655), (689, 981), (1015, 1308)]),
}
# the emblem in icon_source.png: the whole rounded square, and the helmet alone
ICON_BOX = (6, 22, 558, 574)
EMBLEM_BOX = (62, 40, 502, 420)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

DESKTOP = """[Desktop Entry]
Type=Application
Name=Hertzmes
GenericName=Ham Radio Station
Comment=Rig control, digital modes, mail, satellites and logging for a ham radio station
Exec=hertzmes
Icon=hertzmes
Terminal=false
Categories=HamRadio;Network;
Keywords=ham;radio;FT8;JS8;WSPR;APRS;Winlink;satellite;
"""


def rounded(image: QImage, size: int, radius: float = 0.225) -> QImage:
    """`image` scaled to a square of `size` with clear rounded corners."""
    out = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), size * radius, size * radius)
    p.setClipPath(path)
    big = image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    p.drawImage(0, 0, big)
    p.end()
    return out


def emblem(source: QImage, size: int) -> QImage:
    """The helmet alone on the icon's own dark blue, for sizes too small for lettering."""
    l, t, r, b = EMBLEM_BOX
    cut = source.copy(QRect(l, t, r - l, b - t))
    square = QImage(max(cut.width(), cut.height()), max(cut.width(), cut.height()), QImage.Format_RGB32)
    square.fill(QColor(source.pixel(ICON_BOX[0] + 40, ICON_BOX[1] + 40)))
    p = QPainter(square)
    p.drawImage((square.width() - cut.width()) // 2, (square.height() - cut.height()) // 2, cut)
    p.end()
    return rounded(square, size)


def png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    image.save(buf, "PNG")
    buf.close()
    return bytes(data)


def write_ico(path: str, images: list) -> None:
    """A Windows icon file holding each image as a PNG (read by Windows Vista and later)."""
    blobs = [png_bytes(im) for im in images]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for im, blob in zip(images, blobs):
        side = 0 if im.width() >= 256 else im.width()
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    with open(path, "wb") as f:
        f.write(head + entries + b"".join(blobs))


def main() -> int:
    app = QGuiApplication(sys.argv)          # (the picture formats need it)
    os.makedirs(OUT, exist_ok=True)
    n = 0
    for name, (rows, cols) in ROWS_COLS.items():
        sheet = QImage(os.path.join(ART, name))
        if sheet.isNull():
            print("missing:", name)
            return 1
        if (sheet.width(), sheet.height()) != (1344, 756):
            print(f"{name} is {sheet.width()} x {sheet.height()}, not 1344 x 756: the boxes in this script "
                  "were measured on that size and must be measured again")
            return 1
        for top, bottom in rows:
            for left, right in cols:
                n += 1
                side = min(right - left, bottom - top)
                cut = sheet.copy(QRect(left + (right - left - side) // 2, top + (bottom - top - side) // 2, side, side))
                cut.save(os.path.join(OUT, f"splash_{n:02d}.jpg"), "JPG", 92)
    source = QImage(os.path.join(ART, "icon_source.png"))
    if source.isNull():
        print("missing: icon_source.png")
        return 1
    l, t, r, b = ICON_BOX
    whole = source.copy(QRect(l, t, r - l, b - t))
    rounded(whole, 512).save(os.path.join(OUT, "icon.png"), "PNG")
    emblem(source, 48).save(os.path.join(OUT, "icon_48.png"), "PNG")
    write_ico(os.path.join(OUT, "hertzmes.ico"),
              [emblem(source, s) if s <= 48 else rounded(whole, s) for s in ICO_SIZES])
    os.makedirs(os.path.join(ROOT, "packaging"), exist_ok=True)
    with open(os.path.join(ROOT, "packaging", "hertzmes.desktop"), "w", encoding="utf-8", newline="\n") as f:
        f.write(DESKTOP)
    print(f"{n} start-up pictures, icon.png, icon_48.png, hertzmes.ico in {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
