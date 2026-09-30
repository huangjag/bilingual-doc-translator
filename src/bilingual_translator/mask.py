"""Inline placeholder protection and restoration (formulas, images, code, links)."""

import re

# Use distinct Unicode brackets unlikely to appear in document prose
MASK_OPEN = "⟦M"
MASK_CLOSE = "⟧"
MASK_PATTERN = re.compile(r"⟦\s*M(\d+)\s*⟧", re.IGNORECASE)


class Masker:
    """Protects sensitive inline elements (math, code, images) before translation

    and restores them accurately after translation.
    """

    @classmethod
    def mask_markdown(cls, text: str) -> tuple[str, dict[str, str]]:
        """Mask inline elements in markdown text:

        - Display math: $$...$$
        - Inline math: $...$
        - Markdown images: ![...](...)
        - Inline code: `...`
        - MathML tags if present
        """
        mask_map: dict[str, str] = {}
        counter = 0

        def replace_match(match: re.Match) -> str:
            nonlocal counter
            key = f"⟦M{counter}⟧"
            mask_map[str(counter)] = match.group(0)
            counter += 1
            return key

        # 1. MathML tags
        text = re.sub(r"<math[\s\S]*?</math>", replace_match, text, flags=re.IGNORECASE)

        # 2. Display math $$...$$
        text = re.sub(r"\$\$[\s\S]+?\$\$", replace_match, text)

        # 3. Inline math $...$ (ensure not empty, no newlines)
        text = re.sub(r"\$(?!\s)[^\$\n]+?(?<!\s)\$", replace_match, text)

        # 4. Images ![alt](url)
        text = re.sub(r"!\[[\s\S]*?\]\([^\)]*\)", replace_match, text)

        # 5. Inline code `...`
        text = re.sub(r"`[^`\n]+`", replace_match, text)

        return text, mask_map

    @classmethod
    def mask_html(cls, text: str) -> tuple[str, dict[str, str]]:
        """Mask sensitive tags in HTML:

        - MathML blocks: <math ...>...</math>
        - Code blocks: <code ...>...</code>
        - Images: <img ...>
        - SVG blocks: <svg ...>...</svg>
        """
        mask_map: dict[str, str] = {}
        counter = 0

        def replace_match(match: re.Match) -> str:
            nonlocal counter
            key = f"⟦M{counter}⟧"
            mask_map[str(counter)] = match.group(0)
            counter += 1
            return key

        # 1. MathML tags
        text = re.sub(r"<math[\s\S]*?</math>", replace_match, text, flags=re.IGNORECASE)

        # 2. SVG blocks
        text = re.sub(r"<svg[\s\S]*?</svg>", replace_match, text, flags=re.IGNORECASE)

        # 3. Code elements
        text = re.sub(r"<code[\s\S]*?</code>", replace_match, text, flags=re.IGNORECASE)

        # 4. Standalone img tags
        text = re.sub(r"<img\b[^>]*>", replace_match, text, flags=re.IGNORECASE)

        return text, mask_map

    @classmethod
    def unmask(cls, text: str, mask_map: dict[str, str]) -> str:
        """Restore all masked placeholders back to their original strings.

        Tolerates potential whitespace or case changes inserted by translation engines.
        """
        if not mask_map:
            return text

        def restore_match(match: re.Match) -> str:
            idx = match.group(1)
            return mask_map.get(idx, match.group(0))

        return MASK_PATTERN.sub(restore_match, text)
