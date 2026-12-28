"""Dark navy theme, painter helpers, and custom widgets for Clippiz Windows."""
from __future__ import annotations

from pathlib import Path
import sys
from string import Template

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygon,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsDropShadowEffect,
    QListWidget,
    QStyle,
    QStyledItemDelegate,
    QWidget,
)

from .. import paths

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SHARED_SRC = _REPO_ROOT / "src"
if (
    not getattr(sys, "frozen", False)
    and _SHARED_SRC.is_dir()
    and str(_SHARED_SRC) not in sys.path
):
    sys.path.insert(0, str(_SHARED_SRC))
try:
    from clippiz import theme_config as _theme_config
except Exception:  # pragma: no cover - fallback only if shared module is missing
    _theme_config = None

WINDOWS_THEME_DEFAULTS = {
    "name": "Default",
    "app_name": "Clippiz",
    "accent": "#3b82f6",
    "background": "#070c16",
    "background_alt": "#0e1b30",
    "surface": "#0c1627",
    "surface_alt": "#111e33",
    "text": "#eaf2ff",
}
_THEME_COLOR_KEYS = (
    "accent",
    "accent_bright",
    "accent_dark",
    "accent_text",
    "accent_soft",
    "background",
    "background_alt",
    "background_dark",
    "surface",
    "surface_alt",
    "surface_hover",
    "header_bg",
    "text",
    "muted",
    "border",
)
_ACTIVE_PALETTE: dict | None = None
_ACTIVE_PALETTE_KEY: tuple | None = None
_DEFAULT_PALETTE_CACHE: dict | None = None
_BACKGROUND_PIXMAP_CACHE: tuple[str, QPixmap] | None = None

# Custom item-data roles used by the refined clip-card delegate.
ROLE_CATEGORY = int(Qt.ItemDataRole.UserRole) + 1
ROLE_META = int(Qt.ItemDataRole.UserRole) + 2
ROLE_FAVORITE = int(Qt.ItemDataRole.UserRole) + 3
ROLE_DURATION = int(Qt.ItemDataRole.UserRole) + 4
ROLE_ACCENT = int(Qt.ItemDataRole.UserRole) + 5
ROLE_FILENAME = int(Qt.ItemDataRole.UserRole) + 6
ROLE_GLYPH = int(Qt.ItemDataRole.UserRole) + 7

ACCENT = "#3b82f6"
ACCENT_BRIGHT = "#60a5fa"
SUCCESS = "#34d399"
WARNING = "#fbbf24"
ERROR = "#fb7185"

STYLESHEET = """
* {
    outline: none;
}
QMainWindow, QDialog {
    background-color: #070c16;
    color: #eaf2ff;
}
QDialog#playerWindow {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #050912, stop:0.5 #091321, stop:1 #0d1a2d);
}
QWidget {
    color: #eaf2ff;
    font-size: 10pt;
}
QWidget#ambientRoot {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #050911, stop:0.45 #08111f, stop:1 #0e1b30);
}
QFrame#panel, QFrame#filterBar, QFrame#selectionBar, QFrame#statusCard,
QFrame#libraryHeader, QFrame#controlBar, QFrame#playerStage,
QFrame#dialogCard {
    background-color: #0c1627;
    border: 1px solid #1e3049;
    border-radius: 14px;
}
QFrame#selectionBar {
    background-color: rgba(12, 23, 40, 0.94);
    border: 1px solid #29486b;
    border-radius: 16px;
}
QFrame#playerStage {
    background-color: #03060c;
    border: 1px solid #223a59;
    border-radius: 16px;
}
QFrame#controlBar {
    background-color: rgba(11, 21, 37, 0.96);
    border: 1px solid #203753;
    border-radius: 16px;
}
QFrame#dialogCard {
    background-color: #0b1627;
    border: 1px solid #1d314c;
    border-radius: 14px;
}
QLabel#title {
    font-size: 19pt;
    font-weight: 800;
    color: #f6faff;
}
QLabel#brandSubtitle {
    color: #7f96b5;
    font-size: 8.5pt;
    font-weight: 600;
}
QLabel#eyebrow {
    color: #6f8fb8;
    font-size: 8pt;
    font-weight: 700;
}
QLabel#libraryTitle {
    font-size: 16pt;
    font-weight: 750;
    color: #f1f7ff;
}
QLabel#subtitle {
    color: #8fa3bf;
    font-size: 9.5pt;
}
QLabel#countPill {
    background-color: #12304d;
    border: 1px solid #24527f;
    border-radius: 13px;
    padding: 5px 12px;
    color: #cfe8ff;
    font-weight: 700;
}
QLabel#hotkeyBadge {
    background-color: #0b1829;
    border: 1px solid #274668;
    border-radius: 10px;
    padding: 4px 9px;
    color: #b9d8fb;
    font-size: 8.5pt;
    font-weight: 600;
}
QLabel#profileBadge {
    background-color: #102b3f;
    border: 1px solid #245d7a;
    border-radius: 10px;
    padding: 4px 9px;
    color: #9de7f5;
    font-weight: 600;
}
QLabel#status {
    font-weight: 700;
    font-size: 10pt;
}
QLabel#statusCardTitle {
    color: #8fa3bf;
    font-size: 8pt;
    font-weight: 700;
}
QLabel#storageWarning {
    background-color: rgba(251, 191, 36, 0.11);
    border: 1px solid rgba(251, 191, 36, 0.36);
    border-radius: 11px;
    padding: 8px 12px;
    color: #fcd34d;
    font-weight: 600;
}
QLabel#dialogIntro {
    color: #9db0ca;
    line-height: 1.35;
}
QLabel#dialogHint {
    color: #8298b4;
}
QLabel#playerTitle {
    font-size: 14pt;
    font-weight: 750;
    color: #f3f8ff;
}
QLabel#playerMeta {
    color: #8fa3bf;
    font-size: 9pt;
}
QLabel#playerTime {
    color: #d7e5f8;
    font-weight: 650;
    font-family: "Consolas", "Cascadia Mono", monospace;
}
QLabel#playerStatus {
    color: #8fa3bf;
    font-size: 9pt;
}
QPushButton {
    background-color: #101e33;
    border: 1px solid #27405f;
    border-radius: 10px;
    padding: 7px 13px;
    color: #e9f2ff;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #172c48;
    border-color: #3c6798;
}
QPushButton:pressed {
    background-color: #0b1728;
}
QPushButton:disabled {
    color: #5d7089;
    border-color: #17263a;
    background-color: #0a1320;
}
QPushButton:checked {
    background-color: #173a63;
    border-color: #4b93ec;
    color: #ffffff;
}
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #2563eb, stop:0.55 #2f7cf0, stop:1 #1ea8d8);
    border: 1px solid #67b7ff;
    border-radius: 18px;
    padding: 8px 18px;
    color: #ffffff;
    font-weight: 800;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #3475f3, stop:0.55 #468ef8, stop:1 #32b8e5);
    border-color: #9fd5ff;
}
QPushButton#primary:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #1d4fc9, stop:1 #158bb8);
}
QPushButton#primary:disabled {
    background: #122339;
    border-color: #1b314b;
    color: #60738c;
}
QPushButton#iconButton {
    min-width: 32px;
    max-width: 32px;
    min-height: 32px;
    max-height: 32px;
    padding: 0px;
    border-radius: 16px;
    background-color: #0f1c30;
    border: 1px solid #253d5c;
    font-size: 12pt;
    font-weight: 700;
}
QPushButton#iconButton:hover {
    background-color: #18304e;
    border-color: #3f6e9f;
}
QPushButton#pillButton {
    border-radius: 15px;
    padding: 6px 12px;
    background-color: #101f35;
}
QPushButton#dangerButton {
    background-color: #251522;
    border: 1px solid #5b2a3d;
    color: #ffc7d3;
}
QPushButton#dangerButton:hover {
    background-color: #351b2c;
    border-color: #8f3f5b;
}
QPushButton#chip {
    background-color: #0c1829;
    border: 1px solid #203650;
    border-radius: 15px;
    padding: 5px 11px;
    color: #b9cadf;
    font-weight: 600;
    font-size: 9pt;
}
QPushButton#chip:hover {
    background-color: #132740;
    border-color: #355f8e;
    color: #edf5ff;
}
QPushButton#chip:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #1d4f8f, stop:1 #1d6f9d);
    border: 1px solid #62aef8;
    color: #ffffff;
}
QPushButton#playerButton {
    background-color: #0e1c30;
    border: 1px solid #243d5c;
    border-radius: 10px;
    padding: 6px 10px;
    font-weight: 650;
}
QPushButton#playerButton:hover {
    background-color: #16304f;
    border-color: #4476aa;
}
QPushButton#playerPrimary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #2563eb, stop:1 #1fa6d4);
    border: 1px solid #6db9ff;
    border-radius: 13px;
    padding: 7px 20px;
    color: #ffffff;
    font-weight: 800;
}
QPushButton#playerPrimary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #3477f5, stop:1 #32b8e4);
}
QPushButton#stagePlayButton {
    min-width: 68px;
    max-width: 68px;
    min-height: 68px;
    max-height: 68px;
    border-radius: 34px;
    padding: 0px;
    font-size: 22pt;
    color: #ffffff;
    background: qradialgradient(cx:0.35, cy:0.3, radius:0.95,
        stop:0 rgba(70, 130, 210, 0.92), stop:0.6 rgba(17, 44, 78, 0.90),
        stop:1 rgba(8, 19, 35, 0.94));
    border: 1px solid rgba(180, 220, 255, 0.62);
}
QPushButton#stagePlayButton:hover {
    background: qradialgradient(cx:0.35, cy:0.3, radius:0.95,
        stop:0 rgba(100, 165, 245, 0.98), stop:0.6 rgba(25, 65, 112, 0.96),
        stop:1 rgba(10, 26, 48, 0.98));
    border-color: #d7ecff;
}
QListWidget {
    background-color: transparent;
    border: none;
    padding: 4px;
    color: #e6effc;
}
QListWidget#clipGrid {
    background-color: transparent;
    border: none;
    padding: 4px 2px 8px 2px;
}
QListWidget#clipGrid::item {
    background: transparent;
    border: none;
    padding: 0px;
}
QListWidget#profileList {
    background-color: #091423;
    border: 1px solid #203650;
    border-radius: 11px;
    padding: 5px;
}
QListWidget#profileList::item {
    padding: 7px 9px;
    border-radius: 8px;
    color: #dce8f8;
}
QListWidget#profileList::item:selected {
    background-color: #173a61;
    color: #ffffff;
}
QListWidget#profileList::item:hover {
    background-color: #11253e;
}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #0a1423;
    border: 1px solid #263f5f;
    border-radius: 10px;
    padding: 7px 10px;
    color: #edf5ff;
    selection-background-color: #2563eb;
    min-height: 19px;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: #355b85;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #4d94ee;
    background-color: #0c192b;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    color: #5f728c;
    background-color: #08111e;
    border-color: #17263a;
}
QComboBox QAbstractItemView {
    background-color: #0c1829;
    color: #eaf2ff;
    border: 1px solid #294566;
    border-radius: 9px;
    padding: 4px;
    selection-background-color: #1b4270;
    outline: none;
}
QComboBox QAbstractItemView::item {
    padding: 6px 8px;
    border-radius: 6px;
}
QCheckBox {
    spacing: 8px;
    color: #dce8f8;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1px solid #355575;
    background-color: #0a1423;
}
QCheckBox::indicator:hover {
    border-color: #5b8fc7;
}
QCheckBox::indicator:checked {
    background-color: #3b82f6;
    border: 2px solid #bfe0ff;
}
QTabWidget::pane {
    border: 1px solid #1d3049;
    border-radius: 14px;
    background-color: #0a1424;
    top: -1px;
    padding: 8px;
}
QTabBar::tab {
    background-color: #0c1829;
    color: #a9bcd5;
    border: 1px solid #1e334d;
    border-radius: 10px;
    padding: 7px 13px;
    margin: 2px 3px 5px 0px;
    font-weight: 600;
}
QTabBar::tab:hover {
    background-color: #13263f;
    color: #eaf3ff;
    border-color: #31577f;
}
QTabBar::tab:selected {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #1a4580, stop:1 #176d91);
    color: #ffffff;
    border: 1px solid #5ea9f4;
    font-weight: 750;
}
QSlider::groove:horizontal {
    height: 6px;
    border-radius: 3px;
    background-color: #0a1525;
    border: 1px solid #1f344f;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #2563eb, stop:1 #2dd4bf);
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 14px;
    height: 14px;
    margin: -5px 0px;
    border-radius: 7px;
    background-color: #eff7ff;
    border: 2px solid #4d94ee;
}
QSlider::handle:horizontal:hover {
    background-color: #ffffff;
    border-color: #93c5fd;
}
QSlider::handle:horizontal:disabled {
    background-color: #51647b;
    border-color: #26384e;
}
QProgressBar#busyProgress {
    border: 1px solid #1e3857;
    border-radius: 5px;
    background-color: #081321;
    max-height: 8px;
    min-height: 8px;
}
QProgressBar#busyProgress::chunk {
    border-radius: 4px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #2563eb, stop:1 #2dd4bf);
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 3px 2px;
}
QScrollBar::handle:vertical {
    background-color: #26415f;
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background-color: #3f6fa4;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px 3px;
}
QScrollBar::handle:horizontal {
    background-color: #26415f;
    border-radius: 4px;
    min-width: 28px;
}
QScrollBar::handle:horizontal:hover {
    background-color: #3f6fa4;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QMenu {
    background-color: #0d1a2c;
    border: 1px solid #294766;
    border-radius: 11px;
    padding: 6px;
    color: #eaf2ff;
}
QMenu::item {
    padding: 7px 22px 7px 12px;
    border-radius: 7px;
    margin: 1px 0px;
}
QMenu::item:selected {
    background-color: #1b4270;
    color: #ffffff;
}
QMenu::item:disabled {
    color: #637690;
}
QMenu::separator {
    height: 1px;
    background-color: #213752;
    margin: 5px 8px;
}
QStatusBar {
    background-color: #08111e;
    color: #9eb2cb;
    border-top: 1px solid #182a40;
    min-height: 24px;
}
QStatusBar::item {
    border: none;
}
QToolTip {
    background-color: #12243a;
    color: #eff6ff;
    border: 1px solid #3e6593;
    border-radius: 6px;
    padding: 5px 8px;
}
QScrollArea {
    background: transparent;
    border: none;
}
QWidget#filterBarInner, QWidget#clipGridContainer {
    background: transparent;
}
QScrollArea#settingsScroll, QScrollArea#settingsScroll > QWidget > QWidget {
    background: transparent;
    border: none;
}
/* ---- refined Windows surfaces, header, cards and controls ---- */
QMainWindow, QDialog {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #060a12, stop:0.45 #08111f, stop:1 #0d1c31);
}
QDialog#playerWindow {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #040810, stop:0.55 #081321, stop:1 #0d1a2e);
}
QFrame#panel, QFrame#filterBar, QFrame#libraryHeader {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #0e1a2d, stop:1 #0a1424);
}
QFrame#statusCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #102139, stop:0.55 #0c182a, stop:1 #0a1525);
    border-color: #203a59;
    border-radius: 16px;
}
QFrame#filterBar {
    border-radius: 16px;
    border-color: #1c314b;
}
QFrame#selectionBar {
    background-color: rgba(9, 19, 34, 0.93);
    border: 1px solid #27486d;
    border-radius: 17px;
}
QFrame#selectionBar QPushButton {
    border-radius: 14px;
    padding: 6px 12px;
}
QFrame#selectionBar QPushButton:disabled {
    color: #4f6380;
    border-color: #17273c;
}
QLabel#statusDot {
    min-width: 14px;
    max-width: 14px;
    min-height: 14px;
    max-height: 14px;
    border-radius: 7px;
    background-color: #8292a8;
    border: 1px solid #a6b4c6;
}
QLabel#statusDot[state="running"] {
    background-color: #2dd4a8;
    border: 2px solid rgba(167, 243, 224, 0.85);
}
QLabel#statusDot[state="connected"] {
    background-color: #fbbf24;
    border: 2px solid rgba(253, 230, 138, 0.82);
}
QLabel#statusDot[state="error"] {
    background-color: #fb7185;
    border: 2px solid rgba(254, 205, 211, 0.88);
}
QLabel#statusDot[state="disconnected"] {
    background-color: #566a83;
    border: 1px solid #7c90a8;
}
QLabel#statusMessage {
    color: #8da3c0;
    font-size: 9pt;
}
QLabel#statusMeta {
    color: #7f97b6;
    font-size: 8.5pt;
    font-weight: 600;
}
QLabel#statusEyebrow {
    color: #7895bb;
    font-size: 8pt;
    font-weight: 700;
}
QPushButton#captureButton {
    background-color: #10213a;
    border: 1px solid #2a4b70;
    border-radius: 17px;
    padding: 8px 16px;
    font-weight: 700;
}
QPushButton#captureButton:hover {
    background-color: #173052;
    border-color: #3f73a8;
}
QPushButton#captureButton[running="true"] {
    background-color: #2a1622;
    border-color: #8a3c50;
    color: #ffd1da;
}
QPushButton#captureButton[running="true"]:hover {
    background-color: #3a1c2d;
    border-color: #b24d66;
}
QPushButton#saveClipButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #2563eb, stop:0.6 #2f7df2, stop:1 #1aa6d4);
    border: 1px solid #78c0ff;
    border-radius: 19px;
    padding: 9px 22px;
    color: #ffffff;
    font-weight: 800;
    font-size: 10.5pt;
}
QPushButton#saveClipButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #3b77f3, stop:0.6 #4892fa, stop:1 #30bde5);
    border-color: #b3dcff;
}
QPushButton#saveClipButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #1c4ec9, stop:1 #1489b4);
}
QPushButton#saveClipButton:disabled {
    background: #112238;
    border-color: #1d314a;
    color: #5d718a;
}
QPushButton#compactButton {
    padding: 6px 10px;
    border-radius: 9px;
    font-size: 9pt;
}
QPushButton#playPill {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #2563eb, stop:1 #1a94cb);
    border: 1px solid #6db9ff;
    border-radius: 15px;
    padding: 7px 16px;
    color: #ffffff;
    font-weight: 800;
}
QPushButton#playPill:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #3b78f4, stop:1 #2cb2df);
    border-color: #b6dcff;
}
QPushButton#playPill:disabled {
    background: #102033;
    border-color: #1c2e44;
    color: #5d7189;
}
QLineEdit#searchEdit {
    background-color: #081321;
    border: 1px solid #223d5d;
    border-radius: 12px;
    padding: 8px 12px;
    min-height: 20px;
    font-size: 10pt;
}
QLineEdit#searchEdit:focus {
    border: 1px solid #4d94ee;
    background-color: #0a1729;
}
QComboBox#sortCombo {
    background-color: #0a1627;
    border: 1px solid #223d5d;
    border-radius: 12px;
    padding: 7px 12px;
    min-height: 20px;
    min-width: 130px;
}
QComboBox#sortCombo:hover {
    border-color: #3f6e9f;
    background-color: #0e1e33;
}
QPushButton#chip {
    padding: 5px 12px;
    border-radius: 15px;
    min-height: 18px;
}
QPushButton#chip:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #1b4b8c, stop:1 #17779f);
    border: 1px solid #6bb6ff;
    color: #ffffff;
}
QPushButton#chip:disabled {
    color: #596b82;
}
QListWidget#clipGrid::item:selected {
    background: transparent;
    border: none;
}
QLabel#toast {
    background-color: rgba(13, 28, 48, 0.96);
    border: 1px solid #3b6a9d;
    border-radius: 13px;
    padding: 9px 15px;
    color: #eef6ff;
    font-weight: 650;
}
QLabel#toast[kind="error"] {
    background-color: rgba(58, 20, 31, 0.96);
    border-color: #99425b;
    color: #ffd9e0;
}
QLabel#toast[kind="success"] {
    background-color: rgba(10, 43, 38, 0.96);
    border-color: #2f8a78;
    color: #d7fff5;
}
QLabel#sectionTitle {
    color: #8fa6c3;
    font-size: 8.5pt;
    font-weight: 700;
}
QFrame#settingsCard, QFrame#dialogCard {
    background-color: #0b1628;
    border: 1px solid #1e3450;
    border-radius: 14px;
}
QFrame#settingsCard QLabel#dialogHint, QFrame#dialogCard QLabel#dialogHint,
QLabel#dialogIntro {
    color: #8da3bf;
}
QLabel#storageWarning {
    border-radius: 12px;
    padding: 9px 13px;
}
QTabWidget::pane {
    border-radius: 16px;
    top: -1px;
    margin-top: 2px;
    background-color: #091322;
}
QTabBar::tab {
    border-radius: 11px;
    padding: 8px 14px;
    margin: 2px 4px 7px 0px;
}
QPushButton#playerIconButton {
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
    padding: 0px;
    border-radius: 17px;
    background-color: #0e1c30;
    border: 1px solid #253e5d;
    font-weight: 700;
}
QPushButton#playerIconButton:hover {
    background-color: #17304f;
    border-color: #4476aa;
}
QPushButton#playerIconButton:checked {
    background-color: #1b4d7f;
    border-color: #69b3ff;
    color: #ffffff;
}
QWidget#playerVideoHost {
    background-color: #02050a;
    border: 1px solid #1b304a;
    border-radius: 14px;
}
QVideoWidget {
    background-color: #000000;
    border-radius: 12px;
}
QLabel#playerBadge {
    background-color: rgba(10, 22, 39, 0.88);
    border: 1px solid #2a4a6e;
    border-radius: 11px;
    padding: 5px 12px;
    color: #d6e7fb;
    font-weight: 650;
}
QLabel#playerBrand {
    color: #79a5db;
    font-size: 8pt;
    font-weight: 800;
}
QSlider#playerSeek::groove:horizontal {
    height: 6px;
    border-radius: 3px;
    background-color: #102136;
    border: 1px solid #1f3854;
}
QSlider#playerSeek::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #2563eb, stop:1 #2dd4bf);
    border-radius: 3px;
}
QSlider#playerSeek::handle:horizontal {
    width: 16px;
    height: 16px;
    margin: -6px 0px;
    border-radius: 8px;
    background-color: #f2f9ff;
    border: 2px solid #5aa4f5;
}
QSlider#playerSeek::handle:horizontal:hover {
    background-color: #ffffff;
    border-color: #a6d5ff;
}
QPushButton#dangerButton:disabled {
    background-color: #0b1420;
    border-color: #1a2636;
    color: #4f6075;
}
"""


_DYNAMIC_QSS_TEMPLATE = """
QMainWindow, QDialog {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $bg_dark, stop:0.45 $bg, stop:1 $bg_alt);
    color: $text;
}
QDialog#playerWindow {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $bg_dark, stop:0.55 $bg, stop:1 $bg_alt);
}
QWidget {
    color: $text;
}
QWidget#ambientRoot {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $bg, stop:0.45 $bg_alt, stop:1 $surface_alt);
}
QFrame#panel, QFrame#filterBar, QFrame#libraryHeader {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 $surface_alt, stop:1 $surface);
    border: 1px solid $border;
}
QFrame#statusCard {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 $surface_alt, stop:0.55 $surface, stop:1 $bg_alt);
    border: 1px solid $border_strong;
}
QFrame#selectionBar {
    background-color: $surface_glass;
    border: 1px solid $accent_border;
}
QFrame#selectionBar QPushButton {
    background-color: $surface_alt;
    border-color: $border;
    color: $text;
}
QFrame#selectionBar QPushButton:hover {
    background-color: $bg_hover;
    border-color: $accent_bright;
}
QFrame#playerStage {
    background-color: $bg_dark;
    border: 1px solid $border;
}
QFrame#controlBar {
    background-color: $surface_glass;
    border: 1px solid $border;
}
QFrame#dialogCard, QFrame#settingsCard {
    background-color: $surface;
    border: 1px solid $border;
}
QTabWidget::pane {
    background-color: $surface;
    border: 1px solid $border;
}
QTabBar::tab {
    background-color: $surface_alt;
    color: $muted;
    border: 1px solid $border;
}
QTabBar::tab:hover {
    background-color: $surface_hover;
    color: $text;
    border-color: $accent_bright;
}
QTabBar::tab:selected {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:1 $accent_dark);
    color: $accent_text;
    border: 1px solid $accent_bright;
}
QLabel#title, QLabel#libraryTitle, QLabel#playerTitle,
QLabel#playerTime, QLabel#sectionTitle {
    color: $text;
}
QLabel#eyebrow, QLabel#statusEyebrow, QLabel#playerBrand {
    color: $accent_bright;
}
QLabel#brandSubtitle, QLabel#subtitle, QLabel#statusMessage,
QLabel#statusMeta, QLabel#dialogIntro, QLabel#dialogHint,
QLabel#playerMeta, QLabel#playerStatus, QLabel#playerTitle {
    color: $muted;
}
QLabel#profileBadge {
    background-color: $accent_soft;
    border: 1px solid $accent_soft_border;
    color: $accent_bright;
}
QLabel#hotkeyBadge {
    background-color: $surface_alt;
    border: 1px solid $border_strong;
    color: $accent_bright;
}
QLabel#countPill {
    background-color: $accent_soft;
    border: 1px solid $accent_soft_border;
    color: $text;
}
QLabel#toast {
    background-color: $surface_glass;
    border: 1px solid $accent_border;
    color: $text;
}
QLabel#toast[kind="error"] {
    background-color: $danger_bg;
    border-color: $danger_border;
    color: $danger_text;
}
QLabel#toast[kind="success"] {
    background-color: $accent_soft;
    border-color: $accent_border;
    color: $text;
}
QPushButton {
    background-color: $surface_alt;
    border: 1px solid $border;
    color: $text;
}
QPushButton:hover {
    background-color: $surface_hover;
    border-color: $accent_bright;
}
QPushButton:pressed {
    background-color: $bg_pressed;
}
QPushButton:disabled {
    color: $disabled_text;
    border-color: $border_soft;
    background-color: $surface_disabled;
}
QPushButton:checked {
    background-color: $accent_soft;
    border-color: $accent_bright;
    color: $text;
}
QPushButton#primary, QPushButton#saveClipButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:0.6 $accent, stop:1 $accent_dark);
    border: 1px solid $accent_bright;
    color: $accent_text;
}
QPushButton#primary:hover, QPushButton#saveClipButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:1 $accent);
    border-color: $text;
}
QPushButton#primary:pressed, QPushButton#saveClipButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent, stop:1 $accent_dark);
}
QPushButton#primary:disabled, QPushButton#saveClipButton:disabled {
    background: $surface_disabled;
    border-color: $border_soft;
    color: $disabled_text;
}
QPushButton#playPill, QPushButton#playerPrimary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:1 $accent_dark);
    border: 1px solid $accent_bright;
    color: $accent_text;
}
QPushButton#playPill:hover, QPushButton#playerPrimary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:1 $accent);
    border-color: $text;
}
QPushButton#playPill:disabled, QPushButton#playerPrimary:disabled {
    background: $surface_disabled;
    border-color: $border_soft;
    color: $disabled_text;
}
QPushButton#stagePlayButton {
    color: $accent_text;
    background: qradialgradient(cx:0.35, cy:0.3, radius:0.95,
        stop:0 $accent_bright, stop:0.6 $accent, stop:1 $bg_dark);
    border: 1px solid $accent_bright;
}
QPushButton#stagePlayButton:hover {
    background: qradialgradient(cx:0.35, cy:0.3, radius:0.95,
        stop:0 $accent, stop:0.6 $accent_bright, stop:1 $surface);
    border-color: $text;
}
QPushButton#playerButton {
    background-color: $surface_alt;
    border: 1px solid $border;
    color: $text;
}
QPushButton#playerButton:hover {
    background-color: $surface_hover;
    border-color: $accent_bright;
}
QPushButton#playerButton:checked {
    background-color: $accent_soft;
    border-color: $accent_bright;
    color: $text;
}
QPushButton#iconButton {
    background-color: $surface_alt;
    border: 1px solid $border;
    color: $text;
}
QPushButton#iconButton:hover {
    background-color: $surface_hover;
    border-color: $accent_bright;
}
QPushButton#captureButton {
    background-color: $surface_alt;
    border: 1px solid $border;
    color: $text;
}
QPushButton#captureButton:hover {
    background-color: $surface_hover;
    border-color: $accent_bright;
}
QPushButton#dangerButton {
    background-color: $danger_bg;
    border: 1px solid $danger_border;
    color: $danger_text;
}
QPushButton#dangerButton:hover {
    background-color: $surface_hover;
    border-color: $danger_border;
}
QPushButton#chip {
    background-color: $surface;
    border: 1px solid $border;
    color: $text;
}
QPushButton#chip:hover {
    background-color: $surface_hover;
    border-color: $accent_bright;
    color: $text;
}
QPushButton#chip:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:1 $accent_dark);
    border: 1px solid $accent_bright;
    color: $accent_text;
}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: $bg_input;
    border: 1px solid $border;
    color: $text;
    selection-background-color: $accent;
    selection-color: $accent_text;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: $accent_bright;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid $accent_bright;
    background-color: $surface;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    color: $disabled_text;
    background-color: $surface_disabled;
    border-color: $border_soft;
}
QLineEdit#searchEdit, QComboBox#sortCombo {
    background-color: $bg_input;
    border: 1px solid $border;
    color: $text;
}
QLineEdit#searchEdit:focus, QComboBox#sortCombo:hover {
    border-color: $accent_bright;
    background-color: $surface;
}
QComboBox QAbstractItemView {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    selection-background-color: $accent_soft;
    selection-color: $text;
}
QCheckBox {
    color: $text;
}
QCheckBox::indicator {
    background-color: $bg_input;
    border: 1px solid $border;
}
QCheckBox::indicator:hover {
    border-color: $accent_bright;
}
QCheckBox::indicator:checked {
    background-color: $accent;
    border: 2px solid $accent_bright;
}
QSlider::groove:horizontal {
    background-color: $bg_input;
    border: 1px solid $border;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:1 $accent_dark);
}
QSlider::handle:horizontal {
    background-color: $text;
    border: 2px solid $accent_bright;
}
QSlider::handle:horizontal:hover {
    background-color: #ffffff;
    border-color: $accent_bright;
}
QProgressBar#busyProgress {
    background-color: $bg_input;
    border: 1px solid $border;
}
QProgressBar#busyProgress::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 $accent_bright, stop:1 $accent_dark);
}
QScrollBar:vertical {
    background: transparent;
}
QScrollBar::handle:vertical {
    background-color: $surface_hover;
}
QScrollBar::handle:vertical:hover {
    background-color: $accent_bright;
}
QScrollBar::handle:horizontal {
    background-color: $surface_hover;
}
QScrollBar::handle:horizontal:hover {
    background-color: $accent_bright;
}
QMenu {
    background-color: $surface;
    border: 1px solid $border;
    color: $text;
}
QMenu::item:selected {
    background-color: $accent_soft;
    color: $text;
}
QMenu::item:disabled {
    color: $disabled_text;
}
QMenu::separator {
    background-color: $border;
}
QStatusBar {
    background-color: $bg_dark;
    color: $muted;
    border-top: 1px solid $border;
}
QToolTip {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $accent_border;
}
QListWidget#profileList {
    background-color: $bg_input;
    border: 1px solid $border;
    color: $text;
}
QListWidget#profileList::item:selected {
    background-color: $accent_soft;
    color: $text;
}
QListWidget#profileList::item:hover {
    background-color: $surface_hover;
}
QListWidget#clipGrid::item:selected {
    background: transparent;
    border: none;
}
QScrollArea#settingsScroll, QScrollArea#settingsScroll > QWidget > QWidget {
    background: transparent;
    border: none;
}
QWidget#filterBarInner, QWidget#clipGridContainer {
    background: transparent;
}
"""

def _fallback_palette() -> dict:
    palette = dict(WINDOWS_THEME_DEFAULTS)
    palette.update(
        {
            "accent_bright": "#60a5fa",
            "accent_dark": "#1d4ed8",
            "accent_text": "#ffffff",
            "accent_soft": "#0d2038",
            "background_dark": "#04070d",
            "surface_hover": "#172740",
            "header_bg": "#0a1320",
            "muted": "#7f95b3",
            "border": "#1c3049",
            "icon_path": "",
            "background_image": "",
            "theme_dir": str(paths.theme_dir()),
            "manifest_exists": False,
        }
    )
    return palette


def _default_palette() -> dict:
    global _DEFAULT_PALETTE_CACHE
    if _DEFAULT_PALETTE_CACHE is None:
        if _theme_config is not None:
            try:
                _DEFAULT_PALETTE_CACHE = _theme_config.load_theme(
                    Path("__clippiz_missing_theme__"),
                    defaults=WINDOWS_THEME_DEFAULTS,
                )
            except Exception:
                _DEFAULT_PALETTE_CACHE = _fallback_palette()
        else:
            _DEFAULT_PALETTE_CACHE = _fallback_palette()
    return _DEFAULT_PALETTE_CACHE


def ensure_theme_folder() -> bool:
    """Create the Windows theme folder/templates without overwriting files."""
    if _theme_config is None:
        return False
    try:
        return bool(
            _theme_config.ensure_theme_folder(
                paths.theme_dir(), defaults=WINDOWS_THEME_DEFAULTS
            )
        )
    except Exception:
        return False


def _palette_cache_key(folder: Path) -> tuple:
    manifest = folder / (
        _theme_config.THEME_MANIFEST_NAME
        if _theme_config is not None
        else "theme.json"
    )
    try:
        stat = manifest.stat()
        return (str(folder), int(stat.st_mtime_ns), int(stat.st_size))
    except OSError:
        return (str(folder), 0, 0)


def _load_palette(folder: Path) -> dict:
    if _theme_config is not None:
        try:
            return _theme_config.load_theme(
                folder, defaults=WINDOWS_THEME_DEFAULTS
            )
        except Exception:
            return _fallback_palette()
    return _fallback_palette()


def active_theme() -> dict:
    """Return the active Windows theme palette (cached until JSON changes)."""
    global _ACTIVE_PALETTE, _ACTIVE_PALETTE_KEY
    folder = paths.theme_dir()
    key = _palette_cache_key(folder)
    if _ACTIVE_PALETTE is None or _ACTIVE_PALETTE_KEY != key:
        _ACTIVE_PALETTE = _load_palette(folder)
        _ACTIVE_PALETTE_KEY = key
    return _ACTIVE_PALETTE


def active_app_name() -> str:
    return str(active_theme().get("app_name") or "Clippiz")


def active_icon_path() -> Path:
    custom = str(active_theme().get("icon_path") or "")
    if custom:
        candidate = Path(custom)
        if candidate.is_file():
            return candidate
    return paths.assets_dir() / "clippiz.svg"


def _custom_icon_path() -> Path | None:
    custom = str(active_theme().get("icon_path") or "")
    if custom:
        candidate = Path(custom)
        if candidate.is_file():
            return candidate
    return None


def _colors_custom(palette: dict) -> bool:
    default = _default_palette()
    return any(
        str(palette.get(key) or "") != str(default.get(key) or "")
        for key in _THEME_COLOR_KEYS
    )


def _custom_theme_active() -> bool:
    return _colors_custom(active_theme())


def _dynamic_override_qss(palette: dict) -> str:
    tc = _theme_config
    if tc is None:
        return ""
    p = palette
    accent = p["accent"]
    accent_bright = p["accent_bright"]
    accent_dark = p["accent_dark"]
    accent_text = p["accent_text"]
    bg = p["background"]
    bg_alt = p["background_alt"]
    bg_dark = p["background_dark"]
    surface = p["surface"]
    surface_alt = p["surface_alt"]
    surface_hover = p["surface_hover"]
    header = p["header_bg"]
    text = p["text"]
    muted = p["muted"]
    border = p["border"]
    accent_soft = p["accent_soft"]
    mapping = {
        "accent": accent,
        "accent_bright": accent_bright,
        "accent_dark": accent_dark,
        "accent_text": accent_text,
        "accent_text_soft": tc.rgba(accent_text, 0.78),
        "accent_soft": accent_soft,
        "accent_soft_border": tc.rgba(accent_bright, 0.42),
        "accent_border": tc.rgba(accent_bright, 0.58),
        "accent_glow": tc.rgba(accent_dark, 0.34),
        "bg": bg,
        "bg_alt": bg_alt,
        "bg_dark": bg_dark,
        "bg_input": tc.blend(bg, surface, 0.38),
        "bg_hover": tc.blend(surface_alt, accent, 0.10),
        "bg_pressed": tc.blend(bg, surface, 0.20),
        "header": header,
        "surface": surface,
        "surface_alt": surface_alt,
        "surface_hover": surface_hover,
        "surface_glass": tc.rgba(surface, 0.94),
        "surface_glass_soft": tc.rgba(surface_alt, 0.72),
        "surface_disabled": tc.blend(bg, surface, 0.18),
        "text": text,
        "muted": muted,
        "border": border,
        "border_soft": tc.rgba(border, 0.62),
        "border_strong": tc.rgba(accent_bright, 0.32),
        "danger_bg": tc.blend(surface, "#e11d48", 0.22),
        "danger_border": tc.rgba("#fb7185", 0.48),
        "danger_text": "#ffd4dc",
        "disabled_text": tc.blend(muted, bg, 0.35),
    }
    template = _DYNAMIC_QSS_TEMPLATE
    try:
        return Template(template).substitute(mapping)
    except (KeyError, ValueError):
        return ""


def stylesheet_for_palette(palette: dict | None = None) -> str:
    palette = active_theme() if palette is None else palette
    if not _colors_custom(palette):
        return STYLESHEET
    overrides = _dynamic_override_qss(palette)
    return STYLESHEET + ("\n" + overrides if overrides else "")


def active_stylesheet() -> str:
    return stylesheet_for_palette(active_theme())


def reload_theme(app=None) -> dict:
    """Reload theme.json/assets and apply them to the running QApplication."""
    global _ACTIVE_PALETTE, _ACTIVE_PALETTE_KEY, _BACKGROUND_PIXMAP_CACHE
    ensure_theme_folder()
    _BACKGROUND_PIXMAP_CACHE = None
    folder = paths.theme_dir()
    _ACTIVE_PALETTE = _load_palette(folder)
    _ACTIVE_PALETTE_KEY = _palette_cache_key(folder)
    target = app if app is not None else QApplication.instance()
    if target is not None:
        _apply_current_theme(target)
    return _ACTIVE_PALETTE


def _apply_current_theme(app: QApplication) -> None:
    palette_data = active_theme()
    default_colors = not _colors_custom(palette_data)
    palette = QPalette()
    if default_colors:
        palette.setColor(QPalette.ColorRole.Window, QColor("#070c16"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#eaf2ff"))
        palette.setColor(QPalette.ColorRole.Base, QColor("#0a1423"))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#0e1a2d"))
        palette.setColor(QPalette.ColorRole.Text, QColor("#eaf2ff"))
        palette.setColor(QPalette.ColorRole.Button, QColor("#101e33"))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor("#eaf2ff"))
        palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
        palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#12243a"))
        palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#eff6ff"))
        palette.setColor(QPalette.ColorRole.Highlight, QColor("#2563eb"))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#687d99"))
    else:
        palette.setColor(QPalette.ColorRole.Window, QColor(palette_data["background"]))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(palette_data["text"]))
        palette.setColor(QPalette.ColorRole.Base, QColor(palette_data["surface"]))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor(palette_data["surface_alt"]))
        palette.setColor(QPalette.ColorRole.Text, QColor(palette_data["text"]))
        palette.setColor(QPalette.ColorRole.Button, QColor(palette_data["surface_alt"]))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(palette_data["text"]))
        palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
        palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(palette_data["surface_alt"]))
        palette.setColor(QPalette.ColorRole.ToolTipText, QColor(palette_data["text"]))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(palette_data["accent"]))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor(palette_data["accent_text"]))
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(palette_data["muted"]))
    app.setPalette(palette)
    app.setStyleSheet(stylesheet_for_palette(palette_data))
    app.setWindowIcon(app_icon())
    try:
        app.setApplicationDisplayName(
            str(palette_data.get("app_name") or "Clippiz")
        )
    except Exception:
        pass


def _background_pixmap(path: str) -> QPixmap | None:
    global _BACKGROUND_PIXMAP_CACHE
    if not path:
        return None
    try:
        stat = Path(path).stat()
        key = (path, str(stat.st_mtime_ns), str(stat.st_size))
    except OSError:
        return None
    if _BACKGROUND_PIXMAP_CACHE is not None and _BACKGROUND_PIXMAP_CACHE[0] == key:
        cached = _BACKGROUND_PIXMAP_CACHE[1]
        return cached if not cached.isNull() else None
    pixmap = QPixmap(path)
    if pixmap.isNull():
        _BACKGROUND_PIXMAP_CACHE = (key, QPixmap())
        return None
    _BACKGROUND_PIXMAP_CACHE = (key, pixmap)
    return pixmap


def app_icon() -> QIcon:
    custom = _custom_icon_path()
    if custom is not None:
        icon = QIcon(str(custom))
        if not icon.isNull():
            return icon
    icon = QIcon(str(paths.assets_dir() / "clippiz.svg"))
    if not icon.isNull():
        return icon
    palette = active_theme()
    pixmap = QPixmap(64, 64)
    pixmap.fill(QColor(str(palette.get("background") or "#0b1420")))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(str(palette.get("text") or "#e6edf7")))
    painter.drawPolygon(
        QPolygon([QPoint(24, 16), QPoint(24, 48), QPoint(48, 32)])
    )
    painter.end()
    return QIcon(pixmap)


def logo_pixmap(size: int = 34) -> QPixmap:
    custom = _custom_icon_path()
    source = custom if custom is not None else paths.assets_dir() / "clippiz.svg"
    pixmap = QPixmap(str(source))
    if pixmap.isNull():
        pixmap = app_icon().pixmap(size, size)
    if pixmap.isNull():
        return pixmap
    return pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def brand_pixmap(size: int = 42) -> QPixmap:
    """Rounded gradient brand tile with the active logo/icon."""
    palette = active_theme()
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(1, 1, size - 2, size - 2)
    gradient = QLinearGradient(0, 0, size, size)
    if _colors_custom(palette):
        gradient.setColorAt(0.0, QColor(str(palette["accent_bright"])))
        gradient.setColorAt(0.55, QColor(str(palette["accent"])))
        gradient.setColorAt(1.0, QColor(str(palette["accent_dark"])))
        border = QColor(str(palette["accent_bright"]))
        border.setAlpha(160)
    else:
        gradient.setColorAt(0.0, QColor("#2563eb"))
        gradient.setColorAt(0.55, QColor("#1d4f8f"))
        gradient.setColorAt(1.0, QColor("#0f2b45"))
        border = QColor(147, 197, 253, 150)
    path = QPainterPath()
    path.addRoundedRect(rect, size * 0.28, size * 0.28)
    painter.fillPath(path, QBrush(gradient))
    painter.setPen(QPen(border, 1.2))
    painter.drawPath(path)
    logo = logo_pixmap(int(size * 0.66))
    if not logo.isNull():
        x = (size - logo.width()) // 2
        y = (size - logo.height()) // 2
        painter.drawPixmap(x, y, logo)
    painter.end()
    return pixmap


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


def category_accent(color_key: str) -> str:
    """Hex accent color for a category color key."""
    return _CATEGORY_HEX.get(str(color_key), "#2f69ad")


def repolish(widget: QWidget) -> None:
    """Re-apply the active stylesheet after changing objectName/properties."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def set_dynamic_property(widget: QWidget, name: str, value) -> None:
    """Set a Qt stylesheet property and repolish the widget."""
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def category_swatch_icon(color_key: str, icon_key: str = "folder") -> QIcon:
    """Small colored category swatch with the category icon glyph."""
    color = QColor(_CATEGORY_HEX.get(str(color_key), "#2f69ad"))
    pixmap = QPixmap(18, 18)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(QRect(1, 1, 16, 16), 5, 5)
    custom = _custom_icon_path() if str(icon_key) == "folder" else None
    drew_custom = False
    if custom is not None:
        icon = QIcon(str(custom))
        if not icon.isNull():
            custom_pix = icon.pixmap(13, 13)
            if not custom_pix.isNull():
                painter.drawPixmap(2, 2, custom_pix.scaled(
                    14, 14,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                ))
                drew_custom = True
    if not drew_custom:
        painter.setPen(QColor("#ffffff"))
        font = QFont()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        glyph = _CATEGORY_GLYPHS.get(str(icon_key), "▸")
        painter.drawText(QRect(1, 1, 16, 16), Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return QIcon(pixmap)


def add_shadow(
    widget: QWidget,
    *,
    blur: float = 28.0,
    y_offset: float = 8.0,
    alpha: int = 125,
) -> QGraphicsDropShadowEffect:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(float(blur))
    effect.setOffset(0.0, float(y_offset))
    effect.setColor(QColor(0, 4, 12, int(alpha)))
    widget.setGraphicsEffect(effect)
    return effect


class AmbientWidget(QWidget):
    """Root canvas painting the deep navy ambient gradient."""

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect()
        palette = active_theme()
        custom = _colors_custom(palette)
        bg_image = str(palette.get("background_image") or "")
        pixmap = _background_pixmap(bg_image) if bg_image else None
        if pixmap is not None:
            scaled = pixmap.scaled(
                rect.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (rect.width() - scaled.width()) // 2
            y = (rect.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)

        if custom or pixmap is not None:
            bg = str(palette.get("background") or "#070c16")
            bg_alt = str(palette.get("background_alt") or "#0e1b30")
            bg_dark = str(
                palette.get("background_dark")
                or (palette.get("background") if custom else "#050911")
                or "#050911"
            )
            if pixmap is None:
                stops = [
                    QColor(bg_dark),
                    QColor(bg),
                    QColor(bg_alt),
                ]
            else:
                stops = [QColor(bg_dark), QColor(bg), QColor(bg_alt)]
                for color, alpha in zip(stops, (205, 178, 170)):
                    color.setAlpha(alpha)
            gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
            gradient.setColorAt(0.0, stops[0])
            gradient.setColorAt(0.45, stops[1])
            gradient.setColorAt(1.0, stops[2])
            painter.fillRect(rect, gradient)
            accent = QColor(str(palette.get("accent") or "#3b82f6"))
            accent_alpha = accent
            accent_alpha.setAlpha(46)
            accent_mid = QColor(accent)
            accent_mid.setAlpha(18)
            accent_end = QColor(accent)
            accent_end.setAlpha(0)
            glow = QRadialGradient(
                QPointF(rect.width() * 0.82, rect.height() * 0.08),
                max(rect.width(), rect.height()) * 0.65,
            )
            glow.setColorAt(0.0, accent_alpha)
            glow.setColorAt(0.45, accent_mid)
            glow.setColorAt(1.0, accent_end)
            painter.fillRect(rect, glow)
        else:
            gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
            gradient.setColorAt(0.0, QColor("#050911"))
            gradient.setColorAt(0.45, QColor("#08111f"))
            gradient.setColorAt(1.0, QColor("#0e1d33"))
            painter.fillRect(rect, gradient)
            glow = QRadialGradient(
                QPointF(rect.width() * 0.82, rect.height() * 0.08),
                max(rect.width(), rect.height()) * 0.65,
            )
            glow.setColorAt(0.0, QColor(45, 130, 220, 46))
            glow.setColorAt(0.45, QColor(25, 75, 140, 18))
            glow.setColorAt(1.0, QColor(8, 16, 28, 0))
            painter.fillRect(rect, glow)
        painter.end()


class ClipListWidget(QListWidget):
    """QListWidget with a painted empty state and hover-aware delegate."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._empty_title = "No clips yet"
        self._empty_subtitle = "Save a clip to see it here."
        self.setObjectName("clipGrid")
        self.setMouseTracking(True)
        self.viewport().setAttribute(
            Qt.WidgetAttribute.WA_Hover, True
        )

    def set_empty_state(self, title: str, subtitle: str) -> None:
        self._empty_title = str(title)
        self._empty_subtitle = str(subtitle)
        self.viewport().update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().paintEvent(event)
        if self.count() != 0:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.viewport().rect()
        center_x = rect.width() / 2.0
        center_y = rect.height() / 2.0 - 20.0
        palette = active_theme()
        custom = _colors_custom(palette)
        tc = _theme_config
        if custom and tc is not None:
            circle_fill = QColor(tc.blend(palette["surface"], palette["accent"], 0.16))
            circle_border = QColor(palette["accent_bright"])
            circle_border.setAlpha(180)
            glyph_color = QColor(palette["text"])
            title_color = QColor(palette["text"])
            sub_color = QColor(palette["muted"])
        else:
            circle_fill = QColor(13, 27, 46, 235)
            circle_border = QColor(74, 125, 184, 180)
            glyph_color = QColor("#dbeafe")
            title_color = QColor("#edf5ff")
            sub_color = QColor("#8fa3bf")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(circle_fill)
        painter.drawEllipse(QPointF(center_x, center_y), 38, 38)
        painter.setPen(QPen(circle_border, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(center_x, center_y), 38, 38)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glyph_color)
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(center_x - 8, center_y - 12),
                    QPointF(center_x - 8, center_y + 12),
                    QPointF(center_x + 12, center_y),
                ]
            )
        )
        title_font = QFont(self.font())
        title_font.setPointSizeF(max(12.0, title_font.pointSizeF() + 3.0))
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(title_color)
        title_rect = QRect(
            int(rect.left() + 24),
            int(center_y + 52),
            int(rect.width() - 48),
            30,
        )
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            self._empty_title,
        )
        sub_font = QFont(self.font())
        sub_font.setPointSizeF(max(9.0, sub_font.pointSizeF()))
        painter.setFont(sub_font)
        painter.setPen(sub_color)
        sub_rect = QRect(
            int(rect.left() + 40),
            int(title_rect.bottom() + 4),
            int(rect.width() - 80),
            46,
        )
        painter.drawText(
            sub_rect,
            Qt.AlignmentFlag.AlignHCenter
            | Qt.AlignmentFlag.AlignTop
            | Qt.TextFlag.TextWordWrap,
            self._empty_subtitle,
        )
        painter.end()


class ClipCardDelegate(QStyledItemDelegate):
    """Paints rich rounded clip cards with a compact action strip."""

    actionTriggered = Signal(object, str)

    CARD_MARGIN = 6
    THUMB_RADIUS = 15.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hover_action: tuple[str, str] | None = None

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 (Qt API)
        return QSize(304, 296)

    @staticmethod
    def _elide(text: str, metrics: QFontMetrics, width: int) -> str:
        return metrics.elidedText(
            str(text or ""), Qt.TextElideMode.ElideMiddle, max(10, int(width))
        )

    @classmethod
    def _card_geometry(cls, option_rect):
        margin = cls.CARD_MARGIN
        card = QRectF(option_rect.adjusted(margin, margin, -margin, -margin))
        thumb_h = min(
            int(card.width() * 9 / 16),
            max(96, int(card.height() - 118)),
        )
        thumb = QRectF(card.left(), card.top(), card.width(), thumb_h)
        action_h = 24.0
        action_y = card.bottom() - action_h - 10.0
        play = QRectF(card.left() + 12.0, action_y, 72.0, action_h)
        more = QRectF(card.right() - 12.0 - action_h, action_y, action_h, action_h)
        trim = QRectF(more.left() - 6.0 - action_h, action_y, action_h, action_h)
        fav = QRectF(trim.left() - 6.0 - action_h, action_y, action_h, action_h)
        name = QRectF(
            card.left() + 13.0, thumb.bottom() + 9.0, card.width() - 26.0, 19.0
        )
        meta = QRectF(
            card.left() + 13.0, name.bottom() + 2.0, card.width() - 26.0, 15.0
        )
        check = QRectF(thumb.right() - 29.0, thumb.top() + 9.0, 20.0, 20.0)
        return {
            "card": card,
            "thumb": thumb,
            "play": play,
            "fav": fav,
            "trim": trim,
            "more": more,
            "name": name,
            "meta": meta,
            "check": check,
        }

    def _action_at(self, pos, geometry):
        for name in ("play", "fav", "trim", "more"):
            if geometry[name].contains(pos):
                return name
        return ""

    def editorEvent(self, event, model, option, index):  # noqa: N802 (Qt API)
        event_type = event.type()
        if event_type in (
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonPress,
        ):
            pos = QPointF(event.position())
            geometry = self._card_geometry(option.rect)
            if event_type == QEvent.Type.MouseButtonPress:
                if geometry["check"].contains(pos) or self._action_at(
                    pos, geometry
                ):
                    return True
                return False
            path = str(index.data(Qt.ItemDataRole.UserRole) or "")
            if geometry["check"].contains(pos):
                view = self.parent()
                item = view.itemFromIndex(index) if view is not None else None
                if item is not None:
                    view.setCurrentItem(item)
                    item.setSelected(not item.isSelected())
                return True
            action = self._action_at(pos, geometry)
            if action and path:
                mapping = {"fav": "favorite", "more": "menu"}
                self.actionTriggered.emit(path, mapping.get(action, action))
                return True
        return super().editorEvent(event, model, option, index)

    def paint(self, painter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        geometry = self._card_geometry(option.rect)
        card = geometry["card"]
        thumb = geometry["thumb"]
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        favorite = bool(index.data(ROLE_FAVORITE))
        palette = active_theme()
        custom_colors = _colors_custom(palette)
        tc = _theme_config
        if custom_colors and tc is not None:
            colors = {
                "selected0": QColor(tc.blend(palette["surface_alt"], palette["accent"], 0.26)),
                "selected1": QColor(tc.blend(palette["surface"], palette["accent"], 0.16)),
                "selected2": QColor(palette["surface"]),
                "hover0": QColor(palette["surface_hover"]),
                "hover1": QColor(tc.blend(palette["surface"], palette["surface_hover"], 0.5)),
                "normal0": QColor(palette["surface_alt"]),
                "normal1": QColor(palette["surface"]),
                "border_selected": QColor(palette["accent_bright"]),
                "border_hover": QColor(tc.blend(palette["border"], palette["accent_bright"], 0.55)),
                "border_normal": QColor(palette["border"]),
                "glow0": QColor(palette["accent_bright"]),
                "glow1": QColor(palette["accent"]),
                "placeholder0": QColor(palette["surface_alt"]),
                "placeholder1": QColor(palette["surface"]),
                "placeholder2": QColor(palette["background_dark"]),
                "placeholder_pen": QColor(palette["accent_bright"]),
                "placeholder_wave": QColor(palette["accent_bright"]),
                "play_halo_pen": QColor(palette["accent_bright"]),
                "play_halo_brush": QColor(palette["accent"]),
                "play_rim": QColor(palette["text"]),
                "play_g0": QColor(palette["accent_bright"]),
                "play_g1": QColor(palette["accent_dark"]),
                "play_g2": QColor(palette["background_dark"]),
                "play_icon": QColor(palette["accent_text"]),
                "duration_fill": QColor(palette["background_dark"]),
                "duration_ink": QColor(palette["text"]),
                "check_border_sel": QColor(palette["accent_bright"]),
                "check_border_unsel": QColor(palette["muted"]),
                "check_bg_sel": QColor(palette["accent"]),
                "check_bg_unsel": QColor(palette["background_dark"]),
                "check_mark": QColor(palette["accent_text"]),
                "name_ink": QColor(palette["text"]),
                "meta_ink": QColor(palette["muted"]),
                "playpill0": QColor(palette["accent_bright"]),
                "playpill1": QColor(palette["accent_dark"]),
                "playpill_hover0": QColor(tc.lighten(palette["accent_bright"], 0.12)),
                "playpill_hover1": QColor(palette["accent"]),
                "playpill_border": QColor(palette["accent_bright"]),
                "play_icon_text": QColor(palette["accent_text"]),
                "btn_fill": QColor(palette["surface_alt"]),
                "btn_border": QColor(tc.blend(palette["border"], palette["accent_bright"], 0.25)),
                "btn_ink": QColor(palette["text"] if hovered else palette["muted"]),
            }
            colors["glow0"].setAlpha(170)
            colors["glow1"].setAlpha(130)
            colors["placeholder_pen"].setAlpha(110)
            colors["placeholder_wave"].setAlpha(95)
            colors["play_halo_pen"].setAlpha(170)
            colors["play_halo_brush"].setAlpha(115)
            colors["play_rim"].setAlpha(175)
            colors["play_g0"].setAlpha(205)
            colors["play_g1"].setAlpha(195)
            colors["play_g2"].setAlpha(205)
            colors["duration_fill"].setAlpha(212)
            colors["check_border_unsel"].setAlpha(170)
            colors["check_bg_unsel"].setAlpha(185)
            colors["playpill_border"].setAlpha(150)
            colors["btn_fill"].setAlpha(225 if hovered else 195)
            colors["btn_border"].setAlpha(210)
        else:
            colors = {
                "selected0": QColor("#15304f"),
                "selected1": QColor("#0f2138"),
                "selected2": QColor("#0b1729"),
                "hover0": QColor("#122640"),
                "hover1": QColor("#0b182b"),
                "normal0": QColor("#101d31"),
                "normal1": QColor("#0a1423"),
                "border_selected": QColor("#5aa8ff"),
                "border_hover": QColor("#3b6c9f"),
                "border_normal": QColor("#1d3149"),
                "glow0": QColor(96, 165, 250, 150),
                "glow1": QColor(45, 212, 191, 120),
                "placeholder0": QColor("#152b45"),
                "placeholder1": QColor("#0c1a2d"),
                "placeholder2": QColor("#081321"),
                "placeholder_pen": QColor(96, 150, 212, 110),
                "placeholder_wave": QColor(122, 170, 228, 90),
                "play_halo_pen": QColor(180, 224, 255, 170),
                "play_halo_brush": QColor(26, 69, 120, 110),
                "play_rim": QColor(220, 238, 255, 175),
                "play_g0": QColor(68, 126, 196, 205),
                "play_g1": QColor(19, 45, 79, 195),
                "play_g2": QColor(7, 17, 31, 205),
                "play_icon": QColor("#f5faff"),
                "duration_fill": QColor(4, 10, 19, 212),
                "duration_ink": QColor("#eef6ff"),
                "check_border_sel": QColor("#9bd4ff"),
                "check_border_unsel": QColor(196, 216, 240, 170),
                "check_bg_sel": QColor("#2563eb"),
                "check_bg_unsel": QColor(8, 17, 30, 180),
                "check_mark": QColor("#ffffff"),
                "name_ink": QColor("#f3f8ff"),
                "meta_ink": QColor("#8ea4c0"),
                "playpill0": QColor("#2563eb"),
                "playpill1": QColor("#1993c9"),
                "playpill_hover0": QColor("#3b78f4"),
                "playpill_hover1": QColor("#29b4df"),
                "playpill_border": QColor(130, 196, 255, 150),
                "play_icon_text": QColor("#ffffff"),
                "btn_fill": QColor(13, 28, 49, 225 if hovered else 195),
                "btn_border": QColor(47, 82, 122, 210),
                "btn_ink": QColor("#b8d4f4" if hovered else "#96b2d2"),
            }

        # Soft drop shadow under the card.
        shadow_rect = QRectF(card).translated(0.0, 4.0)
        shadow_path = QPainterPath()
        shadow_path.addRoundedRect(shadow_rect, 17.0, 17.0)
        painter.fillPath(shadow_path, QColor(0, 3, 10, 95 if hovered else 70))

        card_path = QPainterPath()
        card_path.addRoundedRect(card, 16.0, 16.0)
        background = QLinearGradient(card.topLeft(), card.bottomRight())
        if selected:
            background.setColorAt(0.0, colors["selected0"])
            background.setColorAt(0.55, colors["selected1"])
            background.setColorAt(1.0, colors["selected2"])
        elif hovered:
            background.setColorAt(0.0, colors["hover0"])
            background.setColorAt(1.0, colors["hover1"])
        else:
            background.setColorAt(0.0, colors["normal0"])
            background.setColorAt(1.0, colors["normal1"])
        painter.fillPath(card_path, QBrush(background))
        if selected:
            border_color = colors["border_selected"]
            border_width = 1.8
        elif hovered:
            border_color = colors["border_hover"]
            border_width = 1.2
        else:
            border_color = colors["border_normal"]
            border_width = 1.0
        painter.setPen(QPen(border_color, border_width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(card_path)
        if selected:
            glow = QLinearGradient(card.topLeft(), card.topRight())
            glow.setColorAt(0.0, colors["glow0"])
            glow.setColorAt(1.0, colors["glow1"])
            painter.setPen(QPen(QBrush(glow), 2.0))
            top_line = QPainterPath()
            top_line.moveTo(card.left() + 18.0, card.top() + 0.5)
            top_line.lineTo(card.right() - 18.0, card.top() + 0.5)
            painter.drawPath(top_line)

        # Thumbnail region with rounded top corners.
        thumb_path = QPainterPath()
        thumb_path.addRoundedRect(thumb, self.THUMB_RADIUS, self.THUMB_RADIUS)
        clip_rect = QPainterPath()
        clip_rect.addRect(thumb)
        clipped = thumb_path.intersected(clip_rect)
        painter.save()
        painter.setClipPath(clipped)

        icon = index.data(Qt.ItemDataRole.DecorationRole)
        thumb_pixmap = (
            icon.pixmap(thumb.size().toSize())
            if isinstance(icon, QIcon) and not icon.isNull()
            else QPixmap()
        )
        if not thumb_pixmap.isNull():
            scaled = thumb_pixmap.scaled(
                thumb.size().toSize(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = int(thumb.left() + (thumb.width() - scaled.width()) // 2)
            y = int(thumb.top() + (thumb.height() - scaled.height()) // 2)
            painter.drawPixmap(x, y, scaled)
        else:
            placeholder = QLinearGradient(thumb.topLeft(), thumb.bottomRight())
            placeholder.setColorAt(0.0, colors["placeholder0"])
            placeholder.setColorAt(0.6, colors["placeholder1"])
            placeholder.setColorAt(1.0, colors["placeholder2"])
            painter.fillRect(thumb, placeholder)
            painter.setPen(QPen(colors["placeholder_pen"], 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            inner = thumb.adjusted(16, 16, -16, -16)
            painter.drawRoundedRect(inner, 10.0, 10.0)
            wave = QPainterPath()
            wave.moveTo(inner.left() + 10, inner.center().y())
            wave.lineTo(inner.left() + 26, inner.center().y() - 11)
            wave.lineTo(inner.left() + 26, inner.center().y() + 11)
            wave.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colors["placeholder_wave"])
            painter.drawPath(wave)

        # Soft scrim for badges and hover contrast.
        scrim = QLinearGradient(
            QPointF(thumb.left(), thumb.top() + thumb.height() * 0.42),
            QPointF(thumb.left(), thumb.bottom()),
        )
        scrim.setColorAt(0.0, QColor(3, 8, 16, 0))
        scrim.setColorAt(1.0, QColor(3, 8, 16, 205))
        painter.fillRect(thumb, scrim)
        top_scrim = QLinearGradient(
            QPointF(thumb.left(), thumb.top()),
            QPointF(thumb.left(), thumb.top() + 58.0),
        )
        top_scrim.setColorAt(0.0, QColor(3, 8, 16, 125))
        top_scrim.setColorAt(1.0, QColor(3, 8, 16, 0))
        painter.fillRect(
            QRectF(thumb.left(), thumb.top(), thumb.width(), 58.0), top_scrim
        )

        # Centered frosted play badge.
        center = QPointF(thumb.center())
        if hovered:
            painter.setPen(QPen(colors["play_halo_pen"], 1.4))
            painter.setBrush(colors["play_halo_brush"])
            painter.drawEllipse(center, 30, 30)
        painter.setPen(QPen(colors["play_rim"], 1.1))
        play_grad = QRadialGradient(QPointF(center.x() - 7, center.y() - 8), 40)
        play_grad.setColorAt(0.0, colors["play_g0"])
        play_grad.setColorAt(0.65, colors["play_g1"])
        play_grad.setColorAt(1.0, colors["play_g2"])
        painter.setBrush(QBrush(play_grad))
        painter.drawEllipse(center, 24, 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colors["play_icon"])
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(center.x() - 6, center.y() - 10),
                    QPointF(center.x() - 6, center.y() + 10),
                    QPointF(center.x() + 10, center.y()),
                ]
            )
        )

        # Category badge top-left.
        category = str(index.data(ROLE_CATEGORY) or "").strip()
        if category:
            glyph = str(index.data(ROLE_GLYPH) or "").strip()
            accent = QColor(str(index.data(ROLE_ACCENT) or "#2f69ad"))
            if not accent.isValid():
                accent = QColor("#2f69ad")
            badge_text = f"{glyph} {category}".strip()
            badge_font = QFont(option.font)
            badge_font.setPointSizeF(max(7.5, badge_font.pointSizeF() - 1.5))
            badge_font.setBold(True)
            painter.setFont(badge_font)
            metrics = QFontMetrics(badge_font)
            available = max(70.0, thumb.width() - 88.0)
            width = min(available, metrics.horizontalAdvance(badge_text) + 20.0)
            badge_rect = QRectF(thumb.left() + 9.0, thumb.top() + 9.0, width, 22.0)
            badge_path = QPainterPath()
            badge_path.addRoundedRect(badge_rect, 9.0, 9.0)
            badge_fill = QColor(accent)
            badge_fill.setAlpha(222)
            painter.fillPath(badge_path, QBrush(badge_fill))
            painter.setPen(QPen(QColor(255, 255, 255, 85), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(badge_path)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                badge_rect.adjusted(8, 0, -7, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self._elide(badge_text, metrics, int(width - 14)),
            )

        # Favorite star marker left of the checkbox.
        if favorite:
            star_center = QPointF(geometry["check"].left() - 16.0, thumb.top() + 19.0)
            painter.setPen(QPen(QColor(251, 191, 36, 195), 1.0))
            painter.setBrush(QColor(19, 27, 39, 205))
            painter.drawEllipse(star_center, 12.5, 12.5)
            star_font = QFont(option.font)
            star_font.setPointSizeF(max(8.5, star_font.pointSizeF()))
            star_font.setBold(True)
            painter.setFont(star_font)
            painter.setPen(QColor("#fbbf24"))
            painter.drawText(
                QRectF(star_center.x() - 12, star_center.y() - 12, 24, 24),
                Qt.AlignmentFlag.AlignCenter,
                "★",
            )

        # Duration badge bottom-right of thumbnail.
        duration = str(index.data(ROLE_DURATION) or "").strip()
        if duration and duration != "--:--":
            dur_font = QFont(option.font)
            dur_font.setPointSizeF(max(7.5, dur_font.pointSizeF() - 1.5))
            dur_font.setBold(True)
            painter.setFont(dur_font)
            metrics = QFontMetrics(dur_font)
            width = metrics.horizontalAdvance(duration) + 16.0
            dur_rect = QRectF(
                thumb.right() - width - 9.0, thumb.bottom() - 28.0, width, 20.0
            )
            dur_path = QPainterPath()
            dur_path.addRoundedRect(dur_rect, 7.0, 7.0)
            painter.fillPath(dur_path, colors["duration_fill"])
            painter.setPen(colors["duration_ink"])
            painter.drawText(dur_rect, Qt.AlignmentFlag.AlignCenter, duration)
        painter.restore()

        # Selection checkbox (round, checked state).
        check = geometry["check"]
        painter.setPen(
            QPen(
                colors["check_border_sel"] if selected else colors["check_border_unsel"],
                1.3,
            )
        )
        painter.setBrush(
            colors["check_bg_sel"] if selected else colors["check_bg_unsel"]
        )
        painter.drawEllipse(check.adjusted(1, 1, -1, -1))
        if selected:
            painter.setPen(QPen(colors["check_mark"], 1.8))
            painter.drawLine(
                QPointF(check.center().x() - 4, check.center().y()),
                QPointF(check.center().x() - 1, check.center().y() + 4),
            )
            painter.drawLine(
                QPointF(check.center().x() - 1, check.center().y() + 4),
                QPointF(check.center().x() + 5, check.center().y() - 4),
            )

        # Card body: filename + metadata.
        name_rect = geometry["name"]
        filename = str(index.data(ROLE_FILENAME) or "")
        if not filename:
            filename = str(
                index.data(Qt.ItemDataRole.DisplayRole) or ""
            ).split("\n")[0]
        name_font = QFont(option.font)
        name_font.setPointSizeF(max(9.2, name_font.pointSizeF()))
        name_font.setBold(True)
        painter.setFont(name_font)
        metrics = QFontMetrics(name_font)
        painter.setPen(colors["name_ink"])
        painter.drawText(
            name_rect.adjusted(0, 0, 0, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._elide(filename, metrics, int(name_rect.width())),
        )

        meta_rect = geometry["meta"]
        meta = str(index.data(ROLE_META) or "").strip()
        if not meta:
            lines = str(index.data(Qt.ItemDataRole.DisplayRole) or "").splitlines()
            meta = lines[1].strip() if len(lines) > 1 else ""
        meta_font = QFont(option.font)
        meta_font.setPointSizeF(max(8.0, meta_font.pointSizeF() - 0.8))
        painter.setFont(meta_font)
        meta_metrics = QFontMetrics(meta_font)
        painter.setPen(colors["meta_ink"])
        painter.drawText(
            meta_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._elide(meta, meta_metrics, int(meta_rect.width())),
        )

        # Compact action strip: gradient Play pill + icon buttons.
        play_rect = geometry["play"]
        play_path = QPainterPath()
        play_path.addRoundedRect(play_rect, play_rect.height() / 2, play_rect.height() / 2)
        play_gradient = QLinearGradient(play_rect.topLeft(), play_rect.topRight())
        if hovered:
            play_gradient.setColorAt(0.0, colors["playpill_hover0"])
            play_gradient.setColorAt(1.0, colors["playpill_hover1"])
        else:
            play_gradient.setColorAt(0.0, colors["playpill0"])
            play_gradient.setColorAt(1.0, colors["playpill1"])
        painter.fillPath(play_path, QBrush(play_gradient))
        painter.setPen(QPen(colors["playpill_border"], 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(play_path)
        play_font = QFont(option.font)
        play_font.setPointSizeF(max(8.0, play_font.pointSizeF() - 1.0))
        play_font.setBold(True)
        painter.setFont(play_font)
        painter.setPen(colors["play_icon_text"])
        painter.drawText(
            play_rect, Qt.AlignmentFlag.AlignCenter, "▶  Play"
        )

        for key, glyph in (
            ("fav", "★" if favorite else "☆"),
            ("trim", "✂"),
            ("more", "⋯"),
        ):
            button_rect = geometry[key]
            button_path = QPainterPath()
            button_path.addRoundedRect(
                button_rect, button_rect.height() / 2, button_rect.height() / 2
            )
            if key == "fav" and favorite:
                fill = QColor(63, 47, 16, 215)
                border = QColor(251, 191, 36, 175)
                ink = QColor("#fbbf24")
            else:
                fill = colors["btn_fill"]
                border = colors["btn_border"]
                ink = colors["btn_ink"]
            painter.fillPath(button_path, QBrush(fill))
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(button_path)
            glyph_font = QFont(option.font)
            glyph_font.setPointSizeF(max(8.0, glyph_font.pointSizeF() - 0.6))
            glyph_font.setBold(True)
            painter.setFont(glyph_font)
            painter.setPen(ink)
            painter.drawText(
                button_rect, Qt.AlignmentFlag.AlignCenter, glyph
            )

        painter.restore()

def apply_theme(app: QApplication) -> None:
    """Create default theme templates and apply the active palette/stylesheet."""
    ensure_theme_folder()
    app.setStyle("Fusion")
    _apply_current_theme(app)
