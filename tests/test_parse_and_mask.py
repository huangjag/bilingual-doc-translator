"""Unit tests for blocks, parse, and mask modules."""

from pathlib import Path

from bilingual_translator.blocks import BlockType
from bilingual_translator.mask import Masker
from bilingual_translator.parse import parse_html, parse_markdown

EXAMPLE_DIR = Path(__file__).resolve().parent.parent / "example"


def test_mask_and_unmask_markdown() -> None:
    text = (
        "Here is inline math $x^2 + y^2 = z^2$ and display math:\n\n"
        "$$\\int_0^1 f(x) dx$$\n\n"
        "Also an image ![photo](https://example.com/pic.jpg) and code `print(1)`."
    )
    masked, mask_map = Masker.mask_markdown(text)
    assert "$x^2 + y^2 = z^2$" not in masked
    assert "https://example.com/pic.jpg" not in masked
    assert "print(1)" not in masked
    assert "⟦M0⟧" in masked

    unmasked = Masker.unmask(masked, mask_map)
    assert unmasked == text


def test_mask_and_unmask_html() -> None:
    text = (
        '<p>Equation: <math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math> '
        'and <code>foo_bar()</code> and <img src="data:image/png;base64,abc" /></p>'
    )
    masked, mask_map = Masker.mask_html(text)
    assert "<math" not in masked
    assert "foo_bar()" not in masked
    assert "data:image/png" not in masked
    assert "⟦M0⟧" in masked

    unmasked = Masker.unmask(masked, mask_map)
    assert unmasked == text


def test_parse_example_markdown() -> None:
    md_files = list(EXAMPLE_DIR.glob("*.md"))
    assert len(md_files) > 0
    md_text = md_files[0].read_text(encoding="utf-8")

    blocks = parse_markdown(md_text)
    assert len(blocks) > 50

    headings = [b for b in blocks if b.type == BlockType.HEADING]
    paragraphs = [b for b in blocks if b.type == BlockType.PARAGRAPH]
    images = [b for b in blocks if b.type == BlockType.IMAGE]

    assert len(headings) >= 10
    assert len(paragraphs) >= 50
    assert len(images) >= 1

    # Translatable flag
    for h in headings:
        assert h.translatable is True
    for img in images:
        assert img.translatable is False


def test_parse_example_html() -> None:
    html_files = list(EXAMPLE_DIR.glob("*.html"))
    assert len(html_files) >= 2

    for html_file in html_files:
        html_text = html_file.read_text(encoding="utf-8")
        blocks, metadata = parse_html(html_text)
        assert len(blocks) > 20
        assert "head_html" in metadata

        # Check that structural blocks are marked non-translatable
        for b in blocks:
            if b.type in (BlockType.TABLE, BlockType.IMAGE, BlockType.CODE, BlockType.RAW):
                assert b.translatable is False
