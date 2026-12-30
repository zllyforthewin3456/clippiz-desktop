"""Main gallery window for the Windows Clippiz app."""
from __future__ import annotations

import json
import math
import re
import sys
import time
import urllib.parse
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QEventLoop,
    QFileSystemWatcher,
    QMimeData,
    QObject,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QDrag, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

if sys.platform == "win32":
    from ..hotkey import register_hotkey, unregister_hotkey
else:  # pragma: no cover - non-Windows import fallback
    def register_hotkey(*_args, **_kwargs):
        raise OSError("Windows only")

    def unregister_hotkey(*_args, **_kwargs):
        return None

from .. import (
    config,
    favorites,
    library,
    maintenance,
    paths,
    player_state,
    profiles,
    share,
    sounds,
    trash,
    winutil,
)
from ..backend import create_controller
from ..obs import ObsError
from . import theme
from .category_style_dialog import (
    CategoryStyleDialog,
    NewCategoryDialog,
    RenameCategoryDialog,
)
from .clip_grid import CLIPS_MIME, ClipGrid, ClipItem, RailChipButton
from .hotkey_filter import WinHotkeyFilter
from .message_dialogs import QInputDialog, QMessageBox
from .move_dialog import MoveTargetDialog
from .player import PlayerWindow
from .rename_clip_dialog import RenameClipDialog
from .settings_dialog import SettingsDialog
from .trim_dialog import TrimDialog


def format_uptime(seconds) -> str:
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        total = 0
    total = max(0, total)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def paths_from_uri_list(payload: str) -> list[Path]:
    """Parse local file:// URIs from a text/uri-list payload."""
    if not isinstance(payload, str) or "\x00" in payload or len(payload) > 200000:
        return []
    paths: list[Path] = []
    seen: set[str] = set()
    for raw in payload.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parsed = urllib.parse.urlparse(line)
        if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
            continue
        decoded = urllib.parse.unquote(parsed.path)
        if not decoded:
            continue
        if re.match(r"^/[A-Za-z]:", decoded):
            decoded = decoded[1:]
        path = Path(decoded)
        key = str(path)
        if key not in seen:
            seen.add(key)
            paths.append(path)
    return paths


class _ThumbnailSignals(QObject):
    ready = Signal(str, str)
    timed = Signal(str, object, object)


class _ThumbnailLoader(QRunnable):
    def __init__(self, clip_path: Path, thumbs_dir: Path) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.clip_path = Path(clip_path)
        self.thumbs_dir = Path(thumbs_dir)
        self.signals = _ThumbnailSignals()

    def run(self) -> None:
        duration = None
        fps = None
        try:
            duration, fps = library.clip_timing(self.clip_path)
        except Exception:
            duration, fps = None, None
        try:
            if duration is not None or fps is not None:
                self.signals.timed.emit(str(self.clip_path), duration, fps)
        except RuntimeError:
            pass
        thumb = ""
        try:
            result = library.thumbnail_path(self.clip_path, self.thumbs_dir)
            if result is not None:
                thumb = str(result)
        except Exception:
            thumb = ""
        try:
            self.signals.ready.emit(str(self.clip_path), thumb)
        except RuntimeError:
            pass


class _ClipCopySignals(QObject):
    finished = Signal(object, str)


class _ClipCopyJob(QRunnable):
    def __init__(self, path: Path | list[Path]) -> None:
        super().__init__()
        if isinstance(path, (list, tuple)):
            self.paths = [Path(item) for item in path]
        else:
            self.paths = [Path(path)]
        self.path = self.paths[0] if self.paths else Path()
        self.signals = _ClipCopySignals()

    def run(self) -> None:
        prepared: list[Path] = []
        try:
            for path in self.paths:
                prepared.append(share.prepare_mp4_for_paste(path))
        except (share.ShareError, OSError, ValueError) as exc:
            try:
                self.signals.finished.emit(None, str(exc))
            except RuntimeError:
                pass
        else:
            try:
                self.signals.finished.emit(prepared, "")
            except RuntimeError:
                pass


class _SaveSignals(QObject):
    finished = Signal(str, str)


class _SaveJob(QRunnable):
    def __init__(self, controller, cfg: dict, seconds=None) -> None:
        super().__init__()
        self.controller = controller
        self.cfg = dict(cfg)
        self.seconds = seconds
        self.show_errors = True
        self.on_done = None
        self.signals = _SaveSignals()

    def run(self) -> None:
        try:
            if self.seconds is not None:
                saved_path = self.controller.save(
                    self.cfg, seconds=self.seconds
                )
            else:
                saved_path = self.controller.save(self.cfg)
        except Exception as exc:
            try:
                self.signals.finished.emit("", str(exc) or type(exc).__name__)
            except RuntimeError:
                pass
        else:
            try:
                self.signals.finished.emit(str(saved_path or ""), "")
            except RuntimeError:
                pass


class _MergeSignals(QObject):
    finished = Signal(object, str)


class _MergeJob(QRunnable):
    def __init__(self, paths: list[Path]) -> None:
        super().__init__()
        self.paths = [Path(path) for path in paths]
        self.signals = _MergeSignals()

    def run(self) -> None:
        try:
            output = library.merge_clips(self.paths)
        except Exception as exc:
            try:
                self.signals.finished.emit(None, str(exc) or type(exc).__name__)
            except RuntimeError:
                pass
        else:
            try:
                self.signals.finished.emit(output, "")
            except RuntimeError:
                pass


class _TrimSignals(QObject):
    finished = Signal(object, str, str)


class _TrimJob(QRunnable):
    def __init__(
        self,
        path: Path,
        *,
        start: float,
        end: float,
        duration: float | None,
    ) -> None:
        super().__init__()
        self.path = Path(path)
        self.start = start
        self.end = end
        self.duration = duration
        self.signals = _TrimSignals()

    def run(self) -> None:
        try:
            output = library.trim_clip(
                self.path,
                start=self.start,
                end=self.end,
                duration=self.duration,
            )
        except Exception as exc:
            try:
                self.signals.finished.emit(None, str(exc), str(self.path))
            except RuntimeError:
                pass
        else:
            try:
                self.signals.finished.emit(output, "", str(self.path))
            except RuntimeError:
                pass


class _ImportSignals(QObject):
    finished = Signal(object, int, list)


class _ImportJob(QRunnable):
    def __init__(self, sources: list[Path], category: str, clips_dir: Path) -> None:
        super().__init__()
        # The window owns the job until its queued completion is delivered.
        self.setAutoDelete(False)
        self.sources = sources
        self.category = category
        self.clips_dir = clips_dir
        self.signals = _ImportSignals()

    def run(self) -> None:
        imported = 0
        errors = []
        for source in self.sources:
            try:
                library.import_clip(source, self.category, self.clips_dir)
            except Exception as exc:
                errors.append(f"{source.name}: {type(exc).__name__}: {exc}")
            else:
                imported += 1
        self.signals.finished.emit(self, imported, errors)


_UNSET = object()


class SearchLineEdit(QLineEdit):
    """Search field with reliably centered leading and clear icons."""

    clearRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setClearButtonEnabled(False)
        self.setMaxLength(200)
        self.setTextMargins(32, 0, 32, 0)
        self._leading_icon = QLabel(self)
        self._leading_icon.setPixmap(theme.icon("search", None, 15).pixmap(15, 15))
        self._leading_icon.setFixedSize(16, 16)
        self._leading_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._leading_icon.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._clear_btn = QToolButton(self)
        self._clear_btn.setObjectName("searchClearButton")
        self._clear_btn.setIcon(theme.icon("close", None, 12))
        self._clear_btn.setIconSize(QSize(12, 12))
        self._clear_btn.setFixedSize(20, 20)
        self._clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._clear_btn.setToolTip("Clear search")
        self._clear_btn.setAccessibleName("Clear search")
        self._clear_btn.clicked.connect(self.clearRequested.emit)
        self._clear_btn.hide()
        self.textChanged.connect(self._sync_clear_button)
        self._place_icons()

    def _sync_clear_button(self, text: str) -> None:
        self._clear_btn.setVisible(bool(text))

    def _place_icons(self) -> None:
        height = self.height()
        self._leading_icon.move(16, max(0, (height - 16) // 2))
        self._clear_btn.move(
            max(4, self.width() - 12 - self._clear_btn.width()),
            max(0, (height - 20) // 2),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._place_icons()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self._place_icons()


class MainWindow(QMainWindow):
    HOTKEY_ID = 0x434C

    def __init__(
        self,
        *,
        config_path: Path | None = None,
        controller=None,
        start_timers: bool = True,
        favorites_path: Path | None = None,
    ) -> None:
        super().__init__()
        self.cfg_path = Path(config_path) if config_path is not None else paths.config_file()
        self.cfg = config.load_config(self.cfg_path)
        self.favorites_path = (
            Path(favorites_path)
            if favorites_path is not None
            else self.cfg_path.with_name("favorites.json")
        )
        self.category_meta_path = self.cfg_path.with_name("category_meta.json")
        self.player_positions_path = self.cfg_path.with_name(
            "player_positions.json"
        )
        self.controller = controller if controller is not None else create_controller(self.cfg)
        self.clips_dir = config.resolved_clips_dir(self.cfg)
        self.thumbs_dir = paths.thumbs_dir()
        self._ensure_clips_dir()
        self._favorites: set[str] = favorites.load_favorites(self.favorites_path)
        self._category_meta: dict = library.load_category_meta(
            self.category_meta_path
        )
        self._gallery_search = str(self.cfg.get("gallery_search") or "")
        self._gallery_sort = str(self.cfg.get("gallery_sort") or "newest")
        self._gallery_filter = self.cfg["gallery_filter"]

        self._busy = False
        self._capture_state = "disconnected"
        self._last_status: dict = {}
        self._empty_library_subtitle = "Save a clip to see it here."
        self._last_saved_counter = int(self.controller.status().get("saved_counter") or 0)
        self._clips: list[library.Clip] = []
        self._all_clips: list[library.Clip] = []
        self._clips_by_path: dict[str, library.Clip] = {}
        self._items_by_path: dict[str, ClipItem] = {}
        self._thumb_icons: dict[str, QIcon] = {}
        self._thumb_pending: set[str] = set()
        self._thumb_loaders: list[_ThumbnailLoader] = []
        self._copy_job: _ClipCopyJob | None = None
        self._merging = False
        self._merge_job: _MergeJob | None = None
        self._trimming_paths: set[str] = set()
        self._trim_jobs: list[_TrimJob] = []
        self._import_jobs: set[_ImportJob] = set()
        self._quit_after_import = False
        self._quit_after_copy = False
        self._quit_after_merge = False
        self._saving = False
        self._save_job: _SaveJob | None = None
        self._quit_after_save = False
        self._quit_after_trim = False
        self._active_profile: dict | None = None
        self._profile_candidate: dict | None = None
        self._profile_candidate_since = 0.0
        self._profile_candidate_active = False
        self._last_save_profile = None
        self._last_save_foreground = None
        self._foreground = winutil.ForegroundTracker()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)
        # Keep background thumbnail/metadata probes away from the general pool
        # so imports, saves, merges, trims and clipboard jobs never wait behind
        # slow ffmpeg invocations.
        self._thumb_pool = QThreadPool(self)
        self._thumb_pool.setMaxThreadCount(2)
        self._last_clip_signature = None
        self._players: list[PlayerWindow] = []
        self._tray: QSystemTrayIcon | None = None
        self._tray_available = False
        self._tray_notice_shown = False
        self._tray_open_action: QAction | None = None
        self._tray_save_action: QAction | None = None
        self._tray_capture_action: QAction | None = None
        self._tray_save_last_30_action: QAction | None = None
        self._tray_save_last_60_action: QAction | None = None
        self._tray_open_folder_action: QAction | None = None
        self._hotkey_filter = None
        self._hotkey_registered = False
        self._hotkey_hwnd = 0
        self._really_quit = False
        self._status_timer: QTimer | None = None
        self._clip_timer: QTimer | None = None
        self._clips_watcher: QFileSystemWatcher | None = None
        self._clips_change_timer: QTimer | None = None
        self._view_mode = (
            "compact"
            if str(self.cfg.get("gallery_view_mode") or "grid") == "compact"
            else "grid"
        )
        self._tile_size = (176, 99) if self._view_mode == "compact" else (224, 126)
        self._theme_watcher: QFileSystemWatcher | None = None
        self._theme_reload_timer = QTimer(self)
        self._theme_reload_timer.setSingleShot(True)
        self._theme_reload_timer.setInterval(250)
        self._theme_reload_timer.timeout.connect(self._reload_theme_from_watcher)
        self._shortcuts: list[QShortcut] = []

        self._enforce_storage_limits(announce=False)
        self.setWindowTitle(theme.active_app_name())
        self.setWindowIcon(theme.app_icon())
        self.resize(1120, 760)
        self.setMinimumSize(700, 500)
        self._build_ui()
        self._update_cfg_dependent_ui()
        self._populate_categories()
        self._refresh_clips(force=True)
        self._update_profile_ui()
        self._setup_shortcuts()
        self._setup_tray()
        self._setup_hotkey()
        self._setup_theme_watcher()
        self._apply_status(self.controller.status())

        if start_timers:
            self._status_timer = QTimer(self)
            self._status_timer.setInterval(2000)
            self._status_timer.timeout.connect(self._poll_status)
            self._status_timer.start()
            self._clip_timer = QTimer(self)
            self._clip_timer.setInterval(10000)
            self._clip_timer.timeout.connect(self._refresh_visible_clips)
            self._clip_timer.timeout.connect(self._prune_share_copies)
            self._clip_timer.start()
            self._clips_change_timer = QTimer(self)
            self._clips_change_timer.setSingleShot(True)
            self._clips_change_timer.setInterval(120)
            self._clips_change_timer.timeout.connect(self._refresh_visible_clips)
            self._clips_watcher = QFileSystemWatcher(self)
            self._clips_watcher.directoryChanged.connect(self._schedule_clips_refresh)
            self._sync_clips_watcher(self._known_categories)
            QTimer.singleShot(100, self._poll_status)

    @property
    def tray_available(self) -> bool:
        return self._tray_available

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = theme.AmbientWidget(self)
        central.setObjectName("ambientRoot")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ------------------------------------------------ header bar
        header = QFrame(central)
        header.setObjectName("headerBar")
        header.setFixedHeight(56)
        h = QHBoxLayout(header)
        h.setContentsMargins(16, 8, 12, 8)
        h.setSpacing(8)
        self._brand_logo_label = QLabel(header)
        self._brand_logo_label.setPixmap(theme.logo_pixmap(26))
        self._brand_logo_label.setFixedSize(26, 26)
        h.addWidget(self._brand_logo_label)
        h.addSpacing(4)
        self._app_title_label = QLabel(theme.active_app_name(), header)
        self._app_title_label.setObjectName("appHeaderTitle")
        h.addWidget(self._app_title_label)
        self._refresh_btn = QPushButton(header)
        self._refresh_btn.setObjectName("iconButton")
        self._refresh_btn.setIcon(theme.icon("refresh", None, 16))
        self._refresh_btn.setIconSize(QSize(16, 16))
        self._refresh_btn.setToolTip("Refresh clips (F5)")
        self._refresh_btn.setAccessibleName("Refresh clips")
        self._refresh_btn.clicked.connect(self._on_refresh_clicked)
        h.addWidget(self._refresh_btn)
        self._profile_label = QLabel("", header)
        self._profile_label.setObjectName("profileBadge")
        self._profile_label.setVisible(False)
        h.addWidget(self._profile_label)
        h.addStretch(1)
        self._folder_btn = QPushButton(header)
        self._folder_btn.setObjectName("iconButton")
        self._folder_btn.setIcon(theme.icon("folder", None, 16))
        self._folder_btn.setIconSize(QSize(16, 16))
        self._folder_btn.setToolTip("Open clips folder")
        self._folder_btn.setAccessibleName("Open clips folder")
        self._folder_btn.clicked.connect(self._open_clips_folder)
        self._open_folder_btn = self._folder_btn
        self._settings_btn = QPushButton(header)
        self._settings_btn.setObjectName("iconButton")
        self._settings_btn.setIcon(theme.icon("settings", None, 16))
        self._settings_btn.setIconSize(QSize(16, 16))
        self._settings_btn.setToolTip("Settings")
        self._settings_btn.setAccessibleName("Settings")
        self._settings_btn.clicked.connect(self._on_settings)
        self._save_btn = QPushButton(" Save Clip", header)
        self._save_btn.setObjectName("saveClipButton")
        self._save_btn.setIcon(theme.icon("record", None, 15))
        self._save_btn.setIconSize(QSize(15, 15))
        self._save_btn.setToolTip("Save the current replay buffer clip")
        self._save_btn.clicked.connect(self._on_save_clip)
        h.addWidget(self._save_btn)
        h.addWidget(self._settings_btn)
        h.addWidget(self._folder_btn)
        outer.addWidget(header)

        # ------------------------------------------------- body row
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)

        # Left rail: library navigation + recent stats + recorder controls.
        rail = QFrame(central)
        rail.setObjectName("libraryRail")
        rail.setFixedWidth(188)
        self._rail = rail
        rail_col = QVBoxLayout(rail)
        rail_col.setContentsMargins(0, 0, 0, 0)
        rail_col.setSpacing(0)

        rail_scroller = QScrollArea(rail)
        rail_scroller.setWidgetResizable(True)
        rail_scroller.setFrameShape(QFrame.Shape.NoFrame)
        rail_scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail_scroller.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        rail_body = QWidget()
        rail_body.setObjectName("transparentPane")
        rbl = QVBoxLayout(rail_body)
        rbl.setContentsMargins(10, 12, 10, 12)
        rbl.setSpacing(8)
        rail_heading = QLabel("Library", rail_body)
        rail_heading.setObjectName("railHeading")
        rail_heading.setContentsMargins(8, 4, 8, 0)
        rbl.addWidget(rail_heading)
        self._rail_categories_layout = QVBoxLayout()
        self._rail_categories_layout.setContentsMargins(0, 0, 0, 0)
        self._rail_categories_layout.setSpacing(2)
        rbl.addLayout(self._rail_categories_layout)

        def section_divider() -> QFrame:
            line = QFrame(rail_body)
            line.setObjectName("sectionDivider")
            line.setFixedHeight(1)
            line.setStyleSheet(
                f"background-color: {theme.active_theme()['border']}; border: none;"
            )
            return line

        rbl.addWidget(section_divider())
        self._stat_clip_box = QPushButton(rail_body)
        self._stat_clip_box.setObjectName("statCardButton")
        self._stat_clip_box.setFixedHeight(64)
        self._stat_clip_box.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stat_clip_box.setToolTip("Play the latest saved clip")
        self._stat_clip_box.clicked.connect(self._play_latest_clip)
        clip_stat_layout = QVBoxLayout(self._stat_clip_box)
        clip_stat_layout.setContentsMargins(8, 6, 8, 6)
        clip_stat_layout.setSpacing(3)
        cap = QLabel("Latest capture", self._stat_clip_box)
        cap.setObjectName("railStatCaption")
        clip_stat_layout.addWidget(cap)
        self._stat_clip_val = theme.ElidedLabel(
            "—", self._stat_clip_box, mode=Qt.TextElideMode.ElideMiddle
        )
        self._stat_clip_val.setObjectName("railStatValue")
        clip_stat_layout.addWidget(self._stat_clip_val)
        self._stat_clip_detail = theme.ElidedLabel(
            "", self._stat_clip_box, mode=Qt.TextElideMode.ElideRight
        )
        self._stat_clip_detail.setObjectName("railStatDetail")
        clip_stat_layout.addWidget(self._stat_clip_detail)
        for child in (cap, self._stat_clip_val, self._stat_clip_detail):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        rbl.addWidget(self._stat_clip_box)

        library_stat = QWidget(rail_body)
        lib_stat_layout = QVBoxLayout(library_stat)
        lib_stat_layout.setContentsMargins(8, 4, 8, 6)
        lib_stat_layout.setSpacing(3)
        cap = QLabel("Library totals", library_stat)
        cap.setObjectName("railStatCaption")
        lib_stat_layout.addWidget(cap)
        self._stat_library_val = theme.ElidedLabel(
            "0 clips", library_stat, mode=Qt.TextElideMode.ElideMiddle
        )
        self._stat_library_val.setObjectName("railStatValue")
        lib_stat_layout.addWidget(self._stat_library_val)
        self._stat_library_detail = theme.ElidedLabel(
            "", library_stat, mode=Qt.TextElideMode.ElideRight
        )
        self._stat_library_detail.setObjectName("railStatDetail")
        lib_stat_layout.addWidget(self._stat_library_detail)
        rbl.addWidget(library_stat)
        rbl.addStretch(1)
        rail_scroller.setWidget(rail_body)
        rail_col.addWidget(rail_scroller, 1)

        status = QFrame(rail)
        status.setObjectName("railStatus")
        sl = QVBoxLayout(status)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(5)
        status_heading = QHBoxLayout()
        status_heading.setSpacing(7)
        self._dot = QLabel("●", status)
        self._dot.setObjectName("statusDot")
        self._dot.setProperty("state", "disconnected")
        status_heading.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignVCenter)
        status_title = QLabel("Recorder", status)
        status_title.setObjectName("statusTitle")
        status_heading.addWidget(status_title, 1)
        self._spinner = theme.BusySpinner(status, 14)
        self._spinner.setVisible(False)
        status_heading.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        sl.addLayout(status_heading)
        self._status_label = QLabel("", status)
        self._status_label.setObjectName("statusMessage")
        self._status_label.setWordWrap(True)
        self._status_label.setMaximumWidth(160)
        self._status_message_label = self._status_label
        sl.addWidget(self._status_label)
        cap = QLabel("Replay buffer", status)
        cap.setObjectName("railStatCaption")
        sl.addWidget(cap)
        self._stat_buffer_val = QLabel("—", status)
        self._stat_buffer_val.setObjectName("railStatValue")
        sl.addWidget(self._stat_buffer_val)
        self._stat_buffer_detail = theme.ElidedLabel(
            "", status, mode=Qt.TextElideMode.ElideRight
        )
        self._stat_buffer_detail.setObjectName("railStatDetail")
        sl.addWidget(self._stat_buffer_detail)
        self._stop_btn = QPushButton("Stop capture", status)
        self._stop_btn.setObjectName("flatButton")
        self._stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stop_btn.setToolTip(
            "Stop recording and clear the current replay buffer"
        )
        self._stop_btn.setVisible(False)
        self._stop_btn.clicked.connect(self._on_stop_capture)
        sl.addWidget(self._stop_btn)
        self._retry_btn = QPushButton("Retry capture", status)
        self._retry_btn.setObjectName("flatButton")
        self._retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._retry_btn.setToolTip("Start or restart the replay buffer capture")
        self._retry_btn.setVisible(False)
        self._retry_btn.clicked.connect(self._on_retry_capture)
        sl.addWidget(self._retry_btn)
        # Compatibility alias for older callers/tests that referenced the
        # previous single toggle button.
        self._capture_btn = self._stop_btn
        self._hotkey_hint = QLabel("", status)
        self._hotkey_hint.setObjectName("hotkeyHint")
        self._hotkey_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hotkey_badge = self._hotkey_hint
        sl.addWidget(self._hotkey_hint)
        self._change_hotkey_btn = QPushButton("Change save shortcut…", status)
        self._change_hotkey_btn.setObjectName("railActionButton")
        self._change_hotkey_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._change_hotkey_btn.setToolTip(
            "Open Settings → Hotkey to record a new save shortcut"
        )
        self._change_hotkey_btn.clicked.connect(self._open_hotkey_settings)
        sl.addWidget(self._change_hotkey_btn)
        self._hotkey_banner = QPushButton("Set up hotkey", status)
        self._hotkey_banner.setObjectName("railActionButton")
        self._hotkey_banner.setProperty("accent", True)
        self._hotkey_banner.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hotkey_banner.setVisible(False)
        self._hotkey_banner.clicked.connect(self._open_hotkey_settings)
        sl.addWidget(self._hotkey_banner)
        rail_col.addWidget(status)
        body.addWidget(rail)

        # Right workspace.
        main = QWidget(central)
        main.setObjectName("transparentPane")
        main_col = QVBoxLayout(main)
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(0)
        body.addWidget(main, 1)

        filter_bar = QFrame(main)
        filter_bar.setObjectName("filterBar")
        fb = QHBoxLayout(filter_bar)
        fb.setContentsMargins(12, 8, 12, 8)
        fb.setSpacing(8)
        self._search_edit = SearchLineEdit(filter_bar)
        self._search_edit.setObjectName("searchEdit")
        self._search_edit.setPlaceholderText("Search clips")
        self._search_edit.setText(self._gallery_search)
        self._search_edit._sync_clear_button(self._gallery_search)
        self._search_edit.textChanged.connect(self._on_search_changed)
        self._search_edit.returnPressed.connect(self._apply_search_now)
        self._search_edit.clearRequested.connect(self._clear_search)
        self._search_debounce_timer = QTimer(self)
        self._search_debounce_timer.setSingleShot(True)
        self._search_debounce_timer.setInterval(320)
        self._search_debounce_timer.timeout.connect(self._apply_search_change)
        fb.addWidget(self._search_edit, 1)
        self._game_filter_combo = QComboBox(filter_bar)
        self._game_filter_combo.setObjectName("gameFilterCombo")
        self._game_filter_combo.setMinimumWidth(130)
        self._game_filter_combo.setToolTip("Filter by game or category")
        self._game_filter_combo.currentIndexChanged.connect(
            self._on_game_filter_changed
        )
        fb.addWidget(self._game_filter_combo)
        self._sort_combo = QComboBox(filter_bar)
        self._sort_combo.setObjectName("sortCombo")
        for label, value in (
            ("Newest first", "newest"),
            ("Oldest first", "oldest"),
            ("Name A–Z", "name_asc"),
            ("Name Z–A", "name_desc"),
            ("Largest first", "largest"),
            ("Smallest first", "smallest"),
            ("Longest first", "longest"),
            ("Shortest first", "shortest"),
        ):
            self._sort_combo.addItem(label, value)
        sort_index = self._sort_combo.findData(self._gallery_sort)
        self._sort_combo.setCurrentIndex(sort_index if sort_index >= 0 else 0)
        self._sort_combo.setToolTip("Sort the visible clips")
        self._sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        fb.addWidget(self._sort_combo)
        self._view_mode_combo = QComboBox(filter_bar)
        self._view_mode_combo.setObjectName("viewModeCombo")
        self._view_mode_combo.addItem("Grid", "grid")
        self._view_mode_combo.addItem("Compact", "compact")
        self._view_mode_combo.setToolTip("Clip grid density")
        self._view_mode_combo.currentIndexChanged.connect(
            self._on_view_mode_changed
        )
        view_index = self._view_mode_combo.findData(self._view_mode)
        self._view_mode_combo.blockSignals(True)
        self._view_mode_combo.setCurrentIndex(view_index if view_index >= 0 else 0)
        self._view_mode_combo.blockSignals(False)
        fb.addWidget(self._view_mode_combo)
        main_col.addWidget(filter_bar)

        # Library heading.
        heading = QWidget(main)
        hl = QHBoxLayout(heading)
        hl.setContentsMargins(16, 10, 16, 8)
        hl.setSpacing(4)
        title_stack = QVBoxLayout()
        title_stack.setSpacing(2)
        self._library_title = QLabel("Your clips", heading)
        self._library_title.setObjectName("libraryTitle")
        title_stack.addWidget(self._library_title)
        self._library_subtitle = theme.ElidedLabel(str(self.clips_dir), heading)
        self._library_subtitle.setObjectName("librarySubtitle")
        self._library_subtitle.setToolTip(str(self.clips_dir))
        self._library_subtitle.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        title_stack.addWidget(self._library_subtitle)
        hl.addLayout(title_stack, 1)

        def heading_button(text: str, icon_name: str | None, tip: str) -> QPushButton:
            button = QPushButton(text, heading)
            button.setObjectName("flatButton")
            button.setProperty("flat", True)
            if icon_name:
                button.setIcon(theme.icon(icon_name, None, 15))
                button.setIconSize(QSize(15, 15))
            button.setToolTip(tip)
            return button

        self._import_clips_btn = heading_button(
            "Import", "import", "Copy external video clips into the library"
        )
        self._import_clips_btn.clicked.connect(self._prompt_import_clips)
        hl.addWidget(self._import_clips_btn)
        self._new_cat_btn = heading_button(
            "New category", "plus", "Create a category for organizing clips"
        )
        self._new_cat_btn.clicked.connect(self._on_new_category)
        hl.addWidget(self._new_cat_btn)
        self._style_cat_btn = heading_button(
            "Style", None, "Choose a color and icon for the selected category"
        )
        self._style_cat_btn.clicked.connect(self._on_style_category)
        self._style_cat_btn.setVisible(False)
        hl.addWidget(self._style_cat_btn)
        self._rename_cat_btn = heading_button(
            "Rename", None, "Rename the selected category"
        )
        self._rename_cat_btn.clicked.connect(self._on_rename_category)
        self._rename_cat_btn.setVisible(False)
        hl.addWidget(self._rename_cat_btn)
        self._delete_cat_btn = heading_button(
            "Delete", None, "Delete the category (clips move to Uncategorized)"
        )
        self._delete_cat_btn.clicked.connect(self._on_delete_category)
        self._delete_cat_btn.setVisible(False)
        hl.addWidget(self._delete_cat_btn)
        self._count_pill = QLabel("0 clips", heading)
        self._count_pill.setObjectName("libraryCount")
        hl.addWidget(self._count_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        main_col.addWidget(heading)

        self._storage_warning_label = QLabel("", main)
        self._storage_warning_label.setObjectName("storageWarning")
        self._storage_warning_label.setWordWrap(True)
        self._storage_warning_label.setVisible(False)
        warning_wrap = QHBoxLayout()
        warning_wrap.setContentsMargins(16, 0, 16, 8)
        warning_wrap.addWidget(self._storage_warning_label)
        main_col.addLayout(warning_wrap)

        # Batch selection action bar.
        selection_wrap = QHBoxLayout()
        selection_wrap.setContentsMargins(16, 0, 16, 8)
        self._selection_bar = QFrame(main)
        self._selection_bar.setObjectName("selectionBar")
        self._selection_bar.setVisible(False)
        batch = QHBoxLayout(self._selection_bar)
        batch.setContentsMargins(10, 5, 8, 5)
        batch.setSpacing(4)
        self._selection_label = QLabel("0 selected", self._selection_bar)
        self._selection_label.setObjectName("statusTitle")
        self._selection_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        batch.addWidget(self._selection_label, 1)

        def selection_button(text: str, callback, *, danger: bool = False) -> QPushButton:
            button = QPushButton(text, self._selection_bar)
            button.setObjectName("selectionAction")
            if danger:
                button.setProperty("selectionDanger", True)
            button.clicked.connect(callback)
            batch.addWidget(button)
            return button

        self._batch_merge_btn = selection_button(
            "Merge", lambda: self._on_merge_selected_clips()
        )
        self._batch_favorite_btn = selection_button(
            "★ Favorite", lambda: self._toggle_selected_favorites()
        )
        self._batch_copy_paths_btn = selection_button(
            "Copy paths", lambda: self._copy_selected_paths()
        )
        self._batch_move_btn = selection_button(
            "Move", lambda: self._move_selected_clips()
        )
        self._batch_copy_btn = selection_button(
            "Share", lambda: self._on_copy_selected_clips()
        )
        self._batch_delete_btn = selection_button(
            "Delete", lambda: self._delete_selected_clips(), danger=True
        )
        self._batch_clear_btn = selection_button(
            "Clear", lambda: self._clear_selection()
        )
        selection_wrap.addWidget(self._selection_bar)
        main_col.addLayout(selection_wrap)

        # Hidden legacy action buttons kept as stable command handles/tests.
        def hidden_action(name: str, callback) -> QPushButton:
            button = QPushButton(self)
            button.setObjectName(name)
            button.setVisible(False)
            button.clicked.connect(callback)
            return button

        self._play_btn = hidden_action("playAction", self._play_selected)
        self._copy_btn = hidden_action("copyAction", self._on_copy_clip)
        self._trim_btn = hidden_action("trimAction", self._on_trim_clicked)
        self._favorite_btn = hidden_action("favoriteAction", self._on_favorite_clicked)
        self._rename_btn = hidden_action("renameAction", self._on_rename_clicked)
        self._move_btn = hidden_action("moveAction", self._move_selected_clip)
        self._delete_btn = hidden_action("deleteAction", self._delete_selected_clip)

        # Hidden backing combo retained for persisted filter state + tests.
        self._category_combo = QComboBox(self)
        self._category_combo.setVisible(False)
        self._category_combo.currentIndexChanged.connect(self._on_category_changed)

        self._clip_list = ClipGrid(self, main)
        self._clip_list.set_empty_state(
            "No clips yet", "Save a clip to see it here."
        )
        main_col.addWidget(self._clip_list, 1)

        # Floating toast and hidden legacy status bar.
        self._toast = QLabel("", central)
        self._toast.setObjectName("toast")
        self._toast.setVisible(False)
        self._toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._toast.hide)
        self.statusBar().messageChanged.connect(self._on_status_message)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().hide()
        self._trim_progress = QProgressBar(self)
        self._trim_progress.setObjectName("busyProgress")
        self._trim_progress.setRange(0, 0)
        self._trim_progress.setMaximumWidth(130)
        self._trim_progress.setVisible(False)
        self._update_hotkey_badge()
        self._update_clip_buttons()
        self._update_category_buttons()
        self._refresh_stats()

    def _update_hotkey_badge(self) -> None:
        if not hasattr(self, "_hotkey_hint"):
            return
        hotkey = str(self.cfg.get("hotkey") or "Ctrl+Shift+S")
        self._hotkey_hint.setText(f"Save shortcut\n{hotkey}")
        self._hotkey_hint.setToolTip(f"Save clip hotkey: {hotkey}")
        if hasattr(self, "_hotkey_badge") and self._hotkey_badge is not self._hotkey_hint:
            self._hotkey_badge.setText(hotkey)

    def _update_cfg_dependent_ui(self) -> None:
        if not hasattr(self, "_save_btn"):
            return
        cfg = self.cfg
        active_cfg = self._effective_cfg() if hasattr(self, "_active_profile") else cfg
        hotkey = str(cfg.get("hotkey") or "Ctrl+Shift+S")
        try:
            buffer_seconds = int(
                active_cfg.get("buffer_seconds")
                or cfg.get("buffer_seconds")
                or 60
            )
        except (TypeError, ValueError):
            buffer_seconds = 60
        self._update_hotkey_badge()
        self._save_btn.setToolTip(
            f"Save the last {buffer_seconds} seconds (hotkey: {hotkey})"
        )
        self._empty_library_subtitle = (
            f"Press {hotkey} or click Save Clip during a game to save the last "
            f"{buffer_seconds} seconds. Saved clips show up here."
        )
        if hasattr(self, "_clip_list"):
            self._clip_list.set_empty_hint(
                f"Hotkey {hotkey} · Ctrl+S saves a clip from this window"
            )
            self._clip_list.set_empty_library_subtitle(
                self._empty_library_subtitle
            )
        self._refresh_stats()
        self._update_storage_warning()

    def _refresh_hotkey_banner(self) -> None:
        if not hasattr(self, "_hotkey_banner"):
            return
        hotkey = str(self.cfg.get("hotkey") or "Ctrl+Shift+S")
        if self._hotkey_registered:
            self._hotkey_banner.setVisible(False)
            return
        self._hotkey_banner.setText(f"Enable {hotkey}")
        self._hotkey_banner.setToolTip(
            f"Open Hotkey settings to set up {hotkey} for saving clips"
        )
        self._hotkey_banner.setVisible(True)

    def _sync_busy_ui(self) -> None:
        if not hasattr(self, "_save_btn"):
            return
        status = self._last_status or {}
        state = str(status.get("state") or self._capture_state)
        saving = bool(self._saving)
        status_saving = bool(status.get("save_in_progress"))
        save_busy = saving or status_saving
        stopped = state == "connected"
        if hasattr(self, "_save_btn"):
            self._save_btn.setEnabled(
                not save_busy and not self._busy and not stopped
            )
            self._save_btn.setText(" Saving…" if save_busy else " Save Clip")
        if hasattr(self, "_stop_btn"):
            self._stop_btn.setEnabled(
                not self._busy and not saving and not status_saving
            )
        if hasattr(self, "_retry_btn"):
            self._retry_btn.setEnabled(not self._busy and not saving)
        show_spinner = (
            bool(self._busy)
            or saving
            or state == "starting"
            or status_saving
        )
        if hasattr(self, "_spinner"):
            self._spinner.setVisible(show_spinner)
            self._spinner.setRunning(show_spinner)

    def _on_status_message(self, message: str) -> None:
        if not message or not hasattr(self, "_toast"):
            return
        if not self.isVisible():
            return
        kind = "info"
        lowered = message.lower()
        if any(word in lowered for word in ("failed", "error", "refusing", "invalid")):
            kind = "error"
        elif any(
            word in lowered
            for word in ("saved", "copied", "trimmed", "merged", "started", "reloaded", "deleted", "renamed", "moved")
        ):
            kind = "success"
        theme.set_dynamic_property(self._toast, "kind", kind)
        self._toast.setText(message)
        self._toast.adjustSize()
        self._position_toast()
        self._toast.show()
        self._toast.raise_()
        self._toast_timer.start(3200)

    def _position_toast(self) -> None:
        if not hasattr(self, "_toast") or self.centralWidget() is None:
            return
        area = self.centralWidget().rect()
        self._toast.adjustSize()
        width = min(max(self._toast.width(), 180), max(200, area.width() - 48))
        self._toast.setFixedWidth(width)
        self._toast.adjustSize()
        self._toast.move(
            max(16, (area.width() - self._toast.width()) // 2),
            max(18, area.height() - self._toast.height() - 28),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._position_toast()

    def _rail_chip_counts(self) -> dict[str, int]:
        counts = {
            config.GALLERY_FILTER_ALL: len(self._all_clips),
            config.GALLERY_FILTER_RECENT: len(
                library.filter_recent_clips(self._all_clips)
            ),
            config.GALLERY_FILTER_FAVORITES: sum(
                1 for clip in self._all_clips if self._is_favorite(clip)
            ),
            "": sum(1 for clip in self._all_clips if not clip.category),
        }
        for name in self._known_categories:
            counts[name] = sum(
                1 for clip in self._all_clips if clip.category == name
            )
        return counts

    def _update_rail_chip_counts(self) -> None:
        if not hasattr(self, "_chip_buttons"):
            return
        counts = self._rail_chip_counts()
        for button in self._chip_buttons:
            key = getattr(button, "_chip_category", None)
            if key is not None:
                button.set_count(counts.get(key, 0))

    def _rebuild_category_chips(self) -> None:
        if not hasattr(self, "_rail_categories_layout"):
            return
        while self._rail_categories_layout.count():
            item = self._rail_categories_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._chip_buttons = []
        counts = self._rail_chip_counts()
        category_names = self._known_categories
        selected = self._gallery_filter
        for index in range(self._category_combo.count()):
            data = self._category_combo.itemData(index)
            key = str(data) if isinstance(data, str) else config.GALLERY_FILTER_ALL
            label = (
                "All clips" if key == config.GALLERY_FILTER_ALL
                else "Recent 7d" if key == config.GALLERY_FILTER_RECENT
                else "Favorites" if key == config.GALLERY_FILTER_FAVORITES
                else "Uncategorized" if key == ""
                else key
            )
            button = RailChipButton(
                label,
                self._category_combo.itemIcon(index),
                counts.get(key, 0),
                key,
                self._rail,
                window_ref=self,
            )
            button._chip_category = key
            button.setChecked(key == selected)
            button.clicked.connect(
                lambda _checked=False, value=key: self._on_category_chip_clicked(value)
            )
            self._rail_categories_layout.addWidget(button)
            self._chip_buttons.append(button)
        self._rail_categories_layout.addStretch(1)

    def _sync_category_chips(self) -> None:
        if not hasattr(self, "_chip_buttons"):
            return
        selected = self._gallery_filter
        for button in self._chip_buttons:
            button.blockSignals(True)
            button.setChecked(getattr(button, "_chip_category", None) == selected)
            button.blockSignals(False)
        if hasattr(self, "_game_filter_combo"):
            self._game_filter_combo.blockSignals(True)
            idx = self._game_filter_combo.findData(selected)
            self._game_filter_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._game_filter_combo.blockSignals(False)

    def _on_category_chip_clicked(self, value: str) -> None:
        combo_index = self._combo_index_for_data(value)
        if combo_index >= 0:
            if self._category_combo.currentIndex() == combo_index:
                self._sync_category_chips()
            else:
                self._category_combo.setCurrentIndex(combo_index)
        self._sync_category_chips()

    def _on_clip_card_action(self, path: str, action: str) -> None:
        clip = self._clips_by_path.get(str(path))
        if clip is None:
            return
        if action == "play":
            self._play_clip(clip)
            return
        if action == "favorite":
            self._toggle_favorite(clip)
            return
        if action == "trim":
            self._prompt_trim_clip(clip)
            return
        item = self._items_by_path.get(str(path))
        if item is None:
            return
        if not item.isSelected():
            self._clip_list.clearSelection()
            item.setSelected(True)
        self._clip_list.setCurrentItem(item)
        if action == "menu":
            rect = self._clip_list.visualItemRect(item)
            self._on_clip_context_menu(rect.center())

    # ------------------------------------------------------------- helpers
    def refresh_theme_branding(self) -> None:
        """Refresh app name/logo/icon/tray/player branding after a theme reload."""
        app_name = theme.active_app_name()
        try:
            self.setWindowTitle(app_name)
        except Exception:
            pass
        if hasattr(self, "_app_title_label"):
            self._app_title_label.setText(app_name)
        if hasattr(self, "_brand_logo_label"):
            self._brand_logo_label.setPixmap(theme.logo_pixmap(26))
        self.setWindowIcon(theme.app_icon())
        if self._tray is not None:
            try:
                self._tray.setIcon(theme.app_icon())
                self._tray.setToolTip(f"{app_name} — game clipping software")
            except Exception:
                pass
        if self._tray_open_action is not None:
            self._tray_open_action.setText(f"Open {app_name}")
        if getattr(self, "_tray_quit_action", None) is not None:
            self._tray_quit_action.setText(f"Quit {app_name}")
        if getattr(self, "_clip_delegate", None) is not None:
            try:
                self._clip_list.viewport().update()
            except Exception:
                pass
        if getattr(self, "_category_combo", None) is not None and hasattr(self, "_populate_categories"):
            try:
                self._populate_categories()
            except Exception:
                pass
        for player in list(self._players):
            try:
                player.refresh_theme_branding()
            except Exception:
                pass
        self.update()

    @staticmethod
    def _dispose_dialog(dialog) -> None:
        dispose = getattr(dialog, "deleteLater", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:
                pass

    def _ensure_clips_dir(self) -> None:
        try:
            self.clips_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def _combo_index_for_data(self, value) -> int:
        for index in range(self._category_combo.count()):
            if self._category_combo.itemData(index) == value:
                return index
        return -1

    def _populate_categories(self, category_names: list[str] | None = None) -> None:
        desired = self._gallery_filter
        if category_names is None:
            category_names = library.list_categories(self.clips_dir)
        self._category_combo.blockSignals(True)
        self._category_combo.clear()
        self._category_combo.addItem(
            theme.category_swatch_icon("blue", "grid"), "All clips", config.GALLERY_FILTER_ALL
        )
        self._category_combo.addItem(
            theme.category_swatch_icon("teal", "clock"), "Recent 7d", config.GALLERY_FILTER_RECENT
        )
        self._category_combo.addItem(
            theme.category_swatch_icon("gray", "folder"), "Uncategorized", ""
        )
        self._category_combo.addItem(
            theme.category_swatch_icon("orange", "star"), "★ Favorites", config.GALLERY_FILTER_FAVORITES
        )
        for name in category_names:
            color_key, icon_key = library.category_style(self._category_meta, name)
            self._category_combo.addItem(
                theme.category_swatch_icon(color_key, icon_key),
                f"● {name}",
                name,
            )
        index = self._combo_index_for_data(desired)
        if index < 0:
            desired = config.GALLERY_FILTER_ALL
            self._gallery_filter = desired
            index = self._combo_index_for_data(desired)
        self._category_combo.setCurrentIndex(index if index >= 0 else 0)
        self._category_combo.blockSignals(False)
        if hasattr(self, "_game_filter_combo"):
            self._game_filter_combo.blockSignals(True)
            self._game_filter_combo.clear()
            self._game_filter_combo.addItem("Games", config.GALLERY_FILTER_ALL)
            self._game_filter_combo.addItem("Uncategorized", "")
            for name in category_names:
                self._game_filter_combo.addItem(name, name)
            gidx = self._game_filter_combo.findData(self._gallery_filter)
            self._game_filter_combo.setCurrentIndex(gidx if gidx >= 0 else 0)
            self._game_filter_combo.blockSignals(False)
        self._known_categories = tuple(category_names)
        self._rebuild_category_chips()
        self._update_category_buttons()

    def _selected_category(self):
        if not self._category_combo.count():
            return config.GALLERY_FILTER_ALL
        return self._category_combo.currentData()

    def _update_category_buttons(self) -> None:
        selected = self._gallery_filter
        specific = isinstance(selected, str) and selected not in (
            config.GALLERY_FILTER_ALL,
            config.GALLERY_FILTER_RECENT,
            config.GALLERY_FILTER_FAVORITES,
            "",
        )
        for button in (
            getattr(self, "_style_cat_btn", None),
            getattr(self, "_rename_cat_btn", None),
            getattr(self, "_delete_cat_btn", None),
        ):
            if button is not None:
                button.setVisible(specific)
                button.setEnabled(specific)

    def _on_selection_changed(self) -> None:
        self._update_clip_buttons()

    def _selected_clips(self) -> list[library.Clip]:
        selected_paths = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self._clip_list.selectedItems()
        }
        return [
            clip for clip in self._clips if str(clip.path) in selected_paths
        ]

    def _update_clip_buttons(self) -> None:
        focused = self._selected_clip()
        has_clip = focused is not None
        selected_count = len(self._selected_clips())
        self._play_btn.setEnabled(has_clip)
        self._copy_btn.setEnabled(
            has_clip and self._copy_job is None and not self._merging
        )
        self._trim_btn.setEnabled(
            has_clip
            and focused is not None
            and str(focused.path) not in self._trimming_paths
            and not self._merging
        )
        self._favorite_btn.setEnabled(has_clip)
        if focused is not None:
            favorite = self._is_favorite(focused)
            self._favorite_btn.setText(
                "★ Unfavorite" if favorite else "☆ Favorite"
            )
        else:
            self._favorite_btn.setText("☆ Favorite")
        self._rename_btn.setEnabled(has_clip)
        self._move_btn.setEnabled(has_clip)
        self._delete_btn.setEnabled(has_clip)
        if hasattr(self, "_selection_bar"):
            self._selection_bar.setVisible(selected_count > 0)
        if hasattr(self, "_batch_copy_btn"):
            busy = bool(self._busy_error())
            self._batch_copy_btn.setEnabled(selected_count > 0 and not busy)
            self._batch_merge_btn.setEnabled(selected_count >= 2 and not busy)
            self._batch_move_btn.setEnabled(selected_count > 0 and not busy)
            self._batch_delete_btn.setEnabled(selected_count > 0 and not busy)
            self._batch_favorite_btn.setEnabled(selected_count > 0)
            if hasattr(self, "_batch_copy_paths_btn"):
                self._batch_copy_paths_btn.setEnabled(selected_count > 0)
            if hasattr(self, "_batch_clear_btn"):
                self._batch_clear_btn.setEnabled(selected_count > 0)
        all_fav = selected_count > 0 and all(
            self._is_favorite(clip) for clip in self._selected_clips()
        )
        if hasattr(self, "_batch_favorite_btn"):
            self._batch_favorite_btn.setText(
                "☆ Unfavorite" if all_fav else "★ Favorite"
            )
        self._selection_label.setText(
            "1 clip selected"
            if selected_count == 1
            else f"{selected_count} clips selected"
        )

    def _on_category_changed(self, _index: int = 0) -> None:
        value = self._category_combo.currentData()
        self._gallery_filter = (
            str(value) if isinstance(value, str) else config.GALLERY_FILTER_ALL
        )
        self._sync_category_chips()
        self._update_category_buttons()
        self._persist_gallery_state()
        self._refresh_clips(force=True)

    def _defer_search_change(self) -> bool:
        """True while the user is typing in the visible search box."""
        return bool(
            hasattr(self, "_search_debounce_timer")
            and self.isVisible()
            and self._search_edit.hasFocus()
        )

    def _on_search_changed(self, text: str) -> None:
        self._gallery_search = str(text or "")[:200]
        # Debounce interactive typing so each keystroke does not read/fsync
        # config and rescan the clips folder; programmatic changes (tests,
        # reloads) still apply immediately.
        if self._defer_search_change():
            self._search_debounce_timer.start()
            return
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        self._apply_search_change()

    def _apply_search_change(self) -> None:
        self._persist_gallery_state()
        self._refresh_clips(force=True)

    def _apply_search_now(self) -> None:
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        self._gallery_search = self._search_edit.text()[:200]
        self._apply_search_change()

    def _set_search_text_silently(self, text: str) -> None:
        self._search_edit.blockSignals(True)
        self._search_edit.setText(text)
        self._search_edit.blockSignals(False)
        self._search_edit._sync_clear_button(text)

    def _clear_search(self) -> None:
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        self._set_search_text_silently("")
        self._gallery_search = ""
        self._persist_gallery_state()
        self._refresh_clips(force=True)
        self._search_edit.setFocus()

    def _on_sort_changed(self, _index: int = 0) -> None:
        value = self._sort_combo.currentData()
        self._gallery_sort = str(value) if value else "newest"
        if self._gallery_sort not in library.SORT_MODES:
            self._gallery_sort = "newest"
        self._persist_gallery_state()
        self._refresh_clips(force=True)

    def _persist_gallery_state(self) -> None:
        # Re-read first so player preference updates saved by an open player
        # window are preserved when gallery state changes.
        updated = config.load_config(self.cfg_path)
        updated["gallery_search"] = self._gallery_search[:200]
        updated["gallery_sort"] = self._gallery_sort
        updated["gallery_filter"] = self._gallery_filter
        updated["gallery_view_mode"] = self._view_mode
        try:
            self.cfg = config.save_config(updated, self.cfg_path)
        except OSError as exc:
            self.statusBar().showMessage(
                f"Could not save gallery view state: {exc}", 5000
            )

    def _selected_clip(self) -> library.Clip | None:
        item = self._clip_list.currentItem()
        if item is None:
            return None
        return self._clips_by_path.get(str(item.data(Qt.ItemDataRole.UserRole)))

    def _is_favorite(self, clip: library.Clip) -> bool:
        key = favorites.clip_key(clip.path, self.clips_dir)
        return bool(key) and key in self._favorites

    def _update_storage_warning(self) -> None:
        if not hasattr(self, "_storage_warning_label"):
            return
        warning = maintenance.disk_space_warning(self.cfg, self.clips_dir)
        if warning:
            self._storage_warning_label.setText("⚠ " + warning)
            self._storage_warning_label.setToolTip(warning)
            self._storage_warning_label.setVisible(True)
        else:
            self._storage_warning_label.clear()
            self._storage_warning_label.setToolTip("")
            self._storage_warning_label.setVisible(False)

    def _enforce_storage_limits(self, *, announce: bool = True) -> list[Path]:
        deleted = maintenance.enforce_retention(self.cfg, self.clips_dir)
        favorites_changed = False
        for path in deleted:
            key = favorites.clip_key(path, self.clips_dir)
            if key and key in self._favorites:
                self._favorites.discard(key)
                favorites_changed = True
            library.invalidate_clip_cache(path, self.thumbs_dir)
            player_state.clear_position(path, self.player_positions_path)
            self._thumb_icons.pop(str(path), None)
            self._thumb_pending.discard(str(path))
        if favorites_changed:
            favorites.save_favorites(self._favorites, self.favorites_path)
        if deleted:
            self._last_clip_signature = None
            if announce and hasattr(self, "statusBar"):
                self.statusBar().showMessage(
                    f"Removed {len(deleted)} clip"
                    f"{'s' if len(deleted) != 1 else ''} by retention rules.",
                    5000,
                )
        self._update_storage_warning()
        return deleted

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self._schedule_clips_refresh()

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized():
            self._schedule_clips_refresh()

    def _schedule_clips_refresh(self) -> None:
        timer = self._clips_change_timer
        if timer is not None and self.isVisible() and not timer.isActive():
            timer.start()

    def _refresh_visible_clips(self) -> None:
        if not self._really_quit and self.isVisible() and not self.isMinimized():
            self._refresh_clips()

    def _prune_share_copies(self) -> None:
        share.prune_share_cache(source_paths=(clip.path for clip in self._all_clips))

    def _sync_clips_watcher(self, category_names: list[str] | tuple[str, ...]) -> None:
        watcher = self._clips_watcher
        if watcher is None:
            return
        desired = {str(self.clips_dir)}
        desired.update(str(self.clips_dir / name) for name in category_names)
        watched = set(watcher.directories())
        if watched - desired:
            watcher.removePaths(sorted(watched - desired))
        if desired - watched:
            watcher.addPaths(sorted(desired - watched))

    def _teardown_clips_watcher(self) -> None:
        if self._clips_change_timer is not None:
            self._clips_change_timer.stop()
        watcher = self._clips_watcher
        if watcher is not None:
            self._clips_watcher = None
            watched = watcher.directories()
            if watched:
                watcher.removePaths(watched)
            watcher.deleteLater()

    def _refresh_clips(self, force: bool = False) -> None:
        self._ensure_clips_dir()
        self._category_meta = library.load_category_meta(self.category_meta_path)
        category_names = library.list_categories(self.clips_dir)
        self._sync_clips_watcher(category_names)
        all_clips = library.scan_clips(
            self.clips_dir,
            library.ALL_CATEGORIES,
            probe_missing=False,
        )
        share.prune_share_cache(source_paths=(clip.path for clip in all_clips))
        try:
            pruned = library._require_categories().prune_category_meta(
                valid_names=set(category_names),
                clips_dir=self.clips_dir,
                meta_path=self.category_meta_path,
            )
            if pruned:
                self._category_meta = library.load_category_meta(
                    self.category_meta_path
                )
        except Exception:
            pass

        existing_keys = {
            favorites.clip_key(clip.path, self.clips_dir) for clip in all_clips
        }
        existing_keys.discard("")
        pruned_favorites = self._favorites & existing_keys
        if pruned_favorites != self._favorites:
            self._favorites = pruned_favorites
            favorites.save_favorites(self._favorites, self.favorites_path)

        filter_value = self._gallery_filter
        if (
            filter_value
            not in (
                config.GALLERY_FILTER_ALL,
                config.GALLERY_FILTER_FAVORITES,
                config.GALLERY_FILTER_RECENT,
                "",
            )
            and filter_value not in category_names
        ):
            filter_value = config.GALLERY_FILTER_ALL
            self._gallery_filter = filter_value
            self._category_combo.blockSignals(True)
            index = self._combo_index_for_data(filter_value)
            self._category_combo.setCurrentIndex(index if index >= 0 else 0)
            self._category_combo.blockSignals(False)
            self._update_category_buttons()
        query = self._gallery_search.strip()
        sort_mode = (
            self._gallery_sort
            if self._gallery_sort in library.SORT_MODES
            else "newest"
        )
        signature = (
            str(self.clips_dir),
            filter_value,
            query.casefold(),
            sort_mode,
            tuple(sorted(self._favorites)),
            tuple(category_names),
            tuple(
                sorted(
                    (
                        name,
                        tuple(sorted((self._category_meta.get(name) or {}).items())),
                    )
                    for name in category_names
                )
            ),
            tuple(
                (str(clip.path), clip.mtime, clip.size, clip.category)
                for clip in all_clips
            ),
        )
        if not force and signature == self._last_clip_signature:
            return
        self._last_clip_signature = signature

        selected_paths = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self._clip_list.selectedItems()
        }
        current_item = self._clip_list.currentItem()
        current_path = (
            str(current_item.data(Qt.ItemDataRole.UserRole))
            if current_item is not None
            else None
        )

        if filter_value == config.GALLERY_FILTER_ALL:
            base_clips = list(all_clips)
        elif filter_value == "":
            base_clips = [clip for clip in all_clips if not clip.category]
        elif filter_value == config.GALLERY_FILTER_FAVORITES:
            base_clips = [clip for clip in all_clips if self._is_favorite(clip)]
        elif filter_value == config.GALLERY_FILTER_RECENT:
            base_clips = library.filter_recent_clips(all_clips)
        else:
            base_clips = [clip for clip in all_clips if clip.category == filter_value]
        durations = {str(c.path): c.duration for c in base_clips}
        clips = library.filter_sort_clips(
            base_clips, query, sort_mode, durations=durations
        )

        self._all_clips = all_clips
        self._clips = clips
        self._clips_by_path = {str(clip.path): clip for clip in clips}
        self._items_by_path = {}
        items_by_category: dict[str, list[ClipItem]] = {}
        for clip in clips:
            path_key = str(clip.path)
            favorite = self._is_favorite(clip)
            item = ClipItem(self._clip_list, clip, favorite=favorite)
            item.selected = path_key in selected_paths
            if current_path == path_key:
                item.current = True
                self._clip_list._current = item
            label = clip.name
            if favorite:
                label = f"★ {label}"
            glyph = ""
            accent = theme.category_accent("blue")
            if clip.category:
                color_key, icon_key = library.category_style(
                    self._category_meta, clip.category
                )
                glyph = library.category_icon_glyph(icon_key)
                accent = library.category_color_hex(color_key)
                label = f"[{glyph} {clip.category}] {label}"
            duration_text = library.format_duration(clip.duration)
            meta_text = (
                f"{duration_text}  ·  {library.format_size(clip.size)}  ·  "
                f"{library.format_date(clip.mtime)}"
            )
            label += "\n" + meta_text
            item.setText(label)
            item.setToolTip(path_key)
            item.setData(Qt.ItemDataRole.UserRole, path_key)
            item.setData(theme.ROLE_CATEGORY if hasattr(theme, "ROLE_CATEGORY") else Qt.ItemDataRole.UserRole + 1, clip.category or "")
            item.setData(Qt.ItemDataRole.UserRole + 4, duration_text)
            item.setData(Qt.ItemDataRole.UserRole + 6, clip.name)
            item.setData(Qt.ItemDataRole.UserRole + 2, meta_text)
            item.favorite = favorite
            cached = self._thumb_icons.get(path_key)
            if cached is not None:
                item.setIcon(cached)
            self._items_by_path[path_key] = item
            items_by_category.setdefault(clip.category or "", []).append(item)

        groups = items_by_category
        if filter_value in (config.GALLERY_FILTER_ALL, config.GALLERY_FILTER_FAVORITES, config.GALLERY_FILTER_RECENT):
            ordered = [name for name in category_names if name in groups]
            ordered.extend(key for key in groups if key not in ordered)
        else:
            ordered = list(groups)
        sections = [(category, groups[category]) for category in ordered]
        self._clip_list.blockSignals(True)
        self._clip_list.rebuild(
            sections,
            tile_size=self._tile_size,
            category_meta=self._category_meta,
            category_style_fn=library.category_style,
            category_icon_fn=library.category_icon_glyph,
            category_accent_fn=library.category_color_hex,
        )
        self._clip_list.blockSignals(False)
        if current_path is not None:
            item = self._items_by_path.get(current_path)
            if item is not None:
                self._clip_list._current = item
                item.current = True
        for clip in clips:
            path_key = str(clip.path)
            if self._thumb_icons.get(path_key) is None:
                self._schedule_thumbnail(clip)
        self._refresh_stats()
        self._update_storage_warning()
        self._update_clip_buttons()
        total = len(all_clips)
        count = len(clips)
        if query:
            base_count = len(base_clips)
            self._count_pill.setText(
                f"{count} of {base_count} clip"
                if base_count == 1
                else f"{count} of {base_count} clips"
            )
        else:
            self._count_pill.setText(
                f"{count} clip" if count == 1 else f"{count} clips"
            )
        self._library_subtitle.setText(str(self.clips_dir))
        self._library_subtitle.setToolTip(str(self.clips_dir))
        if not clips:
            filtered = bool(all_clips)
            title = "No clips yet"
            subtitle = self._empty_library_subtitle
            if not all_clips:
                title = "No clips yet"
                subtitle = self._empty_library_subtitle
            elif query:
                title = "No matching clips"
                subtitle = (
                    f"No clips match “{query}”. "
                    "Try another search or clear it."
                )
            elif filter_value == config.GALLERY_FILTER_FAVORITES:
                title = "No favorites"
                subtitle = "Star a clip to keep it here for quick access."
            elif filter_value == config.GALLERY_FILTER_RECENT:
                title = "No recent clips"
                subtitle = (
                    f"Clips saved in the last {config.RECENT_DAYS} days appear here."
                )
            elif filter_value == "":
                title = "No uncategorized clips"
                subtitle = "Use Move on a clip to move it back here."
            elif filter_value not in (
                config.GALLERY_FILTER_ALL,
                config.GALLERY_FILTER_FAVORITES,
                config.GALLERY_FILTER_RECENT,
            ):
                title = f"No clips in {filter_value}"
                subtitle = "Use Move on a clip to put it in this category."
            else:
                title = "No clips yet"
                subtitle = self._empty_library_subtitle
            self._clip_list.set_empty_state(
                title,
                subtitle,
                filtered=filtered,
                clear_label="Clear search" if query else "Show all clips",
            )
        if tuple(category_names) != tuple(getattr(self, "_known_categories", ())):
            self._populate_categories(category_names)
        else:
            self._update_rail_chip_counts()
        self._sync_category_chips()
        if query:
            message = (
                f"{len(clips)} of {len(base_clips)} clip"
                f"{'s' if len(base_clips) != 1 else ''} match in {self.clips_dir}"
            )
        else:
            message = (
                f"{len(clips)} clip{'s' if len(clips) != 1 else ''} in {self.clips_dir}"
            )
        self.statusBar().showMessage(message, 2500)

    def _schedule_thumbnail(self, clip: library.Clip) -> None:
        key = str(clip.path)
        if key in self._thumb_pending:
            return
        self._thumb_pending.add(key)
        loader = _ThumbnailLoader(clip.path, self.thumbs_dir)
        loader.signals.ready.connect(
            self._on_thumbnail_ready, Qt.ConnectionType.QueuedConnection
        )
        loader.signals.timed.connect(
            self._on_media_timing, Qt.ConnectionType.QueuedConnection
        )
        self._thumb_loaders.append(loader)
        self._thumb_pool.start(loader)

    @Slot(str, object, object)
    def _on_media_timing(self, path: str, duration, fps) -> None:
        if duration is None and fps is None:
            return
        item = self._items_by_path.get(path)
        if item is None:
            return
        old = item.clip
        updated = library.Clip(
            path=old.path,
            category=old.category,
            size=old.size,
            mtime=old.mtime,
            duration=duration if duration is not None else old.duration,
            fps=fps if fps is not None else old.fps,
        )
        if updated == old:
            return
        item.clip = updated
        self._clips_by_path[path] = updated
        self._all_clips = [
            updated if str(clip.path) == path else clip
            for clip in self._all_clips
        ]
        self._clips = [
            updated if str(clip.path) == path else clip
            for clip in self._clips
        ]
        if item.card is not None:
            item.card.set_media_meta(updated.duration, updated.fps)

    @Slot(str, str)
    def _on_thumbnail_ready(self, path: str, thumb_path: str) -> None:
        self._thumb_pending.discard(path)
        # Drop completed QRunnable wrappers so long sessions do not retain one
        # loader/signals object per clip forever.
        self._thumb_loaders = [
            loader
            for loader in self._thumb_loaders
            if str(loader.clip_path) != str(path)
        ]
        if not thumb_path:
            return
        candidate = Path(thumb_path)
        if not candidate.is_file():
            return
        icon = QIcon(thumb_path)
        if icon.isNull():
            return
        self._thumb_icons[path] = icon
        item = self._items_by_path.get(path)
        if item is not None:
            item.setIcon(icon)

    # ------------------------------------------------------- capture status
    def _capture_source_description(self, cfg: dict | None = None) -> str:
        active_cfg = cfg if cfg is not None else self._effective_cfg()
        mode = str(active_cfg.get("capture_mode") or "fullscreen").strip().lower()
        if mode == "window":
            title = str(active_cfg.get("capture_window_title") or "").strip()
            return f"Window: {title}" if title else "Window: (not selected)"
        return "Full desktop"

    def _apply_status(self, status: dict) -> None:
        status = dict(status or {})
        self._last_status = status
        state = str(status.get("state") or "disconnected")
        message = str(status.get("message") or "")
        last_error = str(status.get("last_error") or "")
        self._capture_state = state
        display_state = {
            "running": "running",
            "starting": "starting",
            "error": "error",
            "connected": "stopped",
            "disconnected": "disconnected",
        }.get(state, state)
        source = self._capture_source_description()
        if state == "running":
            label = f"Capturing — {source}"
            if status.get("uptime") is not None:
                label += f" · {format_uptime(status.get('uptime'))}"
            if status.get("save_in_progress"):
                label += " · saving clip…"
        elif state == "connected":
            label = message or "Capture stopped"
        elif state == "starting":
            label = message or "Starting capture…"
        elif state == "error":
            error_detail = last_error or message or "Unknown error"
            if message and message.lower() not in error_detail.lower():
                error_detail = f"{message}: {error_detail}"
            label = f"Capture failed: {error_detail}"
        else:
            label = message or f"Capture state: {state}"
        tooltip = (
            f"{message}\nCapture source: {source}".strip()
            if message
            else f"Capture source: {source}"
        )
        if isinstance(self._active_profile, dict):
            profile_name = str(self._active_profile.get("name") or "")
            if profile_name:
                tooltip = f"{tooltip}\nApp profile: {profile_name}".strip()
        if hasattr(self, "_status_label"):
            self._status_label.setText(label)
            self._status_label.setToolTip(tooltip)
        if hasattr(self, "_dot"):
            theme.set_dynamic_property(self._dot, "state", display_state)
        show_stop = state in ("running", "starting")
        if hasattr(self, "_stop_btn"):
            self._stop_btn.setVisible(show_stop)
            self._stop_btn.setToolTip(
                "Stop recording and clear the current replay buffer"
            )
            theme.set_dynamic_property(
                self._stop_btn, "running", state == "running"
            )
        if hasattr(self, "_retry_btn"):
            self._retry_btn.setVisible(not show_stop)
            self._retry_btn.setText(
                "Retry capture" if state == "error" else "Start capture"
            )
        self._sync_busy_ui()
        self._update_hotkey_badge()
        self._refresh_stats()
        if self._tray_capture_action is not None:
            self._tray_capture_action.setText(
                "Stop Capture"
                if state in ("running", "starting")
                else "Start Capture"
            )

    def _profile_for_foreground(self, game) -> dict | None:
        if not bool(self.cfg.get("app_profiles_enabled", True)):
            return None
        if game is None:
            return None
        return profiles.find_profile(
            game.process_name,
            game.title,
            self.cfg.get("app_profiles") or [],
            enabled=True,
        )

    def _effective_cfg(self) -> dict:
        profile = (
            self._active_profile
            if bool(self.cfg.get("app_profiles_enabled", True))
            else None
        )
        return profiles.effective_config(self.cfg, profile)

    def _update_profile_ui(self) -> None:
        if not hasattr(self, "_profile_label"):
            return
        profile = (
            self._active_profile
            if isinstance(self._active_profile, dict)
            and bool(self.cfg.get("app_profiles_enabled", True))
            else None
        )
        if profile is not None:
            name = str(
                profile.get("name")
                or profile.get("match_process")
                or profile.get("match_title")
                or "Profile"
            )
            self._profile_label.setText(f"Profile: {name}")
            self._profile_label.setToolTip(profiles.profile_summary(profile))
            self._profile_label.setVisible(True)
        else:
            self._profile_label.clear()
            self._profile_label.setToolTip("")
            self._profile_label.setVisible(False)
        if hasattr(self, "_status_label"):
            status = self.controller.status()
            message = str(status.get("message") or "")
            source = self._capture_source_description()
            tooltip = f"{message}\nCapture source: {source}".strip()
            if profile is not None:
                profile_name = str(profile.get("name") or "")
                if profile_name:
                    tooltip = f"{tooltip}\nApp profile: {profile_name}".strip()
            self._status_label.setToolTip(tooltip)

    def _refresh_active_profile(
        self, *, force: bool = False, now: float | None = None
    ) -> bool:
        """Re-match the foreground app profile and restart capture if needed.

        Metadata-only profile changes (name/category/match) apply immediately.
        Capture-setting changes are debounced for ~1s and restart only the
        built-in FFmpeg backend; legacy OBS never auto-restarts.
        """
        game = self._foreground.last
        profile = self._profile_for_foreground(game)
        new_key = profiles.profile_capture_key(profile)
        old_key = profiles.profile_capture_key(self._active_profile)
        if new_key == old_key:
            changed = profile != self._active_profile
            self._active_profile = profile
            self._profile_candidate = None
            self._profile_candidate_since = 0.0
            self._profile_candidate_active = False
            if changed:
                self._update_profile_ui()
            return False

        if self._capture_state != "running":
            self._active_profile = profile
            self._profile_candidate = None
            self._profile_candidate_since = 0.0
            self._profile_candidate_active = False
            self._update_profile_ui()
            return False

        if self._busy or self._saving:
            return False

        current_time = time.monotonic() if now is None else float(now)
        if (
            not self._profile_candidate_active
            or self._profile_candidate != profile
        ):
            self._profile_candidate = profile
            self._profile_candidate_since = current_time
            self._profile_candidate_active = True
            return False
        if not force and current_time - self._profile_candidate_since < 1.0:
            return False

        self._active_profile = profile
        self._profile_candidate = None
        self._profile_candidate_since = 0.0
        self._profile_candidate_active = False
        self._update_profile_ui()
        profile_name = (
            str(profile.get("name") or "")
            if isinstance(profile, dict)
            else "Default"
        )
        engine = str(self.cfg.get("capture_engine") or "builtin").lower()
        if engine == "obs":
            self.statusBar().showMessage(
                f"App profile: {profile_name or 'Default'} — legacy OBS capture "
                "settings are unchanged (used for naming/category).",
                5000,
            )
            return False
        try:
            status = self.controller.start(self._effective_cfg())
            self._apply_status(status)
            self.statusBar().showMessage(
                f"App profile: {profile_name or 'Default'} — capture restarted.",
                4000,
            )
            return True
        except Exception as exc:
            self._apply_status(self.controller.status())
            self.statusBar().showMessage(
                f"Could not apply app profile: {exc}", 6000
            )
            return False

    def _poll_status(self) -> None:
        self._foreground.poll()
        if self._busy or self._saving:
            # A background save may hold the controller lock for many seconds;
            # never call into the controller/profile refresh from the status
            # timer until the save job has finished and cleared _saving.
            return
        self._refresh_active_profile()
        try:
            status = self.controller.refresh(
                self._effective_cfg(), allow_launch=False
            )
        except Exception as exc:  # defensive: never let polling kill the UI
            status = {
                "state": "disconnected",
                "message": str(exc),
                "saved_counter": self._last_saved_counter,
                "last_saved_path": "",
            }
        self._apply_status(status)
        if str(status.get("state") or "") == "error" and status.get("message"):
            self.statusBar().showMessage(str(status["message"]), 6000)
        self._consume_saved_events()

    def _consume_saved_events(
        self, *, profile=_UNSET, foreground=_UNSET
    ) -> str:
        status = self.controller.status()
        counter = int(status.get("saved_counter") or 0)
        if counter > self._last_saved_counter:
            self._last_saved_counter = counter
            return self._handle_saved_event(
                str(status.get("last_saved_path") or ""),
                profile=profile,
                foreground=foreground,
            )
        return ""

    def _organize_saved_clip(
        self,
        saved_path: str,
        *,
        profile=_UNSET,
        foreground=_UNSET,
    ) -> str:
        if not saved_path:
            return saved_path
        if foreground is _UNSET:
            foreground = self._foreground.last
        if profile is _UNSET:
            profile = self._profile_for_foreground(foreground)
        process_name = foreground.process_name if foreground is not None else ""
        title = foreground.title if foreground is not None else ""
        try:
            path = profiles.organize_saved_clip(
                Path(saved_path),
                process_name=process_name,
                title=title,
                profile=profile,
                cfg=self.cfg,
                clips_dir=self.clips_dir,
            )
            return str(path)
        except Exception:
            return saved_path

    def _handle_saved_event(
        self,
        saved_path: str,
        *,
        profile=_UNSET,
        foreground=_UNSET,
    ) -> str:
        sounds.play_save_sound(
            str(self.cfg.get("save_sound") or "chime"),
            str(self.cfg.get("save_sound_file") or ""),
        )
        saved_path = self._organize_saved_clip(
            saved_path, profile=profile, foreground=foreground
        )
        self._enforce_storage_limits(announce=False)
        self._populate_categories()
        self._refresh_clips(force=True)
        if saved_path:
            path = Path(saved_path)
            message = f"Clip saved: {path.name or saved_path}"
            try:
                if path.parent.resolve() != self.clips_dir.resolve():
                    message += f" (saved in {path.parent})"
            except OSError:
                pass
        else:
            message = "Clip saved"
        self.statusBar().showMessage(message, 6000)
        return saved_path

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
        else:
            QApplication.restoreOverrideCursor()
        self._sync_busy_ui()

    def _show_capture_error(self, title: str, exc: Exception) -> None:
        message = str(exc)
        self._apply_status(self.controller.status())
        self.statusBar().showMessage(message, 6000)
        QMessageBox.warning(self, title, message)

    # ------------------------------------------------------------ actions
    def _on_save_clip(self) -> None:
        self._begin_save(show_errors=True)

    def _on_save_last(self, seconds: int) -> None:
        self._begin_save(show_errors=True, seconds=seconds)

    def _begin_save(
        self,
        *,
        show_errors: bool = True,
        on_done=None,
        seconds: float | int | None = None,
    ) -> bool:
        clean_seconds: float | int | None = None
        if seconds is not None:
            try:
                value = float(seconds)
            except (TypeError, ValueError, OverflowError):
                value = 0.0
            if not math.isfinite(value) or value <= 0:
                message = "Save duration must be greater than 0 seconds."
                if show_errors:
                    self.statusBar().showMessage(message, 5000)
                if callable(on_done):
                    on_done("", message)
                return False
            clean_seconds = int(value) if value.is_integer() else value
        if self._saving:
            message = "A clip save is already in progress."
            if show_errors:
                self.statusBar().showMessage(message, 5000)
            if callable(on_done):
                on_done("", message)
            return False
        if self._busy:
            message = "Clippiz is busy; try again in a moment."
            if show_errors:
                self.statusBar().showMessage(message, 5000)
            if callable(on_done):
                on_done("", message)
            return False
        self._foreground.poll()
        foreground = self._foreground.last
        save_profile = self._profile_for_foreground(foreground)
        self._saving = True
        self._sync_busy_ui()
        if clean_seconds is not None:
            self.statusBar().showMessage(
                f"Saving last {clean_seconds} seconds…", 10000
            )
        else:
            self.statusBar().showMessage("Saving clip…", 10000)
        job = _SaveJob(self.controller, self._effective_cfg(), seconds=clean_seconds)
        job.show_errors = show_errors
        job.on_done = on_done
        job.profile = save_profile
        job.foreground = foreground
        job.signals.finished.connect(self._on_save_job_finished)
        self._save_job = job
        self._pool.start(job)
        return True

    def _on_save_job_finished(self, saved_path: str, error: str) -> None:
        job = self._save_job
        if job is None:
            return
        self._save_job = None
        self._saving = False
        self._sync_busy_ui()
        show_errors = bool(getattr(job, "show_errors", True))
        on_done = getattr(job, "on_done", None)
        quit_after = self._quit_after_save
        self._quit_after_save = False
        if error:
            if show_errors and not quit_after:
                self._show_capture_error("Save clip failed", ObsError(error))
            else:
                self._apply_status(self.controller.status())
                self.statusBar().showMessage(error, 6000)
            if callable(on_done):
                on_done("", error)
            if quit_after:
                self._quit_app()
            return
        self._apply_status(self.controller.status())
        organized = self._consume_saved_events(
            profile=getattr(job, "profile", _UNSET),
            foreground=getattr(job, "foreground", _UNSET),
        )
        final_path = str(organized or saved_path or "")
        if not final_path and not self.controller.status().get("last_saved_path"):
            self.statusBar().showMessage(
                "Save requested; the clip will appear shortly.", 5000
            )
        elif final_path and not organized:
            self.statusBar().showMessage(
                f"Clip saved: {Path(final_path).name or final_path}", 6000
            )
        if callable(on_done):
            on_done(final_path, "")
        if quit_after:
            self._quit_app()

    def _save_clip(
        self, *, show_errors: bool = True, seconds: float | int | None = None
    ) -> tuple[str, str]:
        """Run a save and wait without blocking the Qt event loop."""
        holder: dict[str, object] = {}
        loop = QEventLoop()

        def done(saved_path: str, error: str) -> None:
            holder["path"] = saved_path
            holder["error"] = error
            holder["done"] = True
            loop.quit()

        if not self._begin_save(
            show_errors=show_errors, on_done=done, seconds=seconds
        ):
            return str(holder.get("path") or ""), str(holder.get("error") or "")
        if not holder.get("done"):
            loop.exec()
        return str(holder.get("path") or ""), str(holder.get("error") or "")

    def _busy_error(self) -> str:
        if self._busy:
            return "Clippiz is busy; try again in a moment."
        if self._saving:
            return "A clip save is in progress; try again when it finishes."
        if self._merging:
            return "A clip merge is in progress; try again when it finishes."
        if self._trimming_paths:
            return "A clip trim is in progress; try again when it finishes."
        if self._copy_job is not None:
            return "A clip copy is in progress; try again when it finishes."
        return ""

    def _status_payload(self) -> dict:
        controller_status = self.controller.status()
        effective = self._effective_cfg()
        profile_name = ""
        if isinstance(self._active_profile, dict):
            profile_name = str(self._active_profile.get("name") or "")
        return {
            "ok": True,
            "running": True,
            "state": str(controller_status.get("state") or self._capture_state),
            "message": str(controller_status.get("message") or ""),
            "connected": bool(controller_status.get("connected")),
            "capture_engine": str(self.cfg.get("capture_engine") or "builtin"),
            "capture_mode": str(
                effective.get("capture_mode") or "fullscreen"
            ),
            "capture_window_id": int(
                effective.get("capture_window_id") or 0
            ),
            "capture_window_title": str(
                effective.get("capture_window_title") or ""
            ),
            "capture_source": self._capture_source_description(effective),
            "active_profile": profile_name,
            "busy": bool(self._busy),
            "saving": bool(self._saving),
            "merging": bool(self._merging),
            "trimming": bool(self._trimming_paths),
            "copying": self._copy_job is not None,
            "saved_counter": int(
                controller_status.get("saved_counter") or 0
            ),
            "last_saved_path": str(
                controller_status.get("last_saved_path") or ""
            ),
            "last_error": str(controller_status.get("last_error") or ""),
            "config_path": str(self.cfg_path),
            "clips_dir": str(self.clips_dir),
            "hotkey": str(self.cfg.get("hotkey") or ""),
            "start_with_windows": bool(
                self.cfg.get("start_with_windows", False)
            ),
        }

    def _start_capture_request(self, *, show_errors: bool = True) -> dict:
        busy = self._busy_error()
        if busy:
            if show_errors:
                self.statusBar().showMessage(busy, 5000)
            return {"ok": False, "error": busy}
        self._foreground.poll()
        self._refresh_active_profile()
        effective = self._effective_cfg()
        error = ""
        self._set_busy(True)
        try:
            try:
                status = self.controller.start(effective)
            except ObsError as exc:
                error = str(exc)
                if show_errors:
                    self._show_capture_error("Start capture failed", exc)
                else:
                    self._apply_status(self.controller.status())
                    self.statusBar().showMessage(error, 6000)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                if show_errors:
                    self._show_capture_error("Start capture failed", exc)
                else:
                    self._apply_status(self.controller.status())
                    self.statusBar().showMessage(error, 6000)
            else:
                self._apply_status(status)
                message = (
                    f"Capture started — "
                    f"{self._capture_source_description(effective)}."
                )
                self.statusBar().showMessage(message, 4000)
        finally:
            self._set_busy(False)
        if error:
            return {"ok": False, "error": error}
        payload = self._status_payload()
        payload["message"] = str(
            getattr(status, "get", lambda *_: "")("message")
            or self.statusBar().currentMessage()
        )
        return payload

    def _stop_capture_request(self, *, show_errors: bool = True) -> dict:
        busy = self._busy_error()
        if busy:
            if show_errors:
                self.statusBar().showMessage(busy, 5000)
            return {"ok": False, "error": busy}
        effective = self._effective_cfg()
        error = ""
        self._set_busy(True)
        try:
            try:
                status = self.controller.stop(effective)
            except ObsError as exc:
                error = str(exc)
                if show_errors:
                    self._show_capture_error("Stop capture failed", exc)
                else:
                    self._apply_status(self.controller.status())
                    self.statusBar().showMessage(error, 6000)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                if show_errors:
                    self._show_capture_error("Stop capture failed", exc)
                else:
                    self._apply_status(self.controller.status())
                    self.statusBar().showMessage(error, 6000)
            else:
                self._apply_status(status)
                self.statusBar().showMessage("Capture stopped.", 4000)
        finally:
            self._set_busy(False)
        if error:
            return {"ok": False, "error": error}
        payload = self._status_payload()
        payload["message"] = "Capture stopped."
        return payload

    def _restart_capture_request(self, *, show_errors: bool = False) -> dict:
        busy = self._busy_error()
        if busy:
            if show_errors:
                self.statusBar().showMessage(busy, 5000)
            return {"ok": False, "error": busy}
        self._foreground.poll()
        self._refresh_active_profile()
        effective = self._effective_cfg()
        error = ""
        self._set_busy(True)
        try:
            try:
                try:
                    self.controller.stop(effective)
                except ObsError:
                    # A stopped/missing backend can still be restarted below.
                    pass
                status = self.controller.start(effective)
            except ObsError as exc:
                error = str(exc)
                if show_errors:
                    self._show_capture_error("Restart capture failed", exc)
                else:
                    self._apply_status(self.controller.status())
                    self.statusBar().showMessage(error, 6000)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                if show_errors:
                    self._show_capture_error("Restart capture failed", exc)
                else:
                    self._apply_status(self.controller.status())
                    self.statusBar().showMessage(error, 6000)
            else:
                self._apply_status(status)
                message = (
                    f"Capture restarted — "
                    f"{self._capture_source_description(effective)}."
                )
                self.statusBar().showMessage(message, 4000)
        finally:
            self._set_busy(False)
        if error:
            return {"ok": False, "error": error}
        payload = self._status_payload()
        payload["restarted"] = True
        payload["message"] = "Capture restarted."
        return payload

    def _reload_from_disk(
        self, *, show_errors: bool = False, sync_startup: bool = True
    ) -> dict:
        busy = self._busy_error()
        if busy:
            if show_errors:
                self.statusBar().showMessage(busy, 5000)
            return {"ok": False, "error": busy}
        old_cfg = dict(self.cfg)
        try:
            if self.cfg_path.exists():
                raw_text = self.cfg_path.read_text(encoding="utf-8")
                raw_config = json.loads(raw_text)
                if not isinstance(raw_config, dict):
                    raise ValueError("config must be a JSON object")
            latest = config.load_config(self.cfg_path)
        except (
            OSError,
            UnicodeDecodeError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            message = f"Could not reload config: {exc}"
            self.statusBar().showMessage(message, 6000)
            return {"ok": False, "error": message}
        except Exception as exc:
            message = f"Could not reload config: {exc}"
            self.statusBar().showMessage(message, 6000)
            return {"ok": False, "error": message}
        changed = sorted(
            key
            for key in set(old_cfg) | set(latest)
            if old_cfg.get(key) != latest.get(key)
        )
        old_engine = str(old_cfg.get("capture_engine") or "builtin")
        old_active = self._active_profile
        old_effective = profiles.effective_config(
            old_cfg,
            old_active
            if bool(old_cfg.get("app_profiles_enabled", True))
            else None,
        )
        self.cfg = latest
        self._gallery_search = str(latest.get("gallery_search") or "")
        self._gallery_sort = str(latest.get("gallery_sort") or "newest")
        self._gallery_filter = latest["gallery_filter"]
        self._view_mode = (
            "compact"
            if str(latest.get("gallery_view_mode") or "grid") == "compact"
            else "grid"
        )
        self._tile_size = (
            (176, 99) if self._view_mode == "compact" else (224, 126)
        )
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        self._set_search_text_silently(self._gallery_search)
        sort_index = self._sort_combo.findData(self._gallery_sort)
        self._sort_combo.blockSignals(True)
        self._sort_combo.setCurrentIndex(sort_index if sort_index >= 0 else 0)
        self._sort_combo.blockSignals(False)
        view_index = self._view_mode_combo.findData(self._view_mode)
        self._view_mode_combo.blockSignals(True)
        self._view_mode_combo.setCurrentIndex(view_index if view_index >= 0 else 0)
        self._view_mode_combo.blockSignals(False)
        if hasattr(self, "_clip_list"):
            self._clip_list.set_tile_size(self._tile_size)
        new_clips_dir = config.resolved_clips_dir(latest)
        if new_clips_dir != self.clips_dir:
            self.clips_dir = new_clips_dir
            self._ensure_clips_dir()
            self._last_clip_signature = None
        self._category_meta = library.load_category_meta(self.category_meta_path)
        self._enforce_storage_limits(announce=False)
        self._profile_candidate = None
        self._profile_candidate_since = 0.0
        self._profile_candidate_active = False
        self._active_profile = self._profile_for_foreground(self._foreground.last)
        self._update_profile_ui()
        new_engine = str(latest.get("capture_engine") or "builtin")
        new_effective = self._effective_cfg()
        was_capturing = self._capture_state == "running"
        restarted = False
        error = ""
        try:
            if new_engine != old_engine:
                try:
                    self.controller.disconnect()
                except Exception:
                    pass
                self.controller = create_controller(latest)
                self._last_saved_counter = int(
                    self.controller.status().get("saved_counter") or 0
                )
                self._capture_state = "disconnected"
                self._apply_status(self.controller.status())
                if was_capturing:
                    self._set_busy(True)
                    try:
                        status = self.controller.start(new_effective)
                    finally:
                        self._set_busy(False)
                    self._apply_status(status)
                    restarted = True
            else:
                old_capture = (
                    old_effective.get("capture_fps"),
                    old_effective.get("buffer_seconds"),
                    old_effective.get("capture_bitrate_kbps"),
                    old_effective.get("capture_audio_device"),
                    old_effective.get("capture_mic_device"),
                    old_effective.get("capture_mode"),
                    old_effective.get("capture_window_id"),
                    old_effective.get("capture_window_title"),
                )
                new_capture = (
                    new_effective.get("capture_fps"),
                    new_effective.get("buffer_seconds"),
                    new_effective.get("capture_bitrate_kbps"),
                    new_effective.get("capture_audio_device"),
                    new_effective.get("capture_mic_device"),
                    new_effective.get("capture_mode"),
                    new_effective.get("capture_window_id"),
                    new_effective.get("capture_window_title"),
                )
                capture_changed = old_capture != new_capture
                self.controller.configure(new_effective)
                status = self.controller.status()
                self._apply_status(status)
                restart_needed = was_capturing and (
                    (new_engine != "obs" and capture_changed)
                    or str(status.get("state") or "") != "running"
                )
                if restart_needed:
                    self._set_busy(True)
                    try:
                        status = self.controller.start(new_effective)
                    finally:
                        self._set_busy(False)
                    self._apply_status(status)
                    restarted = True
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            self._apply_status(self.controller.status())
        startup_error = ""
        if sync_startup:
            try:
                winutil.apply_start_with_windows(
                    bool(latest.get("start_with_windows", False))
                )
            except OSError as exc:
                startup_error = str(exc)
        self._setup_hotkey()
        self._update_hotkey_badge()
        self._update_cfg_dependent_ui()
        try:
            theme.reload_theme()
        except Exception:
            pass
        self.refresh_theme_branding()
        for player in list(self._players):
            try:
                player.reload_preferences(latest)
            except Exception:
                pass
        self._populate_categories()
        self._refresh_clips(force=True)
        if error:
            self.statusBar().showMessage(f"Reload error: {error}", 6000)
            return {
                "ok": False,
                "error": error,
                "changed": changed,
                "restarted": restarted,
            }
        if changed:
            message = "Reloaded; changed: " + ", ".join(changed)
        else:
            message = "Reloaded; nothing changed."
        if restarted:
            message += " Capture restarted."
        if startup_error:
            message += f" Startup warning: {startup_error}"
        self.statusBar().showMessage(message, 6000)
        payload = self._status_payload()
        payload.update(
            {
                "changed": changed,
                "restarted": restarted,
                "message": message,
            }
        )
        if startup_error:
            payload["warning"] = startup_error
        return payload

    def handle_instance_request(self, message: dict) -> dict:
        """Handle a request forwarded from a CLI call or second app launch."""
        if not isinstance(message, dict):
            return {"ok": False, "error": "Invalid request"}
        command = str(message.get("cmd") or "")
        if command == "ping":
            return {"ok": True}
        if command == "show":
            self._show_window()
            return {"ok": True}
        if command == "status":
            return self._status_payload()
        if command == "save":
            saved_path, error = self._save_clip(
                show_errors=False, seconds=message.get("seconds")
            )
            if error:
                return {"ok": False, "error": error}
            return {"ok": True, "path": saved_path}
        if command == "start-capture":
            return self._start_capture_request(show_errors=False)
        if command == "stop-capture":
            return self._stop_capture_request(show_errors=False)
        if command == "restart":
            return self._restart_capture_request(show_errors=False)
        if command == "reload":
            return self._reload_from_disk(show_errors=False)
        if command == "quit":
            QTimer.singleShot(150, self._quit_app)
            return {"ok": True, "message": "Clippiz is quitting."}
        return {"ok": False, "error": f"Unknown request: {command}"}

    def _on_toggle_capture(self) -> None:
        if self._capture_state in ("running", "starting"):
            self._stop_capture_request(show_errors=True)
        else:
            self._start_capture_request(show_errors=True)

    def _on_stop_capture(self) -> None:
        if self._busy or self._saving:
            return
        self._stop_capture_request(show_errors=True)

    def _on_retry_capture(self) -> None:
        if self._busy or self._saving:
            return
        if self._capture_state == "error":
            self._restart_capture_request(show_errors=True)
        else:
            self._start_capture_request(show_errors=True)

    def _on_refresh_clicked(self) -> None:
        self._ensure_clips_dir()
        self._populate_categories()
        self._refresh_clips(force=True)
        self.statusBar().showMessage("Clips refreshed", 1500)
        self._poll_status()

    def _on_clip_context_menu(self, pos) -> None:
        item = None
        if hasattr(self._clip_list, "itemAt"):
            item = self._clip_list.itemAt(pos)
        if item is None:
            return
        path_key = str(item.data(Qt.ItemDataRole.UserRole))
        clip = self._clips_by_path.get(path_key)
        if clip is None:
            return
        if not item.isSelected():
            self._clip_list.clearSelection()
            item.setSelected(True)
        self._clip_list.setCurrentItem(item)
        self._show_clip_context_menu(clip, self._clip_list.mapToGlobal(pos) if hasattr(self._clip_list, "mapToGlobal") else None)

    def _show_clip_context_menu(self, clip: library.Clip, global_pos=None) -> None:
        item = self._items_by_path.get(str(clip.path))
        if item is not None and not item.isSelected():
            self._clip_list.clearSelection()
            item.setSelected(True)
            self._clip_list.setCurrentItem(item)
        menu = QMenu(self)
        play_action = menu.addAction("Play")
        play_action.triggered.connect(lambda: self._play_clip(clip))
        external_action = menu.addAction("Play in external player")
        external_action.triggered.connect(lambda: self._play_clip_externally(clip))
        trim_action = menu.addAction("Trim clip…")
        trim_action.setEnabled(str(clip.path) not in self._trimming_paths)
        trim_action.triggered.connect(lambda: self._prompt_trim_clip(clip))
        share_action = menu.addAction("Share (copy MP4 to paste)")
        share_action.setEnabled(self._copy_job is None)
        share_action.triggered.connect(lambda: self._start_copy_job([clip.path], label=clip.name))
        folder_action = menu.addAction("Open in folder")
        folder_action.triggered.connect(lambda: self._open_clip_location(clip))
        copy_path_action = menu.addAction("Copy path")
        copy_path_action.triggered.connect(lambda: self._copy_clip_path(clip))
        duplicate_action = menu.addAction("Duplicate clip")
        duplicate_action.triggered.connect(lambda: self._duplicate_clip(clip))
        rename_action = menu.addAction("Rename…")
        rename_action.triggered.connect(lambda: self._prompt_rename_clip(clip))
        favorite_action = menu.addAction(
            "Remove from favorites" if self._is_favorite(clip) else "Add to favorites"
        )
        favorite_action.triggered.connect(lambda: self._toggle_favorite(clip))
        move_action = menu.addAction("Move to category…")
        move_action.triggered.connect(lambda: self._move_clip_to_prompt(clip))
        delete_action = menu.addAction("Delete…")
        delete_action.triggered.connect(lambda: self._delete_clip_with_confirm(clip))
        if global_pos is not None:
            menu.exec(global_pos)
        else:
            menu.exec(self.mapToGlobal(self.rect().center()))

    def _on_copy_clip(self) -> None:
        clip = self._selected_clip()
        if clip is None or self._copy_job is not None:
            return
        self._start_copy_job([clip.path], label=clip.name)

    def _on_copy_selected_clips(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self.statusBar().showMessage(
                "Select one or more clips to copy.", 3000
            )
            return
        if self._copy_job is not None:
            self.statusBar().showMessage(
                "Clips are already being prepared for the clipboard.", 3000
            )
            return
        if self._merging:
            self.statusBar().showMessage(
                "Wait for the clip merge to finish before copying.", 4000
            )
            return
        missing = [clip for clip in clips if not clip.path.is_file()]
        if missing:
            self.statusBar().showMessage(
                "Some selected clips no longer exist.", 4000
            )
            self._refresh_clips(force=True)
            return
        self._start_copy_job(
            [clip.path for clip in clips],
            label=clips[0].name if len(clips) == 1 else f"{len(clips)} clips",
        )

    def _start_copy_job(self, paths: list[Path], *, label: str) -> None:
        if not paths or self._copy_job is not None:
            return
        if self._merging:
            self.statusBar().showMessage(
                "Wait for the clip merge to finish before copying.", 4000
            )
            return
        job = _ClipCopyJob(paths)
        job.signals.finished.connect(self._finish_copy_clip)
        self._copy_job = job
        self._update_clip_buttons()
        self.statusBar().showMessage(
            f"Preparing {label} for the clipboard…", 5000
        )
        self._pool.start(job, 1)

    def _finish_copy_clip(self, prepared: object, error: str) -> None:
        self._copy_job = None
        self._update_clip_buttons()
        quit_after = self._quit_after_copy
        self._quit_after_copy = False
        if isinstance(prepared, (list, tuple)):
            prepared_paths = [Path(item) for item in prepared]
        elif isinstance(prepared, Path):
            prepared_paths = [prepared]
        else:
            prepared_paths = []
        if error or not prepared_paths:
            if not quit_after:
                QMessageBox.warning(
                    self,
                    "Copy clip failed",
                    error or "Could not prepare the clip.",
                )
            if quit_after:
                self._quit_app()
            return
        try:
            share.copy_files_to_clipboard(
                prepared_paths, hwnd=int(self.winId())
            )
        except share.ShareError as exc:
            if not quit_after:
                QMessageBox.warning(self, "Copy clip failed", str(exc))
            if quit_after:
                self._quit_app()
            return
        if len(prepared_paths) == 1:
            message = (
                f"Copied clip to clipboard: {prepared_paths[0].name}"
            )
        else:
            message = (
                f"Copied {len(prepared_paths)} clips to clipboard"
            )
        self.statusBar().showMessage(message, 5000)
        if quit_after:
            self._quit_app()

    def _play_selected(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        self._play_clip(clip)

    def _play_clip(self, clip: library.Clip) -> None:
        if not clip.path.exists():
            self.statusBar().showMessage("Clip file no longer exists", 3000)
            self._refresh_clips(force=True)
            return
        for existing in list(self._players):
            try:
                existing.close()
            except Exception:
                pass
        self._players.clear()
        try:
            player = PlayerWindow(
                clip.path,
                self,
                config_path=self.cfg_path,
                positions_path=self.player_positions_path,
            )
        except Exception as exc:
            self.statusBar().showMessage(
                f"Built-in player unavailable: {exc}", 5000
            )
            self._play_clip_externally(clip)
            return
        player.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._players.append(player)
        player.destroyed.connect(
            lambda _obj=None, window=player: self._players.remove(window)
            if window in self._players
            else None
        )
        player.show()

    # ---------------------------------------------------- favorites/rename
    def _toggle_favorite(self, clip: library.Clip | None = None) -> None:
        clip = clip or self._selected_clip()
        if clip is None:
            return
        key = favorites.clip_key(clip.path, self.clips_dir)
        if not key:
            return
        if key in self._favorites:
            self._favorites.discard(key)
            message = "Removed from favorites"
        else:
            self._favorites.add(key)
            message = "Added to favorites"
        favorites.save_favorites(self._favorites, self.favorites_path)
        self._refresh_clips(force=True)
        self.statusBar().showMessage(message, 2000)

    def _sync_favorite_cards(self) -> None:
        for path_key, item in self._items_by_path.items():
            item.favorite = self._is_favorite(item.clip)
            if item.card is not None:
                item.card.sync_from_item()

    def _on_favorite_clicked(self) -> None:
        self._toggle_favorite(self._selected_clip())

    def _remap_favorite(self, old_key: str, new_key: str) -> None:
        if not old_key or old_key not in self._favorites:
            return
        self._favorites.discard(old_key)
        if new_key:
            self._favorites.add(new_key)
        favorites.save_favorites(self._favorites, self.favorites_path)

    def _remove_favorite(self, clip: library.Clip) -> None:
        key = favorites.clip_key(clip.path, self.clips_dir)
        if key and key in self._favorites:
            self._favorites.discard(key)
            favorites.save_favorites(self._favorites, self.favorites_path)

    def _copy_clip_path(self, clip: library.Clip) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(str(clip.path))
        self.statusBar().showMessage("Clip path copied", 2000)

    def _open_clip_location(self, clip: library.Clip) -> None:
        try:
            winutil.reveal_path(clip.path)
        except OSError as exc:
            QMessageBox.warning(self, "Open clip location failed", str(exc))

    def _on_rename_clicked(self) -> None:
        clip = self._selected_clip()
        if clip is not None:
            self._prompt_rename_clip(clip)

    def _prompt_rename_clip(self, clip: library.Clip) -> None:
        if not clip.path.exists():
            self.statusBar().showMessage("Clip file no longer exists", 3000)
            self._refresh_clips(force=True)
            return

        def check_name(cleaned: str) -> tuple[bool, str]:
            destination = Path(clip.path).with_name(cleaned)
            if destination != Path(clip.path) and (
                destination.exists() or destination.is_symlink()
            ):
                return (
                    False,
                    f'A clip named "{cleaned}" already exists here.',
                )
            return True, ""

        dialog = RenameClipDialog(
            clip.name, checker=check_name, parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return
        new_name = dialog.result_name() or ""
        self._dispose_dialog(dialog)
        if new_name:
            self._rename_clip(clip, new_name)

    def _rename_clip(self, clip: library.Clip, new_name: str) -> bool:
        old_path = Path(clip.path)
        old_key = favorites.clip_key(old_path, self.clips_dir)
        library.invalidate_clip_cache(old_path, self.thumbs_dir)
        try:
            target = library.rename_clip(old_path, new_name, self.clips_dir)
        except (ValueError, FileExistsError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Rename clip failed", str(exc))
            return False
        if target != old_path:
            self._remap_favorite(
                old_key, favorites.clip_key(target, self.clips_dir)
            )
            player_state.move_position(
                old_path, target, self.player_positions_path
            )
            self._thumb_icons.pop(str(old_path), None)
            self._thumb_pending.discard(str(old_path))
            self._last_clip_signature = None
            self._refresh_clips(force=True)
            self.statusBar().showMessage(
                f"Renamed clip to {target.name}", 4000
            )
        return True

    # -------------------------------------------------------------- trim
    def _on_trim_clicked(self) -> None:
        clip = self._selected_clip()
        if clip is not None:
            self._prompt_trim_clip(clip)

    def _prompt_trim_clip(self, clip: library.Clip) -> None:
        if str(clip.path) in self._trimming_paths:
            self.statusBar().showMessage(
                f"{clip.name} is already being trimmed.", 4000
            )
            return
        duration = clip.duration
        if duration is None or duration <= 0:
            duration = library.probe_duration(clip.path)
        dialog = TrimDialog(clip.path, duration, self)
        if dialog.exec() != TrimDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return
        selected_range = dialog.result_range()
        self._dispose_dialog(dialog)
        if selected_range is None:
            return
        start, end = selected_range
        self._start_trim(clip, start, end, duration=duration)

    def _update_trim_ui(self) -> None:
        if hasattr(self, "_trim_progress"):
            self._trim_progress.setVisible(
                bool(self._trimming_paths) or bool(self._merging)
            )

    def _start_trim(
        self,
        clip: library.Clip,
        start: float,
        end: float,
        *,
        duration: float | None = None,
    ) -> bool:
        if self._merging:
            self.statusBar().showMessage(
                "Wait for the clip merge to finish before trimming.", 4000
            )
            return False
        path_key = str(clip.path)
        if path_key in self._trimming_paths:
            self.statusBar().showMessage(
                f"{clip.name} is already being trimmed.", 4000
            )
            return False
        try:
            clean_start, clean_end = library.validate_trim_range(
                start, end, duration
            )
        except Exception as exc:
            QMessageBox.warning(self, "Invalid trim range", str(exc))
            return False
        job = _TrimJob(
            clip.path,
            start=clean_start,
            end=clean_end,
            duration=duration,
        )
        job.signals.finished.connect(self._finish_trim)
        self._trimming_paths.add(path_key)
        self._trim_jobs.append(job)
        self._update_trim_ui()
        self._update_clip_buttons()
        self.statusBar().showMessage(
            f"Trimming {clip.name}… (this may take a moment)", 10000
        )
        self._pool.start(job)
        return True

    def _finish_trim(
        self, result: Path | None, error: str, source_path: str
    ) -> None:
        self._trimming_paths.discard(source_path)
        self._trim_jobs = [
            job for job in self._trim_jobs if str(job.path) != source_path
        ]
        self._update_trim_ui()
        self._update_clip_buttons()
        quit_after = self._quit_after_trim and not self._trimming_paths
        if quit_after:
            self._quit_after_trim = False
        if result is None:
            message = error or "Could not trim the clip."
            self.statusBar().showMessage(f"Trim failed: {message}", 8000)
            if not quit_after:
                QMessageBox.warning(self, "Trim clip failed", message)
            if quit_after:
                self._quit_app()
            return
        self._last_clip_signature = None
        self._refresh_clips(force=True)
        self.statusBar().showMessage(
            f"Trimmed clip saved: {Path(result).name}", 6000
        )
        if quit_after:
            self._quit_app()

    def _on_merge_selected_clips(self) -> None:
        if self._merging:
            self.statusBar().showMessage(
                "A clip merge is already in progress.", 3000
            )
            return
        if self._saving or self._copy_job is not None or self._trimming_paths:
            self.statusBar().showMessage(
                "Wait for the current save, copy, or trim to finish before merging.",
                5000,
            )
            return
        clips = self._selected_clips()
        if len(clips) < 2:
            self.statusBar().showMessage(
                "Select at least two clips to merge.", 3000
            )
            return
        missing = [clip for clip in clips if not clip.path.is_file()]
        if missing:
            self.statusBar().showMessage(
                "Some selected clips no longer exist.", 4000
            )
            self._refresh_clips(force=True)
            return
        try:
            for clip in clips:
                library.validate_clip_path(clip.path, self.clips_dir)
        except (ValueError, FileNotFoundError, OSError) as exc:
            self.statusBar().showMessage(
                f"Refusing to merge an unsafe path: {exc}", 5000
            )
            return
        self._merging = True
        job = _MergeJob([clip.path for clip in clips])
        job.signals.finished.connect(self._finish_merge)
        self._merge_job = job
        self._update_trim_ui()
        self._update_clip_buttons()
        self.statusBar().showMessage(
            f"Merging {len(clips)} clips… (this may take a moment)", 10000
        )
        self._pool.start(job)

    def _finish_merge(self, result: Path | None, error: str) -> None:
        self._merging = False
        self._merge_job = None
        quit_after = self._quit_after_merge
        self._quit_after_merge = False
        self._update_trim_ui()
        self._update_clip_buttons()
        if result is None or error:
            message = error or "Could not merge clips."
            self.statusBar().showMessage(f"Merge failed: {message}", 8000)
            if not quit_after:
                QMessageBox.warning(self, "Merge clips failed", message)
            if quit_after:
                self._quit_app()
            return
        self._last_clip_signature = None
        self._refresh_clips(force=True)
        self.statusBar().showMessage(
            f"Merged clip saved: {Path(result).name}", 6000
        )
        if quit_after:
            self._quit_app()

    # ------------------------------------------------- moves/delete
    def _move_clip_to(
        self, clip: library.Clip, target: str | None
    ) -> Path:
        old_path = Path(clip.path)
        old_key = favorites.clip_key(old_path, self.clips_dir)
        library.invalidate_clip_cache(old_path, self.thumbs_dir)
        new_path = library.move_clip(old_path, target, self.clips_dir)
        if new_path != old_path:
            self._remap_favorite(
                old_key, favorites.clip_key(new_path, self.clips_dir)
            )
            player_state.move_position(
                old_path, new_path, self.player_positions_path
            )
            self._thumb_icons.pop(str(old_path), None)
            self._thumb_pending.discard(str(old_path))
        return new_path

    # ---------------------------------------------------- drag & drop moves
    def _clips_for_drag(self, clip: library.Clip) -> list[library.Clip]:
        selected_paths = {
            str(c.path) for c in self._selected_clips()
        }
        if str(clip.path) in selected_paths:
            chosen = [
                c for c in self._all_clips if str(c.path) in selected_paths
            ]
            if chosen:
                return chosen
        return [clip]

    def _start_clip_drag(self, clip: library.Clip) -> None:
        clips = self._clips_for_drag(clip)
        payload = json.dumps({"paths": [str(c.path) for c in clips]})
        mime = QMimeData()
        mime.setData(CLIPS_MIME, payload.encode("utf-8"))
        mime.setText(payload)
        drag = QDrag(self._clip_list)
        drag.setMimeData(mime)
        item = self._items_by_path.get(str(clip.path))
        card = getattr(item, "card", None)
        if card is not None:
            pixmap = card._thumb.pixmap()
            if pixmap is not None and not pixmap.isNull():
                drag.setPixmap(
                    pixmap.scaled(
                        120,
                        68,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        drag.exec(Qt.DropAction.MoveAction)

    def _handle_qdrop(self, category: str, mime) -> bool:
        if mime is None:
            return False
        if mime.hasFormat(CLIPS_MIME):
            try:
                payload = bytes(mime.data(CLIPS_MIME)).decode("utf-8")
            except Exception:
                return False
            return self._handle_clip_drop(category, payload)
        if mime.hasUrls():
            paths: list[Path] = []
            for url in mime.urls():
                try:
                    if url.isLocalFile() and url.toLocalFile():
                        paths.append(Path(url.toLocalFile()))
                except Exception:
                    continue
            if paths:
                return self._handle_external_drop(category, paths)
            return False
        if mime.hasText():
            return self._handle_clip_drop(category, mime.text())
        return False

    def _handle_external_drop(self, category: str, payload) -> bool:
        if isinstance(payload, str):
            paths = paths_from_uri_list(payload)
        else:
            try:
                paths = [Path(item) for item in (payload or [])]
            except Exception:
                paths = []
        if not paths:
            return False
        categories = library.list_categories(self.clips_dir)
        if category != "" and category not in categories:
            self.statusBar().showMessage(
                "That category no longer exists", 3500
            )
            return False
        self._start_import(paths, category)
        return True

    def _handle_clip_drop(self, category: str, payload: object) -> bool:
        if (
            not isinstance(payload, str)
            or "\x00" in payload
            or len(payload) > 200000
        ):
            return False
        try:
            data = json.loads(payload)
        except (TypeError, ValueError, json.JSONDecodeError):
            return self._handle_external_drop(category, payload)
        if not isinstance(data, dict):
            return self._handle_external_drop(category, payload)
        raw_paths = data.get("paths")
        if not isinstance(raw_paths, list):
            return False
        clip_map = {str(c.path): c for c in self._all_clips}
        clips: list[library.Clip] = []
        seen: set[str] = set()
        for raw in raw_paths[:500]:
            if not isinstance(raw, str):
                continue
            clip = clip_map.get(raw)
            if clip is not None and raw not in seen:
                seen.add(raw)
                clips.append(clip)
        if not clips:
            self.statusBar().showMessage(
                "Those clips are no longer available", 3500
            )
            return False
        categories = library.list_categories(self.clips_dir)
        if category != "" and category not in categories:
            self.statusBar().showMessage(
                "That category no longer exists", 3500
            )
            self._refresh_clips(force=True)
            return False
        moved = 0
        failed = 0
        for clip in clips:
            old_path = Path(clip.path)
            try:
                new_path = self._move_clip_to(clip, category or None)
                if new_path != old_path:
                    moved += 1
            except (ValueError, FileNotFoundError, FileExistsError, OSError):
                failed += 1
        destination = category or "Uncategorized"
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        if moved:
            self.statusBar().showMessage(
                f"Moved {moved} clip{'s' if moved != 1 else ''} to {destination}",
                3000,
            )
        if failed:
            self.statusBar().showMessage(
                f"Could not move {failed} clip{'s' if failed != 1 else ''}",
                5000,
            )
        if not moved and not failed:
            self.statusBar().showMessage(
                f"Clips are already in {destination}", 3000
            )
        return True

    def _create_category_with_dialog(self) -> tuple[str | None, bool, str]:
        self._ensure_clips_dir()
        dialog = NewCategoryDialog(
            library.list_categories(self.clips_dir), self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return None, True, ""
        result = dialog.result_category()
        self._dispose_dialog(dialog)
        if result is None:
            return None, True, ""
        name, color, icon = result
        try:
            created = library.create_category(name, self.clips_dir)
        except (ValueError, FileExistsError, OSError) as exc:
            QMessageBox.warning(self, "New category failed", str(exc))
            return None, True, ""
        style_ok = True
        style_error = ""
        try:
            style_ok = bool(
                library.set_category_meta(
                    created, color, icon, self.category_meta_path
                )
            )
            if not style_ok:
                style_error = "Could not save category style"
        except (ValueError, OSError) as exc:
            style_ok = False
            style_error = str(exc)
        self._category_meta = library.load_category_meta(self.category_meta_path)
        return created, style_ok, style_error

    def _choose_move_target(
        self,
        current_category: str | None,
        *,
        title: str,
        prompt: str,
    ) -> tuple[bool, str | None]:
        categories = library.list_categories(self.clips_dir)
        destinations: list[tuple[str, str, bool]] = [
            ("Uncategorized", "", True)
        ]
        for name in categories:
            if name != current_category:
                destinations.append((name, name, True))
        if current_category:
            destinations.append((current_category, current_category, False))
        dialog = MoveTargetDialog(
            title,
            prompt,
            destinations,
            allow_new=True,
            new_subtitle="Create a category and move this clip into it",
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return False, None
        target = dialog.result_target()
        self._dispose_dialog(dialog)
        if target is None:
            return False, None
        if target == MoveTargetDialog.NEW_CATEGORY:
            created, style_ok, style_error = self._create_category_with_dialog()
            if not created:
                return False, None
            if not style_ok:
                self.statusBar().showMessage(
                    f"Category created, but style was not saved: {style_error}",
                    5000,
                )
            return True, created
        return True, (target or None)

    def _prompt_move_clip(self, clip: library.Clip) -> None:
        busy = self._busy_error()
        if busy:
            self.statusBar().showMessage(busy, 4000)
            return
        if not clip.path.exists():
            self.statusBar().showMessage("Clip file no longer exists", 3000)
            self._refresh_clips(force=True)
            return
        ok, target = self._choose_move_target(
            clip.category,
            title="Move clip",
            prompt=clip.name,
        )
        if not ok:
            return
        try:
            new_path = self._move_clip_to(clip, target)
        except (ValueError, FileExistsError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Move clip failed", str(exc))
            return
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        destination = target or "Uncategorized"
        self.statusBar().showMessage(
            f"Moved {clip.name} to {destination}", 3000
        )

    def _move_selected_clip(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        self._prompt_move_clip(clip)

    def _move_selected_clips(self) -> None:
        busy = self._busy_error()
        if busy:
            self.statusBar().showMessage(busy, 4000)
            return
        clips = self._selected_clips()
        if not clips:
            self.statusBar().showMessage(
                "Select one or more clips first.", 3000
            )
            return
        categories = library.list_categories(self.clips_dir)
        destinations: list[tuple[str, str, bool]] = [
            ("Uncategorized", "", True)
        ]
        destinations.extend((name, name, True) for name in categories)
        dialog = MoveTargetDialog(
            "Move selected clips",
            "Choose a destination category for the selected clips.",
            destinations,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return
        target = dialog.result_target()
        self._dispose_dialog(dialog)
        if target is None:
            return
        target_category = target or None
        moved = 0
        failed = 0
        for clip in clips:
            try:
                new_path = self._move_clip_to(clip, target_category)
                if new_path != Path(clip.path):
                    moved += 1
            except (ValueError, FileExistsError, FileNotFoundError, OSError):
                failed += 1
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        destination = target_category or "Uncategorized"
        message = f"Moved {moved} clip{'s' if moved != 1 else ''} to {destination}"
        if failed:
            message += f" ({failed} failed)"
        self.statusBar().showMessage(message, 5000)

    def _delete_clip_ui(self, clip: library.Clip) -> None:
        key = favorites.clip_key(clip.path, self.clips_dir)
        entry = trash.move_clip_to_trash(clip.path, clips_dir=self.clips_dir)
        if entry is None:
            raise OSError(f"Could not move {clip.name} to Trash")
        library.invalidate_clip_cache(clip.path, self.thumbs_dir)
        player_state.clear_position(clip.path, self.player_positions_path)
        if key and key in self._favorites:
            self._favorites.discard(key)
            favorites.save_favorites(self._favorites, self.favorites_path)
        self._thumb_icons.pop(str(clip.path), None)
        self._thumb_pending.discard(str(clip.path))

    def _delete_selected_clip(self) -> None:
        busy = self._busy_error()
        if busy:
            self.statusBar().showMessage(busy, 4000)
            return
        clip = self._selected_clip()
        if clip is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete clip",
            f"Move {clip.name} to Trash? You can restore it from Settings → Storage.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._delete_clip_ui(clip)
        except (ValueError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Delete clip failed", str(exc))
            return
        self._last_clip_signature = None
        self._refresh_clips(force=True)
        self.statusBar().showMessage(f"Moved {clip.name} to Trash", 4000)

    def _delete_selected_clips(self) -> None:
        busy = self._busy_error()
        if busy:
            self.statusBar().showMessage(busy, 4000)
            return
        clips = self._selected_clips()
        if not clips:
            self.statusBar().showMessage("Select one or more clips first.", 3000)
            return
        count = len(clips)
        names = ", ".join(clip.name for clip in clips[:5])
        if count > 5:
            names += f" and {count - 5} more"
        answer = QMessageBox.question(
            self,
            "Delete selected clips",
            f"Move {count} clip{'s' if count != 1 else ''} to Trash? "
            f"{names} can be restored from Settings → Storage.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        deleted = 0
        failed = 0
        for clip in clips:
            try:
                self._delete_clip_ui(clip)
                deleted += 1
            except (ValueError, FileNotFoundError, OSError):
                failed += 1
        self._last_clip_signature = None
        self._refresh_clips(force=True)
        message = f"Moved {deleted} clip{'s' if deleted != 1 else ''} to Trash"
        if failed:
            message += f" ({failed} failed)"
        self.statusBar().showMessage(message, 5000)

    def _on_new_category(self) -> None:
        created, style_ok, style_error = self._create_category_with_dialog()
        if not created:
            return
        self._gallery_filter = created
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        if not style_ok:
            self.statusBar().showMessage(
                f"Category created, but style was not saved: {style_error}",
                5000,
            )
        else:
            self.statusBar().showMessage(
                f"Category created — {created}", 3000
            )

    def _on_rename_category(self) -> None:
        old = self._gallery_filter
        if not isinstance(old, str) or old in (
            "",
            config.GALLERY_FILTER_ALL,
            config.GALLERY_FILTER_FAVORITES,
            config.GALLERY_FILTER_RECENT,
        ):
            self.statusBar().showMessage(
                "Select a category first to rename it", 3000
            )
            return
        dialog = RenameCategoryDialog(
            old, library.list_categories(self.clips_dir), self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return
        new_name = dialog.result_name() or ""
        self._dispose_dialog(dialog)
        if not new_name:
            return
        try:
            new = library.rename_category(old, new_name, self.clips_dir)
        except (ValueError, FileExistsError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Rename category failed", str(exc))
            return
        old_prefix = old + "/"
        remapped: set[str] = set()
        changed = False
        for key in self._favorites:
            if key.startswith(old_prefix):
                remapped.add(new + "/" + key[len(old_prefix):])
                changed = True
            else:
                remapped.add(key)
        if changed:
            self._favorites = remapped
            favorites.save_favorites(self._favorites, self.favorites_path)
        try:
            library.rename_category_meta(old, new, self.category_meta_path)
        except ValueError:
            pass
        player_state.remap_prefix_positions(
            self.clips_dir / old,
            self.clips_dir / new,
            self.player_positions_path,
        )
        self._category_meta = library.load_category_meta(self.category_meta_path)
        if self._gallery_filter == old:
            self._gallery_filter = new
            self._persist_gallery_state()
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        self.statusBar().showMessage(f"Renamed category to {new}", 3000)

    def _on_delete_category(self) -> None:
        name = self._gallery_filter
        if not isinstance(name, str) or name in (
            "",
            config.GALLERY_FILTER_ALL,
            config.GALLERY_FILTER_FAVORITES,
            config.GALLERY_FILTER_RECENT,
        ):
            self.statusBar().showMessage(
                "Select a category first to delete it", 3000
            )
            return
        answer = QMessageBox.question(
            self,
            "Delete category",
            f"Delete category '{name}'? Clips inside will be moved to Uncategorized.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        folder = self.clips_dir / name
        try:
            entries = list(folder.iterdir()) if folder.is_dir() else []
        except OSError:
            entries = []
        old_keys_by_entry = {
            entry: favorites.clip_key(entry, self.clips_dir) for entry in entries
        }
        for entry in entries:
            library.invalidate_clip_cache(entry, self.thumbs_dir)
        try:
            moved_map = library.delete_category_with_map(name, self.clips_dir)
        except (ValueError, FileNotFoundError, OSError, FileExistsError) as exc:
            QMessageBox.warning(self, "Delete category failed", str(exc))
            return
        new_favorites = {
            key for key in self._favorites if not key.startswith(name + "/")
        }
        for entry, new_path in moved_map.items():
            player_state.move_position(
                entry, new_path, self.player_positions_path
            )
            old_key = old_keys_by_entry.get(entry, "")
            if old_key in self._favorites:
                new_key = favorites.clip_key(new_path, self.clips_dir)
                if new_key:
                    new_favorites.add(new_key)
        if new_favorites != self._favorites:
            self._favorites = new_favorites
            favorites.save_favorites(self._favorites, self.favorites_path)
        try:
            library.delete_category_meta(name, self.category_meta_path)
        except ValueError:
            pass
        self._category_meta = library.load_category_meta(self.category_meta_path)
        if self._gallery_filter == name:
            self._gallery_filter = config.GALLERY_FILTER_ALL
            self._persist_gallery_state()
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        if moved_map:
            count = len(moved_map)
            self.statusBar().showMessage(
                f"Moved {count} clip{'s' if count != 1 else ''} to "
                f"Uncategorized and deleted category {name}",
                4500,
            )
        else:
            self.statusBar().showMessage(f"Deleted category {name}", 3000)

    def _on_style_category(self) -> None:
        name = self._gallery_filter
        if not isinstance(name, str) or name in (
            "",
            config.GALLERY_FILTER_ALL,
            config.GALLERY_FILTER_FAVORITES,
            config.GALLERY_FILTER_RECENT,
        ):
            self.statusBar().showMessage(
                "Select a category first to style it.", 3000
            )
            return
        current_color, current_icon = library.category_style(
            self._category_meta, name
        )
        dialog = CategoryStyleDialog(
            name, current_color, current_icon, self
        )
        if dialog.exec() != CategoryStyleDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return
        style = dialog.result_style()
        self._dispose_dialog(dialog)
        if style is None:
            return
        self._save_category_style(name, style[0], style[1])

    def _save_category_style(self, name: str, color: str, icon: str) -> bool:
        try:
            ok = library.set_category_meta(
                name, color, icon, self.category_meta_path
            )
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Category style failed", str(exc))
            return False
        if not ok:
            QMessageBox.warning(
                self, "Category style failed", "Could not save category style."
            )
            return False
        self._category_meta = library.load_category_meta(self.category_meta_path)
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        self.statusBar().showMessage(f"Updated style for {name}", 4000)
        return True

    def _open_clips_folder(self) -> None:
        self._ensure_clips_dir()
        try:
            winutil.open_path(self.clips_dir)
        except OSError as exc:
            QMessageBox.warning(self, "Open clips folder failed", str(exc))

    def _on_settings(self, initial_tab: str | None = None) -> None:
        if self._saving:
            self.statusBar().showMessage(
                "Wait for the clip save to finish before changing settings.",
                5000,
            )
            return
        latest = config.load_config(self.cfg_path)
        old_engine = str(latest.get("capture_engine") or "builtin")
        self.cfg = latest
        dialog = (
            SettingsDialog(self.cfg, self, initial_tab=initial_tab)
            if initial_tab
            else SettingsDialog(self.cfg, self)
        )
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            self._dispose_dialog(dialog)
            return
        try:
            saved = config.save_config(dialog.result_config(), self.cfg_path)
        except OSError as exc:
            self._dispose_dialog(dialog)
            QMessageBox.warning(self, "Could not save settings", str(exc))
            return
        self._dispose_dialog(dialog)
        self.cfg = saved
        self._gallery_search = str(self.cfg.get("gallery_search") or "")
        self._gallery_sort = str(self.cfg.get("gallery_sort") or "newest")
        self._gallery_filter = self.cfg["gallery_filter"]
        self._view_mode = (
            "compact"
            if str(self.cfg.get("gallery_view_mode") or "grid") == "compact"
            else "grid"
        )
        self._tile_size = (
            (176, 99) if self._view_mode == "compact" else (224, 126)
        )
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        self._set_search_text_silently(self._gallery_search)
        view_index = self._view_mode_combo.findData(self._view_mode)
        self._view_mode_combo.blockSignals(True)
        self._view_mode_combo.setCurrentIndex(view_index if view_index >= 0 else 0)
        self._view_mode_combo.blockSignals(False)
        if hasattr(self, "_clip_list"):
            self._clip_list.set_tile_size(self._tile_size)
        sort_index = self._sort_combo.findData(self._gallery_sort)
        self._sort_combo.blockSignals(True)
        self._sort_combo.setCurrentIndex(sort_index if sort_index >= 0 else 0)
        self._sort_combo.blockSignals(False)
        new_engine = str(self.cfg.get("capture_engine") or "builtin")
        new_clips_dir = config.resolved_clips_dir(self.cfg)
        if new_clips_dir != self.clips_dir:
            self.clips_dir = new_clips_dir
            self._ensure_clips_dir()
            self._last_clip_signature = None
        self._enforce_storage_limits(announce=False)
        was_capturing = self._capture_state == "running"
        self._profile_candidate = None
        self._profile_candidate_since = 0.0
        self._profile_candidate_active = False
        self._active_profile = self._profile_for_foreground(self._foreground.last)
        self._update_profile_ui()
        if new_engine != old_engine:
            try:
                self.controller.disconnect()
            except Exception:
                pass
            self.controller = create_controller(self.cfg)
            self._last_saved_counter = int(
                self.controller.status().get("saved_counter") or 0
            )
            self._capture_state = "disconnected"
            self._apply_status(self.controller.status())
        else:
            self.controller.configure(self._effective_cfg())
        try:
            winutil.apply_start_with_windows(
                bool(self.cfg.get("start_with_windows", False))
            )
        except OSError as exc:
            QMessageBox.warning(
                self, "Could not update startup setting", str(exc)
            )
        self._setup_hotkey()
        self._update_hotkey_badge()
        self._update_cfg_dependent_ui()
        for player in list(self._players):
            try:
                player.reload_preferences(self.cfg)
            except Exception:
                pass
        self._populate_categories()
        self._refresh_clips(force=True)
        self.refresh_theme_branding()
        self.statusBar().showMessage("Settings saved.", 4000)
        self._poll_status()
        if was_capturing and self._capture_state != "running":
            self.statusBar().showMessage(
                str(self.controller.status().get("message") or "Capture stopped."),
                6000,
            )

    # ------------------------------------------------------------ hotkey
    def _on_view_mode_changed(self, index: int = 0) -> None:
        value = self._view_mode_combo.itemData(index) if hasattr(self, "_view_mode_combo") else "grid"
        self._view_mode = "compact" if str(value or "grid") == "compact" else "grid"
        self._tile_size = (176, 99) if self._view_mode == "compact" else (224, 126)
        if hasattr(self, "_clip_list"):
            self._clip_list.set_tile_size(self._tile_size)
        if hasattr(self, "_search_debounce_timer"):
            self._persist_gallery_state()

    def _on_game_filter_changed(self, _index: int = 0) -> None:
        value = self._game_filter_combo.currentData()
        combo_index = self._combo_index_for_data(value)
        if combo_index >= 0 and combo_index != self._category_combo.currentIndex():
            self._category_combo.setCurrentIndex(combo_index)

    def _setup_shortcuts(self) -> None:
        for sequence, callback in (
            ("Ctrl+S", self._on_save_clip),
            ("Ctrl+,", self._on_settings),
            ("Ctrl+F", self._focus_search),
            ("Ctrl+A", self._select_all_visible),
            ("Ctrl+Shift+A", self._clear_selection),
            ("Ctrl+Shift+F", self._toggle_selected_favorites),
            ("Ctrl+Shift+C", self._copy_selected_paths),
            ("Ctrl+O", self._open_clips_folder),
            ("F5", self._on_refresh_clicked),
            ("Escape", self._handle_escape),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(callback)
            self._shortcuts.append(shortcut)

    def _focus_search(self) -> None:
        self._search_edit.setFocus()
        self._search_edit.selectAll()

    def _select_all_visible(self) -> None:
        if self._search_edit.hasFocus():
            self._search_edit.selectAll()
            return
        if not self._clips:
            self.statusBar().showMessage("No clips to select", 2000)
            return
        self._clip_list.blockSignals(True)
        for item in self._clip_list.items:
            self._clip_list._set_item_selected(item, True)
        self._clip_list.blockSignals(False)
        self._update_clip_buttons()
        count = len(self._selected_clips())
        self.statusBar().showMessage(
            f"Selected {count} clip{'s' if count != 1 else ''}", 1800
        )

    def _clear_selection(self) -> None:
        self._clip_list.blockSignals(True)
        self._clip_list.clearSelection()
        self._clip_list._current = None
        for item in self._clip_list.items:
            item.current = False
            if item.card is not None:
                item.card.sync_from_item()
        self._clip_list.blockSignals(False)
        self._update_clip_buttons()

    def _toggle_selected_favorites(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self.statusBar().showMessage(
                "Select one or more clips first", 2500
            )
            return
        keys = [
            key
            for key in (favorites.clip_key(c.path, self.clips_dir) for c in clips)
            if key
        ]
        all_fav = bool(keys) and all(key in self._favorites for key in keys)
        desired = not all_fav
        changed = 0
        for key in keys:
            if desired and key not in self._favorites:
                self._favorites.add(key)
                changed += 1
            elif not desired and key in self._favorites:
                self._favorites.discard(key)
                changed += 1
        if changed:
            favorites.save_favorites(self._favorites, self.favorites_path)
        noun = "clip" if len(clips) == 1 else "clips"
        if changed:
            self.statusBar().showMessage(
                f"{'Added' if desired else 'Removed'} {len(clips)} {noun} "
                f"{'to' if desired else 'from'} favorites",
                2500,
            )
        elif keys:
            self.statusBar().showMessage(
                f"Selected {noun} already "
                f"{'favorites' if desired else 'not favorites'}",
                2200,
            )
        if self._gallery_filter == config.GALLERY_FILTER_FAVORITES:
            self._refresh_clips(force=True)
        else:
            self._sync_favorite_cards()
            self._update_rail_chip_counts()
            self._sync_category_chips()
            self._refresh_stats()
            self._update_clip_buttons()

    def _copy_selected_paths(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self.statusBar().showMessage(
                "Select one or more clips first", 2500
            )
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            self.statusBar().showMessage(
                "No display available to copy paths", 3000
            )
            return
        clipboard.setText("\n".join(str(clip.path) for clip in clips))
        noun = "path" if len(clips) == 1 else "paths"
        self.statusBar().showMessage(f"Copied {len(clips)} clip {noun}", 2200)

    def _handle_escape(self) -> None:
        if self._search_edit.text():
            self._clear_search()
            return
        if self._selected_clips():
            self._clear_selection()
            return
        if self._gallery_filter != config.GALLERY_FILTER_ALL:
            idx = self._combo_index_for_data(config.GALLERY_FILTER_ALL)
            if idx >= 0:
                self._category_combo.setCurrentIndex(idx)

    def _clear_empty_filter(self) -> None:
        if self._gallery_search.strip() or self._search_edit.text().strip():
            self._clear_search()
        else:
            idx = self._combo_index_for_data(config.GALLERY_FILTER_ALL)
            if idx >= 0:
                self._category_combo.setCurrentIndex(idx)

    def _play_latest_clip(self) -> None:
        if not self._all_clips:
            self.statusBar().showMessage(
                "Save a clip first, then click here to play it", 3000
            )
            return
        latest = max(self._all_clips, key=lambda c: (c.mtime, c.name.casefold()))
        self._play_clip(latest)

    def _open_hotkey_settings(self) -> None:
        self._on_settings(initial_tab="hotkey")

    def _setup_theme_watcher(self) -> None:
        try:
            theme.ensure_theme_folder()
            watcher = QFileSystemWatcher(self)
            folder = str(paths.theme_dir())
            if Path(folder).is_dir():
                watcher.addPath(folder)
            watcher.directoryChanged.connect(
                lambda _path: self._theme_reload_timer.start()
            )
            self._theme_watcher = watcher
        except Exception:
            self._theme_watcher = None

    def _teardown_theme_watcher(self) -> None:
        if self._theme_reload_timer is not None:
            self._theme_reload_timer.stop()
        watcher = self._theme_watcher
        self._theme_watcher = None
        if watcher is not None:
            try:
                folders = watcher.directories()
                if folders:
                    watcher.removePaths(folders)
            except Exception:
                pass
            try:
                watcher.deleteLater()
            except Exception:
                pass

    def _reload_theme_from_watcher(self) -> None:
        try:
            theme.reload_theme(QApplication.instance())
        except Exception:
            pass
        # refresh_theme_branding also updates all open players.
        self.refresh_theme_branding()

    def _start_import(self, sources: list[Path], category: str) -> None:
        job = _ImportJob(sources, category, self.clips_dir)
        self._import_jobs.add(job)
        job.signals.finished.connect(self._finish_import, Qt.ConnectionType.QueuedConnection)
        self.statusBar().showMessage(f"Importing {len(sources)} clip(s)…", 2500)
        self._pool.start(job, 1)

    @Slot(object, int, list)
    def _finish_import(self, job: _ImportJob, imported: int, errors: list[str]) -> None:
        self._import_jobs.discard(job)
        if imported:
            if job.clips_dir == self.clips_dir:
                self._refresh_clips(force=True)
            noun = "clip" if imported == 1 else "clips"
            self.statusBar().showMessage(f"Imported {imported} {noun}", 4000)
        if errors:
            self.statusBar().showMessage(
                f"Could not import {len(errors)} file(s): {errors[0]}", 6000
            )
        if self._quit_after_import and not self._import_jobs:
            self._quit_after_import = False
            self._quit_app()

    def _prompt_import_clips(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Import video clips",
            str(Path.home()),
            "Video clips (*.mp4 *.mkv *.mov *.webm);;All files (*)",
        )
        if not files:
            return
        target = (
            self._gallery_filter if self._gallery_filter in self._known_categories else ""
        )
        self._start_import([Path(name) for name in files], target)

    def _duplicate_clip(self, clip: library.Clip) -> None:
        try:
            source = Path(clip.path)
            parent = source.parent
            from clippiz import safe_fs as shared_safe_fs
            copied = shared_safe_fs.copy_no_replace(source, parent)
        except Exception as exc:
            QMessageBox.warning(self, "Duplicate clip failed", str(exc))
            return
        self._last_clip_signature = None
        self._refresh_clips(force=True)
        self.statusBar().showMessage(
            f"Duplicated clip as {copied.name}", 3000
        )

    def _play_clip_externally(self, clip: library.Clip) -> None:
        try:
            import subprocess
            ffplay = winutil.find_sibling_tool(winutil.find_ffmpeg_executable(), "ffplay")
            if ffplay is not None:
                winutil.popen_hidden([str(ffplay), "-autoexit", "-loglevel", "quiet", str(clip.path)])
            else:
                winutil.open_path(clip.path)
        except Exception as exc:
            QMessageBox.warning(self, "Could not play clip", str(exc))

    def _move_clip_to_prompt(self, clip: library.Clip) -> None:
        self._prompt_move_clip(clip)

    def _delete_clip_with_confirm(self, clip: library.Clip) -> None:
        busy = self._busy_error()
        if busy:
            self.statusBar().showMessage(busy, 4000)
            return
        answer = QMessageBox.question(
            self,
            "Delete clip",
            f"Move {clip.name} to Trash? You can restore it from Settings → Storage.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._delete_clip_ui(clip)
        except (ValueError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Delete clip failed", str(exc))
            return
        self._last_clip_signature = None
        self._refresh_clips(force=True)
        self.statusBar().showMessage(f"Moved to Trash: {clip.name}", 4000)

    def _refresh_stats(self) -> None:
        if not hasattr(self, "_stat_buffer_val"):
            return
        cfg = self._effective_cfg()
        try:
            buffer_seconds = int(cfg.get("buffer_seconds") or 60)
            fps = int(cfg.get("capture_fps") or 60)
        except (TypeError, ValueError):
            buffer_seconds, fps = 60, 60
        engine = str(cfg.get("capture_engine") or "builtin")
        engine_label = "OBS (legacy)" if engine == "obs" else "FFmpeg capture"
        self._stat_buffer_val.setText(f"{buffer_seconds}s · {fps} fps")
        self._stat_buffer_detail.setText(f"Replay buffer · {engine_label}")
        clips = getattr(self, "_all_clips", [])
        if clips:
            latest = max(clips, key=lambda c: (c.mtime, c.name.casefold()))
            self._stat_clip_val.setText(latest.name)
            self._stat_clip_detail.setText(
                f"{library.format_relative_when(latest.mtime)} · {library.format_size(latest.size)}"
            )
        else:
            hotkey = str(self.cfg.get("hotkey") or "")
            self._stat_clip_val.setText("Nothing saved yet")
            self._stat_clip_detail.setText(
                f"Press {hotkey or 'Save Clip'} to capture a moment"
            )
        fav_count = sum(1 for clip in clips if self._is_favorite(clip))
        recent_count = len(library.filter_recent_clips(clips))
        self._stat_library_val.setText(
            f"{len(clips)} clip{'s' if len(clips) != 1 else ''}"
        )
        self._stat_library_detail.setText(
            f"{fav_count} favorite{'s' if fav_count != 1 else ''} · {recent_count} recent"
        )
    def _setup_hotkey(self) -> None:
        self._teardown_hotkey()
        if sys.platform != "win32":
            self._hotkey_registered = False
            self._refresh_hotkey_banner()
            return
        try:
            self._hotkey_hwnd = int(self.winId())
            register_hotkey(self._hotkey_hwnd, self.HOTKEY_ID, str(self.cfg["hotkey"]))
            self._hotkey_registered = True
            self._hotkey_filter = WinHotkeyFilter(self.HOTKEY_ID, self._on_hotkey)
            app = QApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self._hotkey_filter)
        except Exception as exc:
            self._teardown_hotkey()
            self.statusBar().showMessage(
                f"Could not register global hotkey {self.cfg.get('hotkey')}: {exc}", 8000
            )
        self._refresh_hotkey_banner()

    def _teardown_hotkey(self) -> None:
        app = QApplication.instance()
        if self._hotkey_filter is not None and app is not None:
            try:
                app.removeNativeEventFilter(self._hotkey_filter)
            except Exception:
                pass
        if self._hotkey_registered:
            try:
                unregister_hotkey(self._hotkey_hwnd, self.HOTKEY_ID)
            except Exception:
                pass
        self._hotkey_filter = None
        self._hotkey_registered = False

    def _on_hotkey(self) -> None:
        self._on_save_clip()

    # -------------------------------------------------------------- tray
    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        app_name = theme.active_app_name()
        tray = QSystemTrayIcon(theme.app_icon(), self)
        tray.setToolTip(f"{app_name} — game clipping software")
        menu = QMenu(self)

        open_action = QAction(f"Open {app_name}", self)
        open_action.triggered.connect(self._show_window)
        menu.addAction(open_action)

        save_action = QAction("Save Clip", self)
        save_action.triggered.connect(self._on_save_clip)
        menu.addAction(save_action)

        save_last_menu = menu.addMenu("Save last")
        save_last_30 = save_last_menu.addAction("Save last 30 seconds")
        save_last_30.triggered.connect(lambda: self._on_save_last(30))
        save_last_60 = save_last_menu.addAction("Save last 60 seconds")
        save_last_60.triggered.connect(lambda: self._on_save_last(60))

        capture_action = QAction("Start Capture", self)
        capture_action.triggered.connect(self._on_toggle_capture)
        menu.addAction(capture_action)

        open_folder_action = QAction("Open clips folder", self)
        open_folder_action.triggered.connect(self._open_clips_folder)
        menu.addAction(open_folder_action)
        menu.addSeparator()

        quit_action = QAction(f"Quit {app_name}", self)
        quit_action.triggered.connect(self._quit_app)
        menu.addAction(quit_action)
        self._tray_quit_action = quit_action

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray
        self._tray_available = True
        self._tray_open_action = open_action
        self._tray_save_action = save_action
        self._tray_capture_action = capture_action
        self._tray_save_last_30_action = save_last_30
        self._tray_save_last_60_action = save_last_60
        self._tray_open_folder_action = open_folder_action

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_app(self) -> None:
        if self._really_quit:
            return
        if self._copy_job is not None:
            self._quit_after_copy = True
            self.statusBar().showMessage("Clippiz will quit once clip conversion finishes.")
            return
        if self._merging:
            self._quit_after_merge = True
            self.statusBar().showMessage("Clippiz will quit once the clip merge finishes.")
            return
        if self._saving:
            self._quit_after_save = True
            self.statusBar().showMessage("Clippiz will quit once the clip save finishes.")
            return
        if self._trimming_paths:
            self._quit_after_trim = True
            self.statusBar().showMessage("Clippiz will quit once the clip trim finishes.")
            return
        if self._import_jobs:
            self._quit_after_import = True
            self.statusBar().showMessage("Clippiz will quit once clip import finishes.")
            return
        self._really_quit = True
        for timer in (self._status_timer, self._clip_timer):
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
        if (
            hasattr(self, "_search_debounce_timer")
            and self._search_debounce_timer.isActive()
        ):
            self._search_debounce_timer.stop()
            try:
                self._persist_gallery_state()
            except Exception:
                pass
        self._teardown_theme_watcher()
        self._teardown_clips_watcher()
        self._pool.clear()
        self._thumb_pool.clear()
        self._teardown_hotkey()
        for player in list(self._players):
            try:
                player.close()
            except Exception:
                pass
        if self._tray is not None:
            self._tray.hide()
        self.controller.disconnect()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if hasattr(self, "_search_debounce_timer") and self._search_debounce_timer.isActive():
            self._search_debounce_timer.stop()
            try:
                self._persist_gallery_state()
            except Exception:
                pass
        if self._really_quit:
            self._teardown_theme_watcher()
            self._teardown_clips_watcher()
            event.accept()
            return
        if self._tray_available and self._tray is not None and self._tray.isVisible():
            self.hide()
            event.ignore()
            if not self._tray_notice_shown:
                self._tray_notice_shown = True
                self._tray.showMessage(
                    "Clippiz is still running",
                    "Clippiz stays in the system tray so the save hotkey and capture control keep working.",
                    QSystemTrayIcon.MessageIcon.Information,
                    4000,
                )
            return
        event.ignore()
        QTimer.singleShot(0, self._quit_app)
