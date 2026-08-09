# AGENTS.md

This file provides guidance to the AI agent when working with code in this repository.

## What this repo is
Bilingual document translator: convert a document into a bilingual version containing
original text + translation while preserving the original format (see `README.md`).
Prototype stage — only `README.md` is git-tracked. `plan.md` (Chinese) is the
implementation plan for the real CLI (`src/bilingual_translator/`, not built yet);
follow it for architecture, module layout, and CLI args. Reference material lives in
`dev_doc/`; credentials live in `dev_auth/` (gitignored).

## Implementation direction
- **Translation engine (production):** Google Translate **v2 Basic REST API + API key**
  per `plan.md` — NOT the v3 client library. API reference: `dev_doc/google_translate_v2_api.md`.
  Second engine: OpenAI-compatible LLM using the prompt in `dev_doc/Translation.kt`.
- **`dev_doc/test_gtranslate_v3.py` is a reference-only spike** (v3 Advanced, gRPC,
  service account). Don't extend it into production code. Gotchas if running it:
  - It sets `GRPC_DNS_RESOLVER=native` — required on Windows or gRPC DNS can hang.
  - It ends with `input("Press Enter to exit...")` and falls back to interactive
    prompts — always pass `-f`/`-x` and `-t`, and pipe stdin (e.g. `echo | python ...`).
- **Document extraction:** MinerU via `mineru-open-api` CLI. Already installed &
  configured — use the `mineru` skill; skip its install/auth steps.
  API reference: `dev_doc/MinerU-api.md`.

## Security — important
- `dev_auth/` holds a **live service-account private key**
  (`project-064d04c4-134b-43a8-abf-2cb84d3b4047.json`) and `auth.txt`
  (`PROJECT_ID`, `CREDENTIALS_PATH`). The whole folder is gitignored — never
  git-add/commit anything from it, never copy credentials elsewhere in the repo,
  and never print key contents.

## Conventions
- Lint/format with `ruff` (config: `ruff.toml`; `dev_doc/`, `dev_auth/`, `example/`,
  `output/` are excluded). A PostToolUse hook auto-formats edited `.py` files.
- Windows environment. Quote paths with spaces when passing to CLIs, e.g.
  `mineru-open-api flash-extract "E:\path\with space\file.pdf"`.
- For reading source documents: try the model's built-in PDF reading first, then MinerU,
  then other doc-reading skills. For PPT/PPTX, DOC/DOCX, XLS/XLSX, prefer MinerU.
