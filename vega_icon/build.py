"""Draws the app icon (the night gate) and writes every size the app, the installer and the site use.

Run from the repo root: .venv/Scripts/python.exe vega_icon/build.py
"""
import os
import struct

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QPainter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

COLORS = {
    "0": "#33323A", "1": "#4A4952", "2": "#66656E", "3": "#85848C", "4": "#A9A8AE", "5": "#C9C8CC",  # stone
    "b": "#5F7FA6", "B": "#3F587C",  # stone lit by the star
    "k": "#0A1230", "l": "#101C47", "m": "#182B62", "n": "#24427F", "o": "#35619E", "p": "#5C96C6",  # sky
    "t": "#0C1B2E", "s": "#4C9BDB", "S": "#A9DDF7", "W": "#FFFFFF",  # hills, star
    "g": "#7DB34A", "G": "#64973A", "h": "#3F6127", "H": "#34521F", "u": "#B5B4B8", "U": "#77767E",  # grass, path
}

GATE = (
    "...5544054432...",
    "..544330443321..",
    ".54300000000221.",
    ".4430kkkkkk0321.",
    ".300kkkskkkk011.",
    ".443kkkSkkkkb21.",
    ".433llSWSlllb21.",
    ".32BsSWWWSslB11.",
    ".000mmSWSmmm000.",
    ".443mmmSmmpmb21.",
    ".433npnsnnnnb21.",
    ".32BnnnnnttnB11.",
    ".000ottoottt000.",
    ".443ttttttttb21.",
    "gGgGgguUuugGggGg",
    "hHhhHuUuuUUhHhhH",
)


def gate():
    img = QImage(16, 16, QImage.Format_ARGB32)
    img.fill(0)
    for y, row in enumerate(GATE):
        for x, c in enumerate(row):
            if c != ".":
                img.setPixelColor(x, y, QColor(COLORS[c]))
    return img


def resized(img, n):
    """Pixel-sharp at any size: blow up by a whole number first, then shrink smoothly if needed."""
    k = -(-n // 16)
    big = img.scaled(16 * k, 16 * k)
    return big if 16 * k == n else big.scaled(n, n, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def png(img):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def bmp(img):
    """Icon bitmap: 32-bit, bottom-up, followed by an empty mask; older icon readers need it below 256 px."""
    n = img.width()
    img = img.convertToFormat(QImage.Format_ARGB32).flipped(Qt.Vertical)
    return struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, 0, 0, 0, 0, 0) + bytes(img.constBits()) + bytes((n + 31) // 32 * 4 * n)


def write_ico(img, path, sizes=(16, 24, 32, 48, 64, 128, 256)):
    blobs = [png(resized(img, n)) if n == 256 else bmp(resized(img, n)) for n in sizes]
    offset = 6 + 16 * len(sizes)
    head = struct.pack("<HHH", 0, 1, len(sizes))
    for n, blob in zip(sizes, blobs):
        head += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    with open(path, "wb") as f:
        f.write(head + b"".join(blobs))


def build(root=ROOT):
    img = gate()
    write_ico(img, os.path.join(root, "vega_icon.ico"))
    write_ico(img, os.path.join(root, "docs", "favicon.ico"), (16, 32, 48))
    resized(img, 256).save(os.path.join(root, "assets", "vega_icon.png"))
    resized(img, 256).save(os.path.join(root, "docs", "favicon-256x256.png"))
    img.save(os.path.join(root, "docs", "vega_icon.png"))
    touch = QImage(180, 180, QImage.Format_RGB32)  # iOS shows no transparency
    touch.fill(QColor("#08090F"))
    painter = QPainter(touch)
    painter.drawImage(10, 10, resized(img, 160))
    painter.end()
    touch.save(os.path.join(root, "docs", "apple-touch-icon.png"))


if __name__ == "__main__":
    build()
