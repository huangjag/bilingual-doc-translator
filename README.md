# bilingual-doc-translator

把文档转成「原文 + 译文」上下对照的双语版本，尽量保留原格式（标题 / 列表 / 表格 / 公式 / 图片）。

Convert a document into a bilingual version containing the original text and its translation,
while trying to keep the original format.

整个工具就是**一个文件**：`one_click_translate.py`。

## 一键用法

1. 装依赖：`pip install -r requirements.txt`（本机 `.venv` 已装好）
2. 把 `one_click_translate.py` 复制到装满 PDF 的文件夹
3. 双击运行，或 `python one_click_translate.py`；按提示输入目标语言（直接回车 = `zh`）

结果写在每个 PDF 旁边：`<名字>_bilingual.html`；MinerU 的中间产物放在同目录的 `output/` 下。
已有译文的文件默认跳过（`--force` 重译），单个文件失败不影响其余文件，结束时打印汇总。

脚本会自动定位运行环境：先向上查找带 `.venv` 或 `dev_auth/` 的目录，找不到就用文件内的
`DEFAULT_BASE_DIR`（可用环境变量 `BILINGUAL_REPO` 覆盖）。当前解释器缺依赖时会自动改用该
`.venv` 重跑，所以双击也能用。

## 单文档模式与常用参数

| 参数 | 说明 |
| --- | --- |
| `-i/--input` | 只转换指定文档（pdf/docx/pptx/md/html/图片）；省略即批量扫描脚本所在文件夹 |
| `-t/--target` | 目标语言代码（批量模式省略时启动询问） |
| `-s/--source` | 源语言代码，省略则自动检测 |
| `-o/--output` | 输出路径或目录 |
| `-r/--recursive` | 批量模式递归扫描子文件夹 |
| `--force` | 批量模式下重新翻译已有输出 |
| `-google` / `-openai` | 翻译引擎，默认 google（Translate v2 Basic） |
| `-pdf` | 额外输出 A4 PDF，需 `pip install playwright && playwright install chromium` |
| `--mineru-mode` | `auto` / `flash` / `extract`；有 token 时 auto 走 extract（HTML，保真最好） |
| `--token` | MinerU token，也可放 `~/.mineru/config.yaml` 或 `MINERU_TOKEN` 环境变量 |
| `--concurrency` | 翻译并发数，默认 4 |
| `-v` / `-q` / `--json` / `--no-pause` | 详细日志 / 安静模式 / JSON 结果 / 结束不等待回车 |

## 处理流程

PDF → MinerU 解析（extract 出 HTML，flash 出 Markdown）→ 切成 Block（表格、图片、独立公式、
代码块不翻译，原样透传）→ 行内公式 / 图片 / 链接 / 行内代码替换为占位符保护 → 谷歌 v2 批量翻译
（每请求 ≤128 段，有界并发 + 指数退避重试）→ 按索引顺序回填 → 渲染为「原文块下紧跟译文块」的
对照文档。

## 凭证

- 谷歌翻译：`GOOGLE_API_KEY`，或 `GOOGLE_APPLICATION_CREDENTIALS`，或 `dev_auth/auth.txt` 中的
  `CREDENTIALS_PATH`。`dev_auth/` 已在 `.gitignore` 中，切勿提交。
- OpenAI 兼容 LLM：`--llm-base-url` / `--llm-model` / `--llm-api-key`，或对应环境变量。
- MinerU：`~/.mineru/config.yaml` 里的 `token`。

## 部署到别处

```bash
pip install -r requirements.txt
```

`requirements.txt` 由 `make_requirements.py` 生成：它读取项目 venv 的 `*.dist-info`，从顶层依赖
出发解析闭包并锁定实际版本（含传递依赖，不含 pytest / ruff 等开发工具）。换环境后重跑
`python make_requirements.py` 即可刷新。
