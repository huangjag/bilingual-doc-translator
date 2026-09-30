"""Unit tests for render_md and render_html."""

from bilingual_translator.blocks import Block, BlockType
from bilingual_translator.render_html import render_html
from bilingual_translator.render_md import render_markdown


def test_render_markdown_bilingual() -> None:
    blocks = [
        Block(
            type=BlockType.HEADING,
            text="Introduction",
            attrs={"marker": "#"},
            translatable=True,
            translated="引言",
        ),
        Block(
            type=BlockType.PARAGRAPH,
            text="This is an introduction paragraph.",
            translatable=True,
            translated="这是一个引言段落。",
        ),
        Block(
            type=BlockType.LIST_ITEM,
            text="First item",
            attrs={"indent": "", "marker": "-"},
            translatable=True,
            translated="第一项",
        ),
        Block(
            type=BlockType.TABLE,
            text="| Col1 | Col2 |\n| --- | --- |\n| A | B |",
            translatable=False,
        ),
    ]

    out = render_markdown(blocks)
    assert "# Introduction" in out
    assert "**引言**" in out
    assert "This is an introduction paragraph.\n\n这是一个引言段落。" in out
    assert "- First item\n  *第一项*" in out
    assert "| Col1 | Col2 |" in out


def test_render_html_bilingual() -> None:
    blocks = [
        Block(
            type=BlockType.HEADING,
            text="Overview",
            attrs={"tag": "h1", "level": 1, "attrs": {"id": "sec-1"}},
            translatable=True,
            translated="概述",
        ),
        Block(
            type=BlockType.PARAGRAPH,
            text="Hello world with <b>bold</b> text.",
            attrs={"attrs": {"class": ["lead"]}},
            translatable=True,
            translated="你好世界，带有 <b>粗体</b> 文本。",
        ),
        Block(
            type=BlockType.LIST_ITEM,
            text="Point one",
            attrs={"list_id": "L1", "parent_tag": "ul", "parent_attrs": {}, "item_attrs": {}},
            translatable=True,
            translated="第一点",
        ),
        Block(
            type=BlockType.TABLE,
            text="<table><tr><td>Data</td></tr></table>",
            translatable=False,
        ),
    ]

    meta = {"head_html": "<head><title>Test</title></head>"}
    html_out = render_html(blocks, meta)
    assert "<h1" in html_out
    assert 'class="tgt tgt-heading">概述</div>' in html_out
    assert '<p class="tgt">你好世界，带有 <b>粗体</b> 文本。</p>' in html_out
    assert '<div class="src">Point one</div>' in html_out
    assert '<div class="tgt tgt-li">第一点</div>' in html_out
    assert "<table><tr><td>Data</td></tr></table>" in html_out
    assert ".tgt {" in html_out
