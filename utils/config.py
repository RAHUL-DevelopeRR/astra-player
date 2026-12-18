"""
Astra Player - Configuration Management

Centralized configuration system with JSON persistence, environment variable
overrides, and type-safe access. Stores recent files, user preferences,
AI model settings, and playback defaults.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

logger = logging.getLogger("astra.config")

# ─── Paths ────────────────────────────────────────────────────────────────────

APP_NAME = "AstraPlayer"
APP_VERSION = "1.0.0"

_CONFIG_DIR = Path.home() / ".astra_player"
_CONFIG_FILE = _CONFIG_DIR / "config.json"
_CACHE_DIR = _CONFIG_DIR / "cache"
_DSRT_CACHE_DIR = _CACHE_DIR / "dsrt"
_MODEL_CACHE_DIR = Path(os.environ.get("ASTRA_MODEL_DIR", _CACHE_DIR / "models"))
_LOG_DIR = _CONFIG_DIR / "logs"


def ensure_directories() -> None:
    """Create all required application directories."""
    for d in (_CONFIG_DIR, _CACHE_DIR, _DSRT_CACHE_DIR, _MODEL_CACHE_DIR, _LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ─── Data Classes ─────────────────────────────────────────────────────────────


@dataclass
class WhisperConfig:
    """Faster-Whisper model configuration."""
    model_size: str = "tiny.en"
    device: str = "auto"  # "auto", "cpu", "cuda"
    compute_type: str = "int8"
    language: str = "en"
    beam_size: int = 1
    vad_filter: bool = True
    word_timestamps: bool = True
    condition_on_previous_text: bool = False


@dataclass
class YAMNetConfig:
    """YAMNet audio event detection configuration."""
    confidence_threshold: float = 0.3
    top_k_events: int = 2
    enabled: bool = True


@dataclass
class TranslationConfig:
    """Argos Translate configuration."""
    enabled: bool = False
    source_lang: str = "en"
    target_langs: list[str] = field(default_factory=lambda: ["ta", "ja"])


@dataclass
class AudioConfig:
    """Audio processing parameters."""
    sample_rate: int = 16000
    channels: int = 1
    chunk_duration_sec: float = 8.0
    lookahead_sec: float = 30.0
    overlap_sec: float = 1.0


@dataclass
class PlaybackConfig:
    """Playback defaults."""
    volume: int = 80
    playback_rate: float = 1.0
    subtitle_font_size: int = 24
    subtitle_font_family: str = "Segoe UI"
    subtitle_bg_opacity: float = 0.7


@dataclass
class UIConfig:
    """UI preferences."""
    theme: str = "dark"
    window_width: int = 1280
    window_height: int = 720
    sidebar_visible: bool = True
    timeline_visible: bool = True
    recent_files_max: int = 20


@dataclass
class PipelineConfig:
    """AI pipeline thread configuration."""
    max_audio_queue_size: int = 50
    max_whisper_queue_size: int = 30
    max_yamnet_queue_size: int = 30
    max_subtitle_queue_size: int = 50
    worker_timeout_sec: float = 2.0
    enable_scene_detection: bool = True
    scene_threshold: float = 30.0


@dataclass
class AstraConfig:
    """Root configuration object."""
    whisper: WhisperConfig = field(default_factory=WhisperConfig)
    yamnet: YAMNetConfig = field(default_factory=YAMNetConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    playback: PlaybackConfig = field(default_factory=PlaybackConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    pipeline: PipelineConfig = field(default_factory=PipelineConfig)
    recent_files: list[str] = field(default_factory=list)

    # ── Serialization ────────────────────────────────────────────────────

    def to_dict(self) -> dict[str, Any]:
        """Serialize config to dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AstraConfig:
        """Deserialize config from dictionary with safe defaults."""
        cfg = cls()
        if "whisper" in data:
            cfg.whisper = WhisperConfig(**{
                k: v for k, v in data["whisper"].items()
                if k in WhisperConfig.__dataclass_fields__
            })
        if "yamnet" in data:
            cfg.yamnet = YAMNetConfig(**{
                k: v for k, v in data["yamnet"].items()
                if k in YAMNetConfig.__dataclass_fields__
            })
        if "translation" in data:
            cfg.translation = TranslationConfig(**{
                k: v for k, v in data["translation"].items()
                if k in TranslationConfig.__dataclass_fields__
            })
        if "audio" in data:
            cfg.audio = AudioConfig(**{
                k: v for k, v in data["audio"].items()
                if k in AudioConfig.__dataclass_fields__
            })
        if "playback" in data:
            cfg.playback = PlaybackConfig(**{
                k: v for k, v in data["playback"].items()
                if k in PlaybackConfig.__dataclass_fields__
            })
        if "ui" in data:
            cfg.ui = UIConfig(**{
                k: v for k, v in data["ui"].items()
                if k in UIConfig.__dataclass_fields__
            })
        if "pipeline" in data:
            cfg.pipeline = PipelineConfig(**{
                k: v for k, v in data["pipeline"].items()
                if k in PipelineConfig.__dataclass_fields__
            })
        if "recent_files" in data:
            cfg.recent_files = list(data["recent_files"])
        return cfg

    # ── Persistence ──────────────────────────────────────────────────────

    def save(self, path: Path | None = None) -> None:
        """Write configuration to disk."""
        target = path or _CONFIG_FILE
        ensure_directories()
        try:
            with open(target, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)
            logger.debug("Config saved → %s", target)
        except OSError as exc:
            logger.error("Failed to save config: %s", exc)

    @classmethod
    def load(cls, path: Path | None = None) -> AstraConfig:
        """Load configuration from disk, falling back to defaults."""
        target = path or _CONFIG_FILE
        if target.exists():
            try:
                with open(target, "r", encoding="utf-8") as f:
                    data = json.load(f)
                logger.debug("Config loaded ← %s", target)
                return cls.from_dict(data)
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Corrupt config file, using defaults: %s", exc)
        return cls()

    # ── Recent files ─────────────────────────────────────────────────────

    def add_recent_file(self, file_path: str) -> None:
        """Add a file to the recent list (deduplicates, LIFO)."""
        normalized = str(Path(file_path).resolve())
        if normalized in self.recent_files:
            self.recent_files.remove(normalized)
        self.recent_files.insert(0, normalized)
        self.recent_files = self.recent_files[: self.ui.recent_files_max]
        self.save()

    def clear_recent_files(self) -> None:
        """Clear the recent files list."""
        self.recent_files.clear()
        self.save()


# ─── Environment overrides ────────────────────────────────────────────────────

def apply_env_overrides(cfg: AstraConfig) -> AstraConfig:
    """Apply environment variable overrides to configuration.

    Supported variables:
        ASTRA_WHISPER_MODEL   → whisper.model_size
        ASTRA_WHISPER_DEVICE  → whisper.device
        ASTRA_WHISPER_LANG    → whisper.language
        ASTRA_CHUNK_SEC       → audio.chunk_duration_sec
        ASTRA_LOOKAHEAD_SEC   → audio.lookahead_sec
    """
    env_map: list[tuple[str, Any, str, type]] = [
        ("ASTRA_WHISPER_MODEL", cfg.whisper, "model_size", str),
        ("ASTRA_WHISPER_DEVICE", cfg.whisper, "device", str),
        ("ASTRA_WHISPER_LANG", cfg.whisper, "language", str),
        ("ASTRA_CHUNK_SEC", cfg.audio, "chunk_duration_sec", float),
        ("ASTRA_LOOKAHEAD_SEC", cfg.audio, "lookahead_sec", float),
    ]
    for env_key, obj, attr, conv in env_map:
        val = os.environ.get(env_key)
        if val is not None:
            try:
                setattr(obj, attr, conv(val))
                logger.info("ENV override: %s = %s", env_key, val)
            except (ValueError, TypeError) as exc:
                logger.warning("Invalid ENV %s=%s: %s", env_key, val, exc)
    return cfg


# ─── Singleton accessor ──────────────────────────────────────────────────────

_global_config: AstraConfig | None = None


def get_config() -> AstraConfig:
    """Return the global configuration singleton (lazy-loaded)."""
    global _global_config
    if _global_config is None:
        ensure_directories()
        _global_config = AstraConfig.load()
        _global_config = apply_env_overrides(_global_config)
        _global_config.whisper.language = _global_config.whisper.language or "en"
    return _global_config


def reset_config() -> AstraConfig:
    """Reset to defaults and persist."""
    global _global_config
    _global_config = AstraConfig()
    _global_config.save()
    return _global_config
