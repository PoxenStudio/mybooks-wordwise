"""清理、打包并校验 WordWise 工具包。

用法：
  python3 scripts/build.py            # 清理 → 打包 → 校验
  python3 scripts/build.py --check    # 只校验已有产物
  python3 scripts/build.py --out dist
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT_ENTRIES = {"manifest.json", "icon.png", "backend", "frontend"}
EXCLUDE_DIRS = {"tests", "scripts", "docs", "dist", ".git", "__pycache__", ".pytest_cache"}
REQUIRED = (
    "manifest.json",
    "icon.png",
    "backend/__init__.py",
    "backend/tool.py",
    "backend/settings.py",
    "backend/lemma_index.py",
    "backend/text_match.py",
    "backend/dict_client.py",
    "backend/gloss.py",
    "backend/klld.py",
    "backend/mobi_text.py",
    "backend/lang_layer.py",
    "backend/epub_annotate.py",
    "backend/data/lemma_index.db",
    "frontend/index.html",
    "frontend/app.js",
    "frontend/app.css",
    "frontend/lib/i18n.js",
    "frontend/locales/manifest.json",
    "frontend/locales/zh.json",
    "frontend/locales/en.json",
    "frontend/locales/zh-TW.json",
)


def load_manifest() -> dict:
    with open(os.path.join(REPO_ROOT, "manifest.json"), "r", encoding="utf-8") as stream:
        return json.load(stream)


def clean_bytecode() -> int:
    removed = 0
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        for name in list(dirnames):
            if name == "__pycache__":
                shutil.rmtree(os.path.join(dirpath, name), ignore_errors=True)
                dirnames.remove(name)
                removed += 1
        for name in filenames:
            if name.endswith((".pyc", ".pyo")):
                os.remove(os.path.join(dirpath, name))
                removed += 1
    return removed


def validate_source() -> tuple:
    errors = []
    manifest = load_manifest()
    for key in ("tool_id", "name", "description", "revision", "author",
                "core_api_version", "entry_backend", "repo_url"):
        if not manifest.get(key):
            errors.append(f"manifest.json 缺字段：{key}")
    for relative in REQUIRED:
        if not os.path.exists(os.path.join(REPO_ROOT, relative)):
            errors.append(f"缺文件：{relative}")

    entry = manifest.get("entry_backend") or ""
    if "." in entry:
        module_name, class_name = entry.rsplit(".", 1)
        module_path = os.path.join(REPO_ROOT, "backend", module_name + ".py")
        if not os.path.exists(module_path):
            errors.append(f"entry_backend 模块不存在：{module_name}")
        else:
            with open(module_path, "r", encoding="utf-8") as stream:
                source = stream.read()
            if not re.search(r"^class\s+%s\b" % re.escape(class_name), source, re.M):
                errors.append(f"entry_backend 类不存在：{class_name}")

    tool_path = os.path.join(REPO_ROOT, "backend", "tool.py")
    if os.path.exists(tool_path):
        with open(tool_path, "r", encoding="utf-8") as stream:
            source = stream.read()
        for route in manifest.get("api_routes") or []:
            handler = (route.get("handler") or "").rsplit(".", 1)[-1]
            if handler and not re.search(r"^class\s+%s\b" % re.escape(handler), source, re.M):
                errors.append(f"api_routes 的 handler 不存在：{handler}")

    index_path = os.path.join(REPO_ROOT, "backend", "data", "lemma_index.db")
    if os.path.isfile(index_path):
        conn = sqlite3.connect(index_path)
        try:
            count = conn.execute("SELECT count(*) FROM lemmas").fetchone()[0]
        finally:
            conn.close()
        if count < 39000:
            errors.append(f"词形索引词目过少：{count}")
    return manifest, errors


def iter_payload():
    for name in sorted(os.listdir(REPO_ROOT)):
        if name in EXCLUDE_DIRS or name.startswith("."):
            continue
        full = os.path.join(REPO_ROOT, name)
        if os.path.isfile(full):
            if name in ROOT_ENTRIES:
                yield name, full
            continue
        if name not in ("backend", "frontend"):
            continue
        for dirpath, dirnames, filenames in os.walk(full):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
            for filename in sorted(filenames):
                if filename.endswith((".pyc", ".pyo")):
                    continue
                disk = os.path.join(dirpath, filename)
                relative = os.path.relpath(disk, REPO_ROOT).replace(os.sep, "/")
                yield relative, disk


def validate_archive(archive: str) -> list:
    problems = []
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        for name in names:
            top = name.split("/")[0]
            if "/" in name and top not in ("backend", "frontend"):
                problems.append(f"多余的顶层目录：{name}")
            if "/" not in name and name not in ROOT_ENTRIES:
                problems.append(f"多余的顶层文件：{name}")
            if "__pycache__" in name or name.endswith((".pyc", ".pyo")):
                problems.append(f"不该进包：{name}")
        for relative in REQUIRED:
            if relative not in names:
                problems.append(f"产物缺文件：{relative}")
        if "manifest.json" in names:
            in_zip = json.loads(zf.read("manifest.json").decode("utf-8"))
            for key in ("tool_id", "revision", "entry_backend"):
                if in_zip.get(key) != load_manifest().get(key):
                    problems.append(f"manifest {key} 与源不一致")
    return problems


def build(out_dir: str) -> tuple:
    manifest, errors = validate_source()
    if errors:
        for error in errors:
            print(f"  ✗ {error}")
        raise SystemExit("源目录校验失败，未打包")
    os.makedirs(out_dir, exist_ok=True)
    archive = os.path.join(out_dir, f"{manifest['tool_id']}-{manifest['revision']}.zip")
    stamp = (1980, 1, 1, 0, 0, 0)
    entries = []
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for relative, disk in iter_payload():
            info = zipfile.ZipInfo(relative, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 0
            with open(disk, "rb") as stream:
                zf.writestr(info, stream.read())
            entries.append(relative)
    return archive, entries, validate_archive(archive)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(REPO_ROOT, "dist"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    manifest = load_manifest()
    archive = os.path.join(args.out, f"{manifest['tool_id']}-{manifest['revision']}.zip")
    if args.check:
        if not os.path.exists(archive):
            raise SystemExit(f"产物不存在：{archive}")
        problems = validate_archive(archive)
    else:
        removed = clean_bytecode()
        print(f"清理字节码：{removed} 处")
        archive, entries, problems = build(args.out)
        print(f"打包：{archive}\n条目：{len(entries)}")
    if problems:
        for problem in problems:
            print(f"  ✗ {problem}")
        raise SystemExit("产物校验失败")
    with open(archive, "rb") as stream:
        digest = hashlib.sha256(stream.read()).hexdigest()
    print(f"sha256：{digest}")
    print(f"大小：{os.path.getsize(archive) / 1024.0:.1f} KB")
    print("校验通过 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
