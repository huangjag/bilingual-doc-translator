"""Renderer for bilingual Markdown output (source block followed by target block)."""

from bilingual_translator.blocks import Block, BlockType


def render_markdown(blocks: list[Block]) -> str:
    """Render a list of Blocks into a bilingual Markdown string.

    - Headings: original heading + translated emphasis line (does not generate a new '#' heading).
    - Paragraphs: original paragraph + blank line + translated paragraph.
    - List items: original list item + indented translated text.
    - Structural blocks (tables, images, math, code): outputted once verbatim.
    """
    output_parts: list[str] = []

    for block in blocks:
        if block.type == BlockType.HEADING:
            marker = block.attrs.get("marker", "#")
            heading_line = f"{marker} {block.text}"
            if block.translated:
                # Use bold/italic line for translation to avoid polluting table of contents
                output_parts.append(f"{heading_line}\n\n**{block.translated}**")
            else:
                output_parts.append(heading_line)

        elif block.type == BlockType.PARAGRAPH:
            if block.translated:
                output_parts.append(f"{block.text}\n\n{block.translated}")
            else:
                output_parts.append(block.text)

        elif block.type == BlockType.LIST_ITEM:
            indent = block.attrs.get("indent", "")
            marker = block.attrs.get("marker", "-")
            item_line = f"{indent}{marker} {block.text}"
            if block.translated:
                output_parts.append(f"{item_line}\n{indent}  *{block.translated}*")
            else:
                output_parts.append(item_line)

        elif block.type in (
            BlockType.TABLE,
            BlockType.IMAGE,
            BlockType.MATH,
            BlockType.CODE,
            BlockType.RAW,
        ):
            output_parts.append(block.text)

        else:
            output_parts.append(block.text)

    return "\n\n".join(output_parts) + "\n"
