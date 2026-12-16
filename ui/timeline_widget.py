"""
Astra Player - AI Timeline Widget

Horizontal timeline visualization showing:
  • Color-coded bars for audio event types (speech, music, silence)
  • Scene boundaries as vertical markers
  • Playback position indicator
  • Clickable navigation (click to seek)
  • Hover tooltip with event info

Color scheme:
  • Speech    → #4CAF50 (green)
  • Music     → #FF9800 (orange)
  • Silence   → #37474F (dark gray)
  • Applause  → #E91E63 (pink)
  • Laughter  → #FFEB3B (yellow)
  • Effects   → #9C27B0 (purple)
  • Unknown   → #546E7A (gray)
"""

from __future__ import annotations
from typing import Any

from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QMouseEvent, QPaintEvent,
    QLinearGradient,
)
from PySide6.QtWidgets import QWidget, QToolTip

from astra_player.events.event_index import EventIndex
from astra_player.core.media_engine import SceneBoundary
from astra_player.utils.logger import get_logger

logger = get_logger("ui.timeline")

# ─── Event color map ─────────────────────────────────────────────────────────

EVENT_COLORS: dict[str, QColor] = {
    "speech": QColor("#4CAF50"),
    "music": QColor("#FF9800"),
    "musical instrument": QColor("#FF9800"),
    "singing": QColor("#FF9800"),
    "silence": QColor("#37474F"),
    "applause": QColor("#E91E63"),
    "cheering": QColor("#E91E63"),
    "laughter": QColor("#FFEB3B"),
    "explosion": QColor("#F44336"),
    "gunshot, gunfire": QColor("#F44336"),
    "crowd": QColor("#CE93D8"),
    "unknown": QColor("#546E7A"),
}


def _get_event_color(event_name: str) -> QColor:
    """Get the display color for an event type."""
    return EVENT_COLORS.get(event_name.lower(), EVENT_COLORS["unknown"])


class TimelineWidget(QWidget):
    """AI-powered timeline showing audio event segments.

    Displays a horizontal bar divided into colored segments based on
    YAMNet audio event detection. Also shows scene boundaries and the
    current playback position.

    Signals:
        seek_requested(float): User clicked on timeline (time in seconds).
    """

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(40)
        self.setMaximumHeight(60)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

        self._buffer = 0
        self._duration_sec: float = 0.0
        self._position_sec: float = 0.0
        self._event_index: EventIndex | None = None
        self._scenes: list[SceneBoundary] = []
        self._hover_time: float = -1.0

        # Cached segments for efficient painting
        self._segments: list[tuple[float, float, str]] = []  # (start, end, event)

    def set_duration(self, duration_sec: float) -> None:
        """Set the total media duration.

        Args:
            duration_sec: Total duration in seconds.
        """
        self._segments.clear()
        self._scenes.clear()
        self._duration_sec = duration_sec
        self.update()

    def set_buffer(self,end):
        self._buffer = end
        self.update()

    def set_position(self, position_sec: float) -> None:
        """Update the playback position indicator.

        Args:
            position_sec: Current position in seconds.
        """
        self._position_sec = position_sec
        self.update()

    def set_event_index(self, event_index: EventIndex) -> None:
        """Set the event index for timeline visualization.

        Args:
            event_index: Populated EventIndex.
        """
        self._event_index = event_index
        self._rebuild_segments()
        self.update()

    def set_scenes(self, scenes: list[SceneBoundary]) -> None:
        """Set scene boundaries for marker display.

        Args:
            scenes: List of SceneBoundary objects.
        """
        self._scenes = scenes
        self.update()

    def add_event_segment(self, start: float, end: float, event_name: str) -> None:
        """Add a single event segment for display.

        Args:
            start: Segment start in seconds.
            end: Segment end in seconds.
            event_name: Event type name.
        """
        self._segments.append((start, end, event_name))
        self.update()

    def _rebuild_segments(self) -> None:
        """Rebuild the segment list from the event index."""
        if not self._event_index or self._duration_sec <= 0:
            return

        self._segments.clear()
        for event_type in self._event_index.event_types:
            ranges = self._event_index.query(event_type)
            for r in ranges:
                self._segments.append((r.start, r.end, event_type))

        # Sort by start time
        self._segments.sort(key=lambda s: s[0])

    def _time_to_x(self, time_sec: float) -> float:
        """Convert time in seconds to x pixel coordinate."""
        if self._duration_sec <= 0:
            return 0.0
        return (time_sec / self._duration_sec) * self.width()

    def _x_to_time(self, x: float) -> float:
        """Convert x pixel coordinate to time in seconds."""
        if self.width() <= 0:
            return 0.0
        return (x / self.width()) * self._duration_sec

    # ─── Painting ────────────────────────────────────────────────────────

    def paintEvent(self, event: QPaintEvent) -> None:
        """Render the timeline."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        # Background
        bg_gradient = QLinearGradient(0, 0, 0, h)
        bg_gradient.setColorAt(0, QColor("#1A1A2E"))
        bg_gradient.setColorAt(1, QColor("#16213E"))
        painter.fillRect(0, 0, w, h, bg_gradient)

        if self._duration_sec <= 0:
            painter.setPen(QColor("#546E7A"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No media loaded")
            painter.end()
            return

        bar_top = 8
        bar_height = h - 16

        if self._buffer > self._position_sec:
            left = self._time_to_x(self._position_sec)
            painter.fillRect(QRectF(left, 2, self._time_to_x(self._buffer)-left, 4), QColor("#4DD0E1"))
        # Draw event segments
        for start, end, event_name in self._segments:
            x1 = self._time_to_x(start)
            x2 = self._time_to_x(end)
            seg_w = max(2, x2 - x1)

            color = _get_event_color(event_name)
            painter.fillRect(
                QRectF(x1, bar_top, seg_w, bar_height),
                QBrush(color),
            )

        # Draw scene boundaries
        scene_pen = QPen(QColor("#FFFFFF80"), 1, Qt.PenStyle.DashLine)
        painter.setPen(scene_pen)
        for scene in self._scenes:
            x = self._time_to_x(scene.timestamp_sec)
            painter.drawLine(int(x), 0, int(x), h)

        # Draw playback position
        pos_x = self._time_to_x(self._position_sec)
        pos_pen = QPen(QColor("#00BCD4"), 2)
        painter.setPen(pos_pen)
        painter.drawLine(int(pos_x), 0, int(pos_x), h)

        # Position triangle
        painter.setBrush(QBrush(QColor("#00BCD4")))
        painter.setPen(Qt.PenStyle.NoPen)
        triangle = [
            QPointF(pos_x - 5, 0),
            QPointF(pos_x + 5, 0),
            QPointF(pos_x, 6),
        ]
        painter.drawPolygon(triangle)

        # Hover indicator
        if 0 <= self._hover_time <= self._duration_sec:
            hover_x = self._time_to_x(self._hover_time)
            hover_pen = QPen(QColor("#FFFFFF40"), 1)
            painter.setPen(hover_pen)
            painter.drawLine(int(hover_x), 0, int(hover_x), h)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Border
        painter.setPen(QPen(QColor("#37474F"), 1))
        painter.drawRect(0, 0, w - 1, h - 1)

        painter.end()

    # ─── Mouse events ────────────────────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Seek to clicked position."""
        if event.button() == Qt.MouseButton.LeftButton and self._duration_sec > 0:
            time_sec = self._x_to_time(event.position().x())
            time_sec = max(0, min(time_sec, self._duration_sec))
            self.seek_requested.emit(time_sec)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Show tooltip with time and event info on hover."""
        if self._duration_sec <= 0:
            return

        x = event.position().x()
        self._hover_time = self._x_to_time(x)
        self.update()

        # Build tooltip
        mins = int(self._hover_time // 60)
        secs = int(self._hover_time % 60)
        tooltip = f"{mins:02d}:{secs:02d}"

        # Find events at this time
        for start, end, event_name in self._segments:
            if start <= self._hover_time < end:
                tooltip += f" | {event_name}"
                break

        QToolTip.showText(event.globalPosition().toPoint(), tooltip, self)

    def leaveEvent(self, event: Any) -> None:
        """Clear hover state."""
        self._hover_time = -1.0
        self.update()
