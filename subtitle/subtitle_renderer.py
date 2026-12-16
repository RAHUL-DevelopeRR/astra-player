"""
Astra Player - Subtitle Renderer

Netflix-style subtitle rendering as a Qt overlay on top of the video widget.
Subtitles are rendered as an independent GUI layer — NOT composited into
the video frames — so they are always crisp at display DPI regardless of
video resolution.

Features:
  • Animated fade-in/fade-out transitions
  • Configurable font, size, colors
  • Background box with adjustable opacity
  • Event captions in brackets: (Applause), (Music)
  • Translation display below primary text
  • Karaoke-style word highlighting (optional)
"""

from __future__ import annotations

from PySide6.QtCore import (
    Qt, QPropertyAnimation, QEasingCurve,
)
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QGraphicsOpacityEffect

from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.utils.config import get_config
from astra_player.utils.logger import get_logger

logger = get_logger("subtitle.renderer")


class SubtitleLabel(QLabel):
    """A styled label for displaying subtitle text with background."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = get_config()

        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)

        # Opacity effect for fade animations
        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity_effect)

        self._apply_style()

    def _apply_style(self) -> None:
        """Apply subtitle styling from config."""
        cfg = self._config.playback
        bg_alpha = int(cfg.subtitle_bg_opacity * 255)

        self.setStyleSheet(f"""
            QLabel {{
                color: #FFFFFF;
                background-color: rgba(0, 0, 0, {bg_alpha});
                border-radius: 6px;
                padding: 8px 16px;
                font-family: "{cfg.subtitle_font_family}";
                font-size: {cfg.subtitle_font_size}px;
                font-weight: 500;
            }}
        """)

    def heightForWidth(self, width: int) -> int:
        """Measure wrapping at the width used by the centered layout."""
        return super().heightForWidth(min(width, self.sizeHint().width()))

    def set_font_size(self, size: int) -> None:
        """Update font size dynamically."""
        self._config.playback.subtitle_font_size = size
        self._apply_style()

    @property
    def opacity(self) -> float:
        return self._opacity_effect.opacity()

    @opacity.setter
    def opacity(self, value: float) -> None:
        self._opacity_effect.setOpacity(value)


class EventLabel(QLabel):
    """A styled label for audio event captions (italic, smaller)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.setStyleSheet("""
            QLabel {
                color: #B0BEC5;
                background-color: rgba(0, 0, 0, 160);
                border-radius: 4px;
                padding: 4px 12px;
                font-size: 16px;
                font-style: italic;
            }
        """)


class TranslationLabel(QLabel):
    """A styled label for translated text (lighter, below primary)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)

        self.setStyleSheet("""
            QLabel {
                color: #90CAF9;
                background-color: rgba(0, 0, 0, 140);
                border-radius: 4px;
                padding: 4px 12px;
                font-size: 18px;
            }
        """)


class SubtitleRenderer(QWidget):
    """Composite subtitle overlay widget.

    Positioned at the bottom of the video area, renders:
      1. Primary subtitle text (speech-to-text)
      2. Event caption (if non-speech events detected)
      3. Translation text (if translation enabled)

    Animations:
      • Fade-in when new cue appears
      • Fade-out when cue expires
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = get_config()

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        # Layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 0, 40, 30)
        layout.setSpacing(4)
        layout.addStretch()

        # Labels
        self._event_label = EventLabel(self)
        self._subtitle_label = SubtitleLabel(self)
        self._translation_label = TranslationLabel(self)

        layout.addWidget(self._event_label, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._subtitle_label, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._translation_label, alignment=Qt.AlignmentFlag.AlignCenter)

        # Initially hidden
        self._event_label.hide()
        self._subtitle_label.hide()
        self._translation_label.hide()

        # Animation
        self._fade_in_anim: QPropertyAnimation | None = None
        self._fade_out_anim: QPropertyAnimation | None = None

        # Current state
        self._current_cue: DsrtCue | None = None
        self._current_language: str | None = None

    def update_subtitle(self, cue: DsrtCue | None, language: str | None = None) -> None:
        """Update the displayed subtitle.

        Args:
            cue: The active DsrtCue, or None to clear.
            language: Translation language to display (or None for original).
        """
        if cue is None:
            self._clear_subtitle()
            return

        # Avoid redundant updates
        if (self._current_cue
                and self._current_cue.start == cue.start
                and self._current_cue.text == cue.text
                and self._current_language == language):
            return

        self._current_cue = cue
        self._current_language = language

        # Primary text
        if cue.text.strip():
            self._subtitle_label.setText(cue.text)
            self._subtitle_label.show()
            self._fade_in(self._subtitle_label)
        else:
            self._subtitle_label.hide()

        # Event caption
        non_speech_events = [
            e for e in cue.events if e.lower() not in ("speech",)
        ]
        if non_speech_events:
            event_text = " | ".join(f"({e})" for e in non_speech_events)
            self._event_label.setText(event_text)
            self._event_label.show()
        else:
            self._event_label.hide()

        # Translation
        if language and language in cue.translation:
            self._translation_label.setText(cue.translation[language])
            self._translation_label.show()
        else:
            self._translation_label.hide()

    def _clear_subtitle(self) -> None:
        """Fade out and hide all subtitle labels."""
        if self._current_cue is None:
            return

        self._current_cue = None
        self._current_language = None

        self._subtitle_label.hide()
        self._event_label.hide()
        self._translation_label.hide()

    def _fade_in(self, label: SubtitleLabel) -> None:
        """Animate a label fading in."""
        label.opacity = 0.0
        label.show()

        self._fade_in_anim = QPropertyAnimation(
            label._opacity_effect, b"opacity"
        )
        self._fade_in_anim.setDuration(150)
        self._fade_in_anim.setStartValue(0.0)
        self._fade_in_anim.setEndValue(1.0)
        self._fade_in_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_in_anim.start()

    def _fade_out(self, label: SubtitleLabel) -> None:
        """Animate a label fading out."""
        self._fade_out_anim = QPropertyAnimation(
            label._opacity_effect, b"opacity"
        )
        self._fade_out_anim.setDuration(200)
        self._fade_out_anim.setStartValue(1.0)
        self._fade_out_anim.setEndValue(0.0)
        self._fade_out_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._fade_out_anim.finished.connect(label.hide)
        self._fade_out_anim.start()

    def set_visible_subtitle(self, visible: bool) -> None:
        """Toggle subtitle visibility."""
        if not visible:
            self._subtitle_label.hide()
            self._event_label.hide()
            self._translation_label.hide()
        elif self._current_cue:
            self._subtitle_label.show()

    def set_font_size(self, size: int) -> None:
        """Update subtitle font size."""
        self._subtitle_label.set_font_size(size)
