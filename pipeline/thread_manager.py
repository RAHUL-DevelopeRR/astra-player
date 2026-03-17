"""
Astra Player - Thread Manager

Manages the lifecycle of all worker threads in the AI pipeline.
Implements the producer-consumer pattern with thread-safe queues
for inter-thread communication.

Thread Architecture:
  ┌─────────────────┐
  │   UI Thread      │  (Qt main thread - never blocked)
  └────────┬─────────┘
           │ signals
  ┌────────┴─────────┐
  │ Audio Extractor   │  → AudioChunk queue
  │    Thread         │
  └────────┬─────────┘
           │
     ┌─────┴─────┐
     ▼           ▼
  ┌──────┐  ┌──────┐
  │Whisper│  │YAMNet│  (parallel inference)
  │Thread │  │Thread│
  └──┬───┘  └──┬───┘
     │         │
     ▼         ▼
  ┌──────────────┐
  │  Subtitle    │  → merges transcripts + events
  │  Assembly    │
  └──────┬───────┘
         │
  ┌──────┴───────┐
  │ Translation  │  → optional language translation
  │   Thread     │
  └──────┬───────┘
         │
  ┌──────┴───────┐
  │  Timeline    │  → indexes for search
  │  Indexer     │
  └──────────────┘

All communication via queue.Queue (thread-safe FIFO).
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Callable

from astra_player.audio.audio_extractor import AudioChunk
from astra_player.ai.whisper_engine import TranscriptSegment
from astra_player.ai.yamnet_engine import AudioEventResult
from astra_player.subtitle.dsrt_writer import DsrtCue
from astra_player.utils.config import get_config
from astra_player.utils.logger import get_logger

logger = get_logger("pipeline.threads")


class WorkerState(Enum):
    """State of a worker thread."""
    IDLE = auto()
    RUNNING = auto()
    STOPPING = auto()
    STOPPED = auto()
    ERROR = auto()


@dataclass
class WorkerStats:
    """Runtime statistics for a worker thread."""
    name: str
    state: WorkerState = WorkerState.IDLE
    items_processed: int = 0
    errors: int = 0
    last_error: str = ""
    queue_size: int = 0


class WorkerThread(threading.Thread):
    """Base class for all pipeline worker threads.

    Implements the producer-consumer pattern: reads from an input queue,
    processes each item, and writes results to an output queue.

    Subclasses override process_item() to define their behavior.

    Features:
      • Graceful shutdown via stop event
      • Configurable queue timeout
      • Error counting and reporting
      • State tracking
    """

    def __init__(
        self,
        name: str,
        input_queue: queue.Queue,
        output_queue: queue.Queue | None = None,
        timeout: float = 2.0,
    ) -> None:
        super().__init__(name=name, daemon=True)
        self._input_queue = input_queue
        self._output_queue = output_queue
        self._stop_event = threading.Event()
        self._timeout = timeout
        self._state = WorkerState.IDLE
        self._stats = WorkerStats(name=name)
        self._callbacks: list[Callable[[Any], None]] = []

    @property
    def state(self) -> WorkerState:
        return self._state

    @property
    def stats(self) -> WorkerStats:
        self._stats.state = self._state
        self._stats.queue_size = self._input_queue.qsize()
        return self._stats

    def add_callback(self, callback: Callable[[Any], None]) -> None:
        """Register a callback invoked after each item is processed.

        Args:
            callback: Function receiving the processing result.
        """
        self._callbacks.append(callback)

    def run(self) -> None:
        """Thread main loop: consume from queue, process, emit results."""
        self._state = WorkerState.RUNNING
        logger.info("Worker [%s] started", self.name)

        while not self._stop_event.is_set():
            try:
                item = self._input_queue.get(timeout=self._timeout)
            except queue.Empty:
                continue

            try:
                result = self.process_item(item)
                self._stats.items_processed += 1

                if result is not None:
                    if self._output_queue:
                        self._output_queue.put(result)

                    for cb in self._callbacks:
                        try:
                            cb(result)
                        except Exception as exc:
                            logger.error(
                                "[%s] Callback error: %s", self.name, exc
                            )

            except Exception as exc:
                self._stats.errors += 1
                self._stats.last_error = str(exc)
                logger.error("[%s] Processing error: %s", self.name, exc)

            finally:
                self._input_queue.task_done()

        self._state = WorkerState.STOPPED
        logger.info("Worker [%s] stopped (processed=%d, errors=%d)",
                     self.name, self._stats.items_processed, self._stats.errors)

    def process_item(self, item: Any) -> Any:
        """Process a single item from the input queue.

        Override in subclasses.

        Args:
            item: The item to process.

        Returns:
            Result to put in output queue (None = no output).
        """
        raise NotImplementedError

    def stop(self) -> None:
        """Signal this worker to stop after current item."""
        self._stop_event.set()
        self._state = WorkerState.STOPPING

    def flush_queue(self) -> None:
        """Discard all pending items in the input queue."""
        while not self._input_queue.empty():
            try:
                self._input_queue.get_nowait()
                self._input_queue.task_done()
            except queue.Empty:
                break


class ThreadManager:
    """Manages all worker threads and inter-thread queues.

    Creates, starts, monitors, and cleanly shuts down the entire
    thread pool. Provides queue access for the pipeline controller.
    """

    def __init__(self) -> None:
        self._config = get_config()
        self._workers: dict[str, WorkerThread] = {}
        self._queues: dict[str, queue.Queue] = {}
        self._lock = threading.Lock()
        self._running = False

        self._create_queues()

    def _create_queues(self) -> None:
        """Initialize all inter-thread communication queues."""
        cfg = self._config.pipeline
        self._queues = {
            "audio_chunks": queue.Queue(maxsize=cfg.max_audio_queue_size),
            "whisper_input": queue.Queue(maxsize=cfg.max_whisper_queue_size),
            "yamnet_input": queue.Queue(maxsize=cfg.max_yamnet_queue_size),
            "whisper_output": queue.Queue(maxsize=cfg.max_subtitle_queue_size),
            "yamnet_output": queue.Queue(maxsize=cfg.max_subtitle_queue_size),
            "subtitle_assembly": queue.Queue(maxsize=cfg.max_subtitle_queue_size),
            "translation_input": queue.Queue(maxsize=cfg.max_subtitle_queue_size),
            "index_input": queue.Queue(maxsize=cfg.max_subtitle_queue_size),
        }
        logger.debug("Created %d inter-thread queues", len(self._queues))

    def get_queue(self, name: str) -> queue.Queue:
        """Get a named queue.

        Args:
            name: Queue identifier.

        Returns:
            The queue.Queue instance.

        Raises:
            KeyError: If queue name not found.
        """
        return self._queues[name]

    def register_worker(self, worker: WorkerThread) -> None:
        """Register a worker thread for lifecycle management.

        Args:
            worker: The WorkerThread to register.
        """
        with self._lock:
            self._workers[worker.name] = worker
            logger.debug("Registered worker: %s", worker.name)

    def start_all(self) -> None:
        """Start all registered worker threads."""
        with self._lock:
            for name, worker in self._workers.items():
                if not worker.is_alive():
                    worker.start()
                    logger.info("Started worker: %s", name)
            self._running = True

    def stop_all(self, timeout: float = 5.0) -> None:
        """Signal all workers to stop and wait for completion.

        Args:
            timeout: Maximum seconds to wait per thread.
        """
        with self._lock:
            self._running = False

            # Signal all workers to stop
            for worker in self._workers.values():
                worker.stop()

            # Wait for each to finish
            for name, worker in self._workers.items():
                if worker.is_alive():
                    worker.join(timeout=timeout)
                    if worker.is_alive():
                        logger.warning("Worker [%s] did not stop in time", name)

            # Flush all queues
            for q_name, q in self._queues.items():
                while not q.empty():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break

            logger.info("All workers stopped")

    def flush_all_queues(self) -> None:
        """Flush all queues (e.g., on seek)."""
        for worker in self._workers.values():
            worker.flush_queue()

        for q in self._queues.values():
            while not q.empty():
                try:
                    q.get_nowait()
                except queue.Empty:
                    break

        logger.debug("All queues flushed")

    def get_all_stats(self) -> dict[str, WorkerStats]:
        """Get statistics for all workers.

        Returns:
            Dict of worker name → WorkerStats.
        """
        return {name: worker.stats for name, worker in self._workers.items()}

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def worker_count(self) -> int:
        return len(self._workers)

    def get_queue_sizes(self) -> dict[str, int]:
        """Get current size of all queues."""
        return {name: q.qsize() for name, q in self._queues.items()}
