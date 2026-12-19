"""Playhead-first CC scheduler. All state is owned by the Qt thread."""

from concurrent.futures import ThreadPoolExecutor
from math import ceil, isfinite
import threading

from PySide6.QtCore import QObject, Signal, Qt
from astra_player.ai.yamnet_engine import AudioEvent
from astra_player.core.media_engine import detect_scenes
from astra_player.events.event_index import EventIndex, TextIndex
from astra_player.events.search_engine import SearchEngine
from astra_player.pipeline.captions import next_gap
from astra_player.pipeline.sidecar import LocalInference
from astra_player.subtitle.dsrt_writer import DsrtFile
from astra_player.utils.config import get_config
from astra_player.utils.logger import PerfTimer, get_logger

logger = get_logger("pipeline")


class PipelineController(QObject):
    subtitle_ready = Signal(object)
    pipeline_error = Signal(str)
    scene_detected = Signal(object)
    _finished = Signal(object)
    _scene_result = Signal(object, object)

    def __init__(self, parent=None, analyzer=None):
        super().__init__(parent)
        self.config = get_config()
        self.analyzer = analyzer or LocalInference(self.config)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="CC")
        self._finished.connect(self._accept, Qt.ConnectionType.QueuedConnection)
        self._scene_result.connect(
            self._accept_scenes, Qt.ConnectionType.QueuedConnection
        )
        self._busy = False
        self._epoch = 0
        self._closed = False
        self.initialize_for_media(None)

    def initialize_for_media(self, media):
        self.disable_cc()
        self.media = media
        self.position = 0
        self.paused = False
        self.dsrt_file = None
        self.event_index = EventIndex()
        self.text_index = TextIndex()
        self.search_engine = SearchEngine(self.event_index, self.text_index, None)
        self.scenes = []

    def enable_cc(self, position=0, paused=False):
        if not self.media or self._closed:
            return
        audio = self.config.audio
        if not all(
            isfinite(x) and x > 0
            for x in (
                audio.chunk_duration_sec,
                audio.lookahead_sec,
                self.media.duration_sec,
            )
        ):
            self.pipeline_error.emit("Invalid audio duration or look-ahead settings")
            return
        self.is_active = True
        self.feed_position(position, paused)

    def disable_cc(self):
        self.is_active = False
        self._epoch += 1

    def on_seek(self, position):
        self._epoch += 1
        self.feed_position(position, self.paused)

    def feed_position(self, position, paused=False):
        if self.media:
            self.position = min(max(position, 0), self.media.duration_sec)
            self.paused = paused
            self._schedule()

    def _schedule(self):
        # Capacity one. While a job runs, ticks replace the requested position.
        if not self.is_active or self._busy or self._closed:
            return
        media = self.media
        epoch = self._epoch
        if self.dsrt_file is None:
            profile = repr(
                (
                    "cc-v3",
                    media.audio_track,
                    self.config.whisper,
                    self.config.audio.chunk_duration_sec,
                    self.config.audio.overlap_sec,
                    self.config.yamnet,
                )
            )
            index = None
            future = self._pool.submit(
                lambda: DsrtFile(DsrtFile.cache_path_for(media.file_path, profile))
            )
        else:
            index = next_gap(
                self.position,
                media.duration_sec,
                self.config.audio,
                self.dsrt_file.completed,
                self.paused,
            )
            if index is None:
                return
            future = self._pool.submit(self.analyzer.analyze, media, index)
        self._busy = True

        def notify(done):
            if not self._closed:
                self._finished.emit((epoch, media, index, done))

        future.add_done_callback(notify)

    def _accept(self, payload):
        epoch, media, index, future = payload
        self._busy = False
        if not self.is_active or self._closed:
            return
        if media is not self.media or (index is not None and epoch != self._epoch):
            self._schedule()
            return
        try:
            result = future.result()
            if index is None:
                self.dsrt_file = result
                self.search_engine.set_dsrt(result)
                cues = result.cues
            else:
                cues = result
                with PerfTimer("DSRT write"):
                    self.dsrt_file.commit_chunk(index, cues)
            for cue in cues:
                self.text_index.add_cue(cue)
                for label in cue.events:
                    self.event_index.add_event(
                        AudioEvent(label, -1, 0, cue.start, cue.end, cue.chunk_id)
                    )
                self.subtitle_ready.emit(cue)
        except Exception as exc:
            logger.exception("CC failed")
            self.disable_cc()
            self.pipeline_error.emit(str(exc))
            return
        self._schedule()

    def get_active_subtitle(self, position):
        if self.is_active and self.dsrt_file is not None:
            return self.dsrt_file.get_active_cue(position)
        return None

    def get_pipeline_stats(self):
        size = self.config.audio.chunk_duration_sec
        duration = self.media.duration_sec
        done = self.dsrt_file.completed if self.dsrt_file is not None else set()
        i = int(self.position // size)
        while i in done:
            i += 1
        return dict(
            extraction_progress=len(done) / ceil(duration / size),
            buffered_until=min(duration, max(self.position, i * size)),
            dsrt_cues=len(self.dsrt_file) if self.dsrt_file else 0,
            indexed_words=self.text_index.word_count,
        )

    def run_scene_detection(self):
        media = self.media
        if not media:
            return

        def detect():
            try:
                result = detect_scenes(
                    media.file_path, threshold=self.config.pipeline.scene_threshold
                )
            except Exception as exc:
                result = exc
            if not self._closed:
                self._scene_result.emit(media, result)

        threading.Thread(target=detect, daemon=True).start()

    def _accept_scenes(self, media, result):
        if media is self.media:
            if isinstance(result, Exception):
                self.pipeline_error.emit(str(result))
            else:
                self.scenes = result
                self.scene_detected.emit(result)

    def shutdown(self):
        self.disable_cc()
        self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)
        self.analyzer.close()
