"""Translation orchestrator: masking, batching, bounded concurrency, and in-place backfill."""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from bilingual_translator.blocks import Block
from bilingual_translator.engines.base import TranslationEngine
from bilingual_translator.engines.google_v2 import MAX_BATCH_SIZE, GoogleV2Engine
from bilingual_translator.engines.openai_llm import OpenAIEngine
from bilingual_translator.mask import Masker

logger = logging.getLogger("bilingual_translator")


def translate_blocks(
    blocks: list[Block],
    engine: TranslationEngine,
    *,
    source: str | None = None,
    target: str = "zh",
    concurrency: int = 4,
    doc_format: str = "html",
) -> list[Block]:
    """Translate translatable blocks while preserving non-translatable blocks and inline formulas.

    Guarantees structural integrity via:
    1. Structural block isolation (translatable=False are never sent).
    2. Inline placeholder protection (Masker).
    3. Index-based backfilling (strict order preservation).
    """
    # 1. Collect translatable items with their original indices
    translatable_items: list[tuple[int, str, dict[str, str]]] = []

    for idx, block in enumerate(blocks):
        if not block.translatable or not block.text.strip():
            continue

        # Protect sensitive inline formulas, images, code
        if doc_format == "html":
            masked_text, mask_map = Masker.mask_html(block.text)
        else:
            masked_text, mask_map = Masker.mask_markdown(block.text)

        translatable_items.append((idx, masked_text, mask_map))

    total_translatable = len(translatable_items)
    logger.info(
        "Found %d translatable blocks out of %d total blocks.",
        total_translatable,
        len(blocks),
    )

    if total_translatable == 0:
        return blocks

    # 2. Dispatch translation according to engine type
    concurrency = max(1, concurrency)

    if isinstance(engine, GoogleV2Engine):
        _translate_google(
            translatable_items,
            engine,
            blocks,
            source=source,
            target=target,
            concurrency=concurrency,
            format_="html" if doc_format == "html" else "text",
        )
    elif isinstance(engine, OpenAIEngine):
        _translate_openai(
            translatable_items,
            engine,
            blocks,
            target=target,
            concurrency=concurrency,
        )
    else:
        # Generic engine fallback
        _translate_generic(
            translatable_items,
            engine,
            blocks,
            source=source,
            target=target,
            format_="html" if doc_format == "html" else "text",
        )

    return blocks


def _translate_google(
    items: list[tuple[int, str, dict[str, str]]],
    engine: GoogleV2Engine,
    blocks: list[Block],
    *,
    source: str | None,
    target: str,
    concurrency: int,
    format_: str,
) -> None:
    # Divide into batches of <= MAX_BATCH_SIZE (128)
    batches: list[list[tuple[int, str, dict[str, str]]]] = []
    for i in range(0, len(items), MAX_BATCH_SIZE):
        batches.append(items[i : i + MAX_BATCH_SIZE])

    logger.info("Executing %d Google batches with concurrency=%d...", len(batches), concurrency)

    def process_batch(batch: list[tuple[int, str, dict[str, str]]]) -> list[tuple[int, str]]:
        texts = [b[1] for b in batch]
        translated = engine.translate(texts, source=source, target=target, format_=format_)
        results: list[tuple[int, str]] = []
        for (orig_idx, _, mask_map), trans_text in zip(batch, translated, strict=True):
            unmasked = Masker.unmask(trans_text, mask_map)
            results.append((orig_idx, unmasked))
        return results

    if concurrency <= 1 or len(batches) <= 1:
        for batch in batches:
            for orig_idx, text in process_batch(batch):
                blocks[orig_idx].translated = text
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(process_batch, b) for b in batches]
            for future in as_completed(futures):
                for orig_idx, text in future.result():
                    blocks[orig_idx].translated = text


def _translate_openai(
    items: list[tuple[int, str, dict[str, str]]],
    engine: OpenAIEngine,
    blocks: list[Block],
    *,
    target: str,
    concurrency: int,
) -> None:
    logger.info("Translating %d blocks with LLM concurrency=%d...", len(items), concurrency)

    def process_item(item: tuple[int, str, dict[str, str]]) -> tuple[int, str]:
        orig_idx, masked_text, mask_map = item
        translated = engine.translate_single(masked_text, target=target)
        unmasked = Masker.unmask(translated, mask_map)
        return orig_idx, unmasked

    if concurrency <= 1:
        for item in items:
            orig_idx, text = process_item(item)
            blocks[orig_idx].translated = text
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(process_item, item) for item in items]
            for future in as_completed(futures):
                orig_idx, text = future.result()
                blocks[orig_idx].translated = text


def _translate_generic(
    items: list[tuple[int, str, dict[str, str]]],
    engine: Any,
    blocks: list[Block],
    *,
    source: str | None,
    target: str,
    format_: str,
) -> None:
    texts = [item[1] for item in items]
    translated = engine.translate(texts, source=source, target=target, format_=format_)
    for (orig_idx, _, mask_map), trans_text in zip(items, translated, strict=True):
        blocks[orig_idx].translated = Masker.unmask(trans_text, mask_map)
