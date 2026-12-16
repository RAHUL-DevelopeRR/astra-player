"""Run the actual Qt player on caption-free MP4s. Never reads the references."""

import hashlib
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from astra_player.subtitle import dsrt_writer
from astra_player.ui.main_window import MainWindow
from astra_player.utils import config
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def wait(fn, timeout=120):
    until = time.monotonic() + timeout
    while not fn():
        if time.monotonic() > until:
            raise TimeoutError("Qt action timed out")
        loop = QEventLoop()
        QTimer.singleShot(30, loop.quit)
        loop.exec()


def run(root, tmp):
    config._CONFIG_FILE = tmp / "config.json"
    dsrt_writer._DSRT_CACHE_DIR = tmp
    out = root / "out"
    out.mkdir(exist_ok=True)
    w = MainWindow()
    w.resize(1120, 660)
    w.show()
    p = w._playback
    c = w._pipeline
    cc = w._controls.cc
    renderer = w._video_widget.subtitle_renderer
    errors = []
    p.media_error.connect(errors.append)
    c.pipeline_error.connect(errors.append)
    try:
        for path in sorted((root / "clips").glob("*.mp4")):
            if sys.argv[2:] and path.stem not in sys.argv[2:]:
                continue
            print("Start", path.stem, flush=True)
            w._load_file(str(path))
            wait(
                lambda: (
                    errors
                    or (
                        cc.isEnabled()
                        and p.is_playing
                        and p.position_sec > 0.15
                        and not w._video_widget.video_output.image.isNull()
                    )
                )
            )
            assert not errors and not cc.isChecked() and c.dsrt_file is None, errors
            assert 59.9 < p.duration_sec < 80
            p.pause()
            wait(lambda: p.is_paused)
            n = math.ceil(c.media.duration_sec / c.config.audio.chunk_duration_sec)
            t = time.monotonic()
            QTest.mouseClick(cc, Qt.LeftButton)
            wait(
                lambda: (
                    errors or (c.dsrt_file is not None and 0 in c.dsrt_file.completed)
                )
            )
            first = time.monotonic() - t
            assert not errors, errors
            wait(lambda: errors or len(c.dsrt_file.completed) == n, 240)
            elapsed = time.monotonic() - t
            assert not errors and c.dsrt_file.completed == set(range(n)), errors
            c.dsrt_file.save(out / (path.stem + ".dsrt"))
            c.dsrt_file.export_srt(out / (path.stem + ".srt"))
            cue = next(q for q in c.dsrt_file.cues if q.text and q.start >= 25)
            at = (cue.start + cue.end) / 2
            for pos in (p.duration_ms - 600, 500, int(1000 * at)):
                p.seek(pos)
            wait(
                lambda: (
                    renderer._current_cue is cue
                    and renderer._subtitle_label.isVisible()
                )
            )
            QTest.qWait(350)
            w.grab().save(str(out / (path.stem + ".jpg")), "JPG", 90)
            QTest.mouseClick(cc, Qt.LeftButton)
            assert renderer._current_cue is None and not c.is_active
            QTest.mouseClick(cc, Qt.LeftButton)
            wait(lambda: renderer._current_cue is cue)
            r = dict(
                file=path.stem,
                duration=p.duration_sec,
                first=round(first, 3),
                elapsed=round(elapsed, 3),
                check=round(at, 3),
                chunks=n,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            (out / (path.stem + ".json")).write_text(json.dumps(r, indent=2))
            print("Done", r, flush=True)
    finally:
        w.close()


if __name__ == "__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(sys.argv[1]).resolve(), Path(tmp))
