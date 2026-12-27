"""Dark theme and icon helpers for the Windows Clippiz app."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap, QPolygon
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
