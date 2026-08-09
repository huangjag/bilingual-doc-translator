---
name: run-spike
description: Run the Google Translate v3 spike script (dev_doc/test_gtranslate_v3.py) correctly and non-interactively. Use when the user wants to test translation, verify Google Cloud credentials work, or translate a text file/snippet via the spike.
---

Run the translation spike script without hanging on its interactive prompts.

## Usage

Text file (`$ARGUMENTS` may contain a file path and/or target language):

```bash
echo | python "dev_doc/test_gtranslate_v3.py" -f "<textfile>" -t <target-lang>
```

Inline text:

```bash
echo | python "dev_doc/test_gtranslate_v3.py" -x "<text to translate>" -t <target-lang>
```

## Rules

- **Always** pass `-t <target>` plus either `-f <file>` or `-x <text>`. If any are
  missing, the script blocks on `input()` prompts.
- **Always** pipe stdin (`echo | ...`): the script ends with
  `input("Press Enter to exit...")` and will hang otherwise.
- Optional `-s <source-lang>`; omit for auto-detect.
- Target codes: `zh`, `en`, `es`, etc.
- Credentials are hardcoded: key at `dev_auth/project-064d04c4-134b-43a8-abf-2cb84d3b4047.json`.
  If the script exits with "Credentials file not found", check `dev_auth/` — do not
  print or copy the key.
- If `google.cloud` import fails: `pip install --upgrade google-cloud-translate`.
- Sample input: `dev_doc/translation_text_target_zh.txt` contains prior sample output.
