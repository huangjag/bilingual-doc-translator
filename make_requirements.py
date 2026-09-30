"""Generate requirements.txt from the project venv (full lock, including transitive deps).

用法：`python make_requirements.py`（或 `.venv\\Scripts\\python.exe make_requirements.py`）。
本环境由 uv 创建、没有 pip freeze，因此直接读取 site-packages 下的 *.dist-info/METADATA，
从 ROOTS 出发解析依赖闭包，锁定实际安装版本。
"""

import re
import sys
from datetime import date
from email.parser import Parser
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent

# 运行时真正 import 的顶层第三方包（playwright 仅 -pdf 导出需要，单列为可选）。
ROOTS = [
    "beautifulsoup4",
    "google-cloud-translate",
    "markdown",
    "openai",
    "requests",
]
OPTIONAL = {
    "playwright": "仅 -pdf 导出需要；安装后还要执行 playwright install chromium",
}


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).strip().lower()


def find_site_packages() -> Path:
    candidates = [
        SCRIPT_DIR / ".venv" / "Lib" / "site-packages",
        SCRIPT_DIR / ".venv" / "lib",
    ]
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        if candidate.name == "lib":
            for version_dir in sorted(candidate.glob("python3.*"), reverse=True):
                if (version_dir / "site-packages").is_dir():
                    return version_dir / "site-packages"
        else:
            return candidate
    for path in sys.path:
        if Path(path).name == "site-packages" and Path(path).is_dir():
            return Path(path)
    raise SystemExit("找不到 site-packages，请在项目 venv 中运行本脚本。")


def read_distributions(site_packages: Path) -> dict[str, dict]:
    dists: dict[str, dict] = {}
    for info in site_packages.glob("*.dist-info"):
        metadata_file = info / "METADATA"
        if not metadata_file.exists():
            continue
        metadata = Parser().parsestr(metadata_file.read_text(encoding="utf-8", errors="replace"))
        name = metadata.get("Name")
        version = metadata.get("Version")
        if not name or not version:
            continue
        dists[normalize(name)] = {
            "name": name,
            "version": version,
            "requires": metadata.get_all("Requires-Dist") or [],
        }
    return dists


def parse_requirement(raw: str) -> tuple[str, bool]:
    """Return (normalized name, wanted) for a Requires-Dist line."""
    try:
        from packaging.requirements import Requirement

        req = Requirement(raw)
    except Exception:
        req = None

    if req is not None:
        # 环境标记不满足（含 extra == "..."）的依赖直接跳过
        if req.marker is not None and not req.marker.evaluate():
            return "", False
        return normalize(req.name), True

    text = raw.split(";")[0]
    if "extra ==" in raw:
        return "", False
    match = re.match(r"\s*([A-Za-z0-9._-]+)", text)
    return (normalize(match.group(1)), True) if match else ("", False)


def resolve_closure(dists: dict[str, dict]) -> list[str]:
    wanted: dict[str, None] = {}
    queue = [normalize(root) for root in ROOTS]
    missing = [name for name in queue if name not in dists]
    if missing:
        raise SystemExit(f"venv 中缺少顶层依赖：{', '.join(missing)}")

    while queue:
        key = queue.pop()
        if key in wanted:
            continue
        wanted[key] = None
        for raw in dists[key]["requires"]:
            name, keep = parse_requirement(raw)
            if keep and name and name in dists and name not in wanted:
                queue.append(name)
    return sorted(wanted)


def main() -> int:
    site_packages = find_site_packages()
    dists = read_distributions(site_packages)
    locked = resolve_closure(dists)

    lines = [
        "# 由 make_requirements.py 生成：one_click_translate.py 的运行时依赖（全量锁定）。",
        f"# 生成日期 {date.today().isoformat()}，来源 {site_packages}",
        f"# Python {sys.version_info.major}.{sys.version_info.minor}（需 >= 3.10）",
        "# 安装：pip install -r requirements.txt",
        "",
    ]
    lines += [f"{dists[key]['name']}=={dists[key]['version']}" for key in locked]
    lines += ["", "# 可选：", *(f"# {name}  # {note}" for name, note in OPTIONAL.items()), ""]

    output = SCRIPT_DIR / "requirements.txt"
    output.write_text("\n".join(lines), encoding="utf-8")
    print(f"已写入 {output}（{len(locked)} 个包）")
    for name, note in OPTIONAL.items():
        if normalize(name) not in dists:
            print(f"未安装（可选）：{name} — {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
