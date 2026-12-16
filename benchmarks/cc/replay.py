"""Replay exported cues against the source clips without running inference again."""

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from astra_player.subtitle.dsrt_writer import DsrtFile
from astra_player.subtitle.subtitle_renderer import SubtitleRenderer
from astra_player.ui.main_window import MainWindow
from astra_player.utils import config
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from run import wait


def replay(root):
    saved = root / "replay"
    saved.mkdir(exist_ok=True)
    w = MainWindow()
    w.resize(1120, 660)
    w.show()
    renderer = SubtitleRenderer()
    renderer.show()
    player = w._playback
    checked = 0
    failed = 0
    try:
        for path in sorted((root / "out").glob("*.dsrt")):
            cues = DsrtFile(path)
            at = json.loads(path.with_suffix(".json").read_text())["check"]
            w._load_file(str(root / "clips" / (path.stem + ".mp4")))
            wait(lambda: player.is_playing and player.position_sec > 0.1)
            player.pause()
            player.seek(round(at * 1000))
            for cue in cues.cues:
                w._on_subtitle_ready(cue)
            overlay = w._video_widget.subtitle_renderer
            overlay.update_subtitle(cues.get_active_cue(at))
            w._on_position_changed(round(at * 1000))
            QTest.qWait(450)
            assert overlay._subtitle_label.isVisible()
            area = w._video_widget.rect()
            area.moveTopLeft(w._video_widget.mapTo(w, area.topLeft()))
            w.grab().copy(area).save(str(saved / (path.stem + ".jpg")), "JPG", 90)
            overlay.update_subtitle(None)
            label = renderer._subtitle_label
            for width in (640, 840, 1110):
                renderer.resize(width, 480)
                for cue in cues.cues:
                    if not cue.text:
                        continue
                    renderer.update_subtitle(cue)
                    QApplication.processEvents()
                    renderer.layout().activate()
                    checked += 1
                    if (
                        label.height() < QLabel.heightForWidth(label, label.width())
                        or label.width() > width - 80
                    ):
                        failed += 1
        print("Sizing failures:", failed, "/", checked)
        assert not failed
    finally:
        renderer.close()
        w.close()


if __name__ == "__main__":
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        config._CONFIG_FILE = Path(tmp) / "config.json"
        replay(Path(sys.argv[1]).resolve())
