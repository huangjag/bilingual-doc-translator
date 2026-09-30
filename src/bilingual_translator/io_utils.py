"""I/O and logging utilities for bilingual-translator."""

import json
import logging
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger("bilingual_translator")


def setup_logging(verbose: bool = False, quiet: bool = False) -> None:
    """Configure stderr logging based on verbosity flags."""
    level = logging.INFO
    if quiet:
        level = logging.ERROR
    elif verbose:
        level = logging.DEBUG

    handler = logging.StreamHandler(sys.stderr)
    formatter = logging.Formatter(
        fmt="[%(levelname)s] %(message)s",
    )
    handler.setFormatter(formatter)

    logger.setLevel(level)
    logger.handlers.clear()
    logger.addHandler(handler)


def mask_secret(secret: str | None, prefix_len: int = 4, suffix_len: int = 4) -> str:
    """Mask a secret key for safe logging, e.g. 'AIzaSy...ABCD' -> 'AIza...****'."""
    if not secret:
        return ""
    if len(secret) <= prefix_len + suffix_len:
        return "****"
    return f"{secret[:prefix_len]}...{secret[-suffix_len:]}"


def resolve_output_path(
    input_path: str | Path,
    output_arg: str | Path | None = None,
    output_ext: str = ".md",
) -> Path:
    """Resolve destination file path given an input path and optional output argument."""
    inp = Path(input_path).resolve()
    if output_arg is None:
        return inp.with_name(f"{inp.stem}_bilingual{output_ext}")

    out = Path(output_arg)
    if out.is_dir() or str(output_arg).endswith(("/", "\\")):
        out.mkdir(parents=True, exist_ok=True)
        return out / f"{inp.stem}_bilingual{output_ext}"

    out.parent.mkdir(parents=True, exist_ok=True)
    return out.resolve()


def print_result(result: dict[str, Any], as_json: bool = False) -> None:
    """Output final result to stdout (plain text or JSON)."""
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Output saved to: {result.get('output_path', '')}")
        if result.get("pdf_path"):
            print(f"PDF saved to:    {result['pdf_path']}")
        translated = result.get("translated_blocks", 0)
        total = result.get("total_blocks", 0)
        print(f"Translated {translated} of {total} blocks.")
