"""
Astra Player - Audio Extractor

Streaming audio extraction from media files. Runs in a dedicated thread,
reading audio segments via FFmpeg and pushing AudioChunks into the AI
processing queue.

Key design:
  • Operates ahead of playback (look-ahead window)
  • Produces chunks with overlap for boundary accuracy
  • Supports seek resets (flushes queue on seek)
  • Caches extracted chunks to avoid re-processing
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from astra_player.core.media_engine import extract_audio_segment
from astra_player.utils.config import get_config
from astra_player.utils.logger import get_logger

logger = get_logger("audio.extractor")


@dataclass(frozen=True)
class AudioChunk:
    """A timestamped audio segment for AI processing.

    Attributes:
        chunk_id: Unique sequential identifier.
        timestamp_start: Start time in seconds.
        timestamp_end: End time in seconds.
        waveform: Float32 numpy array, mono, 16kHz.
        sample_rate: Waveform sample rate.
        source_file: Path to the originating media file.
    """
    chunk_id: int
    timestamp_start: float
    timestamp_end: float
    waveform: np.ndarray
    sample_rate: int
    source_file: str

    @property
    def duration_sec(self) -> float:
        """Duration of this chunk in seconds."""
        return self.timestamp_end - self.timestamp_start

    @property
    def is_empty(self) -> bool:
        """True if the waveform has near-zero energy."""
        return np.abs(self.waveform).max() < 1e-6


class AudioExtractor:
    """Extracts audio chunks from a media file in a streaming fashion.

    The extractor reads audio ahead of the current playback position,
    maintaining a configurable look-ahead window. It pushes AudioChunk
    objects into a thread-safe queue consumed by the AI engines.

    Thread safety:
        • Internal state is protected by a threading.Lock.
        • The extract loop checks a stop event for clean shutdown.
        • Seek resets are atomic via the lock.
    """

    def __init__(self) -> None:
        self._config = get_config()
        self._lock = threading.Lock()
        self._stop_event = threading.Event()

        # Current extraction state
        self._file_path: str | None = None
        self._duration_sec: float = 0.0
        self._next_chunk_start: float = 0.0
        self._chunk_counter: int = 0
        self._extracted_ranges: list[tuple[float, float]] = []

        # Configuration shortcuts
        self._chunk_sec = self._config.audio.chunk_duration_sec
        self._overlap_sec = self._config.audio.overlap_sec
        self._sample_rate = self._config.audio.sample_rate
        self._lookahead_sec = self._config.audio.lookahead_sec

    def configure(self, file_path: str, duration_sec: float) -> None:
        """Set the media file and duration for extraction.

        Args:
            file_path: Path to the media file.
            duration_sec: Total media duration in seconds.
        """
        with self._lock:
            self._file_path = file_path
            self._duration_sec = duration_sec
            self._next_chunk_start = 0.0
            self._chunk_counter = 0
            self._extracted_ranges.clear()
            self._stop_event.clear()
            logger.info(
                "Extractor configured: %s (%.1fs), chunk=%.1fs, lookahead=%.1fs",
                Path(file_path).name, duration_sec,
                self._chunk_sec, self._lookahead_sec,
            )

    def reset_to_position(self, position_sec: float) -> None:
        """Reset extraction to start from a new position (on seek).

        Preserves already-extracted ranges to avoid redundant work.

        Args:
            position_sec: New playback position in seconds.
        """
        with self._lock:
            self._next_chunk_start = position_sec
            logger.debug("Extractor reset to %.1fs", position_sec)

    def _is_already_extracted(self, start: float, end: float) -> bool:
        """Check if a time range has already been extracted."""
        for r_start, r_end in self._extracted_ranges:
            if r_start <= start and r_end >= end:
                return True
        return False

    def _record_extracted(self, start: float, end: float) -> None:
        """Record that a range has been extracted, merging overlaps."""
        self._extracted_ranges.append((start, end))
        # Merge overlapping ranges for efficiency
        self._extracted_ranges.sort()
        merged: list[tuple[float, float]] = []
        for s, e in self._extracted_ranges:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        self._extracted_ranges = merged

    def extract_chunks_ahead(
        self,
        playback_position_sec: float,
        max_chunks: int = 10,
    ) -> list[AudioChunk]:
        """Extract chunks ahead of the playback position.

        Implements the look-ahead window: extracts audio from the current
        extraction cursor up to (playback_position + lookahead_sec).

        Args:
            playback_position_sec: Current playback time in seconds.
            max_chunks: Maximum number of chunks to extract in one call.

        Returns:
            List of newly extracted AudioChunk objects.
        """
        if self._file_path is None:
            return []

        chunks: list[AudioChunk] = []
        lookahead_end = playback_position_sec + self._lookahead_sec

        with self._lock:
            cursor = self._next_chunk_start

        count = 0
        while cursor < min(lookahead_end, self._duration_sec) and count < max_chunks:
            if self._stop_event.is_set():
                break

            chunk_end = min(cursor + self._chunk_sec, self._duration_sec)
            actual_duration = chunk_end - cursor

            if actual_duration < 0.1:
                break

            # Skip already-extracted ranges
            with self._lock:
                if self._is_already_extracted(cursor, chunk_end):
                    cursor = chunk_end - self._overlap_sec
                    if cursor < chunk_end:
                        cursor = chunk_end
                    continue

            try:
                waveform = extract_audio_segment(
                    self._file_path,
                    start_sec=cursor,
                    duration_sec=actual_duration,
                    sample_rate=self._sample_rate,
                    channels=1,
                )

                with self._lock:
                    chunk = AudioChunk(
                        chunk_id=self._chunk_counter,
                        timestamp_start=cursor,
                        timestamp_end=chunk_end,
                        waveform=waveform,
                        sample_rate=self._sample_rate,
                        source_file=self._file_path,
                    )
                    self._chunk_counter += 1
                    self._record_extracted(cursor, chunk_end)

                chunks.append(chunk)
                logger.debug(
                    "Chunk %d: [%.1f → %.1f] %d samples",
                    chunk.chunk_id, cursor, chunk_end, len(waveform),
                )

            except Exception as exc:
                logger.error("Extraction failed at %.1fs: %s", cursor, exc)

            # Advance cursor (with overlap for boundary accuracy)
            cursor = chunk_end - self._overlap_sec
            if cursor <= chunks[-1].timestamp_start if chunks else True:
                cursor = chunk_end
            count += 1

        # Update the persistent cursor
        with self._lock:
            if chunks:
                self._next_chunk_start = chunks[-1].timestamp_end - self._overlap_sec
                if self._next_chunk_start <= chunks[-1].timestamp_start:
                    self._next_chunk_start = chunks[-1].timestamp_end

        return chunks

    def extract_all(self) -> list[AudioChunk]:
        """Extract all audio chunks from the entire file (batch mode).

        Returns:
            Complete list of AudioChunk objects covering the file.
        """
        all_chunks: list[AudioChunk] = []
        cursor = 0.0

        while cursor < self._duration_sec and not self._stop_event.is_set():
            batch = self.extract_chunks_ahead(cursor, max_chunks=20)
            if not batch:
                break
            all_chunks.extend(batch)
            cursor = batch[-1].timestamp_end

        logger.info("Extracted %d total chunks", len(all_chunks))
        return all_chunks

    def stop(self) -> None:
        """Signal the extractor to stop processing."""
        self._stop_event.set()

    @property
    def is_complete(self) -> bool:
        """True if all audio has been extracted."""
        with self._lock:
            return self._next_chunk_start >= self._duration_sec - 0.1

    @property
    def progress(self) -> float:
        """Extraction progress as 0.0 to 1.0."""
        with self._lock:
            if self._duration_sec <= 0:
                return 0.0
            return min(1.0, self._next_chunk_start / self._duration_sec)
