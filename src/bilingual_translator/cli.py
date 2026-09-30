"""CLI argument parser and entry point for bilingual-translator."""

import argparse
import sys
from collections.abc import Sequence

from bilingual_translator.api import run
from bilingual_translator.io_utils import print_result


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line interface parser."""
    parser = argparse.ArgumentParser(
        prog="bilingual-translator",
        description="Convert documents into bilingual versions preserving original layout.",
    )

    # Core parameters
    parser.add_argument(
        "-i",
        "--input",
        required=True,
        help="Path to source document (pdf, docx, pptx, md, html, or image).",
    )
    parser.add_argument(
        "-t",
        "--target",
        required=True,
        help="Target language code (e.g. 'zh', 'en', 'es').",
    )
    parser.add_argument(
        "-s",
        "--source",
        default=None,
        help="Source language code (optional; auto-detects if omitted).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Destination path or directory for bilingual output.",
    )

    # Translation engine selection
    parser.add_argument(
        "--engine",
        choices=["google", "openai"],
        default=None,
        help="Translation engine to use (default: google).",
    )
    parser.add_argument(
        "-google",
        "--google",
        action="store_true",
        help="Use Google Cloud Translation v2 (default).",
    )
    parser.add_argument(
        "-openai",
        "--openai",
        action="store_true",
        help="Use OpenAI-compatible LLM translation.",
    )

    # Engine credentials and options
    parser.add_argument(
        "--google-api-key",
        default=None,
        help="Google Translate API key (or set GOOGLE_API_KEY env).",
    )
    parser.add_argument(
        "--llm-base-url",
        default=None,
        help="OpenAI-compatible LLM endpoint URL (or set OPENAI_BASE_URL env).",
    )
    parser.add_argument(
        "--llm-model",
        default=None,
        help="LLM model name (e.g. 'gpt-4o-mini', or set OPENAI_MODEL env).",
    )
    parser.add_argument(
        "--llm-api-key",
        default=None,
        help="LLM API key (or set OPENAI_API_KEY env).",
    )

    # Export options
    parser.add_argument(
        "-pdf",
        "--pdf",
        action="store_true",
        help="Additionally generate an A4 PDF output.",
    )

    # MinerU extraction options
    parser.add_argument(
        "--mineru-mode",
        choices=["auto", "flash", "extract"],
        default="auto",
        help="MinerU extraction mode: auto, flash (lightweight), or extract (precision).",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="MinerU token (or set MINERU_TOKEN env / ~/.mineru/config.yaml).",
    )
    parser.add_argument(
        "--model",
        choices=["pipeline", "vlm"],
        default="pipeline",
        help="MinerU extract model version (pipeline or vlm; default: pipeline).",
    )
    parser.add_argument(
        "--lang",
        default="ch",
        help="MinerU document language (default: 'ch').",
    )
    parser.add_argument(
        "--pages",
        default=None,
        help="MinerU page range filter (e.g. '1-10').",
    )

    # Concurrency and logging
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Translation concurrency limit (default: 4).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose debug logging to stderr.",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Quiet mode; suppress progress logs to stderr.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output result metadata as JSON to stdout.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Main CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)

    # Resolve mutually exclusive engine flags
    google_flag = args.google
    openai_flag = args.openai

    if google_flag and openai_flag:
        sys.stderr.write("Error: Cannot specify both -google and -openai simultaneously.\n")
        return 2

    if openai_flag:
        args.engine = "openai"
    elif google_flag or args.engine is None:
        args.engine = "google"

    try:
        result = run(args)
        print_result(result, as_json=args.json)
        return 0
    except Exception as exc:
        if args.verbose:
            import traceback

            traceback.print_exc(file=sys.stderr)
        else:
            sys.stderr.write(f"Error: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
