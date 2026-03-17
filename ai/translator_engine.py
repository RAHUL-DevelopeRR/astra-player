"""
Astra Player - Translation Engine

Offline multi-language translation using Argos Translate.
Translates transcript segments between supported language pairs.

Supported flows:
  • English ↔ Tamil
  • English ↔ Japanese
  • Auto-detect source → English
  • English → any installed Argos pair

Design:
  • Lazy package installation
  • Thread-safe translation
  • Batch translation support
  • Language pair caching
  • Graceful fallback when packages unavailable
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

from astra_player.ai.whisper_engine import TranscriptSegment
from astra_player.utils.config import get_config, TranslationConfig
from astra_player.utils.logger import get_logger, PerfTimer

logger = get_logger("ai.translator")


# ─── Language code mapping ───────────────────────────────────────────────────

LANG_MAP = {
    "en": "English",
    "ta": "Tamil",
    "ja": "Japanese",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "zh": "Chinese",
    "ko": "Korean",
    "hi": "Hindi",
    "ar": "Arabic",
    "pt": "Portuguese",
    "ru": "Russian",
}


@dataclass
class TranslationResult:
    """Result of translating a transcript segment.

    Attributes:
        original_text: Source text.
        translated_text: Translated text.
        source_lang: Source language code.
        target_lang: Target language code.
        start_sec: Segment start time.
        end_sec: Segment end time.
        chunk_id: Source chunk identifier.
    """
    original_text: str
    translated_text: str
    source_lang: str
    target_lang: str
    start_sec: float
    end_sec: float
    chunk_id: int = -1


class TranslatorEngine:
    """Offline translation engine using Argos Translate.

    Manages language package installation and provides thread-safe
    translation of transcript segments.
    """

    def __init__(self, config: TranslationConfig | None = None) -> None:
        self._config = config or get_config().translation
        self._lock = threading.Lock()
        self._available = True
        self._installed_pairs: dict[tuple[str, str], Any] = {}
        self._initialized = False

        # Check Argos availability
        try:
            import argostranslate.package  # noqa: F401
            import argostranslate.translate  # noqa: F401
        except ImportError:
            logger.warning(
                "argostranslate not installed. Translation disabled. "
                "Install: pip install argostranslate"
            )
            self._available = False

    @property
    def is_available(self) -> bool:
        return self._available and self._config.enabled

    def initialize(self) -> bool:
        """Initialize the translation engine and discover installed packages.

        Downloads and installs required language packages if not present.

        Returns:
            True if at least one translation pair is available.
        """
        if not self._available:
            return False

        if self._initialized:
            return True

        with self._lock:
            if self._initialized:
                return True

            try:
                import argostranslate.package as pkg
                import argostranslate.translate as translate

                with PerfTimer("argos_init"):
                    # Update package index
                    try:
                        pkg.update_package_index()
                    except Exception:
                        logger.debug("Could not update Argos package index (offline mode)")

                    # Discover installed packages
                    installed = translate.get_installed_languages()
                    lang_codes = {lang.code: lang for lang in installed}

                    logger.info(
                        "Argos languages installed: %s",
                        list(lang_codes.keys()),
                    )

                    # Cache translation objects for configured pairs
                    source_code = self._config.source_lang
                    for target_code in self._config.target_langs:
                        pair_key = (source_code, target_code)

                        if source_code in lang_codes and target_code in lang_codes:
                            src_lang = lang_codes[source_code]
                            tgt_lang = lang_codes[target_code]
                            translator = src_lang.get_translation(tgt_lang)

                            if translator:
                                self._installed_pairs[pair_key] = translator
                                logger.info("Translation pair ready: %s → %s", source_code, target_code)
                            else:
                                logger.warning(
                                    "No translation model for %s → %s. "
                                    "Install: argospm install translate-%s_%s",
                                    source_code, target_code, source_code, target_code,
                                )
                        else:
                            logger.warning(
                                "Language not installed: %s or %s",
                                source_code, target_code,
                            )

                    # Also check reverse pairs (for non-English source)
                    for target_code in self._config.target_langs:
                        reverse_key = (target_code, "en")
                        if target_code in lang_codes and "en" in lang_codes:
                            src_lang = lang_codes[target_code]
                            tgt_lang = lang_codes["en"]
                            translator = src_lang.get_translation(tgt_lang)
                            if translator:
                                self._installed_pairs[reverse_key] = translator

                self._initialized = True
                return len(self._installed_pairs) > 0

            except Exception as exc:
                logger.error("Argos initialization failed: %s", exc)
                return False

    def translate_text(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
    ) -> str:
        """Translate a single text string.

        Args:
            text: Source text.
            source_lang: Source language code (e.g., "en").
            target_lang: Target language code (e.g., "ta").

        Returns:
            Translated text, or original text if translation unavailable.
        """
        if not self.is_available or not text.strip():
            return text

        if not self._initialized:
            self.initialize()

        pair_key = (source_lang, target_lang)

        with self._lock:
            translator = self._installed_pairs.get(pair_key)

        if translator is None:
            logger.debug("No translator for %s → %s", source_lang, target_lang)
            return text

        try:
            with PerfTimer(f"translate [{source_lang}→{target_lang}]"):
                result = translator.translate(text)
            return result
        except Exception as exc:
            logger.error("Translation failed: %s", exc)
            return text

    def translate_segment(
        self,
        segment: TranscriptSegment,
        target_lang: str,
    ) -> TranslationResult:
        """Translate a transcript segment.

        Args:
            segment: Source transcript segment.
            target_lang: Target language code.

        Returns:
            TranslationResult with original and translated text.
        """
        translated = self.translate_text(
            segment.text,
            segment.language,
            target_lang,
        )

        return TranslationResult(
            original_text=segment.text,
            translated_text=translated,
            source_lang=segment.language,
            target_lang=target_lang,
            start_sec=segment.start_sec,
            end_sec=segment.end_sec,
            chunk_id=segment.chunk_id,
        )

    def translate_segments(
        self,
        segments: list[TranscriptSegment],
        target_lang: str,
    ) -> list[TranslationResult]:
        """Translate a batch of transcript segments.

        Args:
            segments: List of transcript segments.
            target_lang: Target language code.

        Returns:
            List of TranslationResult objects.
        """
        results: list[TranslationResult] = []
        for seg in segments:
            result = self.translate_segment(seg, target_lang)
            results.append(result)
        return results

    def translate_all_targets(
        self,
        segment: TranscriptSegment,
    ) -> dict[str, str]:
        """Translate a segment into all configured target languages.

        Args:
            segment: Source transcript segment.

        Returns:
            Dict mapping language code → translated text.
        """
        translations: dict[str, str] = {}
        for target_lang in self._config.target_langs:
            translated = self.translate_text(
                segment.text,
                segment.language,
                target_lang,
            )
            if translated != segment.text:
                translations[target_lang] = translated
        return translations

    def get_available_pairs(self) -> list[tuple[str, str]]:
        """Get all available translation pairs.

        Returns:
            List of (source_code, target_code) tuples.
        """
        if not self._initialized:
            self.initialize()
        return list(self._installed_pairs.keys())

    def install_package(self, source_lang: str, target_lang: str) -> bool:
        """Install a language package from the Argos index.

        Args:
            source_lang: Source language code.
            target_lang: Target language code.

        Returns:
            True if installation succeeded.
        """
        if not self._available:
            return False

        try:
            import argostranslate.package as pkg

            pkg.update_package_index()
            available = pkg.get_available_packages()

            target_pkg = next(
                (p for p in available
                 if p.from_code == source_lang and p.to_code == target_lang),
                None,
            )

            if target_pkg:
                with PerfTimer(f"install_pkg [{source_lang}→{target_lang}]"):
                    pkg.install_from_path(target_pkg.download())
                logger.info("Installed: %s → %s", source_lang, target_lang)

                # Reinitialize to pick up new package
                self._initialized = False
                self.initialize()
                return True
            else:
                logger.warning("Package not found: %s → %s", source_lang, target_lang)
                return False

        except Exception as exc:
            logger.error("Package installation failed: %s", exc)
            return False

    def unload(self) -> None:
        """Clear cached translators."""
        with self._lock:
            self._installed_pairs.clear()
            self._initialized = False
            logger.info("Translator engine unloaded")
