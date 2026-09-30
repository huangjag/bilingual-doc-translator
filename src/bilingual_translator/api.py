"""Core pipeline API: orchestrates extraction, parsing, translation, rendering, and export."""

import argparse
import logging
from pathlib import Path
from typing import Any

from bilingual_translator.engines import get_engine
from bilingual_translator.extract import extract_document
from bilingual_translator.io_utils import resolve_output_path, setup_logging
from bilingual_translator.parse import parse_html, parse_markdown
from bilingual_translator.pdf import html_to_pdf, markdown_to_pdf
from bilingual_translator.render_html import render_html
from bilingual_translator.render_md import render_markdown
from bilingual_translator.translate import translate_blocks

logger = logging.getLogger("bilingual_translator")


def run(args: argparse.Namespace | dict[str, Any]) -> dict[str, Any]:
    """Execute the complete bilingual translation pipeline.

    Can be invoked directly via import or by the CLI.
    """
    if isinstance(args, dict):
        args = argparse.Namespace(**args)

    setup_logging(
        verbose=getattr(args, "verbose", False),
        quiet=getattr(args, "quiet", False),
    )

    input_file = Path(args.input).resolve()
    logger.info("Starting bilingual translation pipeline for: %s", input_file)

    # 1. Extraction (or pass-through for markdown/html)
    working_file, doc_format = extract_document(
        input_file,
        mode=getattr(args, "mineru_mode", "auto"),
        token=getattr(args, "token", None),
        model=getattr(args, "model", "pipeline"),
        lang=getattr(args, "lang", "ch"),
        pages=getattr(args, "pages", None),
    )
    logger.info("Document ready for parsing (%s format): %s", doc_format, working_file)

    # 2. Parsing into blocks
    content_text = working_file.read_text(encoding="utf-8")
    if doc_format == "html":
        blocks, metadata = parse_html(content_text)
    else:
        blocks = parse_markdown(content_text)
        metadata = None

    logger.info("Parsed %d blocks from document.", len(blocks))

    # 3. Translation Engine
    engine_name = getattr(args, "engine", "google")
    engine = get_engine(engine_name, args)

    # 4. Translation
    concurrency = getattr(args, "concurrency", 4)
    target_lang = getattr(args, "target", "zh")
    source_lang = getattr(args, "source", None)

    translated_blocks = translate_blocks(
        blocks,
        engine,
        source=source_lang,
        target=target_lang,
        concurrency=concurrency,
        doc_format=doc_format,
    )

    # 5. Rendering
    ext = ".html" if doc_format == "html" else ".md"
    if doc_format == "html":
        rendered_content = render_html(translated_blocks, metadata)
    else:
        rendered_content = render_markdown(translated_blocks)

    output_path = resolve_output_path(
        input_file,
        output_arg=getattr(args, "output", None),
        output_ext=ext,
    )
    output_path.write_text(rendered_content, encoding="utf-8")
    logger.info("Rendered bilingual document saved to: %s", output_path)

    # 6. Optional PDF Export
    pdf_path: Path | None = None
    if getattr(args, "pdf", False):
        pdf_path = output_path.with_suffix(".pdf")
        if doc_format == "html":
            html_to_pdf(rendered_content, pdf_path)
        else:
            markdown_to_pdf(rendered_content, pdf_path)

    translated_count = sum(1 for b in translated_blocks if b.translated is not None)

    result = {
        "success": True,
        "input_path": str(input_file),
        "output_path": str(output_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "format": doc_format,
        "engine": engine_name,
        "source_lang": source_lang,
        "detected_source_lang": engine.detected_source_lang,
        "target_lang": target_lang,
        "total_blocks": len(translated_blocks),
        "translated_blocks": translated_count,
    }
    return result
