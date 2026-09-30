"""OpenAI-compatible LLM translation engine."""

import logging
import os
import time
from typing import Any

from openai import APIError, OpenAI, RateLimitError

from bilingual_translator.engines.base import TranslationEngine
from bilingual_translator.io_utils import mask_secret
from bilingual_translator.prompts import DEFAULT_TRANSLATION_PROMPT

logger = logging.getLogger("bilingual_translator")

MAX_RETRIES = 4
BASE_BACKOFF_SECONDS = 1.0


class OpenAIEngine(TranslationEngine):
    """Translation engine using any OpenAI-compatible API."""

    name = "openai"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        prompt_template: str = DEFAULT_TRANSLATION_PROMPT,
    ) -> None:
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.base_url = base_url or os.environ.get("OPENAI_BASE_URL")
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.prompt_template = prompt_template

        if not self.api_key:
            raise ValueError(
                "OpenAI API key missing. Provide --llm-api-key or set OPENAI_API_KEY."
            )

        logger.info(
            "Using OpenAI-compatible LLM engine (model: %s, base_url: %s, key: %s)",
            self.model,
            self.base_url or "default",
            mask_secret(self.api_key),
        )
        self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)

    @classmethod
    def from_args(cls, args: Any) -> "OpenAIEngine":
        return cls(
            api_key=getattr(args, "llm_api_key", None),
            base_url=getattr(args, "llm_base_url", None),
            model=getattr(args, "llm_model", None),
        )

    def translate_single(self, text: str, *, target: str) -> str:
        """Translate a single text snippet via chat completion."""
        prompt = self.prompt_template.format(target_lang=target, source_text=text)

        for attempt in range(MAX_RETRIES):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.3,
                )
                res = response.choices[0].message.content or ""
                return res.strip()
            except (RateLimitError, APIError) as e:
                if attempt == MAX_RETRIES - 1:
                    logger.error("OpenAI LLM request failed after %d attempts: %s", MAX_RETRIES, e)
                    raise
                backoff = BASE_BACKOFF_SECONDS * (2**attempt)
                logger.warning("LLM API error (%s). Retrying in %.1fs...", e, backoff)
                time.sleep(backoff)

        raise RuntimeError("OpenAI LLM request failed: maximum retries exceeded.")

    def translate(
        self,
        texts: list[str],
        *,
        source: str | None = None,
        target: str = "zh",
        format_: str = "html",
    ) -> list[str]:
        # For batch calls directly to translate():
        return [self.translate_single(t, target=target) for t in texts]


from bilingual_translator.engines import register_engine  # noqa: E402

register_engine("openai")(OpenAIEngine)
