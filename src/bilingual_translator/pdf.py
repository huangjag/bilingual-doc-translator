"""PDF rendering using Playwright headless Chromium for high-fidelity A4 output."""

import logging
from pathlib import Path

import markdown

logger = logging.getLogger("bilingual_translator")

DEFAULT_MD_HTML_WRAPPER = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
body {{
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
  line-height: 1.6;
  color: #24292e;
  max-width: 800px;
  margin: 0 auto;
  padding: 30px;
}}
h1, h2, h3, h4, h5, h6 {{
  margin-top: 24px;
  margin-bottom: 16px;
  font-weight: 600;
  line-height: 1.25;
}}
p {{
  margin-top: 0;
  margin-bottom: 16px;
}}
table {{
  border-collapse: collapse;
  width: 100%;
  margin-bottom: 16px;
}}
table th, table td {{
  padding: 6px 13px;
  border: 1px solid #dfe2e5;
}}
code {{
  padding: 0.2em 0.4em;
  background-color: #f6f8fa;
  border-radius: 3px;
}}
pre {{
  padding: 16px;
  overflow: auto;
  background-color: #f6f8fa;
  border-radius: 3px;
}}
img {{
  max-width: 100%;
}}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def html_to_pdf(html_content: str, output_pdf_path: str | Path) -> Path:
    """Convert HTML content to an A4 PDF file using Playwright."""
    out_path = Path(output_pdf_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise ImportError(
            "Playwright is required for PDF generation. "
            "Install with: pip install playwright && playwright install chromium"
        ) from None

    logger.info("Generating PDF output with Playwright Chromium...")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            # Wait for content and any remote images or fonts to finish loading
            page.set_content(html_content, wait_until="load", timeout=60000)
            page.pdf(
                path=str(out_path),
                format="A4",
                print_background=True,
                margin={"top": "15mm", "bottom": "15mm", "left": "15mm", "right": "15mm"},
            )
            browser.close()
    except Exception as e:
        logger.error("Failed to generate PDF via Playwright: %s", e)
        raise

    logger.info("PDF successfully written to: %s", out_path)
    return out_path


def markdown_to_pdf(markdown_content: str, output_pdf_path: str | Path) -> Path:
    """Convert Markdown content to an A4 PDF file by converting to HTML first."""
    body_html = markdown.markdown(
        markdown_content,
        extensions=["tables", "fenced_code"],
    )
    full_html = DEFAULT_MD_HTML_WRAPPER.format(body=body_html)
    return html_to_pdf(full_html, output_pdf_path)
