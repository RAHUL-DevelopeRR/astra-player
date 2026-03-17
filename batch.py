"""
Astra Player - Headless Batch Mode

Generates .dsrt and .srt subtitles without a GUI. Designed for:
  - Docker containers (no display required)
  - CI/CD pipelines
  - Bulk subtitle generation
  - Server-side processing

Usage:
    python -m astra_player.batch input.mp4
    python -m astra_player.batch input.mp4 --output subs.srt
    python -m astra_player.batch input.mp4 --language ta --translate en
    python -m astra_player.batch /folder/ --recursive

Docker:
    docker run -v /media:/media astra-player /media/video.mp4
    docker run -v /media:/media astra-player /media/video.mp4 --output /media/video.srt
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from astra_player.utils.logger import setup_logging, get_logger
from astra_player.utils.config import get_config, APP_NAME
from astra_player.core.media_engine import (
    probe_media, is_supported, ALL_MEDIA_EXTENSIONS,
)
from astra_player.audio.audio_extractor import AudioExtractor
from astra_player.ai.whisper_engine import WhisperEngine
from astra_player.ai.yamnet_engine import YAMNetEngine
from astra_player.ai.translator_engine import TranslatorEngine
from astra_player.subtitle.dsrt_writer import DsrtFile, DsrtCue, create_dsrt_from_segments
from astra_player.events.event_index import EventIndex

logger = get_logger("batch")


def process_file(
    file_path: Path,
    output_path: Path | None = None,
    language: str | None = None,
    translate_to: str | None = None,
    model_size: str = "base",
    enable_events: bool = True,
) -> Path:
    """Process a single media file and generate subtitles.

    Args:
        file_path: Input media file.
        output_path: Output subtitle file (.srt or .dsrt). Auto-generated if None.
        language: Force source language (None = auto-detect).
        translate_to: Target translation language (None = no translation).
        model_size: Whisper model size.
        enable_events: Enable YAMNet event detection.

    Returns:
        Path to the generated subtitle file.
    """
    logger.info("Processing: %s", file_path.name)
    start_time = time.time()

    # Probe media
    info = probe_media(file_path)
    logger.info("  Duration: %.1fs | Format: %s", info.duration_sec, info.format_name)

    # Configure Whisper
    config = get_config()
    config.whisper.model_size = model_size
    if language:
        config.whisper.language = language

    whisper = WhisperEngine(config.whisper)
    whisper.load_model()

    # Configure YAMNet
    yamnet = YAMNetEngine(config.yamnet) if enable_events else None
    if yamnet:
        yamnet.load_model()

    # Configure translator
    translator = None
    if translate_to:
        config.translation.enabled = True
        config.translation.target_langs = [translate_to]
        translator = TranslatorEngine(config.translation)
        translator.initialize()

    # Extract and process audio
    extractor = AudioExtractor()
    extractor.configure(str(file_path), info.duration_sec)

    all_segments = []
    all_events = []
    chunk_count = 0

    logger.info("  Extracting and transcribing audio...")

    while not extractor.is_complete:
        chunks = extractor.extract_chunks_ahead(
            extractor._next_chunk_start, max_chunks=5
        )
        if not chunks:
            break

        for chunk in chunks:
            chunk_count += 1

            # Whisper transcription
            segments = whisper.transcribe(chunk)
            all_segments.extend(segments)

            # YAMNet event detection
            if yamnet:
                event_result = yamnet.classify(chunk)
                all_events.append(event_result)

            progress = extractor.progress * 100
            seg_count = len(segments)
            logger.info(
                "  Chunk %d: [%.1f-%.1fs] %d segments (%.0f%% done)",
                chunk_count, chunk.timestamp_start, chunk.timestamp_end,
                seg_count, progress,
            )

    # Build DSRT file
    dsrt_path = file_path.with_suffix(".dsrt")
    dsrt = create_dsrt_from_segments(all_segments, all_events, dsrt_path)

    # Translate if requested
    if translator and translate_to:
        logger.info("  Translating to %s...", translate_to)
        for cue in dsrt.cues:
            translated = translator.translate_text(cue.text, cue.language, translate_to)
            if translated != cue.text:
                cue.translation[translate_to] = translated
        dsrt.save()

    # Determine output format
    if output_path is None:
        output_path = file_path.with_suffix(".srt")

    if output_path.suffix == ".dsrt":
        dsrt.save(output_path)
    else:
        dsrt.export_srt(output_path, language=translate_to)

    elapsed = time.time() - start_time
    cue_count = dsrt.cue_count

    logger.info(
        "  Done: %d cues, %d chunks in %.1fs -> %s",
        cue_count, chunk_count, elapsed, output_path.name,
    )

    # Cleanup
    whisper.unload()
    if yamnet:
        yamnet.unload()

    return output_path


def main() -> int:
    """Batch mode entry point."""
    parser = argparse.ArgumentParser(
        prog=f"{APP_NAME} Batch",
        description="Generate AI subtitles from media files (no GUI required)",
    )
    parser.add_argument(
        "input",
        help="Media file or folder to process",
    )
    parser.add_argument(
        "--output", "-o",
        help="Output file path (.srt or .dsrt). Default: same name as input with .srt",
    )
    parser.add_argument(
        "--language", "-l",
        help="Force source language code (e.g. en, ta, ja). Default: auto-detect",
    )
    parser.add_argument(
        "--translate", "-t",
        help="Translate to this language (e.g. en, ta, ja)",
    )
    parser.add_argument(
        "--model", "-m",
        default="base",
        choices=["tiny", "base", "small", "medium", "large-v3"],
        help="Whisper model size (default: base)",
    )
    parser.add_argument(
        "--no-events",
        action="store_true",
        help="Disable YAMNet audio event detection",
    )
    parser.add_argument(
        "--recursive", "-r",
        action="store_true",
        help="Process all media files in folder recursively",
    )

    args = parser.parse_args()

    setup_logging()
    logger.info("%s Batch Mode", APP_NAME)

    input_path = Path(args.input)

    if not input_path.exists():
        logger.error("Input not found: %s", input_path)
        return 1

    # Collect files to process
    files: list[Path] = []

    if input_path.is_file():
        if is_supported(input_path):
            files.append(input_path)
        else:
            logger.error("Unsupported format: %s", input_path.suffix)
            return 1
    elif input_path.is_dir():
        pattern = "**/*" if args.recursive else "*"
        for p in sorted(input_path.glob(pattern)):
            if p.is_file() and is_supported(p):
                files.append(p)
        logger.info("Found %d media files in %s", len(files), input_path)
    else:
        logger.error("Invalid input: %s", input_path)
        return 1

    if not files:
        logger.error("No supported media files found")
        return 1

    # Process each file
    total_start = time.time()
    success = 0
    failed = 0

    for i, file_path in enumerate(files, 1):
        logger.info("[%d/%d] %s", i, len(files), file_path.name)
        try:
            output = Path(args.output) if args.output and len(files) == 1 else None
            process_file(
                file_path=file_path,
                output_path=output,
                language=args.language,
                translate_to=args.translate,
                model_size=args.model,
                enable_events=not args.no_events,
            )
            success += 1
        except Exception as exc:
            logger.error("  FAILED: %s", exc)
            failed += 1

    total_elapsed = time.time() - total_start
    logger.info(
        "Batch complete: %d success, %d failed, %.1fs total",
        success, failed, total_elapsed,
    )

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
