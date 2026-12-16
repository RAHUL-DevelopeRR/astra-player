"""
Astra Player - Sidebar Widget

Right sidebar panel containing:
  • Transcript View: scrollable list of all subtitles with timestamps
  • Audio Events: list of detected events
  • Search: keyword search across transcripts and events
  • Search Results: navigable results with timestamps

Each section is collapsible. Clicking a transcript entry or search
result seeks the player to that timestamp.
"""

from __future__ import annotations

from bisect import bisect_right

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QTabWidget,
)

from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.events.event_index import TimeRange
from astra_player.events.search_engine import SearchEngine, SearchResult
from astra_player.utils.logger import get_logger

logger = get_logger("ui.sidebar")


def _format_time(seconds: float) -> str:
    """Format seconds to MM:SS.s string."""
    mins = int(seconds // 60)
    secs = seconds % 60
    return f"{mins:02d}:{secs:05.2f}"


def _format_time_short(seconds: float) -> str:
    """Format seconds to MM:SS string."""
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins:02d}:{secs:02d}"


class TranscriptListItem(QListWidgetItem):
    """A list item representing a transcript cue."""

    def __init__(self, cue: DsrtCue) -> None:
        time_str = _format_time_short(cue.start)
        display = f"[{time_str}] {cue.text}"
        super().__init__(display)
        self.cue = cue
        self.setToolTip(
            f"{_format_time(cue.start)} → {_format_time(cue.end)}\n"
            f"Confidence: {cue.confidence:.2f}\n"
            f"Events: {', '.join(cue.events) if cue.events else 'none'}"
        )


class EventListItem(QListWidgetItem):
    """A list item representing an audio event."""

    def __init__(self, event_name: str, time_range: TimeRange) -> None:
        time_str = _format_time_short(time_range.start)
        display = f"[{time_str}] {event_name}"
        super().__init__(display)
        self.event_name = event_name
        self.time_range = time_range


class SearchResultItem(QListWidgetItem):
    """A list item representing a search result."""

    def __init__(self, result: SearchResult) -> None:
        time_str = _format_time_short(result.timestamp.start)
        icon = "🎵" if result.match_type == "event" else "📝"
        display = f"{icon} [{time_str}] {result.match_value}"
        if result.context:
            display += f"\n    {result.context[:80]}..."
        super().__init__(display)
        self.result = result


class TranscriptPanel(QWidget):
    """Panel showing the full transcript with clickable timestamps."""

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Header
        header = QLabel("Transcript")
        header.setStyleSheet("""
            QLabel {
                color: #B0BEC5;
                font-size: 13px;
                font-weight: 600;
                padding: 4px 8px;
                background-color: #1A1A2E;
                border-bottom: 1px solid #37474F;
            }
        """)
        layout.addWidget(header)

        # List
        self._starts = []
        self._list = QListWidget()
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setWordWrap(True)
        self._list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._list.setStyleSheet("""
            QListWidget {
                background-color: #0F0F23;
                color: #CFD8DC;
                border: none;
                font-size: 12px;
                padding: 4px;
            }
            QListWidget::item {
                padding: 6px 8px;
                border-bottom: 1px solid #1A1A2E;
            }
            QListWidget::item:hover {
                background-color: #1A2744;
            }
            QListWidget::item:selected {
                background-color: #0D47A1;
            }
        """)
        self._list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self._list)


    def add_cue(self, cue: DsrtCue) -> None:
        """Add a transcript cue to the list."""
        if cue.text.strip():
            item = TranscriptListItem(cue)
            index = bisect_right(self._starts, cue.start)
            self._starts.insert(index, cue.start)
            self._list.insertItem(index, item)

    def clear(self) -> None:
        """Clear all transcript entries."""
        self._starts.clear()
        self._list.clear()

    def highlight_at(self, time_sec: float) -> None:
        """Highlight the cue active at the given time.

        Args:
            time_sec: Current playback time.
        """
        i = bisect_right(self._starts,time_sec)-1
        item = self._list.item(i) if i>=0 else None
        if item is None or not item.cue.is_active_at(time_sec):
            self._list.clearSelection()
        elif not item.isSelected():
            self._list.setCurrentRow(i)
            item.setSelected(True)
            self._list.scrollToItem(item)

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        if isinstance(item, TranscriptListItem):
            self.seek_requested.emit(item.cue.start)


class EventsPanel(QWidget):
    """Panel showing detected audio events."""

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        header = QLabel("Audio Events")
        header.setStyleSheet("""
            QLabel {
                color: #B0BEC5;
                font-size: 13px;
                font-weight: 600;
                padding: 4px 8px;
                background-color: #1A1A2E;
                border-bottom: 1px solid #37474F;
            }
        """)
        layout.addWidget(header)

        self._starts = []
        self._list = QListWidget()
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setWordWrap(True)
        self._list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._list.setStyleSheet("""
            QListWidget {
                background-color: #0F0F23;
                color: #CFD8DC;
                border: none;
                font-size: 12px;
                padding: 4px;
            }
            QListWidget::item {
                padding: 6px 8px;
                border-bottom: 1px solid #1A1A2E;
            }
            QListWidget::item:hover {
                background-color: #1A2744;
            }
        """)
        self._list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self._list)

    def add_event(self, event_name: str, time_range: TimeRange) -> None:
        """Add an audio event entry."""
        item = EventListItem(event_name, time_range)
        index = bisect_right(self._starts,time_range.start)
        self._starts.insert(index,time_range.start)
        self._list.insertItem(index,item)

    def clear(self) -> None:
        self._starts.clear()
        self._list.clear()

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        if isinstance(item, EventListItem):
            self.seek_requested.emit(item.time_range.start)


class SearchPanel(QWidget):
    """Panel with search input and results."""

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Search input
        search_layout = QHBoxLayout()
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Search transcripts & events...")
        self._search_input.setStyleSheet("""
            QLineEdit {
                background-color: #1A1A2E;
                color: #CFD8DC;
                border: 1px solid #37474F;
                border-radius: 4px;
                padding: 6px 10px;
                font-size: 13px;
            }
            QLineEdit:focus {
                border-color: #00BCD4;
            }
        """)
        self._search_input.returnPressed.connect(self._on_search)
        search_layout.addWidget(self._search_input)

        self._search_btn = QPushButton("Search")
        self._search_btn.setStyleSheet("""
            QPushButton {
                background-color: #0D47A1;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #1565C0;
            }
        """)
        self._search_btn.clicked.connect(self._on_search)
        search_layout.addWidget(self._search_btn)

        layout.addLayout(search_layout)

        # Results count
        self._results_label = QLabel("")
        self._results_label.setStyleSheet("color: #78909C; font-size: 11px; padding: 2px 8px;")
        layout.addWidget(self._results_label)

        # Results list
        self._results_list = QListWidget()
        self._results_list.setStyleSheet("""
            QListWidget {
                background-color: #0F0F23;
                color: #CFD8DC;
                border: none;
                font-size: 12px;
                padding: 4px;
            }
            QListWidget::item {
                padding: 8px;
                border-bottom: 1px solid #1A1A2E;
            }
            QListWidget::item:hover {
                background-color: #1A2744;
            }
        """)
        self._results_list.itemClicked.connect(self._on_result_clicked)
        layout.addWidget(self._results_list)

        self._search_engine: SearchEngine | None = None

    def set_search_engine(self, engine: SearchEngine) -> None:
        """Set the search engine instance."""
        self._search_engine = engine

    def _on_search(self) -> None:
        """Execute search and display results."""
        query = self._search_input.text().strip()
        if not query or not self._search_engine:
            return

        self._results_list.clear()
        results = self._search_engine.search(query)

        for result in results:
            item = SearchResultItem(result)
            self._results_list.addItem(item)

        count = len(results)
        self._results_label.setText(
            f"{count} result{'s' if count != 1 else ''} for \"{query}\""
        )
        logger.debug("Search '%s' → %d results", query, count)

    def _on_result_clicked(self, item: QListWidgetItem) -> None:
        if isinstance(item, SearchResultItem):
            self.seek_requested.emit(item.result.timestamp.start)

    def clear(self) -> None:
        self._results_list.clear()
        self._results_label.setText("")
        self._search_input.clear()


class SidebarWidget(QWidget):
    """Main sidebar container with tabbed panels.

    Contains three tabs:
      1. Transcript - full scrollable transcript
      2. Events - audio event list
      3. Search - keyword search interface

    Signals:
        seek_requested(float): Any panel requests a seek.
    """

    seek_requested = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(280)
        self.setMaximumWidth(400)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Tab widget
        self._tabs = QTabWidget()
        self._tabs.setStyleSheet("""
            QTabWidget::pane {
                border: none;
                background-color: #0F0F23;
            }
            QTabBar::tab {
                background-color: #1A1A2E;
                color: #78909C;
                padding: 8px 16px;
                border: none;
                border-bottom: 2px solid transparent;
                font-size: 12px;
            }
            QTabBar::tab:selected {
                color: #00BCD4;
                border-bottom: 2px solid #00BCD4;
            }
            QTabBar::tab:hover {
                color: #B0BEC5;
            }
        """)

        # Panels
        self._transcript_panel = TranscriptPanel()
        self._events_panel = EventsPanel()
        self._search_panel = SearchPanel()

        self._tabs.addTab(self._transcript_panel, "Transcript")
        self._tabs.addTab(self._events_panel, "Events")
        self._tabs.addTab(self._search_panel, "Search")

        layout.addWidget(self._tabs)

        # Wire seek signals
        self._transcript_panel.seek_requested.connect(self.seek_requested)
        self._events_panel.seek_requested.connect(self.seek_requested)
        self._search_panel.seek_requested.connect(self.seek_requested)

    @property
    def transcript_panel(self) -> TranscriptPanel:
        return self._transcript_panel

    @property
    def events_panel(self) -> EventsPanel:
        return self._events_panel

    @property
    def search_panel(self) -> SearchPanel:
        return self._search_panel

    def add_cue(self, cue: DsrtCue) -> None:
        """Add a cue to the transcript panel."""
        self._transcript_panel.add_cue(cue)
        for label in cue.events:
            self._events_panel.add_event(label,TimeRange(cue.start,cue.end))

    def highlight_at(self, time_sec: float) -> None:
        """Highlight active cue in transcript."""
        self._transcript_panel.highlight_at(time_sec)

    def set_search_engine(self, engine: SearchEngine) -> None:
        """Configure the search panel."""
        self._search_panel.set_search_engine(engine)

    def clear_all(self) -> None:
        """Clear all panels."""
        self._transcript_panel.clear()
        self._events_panel.clear()
        self._search_panel.clear()
