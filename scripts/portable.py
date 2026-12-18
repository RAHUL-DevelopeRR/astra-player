"""Entry point shared by the desktop distributions."""

import multiprocessing
import os
import sys
import tempfile
from pathlib import Path


def launch():
    folder = Path(sys.executable).resolve().parent
    os.environ["PATH"] = str(folder / "tools") + os.pathsep + os.environ.get("PATH", "")
    os.environ["HF_HUB_OFFLINE"] = "1"
    if (folder / "models").is_dir() and os.getenv(
        "ASTRA_WHISPER_MODEL", "tiny.en"
    ) == "tiny.en":
        os.environ["ASTRA_MODEL_DIR"] = str(folder / "models")

    if sys.argv[1:2] == ["--check-video"]:
        from check_video import QApplication, probe

        app = QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            probe(Path(sys.argv[2]).resolve(strict=True), Path(tmp))
        app.quit()
        return 0

    from astra_player.main import main

    return main()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(launch())
