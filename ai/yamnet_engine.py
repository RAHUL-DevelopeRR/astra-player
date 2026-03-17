"""
Astra Player - YAMNet Engine

Audio event detection using Google's YAMNet model from TensorFlow Hub.
Classifies audio segments into 521 event categories (speech, music,
applause, laughter, explosion, etc.).

Design:
  • Lazy model loading
  • Thread-safe inference
  • Configurable confidence threshold
  • Returns top-K events per chunk
  • Maps YAMNet class IDs to human-readable labels
"""

from __future__ import annotations

import csv
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from astra_player.audio.audio_extractor import AudioChunk
from astra_player.utils.config import get_config, YAMNetConfig
from astra_player.utils.logger import get_logger, PerfTimer

logger = get_logger("ai.yamnet")

# ─── Event categories we care about ──────────────────────────────────────────

PRIORITY_EVENTS = {
    "Speech", "Music", "Singing", "Musical instrument",
    "Applause", "Laughter", "Cheering", "Crowd",
    "Explosion", "Gunshot, gunfire", "Silence",
    "Dog", "Cat", "Bird", "Thunder", "Rain",
    "Siren", "Car", "Door", "Knock",
    "Crying, sobbing", "Screaming", "Whistling",
    "Telephone", "Alarm", "Glass", "Water",
}


@dataclass
class AudioEvent:
    """A detected audio event with timing.

    Attributes:
        event_name: Human-readable event label.
        class_id: YAMNet class index.
        confidence: Detection confidence (0.0 to 1.0).
        timestamp_start: Absolute start time in seconds.
        timestamp_end: Absolute end time in seconds.
        chunk_id: Source audio chunk identifier.
    """
    event_name: str
    class_id: int
    confidence: float
    timestamp_start: float
    timestamp_end: float
    chunk_id: int = -1


@dataclass
class AudioEventResult:
    """Complete event detection result for a chunk."""
    chunk_id: int
    timestamp_start: float
    timestamp_end: float
    events: list[AudioEvent] = field(default_factory=list)
    dominant_event: str = "unknown"

    @property
    def has_speech(self) -> bool:
        return any(e.event_name.lower() == "speech" for e in self.events)

    @property
    def has_music(self) -> bool:
        return any("music" in e.event_name.lower() for e in self.events)


class YAMNetEngine:
    """YAMNet audio event classification engine.

    Loads the YAMNet model from TensorFlow Hub and classifies audio
    chunks into event categories. Thread-safe for pipeline integration.
    """

    def __init__(self, config: YAMNetConfig | None = None) -> None:
        self._config = config or get_config().yamnet
        self._model: Any = None
        self._class_names: list[str] = []
        self._lock = threading.Lock()
        self._loaded = False
        self._available = True

        # Check TensorFlow availability
        try:
            import tensorflow as tf  # noqa: F401
            import tensorflow_hub as hub  # noqa: F401
        except ImportError:
            logger.warning(
                "TensorFlow/TensorFlow Hub not installed. "
                "Event detection disabled. "
                "Install: pip install tensorflow tensorflow-hub"
            )
            self._available = False

    @property
    def is_available(self) -> bool:
        return self._available

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load_model(self) -> bool:
        """Load the YAMNet model and class names.

        Returns:
            True if model loaded successfully.
        """
        if not self._available:
            return False

        if self._loaded:
            return True

        with self._lock:
            if self._loaded:
                return True

            try:
                import tensorflow_hub as hub
                import tensorflow as tf

                # Suppress TF warnings
                tf.get_logger().setLevel("ERROR")

                with PerfTimer("yamnet_model_load"):
                    self._model = hub.load(self._config.model_url)

                # Load class names from the model
                class_map_path = self._model.class_map_path().numpy().decode("utf-8")
                self._class_names = self._load_class_names(class_map_path)

                self._loaded = True
                logger.info(
                    "YAMNet loaded: %d classes, threshold=%.2f",
                    len(self._class_names), self._config.confidence_threshold,
                )
                return True

            except Exception as exc:
                logger.error("Failed to load YAMNet: %s", exc)
                self._available = False
                return False

    @staticmethod
    def _load_class_names(csv_path: str) -> list[str]:
        """Load YAMNet class names from the CSV file.

        Args:
            csv_path: Path to the yamnet class map CSV.

        Returns:
            List of class name strings indexed by class ID.
        """
        names: list[str] = []
        try:
            with open(csv_path, "r", encoding="utf-8") as f:
                reader = csv.reader(f)
                next(reader, None)  # skip header
                for row in reader:
                    if len(row) >= 3:
                        names.append(row[2])  # display_name column
        except Exception as exc:
            logger.error("Failed to load class names: %s", exc)
            # Fallback: generate numbered names
            names = [f"class_{i}" for i in range(521)]
        return names

    def classify(self, chunk: AudioChunk) -> AudioEventResult:
        """Classify audio events in a chunk.

        The waveform is resampled to 16kHz mono if needed, then passed
        through YAMNet. Returns the top-K events above the confidence
        threshold.

        Args:
            chunk: AudioChunk to classify.

        Returns:
            AudioEventResult with detected events.
        """
        if not self._available:
            return AudioEventResult(
                chunk_id=chunk.chunk_id,
                timestamp_start=chunk.timestamp_start,
                timestamp_end=chunk.timestamp_end,
            )

        if not self._loaded:
            if not self.load_model():
                return AudioEventResult(
                    chunk_id=chunk.chunk_id,
                    timestamp_start=chunk.timestamp_start,
                    timestamp_end=chunk.timestamp_end,
                )

        with self._lock:
            try:
                import tensorflow as tf

                waveform = chunk.waveform.astype(np.float32)

                # YAMNet expects mono 16kHz
                if chunk.sample_rate != 16000:
                    # Simple resampling (for production, use librosa)
                    ratio = 16000 / chunk.sample_rate
                    new_len = int(len(waveform) * ratio)
                    indices = np.linspace(0, len(waveform) - 1, new_len)
                    waveform = np.interp(indices, np.arange(len(waveform)), waveform)

                with PerfTimer(f"yamnet_infer [chunk {chunk.chunk_id}]"):
                    scores, embeddings, spectrogram = self._model(waveform)
                    scores_np = scores.numpy()

                # Average scores across time frames
                mean_scores = np.mean(scores_np, axis=0)

                # Get top-K events
                top_indices = np.argsort(mean_scores)[::-1][: self._config.top_k_events]

                events: list[AudioEvent] = []
                for idx in top_indices:
                    conf = float(mean_scores[idx])
                    if conf >= self._config.confidence_threshold:
                        name = self._class_names[idx] if idx < len(self._class_names) else f"class_{idx}"
                        events.append(AudioEvent(
                            event_name=name,
                            class_id=int(idx),
                            confidence=conf,
                            timestamp_start=chunk.timestamp_start,
                            timestamp_end=chunk.timestamp_end,
                            chunk_id=chunk.chunk_id,
                        ))

                dominant = events[0].event_name if events else "unknown"

                result = AudioEventResult(
                    chunk_id=chunk.chunk_id,
                    timestamp_start=chunk.timestamp_start,
                    timestamp_end=chunk.timestamp_end,
                    events=events,
                    dominant_event=dominant,
                )

                logger.debug(
                    "Chunk %d → %s (%.2f)",
                    chunk.chunk_id, dominant,
                    events[0].confidence if events else 0.0,
                )
                return result

            except Exception as exc:
                logger.error(
                    "YAMNet inference failed for chunk %d: %s",
                    chunk.chunk_id, exc,
                )
                return AudioEventResult(
                    chunk_id=chunk.chunk_id,
                    timestamp_start=chunk.timestamp_start,
                    timestamp_end=chunk.timestamp_end,
                )

    def classify_batch(self, chunks: list[AudioChunk]) -> list[AudioEventResult]:
        """Classify multiple chunks sequentially.

        Args:
            chunks: List of AudioChunks to classify.

        Returns:
            List of AudioEventResult objects.
        """
        return [self.classify(chunk) for chunk in chunks]

    def get_event_name(self, class_id: int) -> str:
        """Look up the human-readable name for a class ID."""
        if 0 <= class_id < len(self._class_names):
            return self._class_names[class_id]
        return f"class_{class_id}"

    def unload(self) -> None:
        """Unload the model from memory."""
        with self._lock:
            self._model = None
            self._class_names = []
            self._loaded = False
            logger.info("YAMNet model unloaded")
