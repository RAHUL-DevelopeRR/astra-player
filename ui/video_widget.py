"""
Astra Player - Video Widget

Custom video display widget using QVideoWidget with the subtitle
renderer overlay. Handles:
  • Video frame rendering via Qt Multimedia
  • Subtitle overlay positioning
  • Aspect ratio preservation
  • Fullscreen toggle
  • Drag-and-drop media loading
  • Double-click fullscreen
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal, QMimeData
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QMouseEvent, QKeyEvent
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QWidget, QVBoxLayout, QStackedLayout, QLabel

from astra_player.core.media_engine import ALL_MEDIA_EXTENSIONS
from astra_player.subtitle.subtitle_renderer import SubtitleRenderer
from astra_player.utils.logger import get_logger

logger = get_logger("ui.video")


class VideoWidget(QWidget):
    """Video display with integrated subtitle overlay.

    The video is rendered by QVideoWidget, with SubtitleRenderer
    positioned on top as a transparent overlay. This ensures subtitles
    are always crisp (rendered at display DPI, not video resolution).

    Signals:
        file_dropped(str): Emitted when a file is dragged onto the widget.
        fullscreen_toggled(bool): Emitted on fullscreen state change.
        double_clicked(): Emitted on double-click (for fullscreen toggle).
    """

    file_dropped = Signal(str)
    fullscreen_toggled = Signal(bool)
    double_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setMinimumSize(640, 360)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # Stacked layout: video underneath, subtitle overlay on top
        self._stacked = QStackedLayout(self)
        self._stacked.setStackingMode(QStackedLayout.StackingMode.StackAll)

        # Video widget (bottom layer)
        self._video_widget = QVideoWidget()
        self._video_widget.setStyleSheet("background-color: #000000;")

        # Subtitle overlay (top layer, transparent)
        self._subtitle_renderer = SubtitleRenderer()

        # Placeholder for when no media is loaded
        self._placeholder = QLabel("Drop media file here or use File → Open")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setStyleSheet("""
            QLabel {
                color: #78909C;
                font-size: 18px;
                font-weight: 300;
                background-color: #1A1A2E;
            }
        """)

        self._stacked.addWidget(self._video_widget)
        self._stacked.addWidget(self._subtitle_renderer)
        self._stacked.addWidget(self._placeholder)

        # Start with placeholder visible
        self._stacked.setCurrentWidget(self._placeholder)
        self._is_fullscreen = False
        self._media_loaded = False

    @property
    def video_output(self) -> QVideoWidget:
        """Access the underlying QVideoWidget for binding to QMediaPlayer."""
        return self._video_widget

    @property
    def subtitle_renderer(self) -> SubtitleRenderer:
        """Access the subtitle renderer for cue updates."""
        return self._subtitle_renderer

    def set_media_player(self, player: QMediaPlayer) -> None:
        """Bind a QMediaPlayer to this video widget.

        Args:
            player: The QMediaPlayer instance to display.
        """
        player.setVideoOutput(self._video_widget)
        logger.debug("Media player bound to video widget")

    def show_video(self) -> None:
        """Switch to video display mode (hide placeholder)."""
        self._media_loaded = True
        self._placeholder.hide()
        self._video_widget.show()
        self._subtitle_renderer.show()
        self._subtitle_renderer.raise_()

    def show_placeholder(self) -> None:
        """Switch to placeholder mode."""
        self._media_loaded = False
        self._video_widget.hide()
        self._subtitle_renderer.hide()
        self._placeholder.show()

    # ─── Fullscreen ──────────────────────────────────────────────────────

    def toggle_fullscreen(self) -> None:
        """Toggle fullscreen mode."""
        if self._is_fullscreen:
            self.exit_fullscreen()
        else:
            self.enter_fullscreen()

    def enter_fullscreen(self) -> None:
        """Enter fullscreen mode."""
        self._is_fullscreen = True
        self.fullscreen_toggled.emit(True)

    def exit_fullscreen(self) -> None:
        """Exit fullscreen mode."""
        self._is_fullscreen = False
        self.fullscreen_toggled.emit(False)

    @property
    def is_fullscreen(self) -> bool:
        return self._is_fullscreen

    # ─── Drag and Drop ───────────────────────────────────────────────────

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Accept drag if it contains media files."""
        mime = event.mimeData()
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    ext = Path(url.toLocalFile()).suffix.lower()
                    if ext in ALL_MEDIA_EXTENSIONS:
                        event.acceptProposedAction()
                        self.setStyleSheet("border: 2px solid #00BCD4;")
                        return
        event.ignore()

    def dragLeaveEvent(self, event: Any) -> None:
        """Reset border on drag leave."""
        self.setStyleSheet("")

    def dropEvent(self, event: QDropEvent) -> None:
        """Handle dropped media file."""
        self.setStyleSheet("")
        mime = event.mimeData()
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    file_path = url.toLocalFile()
                    ext = Path(file_path).suffix.lower()
                    if ext in ALL_MEDIA_EXTENSIONS:
                        logger.info("File dropped: %s", file_path)
                        self.file_dropped.emit(file_path)
                        event.acceptProposedAction()
                        return
        event.ignore()

    # ─── Mouse events ────────────────────────────────────────────────────

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Toggle fullscreen on double-click."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)

    def resizeEvent(self, event: Any) -> None:
        """Ensure subtitle overlay matches video size."""
        super().resizeEvent(event)
        self._subtitle_renderer.setGeometry(self.rect())
