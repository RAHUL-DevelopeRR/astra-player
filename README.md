# Astra Player

**AI-Powered Offline Media Player**

A local-first desktop media player with real-time AI transcription, audio event detection, automatic subtitle generation, multi-language translation, and intelligent media search — all running fully offline.

---

## Architecture

### System Overview

```
┌──────────────────────────────────────────────────────────────────┐
│                        ASTRA PLAYER                              │
├──────────┬───────────────────────────────────────────────────────┤
│          │                                                       │
│  PySide6 │   ┌─────────┐  ┌──────────┐  ┌──────────────────┐   │
│  Qt6 GUI │   │  Video   │  │ Playback │  │   AI Timeline    │   │
│          │   │  Widget  │  │ Controls │  │  (color-coded)   │   │
│          │   └────┬─────┘  └────┬─────┘  └────────┬─────────┘   │
│          │        │             │                  │             │
├──────────┤   Signal/Slot Communication (Qt Event Loop)          │
│          │        │             │                  │             │
│  CORE    │   ┌────┴─────┐  ┌───┴──────┐                        │
│  ENGINE  │   │ Playback │  │  Media   │  FFmpeg probe/decode   │
│          │   │Controller│  │  Engine  │  Format detection       │
│          │   └────┬─────┘  └───┬──────┘  Scene detection       │
│          │        │            │                                 │
├──────────┤   ─────┴────────────┴───────────────────────────     │
│          │                    │                                  │
│    AI    │        ┌───────────┴───────────┐                     │
│ PIPELINE │        │   Audio Extractor     │  5s chunks          │
│          │        │   (Streaming FFmpeg)  │  30s look-ahead     │
│          │        └───────┬───────┬───────┘                     │
│          │                │       │                              │
│          │          ┌─────┴──┐ ┌──┴──────┐                      │
│          │          │Whisper │ │ YAMNet  │  Parallel inference  │
│          │          │(STT)   │ │(Events) │  Thread-safe         │
│          │          └────┬───┘ └───┬─────┘                      │
│          │               │         │                             │
│          │          ┌────┴─────────┴────┐                       │
│          │          │ Subtitle Assembly │  DSRT format          │
│          │          └────────┬──────────┘                       │
│          │                   │                                   │
│          │          ┌────────┴──────────┐                       │
│          │          │   Translation     │  Argos (offline)      │
│          │          └────────┬──────────┘                       │
│          │                   │                                   │
│          │          ┌────────┴──────────┐                       │
│          │          │  Timeline Index   │  Event + Text search  │
│          │          └──────────────────-┘                       │
│          │                                                       │
├──────────┤                                                       │
│ PLUGINS  │   Object Detection │ Speaker Diarization │ Chapters  │
└──────────┴───────────────────────────────────────────────────────┘
```

### Thread Pipeline

```
Main Thread (Qt)
    │
    ├── UI rendering, user input, signal dispatch
    │
    ├── PlaybackController (QMediaPlayer signals)
    │       │
    │       ├── position_changed → feeds Pipeline every 500ms
    │       └── media_loaded → initializes Pipeline
    │
    └── Subtitle Timer (100ms) → queries DSRT → updates overlay

Background Threads (daemon, parallel):
    │
    ├── AudioExtractionWorker
    │       Reads: playback position from queue
    │       Writes: AudioChunks → whisper_queue + yamnet_queue
    │       Strategy: extracts 30s ahead of playback
    │
    ├── WhisperWorker
    │       Reads: AudioChunks from whisper_queue
    │       Writes: TranscriptSegments → whisper_output queue
    │       Model: faster-whisper (base/small, INT8, VAD)
    │
    ├── YAMNetWorker
    │       Reads: AudioChunks from yamnet_queue
    │       Writes: AudioEventResults → yamnet_output queue
    │       Model: TF Hub YAMNet (521 classes)
    │
    ├── SubtitleAssemblyWorker
    │       Reads: whisper_output + yamnet_output (dual-queue)
    │       Writes: DsrtCues → DSRT file (append) + UI signal
    │       Merges: transcript text + event labels
    │
    ├── TranslationWorker
    │       Reads: DsrtCues from translation_queue
    │       Writes: translated text back into cue.translation{}
    │       Model: Argos Translate (offline)
    │
    └── SceneDetection (on-demand)
            Reads: video file via FFmpeg
            Writes: SceneBoundary list → timeline markers
```

### Queue Communication

```
                    ┌─────────────────┐
                    │  audio_chunks   │ ← position_sec
                    └────────┬────────┘
                             │
                    ┌────────┴────────┐
                    │ AudioExtractor  │
                    └──┬──────────┬───┘
                       │          │
              ┌────────┴──┐  ┌───┴────────┐
              │whisper_in │  │ yamnet_in  │
              └─────┬─────┘  └─────┬──────┘
                    │              │
              ┌─────┴─────┐  ┌────┴──────┐
              │  Whisper   │  │  YAMNet   │
              └─────┬─────┘  └────┬──────┘
                    │              │
             ┌──────┴──┐    ┌─────┴───────┐
             │whisp_out│    │yamnet_out   │
             └────┬────┘    └──────┬──────┘
                  │                │
              ┌───┴────────────────┴───┐
              │   SubtitleAssembly     │
              └───────────┬────────────┘
                          │
                    ┌─────┴──────┐
                    │translate_in│
                    └─────┬──────┘
                          │
                  ┌───────┴────────┐
                  │  Translation   │
                  └────────────────┘
```

---

## Features

### Media Playback
- Plays any video/audio format via Qt Multimedia + FFmpeg
- Formats: MP4, MKV, AVI, MOV, WebM, MP3, WAV, AAC, FLAC, OGG
- Play, Pause, Stop, Seek, Volume, Speed (0.25x–4.0x)
- Fullscreen mode, Drag-and-drop, Recent files
- Playlist mode (open folder)

### AI Speech Transcription
- Faster-Whisper with INT8 quantization (4x faster than vanilla Whisper)
- Built-in VAD filtering (skips silence)
- Word-level timestamps
- Multi-language: English, Tamil, Japanese, auto-detect
- 30-second look-ahead window (subtitles appear before playback reaches them)

### Audio Event Detection
- YAMNet (521 event classes) via TensorFlow Hub
- Detects: speech, music, applause, laughter, explosions, silence, etc.
- Non-speech events shown as captions: `(Applause)`, `(Door slams)`
- Events indexed for timeline visualization and search

### Subtitle System
- Custom .dsrt format (Dynamic Subtitle Runtime)
- Newline-delimited JSON with AI metadata
- Append-only for streaming generation
- Binary search for O(log n) cue lookup
- SRT export
- Multi-language translation per cue

### AI Timeline
- Color-coded horizontal bar (speech=green, music=orange, silence=gray)
- Scene boundary markers
- Clickable navigation (seek to any point)
- Hover tooltips with event info

### Smart Search
- Search transcripts by keyword
- Search events by type ("applause", "music")
- Phrase search, prefix search
- Click results to jump to timestamp

### Translation
- Offline via Argos Translate
- English ↔ Tamil, English ↔ Japanese
- Translations stored per-cue in DSRT format
- Displayed below primary subtitle

---

## DSRT Format

```json
{"start": 12.4, "end": 15.1, "text": "hello everyone", "speaker": "unknown", "events": ["speech"], "confidence": 0.95, "translation": {"ta": "அனைவருக்கும் வணக்கம்", "ja": "皆さんこんにちは"}}
{"start": 15.5, "end": 16.8, "text": "(Applause)", "events": ["applause"], "confidence": 0.87}
```

---

## Project Structure

```
astra_player/
├── main.py                         # Application entry point
├── requirements.txt                # Dependencies
├── setup.py                        # Package configuration
│
├── core/
│   ├── media_engine.py             # FFmpeg probe, audio extraction, scene detection
│   └── playback_controller.py      # Qt Multimedia playback, playlist, controls
│
├── ai/
│   ├── whisper_engine.py           # Faster-Whisper STT (lazy load, thread-safe)
│   ├── yamnet_engine.py            # YAMNet event classification (TF Hub)
│   └── translator_engine.py        # Argos Translate (offline, multi-lang)
│
├── audio/
│   ├── audio_extractor.py          # Streaming audio chunk extraction
│   └── audio_segmenter.py          # Energy-based VAD (speech/music/silence)
│
├── subtitle/
│   ├── dsrt_writer.py              # DSRT format reader/writer/cache
│   └── subtitle_renderer.py        # Netflix-style Qt overlay (DPI-independent)
│
├── events/
│   ├── event_index.py              # Dual index (events + text → timestamps)
│   └── search_engine.py            # Unified search across transcripts & events
│
├── pipeline/
│   ├── pipeline_controller.py      # Orchestrator: connects all AI components
│   └── thread_manager.py           # Worker threads, queues, lifecycle management
│
├── ui/
│   ├── main_window.py              # Main application window, menus, layout
│   ├── video_widget.py             # Video display + subtitle overlay + drag-drop
│   ├── timeline_widget.py          # AI event timeline (painted, interactive)
│   └── sidebar_widget.py           # Transcript, Events, Search panels (tabbed)
│
├── plugins/
│   └── plugin_base.py              # Plugin architecture (audio/video/post-process)
│
└── utils/
    ├── config.py                   # JSON config with env overrides, recent files
    └── logger.py                   # Rotating file + colorized console logging
```

---

## Installation

### Prerequisites

- Python 3.11+
- FFmpeg (must be on PATH)
- ~2GB disk for AI models (downloaded on first run)

### Install FFmpeg

**Windows:**
```bash
winget install FFmpeg
# or download from https://ffmpeg.org/download.html and add to PATH
```

**macOS:**
```bash
brew install ffmpeg
```

**Ubuntu/Debian:**
```bash
sudo apt install ffmpeg
```

### Install Astra Player

```bash
# Clone the repository
git clone https://github.com/RAHUL-DevelopeRR/astra-player.git
cd astra-player

# Create virtual environment
python -m venv .venv
source .venv/bin/activate   # Linux/macOS
# .venv\Scripts\activate    # Windows

# Install dependencies
pip install -r requirements.txt

# Install Argos language packages (optional)
pip install argostranslate
python -c "
import argostranslate.package
argostranslate.package.update_package_index()
pkgs = argostranslate.package.get_available_packages()
for p in pkgs:
    if (p.from_code, p.to_code) in [('en','ta'), ('en','ja'), ('ja','en'), ('ta','en')]:
        argostranslate.package.install_from_path(p.download())
        print(f'Installed: {p.from_code} → {p.to_code}')
"
```

### GPU Acceleration (Optional)

```bash
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121
```

Set environment variable:
```bash
export ASTRA_WHISPER_DEVICE=cuda
```

---

## Running

```bash
# Launch empty
python -m astra_player.main

# Open a specific file
python -m astra_player.main /path/to/video.mp4

# Open a folder as playlist
python -m astra_player.main /path/to/media/folder/
```

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `ASTRA_WHISPER_MODEL` | `base` | Whisper model size: tiny, base, small, medium, large-v3 |
| `ASTRA_WHISPER_DEVICE` | `auto` | Device: auto, cpu, cuda |
| `ASTRA_WHISPER_LANG` | (auto) | Force language code (en, ta, ja) |
| `ASTRA_CHUNK_SEC` | `5.0` | Audio chunk duration in seconds |
| `ASTRA_LOOKAHEAD_SEC` | `30.0` | Look-ahead window in seconds |

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `Space` | Play / Pause |
| `F` | Toggle fullscreen |
| `←` | Seek back 5 seconds |
| `→` | Seek forward 5 seconds |
| `↑` | Volume up |
| `↓` | Volume down |
| `Ctrl+O` | Open file |
| `Ctrl+Shift+O` | Open folder |
| `Ctrl+Q` | Quit |
| `Esc` | Exit fullscreen |

---

## Algorithms

### Ahead-of-Playback Subtitle Generation

```
Playback:   ═══════►                              (at 60s)
Extraction: ═══════════════►                      (at 90s, 30s ahead)
Whisper:    ══════════════►                       (processing 85s)
YAMNet:     ════════════════►                     (processing 88s)
Subtitles:  ════════════►                         (ready up to 80s)

When user reaches 80s, subtitles are already waiting.
If user seeks to 120s → flush queues → restart from 120s.
```

### Audio Event Detection Pipeline

```
Audio Chunk (5s, 16kHz, mono)
    │
    ├── Whisper: "Hello everyone, welcome to the show"
    │   └── Words: [("Hello", 0.0, 0.3), ("everyone", 0.3, 0.7), ...]
    │
    └── YAMNet: [("Speech", 0.92), ("Music", 0.15)]
    │
    └── Assembly: DsrtCue(text="Hello everyone...", events=["Speech"])
```

### Scene Detection

```
FFmpeg select filter: select='gt(scene, 0.30)'
    │
    ├── Compares histograms between consecutive frames
    ├── Threshold 0.30 = 30% histogram difference triggers boundary
    ├── Minimum 2 seconds between boundaries (debounce)
    │
    └── Output: list of SceneBoundary(timestamp_sec, score)
```

### DSRT Binary Search (Subtitle Lookup)

```python
# O(log n) lookup for active cue at any timestamp
def get_active_cue(time_sec):
    lo, hi = 0, len(cues) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if cues[mid].start <= time_sec:
            if cues[mid].end > time_sec:
                return cues[mid]  # Found active cue
            lo = mid + 1
        else:
            hi = mid - 1
    return None  # No active cue
```

---

## Performance Targets

| Metric | Target |
|---|---|
| Video playback | Smooth 1080p, no frame drops |
| First subtitle | < 3 seconds after play |
| Whisper latency | < 2s per 5s chunk (base model, CPU) |
| YAMNet latency | < 500ms per 5s chunk |
| Memory usage | < 2 GB total |
| UI responsiveness | 60 FPS, never blocked by AI |

---

## Future Scalability

### Plugin Ideas
- **Object Detection**: YOLO-based frame analysis → "Person detected at 1:23"
- **Speaker Diarization**: pyannote.audio → assign speaker labels to cues
- **Chapter Detection**: cluster scene boundaries + transcript topics
- **Sentiment Analysis**: emotion detection from speech content
- **Music Identification**: audio fingerprinting for background music

### Architecture Extensibility
- Plugin system supports AUDIO_ANALYZER, VIDEO_ANALYZER, POST_PROCESSOR types
- New AI models plug into the worker thread pipeline
- DSRT format is extensible (add any JSON field)
- Queue-based architecture scales to more parallel workers

---

## License

MIT License
