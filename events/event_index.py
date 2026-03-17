"""
Astra Player - Event Index

Dual indexing system for fast lookups:
  1. Event Index: audio event type → list of timestamps
     {"speech": [(0.0, 5.0), (10.0, 15.0)], "applause": [(25.0, 30.0)]}

  2. Text Index: word → list of timestamps
     {"hello": [(12.3, 12.8)], "ai": [(45.1, 45.5)]}

Both indexes support:
  • Incremental updates (append as new data arrives)
  • Thread-safe access
  • Persistence to JSON
  • Range queries
"""

from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from astra_player.ai.whisper_engine import TranscriptSegment
from astra_player.ai.yamnet_engine import AudioEvent, AudioEventResult
from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.utils.logger import get_logger

logger = get_logger("events.index")


@dataclass(frozen=True)
class TimeRange:
    """A time range with start and end in seconds."""
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start

    def overlaps(self, other: TimeRange) -> bool:
        return self.start < other.end and self.end > other.start

    def contains(self, time_sec: float) -> bool:
        return self.start <= time_sec < self.end


@dataclass
class SearchResult:
    """A single search result with context.

    Attributes:
        timestamp: TimeRange where the match was found.
        match_type: "event" or "text".
        match_value: The matched term.
        context: Surrounding text/event info.
        confidence: Match confidence (1.0 for exact).
    """
    timestamp: TimeRange
    match_type: str  # "event" or "text"
    match_value: str
    context: str = ""
    confidence: float = 1.0


class EventIndex:
    """Index of audio events (from YAMNet) mapped to timestamps.

    Supports:
      • Append from AudioEventResult
      • Query by event name
      • Range queries
      • Dominance analysis (most frequent event)
    """

    def __init__(self) -> None:
        self._index: dict[str, list[TimeRange]] = defaultdict(list)
        self._lock = threading.Lock()

    def add_event(self, event: AudioEvent) -> None:
        """Index a single audio event."""
        with self._lock:
            tr = TimeRange(event.timestamp_start, event.timestamp_end)
            self._index[event.event_name.lower()].append(tr)

    def add_event_result(self, result: AudioEventResult) -> None:
        """Index all events from a YAMNet result."""
        for event in result.events:
            self.add_event(event)

    def add_event_results(self, results: list[AudioEventResult]) -> None:
        """Index events from multiple results."""
        for result in results:
            self.add_event_result(result)

    def query(self, event_name: str) -> list[TimeRange]:
        """Find all timestamps for an event type.

        Args:
            event_name: Event name (case-insensitive).

        Returns:
            List of TimeRanges sorted by start time.
        """
        with self._lock:
            ranges = self._index.get(event_name.lower(), [])
            return sorted(ranges, key=lambda r: r.start)

    def query_range(
        self, start_sec: float, end_sec: float
    ) -> dict[str, list[TimeRange]]:
        """Find all events within a time range.

        Args:
            start_sec: Range start.
            end_sec: Range end.

        Returns:
            Dict of event_name → list of overlapping TimeRanges.
        """
        query_range = TimeRange(start_sec, end_sec)
        result: dict[str, list[TimeRange]] = {}

        with self._lock:
            for event_name, ranges in self._index.items():
                overlapping = [r for r in ranges if r.overlaps(query_range)]
                if overlapping:
                    result[event_name] = overlapping

        return result

    def get_dominant_event(self, start_sec: float, end_sec: float) -> str:
        """Find the most frequently occurring event in a range.

        Returns:
            Event name with most coverage, or "unknown".
        """
        events = self.query_range(start_sec, end_sec)
        if not events:
            return "unknown"

        # Calculate total duration for each event type
        durations: dict[str, float] = {}
        for name, ranges in events.items():
            durations[name] = sum(r.duration for r in ranges)

        return max(durations, key=durations.get)  # type: ignore[arg-type]

    @property
    def event_types(self) -> list[str]:
        """List all indexed event types."""
        with self._lock:
            return list(self._index.keys())

    @property
    def total_events(self) -> int:
        """Total number of indexed event ranges."""
        with self._lock:
            return sum(len(v) for v in self._index.values())

    def to_dict(self) -> dict[str, list[dict[str, float]]]:
        """Serialize to JSON-compatible dict."""
        with self._lock:
            return {
                name: [{"start": r.start, "end": r.end} for r in ranges]
                for name, ranges in self._index.items()
            }

    def clear(self) -> None:
        """Clear all indexed events."""
        with self._lock:
            self._index.clear()


class TextIndex:
    """Inverted index of transcript words mapped to timestamps.

    Supports:
      • Incremental word indexing from TranscriptSegments
      • Full-text keyword search
      • Prefix search
      • Phrase search (approximate)
    """

    def __init__(self) -> None:
        self._index: dict[str, list[TimeRange]] = defaultdict(list)
        self._segments: list[tuple[TimeRange, str]] = []
        self._lock = threading.Lock()
        self._word_splitter = re.compile(r"[^\w']+")

    def add_segment(self, segment: TranscriptSegment) -> None:
        """Index all words from a transcript segment.

        If word-level timestamps are available, each word gets its own
        precise TimeRange. Otherwise, the segment's time range is used
        for all words.
        """
        with self._lock:
            seg_range = TimeRange(segment.start_sec, segment.end_sec)
            self._segments.append((seg_range, segment.text))

            if segment.words:
                for word_info in segment.words:
                    word = word_info.word.lower().strip()
                    if word:
                        tr = TimeRange(word_info.start_sec, word_info.end_sec)
                        self._index[word].append(tr)
            else:
                # Fall back to segment-level indexing
                words = self._word_splitter.split(segment.text.lower())
                for word in words:
                    word = word.strip()
                    if word and len(word) > 1:
                        self._index[word].append(seg_range)

    def add_segments(self, segments: list[TranscriptSegment]) -> None:
        """Index words from multiple segments."""
        for seg in segments:
            self.add_segment(seg)

    def add_cue(self, cue: DsrtCue) -> None:
        """Index words from a DsrtCue."""
        with self._lock:
            cue_range = TimeRange(cue.start, cue.end)
            self._segments.append((cue_range, cue.text))

            words = self._word_splitter.split(cue.text.lower())
            for word in words:
                word = word.strip()
                if word and len(word) > 1:
                    self._index[word].append(cue_range)

    def search(self, query: str) -> list[TimeRange]:
        """Search for a keyword in the transcript.

        Args:
            query: Search term (case-insensitive).

        Returns:
            List of TimeRanges where the word appears, sorted.
        """
        with self._lock:
            key = query.lower().strip()
            ranges = self._index.get(key, [])
            return sorted(ranges, key=lambda r: r.start)

    def search_prefix(self, prefix: str) -> dict[str, list[TimeRange]]:
        """Search for words starting with a prefix.

        Args:
            prefix: Word prefix (case-insensitive).

        Returns:
            Dict of matching words → TimeRanges.
        """
        prefix_lower = prefix.lower().strip()
        results: dict[str, list[TimeRange]] = {}

        with self._lock:
            for word, ranges in self._index.items():
                if word.startswith(prefix_lower):
                    results[word] = sorted(ranges, key=lambda r: r.start)

        return results

    def search_phrase(self, phrase: str) -> list[TimeRange]:
        """Search for an approximate phrase match.

        Finds segments where all words in the phrase appear within
        the same segment text.

        Args:
            phrase: Multi-word search phrase.

        Returns:
            List of TimeRanges containing the phrase.
        """
        words = [w.lower().strip() for w in self._word_splitter.split(phrase) if w.strip()]
        if not words:
            return []

        with self._lock:
            results: list[TimeRange] = []
            for time_range, text in self._segments:
                text_lower = text.lower()
                if all(w in text_lower for w in words):
                    results.append(time_range)

        return sorted(results, key=lambda r: r.start)

    @property
    def word_count(self) -> int:
        """Number of unique indexed words."""
        with self._lock:
            return len(self._index)

    @property
    def total_occurrences(self) -> int:
        """Total number of word occurrences."""
        with self._lock:
            return sum(len(v) for v in self._index.values())

    def to_dict(self) -> dict[str, list[dict[str, float]]]:
        """Serialize to JSON-compatible dict."""
        with self._lock:
            return {
                word: [{"start": r.start, "end": r.end} for r in ranges]
                for word, ranges in self._index.items()
            }

    def clear(self) -> None:
        """Clear all indexed words."""
        with self._lock:
            self._index.clear()
            self._segments.clear()
