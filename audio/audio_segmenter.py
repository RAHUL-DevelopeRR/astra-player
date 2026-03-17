"""
Astra Player - Audio Segmenter

Intelligent audio segmentation using energy-based Voice Activity Detection.
Splits audio into speech/non-speech segments to optimize AI processing:
  • Speech segments → Whisper transcription
  • Non-speech segments → YAMNet event classification
  • Silence segments → skipped entirely

This is a lightweight CPU-only VAD that doesn't require external models.
For production use, Silero VAD can be plugged in via the plugin system.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

import numpy as np

from astra_player.utils.logger import get_logger

logger = get_logger("audio.segmenter")


class SegmentType(Enum):
    """Classification of an audio segment."""
    SPEECH = auto()
    NON_SPEECH = auto()
    SILENCE = auto()


@dataclass
class AudioSegment:
    """A classified portion of an audio chunk.

    Attributes:
        start_sec: Segment start relative to chunk start.
        end_sec: Segment end relative to chunk start.
        segment_type: Classification (speech/non-speech/silence).
        energy: RMS energy of the segment.
        zero_crossing_rate: Rate of zero crossings (speech indicator).
    """
    start_sec: float
    end_sec: float
    segment_type: SegmentType
    energy: float
    zero_crossing_rate: float

    @property
    def duration_sec(self) -> float:
        return self.end_sec - self.start_sec


class AudioSegmenter:
    """Energy-based audio segmenter with VAD heuristics.

    Uses a combination of RMS energy and zero-crossing rate to classify
    audio frames as speech, non-speech (music/effects), or silence.

    Parameters:
        frame_duration_ms: Analysis frame size in milliseconds.
        silence_threshold_db: Energy below this is silence (in dB).
        speech_zcr_min: Minimum zero-crossing rate to consider speech.
        speech_zcr_max: Maximum zero-crossing rate for speech (above = noise).
        min_segment_sec: Minimum segment duration (shorter segments are merged).
    """

    def __init__(
        self,
        frame_duration_ms: int = 30,
        silence_threshold_db: float = -40.0,
        speech_zcr_min: float = 0.02,
        speech_zcr_max: float = 0.35,
        min_segment_sec: float = 0.3,
    ) -> None:
        self._frame_ms = frame_duration_ms
        self._silence_threshold = 10 ** (silence_threshold_db / 20.0)
        self._speech_zcr_min = speech_zcr_min
        self._speech_zcr_max = speech_zcr_max
        self._min_segment_sec = min_segment_sec

    @staticmethod
    def _rms_energy(frame: np.ndarray) -> float:
        """Compute RMS energy of an audio frame."""
        return float(np.sqrt(np.mean(frame ** 2)))

    @staticmethod
    def _zero_crossing_rate(frame: np.ndarray) -> float:
        """Compute zero-crossing rate of an audio frame."""
        if len(frame) < 2:
            return 0.0
        signs = np.sign(frame)
        signs[signs == 0] = 1  # treat zero as positive
        crossings = np.sum(np.abs(np.diff(signs)) > 0)
        return float(crossings) / (len(frame) - 1)

    def _classify_frame(self, energy: float, zcr: float) -> SegmentType:
        """Classify a single frame based on energy and ZCR.

        Heuristic:
          - energy < threshold → SILENCE
          - speech-range ZCR + sufficient energy → SPEECH
          - everything else → NON_SPEECH (music, effects, noise)
        """
        if energy < self._silence_threshold:
            return SegmentType.SILENCE

        if self._speech_zcr_min <= zcr <= self._speech_zcr_max:
            return SegmentType.SPEECH

        return SegmentType.NON_SPEECH

    def segment(
        self, waveform: np.ndarray, sample_rate: int
    ) -> list[AudioSegment]:
        """Segment a waveform into classified regions.

        Args:
            waveform: Float32 mono audio array.
            sample_rate: Sample rate of the waveform.

        Returns:
            List of AudioSegment objects covering the entire waveform.
        """
        frame_samples = int(sample_rate * self._frame_ms / 1000)
        total_samples = len(waveform)

        if total_samples < frame_samples:
            # Too short to segment meaningfully
            energy = self._rms_energy(waveform)
            zcr = self._zero_crossing_rate(waveform)
            seg_type = self._classify_frame(energy, zcr)
            return [AudioSegment(
                start_sec=0.0,
                end_sec=total_samples / sample_rate,
                segment_type=seg_type,
                energy=energy,
                zero_crossing_rate=zcr,
            )]

        # Classify each frame
        frame_labels: list[tuple[float, float, SegmentType, float, float]] = []
        offset = 0

        while offset + frame_samples <= total_samples:
            frame = waveform[offset: offset + frame_samples]
            energy = self._rms_energy(frame)
            zcr = self._zero_crossing_rate(frame)
            seg_type = self._classify_frame(energy, zcr)

            start_sec = offset / sample_rate
            end_sec = (offset + frame_samples) / sample_rate
            frame_labels.append((start_sec, end_sec, seg_type, energy, zcr))

            offset += frame_samples

        # Handle remaining samples
        if offset < total_samples:
            frame = waveform[offset:]
            energy = self._rms_energy(frame)
            zcr = self._zero_crossing_rate(frame)
            seg_type = self._classify_frame(energy, zcr)
            frame_labels.append((
                offset / sample_rate,
                total_samples / sample_rate,
                seg_type, energy, zcr,
            ))

        # Merge consecutive frames with the same classification
        segments = self._merge_frames(frame_labels)

        # Merge short segments into neighbors
        segments = self._merge_short_segments(segments)

        return segments

    def _merge_frames(
        self,
        frames: list[tuple[float, float, SegmentType, float, float]],
    ) -> list[AudioSegment]:
        """Merge consecutive frames with the same classification."""
        if not frames:
            return []

        segments: list[AudioSegment] = []
        current_start, _, current_type, energy_sum, zcr_sum = frames[0]
        count = 1

        for i in range(1, len(frames)):
            start, end, seg_type, energy, zcr = frames[i]

            if seg_type == current_type:
                energy_sum += energy
                zcr_sum += zcr
                count += 1
            else:
                # Finalize current segment
                prev_end = frames[i - 1][1]
                segments.append(AudioSegment(
                    start_sec=current_start,
                    end_sec=prev_end,
                    segment_type=current_type,
                    energy=energy_sum / count,
                    zero_crossing_rate=zcr_sum / count,
                ))
                current_start = start
                current_type = seg_type
                energy_sum = energy
                zcr_sum = zcr
                count = 1

        # Finalize last segment
        last_end = frames[-1][1]
        segments.append(AudioSegment(
            start_sec=current_start,
            end_sec=last_end,
            segment_type=current_type,
            energy=energy_sum / count,
            zero_crossing_rate=zcr_sum / count,
        ))

        return segments

    def _merge_short_segments(
        self, segments: list[AudioSegment]
    ) -> list[AudioSegment]:
        """Merge segments shorter than min_segment_sec into neighbors."""
        if len(segments) <= 1:
            return segments

        merged: list[AudioSegment] = [segments[0]]

        for seg in segments[1:]:
            if seg.duration_sec < self._min_segment_sec:
                # Merge into previous segment
                prev = merged[-1]
                merged[-1] = AudioSegment(
                    start_sec=prev.start_sec,
                    end_sec=seg.end_sec,
                    segment_type=prev.segment_type,
                    energy=(prev.energy + seg.energy) / 2,
                    zero_crossing_rate=(prev.zero_crossing_rate + seg.zero_crossing_rate) / 2,
                )
            else:
                merged.append(seg)

        return merged

    def has_speech(self, waveform: np.ndarray, sample_rate: int) -> bool:
        """Quick check if a waveform contains speech.

        Args:
            waveform: Float32 mono audio.
            sample_rate: Sample rate.

        Returns:
            True if any segment is classified as speech.
        """
        segments = self.segment(waveform, sample_rate)
        return any(s.segment_type == SegmentType.SPEECH for s in segments)

    def speech_ratio(self, waveform: np.ndarray, sample_rate: int) -> float:
        """Compute the fraction of audio that is speech.

        Returns:
            Float between 0.0 and 1.0.
        """
        segments = self.segment(waveform, sample_rate)
        total = sum(s.duration_sec for s in segments)
        speech = sum(s.duration_sec for s in segments if s.segment_type == SegmentType.SPEECH)
        return speech / total if total > 0 else 0.0
