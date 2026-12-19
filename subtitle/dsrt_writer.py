"""
Astra Player - DSRT Writer/Reader

Implementation of the .dsrt (Dynamic Subtitle Runtime) format.
A newline-delimited JSON format designed for:
  • Progressive append-only writes (streaming subtitles)
  • Fast binary search for active cue at any timestamp
  • AI metadata (events, confidence, speaker)
  • Multi-language translations
  • Backward seek support (cues persist in file)

File format:
  Each line is a JSON object:
  {"start": 12.4, "end": 15.1, "text": "hello", "speaker": "unknown",
   "events": ["speech"], "confidence": 0.95,
   "translation": {"ta": "...", "ja": "..."}}
"""

from __future__ import annotations

import json
import hashlib
from bisect import bisect_left, bisect_right
from operator import attrgetter
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from astra_player.ai.whisper_engine import TranscriptSegment
from astra_player.ai.yamnet_engine import AudioEventResult
from astra_player.utils.config import _DSRT_CACHE_DIR
from astra_player.utils.logger import get_logger

logger = get_logger("subtitle.dsrt")


@dataclass
class DsrtCue:
    """A single subtitle cue in DSRT format.

    Attributes:
        start: Start time in seconds.
        end: End time in seconds.
        text: Subtitle text.
        speaker: Speaker identifier (future: diarization).
        events: Audio events active during this cue.
        confidence: Transcription confidence.
        language: Source language code.
        translation: Dict of target_lang → translated text.
        chunk_id: Source processing chunk.
    """
    start: float
    end: float
    text: str
    speaker: str = "unknown"
    events: list[str] = field(default_factory=list)
    confidence: float = 0.0
    language: str = "en"
    translation: dict[str, str] = field(default_factory=dict)
    chunk_id: int = -1

    @property
    def duration(self) -> float:
        return self.end - self.start

    def is_active_at(self, time_sec: float) -> bool:
        """Check if this cue is active at the given timestamp."""
        return self.start <= time_sec < self.end

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dictionary."""
        d: dict[str, Any] = {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
        }
        if self.speaker != "unknown":
            d["speaker"] = self.speaker
        if self.events:
            d["events"] = self.events
        if self.confidence > 0:
            d["confidence"] = round(self.confidence, 3)
        if self.language != "en":
            d["language"] = self.language
        if self.translation:
            d["translation"] = self.translation
        if self.chunk_id >= 0:
            d["chunk_id"] = self.chunk_id
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DsrtCue:
        """Deserialize from a dictionary."""
        return cls(
            start=float(data["start"]),
            end=float(data["end"]),
            text=str(data.get("text", "")),
            speaker=str(data.get("speaker", "unknown")),
            events=list(data.get("events", [])),
            confidence=float(data.get("confidence", 0.0)),
            language=str(data.get("language", "en")),
            translation=dict(data.get("translation", {})),
            chunk_id=int(data.get("chunk_id", -1)),
        )

    def to_json(self) -> str:
        """Serialize to a single JSON line."""
        return json.dumps(self.to_dict(), ensure_ascii=False)


class DsrtFile:
    """Manager for a .dsrt subtitle file.

    Provides:
      • Append-only writing for streaming subtitle generation
      • Binary search for cue lookup at any timestamp
      • Full file loading and merging
      • SRT export
      • Thread-safe operations
    """

    def __init__(self, file_path: str | Path | None = None) -> None:
        self._path = Path(file_path) if file_path else None
        self._cues: list[DsrtCue] = []
        self._lock = threading.RLock()
        self._sorted = True
        self.completed: set[int] = set()
        self._window = []
        self._center = -float("inf")

        if self._path and self._path.exists():
            self._load_from_file()

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def cue_count(self) -> int:
        with self._lock:
            return len(self._cues)

    @property
    def duration(self) -> float:
        with self._lock:
            return self._cues[-1].end if self._cues else 0.0

    @property
    def cues(self) -> list[DsrtCue]:
        with self._lock:
            return list(self._cues)

    # ─── File I/O ────────────────────────────────────────────────────────

    def _load_from_file(self) -> None:
        """Load cues from an existing .dsrt file."""
        if not self._path or not self._path.exists():
            return

        with self._lock:
            self.completed.clear()
            self._cues.clear()
            try:
                pending = []
                journal = self._path.suffix == ".journal"
                with open(self._path, "rb") as f:
                    for line_num, line in enumerate(f, 1):
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                            if "completed" in data:
                                index = int(data["completed"])
                                count = int(data.get("count",len(pending)))
                                if index not in self.completed and 0 <= count <= len(pending):
                                    batch = pending[-count:] if count else []
                                    if all(c.chunk_id == index for c in batch):
                                        self._cues.extend(batch)
                                        self.completed.add(index)
                                pending.clear()
                            elif journal:
                                pending.append(DsrtCue.from_dict(data))
                            else:
                                self._cues.append(DsrtCue.from_dict(data))
                        except (ValueError, KeyError, TypeError) as exc:
                            pending.clear()
                            logger.warning("Invalid DSRT line %d: %s", line_num, exc)

                self._sort_cues()
                logger.info("Loaded %d cues from %s", len(self._cues), self._path.name)
            except OSError as exc:
                logger.error("Failed to load DSRT file: %s", exc)

    def save(self, path: str | Path | None = None) -> Path:
        """Write all cues to a .dsrt file (overwrites).

        Args:
            path: Output path. Uses internal path if None.

        Returns:
            Path to the written file.
        """
        target = Path(path) if path else self._path
        if target is None:
            raise ValueError("No output path specified")

        target.parent.mkdir(parents=True, exist_ok=True)

        with self._lock:
            self._sort_cues()
            with open(target, "w", encoding="utf-8") as f:
                for cue in self._cues:
                    f.write(cue.to_json() + "\n")

        logger.info("Saved %d cues → %s", len(self._cues), target.name)
        return target

    def commit_chunk(self, index: int, cues: list[DsrtCue]) -> None:
        """The last record commits the chunk, including chunks with no speech."""
        with self._lock:
            if index in self.completed:
                return
            if self._path:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf8") as stream:
                    # A leading newline isolates a partial record after an interrupted write.
                    lines = [cue.to_json() for cue in cues]
                    lines.append(json.dumps({"completed": index, "count":len(cues)}))
                    stream.write("\n" + "\n".join(lines) + "\n")
            self._cues.extend(cues)
            self._sorted = False
            self.completed.add(index)

    def append_cue(self, cue: DsrtCue) -> None:
        """Append a single cue (streaming write).

        If a file path is set, the cue is also appended to disk
        for crash-recovery.

        Args:
            cue: The DsrtCue to append.
        """
        with self._lock:
            # Deduplicate: skip if overlapping with existing cue with same text
            for existing in self._cues:
                if (abs(existing.start - cue.start) < 0.1
                        and abs(existing.end - cue.end) < 0.1
                        and existing.text == cue.text):
                    return

            self._cues.append(cue)
            self._sorted = False

            # Append to file on disk
            if self._path:
                try:
                    self._path.parent.mkdir(parents=True, exist_ok=True)
                    with open(self._path, "a", encoding="utf-8") as f:
                        f.write(cue.to_json() + "\n")
                except OSError as exc:
                    logger.error("Failed to append cue to disk: %s", exc)

    def append_cues(self, cues: list[DsrtCue]) -> None:
        """Append multiple cues at once."""
        for cue in cues:
            self.append_cue(cue)

    # ─── Lookup ──────────────────────────────────────────────────────────

    def get_active_cue(self, time_sec: float) -> DsrtCue | None:
        """Find the cue active at the given timestamp using binary search.

        Args:
            time_sec: Current playback time in seconds.

        Returns:
            Active DsrtCue or None if no cue covers this time.
        """
        with self._lock:
            if not self._cues:
                return None

            if not self._sorted:
                self._sort_cues()

            # Keep only nearby cues in the render index. Full history serves search/export.
            key = attrgetter("start")
            if abs(time_sec-self._center) >= 60:
                self._center = time_sec
                left = max(0,bisect_left(self._cues,time_sec-120,key=key)-1)
                right = bisect_right(self._cues,time_sec+120,key=key)
                self._window = self._cues[left:right]
            i = bisect_right(self._window,time_sec,key=key)-1
            if i>=0 and self._window[i].is_active_at(time_sec):
                return self._window[i]
            return None

    def get_cues_in_range(
        self, start_sec: float, end_sec: float
    ) -> list[DsrtCue]:
        """Get all cues overlapping a time range.

        Args:
            start_sec: Range start.
            end_sec: Range end.

        Returns:
            List of overlapping cues.
        """
        with self._lock:
            if not self._sorted:
                self._sort_cues()
            return [
                c for c in self._cues
                if c.end > start_sec and c.start < end_sec
            ]

    def get_all_text(self) -> str:
        """Get full transcript as plain text."""
        with self._lock:
            return " ".join(c.text for c in self._cues if c.text.strip())

    # ─── Merging ─────────────────────────────────────────────────────────

    def merge_events(self, events: list[AudioEventResult]) -> None:
        """Merge audio event data into existing cues.

        For each event result, finds overlapping cues and appends
        the event labels to their events list.

        Args:
            events: List of AudioEventResult from YAMNet.
        """
        with self._lock:
            for event_result in events:
                overlapping = self.get_cues_in_range(
                    event_result.timestamp_start,
                    event_result.timestamp_end,
                )
                for cue in overlapping:
                    for ae in event_result.events:
                        if ae.event_name not in cue.events:
                            cue.events.append(ae.event_name)

    def merge_translations(
        self, translations: dict[int, dict[str, str]]
    ) -> None:
        """Merge translations into cues by chunk_id.

        Args:
            translations: Dict of chunk_id → {lang_code: translated_text}.
        """
        with self._lock:
            for cue in self._cues:
                if cue.chunk_id in translations:
                    cue.translation.update(translations[cue.chunk_id])

    # ─── Export ──────────────────────────────────────────────────────────

    def export_srt(self, path: str | Path, language: str | None = None) -> Path:
        """Export cues to SRT format.

        Args:
            path: Output SRT file path.
            language: If set, export translated text for this language.

        Returns:
            Path to the exported SRT file.
        """
        out = Path(path)

        with self._lock:
            self._sort_cues()
            with open(out, "w", encoding="utf-8") as f:
                for i, cue in enumerate(self._cues, 1):
                    text = cue.text
                    if language and language in cue.translation:
                        text = cue.translation[language]

                    text = " ".join([text, *(f"({e})" for e in cue.events)]).strip()
                    f.write(f"{i}\n")
                    f.write(
                        f"{self._format_srt_time(cue.start)} --> "
                        f"{self._format_srt_time(cue.end)}\n"
                    )
                    f.write(f"{text}\n\n")

        logger.info("Exported SRT → %s (%d cues)", out.name, len(self._cues))
        return out

    @staticmethod
    def _format_srt_time(seconds: float) -> str:
        """Format seconds to SRT timestamp (HH:MM:SS,mmm)."""
        seconds = round(seconds, 3)
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        millis = round(seconds * 1000) % 1000
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

    # ─── Cache path generation ───────────────────────────────────────────

    @staticmethod
    def cache_path_for(media_path: str | Path, profile: str = "") -> Path:
        digest = hashlib.sha256(profile.encode())
        # Do not scan multi-GB movies before the first subtitle can appear.
        path = Path(media_path).resolve()
        stat = path.stat()
        digest.update(repr((str(path), stat.st_size, stat.st_mtime_ns)).encode("utf8"))
        size = 256 * 1024
        with path.open("rb") as media:
            for pos in sorted({0, max(0, (stat.st_size-size)//2), max(0, stat.st_size-size)}):
                media.seek(pos)
                digest.update(media.read(size))
        return _DSRT_CACHE_DIR / (digest.hexdigest() + ".dsrt.journal")

    # ─── Internal ────────────────────────────────────────────────────────

    def _sort_cues(self) -> None:
        """Sort cues by start time."""
        self._center = -float("inf")
        self._cues.sort(key=lambda c: c.start)
        self._sorted = True

    def clear(self) -> None:
        """Remove all cues."""
        with self._lock:
            self.completed.clear()
            self._cues.clear()
            if self._path and self._path.exists():
                self._path.unlink()

    def __len__(self) -> int:
        return self.cue_count

    def __iter__(self) -> Iterator[DsrtCue]:
        with self._lock:
            return iter(list(self._cues))


# ─── Factory functions ───────────────────────────────────────────────────────

def create_dsrt_from_segments(
    segments: list[TranscriptSegment],
    events: list[AudioEventResult] | None = None,
    output_path: str | Path | None = None,
) -> DsrtFile:
    """Create a DsrtFile from transcript segments and optional events.

    Args:
        segments: Whisper transcript segments.
        events: YAMNet event results (optional).
        output_path: File path for persistence.

    Returns:
        Populated DsrtFile.
    """
    dsrt = DsrtFile(output_path)

    for seg in segments:
        cue = DsrtCue(
            start=seg.start_sec,
            end=seg.end_sec,
            text=seg.text,
            confidence=seg.confidence,
            language=seg.language,
            chunk_id=seg.chunk_id,
        )
        dsrt.append_cue(cue)

    if events:
        dsrt.merge_events(events)

    return dsrt
