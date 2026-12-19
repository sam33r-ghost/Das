"""
================================================================
UI / ICONS - the Windows 11 icon font, by name
================================================================
Segoe Fluent Icons ships with Windows 11 (Segoe MDL2 Assets with 10), so the
app gets a complete, consistent icon set with no image files and no licence
question. Each icon is a code point; this table names the ones the app uses.
"""
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import (QFont, QIcon, QPixmap, QPainter, QColor, QLinearGradient,
                         QPainterPath)
from PyQt6.QtWidgets import QLabel

from ui import theme

GLYPHS = {
    "chat": "", "chats": "", "skills": "", "community": "",
    "store": "", "teach": "", "settings": "", "mic": "",
    "send": "", "screen": "", "add": "", "search": "",
    "refresh": "", "download": "", "upload": "", "check": "",
    "done": "", "warning": "", "info": "", "close": "",
    "delete": "", "edit": "", "play": "", "pause": "",
    "stop": "", "folder": "", "code": "", "shield": "",
    "lock": "", "key": "", "volume": "", "mute": "",
    "cloud": "", "chip": "", "health": "", "bolt": "",
    "idea": "", "star": "", "link": "", "copy": "",
    "history": "", "down": "", "right": "", "more": "",
    "home": "", "document": "", "help": "", "robot": "",
    "bug": "", "review": "", "gears": "", "person": "",
    "steps": "", "view": "", "external": "", "sliders": "",
    "laptop": "", "flow": "", "swap": "", "save": "",
    "record": "", "pending": "", "image": "", "flag": "",
    "palette": "", "island": "",
    "speed": "", "list": "", "brain": "", "voice": "",
}


def glyph(name) -> str:
    return GLYPHS.get(name, name)


def font(size=16) -> QFont:
    value = QFont(theme.FONT_ICONS)
    value.setPixelSize(int(size))
    return value


class Icon(QLabel):
    """A single icon as a label, in a theme colour."""

    def __init__(self, name, size=16, color="muted", parent=None):
        super().__init__(glyph(name), parent)
        self._size = size
        self._color = color
        self.setFont(font(size))
        self.setFixedSize(int(size * 1.5), int(size * 1.5))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.restyle()

    def set_icon(self, name, color=None):
        self.setText(glyph(name))
        if color:
            self._color = color
        self.restyle()

    def set_color(self, color):
        self._color = color
        self.restyle()

    def restyle(self):
        self.setStyleSheet(f"color: {theme.color(self._color)}; background: transparent;"
                           f"font-family: '{theme.FONT_ICONS}'; font-size: {self._size}px;")


def qicon(name, size=32, color="text") -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setFont(font(int(size * 0.7)))
    painter.setPen(theme.qcolor(color))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, glyph(name))
    painter.end()
    return QIcon(pixmap)


def paint_mark(painter, size, top, bottom, spark_colour, radius=0.28):
    """Das's mark at size x size: a rounded tile from top to bottom colour, and a
    four-pointed spark -- the "das" -- in spark_colour."""
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor(top))
    gradient.setColorAt(1.0, QColor(bottom))
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), size * radius, size * radius)
    painter.fillPath(path, gradient)
    c, r, w = size / 2, size * 0.31, size * 0.08
    spark = QPainterPath()
    spark.moveTo(c, c - r)
    spark.quadTo(c + w, c - w, c + r, c)
    spark.quadTo(c + w, c + w, c, c + r)
    spark.quadTo(c - w, c + w, c - r, c)
    spark.quadTo(c - w, c - w, c, c - r)
    painter.fillPath(spark, QColor(spark_colour))


def app_icon() -> QIcon:
    """The window and taskbar icon: a black tile with a bright spark, which reads
    on a light taskbar and a dark one alike."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_mark(painter, size, "#1A1A1F", "#050506", "#7AD3FF", radius=0.24)
        painter.end()
        icon.addPixmap(pixmap)
    return icon
