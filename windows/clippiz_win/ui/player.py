"""Built-in clip player for the Windows Clippiz app (Qt Multimedia)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from .. import winutil


def format_clock(milliseconds: int) -> str:
    total = max(0, int(milliseconds) // 1000)
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


class PlayerWindow(QDialog):
    def __init__(self, clip_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.clip_path = Path(clip_path)
        self._duration_ms = 0
        self.setWindowTitle(f"Clippiz — {self.clip_path.name}")
        self.resize(960, 620)
        self.setMinimumSize(640, 420)

        layout = QVBoxLayout(self)
        self._video = QVideoWidget(self)
        self._video.setMinimumSize(600, 340)
        self._video.setStyleSheet("background-color: #000000;")
        layout.addWidget(self._video, 1)

        self._status_label = QLabel("", self)
        self._status_label.setStyleSheet("color: #e06c75;")
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        controls = QHBoxLayout()
        self._play_btn = QPushButton("Play", self)
        self._play_btn.clicked.connect(self._toggle_play)
        controls.addWidget(self._play_btn)

        self._time_label = QLabel("0:00 / 0:00", self)
        controls.addWidget(self._time_label)

        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(0, 0)
        self._slider.sliderMoved.connect(self._on_slider_moved)
        self._slider.sliderReleased.connect(self._on_slider_released)
        controls.addWidget(self._slider, 1)

        self._mute_btn = QPushButton("Mute", self)
        self._mute_btn.setCheckable(True)
        self._mute_btn.toggled.connect(self._on_mute)
        controls.addWidget(self._mute_btn)

        self._open_btn = QPushButton("Open externally", self)
        self._open_btn.clicked.connect(self._open_external)
        controls.addWidget(self._open_btn)
        layout.addLayout(controls)

        self._audio = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoOutput(self._video)
        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(self._on_duration)
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.errorOccurred.connect(self._on_error)

        self._player.setSource(QUrl.fromLocalFile(str(self.clip_path)))
        QTimer.singleShot(0, self._player.play)

    def _toggle_play(self) -> None:
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def _on_position(self, position: int) -> None:
        if not self._slider.isSliderDown():
            self._slider.setValue(int(position))
        self._time_label.setText(
            f"{format_clock(position)} / {format_clock(self._duration_ms)}"
        )

    def _on_duration(self, duration: int) -> None:
        self._duration_ms = max(0, int(duration))
        self._slider.setRange(0, self._duration_ms)
        self._time_label.setText(
            f"{format_clock(self._player.position())} / {format_clock(self._duration_ms)}"
        )

    def _on_slider_moved(self, value: int) -> None:
        self._player.setPosition(int(value))

    def _on_slider_released(self) -> None:
        self._player.setPosition(int(self._slider.value()))

    def _on_state(self, state) -> None:
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._play_btn.setText("Pause")
        else:
            self._play_btn.setText("Play")

    def _on_mute(self, checked: bool) -> None:
        self._audio.setMuted(bool(checked))
        self._mute_btn.setText("Unmute" if checked else "Mute")

    def _on_error(self, *args) -> None:
        detail = " ".join(str(arg) for arg in args if arg not in (None, ""))
        self._status_label.setText(
            "Could not play this clip in the built-in player"
            + (f": {detail}" if detail else "")
            + ". Try Open externally."
        )

    def _open_external(self) -> None:
        try:
            winutil.open_path(self.clip_path)
        except OSError as exc:
            self._status_label.setText(f"Could not open the clip: {exc}")

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        try:
            self._player.stop()
            self._player.setSource(QUrl())
        except Exception:
            pass
        super().closeEvent(event)
