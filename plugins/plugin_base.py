"""
Astra Player - Plugin Architecture

Extensible plugin system for adding AI capabilities without modifying core code.

Plugin Types:
  • AudioAnalyzer: processes audio chunks (e.g., speaker diarization)
  • VideoAnalyzer: processes video frames (e.g., object detection)
  • PostProcessor: transforms subtitle cues (e.g., chapter detection)

Plugins are discovered by scanning the plugins/ directory for subclasses
of AstraPlugin. Each plugin declares its type, dependencies, and
processing hook.

Example plugin:

    class SpeakerDiarizationPlugin(AstraPlugin):
        name = "speaker_diarization"
        version = "1.0.0"
        plugin_type = PluginType.AUDIO_ANALYZER

        def initialize(self) -> bool:
            self.model = load_diarization_model()
            return True

        def process_audio(self, chunk: AudioChunk) -> dict:
            return {"speaker": self.model.identify(chunk.waveform)}
"""

from __future__ import annotations

import importlib
import inspect
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any

import numpy as np

from astra_player.audio.audio_extractor import AudioChunk
from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.utils.logger import get_logger

logger = get_logger("plugins.base")


class PluginType(Enum):
    """Types of Astra plugins."""
    AUDIO_ANALYZER = auto()
    VIDEO_ANALYZER = auto()
    POST_PROCESSOR = auto()
    SUBTITLE_ENHANCER = auto()


class PluginState(Enum):
    """Plugin lifecycle state."""
    UNLOADED = auto()
    LOADED = auto()
    INITIALIZED = auto()
    ERROR = auto()


@dataclass
class PluginInfo:
    """Metadata about a plugin."""
    name: str
    version: str
    plugin_type: PluginType
    description: str = ""
    author: str = ""
    dependencies: list[str] = field(default_factory=list)
    state: PluginState = PluginState.UNLOADED


class AstraPlugin(ABC):
    """Base class for all Astra Player plugins.

    Subclasses must implement:
      • initialize(): Load models/resources, return True on success
      • cleanup(): Release resources
      • One of: process_audio(), process_video(), process_cue()
    """

    name: str = "unnamed"
    version: str = "0.0.0"
    plugin_type: PluginType = PluginType.AUDIO_ANALYZER
    description: str = ""
    author: str = ""
    dependencies: list[str] = []

    def __init__(self) -> None:
        self._state = PluginState.UNLOADED
        self._info = PluginInfo(
            name=self.name,
            version=self.version,
            plugin_type=self.plugin_type,
            description=self.description,
            author=self.author,
            dependencies=self.dependencies,
        )

    @property
    def info(self) -> PluginInfo:
        return self._info

    @property
    def state(self) -> PluginState:
        return self._state

    @abstractmethod
    def initialize(self) -> bool:
        """Initialize plugin resources (load models, etc.).

        Returns:
            True if initialization succeeded.
        """
        ...

    @abstractmethod
    def cleanup(self) -> None:
        """Release all plugin resources."""
        ...

    def process_audio(self, chunk: AudioChunk) -> dict[str, Any]:
        """Process an audio chunk.

        Override for AUDIO_ANALYZER plugins.

        Args:
            chunk: Audio chunk to process.

        Returns:
            Dict of results to merge into the DSRT cue.
        """
        return {}

    def process_video(self, frame: np.ndarray, timestamp_sec: float) -> dict[str, Any]:
        """Process a video frame.

        Override for VIDEO_ANALYZER plugins.

        Args:
            frame: Video frame as numpy array (H, W, C).
            timestamp_sec: Frame timestamp.

        Returns:
            Dict of results.
        """
        return {}

    def process_cue(self, cue: DsrtCue) -> DsrtCue:
        """Process/transform a subtitle cue.

        Override for POST_PROCESSOR and SUBTITLE_ENHANCER plugins.

        Args:
            cue: Input cue.

        Returns:
            Modified cue.
        """
        return cue


class PluginManager:
    """Discovers, loads, and manages Astra plugins.

    Scans the plugins directory for AstraPlugin subclasses and manages
    their lifecycle.
    """

    def __init__(self) -> None:
        self._plugins: dict[str, AstraPlugin] = {}
        self._plugin_dir = Path(__file__).parent

    def discover_plugins(self) -> list[PluginInfo]:
        """Scan the plugins directory for available plugins.

        Returns:
            List of PluginInfo for all discovered plugins.
        """
        discovered: list[PluginInfo] = []

        for py_file in self._plugin_dir.glob("*.py"):
            if py_file.name.startswith("_") or py_file.name == "plugin_base.py":
                continue

            try:
                module_name = f"astra_player.plugins.{py_file.stem}"
                module = importlib.import_module(module_name)

                for name, obj in inspect.getmembers(module, inspect.isclass):
                    if (issubclass(obj, AstraPlugin)
                            and obj is not AstraPlugin
                            and obj.name != "unnamed"):
                        plugin = obj()
                        self._plugins[plugin.name] = plugin
                        discovered.append(plugin.info)
                        logger.info("Discovered plugin: %s v%s", plugin.name, plugin.version)

            except Exception as exc:
                logger.error("Failed to load plugin from %s: %s", py_file.name, exc)

        return discovered

    def initialize_plugin(self, name: str) -> bool:
        """Initialize a specific plugin.

        Args:
            name: Plugin name.

        Returns:
            True if initialization succeeded.
        """
        plugin = self._plugins.get(name)
        if not plugin:
            logger.error("Plugin not found: %s", name)
            return False

        try:
            success = plugin.initialize()
            if success:
                plugin._state = PluginState.INITIALIZED
                plugin._info.state = PluginState.INITIALIZED
                logger.info("Plugin initialized: %s", name)
            else:
                plugin._state = PluginState.ERROR
                plugin._info.state = PluginState.ERROR
            return success
        except Exception as exc:
            logger.error("Plugin init failed: %s: %s", name, exc)
            plugin._state = PluginState.ERROR
            return False

    def get_plugin(self, name: str) -> AstraPlugin | None:
        """Get an initialized plugin by name."""
        plugin = self._plugins.get(name)
        if plugin and plugin.state == PluginState.INITIALIZED:
            return plugin
        return None

    def get_audio_analyzers(self) -> list[AstraPlugin]:
        """Get all initialized audio analyzer plugins."""
        return [
            p for p in self._plugins.values()
            if p.plugin_type == PluginType.AUDIO_ANALYZER
            and p.state == PluginState.INITIALIZED
        ]

    def get_video_analyzers(self) -> list[AstraPlugin]:
        """Get all initialized video analyzer plugins."""
        return [
            p for p in self._plugins.values()
            if p.plugin_type == PluginType.VIDEO_ANALYZER
            and p.state == PluginState.INITIALIZED
        ]

    def cleanup_all(self) -> None:
        """Cleanup all initialized plugins."""
        for plugin in self._plugins.values():
            if plugin.state == PluginState.INITIALIZED:
                try:
                    plugin.cleanup()
                    plugin._state = PluginState.UNLOADED
                except Exception as exc:
                    logger.error("Plugin cleanup failed: %s: %s", plugin.name, exc)

    @property
    def plugin_count(self) -> int:
        return len(self._plugins)

    @property
    def initialized_count(self) -> int:
        return sum(
            1 for p in self._plugins.values()
            if p.state == PluginState.INITIALIZED
        )
