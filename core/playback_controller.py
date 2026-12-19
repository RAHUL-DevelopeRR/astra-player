"""
Astra Player - Playback Controller

Manages video/audio playback state using Qt Multimedia. Provides a clean
interface for the UI and pipeline layers to control media playback without
touching Qt internals directly.

Responsibilities:
  • Play / Pause / Stop / Seek
  • Volume and playback rate control
  • Fullscreen toggle coordination
  • Playlist management (sequential playback)
  • Emits signals for position/state changes consumed by the pipeline
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import Qt, QObject, QUrl, Signal, Slot, QTimer
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput

from astra_player.core.media_engine import MediaInfo, probe_media, is_supported
from astra_player.utils.config import get_config
from astra_player.utils.logger import get_logger

logger = get_logger("core.playback")


class PlaybackState(Enum):
    """Simplified playback state enumeration."""
    STOPPED = auto()
    PLAYING = auto()
    PAUSED = auto()
    LOADING = auto()
    ERROR = auto()


class PlaybackController(QObject):
    """High-level playback controller wrapping QMediaPlayer.

    Signals:
        state_changed(PlaybackState): Emitted on every state transition.
        position_changed(int): Current position in milliseconds (throttled).
        duration_changed(int): Total duration in milliseconds.
        media_loaded(MediaInfo): Emitted when new media is fully probed.
        media_error(str): Emitted on playback errors.
        volume_changed(int): Volume level 0-100.
        rate_changed(float): Playback speed multiplier.
        playlist_advanced(int): Index of the new current item.
    """

    state_changed = Signal(object)      # PlaybackState
    position_changed = Signal(int)      # ms
    duration_changed = Signal(int)      # ms
    media_loaded = Signal(object)       # MediaInfo
    media_error = Signal(str)
    _probed = Signal(object)
    volume_changed = Signal(int)
    seeked = Signal(float)
    rate_changed = Signal(float)
    playlist_advanced = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self._config = get_config()

        self._probes = ThreadPoolExecutor(max_workers=1,thread_name_prefix="ffprobe")
        self._pending = None
        self._probed.connect(self._accept_probe,Qt.ConnectionType.QueuedConnection)

        # Qt Multimedia components
        self._player = QMediaPlayer(self)
        self._audio_output = QAudioOutput(self)
        self._player.setAudioOutput(self._audio_output)

        # State tracking
        self._state = PlaybackState.STOPPED
        self._media_info: MediaInfo | None = None
        self._playlist: list[Path] = []
        self._playlist_index: int = -1

        # Apply config defaults
        self._audio_output.setVolume(self._config.playback.volume / 100.0)
        self._player.setPlaybackRate(self._config.playback.playback_rate)

        # Wire Qt signals
        self._player.positionChanged.connect(self._on_position_changed)
        self._player.durationChanged.connect(self._on_duration_changed)
        self._player.playbackStateChanged.connect(self._on_qt_state_changed)
        self._player.errorOccurred.connect(self._on_error)
        self._player.mediaStatusChanged.connect(self._on_media_status_changed)

        # Position emit throttle (every 100ms max)
        self._position_timer = QTimer(self)
        self._position_timer.setInterval(100)
        self._position_timer.timeout.connect(self._emit_position)
        self._last_position_ms: int = 0

    # ─── Properties ──────────────────────────────────────────────────────

    @property
    def player(self) -> QMediaPlayer:
        """Access the underlying QMediaPlayer for video output binding."""
        return self._player

    @property
    def audio_output(self) -> QAudioOutput:
        """Access the audio output for routing."""
        return self._audio_output

    @property
    def state(self) -> PlaybackState:
        """Current playback state."""
        return self._state

    @property
    def media_info(self) -> MediaInfo | None:
        """Metadata for the currently loaded media."""
        return self._media_info

    @property
    def position_ms(self) -> int:
        """Current playback position in milliseconds."""
        return self._player.position()

    @property
    def position_sec(self) -> float:
        """Current playback position in seconds."""
        return self._player.position() / 1000.0

    @property
    def duration_ms(self) -> int:
        """Total duration in milliseconds."""
        return self._player.duration()

    @property
    def duration_sec(self) -> float:
        """Total duration in seconds."""
        return self._player.duration() / 1000.0

    @property
    def volume(self) -> int:
        """Volume as 0-100 integer."""
        return int(self._audio_output.volume() * 100)

    @property
    def playback_rate(self) -> float:
        """Current playback speed multiplier."""
        return self._player.playbackRate()

    @property
    def is_playing(self) -> bool:
        return self._state == PlaybackState.PLAYING

    @property
    def is_paused(self) -> bool:
        return self._state == PlaybackState.PAUSED

    @property
    def playlist(self) -> list[Path]:
        return list(self._playlist)

    @property
    def playlist_index(self) -> int:
        return self._playlist_index

    # ─── Media loading ───────────────────────────────────────────────────

    def load_file(self, file_path: str | Path) -> bool:
        """Load a media file for playback.

        Probes the file with ffprobe, sets the Qt source, and emits
        media_loaded on success.

        Args:
            file_path: Path to the media file.

        Returns:
            True if file was accepted, False otherwise.
        """
        path = Path(file_path).resolve()

        if not path.exists():
            self.media_error.emit(f"File not found: {path}")
            return False

        if not is_supported(path):
            self.media_error.emit(f"Unsupported format: {path.suffix}")
            return False

        self.stop()
        self._set_state(PlaybackState.LOADING)
        self._media_info = None
        self._pending = self._probes.submit(probe_media,path)
        self._pending.add_done_callback(self._notify_probe)
        return True

    def _notify_probe(self, future):
        if self._pending is future:
            self._probed.emit(future)

    def _accept_probe(self, future):
        if self._pending is not future:
            return
        self._pending = None
        try:
            self._media_info = future.result()
        except Exception as exc:
            self._set_state(PlaybackState.ERROR)
            self.media_error.emit(str(exc))
            return
        path = str(self._media_info.file_path)
        self._player.setSource(QUrl.fromLocalFile(path))
        self._config.add_recent_file(path)
        self.media_loaded.emit(self._media_info)

    def load_playlist(self, file_paths: list[str | Path]) -> None:
        """Load multiple files as a playlist.

        Args:
            file_paths: Ordered list of media file paths.
        """
        self._playlist = [Path(p).resolve() for p in file_paths if is_supported(p)]
        self._playlist_index = -1

        if self._playlist:
            self.next_track()
        else:
            logger.warning("No supported files in playlist")

    # ─── Playback controls ───────────────────────────────────────────────

    @Slot()
    def play(self) -> None:
        """Start or resume playback."""
        if self._pending or self._player.source().isEmpty():
            logger.warning("No media loaded")
            return
        self._player.play()
        self._position_timer.start()

    @Slot()
    def pause(self) -> None:
        """Pause playback."""
        self._player.pause()
        self._position_timer.stop()

    @Slot()
    def toggle_play_pause(self) -> None:
        """Toggle between play and pause."""
        if self.is_playing:
            self.pause()
        else:
            self.play()

    @Slot()
    def stop(self) -> None:
        """Stop playback and reset position."""
        if self._pending:
            pending, self._pending = self._pending, None
            pending.cancel()
            self._set_state(PlaybackState.STOPPED)
        self._player.stop()
        self._position_timer.stop()

    @Slot(int)
    def seek(self, position_ms: int) -> None:
        """Seek to a position in milliseconds.

        Args:
            position_ms: Target position. Clamped to [0, duration].
        """
        clamped = max(0, min(position_ms, self.duration_ms))
        self._player.setPosition(clamped)
        self.seeked.emit(clamped / 1000)
        self.position_changed.emit(clamped)
        logger.debug("Seek → %d ms", clamped)

    def seek_relative(self, delta_ms: int) -> None:
        """Seek relative to current position.

        Args:
            delta_ms: Offset in milliseconds (positive = forward).
        """
        self.seek(self.position_ms + delta_ms)

    # ─── Volume ──────────────────────────────────────────────────────────

    @Slot(int)
    def set_volume(self, level: int) -> None:
        """Set volume level (0-100)."""
        clamped = max(0, min(100, level))
        self._audio_output.setVolume(clamped / 100.0)
        self._config.playback.volume = clamped
        self.volume_changed.emit(clamped)

    def adjust_volume(self, delta: int) -> None:
        """Adjust volume relative to current level."""
        self.set_volume(self.volume + delta)

    @Slot(bool)
    def set_muted(self, muted: bool) -> None:
        """Mute or unmute audio."""
        self._audio_output.setMuted(muted)

    # ─── Playback rate ───────────────────────────────────────────────────

    @Slot(float)
    def set_playback_rate(self, rate: float) -> None:
        """Set playback speed multiplier.

        Args:
            rate: Speed multiplier (0.25 to 4.0).
        """
        clamped = max(0.25, min(4.0, rate))
        self._player.setPlaybackRate(clamped)
        self._config.playback.playback_rate = clamped
        self.rate_changed.emit(clamped)

    # ─── Playlist navigation ─────────────────────────────────────────────

    def next_track(self) -> bool:
        """Advance to the next track in the playlist.

        Returns:
            True if a next track was loaded.
        """
        if not self._playlist:
            return False
        self._playlist_index = min(
            self._playlist_index + 1, len(self._playlist) - 1
        )
        success = self.load_file(self._playlist[self._playlist_index])
        if success:
            self.playlist_advanced.emit(self._playlist_index)
        return success

    def previous_track(self) -> bool:
        """Go back to the previous track.

        Returns:
            True if a previous track was loaded.
        """
        if not self._playlist or self._playlist_index <= 0:
            return False
        self._playlist_index -= 1
        success = self.load_file(self._playlist[self._playlist_index])
        if success:
            self.playlist_advanced.emit(self._playlist_index)
        return success

    # ─── Internal signal handlers ────────────────────────────────────────

    def _set_state(self, new_state: PlaybackState) -> None:
        """Update internal state and emit signal."""
        if self._state != new_state:
            old = self._state
            self._state = new_state
            logger.debug("State: %s → %s", old.name, new_state.name)
            self.state_changed.emit(new_state)

    @Slot(int)
    def _on_position_changed(self, position: int) -> None:
        self._last_position_ms = position

    def _emit_position(self) -> None:
        self.position_changed.emit(self._last_position_ms)

    @Slot(int)
    def _on_duration_changed(self, duration: int) -> None:
        self.duration_changed.emit(duration)
        logger.debug("Duration: %d ms", duration)

    @Slot(QMediaPlayer.PlaybackState)
    def _on_qt_state_changed(self, qt_state: QMediaPlayer.PlaybackState) -> None:
        state_map = {
            QMediaPlayer.PlaybackState.StoppedState: PlaybackState.STOPPED,
            QMediaPlayer.PlaybackState.PlayingState: PlaybackState.PLAYING,
            QMediaPlayer.PlaybackState.PausedState: PlaybackState.PAUSED,
        }
        self._set_state(state_map.get(qt_state, PlaybackState.STOPPED))

    @Slot(QMediaPlayer.Error, str)
    def _on_error(self, error: QMediaPlayer.Error, message: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            logger.error("Playback error [%s]: %s", error, message)
            self._set_state(PlaybackState.ERROR)
            self.media_error.emit(message)

    @Slot(QMediaPlayer.MediaStatus)
    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            logger.info("End of media reached")
            if self._playlist_index < len(self._playlist) - 1:
                self.next_track()
            else:
                self._set_state(PlaybackState.STOPPED)
        elif status == QMediaPlayer.MediaStatus.LoadedMedia:
            logger.debug("Media loaded and ready")
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self.media_error.emit("Invalid media format")
            self._set_state(PlaybackState.ERROR)

    # ─── Cleanup ─────────────────────────────────────────────────────────

    def cleanup(self) -> None:
        """Release resources before shutdown."""
        self._position_timer.stop()
        self._pending = None
        self._probes.shutdown(wait=False,cancel_futures=True)
        self._player.stop()
        # stop() alone keeps the media handle open on Windows.
        self._player.setSource(QUrl())
        logger.info("Playback controller cleaned up")
