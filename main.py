"""
Astra Player - Application Entry Point

Launches the AI-powered media player with:
  • Qt6 application initialization
  • Logging system setup
  • Configuration loading
  • Optional CLI arguments for file loading
  • Graceful error handling and shutdown

Usage:
    python -m astra_player.main                  # Launch empty
    python -m astra_player.main video.mp4        # Open a file
    python -m astra_player.main /path/to/folder  # Open folder playlist
"""

from __future__ import annotations

import sys
import signal
from pathlib import Path

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont

from astra_player.utils.logger import setup_logging, get_logger
from astra_player.utils.config import get_config, ensure_directories, APP_NAME
from astra_player.core.media_engine import ALL_MEDIA_EXTENSIONS
from astra_player.ui.main_window import MainWindow

logger = get_logger("main")


def main() -> int:
    """Application entry point.

    Returns:
        Exit code (0 = success).
    """
    # ── Initialize logging ───────────────────────────────────────────────
    setup_logging()
    logger.info("Starting %s", APP_NAME)

    # ── Ensure directories exist ─────────────────────────────────────────
    ensure_directories()

    # ── Load configuration ───────────────────────────────────────────────
    config = get_config()
    logger.info(
        "Config: Whisper=%s, YAMNet=%s, chunk=%.0fs, lookahead=%.0fs",
        config.whisper.model_size,
        "enabled" if config.yamnet.enabled else "disabled",
        config.audio.chunk_duration_sec,
        config.audio.lookahead_sec,
    )

    # ── Create Qt application ────────────────────────────────────────────
    # Enable high DPI support
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("AstraPlayer")
    app.setApplicationVersion("1.0.0")

    # Set default font
    font = QFont("Segoe UI", 10)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)

    # ── Global dark palette ──────────────────────────────────────────────
    app.setStyleSheet("""
        QToolTip {
            background-color: #1A1A2E;
            color: #CFD8DC;
            border: 1px solid #37474F;
            padding: 4px;
            font-size: 12px;
        }
        QScrollBar:vertical {
            background: #0F0F23;
            width: 8px;
            border: none;
        }
        QScrollBar::handle:vertical {
            background: #37474F;
            border-radius: 4px;
            min-height: 20px;
        }
        QScrollBar::add-line:vertical,
        QScrollBar::sub-line:vertical {
            height: 0px;
        }
        QScrollBar:horizontal {
            background: #0F0F23;
            height: 8px;
            border: none;
        }
        QScrollBar::handle:horizontal {
            background: #37474F;
            border-radius: 4px;
            min-width: 20px;
        }
    """)

    # ── Create main window ───────────────────────────────────────────────
    window = MainWindow()
    window.show()

    # ── Handle CLI arguments ─────────────────────────────────────────────
    args = sys.argv[1:]
    if args:
        target = Path(args[0])
        if target.is_file() and target.suffix.lower() in ALL_MEDIA_EXTENSIONS:
            logger.info("CLI: Opening file %s", target)
            window._load_file(str(target))
        elif target.is_dir():
            logger.info("CLI: Opening folder %s", target)
            files = sorted(
                p for p in target.iterdir()
                if p.suffix.lower() in ALL_MEDIA_EXTENSIONS
            )
            if files:
                window._playback.load_playlist([str(f) for f in files])
        else:
            logger.warning("CLI: Unsupported argument: %s", target)

    # ── Handle Ctrl+C gracefully ─────────────────────────────────────────
    signal.signal(signal.SIGINT, lambda *_: app.quit())

    # Run a timer to allow Python signal handling in Qt event loop
    from PySide6.QtCore import QTimer
    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(200)

    # ── Run application ──────────────────────────────────────────────────
    logger.info("Application ready")
    exit_code = app.exec()

    logger.info("Application exited with code %d", exit_code)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
