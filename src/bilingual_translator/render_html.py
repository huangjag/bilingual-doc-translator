"""Renderer for bilingual HTML output (preserving MinerU styles and adding bilingual styling)."""

from typing import Any

from bilingual_translator.blocks import Block, BlockType

BILINGUAL_CSS = """
<style>
/* Bilingual translator typography and paired styles */
.src {
  margin-bottom: 0.25em;
}
.tgt {
  color: #555555;
  font-size: 0.95em;
  line-height: 1.6;
  margin-top: 0.15em;
  margin-bottom: 1.1em;
}
.tgt-heading {
  color: #666666;
  font-size: 0.88em;
  font-weight: 500;
  margin-top: 0.15em;
  margin-bottom: 0.8em;
}
.tgt-li {
  color: #555555;
  font-size: 0.95em;
  margin-top: 0.2em;
  margin-bottom: 0.4em;
}
@media print {
  .tgt {
    color: #444444;
  }
}
</style>
"""


def _attrs_to_str(attrs: dict[str, Any]) -> str:
    """Format dictionary of HTML attributes into an HTML attribute string."""
    if not attrs:
        return ""
    parts = []
    for k, v in attrs.items():
        if isinstance(v, list):
            val_str = " ".join(str(x) for x in v)
        else:
            val_str = str(v)
        # Escape quotes inside value
        val_str = val_str.replace('"', "&quot;")
        parts.append(f'{k}="{val_str}"')
    return " " + " ".join(parts) if parts else ""


def render_html(blocks: list[Block], metadata: dict[str, Any] | None = None) -> str:
    """Render Blocks into a full, self-contained bilingual HTML document."""
    meta = metadata or {}
    head_html = meta.get("head_html", "")
    html_attrs_str = _attrs_to_str(meta.get("html_attrs", {}))
    body_attrs_str = _attrs_to_str(meta.get("body_attrs", {}))

    # If head_html exists, inject BILINGUAL_CSS before </head>
    if head_html and "</head>" in head_html:
        head_html = head_html.replace("</head>", f"{BILINGUAL_CSS}\n</head>")
    elif not head_html:
        head_html = f"<head><meta charset='utf-8'>{BILINGUAL_CSS}</head>"
    else:
        head_html = f"{head_html}\n{BILINGUAL_CSS}"

    body_content_parts: list[str] = []
    i = 0
    n = len(blocks)

    while i < n:
        block = blocks[i]

        if block.type == BlockType.HEADING:
            tag = block.attrs.get("tag", f"h{block.attrs.get('level', 1)}")
            attrs_str = _attrs_to_str(block.attrs.get("attrs", {}))
            body_content_parts.append(f"<{tag}{attrs_str}>{block.text}</{tag}>")
            if block.translated:
                body_content_parts.append(
                    f'<div class="tgt tgt-heading">{block.translated}</div>'
                )
            i += 1

        elif block.type == BlockType.PARAGRAPH:
            tag = block.attrs.get("tag", "p")
            attrs_str = _attrs_to_str(block.attrs.get("attrs", {}))
            body_content_parts.append(f"<{tag}{attrs_str}>{block.text}</{tag}>")
            if block.translated:
                body_content_parts.append(f'<p class="tgt">{block.translated}</p>')
            i += 1

        elif block.type == BlockType.LIST_ITEM:
            # Group contiguous list items sharing the same list_id
            list_id = block.attrs.get("list_id")
            parent_tag = block.attrs.get("parent_tag", "ul")
            parent_attrs_str = _attrs_to_str(block.attrs.get("parent_attrs", {}))

            list_items = [block]
            i += 1
            while (
                i < n
                and blocks[i].type == BlockType.LIST_ITEM
                and blocks[i].attrs.get("list_id") == list_id
            ):
                list_items.append(blocks[i])
                i += 1

            body_content_parts.append(f"<{parent_tag}{parent_attrs_str}>")
            for item in list_items:
                item_attrs_str = _attrs_to_str(item.attrs.get("item_attrs", {}))
                body_content_parts.append(f"  <li{item_attrs_str}>")
                if item.translated:
                    body_content_parts.append(f'    <div class="src">{item.text}</div>')
                    body_content_parts.append(
                        f'    <div class="tgt tgt-li">{item.translated}</div>'
                    )
                else:
                    body_content_parts.append(f"    {item.text}")
                body_content_parts.append("  </li>")
            body_content_parts.append(f"</{parent_tag}>")

        else:
            # Structure blocks: TABLE, IMAGE, MATH, CODE, RAW
            body_content_parts.append(block.text)
            i += 1

    body_html = f"<body{body_attrs_str}>\n" + "\n".join(body_content_parts) + "\n</body>"
    return f"<!DOCTYPE html>\n<html{html_attrs_str}>\n{head_html}\n{body_html}\n</html>\n"
