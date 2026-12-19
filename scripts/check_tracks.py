"""Build a dual-track fixture from the CS50 samples and switch tracks in Qt."""

import subprocess
import sys
import tempfile
from pathlib import Path

from check_video import QApplication, MainWindow, config, dsrt_writer, wait


def test_tracks(clips, tmp):
    path = tmp / "dual.mkv"
    # Without an explicit map on extraction FFmpeg prefers stereo Operators,
    # while Qt initially plays the first track, mono Arrays.
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(clips / "arrays.mp4"),
            "-i",
            str(clips / "operators.mp4"),
            "-t",
            "12",
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-map",
            "1:a",
            "-ac:a:0",
            "1",
            "-ac:a:1",
            "2",
            "-disposition:a:0",
            "0",
            "-disposition:a:1",
            "0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    config._CONFIG_FILE = tmp / "config.json"
    dsrt_writer._DSRT_CACHE_DIR = tmp
    app = QApplication([])
    w = MainWindow()
    w.show()
    c = w._pipeline
    player = w._playback.player
    try:
        w._load_file(str(path))
        wait(lambda: w._playback.is_playing and w._playback.position_sec > 0.1)
        w._playback.pause()
        w._controls.cc.click()
        for track, expected in [(0, "variables"), (1, "operators"), (0, "variables")]:
            player.setActiveAudioTrack(track)
            wait(
                lambda: (
                    c.media.audio_track == track
                    and c.dsrt_file is not None
                    and 0 in c.dsrt_file.completed
                )
            )
            speech = " ".join(
                q.text for q in c.dsrt_file.cues if q.chunk_id == 0
            ).lower()
            print(track, speech, flush=True)
            assert player.activeAudioTrack() == track and expected in speech
        # Let the current FFmpeg reader release the temporary fixture.
        c.disable_cc()
        wait(lambda: not c._busy)
    finally:
        w.close()
        app.quit()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        test_tracks(Path(sys.argv[1]), Path(tmp))
