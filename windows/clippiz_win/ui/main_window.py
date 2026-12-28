"""Main gallery window for the Windows Clippiz app."""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

from PySide6.QtCore import (
    QEventLoop,
    QObject,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSystemTrayIcon,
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
    profiles,
    share,
    sounds,
    winutil,
)
from ..backend import create_controller
from ..obs import ObsError
from . import theme
from .category_style_dialog import CategoryStyleDialog
from .hotkey_filter import WinHotkeyFilter
from .player import PlayerWindow
from .settings_dialog import SettingsDialog
from .trim_dialog import TrimDialog


class _ThumbnailSignals(QObject):
    ready = Signal(str, str)


class _ThumbnailLoader(QRunnable):
    def __init__(self, clip_path: Path, thumbs_dir: Path) -> None:
        super().__init__()
        self.clip_path = Path(clip_path)
        self.thumbs_dir = Path(thumbs_dir)
        self.signals = _ThumbnailSignals()

    def run(self) -> None:
        thumb = ""
        try:
            result = library.thumbnail_path(self.clip_path, self.thumbs_dir)
            if result is not None:
                thumb = str(result)
        except Exception:
            thumb = ""
        self.signals.ready.emit(str(self.clip_path), thumb)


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
            self.signals.finished.emit(None, str(exc))
        else:
            self.signals.finished.emit(prepared, "")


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
            self.signals.finished.emit("", str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(str(saved_path or ""), "")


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
            self.signals.finished.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(output, "")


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
            self.signals.finished.emit(None, str(exc), str(self.path))
        else:
            self.signals.finished.emit(output, "", str(self.path))


_UNSET = object()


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
        self._gallery_filter = str(
            self.cfg.get("gallery_filter") or config.GALLERY_FILTER_ALL
        )

        self._busy = False
        self._capture_state = "disconnected"
        self._last_saved_counter = int(self.controller.status().get("saved_counter") or 0)
        self._clips: list[library.Clip] = []
        self._all_clips: list[library.Clip] = []
        self._clips_by_path: dict[str, library.Clip] = {}
        self._items_by_path: dict[str, QListWidgetItem] = {}
        self._thumb_icons: dict[str, QIcon] = {}
        self._thumb_pending: set[str] = set()
        self._thumb_loaders: list[_ThumbnailLoader] = []
        self._copy_job: _ClipCopyJob | None = None
        self._merging = False
        self._merge_job: _MergeJob | None = None
        self._trimming_paths: set[str] = set()
        self._trim_jobs: list[_TrimJob] = []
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
        self._pool.setMaxThreadCount(2)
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

        self._enforce_storage_limits(announce=False)
        self.setWindowTitle(theme.active_app_name())
        self.setWindowIcon(theme.app_icon())
        self.resize(1120, 760)
        self.setMinimumSize(860, 580)
        self._build_ui()
        self._populate_categories()
        self._refresh_clips(force=True)
        self._update_profile_ui()
        self._setup_tray()
        self._setup_hotkey()

        if start_timers:
            self._status_timer = QTimer(self)
            self._status_timer.setInterval(2000)
            self._status_timer.timeout.connect(self._poll_status)
            self._status_timer.start()
            self._clip_timer = QTimer(self)
            self._clip_timer.setInterval(3000)
            self._clip_timer.timeout.connect(self._refresh_clips)
            self._clip_timer.start()
            QTimer.singleShot(100, self._poll_status)

    @property
    def tray_available(self) -> bool:
        return self._tray_available

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = theme.AmbientWidget(self)
        central.setObjectName("ambientRoot")
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(22, 16, 22, 12)
        layout.setSpacing(12)

        # ------------------------------------------------------- header
        header = QHBoxLayout()
        header.setSpacing(11)
        self._brand_logo_label = QLabel(self)
        self._brand_logo_label.setPixmap(theme.brand_pixmap(42))
        self._brand_logo_label.setFixedSize(42, 42)
        header.addWidget(self._brand_logo_label)

        brand_col = QVBoxLayout()
        brand_col.setSpacing(0)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(9)
        self._app_title_label = QLabel(theme.active_app_name(), self)
        self._app_title_label.setObjectName("title")
        brand_row.addWidget(self._app_title_label)
        self._profile_label = QLabel("", self)
        self._profile_label.setObjectName("profileBadge")
        self._profile_label.setVisible(False)
        brand_row.addWidget(self._profile_label)
        brand_row.addStretch(1)
        brand_col.addLayout(brand_row)
        brand_subtitle = QLabel("REPLAY STUDIO  ·  WINDOWS", self)
        brand_subtitle.setObjectName("brandSubtitle")
        brand_col.addWidget(brand_subtitle)
        header.addLayout(brand_col)
        header.addStretch(1)

        self._refresh_btn = QPushButton("⟳", self)
        self._refresh_btn.setObjectName("iconButton")
        self._refresh_btn.setToolTip("Refresh clips and capture status")
        self._refresh_btn.setAccessibleName("Refresh")
        self._refresh_btn.clicked.connect(self._on_refresh_clicked)
        header.addWidget(self._refresh_btn)

        self._settings_btn = QPushButton("⚙", self)
        self._settings_btn.setObjectName("iconButton")
        self._settings_btn.setToolTip("Settings")
        self._settings_btn.setAccessibleName("Settings")
        self._settings_btn.clicked.connect(self._on_settings)
        header.addWidget(self._settings_btn)

        self._capture_btn = QPushButton("Start Capture", self)
        self._capture_btn.setObjectName("captureButton")
        self._capture_btn.setProperty("running", False)
        self._capture_btn.setToolTip(
            "Start or stop the replay buffer capture"
        )
        self._capture_btn.clicked.connect(self._on_toggle_capture)
        header.addWidget(self._capture_btn)

        self._save_btn = QPushButton("Save Clip", self)
        self._save_btn.setObjectName("saveClipButton")
        self._save_btn.setToolTip("Save the current replay buffer clip")
        self._save_btn.clicked.connect(self._on_save_clip)
        header.addWidget(self._save_btn)
        layout.addLayout(header)

        # -------------------------------------------------- status card
        status_card = QFrame(self)
        status_card.setObjectName("statusCard")
        theme.add_shadow(status_card, blur=26, y_offset=7, alpha=95)
        status_layout = QHBoxLayout(status_card)
        status_layout.setContentsMargins(16, 11, 16, 11)
        status_layout.setSpacing(12)
        self._status_dot = QLabel(self)
        self._status_dot.setObjectName("statusDot")
        self._status_dot.setProperty("state", "disconnected")
        self._status_dot.setFixedSize(14, 14)
        status_layout.addWidget(self._status_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        status_text_col = QVBoxLayout()
        status_text_col.setSpacing(1)
        self._status_label = QLabel("○ Capture stopped", self)
        self._status_label.setObjectName("status")
        status_text_col.addWidget(self._status_label)
        self._status_message_label = QLabel(
            "Start capture to keep a rolling replay buffer.", self
        )
        self._status_message_label.setObjectName("statusMessage")
        self._status_message_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        status_text_col.addWidget(self._status_message_label)
        status_layout.addLayout(status_text_col, 1)

        hotkey_col = QVBoxLayout()
        hotkey_col.setSpacing(3)
        hotkey_eyebrow = QLabel("SAVE HOTKEY", self)
        hotkey_eyebrow.setObjectName("statusEyebrow")
        hotkey_eyebrow.setAlignment(Qt.AlignmentFlag.AlignRight)
        hotkey_col.addWidget(hotkey_eyebrow)
        self._hotkey_badge = QLabel("", self)
        self._hotkey_badge.setObjectName("hotkeyBadge")
        self._hotkey_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hotkey_col.addWidget(self._hotkey_badge)
        status_layout.addLayout(hotkey_col)
        layout.addWidget(status_card)

        # ------------------------------------------------ library header
        library_header = QHBoxLayout()
        library_header.setContentsMargins(4, 4, 4, 0)
        library_header.setSpacing(12)
        library_title_col = QVBoxLayout()
        library_title_col.setSpacing(1)
        eyebrow = QLabel("LIBRARY", self)
        eyebrow.setObjectName("eyebrow")
        library_title_col.addWidget(eyebrow)
        self._library_title = QLabel("Clip Library", self)
        self._library_title.setObjectName("libraryTitle")
        library_title_col.addWidget(self._library_title)
        self._library_subtitle = QLabel(
            "Search, play, trim and share your captured moments.", self
        )
        self._library_subtitle.setObjectName("subtitle")
        library_title_col.addWidget(self._library_subtitle)
        library_header.addLayout(library_title_col)
        library_header.addStretch(1)

        self._count_pill = QLabel("0 clips", self)
        self._count_pill.setObjectName("countPill")
        library_header.addWidget(self._count_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self._new_cat_btn = QPushButton("＋ New", self)
        self._new_cat_btn.setObjectName("compactButton")
        self._new_cat_btn.setToolTip("Create a new category folder")
        self._new_cat_btn.clicked.connect(self._on_new_category)
        library_header.addWidget(self._new_cat_btn)
        self._rename_cat_btn = QPushButton("Rename", self)
        self._rename_cat_btn.setObjectName("compactButton")
        self._rename_cat_btn.setToolTip("Rename the selected category")
        self._rename_cat_btn.clicked.connect(self._on_rename_category)
        library_header.addWidget(self._rename_cat_btn)
        self._delete_cat_btn = QPushButton("Delete", self)
        self._delete_cat_btn.setObjectName("compactButton")
        self._delete_cat_btn.setToolTip("Delete the selected category")
        self._delete_cat_btn.clicked.connect(self._on_delete_category)
        library_header.addWidget(self._delete_cat_btn)
        self._style_cat_btn = QPushButton("Style…", self)
        self._style_cat_btn.setObjectName("compactButton")
        self._style_cat_btn.setToolTip("Choose a color and icon for the selected category")
        self._style_cat_btn.clicked.connect(self._on_style_category)
        library_header.addWidget(self._style_cat_btn)
        layout.addLayout(library_header)

        # --------------------------------------------------- filter bar
        filter_bar = QFrame(self)
        filter_bar.setObjectName("filterBar")
        filter_layout = QVBoxLayout(filter_bar)
        filter_layout.setContentsMargins(14, 11, 14, 11)
        filter_layout.setSpacing(9)

        search_row = QHBoxLayout()
        search_row.setSpacing(9)
        search_icon = QLabel("⌕", self)
        search_icon.setStyleSheet(
            "color: #7f9abd; font-size: 15pt; font-weight: 700; padding-left: 3px;"
        )
        search_row.addWidget(search_icon)
        self._search_edit = QLineEdit(self)
        self._search_edit.setObjectName("searchEdit")
        self._search_edit.setPlaceholderText("Search clips or categories…")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.setText(self._gallery_search)
        self._search_edit.textChanged.connect(self._on_search_changed)
        self._search_debounce_timer = QTimer(self)
        self._search_debounce_timer.setSingleShot(True)
        self._search_debounce_timer.setInterval(320)
        self._search_debounce_timer.timeout.connect(self._apply_search_change)
        search_row.addWidget(self._search_edit, 1)
        self._sort_combo = QComboBox(self)
        self._sort_combo.setObjectName("sortCombo")
        for label, value in (
            ("Newest first", "newest"),
            ("Oldest first", "oldest"),
            ("Name A–Z", "name_asc"),
            ("Name Z–A", "name_desc"),
            ("Largest first", "largest"),
            ("Smallest first", "smallest"),
        ):
            self._sort_combo.addItem(label, value)
        sort_index = self._sort_combo.findData(self._gallery_sort)
        self._sort_combo.setCurrentIndex(sort_index if sort_index >= 0 else 0)
        self._sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        search_row.addWidget(self._sort_combo)
        filter_layout.addLayout(search_row)

        # Hidden backing combo (kept for tests / legacy state access); the
        # visible category filter is a row of styled chips.
        self._category_combo = QComboBox(self)
        self._category_combo.setMinimumWidth(180)
        self._category_combo.currentIndexChanged.connect(self._on_category_changed)
        self._category_combo.setVisible(False)

        self._chip_scroll = QScrollArea(self)
        self._chip_scroll.setWidgetResizable(True)
        self._chip_scroll.setFixedHeight(42)
        self._chip_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._chip_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._chip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._chip_widget = QWidget(self._chip_scroll)
        self._chip_widget.setObjectName("filterBarInner")
        self._chip_layout = QHBoxLayout(self._chip_widget)
        self._chip_layout.setContentsMargins(0, 2, 0, 2)
        self._chip_layout.setSpacing(7)
        self._chip_layout.addStretch(1)
        self._chip_scroll.setWidget(self._chip_widget)
        filter_layout.addWidget(self._chip_scroll)
        layout.addWidget(filter_bar)
        self._chip_buttons: list[QPushButton] = []

        self._storage_warning_label = QLabel("", self)
        self._storage_warning_label.setObjectName("storageWarning")
        self._storage_warning_label.setWordWrap(True)
        self._storage_warning_label.setVisible(False)
        layout.addWidget(self._storage_warning_label)

        # ------------------------------------------ selection action bar
        selection_bar = QFrame(self)
        selection_bar.setObjectName("selectionBar")
        theme.add_shadow(selection_bar, blur=22, y_offset=6, alpha=90)
        batch = QHBoxLayout(selection_bar)
        batch.setContentsMargins(14, 8, 12, 8)
        batch.setSpacing(8)
        self._selection_label = QLabel("0 selected", self)
        self._selection_label.setStyleSheet("color: #c6d9f0; font-weight: 700;")
        batch.addWidget(self._selection_label)
        batch.addSpacing(4)
        self._batch_copy_btn = QPushButton("⧉  Copy selected", self)
        self._batch_copy_btn.setObjectName("pillButton")
        self._batch_copy_btn.setToolTip(
            "Copy all selected clips to the clipboard as files (non-MP4 "
            "clips are converted asynchronously)"
        )
        self._batch_copy_btn.clicked.connect(self._on_copy_selected_clips)
        batch.addWidget(self._batch_copy_btn)
        self._batch_merge_btn = QPushButton("⇄  Merge selected", self)
        self._batch_merge_btn.setObjectName("pillButton")
        self._batch_merge_btn.setToolTip(
            "Merge two or more selected clips in gallery order into a new MP4"
        )
        self._batch_merge_btn.clicked.connect(self._on_merge_selected_clips)
        batch.addWidget(self._batch_merge_btn)
        self._batch_move_btn = QPushButton("→  Move selected…", self)
        self._batch_move_btn.setObjectName("pillButton")
        self._batch_move_btn.clicked.connect(self._move_selected_clips)
        batch.addWidget(self._batch_move_btn)
        self._batch_delete_btn = QPushButton("✕  Delete selected", self)
        self._batch_delete_btn.setObjectName("dangerButton")
        self._batch_delete_btn.clicked.connect(self._delete_selected_clips)
        batch.addWidget(self._batch_delete_btn)
        batch.addStretch(1)
        layout.addWidget(selection_bar)

        # --------------------------------------------------- clip grid
        self._clip_list = theme.ClipListWidget(self)
        self._clip_list.setViewMode(QListView.ViewMode.IconMode)
        self._clip_list.setIconSize(QSize(256, 144))
        self._clip_list.setGridSize(QSize(304, 296))
        self._clip_list.setResizeMode(QListView.ResizeMode.Adjust)
        self._clip_list.setMovement(QListView.Movement.Static)
        self._clip_list.setWordWrap(True)
        self._clip_list.setSpacing(0)
        self._clip_list.setUniformItemSizes(True)
        self._clip_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self._clip_list.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self._clip_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._clip_list.customContextMenuRequested.connect(self._on_clip_context_menu)
        self._clip_list.itemSelectionChanged.connect(self._on_selection_changed)
        self._clip_list.itemDoubleClicked.connect(lambda _item: self._play_selected())
        self._clip_delegate = theme.ClipCardDelegate(self._clip_list)
        self._clip_delegate.actionTriggered.connect(self._on_clip_card_action)
        self._clip_list.setItemDelegate(self._clip_delegate)
        layout.addWidget(self._clip_list, 1)

        # -------------------------------------------- clip action toolbar
        actions_bar = QFrame(self)
        actions_bar.setObjectName("panel")
        actions_layout = QHBoxLayout(actions_bar)
        actions_layout.setContentsMargins(10, 8, 10, 8)
        actions_layout.setSpacing(7)
        self._play_btn = QPushButton("▶  Play", self)
        self._play_btn.setObjectName("playPill")
        self._play_btn.setToolTip("Play the selected clip in the built-in player")
        self._play_btn.clicked.connect(self._play_selected)
        actions_layout.addWidget(self._play_btn)
        self._copy_btn = QPushButton("Copy clip", self)
        self._copy_btn.setObjectName("compactButton")
        self._copy_btn.setToolTip(
            "Copy the selected clip to the clipboard so you can paste it into "
            "Discord, Slack, Explorer, or another app"
        )
        self._copy_btn.clicked.connect(self._on_copy_clip)
        actions_layout.addWidget(self._copy_btn)
        self._trim_btn = QPushButton("Trim…", self)
        self._trim_btn.setObjectName("compactButton")
        self._trim_btn.setToolTip(
            "Trim the selected clip into a new frame-accurate MP4"
        )
        self._trim_btn.clicked.connect(self._on_trim_clicked)
        actions_layout.addWidget(self._trim_btn)
        self._favorite_btn = QPushButton("☆ Favorite", self)
        self._favorite_btn.setObjectName("compactButton")
        self._favorite_btn.setToolTip("Add or remove the selected clip from favorites")
        self._favorite_btn.clicked.connect(self._on_favorite_clicked)
        actions_layout.addWidget(self._favorite_btn)
        self._rename_btn = QPushButton("Rename…", self)
        self._rename_btn.setObjectName("compactButton")
        self._rename_btn.clicked.connect(self._on_rename_clicked)
        actions_layout.addWidget(self._rename_btn)
        self._move_btn = QPushButton("Move…", self)
        self._move_btn.setObjectName("compactButton")
        self._move_btn.setToolTip("Move the selected clip to another category")
        self._move_btn.clicked.connect(self._move_selected_clip)
        actions_layout.addWidget(self._move_btn)
        self._delete_btn = QPushButton("Delete", self)
        self._delete_btn.setObjectName("dangerButton")
        self._delete_btn.clicked.connect(self._delete_selected_clip)
        actions_layout.addWidget(self._delete_btn)
        actions_layout.addStretch(1)
        open_btn = QPushButton("Open clips folder", self)
        open_btn.setObjectName("compactButton")
        open_btn.setToolTip("Open the clips folder in Explorer")
        open_btn.clicked.connect(self._open_clips_folder)
        actions_layout.addWidget(open_btn)
        layout.addWidget(actions_bar)

        # Floating toast overlay (shown for status bar messages when visible).
        self._toast = QLabel("", central)
        self._toast.setObjectName("toast")
        self._toast.setVisible(False)
        self._toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._toast.hide)
        self.statusBar().messageChanged.connect(self._on_status_message)

        self._trim_progress = QProgressBar(self)
        self._trim_progress.setObjectName("busyProgress")
        self._trim_progress.setRange(0, 0)
        self._trim_progress.setMaximumWidth(130)
        self._trim_progress.setVisible(False)
        self.statusBar().addPermanentWidget(self._trim_progress)
        self.statusBar().showMessage(
            "Choose a capture engine in Settings, then click Start Capture."
        )
        self._update_hotkey_badge()
        self._update_clip_buttons()
        self._update_category_buttons()

    # -------------------------------------------------------- refined UI
    def _update_hotkey_badge(self) -> None:
        if not hasattr(self, "_hotkey_badge"):
            return
        hotkey = str(self.cfg.get("hotkey") or "Ctrl+Shift+S")
        self._hotkey_badge.setText(f"⌨  {hotkey}")
        self._hotkey_badge.setToolTip(
            f"Press {hotkey} while Clippiz is running to save a clip"
        )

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
            for word in ("saved", "copied", "trimmed", "merged", "started", "reloaded", "deleted")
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
        width = min(max(self._toast.width(), 180), max(200, area.width() - 48))
        self._toast.setFixedWidth(width)
        self._toast.adjustSize()
        self._toast.move(
            max(24, area.right() - self._toast.width() - 26),
            max(18, area.bottom() - self._toast.height() - 58),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._position_toast()

    def _rebuild_category_chips(self) -> None:
        if not hasattr(self, "_chip_layout"):
            return
        while self._chip_layout.count():
            item = self._chip_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._chip_buttons = []
        counts = {
            config.GALLERY_FILTER_ALL: len(self._all_clips),
            config.GALLERY_FILTER_FAVORITES: sum(
                1 for clip in self._all_clips if self._is_favorite(clip)
            ),
            "": sum(1 for clip in self._all_clips if not clip.category),
        }
        category_names = library.list_categories(self.clips_dir)
        for name in category_names:
            counts[name] = sum(
                1 for clip in self._all_clips if clip.category == name
            )
        for index in range(self._category_combo.count()):
            data = self._category_combo.itemData(index)
            key = str(data) if isinstance(data, str) else config.GALLERY_FILTER_ALL
            text = self._category_combo.itemText(index)
            # Strip glyph prefix from labels like "● Funny"; chips show icons.
            if key not in (
                config.GALLERY_FILTER_ALL,
                config.GALLERY_FILTER_FAVORITES,
                "",
            ):
                glyph = ""
                for candidate in library.category_icons():
                    if text.startswith(library.category_icon_glyph(candidate[0])):
                        glyph = library.category_icon_glyph(candidate[0])
                        break
                if glyph and text.startswith(glyph):
                    text = text[len(glyph):].strip()
            count = counts.get(key, 0)
            chip = QPushButton(f"{text}  {count}", self._chip_widget)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setChecked(key == (self._gallery_filter or config.GALLERY_FILTER_ALL))
            chip.setIcon(self._category_combo.itemIcon(index))
            chip.setIconSize(QSize(16, 16))
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(
                lambda _checked=False, value=key: self._on_category_chip_clicked(value)
            )
            self._chip_layout.addWidget(chip)
            self._chip_buttons.append(chip)
        self._chip_layout.addStretch(1)

    def _sync_category_chips(self) -> None:
        if not hasattr(self, "_chip_buttons"):
            return
        selected = self._gallery_filter or config.GALLERY_FILTER_ALL
        index = 0
        for button in self._chip_buttons:
            # Button order mirrors combo item order.
            data = self._category_combo.itemData(index) if index < self._category_combo.count() else None
            key = str(data) if isinstance(data, str) else config.GALLERY_FILTER_ALL
            button.setChecked(key == selected)
            index += 1

    def _on_category_chip_clicked(self, value: str) -> None:
        combo_index = self._combo_index_for_data(value)
        if combo_index >= 0:
            if self._category_combo.currentIndex() == combo_index:
                self._sync_category_chips()
            else:
                self._category_combo.setCurrentIndex(combo_index)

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
            self._brand_logo_label.setPixmap(theme.brand_pixmap(42))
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

    def _populate_categories(self) -> None:
        desired = self._gallery_filter or config.GALLERY_FILTER_ALL
        self._category_combo.blockSignals(True)
        self._category_combo.clear()
        self._category_combo.addItem(
            "All clips", config.GALLERY_FILTER_ALL
        )
        self._category_combo.addItem(
            theme.category_swatch_icon("gray", "folder"),
            "Uncategorized",
            "",
        )
        self._category_combo.addItem(
            theme.category_swatch_icon("orange", "star"),
            "★ Favorites",
            config.GALLERY_FILTER_FAVORITES,
        )
        for name in library.list_categories(self.clips_dir):
            color_key, icon_key = library.category_style(
                self._category_meta, name
            )
            glyph = library.category_icon_glyph(icon_key)
            self._category_combo.addItem(
                theme.category_swatch_icon(color_key, icon_key),
                f"{glyph} {name}",
                name,
            )
        index = self._combo_index_for_data(desired)
        if index < 0:
            desired = config.GALLERY_FILTER_ALL
            self._gallery_filter = desired
            index = self._combo_index_for_data(desired)
        self._category_combo.setCurrentIndex(index if index >= 0 else 0)
        self._category_combo.blockSignals(False)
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
            config.GALLERY_FILTER_FAVORITES,
            "",
        )
        self._rename_cat_btn.setEnabled(specific)
        self._delete_cat_btn.setEnabled(specific)
        self._style_cat_btn.setEnabled(specific)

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
        self._batch_copy_btn.setEnabled(
            selected_count > 0
            and self._copy_job is None
            and not self._merging
        )
        self._batch_merge_btn.setEnabled(
            selected_count >= 2
            and not self._merging
            and self._copy_job is None
            and not self._saving
            and not self._trimming_paths
        )
        self._batch_move_btn.setEnabled(selected_count > 0)
        self._batch_delete_btn.setEnabled(selected_count > 0)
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

    def _refresh_clips(self, force: bool = False) -> None:
        self._ensure_clips_dir()
        self._category_meta = library.load_category_meta(self.category_meta_path)
        all_clips = library.scan_clips(self.clips_dir, library.ALL_CATEGORIES)
        category_names = library.list_categories(self.clips_dir)

        existing_keys = {
            favorites.clip_key(clip.path, self.clips_dir) for clip in all_clips
        }
        existing_keys.discard("")
        pruned_favorites = self._favorites & existing_keys
        if pruned_favorites != self._favorites:
            self._favorites = pruned_favorites
            favorites.save_favorites(self._favorites, self.favorites_path)

        filter_value = self._gallery_filter or config.GALLERY_FILTER_ALL
        if (
            filter_value
            not in (
                config.GALLERY_FILTER_ALL,
                config.GALLERY_FILTER_FAVORITES,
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
                        tuple(
                            sorted(
                                (self._category_meta.get(name) or {}).items()
                            )
                        ),
                    )
                    for name in category_names
                )
            ),
            tuple(
                (
                    str(clip.path),
                    clip.mtime,
                    clip.size,
                    clip.category,
                )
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
        current_path = None
        current_item = self._clip_list.currentItem()
        if current_item is not None:
            current_path = str(current_item.data(Qt.ItemDataRole.UserRole))

        if filter_value == config.GALLERY_FILTER_ALL:
            base_clips = list(all_clips)
        elif filter_value == "":
            base_clips = [clip for clip in all_clips if not clip.category]
        elif filter_value == config.GALLERY_FILTER_FAVORITES:
            base_clips = [
                clip for clip in all_clips if self._is_favorite(clip)
            ]
        else:
            base_clips = [
                clip for clip in all_clips if clip.category == filter_value
            ]
        clips = library.filter_sort_clips(base_clips, query, sort_mode)

        self._all_clips = all_clips
        self._clips = clips
        self._clips_by_path = {str(clip.path): clip for clip in clips}
        self._rebuild_category_chips()
        self._items_by_path = {}
        self._clip_list.blockSignals(True)
        self._clip_list.clear()
        restored_current = None
        for clip in clips:
            label = clip.name
            favorite = self._is_favorite(clip)
            if favorite:
                label = f"★ {label}"
            glyph = ""
            accent = "#3b82f6"
            if clip.category:
                color_key, icon_key = library.category_style(
                    self._category_meta, clip.category
                )
                glyph = library.category_icon_glyph(icon_key)
                accent = theme.category_accent(color_key)
                label = f"[{glyph} {clip.category}] {label}"
            duration_text = library.format_duration(clip.duration)
            meta_text = (
                f"{duration_text}  ·  {library.format_size(clip.size)}  ·  "
                f"{library.format_date(clip.mtime)}"
            )
            label += "\n" + meta_text
            item = QListWidgetItem(label)
            path_key = str(clip.path)
            item.setData(Qt.ItemDataRole.UserRole, path_key)
            item.setData(theme.ROLE_CATEGORY, clip.category or "")
            item.setData(theme.ROLE_GLYPH, glyph)
            item.setData(theme.ROLE_ACCENT, accent)
            item.setData(theme.ROLE_FAVORITE, favorite)
            item.setData(theme.ROLE_DURATION, duration_text)
            item.setData(theme.ROLE_FILENAME, clip.name)
            item.setData(theme.ROLE_META, meta_text)
            item.setToolTip(path_key)
            cached = self._thumb_icons.get(path_key)
            if cached is not None:
                item.setIcon(cached)
            else:
                self._schedule_thumbnail(clip)
            self._clip_list.addItem(item)
            self._items_by_path[path_key] = item
            if path_key in selected_paths:
                item.setSelected(True)
            if current_path == path_key:
                restored_current = item
        if restored_current is not None:
            self._clip_list.setCurrentItem(restored_current)
        self._clip_list.blockSignals(False)
        self._update_storage_warning()
        self._update_clip_buttons()
        total = len(all_clips)
        self._count_pill.setText(
            f"{total} clip{'s' if total != 1 else ''}"
        )
        if not clips:
            if query:
                self._clip_list.set_empty_state(
                    "No clips match your search",
                    "Try a different search term, category, or clear the filter.",
                )
            elif filter_value not in (
                config.GALLERY_FILTER_ALL,
                "",
            ):
                self._clip_list.set_empty_state(
                    "No clips in this view",
                    "Choose another category or save a new clip to get started.",
                )
            else:
                self._clip_list.set_empty_state(
                    "No clips yet",
                    "Press Save Clip or use your hotkey to capture your first replay.",
                )
        else:
            self._clip_list.set_empty_state(
                "No clips yet",
                "Press Save Clip or use your hotkey to capture your first replay.",
            )
        if hasattr(self, "_library_subtitle"):
            if query or filter_value not in (
                config.GALLERY_FILTER_ALL,
                "",
            ):
                self._library_subtitle.setText(
                    f"Showing {len(clips)} of {total} clip"
                    f"{'s' if total != 1 else ''} · saved in {self.clips_dir}"
                )
            else:
                self._library_subtitle.setText(
                    f"{total} clip{'s' if total != 1 else ''} saved in {self.clips_dir}"
                )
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
        loader.signals.ready.connect(self._on_thumbnail_ready)
        self._thumb_loaders.append(loader)
        self._pool.start(loader)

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
        state = str(status.get("state") or "disconnected")
        message = str(status.get("message") or "")
        self._capture_state = state
        colors = {
            "running": "#55d68a",
            "connected": "#e0b050",
            "error": "#e06c75",
            "disconnected": "#8b98a8",
        }
        source = self._capture_source_description()
        running_label = (
            f"● Capturing — {source}"
            if str(self._effective_cfg().get("capture_mode") or "").lower()
            == "window"
            else "● Capturing — Replay Buffer active"
        )
        labels = {
            "running": running_label,
            "connected": "● Capture ready — Replay Buffer stopped",
            "error": "● Capture error",
            "disconnected": "○ Capture stopped",
        }
        color = colors.get(state, colors["disconnected"])
        self._status_label.setStyleSheet(f"color: {color}; font-weight: 700;")
        self._status_label.setText(labels.get(state, labels["disconnected"]))
        tooltip = message
        if state in ("running", "connected"):
            tooltip = f"{message}\nCapture source: {source}".strip()
        if isinstance(self._active_profile, dict):
            profile_name = str(self._active_profile.get("name") or "")
            if profile_name:
                tooltip = f"{tooltip}\nApp profile: {profile_name}".strip()
        self._status_label.setToolTip(tooltip)
        if hasattr(self, "_status_dot"):
            theme.set_dynamic_property(
                self._status_dot, "state", state if state in colors else "disconnected"
            )
        if hasattr(self, "_status_message_label"):
            if state == "running":
                detail = message or "Replay buffer is rolling and ready to save."
            elif state == "connected":
                detail = message or "Capture is ready; start the replay buffer to record."
            elif state == "error":
                detail = message or "Capture reported an error."
            else:
                detail = message or "Start capture to keep a rolling replay buffer."
            self._status_message_label.setText(detail)
            self._status_message_label.setToolTip(tooltip)
        if state == "running":
            self._capture_btn.setText("Stop Capture")
            self._capture_btn.setToolTip("Stop the replay buffer capture")
        else:
            self._capture_btn.setText("Start Capture")
            self._capture_btn.setToolTip("Start the replay buffer capture")
        if hasattr(self, "_capture_btn"):
            theme.set_dynamic_property(
                self._capture_btn, "running", state == "running"
            )
        self._update_hotkey_badge()
        if self._tray_capture_action is not None:
            self._tray_capture_action.setText(
                "Stop Capture" if state == "running" else "Start Capture"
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
            tooltip = message
            if profile is not None:
                profile_name = str(profile.get("name") or "")
                if profile_name:
                    tooltip = f"{message}\nApp profile: {profile_name}".strip()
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
        if self._tray is not None:
            self._tray.showMessage(
                theme.active_app_name(),
                message,
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
        return saved_path

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._save_btn.setEnabled(not busy and not self._saving)
        self._capture_btn.setEnabled(not busy and not self._saving)
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
        else:
            QApplication.restoreOverrideCursor()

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
        self._save_btn.setEnabled(False)
        self._capture_btn.setEnabled(False)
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
        self._save_btn.setEnabled(not self._busy)
        self._capture_btn.setEnabled(not self._busy)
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

    def _reload_from_disk(self, *, show_errors: bool = False) -> dict:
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
        self._gallery_filter = str(
            latest.get("gallery_filter") or config.GALLERY_FILTER_ALL
        )
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        self._search_edit.blockSignals(True)
        self._search_edit.setText(self._gallery_search)
        self._search_edit.blockSignals(False)
        sort_index = self._sort_combo.findData(self._gallery_sort)
        self._sort_combo.blockSignals(True)
        self._sort_combo.setCurrentIndex(sort_index if sort_index >= 0 else 0)
        self._sort_combo.blockSignals(False)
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
        try:
            winutil.apply_start_with_windows(
                bool(latest.get("start_with_windows", False))
            )
        except OSError as exc:
            startup_error = str(exc)
        self._setup_hotkey()
        self._update_hotkey_badge()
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
        if self._capture_state == "running":
            self._stop_capture_request(show_errors=True)
        else:
            self._start_capture_request(show_errors=True)

    def _on_refresh_clicked(self) -> None:
        self._ensure_clips_dir()
        self._populate_categories()
        self._refresh_clips(force=True)
        self._poll_status()

    def _on_clip_context_menu(self, pos) -> None:
        item = self._clip_list.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            self._clip_list.clearSelection()
            item.setSelected(True)
        self._clip_list.setCurrentItem(item)
        clip = self._selected_clip()
        if clip is None:
            return
        menu = QMenu(self)
        play_action = menu.addAction("Play")
        play_action.triggered.connect(lambda: self._play_clip(clip))
        trim_action = menu.addAction("Trim clip…")
        trim_action.setEnabled(str(clip.path) not in self._trimming_paths)
        trim_action.triggered.connect(lambda: self._prompt_trim_clip(clip))
        copy_action = menu.addAction("Copy clip to clipboard")
        copy_action.setEnabled(self._copy_job is None)
        copy_action.triggered.connect(self._on_copy_clip)
        selected_clips = self._selected_clips()
        if len(selected_clips) > 1:
            copy_selected_action = menu.addAction("Copy selected clips")
            copy_selected_action.setEnabled(self._copy_job is None)
            copy_selected_action.triggered.connect(
                self._on_copy_selected_clips
            )
        if len(selected_clips) >= 2:
            merge_selected_action = menu.addAction("Merge selected clips")
            merge_selected_action.setEnabled(
                not self._merging and self._copy_job is None
            )
            merge_selected_action.triggered.connect(
                self._on_merge_selected_clips
            )
        menu.addSeparator()
        folder_action = menu.addAction("Open in folder")
        folder_action.triggered.connect(lambda: self._open_clip_location(clip))
        copy_path_action = menu.addAction("Copy path")
        copy_path_action.triggered.connect(lambda: self._copy_clip_path(clip))
        rename_action = menu.addAction("Rename…")
        rename_action.triggered.connect(lambda: self._prompt_rename_clip(clip))
        favorite_action = menu.addAction(
            "Remove from favorites"
            if self._is_favorite(clip)
            else "Add to favorites"
        )
        favorite_action.triggered.connect(lambda: self._toggle_favorite(clip))
        menu.addSeparator()
        move_action = menu.addAction("Move to category…")
        move_action.triggered.connect(self._move_selected_clip)
        delete_action = menu.addAction("Delete clip")
        delete_action.triggered.connect(self._delete_selected_clip)
        menu.exec(self._clip_list.viewport().mapToGlobal(pos))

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
        player = PlayerWindow(
            clip.path,
            self,
            config_path=self.cfg_path,
            positions_path=self.player_positions_path,
        )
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
            message = f"Removed from favorites: {clip.name}"
        else:
            self._favorites.add(key)
            message = f"Added to favorites: {clip.name}"
        favorites.save_favorites(self._favorites, self.favorites_path)
        self._refresh_clips(force=True)
        self.statusBar().showMessage(message, 4000)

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
        self.statusBar().showMessage(f"Copied path: {clip.path}", 4000)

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
        new_name, ok = QInputDialog.getText(
            self,
            "Rename clip",
            f"New name for {clip.name}:",
            text=clip.name,
        )
        if not ok:
            return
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
            self._thumb_icons.pop(str(old_path), None)
            self._thumb_pending.discard(str(old_path))
        return new_path

    def _choose_move_target(
        self,
        current_category: str | None,
        *,
        title: str,
        prompt: str,
    ) -> tuple[bool, str | None]:
        categories = library.list_categories(self.clips_dir)
        options = ["Uncategorized", *categories, "New category…"]
        current_index = 0
        if current_category and current_category in categories:
            current_index = categories.index(current_category) + 1
        choice, ok = QInputDialog.getItem(
            self, title, prompt, options, current_index, False
        )
        if not ok:
            return False, None
        if choice == "New category…":
            name, ok = QInputDialog.getText(
                self, "New category", "Category name:"
            )
            if not ok:
                return False, None
            try:
                return True, library.create_category(name, self.clips_dir)
            except (ValueError, FileExistsError, OSError) as exc:
                QMessageBox.warning(self, "New category failed", str(exc))
                return False, None
        if choice == "Uncategorized":
            return True, None
        return True, choice

    def _move_selected_clip(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        ok, target = self._choose_move_target(
            clip.category,
            title="Move clip",
            prompt=f"Move {clip.name} to:",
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
        self.statusBar().showMessage(
            f"Moved clip to {new_path.parent.name or 'Uncategorized'}", 4000
        )

    def _move_selected_clips(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self.statusBar().showMessage("Select one or more clips first.", 3000)
            return
        ok, target = self._choose_move_target(
            None,
            title="Move selected clips",
            prompt=(
                f"Move {len(clips)} clip"
                f"{'s' if len(clips) != 1 else ''} to:"
            ),
        )
        if not ok:
            return
        moved = 0
        failed = 0
        for clip in clips:
            try:
                new_path = self._move_clip_to(clip, target)
                if new_path != Path(clip.path):
                    moved += 1
            except (ValueError, FileExistsError, FileNotFoundError, OSError):
                failed += 1
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)
        destination = target or "Uncategorized"
        message = f"Moved {moved} clip{'s' if moved != 1 else ''} to {destination}"
        if failed:
            message += f" ({failed} failed)"
        self.statusBar().showMessage(message, 5000)

    def _delete_clip_ui(self, clip: library.Clip) -> None:
        key = favorites.clip_key(clip.path, self.clips_dir)
        library.invalidate_clip_cache(clip.path, self.thumbs_dir)
        library.delete_clip(clip.path, self.clips_dir)
        if key and key in self._favorites:
            self._favorites.discard(key)
            favorites.save_favorites(self._favorites, self.favorites_path)
        self._thumb_icons.pop(str(clip.path), None)
        self._thumb_pending.discard(str(clip.path))

    def _delete_selected_clip(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete clip",
            f"Delete {clip.name}? This cannot be undone.",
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
        self.statusBar().showMessage(f"Deleted {clip.name}", 4000)

    def _delete_selected_clips(self) -> None:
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
            f"Delete {count} clip{'s' if count != 1 else ''}? "
            f"{names} will be permanently deleted. This cannot be undone.",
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
        message = f"Deleted {deleted} clip{'s' if deleted != 1 else ''}"
        if failed:
            message += f" ({failed} failed)"
        self.statusBar().showMessage(message, 5000)

    def _on_new_category(self) -> None:
        name, ok = QInputDialog.getText(self, "New category", "Category name:")
        if not ok:
            return
        try:
            self._ensure_clips_dir()
            library.create_category(name, self.clips_dir)
        except (ValueError, FileExistsError, OSError) as exc:
            QMessageBox.warning(self, "New category failed", str(exc))
            return
        self._populate_categories()
        self._refresh_clips(force=True)

    def _on_rename_category(self) -> None:
        old = self._gallery_filter
        if not isinstance(old, str) or old in (
            "",
            config.GALLERY_FILTER_ALL,
            config.GALLERY_FILTER_FAVORITES,
        ):
            return
        new_name, ok = QInputDialog.getText(
            self, "Rename category", "New category name:", text=old
        )
        if not ok:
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
        self._category_meta = library.load_category_meta(self.category_meta_path)
        if self._gallery_filter == old:
            self._gallery_filter = new
            self._persist_gallery_state()
        self._last_clip_signature = None
        self._populate_categories()
        self._refresh_clips(force=True)

    def _on_delete_category(self) -> None:
        name = self._gallery_filter
        if not isinstance(name, str) or name in (
            "",
            config.GALLERY_FILTER_ALL,
            config.GALLERY_FILTER_FAVORITES,
        ):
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

    def _on_style_category(self) -> None:
        name = self._gallery_filter
        if not isinstance(name, str) or name in (
            "",
            config.GALLERY_FILTER_ALL,
            config.GALLERY_FILTER_FAVORITES,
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

    def _on_settings(self) -> None:
        if self._saving:
            self.statusBar().showMessage(
                "Wait for the clip save to finish before changing settings.",
                5000,
            )
            return
        latest = config.load_config(self.cfg_path)
        old_engine = str(latest.get("capture_engine") or "builtin")
        self.cfg = latest
        dialog = SettingsDialog(self.cfg, self)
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
        self._gallery_filter = str(
            self.cfg.get("gallery_filter") or config.GALLERY_FILTER_ALL
        )
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        self._search_edit.blockSignals(True)
        self._search_edit.setText(self._gallery_search)
        self._search_edit.blockSignals(False)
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
    def _setup_hotkey(self) -> None:
        self._teardown_hotkey()
        if sys.platform != "win32":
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
        self._pool.clear()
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
