"""Built-in clip player for the Windows Clippiz app (Qt Multimedia).

The layout mirrors the Linux GTK player: flat header, stage with click-to-play,
collapsible clip details inspector, timeline and transport row, frame counter,
wheel-volume, configurable shortcuts, and persistent speed/loop/volume state.
"""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QEvent,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

from .. import config, library, paths, player_state, player_utils, winutil
from . import theme

PLAYBACK_SPEEDS = player_utils.PLAYBACK_SPEEDS
DEFAULT_PLAYBACK_SPEED = player_utils.DEFAULT_PLAYBACK_SPEED
FALLBACK_FPS = player_utils.FALLBACK_FPS
SKIP_SECONDS = 10.0
LONG_SKIP_SECONDS = 60.0


def format_clock(milliseconds: int) -> str:
    total = max(0, int(milliseconds) // 1000)
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


class _FrameSignals(QObject):
    finished = Signal(object, str)


class _FrameJob(QRunnable):
    def __init__(self, clip_path: Path, position: float) -> None:
        super().__init__()
        self.clip_path = Path(clip_path)
        self.position = float(position)
        self.signals = _FrameSignals()

    def run(self) -> None:
        try:
            result = library.extract_frame(self.clip_path, self.position)
        except Exception as exc:
            try:
                self.signals.finished.emit(None, str(exc) or type(exc).__name__)
            except RuntimeError:
                pass
        else:
            try:
                self.signals.finished.emit(result, "")
            except RuntimeError:
                pass


class SeekSlider(QSlider):
    """Click-anywhere, drag-to-scrub seek bar with hover time preview."""

    hovered = Signal(int)
    hoverEnded = Signal()

    def __init__(self, orientation=Qt.Orientation.Horizontal, parent=None) -> None:
        super().__init__(orientation, parent)
        self.setMouseTracking(True)

    def _value_at(self, x: float) -> int:
        if self.maximum() <= self.minimum():
            return self.minimum()
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )
        handle = style.subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderHandle,
            self,
        )
        span = max(1, groove.width() - handle.width())
        pos = int(x - (groove.x() + handle.width() / 2))
        return int(
            QStyle.sliderValueFromPosition(
                self.minimum(),
                self.maximum(),
                max(0, min(span, pos)),
                span,
                option.upsideDown,
            )
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.maximum() > self.minimum()
        ):
            event.accept()
            self.setSliderDown(True)
            value = self._value_at(event.position().x())
            self.setValue(value)
            self.sliderMoved.emit(value)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt API)
        value = self._value_at(event.position().x())
        if event.buttons() & Qt.MouseButton.LeftButton and self.isSliderDown():
            event.accept()
            self.setValue(value)
            self.sliderMoved.emit(value)
            return
        self.hovered.emit(value)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            event.accept()
            value = self._value_at(event.position().x())
            self.setValue(value)
            self.sliderMoved.emit(value)
            self.setSliderDown(False)
            self.sliderReleased.emit()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self.hoverEnded.emit()
        super().leaveEvent(event)


def _make_key_names() -> dict[int, str]:
    names = {
        int(Qt.Key.Key_Space): "Space",
        int(Qt.Key.Key_Left): "Left",
        int(Qt.Key.Key_Right): "Right",
        int(Qt.Key.Key_Up): "Up",
        int(Qt.Key.Key_Down): "Down",
        int(Qt.Key.Key_Home): "Home",
        int(Qt.Key.Key_End): "End",
        int(Qt.Key.Key_PageUp): "Page_Up",
        int(Qt.Key.Key_PageDown): "Page_Down",
        int(Qt.Key.Key_Escape): "Escape",
        int(Qt.Key.Key_Return): "Return",
        int(Qt.Key.Key_Enter): "Return",
        int(Qt.Key.Key_Backspace): "BackSpace",
        int(Qt.Key.Key_Tab): "Tab",
        int(Qt.Key.Key_Comma): "Comma",
        int(Qt.Key.Key_Period): "Period",
    }
    for letter in range(ord("A"), ord("Z") + 1):
        names[letter] = chr(letter)
    for digit in range(ord("0"), ord("9") + 1):
        names[digit] = chr(digit)
    for number in range(1, 13):
        names[int(getattr(Qt.Key, f"Key_F{number}"))] = f"F{number}"
    return names


_KEY_NAMES = _make_key_names()


class PlayerWindow(QDialog):
    def __init__(
        self,
        clip_path: Path,
        parent=None,
        *,
        config_path: Optional[Path] = None,
        positions_path: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self.clip_path = Path(clip_path)
        self._config_path = (
            Path(config_path) if config_path is not None else paths.config_file()
        )
        self._positions_path = (
            Path(positions_path)
            if positions_path is not None
            else paths.player_positions_file()
        )
        self._cfg = config.load_config(self._config_path)
        self._duration_ms = 0
        self._position_ms = 0
        self._media_error: Optional[str] = None
        self._media_info: dict = {}
        self._has_audio = True
        self._media_ready = False
        self._fps = FALLBACK_FPS
        self._volume = 100
        self._muted = False
        self._speed = DEFAULT_PLAYBACK_SPEED
        self._loop = False
        self._fullscreen = False
        self._closing = False
        self._playing = False
        self._windowed_size = (
            config.PLAYER_DEFAULT_WIDTH,
            config.PLAYER_DEFAULT_HEIGHT,
        )
        self._hotkeys_enabled = True
        self._hotkey_map: dict[str, str] = {}
        self._hotkey_labels: dict[str, str] = {}
        self._initial_playback_started = False
        self._resume_applied = False
        self._resume_target_ms = 0
        self._pending_resume_seconds = player_state.get_position(
            self.clip_path, self._positions_path
        )
        self._saving_frame = False
        self._frame_job: Optional[_FrameJob] = None
        self._last_saved_frame: Optional[Path] = None
        self._last_position_save = time.monotonic()
        self._geometry_timer: Optional[QTimer] = None
        self._position_timer: Optional[QTimer] = None
        self._inspector_visible = False
        self._updating_controls = False

        self._probe_media_info()
        self._read_preferences(self._cfg)

        self.setWindowTitle(f"{theme.active_app_name()} — {self.clip_path.name}")
        self.setWindowIcon(theme.app_icon())
        self.resize(self._windowed_size[0], self._windowed_size[1])
        self.setMinimumSize(config.PLAYER_MIN_WIDTH, config.PLAYER_MIN_HEIGHT)
        self.setObjectName("playerWindow")

        self._build_ui()
        self._apply_widget_preferences()
        self._update_hotkey_tooltips()

        self._audio = QAudioOutput(self)
        self._audio.setVolume(self._volume / 100.0)
        self._audio.setMuted(bool(self._muted))
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoOutput(self._video)
        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(self._on_duration)
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.mediaStatusChanged.connect(self._on_media_status)
        self._player.errorOccurred.connect(self._on_error)

        self._frame_pool = QThreadPool(self)
        self._frame_pool.setMaxThreadCount(1)

        self._position_timer = QTimer(self)
        self._position_timer.setInterval(2000)
        self._position_timer.timeout.connect(self._remember_position)
        self._position_timer.start()

        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(350)
        self._geometry_timer.timeout.connect(self._save_geometry)

        self._status_hide_timer = QTimer(self)
        self._status_hide_timer.setSingleShot(True)
        self._status_hide_timer.timeout.connect(self._on_status_hide_timeout)
        self._status_hide_expected = ""

        self._player.setPlaybackRate(float(self._speed))
        self._player.setSource(QUrl.fromLocalFile(str(self.clip_path)))
        if self._fullscreen:
            QTimer.singleShot(0, self._restore_fullscreen)
        self._apply_audio_visibility()
        QTimer.singleShot(200, self._begin_initial_playback)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("headerBar")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(8)
        logo = QLabel(header)
        logo.setPixmap(theme.logo_pixmap(24))
        logo.setFixedSize(24, 24)
        hl.addWidget(logo)
        self._title_label = QLabel(self.clip_path.name, header)
        self._title_label.setObjectName("playerTitle")
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_label.setToolTip(self.clip_path.name)
        self._title_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        hl.addWidget(self._title_label, 1)

        # Compatibility/status handle retained for theme branding tests.
        self._brand_label = QLabel(header)
        self._brand_label.setObjectName("playerBrand")
        self._brand_label.setVisible(False)
        hl.addWidget(self._brand_label)
        self._media_info_label = QLabel(header)
        self._media_info_label.setObjectName("playerMeta")
        self._media_info_label.setVisible(False)
        hl.addWidget(self._media_info_label)

        def header_button(icon_name: str, tip: str, *, checkable: bool = False) -> QPushButton:
            btn = QPushButton(header)
            btn.setObjectName("iconButton")
            btn.setIcon(theme.icon(icon_name, None, 16))
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setCheckable(checkable)
            return btn

        self._copy_path_btn = header_button("copy", "Copy clip path")
        self._copy_path_btn.clicked.connect(self._copy_clip_path)
        hl.addWidget(self._copy_path_btn)
        self._reveal_btn = header_button("folder", "Show clip in folder")
        self._reveal_btn.clicked.connect(self._reveal_clip)
        hl.addWidget(self._reveal_btn)
        self._details_btn = header_button("details", "Clip details", checkable=True)
        self._details_btn.toggled.connect(self._on_details_toggled)
        hl.addWidget(self._details_btn)
        root.addWidget(header)

        outer = QWidget(self)
        outer.setObjectName("transparentPane")
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(12, 12, 12, 12)
        outer_layout.setSpacing(10)
        root.addWidget(outer, 1)

        workspace = QHBoxLayout()
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setSpacing(10)
        outer_layout.addLayout(workspace, 1)

        stage = QFrame(outer)
        stage.setObjectName("playerStage")
        stage.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        stage_layout = QGridLayout(stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        self._stage = stage
        self._video = QVideoWidget(stage)
        self._video.setMinimumSize(420, 236)
        self._video.setStyleSheet("background-color: #080b10;")
        self._video.installEventFilter(self)
        stage.installEventFilter(self)
        stage_layout.addWidget(self._video, 0, 0)

        # Centered loading overlay shown until the first media frame arrives.
        self._loading = QWidget(stage)
        self._loading.setObjectName("playerLoading")
        self._loading.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        loading_layout = QVBoxLayout(self._loading)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        loading_layout.setSpacing(6)
        loading_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._spinner = theme.BusySpinner(self._loading, 32)
        loading_layout.addWidget(
            self._spinner, 0, Qt.AlignmentFlag.AlignHCenter
        )
        loading_label = QLabel("Loading clip…", self._loading)
        loading_label.setObjectName("playerLoadingLabel")
        loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading_layout.addWidget(loading_label)
        self._loading_detail = QLabel(self.clip_path.name, self._loading)
        self._loading_detail.setObjectName("playerLoadingDetail")
        self._loading_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._loading_detail.setMaximumWidth(420)
        loading_layout.addWidget(self._loading_detail)
        stage_layout.addWidget(
            self._loading, 0, 0, Qt.AlignmentFlag.AlignCenter
        )
        self._spinner.start()
        self._loading.setVisible(True)

        self._stage_play_btn = QPushButton(stage)
        self._stage_play_btn.setObjectName("stagePlayButton")
        self._stage_play_btn.setIcon(theme.icon("play", "#f0f4f9", 22))
        self._stage_play_btn.setToolTip("Play")
        self._stage_play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stage_play_btn.clicked.connect(self._toggle_play)
        self._stage_play_btn.setVisible(False)
        stage_layout.addWidget(
            self._stage_play_btn, 0, 0, Qt.AlignmentFlag.AlignCenter
        )
        self._status_label = QLabel("", stage)
        self._status_label.setObjectName("playerError")
        self._status_label.setWordWrap(True)
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_label.setMaximumWidth(520)
        self._status_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._status_label.setVisible(False)
        stage_layout.addWidget(
            self._status_label, 0, 0, Qt.AlignmentFlag.AlignCenter
        )
        workspace.addWidget(stage, 1)

        self._inspector = self._build_clip_details(outer)
        self._inspector.setVisible(False)
        workspace.addWidget(self._inspector)

        controls = QFrame(outer)
        controls.setObjectName("playerControls")
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(12, 8, 12, 10)
        controls_layout.setSpacing(7)

        timeline = QHBoxLayout()
        timeline.setSpacing(8)
        self._time_label = QLabel("0:00 / 0:00", controls)
        self._time_label.setObjectName("playerTime")
        timeline.addWidget(self._time_label)
        timeline.addStretch(1)
        self._frame_label = QLabel("", controls)
        self._frame_label.setObjectName("playerFrame")
        self._frame_label.setVisible(self._fps > 0)
        self._frame_label.setToolTip(
            "Approximate frame at the clip’s reported frame rate"
        )
        timeline.addWidget(self._frame_label)
        controls_layout.addLayout(timeline)

        self._slider = SeekSlider(Qt.Orientation.Horizontal, controls)
        self._slider.setObjectName("playerSeek")
        self._slider.setRange(0, 0)
        self._slider.sliderMoved.connect(self._on_slider_moved)
        self._slider.sliderReleased.connect(self._on_slider_released)
        self._slider.hovered.connect(self._on_slider_hovered)
        self._slider.hoverEnded.connect(self._on_slider_hover_ended)
        controls_layout.addWidget(self._slider)

        row = QHBoxLayout()
        row.setSpacing(4)

        def control_button(icon_name: str | None = None, tip: str = "", text: str = "") -> QPushButton:
            button = QPushButton(controls)
            button.setObjectName("playerControl")
            if icon_name:
                button.setIcon(theme.icon(icon_name, None, 17))
            if text:
                button.setText(text)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            return button

        self._skip_back_btn = control_button(
            "skip-back", "Back 10 seconds", text=str(int(SKIP_SECONDS))
        )
        self._skip_back_btn.clicked.connect(lambda: self._skip(-SKIP_SECONDS))
        row.addWidget(self._skip_back_btn)

        self._play_btn = QPushButton(controls)
        self._play_btn.setObjectName("playerPrimary")
        self._play_btn.setIcon(theme.icon("play", "#ffffff", 17))
        self._play_btn.setToolTip("Play")
        self._play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._play_btn.clicked.connect(self._toggle_play)
        row.addWidget(self._play_btn)

        self._skip_forward_btn = control_button(
            "skip-forward", "Forward 10 seconds", text=str(int(SKIP_SECONDS))
        )
        self._skip_forward_btn.clicked.connect(lambda: self._skip(SKIP_SECONDS))
        row.addWidget(self._skip_forward_btn)

        self._frame_back_btn = control_button("frame-back", "Previous frame")
        self._frame_back_btn.clicked.connect(lambda: self._step_frame(-1))
        row.addWidget(self._frame_back_btn)
        self._frame_forward_btn = control_button("frame-forward", "Next frame")
        self._frame_forward_btn.clicked.connect(lambda: self._step_frame(1))
        row.addWidget(self._frame_forward_btn)

        self._speed_btn = QPushButton(controls)
        self._speed_btn.setObjectName("playerControl")
        self._speed_btn.setText(player_utils.format_playback_speed(self._speed))
        self._speed_btn.setToolTip("Playback speed (click to cycle)")
        self._speed_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._speed_btn.clicked.connect(self._cycle_speed)
        row.addWidget(self._speed_btn)

        row.addStretch(1)

        self._volume_slider = QSlider(Qt.Orientation.Horizontal, controls)
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setFixedWidth(84)
        self._volume_slider.setValue(self._volume)
        self._volume_slider.setToolTip(f"Volume: {self._volume}%")
        self._volume_slider.valueChanged.connect(self._on_volume_changed)
        row.addWidget(self._volume_slider)
        self._volume_label = QLabel(f"{self._volume}%", controls)
        self._volume_label.setObjectName("playerMeta")
        self._volume_label.setMinimumWidth(34)
        self._volume_label.setVisible(False)
        row.addWidget(self._volume_label)

        self._mute_btn = control_button("mute" if self._muted else "volume", "Mute")
        self._mute_btn.setCheckable(True)
        self._mute_btn.setChecked(self._muted)
        self._mute_btn.clicked.connect(self._on_mute_clicked)
        row.addWidget(self._mute_btn)

        self._save_frame_btn = control_button("camera", "Save current frame as JPEG")
        self._save_frame_btn.clicked.connect(self._save_frame)
        row.addWidget(self._save_frame_btn)

        self._loop_btn = control_button("loop", "Loop playback")
        self._loop_btn.setCheckable(True)
        self._loop_btn.setChecked(self._loop)
        self._loop_btn.clicked.connect(self._on_loop_toggled)
        row.addWidget(self._loop_btn)

        self._fullscreen_btn = control_button("fullscreen", "Fullscreen")
        self._fullscreen_btn.clicked.connect(self._toggle_fullscreen)
        row.addWidget(self._fullscreen_btn)

        controls_layout.addLayout(row)
        outer_layout.addWidget(controls)

        self._update_time_label()

    def _build_clip_details(self, parent: QWidget) -> QFrame:
        panel = QFrame(parent)
        panel.setObjectName("playerInspector")
        panel.setFixedWidth(226)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 10, 10)
        layout.setSpacing(0)
        heading = QLabel("Clip details", panel)
        heading.setObjectName("inspectorHeading")
        layout.addWidget(heading)
        info = self._media_info or {}
        try:
            size_text = library.format_size(self.clip_path.stat().st_size)
        except OSError:
            size_text = "Unavailable"
        bit_rate = 0
        try:
            bit_rate = int(info.get("bit_rate") or 0)
        except (TypeError, ValueError):
            bit_rate = 0
        bitrate_text = f"{bit_rate / 1000:,.0f} kb/s" if bit_rate else "Unavailable"
        resolution = player_utils.format_media_info(
            {
                "width": info.get("width"),
                "height": info.get("height"),
                "fps": info.get("fps"),
            }
        )
        codecs = " / ".join(
            filter(
                None,
                (
                    player_utils.format_codec_name(info.get("video_codec")),
                    player_utils.format_codec_name(info.get("audio_codec")),
                ),
            )
        )
        fields = (
            ("Resolution / rate", resolution or "Unavailable"),
            ("Codecs", codecs or "Unavailable"),
            ("Average bitrate", bitrate_text),
            ("File size", size_text),
            ("File path", str(self.clip_path.absolute())),
        )
        for index, (caption, value) in enumerate(fields):
            field = QFrame(panel)
            field.setObjectName("inspectorField")
            if index == len(fields) - 1:
                theme.set_dynamic_property(field, "last", "true")
            fl = QVBoxLayout(field)
            fl.setContentsMargins(0, 8, 0, 8)
            fl.setSpacing(3)
            cap = QLabel(caption, field)
            cap.setObjectName("inspectorCaption")
            fl.addWidget(cap)
            text = theme.ElidedLabel(value, field, mode=Qt.TextElideMode.ElideMiddle)
            text.setObjectName("inspectorValue")
            text.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            try:
                text.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
            except Exception:
                pass
            fl.addWidget(text)
            layout.addWidget(field)
        layout.addStretch(1)
        return panel

    def _on_details_toggled(self, checked: bool) -> None:
        self._inspector_visible = bool(checked)
        if hasattr(self, "_inspector"):
            self._inspector.setVisible(self._inspector_visible)

    def refresh_theme_branding(self) -> None:
        app_name = theme.active_app_name()
        self.setWindowTitle(f"{app_name} — {self.clip_path.name}")
        self.setWindowIcon(theme.app_icon())
        if hasattr(self, "_brand_label"):
            self._brand_label.setText(f"{app_name.upper()}  ·  PLAYER")
        if hasattr(self, "_title_label"):
            self._title_label.setText(self.clip_path.name)
        self.update()

    # --------------------------------------------------------- preferences
    def _probe_media_info(self) -> None:
        try:
            info = player_utils.probe_media(self.clip_path, timeout=5.0)
        except Exception as exc:
            self._media_info = {}
            self._fps = FALLBACK_FPS
            self._media_info_text = f"Media info unavailable: {exc}"
        else:
            self._media_info = dict(info)
            try:
                fps = float(info.get("fps") or 0.0)
            except (TypeError, ValueError):
                fps = 0.0
            self._fps = fps if fps > 0 else FALLBACK_FPS
            self._has_audio = bool(info.get("has_audio", True))
            self._media_info_text = (
                player_utils.format_media_info(info) or "Media info unavailable"
            )

    def _apply_audio_visibility(self) -> None:
        if not hasattr(self, "_volume_slider"):
            return
        available = bool(self._has_audio)
        self._volume_slider.setVisible(available)
        self._mute_btn.setVisible(available)
        self._volume_label.setVisible(False)

    def _hide_loading(self) -> None:
        if hasattr(self, "_spinner"):
            self._spinner.stop()
        if hasattr(self, "_loading"):
            self._loading.setVisible(False)

    def _finish_loading(self) -> None:
        self._hide_loading()
        if not self._media_ready:
            self._media_ready = True
        self._update_play_controls()

    def _read_preferences(self, cfg: dict) -> None:
        self._volume = max(
            0, min(100, config._clamp_int(cfg.get("player_volume"), 100, 0, 100))
        )
        self._muted = bool(cfg.get("player_muted", False))
        try:
            self._speed = config.validate_player_speed(
                cfg.get("player_speed", config.PLAYER_DEFAULT_SPEED)
            )
        except ValueError:
            self._speed = DEFAULT_PLAYBACK_SPEED
        self._loop = bool(cfg.get("player_loop", False))
        width = config._clamp_int(
            cfg.get("player_width"),
            config.PLAYER_DEFAULT_WIDTH,
            config.PLAYER_MIN_WIDTH,
            config.PLAYER_MAX_WIDTH,
        )
        height = config._clamp_int(
            cfg.get("player_height"),
            config.PLAYER_DEFAULT_HEIGHT,
            config.PLAYER_MIN_HEIGHT,
            config.PLAYER_MAX_HEIGHT,
        )
        self._windowed_size = (width, height)
        self._fullscreen = bool(cfg.get("player_fullscreen", False))
        self._load_hotkey_config(cfg)

    def _apply_widget_preferences(self) -> None:
        app_name = theme.active_app_name()
        if hasattr(self, "_brand_label"):
            self._brand_label.setText(f"{app_name.upper()}  ·  PLAYER")
        self._media_info_label.setText(self._media_info_text)
        if hasattr(self, "_audio"):
            self._audio.setVolume(self._volume / 100.0)
            self._audio.setMuted(bool(self._muted))
        self._updating_controls = True
        self._volume_slider.blockSignals(True)
        self._volume_slider.setValue(self._volume)
        self._volume_slider.blockSignals(False)
        self._volume_label.setText(f"{self._volume}%")
        self._mute_btn.blockSignals(True)
        self._mute_btn.setChecked(bool(self._muted))
        self._mute_btn.blockSignals(False)
        self._mute_btn.setIcon(theme.icon("mute" if self._muted else "volume", None, 17))
        self._loop_btn.blockSignals(True)
        self._loop_btn.setChecked(bool(self._loop))
        self._loop_btn.blockSignals(False)
        self._speed_btn.setText(player_utils.format_playback_speed(self._speed))
        if hasattr(self, "_player"):
            self._player.setPlaybackRate(float(self._speed))
        self._updating_controls = False
        self._apply_audio_visibility()
        self._update_fullscreen_ui()
        self._update_time_label()

    def _load_hotkey_config(self, cfg: dict) -> None:
        self._hotkeys_enabled = bool(cfg.get("player_hotkeys_enabled", True))
        self._hotkey_map = {}
        self._hotkey_labels = {}
        for action, _label in config.PLAYER_HOTKEY_ACTIONS:
            raw = cfg.get(
                f"player_hotkey_{action}",
                config.PLAYER_HOTKEY_DEFAULTS[action],
            )
            try:
                key = config.validate_player_hotkey(raw)
            except ValueError:
                key = config.PLAYER_HOTKEY_DEFAULTS[action]
            self._hotkey_labels[action] = "" if key == "None" else key
            if key != "None" and key not in self._hotkey_map:
                self._hotkey_map[key] = action

    def _shortcut_hint(self, action: str) -> str:
        key = self._hotkey_labels.get(action, "")
        if self._hotkeys_enabled and key:
            return f" ({key})"
        return ""

    def _update_hotkey_tooltips(self) -> None:
        if not hasattr(self, "_skip_back_btn"):
            return
        self._skip_back_btn.setToolTip(
            "Back 10 seconds" + self._shortcut_hint("skip_back")
        )
        self._skip_forward_btn.setToolTip(
            "Forward 10 seconds" + self._shortcut_hint("skip_forward")
        )
        self._frame_back_btn.setToolTip(
            "Previous frame" + self._shortcut_hint("frame_back")
        )
        self._frame_forward_btn.setToolTip(
            "Next frame" + self._shortcut_hint("frame_forward")
        )
        self._play_btn.setToolTip(
            ("Pause" if self._playing else "Play")
            + self._shortcut_hint("play_pause")
        )
        self._stage_play_btn.setToolTip(
            ("Pause" if self._playing else "Play")
            + self._shortcut_hint("play_pause")
        )
        self._mute_btn.setToolTip(
            ("Unmute" if self._muted else "Mute") + self._shortcut_hint("mute")
        )
        self._fullscreen_btn.setToolTip(
            ("Exit fullscreen" if self._fullscreen else "Fullscreen")
            + self._shortcut_hint("fullscreen")
        )
        self._save_frame_btn.setToolTip(
            "Save current frame as JPEG" + self._shortcut_hint("save_frame")
        )
        self._loop_btn.setToolTip(
            ("Loop playback: on" if self._loop else "Loop playback: off")
            + self._shortcut_hint("loop_toggle")
        )
        speed_label = player_utils.format_playback_speed(self._speed)
        self._speed_btn.setToolTip(
            f"Playback speed: {speed_label}"
            + self._shortcut_hint("speed_next")
            + " (click to cycle)"
        )
        hint_down = self._shortcut_hint("volume_down").strip(" ()")
        hint_up = self._shortcut_hint("volume_up").strip(" ()")
        if hint_down or hint_up:
            label = f"{self._volume}% ({hint_down}/{hint_up})".strip("/")
            volume_tip = f"Volume: {label}"
        else:
            volume_tip = f"Volume: {self._volume}%"
        self._volume_slider.setToolTip(volume_tip)

    def reload_preferences(self, cfg: Optional[dict] = None) -> None:
        cfg = cfg if cfg is not None else config.load_config(self._config_path)
        self._cfg = cfg
        self._read_preferences(cfg)
        self._apply_widget_preferences()
        self._update_hotkey_tooltips()

    def _update_config(self, **updates) -> None:
        if self._updating_controls:
            return
        try:
            latest = config.load_config(self._config_path)
        except Exception:
            latest = dict(self._cfg)
        latest.update(updates)
        try:
            self._cfg = config.save_config(latest, self._config_path)
        except OSError:
            pass

    # --------------------------------------------------------- media/state
    def _on_duration(self, duration: int) -> None:
        self._duration_ms = max(0, int(duration))
        self._slider.blockSignals(True)
        self._slider.setRange(0, self._duration_ms)
        self._slider.setValue(min(self._position_ms, self._duration_ms))
        self._slider.blockSignals(False)
        if not self._resume_applied and self._duration_ms > 0:
            resume = player_state.resume_position(
                self._pending_resume_seconds,
                self._duration_ms / 1000.0,
            )
            if resume > 0:
                self._resume_target_ms = int(resume * 1000)
                if self._initial_playback_started:
                    self._apply_resume_position()
        self._update_time_label()

    def _apply_resume_position(self) -> None:
        if self._resume_applied or self._resume_target_ms <= 0:
            return
        self._resume_applied = True
        self._set_position_ms(self._resume_target_ms)

    def _begin_initial_playback(self) -> None:
        if (
            self._closing
            or self._initial_playback_started
            or self._media_error is not None
        ):
            return
        self._initial_playback_started = True
        if self._duration_ms > 0 and not self._resume_applied:
            if self._resume_target_ms <= 0:
                resume = player_state.resume_position(
                    self._pending_resume_seconds,
                    self._duration_ms / 1000.0,
                )
                self._resume_target_ms = int(resume * 1000)
            self._apply_resume_position()
        self._player.play()

    def _on_media_status(self, status) -> None:
        if self._closing:
            return
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self._finish_loading()
            if not self._initial_playback_started and self._duration_ms > 0:
                self._begin_initial_playback()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._handle_end_of_media()

    def _handle_end_of_media(self) -> None:
        if self._loop:
            self._set_position_ms(0)
            self._player.play()
            return
        self._playing = False
        self._position_ms = self._duration_ms
        self._slider.blockSignals(True)
        self._slider.setValue(self._duration_ms)
        self._slider.blockSignals(False)
        self._update_play_controls()
        self._update_time_label()
        player_state.clear_position(self.clip_path, self._positions_path)

    def _on_position(self, position: int) -> None:
        if self._slider.isSliderDown():
            return
        self._position_ms = max(0, int(position))
        self._slider.blockSignals(True)
        self._slider.setValue(
            min(self._position_ms, self._duration_ms or self._position_ms)
        )
        self._slider.blockSignals(False)
        self._update_time_label()
        if self._playing and time.monotonic() - self._last_position_save >= 5.0:
            self._remember_position()

    def _update_time_label(self, position_ms: Optional[int] = None) -> None:
        if not hasattr(self, "_time_label"):
            return
        shown_ms = self._position_ms if position_ms is None else int(position_ms)
        shown_ms = max(0, min(shown_ms, self._duration_ms or shown_ms))
        self._time_label.setText(
            f"{format_clock(shown_ms)} / {format_clock(self._duration_ms)}"
        )
        if hasattr(self, "_frame_label"):
            show = self._fps > 0
            self._frame_label.setVisible(show)
            if show:
                seconds = shown_ms / 1000.0
                index = int(seconds * self._fps)
                duration_s = self._duration_ms / 1000.0
                if duration_s > 0:
                    index = min(index, max(0, math.ceil(duration_s * self._fps) - 1))
                self._frame_label.setText(f"Frame ≈ {index + 1:,}")

    def _on_slider_moved(self, value: int) -> None:
        preview = max(0, min(int(value), self._duration_ms or int(value)))
        self._update_time_label(preview)

    def _on_slider_hovered(self, value: int) -> None:
        self._update_time_label(max(0, int(value)))

    def _on_slider_hover_ended(self) -> None:
        self._update_time_label()

    def _on_slider_released(self) -> None:
        value = max(0, int(self._slider.value()))
        if self._duration_ms > 0:
            value = min(value, self._duration_ms)
        self._position_ms = value
        self._player.setPosition(value)
        self._update_time_label()
        self._remember_position()

    def _update_play_controls(self) -> None:
        if not hasattr(self, "_play_btn"):
            return
        icon_name = "pause" if self._playing else "play"
        self._play_btn.setIcon(theme.icon(icon_name, "#ffffff", 17))
        self._stage_play_btn.setIcon(
            theme.icon("pause" if self._playing else "play", "#f0f4f9", 22)
        )
        self._stage_play_btn.setVisible(
            not self._playing
            and self._media_ready
            and self._media_error is None
        )
        self._stage_play_btn.setToolTip(
            ("Pause" if self._playing else "Play")
            + self._shortcut_hint("play_pause")
        )

    def _on_state(self, state) -> None:
        self._playing = state == QMediaPlayer.PlaybackState.PlayingState
        if self._playing and not self._media_ready:
            self._finish_loading()
        self._update_play_controls()
        self._update_hotkey_tooltips()
        if not self._playing and self._initial_playback_started:
            self._remember_position()

    def _on_error(self, *args) -> None:
        detail = " ".join(str(arg) for arg in args if arg not in (None, ""))
        self._media_error = detail or "playback error"
        self._media_ready = False
        self._hide_loading()
        if hasattr(self, "_stage_play_btn"):
            self._stage_play_btn.setVisible(False)
        self._status_label.setStyleSheet(f"color: {theme.ERROR};")
        self._status_label.setText(
            "Could not play this clip in the built-in player"
            + (f": {detail}" if detail else "")
            + ". Try opening it externally."
        )
        self._status_label.setVisible(True)
        for widget in (
            getattr(self, "_skip_back_btn", None),
            getattr(self, "_play_btn", None),
            getattr(self, "_skip_forward_btn", None),
            getattr(self, "_frame_back_btn", None),
            getattr(self, "_frame_forward_btn", None),
            getattr(self, "_speed_btn", None),
            getattr(self, "_volume_slider", None),
            getattr(self, "_mute_btn", None),
            getattr(self, "_save_frame_btn", None),
            getattr(self, "_loop_btn", None),
            getattr(self, "_fullscreen_btn", None),
            getattr(self, "_slider", None),
        ):
            if widget is not None:
                widget.setEnabled(False)

    # ----------------------------------------------------------- controls
    def _set_position_ms(self, position_ms: int) -> None:
        target = max(0, int(position_ms))
        if self._duration_ms > 0:
            target = min(target, self._duration_ms)
        self._position_ms = target
        self._player.setPosition(target)
        self._slider.blockSignals(True)
        self._slider.setValue(target)
        self._slider.blockSignals(False)
        self._update_time_label()

    def _skip(self, delta_seconds: float) -> None:
        self._seek_relative_ms(int(delta_seconds * 1000))
        self._remember_position()

    def _seek_relative_ms(self, delta_ms: int) -> None:
        self._set_position_ms(self._position_ms + int(delta_ms))

    def _step_frame(self, direction: int) -> None:
        if self._playing:
            self._player.pause()
        fps = self._fps if self._fps > 0 else FALLBACK_FPS
        step_ms = max(1, int(round(1000.0 / fps)))
        self._seek_relative_ms(step_ms if direction >= 0 else -step_ms)
        self._remember_position()

    def _toggle_play(self) -> None:
        if self._media_error is not None:
            return
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            if (
                self._duration_ms > 0
                and self._position_ms >= self._duration_ms - 50
            ):
                self._set_position_ms(0)
            self._player.play()

    def _cycle_speed(self) -> None:
        self._set_speed(player_utils.next_playback_speed(self._speed))

    def _set_speed(self, speed: float) -> None:
        try:
            value = float(speed)
        except (TypeError, ValueError):
            return
        if value not in PLAYBACK_SPEEDS:
            return
        changed = abs(value - self._speed) > 1e-9
        self._speed = value
        if hasattr(self, "_player"):
            self._player.setPlaybackRate(value)
        if hasattr(self, "_speed_btn"):
            self._speed_btn.setText(player_utils.format_playback_speed(value))
        self._update_hotkey_tooltips()
        if changed:
            self._update_config(player_speed=value)

    def _on_loop_toggled(self, checked: bool | None = None) -> None:
        new_loop = (
            bool(checked) if checked is not None else self._loop_btn.isChecked()
        )
        changed = new_loop != self._loop
        self._loop = new_loop
        if hasattr(self, "_loop_btn"):
            self._loop_btn.blockSignals(True)
            self._loop_btn.setChecked(self._loop)
            self._loop_btn.blockSignals(False)
        self._update_hotkey_tooltips()
        if changed:
            self._update_config(player_loop=self._loop)

    def _on_volume_changed(self, value: int) -> None:
        volume = max(0, min(100, int(value)))
        changed = volume != self._volume
        self._volume = volume
        if hasattr(self, "_audio"):
            self._audio.setVolume(volume / 100.0)
        if hasattr(self, "_volume_slider"):
            self._volume_slider.setToolTip(f"Volume: {volume}%")
        if hasattr(self, "_volume_label"):
            self._volume_label.setText(f"{volume}%")
        self._update_hotkey_tooltips()
        if changed:
            self._update_config(player_volume=volume)

    def _on_mute_clicked(self, checked: bool = False) -> None:
        self._set_muted(bool(checked))

    def _set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if hasattr(self, "_audio"):
            self._audio.setMuted(self._muted)
        if hasattr(self, "_mute_btn"):
            self._mute_btn.blockSignals(True)
            self._mute_btn.setChecked(self._muted)
            self._mute_btn.blockSignals(False)
            self._mute_btn.setIcon(
                theme.icon("mute" if self._muted else "volume", None, 17)
            )
        self._update_hotkey_tooltips()
        self._update_config(player_muted=self._muted)

    def _change_volume(self, delta: int) -> None:
        target = max(0, min(100, int(self._volume) + int(delta)))
        if target == self._volume:
            return
        self._volume_slider.setValue(target)

    def _update_fullscreen_ui(self) -> None:
        if not hasattr(self, "_fullscreen_btn"):
            return
        self._fullscreen_btn.setIcon(
            theme.icon("fullscreen" if not self._fullscreen else "close", None, 17)
        )

    def _toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self._fullscreen = False
            self.showNormal()
            self.resize(*self._windowed_size)
        else:
            if self.isVisible() and not self.isFullScreen():
                width = max(self.width(), config.PLAYER_MIN_WIDTH)
                height = max(self.height(), config.PLAYER_MIN_HEIGHT)
                self._windowed_size = (width, height)
            self._fullscreen = True
            self.showFullScreen()
        self._update_fullscreen_ui()
        self._update_hotkey_tooltips()
        self._update_config(player_fullscreen=self._fullscreen)

    def _restore_fullscreen(self) -> None:
        if self._closing or not self._fullscreen:
            return
        self.showFullScreen()
        self._update_fullscreen_ui()

    def _save_geometry(self) -> None:
        if (
            not self._fullscreen
            and not self.isFullScreen()
            and not self.isMaximized()
        ):
            width = self.width()
            height = self.height()
            if width >= 100 and height >= 100:
                self._windowed_size = (
                    max(config.PLAYER_MIN_WIDTH, min(config.PLAYER_MAX_WIDTH, width)),
                    max(config.PLAYER_MIN_HEIGHT, min(config.PLAYER_MAX_HEIGHT, height)),
                )
        width, height = self._windowed_size
        self._update_config(
            player_width=int(width),
            player_height=int(height),
            player_fullscreen=bool(self._fullscreen),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        if (
            not self._closing
            and not self._fullscreen
            and not self.isFullScreen()
            and not self.isMaximized()
        ):
            width = max(
                config.PLAYER_MIN_WIDTH,
                min(config.PLAYER_MAX_WIDTH, self.width()),
            )
            height = max(
                config.PLAYER_MIN_HEIGHT,
                min(config.PLAYER_MAX_HEIGHT, self.height()),
            )
            self._windowed_size = (width, height)
            if self._geometry_timer is not None:
                self._geometry_timer.start()

    def _remember_position(self) -> None:
        if self._duration_ms <= 0:
            return
        self._last_position_save = time.monotonic()
        seconds = self._position_ms / 1000.0
        duration = self._duration_ms / 1000.0
        if (
            seconds <= player_state.RESUME_START_THRESHOLD
            or seconds >= duration - player_state.RESUME_END_THRESHOLD
        ):
            player_state.clear_position(self.clip_path, self._positions_path)
        else:
            player_state.save_position(
                self.clip_path, round(seconds, 3), self._positions_path
            )

    # ------------------------------------------------------------- hotkeys
    def _event_key_name(self, event) -> str:
        key_value = int(event.key())
        return _KEY_NAMES.get(key_value, "")

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if self._closing:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape and self._fullscreen:
            self._toggle_fullscreen()
            event.accept()
            return
        modifiers = event.modifiers()
        blocking = (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        )
        if not (modifiers & blocking) and self._hotkeys_enabled:
            key_name = self._event_key_name(event)
            action = self._hotkey_map.get(key_name)
            if action is not None:
                self._handle_action(action)
                event.accept()
                return
        super().keyPressEvent(event)

    def _handle_action(self, action: str) -> None:
        if action == "play_pause":
            self._toggle_play()
        elif action == "skip_back":
            self._skip(-SKIP_SECONDS)
        elif action == "skip_forward":
            self._skip(SKIP_SECONDS)
        elif action == "skip_back_long":
            self._skip(-LONG_SKIP_SECONDS)
        elif action == "skip_forward_long":
            self._skip(LONG_SKIP_SECONDS)
        elif action == "frame_back":
            self._step_frame(-1)
        elif action == "frame_forward":
            self._step_frame(1)
        elif action == "mute":
            self._set_muted(not self._muted)
        elif action == "volume_down":
            self._change_volume(-5)
        elif action == "volume_up":
            self._change_volume(5)
        elif action == "fullscreen":
            self._toggle_fullscreen()
        elif action == "save_frame":
            self._save_frame()
        elif action == "speed_next":
            self._cycle_speed()
        elif action == "speed_reset":
            self._set_speed(1.0)
        elif action == "loop_toggle":
            self._loop_btn.setChecked(not self._loop)
            self._on_loop_toggled(not self._loop)
        elif action == "jump_start":
            self._set_position_ms(0)
            self._remember_position()
        elif action == "jump_end":
            self._set_position_ms(self._duration_ms)
            self._remember_position()

    # ------------------------------------------------------------ stage UI
    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt API)
        if event.type() == QEvent.Type.Wheel and watched in (
            getattr(self, "_video", None),
            getattr(self, "_stage", None),
        ):
            delta = event.angleDelta().y()
            if delta:
                self._change_volume(5 if delta > 0 else -5)
                event.accept()
                return True
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
            and watched in (getattr(self, "_video", None), getattr(self, "_stage", None))
        ):
            self._toggle_play()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def _copy_clip_path(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(str(self.clip_path))
        self._flash_status("Copied clip path")

    def _reveal_clip(self) -> None:
        try:
            winutil.reveal_path(self.clip_path)
        except Exception:
            try:
                winutil.open_path(self.clip_path.parent)
            except OSError as exc:
                self._flash_status(f"Could not open folder: {exc}", error=True)

    def _flash_status(self, message: str, *, error: bool = False) -> None:
        if not hasattr(self, "_status_label"):
            return
        color = theme.ERROR if error else theme.active_theme().get("muted", theme.WARNING)
        self._status_label.setStyleSheet(f"color: {color};")
        self._status_label.setText(message)
        self._status_label.setVisible(True)
        self._schedule_status_hide(5000 if error else 2200, message)

    def _schedule_status_hide(self, delay_ms: int, expected: str) -> None:
        self._status_hide_expected = str(expected)
        self._status_hide_timer.start(int(delay_ms))

    def _on_status_hide_timeout(self) -> None:
        self._hide_status_if(self._status_hide_expected)

    def _hide_status(self) -> None:
        if self._closing or self._saving_frame:
            return
        if hasattr(self, "_status_label") and self._media_error is None:
            self._status_label.setVisible(False)

    def _hide_status_if(self, expected: str) -> None:
        if self._closing or self._saving_frame:
            return
        if self._media_error is not None:
            return
        if (
            hasattr(self, "_status_label")
            and self._status_label.text() == expected
        ):
            self._status_label.setVisible(False)

    # ------------------------------------------------------------ frame UI
    def _save_frame(self) -> None:
        if self._saving_frame:
            return
        if not self.clip_path.is_file():
            self._status_label.setStyleSheet(f"color: {theme.ERROR};")
            self._status_label.setText("Clip file no longer exists.")
            self._status_label.setVisible(True)
            return
        self._saving_frame = True
        self._save_frame_btn.setEnabled(False)
        self._status_label.setStyleSheet(
            f"color: {theme.active_theme().get('muted', theme.WARNING)};"
        )
        self._status_label.setText("Saving frame…")
        self._status_label.setVisible(True)
        position = self._position_ms / 1000.0
        if self._duration_ms > 0:
            duration = self._duration_ms / 1000.0
            tail = max(0.05, 1.0 / max(self._fps, 1.0))
            position = min(position, max(0.0, duration - tail))
        job = _FrameJob(self.clip_path, position)
        job.signals.finished.connect(self._frame_saved)
        self._frame_job = job
        self._frame_pool.start(job)

    def _frame_saved(self, result: Optional[Path], error: str) -> None:
        self._saving_frame = False
        self._frame_job = None
        if hasattr(self, "_save_frame_btn"):
            self._save_frame_btn.setEnabled(True)
        if self._closing:
            return
        if error or result is None:
            message = f"Could not save frame: {error or 'unknown error'}"
            self._status_label.setStyleSheet(f"color: {theme.ERROR};")
            self._status_label.setText(message)
            self._status_label.setVisible(True)
            self._schedule_status_hide(6000, message)
        else:
            self._last_saved_frame = Path(result)
            message = f"Frame saved: {Path(result).name}"
            self._status_label.setStyleSheet(f"color: {theme.SUCCESS};")
            self._status_label.setText(message)
            self._status_label.setVisible(True)
            self._schedule_status_hide(4000, message)

    def _open_external(self) -> None:
        try:
            winutil.open_path(self.clip_path)
        except OSError as exc:
            self._status_label.setStyleSheet(f"color: {theme.ERROR};")
            self._status_label.setText(f"Could not open the clip: {exc}")
            self._status_label.setVisible(True)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if not self._closing:
            self._closing = True
            try:
                self._remember_position()
                self._save_geometry()
            except Exception:
                pass
            for timer in (
                self._position_timer,
                self._geometry_timer,
                getattr(self, "_status_hide_timer", None),
            ):
                if timer is not None:
                    timer.stop()
            try:
                self._player.stop()
                self._player.setSource(QUrl())
            except Exception:
                pass
            try:
                self._frame_pool.clear()
                if self._frame_job is not None:
                    self._frame_pool.waitForDone(1000)
            except Exception:
                pass
        super().closeEvent(event)
