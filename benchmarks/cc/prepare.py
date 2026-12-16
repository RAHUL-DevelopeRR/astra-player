"""Fetch caption references and remux opening excerpts without subtitle streams."""

import json
import re
import subprocess as sp
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SOURCES = json.loads(Path(__file__).with_name("sources.json").read_text())


def seconds(s):
    h, m, t = s.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(t)


def captions(path):
    result = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        match = re.search(
            r"(\d+:\d\d:\d\d[.,]\d+) --> (\d+:\d\d:\d\d[.,]\d+)[^\n]*", block
        )
        if not match:
            continue
        a, b = map(seconds, match.groups())
        result.append((a, b, " ".join(block[match.end() :].split())))
        if b >= 60:
            break
    assert 60 <= result[-1][1] < 80
    return result


def fetch(url, path, *args):
    return sp.check_output(
        [
            "curl",
            "-fsSL",
            "--retry",
            "3",
            "--max-time",
            "240",
            *args,
            "-o",
            str(path),
            url,
        ]
    )


def prepare(root, tag):
    _, url, refurl = SOURCES[tag]
    ref = root / "ref" / (tag + Path(refurl).suffix)
    fetch(refurl, ref)
    duration = captions(ref)[-1][1]
    dest = root / "clips" / (tag + ".mp4")
    with tempfile.TemporaryDirectory() as tmp:
        media = Path(tmp) / "source.mp4"
        # Use byte ranges for the opening and any trailing MP4 index.
        prefix = 17000000 if tag == "wai" or tag.startswith("mit0001") else 8500000
        hdr = fetch(url, media, "-D", "-", "-r", f"0-{prefix}")
        size = re.findall(rb"content-range: bytes 0-\d+/(\d+)", hdr, re.I)
        if size and sp.run(["ffprobe", "-loglevel", "quiet", media]).returncode:
            total = int(size[-1])
            start = max(0, total - 6500000)
            tail = Path(tmp) / "tail"
            fetch(url, tail, "-r", f"{start}-{total - 1}")
            assert tail.stat().st_size == total - start
            with media.open("r+b") as stream:
                stream.seek(start)
                stream.write(tail.read_bytes())
        sp.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                media,
                "-t",
                str(duration),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-map_metadata",
                "-1",
                "-c",
                "copy",
                "-sn",
                dest,
            ],
            check=True,
        )
    info = json.loads(
        sp.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", dest]
        )
    )
    assert [s["codec_type"] for s in info["streams"]] == ["video", "audio"]
    assert all(abs(float(s["duration"]) - duration) < 0.35 for s in info["streams"])
    print("Ready", tag, duration, flush=True)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    for name in ["ref", "clips"]:
        (root / name).mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda k: prepare(root, k), sys.argv[2:] or SOURCES))
