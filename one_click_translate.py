"""One-click batch translator: convert every PDF next to this script into a bilingual HTML.

Copy this file into any folder containing PDFs, then run it (double-click, or
`python one_click_translate.py`). Outputs are written next to each source PDF as
`<name>_bilingual.html`.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

# Where the bilingual-doc-translator repo lives. Used when this script is copied outside the
# repo; override with the BILINGUAL_REPO environment variable.
DEFAULT_REPO = Path(r"E:\GitHub\bilingual-doc-translator")

PACKAGE_MARKER = Path("src") / "bilingual_translator" / "__init__.py"
DEFAULT_TARGET = "zh"
CONCURRENCY = 4
OUTPUT_SUFFIX = "_bilingual"
REEXEC_FLAG = "BILINGUAL_ONE_CLICK_REEXECED"
SKIP_DIRS = {
    ".git",
    ".qoder",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "output",
}


def find_repo_root() -> Path | None:
    """Locate the repo that provides the bilingual_translator package."""
    env_repo = os.environ.get("BILINGUAL_REPO")
    if env_repo and (Path(env_repo) / PACKAGE_MARKER).exists():
        return Path(env_repo).resolve()

    here = Path(__file__).resolve().parent
    for candidate in (here, *here.parents):
        if (candidate / PACKAGE_MARKER).exists():
            return candidate

    if (DEFAULT_REPO / PACKAGE_MARKER).exists():
        return DEFAULT_REPO
    return None


def venv_python(repo_root: Path) -> Path | None:
    relative = Path("Scripts") / "python.exe" if os.name == "nt" else Path("bin") / "python"
    candidate = repo_root / ".venv" / relative
    return candidate if candidate.exists() else None


def load_run(repo_root: Path | None):
    """Import the pipeline entrypoint, re-running this script under the repo venv if needed."""
    if repo_root:
        sys.path.insert(0, str(repo_root / "src"))
    try:
        from bilingual_translator.api import run

        return run
    except ImportError as exc:
        interpreter = venv_python(repo_root) if repo_root else None
        if interpreter and not os.environ.get(REEXEC_FLAG):
            env = {**os.environ, REEXEC_FLAG: "1"}
            argv = [str(interpreter), str(Path(__file__).resolve()), *sys.argv[1:]]
            sys.exit(subprocess.call(argv, env=env))
        raise SystemExit(
            f"无法导入 bilingual_translator（{exc}）。\n"
            f"请把本脚本放在仓库内，或用 BILINGUAL_REPO 指定仓库路径；\n"
            f"也可以在该环境中执行：pip install -e {repo_root or '<仓库路径>'}"
        ) from exc


def collect_pdfs(scan_dir: Path, recursive: bool) -> list[Path]:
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="批量把本脚本所在文件夹内的 PDF 转换为双语 HTML。",
    )
    parser.add_argument(
        "-t",
        "--target",
        default=None,
        help=f"目标语言代码（默认启动时询问，回车即 {DEFAULT_TARGET}）",
    )
    parser.add_argument("-r", "--recursive", action="store_true", help="递归扫描子文件夹")
    parser.add_argument(
        "--force",
        action="store_true",
        help=f"即使已存在 {OUTPUT_SUFFIX} 输出也重新翻译",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    parser.add_argument("--no-pause", action="store_true", help="结束后不等待回车")
    return parser.parse_args()


def pause(enabled: bool) -> None:
    if not enabled or not sys.stdin.isatty():
        return
    try:
        input("\n按回车键退出...")
    except EOFError:
        pass


def main(args: argparse.Namespace) -> int:
    scan_dir = Path(__file__).resolve().parent
    pdfs = collect_pdfs(scan_dir, args.recursive)
    if not pdfs:
        print(f"在 {scan_dir} 没有找到需要转换的 PDF。")
        return 0

    repo_root = find_repo_root()
    run = load_run(repo_root)
    if repo_root:
        # MinerU intermediates (output/) and dev_auth credentials resolve relative to the cwd.
        os.chdir(repo_root)

    target = args.target or prompt_target()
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
        try:
            result = run(
                {
                    "input": str(pdf),
                    "target": target,
                    "engine": "google",
                    "concurrency": CONCURRENCY,
                    "verbose": args.verbose,
                }
            )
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


if __name__ == "__main__":
    namespace = parse_args()
    try:
        code = main(namespace)
    except KeyboardInterrupt:
        print("\n已取消。")
        code = 130
    pause(not namespace.no_pause)
    sys.exit(code)
