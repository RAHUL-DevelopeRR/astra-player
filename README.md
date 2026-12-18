# Astra Player

A PySide6 desktop player for local media. Click **CC** to generate speech captions with faster-whisper and sound labels with YAMNet. The player caches caption chunks for seeking and reopening. Inference runs locally after model setup.

## Run from source

Use Python 3.11 or newer with FFmpeg and ffprobe on PATH. From the repository root on Linux or macOS, run

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python scripts/prepare_models.py
astra-player movie.mp4
```

On Windows PowerShell activate with `.venv\Scripts\Activate.ps1`. Setup requires network access. Model files live in `~/.astra_player/cache/models`. Wait for media loading to finish, enable CC and allow time for the first chunk. Pausing lets caption generation continue. Keep local cache files private if the transcripts are sensitive.

For a standalone subtitle file, run

```sh
python -m astra_player.batch movie.mp4 --output captions.srt
```

Use a `.dsrt` output name for Astra's structured captions.

## Configuration

Settings live in `~/.astra_player/config.json`. Environment overrides include

| Variable | Default | Purpose |
|---|---|---|
| ASTRA_WHISPER_MODEL | tiny.en | Local speech model |
| ASTRA_WHISPER_LANG | en | Spoken language |
| ASTRA_WHISPER_DEVICE | auto | auto, cpu or cuda |
| ASTRA_CHUNK_SEC | 8 | Inference window in seconds |
| ASTRA_LOOKAHEAD_SEC | 30 | Lookahead during playback in seconds |

To try another language, provision a multilingual model with `python scripts/prepare_models.py --model base`, then set `ASTRA_WHISPER_MODEL=base` and the appropriate language code. Shorter windows can reduce startup time and lose context at boundaries. The benchmark covers English tiny.en on CPU only.

## Evidence

- [Architecture and playback verification](VERIFICATION.md)
- [17-video benchmark and reproduction steps](benchmarks/cc/README.md)
- [Per-video scores](benchmarks/cc/scores.csv) and [manual observations](benchmarks/cc/review.csv)
- [Standalone interactive report](benchmarks/cc/report.html) with screenshots. Download the raw HTML and open it locally.

## Platform builds

See the [Windows, Linux and Android preview guide](packaging-tools/README.md) for launch instructions, build commands and verification limits.
