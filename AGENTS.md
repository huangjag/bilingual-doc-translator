# AGENTS.md

This file provides guidance to the AI agent when working with code in this repository.

## What this repo is
Bilingual document translator: convert a document into a bilingual version containing
original text + translation while preserving the original format (see `README.md`).

The entire tool is **one file**: `one_click_translate.py` (~2000 lines). There is no package,
no `src/`, no `pyproject.toml` and no test suite — the former `src/bilingual_translator/`
package was inlined into that single file. The pre-merge layout is still in git history if you
need to compare or resurrect a module: `git show bb30226:src/bilingual_translator/api.py`.

Also here: `make_requirements.py` (regenerates the dependency lock), `requirements.txt`,
`ruff.toml`, and `dev_auth/` (credentials, gitignored).

## Running it
- No arguments → **batch mode**: converts every PDF sitting next to the script, prompts for the
  target language (Enter = `zh`), skips inputs that already have a `_bilingual` output, and
  isolates per-file failures so one bad document does not abort the run.
- `-i FILE -t LANG` → **single-document mode** (pdf/docx/pptx/md/html/image). `--help` lists
  every flag; `main(argv)` is importable and returns an exit code.
- Interpreter: `.venv\Scripts\python.exe`. That venv was created by **uv and has no pip** —
  manage it with `uv pip install/uninstall --python .venv\Scripts\python.exe ...`.
  The system interpreter lacks the third-party deps, so the script re-executes itself under the
  venv when a top-level import fails; that is expected, not a bug.
- Dependencies are locked in `requirements.txt`; refresh with `python make_requirements.py`
  (it reads `*.dist-info` metadata and resolves the closure from the top-level imports, because
  there is no `pip freeze` available).

## Structure inside the single file
Sections are separated by banner comments and **must stay in dependency order**, since
module-level code (engine registration) runs top to bottom:

header (stdlib + guarded third-party imports, venv re-exec, base-dir discovery) → io utils →
`Block` model → inline mask → prompts → engine base + registry → `google_v2` → `openai_llm` →
parse (md/html → blocks) → translate (batching, bounded concurrency, in-order refill) →
render_md → render_html → pdf → extract (MinerU) → `run()` orchestration → CLI / batch mode.

Nothing depends on the current working directory: MinerU intermediates go to
`<source dir>/output/<stem>_<timestamp>/`, outputs land next to the source document, and
credentials are resolved from the script's own directory or `DEFAULT_BASE_DIR`
(override with `BILINGUAL_REPO`).

## External services
- **Extraction:** MinerU web API, called directly over HTTPS (no CLI subprocess). The token is
  read from `~/.mineru/config.yaml` and is already configured on this machine. With a token,
  `--mineru-mode auto` uses precision extract → HTML (best fidelity for tables/formulas);
  without one it falls back to the lightweight agent → Markdown and warns.
- **Translation:** Google Translate **v2 Basic** is the default engine (REST + API key, or a
  credential file via the google-cloud-translate client). Second engine: any OpenAI-compatible
  LLM using the built-in `DEFAULT_TRANSLATION_PROMPT`.
- Structural blocks (tables, images, standalone math, code) are never sent to an engine; inline
  math/images/links/code are masked to sentinels before translation and restored in order after.

## Security — important
- `dev_auth/` holds a **live Google private key JSON** plus `auth.txt` (`PROJECT_ID`,
  `CREDENTIALS_PATH`). The folder is gitignored — never git-add/commit anything from it, never
  copy credentials elsewhere in the repo, and never print key contents.
- A PreToolUse hook **blocks any git add/commit/stage command whose text mentions the credential
  folder or key file**. Keep those words out of commit messages and out of commands that also
  stage files; run verification greps as a separate command.
- The `.qoder/skills/run-spike` skill is obsolete: the v3 spike script it pointed at has been
  deleted. Do not invoke it.

## Conventions
- Lint/format with `ruff` (config: `ruff.toml`, line-length 100, rules `E,F,W,I,UP,B`).
  A PostToolUse hook auto-formats edited `.py` files.
- User-facing strings (CLI help, progress, errors) are Chinese; identifiers, docstrings and log
  messages stay English.
- Windows environment. When reading source documents, prefer the built-in PDF reader for PDFs
  and MinerU for PPT/PPTX, DOC/DOCX, XLS/XLSX.
