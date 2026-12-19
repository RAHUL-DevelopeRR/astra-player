"""Exercise real playback and seek bursts. Measures the player and its children."""

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def profile(path, tmp):
    import psutil
    from check_video import (
        QApplication,
        MainWindow,
        config,
        dsrt_writer,
        process_events_for,
        wait,
    )
    from PySide6.QtCore import QTimer

    config._CONFIG_FILE = tmp / "config.json"
    dsrt_writer._DSRT_CACHE_DIR = tmp
    app = QApplication([])
    w = MainWindow()
    w.show()
    p, c, cc = w._playback, w._pipeline, w._controls.cc
    proc = psutil.Process()
    phase = "playback"
    peaks = {}
    errors = []
    p.media_error.connect(errors.append)
    c.pipeline_error.connect(errors.append)
    ticks = []

    def sample():
        ticks.append(time.monotonic())
        rss = 0
        for child in [proc, *proc.children(recursive=True)]:
            try:
                rss += child.memory_info().rss
            except psutil.Error:
                pass
        peaks[phase] = max(peaks.get(phase, 0), round(rss / 1048576, 1))

    timer = QTimer(w)
    timer.timeout.connect(sample)
    timer.start(100)
    try:
        w._load_file(str(path))
        wait(lambda: errors or (p.is_playing and p.position_sec > 1 and cc.isEnabled()))
        assert not errors, errors
        sample()
        phase = "captions"
        cc.click()
        wait(
            lambda: (
                errors or (c.dsrt_file is not None and len(c.dsrt_file.completed) >= 3)
            )
        )
        assert not errors and any(q.text for q in c.dsrt_file.cues), errors
        sample()
        phase = "seeks"
        for i in range(30):
            p.seek((i * 17313) % (p.duration_ms - 2000))
            process_events_for(100)
        p.seek(500)
        wait(lambda: errors or c.get_active_subtitle(p.position_sec) is not None)
        assert not errors, errors
        print(
            "Peak tree RSS MiB",
            peaks,
            "max sample gap",
            round(max(b - a for a, b in zip(ticks, ticks[1:])), 3),
            flush=True,
        )
    finally:
        timer.stop()
        w.close()
        app.quit()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        profile(Path(sys.argv[1]).resolve(strict=True), Path(tmp))
