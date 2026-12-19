"""One restartable worker. Never wait indefinitely for native inference."""

from multiprocessing import get_context
from threading import Lock, Thread

from astra_player.pipeline.captions import CaptionAnalyzer
from astra_player.utils.logger import setup_logging, get_logger

log = get_logger("inference")


def _serve(config, pipe):
    setup_logging(console=False, filename="inference.log")
    analyzer = CaptionAnalyzer(config)
    try:
        while True:
            try:
                media, index = pipe.recv()
            except (EOFError, OSError):
                return
            try:
                result = analyzer.analyze(media, index)
            except Exception as exc:
                log.exception("Caption processing failed")
                reply = (False, str(exc))
            else:
                reply = (True, result)
            try:
                pipe.send(reply)
            except OSError:
                # The player closed or cancelled while inference was running.
                return
    finally:
        pipe.close()
        analyzer.close()


class LocalInference:
    """Called serially by the pipeline's single background thread."""

    def __init__(self, config, timeout=60):
        self.config = config
        self.timeout = timeout
        self._lock = Lock()
        self._worker = None
        self._closed = False

    def _start(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Caption engine closed")
            if self._worker is None:
                ctx = get_context("spawn")
                parent, child = ctx.Pipe()
                process = ctx.Process(
                    target=_serve, args=(self.config, child), daemon=True
                )
                process.start()
                child.close()
                self._worker = process, parent
            return self._worker

    def _stop(self, closing=False):
        with self._lock:
            self._closed |= closing
            worker, self._worker = self._worker, None
        if worker:
            process, pipe = worker
            pipe.close()

            def reap():
                process.join(timeout=1)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=1)

            if closing:
                Thread(target=reap, daemon=False).start()
            else:
                reap()

    def analyze(self, media, index):
        process, pipe = self._start()
        try:
            pipe.send((media, index))
            if not pipe.poll(self.timeout):
                raise TimeoutError("Caption worker timed out. Toggle CC to restart.")
            ok, result = pipe.recv()
        except TimeoutError:
            self._stop()
            raise
        except (EOFError, OSError) as exc:
            code = process.exitcode
            self._stop()
            raise RuntimeError(
                f"Caption worker stopped ({code}). Toggle CC to restart."
            ) from exc
        if not ok:
            self._stop()
            raise RuntimeError(result)
        return result

    def close(self):
        self._stop(closing=True)
