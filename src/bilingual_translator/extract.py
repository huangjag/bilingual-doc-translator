"""MinerU Web API client: supports Precision Extract (v4) and Agent Lightweight (v1)."""

import io
import logging
import os
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger("bilingual_translator")

MINERU_V4_BATCH_URL = "https://mineru.net/api/v4/file-urls/batch"
MINERU_V4_QUERY_URL = "https://mineru.net/api/v4/extract-results/batch/{batch_id}"

MINERU_V1_FILE_URL = "https://mineru.net/api/v1/agent/parse/file"
MINERU_V1_QUERY_URL = "https://mineru.net/api/v1/agent/parse/{task_id}"

POLL_INTERVAL_SECONDS = 3.0
MAX_POLL_TIMEOUT_SECONDS = 600.0


def resolve_mineru_token(token_arg: str | None = None) -> str | None:
    """Resolve MinerU token with priority: CLI arg > MINERU_TOKEN env > ~/.mineru/config.yaml."""
    if token_arg:
        return token_arg.strip()

    env_token = os.environ.get("MINERU_TOKEN")
    if env_token:
        return env_token.strip()

    config_path = Path.home() / ".mineru" / "config.yaml"
    if config_path.exists():
        try:
            content = config_path.read_text(encoding="utf-8")
            for line in content.splitlines():
                if line.startswith("token:"):
                    val = line.split(":", 1)[1].strip()
                    if val:
                        return val
        except Exception as e:
            logger.debug("Could not read ~/.mineru/config.yaml: %s", e)

    return None


def extract_document(
    input_path: str | Path,
    *,
    mode: str = "auto",
    token: str | None = None,
    model: str = "pipeline",
    lang: str = "ch",
    pages: str | None = None,
    output_dir: str | Path | None = None,
) -> tuple[Path, str]:
    """Extract structured document via MinerU Web API.

    Returns:
        tuple[Path, str]: (path_to_extracted_file, "html" | "markdown")
    """
    path = Path(input_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Input document not found: {path}")

    # If input is already .md or .html, bypass MinerU
    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown"):
        logger.info("Input is already markdown; bypassing MinerU extraction.")
        return path, "markdown"
    if suffix in (".html", ".htm"):
        logger.info("Input is already HTML; bypassing MinerU extraction.")
        return path, "html"

    resolved_token = resolve_mineru_token(token)

    # Determine extract mode
    effective_mode = mode.lower()
    if effective_mode == "auto":
        if resolved_token:
            effective_mode = "extract"
        else:
            effective_mode = "flash"
            logger.warning(
                "No MinerU token found. Falling back to lightweight agent mode (Markdown only). "
                "For high-fidelity HTML and formula/table parsing, provide --token or add to "
                "~/.mineru/config.yaml."
            )

    dest_dir = (
        Path(output_dir) if output_dir else Path("output") / f"{path.stem}_{int(time.time())}"
    )
    dest_dir.mkdir(parents=True, exist_ok=True)

    if effective_mode == "extract":
        if not resolved_token:
            raise ValueError(
                "MinerU 'extract' mode requires a token. Provide --token or set MINERU_TOKEN."
            )
        return _extract_precision_v4(
            path,
            token=resolved_token,
            model=model,
            lang=lang,
            pages=pages,
            output_dir=dest_dir,
        )

    # Lightweight flash mode (v1)
    return _extract_lightweight_v1(
        path,
        lang=lang,
        pages=pages,
        output_dir=dest_dir,
    )


def _extract_precision_v4(
    path: Path,
    *,
    token: str,
    model: str,
    lang: str,
    pages: str | None,
    output_dir: Path,
) -> tuple[Path, str]:
    """Precision extraction via MinerU v4 Web API."""
    logger.info("Submitting %s to MinerU Precision Extract API (v4)...", path.name)
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }

    file_info: dict[str, Any] = {
        "name": path.name,
        "data_id": str(uuid.uuid4()),
    }
    if pages:
        file_info["page_ranges"] = pages

    req_data: dict[str, Any] = {
        "files": [file_info],
        "model_version": model,
        "language": lang,
        "extra_formats": ["html"],
    }

    resp = requests.post(MINERU_V4_BATCH_URL, headers=headers, json=req_data, timeout=30)
    resp.raise_for_status()
    res = resp.json()

    if res.get("code") != 0:
        raise RuntimeError(f"MinerU v4 task submission failed: {res.get('msg')}")

    batch_id = res["data"]["batch_id"]
    upload_url = res["data"]["file_urls"][0]
    logger.info("Task created (batch_id: %s). Uploading file to storage...", batch_id)

    with open(path, "rb") as f:
        put_resp = requests.put(upload_url, data=f, timeout=120)
        if put_resp.status_code not in (200, 201):
            raise RuntimeError(f"File upload to MinerU failed with HTTP {put_resp.status_code}")

    logger.info("Upload complete. Polling for extraction result...")
    start_time = time.time()
    query_url = MINERU_V4_QUERY_URL.format(batch_id=batch_id)

    while time.time() - start_time < MAX_POLL_TIMEOUT_SECONDS:
        q_resp = requests.get(query_url, headers=headers, timeout=30)
        if q_resp.status_code == 200:
            q_data = q_resp.json()
            extract_list = q_data.get("data", {}).get("extract_result", [])
            if extract_list:
                item = extract_list[0]
                state = item.get("state")
                if state == "done":
                    zip_url = item.get("full_zip_url")
                    logger.info("Extraction finished! Downloading archive from: %s", zip_url)
                    return _unpack_zip_result(zip_url, output_dir)
                if state == "failed":
                    err = item.get("err_msg", "Unknown error")
                    raise RuntimeError(f"MinerU extraction failed: {err}")
                logger.debug("Extraction in progress (state: %s)...", state)

        time.sleep(POLL_INTERVAL_SECONDS)

    raise TimeoutError(f"MinerU extraction timed out after {int(MAX_POLL_TIMEOUT_SECONDS)}s")


def _extract_lightweight_v1(
    path: Path,
    *,
    lang: str,
    pages: str | None,
    output_dir: Path,
) -> tuple[Path, str]:
    """Lightweight extraction via MinerU Agent v1 Web API."""
    logger.info("Submitting %s to MinerU Lightweight Agent API (v1)...", path.name)
    req_data: dict[str, Any] = {
        "file_name": path.name,
        "language": lang,
        "enable_table": True,
        "enable_formula": True,
        "is_ocr": False,
    }
    if pages:
        req_data["page_range"] = pages

    resp = requests.post(MINERU_V1_FILE_URL, json=req_data, timeout=30)
    resp.raise_for_status()
    res = resp.json()

    if res.get("code") != 0:
        err_msg = res.get("msg", "Submission failed")
        if res.get("code") == -30001:
            err_msg += " (File size exceeds 10MB limit. Use --mineru-mode extract with a token)."
        elif res.get("code") == -30003:
            err_msg += (
                " (Page count exceeds 20 pages limit. Use --mineru-mode extract with a token)."
            )
        raise RuntimeError(f"MinerU v1 submission failed: {err_msg}")

    task_id = res["data"]["task_id"]
    upload_url = res["data"]["file_url"]
    logger.info("Task created (task_id: %s). Uploading file to storage...", task_id)

    with open(path, "rb") as f:
        put_resp = requests.put(upload_url, data=f, timeout=120)
        if put_resp.status_code not in (200, 201):
            raise RuntimeError(f"File upload to MinerU failed with HTTP {put_resp.status_code}")

    logger.info("Upload complete. Polling for extraction result...")
    start_time = time.time()
    query_url = MINERU_V1_QUERY_URL.format(task_id=task_id)

    while time.time() - start_time < MAX_POLL_TIMEOUT_SECONDS:
        q_resp = requests.get(query_url, timeout=30)
        if q_resp.status_code == 200:
            q_data = q_resp.json()
            state = q_data.get("data", {}).get("state")
            if state == "done":
                md_url = q_data["data"]["markdown_url"]
                logger.info("Extraction finished! Downloading markdown from: %s", md_url)
                md_content = requests.get(md_url, timeout=60).text
                out_file = output_dir / f"{path.stem}.md"
                out_file.write_text(md_content, encoding="utf-8")
                return out_file, "markdown"
            if state == "failed":
                err = q_data.get("data", {}).get("err_msg", "Unknown error")
                raise RuntimeError(f"MinerU extraction failed: {err}")
            logger.debug("Extraction in progress (state: %s)...", state)

        time.sleep(POLL_INTERVAL_SECONDS)

    raise TimeoutError(f"MinerU extraction timed out after {int(MAX_POLL_TIMEOUT_SECONDS)}s")


def _unpack_zip_result(zip_url: str, output_dir: Path) -> tuple[Path, str]:
    """Download and unpack the MinerU result ZIP, preferring HTML over Markdown."""
    zip_bytes = requests.get(zip_url, timeout=120).content
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        z.extractall(output_dir)

    # Check for HTML output first
    html_files = list(output_dir.glob("**/*.html"))
    if html_files:
        # Prefer main.html if present
        main_html = next((f for f in html_files if f.name == "main.html"), html_files[0])
        return main_html, "html"

    # Fallback to Markdown
    md_files = list(output_dir.glob("**/*.md"))
    if md_files:
        full_md = next((f for f in md_files if f.name == "full.md"), md_files[0])
        return full_md, "markdown"

    raise FileNotFoundError(
        f"No HTML or Markdown files found in extracted MinerU archive: {output_dir}"
    )
