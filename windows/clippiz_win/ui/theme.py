"""Dark theme and icon helpers for the Windows Clippiz app."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPalette,
    QPixmap,
    QPolygon,
)
from PySide6.QtWidgets import QApplication

from .. import paths

STYLESHEET = """
QMainWindow, QDialog {
    background-color: #070a0f;
    color: #e6edf7;
}
QWidget {
    color: #e6edf7;
    font-size: 10pt;
}
QLabel#title {
    font-size: 17pt;
    font-weight: 700;
    color: #f2f6fc;
}
QLabel#status {
    font-weight: 600;
}
QPushButton {
    background-color: #12233a;
    border: 1px solid #294566;
    border-radius: 6px;
    padding: 6px 12px;
    color: #e6edf7;
}
QPushButton:hover {
    background-color: #1a3452;
    border-color: #3d6797;
}
QPushButton:pressed {
    background-color: #0e1b2c;
}
QPushButton:disabled {
    color: #68778a;
    border-color: #1c2a3a;
    background-color: #0b111a;
}
QPushButton#primary {
    background-color: #1f4b80;
    border-color: #2f69ad;
    font-weight: 700;
}
QPushButton#primary:hover {
    background-color: #285f9f;
}
QListWidget {
    background-color: #0b111a;
    border: 1px solid #1c2a3a;
    border-radius: 8px;
    padding: 6px;
}
QListWidget::item {
    color: #dfe8f4;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px;
}
QListWidget::item:selected {
    background-color: #173251;
    border-color: #2f69ad;
}
QListWidget::item:hover {
    background-color: #101d2e;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #0b111a;
    border: 1px solid #294566;
    border-radius: 5px;
    padding: 5px 7px;
    color: #e6edf7;
    selection-background-color: #1f4b80;
}
QComboBox QAbstractItemView {
    background-color: #0b111a;
    color: #e6edf7;
    selection-background-color: #1f4b80;
}
QCheckBox {
    spacing: 6px;
}
QStatusBar {
    background-color: #0b111a;
    color: #aab8c9;
}
QToolTip {
    background-color: #12233a;
    color: #e6edf7;
    border: 1px solid #294566;
}
"""


def app_icon() -> QIcon:
    icon = QIcon(str(paths.assets_dir() / "clippiz.svg"))
    if not icon.isNull():
        return icon
    pixmap = QPixmap(64, 64)
    pixmap.fill(QColor("#0b1420"))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#e6edf7"))
    painter.drawPolygon(
        QPolygon([QPoint(24, 16), QPoint(24, 48), QPoint(48, 32)])
    )
    painter.end()
    return QIcon(pixmap)


def logo_pixmap(size: int = 34) -> QPixmap:
    pixmap = QPixmap(str(paths.assets_dir() / "clippiz.svg"))
    if pixmap.isNull():
        pixmap = app_icon().pixmap(size, size)
    return pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


_CATEGORY_HEX = {
    "blue": "#2f69ad",
    "green": "#2e9e5b",
    "red": "#c94848",
    "orange": "#d9822b",
    "purple": "#8a5cd1",
    "pink": "#c75b9b",
    "teal": "#2b9c9c",
    "gray": "#6b7a8f",
}
_CATEGORY_GLYPHS = {
    "folder": "▸",
    "star": "★",
    "video": "▶",
    "game": "◆",
    "favorite": "♥",
    "record": "●",
    "flag": "⚑",
    "important": "!",
    "bookmark": "▪",
    "music": "♪",
}


def category_swatch_icon(color_key: str, icon_key: str = "folder") -> QIcon:
    """Small colored category swatch with the category icon glyph."""
    color = QColor(_CATEGORY_HEX.get(str(color_key), "#2f69ad"))
    pixmap = QPixmap(18, 18)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(QRect(1, 1, 16, 16), 4, 4)
    painter.setPen(QColor("#ffffff"))
    font = QFont()
    font.setPixelSize(11)
    font.setBold(True)
    painter.setFont(font)
    glyph = _CATEGORY_GLYPHS.get(str(icon_key), "▸")
    painter.drawText(QRect(1, 1, 16, 16), Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return QIcon(pixmap)


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#070a0f"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#e6edf7"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#0b111a"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#101a27"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#e6edf7"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#12233a"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#e6edf7"))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#12233a"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#e6edf7"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#1f4b80"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)
