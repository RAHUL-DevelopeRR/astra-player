"""
Astra Player - Logging System

Structured, multi-sink logging with:
  • Console output (colorized)
  • Rotating file logs
  • Per-module loggers
  • Performance timing utilities
"""

from __future__ import annotations

import logging
import sys
import time
from functools import wraps
from logging.handlers import RotatingFileHandler
from typing import Any, Callable

from astra_player.utils.config import _LOG_DIR, ensure_directories

# ─── Constants ────────────────────────────────────────────────────────────────

_LOG_FORMAT = "%(asctime)s │ %(levelname)-8s │ %(name)-25s │ %(message)s"
_LOG_DATE_FMT = "%Y-%m-%d %H:%M:%S"
_MAX_LOG_SIZE = 10 * 1024 * 1024  # 10 MB
_BACKUP_COUNT = 5

# ANSI colour codes for console
_COLORS = {
    "DEBUG": "\033[36m",     # cyan
    "INFO": "\033[32m",      # green
    "WARNING": "\033[33m",   # yellow
    "ERROR": "\033[31m",     # red
    "CRITICAL": "\033[35m",  # magenta
}
_RESET = "\033[0m"


# ─── Colored formatter ───────────────────────────────────────────────────────

class ColoredFormatter(logging.Formatter):
    """Logging formatter that injects ANSI colours per level."""

    def format(self, record: logging.LogRecord) -> str:
        color = _COLORS.get(record.levelname, "")
        record.levelname = f"{color}{record.levelname}{_RESET}"
        return super().format(record)


# ─── Setup ────────────────────────────────────────────────────────────────────

_initialized = False


def setup_logging(level: int = logging.DEBUG, console: bool = True, filename: str = "astra_player.log") -> None:
    """Initialize the logging subsystem.

    Args:
        level: Root logging level.
        console: If True, attach a colorized console handler.
    """
    global _initialized
    if _initialized:
        return
    _initialized = True

    ensure_directories()

    root = logging.getLogger("astra")
    root.setLevel(level)
    root.propagate = False

    # ── File handler (rotating) ──────────────────────────────────────────
    log_file = _LOG_DIR / filename
    file_handler = RotatingFileHandler(
        log_file, maxBytes=_MAX_LOG_SIZE, backupCount=_BACKUP_COUNT, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_LOG_FORMAT, _LOG_DATE_FMT))
    root.addHandler(file_handler)

    # ── Console handler ──────────────────────────────────────────────────
    if console:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(ColoredFormatter(_LOG_FORMAT, _LOG_DATE_FMT))
        root.addHandler(console_handler)

    root.info("Logging initialized → %s", log_file)


def get_logger(name: str) -> logging.Logger:
    """Get a child logger under the 'astra' namespace.

    Args:
        name: Module/component name (e.g. "pipeline.controller").

    Returns:
        A configured logger instance.
    """
    return logging.getLogger(f"astra.{name}")


# ─── Performance timer ────────────────────────────────────────────────────────

class PerfTimer:
    """Context manager for timing code blocks.

    Usage:
        with PerfTimer("whisper_inference") as t:
            result = model.transcribe(audio)
        print(t.elapsed_ms)
    """

    def __init__(self, label: str, logger_name: str = "astra.perf") -> None:
        self.label = label
        self._logger = logging.getLogger(logger_name)
        self._start: float = 0.0
        self.elapsed_ms: float = 0.0

    def __enter__(self) -> PerfTimer:
        self._start = time.perf_counter()
        return self

    def __exit__(self, *args: Any) -> None:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1000.0
        self._logger.debug("[PERF] %s → %.1f ms", self.label, self.elapsed_ms)


def timed(label: str | None = None) -> Callable:
    """Decorator that logs execution time of a function.

    Args:
        label: Custom label; defaults to function name.
    """
    def decorator(fn: Callable) -> Callable:
        _label = label or fn.__qualname__

        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with PerfTimer(_label):
                return fn(*args, **kwargs)

        return wrapper
    return decorator
