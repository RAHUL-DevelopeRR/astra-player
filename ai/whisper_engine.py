"""
Astra Player - Whisper Engine

Production Faster-Whisper integration for speech-to-text transcription.
Runs in a dedicated worker thread, consuming AudioChunks and producing
timestamped transcript segments.

Features:
  • Lazy model loading (loads on first inference)
  • INT8 quantization for CPU efficiency
  • Word-level timestamps
  • Built-in VAD filtering
  • Multi-language support (auto-detect or forced)
  • Thread-safe inference via lock
  • Graceful degradation if faster-whisper unavailable
"""

from __future__ import annotations

import threading
from pathlib import Path
from astra_player.utils.config import _MODEL_CACHE_DIR
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from astra_player.audio.audio_extractor import AudioChunk
from astra_player.utils.config import get_config, WhisperConfig
from astra_player.utils.logger import get_logger, PerfTimer

logger = get_logger("ai.whisper")


@dataclass
class TranscriptWord:
    """A single transcribed word with timing."""
    word: str
    start_sec: float
    end_sec: float
    probability: float


@dataclass
class TranscriptSegment:
    """A transcribed segment (sentence/phrase) with metadata.

    Attributes:
        text: Transcribed text.
        start_sec: Absolute start time in the media file.
        end_sec: Absolute end time in the media file.
        language: Detected or forced language code.
        words: Individual word timings (if available).
        confidence: Average probability across words.
        chunk_id: Source audio chunk identifier.
    """
    text: str
    start_sec: float
    end_sec: float
    language: str = "en"
    words: list[TranscriptWord] = field(default_factory=list)
    confidence: float = 0.0
    chunk_id: int = -1

    @property
    def duration_sec(self) -> float:
        return self.end_sec - self.start_sec


class WhisperEngine:
    """Faster-Whisper transcription engine.

    Thread-safe wrapper around the faster-whisper model. Handles model
    lifecycle, chunk transcription, and result formatting.

    The model is loaded lazily on first transcribe() call to avoid
    startup delay when the feature isn't immediately needed.
    """

    def __init__(self, config: WhisperConfig | None = None) -> None:
        self._config = config or get_config().whisper
        self._model: Any = None
        self._lock = threading.Lock()
        self._loaded = False
        self._available = True

        # Check if faster-whisper is installed
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            logger.warning(
                "faster-whisper not installed. Transcription disabled. "
                "Install: pip install faster-whisper"
            )
            self._available = False

    @property
    def is_available(self) -> bool:
        """True if the whisper library is installed and usable."""
        return self._available

    @property
    def is_loaded(self) -> bool:
        """True if the model has been loaded into memory."""
        return self._loaded

    def load_model(self) -> bool:
        """Load the Whisper model into memory.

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
                from faster_whisper import WhisperModel

                # Determine device
                device = self._config.device
                if device == "auto":
                    from ctranslate2 import get_cuda_device_count
                    device = "cuda" if get_cuda_device_count() else "cpu"

                compute_type = self._config.compute_type
                if device == "cpu" and compute_type not in ("int8", "float32"):
                    compute_type = "int8"

                model = Path(self._config.model_size).expanduser()
                if not model.is_absolute():
                    model = _MODEL_CACHE_DIR / model
                for name in ("model.bin", "config.json", "tokenizer.json"):
                    if not (model / name).is_file():
                        raise FileNotFoundError(f"Missing {model / name}. Run scripts/prepare_models.py first.")
                if model.name.endswith(".en") and self._config.language != "en":
                    raise ValueError("Choose a multilingual Whisper model for this language")
                with PerfTimer("whisper_model_load"):
                    self._model = WhisperModel(
                        str(model), local_files_only=True, cpu_threads=2,
                        device=device,
                        compute_type=compute_type,
                    )

                self._loaded = True
                logger.info(
                    "Whisper model loaded: %s on %s (%s)",
                    self._config.model_size, device, compute_type,
                )
                return True

            except Exception as exc:
                logger.error("Failed to load Whisper model: %s", exc)
                raise

    def transcribe(self, chunk: AudioChunk) -> list[TranscriptSegment]:
        """Transcribe an audio chunk into text segments.

        The chunk's waveform is passed directly to faster-whisper.
        Timestamps are adjusted to be absolute (relative to file start).

        Args:
            chunk: AudioChunk with waveform data.

        Returns:
            List of TranscriptSegment objects.
        """
        if not self._available:
            return []

        if not self._loaded:
            if not self.load_model():
                raise RuntimeError("Whisper unavailable")

        segments: list[TranscriptSegment] = []

        with self._lock:
            try:
                with PerfTimer(f"whisper_infer [chunk {chunk.chunk_id}]"):
                    result_segments, info = self._model.transcribe(
                        chunk.waveform,
                        language=self._config.language,
                        beam_size=self._config.beam_size,
                        # Lumina INSTANT profile avoids expensive resampling on music.
                        temperature=0.0, best_of=1,
                        max_new_tokens=min(400, max(64, int(chunk.duration_sec * 16))),
                        vad_filter=self._config.vad_filter,
                        vad_parameters={"min_speech_duration_ms": 300, "min_silence_duration_ms": 400, "speech_pad_ms": 160},
                        word_timestamps=self._config.word_timestamps,
                        condition_on_previous_text=self._config.condition_on_previous_text,
                    )

                    detected_lang = info.language if info else "en"

                    for seg in result_segments:
                        # Convert relative timestamps to absolute
                        abs_start = chunk.timestamp_start + seg.start
                        abs_end = chunk.timestamp_start + seg.end

                        # Extract word-level timestamps
                        words: list[TranscriptWord] = []
                        if seg.words:
                            for w in seg.words:
                                words.append(TranscriptWord(
                                    word=w.word,
                                    start_sec=chunk.timestamp_start + w.start,
                                    end_sec=chunk.timestamp_start + w.end,
                                    probability=w.probability,
                                ))

                        # Compute average confidence
                        avg_conf = (
                            sum(w.probability for w in words) / len(words)
                            if words else seg.avg_logprob
                        )

                        text = seg.text.strip()
                        if text:
                            segments.append(TranscriptSegment(
                                text=text,
                                start_sec=abs_start,
                                end_sec=abs_end,
                                language=detected_lang,
                                words=words,
                                confidence=avg_conf,
                                chunk_id=chunk.chunk_id,
                            ))

                logger.debug(
                    "Chunk %d → %d segments, lang=%s",
                    chunk.chunk_id, len(segments), detected_lang,
                )

            except Exception as exc:
                logger.error(
                    "Whisper inference failed for chunk %d: %s",
                    chunk.chunk_id, exc,
                )
                raise

        return segments

    def transcribe_batch(self, chunks: list[AudioChunk]) -> list[TranscriptSegment]:
        """Transcribe multiple chunks sequentially.

        Args:
            chunks: List of AudioChunks to transcribe.

        Returns:
            Combined list of TranscriptSegment objects.
        """
        all_segments: list[TranscriptSegment] = []
        for chunk in chunks:
            segs = self.transcribe(chunk)
            all_segments.extend(segs)
        return all_segments

    def detect_language(self, waveform: np.ndarray) -> tuple[str, float]:
        """Detect the language of an audio sample.

        Args:
            waveform: Float32 mono audio array.

        Returns:
            Tuple of (language_code, probability).
        """
        if not self._available or not self._loaded:
            return ("en", 0.0)

        with self._lock:
            try:

                # Use first 30 seconds max for detection
                sample = waveform[:16000 * 30] if len(waveform) > 16000 * 30 else waveform

                _, info = self._model.transcribe(
                    sample,
                    beam_size=1,
                    vad_filter=True,
                    word_timestamps=False,
                )
                return (info.language, info.language_probability)

            except Exception as exc:
                logger.error("Language detection failed: %s", exc)
                return ("en", 0.0)

    def unload(self) -> None:
        """Unload the model from memory."""
        with self._lock:
            self._model = None
            self._loaded = False
            logger.info("Whisper model unloaded")
