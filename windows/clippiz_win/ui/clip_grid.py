"""Flow-layout clip grid with category sections, cards, and selection model."""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QFont, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import library
from . import theme

ROLE_CATEGORY = int(Qt.ItemDataRole.UserRole) + 1
ROLE_META = int(Qt.ItemDataRole.UserRole) + 2
ROLE_FAVORITE = int(Qt.ItemDataRole.UserRole) + 3
ROLE_DURATION = int(Qt.ItemDataRole.UserRole) + 4
ROLE_ACCENT = int(Qt.ItemDataRole.UserRole) + 5
ROLE_FILENAME = int(Qt.ItemDataRole.UserRole) + 6
ROLE_GLYPH = int(Qt.ItemDataRole.UserRole) + 7
CLIPS_MIME = "application/x-clippiz-clips"


def _clip_drop_action(event: QDropEvent) -> Qt.DropAction:
    mime = event.mimeData()
    if mime.hasFormat(CLIPS_MIME):
        action = Qt.DropAction.MoveAction
    elif mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()):
        action = Qt.DropAction.CopyAction
    elif mime.hasText() and not mime.hasUrls():
        return event.proposedAction()
    else:
        return Qt.DropAction.IgnoreAction
    return action if event.possibleActions() & action else Qt.DropAction.IgnoreAction


class FlowLayout(QLayout):
    """Simple wrapping layout matching GTK FlowBox behavior."""

    def __init__(self, parent=None, margin=0, h_spacing=12, v_spacing=12):
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            size = item.sizeHint()
            next_x = x + size.width() + self._h_space
            if next_x - self._h_space > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + self._v_space
                next_x = x + size.width() + self._h_space
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), size))
            x = next_x
            line_height = max(line_height, size.height())
        return y + line_height + margins.bottom() - rect.y()


def _cover_pixmap(source: QPixmap, width: int, height: int) -> QPixmap:
    if source.isNull() or width <= 0 or height <= 0:
        return QPixmap()
    dpr = float(source.devicePixelRatio() or 1.0)
    target_w = max(1, int(round(width * dpr)))
    target_h = max(1, int(round(height * dpr)))
    scaled = source.scaled(
        target_w,
        target_h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - target_w) // 2)
    y = max(0, (scaled.height() - target_h) // 2)
    result = scaled.copy(x, y, target_w, target_h)
    result.setDevicePixelRatio(dpr)
    return result


class ClickableLabel(QLabel):
    clicked = Signal()
    dragStarted = Signal()

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._press_pos: Optional[QPoint] = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (
            self._press_pos is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            distance = (
                event.position().toPoint() - self._press_pos
            ).manhattanLength()
            if distance >= QApplication.startDragDistance():
                self._press_pos = None
                self.dragStarted.emit()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        was_click = (
            self._press_pos is not None
            and event.button() == Qt.MouseButton.LeftButton
        )
        self._press_pos = None
        if was_click:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class RailChipButton(QPushButton):
    """Left-rail category row with icon, label, and right-aligned count."""

    def __init__(
        self,
        label: str,
        icon: QIcon,
        count: int,
        value: str,
        parent=None,
        *,
        window_ref=None,
    ) -> None:
        super().__init__(parent)
        self.window_ref = window_ref
        self.category_value = value
        self._label_text = label
        self.setObjectName("railChip")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(32)
        self.setAcceptDrops(True)
        self.setToolTip(f"Show {label} ({count})")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)
        self._icon_label = QLabel(self)
        self._icon_label.setPixmap(icon.pixmap(16, 16))
        self._icon_label.setFixedSize(16, 16)
        self._icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._icon_label)
        self._label = QLabel(label, self)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._label, 1)
        self._count = QLabel(str(count), self)
        self._count.setObjectName("railChipCount")
        self._count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._count)

    def text(self) -> str:
        return self._label_text

    def set_count(self, count: int) -> None:
        self._count.setText(str(count))
        self.setToolTip(f"Show {self._label_text} ({count})")

    def _set_drop_active(self, active: bool) -> None:
        theme.set_dynamic_property(self, "dropActive", bool(active))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        action = _clip_drop_action(event)
        if action != Qt.DropAction.IgnoreAction:
            self._set_drop_active(True)
            event.setDropAction(action)
            event.accept()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        action = _clip_drop_action(event)
        if action != Qt.DropAction.IgnoreAction:
            event.setDropAction(action)
            event.accept()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self._set_drop_active(False)
        handler = getattr(self.window_ref, "_handle_qdrop", None)
        action = _clip_drop_action(event)
        if action != Qt.DropAction.IgnoreAction and callable(handler) and handler(
            self.category_value, event.mimeData()
        ):
            event.setDropAction(action)
            event.accept()
            return
        event.ignore()


class CategoryHeader(QFrame):
    """Clickable category section header that also accepts dropped clips/files."""

    def __init__(self, grid: "ClipGrid", category: str) -> None:
        super().__init__(grid.content)
        self.grid = grid
        self.category = category
        self.setObjectName("categorySectionHeader")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _set_drop_active(self, active: bool) -> None:
        theme.set_dynamic_property(self, "dropActive", bool(active))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handler = getattr(
                self.grid.window_ref, "_on_category_chip_clicked", None
            )
            if callable(handler):
                handler(self.category)
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        action = _clip_drop_action(event)
        if action != Qt.DropAction.IgnoreAction:
            self._set_drop_active(True)
            event.setDropAction(action)
            event.accept()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        action = _clip_drop_action(event)
        if action != Qt.DropAction.IgnoreAction:
            event.setDropAction(action)
            event.accept()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self._set_drop_active(False)
        handler = getattr(self.grid.window_ref, "_handle_qdrop", None)
        action = _clip_drop_action(event)
        if action != Qt.DropAction.IgnoreAction and callable(handler) and handler(
            self.category, event.mimeData()
        ):
            event.setDropAction(action)
            event.accept()
            return
        event.ignore()


class ClipItem:
    """Compatibility item wrapper used by the gallery/tests (QListWidget-like)."""

    def __init__(self, grid: "ClipGrid", clip: library.Clip, *, favorite: bool, pixel: str = "") -> None:
        self.grid = grid
        self.clip = clip
        self.path_key = str(clip.path)
        self.favorite = bool(favorite)
        self.selected = False
        self.current = False
        self._text = ""
        self._tooltip = self.path_key
        self._data: dict[int, Any] = {}
        self.thumbnail: Optional[QPixmap] = None
        self.card: Optional["ClipCard"] = None

    def data(self, role: int) -> Any:
        if role == Qt.ItemDataRole.UserRole:
            return self.path_key
        return self._data.get(role)

    def setData(self, role: int, value: Any) -> None:  # noqa: N802
        self._data[role] = value

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = str(text)

    def toolTip(self) -> str:  # noqa: N802
        return self._tooltip

    def setToolTip(self, text: str) -> None:  # noqa: N802
        self._tooltip = str(text)

    def isSelected(self) -> bool:  # noqa: N802
        return self.selected

    def setSelected(self, selected: bool) -> None:  # noqa: N802
        self.grid._set_item_selected(self, bool(selected))

    def setIcon(self, icon: QIcon) -> None:  # noqa: N802
        if icon is None or icon.isNull():
            return
        # QIcon.pixmap gives a crisp size-neutral source at card dimensions.
        self._icon = icon
        if self.card is not None:
            self.card.set_icon(icon)

    def icon(self) -> QIcon:
        return getattr(self, "_icon", QIcon())


class _ThumbGradient(QWidget):
    """Bottom scrim behind badges, matching the Linux card overlay."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0.0, QColor(8, 11, 16, 0))
        gradient.setColorAt(0.55, QColor(8, 11, 16, 130))
        gradient.setColorAt(1.0, QColor(8, 11, 16, 224))
        painter.fillRect(self.rect(), gradient)
        painter.end()


class ClipCard(QFrame):
    def __init__(self, grid: "ClipGrid", item: ClipItem, tile_w: int, tile_h: int) -> None:
        super().__init__(grid.content)
        self.grid = grid
        self.item = item
        self.clip = item.clip
        item.card = self
        self.tile_w = int(tile_w)
        self.tile_h = int(tile_h)
        self.setObjectName("clipCard")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)
        self.setToolTip(f"{self.clip.name}\n{self.clip.category or 'Uncategorized'}")

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)

        self._thumb_frame = QFrame(self)
        self._thumb_frame.setObjectName("clipThumb")
        self._thumb_frame.setFixedSize(self.tile_w, self.tile_h)
        self._root.addWidget(self._thumb_frame)
        self._thumb_layout = QVBoxLayout(self._thumb_frame)
        self._thumb_layout.setContentsMargins(0, 0, 0, 0)
        self._thumb_layout.setSpacing(0)

        self._thumb = ClickableLabel(self._thumb_frame)
        self._thumb.setStyleSheet("background: transparent; border: none;")
        self._thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._thumb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._thumb.setCursor(Qt.CursorShape.PointingHandCursor)
        self._thumb.setToolTip(
            f"Play {self.clip.name} — drag to a category chip to move it"
        )
        self._thumb.clicked.connect(lambda: self.grid._play(self.item))
        self._thumb.dragStarted.connect(self._start_drag)
        self._thumb_layout.addWidget(self._thumb)
        self._thumb_gradient = _ThumbGradient(self._thumb_frame)

        # Overlay badges/selection are absolutely positioned inside the thumb.
        self._new_badge = QLabel("NEW", self._thumb_frame)
        self._new_badge.setObjectName("clipNewBadge")
        self._new_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._new_badge.setToolTip("Saved in the last 5 minutes")
        recent = 0 <= (time.time() - self.clip.mtime) <= 300
        self._new_badge.setVisible(recent)

        self._select = QCheckBox(self._thumb_frame)
        self._select.setObjectName("clipSelect")
        self._select.setFixedSize(26, 26)
        self._select.setToolTip("Select clip for batch move/delete")
        self._select.setChecked(item.selected)
        self._select.toggled.connect(self._selection_toggled)

        self._category_badge = QLabel(self.clip.category or "", self._thumb_frame)
        self._category_badge.setObjectName("clipCategoryBadge")
        self._category_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._category_badge.setVisible(bool(self.clip.category))
        if self.clip.category:
            color_key, _icon_key = library.category_style(
                self.grid.category_meta(), self.clip.category
            )
            accent = library.category_color_hex(color_key)
            badge_color = theme._blend(accent, "#f0f4f9", 0.65)
            self._category_badge.setStyleSheet(
                f"color: {badge_color}; border-color: {theme._rgba(theme._blend(accent, '#f0f4f9', 0.52), 0.55)};"
            )
            self._category_badge.setMaximumWidth(max(80, self.tile_w - 100))

        self._badge = QLabel("", self._thumb_frame)
        self._badge.setObjectName("clipBadge")
        self._badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._update_badge(self.clip.duration, self.clip.fps)

        # Body: filename + favorite + menu.
        self._body = QWidget(self)
        self._body.setFixedHeight(38)
        body = QHBoxLayout(self._body)
        body.setContentsMargins(8, 4, 8, 4)
        body.setSpacing(2)
        self._name = QLabel(self.clip.name, self._body)
        self._name.setObjectName("clipName")
        self._name.setToolTip(self.clip.name)
        self._name.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        body.addWidget(self._name, 1)
        self._favorite = QPushButton(self._body)
        self._favorite.setObjectName("cardFavorite")
        self._favorite.setCheckable(True)
        self._favorite.setChecked(item.favorite)
        self._favorite.setIconSize(QSize(14, 14))
        self._favorite.setIcon(theme.icon("star-filled" if item.favorite else "star", None, 15))
        self._favorite.setToolTip("Remove from favorites" if item.favorite else "Add to favorites")
        self._favorite.clicked.connect(self._favorite_clicked)
        self._favorite.setVisible(item.favorite)
        body.addWidget(self._favorite, 0, Qt.AlignmentFlag.AlignVCenter)
        self._menu = QPushButton(self._body)
        self._menu.setObjectName("cardMenu")
        self._menu.setIcon(theme.icon("more", None, 15))
        self._menu.setIconSize(QSize(15, 15))
        self._menu.setToolTip("Clip actions")
        self._menu.clicked.connect(self._menu_clicked)
        self._menu.setVisible(False)
        body.addWidget(self._menu, 0, Qt.AlignmentFlag.AlignVCenter)
        self._root.addWidget(self._body)

        # Footer: date label swaps to quick actions on hover/focus.
        self._footer = QWidget(self)
        self._footer.setFixedHeight(30)
        footer_layout = QHBoxLayout(self._footer)
        footer_layout.setContentsMargins(8, 4, 8, 8)
        footer_layout.setSpacing(2)
        self._date = QLabel(library.format_relative_when(self.clip.mtime), self._footer)
        self._date.setObjectName("clipDate")
        footer_layout.addWidget(self._date, 1)
        self._quick = QWidget(self._footer)
        quick_layout = QHBoxLayout(self._quick)
        quick_layout.setContentsMargins(0, 0, 0, 0)
        quick_layout.setSpacing(1)
        for icon_name, tip, callback, destructive in (
            ("play", "Play clip", lambda: self.grid._play(self.item), False),
            ("scissors", "Trim clip", lambda: self.grid._trim(self.item), False),
            ("copy", "Copy clip path", lambda: self.grid._copy_path(self.item), False),
            ("trash", "Delete clip", lambda: self.grid._delete(self.item), True),
        ):
            btn = QPushButton(self._quick)
            btn.setObjectName("cardAction")
            btn.setProperty("destructive", destructive)
            btn.setIcon(theme.icon(icon_name, None, 14))
            btn.setIconSize(QSize(14, 14))
            btn.setFixedSize(22, 22)
            btn.setToolTip(tip)
            btn.clicked.connect(callback)
            quick_layout.addWidget(btn)
        self._quick.setVisible(False)
        footer_layout.addWidget(self._quick, 0, Qt.AlignmentFlag.AlignRight)
        self._root.addWidget(self._footer)

        self.set_tile_size(self.tile_w, self.tile_h)
        self._apply_selected_style()
        if item.thumbnail is not None:
            self._install_thumbnail(item.thumbnail)
        self._update_elided_text()

    def _update_badge(
        self, duration: Optional[float], fps: Optional[float]
    ) -> None:
        badge_parts = []
        duration_text = library.format_duration(duration)
        if duration_text and duration_text != "--:--":
            badge_parts.append(duration_text)
        if fps:
            fps_text = library.format_fps(fps)
            if fps_text:
                badge_parts.append(f"{fps_text} fps")
        self._badge_full_text = " · ".join(badge_parts)
        if self._badge_full_text:
            self._badge.setText(self._badge_full_text)
            self._badge.setVisible(True)
        else:
            self._badge.setText("")
            self._badge.setVisible(False)
        if hasattr(self, "_thumb_frame"):
            self._layout_overlays()

    def set_media_meta(
        self, duration: Optional[float], fps: Optional[float]
    ) -> None:
        self._update_badge(duration, fps)

    # geometry/overlay layout
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_overlays()
        self._update_elided_text()

    def _start_drag(self) -> None:
        starter = getattr(self.grid, "start_drag", None)
        if callable(starter):
            starter(self.item)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._layout_overlays()
        self._update_elided_text()

    @staticmethod
    def _size_overlay_badge(
        label: QLabel,
        text: str,
        max_width: int | None = None,
        *,
        allow_shrink: bool = False,
    ) -> str:
        base_font = getattr(label, "_base_font", None)
        if base_font is None:
            label.ensurePolished()
            base_font = QFont(label.font())
            label._base_font = base_font
        label.setFont(base_font)
        metrics = label.fontMetrics()
        shown = text
        width = metrics.horizontalAdvance(shown) + 18
        if max_width is not None and width > max_width:
            if allow_shrink:
                font = QFont(base_font)
                while width > max_width and font.pointSizeF() > 6.0:
                    font.setPointSizeF(max(6.0, font.pointSizeF() - 0.4))
                    label.setFont(font)
                    metrics = label.fontMetrics()
                    width = metrics.horizontalAdvance(shown) + 18
            if width > max_width:
                available = max(0, max_width - 18)
                shown = metrics.elidedText(
                    text, Qt.TextElideMode.ElideRight, available
                )
                width = min(max_width, metrics.horizontalAdvance(shown) + 18)
        label.setText(shown)
        label.setFixedSize(max(18, width), metrics.height() + 6)
        return shown

    def _layout_overlays(self) -> None:
        w, h = self._thumb_frame.width(), self._thumb_frame.height()
        if hasattr(self, "_thumb_gradient"):
            gradient_h = min(h, max(36, int(h * 0.48)))
            self._thumb_gradient.setGeometry(0, h - gradient_h, w, gradient_h)
        self._new_badge.adjustSize()
        self._new_badge.move(8, 8)
        self._select.move(max(4, w - self._select.width() - 8), 8)
        if not self._badge.isHidden():
            min_category = 28 if not self._category_badge.isHidden() else 0
            dur_max = max(48, w - 16 - min_category - 4)
            self._size_overlay_badge(
                self._badge,
                getattr(self, "_badge_full_text", self._badge.text()),
                dur_max,
                allow_shrink=True,
            )
        if not self._category_badge.isHidden():
            category = self.clip.category or ""
            max_cat_w = (
                max(24, w - 16 - self._badge.width() - 4)
                if not self._badge.isHidden()
                else max(24, w - 16)
            )
            shown = self._size_overlay_badge(
                self._category_badge, category, max_cat_w
            )
            self._category_badge.setToolTip(
                category if shown != category else ""
            )
            self._category_badge.move(
                8, max(4, h - self._category_badge.height() - 8)
            )
        if not self._badge.isHidden():
            y = max(4, h - self._badge.height() - 8)
            x = max(4, w - self._badge.width() - 8)
            self._badge.move(x, y)

    def _update_elided_text(self) -> None:
        width = max(30, self._name.width() - 2)
        metrics = self._name.fontMetrics()
        self._name.setText(metrics.elidedText(self.clip.name, Qt.TextElideMode.ElideMiddle, width))

    def set_tile_size(self, tile_w: int, tile_h: int) -> None:
        self.tile_w, self.tile_h = int(tile_w), int(tile_h)
        self._thumb_frame.setFixedSize(self.tile_w, self.tile_h)
        height = self.tile_h + 38 + 30
        self.setFixedSize(self.tile_w, height)
        source = getattr(self.item, "thumbnail", None)
        if source is not None:
            self._install_thumbnail(source)
        self._layout_overlays()

    def _install_thumbnail(self, pixmap: QPixmap) -> None:
        if pixmap is None or pixmap.isNull():
            self._thumb.clear()
            return
        self._thumb.setPixmap(_cover_pixmap(pixmap, self.tile_w, self.tile_h))

    def set_icon(self, icon: QIcon) -> None:
        if icon is None or icon.isNull():
            return
        # Keep a high-quality source so Grid/Compact switch stays sharp.
        source = icon.pixmap(QSize(max(640, self.tile_w * 2), max(360, self.tile_h * 2)))
        if source.isNull():
            source = icon.pixmap(self.tile_w, self.tile_h)
        if not source.isNull():
            self.item.thumbnail = source
            self._install_thumbnail(source)

    def _apply_selected_style(self) -> None:
        theme.set_dynamic_property(self, "selected", "true" if self.item.selected else "false")

    def _selection_toggled(self, checked: bool) -> None:
        self.grid._set_item_selected(self.item, bool(checked))

    def sync_from_item(self) -> None:
        self._select.blockSignals(True)
        self._select.setChecked(self.item.selected)
        self._select.blockSignals(False)
        self._apply_selected_style()
        self._favorite.setChecked(self.item.favorite)
        self._favorite.setIcon(
            theme.icon("star-filled" if self.item.favorite else "star", None, 15)
        )
        self._favorite.setToolTip(
            "Remove from favorites" if self.item.favorite else "Add to favorites"
        )
        self._favorite.setVisible(bool(self.item.favorite or self.underMouse()))
        self._update_elided_text()

    def _favorite_clicked(self, *_args) -> None:
        self.grid._toggle_favorite(self.item)

    def _menu_clicked(self) -> None:
        pos = self._menu.mapToGlobal(QPoint(self._menu.width(), self._menu.height()))
        self.grid._show_menu(self.item, pos)

    def _show_menu(self, pos: QPoint) -> None:
        if not self.item.selected:
            self.grid._set_item_selected(self.item, True)
        self.grid._show_menu(self.item, self.mapToGlobal(pos))

    def enterEvent(self, event) -> None:  # noqa: N802
        self._date.setVisible(False)
        self._quick.setVisible(True)
        self._favorite.setVisible(True)
        self._menu.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._date.setVisible(True)
        self._quick.setVisible(False)
        self._favorite.setVisible(self.item.favorite)
        self._menu.setVisible(False)
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.grid._play(self.item)
        super().mouseDoubleClickEvent(event)


class ClipGrid(QScrollArea):
    """Scrollable grouped grid with QListWidget-compatible item helpers."""

    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.window_ref = window
        self.setObjectName("clipGrid")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.content = QWidget(self)
        self.content.setObjectName("clipGridContent")
        self.setWidget(self.content)
        self._root = QVBoxLayout(self.content)
        self._root.setContentsMargins(16, 10, 16, 16)
        self._root.setSpacing(14)
        self._empty = QWidget(self.content)
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.setContentsMargins(24, 80, 24, 24)
        empty_layout.setSpacing(8)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._empty_icon = QLabel(self._empty)
        self._empty_icon.setPixmap(theme.icon("folder", None, 44).pixmap(44, 44))
        self._empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self._empty_title_label = QLabel("No clips yet", self._empty)
        self._empty_title_label.setObjectName("emptyTitle")
        self._empty_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._empty_title_label)
        self._empty_subtitle_label = QLabel("Save a clip to see it here.", self._empty)
        self._empty_subtitle_label.setObjectName("emptySubtitle")
        self._empty_subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_subtitle_label.setWordWrap(True)
        empty_layout.addWidget(self._empty_subtitle_label)

        # Library empty state actions (Linux Adw.StatusPage parity).
        self._empty_library_actions = QWidget(self._empty)
        library_actions = QVBoxLayout(self._empty_library_actions)
        library_actions.setContentsMargins(0, 6, 0, 0)
        library_actions.setSpacing(8)
        library_actions.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        primary_row = QHBoxLayout()
        primary_row.setSpacing(8)
        primary_row.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._empty_save_btn = QPushButton("Save Clip", self._empty_library_actions)
        self._empty_save_btn.setObjectName("primaryButton")
        self._empty_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._empty_save_btn.clicked.connect(
            lambda: self.window_ref._on_save_clip()
        )
        primary_row.addWidget(self._empty_save_btn)
        self._empty_import_btn = QPushButton(
            "Import clips…", self._empty_library_actions
        )
        self._empty_import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._empty_import_btn.clicked.connect(
            lambda: self.window_ref._prompt_import_clips()
        )
        primary_row.addWidget(self._empty_import_btn)
        library_actions.addLayout(primary_row)
        secondary_row = QHBoxLayout()
        secondary_row.setSpacing(8)
        secondary_row.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._empty_folder_btn = QPushButton(
            "Open clips folder", self._empty_library_actions
        )
        self._empty_folder_btn.setObjectName("flatButton")
        self._empty_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._empty_folder_btn.clicked.connect(
            lambda: self.window_ref._open_clips_folder()
        )
        secondary_row.addWidget(self._empty_folder_btn)
        self._empty_settings_btn = QPushButton(
            "Capture settings", self._empty_library_actions
        )
        self._empty_settings_btn.setObjectName("flatButton")
        self._empty_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._empty_settings_btn.clicked.connect(
            lambda: self.window_ref._on_settings()
        )
        secondary_row.addWidget(self._empty_settings_btn)
        library_actions.addLayout(secondary_row)
        self._empty_hint_label = QLabel(
            "Ctrl+S saves a clip from this window", self._empty_library_actions
        )
        self._empty_hint_label.setObjectName("emptyHint")
        self._empty_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        library_actions.addWidget(self._empty_hint_label)
        empty_layout.addWidget(self._empty_library_actions)

        # Filtered/search empty state action.
        self._empty_filtered_actions = QWidget(self._empty)
        filtered_actions = QHBoxLayout(self._empty_filtered_actions)
        filtered_actions.setContentsMargins(0, 6, 0, 0)
        filtered_actions.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._empty_clear_btn = QPushButton("Show all clips", self._empty_filtered_actions)
        self._empty_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._empty_clear_btn.clicked.connect(
            lambda: self.window_ref._clear_empty_filter()
        )
        filtered_actions.addWidget(self._empty_clear_btn)
        empty_layout.addWidget(self._empty_filtered_actions)
        self._empty_filtered_actions.setVisible(False)

        self._root.addWidget(self._empty)
        self._root.addStretch(1)
        self._sections_layout: Optional[QVBoxLayout] = None
        self.items: list[ClipItem] = []
        self._cards: dict[str, ClipCard] = {}
        self._sections: list[QWidget] = []
        self._current: Optional[ClipItem] = None
        self._tile_size = (224, 126)
        self._signals_blocked = False
        self._empty_title = "No clips yet"
        self._empty_subtitle = "Save a clip to see it here."
        self._empty_filtered = False
        self._empty_visible = True

    # compatibility / configuration helpers
    def category_meta(self) -> dict:
        return getattr(self.window_ref, "_category_meta", {})

    def _play(self, item: ClipItem) -> None:
        self.window_ref._play_clip(item.clip)

    def _trim(self, item: ClipItem) -> None:
        self.window_ref._prompt_trim_clip(item.clip)

    def _copy_path(self, item: ClipItem) -> None:
        self.window_ref._copy_clip_path(item.clip)

    def _delete(self, item: ClipItem) -> None:
        self.window_ref._delete_clip_with_confirm(item.clip)

    def _toggle_favorite(self, item: ClipItem) -> None:
        self.window_ref._toggle_favorite(item.clip)

    def _show_menu(self, item: ClipItem, global_pos: QPoint) -> None:
        self.window_ref._show_clip_context_menu(item.clip, global_pos)

    def start_drag(self, item: ClipItem) -> None:
        handler = getattr(self.window_ref, "_start_clip_drag", None)
        if callable(handler):
            handler(item.clip)

    # QListWidget-like proxy API
    def count(self) -> int:
        return len(self.items)

    def item(self, index: int) -> Optional[ClipItem]:
        if 0 <= index < len(self.items):
            return self.items[index]
        return None

    def item_by_path(self, path: str) -> Optional[ClipItem]:
        for item in self.items:
            if item.path_key == str(path):
                return item
        return None

    def itemAt(self, pos) -> Optional[ClipItem]:  # noqa: N802
        """QListWidget-compatible hit test for a point in the grid."""
        point = QPoint(pos)
        for base in (self.viewport(), self):
            try:
                for item in self.items:
                    card = self._cards.get(item.path_key)
                    if card is None or card.isHidden():
                        continue
                    local = card.mapFrom(base, point)
                    if card.rect().contains(local):
                        return item
            except Exception:
                continue
        return None

    def visualItemRect(self, item: ClipItem) -> QRect:  # noqa: N802
        """QListWidget-compatible card rectangle in viewport coordinates."""
        if item is None:
            return QRect()
        card = self._cards.get(item.path_key)
        if card is None:
            return QRect()
        try:
            top_left = card.mapTo(self.viewport(), QPoint(0, 0))
        except Exception:
            return QRect()
        return QRect(top_left, card.size())

    def selectedItems(self) -> list[ClipItem]:  # noqa: N802
        return [item for item in self.items if item.selected]

    def currentItem(self) -> Optional[ClipItem]:  # noqa: N802
        return self._current

    def currentRow(self) -> int:  # noqa: N802
        if self._current is None:
            return -1
        try:
            return self.items.index(self._current)
        except ValueError:
            return -1

    def setCurrentItem(self, item: Optional[ClipItem]) -> None:  # noqa: N802
        if item is None:
            self._current = None
            return
        if item not in self.items:
            return
        if self._current is not item:
            if self._current is not None:
                self._current.current = False
            self._current = item
            item.current = True
        self._set_only_selected(item)
        self._notify_selection()

    def setCurrentRow(self, row: int) -> None:  # noqa: N802
        item = self.item(row)
        if item is not None:
            self.setCurrentItem(item)

    def clearSelection(self) -> None:  # noqa: N802
        changed = False
        for item in self.items:
            if item.selected:
                item.selected = False
                changed = True
                if item.card is not None:
                    item.card.sync_from_item()
        if changed and not self._signals_blocked:
            self._emit_selection_changed()

    def setCurrentRowSilently(self, row: int) -> None:  # noqa: N802
        item = self.item(row)
        if item is not None:
            self._current = item
            item.current = True

    def blockSignals(self, block: bool) -> bool:  # noqa: N802
        old = self._signals_blocked
        self._signals_blocked = bool(block)
        return old

    def _notify_selection(self) -> None:
        if not self._signals_blocked:
            self._emit_selection_changed()

    def _emit_selection_changed(self) -> None:
        try:
            self.window_ref._on_selection_changed()
        except Exception:
            pass

    def _set_only_selected(self, target: ClipItem) -> None:
        for item in self.items:
            selected = item is target
            if item.selected != selected:
                item.selected = selected
                if item.card is not None:
                    item.card.sync_from_item()

    def _set_item_selected(self, item: ClipItem, selected: bool) -> None:
        if item not in self.items:
            return
        if item.selected == selected:
            if item.card is not None:
                item.card.sync_from_item()
            return
        item.selected = selected
        if selected:
            self._current = item
            item.current = True
        elif self._current is item:
            self._current = None
            item.current = False
        if item.card is not None:
            item.card.sync_from_item()
        self._notify_selection()

    # content build
    def set_empty_state(
        self,
        title: str,
        subtitle: str,
        *,
        filtered: bool = False,
        clear_label: str = "",
    ) -> None:
        self._empty_title = str(title)
        self._empty_subtitle = str(subtitle)
        self._empty_filtered = bool(filtered)
        self._empty_title_label.setText(self._empty_title)
        self._empty_subtitle_label.setText(self._empty_subtitle)
        if hasattr(self, "_empty_library_actions"):
            self._empty_library_actions.setVisible(not self._empty_filtered)
            self._empty_filtered_actions.setVisible(self._empty_filtered)
            self._empty_clear_btn.setText(str(clear_label or "Show all clips"))

    def set_empty_hint(self, text: str) -> None:
        if hasattr(self, "_empty_hint_label"):
            self._empty_hint_label.setText(str(text))

    def set_empty_library_subtitle(self, text: str) -> None:
        self._empty_subtitle = str(text)
        if not getattr(self, "_empty_filtered", False):
            self._empty_subtitle_label.setText(self._empty_subtitle)

    def _clear_sections(self) -> None:
        if self._sections_layout is not None:
            while self._sections_layout.count():
                entry = self._sections_layout.takeAt(0)
                widget = entry.widget()
                if widget is not None:
                    widget.deleteLater()
            try:
                self._root.removeItem(self._sections_layout)
            except Exception:
                pass
            self._sections_layout = None
        self._sections = []
        self._cards = {}

    def rebuild(
        self,
        sections: list[tuple[str, list[ClipItem]]],
        *,
        tile_size: tuple[int, int],
        category_meta: dict,
        category_style_fn: Callable[[dict, str], tuple[str, str]],
        category_icon_fn: Callable[[str], str],
        category_accent_fn: Callable[[str], str],
    ) -> None:
        self._clear_sections()
        self._tile_size = tile_size
        self.items = []
        self._current = None
        for _category, items in sections:
            self.items.extend(items)
        if not self.items:
            self._empty.setVisible(True)
            if self._root.indexOf(self._empty) < 0:
                self._root.insertWidget(0, self._empty)
            return
        self._empty.setVisible(False)
        self._root.removeWidget(self._empty)
        self._sections_layout = QVBoxLayout()
        self._sections_layout.setContentsMargins(0, 0, 0, 0)
        self._sections_layout.setSpacing(12)
        self._root.insertLayout(0, self._sections_layout)
        for category, items in sections:
            if not items:
                continue
            section = QWidget(self.content)
            section_layout = QVBoxLayout(section)
            section_layout.setContentsMargins(0, 0, 0, 0)
            section_layout.setSpacing(8)
            header = CategoryHeader(self, category)
            header_layout = QHBoxLayout(header)
            header_layout.setContentsMargins(0, 4, 0, 5)
            header_layout.setSpacing(7)
            if category:
                color_key, icon_key = category_style_fn(category_meta, category)
            else:
                color_key, icon_key = "gray", "folder"
            icon_label = QLabel(header)
            icon_label.setPixmap(
                theme.category_swatch_icon(color_key, icon_key).pixmap(16, 16)
            )
            icon_label.setFixedSize(16, 16)
            icon_label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            header_layout.addWidget(icon_label)
            title = QLabel(category or "Uncategorized", header)
            title.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            title.setObjectName("sectionHeaderTitle")
            title.setToolTip(
                f"Drop clips here or click to filter {category or 'Uncategorized'}"
            )
            header_layout.addWidget(title)
            count = QLabel(
                f"{len(items)} clip" + ("" if len(items) == 1 else "s"), header
            )
            count.setObjectName("sectionHeaderCount")
            count.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            header_layout.addWidget(count)
            header_layout.addStretch(1)
            section_layout.addWidget(header)
            flow_widget = QWidget(section)
            flow = FlowLayout(flow_widget, margin=0, h_spacing=12, v_spacing=12)
            for item in items:
                card = ClipCard(self, item, tile_size[0], tile_size[1])
                flow.addWidget(card)
                self._cards[item.path_key] = card
            section_layout.addWidget(flow_widget)
            self._sections_layout.addWidget(section)
            self._sections.append(section)

    def set_tile_size(self, tile_size: tuple[int, int]) -> None:
        self._tile_size = tile_size
        for card in self._cards.values():
            card.set_tile_size(*tile_size)
        if self._sections_layout is not None:
            self._sections_layout.invalidate()
        self.content.adjustSize()

    def update_thumbnail(self, path: str, icon: QIcon) -> None:
        item = self.item_by_path(path)
        if item is not None:
            item.setIcon(icon)

    def refresh_item_selection(self) -> None:
        for item in self.items:
            if item.card is not None:
                item.card.sync_from_item()
