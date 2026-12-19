"""
Astra Player - Main Window

The primary application window. Integrates all components:
  • Menu bar (File, View, AI, Help)
  • Video widget with subtitle overlay
  • Playback controls (play, pause, seek, volume, speed)
  • AI timeline
  • Right sidebar (transcript, events, search)
  • Keyboard shortcuts
  • Fullscreen mode
  • Status bar with pipeline stats

Layout:
  ┌──────────────────────────────────────────────────────┐
  │ Menu Bar                                             │
  ├──────────────────────────────────────┬───────────────┤
  │                                      │               │
  │         Video Panel                  │   Sidebar     │
  │                                      │ (Transcript)  │
  │                                      │ (Events)      │
  │                                      │ (Search)      │
  │                                      │               │
  ├──────────────────────────────────────┴───────────────┤
  │ Playback Controls  [<<] [Play] [>>]  Vol  Speed      │
  ├──────────────────────────────────────────────────────┤
  │ AI Timeline (color-coded event bars)                 │
  ├──────────────────────────────────────────────────────┤
  │ Status Bar                                           │
  └──────────────────────────────────────────────────────┘
"""

from __future__ import annotations
from typing import Any

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter,
    QPushButton, QSlider, QLabel, QComboBox, QFileDialog,
    QStatusBar, QFrame,
)

from astra_player.core.playback_controller import PlaybackController, PlaybackState
from astra_player.core.media_engine import MediaInfo, ALL_MEDIA_EXTENSIONS
from astra_player.pipeline.pipeline_controller import PipelineController
from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.ui.video_widget import VideoWidget
from astra_player.ui.timeline_widget import TimelineWidget
from astra_player.ui.sidebar_widget import SidebarWidget
from astra_player.utils.config import get_config, APP_NAME, APP_VERSION
from astra_player.utils.logger import get_logger

logger = get_logger("ui.main_window")


def _format_time(ms: int) -> str:
    """Format milliseconds to HH:MM:SS."""
    total_sec = ms // 1000
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class PlaybackControls(QWidget):
    """Playback control bar with transport buttons, seek slider, volume, speed."""

    def __init__(
        self,
        playback: PlaybackController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._playback = playback

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)

        btn_style = """
            QPushButton {
                background-color: transparent;
                color: #CFD8DC;
                border: none;
                font-size: 18px;
                padding: 4px 8px;
                min-width: 36px;
            }
            QPushButton:hover {
                color: #00BCD4;
                background-color: #1A2744;
                border-radius: 4px;
            }
        """

        # Previous
        self._btn_prev = QPushButton("⏮")
        self._btn_prev.setStyleSheet(btn_style)
        self._btn_prev.setToolTip("Previous")
        self._btn_prev.clicked.connect(self._playback.previous_track)
        layout.addWidget(self._btn_prev)

        # Seek back 10s
        self._btn_back = QPushButton("⏪")
        self._btn_back.setStyleSheet(btn_style)
        self._btn_back.setToolTip("Back 10s")
        self._btn_back.clicked.connect(lambda: self._playback.seek_relative(-10000))
        layout.addWidget(self._btn_back)

        # Play/Pause
        self._btn_play = QPushButton("▶")
        self._btn_play.setStyleSheet("""
            QPushButton {
                background-color: #0D47A1;
                color: white;
                border: none;
                border-radius: 20px;
                font-size: 20px;
                min-width: 40px;
                min-height: 40px;
                max-width: 40px;
                max-height: 40px;
            }
            QPushButton:hover {
                background-color: #1565C0;
            }
        """)
        self._btn_play.setToolTip("Play/Pause (Space)")
        self._btn_play.clicked.connect(self._playback.toggle_play_pause)
        layout.addWidget(self._btn_play)

        # Seek forward 10s
        self._btn_fwd = QPushButton("⏩")
        self._btn_fwd.setStyleSheet(btn_style)
        self._btn_fwd.setToolTip("Forward 10s")
        self._btn_fwd.clicked.connect(lambda: self._playback.seek_relative(10000))
        layout.addWidget(self._btn_fwd)

        # Next
        self._btn_next = QPushButton("⏭")
        self._btn_next.setStyleSheet(btn_style)
        self._btn_next.setToolTip("Next")
        self._btn_next.clicked.connect(self._playback.next_track)
        layout.addWidget(self._btn_next)

        # Stop
        self._btn_stop = QPushButton("⏹")
        self._btn_stop.setStyleSheet(btn_style)
        self._btn_stop.setToolTip("Stop")
        self._btn_stop.clicked.connect(self._playback.stop)
        layout.addWidget(self._btn_stop)

        layout.addSpacing(12)

        # Time label
        self._time_label = QLabel("00:00 / 00:00")
        self._time_label.setStyleSheet("""
            QLabel {
                color: #78909C;
                font-size: 12px;
                font-family: monospace;
                min-width: 100px;
            }
        """)
        layout.addWidget(self._time_label)

        # Seek slider
        self._seek_slider = QSlider(Qt.Orientation.Horizontal)
        self._seek_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #37474F;
                height: 4px;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #00BCD4;
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 7px;
            }
            QSlider::sub-page:horizontal {
                background: #0D47A1;
                border-radius: 2px;
            }
        """)
        self._seek_slider.setRange(0, 0)
        self._seek_slider.sliderMoved.connect(self._on_seek)
        self._seek_slider.sliderPressed.connect(self._on_seek_start)
        self._seek_slider.sliderReleased.connect(self._on_seek_end)
        layout.addWidget(self._seek_slider, stretch=1)

        layout.addSpacing(12)

        # Volume
        vol_label = QLabel("🔊")
        vol_label.setStyleSheet("color: #78909C; font-size: 14px;")
        layout.addWidget(vol_label)

        self._volume_slider = QSlider(Qt.Orientation.Horizontal)
        self._volume_slider.setRange(0, 100)
        self._volume_slider.setValue(self._playback.volume)
        self._volume_slider.setFixedWidth(80)
        self._volume_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #37474F;
                height: 3px;
                border-radius: 1px;
            }
            QSlider::handle:horizontal {
                background: #B0BEC5;
                width: 10px;
                height: 10px;
                margin: -4px 0;
                border-radius: 5px;
            }
        """)
        self._volume_slider.valueChanged.connect(self._playback.set_volume)
        layout.addWidget(self._volume_slider)

        # Speed selector
        speed_label = QLabel("Speed:")
        speed_label.setStyleSheet("color: #78909C; font-size: 12px;")
        layout.addWidget(speed_label)

        self._speed_combo = QComboBox()
        self._speed_combo.addItems(["0.25x", "0.5x", "0.75x", "1.0x", "1.25x", "1.5x", "2.0x"])
        self._speed_combo.setCurrentText("1.0x")
        self._speed_combo.setStyleSheet("""
            QComboBox {
                background-color: #1A1A2E;
                color: #CFD8DC;
                border: 1px solid #37474F;
                border-radius: 4px;
                padding: 2px 8px;
                font-size: 12px;
                min-width: 60px;
            }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background-color: #1A1A2E;
                color: #CFD8DC;
                selection-background-color: #0D47A1;
            }
        """)
        self._speed_combo.currentTextChanged.connect(self._on_speed_changed)
        layout.addWidget(self._speed_combo)

        self.cc = QPushButton("CC")
        self.cc.setToolTip("Offline captions and sound descriptions")
        self.cc.setCheckable(True)
        self.cc.setEnabled(False)
        self.cc.setStyleSheet(btn_style + """
            QPushButton:checked { background: #00BCD4; color: #071421; border-radius: 5px; }
            QPushButton:disabled { color: #607D8B; }
            QPushButton[loading="true"] { background: #465768; color: white; }
        """)
        layout.addWidget(self.cc)

        # Track seeking state
        self._is_seeking = False

        # Connect playback signals
        self._playback.state_changed.connect(self._on_state_changed)
        self._playback.position_changed.connect(self._on_position_changed)
        self._playback.duration_changed.connect(self._on_duration_changed)

    def _on_state_changed(self, state: PlaybackState) -> None:
        if state == PlaybackState.PLAYING:
            self._btn_play.setText("⏸")
        else:
            self._btn_play.setText("▶")

    def _on_position_changed(self, position_ms: int) -> None:
        if not self._is_seeking:
            self._seek_slider.setValue(position_ms)
        duration_ms = self._playback.duration_ms
        self._time_label.setText(
            f"{_format_time(position_ms)} / {_format_time(duration_ms)}"
        )

    def _on_duration_changed(self, duration_ms: int) -> None:
        self._seek_slider.setRange(0, duration_ms)

    def _on_seek(self, position_ms: int) -> None:
        # Rebuilding the decoder for every mouse movement can stall the UI.
        if self._is_seeking:
            self._time_label.setText(
                f"{_format_time(position_ms)} / {_format_time(self._playback.duration_ms)}"
            )
        else:
            self._playback.seek(position_ms)

    def _on_seek_start(self) -> None:
        self._is_seeking = True

    def _on_seek_end(self) -> None:
        self._is_seeking = False
        self._playback.seek(self._seek_slider.sliderPosition())

    def _on_speed_changed(self, text: str) -> None:
        try:
            rate = float(text.replace("x", ""))
            self._playback.set_playback_rate(rate)
        except ValueError:
            pass


class MainWindow(QMainWindow):
    """Astra Player main application window.

    Integrates all UI components and connects them to the playback
    controller and AI pipeline.
    """

    def __init__(self) -> None:
        super().__init__()

        self._config = get_config()

        # Window setup
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(
            self._config.ui.window_width,
            self._config.ui.window_height,
        )
        self.setMinimumSize(800, 500)

        # Dark theme
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0F0F23;
            }
            QMenuBar {
                background-color: #1A1A2E;
                color: #CFD8DC;
                border-bottom: 1px solid #37474F;
                font-size: 13px;
            }
            QMenuBar::item:selected {
                background-color: #0D47A1;
            }
            QMenu {
                background-color: #1A1A2E;
                color: #CFD8DC;
                border: 1px solid #37474F;
            }
            QMenu::item:selected {
                background-color: #0D47A1;
            }
            QStatusBar {
                background-color: #1A1A2E;
                color: #78909C;
                border-top: 1px solid #37474F;
                font-size: 11px;
            }
        """)

        # Core components
        self._playback = PlaybackController(self)
        self._pipeline = PipelineController(self)

        # UI components
        self._video_widget = VideoWidget()
        self._timeline = TimelineWidget()
        self._sidebar = SidebarWidget()
        self._controls = PlaybackControls(self._playback)

        # Bind video output
        self._video_widget.set_media_player(self._playback.player)

        # Build UI
        self._build_menu_bar()
        self._build_central_widget()
        self._build_status_bar()
        self._setup_shortcuts()
        self._connect_signals()

        # Update timers
        self._subtitle_timer = QTimer(self)
        self._subtitle_timer.setInterval(100)
        self._subtitle_timer.timeout.connect(self._update_subtitle)

        self._pipeline_feed_timer = QTimer(self)
        self._pipeline_feed_timer.setInterval(500)
        self._pipeline_feed_timer.timeout.connect(self._feed_pipeline)

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(250)
        self._stats_timer.timeout.connect(self._update_status)

        logger.info("Main window initialized")

    # ─── UI construction ─────────────────────────────────────────────────

    def _build_menu_bar(self) -> None:
        """Build the application menu bar."""
        menubar = self.menuBar()

        # File menu
        file_menu = menubar.addMenu("File")

        open_file = QAction("Open File...", self)
        open_file.setShortcut(QKeySequence("Ctrl+O"))
        open_file.triggered.connect(self._open_file_dialog)
        file_menu.addAction(open_file)

        open_folder = QAction("Open Folder...", self)
        open_folder.setShortcut(QKeySequence("Ctrl+Shift+O"))
        open_folder.triggered.connect(self._open_folder_dialog)
        file_menu.addAction(open_folder)

        file_menu.addSeparator()

        # Recent files submenu
        self._recent_menu = file_menu.addMenu("Recent Files")
        self._update_recent_menu()

        file_menu.addSeparator()

        export_srt = QAction("Export Subtitles (.srt)...", self)
        export_srt.triggered.connect(self._export_srt)
        file_menu.addAction(export_srt)

        export_dsrt = QAction("Export DSRT (.dsrt)...", self)
        export_dsrt.triggered.connect(self._export_dsrt)
        file_menu.addAction(export_dsrt)

        file_menu.addSeparator()

        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence("Ctrl+Q"))
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        # View menu
        view_menu = menubar.addMenu("View")

        self._sidebar_action = QAction("Show Sidebar", self)
        self._sidebar_action.setCheckable(True)
        self._sidebar_action.setChecked(self._config.ui.sidebar_visible)
        self._sidebar_action.triggered.connect(self._toggle_sidebar)
        view_menu.addAction(self._sidebar_action)

        self._timeline_action = QAction("Show AI Timeline", self)
        self._timeline_action.setCheckable(True)
        self._timeline_action.setChecked(self._config.ui.timeline_visible)
        self._timeline_action.triggered.connect(self._toggle_timeline)
        view_menu.addAction(self._timeline_action)

        fullscreen_action = QAction("Fullscreen", self)
        fullscreen_action.setShortcut(QKeySequence("F"))
        fullscreen_action.triggered.connect(self._toggle_fullscreen)
        view_menu.addAction(fullscreen_action)

        # AI menu
        ai_menu = menubar.addMenu("AI")

        start_pipeline = QAction("Start AI Pipeline", self)
        start_pipeline.triggered.connect(self._start_pipeline)
        ai_menu.addAction(start_pipeline)

        stop_pipeline = QAction("Stop AI Pipeline", self)
        stop_pipeline.triggered.connect(self._stop_pipeline)
        ai_menu.addAction(stop_pipeline)

        ai_menu.addSeparator()

        detect_scenes = QAction("Detect Scenes", self)
        detect_scenes.triggered.connect(self._pipeline.run_scene_detection)
        ai_menu.addAction(detect_scenes)

    def _build_central_widget(self) -> None:
        """Build the central widget layout."""
        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Splitter: video + sidebar
        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setStyleSheet("""
            QSplitter::handle {
                background-color: #37474F;
                width: 2px;
            }
        """)

        self._splitter.addWidget(self._video_widget)
        self._splitter.addWidget(self._sidebar)

        # Set initial sizes (75% video, 25% sidebar)
        self._splitter.setSizes([900, 300])

        main_layout.addWidget(self._splitter, stretch=1)

        # Controls bar
        controls_frame = QFrame()
        controls_frame.setStyleSheet("""
            QFrame {
                background-color: #1A1A2E;
                border-top: 1px solid #37474F;
            }
        """)
        controls_layout = QVBoxLayout(controls_frame)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(0)
        controls_layout.addWidget(self._controls)
        main_layout.addWidget(controls_frame)

        # AI Timeline
        self._timeline.setStyleSheet("border-top: 1px solid #37474F;")
        main_layout.addWidget(self._timeline)

        # Apply visibility from config
        self._sidebar.setVisible(self._config.ui.sidebar_visible)
        self._timeline.setVisible(self._config.ui.timeline_visible)

    def _build_status_bar(self) -> None:
        """Build the status bar."""
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)

        self._status_label = QLabel("Ready")
        self._status_label.setStyleSheet("color: #C0D8E4; padding-left: 8px;")
        self._status_bar.addWidget(self._status_label)

        self._pipeline_label = QLabel("")
        self._pipeline_label.setStyleSheet("color: #A7C6D6;")
        self._status_bar.addPermanentWidget(self._pipeline_label)

    def _setup_shortcuts(self) -> None:
        """Configure keyboard shortcuts."""
        shortcuts = {
            Qt.Key.Key_Space: self._playback.toggle_play_pause,
            Qt.Key.Key_Escape: self._exit_fullscreen,
        }

        for key, slot in shortcuts.items():
            action = QAction(self)
            action.setShortcut(QKeySequence(key))
            action.triggered.connect(slot)
            self.addAction(action)

        # Arrow keys for seeking
        seek_back = QAction(self)
        seek_back.setShortcut(QKeySequence(Qt.Key.Key_Left))
        seek_back.triggered.connect(lambda: self._playback.seek_relative(-5000))
        self.addAction(seek_back)

        seek_fwd = QAction(self)
        seek_fwd.setShortcut(QKeySequence(Qt.Key.Key_Right))
        seek_fwd.triggered.connect(lambda: self._playback.seek_relative(5000))
        self.addAction(seek_fwd)

        # Volume
        vol_up = QAction(self)
        vol_up.setShortcut(QKeySequence(Qt.Key.Key_Up))
        vol_up.triggered.connect(lambda: self._playback.adjust_volume(5))
        self.addAction(vol_up)

        vol_down = QAction(self)
        vol_down.setShortcut(QKeySequence(Qt.Key.Key_Down))
        vol_down.triggered.connect(lambda: self._playback.adjust_volume(-5))
        self.addAction(vol_down)

    # ─── Signal connections ──────────────────────────────────────────────

    def _connect_signals(self) -> None:
        """Wire all inter-component signals."""
        # Playback → UI
        self._playback.media_loaded.connect(self._on_media_loaded)
        self._playback.media_error.connect(self._on_media_error)
        self._playback.position_changed.connect(self._on_position_changed)
        self._playback.state_changed.connect(self._on_state_changed)

        # Video widget
        self._video_widget.file_dropped.connect(self._load_file)
        self._video_widget.double_clicked.connect(self._toggle_fullscreen)

        # Sidebar → Playback (seek)
        self._sidebar.seek_requested.connect(
            lambda sec: self._playback.seek(int(sec * 1000))
        )

        # Timeline → Playback (seek)
        self._timeline.seek_requested.connect(
            lambda sec: self._playback.seek(int(sec * 1000))
        )

        self._playback.seeked.connect(self._pipeline.on_seek)
        self._playback.player.activeTracksChanged.connect(self._sync_audio_track)
        self._controls.cc.toggled.connect(self._toggle_cc)
        # Pipeline signals
        self._pipeline.subtitle_ready.connect(self._on_subtitle_ready)
        self._pipeline.scene_detected.connect(self._on_scenes_detected)
        self._pipeline.pipeline_error.connect(self._pipeline_error)

    # ─── File operations ─────────────────────────────────────────────────

    def _open_file_dialog(self) -> None:
        """Show file open dialog."""
        extensions = " ".join(f"*{ext}" for ext in sorted(ALL_MEDIA_EXTENSIONS))
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Media File",
            str(Path.home()),
            f"Media Files ({extensions});;All Files (*)",
        )
        if file_path:
            self._load_file(file_path)

    def _open_folder_dialog(self) -> None:
        """Show folder open dialog for playlist mode."""
        folder = QFileDialog.getExistingDirectory(
            self, "Open Media Folder", str(Path.home())
        )
        if folder:
            folder_path = Path(folder)
            files = sorted(
                p for p in folder_path.iterdir()
                if p.suffix.lower() in ALL_MEDIA_EXTENSIONS
            )
            if files:
                self._playback.load_playlist([str(f) for f in files])
                self._status_label.setText(f"Loaded {len(files)} files from folder")

    def _load_file(self, file_path: str) -> None:
        """Load a media file."""
        logger.info("Loading: %s", file_path)
        self._status_label.setText(f"Loading {Path(file_path).name}...")

        self._playback.load_file(file_path)

    def _update_recent_menu(self) -> None:
        """Update the recent files submenu."""
        self._recent_menu.clear()
        for file_path in self._config.recent_files[:10]:
            name = Path(file_path).name
            action = QAction(name, self)
            action.setData(file_path)
            action.triggered.connect(
                lambda checked, fp=file_path: self._load_file(fp)
            )
            self._recent_menu.addAction(action)

        if not self._config.recent_files:
            empty = QAction("(No recent files)", self)
            empty.setEnabled(False)
            self._recent_menu.addAction(empty)

    # ─── Event handlers ──────────────────────────────────────────────────

    def _on_media_loaded(self, media_info: MediaInfo) -> None:
        """Handle successful media load."""
        self._status_label.setText(
            f"Loaded: {media_info.file_path.name} | "
            f"{media_info.duration_sec:.0f}s | "
            f"{media_info.format_name}"
        )

        self._stop_pipeline()
        self._sidebar.clear_all()
        self._video_widget.show_video()
        self._timeline.set_duration(media_info.duration_sec)
        self._pipeline.initialize_for_media(media_info)
        self._controls.cc.setEnabled(media_info.has_audio and media_info.duration_sec > 0)
        self._sidebar.set_search_engine(self._pipeline.search_engine)
        self._update_recent_menu()
        self._playback.play()

    def _on_media_error(self, message: str) -> None:
        self._status_label.setText(f"Error: {message}")

    def _on_position_changed(self, position_ms: int) -> None:
        position_sec = position_ms / 1000.0
        self._timeline.set_position(position_sec)
        self._sidebar.highlight_at(position_sec)

    def _on_state_changed(self, state: PlaybackState) -> None:
        if state in (PlaybackState.PLAYING, PlaybackState.PAUSED):
            self._feed_pipeline()
        elif state in (PlaybackState.STOPPED,PlaybackState.LOADING,PlaybackState.ERROR):
            self._stop_pipeline()
            if state != PlaybackState.STOPPED:
                self._controls.cc.setEnabled(False)

    def _on_subtitle_ready(self, cue: DsrtCue) -> None:
        """Handle new subtitle cue from pipeline."""
        self._sidebar.add_cue(cue)

        # Add to timeline
        if cue.events:
            for event in cue.events:
                self._timeline.add_event_segment(cue.start, cue.end, event)

    def _on_scenes_detected(self, scenes: list) -> None:
        """Handle scene detection results."""
        self._timeline.set_scenes(scenes)
        self._status_label.setText(f"Detected {len(scenes)} scenes")

    # ─── Pipeline control ────────────────────────────────────────────────

    def _start_pipeline(self):
        if self._controls.cc.isEnabled():
            self._controls.cc.setChecked(True)

    def _stop_pipeline(self):
        self._controls.cc.setChecked(False)

    def _pipeline_error(self, message):
        if not self._pipeline.is_active:
            self._stop_pipeline()
        self._status_label.setText(f"AI error: {message}")

    def _sync_audio_track(self):
        media = self._pipeline.media
        track = self._playback.player.activeAudioTrack()
        if media is None or track < 0 or track == media.audio_track:
            return
        resume = self._pipeline.is_active
        self._sidebar.clear_all()
        self._timeline.set_duration(media.duration_sec)
        # Replace rather than mutate. In-flight work must retain its track and epoch.
        self._pipeline.initialize_for_media(replace(media, audio_track=track))
        self._sidebar.set_search_engine(self._pipeline.search_engine)
        self._update_subtitle()
        if resume:
            self._pipeline.enable_cc(self._playback.position_sec, self._playback.is_paused)

    def _toggle_cc(self, enabled):
        if enabled:
            self._sync_audio_track()
            self._pipeline.enable_cc(self._playback.position_sec,self._playback.is_paused)
            if not self._pipeline.is_active:
                return
            self._pipeline_feed_timer.start()
            self._stats_timer.start()
            self._subtitle_timer.start()
            self._update_status()
        else:
            self._pipeline.disable_cc()
            self._pipeline_feed_timer.stop()
            self._stats_timer.stop()
            self._subtitle_timer.stop()
            self._timeline.set_buffer(0)
            self._pipeline_label.clear()
            self._set_loading(False)
            self._status_label.setText("CC off")
        self._update_subtitle()

    def _set_loading(self, loading):
        button = self._controls.cc
        if button.property("loading") != loading:
            button.setProperty("loading",loading)
            button.style().unpolish(button)
            button.style().polish(button)

    def _feed_pipeline(self):
        if self._pipeline.is_active:
            # Some Qt backends change the track without emitting activeTracksChanged.
            self._sync_audio_track()
            self._pipeline.feed_position(self._playback.position_sec,self._playback.is_paused)

    def _update_subtitle(self) -> None:
        """Update the subtitle overlay with the active cue."""
        position_sec = self._playback.position_sec
        cue = self._pipeline.get_active_subtitle(position_sec)
        self._video_widget.subtitle_renderer.update_subtitle(cue)

    # ─── View toggles ────────────────────────────────────────────────────

    def _toggle_sidebar(self, checked: bool) -> None:
        self._sidebar.setVisible(checked)
        self._config.ui.sidebar_visible = checked
        self._config.save()

    def _toggle_timeline(self, checked: bool) -> None:
        self._timeline.setVisible(checked)
        self._config.ui.timeline_visible = checked
        self._config.save()

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        self.showFullScreen()
        self.menuBar().hide()
        self._status_bar.hide()
        self._sidebar.hide()

    def _exit_fullscreen(self) -> None:
        self.showNormal()
        self.menuBar().show()
        self._status_bar.show()
        if self._config.ui.sidebar_visible:
            self._sidebar.show()

    # ─── Export ──────────────────────────────────────────────────────────

    def _export_srt(self) -> None:
        """Export subtitles as SRT file."""
        if not self._pipeline.dsrt_file:
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Export SRT", str(Path.home()), "SRT Files (*.srt)"
        )
        if path:
            self._pipeline.dsrt_file.export_srt(path)
            self._status_label.setText(f"Exported SRT → {Path(path).name}")

    def _export_dsrt(self) -> None:
        """Export subtitles as DSRT file."""
        if not self._pipeline.dsrt_file:
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Export DSRT", str(Path.home()), "DSRT Files (*.dsrt)"
        )
        if path:
            self._pipeline.dsrt_file.save(path)
            self._status_label.setText(f"Exported DSRT → {Path(path).name}")

    # ─── Status updates ──────────────────────────────────────────────────

    def _update_status(self) -> None:
        """Update status bar with pipeline statistics."""
        if self._pipeline.is_active:
            stats = self._pipeline.get_pipeline_stats()
            end = stats["buffered_until"]
            self._timeline.set_buffer(end)
            ahead = max(0,end-self._playback.position_sec)
            self._set_loading(ahead == 0)
            self._status_label.setText(f"CC • {ahead:.0f}s ready" if ahead else "Preparing captions…")
            progress = stats.get("extraction_progress", 0) * 100
            cues = stats.get("dsrt_cues", 0)
            words = stats.get("indexed_words", 0)
            self._pipeline_label.setText(
                f"AI: {progress:.0f}% | Cues: {cues} | Words: {words}"
            )

    # ─── Lifecycle ───────────────────────────────────────────────────────

    def closeEvent(self, event: Any) -> None:
        """Clean shutdown on window close."""
        logger.info("Shutting down...")

        # Stop timers
        self._subtitle_timer.stop()
        self._pipeline_feed_timer.stop()
        self._stats_timer.stop()

        # Shutdown pipeline
        self._pipeline.shutdown()

        # Cleanup playback
        self._playback.cleanup()

        # Save config
        self._config.ui.window_width = self.width()
        self._config.ui.window_height = self.height()
        self._config.save()

        logger.info("Shutdown complete")
        event.accept()
