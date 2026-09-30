"""Base class interface for translation engines."""

from abc import ABC, abstractmethod


class TranslationEngine(ABC):
    """Abstract interface that all translation engines must implement."""

    name: str = "base"
    detected_source_lang: str | None = None

    @abstractmethod
    def translate(
        self,
        texts: list[str],
        *,
        source: str | None = None,
        target: str = "zh",
        format_: str = "html",
    ) -> list[str]:
        """Translate a batch of text strings from source language to target language.

        Args:
            texts: List of text strings to translate.
            source: ISO-639 source language code, or None for auto-detect.
            target: ISO-639 target language code.
            format_: "html" or "text".

        Returns:
            List of translated text strings corresponding 1:1 with texts.
        """
        raise NotImplementedError
