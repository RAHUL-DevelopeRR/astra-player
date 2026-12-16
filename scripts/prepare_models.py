"""One-time online provisioning. Never imported by the player."""

import argparse
import shutil
import tempfile
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--model",
        default="tiny.en",
        choices=["tiny.en", "tiny", "base", "base.en", "small", "small.en"],
    )
    model = parser.parse_args().model
    root = Path.home() / ".astra_player/cache/models"
    (root / model).mkdir(parents=True, exist_ok=True)
    downloads = {
        "yamnet.tflite": "https://storage.googleapis.com/audioset/yamnet.tflite",
        "labels.csv": "https://raw.githubusercontent.com/tensorflow/models/master/research/audioset/yamnet/yamnet_class_map.csv",
    }
    for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
        downloads[f"{model}/{name}"] = (
            f"https://huggingface.co/Systran/faster-whisper-{model}/resolve/main/{name}"
        )
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for name, url in downloads.items():
            target = root / name
            if target.exists():
                continue
            print("Installing", name, flush=True)
            part = Path(tmp) / target.name
            with (
                urllib.request.urlopen(url, timeout=90) as response,
                part.open("wb") as out,
            ):
                shutil.copyfileobj(response, out)
                size = response.headers.get("Content-Length")
                if size and out.tell() != int(size):
                    raise IOError("Incomplete download")
            part.replace(target)


if __name__ == "__main__":
    main()
