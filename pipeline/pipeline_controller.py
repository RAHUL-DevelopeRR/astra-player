"""
Astra Player - Pipeline Controller

Orchestrates the entire AI processing pipeline. Connects the audio
extractor, Whisper engine, YAMNet engine, translation engine, subtitle
writer, and search indexes through the thread manager.

Implements:
  • Ahead-of-playback processing (30s look-ahead window)
  • Parallel AI inference (Whisper + YAMNet run simultaneously)
  • Seek reset (flush queues, restart from new position)
  • Progressive subtitle generation
  • Scene detection coordination
"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal, Slot

from astra_player.audio.audio_extractor import AudioChunk, AudioExtractor
from astra_player.ai.whisper_engine import WhisperEngine, TranscriptSegment
from astra_player.ai.yamnet_engine import YAMNetEngine, AudioEventResult
from astra_player.ai.translator_engine import TranslatorEngine
from astra_player.subtitle.dsrt_writer import DsrtFile, DsrtCue
from astra_player.events.event_index import EventIndex, TextIndex
from astra_player.events.search_engine import SearchEngine
from astra_player.core.media_engine import MediaInfo, detect_scenes, SceneBoundary
from astra_player.pipeline.thread_manager import (
    ThreadManager, WorkerThread, WorkerState,
)
from astra_player.utils.config import get_config
from astra_player.utils.logger import get_logger

logger = get_logger("pipeline.controller")


# ─── Specialized Worker Threads ──────────────────────────────────────────────

class AudioExtractionWorker(WorkerThread):
    """Worker that extracts audio chunks ahead of playback.

    Reads playback position from input queue, extracts audio chunks
    using the AudioExtractor, and fans them out to Whisper and YAMNet
    input queues.
    """

    def __init__(
        self,
        extractor: AudioExtractor,
        whisper_queue: queue.Queue,
        yamnet_queue: queue.Queue,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            name="AudioExtractor",
            input_queue=kwargs.get("input_queue", queue.Queue()),
            **{k: v for k, v in kwargs.items() if k != "input_queue"},
        )
        self._extractor = extractor
        self._whisper_queue = whisper_queue
        self._yamnet_queue = yamnet_queue

    def process_item(self, position_sec: float) -> None:
        """Extract audio chunks ahead of the given position."""
        chunks = self._extractor.extract_chunks_ahead(position_sec)

        for chunk in chunks:
            # Fan out to both AI engines
            try:
                self._whisper_queue.put(chunk, timeout=1.0)
            except queue.Full:
                logger.warning("Whisper queue full, dropping chunk %d", chunk.chunk_id)

            try:
                self._yamnet_queue.put(chunk, timeout=1.0)
            except queue.Full:
                logger.warning("YAMNet queue full, dropping chunk %d", chunk.chunk_id)


class WhisperWorker(WorkerThread):
    """Worker that runs Whisper inference on audio chunks."""

    def __init__(self, engine: WhisperEngine, **kwargs: Any) -> None:
        super().__init__(name="WhisperInference", **kwargs)
        self._engine = engine

    def process_item(self, chunk: AudioChunk) -> list[TranscriptSegment]:
        """Transcribe an audio chunk."""
        return self._engine.transcribe(chunk)


class YAMNetWorker(WorkerThread):
    """Worker that runs YAMNet inference on audio chunks."""

    def __init__(self, engine: YAMNetEngine, **kwargs: Any) -> None:
        super().__init__(name="YAMNetInference", **kwargs)
        self._engine = engine

    def process_item(self, chunk: AudioChunk) -> AudioEventResult:
        """Classify audio events in a chunk."""
        return self._engine.classify(chunk)


class SubtitleAssemblyWorker(WorkerThread):
    """Worker that assembles DSRT cues from Whisper + YAMNet output.

    Reads from both Whisper and YAMNet output queues, merges events
    into transcript segments, and produces DsrtCue objects.
    """

    def __init__(
        self,
        dsrt_file: DsrtFile,
        whisper_queue: queue.Queue,
        yamnet_queue: queue.Queue,
        event_index: EventIndex,
        text_index: TextIndex,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="SubtitleAssembly", **kwargs)
        self._dsrt = dsrt_file
        self._whisper_queue = whisper_queue
        self._yamnet_queue = yamnet_queue
        self._event_index = event_index
        self._text_index = text_index
        self._pending_events: dict[int, AudioEventResult] = {}
        self._pending_segments: dict[int, list[TranscriptSegment]] = {}

    def process_item(self, item: Any) -> list[DsrtCue] | None:
        """Process incoming transcript segments or event results.

        This worker has a custom run loop that reads from both
        whisper and yamnet queues.
        """
        # This is handled in the custom run() below
        return None

    def run(self) -> None:
        """Custom run loop: read from both Whisper and YAMNet queues."""
        self._state = WorkerState.RUNNING
        logger.info("Worker [%s] started (dual-queue)", self.name)

        while not self._stop_event.is_set():
            # Try to get Whisper results
            try:
                segments = self._whisper_queue.get(timeout=0.5)
                if isinstance(segments, list):
                    self._process_segments(segments)
                self._whisper_queue.task_done()
            except queue.Empty:
                pass

            # Try to get YAMNet results
            try:
                event_result = self._yamnet_queue.get(timeout=0.5)
                if isinstance(event_result, AudioEventResult):
                    self._process_events(event_result)
                self._yamnet_queue.task_done()
            except queue.Empty:
                pass

        self._state = WorkerState.STOPPED
        logger.info("Worker [%s] stopped", self.name)

    def _process_segments(self, segments: list[TranscriptSegment]) -> None:
        """Process Whisper transcript segments into DSRT cues."""
        for seg in segments:
            # Create DSRT cue
            events_for_chunk = self._pending_events.get(seg.chunk_id)
            event_names: list[str] = []
            if events_for_chunk:
                event_names = [e.event_name for e in events_for_chunk.events]

            cue = DsrtCue(
                start=seg.start_sec,
                end=seg.end_sec,
                text=seg.text,
                confidence=seg.confidence,
                language=seg.language,
                events=event_names,
                chunk_id=seg.chunk_id,
            )

            # Append to DSRT file (persists to disk)
            self._dsrt.append_cue(cue)

            # Update indexes
            self._text_index.add_segment(seg)

            self._stats.items_processed += 1

            # Notify callbacks
            for cb in self._callbacks:
                try:
                    cb(cue)
                except Exception as exc:
                    logger.error("[%s] Callback error: %s", self.name, exc)

    def _process_events(self, result: AudioEventResult) -> None:
        """Process YAMNet event results."""
        self._pending_events[result.chunk_id] = result
        self._event_index.add_event_result(result)

        # Create event-only cues for non-speech sounds
        if not result.has_speech and result.events:
            for event in result.events:
                if event.event_name.lower() != "speech":
                    cue = DsrtCue(
                        start=event.timestamp_start,
                        end=event.timestamp_end,
                        text=f"({event.event_name})",
                        events=[event.event_name],
                        confidence=event.confidence,
                        chunk_id=result.chunk_id,
                    )
                    self._dsrt.append_cue(cue)

                    for cb in self._callbacks:
                        try:
                            cb(cue)
                        except Exception as exc:
                            logger.error("[%s] Callback error: %s", self.name, exc)


class TranslationWorker(WorkerThread):
    """Worker that translates DSRT cues into target languages."""

    def __init__(
        self,
        engine: TranslatorEngine,
        dsrt_file: DsrtFile,
        **kwargs: Any,
    ) -> None:
        super().__init__(name="Translation", **kwargs)
        self._engine = engine
        self._dsrt = dsrt_file

    def process_item(self, cue: DsrtCue) -> DsrtCue:
        """Translate a cue into all configured target languages."""
        if not self._engine.is_available:
            return cue

        config = get_config().translation
        for target_lang in config.target_langs:
            translated = self._engine.translate_text(
                cue.text, cue.language, target_lang
            )
            if translated != cue.text:
                cue.translation[target_lang] = translated

        return cue


# ─── Pipeline Controller ─────────────────────────────────────────────────────

class PipelineController(QObject):
    """Orchestrates the entire AI processing pipeline.

    Connects all components (extractor, engines, workers, indexes)
    and manages the data flow. Provides a clean signal-based interface
    for the UI layer.

    Signals:
        subtitle_ready(DsrtCue): New subtitle cue available.
        event_detected(AudioEventResult): New audio event detected.
        pipeline_progress(float): Overall pipeline progress (0.0-1.0).
        pipeline_error(str): Error message from any pipeline stage.
        scene_detected(list): Scene boundaries detected.
    """

    subtitle_ready = Signal(object)       # DsrtCue
    event_detected = Signal(object)       # AudioEventResult
    pipeline_progress = Signal(float)
    pipeline_error = Signal(str)
    scene_detected = Signal(object)       # list[SceneBoundary]

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = get_config()

        # Components
        self._extractor = AudioExtractor()
        self._whisper = WhisperEngine()
        self._yamnet = YAMNetEngine()
        self._translator = TranslatorEngine()
        self._dsrt: DsrtFile | None = None
        self._event_index = EventIndex()
        self._text_index = TextIndex()
        self._search_engine: SearchEngine | None = None
        self._thread_manager = ThreadManager()
        self._scenes: list[SceneBoundary] = []

        # State
        self._media_info: MediaInfo | None = None
        self._active = False
        self._extraction_timer: threading.Timer | None = None

    @property
    def dsrt_file(self) -> DsrtFile | None:
        return self._dsrt

    @property
    def event_index(self) -> EventIndex:
        return self._event_index

    @property
    def text_index(self) -> TextIndex:
        return self._text_index

    @property
    def search_engine(self) -> SearchEngine | None:
        return self._search_engine

    @property
    def scenes(self) -> list[SceneBoundary]:
        return self._scenes

    @property
    def is_active(self) -> bool:
        return self._active

    def initialize_for_media(self, media_info: MediaInfo) -> None:
        """Initialize the pipeline for a new media file.

        Sets up the audio extractor, creates/loads DSRT cache,
        initializes indexes, and prepares worker threads.

        Args:
            media_info: Metadata for the media file.
        """
        self.shutdown()

        self._media_info = media_info
        file_path = str(media_info.file_path)

        # Configure audio extractor
        self._extractor.configure(file_path, media_info.duration_sec)

        # Load or create DSRT cache
        dsrt_path = DsrtFile.cache_path_for(file_path)
        self._dsrt = DsrtFile(dsrt_path)

        # Reset indexes
        self._event_index.clear()
        self._text_index.clear()

        # Re-index existing cues
        for cue in self._dsrt.cues:
            self._text_index.add_cue(cue)

        # Setup search engine
        self._search_engine = SearchEngine(
            self._event_index, self._text_index, self._dsrt
        )

        # Create thread manager and queues
        self._thread_manager = ThreadManager()

        self._setup_workers()

        logger.info(
            "Pipeline initialized for: %s (%.1fs, %d cached cues)",
            media_info.file_path.name,
            media_info.duration_sec,
            self._dsrt.cue_count,
        )

    def _setup_workers(self) -> None:
        """Create and register all worker threads."""
        tm = self._thread_manager

        # Audio extraction worker
        extraction_input = tm.get_queue("audio_chunks")
        whisper_input = tm.get_queue("whisper_input")
        yamnet_input = tm.get_queue("yamnet_input")

        audio_worker = AudioExtractionWorker(
            extractor=self._extractor,
            whisper_queue=whisper_input,
            yamnet_queue=yamnet_input,
            input_queue=extraction_input,
        )
        tm.register_worker(audio_worker)

        # Whisper worker
        whisper_output = tm.get_queue("whisper_output")
        whisper_worker = WhisperWorker(
            engine=self._whisper,
            input_queue=whisper_input,
            output_queue=whisper_output,
        )
        tm.register_worker(whisper_worker)

        # YAMNet worker
        yamnet_output = tm.get_queue("yamnet_output")
        yamnet_worker = YAMNetWorker(
            engine=self._yamnet,
            input_queue=yamnet_input,
            output_queue=yamnet_output,
        )
        tm.register_worker(yamnet_worker)

        # Subtitle assembly worker
        assembly_worker = SubtitleAssemblyWorker(
            dsrt_file=self._dsrt,
            whisper_queue=whisper_output,
            yamnet_queue=yamnet_output,
            event_index=self._event_index,
            text_index=self._text_index,
            input_queue=tm.get_queue("subtitle_assembly"),
        )
        assembly_worker.add_callback(self._on_cue_ready)
        tm.register_worker(assembly_worker)

        # Translation worker
        translation_input = tm.get_queue("translation_input")
        translation_worker = TranslationWorker(
            engine=self._translator,
            dsrt_file=self._dsrt,
            input_queue=translation_input,
        )
        tm.register_worker(translation_worker)

    def start(self) -> None:
        """Start the AI pipeline (all worker threads)."""
        if self._active:
            return

        self._thread_manager.start_all()
        self._active = True
        logger.info("Pipeline started")

    def stop(self) -> None:
        """Stop the pipeline (preserves state for resume)."""
        self._active = False
        self._extractor.stop()
        self._thread_manager.stop_all()
        logger.info("Pipeline stopped")

    def shutdown(self) -> None:
        """Full shutdown: stop threads, save state, release resources."""
        self.stop()

        if self._dsrt:
            self._dsrt.save()

        self._event_index.clear()
        self._text_index.clear()
        self._scenes.clear()

    def feed_position(self, position_sec: float) -> None:
        """Feed the current playback position to trigger ahead-of-playback extraction.

        Called periodically by the UI (e.g., every 500ms) to keep
        the pipeline extracting audio ahead of the viewer.

        Args:
            position_sec: Current playback time in seconds.
        """
        if not self._active or self._media_info is None:
            return

        try:
            extraction_queue = self._thread_manager.get_queue("audio_chunks")
            extraction_queue.put(position_sec, timeout=0.5)
        except queue.Full:
            pass  # Pipeline is keeping up; skip this tick

        # Emit progress
        progress = self._extractor.progress
        self.pipeline_progress.emit(progress)

    def on_seek(self, position_sec: float) -> None:
        """Handle seek: flush queues and restart extraction from new position.

        Args:
            position_sec: New playback position after seek.
        """
        logger.info("Pipeline seek → %.1fs", position_sec)

        # Flush all pending work
        self._thread_manager.flush_all_queues()

        # Reset extractor cursor
        self._extractor.reset_to_position(position_sec)

        # Immediately feed the new position
        self.feed_position(position_sec)

    def get_active_subtitle(self, time_sec: float) -> DsrtCue | None:
        """Get the subtitle cue active at the given time.

        Args:
            time_sec: Current playback time in seconds.

        Returns:
            Active DsrtCue or None.
        """
        if self._dsrt:
            return self._dsrt.get_active_cue(time_sec)
        return None

    def run_scene_detection(self) -> None:
        """Run scene detection in a background thread."""
        if self._media_info is None:
            return

        def _detect() -> None:
            try:
                scenes = detect_scenes(
                    self._media_info.file_path,
                    threshold=self._config.pipeline.scene_threshold,
                )
                self._scenes = scenes
                self.scene_detected.emit(scenes)
                logger.info("Scene detection complete: %d scenes", len(scenes))
            except Exception as exc:
                logger.error("Scene detection failed: %s", exc)
                self.pipeline_error.emit(f"Scene detection failed: {exc}")

        thread = threading.Thread(target=_detect, name="SceneDetection", daemon=True)
        thread.start()

    def _on_cue_ready(self, cue: DsrtCue) -> None:
        """Callback when a new subtitle cue is assembled."""
        self.subtitle_ready.emit(cue)

        # Feed to translation if enabled
        if self._config.translation.enabled:
            try:
                translation_queue = self._thread_manager.get_queue("translation_input")
                translation_queue.put(cue, timeout=0.5)
            except queue.Full:
                pass

    def get_pipeline_stats(self) -> dict[str, Any]:
        """Get comprehensive pipeline statistics."""
        stats: dict[str, Any] = {
            "active": self._active,
            "extraction_progress": self._extractor.progress,
            "dsrt_cues": self._dsrt.cue_count if self._dsrt else 0,
            "event_types": len(self._event_index.event_types),
            "indexed_words": self._text_index.word_count,
            "scenes": len(self._scenes),
            "workers": {},
            "queues": self._thread_manager.get_queue_sizes(),
        }

        for name, ws in self._thread_manager.get_all_stats().items():
            stats["workers"][name] = {
                "state": ws.state.name,
                "processed": ws.items_processed,
                "errors": ws.errors,
                "queue_size": ws.queue_size,
            }

        return stats
