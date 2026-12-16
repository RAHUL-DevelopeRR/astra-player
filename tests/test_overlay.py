"""Regression test for the vertical clipping found in 17-video review."""

import os
import subprocess
import sys


def test_centered_subtitle_height():
    # Run separately because other tests create a non-graphical QCoreApplication.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
from PySide6.QtWidgets import QApplication, QLabel
from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.subtitle.subtitle_renderer import SubtitleRenderer

app = QApplication([])
renderer = SubtitleRenderer()
renderer.show()
label = renderer._subtitle_label
for width in (640, 840, 1110):
    renderer.resize(width, 480)
    for text in ("at contiguous memory locations.", "called statistics for applications and it turned out that really based on the content fundamentals of statistics"):
        renderer.update_subtitle(DsrtCue(0, 4, text))
        app.processEvents()
        renderer.layout().activate()
        assert label.height() >= QLabel.heightForWidth(label, label.width())
""",
        ],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        check=True,
    )
