"""Bounded caption jobs. Only the central interval owns words and events."""

from concurrent.futures import ThreadPoolExecutor
from math import ceil
from time import perf_counter

from astra_player.ai.whisper_engine import WhisperEngine
from astra_player.ai.yamnet_engine import YAMNetEngine
from astra_player.audio.audio_extractor import AudioChunk
from astra_player.core.media_engine import extract_audio_segment
from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.utils.logger import get_logger

log = get_logger("cc")


def next_gap(position, duration, audio, completed, paused):
    size = audio.chunk_duration_sec
    current = int(position // size)
    limit = duration if paused else min(duration, position + audio.lookahead_sec)
    for index in range(current, ceil(limit / size)):
        if index not in completed:
            return index
    if paused:
        return next((i for i in range(current) if i not in completed), None)
    return None


def assemble(index, start, end, language, segments, labels):
    cues = []
    cursor = start

    def event_until(stop):
        if labels and stop - cursor >= 0.5:
            cues.append(
                DsrtCue(
                    cursor, stop, "", events=labels, language=language, chunk_id=index
                )
            )

    for segment in segments:
        left, right, text = segment.start_sec, segment.end_sec, segment.text
        if segment.words:
            words = [
                w for w in segment.words if start <= (w.start_sec + w.end_sec) / 2 < end
            ]
            if not words:
                continue
            text = "".join(w.word for w in words).strip()
            left, right = words[0].start_sec, words[-1].end_sec
        elif not start <= (left + right) / 2 < end:
            continue
        left, right = max(left, cursor), min(right, end)
        if right <= left or not text:
            continue
        event_until(left)
        cues.append(
            DsrtCue(
                left,
                right,
                text,
                events=labels,
                confidence=segment.confidence,
                language=language,
                chunk_id=index,
            )
        )
        cursor = right
    event_until(end)
    return cues


class CaptionAnalyzer:
    """One extraction, two parallel analyzers, one synchronized result."""

    def __init__(self, config):
        self.config = config
        self.whisper = None
        self.events = YAMNetEngine(config.yamnet)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="events")

    def analyze(self, media, index):
        audio = self.config.audio
        start = index * audio.chunk_duration_sec
        end = min(media.duration_sec, start + audio.chunk_duration_sec)
        left = max(0, start - audio.overlap_sec)
        right = min(media.duration_sec, end + audio.overlap_sec)
        path = str(media.file_path)
        t = perf_counter()
        wave = extract_audio_segment(path, left, right - left, audio_track=media.audio_track)
        chunk = AudioChunk(index, left, right, wave, 16000, path)
        future = None
        if self.config.yamnet.enabled:
            samples = wave[round((start - left) * 16000) : round((end - left) * 16000)]
            future = self.pool.submit(
                self.events.classify,
                AudioChunk(index, start, end, samples, 16000, path),
            )
        try:
            if self.whisper is None:
                self.whisper = WhisperEngine(self.config.whisper)
            if not self.whisper.is_available:
                raise RuntimeError("Install faster-whisper to enable CC")
            segments = self.whisper.transcribe(chunk)
        finally:
            labels = [e.event_name for e in future.result().events] if future else []
        log.info(
            "Chunk %d [%.2f,%.2f] took %.3fs", index, start, end, perf_counter() - t
        )
        return assemble(
            index, start, end, self.config.whisper.language, segments, labels
        )

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
