"""Persistent isolated inference process, started only on a cache miss."""

from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from astra_player.pipeline.captions import CaptionAnalyzer
from astra_player.utils.logger import setup_logging

_analyzer = None


def _initialize(config):
    global _analyzer
    setup_logging(console=False, filename="inference.log")
    _analyzer = CaptionAnalyzer(config)


def _run(media, index):
    return _analyzer.analyze(media, index)


class LocalInference:
    """Keep library imports, the GIL and model state outside the Qt process."""

    def __init__(self, config):
        self.pool = ProcessPoolExecutor(
            max_workers=1,
            mp_context=get_context("spawn"),
            initializer=_initialize,
            initargs=(config,),
        )

    def analyze(self, media, index):
        return self.pool.submit(_run, media, index).result()

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
