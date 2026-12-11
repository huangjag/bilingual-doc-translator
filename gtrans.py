#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gtrans.py —— agent 可直接调用的轻量翻译工具（Google Translate v2）。

三种输入：命令行文字 / --file / stdin
三种输出：stdout / --output 文件 / --json

示例
    python gtrans.py -t zh "こんにちは"
    python gtrans.py -t zh -f novel.txt -o novel.zh.txt
    Get-Content a.txt -Raw | python gtrans.py -t zh
    python gtrans.py -t zh --json -f a.html

关于 format 与 <br>（实测结论，2026-11）
    Google 的 format 描述的是**输入**文本类型：html 表示按 HTML 解析，
    标签本身不会被翻译。但它并不保证标签"数量守恒"：

      <br>          普通写法            实测保留（含 <br><br>）
      <br/> <br />  自闭合写法          实测会被整个吞掉
      极短片段       单字/单假名分行      实测会被合并，标签随之丢失

    因此本工具的做法是：
      1. 发送前把 <br/> <br /> 统一成 <br>（把最大的一个坑填掉）
      2. 收到译文后比对 <br> 数量
      3. 数量不符时才启用占位符重译，仍不行再降级为逐行翻译
    正常内容（整段对白）走第 1 步就够了，不做多余的改写。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REEXEC_FLAG = "GTRANS_REEXECED"
MAX_CHARS = 4500

BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
TOKEN_RE = re.compile(r"⟦\s*B\s*(\d+)\s*⟧", re.IGNORECASE)


def _reexec_under_venv() -> None:
    """当前解释器缺依赖时，改用仓库 .venv 重跑本脚本（只触发一次）。"""
    rel = Path("Scripts") / "python.exe" if os.name == "nt" else Path("bin") / "python"
    interpreter = HERE / ".venv" / rel
    if interpreter.exists() and not os.environ.get(REEXEC_FLAG):
        env = {**os.environ, REEXEC_FLAG: "1"}
        argv = [str(interpreter), str(Path(__file__).resolve()), *sys.argv[1:]]
        sys.exit(subprocess.call(argv, env=env))


for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001 - 老终端不支持就算了
        pass

try:
    import markdown  # noqa: F401
    import openai  # noqa: F401
    import requests  # noqa: F401
    from bs4 import BeautifulSoup  # noqa: F401
except ImportError:
    _reexec_under_venv()
    raise SystemExit("缺少依赖。请执行：pip install -r requirements.txt")

sys.path.insert(0, str(HERE))
from one_click_translate import GoogleV2Engine, logger, setup_logging  # noqa: E402


# ---------------------------------------------------------------- 文件读取


def read_text(path: str | Path) -> str:
    """读文本，依次尝试 utf-8-sig / utf-8 / cp932 / gb18030。"""
    raw = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp932", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- <br> 处理


def normalize_br(text: str) -> str:
    """<br/> <br /> <BR> 一律统一成 <br>。"""
    return BR_RE.sub("<br>", text)


def _mask_br(text: str) -> tuple[str, list[str]]:
    tokens: list[str] = []

    def repl(_match: re.Match) -> str:
        tokens.append("<br>")
        return "⟦B%d⟧" % (len(tokens) - 1)

    return BR_RE.sub(repl, text), tokens


def _unmask_br(text: str, tokens: list[str]) -> str:
    """还原占位符，容忍翻译引擎插入的空格与大小写变化。"""

    def repl(match: re.Match) -> str:
        index = int(match.group(1))
        return tokens[index] if 0 <= index < len(tokens) else match.group(0)

    return TOKEN_RE.sub(repl, text)


# ---------------------------------------------------------------- 翻译


def _translate_one(
    engine: GoogleV2Engine,
    text: str,
    *,
    source: str | None,
    target: str,
    fmt: str,
    br_guard: bool,
) -> str:
    text = normalize_br(text)
    if not text.strip():
        return text

    expected = text.count("<br>")

    translated = normalize_br(
        engine.translate([text], source=source, target=target, format_=fmt)[0]
    )
    if not br_guard or expected == 0 or translated.count("<br>") == expected:
        return translated

    # 第二级：占位符重译
    masked, tokens = _mask_br(text)
    restored = _unmask_br(
        engine.translate([masked], source=source, target=target, format_=fmt)[0], tokens
    )
    if restored.count("<br>") == expected:
        logger.warning("Google 丢失了换行，已用占位符重译恢复：%d 处", expected)
        return restored

    # 第三级：逐行翻译后自行拼接
    logger.warning(
        "占位符也未能保住换行（期望 %d / 实际 %d），改为逐行翻译。",
        expected,
        restored.count("<br>"),
    )
    lines = BR_RE.split(text)
    return "<br>".join(
        engine.translate(lines, source=source, target=target, format_="text")
    )


def _split_chunks(text: str, limit: int = MAX_CHARS) -> list[str]:
    """按行切块，尽量不把一行劈开。"""
    chunks: list[str] = []
    current: list[str] = []
    size = 0

    for line in text.split("\n"):
        if len(line) > limit:
            if current:
                chunks.append("\n".join(current))
                current, size = [], 0
            for start in range(0, len(line), limit):
                chunks.append(line[start : start + limit])
            continue

        if size + len(line) + 1 > limit and current:
            chunks.append("\n".join(current))
            current, size = [], 0

        current.append(line)
        size += len(line) + 1

    if current:
        chunks.append("\n".join(current))
    return chunks or [""]


def translate_text(
    engine: GoogleV2Engine,
    text: str,
    *,
    source: str | None = None,
    target: str = "zh",
    fmt: str = "html",
    br_guard: bool = True,
) -> str:
    """翻译一段文字。长文本自动分块，块间以换行拼接。"""
    if len(text) <= MAX_CHARS:
        return _translate_one(
            engine, text, source=source, target=target, fmt=fmt, br_guard=br_guard
        )

    return "\n".join(
        _translate_one(engine, chunk, source=source, target=target, fmt=fmt, br_guard=br_guard)
        for chunk in _split_chunks(text)
    )


def translate_file(
    src: str | Path,
    dst: str | Path | None = None,
    *,
    source: str | None = None,
    target: str = "zh",
    fmt: str = "html",
    br_guard: bool = True,
) -> str:
    """翻译文件；给出 dst 时同时落盘。可直接被别的脚本 import。"""
    engine = GoogleV2Engine()
    text = read_text(src)
    result = translate_text(
        engine, text, source=source, target=target, fmt=fmt, br_guard=br_guard
    )
    if dst is not None:
        Path(dst).write_text(result, encoding="utf-8")
    return result


# ---------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gtrans",
        description="轻量翻译工具：命令行文字 / 文件 / stdin  ->  stdout / 文件 / JSON",
        epilog=(
            "示例：\n"
            "  gtrans -t zh \"こんにちは\"\n"
            "  gtrans -t zh -f novel.txt -o novel.zh.txt\n"
            "  gtrans -t zh --json -f a.html\n"
            "  cat a.txt | gtrans -t zh\n"
            "\n"
            "--format 描述的是输入文本的类型：\n"
            "  html（默认）  按 HTML 解析，<br> <b> 等标签不会被翻译\n"
            "  text          按纯文本处理，标签会被当成普通字符"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("text", nargs="*", help="要翻译的文字；省略时读 --file 或 stdin")
    parser.add_argument("-t", "--target", default="zh", help="目标语言，默认 zh")
    parser.add_argument("-s", "--source", default=None, help="源语言，省略则自动检测")
    parser.add_argument("-f", "--file", help="从文件读取（自动识别 utf-8 / cp932 / gb18030）")
    parser.add_argument("-o", "--output", help="写入文件；省略则输出到 stdout")
    parser.add_argument(
        "--format",
        choices=("html", "text"),
        default="html",
        help="输入文本类型。html 会保护标签不被翻译（默认）",
    )
    parser.add_argument(
        "--no-br-guard",
        action="store_true",
        help="关闭 <br> 数量校验（只做 <br/> -> <br> 归一化）",
    )
    parser.add_argument("--json", action="store_true", help="以单个 JSON 对象输出到 stdout")
    parser.add_argument("-q", "--quiet", action="store_true", help="不打印诊断信息")
    parser.add_argument("-v", "--verbose", action="store_true", help="打印调试信息")
    return parser


def _read_input(args: argparse.Namespace, parser: argparse.ArgumentParser) -> str:
    if args.text:
        return " ".join(args.text)
    if args.file:
        return read_text(args.file)
    if not sys.stdin.isatty():
        return sys.stdin.read()
    parser.error("没有输入：请给出文字、用 --file 指定文件，或通过管道喂入")
    return ""  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging(verbose=args.verbose, quiet=args.quiet or args.json)

    source_text = _read_input(args, parser)
    if not source_text.strip():
        message = "输入为空"
        if args.json:
            print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
        else:
            print(message, file=sys.stderr)
        return 1

    try:
        engine = GoogleV2Engine()
        result = translate_text(
            engine,
            source_text,
            source=args.source,
            target=args.target,
            fmt=args.format,
            br_guard=not args.no_br_guard,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 边界统一转成错误码
        detail = "%s: %s" % (type(exc).__name__, exc)
        if args.json:
            print(json.dumps({"ok": False, "error": detail}, ensure_ascii=False))
        else:
            print("翻译失败：" + detail, file=sys.stderr)
        return 1

    written: str | None = None
    if args.output:
        Path(args.output).write_text(result, encoding="utf-8")
        written = str(Path(args.output).resolve())

    br_in = len(BR_RE.findall(normalize_br(source_text)))
    br_out = len(BR_RE.findall(result))

    if args.json:
        payload = {
            "ok": True,
            "source": engine.detected_source_lang or args.source,
            "target": args.target,
            "format": args.format,
            "chars_in": len(source_text),
            "chars_out": len(result),
            "br_in": br_in,
            "br_out": br_out,
            "output": written,
        }
        if written is None:
            payload["text"] = result
        print(json.dumps(payload, ensure_ascii=False))
    elif written is not None:
        if not args.quiet:
            print("已写入 %s（%d 字符，<br> %d -> %d）" % (written, len(result), br_in, br_out))
    else:
        sys.stdout.write(result)
        if not result.endswith("\n"):
            sys.stdout.write("\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
