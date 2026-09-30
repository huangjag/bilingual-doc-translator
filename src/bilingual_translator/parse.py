"""Parser converting HTML and Markdown documents into Block streams."""

import re
import uuid
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

from bilingual_translator.blocks import Block, BlockType


def parse_html(html_content: str) -> tuple[list[Block], dict[str, Any]]:
    """Parse HTML content into a list of Blocks and document metadata (head, styles, etc.)."""
    soup = BeautifulSoup(html_content, "html.parser")

    # Extract head, style, title, html/body attributes
    metadata: dict[str, Any] = {
        "html_attrs": soup.html.attrs if soup.html else {},
        "head_html": str(soup.head) if soup.head else "",
        "body_attrs": soup.body.attrs if soup.body else {},
    }

    body = soup.body
    if not body:
        # Fallback if no body tag exists
        return [Block(type=BlockType.RAW, text=html_content, translatable=False)], metadata

    blocks: list[Block] = []

    for child in body.children:
        if isinstance(child, NavigableString):
            text = str(child)
            if text.strip():
                blocks.append(Block(type=BlockType.RAW, text=text, translatable=False))
            continue

        if not isinstance(child, Tag):
            continue

        tag_name = child.name.lower()

        # Headings: h1..h6
        if re.match(r"^h[1-6]$", tag_name):
            inner_html = child.decode_contents().strip()
            level = int(tag_name[1])
            blocks.append(
                Block(
                    type=BlockType.HEADING,
                    text=inner_html,
                    attrs={"tag": tag_name, "attrs": child.attrs, "level": level},
                    translatable=bool(inner_html),
                )
            )

        # Lists: ul, ol
        elif tag_name in ("ul", "ol"):
            list_id = str(uuid.uuid4())
            for li in child.find_all("li", recursive=False):
                inner_html = li.decode_contents().strip()
                blocks.append(
                    Block(
                        type=BlockType.LIST_ITEM,
                        text=inner_html,
                        attrs={
                            "list_id": list_id,
                            "parent_tag": tag_name,
                            "parent_attrs": child.attrs,
                            "item_attrs": li.attrs,
                        },
                        translatable=bool(inner_html),
                    )
                )

        # Tables: preserve completely
        elif tag_name == "table":
            blocks.append(
                Block(
                    type=BlockType.TABLE,
                    text=str(child),
                    attrs={"attrs": child.attrs},
                    translatable=False,
                )
            )

        # Code blocks: pre / code
        elif tag_name in ("pre", "code"):
            blocks.append(
                Block(
                    type=BlockType.CODE,
                    text=str(child),
                    attrs={"attrs": child.attrs},
                    translatable=False,
                )
            )

        # Standalone images
        elif tag_name == "img":
            blocks.append(
                Block(
                    type=BlockType.IMAGE,
                    text=str(child),
                    attrs={"attrs": child.attrs},
                    translatable=False,
                )
            )

        # Paragraphs: p
        elif tag_name == "p":
            # Check if paragraph only wraps an image
            imgs = child.find_all("img")
            text_without_img = re.sub(r"<img\b[^>]*>", "", child.decode_contents()).strip()
            if imgs and not text_without_img:
                blocks.append(
                    Block(
                        type=BlockType.IMAGE,
                        text=str(child),
                        attrs={"attrs": child.attrs},
                        translatable=False,
                    )
                )
                continue

            # Check if paragraph only wraps a standalone MathML formula
            math_tags = child.find_all("math")
            text_without_math = re.sub(r"<math[\s\S]*?</math>", "", child.decode_contents()).strip()
            if math_tags and not text_without_math:
                blocks.append(
                    Block(
                        type=BlockType.MATH,
                        text=str(child),
                        attrs={"attrs": child.attrs},
                        translatable=False,
                    )
                )
                continue

            inner_html = child.decode_contents().strip()
            if not inner_html:
                blocks.append(
                    Block(
                        type=BlockType.RAW,
                        text=str(child),
                        translatable=False,
                    )
                )
            else:
                blocks.append(
                    Block(
                        type=BlockType.PARAGRAPH,
                        text=inner_html,
                        attrs={"attrs": child.attrs},
                        translatable=True,
                    )
                )

        # Other elements (div, section, hr, etc.)
        else:
            # If it's a structural wrapper containing paragraphs or headings, or an unhandled tag
            inner_text = child.get_text(strip=True)
            if inner_text and tag_name in ("div", "section", "article"):
                # If it contains child block elements, we could recurse or treat each child
                # For MinerU HTML output, top-level body elements are mostly h*, p, table, ul, ol
                blocks.append(
                    Block(
                        type=BlockType.PARAGRAPH,
                        text=child.decode_contents().strip(),
                        attrs={"attrs": child.attrs, "tag": tag_name},
                        translatable=True,
                    )
                )
            else:
                blocks.append(
                    Block(
                        type=BlockType.RAW,
                        text=str(child),
                        attrs={"attrs": child.attrs, "tag": tag_name},
                        translatable=False,
                    )
                )

    return blocks, metadata


def parse_markdown(md_content: str) -> list[Block]:
    """Parse Markdown content into a list of Blocks."""
    blocks: list[Block] = []
    lines = md_content.splitlines()
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        # 1. Blank lines
        if not stripped:
            i += 1
            continue

        # 2. Fenced code blocks ``` or ~~~
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
            code_lines = [line]
            i += 1
            while i < n:
                code_lines.append(lines[i])
                if lines[i].strip().startswith(fence):
                    i += 1
                    break
                i += 1
            blocks.append(
                Block(
                    type=BlockType.CODE,
                    text="\n".join(code_lines),
                    translatable=False,
                )
            )
            continue

        # 3. Display Math $$...$$
        if stripped.startswith("$$"):
            math_lines = [line]
            if stripped.endswith("$$") and len(stripped) > 2:
                # Single-line display math
                blocks.append(
                    Block(
                        type=BlockType.MATH,
                        text=line,
                        translatable=False,
                    )
                )
                i += 1
                continue
            i += 1
            while i < n:
                math_lines.append(lines[i])
                if lines[i].strip().endswith("$$"):
                    i += 1
                    break
                i += 1
            blocks.append(
                Block(
                    type=BlockType.MATH,
                    text="\n".join(math_lines),
                    translatable=False,
                )
            )
            continue

        # 4. Tables (pipe tables)
        if stripped.startswith("|") and stripped.endswith("|"):
            table_lines = [line]
            i += 1
            while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                table_lines.append(lines[i])
                i += 1
            blocks.append(
                Block(
                    type=BlockType.TABLE,
                    text="\n".join(table_lines),
                    translatable=False,
                )
            )
            continue

        # 5. Standalone Image: ![alt](url)
        if re.match(r"^!\[.*?\]\(.*?\)$", stripped):
            blocks.append(
                Block(
                    type=BlockType.IMAGE,
                    text=line,
                    translatable=False,
                )
            )
            i += 1
            continue

        # 6. Headings: #{1,6}\s+...
        heading_match = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading_match:
            hashes = heading_match.group(1)
            heading_text = heading_match.group(2).strip()
            blocks.append(
                Block(
                    type=BlockType.HEADING,
                    text=heading_text,
                    attrs={"level": len(hashes), "marker": hashes},
                    translatable=bool(heading_text),
                )
            )
            i += 1
            continue

        # 7. List Items: - / * / + / 1. ...
        list_match = re.match(r"^(\s*)([-*+]|\d+\.)\s+(.*)$", line)
        if list_match:
            indent = list_match.group(1)
            marker = list_match.group(2)
            item_text = list_match.group(3).strip()
            blocks.append(
                Block(
                    type=BlockType.LIST_ITEM,
                    text=item_text,
                    attrs={"indent": indent, "marker": marker},
                    translatable=bool(item_text),
                )
            )
            i += 1
            continue

        # 8. Regular Paragraphs: group non-empty consecutive lines until blank line or other block
        para_lines = [line]
        i += 1
        while i < n:
            next_line = lines[i]
            next_stripped = next_line.strip()
            if not next_stripped:
                break
            if (
                next_stripped.startswith("```")
                or next_stripped.startswith("~~~")
                or next_stripped.startswith("$$")
                or (next_stripped.startswith("|") and next_stripped.endswith("|"))
                or re.match(r"^!\[.*?\]\(.*?\)$", next_stripped)
                or re.match(r"^#{1,6}\s+", next_line)
                or re.match(r"^\s*([-*+]|\d+\.)\s+", next_line)
            ):
                break
            para_lines.append(next_line)
            i += 1

        para_text = "\n".join(para_lines).strip()
        if para_text:
            blocks.append(
                Block(
                    type=BlockType.PARAGRAPH,
                    text=para_text,
                    translatable=True,
                )
            )

    return blocks
