"""Main gallery window for the Windows Clippiz app."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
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

from .. import config, library, paths, share, sounds, winutil
from ..backend import create_controller
from ..obs import ObsError
from . import theme
from .hotkey_filter import WinHotkeyFilter
from .player import PlayerWindow
from .settings_dialog import SettingsDialog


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
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.signals = _ClipCopySignals()

    def run(self) -> None:
        try:
            prepared = share.prepare_mp4_for_paste(self.path)
        except (share.ShareError, OSError, ValueError) as exc:
            self.signals.finished.emit(None, str(exc))
        else:
            self.signals.finished.emit(prepared, "")


class MainWindow(QMainWindow):
    HOTKEY_ID = 0x434C

    def __init__(
        self,
        *,
        config_path: Path | None = None,
        controller=None,
        start_timers: bool = True,
    ) -> None:
        super().__init__()
        self.cfg_path = Path(config_path) if config_path is not None else paths.config_file()
        self.cfg = config.load_config(self.cfg_path)
        self.controller = controller if controller is not None else create_controller(self.cfg)
        self.clips_dir = config.resolved_clips_dir(self.cfg)
        self.thumbs_dir = paths.thumbs_dir()
        self._ensure_clips_dir()

        self._busy = False
        self._capture_state = "disconnected"
        self._last_saved_counter = int(self.controller.status().get("saved_counter") or 0)
        self._clips: list[library.Clip] = []
        self._clips_by_path: dict[str, library.Clip] = {}
        self._items_by_path: dict[str, QListWidgetItem] = {}
        self._thumb_icons: dict[str, QIcon] = {}
        self._thumb_pending: set[str] = set()
        self._thumb_loaders: list[_ThumbnailLoader] = []
        self._copy_job: _ClipCopyJob | None = None
        self._quit_after_copy = False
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
        self._hotkey_filter = None
        self._hotkey_registered = False
        self._hotkey_hwnd = 0
        self._really_quit = False
        self._status_timer: QTimer | None = None
        self._clip_timer: QTimer | None = None

        self.setWindowTitle("Clippiz")
        self.setWindowIcon(theme.app_icon())
        self.resize(1120, 760)
        self.setMinimumSize(860, 580)
        self._build_ui()
        self._populate_categories()
        self._refresh_clips(force=True)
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
        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        logo = QLabel(self)
        logo.setPixmap(theme.logo_pixmap(36))
        header.addWidget(logo)
        title = QLabel("Clippiz", self)
        title.setObjectName("title")
        header.addWidget(title)
        header.addSpacing(10)
        self._status_label = QLabel("○ Capture stopped", self)
        self._status_label.setObjectName("status")
        header.addWidget(self._status_label)
        header.addStretch(1)

        self._save_btn = QPushButton("Save Clip", self)
        self._save_btn.setObjectName("primary")
        self._save_btn.clicked.connect(self._on_save_clip)
        header.addWidget(self._save_btn)

        self._capture_btn = QPushButton("Start Capture", self)
        self._capture_btn.clicked.connect(self._on_toggle_capture)
        header.addWidget(self._capture_btn)

        settings_btn = QPushButton("Settings", self)
        settings_btn.clicked.connect(self._on_settings)
        header.addWidget(settings_btn)

        refresh_btn = QPushButton("Refresh", self)
        refresh_btn.clicked.connect(self._on_refresh_clicked)
        header.addWidget(refresh_btn)
        layout.addLayout(header)

        filters = QHBoxLayout()
        filters.addWidget(QLabel("Show:", self))
        self._category_combo = QComboBox(self)
        self._category_combo.setMinimumWidth(180)
        self._category_combo.currentIndexChanged.connect(self._on_category_changed)
        filters.addWidget(self._category_combo)
        filters.addStretch(1)
        self._new_cat_btn = QPushButton("New category", self)
        self._new_cat_btn.clicked.connect(self._on_new_category)
        filters.addWidget(self._new_cat_btn)
        self._rename_cat_btn = QPushButton("Rename category", self)
        self._rename_cat_btn.clicked.connect(self._on_rename_category)
        filters.addWidget(self._rename_cat_btn)
        self._delete_cat_btn = QPushButton("Delete category", self)
        self._delete_cat_btn.clicked.connect(self._on_delete_category)
        filters.addWidget(self._delete_cat_btn)
        layout.addLayout(filters)

        self._clip_list = QListWidget(self)
        self._clip_list.setViewMode(QListView.ViewMode.IconMode)
        self._clip_list.setIconSize(QSize(256, 144))
        self._clip_list.setGridSize(QSize(286, 206))
        self._clip_list.setResizeMode(QListView.ResizeMode.Adjust)
        self._clip_list.setMovement(QListView.Movement.Static)
        self._clip_list.setWordWrap(True)
        self._clip_list.setSpacing(6)
        self._clip_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._clip_list.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self._clip_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._clip_list.customContextMenuRequested.connect(self._on_clip_context_menu)
        self._clip_list.itemSelectionChanged.connect(self._update_clip_buttons)
        self._clip_list.itemDoubleClicked.connect(lambda _item: self._play_selected())
        layout.addWidget(self._clip_list, 1)

        actions = QHBoxLayout()
        self._play_btn = QPushButton("Play", self)
        self._play_btn.clicked.connect(self._play_selected)
        actions.addWidget(self._play_btn)
        self._copy_btn = QPushButton("Copy clip", self)
        self._copy_btn.setToolTip(
            "Copy the selected clip to the clipboard so you can paste it into "
            "Discord, Slack, Explorer, or another app"
        )
        self._copy_btn.clicked.connect(self._on_copy_clip)
        actions.addWidget(self._copy_btn)
        self._move_btn = QPushButton("Move to category…", self)
        self._move_btn.clicked.connect(self._move_selected_clip)
        actions.addWidget(self._move_btn)
        self._delete_btn = QPushButton("Delete clip", self)
        self._delete_btn.clicked.connect(self._delete_selected_clip)
        actions.addWidget(self._delete_btn)
        actions.addStretch(1)
        open_btn = QPushButton("Open clips folder", self)
        open_btn.clicked.connect(self._open_clips_folder)
        actions.addWidget(open_btn)
        layout.addLayout(actions)

        self.setCentralWidget(central)
        self.statusBar().showMessage(
            "Choose a capture engine in Settings, then click Start Capture."
        )
        self._update_clip_buttons()
        self._update_category_buttons()

    # ------------------------------------------------------------- helpers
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
        current = (
            self._category_combo.currentData()
            if self._category_combo.count()
            else None
        )
        self._category_combo.blockSignals(True)
        self._category_combo.clear()
        self._category_combo.addItem("All clips", None)
        self._category_combo.addItem("Uncategorized", "")
        for name in library.list_categories(self.clips_dir):
            self._category_combo.addItem(name, name)
        index = self._combo_index_for_data(current)
        self._category_combo.setCurrentIndex(index if index >= 0 else 0)
        self._category_combo.blockSignals(False)
        self._update_category_buttons()

    def _selected_category(self):
        if not self._category_combo.count():
            return None
        return self._category_combo.currentData()

    def _update_category_buttons(self) -> None:
        selected = self._selected_category()
        specific = isinstance(selected, str) and selected != ""
        self._rename_cat_btn.setEnabled(specific)
        self._delete_cat_btn.setEnabled(specific)

    def _update_clip_buttons(self) -> None:
        has_clip = self._clip_list.currentItem() is not None
        self._play_btn.setEnabled(has_clip)
        self._copy_btn.setEnabled(has_clip and self._copy_job is None)
        self._move_btn.setEnabled(has_clip)
        self._delete_btn.setEnabled(has_clip)

    def _on_category_changed(self, _index: int = 0) -> None:
        self._update_category_buttons()
        self._refresh_clips(force=True)

    def _selected_clip(self) -> library.Clip | None:
        item = self._clip_list.currentItem()
        if item is None:
            return None
        return self._clips_by_path.get(str(item.data(Qt.ItemDataRole.UserRole)))

    def _refresh_clips(self, force: bool = False) -> None:
        category = self._selected_category()
        signature = library.clips_signature(self.clips_dir, category)
        if not force and signature == self._last_clip_signature:
            return
        self._last_clip_signature = signature
        selected_path = None
        current_item = self._clip_list.currentItem()
        if current_item is not None:
            selected_path = str(current_item.data(Qt.ItemDataRole.UserRole))

        clips = library.scan_clips(self.clips_dir, category)
        self._clips = clips
        self._clips_by_path = {str(clip.path): clip for clip in clips}
        self._items_by_path = {}
        self._clip_list.blockSignals(True)
        self._clip_list.clear()
        selected_item = None
        for clip in clips:
            label = clip.name
            if clip.category:
                label = f"[{clip.category}] {label}"
            label += (
                f"\n{library.format_duration(clip.duration)}  ·  "
                f"{library.format_size(clip.size)}  ·  "
                f"{library.format_date(clip.mtime)}"
            )
            item = QListWidgetItem(label)
            path_key = str(clip.path)
            item.setData(Qt.ItemDataRole.UserRole, path_key)
            item.setToolTip(path_key)
            cached = self._thumb_icons.get(path_key)
            if cached is not None:
                item.setIcon(cached)
            else:
                self._schedule_thumbnail(clip)
            self._clip_list.addItem(item)
            self._items_by_path[path_key] = item
            if selected_path == path_key:
                selected_item = item
        if selected_item is not None:
            self._clip_list.setCurrentItem(selected_item)
        self._clip_list.blockSignals(False)
        self._update_clip_buttons()
        self.statusBar().showMessage(
            f"{len(clips)} clip{'s' if len(clips) != 1 else ''} in {self.clips_dir}",
            2500,
        )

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
        labels = {
            "running": "● Capturing — Replay Buffer active",
            "connected": "● Capture ready — Replay Buffer stopped",
            "error": "● Capture error",
            "disconnected": "○ Capture stopped",
        }
        color = colors.get(state, colors["disconnected"])
        self._status_label.setStyleSheet(f"color: {color}; font-weight: 600;")
        self._status_label.setText(labels.get(state, labels["disconnected"]))
        self._status_label.setToolTip(message)
        if state == "running":
            self._capture_btn.setText("Stop Capture")
        else:
            self._capture_btn.setText("Start Capture")
        if self._tray_capture_action is not None:
            self._tray_capture_action.setText(
                "Stop Capture" if state == "running" else "Start Capture"
            )

    def _poll_status(self) -> None:
        self._foreground.poll()
        if self._busy:
            return
        try:
            status = self.controller.refresh(self.cfg, allow_launch=False)
        except Exception as exc:  # defensive: never let polling kill the UI
            status = {
                "state": "disconnected",
                "message": str(exc),
                "saved_counter": self._last_saved_counter,
                "last_saved_path": "",
            }
        self._apply_status(status)
        self._consume_saved_events()

    def _consume_saved_events(self) -> str:
        status = self.controller.status()
        counter = int(status.get("saved_counter") or 0)
        if counter > self._last_saved_counter:
            self._last_saved_counter = counter
            return self._handle_saved_event(str(status.get("last_saved_path") or ""))
        return ""

    def _organize_saved_clip(self, saved_path: str) -> str:
        if not saved_path or not bool(self.cfg.get("auto_categorize", True)):
            return saved_path
        game = self._foreground.last
        if game is None:
            return saved_path
        try:
            path = library.organize_saved_clip(
                Path(saved_path),
                self.clips_dir,
                game.process_name,
                game.title,
                enabled=True,
            )
            return str(path)
        except Exception:
            return saved_path

    def _handle_saved_event(self, saved_path: str) -> str:
        sounds.play_save_sound(
            str(self.cfg.get("save_sound") or "chime"),
            str(self.cfg.get("save_sound_file") or ""),
        )
        saved_path = self._organize_saved_clip(saved_path)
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
                "Clippiz",
                message,
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
        return saved_path

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._save_btn.setEnabled(not busy)
        self._capture_btn.setEnabled(not busy)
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
        self._save_clip(show_errors=True)

    def _save_clip(self, *, show_errors: bool = True) -> tuple[str, str]:
        if self._busy:
            message = "Clippiz is busy; try again in a moment."
            if show_errors:
                self.statusBar().showMessage(message, 5000)
            return "", message
        self._foreground.poll()
        self._set_busy(True)
        try:
            saved_path = ""
            try:
                saved_path = self.controller.save(self.cfg)
            except ObsError as exc:
                if show_errors:
                    self._show_capture_error("Save clip failed", exc)
                else:
                    self._apply_status(self.controller.status())
                    self.statusBar().showMessage(str(exc), 6000)
                return "", str(exc)
            self._apply_status(self.controller.status())
            organized = self._consume_saved_events()
            final_path = str(organized or saved_path or "")
            if not final_path and not self.controller.status().get("last_saved_path"):
                message = "Save requested; the clip will appear shortly."
                self.statusBar().showMessage(message, 5000)
            return final_path, ""
        finally:
            self._set_busy(False)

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
        if command == "save":
            saved_path, error = self._save_clip(show_errors=False)
            if error:
                return {"ok": False, "error": error}
            return {"ok": True, "path": saved_path}
        return {"ok": False, "error": f"Unknown request: {command}"}

    def _on_toggle_capture(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        try:
            try:
                if self._capture_state == "running":
                    status = self.controller.stop(self.cfg)
                    self.statusBar().showMessage("Capture stopped.", 4000)
                else:
                    status = self.controller.start(self.cfg)
                    self.statusBar().showMessage(
                        "Capture started — replay buffer active.", 4000
                    )
                self._apply_status(status)
            except ObsError as exc:
                self._show_capture_error(
                    "Stop capture failed" if self._capture_state == "running" else "Start capture failed",
                    exc,
                )
        finally:
            self._set_busy(False)

    def _on_refresh_clicked(self) -> None:
        self._ensure_clips_dir()
        self._populate_categories()
        self._refresh_clips(force=True)
        self._poll_status()

    def _on_clip_context_menu(self, pos) -> None:
        item = self._clip_list.itemAt(pos)
        if item is None:
            return
        self._clip_list.setCurrentItem(item)
        menu = QMenu(self)
        play_action = menu.addAction("Play")
        play_action.triggered.connect(self._play_selected)
        copy_action = menu.addAction("Copy clip to clipboard")
        copy_action.setEnabled(self._copy_job is None)
        copy_action.triggered.connect(self._on_copy_clip)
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
        job = _ClipCopyJob(clip.path)
        job.signals.finished.connect(self._finish_copy_clip)
        self._copy_job = job
        self._update_clip_buttons()
        self.statusBar().showMessage(f"Preparing {clip.name} for the clipboard…", 5000)
        self._pool.start(job, 1)

    def _finish_copy_clip(self, prepared: Path | None, error: str) -> None:
        self._copy_job = None
        self._update_clip_buttons()
        quit_after = self._quit_after_copy
        self._quit_after_copy = False
        if prepared is None:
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
            share.copy_files_to_clipboard([prepared], hwnd=int(self.winId()))
        except share.ShareError as exc:
            if not quit_after:
                QMessageBox.warning(self, "Copy clip failed", str(exc))
            if quit_after:
                self._quit_app()
            return
        self.statusBar().showMessage(
            f"Copied clip to clipboard: {prepared.name}", 5000
        )
        if quit_after:
            self._quit_app()

    def _play_selected(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        player = PlayerWindow(clip.path, self)
        player.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._players.append(player)
        player.destroyed.connect(
            lambda _obj=None, window=player: self._players.remove(window)
            if window in self._players
            else None
        )
        player.show()

    def _move_selected_clip(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        categories = library.list_categories(self.clips_dir)
        options = ["Uncategorized", *categories, "New category…"]
        current_index = 0
        if clip.category and clip.category in categories:
            current_index = categories.index(clip.category) + 1
        choice, ok = QInputDialog.getItem(
            self,
            "Move clip",
            f"Move {clip.name} to:",
            options,
            current_index,
            False,
        )
        if not ok:
            return
        target = None
        try:
            if choice == "New category…":
                name, ok = QInputDialog.getText(self, "New category", "Category name:")
                if not ok:
                    return
                target = library.create_category(name, self.clips_dir)
            elif choice != "Uncategorized":
                target = choice
            new_path = library.move_clip(clip.path, target, self.clips_dir)
        except (ValueError, FileExistsError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Move clip failed", str(exc))
            return
        self._populate_categories()
        self._refresh_clips(force=True)
        self.statusBar().showMessage(f"Moved clip to {new_path.parent.name or 'Uncategorized'}", 4000)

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
            library.delete_clip(clip.path, self.clips_dir)
        except (ValueError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Delete clip failed", str(exc))
            return
        self._refresh_clips(force=True)
        self.statusBar().showMessage(f"Deleted {clip.name}", 4000)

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
        old = self._selected_category()
        if not isinstance(old, str) or not old:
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
        self._populate_categories()
        index = self._combo_index_for_data(new)
        if index >= 0:
            self._category_combo.setCurrentIndex(index)
        self._refresh_clips(force=True)

    def _on_delete_category(self) -> None:
        name = self._selected_category()
        if not isinstance(name, str) or not name:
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
        try:
            library.delete_category(name, self.clips_dir)
        except (ValueError, FileNotFoundError, OSError) as exc:
            QMessageBox.warning(self, "Delete category failed", str(exc))
            return
        self._populate_categories()
        self._refresh_clips(force=True)

    def _open_clips_folder(self) -> None:
        self._ensure_clips_dir()
        try:
            winutil.open_path(self.clips_dir)
        except OSError as exc:
            QMessageBox.warning(self, "Open clips folder failed", str(exc))

    def _on_settings(self) -> None:
        old_engine = str(self.cfg.get("capture_engine") or "builtin")
        dialog = SettingsDialog(self.cfg, self)
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        try:
            saved = config.save_config(dialog.result_config(), self.cfg_path)
        except OSError as exc:
            QMessageBox.warning(self, "Could not save settings", str(exc))
            return
        self.cfg = saved
        new_engine = str(self.cfg.get("capture_engine") or "builtin")
        new_clips_dir = config.resolved_clips_dir(self.cfg)
        if new_clips_dir != self.clips_dir:
            self.clips_dir = new_clips_dir
            self._ensure_clips_dir()
            self._last_clip_signature = None
        was_capturing = self._capture_state == "running"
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
            self.controller.configure(self.cfg)
        try:
            winutil.apply_start_with_windows(
                bool(self.cfg.get("start_with_windows", False))
            )
        except OSError as exc:
            QMessageBox.warning(
                self, "Could not update startup setting", str(exc)
            )
        self._setup_hotkey()
        self._populate_categories()
        self._refresh_clips(force=True)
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
        tray = QSystemTrayIcon(theme.app_icon(), self)
        tray.setToolTip("Clippiz — game clipping software")
        menu = QMenu(self)

        open_action = QAction("Open Clippiz", self)
        open_action.triggered.connect(self._show_window)
        menu.addAction(open_action)

        save_action = QAction("Save Clip", self)
        save_action.triggered.connect(self._on_save_clip)
        menu.addAction(save_action)

        capture_action = QAction("Start Capture", self)
        capture_action.triggered.connect(self._on_toggle_capture)
        menu.addAction(capture_action)
        menu.addSeparator()

        quit_action = QAction("Quit Clippiz", self)
        quit_action.triggered.connect(self._quit_app)
        menu.addAction(quit_action)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray
        self._tray_available = True
        self._tray_open_action = open_action
        self._tray_save_action = save_action
        self._tray_capture_action = capture_action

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
        self._really_quit = True
        self._teardown_hotkey()
        if self._tray is not None:
            self._tray.hide()
        self.controller.disconnect()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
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
