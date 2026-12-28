"""Built-in clip player for the Windows Clippiz app (Qt Multimedia)."""
from __future__ import annotations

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
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from .. import config, library, paths, player_state, player_utils, winutil
from . import theme

PLAYBACK_SPEEDS = player_utils.PLAYBACK_SPEEDS
DEFAULT_PLAYBACK_SPEED = player_utils.DEFAULT_PLAYBACK_SPEED
FALLBACK_FPS = player_utils.FALLBACK_FPS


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
            self.signals.finished.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(result, "")


_KEY_NAMES = {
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
}
for _letter in range(ord("A"), ord("Z") + 1):
    _KEY_NAMES[_letter] = chr(_letter)
for _digit in range(ord("0"), ord("9") + 1):
    _KEY_NAMES[_digit] = chr(_digit)
for _number in range(1, 13):
    _KEY_NAMES[int(getattr(Qt.Key, f"Key_F{_number}"))] = f"F{_number}"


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

        self._probe_media_info()
        self._read_preferences(self._cfg)

        self.setWindowTitle(f"{theme.active_app_name()} — {self.clip_path.name}")
        self.setWindowIcon(theme.app_icon())
        self.resize(self._windowed_size[0], self._windowed_size[1])
        self.setMinimumSize(config.PLAYER_MIN_WIDTH, config.PLAYER_MIN_HEIGHT)

        self.setObjectName("playerWindow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(11)

        # Header: brand + clip title + media badge.
        header = QHBoxLayout()
        header.setSpacing(12)
        brand_col = QVBoxLayout()
        brand_col.setSpacing(1)
        self._brand_label = QLabel(
            f"{theme.active_app_name().upper()}  ·  PLAYER", self
        )
        self._brand_label.setObjectName("playerBrand")
        brand_col.addWidget(self._brand_label)
        self._title_label = QLabel(self.clip_path.name, self)
        self._title_label.setObjectName("playerTitle")
        brand_col.addWidget(self._title_label)
        header.addLayout(brand_col)
        header.addStretch(1)
        self._media_info_label = QLabel(self)
        self._media_info_label.setObjectName("playerMeta")
        self._media_info_label.setWordWrap(True)
        self._media_info_label.setMaximumWidth(470)
        self._media_info_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        header.addWidget(self._media_info_label)
        layout.addLayout(header)

        # Stage: rounded glass frame with the video and centered play overlay.
        stage = QFrame(self)
        stage.setObjectName("playerStage")
        stage_layout = QGridLayout(stage)
        stage_layout.setContentsMargins(7, 7, 7, 7)
        self._video = QVideoWidget(stage)
        self._video.setMinimumSize(480, 270)
        self._video.setStyleSheet("background-color: #000000; border-radius: 11px;")
        stage_layout.addWidget(self._video, 0, 0)
        self._stage_play_btn = QPushButton("▶", stage)
        self._stage_play_btn.setObjectName("stagePlayButton")
        self._stage_play_btn.setToolTip("Play")
        self._stage_play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stage_play_btn.clicked.connect(self._toggle_play)
        stage_layout.addWidget(
            self._stage_play_btn, 0, 0, Qt.AlignmentFlag.AlignCenter
        )
        layout.addWidget(stage, 1)

        self._status_label = QLabel("", self)
        self._status_label.setObjectName("playerStatus")
        self._status_label.setWordWrap(True)
        self._status_label.setStyleSheet("color: #fb7185;")
        self._status_label.setVisible(False)
        layout.addWidget(self._status_label)

        # Control bar.
        control_bar = QFrame(self)
        control_bar.setObjectName("controlBar")
        controls = QVBoxLayout(control_bar)
        controls.setContentsMargins(14, 11, 14, 11)
        controls.setSpacing(9)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(11)
        self._time_label = QLabel("0:00 / 0:00", self)
        self._time_label.setObjectName("playerTime")
        self._time_label.setMinimumWidth(86)
        seek_row.addWidget(self._time_label)
        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setObjectName("playerSeek")
        self._slider.setRange(0, 0)
        self._slider.sliderMoved.connect(self._on_slider_moved)
        self._slider.sliderReleased.connect(self._on_slider_released)
        seek_row.addWidget(self._slider, 1)
        controls.addLayout(seek_row)

        transport = QHBoxLayout()
        transport.setSpacing(6)
        self._skip_back_btn = QPushButton("−10s", self)
        self._skip_back_btn.setObjectName("playerButton")
        self._skip_back_btn.clicked.connect(lambda: self._skip(-10.0))
        transport.addWidget(self._skip_back_btn)

        self._frame_back_btn = QPushButton("◀|", self)
        self._frame_back_btn.setObjectName("playerButton")
        self._frame_back_btn.setToolTip("Previous frame")
        self._frame_back_btn.clicked.connect(lambda: self._step_frame(-1))
        transport.addWidget(self._frame_back_btn)

        self._play_btn = QPushButton("Play", self)
        self._play_btn.setObjectName("playerPrimary")
        self._play_btn.setMinimumWidth(82)
        self._play_btn.clicked.connect(self._toggle_play)
        transport.addWidget(self._play_btn)

        self._frame_forward_btn = QPushButton("|▶", self)
        self._frame_forward_btn.setObjectName("playerButton")
        self._frame_forward_btn.setToolTip("Next frame")
        self._frame_forward_btn.clicked.connect(lambda: self._step_frame(1))
        transport.addWidget(self._frame_forward_btn)

        self._skip_forward_btn = QPushButton("+10s", self)
        self._skip_forward_btn.setObjectName("playerButton")
        self._skip_forward_btn.clicked.connect(lambda: self._skip(10.0))
        transport.addWidget(self._skip_forward_btn)

        self._speed_btn = QPushButton(
            player_utils.format_playback_speed(self._speed), self
        )
        self._speed_btn.setObjectName("playerButton")
        self._speed_btn.setToolTip("Playback speed (click to cycle)")
        self._speed_btn.clicked.connect(self._cycle_speed)
        transport.addWidget(self._speed_btn)

        self._loop_btn = QPushButton("Loop", self)
        self._loop_btn.setObjectName("playerButton")
        self._loop_btn.setCheckable(True)
        self._loop_btn.setChecked(self._loop)
        self._loop_btn.setToolTip("Loop playback")
        self._loop_btn.clicked.connect(self._on_loop_toggled)
        transport.addWidget(self._loop_btn)
        transport.addStretch(1)

        self._save_frame_btn = QPushButton("Save frame", self)
        self._save_frame_btn.setObjectName("playerButton")
        self._save_frame_btn.setToolTip("Save the current frame as JPEG")
        self._save_frame_btn.clicked.connect(self._save_frame)
        transport.addWidget(self._save_frame_btn)

        self._fullscreen_btn = QPushButton("Fullscreen", self)
        self._fullscreen_btn.setObjectName("playerButton")
        self._fullscreen_btn.setToolTip("Fullscreen")
        self._fullscreen_btn.clicked.connect(self._toggle_fullscreen)
        transport.addWidget(self._fullscreen_btn)
        controls.addLayout(transport)

        secondary = QHBoxLayout()
        secondary.setSpacing(7)
        volume_icon = QLabel("Vol", self)
        volume_icon.setObjectName("dialogHint")
        secondary.addWidget(volume_icon)
        self._volume_slider = QSlider(Qt.Orientation.Horizontal, self)
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setFixedWidth(120)
        self._volume_slider.setValue(self._volume)
        self._volume_slider.setToolTip(f"Volume: {self._volume}%")
        self._volume_slider.valueChanged.connect(self._on_volume_changed)
        secondary.addWidget(self._volume_slider)
        self._volume_label = QLabel(f"{self._volume}%", self)
        self._volume_label.setMinimumWidth(34)
        self._volume_label.setObjectName("playerMeta")
        secondary.addWidget(self._volume_label)

        self._mute_btn = QPushButton("Unmute" if self._muted else "Mute", self)
        self._mute_btn.setObjectName("playerButton")
        self._mute_btn.setCheckable(True)
        self._mute_btn.setChecked(self._muted)
        self._mute_btn.clicked.connect(self._on_mute_clicked)
        secondary.addWidget(self._mute_btn)
        secondary.addStretch(1)
        self._open_btn = QPushButton("Open externally", self)
        self._open_btn.setObjectName("playerButton")
        self._open_btn.clicked.connect(self._open_external)
        secondary.addWidget(self._open_btn)
        controls.addLayout(secondary)
        layout.addWidget(control_bar)

        self._audio = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoOutput(self._video)
        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(self._on_duration)
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.mediaStatusChanged.connect(self._on_media_status)
        self._player.errorOccurred.connect(self._on_error)

        self._apply_widget_preferences()
        self._update_hotkey_tooltips()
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

        self._player.setPlaybackRate(float(self._speed))
        self._player.setSource(QUrl.fromLocalFile(str(self.clip_path)))
        if self._fullscreen:
            QTimer.singleShot(0, self._restore_fullscreen)
        QTimer.singleShot(200, self._begin_initial_playback)

    def refresh_theme_branding(self) -> None:
        app_name = theme.active_app_name()
        self.setWindowTitle(f"{app_name} — {self.clip_path.name}")
        self.setWindowIcon(theme.app_icon())
        if hasattr(self, "_brand_label"):
            self._brand_label.setText(f"{app_name.upper()}  ·  PLAYER")
        self.update()

    # --------------------------------------------------------- preferences
    def _probe_media_info(self) -> None:
        try:
            info = player_utils.probe_media(
                self.clip_path, timeout=5.0
            )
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
            self._media_info_text = (
                player_utils.format_media_info(info) or "Media info unavailable"
            )

    def _read_preferences(self, cfg: dict) -> None:
        self._volume = max(
            0, min(100, config._clamp_int(cfg.get("player_volume"), 100, 0, 100))
        )
        self._muted = bool(cfg.get("player_muted", False))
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
        self._media_info_label.setText(self._media_info_text)
        self._audio.setVolume(self._volume / 100.0)
        self._audio.setMuted(bool(self._muted))
        self._volume_slider.blockSignals(True)
        self._volume_slider.setValue(self._volume)
        self._volume_slider.blockSignals(False)
        self._volume_slider.setToolTip(f"Volume: {self._volume}%")
        self._volume_label.setText(f"{self._volume}%")
        self._mute_btn.blockSignals(True)
        self._mute_btn.setChecked(bool(self._muted))
        self._mute_btn.blockSignals(False)
        self._mute_btn.setText("Unmute" if self._muted else "Mute")
        self._fullscreen_btn.setText(
            "Exit fullscreen" if self._fullscreen else "Fullscreen"
        )
        self._speed_btn.setText(player_utils.format_playback_speed(self._speed))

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
        self._skip_back_btn.setToolTip(
            "Back 10 seconds" + self._shortcut_hint("skip_back")
        )
        self._skip_forward_btn.setToolTip(
            "Forward 10 seconds" + self._shortcut_hint("skip_forward")
        )
        self._play_btn.setToolTip(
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

    def reload_preferences(self, cfg: Optional[dict] = None) -> None:
        cfg = cfg if cfg is not None else config.load_config(self._config_path)
        self._cfg = cfg
        self._read_preferences(cfg)
        self._apply_widget_preferences()
        self._update_hotkey_tooltips()

    def _update_config(self, **updates) -> None:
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
        if self._closing or self._initial_playback_started:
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
        self._time_label.setText(
            f"{format_clock(self._duration_ms)} / {format_clock(self._duration_ms)}"
        )
        self._play_btn.setText("Play")
        self._stage_play_btn.setText("▶")
        self._stage_play_btn.setVisible(True)
        player_state.clear_position(self.clip_path, self._positions_path)

    def _on_position(self, position: int) -> None:
        self._position_ms = max(0, int(position))
        if not self._slider.isSliderDown():
            self._slider.blockSignals(True)
            self._slider.setValue(min(self._position_ms, self._duration_ms or self._position_ms))
            self._slider.blockSignals(False)
        self._update_time_label()
        if self._playing and time.monotonic() - self._last_position_save >= 5.0:
            self._remember_position()

    def _update_time_label(self) -> None:
        self._time_label.setText(
            f"{format_clock(self._position_ms)} / {format_clock(self._duration_ms)}"
        )

    def _on_slider_moved(self, value: int) -> None:
        self._position_ms = max(0, int(value))
        self._time_label.setText(
            f"{format_clock(self._position_ms)} / {format_clock(self._duration_ms)}"
        )
        self._player.setPosition(int(value))

    def _on_slider_released(self) -> None:
        value = int(self._slider.value())
        self._position_ms = value
        self._player.setPosition(value)
        self._remember_position()

    def _on_state(self, state) -> None:
        self._playing = (
            state == QMediaPlayer.PlaybackState.PlayingState
        )
        self._play_btn.setText("Pause" if self._playing else "Play")
        self._stage_play_btn.setVisible(not self._playing)
        self._update_hotkey_tooltips()
        if not self._playing and self._initial_playback_started:
            self._remember_position()

    def _on_error(self, *args) -> None:
        detail = " ".join(str(arg) for arg in args if arg not in (None, ""))
        self._media_error = detail or "playback error"
        self._status_label.setStyleSheet("color: #e06c75;")
        self._status_label.setText(
            "Could not play this clip in the built-in player"
            + (f": {detail}" if detail else "")
            + ". Try Open externally."
        )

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
        speed = player_utils.next_playback_speed(self._speed)
        self._speed = speed
        self._player.setPlaybackRate(float(speed))
        self._speed_btn.setText(player_utils.format_playback_speed(speed))
        self._speed_btn.setToolTip(
            f"Playback speed: {player_utils.format_playback_speed(speed)} "
            "(click to cycle)"
        )

    def _set_speed(self, speed: float) -> None:
        try:
            value = float(speed)
        except (TypeError, ValueError):
            return
        if value not in PLAYBACK_SPEEDS:
            return
        self._speed = value
        self._player.setPlaybackRate(value)
        self._speed_btn.setText(player_utils.format_playback_speed(value))

    def _on_loop_toggled(self, checked: bool | None = None) -> None:
        self._loop = (
            bool(checked) if checked is not None else self._loop_btn.isChecked()
        )
        self._loop_btn.setText("Loop: on" if self._loop else "Loop")

    def _on_volume_changed(self, value: int) -> None:
        volume = max(0, min(100, int(value)))
        self._volume = volume
        self._audio.setVolume(volume / 100.0)
        self._volume_slider.setToolTip(f"Volume: {volume}%")
        self._volume_label.setText(f"{volume}%")
        self._update_config(player_volume=volume)

    def _on_mute_clicked(self, checked: bool) -> None:
        self._set_muted(bool(checked))

    def _set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self._audio.setMuted(self._muted)
        self._mute_btn.blockSignals(True)
        self._mute_btn.setChecked(self._muted)
        self._mute_btn.blockSignals(False)
        self._mute_btn.setText("Unmute" if self._muted else "Mute")
        self._update_hotkey_tooltips()
        self._update_config(player_muted=self._muted)

    def _toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self._fullscreen = False
            self.showNormal()
            self.resize(*self._windowed_size)
            self._fullscreen_btn.setText("Fullscreen")
        else:
            if self.isVisible() and not self.isFullScreen():
                width = max(self.width(), config.PLAYER_MIN_WIDTH)
                height = max(self.height(), config.PLAYER_MIN_HEIGHT)
                self._windowed_size = (width, height)
            self._fullscreen = True
            self.showFullScreen()
            self._fullscreen_btn.setText("Exit fullscreen")
        self._update_hotkey_tooltips()
        self._update_config(player_fullscreen=self._fullscreen)

    def _restore_fullscreen(self) -> None:
        if self._closing or not self._fullscreen:
            return
        self.showFullScreen()
        self._fullscreen_btn.setText("Exit fullscreen")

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
            width = max(config.PLAYER_MIN_WIDTH, min(config.PLAYER_MAX_WIDTH, self.width()))
            height = max(config.PLAYER_MIN_HEIGHT, min(config.PLAYER_MAX_HEIGHT, self.height()))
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
            self._skip(-10.0)
        elif action == "skip_forward":
            self._skip(10.0)
        elif action == "mute":
            self._set_muted(not self._muted)
        elif action == "fullscreen":
            self._toggle_fullscreen()
        elif action == "jump_start":
            self._set_position_ms(0)
            self._remember_position()
        elif action == "jump_end":
            self._set_position_ms(self._duration_ms)
            self._remember_position()

    # ------------------------------------------------------------ frame UI
    def _save_frame(self) -> None:
        if self._saving_frame:
            return
        if not self.clip_path.is_file():
            self._status_label.setStyleSheet("color: #e06c75;")
            self._status_label.setText("Clip file no longer exists.")
            return
        self._saving_frame = True
        self._save_frame_btn.setEnabled(False)
        self._status_label.setStyleSheet("color: #8fa3bf;")
        self._status_label.setText("Saving frame…")
        self._status_label.setVisible(True)
        position = self._position_ms / 1000.0
        if self._duration_ms > 0:
            # At the exact end (or after playback finishes) ffmpeg has no
            # frame; clamp just inside the final frame so Save frame works.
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
        self._save_frame_btn.setEnabled(True)
        if self._closing:
            return
        if error or result is None:
            self._status_label.setStyleSheet("color: #fb7185;")
            self._status_label.setText(
                f"Could not save frame: {error or 'unknown error'}"
            )
            self._status_label.setVisible(True)
        else:
            self._last_saved_frame = Path(result)
            self._status_label.setStyleSheet("color: #34d399;")
            self._status_label.setText(f"Frame saved: {Path(result).name}")
            self._status_label.setVisible(True)

    def _open_external(self) -> None:
        try:
            winutil.open_path(self.clip_path)
        except OSError as exc:
            self._status_label.setStyleSheet("color: #fb7185;")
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
            for timer in (self._position_timer, self._geometry_timer):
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
