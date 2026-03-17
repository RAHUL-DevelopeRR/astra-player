"""
Astra Player - Smart Search Engine

Unified search interface that queries both the event index (YAMNet)
and the text index (Whisper transcripts). Returns ranked results
combining both sources.

Search modes:
  • Keyword: exact word match in transcript
  • Event: audio event type (speech, applause, music, etc.)
  • Smart: auto-detects whether query is an event or text
  • Phrase: multi-word search in transcript
"""

from __future__ import annotations

import threading
from typing import Callable

from astra_player.events.event_index import (
    EventIndex, TextIndex, SearchResult, TimeRange,
)
from astra_player.subtitle.dsrt_writer import DsrtFile
from astra_player.utils.logger import get_logger

logger = get_logger("events.search")


class SearchEngine:
    """Unified search across transcript and audio event indexes.

    Combines results from both indexes, deduplicates overlapping
    time ranges, and ranks by relevance.
    """

    def __init__(
        self,
        event_index: EventIndex,
        text_index: TextIndex,
        dsrt_file: DsrtFile | None = None,
    ) -> None:
        self._event_index = event_index
        self._text_index = text_index
        self._dsrt = dsrt_file
        self._lock = threading.Lock()

    def set_dsrt(self, dsrt: DsrtFile) -> None:
        """Update the DSRT file reference for context extraction."""
        with self._lock:
            self._dsrt = dsrt

    def search(self, query: str, max_results: int = 50) -> list[SearchResult]:
        """Smart search: auto-detect query type and search both indexes.

        If the query matches a known event type, it's treated as an event
        search. Otherwise, it's treated as a text search. Results from
        both are merged and deduplicated.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return.

        Returns:
            List of SearchResult objects sorted by timestamp.
        """
        query = query.strip()
        if not query:
            return []

        results: list[SearchResult] = []

        # Search events
        event_results = self.search_events(query)
        results.extend(event_results)

        # Search text
        text_results = self.search_text(query)
        results.extend(text_results)

        # Deduplicate overlapping results
        results = self._deduplicate(results)

        # Sort by timestamp
        results.sort(key=lambda r: r.timestamp.start)

        return results[:max_results]

    def search_events(self, query: str) -> list[SearchResult]:
        """Search the event index for audio events.

        Args:
            query: Event type name (e.g., "applause", "music").

        Returns:
            List of SearchResult objects for matching events.
        """
        ranges = self._event_index.query(query)
        results: list[SearchResult] = []

        for tr in ranges:
            context = self._get_context(tr)
            results.append(SearchResult(
                timestamp=tr,
                match_type="event",
                match_value=query.lower(),
                context=context,
                confidence=1.0,
            ))

        return results

    def search_text(self, query: str) -> list[SearchResult]:
        """Search the text index for transcript words.

        Tries exact match first, then prefix match, then phrase match.

        Args:
            query: Search text.

        Returns:
            List of SearchResult objects for matching words.
        """
        results: list[SearchResult] = []

        # Exact word match
        exact_ranges = self._text_index.search(query)
        for tr in exact_ranges:
            context = self._get_context(tr)
            results.append(SearchResult(
                timestamp=tr,
                match_type="text",
                match_value=query.lower(),
                context=context,
                confidence=1.0,
            ))

        # If no exact match, try phrase search
        if not results and " " in query:
            phrase_ranges = self._text_index.search_phrase(query)
            for tr in phrase_ranges:
                context = self._get_context(tr)
                results.append(SearchResult(
                    timestamp=tr,
                    match_type="text",
                    match_value=query.lower(),
                    context=context,
                    confidence=0.8,
                ))

        # If still no results, try prefix search
        if not results:
            prefix_results = self._text_index.search_prefix(query)
            for word, ranges in prefix_results.items():
                for tr in ranges[:5]:  # Limit prefix matches
                    context = self._get_context(tr)
                    results.append(SearchResult(
                        timestamp=tr,
                        match_type="text",
                        match_value=word,
                        context=context,
                        confidence=0.6,
                    ))

        return results

    def _get_context(self, time_range: TimeRange) -> str:
        """Get surrounding text context for a time range.

        Args:
            time_range: The match location.

        Returns:
            Text from DSRT cues near the match.
        """
        if not self._dsrt:
            return ""

        # Get cues in a window around the match
        window_start = max(0, time_range.start - 2.0)
        window_end = time_range.end + 2.0
        cues = self._dsrt.get_cues_in_range(window_start, window_end)

        if cues:
            return " ".join(c.text for c in cues if c.text.strip())
        return ""

    @staticmethod
    def _deduplicate(results: list[SearchResult]) -> list[SearchResult]:
        """Remove overlapping search results, keeping highest confidence.

        Args:
            results: List of potentially overlapping results.

        Returns:
            Deduplicated list.
        """
        if len(results) <= 1:
            return results

        # Sort by confidence descending
        sorted_results = sorted(results, key=lambda r: -r.confidence)
        deduplicated: list[SearchResult] = []

        for result in sorted_results:
            is_duplicate = False
            for existing in deduplicated:
                if result.timestamp.overlaps(existing.timestamp):
                    # Keep if different match types
                    if result.match_type == existing.match_type:
                        is_duplicate = True
                        break
            if not is_duplicate:
                deduplicated.append(result)

        return deduplicated

    def get_statistics(self) -> dict[str, int]:
        """Get search index statistics.

        Returns:
            Dict with counts of indexed items.
        """
        return {
            "event_types": len(self._event_index.event_types),
            "total_events": self._event_index.total_events,
            "unique_words": self._text_index.word_count,
            "total_word_occurrences": self._text_index.total_occurrences,
        }
