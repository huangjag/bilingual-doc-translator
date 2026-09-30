"""Google Translate v2 (Basic) engine implementation.

Supports both API Key (direct REST API) and Service Account credentials.
"""

import html
import logging
import os
import time
from pathlib import Path
from typing import Any

import requests

from bilingual_translator.engines.base import TranslationEngine
from bilingual_translator.io_utils import mask_secret

logger = logging.getLogger("bilingual_translator")

GOOGLE_V2_ENDPOINT = "https://translation.googleapis.com/language/translate/v2"
MAX_BATCH_SIZE = 128
MAX_RETRIES = 4
BASE_BACKOFF_SECONDS = 1.0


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
                # Try dev_auth/auth.txt fallback if present
                dev_auth_txt = Path("dev_auth/auth.txt")
                if dev_auth_txt.exists():
                    self._load_from_auth_txt(dev_auth_txt)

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


# Register engine in the global registry
from bilingual_translator.engines import register_engine  # noqa: E402

register_engine("google")(GoogleV2Engine)
