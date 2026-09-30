"""End-to-end tests for the translation pipeline and CLI."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from bilingual_translator.api import run
from bilingual_translator.cli import main

EXAMPLE_DIR = Path(__file__).resolve().parent.parent / "example"


def test_cli_missing_required_args(capsys: pytest.CaptureFixture) -> None:
    # Missing both input and target triggers argparse SystemExit(2)
    with pytest.raises(SystemExit) as exc_info:
        main([])
    assert exc_info.value.code == 2


def test_cli_mutually_exclusive_engines(capsys: pytest.CaptureFixture) -> None:
    code = main(["-i", "dummy.md", "-t", "zh", "-google", "-openai"])
    assert code == 2
    err = capsys.readouterr().err
    assert "Cannot specify both -google and -openai" in err


def test_pipeline_markdown_offline(tmp_path: Path) -> None:
    # Create a small markdown document with headings, paragraphs, math, and code
    src_md = tmp_path / "sample.md"
    src_md.write_text(
        "# Title One\n\n"
        "This is paragraph one with $a^2 + b^2 = c^2$.\n\n"
        "- First bullet item\n\n"
        "```python\nprint('hello')\n```\n",
        encoding="utf-8",
    )

    out_file = tmp_path / "sample_bilingual.md"

    # Mock translation engine translate method
    mock_engine = MagicMock()
    mock_engine.detected_source_lang = "en"
    mock_engine.translate.side_effect = lambda texts, **kw: [f"译文: {t}" for t in texts]

    with patch("bilingual_translator.api.get_engine", return_value=mock_engine):
        result = run(
            {
                "input": str(src_md),
                "output": str(out_file),
                "target": "zh",
                "engine": "google",
                "mineru_mode": "auto",
            }
        )

    assert result["success"] is True
    assert result["total_blocks"] == 4  # heading, paragraph, list_item, code
    assert result["translated_blocks"] == 3  # heading, para, list_item (code excluded)

    out_content = out_file.read_text(encoding="utf-8")
    assert "# Title One" in out_content
    assert "**译文: Title One**" in out_content
    assert "译文: This is paragraph one with $a^2 + b^2 = c^2$." in out_content
    assert "print('hello')" in out_content


def test_pipeline_html_offline(tmp_path: Path) -> None:
    src_html = tmp_path / "sample.html"
    src_html.write_text(
        "<!DOCTYPE html><html><head><title>Test</title></head><body>"
        "<h1 id='h1'>Introduction</h1>"
        "<p>This is a paragraph with <b>bold</b> and "
        "<math xmlns='http://www.w3.org/1998/Math/MathML'><mi>x</mi></math>.</p>"
        "<table><tr><td>Table Data</td></tr></table>"
        "</body></html>",
        encoding="utf-8",
    )

    out_file = tmp_path / "sample_bilingual.html"

    mock_engine = MagicMock()
    mock_engine.detected_source_lang = "en"
    mock_engine.translate.side_effect = lambda texts, **kw: [f"译文: {t}" for t in texts]

    with patch("bilingual_translator.api.get_engine", return_value=mock_engine):
        result = run(
            {
                "input": str(src_html),
                "output": str(out_file),
                "target": "zh",
                "engine": "google",
            }
        )

    assert result["success"] is True
    assert result["translated_blocks"] == 2  # h1, p (table is not translated)

    out_content = out_file.read_text(encoding="utf-8")
    assert "<h1" in out_content
    assert "译文: Introduction" in out_content
    assert "class=\"tgt\">译文: This is a paragraph" in out_content
    assert "<math" in out_content
    assert "<table><tr><td>Table Data</td></tr></table>" in out_content


def test_cli_json_output(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    src_md = tmp_path / "cli_test.md"
    src_md.write_text("# Hello World\n\nSome text.", encoding="utf-8")

    mock_engine = MagicMock()
    mock_engine.detected_source_lang = "en"
    mock_engine.translate.side_effect = lambda texts, **kw: ["你好世界", "一些文字"]

    with patch("bilingual_translator.api.get_engine", return_value=mock_engine):
        code = main(["-i", str(src_md), "-t", "zh", "--json"])
        assert code == 0

    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["success"] is True
    assert data["target_lang"] == "zh"
    assert data["translated_blocks"] == 2
