"""Probe playback, cold CC, seeking and cache reuse with a local speech video."""

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from astra_player.utils import config
from astra_player.subtitle import dsrt_writer
from astra_player.ui.main_window import MainWindow


def process_events_for(milliseconds):
    # QTest.qWait can hold the GIL while Qt Multimedia tears down a decoder.
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def wait(condition):
    until = time.monotonic() + 120
    while not condition():
        if time.monotonic() > until:
            raise TimeoutError("Playback or CC timed out")
        process_events_for(30)


def probe(path, tmp):
    config._CONFIG_FILE = tmp / "config.json"
    dsrt_writer._DSRT_CACHE_DIR = tmp
    w = MainWindow()
    w.show()
    p, c, cc = w._playback, w._pipeline, w._controls.cc
    renderer = w._video_widget.subtitle_renderer
    ticks = [time.monotonic()]
    timer = QTimer(w)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start(16)
    errors = []
    p.media_error.connect(errors.append)
    c.pipeline_error.connect(errors.append)
    try:
        for mode in ["cold", "reopen"]:
            w._load_file(str(path))
            wait(
                lambda: (
                    errors
                    or (
                        cc.isEnabled()
                        and p.is_playing
                        and p.position_sec > 0.1
                        and not w._video_widget.video_output.image.isNull()
                    )
                )
            )
            assert not errors, errors
            start = time.monotonic()
            QTest.mouseClick(cc, Qt.LeftButton)
            wait(
                lambda: (
                    errors or (c.dsrt_file is not None and 0 in c.dsrt_file.completed)
                )
            )
            assert not errors, errors
            first = time.monotonic() - start
            p.pause()
            wait(lambda: any(q.text for q in c.dsrt_file.cues))
            cue = next(q for q in c.dsrt_file.cues if q.text)
            for pos in (p.duration_ms - 300, 500, round(500 * (cue.start + cue.end))):
                p.seek(pos)
                process_events_for(120)
            wait(
                lambda: (
                    renderer._current_cue is cue
                    and c.get_active_subtitle(p.position_sec) is cue
                )
            )
            print(mode, round(first, 3), "s to chunk zero", cue.text, flush=True)
            QTest.mouseClick(cc, Qt.LeftButton)
            assert renderer._current_cue is None and not c.is_active and not errors, (
                errors
            )
        print(
            "Longest Qt tick interval (ms)",
            round(1000 * max(b - a for a, b in zip(ticks, ticks[1:]))),
        )
    finally:
        w.close()


if __name__ == "__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        probe(Path(sys.argv[1]).resolve(strict=True), Path(tmp))
