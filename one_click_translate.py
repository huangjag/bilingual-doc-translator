"""双语文档翻译器 — 单文件版。

不带参数运行：扫描本脚本所在文件夹内的所有 PDF，逐个转换为「原文 + 译文」上下对照的
双语文档，输出写在每个 PDF 旁边（文件名加 `_bilingual`）。
带 `-i` 运行：只转换指定文档，参数与完整 CLI 一致，详见 `--help`。

首次部署：`pip install -r requirements.txt`（MinerU 解析与谷歌翻译均需联网）。
"""

import argparse
import html
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
import uuid
import zipfile
from abc import ABC, abstractmethod
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

__version__ = "0.2.0"

SCRIPT_DIR = Path(__file__).resolve().parent

# 脚本被复制到仓库外时，用这里寻找 .venv 解释器与凭证目录；可用 BILINGUAL_REPO 覆盖。
DEFAULT_BASE_DIR = Path(r"E:\GitHub\bilingual-doc-translator")
REEXEC_FLAG = "BILINGUAL_ONE_CLICK_REEXECED"


def find_base_dir() -> Path | None:
    """定位提供 .venv 与凭证文件的基准目录。"""
    env_base = os.environ.get("BILINGUAL_REPO")
    if env_base and Path(env_base).is_dir():
        return Path(env_base).resolve()
    for candidate in (SCRIPT_DIR, *SCRIPT_DIR.parents):
        if (candidate / ".venv").is_dir() or (candidate / "dev_auth").is_dir():
            return candidate
    return DEFAULT_BASE_DIR if DEFAULT_BASE_DIR.is_dir() else None


def venv_python(base_dir: Path | None) -> Path | None:
    if base_dir is None:
        return None
    relative = Path("Scripts") / "python.exe" if os.name == "nt" else Path("bin") / "python"
    candidate = base_dir / ".venv" / relative
    return candidate if candidate.exists() else None


def reexec_under_venv(exc: ImportError) -> None:
    """当前解释器缺依赖时，改用项目 .venv 重跑本脚本，然后结束当前进程。"""
    interpreter = venv_python(find_base_dir())
    if interpreter and not os.environ.get(REEXEC_FLAG):
        env = {**os.environ, REEXEC_FLAG: "1"}
        argv = [str(interpreter), str(Path(__file__).resolve()), *sys.argv[1:]]
        sys.exit(subprocess.call(argv, env=env))
    raise SystemExit(
        f"缺少依赖（{exc.name}）。请执行：pip install -r requirements.txt\n"
        "或把本脚本放在含 .venv 的目录内，也可用 BILINGUAL_REPO 指定该目录。"
    ) from exc


try:
    import markdown
    import requests
    from bs4 import BeautifulSoup, NavigableString, Tag
    from openai import APIError, OpenAI, RateLimitError
except ImportError as _missing:
    reexec_under_venv(_missing)

logger = logging.getLogger("bilingual_translator")

MAX_RETRIES = 4
BASE_BACKOFF_SECONDS = 1.0

##############################################################################
# 路径、编码、日志与结果输出  (io_utils.py)
##############################################################################


def setup_logging(verbose: bool = False, quiet: bool = False) -> None:
    """Configure stderr logging based on verbosity flags."""
    level = logging.INFO
    if quiet:
        level = logging.ERROR
    elif verbose:
        level = logging.DEBUG

    handler = logging.StreamHandler(sys.stderr)
    formatter = logging.Formatter(
        fmt="[%(levelname)s] %(message)s",
    )
    handler.setFormatter(formatter)

    logger.setLevel(level)
    logger.handlers.clear()
    logger.addHandler(handler)


def mask_secret(secret: str | None, prefix_len: int = 4, suffix_len: int = 4) -> str:
    """Mask a secret key for safe logging, e.g. 'AIzaSy...ABCD' -> 'AIza...****'."""
    if not secret:
        return ""
    if len(secret) <= prefix_len + suffix_len:
        return "****"
    return f"{secret[:prefix_len]}...{secret[-suffix_len:]}"


def resolve_output_path(
    input_path: str | Path,
    output_arg: str | Path | None = None,
    output_ext: str = ".md",
) -> Path:
    """Resolve destination file path given an input path and optional output argument."""
    inp = Path(input_path).resolve()
    if output_arg is None:
        return inp.with_name(f"{inp.stem}_bilingual{output_ext}")

    out = Path(output_arg)
    if out.is_dir() or str(output_arg).endswith(("/", "\\")):
        out.mkdir(parents=True, exist_ok=True)
        return out / f"{inp.stem}_bilingual{output_ext}"

    out.parent.mkdir(parents=True, exist_ok=True)
    return out.resolve()


def print_result(result: dict[str, Any], as_json: bool = False) -> None:
    """Output final result to stdout (plain text or JSON)."""
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Output saved to: {result.get('output_path', '')}")
        if result.get("pdf_path"):
            print(f"PDF saved to:    {result['pdf_path']}")
        translated = result.get("translated_blocks", 0)
        total = result.get("total_blocks", 0)
        print(f"Translated {translated} of {total} blocks.")


##############################################################################
# Block 数据模型  (blocks.py)
##############################################################################


class BlockType(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    IMAGE = "image"
    MATH = "math"
    CODE = "code"
    RAW = "raw"


@dataclass
class Block:
    """Represents an atomic structural unit in the document."""

    type: BlockType
    text: str
    attrs: dict[str, Any] = field(default_factory=dict)
    translatable: bool = True
    translated: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.type, str) and not isinstance(self.type, BlockType):
            self.type = BlockType(self.type)


##############################################################################
# 行内公式/图片/链接/代码的占位符保护  (mask.py)
##############################################################################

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


##############################################################################
# 内置提示词  (prompts.py)
##############################################################################

DEFAULT_TRANSLATION_PROMPT = """\
You are a translation expert, skilled in translating various languages, and \
maintaining accuracy, faithfulness, and elegance in translation.
Next, I will send you text. Please translate it into {target_lang}, and return \
the translation result directly, without adding any explanations or other content.

Please translate the <source_text> section:

<source_text>
{source_text}
</source_text>"""

DEFAULT_OCR_PROMPT = """\
You are an OCR assistant.

Extract all visible text from the image and also describe any non-text elements \
(icons, shapes, arrows, objects, symbols, or emojis).

For each element, specify:
- The exact text (for text) or a short description (for non-text).
- For document-type content, please use markdown and latex format.
- If there are objects like buildings or characters, try to identify who they are.
- Its approximate position in the image (e.g., 'top left', 'center right', 'bottom middle').
- Its spatial relationship to nearby elements (e.g., 'above', 'below', 'next to', 'on the left of').

Keep the original reading order and layout structure as much as possible.
Do not interpret or translate—only transcribe and describe what is visually present."""


##############################################################################
# 翻译引擎抽象接口  (engines/base.py)
##############################################################################


class TranslationEngine(ABC):
    """Abstract interface that all translation engines must implement."""

    name: str = "base"
    detected_source_lang: str | None = None

    @abstractmethod
    def translate(
        self,
        texts: list[str],
        *,
        source: str | None = None,
        target: str = "zh",
        format_: str = "html",
    ) -> list[str]:
        """Translate a batch of text strings from source language to target language.

        Args:
            texts: List of text strings to translate.
            source: ISO-639 source language code, or None for auto-detect.
            target: ISO-639 target language code.
            format_: "html" or "text".

        Returns:
            List of translated text strings corresponding 1:1 with texts.
        """
        raise NotImplementedError


##############################################################################
# 引擎注册表  (engines/__init__.py)
##############################################################################

_REGISTRY: dict[str, type[TranslationEngine]] = {}


def register_engine(name: str):
    """Decorator to register a TranslationEngine subclass under a given name."""

    def decorator(cls: type[TranslationEngine]):
        _REGISTRY[name.lower()] = cls
        cls.name = name.lower()
        return cls

    return decorator


def get_engine(name: str, args: Any) -> TranslationEngine:
    """Instantiate a registered translation engine given engine name and CLI args."""

    key = name.lower()
    if key not in _REGISTRY:
        available = ", ".join(sorted(_REGISTRY.keys()))
        raise ValueError(f"Unknown translation engine: '{name}'. Available engines: {available}")

    engine_cls = _REGISTRY[key]
    return engine_cls.from_args(args)  # type: ignore[attr-defined]


##############################################################################
# 谷歌翻译 v2 引擎  (engines/google_v2.py)
##############################################################################

GOOGLE_V2_ENDPOINT = "https://translation.googleapis.com/language/translate/v2"
MAX_BATCH_SIZE = 128


class GoogleV2Engine(TranslationEngine):
    """Translation engine using Google Cloud Translation API v2."""

    name = "google"

    def __init__(
        self,
        api_key: str | None = None,
        credentials_path: str | None = None,
        model: str | None = None,
    ) -> None:
        self.api_key = api_key
        self.credentials_path = credentials_path
        self.model = model
        self._client: Any = None
        self.detected_source_lang: str | None = None

        if self.api_key:
            logger.info("Using Google Translate v2 with API Key: %s", mask_secret(self.api_key))
        elif self.credentials_path:
            logger.info("Using Google Translate v2 with Service Account credentials")
            self._init_service_account_client()
        else:
            # Check env var fallback
            env_key = os.environ.get("GOOGLE_API_KEY")
            env_creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
            if env_key:
                self.api_key = env_key
                logger.info("Using Google Translate v2 with API Key from GOOGLE_API_KEY env")
            elif env_creds and Path(env_creds).exists():
                self.credentials_path = env_creds
                self._init_service_account_client()
            else:
                self._load_dev_auth_fallback()

    def _load_dev_auth_fallback(self) -> None:
        """凭证回落：依次尝试 cwd、脚本所在目录、基准目录下的 dev_auth/auth.txt。"""
        candidates = [Path("dev_auth/auth.txt"), SCRIPT_DIR / "dev_auth" / "auth.txt"]
        base_dir = find_base_dir()
        if base_dir:
            candidates.append(base_dir / "dev_auth" / "auth.txt")
        for candidate in candidates:
            if candidate.exists():
                self._load_from_auth_txt(candidate)
                return

    def _load_from_auth_txt(self, auth_txt: Path) -> None:
        try:
            content = auth_txt.read_text(encoding="utf-8")
            for line in content.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    # auth.txt may hold a pasted Python literal, e.g. r"C:\path\key.json"
                    if v[:1].lower() == "r" and v[1:2] in ("'", '"'):
                        v = v[1:]
                    v = v.strip("\"'")
                    if k == "CREDENTIALS_PATH" and v:
                        p = Path(v)
                        if not p.is_absolute():
                            p = auth_txt.parent / p
                        if p.exists():
                            self.credentials_path = str(p)
                            self._init_service_account_client()
                            return
                        logger.warning("CREDENTIALS_PATH in %s not found: %s", auth_txt, p)
        except Exception as e:
            logger.debug("Failed to read dev_auth/auth.txt: %s", e)

    def _init_service_account_client(self) -> None:
        if self.credentials_path:
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = self.credentials_path
        try:
            from google.cloud import translate_v2 as translate

            self._client = translate.Client()
        except Exception as e:
            logger.error("Failed to initialize google.cloud.translate_v2 client: %s", e)
            raise

    @classmethod
    def from_args(cls, args: Any) -> "GoogleV2Engine":
        api_key = getattr(args, "google_api_key", None)
        return cls(api_key=api_key)

    def translate(
        self,
        texts: list[str],
        *,
        source: str | None = None,
        target: str = "zh",
        format_: str = "html",
    ) -> list[str]:
        if not texts:
            return []

        # If API key is available, use fast direct REST API
        if self.api_key:
            return self._translate_rest(texts, source=source, target=target, format_=format_)

        # Otherwise use client library
        if self._client:
            return self._translate_client(texts, source=source, target=target, format_=format_)

        raise ValueError(
            "No Google Translate credentials found. Provide --google-api-key, "
            "or set GOOGLE_API_KEY / GOOGLE_APPLICATION_CREDENTIALS."
        )

    def _translate_rest(
        self,
        texts: list[str],
        *,
        source: str | None,
        target: str,
        format_: str,
    ) -> list[str]:
        """Translate a batch of texts using Google Translate v2 REST API."""
        results: list[str] = []

        # Chunk into batches of <= MAX_BATCH_SIZE
        for i in range(0, len(texts), MAX_BATCH_SIZE):
            batch = texts[i : i + MAX_BATCH_SIZE]
            payload: dict[str, Any] = {
                "q": batch,
                "target": target,
                "format": format_,
            }
            if source:
                payload["source"] = source
            if self.model:
                payload["model"] = self.model

            translated_batch = self._call_rest_with_retry(payload)
            results.extend(translated_batch)

        return results

    def _call_rest_with_retry(self, payload: dict[str, Any]) -> list[str]:
        url = f"{GOOGLE_V2_ENDPOINT}?key={self.api_key}"
        headers = {"Content-Type": "application/json; charset=utf-8"}

        for attempt in range(MAX_RETRIES):
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=30)
                if resp.status_code == 200:
                    data = resp.json()
                    translations = data.get("data", {}).get("translations", [])
                    res: list[str] = []
                    for item in translations:
                        txt = item.get("translatedText", "")
                        # Unescape entities returned in html mode (e.g. &#39; -> ')
                        res.append(html.unescape(txt))
                        if not self.detected_source_lang and item.get("detectedSourceLanguage"):
                            self.detected_source_lang = item["detectedSourceLanguage"]
                    return res

                if resp.status_code in (429, 500, 502, 503, 504):
                    backoff = BASE_BACKOFF_SECONDS * (2**attempt)
                    logger.warning(
                        "Google API returned %d. Retrying in %.1fs (attempt %d/%d)...",
                        resp.status_code,
                        backoff,
                        attempt + 1,
                        MAX_RETRIES,
                    )
                    time.sleep(backoff)
                    continue

                resp.raise_for_status()

            except requests.RequestException as e:
                if attempt == MAX_RETRIES - 1:
                    logger.error(
                        "Google Translate REST request failed after %d attempts: %s",
                        MAX_RETRIES,
                        e,
                    )
                    raise
                backoff = BASE_BACKOFF_SECONDS * (2**attempt)
                logger.warning("Request error: %s. Retrying in %.1fs...", e, backoff)
                time.sleep(backoff)

        raise RuntimeError("Google Translate REST request failed: maximum retries exceeded.")

    def _translate_client(
        self,
        texts: list[str],
        *,
        source: str | None,
        target: str,
        format_: str,
    ) -> list[str]:
        """Translate a batch of texts using Google Cloud Translate v2 client library."""
        results: list[str] = []

        for i in range(0, len(texts), MAX_BATCH_SIZE):
            batch = texts[i : i + MAX_BATCH_SIZE]
            kwargs: dict[str, Any] = {
                "values": batch,
                "target_language": target,
                "format_": format_,
            }
            if source:
                kwargs["source_language"] = source
            if self.model:
                kwargs["model"] = self.model

            for attempt in range(MAX_RETRIES):
                try:
                    resp = self._client.translate(**kwargs)
                    if isinstance(resp, dict):
                        resp = [resp]
                    for item in resp:
                        txt = item.get("translatedText", "")
                        results.append(html.unescape(txt))
                        if not self.detected_source_lang and item.get("detectedSourceLanguage"):
                            self.detected_source_lang = item["detectedSourceLanguage"]
                    break
                except Exception as e:
                    if attempt == MAX_RETRIES - 1:
                        logger.error("Google Cloud Translate client failed: %s", e)
                        raise
                    backoff = BASE_BACKOFF_SECONDS * (2**attempt)
                    logger.warning("Client call error: %s. Retrying in %.1fs...", e, backoff)
                    time.sleep(backoff)

        return results


# 注册到引擎表

register_engine("google")(GoogleV2Engine)


##############################################################################
# OpenAI 兼容 LLM 引擎  (engines/openai_llm.py)
##############################################################################


class OpenAIEngine(TranslationEngine):
    """Translation engine using any OpenAI-compatible API."""

    name = "openai"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        prompt_template: str = DEFAULT_TRANSLATION_PROMPT,
    ) -> None:
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.base_url = base_url or os.environ.get("OPENAI_BASE_URL")
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.prompt_template = prompt_template

        if not self.api_key:
            raise ValueError("OpenAI API key missing. Provide --llm-api-key or set OPENAI_API_KEY.")

        logger.info(
            "Using OpenAI-compatible LLM engine (model: %s, base_url: %s, key: %s)",
            self.model,
            self.base_url or "default",
            mask_secret(self.api_key),
        )
        self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)

    @classmethod
    def from_args(cls, args: Any) -> "OpenAIEngine":
        return cls(
            api_key=getattr(args, "llm_api_key", None),
            base_url=getattr(args, "llm_base_url", None),
            model=getattr(args, "llm_model", None),
        )

    def translate_single(self, text: str, *, target: str) -> str:
        """Translate a single text snippet via chat completion."""
        prompt = self.prompt_template.format(target_lang=target, source_text=text)

        for attempt in range(MAX_RETRIES):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.3,
                )
                res = response.choices[0].message.content or ""
                return res.strip()
            except (RateLimitError, APIError) as e:
                if attempt == MAX_RETRIES - 1:
                    logger.error("OpenAI LLM request failed after %d attempts: %s", MAX_RETRIES, e)
                    raise
                backoff = BASE_BACKOFF_SECONDS * (2**attempt)
                logger.warning("LLM API error (%s). Retrying in %.1fs...", e, backoff)
                time.sleep(backoff)

        raise RuntimeError("OpenAI LLM request failed: maximum retries exceeded.")

    def translate(
        self,
        texts: list[str],
        *,
        source: str | None = None,
        target: str = "zh",
        format_: str = "html",
    ) -> list[str]:
        # For batch calls directly to translate():
        return [self.translate_single(t, target=target) for t in texts]


register_engine("openai")(OpenAIEngine)


##############################################################################
# md/html → Block 列表  (parse.py)
##############################################################################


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


##############################################################################
# 分片、并发、保序回填  (translate.py)
##############################################################################


def translate_blocks(
    blocks: list[Block],
    engine: TranslationEngine,
    *,
    source: str | None = None,
    target: str = "zh",
    concurrency: int = 4,
    doc_format: str = "html",
) -> list[Block]:
    """Translate translatable blocks while preserving non-translatable blocks and inline formulas.

    Guarantees structural integrity via:
    1. Structural block isolation (translatable=False are never sent).
    2. Inline placeholder protection (Masker).
    3. Index-based backfilling (strict order preservation).
    """
    # 1. Collect translatable items with their original indices
    translatable_items: list[tuple[int, str, dict[str, str]]] = []

    for idx, block in enumerate(blocks):
        if not block.translatable or not block.text.strip():
            continue

        # Protect sensitive inline formulas, images, code
        if doc_format == "html":
            masked_text, mask_map = Masker.mask_html(block.text)
        else:
            masked_text, mask_map = Masker.mask_markdown(block.text)

        translatable_items.append((idx, masked_text, mask_map))

    total_translatable = len(translatable_items)
    logger.info(
        "Found %d translatable blocks out of %d total blocks.",
        total_translatable,
        len(blocks),
    )

    if total_translatable == 0:
        return blocks

    # 2. Dispatch translation according to engine type
    concurrency = max(1, concurrency)

    if isinstance(engine, GoogleV2Engine):
        _translate_google(
            translatable_items,
            engine,
            blocks,
            source=source,
            target=target,
            concurrency=concurrency,
            format_="html" if doc_format == "html" else "text",
        )
    elif isinstance(engine, OpenAIEngine):
        _translate_openai(
            translatable_items,
            engine,
            blocks,
            target=target,
            concurrency=concurrency,
        )
    else:
        # Generic engine fallback
        _translate_generic(
            translatable_items,
            engine,
            blocks,
            source=source,
            target=target,
            format_="html" if doc_format == "html" else "text",
        )

    return blocks


def _translate_google(
    items: list[tuple[int, str, dict[str, str]]],
    engine: GoogleV2Engine,
    blocks: list[Block],
    *,
    source: str | None,
    target: str,
    concurrency: int,
    format_: str,
) -> None:
    # Divide into batches of <= MAX_BATCH_SIZE (128)
    batches: list[list[tuple[int, str, dict[str, str]]]] = []
    for i in range(0, len(items), MAX_BATCH_SIZE):
        batches.append(items[i : i + MAX_BATCH_SIZE])

    logger.info("Executing %d Google batches with concurrency=%d...", len(batches), concurrency)

    def process_batch(batch: list[tuple[int, str, dict[str, str]]]) -> list[tuple[int, str]]:
        texts = [b[1] for b in batch]
        translated = engine.translate(texts, source=source, target=target, format_=format_)
        results: list[tuple[int, str]] = []
        for (orig_idx, _, mask_map), trans_text in zip(batch, translated, strict=True):
            unmasked = Masker.unmask(trans_text, mask_map)
            results.append((orig_idx, unmasked))
        return results

    if concurrency <= 1 or len(batches) <= 1:
        for batch in batches:
            for orig_idx, text in process_batch(batch):
                blocks[orig_idx].translated = text
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(process_batch, b) for b in batches]
            for future in as_completed(futures):
                for orig_idx, text in future.result():
                    blocks[orig_idx].translated = text


def _translate_openai(
    items: list[tuple[int, str, dict[str, str]]],
    engine: OpenAIEngine,
    blocks: list[Block],
    *,
    target: str,
    concurrency: int,
) -> None:
    logger.info("Translating %d blocks with LLM concurrency=%d...", len(items), concurrency)

    def process_item(item: tuple[int, str, dict[str, str]]) -> tuple[int, str]:
        orig_idx, masked_text, mask_map = item
        translated = engine.translate_single(masked_text, target=target)
        unmasked = Masker.unmask(translated, mask_map)
        return orig_idx, unmasked

    if concurrency <= 1:
        for item in items:
            orig_idx, text = process_item(item)
            blocks[orig_idx].translated = text
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(process_item, item) for item in items]
            for future in as_completed(futures):
                orig_idx, text = future.result()
                blocks[orig_idx].translated = text


def _translate_generic(
    items: list[tuple[int, str, dict[str, str]]],
    engine: Any,
    blocks: list[Block],
    *,
    source: str | None,
    target: str,
    format_: str,
) -> None:
    texts = [item[1] for item in items]
    translated = engine.translate(texts, source=source, target=target, format_=format_)
    for (orig_idx, _, mask_map), trans_text in zip(items, translated, strict=True):
        blocks[orig_idx].translated = Masker.unmask(trans_text, mask_map)


##############################################################################
# Block → 双语 Markdown  (render_md.py)
##############################################################################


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


##############################################################################
# Block → 双语 HTML  (render_html.py)
##############################################################################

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
                body_content_parts.append(f'<div class="tgt tgt-heading">{block.translated}</div>')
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


##############################################################################
# HTML/Markdown → A4 PDF  (pdf.py)
##############################################################################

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


##############################################################################
# MinerU 文档解析  (extract.py)
##############################################################################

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

    # 中间产物写在源文档旁边，避免依赖当前工作目录
    dest_dir = (
        Path(output_dir)
        if output_dir
        else path.parent / "output" / f"{path.stem}_{int(time.time())}"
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


##############################################################################
# 流程编排 run()  (api.py)
##############################################################################


def run(args: argparse.Namespace | dict[str, Any]) -> dict[str, Any]:
    """Execute the complete bilingual translation pipeline.

    Can be invoked directly via import or by the CLI.
    """
    if isinstance(args, dict):
        args = argparse.Namespace(**args)

    setup_logging(
        verbose=getattr(args, "verbose", False),
        quiet=getattr(args, "quiet", False),
    )

    input_file = Path(args.input).resolve()
    logger.info("Starting bilingual translation pipeline for: %s", input_file)

    # 1. Extraction (or pass-through for markdown/html)
    working_file, doc_format = extract_document(
        input_file,
        mode=getattr(args, "mineru_mode", "auto"),
        token=getattr(args, "token", None),
        model=getattr(args, "model", "pipeline"),
        lang=getattr(args, "lang", "ch"),
        pages=getattr(args, "pages", None),
    )
    logger.info("Document ready for parsing (%s format): %s", doc_format, working_file)

    # 2. Parsing into blocks
    content_text = working_file.read_text(encoding="utf-8")
    if doc_format == "html":
        blocks, metadata = parse_html(content_text)
    else:
        blocks = parse_markdown(content_text)
        metadata = None

    logger.info("Parsed %d blocks from document.", len(blocks))

    # 3. Translation Engine
    engine_name = getattr(args, "engine", "google")
    engine = get_engine(engine_name, args)

    # 4. Translation
    concurrency = getattr(args, "concurrency", 4)
    target_lang = getattr(args, "target", "zh")
    source_lang = getattr(args, "source", None)

    translated_blocks = translate_blocks(
        blocks,
        engine,
        source=source_lang,
        target=target_lang,
        concurrency=concurrency,
        doc_format=doc_format,
    )

    # 5. Rendering
    ext = ".html" if doc_format == "html" else ".md"
    if doc_format == "html":
        rendered_content = render_html(translated_blocks, metadata)
    else:
        rendered_content = render_markdown(translated_blocks)

    output_path = resolve_output_path(
        input_file,
        output_arg=getattr(args, "output", None),
        output_ext=ext,
    )
    output_path.write_text(rendered_content, encoding="utf-8")
    logger.info("Rendered bilingual document saved to: %s", output_path)

    # 6. Optional PDF Export
    pdf_path: Path | None = None
    if getattr(args, "pdf", False):
        pdf_path = output_path.with_suffix(".pdf")
        if doc_format == "html":
            html_to_pdf(rendered_content, pdf_path)
        else:
            markdown_to_pdf(rendered_content, pdf_path)

    translated_count = sum(1 for b in translated_blocks if b.translated is not None)

    result = {
        "success": True,
        "input_path": str(input_file),
        "output_path": str(output_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "format": doc_format,
        "engine": engine_name,
        "source_lang": source_lang,
        "detected_source_lang": engine.detected_source_lang,
        "target_lang": target_lang,
        "total_blocks": len(translated_blocks),
        "translated_blocks": translated_count,
    }
    return result


# ---------------------------------------------------------------------------
# Batch (one-click) mode and command-line interface
# ---------------------------------------------------------------------------

DEFAULT_TARGET = "zh"
DEFAULT_CONCURRENCY = 4
OUTPUT_SUFFIX = "_bilingual"
SKIP_DIRS = {
    ".git",
    ".qoder",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "output",
}


def collect_pdfs(scan_dir: Path, recursive: bool) -> list[Path]:
    """Collect PDFs to convert, ignoring previous outputs and tooling directories."""
    pattern = "**/*" if recursive else "*"
    found: dict[Path, None] = {}
    for path in sorted(scan_dir.glob(pattern)):
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        if OUTPUT_SUFFIX in path.stem.lower():
            continue
        parents = set(path.relative_to(scan_dir).parts[:-1])
        if parents & SKIP_DIRS or any(part.startswith(".") for part in parents):
            continue
        found[path] = None
    return list(found)


def existing_output(pdf: Path) -> Path | None:
    """Return a previously rendered bilingual file for this PDF, if any."""
    for ext in (".html", ".md"):
        candidate = pdf.with_name(f"{pdf.stem}{OUTPUT_SUFFIX}{ext}")
        if candidate.exists():
            return candidate
    return None


def prompt_target() -> str:
    if not sys.stdin.isatty():
        return DEFAULT_TARGET
    try:
        answer = input(f"目标语言代码 [{DEFAULT_TARGET}]: ").strip()
    except EOFError:
        return DEFAULT_TARGET
    return answer or DEFAULT_TARGET


def pause(enabled: bool) -> None:
    if not enabled or not sys.stdin.isatty():
        return
    try:
        input("\n按回车键退出...")
    except EOFError:
        pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="one_click_translate",
        description=(
            "不带参数运行：把本脚本所在文件夹内的所有 PDF 转换为双语文档。"
            "带 -i 运行：只转换指定文档。"
        ),
    )

    parser.add_argument(
        "-i",
        "--input",
        default=None,
        help="源文档路径（pdf/docx/pptx/md/html/图片）；省略则批量扫描脚本所在文件夹",
    )
    parser.add_argument(
        "-t",
        "--target",
        default=None,
        help=f"目标语言代码（批量模式默认询问，回车即 {DEFAULT_TARGET}）",
    )
    parser.add_argument("-s", "--source", default=None, help="源语言代码（默认自动检测）")
    parser.add_argument("-o", "--output", default=None, help="输出路径或目录")

    parser.add_argument("--engine", choices=["google", "openai"], default=None)
    parser.add_argument("-google", "--google", action="store_true", help="使用谷歌翻译 v2（默认）")
    parser.add_argument("-openai", "--openai", action="store_true", help="使用 OpenAI 兼容 LLM")

    parser.add_argument("--google-api-key", default=None, help="或设置 GOOGLE_API_KEY 环境变量")
    parser.add_argument("--llm-base-url", default=None, help="或设置 OPENAI_BASE_URL 环境变量")
    parser.add_argument("--llm-model", default=None, help="或设置 OPENAI_MODEL 环境变量")
    parser.add_argument("--llm-api-key", default=None, help="或设置 OPENAI_API_KEY 环境变量")

    parser.add_argument(
        "-pdf", "--pdf", action="store_true", help="额外输出 A4 PDF（需 playwright）"
    )

    parser.add_argument("--mineru-mode", choices=["auto", "flash", "extract"], default="auto")
    parser.add_argument("--token", default=None, help="MinerU token（或 MINERU_TOKEN 环境变量）")
    parser.add_argument("--model", choices=["pipeline", "vlm"], default="pipeline")
    parser.add_argument("--lang", default="ch", help="MinerU 文档语言（默认 ch）")
    parser.add_argument("--pages", default=None, help="MinerU 页码范围，如 1-10")

    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("-r", "--recursive", action="store_true", help="批量模式下递归扫描子文件夹")
    parser.add_argument("--force", action="store_true", help="批量模式下重新翻译已有输出")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("-q", "--quiet", action="store_true")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument("--no-pause", action="store_true", help="结束后不等待回车")

    return parser


def resolve_engine(args: argparse.Namespace) -> int | None:
    """Apply the mutually exclusive -google/-openai flags. Returns an exit code on error."""
    if args.google and args.openai:
        sys.stderr.write("错误：-google 与 -openai 不能同时指定。\n")
        return 2
    if args.openai:
        args.engine = "openai"
    elif args.google or args.engine is None:
        args.engine = "google"
    return None


def run_batch(args: argparse.Namespace, scan_dir: Path) -> int:
    pdfs = collect_pdfs(scan_dir, args.recursive)
    if not pdfs:
        print(f"在 {scan_dir} 没有找到需要转换的 PDF。")
        return 0

    target = args.target or prompt_target()
    args.target = target
    print(f"扫描目录：{scan_dir}")
    print(f"待转换 PDF：{len(pdfs)} 个，目标语言：{target}\n")

    done: list[Path] = []
    skipped: list[Path] = []
    failed: list[tuple[Path, str]] = []

    for index, pdf in enumerate(pdfs, start=1):
        print(f"[{index}/{len(pdfs)}] {pdf.name}")
        previous = existing_output(pdf)
        if previous and not args.force:
            print(f"    已有译文，跳过（--force 可重新翻译）：{previous.name}")
            skipped.append(pdf)
            continue
        per_file = argparse.Namespace(**{**vars(args), "input": str(pdf), "output": None})
        try:
            result = run(per_file)
        except Exception as exc:
            print(f"    失败：{exc}")
            failed.append((pdf, str(exc)))
            continue
        print(f"    完成 -> {result['output_path']}")
        done.append(Path(result["output_path"]))

    print("\n" + "=" * 60)
    print(f"成功 {len(done)} 个，跳过 {len(skipped)} 个，失败 {len(failed)} 个")
    for path in done:
        print(f"  OK   {path}")
    for path, error in failed:
        print(f"  FAIL {path.name}: {error}")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    error = resolve_engine(args)
    if error is not None:
        return error

    if args.input and not args.target:
        sys.stderr.write("错误：单文档模式需要 -t/--target 指定目标语言。\n")
        return 2

    try:
        if args.input:
            result = run(args)
            print_result(result, as_json=args.json)
            code = 0
        else:
            code = run_batch(args, SCRIPT_DIR)
    except KeyboardInterrupt:
        print("\n已取消。")
        code = 130
    except Exception as exc:
        if args.verbose:
            import traceback

            traceback.print_exc(file=sys.stderr)
        else:
            sys.stderr.write(f"错误：{exc}\n")
        code = 1

    pause(not args.no_pause)
    return code


if __name__ == "__main__":
    sys.exit(main())
