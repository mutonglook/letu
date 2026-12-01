"""从打包目录生成乐图更新源（manifest.json + 更新包 zip）。

用法：
    python tools/make_update_source.py --src dist/乐图 --version 2.6.1 \
        --out release --base-url http://127.0.0.1:8000/

产物放在 --out 目录：
    update.json                 静态 manifest（软件"检查更新"拉取的地址）
    letu-<version>-win64.zip    更新包，内含 files[] 列出的全部程序文件

把 --out 目录整个挂到任意静态 HTTP 服务器，然后在乐图
「设置 → 关于 → 更新源地址」填入 update.json 的完整 URL 即可。
本脚本只生成文件，不联网、不修改用户数据。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 用户数据 / 更新中间产物永不进更新包，否则备份替换会碰到它们。
EXCLUDED_TOP = {"settings.json", "library.db", "update.log", "crash.log", "updates"}
EXCLUDED_PARTS = {"__pycache__", ".git", ".pytest_cache"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_files(src: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(src)
        parts = rel.parts
        if parts[0] in EXCLUDED_TOP or any(p in EXCLUDED_PARTS for p in parts):
            continue
        if path.name.startswith(".letu_") or path.name.startswith(".apply_"):
            continue
        files.append(path)
    if not files:
        raise SystemExit(f"源目录没有可发布文件：{src}")
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description="生成乐图静态更新源")
    ap.add_argument("--src", required=True, help="打包产物目录（如 dist/乐图）")
    ap.add_argument("--version", required=True, help="新版本号，如 2.6.1")
    ap.add_argument("--out", default="release", help="更新源输出目录")
    ap.add_argument("--base-url", default="", help="静态服务器根 URL，用于拼包地址")
    ap.add_argument("--changelog", default="", help="更新说明（可含 \\n 换行）")
    args = ap.parse_args()

    src = Path(args.src).resolve()
    out = Path(args.out).resolve()
    if not src.is_dir():
        raise SystemExit(f"打包目录不存在：{src}")
    out.mkdir(parents=True, exist_ok=True)

    files = collect_files(src)
    entries = [{"path": p.relative_to(src).as_posix(),
                "sha256": sha256_file(p), "size": p.stat().st_size}
               for p in files]

    zip_name = f"letu-{args.version}-win64.zip"
    zip_path = out / zip_name
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path, entry in zip(files, entries):
            zf.write(path, entry["path"])

    base = args.base_url.rstrip("/") + "/" if args.base_url else ""
    manifest = {
        "schema": 1,
        "version": args.version,
        "changelog": args.changelog.replace("\\n", "\n"),
        "published_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "library_schema": 1,
        "packages": [{
            "platform": sys.platform,
            "arch": "x86_64" if sys.maxsize > 2 ** 32 else "x86",
            "url": base + zip_name,
            "sha256": sha256_file(zip_path),
            "size": zip_path.stat().st_size,
            "files": entries,
        }],
    }
    manifest_path = out / "update.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                             encoding="utf-8")

    # 用运行时同一套解析器校验，避免"生成了却检查失败"。
    from letu.updater.manifest import parse
    parse(manifest_path.read_bytes(), base + "update.json")

    total = sum(e["size"] for e in entries)
    print(f"更新源生成完成：{manifest_path}")
    print(f"更新包：{zip_path}（{zip_path.stat().st_size / 1048576:.1f} MiB，"
          f"{len(entries)} 个文件，原始 {total / 1048576:.1f} MiB）")
    if not base:
        print("注意：未指定 --base-url，包地址为相对路径；部署时请确保与 update.json 同目录。")
    print("部署：把本目录挂到静态 HTTP 服务器，软件中填入 update.json 的 URL。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
