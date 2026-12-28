"""Dark navy theme, painter helpers, and custom widgets for Clippiz Windows."""
from __future__ import annotations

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


def brand_pixmap(size: int = 42) -> QPixmap:
    """Rounded gradient brand tile with the Clippiz logo."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(1, 1, size - 2, size - 2)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#2563eb"))
    gradient.setColorAt(0.55, QColor("#1d4f8f"))
    gradient.setColorAt(1.0, QColor("#0f2b45"))
    path = QPainterPath()
    path.addRoundedRect(rect, size * 0.28, size * 0.28)
    painter.fillPath(path, QBrush(gradient))
    painter.setPen(QPen(QColor(147, 197, 253, 150), 1.2))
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
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(13, 27, 46, 235))
        painter.drawEllipse(QPointF(center_x, center_y), 38, 38)
        painter.setPen(QPen(QColor(74, 125, 184, 180), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(center_x, center_y), 38, 38)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#dbeafe"))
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
        painter.setPen(QColor("#edf5ff"))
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
        painter.setPen(QColor("#8fa3bf"))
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

        # Soft drop shadow under the card.
        shadow_rect = QRectF(card).translated(0.0, 4.0)
        shadow_path = QPainterPath()
        shadow_path.addRoundedRect(shadow_rect, 17.0, 17.0)
        painter.fillPath(shadow_path, QColor(0, 3, 10, 95 if hovered else 70))

        card_path = QPainterPath()
        card_path.addRoundedRect(card, 16.0, 16.0)
        background = QLinearGradient(card.topLeft(), card.bottomRight())
        if selected:
            background.setColorAt(0.0, QColor("#15304f"))
            background.setColorAt(0.55, QColor("#0f2138"))
            background.setColorAt(1.0, QColor("#0b1729"))
        elif hovered:
            background.setColorAt(0.0, QColor("#122640"))
            background.setColorAt(1.0, QColor("#0b182b"))
        else:
            background.setColorAt(0.0, QColor("#101d31"))
            background.setColorAt(1.0, QColor("#0a1423"))
        painter.fillPath(card_path, QBrush(background))
        if selected:
            border_color = QColor("#5aa8ff")
            border_width = 1.8
        elif hovered:
            border_color = QColor("#3b6c9f")
            border_width = 1.2
        else:
            border_color = QColor("#1d3149")
            border_width = 1.0
        painter.setPen(QPen(border_color, border_width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(card_path)
        if selected:
            glow = QLinearGradient(card.topLeft(), card.topRight())
            glow.setColorAt(0.0, QColor(96, 165, 250, 150))
            glow.setColorAt(1.0, QColor(45, 212, 191, 120))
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
            placeholder.setColorAt(0.0, QColor("#152b45"))
            placeholder.setColorAt(0.6, QColor("#0c1a2d"))
            placeholder.setColorAt(1.0, QColor("#081321"))
            painter.fillRect(thumb, placeholder)
            painter.setPen(QPen(QColor(96, 150, 212, 110), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            inner = thumb.adjusted(16, 16, -16, -16)
            painter.drawRoundedRect(inner, 10.0, 10.0)
            wave = QPainterPath()
            wave.moveTo(inner.left() + 10, inner.center().y())
            wave.lineTo(inner.left() + 26, inner.center().y() - 11)
            wave.lineTo(inner.left() + 26, inner.center().y() + 11)
            wave.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(122, 170, 228, 90))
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
            painter.setPen(QPen(QColor(180, 224, 255, 170), 1.4))
            painter.setBrush(QColor(26, 69, 120, 110))
            painter.drawEllipse(center, 30, 30)
        painter.setPen(QPen(QColor(220, 238, 255, 175), 1.1))
        play_grad = QRadialGradient(QPointF(center.x() - 7, center.y() - 8), 40)
        play_grad.setColorAt(0.0, QColor(68, 126, 196, 205))
        play_grad.setColorAt(0.65, QColor(19, 45, 79, 195))
        play_grad.setColorAt(1.0, QColor(7, 17, 31, 205))
        painter.setBrush(QBrush(play_grad))
        painter.drawEllipse(center, 24, 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#f5faff"))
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
            painter.fillPath(dur_path, QColor(4, 10, 19, 212))
            painter.setPen(QColor("#eef6ff"))
            painter.drawText(dur_rect, Qt.AlignmentFlag.AlignCenter, duration)
        painter.restore()

        # Selection checkbox (round, checked state).
        check = geometry["check"]
        painter.setPen(
            QPen(
                QColor("#9bd4ff") if selected else QColor(196, 216, 240, 170),
                1.3,
            )
        )
        painter.setBrush(
            QColor("#2563eb") if selected else QColor(8, 17, 30, 180)
        )
        painter.drawEllipse(check.adjusted(1, 1, -1, -1))
        if selected:
            painter.setPen(QPen(QColor("#ffffff"), 1.8))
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
        painter.setPen(QColor("#f3f8ff"))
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
        painter.setPen(QColor("#8ea4c0"))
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
            play_gradient.setColorAt(0.0, QColor("#3b78f4"))
            play_gradient.setColorAt(1.0, QColor("#29b4df"))
        else:
            play_gradient.setColorAt(0.0, QColor("#2563eb"))
            play_gradient.setColorAt(1.0, QColor("#1993c9"))
        painter.fillPath(play_path, QBrush(play_gradient))
        painter.setPen(QPen(QColor(130, 196, 255, 150), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(play_path)
        play_font = QFont(option.font)
        play_font.setPointSizeF(max(8.0, play_font.pointSizeF() - 1.0))
        play_font.setBold(True)
        painter.setFont(play_font)
        painter.setPen(QColor("#ffffff"))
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
                fill = QColor(13, 28, 49, 225 if hovered else 195)
                border = QColor(47, 82, 122, 210)
                ink = QColor("#b8d4f4" if hovered else "#96b2d2")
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
    app.setStyle("Fusion")
    palette = QPalette()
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
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)
