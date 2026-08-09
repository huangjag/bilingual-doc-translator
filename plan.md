# 双语文档翻译器 — 后端 CLI 实施计划

## Context（为什么这样设计）
项目拆分为**前端 + 后端**，本仓库**只做后端**（前端 UI 后续单独立项）。  
后端是一个纯 CLI 工具，所有选项通过命令行参数传递，**不依赖 config.yaml**。

目标产物：把源文档经 MinerU 解析后，逐块翻译并按**上下段段对照**输出双语 md/html（可选 PDF），
尽量保留原格式（标题/列表/表格/图片/公式）。

## 已确认决策汇总
- 后端范围：仅后端，无前端/交互 UI 代码；未来前端通过**子进程调用 CLI 传参**驱动，核心亦可 import。
- 配置来源：**仅 CLI 参数**（+ 部分环境变量作 fallback），无 config.yaml。
- 引擎：`-google`（谷歌 v2）/`-openai`（OpenAI 兼容 LLM）；注册表式，便于扩展。
- 输出：格式跟随提取模式（md/html）；`-pdf` 追加 A4 PDF。
- 复用资产：`dev_doc/google_translate_v2_api.md`、`dev_doc/mineru_api.md`、`dev_doc/Translation.kt`
  （翻译提示词）、`dev_doc/OcrPrompt.kt`（预留 OCR）、`dev_doc/test_gtranslate_v3.py`（谷歌调用参考）、
  `example/*`（解析/渲染夹具）。

## 目录结构（src 布局）
```
bilingual-doc-translator/
├── pyproject.toml                  # 依赖 + console_scripts 入口
├── .gitignore
├── src/bilingual_translator/
│   ├── __init__.py
│   ├── __main__.py                 # 支持 `python -m bilingual_translator`
│   ├── cli.py                      # argparse 入口 + 参数校验
│   ├── api.py                      # 可 import 核心：run(args) 编排全流程
│   ├── extract.py                  # 子进程封装 mineru-open-api；token 检测与模式选择
│   ├── blocks.py                   # Block 数据模型
│   ├── parse.py                    # md/html → list[Block]（+ 内联保护）
│   ├── mask.py                     # 内联占位符保护/还原（公式/图片/链接/代码）
│   ├── translate.py                # 调度：分片/并发/重试/按序回填
│   ├── engines/
│   │   ├── __init__.py             # 注册表：register()/get_engine()
│   │   ├── base.py                 # TranslationEngine 抽象接口
│   │   ├── google_v2.py            # 谷歌 v2（REST+API Key / client lib+服务账号）
│   │   └── openai_llm.py           # OpenAI 兼容；prompt 取自 Translation.kt
│   ├── prompts.py                  # 内置提示词（源自 Translation.kt / OcrPrompt.kt）
│   ├── render_md.py                # list[Block] → 双语 md（上下对照）
│   ├── render_html.py              # list[Block] → 双语 html（.src/.tgt + CSS）
│   ├── pdf.py                      # html→PDF（A4）；md 先转 html 再转 PDF
│   └── io_utils.py                 # 路径/编码/凭证/JSON 结果输出
├── tests/                          # 用 example/ 做 parse/render 夹具
├── dev_doc/                        # 已有文档 + 凭证（忽略密钥）
└── example/                        # 已有 MinerU 输出
```

### 关键"接缝"：api.py
`api.py` 中的 `run(args: argparse.Namespace)` 接收已解析的参数。它既可被 `cli.py` 调用，
也可被未来前端通过 **subprocess** 调用（传 argv），或通过 **import**（传 namespace/dict）。
这样 CLI 子进程调用（现在）与 import / 未来 HTTP / 未来 UI（以后）共用一套核心。

## 配置：仅 CLI 参数

无 config.yaml。所有行为通过 CLI 参数控制，密钥通过参数或环境变量传入。

| 参数 | 说明 | 必填 | 默认 |
|------|------|------|------|
| `-i/--input` | 源文档路径（pdf/docx/pptx/md/html/图片） | 是 | — |
| `-o/--output` | 输出路径 | 否 | 输入文件名 + `_bilingual` |
| `-t/--target` | 目标语言代码（ISO-639，如 `zh`/`en`/`es`） | 是 | — |
| `-s/--source` | 源语言代码 | 否 | 空=自动检测 |
| `-google` / `--engine google` | 使用谷歌翻译 v2 | 互斥 | 默认 |
| `-openai` / `--engine openai` | 使用 OpenAI 兼容 LLM | 互斥 | — |
| `--google-api-key` | 谷歌 API Key | 按需 | 或 `GOOGLE_APPLICATION_CREDENTIALS` |
| `--llm-base-url` | LLM 端点 | 按需 | — |
| `--llm-model` | LLM 模型名 | 按需 | — |
| `--llm-api-key` | LLM API Key | 按需 | — |
| `-pdf` | 追加 A4 PDF 输出 | 否 | 否 |
| `--mineru-mode` | auto / flash / extract | 否 | auto |
| `--token` | MinerU token | 按需 | 或 `MINERU_TOKEN` 环境变量 |
| `--model` | MinerU extract 模型（pipeline / vlm） | 否 | pipeline |
| `--lang` | MinerU 语言参数 | 否 | ch |
| `--pages` | MinerU 页码范围 | 否 | 全部 |
| `--concurrency` | 翻译并发数 | 否 | 4 |
| `-v/--verbose` | 详细日志 | 否 | 否 |
| `-q/--quiet` | 安静模式（仅输出结果） | 否 | 否 |
| `--json` | stdout 输出 JSON 结果 | 否 | 否 |

## CLI 设计（单命令 + 参数；输入类型自动决定阶段）
入口：`bilingual-translator [flags]` 或 `python -m bilingual_translator [flags]`
- 若 `-i` 是源文档（pdf/docx/pptx/图片）→ 先跑 MinerU 再翻译渲染；
   若 `-i` 已是 `.md/.html` → 跳过 MinerU 直接翻译渲染（便于用 `example/` 测试）。
- 约定：stdout=结果（`--json` 时为 JSON：输出路径/模式/引擎/块数/检测语言/是否生成 PDF），
  stderr=日志/进度；退出码区分成功/失败；**全程非交互**，缺必填参数即报错退出。
- 单破折号长选项（`-google/-openai/-pdf`）按用户要求提供；同时接受 `--google` 等别名。

## MinerU 模式自动选择（extract.py）
- token 解析优先级：`--token` > `MINERU_TOKEN` 环境变量 > `~/.mineru/config.yaml`。
- `--mineru-mode auto`（默认）：有 token → `extract -f html`；无 token → `flash-extract`（md）并**告警**：
  "建议添加 token，无 token 的解析有可能格式不完整"。
- 可用 `--mineru-mode flash|extract` 强制。子进程调用 `mineru-open-api`；含空格路径加引号；
  超 10MB/20 页或 429 时提示切 `extract`。中间产物存 `output/<name>/`。

## 翻译引擎（注册表，可扩展）
- `engines/base.py`：`class TranslationEngine` → `translate(texts: list[str], *, source, target) -> list[str]`。
- `engines/__init__.py`：`register(name)` 装饰器 + `get_engine(name, args)`。新增服务=新模块+注册（+可选 flag）。
- `google_v2.py`：优先 **API Key + REST**（`requests` POST `.../language/translate/v2`，`format=html`，
  单请求 ≤128，解析 `data.translations[]`，无需 gRPC）；或**服务账号**走 `google-cloud-translate` v2 client。
- `openai_llm.py`：`openai` SDK（`OpenAI(base_url, api_key)` + `chat.completions`）；提示词默认取
  `prompts.py` 的 `DEFAULT_TRANSLATION_PROMPT`（源自 `dev_doc/Translation.kt`，占位 `{target_lang}`/`{source_text}`）。
- `prompts.py`：内置翻译提示词（Translation.kt）；并预置 `DEFAULT_OCR_PROMPT`（OcrPrompt.kt）供未来 OCR 引擎。

## 结构完整性与并发（translate.py）——核心保证
**结构完整性（三层兜底）**
1. **分块隔离**：文档解析成 `Block` 列表，仅 `heading/paragraph/list_item` 标 `translatable=True`；
   `table/image/独立公式/code` 标 `translatable=False`，**原样透传，绝不进翻译引擎**。
2. **内联占位符保护（mask.py）**：可译块内部的行内公式（MathML/`$...$`）、图片、链接、行内代码，
   翻译前替换为哨兵占位符（如 `⟦M0⟧`），翻译完成后**按序还原**——防止引擎改写公式/URL/链接。
   对 google 与 openai、md 与 html **统一生效**。
3. **按序回填 + 骨架重建**：译文按 Block 索引回填，`render_*` 以“原块 → 译块”重建，原结构骨架天然保留、
   结构块只输出一次。

**并发（保序）**
- **谷歌 v2**：单请求打包 ≤128 段（数组批量）；多批之间用**有界线程池**（`--concurrency`）并发。
- **LLM/openai**：按块或小批，有界并发（`--concurrency` 限 `max_workers`），结果**按索引回填保序**（完成先后不影响顺序）。
- **重试 + 退避**：请求失败指数退避重试；尊重配额/限流（谷歌 128/req、LLM RPM）。并发上限默认 4。

## 解析 + 内联保护 + 渲染（基于 example 真实结构）
真实结构要点（已核查 `example/`）：
- HTML：`<h1/h2 id=...>`、`<p>`(含 `<sup>`/`<a>`)、`<ul>`/`<ol type/start>`；**公式为 MathML**
  `<math ...><annotation encoding="application/x-tex">…</annotation></math>`；含 `<img>`/`<table>`。
- MD：`#`/`##`；**行内 LaTeX** `$...$`；图片 `![image](https://cdn-mineru…jpg)`；管道表格 `| … |`。

- **blocks.py**：`Block(type, text, attrs, translatable, translated)`；
  type ∈ heading/paragraph/list_item/table/image/math/code/raw。
- **parse.py**：HTML 用 `beautifulsoup4` 遍历 `<body>`，块级→Block；MD 逐行/块切分。
  结构块（table/image/独立 math/code）标记 `translatable=False` 原样保留。
- **mask.py（内联保护，关键）**：翻译前把块内**行内公式（MathML/`$...$`）、图片、链接、行内代码**替换为
  哨兵占位符（如 `⟦M0⟧`），翻译后再还原。对 google 与 openai、md 与 html **统一生效**，避免公式/链接被破坏。
- **render_md.py**：原文块后紧跟译文块（上下对照）。段落=原段+译段；标题=保留原标题行 + 其下译文（强调行，
  不再生成新标题以免重复 TOC）；列表项=原项 + 其下译文。结构块原样输出一次。
- **render_html.py**：原文元素（`.src`）下渲染译文元素（`.tgt`，灰字小字）；结构块输出一次；
  保留 MinerU 原 `<style>` 并追加对照 CSS；输出完整可打开的 HTML。

## PDF 输出（pdf.py，A4）
- 采用 **Playwright（无头 Chromium）** 做 HTML→PDF：`page.pdf(format="A4", print_background=True)`，
  对 MinerU 复杂 CSS/MathML 兼容最好，跨平台（Windows 友好，仅需 `playwright install chromium`）。
- md 输出走 md→html（`markdown` 库，启用表格扩展）→ 复用 HTML→PDF。
- 远程图片（cdn-mineru URL）在打印时联网加载；A4 固定。
- 备选：WeasyPrint 更轻，但 Windows 需 Pango/GTK 原生依赖，故不作默认。

## 依赖（pyproject.toml）
- 必装：`requests`（谷歌 REST）、`beautifulsoup4`（HTML 解析）、`markdown`（md→html for PDF）。
- 可选/按引擎：`openai`（LLM）、`google-cloud-translate`（服务账号路径）、`playwright`（`-pdf`）。
- 入口：`console_scripts: bilingual-translator = bilingual_translator.cli:main`。
- 外部命令：`mineru-open-api`（`npm i -g mineru-open-api`），非 Python 依赖。

## 安全
- `.gitignore` 排除：`dev_doc/*.json`、`dev_doc/auth.txt`、`output/`、`__pycache__/`、`*.pyc`、
  `build/`、`dist/`、`.venv/`。
- 密钥只经 CLI 参数或环境变量读取，绝不硬编码、绝不提交；日志中对 key 打码。

## 验证
- 用 `example/` 的 html 与 md 直接跑 parse→translate→render（跳过 MinerU），核对：标题/段落/列表对照正确；
  MathML/`$...$`、图片、表格**未被翻译且结构完整**；输出 md/html 可正常打开。
- 谷歌 v2 用 `dev_doc` 凭证（API Key 或服务账号）实测一小段。
- 并发：多块文档验证顺序回填正确、无错位；限流/失败重试生效。
- `-pdf`：生成 A4 PDF，检查排版与公式渲染。
- 前端子进程视角：验证非交互、退出码、`--json` 输出结构。

## 交付顺序
1. `.gitignore` + `pyproject.toml` + 包骨架（`__init__`/`__main__`/`cli.py`/`api.py`）。
2. `blocks.py` + `parse.py` + `mask.py`（内联保护），用 `example/` 测。
3. `engines/base.py` + `engines/__init__.py`（注册表）+ `google_v2.py` + `prompts.py`。
4. `translate.py`（分片/并发/保序）+ `render_md.py` + `render_html.py`，`example/` 上端到端（谷歌，md 与 html 两路）。
5. `extract.py`（MinerU 子进程 + token 检测/模式选择）+ `api.py` + `cli.py` 完整（含输入类型自动分流）。
6. `pdf.py`（`-pdf`，A4）。
7. `engines/openai_llm.py`（用 Translation.kt 提示词）。
8. 真实文档端到端（有/无 token 两种），调 CSS 与对照样式。

## 关键待建/复用文件
- 新建：`src/bilingual_translator/*`、`.gitignore`、`pyproject.toml`。
- 复用：`dev_doc/google_translate_v2_api.md`（谷歌 v2 请求/响应）、`dev_doc/mineru_api.md`（模式/命令）、
  `dev_doc/Translation.kt`（提示词）、`dev_doc/OcrPrompt.kt`（预留）、`dev_doc/test_gtranslate_v3.py`（调用参考）、
  `example/*`（夹具）。
