"""Entry point shared by the desktop distributions."""

import multiprocessing
import faulthandler
import os
import sys
import tempfile
from pathlib import Path


def launch():
    folder = Path(sys.executable).resolve().parent
    os.environ["PATH"] = str(folder / "tools") + os.pathsep + os.environ.get("PATH", "")
    os.environ["HF_HUB_OFFLINE"] = "1"
    if sys.platform == "win32":
        # CUDA discovery alone doesn't guarantee that cuDNN/cuBLAS can load.
        os.environ.setdefault("ASTRA_WHISPER_DEVICE", "cpu")
        os.environ.setdefault("OMP_NUM_THREADS", "2")
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
        os.environ.setdefault("ASTRA_WHISPER_MODEL", "tiny.en")
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w")
        log_dir = Path.home() / ".astra_player" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        crash = (log_dir / "native-crash.log").open("a")
        faulthandler.enable(crash)

    model = os.getenv("ASTRA_WHISPER_MODEL", "tiny.en")
    if (folder / "models" / model / "model.bin").is_file():
        os.environ["ASTRA_MODEL_DIR"] = str(folder / "models")

    if sys.argv[1:2] == ["--profile-video"]:
        from profile_player import profile

        with tempfile.TemporaryDirectory() as tmp:
            profile(Path(sys.argv[2]).resolve(strict=True), Path(tmp))
        return 0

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
