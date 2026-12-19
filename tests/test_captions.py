import threading
import time
import pytest
from PySide6.QtCore import QCoreApplication

from astra_player.ai.whisper_engine import TranscriptSegment, TranscriptWord
from astra_player.core.media_engine import MediaInfo
from astra_player.pipeline.captions import assemble, next_gap
from astra_player.pipeline.pipeline_controller import PipelineController
from astra_player.subtitle import dsrt_writer
from astra_player.subtitle.dsrt_writer import DsrtFile, DsrtCue
from astra_player.utils.config import AudioConfig, AstraConfig


class Analyzer:
    def __init__(self):
        self.jobs = []
        self.gate = threading.Event()
        self.gate.set()

    def analyze(self, media, index):
        self.jobs.append(index)
        assert self.gate.wait(4)
        if index == 1:
            return []
        return [
            DsrtCue(index * 8, index * 8 + 1, "hello", events=["Music"], chunk_id=index)
        ]

    def close(self):
        self.gate.set()


@pytest.fixture
def controller(tmp_path, monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    monkeypatch.setattr(dsrt_writer, "_DSRT_CACHE_DIR", tmp_path)
    path = tmp_path / "media"
    path.write_bytes(b"video")
    c = PipelineController(analyzer=Analyzer())
    c.config = AstraConfig()
    c.initialize_for_media(MediaInfo(path, "video", 18, 1))
    yield c
    c.shutdown()
    app.processEvents()


def until(check):
    deadline = time.monotonic() + 5
    while not check():
        QCoreApplication.processEvents()
        time.sleep(0.005)
        assert time.monotonic() < deadline


def test_short_clip_resume_and_silence(controller):
    c = controller
    assert not c.analyzer.jobs
    c.enable_cc(0.2)
    until(lambda: c.dsrt_file and len(c.dsrt_file.completed) == 3)
    assert c.get_active_subtitle(0.5).text == "hello"
    c.disable_cc()
    assert c.get_active_subtitle(0.5) is None
    c.initialize_for_media(c.media)
    c.enable_cc(0.2)
    until(lambda: c.dsrt_file is not None)
    assert c.analyzer.jobs == [0, 1, 2]
    assert c.dsrt_file.completed == {0, 1, 2}
    assert c.event_index.total_events == 2
    assert c.get_pipeline_stats()["buffered_until"] == 18
    assert c.get_active_subtitle(16.5).text == "hello"


def test_seek_burst_long_media(controller):
    c = controller
    c.media.duration_sec = 9000
    c.analyzer.gate.clear()
    c.enable_cc(0)
    until(lambda: c.analyzer.jobs)
    for position in (8000, 10, 8700, 120, 8999):
        c.on_seek(position)
    c.analyzer.gate.set()
    until(lambda: c.get_active_subtitle(8992.1))
    assert c.analyzer.jobs == [0, 1124]
    assert c.dsrt_file.completed == {1124}
    c.on_seek(8)
    until(lambda: 4 in c.dsrt_file.completed)
    assert c.analyzer.jobs[2:] == [1, 2, 3, 4]
    assert c.get_pipeline_stats()["buffered_until"] == 40


def test_disable_inflight_and_pause(controller):
    c = controller
    c.analyzer.gate.clear()
    c.enable_cc()
    until(lambda: c.analyzer.jobs)
    c.disable_cc()
    c.analyzer.gate.set()
    until(lambda: not c._busy)
    assert not c.dsrt_file.completed
    c.enable_cc(17, paused=True)
    until(lambda: len(c.dsrt_file.completed) == 3)
    assert c.analyzer.jobs == [0, 2, 0, 1]


def test_cache_identity(tmp_path):
    p = tmp_path / "media"
    p.write_bytes(b"one")
    first = DsrtFile.cache_path_for(p, "en")
    assert first != DsrtFile.cache_path_for(p, "fr")
    p.write_bytes(b"two")
    assert first != DsrtFile.cache_path_for(p, "en")


def test_word_ownership_and_events(tmp_path):
    seg = TranscriptSegment(
        "first second",
        7,
        9,
        words=[TranscriptWord(" first", 7, 8, 1), TranscriptWord(" second", 8, 9, 1)],
    )
    left = assemble(0, 0, 8, "en", [seg], ["Music"])
    right = assemble(1, 8, 16, "en", [seg], ["Music"])
    assert [c.text for c in left + right] == ["", "first", "second", ""]
    f = DsrtFile()
    f.commit_chunk(0, left)
    assert "(Music)" in f.export_srt(tmp_path / "test.srt").read_text()


def test_gaps():
    config = AudioConfig()
    assert next_gap(8, 9000, config, {1, 3, 4}, False) == 2
    assert next_gap(8, 9000, config, {1, 2, 3, 4}, False) is None


def test_interrupted_chunk_and_render_window(tmp_path):
    path = tmp_path / "test.dsrt.journal"
    d = DsrtFile(path)
    d.commit_chunk(0, [DsrtCue(0, 1, "first", chunk_id=0)])
    assert d.get_active_cue(0).text == "first"
    with path.open("a") as f:
        f.write(DsrtCue(8, 9, "partial", chunk_id=1).to_json() + '\n{"comp')
    recovered = DsrtFile(path)
    assert recovered.completed == {0}
    recovered.commit_chunk(1, [DsrtCue(8, 9, "second", chunk_id=1)])
    recovered.commit_chunk(900, [DsrtCue(7200, 7201, "later", chunk_id=900)])
    replay = DsrtFile(path)
    assert len(replay) == 3
    assert replay.get_active_cue(7200).text == "later"
    assert replay.get_active_cue(8).text == "second"
    assert replay.get_active_cue(9) is None


def test_media_switch_drops_old_cues(controller, tmp_path):
    c = controller
    c.analyzer.gate.clear()
    c.enable_cc()
    until(lambda: c.analyzer.jobs)
    path = tmp_path / "new-file"
    path.write_bytes(b"different")
    c.initialize_for_media(MediaInfo(path, "video", 17, 1))
    c.enable_cc(16)
    c.analyzer.gate.set()
    until(lambda: c.dsrt_file is not None and 2 in c.dsrt_file.completed)
    assert c.dsrt_file.completed == {2}
    assert c.get_active_subtitle(0.3) is None


def test_model_error_can_retry(controller, monkeypatch):
    c = controller
    errors = []
    c.pipeline_error.connect(errors.append)

    def fail(media, index):
        raise FileNotFoundError("Missing local model")

    with monkeypatch.context() as m:
        m.setattr(c.analyzer, "analyze", fail)
        c.enable_cc()
        until(lambda: errors)
    assert not c.is_active and not c.dsrt_file.completed
    c.enable_cc()
    until(lambda: c.get_active_subtitle(0.5))


def test_audio_track_is_part_of_cache_key(controller):
    from dataclasses import replace

    c = controller
    c.enable_cc()
    until(lambda: c.dsrt_file is not None and len(c.dsrt_file.completed) == 3)
    original = c.dsrt_file._path
    c.initialize_for_media(replace(c.media, audio_track=1))
    c.enable_cc()
    until(lambda: c.dsrt_file is not None)
    assert c.dsrt_file._path != original


def test_map_selected_audio_track(monkeypatch):
    from astra_player.core import media_engine
    from types import SimpleNamespace

    def fake_run(cmd, **kwargs):
        assert cmd[cmd.index("-map") + 1] == "0:a:1"
        return SimpleNamespace(returncode=0, stdout=b"\0\0")

    monkeypatch.setattr(media_engine, "_find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(media_engine.subprocess, "run", fake_run)
    media_engine.extract_audio_segment("dual.mkv", 0, 8, audio_track=1)


def test_sidecar_timeout_and_crash_are_recoverable():
    from astra_player.pipeline.sidecar import LocalInference

    c = LocalInference(AstraConfig(), timeout=0)
    try:
        with pytest.raises(TimeoutError):
            c.analyze(None, 0)
        assert c._worker is None
        process, _ = c._start()
        process.kill()
        process.join(timeout=5)
        c.timeout = 5
        with pytest.raises(RuntimeError, match="worker stopped"):
            c.analyze(None, 0)
        assert c._worker is None
    finally:
        c.close()
