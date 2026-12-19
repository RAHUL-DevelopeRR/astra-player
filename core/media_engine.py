"""
Astra Player - Media Engine

Low-level media abstraction using FFmpeg for probing and Qt Multimedia
for playback. Responsible for:
  • File format detection and validation
  • Metadata extraction (duration, codecs, resolution, bitrate)
  • Audio stream extraction for the AI pipeline
  • Scene-change detection via histogram differencing
"""

from __future__ import annotations

import json
import subprocess
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from astra_player.utils.logger import get_logger, PerfTimer

logger = get_logger("core.media_engine")

# ─── Supported formats ───────────────────────────────────────────────────────

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".ts"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".flac", ".ogg", ".wma", ".m4a", ".opus"}
ALL_MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS


def is_supported(path: str | Path) -> bool:
    """Check if a file extension is in the supported set."""
    return Path(path).suffix.lower() in ALL_MEDIA_EXTENSIONS


def is_video(path: str | Path) -> bool:
    """True if the file is a video format."""
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def is_audio_only(path: str | Path) -> bool:
    """True if the file is audio-only."""
    return Path(path).suffix.lower() in AUDIO_EXTENSIONS


# ─── FFmpeg locator ──────────────────────────────────────────────────────────

def _find_ffmpeg() -> str:
    """Locate the ffmpeg binary on PATH."""
    path = shutil.which("ffmpeg")
    if path is None:
        raise FileNotFoundError(
            "ffmpeg not found on PATH. Install FFmpeg: https://ffmpeg.org/download.html"
        )
    return path


def _find_ffprobe() -> str:
    """Locate the ffprobe binary on PATH."""
    path = shutil.which("ffprobe")
    if path is None:
        raise FileNotFoundError(
            "ffprobe not found on PATH. Install FFmpeg: https://ffmpeg.org/download.html"
        )
    return path


# ─── Media metadata ─────────────────────────────────────────────────────────

@dataclass
class StreamInfo:
    """Metadata for a single media stream."""
    index: int
    codec_type: str        # "video" | "audio" | "subtitle"
    codec_name: str
    duration_sec: float
    bitrate: int = 0
    # Video-specific
    width: int = 0
    height: int = 0
    fps: float = 0.0
    # Audio-specific
    sample_rate: int = 0
    channels: int = 0


@dataclass
class MediaInfo:
    """Complete metadata for a media file."""
    file_path: Path
    format_name: str
    duration_sec: float
    bitrate: int
    streams: list[StreamInfo] = field(default_factory=list)
    # Zero-based audio ordinal, matching Qt activeAudioTrack (not a global stream ID).
    audio_track: int = 0

    @property
    def has_video(self) -> bool:
        return any(s.codec_type == "video" for s in self.streams)

    @property
    def has_audio(self) -> bool:
        return any(s.codec_type == "audio" for s in self.streams)

    @property
    def video_stream(self) -> StreamInfo | None:
        return next((s for s in self.streams if s.codec_type == "video"), None)

    @property
    def audio_stream(self) -> StreamInfo | None:
        return next((s for s in self.streams if s.codec_type == "audio"), None)

    @property
    def resolution(self) -> tuple[int, int]:
        vs = self.video_stream
        return (vs.width, vs.height) if vs else (0, 0)


def probe_media(file_path: str | Path) -> MediaInfo:
    """Probe a media file using ffprobe and return structured metadata.

    Args:
        file_path: Path to the media file.

    Returns:
        MediaInfo with all stream details.

    Raises:
        FileNotFoundError: If file doesn't exist or ffprobe missing.
        RuntimeError: If ffprobe fails.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Media file not found: {path}")

    ffprobe = _find_ffprobe()

    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]

    with PerfTimer("ffprobe"):
        result = subprocess.run(
            cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
        )

    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr.strip()}")

    data = json.loads(result.stdout)
    fmt = data.get("format", {})

    streams: list[StreamInfo] = []
    for s in data.get("streams", []):
        codec_type = s.get("codec_type", "unknown")

        # Parse FPS from r_frame_rate (e.g., "30000/1001")
        fps = 0.0
        rfr = s.get("r_frame_rate", "0/1")
        if "/" in rfr:
            num, den = rfr.split("/")
            fps = float(num) / float(den) if float(den) > 0 else 0.0

        si = StreamInfo(
            index=int(s.get("index", 0)),
            codec_type=codec_type,
            codec_name=s.get("codec_name", "unknown"),
            duration_sec=float(s.get("duration", fmt.get("duration", 0))),
            bitrate=int(s.get("bit_rate", 0)),
            width=int(s.get("width", 0)),
            height=int(s.get("height", 0)),
            fps=fps,
            sample_rate=int(s.get("sample_rate", 0)),
            channels=int(s.get("channels", 0)),
        )
        streams.append(si)

    return MediaInfo(
        file_path=path,
        format_name=fmt.get("format_name", "unknown"),
        duration_sec=float(fmt.get("duration", 0)),
        bitrate=int(fmt.get("bit_rate", 0)),
        streams=streams,
    )


# ─── Audio extraction ────────────────────────────────────────────────────────

def extract_audio_segment(
    file_path: str | Path,
    start_sec: float,
    duration_sec: float,
    sample_rate: int = 16000,
    channels: int = 1,
    audio_track: int = 0,
) -> np.ndarray:
    """Extract a raw PCM audio segment from a media file.

    Uses ffmpeg to decode a specific time range into a 16-bit PCM numpy array,
    resampled to the target sample rate and channel count.

    Args:
        file_path: Source media file.
        start_sec: Start time in seconds.
        duration_sec: Duration to extract in seconds.
        sample_rate: Target sample rate (default 16kHz for Whisper).
        audio_track: Zero-based audio track to transcribe.
        channels: Number of channels (default mono).

    Returns:
        Float32 numpy array normalized to [-1.0, 1.0].
    """
    ffmpeg = _find_ffmpeg()

    cmd = [
        ffmpeg,
        "-ss", str(start_sec),
        "-t", str(duration_sec),
        "-i", str(file_path),
        "-map", f"0:a:{audio_track}",
        "-vn",                           # no video
        "-acodec", "pcm_s16le",          # 16-bit PCM
        "-ar", str(sample_rate),         # resample
        "-ac", str(channels),            # mono/stereo
        "-f", "s16le",                   # raw format
        "-loglevel", "error",
        "pipe:1",                        # output to stdout
    ]

    with PerfTimer(f"extract_audio [{start_sec:.1f}s +{duration_sec:.1f}s]"):
        result = subprocess.run(
            cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, timeout=60
        )

    if result.returncode != 0:
        err = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"Audio extraction failed at {start_sec}s: {err}")

    if len(result.stdout) == 0:
        logger.warning("Empty audio segment at %.1fs", start_sec)
        return np.zeros(int(sample_rate * duration_sec), dtype=np.float32)

    # Convert raw bytes → int16 → float32
    audio_int16 = np.frombuffer(result.stdout, dtype=np.int16)
    audio_float = audio_int16.astype(np.float32) / 32768.0

    return audio_float


# ─── Scene detection ─────────────────────────────────────────────────────────

@dataclass
class SceneBoundary:
    """A detected scene change."""
    timestamp_sec: float
    score: float  # histogram difference score


def detect_scenes(
    file_path: str | Path,
    threshold: float = 30.0,
    min_scene_sec: float = 2.0,
) -> list[SceneBoundary]:
    """Detect scene changes using FFmpeg's histogram-based scene filter.

    Args:
        file_path: Path to video file.
        threshold: Scene change detection threshold (0-100).
                   Lower = more sensitive.
        min_scene_sec: Minimum time between scene boundaries.

    Returns:
        List of SceneBoundary objects sorted by timestamp.
    """
    ffmpeg = _find_ffmpeg()
    path = Path(file_path)

    if not is_video(path):
        return []

    # Use ffmpeg's select filter to detect scene changes
    cmd = [
        ffmpeg,
        "-i", str(path),
        "-vf", f"select='gt(scene,{threshold / 100.0})',showinfo",
        "-vsync", "vfr",
        "-f", "null",
        "-loglevel", "info",
        "-",
    ]

    with PerfTimer("scene_detection"):
        result = subprocess.run(
            cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300
        )

    scenes: list[SceneBoundary] = []
    last_ts = -min_scene_sec

    # Parse showinfo output for timestamps
    for line in result.stderr.splitlines():
        if "pts_time:" in line:
            try:
                # Extract pts_time value
                pts_part = line.split("pts_time:")[1].strip()
                ts = float(pts_part.split()[0])

                if ts - last_ts >= min_scene_sec:
                    scenes.append(SceneBoundary(timestamp_sec=ts, score=threshold))
                    last_ts = ts
            except (IndexError, ValueError):
                continue

    logger.info("Detected %d scene boundaries in %s", len(scenes), path.name)
    return scenes


# ─── Full audio export (for batch processing) ────────────────────────────────

def export_full_audio(
    file_path: str | Path,
    output_path: str | Path,
    sample_rate: int = 16000,
    channels: int = 1,
    audio_track: int = 0,
) -> Path:
    """Export the complete audio track to a WAV file.

    Args:
        file_path: Source media file.
        output_path: Destination WAV file.
        sample_rate: Target sample rate.
        audio_track: Zero-based audio track to transcribe.
        channels: Number of channels.

    Returns:
        Path to the exported WAV file.
    """
    ffmpeg = _find_ffmpeg()
    out = Path(output_path)

    cmd = [
        ffmpeg,
        "-i", str(file_path),
        "-map", f"0:a:{audio_track}",
        "-vn",
        "-acodec", "pcm_s16le",
        "-ar", str(sample_rate),
        "-ac", str(channels),
        "-y",
        str(out),
    ]

    with PerfTimer("export_full_audio"):
        result = subprocess.run(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, text=True, timeout=600)

    if result.returncode != 0:
        raise RuntimeError(f"Audio export failed: {result.stderr.strip()}")

    logger.info("Exported audio → %s (%.1f MB)", out, out.stat().st_size / 1e6)
    return out
