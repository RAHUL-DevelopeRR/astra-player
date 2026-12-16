"""
Astra Player - YAMNet Engine

Audio event detection using Google's YAMNet model from a local LiteRT file.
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
from astra_player.utils.config import _MODEL_CACHE_DIR

import numpy as np

from astra_player.audio.audio_extractor import AudioChunk
from astra_player.utils.config import get_config, YAMNetConfig
from astra_player.utils.logger import get_logger, PerfTimer

logger = get_logger("ai.yamnet")

# ─── Event categories we care about ──────────────────────────────────────────

PRIORITY_EVENTS = {
    "Speech",
    "Music",
    "Singing",
    "Musical instrument",
    "Applause",
    "Laughter",
    "Cheering",
    "Crowd",
    "Explosion",
    "Gunshot, gunfire",
    "Silence",
    "Dog",
    "Cat",
    "Bird",
    "Thunder",
    "Rain",
    "Siren",
    "Car",
    "Door",
    "Knock",
    "Crying, sobbing",
    "Screaming",
    "Whistling",
    "Telephone",
    "Alarm",
    "Glass",
    "Water",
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


LABELS = {name: name for name in PRIORITY_EVENTS - {"Speech", "Silence"}}
LABELS.update(
    {
        "Gunshot, gunfire": "Gunshot",
        "Crying, sobbing": "Crying",
        "Walk, footsteps": "Footsteps",
        "Smash, crash": "Crash",
        "Bark": "Dog barking",
        "Engine": "Engine",
        "Vehicle": "Vehicle",
        "Doorbell": "Doorbell",
        "Musical instrument": "Music",
        "Bird vocalization, bird call, bird song": "Birdsong",
    }
)


class YAMNetEngine:
    """Run local AudioSet classification in overlapping 975 ms windows."""

    def __init__(self, config: YAMNetConfig | None = None):
        self._config = config or get_config().yamnet
        self._model = None
        self._lock = threading.RLock()

    @property
    def is_loaded(self):
        return self._model is not None

    @property
    def is_available(self):
        return all(
            (_MODEL_CACHE_DIR / f).is_file() for f in ("labels.csv", "yamnet.tflite")
        )

    def load_model(self):
        with self._lock:
            if self.is_loaded:
                return True
            if not self.is_available:
                raise FileNotFoundError(
                    "Missing YAMNet assets. Run scripts/prepare_models.py first."
                )
            from ai_edge_litert.interpreter import Interpreter

            with (_MODEL_CACHE_DIR / "labels.csv").open(encoding="utf8") as stream:
                self._class_names = [
                    row["display_name"] for row in csv.DictReader(stream)
                ]
            model = Interpreter(
                model_path=str(_MODEL_CACHE_DIR / "yamnet.tflite"), num_threads=1
            )
            model.allocate_tensors()
            self._input = model.get_input_details()[0]["index"]
            self._output = model.get_output_details()[0]["index"]
            self._model = model
            return True

    def classify(self, chunk: AudioChunk) -> AudioEventResult:
        result = AudioEventResult(
            chunk.chunk_id, chunk.timestamp_start, chunk.timestamp_end
        )
        with self._lock, PerfTimer(f"yamnet [{chunk.chunk_id}]"):
            self.load_model()
            frames = []
            for offset in range(0, len(chunk.waveform), 7680):
                frame = chunk.waveform[offset : offset + 15600]
                if len(frame) < 3840 and frames:
                    break
                self._model.set_tensor(
                    self._input, np.pad(frame, (0, 15600 - len(frame)))
                )
                self._model.invoke()
                frames.append(self._model.get_tensor(self._output)[0])
            if not frames:
                return result
            scores = np.mean(frames, axis=0)
            result.dominant_event = self.get_event_name(int(scores.argmax()))
            seen = set()
            for i in scores.argsort()[::-1]:
                if scores[i] < self._config.confidence_threshold or len(seen) >= min(
                    2, self._config.top_k_events
                ):
                    break
                label = LABELS.get(self.get_event_name(i))
                if label and label not in seen:
                    seen.add(label)
                    result.events.append(
                        AudioEvent(
                            label,
                            int(i),
                            float(scores[i]),
                            chunk.timestamp_start,
                            chunk.timestamp_end,
                            chunk.chunk_id,
                        )
                    )
            return result

    def classify_batch(self, chunks):
        return [self.classify(chunk) for chunk in chunks]

    def get_event_name(self, class_id):
        return self._class_names[class_id]

    def unload(self):
        with self._lock:
            self._model = None
