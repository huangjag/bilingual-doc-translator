"""Test Google Cloud Translation API v3 (Advanced) with a service-account JSON key.

Requires:
  - google-cloud-translate installed: pip install --upgrade google-cloud-translate
  - Set GOOGLE_APPLICATION_CREDENTIALS to the path of your service-account JSON key.
  - Set GOOGLE_CLOUD_PROJECT to your project ID.

Per Google docs, source_language_code is OPTIONAL in v3 translateText. If you
leave it blank, the API auto-detects the source language. The default NMT model
is used automatically.
"""

import argparse
import os
import sys

os.environ["GRPC_DNS_RESOLVER"] = "native"

if sys.stdout.encoding != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from google.cloud import translate_v3

PROJECT_ID = "project-064d04c4-134b-43a8-abf"
LOCATION = "global"
CREDENTIALS_PATH = r"E:\GitHub\bilingual-doc-translator\dev_auth\project-064d04c4-134b-43a8-abf-2cb84d3b4047.json"
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = CREDENTIALS_PATH


def main() -> None:
    if not PROJECT_ID:
        raise SystemExit(
            "Set the GOOGLE_CLOUD_PROJECT environment variable to your project ID."
        )
    if not os.path.exists(CREDENTIALS_PATH):
        raise SystemExit(f"Credentials file not found at: {CREDENTIALS_PATH}")

    parser = argparse.ArgumentParser(
        description="Translate text using Google Cloud Translation API v3 (NMT)."
    )
    parser.add_argument("-f", "--file", help="Path to a text file to translate.")
    parser.add_argument("-t", "--target", help="Target language code (e.g. 'en', 'es', 'zh').")
    parser.add_argument(
        "-s", "--source", default="",
        help="Source language code (optional; auto-detected if omitted).",
    )
    parser.add_argument(
        "-x", "--text", help="Inline text to translate (alternative to -f)."
    )
    args = parser.parse_args()

    if args.file:
        text = open(args.file, encoding="utf-8").read().strip()
    elif args.text:
        text = args.text.strip()
    else:
        print("Enter the text to translate (end with a blank line):")
        lines = []
        while True:
            line = input()
            if line.strip() == "":
                break
            lines.append(line)
        text = "\n".join(lines).strip()

    if not text:
        raise SystemExit("No text provided.")

    target = args.target or input(
        "Enter the target language code (e.g. 'en', 'es', 'zh'): "
    ).strip()
    if not target:
        raise SystemExit("No target language provided.")

    source = args.source or ""
    if not args.source:
        if not args.file and not args.text:
            source = input(
                "Enter the source language code (leave blank to auto-detect): "
            ).strip()

    client = translate_v3.TranslationServiceClient()
    parent = f"projects/{PROJECT_ID}/locations/{LOCATION}"

    response = client.translate_text(
        contents=[text],
        parent=parent,
        mime_type="text/plain",
        target_language_code=target,
        source_language_code=source or None,
    )

    for translation in response.translations:
        print("\nTranslated text:", translation.translated_text)
        if translation.detected_language_code:
            print("Detected source language:", translation.detected_language_code)

    input("\nPress Enter to exit...")


if __name__ == "__main__":
    main()
