"""Flat dark-slate theme and shared Qt widgets for Clippiz on Windows.

This mirrors the current Linux Clippiz palette, surfaces, typography, control
radii, and compact desktop layout while keeping native Qt widgets so the app
stays portable on Windows.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from string import Template
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QLabel,
    QSizePolicy,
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

# Same defaults as the Linux app (src/clippiz/theme.py).
WINDOWS_THEME_DEFAULTS = {
    "name": "Default",
    "app_name": "Clippiz",
    "accent": "#355c87",
    "background": "#0d1117",
    "background_alt": "#0c1524",
    "surface": "#151b23",
    "surface_alt": "#1c2430",
    "text": "#e7edf5",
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

ACCENT = "#355c87"
SUCCESS = "#82c4a0"
WARNING = "#d8b46e"
ERROR = "#ec9ca4"


# ------------------------------------------------------------------ palette
def _blend(first: str, second: str, amount: float) -> str:
    if _theme_config is not None:
        return _theme_config.blend(first, second, amount)
    def rgb(value: str) -> tuple[int, int, int]:
        text = value.strip().lstrip("#")
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    try:
        a, b = rgb(first), rgb(second)
    except Exception:
        return first
    t = max(0.0, min(1.0, float(amount)))
    return "#" + "".join(
        f"{max(0, min(255, int(round(a[i] * (1 - t) + b[i] * t)))):02x}"
        for i in range(3)
    )


def _rgba(color: str, alpha: float) -> str:
    if _theme_config is not None:
        return _theme_config.rgba(color, alpha)
    text = color.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    try:
        r, g, b = int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except Exception:
        return color
    return f"rgba({r}, {g}, {b}, {max(0.0, min(1.0, float(alpha))):.3f})"


def _derive_palette(base: dict[str, Any]) -> dict[str, Any]:
    accent = base["accent"]
    text = base["text"]
    surface = base["surface"]
    surface_alt = base["surface_alt"]
    background = base["background"]
    accent_text = "#ffffff"
    if _theme_config is not None:
        try:
            accent_bright = _theme_config.lighten(accent, 0.24)
            accent_dark = _theme_config.darken(accent, 0.22)
            accent_text = _theme_config.contrast_text(accent, accent_dark)
            muted = _theme_config.blend(text, background, 0.44)
            border = _theme_config.blend(surface, text, 0.17)
            surface_hover = _theme_config.blend(surface_alt, text, 0.08)
            background_dark = _theme_config.darken(background, 0.28)
            header_bg = _theme_config.blend(background, surface, 0.52)
        except Exception:
            accent_bright = _blend(accent, "#ffffff", 0.24)
            accent_dark = _blend(accent, "#000000", 0.22)
            muted = _blend(text, background, 0.44)
            border = _blend(surface, text, 0.17)
            surface_hover = _blend(surface_alt, text, 0.08)
            background_dark = _blend(background, "#000000", 0.28)
            header_bg = _blend(background, surface, 0.52)
    else:
        accent_bright = _blend(accent, "#ffffff", 0.24)
        accent_dark = _blend(accent, "#000000", 0.22)
        muted = _blend(text, background, 0.44)
        border = _blend(surface, text, 0.17)
        surface_hover = _blend(surface_alt, text, 0.08)
        background_dark = _blend(background, "#000000", 0.28)
        header_bg = _blend(background, surface, 0.52)
    return {
        **base,
        "accent_bright": accent_bright,
        "accent_dark": accent_dark,
        "accent_text": accent_text,
        "accent_soft": _blend(background, accent, 0.22),
        "background_dark": background_dark,
        "surface_hover": surface_hover,
        "header_bg": header_bg,
        "muted": muted,
        "border": border,
        "icon_path": base.get("icon_path", ""),
        "background_image": base.get("background_image", ""),
        "theme_dir": str(paths.theme_dir()),
        "manifest_exists": bool(base.get("manifest_exists", False)),
    }


def _fallback_palette() -> dict:
    return _derive_palette(dict(WINDOWS_THEME_DEFAULTS))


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
            return _theme_config.load_theme(folder, defaults=WINDOWS_THEME_DEFAULTS)
        except Exception:
            return _fallback_palette()
    return _fallback_palette()


def active_theme() -> dict:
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
    if custom and Path(custom).is_file():
        return Path(custom)
    return paths.assets_dir() / "clippiz.svg"


def _custom_icon_path() -> Path | None:
    custom = str(active_theme().get("icon_path") or "")
    if custom and Path(custom).is_file():
        return Path(custom)
    return None


def _colors_custom(palette: dict) -> bool:
    default = _default_palette()
    return any(
        str(palette.get(key) or "") != str(default.get(key) or "")
        for key in _THEME_COLOR_KEYS
    )


class ElidedLabel(QLabel):
    """Single-line label that elides in the middle while keeping full text."""

    def __init__(self, text: str = "", parent=None, *, mode=Qt.TextElideMode.ElideMiddle) -> None:
        super().__init__(parent)
        self.full_text = str(text)
        self._elide_mode = mode
        self.setToolTip(self.full_text)
        super().setText(self.full_text)

    def setText(self, text: str) -> None:  # noqa: N802 (Qt API)
        self.full_text = str(text)
        self.setToolTip(self.full_text)
        self._apply_elide()

    def _apply_elide(self) -> None:
        width = self.width()
        if width <= 0 or not self.isVisible():
            super().setText(self.full_text)
            return
        super().setText(
            self.fontMetrics().elidedText(
                self.full_text, self._elide_mode, width
            )
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._apply_elide()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self._apply_elide()


# ---------------------------------------------------------------- stylesheet
_STYLE_TEMPLATE = """
* { outline: none; }
QMainWindow, QDialog {
    background-color: $bg;
    color: $text;
}
QWidget {
    color: $text;
    font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif;
    font-size: 10pt;
}
QWidget#ambientRoot, QWidget#transparentPane { background: transparent; }
QFrame#headerBar {
    background-color: $surface;
    border: none;
    border-bottom: 1px solid $hairline;
}
QFrame#libraryRail {
    background-color: $surface;
    border: none;
    border-right: 1px solid $hairline;
}
QFrame#railStatus {
    background-color: $surface_alt;
    border: none;
    border-top: 1px solid $hairline;
}
QFrame#filterBar {
    background-color: $surface;
    border: none;
    border-bottom: 1px solid $hairline;
}
QFrame#selectionBar {
    background-color: $selected_fill;
    border: 1px solid $selected_border;
    border-radius: 8px;
}
QFrame#categorySectionHeader {
    background: transparent;
    border: none;
    border-bottom: 1px solid $hairline;
}
QFrame#categorySectionHeader[dropActive="true"] {
    border-bottom-color: $accent_bright;
}
QFrame#clipCard {
    background-color: $surface_alt;
    border: 1px solid $hairline;
    border-radius: 8px;
}
QFrame#clipCard:hover { background-color: $surface_hover; }
QFrame#clipCard[selected="true"] {
    background-color: $selected_fill;
    border-color: $accent_bright;
}
QFrame#clipThumb {
    background-color: $video_bg;
    border: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
}
QFrame#playerStage {
    background-color: $video_bg;
    border: 1px solid $hairline;
    border-radius: 8px;
}
QFrame#playerControls, QFrame#controlBar {
    background-color: $surface;
    border: 1px solid $hairline;
    border-radius: 8px;
}
QFrame#playerInspector {
    background-color: $surface;
    border: none;
    border-left: 1px solid $hairline;
}
QFrame#settingsHeader {
    background-color: $surface;
    border: none;
    border-bottom: 1px solid $hairline;
}
QFrame#dialogHeader {
    background-color: $surface;
    border: none;
    border-bottom: 1px solid $hairline;
}
QFrame#settingsRow {
    background: transparent;
    border: none;
    border-bottom: 1px solid $hairline;
}
QFrame#settingsRow[last="true"] { border-bottom: none; }
QFrame#sectionDivider { background-color: $hairline; max-height: 1px; border: none; }
QLabel#appHeaderTitle { font-size: 10.5pt; font-weight: 650; color: $text; }
QLabel#libraryTitle { font-size: 15pt; font-weight: 700; color: $text; }
QLabel#librarySubtitle { color: $muted; font-size: 8.7pt; }
QLabel#libraryCount { color: $muted; font-size: 8.8pt; }
QLabel#railHeading { color: $muted; font-size: 8.6pt; font-weight: 650; }
QLabel#railStatCaption { color: $muted; font-size: 8.2pt; }
QLabel#railStatValue { font-size: 9.6pt; font-weight: 650; color: $text; }
QLabel#railStatDetail { color: $muted; font-size: 8.1pt; }
QLabel#statusDot { font-size: 9pt; color: $muted; }
QLabel#statusDot[state="running"] { color: $success; }
QLabel#statusDot[state="starting"] { color: $warning; }
QLabel#statusDot[state="error"] { color: $error; }
QLabel#statusDot[state="disconnected"], QLabel#statusDot[state="stopped"] { color: $muted; }
QLabel#statusTitle { font-size: 9.4pt; font-weight: 600; }
QLabel#statusMessage { font-size: 8.8pt; color: $text; }
QLabel#hotkeyHint {
    color: $text;
    background-color: $surface_alt;
    border: 1px solid $hairline;
    border-radius: 5px;
    padding: 3px 8px;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
    font-size: 8.6pt;
    font-weight: 650;
}
QLabel#sectionHeaderTitle { font-size: 10pt; font-weight: 650; }
QLabel#sectionHeaderCount { color: $muted; font-size: 8.7pt; }
QLabel#clipName { font-size: 10pt; font-weight: 650; }
QLabel#clipDate, QLabel#clipMeta {
    color: $muted;
    font-size: 8.8pt;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
}
QLabel#clipBadge, QLabel#clipCategoryBadge, QLabel#clipNewBadge {
    background-color: $video_scrim;
    border: 1px solid $video_border;
    border-radius: 5px;
    color: $video_ink;
    padding: 2px 8px;
    font-size: 8.2pt;
    font-weight: 600;
}
QLabel#clipBadge { font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; }
QLabel#clipNewBadge { font-size: 7.8pt; font-weight: 700; }
QLabel#emptyTitle { font-size: 15pt; font-weight: 650; }
QLabel#emptySubtitle { color: $muted; font-size: 9.5pt; }
QLabel#emptyHint { color: $muted; font-size: 8.3pt; font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; }
QLabel#storageWarning {
    color: $warning;
    background-color: $surface;
    border: 1px solid $hairline;
    border-radius: 8px;
    padding: 8px 12px;
}
QLabel#dialogHeading { font-size: 12pt; font-weight: 650; }
QLabel#dialogIntro, QLabel#dialogHint { color: $muted; font-size: 9pt; }
QLabel#dialogError { color: $error; font-size: 9pt; }
QLabel#groupHeading {
    color: $muted;
    font-size: 8.2pt;
    font-weight: 650;
}
QLabel#groupDescription { color: $muted; font-size: 8.7pt; }
QLabel#rowTitle { font-size: 9.8pt; font-weight: 500; }
QLabel#rowSubtitle { color: $muted; font-size: 8.4pt; }
QLabel#rowValue { font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; font-size: 8.8pt; }
QLabel#hotkeyChip, QLabel#previewChip {
    background-color: $surface;
    border: 1px solid $hairline;
    border-radius: 4px;
    padding: 4px 8px;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
    font-size: 8.8pt;
}
QLabel#toast {
    background-color: $surface_alt;
    border: 1px solid $hairline;
    border-radius: 8px;
    color: $text;
    padding: 8px 14px;
    font-size: 9pt;
}
QLabel#toast[kind="success"] { border-color: $success; }
QLabel#toast[kind="error"] { border-color: $error; color: $error; }
QLabel#playerTitle { font-size: 9.8pt; font-weight: 600; }
QLabel#playerTime { font-size: 8.8pt; color: $text; font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; }
QLabel#playerFrame, QLabel#inspectorCaption { color: $muted; font-size: 8.1pt; }
QLabel#playerLoadingLabel { font-size: 10.5pt; font-weight: 650; }
QLabel#playerLoadingDetail {
    color: $muted;
    font-size: 8.3pt;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
}
QLabel#playerError {
    color: $error;
    background-color: $video_scrim;
    border: 1px solid $video_border;
    border-radius: 8px;
    padding: 8px 12px;
}
QLabel#inspectorHeading {
    color: $muted;
    font-size: 8.2pt;
    font-weight: 650;
}
QFrame#inspectorField { border: none; border-bottom: 1px solid $hairline; background: transparent; }
QFrame#inspectorField[last="true"] { border-bottom: none; }
QLabel#inspectorValue {
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
    font-size: 8.5pt;
    color: $text;
}
QPushButton, QToolButton {
    min-height: 24px;
    padding: 4px 10px;
    border: 1px solid $hairline;
    border-radius: 5px;
    background-color: $surface_alt;
    color: $text;
    font-weight: 500;
}
QPushButton:hover, QToolButton:hover { background-color: $surface_hover; }
QPushButton:pressed, QPushButton:checked { background-color: $selected_fill; border-color: $selected_border; }
QPushButton:disabled, QToolButton:disabled { color: $muted; opacity: 0.5; }
QPushButton:focus, QToolButton:focus { border-color: $accent_bright; }
QPushButton[flat="true"], QPushButton#flatButton, QToolButton#flatButton {
    background-color: transparent;
    border-color: transparent;
}
QPushButton[flat="true"]:hover, QPushButton#flatButton:hover, QToolButton#flatButton:hover {
    background-color: $surface_hover;
}
QPushButton#iconButton, QToolButton#iconButton {
    min-width: 28px;
    min-height: 26px;
    padding: 4px;
    background-color: transparent;
    border-color: transparent;
}
QPushButton#iconButton:hover, QToolButton#iconButton:hover {
    background-color: $surface_hover;
}
QPushButton#statCardButton {
    min-height: 64px;
    max-height: 64px;
    padding: 0px;
    border: 1px solid $hairline;
    border-radius: 8px;
    background-color: $surface_alt;
    text-align: left;
}
QPushButton#statCardButton:hover { background-color: $surface_hover; }
QCheckBox#clipSelect {
    spacing: 0px;
    padding: 4px;
    background-color: $video_scrim;
    border: 1px solid $video_border;
    border-radius: 5px;
}
QCheckBox#clipSelect::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid rgba(240, 244, 249, 0.62);
    border-radius: 4px;
    background-color: transparent;
}
QCheckBox#clipSelect::indicator:checked {
    background-color: $accent;
    border-color: $accent_bright;
    image: url("$check");
}
QPushButton#primaryButton, QPushButton#saveClipButton, QPushButton#playPill,
QPushButton#playerPrimary, QDialogButtonBox QPushButton#primaryButton {
    background-color: $accent;
    border-color: $selected_border;
    color: $accent_text;
    font-weight: 650;
}
QPushButton#primaryButton:hover, QPushButton#saveClipButton:hover, QPushButton#playPill:hover,
QPushButton#playerPrimary:hover { background-color: $accent_hover; }
QPushButton#dangerButton {
    background-color: transparent;
    border-color: transparent;
    color: $text;
}
QPushButton#dangerButton:hover { background-color: $danger_bg; color: $danger_text; }
QPushButton#railChip {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    color: $text;
    min-height: 25px;
    padding: 4px 8px;
    text-align: left;
    font-weight: 500;
}
QToolButton#searchClearButton {
    background-color: transparent;
    border: none;
    border-radius: 10px;
    padding: 0px;
    min-width: 20px;
    max-width: 20px;
    min-height: 20px;
    max-height: 20px;
}
QToolButton#searchClearButton:hover { background-color: $surface_hover; }
QPushButton#railActionButton {
    background-color: transparent;
    border-color: transparent;
    padding: 4px 2px;
    font-size: 9.2pt;
}
QPushButton#railActionButton:hover { background-color: $surface_hover; }
QPushButton#railActionButton[accent="true"] { color: $accent_bright; font-weight: 600; }
QPushButton#railChip:hover { background-color: $surface_alt; }
QPushButton#railChip:checked {
    background-color: $selected_fill;
    border-color: $selected_border;
}
QPushButton#railChip[dropActive="true"] {
    background-color: $selected_fill;
    border-color: $accent_bright;
}
QPushButton#chip {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 4px 9px;
    color: $text;
}
QPushButton#chip:hover { background-color: $surface_alt; }
QPushButton#chip:checked { background-color: $selected_fill; border-color: $selected_border; }
QPushButton#moveRow {
    background-color: transparent;
    border: none;
    border-bottom: 1px solid $hairline;
    border-radius: 0;
    padding: 4px;
    text-align: left;
}
QPushButton#moveRow:hover { background-color: $surface_alt; }
QPushButton#moveRow:disabled { background-color: transparent; }
QLabel#moveArrow { color: $muted; font-size: 13pt; font-weight: 600; }
QPushButton#selectionAction {
    background-color: transparent;
    border-color: transparent;
    padding: 4px 8px;
}
QPushButton#selectionAction:hover { background-color: $surface_hover; }
QPushButton#selectionActionDanger:hover { color: $error; }
QPushButton#settingsTab {
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 10px 10px 0 0;
    color: $muted;
    padding: 8px 4px;
    font-weight: 500;
}
QPushButton#settingsTab:hover { background-color: $surface_alt; }
QPushButton#settingsTab:checked {
    background-color: transparent;
    border-bottom-color: $accent_bright;
    color: $text;
}
QPushButton#cardAction {
    min-height: 20px;
    min-width: 20px;
    padding: 3px;
    background-color: transparent;
    border-color: transparent;
    color: $muted;
}
QPushButton#cardAction:hover { background-color: $surface_hover; color: $text; }
QPushButton#cardAction[destructive="true"]:hover { color: $error; }
QPushButton#cardMenu {
    min-height: 20px;
    min-width: 22px;
    padding: 2px;
    background-color: transparent;
    border-color: transparent;
    color: $muted;
}
QPushButton#cardMenu:hover { background-color: $surface_hover; color: $text; }
QPushButton#cardFavorite {
    min-height: 20px;
    min-width: 22px;
    padding: 2px;
    background-color: transparent;
    border-color: transparent;
    color: $muted;
}
QPushButton#cardFavorite:hover { background-color: $surface_hover; }
QPushButton#cardFavorite:checked { color: $warning; }
QPushButton#playerControl {
    min-width: 28px;
    min-height: 26px;
    padding: 4px;
    background-color: transparent;
    border-color: transparent;
}
QPushButton#playerControl:hover { background-color: $surface_hover; }
QPushButton#playerControl:checked { background-color: $selected_fill; border-color: $selected_border; }
QPushButton#playerPrimary { min-width: 34px; min-height: 26px; padding: 4px 8px; border-radius: 5px; }
QPushButton#stagePlayButton {
    background-color: $video_scrim;
    border: 1px solid $video_border;
    color: $video_ink;
    border-radius: 6px;
    min-width: 48px;
    min-height: 48px;
    padding: 8px;
}
QPushButton#stagePlayButton:hover { background-color: $accent; border-color: $accent_bright; }
QPushButton#settingsWindowButton, QDialog#settingsWindow QPushButton {
    border-radius: 10px;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    min-height: 24px;
    padding: 4px 8px;
    background-color: $bg;
    border: 1px solid $hairline;
    border-radius: 5px;
    color: $text;
    selection-background-color: $accent;
    selection-color: $accent_text;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: $accent_bright; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { color: $muted; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow {
    image: url("$chevron");
    width: 12px;
    height: 12px;
    margin-right: 4px;
}
QComboBox QAbstractItemView {
    background-color: $surface_alt;
    border: 1px solid $hairline;
    border-radius: 8px;
    padding: 4px;
    color: $text;
    selection-background-color: $selected_fill;
    selection-color: $text;
    outline: none;
}
QComboBox QAbstractItemView::item { padding: 6px 8px; border-radius: 4px; }
QSpinBox, QDoubleSpinBox { padding-right: 50px; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: center right;
    width: 20px;
    height: 20px;
    margin: 2px 2px 2px 0;
    border: 1px solid $hairline;
    border-radius: 10px;
    background-color: $surface_alt;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: center right;
    width: 20px;
    height: 20px;
    margin: 2px 26px 2px 0;
    border: 1px solid $hairline;
    border-radius: 10px;
    background-color: $surface_alt;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {
    background-color: $surface_hover;
}
QSpinBox::up-button:disabled, QSpinBox::down-button:disabled,
QDoubleSpinBox::up-button:disabled, QDoubleSpinBox::down-button:disabled {
    background-color: transparent;
    border-color: transparent;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url("$plus");
    width: 10px;
    height: 10px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url("$minus");
    width: 10px;
    height: 10px;
}
QDialog#alertDialog QPushButton, QDialog#inputDialog QPushButton {
    border-radius: 10px;
}
QDialog#alertDialog, QDialog#inputDialog { background-color: $bg; }
QDialog#settingsWindow QLineEdit,
QDialog#settingsWindow QComboBox,
QDialog#settingsWindow QSpinBox,
QDialog#settingsWindow QDoubleSpinBox {
    border-radius: 10px;
}
QDialog#settingsWindow QComboBox QAbstractItemView { border-radius: 12px; }
QCheckBox { spacing: 8px; color: $text; }
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid $hairline;
    border-radius: 4px;
    background-color: $surface_alt;
}
QCheckBox::indicator:checked { background-color: $accent; border-color: $accent_bright; }
QSlider::groove:horizontal { height: 4px; background-color: $hairline; border-radius: 2px; }
QSlider#playerSeek { min-height: 18px; }
QSlider::sub-page:horizontal { background-color: $accent_bright; border-radius: 2px; }
QSlider::handle:horizontal { width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; background-color: $text; }
QProgressBar#busyProgress { background-color: $surface_alt; border: 1px solid $hairline; border-radius: 4px; max-height: 8px; }
QProgressBar#busyProgress::chunk { background-color: $accent; border-radius: 4px; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background-color: $hairline; border-radius: 4px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background-color: $muted; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background-color: $hairline; border-radius: 4px; min-width: 24px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
QMenu {
    background-color: $surface_alt;
    border: 1px solid $hairline;
    border-radius: 8px;
    padding: 4px;
    color: $text;
}
QMenu::item { padding: 5px 10px; border-radius: 4px; }
QMenu::item:selected { background-color: $selected_fill; }
QMenu::item:disabled { color: $muted; }
QMenu::separator { height: 1px; background-color: $hairline; margin: 4px 6px; }
QToolTip {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $hairline;
    border-radius: 5px;
    padding: 4px 8px;
}
QTabWidget::pane { border: none; background: transparent; }
QTabBar { background: transparent; }
QTabBar::tab {
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: $muted;
    padding: 12px 10px;
    font-weight: 500;
}
QTabBar::tab:hover { background-color: $surface; color: $text; }
QTabBar::tab:selected {
    color: $text;
    border-bottom-color: $accent_bright;
}
QListWidget#profileList {
    background-color: $bg;
    border: 1px solid $hairline;
    border-radius: 5px;
    color: $text;
}
QListWidget#profileList::item { padding: 6px 8px; border-radius: 4px; }
QListWidget#profileList::item:selected { background-color: $selected_fill; color: $text; }
QStatusBar { background-color: transparent; color: $muted; }
QStatusBar::item { border: none; }
"""


def _render_stylesheet(palette: dict) -> str:
    p = palette
    selected_fill = _blend(p["surface_alt"], p["accent"], 0.30)
    selected_border = _blend(p["border"], p["accent_bright"], 0.55)
    mapping = {
        "accent": p["accent"],
        "accent_bright": p["accent_bright"],
        "accent_dark": p["accent_dark"],
        "accent_text": p["accent_text"],
        "accent_hover": _blend(p["accent"], p["accent_bright"], 0.28),
        "accent_soft": p["accent_soft"],
        "bg": p["background"],
        "bg_alt": p["background_alt"],
        "surface": p["surface"],
        "surface_alt": p["surface_alt"],
        "surface_hover": p["surface_hover"],
        "header": p["header_bg"],
        "text": p["text"],
        "muted": p["muted"],
        "hairline": p["border"],
        "selected_fill": selected_fill,
        "selected_border": selected_border,
        "danger_bg": "#82363e",
        "danger_text": "#ec9ca4",
        "success": "#82c4a0",
        "warning": "#d8b46e",
        "error": "#ec9ca4",
        "video_bg": "#080b10",
        "video_ink": "#f0f4f9",
        "video_scrim": _rgba("#080b10", 0.88),
        "video_border": _rgba("#f0f4f9", 0.18),
        "chevron": (paths.assets_dir() / "chevron-down.png").as_posix(),
        "chevron_up": (paths.assets_dir() / "chevron-up.png").as_posix(),
        "plus": (paths.assets_dir() / "plus.png").as_posix(),
        "minus": (paths.assets_dir() / "minus.png").as_posix(),
        "check": (paths.assets_dir() / "check.png").as_posix(),
    }
    return Template(_STYLE_TEMPLATE).substitute(mapping)


STYLESHEET = _render_stylesheet(_default_palette())


def stylesheet_for_palette(palette: dict | None = None) -> str:
    palette = active_theme() if palette is None else palette
    return _render_stylesheet(palette)


def active_stylesheet() -> str:
    return stylesheet_for_palette(active_theme())


def stylesheet_has_foundation(text: str) -> bool:
    """Compatibility helper used by older checks/tests."""
    return "QMainWindow" in text and "background-color" in text


# ----------------------------------------------------------------- branding
def _load_icon_pixmap(path: Path, size: int) -> QPixmap:
    pixmap = QPixmap(str(path))
    if pixmap.isNull():
        return pixmap
    if pixmap.width() != size or pixmap.height() != size:
        pixmap = pixmap.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return pixmap


def _default_logo_path() -> Path:
    """Prefer the rendered PNG so frozen builds never depend on an SVG plugin."""
    assets = paths.assets_dir()
    png = assets / "clippiz.png"
    return png if png.is_file() else assets / "clippiz.svg"


def logo_pixmap(size: int = 28) -> QPixmap:
    custom = _custom_icon_path()
    source = custom if custom is not None else _default_logo_path()
    pixmap = QPixmap(str(source))
    if pixmap.isNull():
        pixmap = app_icon().pixmap(size, size)
    if pixmap.isNull():
        return pixmap
    scaled = pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    if custom is None:
        return scaled
    result = QPixmap(size, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), 6, 6)
    painter.setClipPath(path)
    x = (size - scaled.width()) // 2
    y = (size - scaled.height()) // 2
    painter.drawPixmap(x, y, scaled)
    painter.end()
    return result


def brand_pixmap(size: int = 28) -> QPixmap:
    return logo_pixmap(size)


def app_icon() -> QIcon:
    custom = _custom_icon_path()
    if custom is not None:
        icon = QIcon(str(custom))
        if not icon.isNull():
            return icon
    icon = QIcon(str(_default_logo_path()))
    if not icon.isNull():
        return icon
    # One more direct PNG attempt for bundled copies missing the SVG asset.
    png = paths.assets_dir() / "clippiz.png"
    if png.is_file():
        icon = QIcon(str(png))
        if not icon.isNull():
            return icon
    palette = active_theme()
    pixmap = QPixmap(64, 64)
    pixmap.fill(QColor(str(palette.get("surface_alt") or "#1c2430")))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(str(palette.get("text") or "#e7edf5")))
    painter.drawPolygon(QPolygonF([QPointF(24, 16), QPointF(24, 48), QPointF(48, 32)]))
    painter.end()
    return QIcon(pixmap)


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
_GLYPHS = {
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
    return _CATEGORY_HEX.get(str(color_key or ""), "#2f69ad")


def category_glyph(icon_key: str) -> str:
    return _GLYPHS.get(str(icon_key or ""), "▸")


def category_swatch_icon(color_key: str, icon_key: str = "folder") -> QIcon:
    """Return a colored category icon matching the Linux symbolic icons."""
    hex_color = category_accent(color_key)
    name = {
        "star": "star-filled",
        "favorite": "star-filled",
        "important": "details",
    }.get(str(icon_key or ""), str(icon_key or "folder"))
    return icon(name, hex_color, 16)


# --------------------------------------------------------------- app styling
def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    _apply_current_theme(app)


def _apply_current_theme(app: QApplication) -> None:
    palette_data = active_theme()
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(palette_data["background"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(palette_data["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(palette_data["background"]))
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
        app.setApplicationDisplayName(str(palette_data.get("app_name") or "Clippiz"))
    except Exception:
        pass


def reload_theme(app=None) -> dict:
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


def repolish(widget: QWidget) -> None:
    try:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
    except Exception:
        pass


def set_dynamic_property(widget: QWidget, name: str, value: Any) -> None:
    try:
        widget.setProperty(name, value)
        repolish(widget)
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


def add_shadow(widget: QWidget, **_kwargs) -> None:
    """No-op kept for caller compatibility; the flat UI intentionally has no glow."""
    del widget


# -------------------------------------------------------------- icon painting
def icon(name: str, color: str | None = None, size: int = 18) -> QIcon:
    palette = active_theme()
    ink = QColor(color or str(palette.get("text") or "#e7edf5"))
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(ink, max(1.4, size * 0.10))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    s = float(size)

    def line(x1, y1, x2, y2):
        p.drawLine(QPointF(x1 * s, y1 * s), QPointF(x2 * s, y2 * s))

    def poly(points, fill=False, close=False):
        path = QPainterPath()
        path.moveTo(points[0][0] * s, points[0][1] * s)
        for x, y in points[1:]:
            path.lineTo(x * s, y * s)
        if close:
            path.closeSubpath()
        if fill:
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            p.drawPath(path)
            p.restore()
        else:
            p.drawPath(path)

    def rect(x, y, w, h, radius=0.1, fill=False):
        r = QRectF(x * s, y * s, w * s, h * s)
        if fill:
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            p.drawRoundedRect(r, radius * s, radius * s)
            p.restore()
        else:
            p.drawRoundedRect(r, radius * s, radius * s)

    if name == "refresh":
        p.drawArc(QRectF(0.16 * s, 0.16 * s, 0.68 * s, 0.68 * s), 35 * 16, 290 * 16)
        poly([(0.70, 0.16), (0.84, 0.34), (0.62, 0.38)])
    elif name == "grid":
        for x, y in ((0.16, 0.16), (0.56, 0.16), (0.16, 0.56), (0.56, 0.56)):
            rect(x, y, 0.28, 0.28, 0.05, fill=True)
    elif name == "clock":
        p.drawEllipse(QRectF(0.14 * s, 0.14 * s, 0.72 * s, 0.72 * s))
        poly([(0.50, 0.28), (0.50, 0.52), (0.66, 0.62)])
    elif name == "video":
        rect(0.10, 0.28, 0.56, 0.48, 0.10)
        poly([(0.68, 0.44), (0.90, 0.28), (0.90, 0.72), (0.68, 0.56)], close=True)
    elif name == "game":
        rect(0.08, 0.34, 0.84, 0.38, 0.18)
        line(0.28, 0.45, 0.28, 0.61); line(0.20, 0.53, 0.36, 0.53)
        p.save(); p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink)
        p.drawEllipse(QPointF(0.66 * s, 0.47 * s), 0.045 * s, 0.045 * s)
        p.drawEllipse(QPointF(0.76 * s, 0.57 * s), 0.045 * s, 0.045 * s)
        p.restore()
    elif name == "flag":
        line(0.22, 0.14, 0.22, 0.88)
        poly([(0.24, 0.18), (0.78, 0.18), (0.66, 0.38), (0.78, 0.58), (0.24, 0.58)], close=True)
    elif name == "bookmark":
        poly([(0.24, 0.14), (0.76, 0.14), (0.76, 0.88), (0.50, 0.68), (0.24, 0.88)], close=True)
    elif name == "music":
        poly([(0.38, 0.64), (0.38, 0.22), (0.78, 0.14), (0.78, 0.58)])
        p.save(); p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink)
        p.drawEllipse(QPointF(0.30 * s, 0.68 * s), 0.095 * s, 0.075 * s)
        p.drawEllipse(QPointF(0.70 * s, 0.62 * s), 0.095 * s, 0.075 * s)
        p.restore()
    elif name == "folder":
        poly([(0.08, 0.28), (0.38, 0.28), (0.47, 0.38), (0.92, 0.38), (0.92, 0.82), (0.08, 0.82)], close=True)
    elif name == "settings":
        p.drawEllipse(QRectF(0.32 * s, 0.32 * s, 0.36 * s, 0.36 * s))
        p.drawEllipse(QRectF(0.13 * s, 0.13 * s, 0.74 * s, 0.74 * s))
        for k in range(8):
            a = k * math.pi / 4
            line(0.5 + 0.37 * math.cos(a), 0.5 + 0.37 * math.sin(a), 0.5 + 0.46 * math.cos(a), 0.5 + 0.46 * math.sin(a))
    elif name == "record":
        p.save(); p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink); p.drawEllipse(QRectF(0.2 * s, 0.2 * s, 0.6 * s, 0.6 * s)); p.restore()
    elif name in ("play", "stage-play"):
        poly([(0.28, 0.18), (0.82, 0.5), (0.28, 0.82)], fill=True, close=True)
    elif name == "pause":
        rect(0.26, 0.2, 0.16, 0.6, 0.04, fill=True)
        rect(0.58, 0.2, 0.16, 0.6, 0.04, fill=True)
    elif name == "skip-back":
        line(0.22, 0.22, 0.22, 0.78)
        poly([(0.78, 0.22), (0.34, 0.5), (0.78, 0.78)], fill=True, close=True)
    elif name == "skip-forward":
        line(0.78, 0.22, 0.78, 0.78)
        poly([(0.22, 0.22), (0.66, 0.5), (0.22, 0.78)], fill=True, close=True)
    elif name == "frame-back":
        poly([(0.62, 0.22), (0.34, 0.5), (0.62, 0.78)])
    elif name == "frame-forward":
        poly([(0.38, 0.22), (0.66, 0.5), (0.38, 0.78)])
    elif name == "copy":
        rect(0.32, 0.32, 0.54, 0.54, 0.08)
        rect(0.12, 0.12, 0.54, 0.54, 0.08)
    elif name == "camera":
        rect(0.1, 0.28, 0.8, 0.56, 0.12)
        p.drawEllipse(QRectF(0.34 * s, 0.40 * s, 0.32 * s, 0.32 * s))
    elif name == "loop":
        p.drawArc(QRectF(0.14 * s, 0.22 * s, 0.72 * s, 0.56 * s), 200 * 16, 140 * 16)
        p.drawArc(QRectF(0.14 * s, 0.22 * s, 0.72 * s, 0.56 * s), 20 * 16, 140 * 16)
        poly([(0.78, 0.22), (0.88, 0.34), (0.72, 0.38)])
        poly([(0.22, 0.78), (0.12, 0.66), (0.28, 0.62)])
    elif name == "fullscreen":
        for pts in ([(0.12, 0.36), (0.12, 0.12), (0.36, 0.12)], [(0.64, 0.12), (0.88, 0.12), (0.88, 0.36)], [(0.88, 0.64), (0.88, 0.88), (0.64, 0.88)], [(0.36, 0.88), (0.12, 0.88), (0.12, 0.64)]):
            poly(pts)
    elif name == "volume":
        poly([(0.12, 0.4), (0.32, 0.4), (0.54, 0.22), (0.54, 0.78), (0.32, 0.6), (0.12, 0.6)], close=True)
        p.drawArc(QRectF(0.5 * s, 0.32 * s, 0.28 * s, 0.36 * s), -55 * 16, 110 * 16)
    elif name == "mute":
        poly([(0.12, 0.4), (0.32, 0.4), (0.54, 0.22), (0.54, 0.78), (0.32, 0.6), (0.12, 0.6)], close=True)
        line(0.66, 0.38, 0.88, 0.62); line(0.88, 0.38, 0.66, 0.62)
    elif name == "trash":
        line(0.16, 0.28, 0.84, 0.28)
        poly([(0.38, 0.2), (0.62, 0.2)])
        rect(0.24, 0.28, 0.52, 0.58, 0.06)
        line(0.42, 0.42, 0.42, 0.72); line(0.58, 0.42, 0.58, 0.72)
    elif name == "scissors":
        p.drawEllipse(QRectF(0.12 * s, 0.56 * s, 0.28 * s, 0.28 * s))
        p.drawEllipse(QRectF(0.60 * s, 0.56 * s, 0.28 * s, 0.28 * s))
        line(0.38, 0.62, 0.74, 0.16); line(0.62, 0.62, 0.26, 0.16)
    elif name == "more":
        p.save(); p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink)
        for y in (0.28, 0.5, 0.72):
            p.drawEllipse(QPointF(0.5 * s, y * s), 0.07 * s, 0.07 * s)
        p.restore()
    elif name == "search":
        p.drawEllipse(QRectF(0.14 * s, 0.14 * s, 0.52 * s, 0.52 * s))
        line(0.60, 0.60, 0.86, 0.86)
    elif name == "plus":
        line(0.2, 0.5, 0.8, 0.5); line(0.5, 0.2, 0.5, 0.8)
    elif name == "minus":
        line(0.2, 0.5, 0.8, 0.5)
    elif name == "close":
        line(0.24, 0.24, 0.76, 0.76); line(0.76, 0.24, 0.24, 0.76)
    elif name == "check":
        poly([(0.2, 0.52), (0.42, 0.74), (0.82, 0.28)])
    elif name == "chevron-down":
        poly([(0.24, 0.38), (0.5, 0.64), (0.76, 0.38)])
    elif name == "import":
        line(0.5, 0.14, 0.5, 0.62)
        poly([(0.32, 0.46), (0.5, 0.64), (0.68, 0.46)])
        poly([(0.16, 0.7), (0.16, 0.86), (0.84, 0.86), (0.84, 0.7)])
    elif name == "external":
        poly([(0.48, 0.16), (0.84, 0.16), (0.84, 0.52)])
        poly([(0.84, 0.16), (0.42, 0.58)])
        poly([(0.7, 0.56), (0.7, 0.82), (0.18, 0.82), (0.18, 0.3), (0.44, 0.3)])
    elif name == "details":
        p.drawEllipse(QRectF(0.12 * s, 0.12 * s, 0.76 * s, 0.76 * s))
        line(0.5, 0.44, 0.5, 0.68)
        p.save(); p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink); p.drawEllipse(QPointF(0.5 * s, 0.32 * s), 0.055 * s, 0.055 * s); p.restore()
    elif name == "star":
        pts = []
        for k in range(10):
            a = -math.pi / 2 + k * math.pi / 5
            r = 0.42 if k % 2 == 0 else 0.18
            pts.append((0.5 + r * math.cos(a), 0.5 + r * math.sin(a)))
        poly(pts, fill=False, close=True)
    elif name == "star-filled":
        pts = []
        for k in range(10):
            a = -math.pi / 2 + k * math.pi / 5
            r = 0.42 if k % 2 == 0 else 0.18
            pts.append((0.5 + r * math.cos(a), 0.5 + r * math.sin(a)))
        poly(pts, fill=True, close=True)
    elif name == "check-square":
        rect(0.14, 0.14, 0.72, 0.72, 0.12)
        poly([(0.28, 0.52), (0.44, 0.68), (0.74, 0.34)])
    elif name == "keyboard":
        rect(0.08, 0.26, 0.84, 0.48, 0.08)
        for x in (0.24, 0.4, 0.56, 0.72):
            line(x, 0.42, x + 0.02, 0.42)
        line(0.34, 0.62, 0.66, 0.62)
    elif name == "download":
        line(0.5, 0.14, 0.5, 0.68)
        poly([(0.3, 0.48), (0.5, 0.68), (0.7, 0.48)])
        line(0.2, 0.84, 0.8, 0.84)
    p.end()
    return QIcon(pixmap)


# ------------------------------------------------------------------- widgets
class BusySpinner(QWidget):
    """Small rotating-arc busy indicator matching the Linux GTK spinner."""

    def __init__(self, parent=None, diameter: int = 16) -> None:
        super().__init__(parent)
        self._diameter = max(10, int(diameter))
        self.setFixedSize(self._diameter, self._diameter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._angle = 0
        self._running = False
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._advance)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._timer.start()
        self.update()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self.update()

    def setRunning(self, running: bool) -> None:  # noqa: N802
        if running:
            self.start()
        else:
            self.stop()

    def isSpinning(self) -> bool:  # noqa: N802
        return self._running

    def _advance(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        palette = active_theme()
        accent = QColor(
            str(palette.get("accent_bright") or palette.get("accent") or "#355c87")
        )
        track = QColor(str(palette.get("border") or "#30363d"))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width = max(1.8, self._diameter * 0.14)
        margin = self._diameter * 0.16
        rect = QRectF(
            margin,
            margin,
            self._diameter - 2 * margin,
            self._diameter - 2 * margin,
        )
        base_pen = QPen(track, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(base_pen)
        painter.drawArc(rect, 0, 360 * 16)
        arc_pen = QPen(accent, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(arc_pen)
        painter.drawArc(rect, (-self._angle) * 16, 110 * 16)
        painter.end()


class AmbientWidget(QWidget):
    """Root background: flat dark slate, or the custom theme image if set."""

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().paintEvent(event)
        palette = active_theme()
        painter = QPainter(self)
        image_path = str(palette.get("background_image") or "")
        pixmap = _background_pixmap(image_path)
        if pixmap is not None:
            size = self.size()
            scaled = pixmap.scaled(
                size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            overlay = QColor(str(palette["background"]))
            overlay.setAlpha(150)
            painter.fillRect(self.rect(), overlay)
        else:
            painter.fillRect(self.rect(), QColor(str(palette["background"])))
        painter.end()


class ToggleSwitch(QAbstractButton):
    """Compact pill switch matching the Linux settings switch."""

    def __init__(self, parent=None, checked: bool = False) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedSize(38, 22)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        palette = active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        bg = QColor(str(palette["accent"] if self.isChecked() else palette["surface_alt"]))
        border = QColor(str(palette["accent_bright"] if self.isChecked() else palette["border"]))
        p.setPen(QPen(border, 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        knob = 16.0
        x = self.width() - knob - 3.0 if self.isChecked() else 3.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(str(palette["text"] if not self.isChecked() else palette["accent_text"])))
        p.drawEllipse(QRectF(x, 3.0, knob, knob))
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(str(palette["accent_bright"])), 1.2))
            p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.end()
