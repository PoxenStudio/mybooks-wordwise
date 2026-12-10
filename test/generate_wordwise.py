#!/usr/bin/env python3
"""用本地 mydict 服务为一本书生成 WordWise 文件。

AZW3：输出 Kindle 用的 zip（含 azw3、.sdr 注释文件、klld 词典）；
EPUB：输出带 ruby 注音和脚注的注解版。

示例：
  python3 test/generate_wordwise.py "/path/book.azw3" -o test/out
  python3 test/generate_wordwise.py "/path/book.epub" -o test/out --level 5 --gloss zh
  python3 test/generate_wordwise.py "/path/book.epub" -o test/out --preview
  python3 test/generate_wordwise.py "/path/book.epub" -o test/out --limit 50 --skip-check

AZW3 需要 calibre 的 Python 环境（MyBooks 镜像或 calibre.app 自带解释器）。
"""
import argparse
import os
import shutil
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import settings
from backend.dict_client import DictClient, DictError
from backend.epub_annotate import (
    EpubError,
    _detect_encoding,
    _read_opf,
    _segments,
    _spine_files,
    annotate_epub,
)
from backend.gloss import build_glossary
from backend.klld import KlldStore, MissStore
from backend.lang_layer import (
    create_lang_layer,
    insert_gloss,
    save_lang_layer,
    sidecar_filename,
)
from backend.lemma_index import LemmaIndex
from backend.mobi_text import iter_segments, locate_hit, prepare_azw3
from backend.text_match import match_text

DEFAULT_DICT_BASE = "http://192.168.1.102:8090/"
PROGRESS_EVERY = 25


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="使用 backend 实现生成 WordWise 文件")
    parser.add_argument("book", help="EPUB 或 AZW3 文件路径")
    parser.add_argument("-o", "--output-dir", required=True, help="输出目录")
    parser.add_argument("--dict-base", default=DEFAULT_DICT_BASE, help="自定义 mydict 服务地址")
    parser.add_argument("--token", help="词典 Token，默认取内置值或 MYDICT_TOKEN")
    parser.add_argument("--level", type=int, choices=range(1, 6), default=5, help="难度级别 1-5")
    parser.add_argument("--gloss", choices=("zh", "en"), default="zh", help="释义语言")
    parser.add_argument("--workers", type=int, default=4, help="并发查询数")
    parser.add_argument("--limit", type=int, default=0, help="只查询前 N 个新词目，0 表示全部")
    parser.add_argument("--preview", action="store_true", help="只匹配并显示统计，不查询释义")
    parser.add_argument("--skip-check", action="store_true", help="跳过词典可用性检查")
    parser.add_argument("--best-effort", action="store_true",
                        help="额度或服务不可用时用已取得的释义继续生成")
    return parser


def has_language(dictionaries: list, gloss_lang: str) -> bool:
    target = settings.GLOSS_TO_DICT_LANG.get(gloss_lang)
    return any(
        isinstance(item, dict) and item.get("lang_from") == "en" and item.get("lang_to") == target
        for item in dictionaries
    )


def scan_epub(book: Path, work_dir: Path, index, level: int):
    extract_dir = work_dir / "extract"
    os.makedirs(extract_dir, exist_ok=True)
    with zipfile.ZipFile(book) as archive:
        archive.extractall(extract_dir)
    opf_root, opf_path = _read_opf(str(extract_dir))
    hits = []
    for xhtml in _spine_files(opf_root, opf_path, str(extract_dir)):
        with open(xhtml, "rb") as stream:
            raw = stream.read()
        text = raw.decode(_detect_encoding(raw), errors="replace")
        for _start, _raw, plain in _segments(text):
            hits.extend(match_text(plain, index, level))
    return hits


def scan_azw3(book: Path, work_dir: Path, index, level: int):
    copy_path = work_dir / "source.azw3"
    shutil.copyfile(book, copy_path)
    mobi = prepare_azw3(str(copy_path), book.stem, ["Unknown"])
    segments = []
    hits = []
    for start, escaped, plain in iter_segments(mobi.html, mobi.codec):
        matched = match_text(plain, index, level)
        if matched:
            segments.append((start, escaped, matched))
            hits.extend(matched)
    return mobi, segments, hits


def flush_batch(store: KlldStore, glosses: dict, batch: dict) -> None:
    if not batch:
        return
    ids = store.append(batch)
    for lemma, gloss in batch.items():
        glosses[lemma] = gloss
        gloss.number = ids[lemma]
    batch.clear()


def fetch_glosses(client: DictClient, gloss_lang: str, lemmas: list, store: KlldStore,
                  miss_store: MissStore, workers: int, limit: int, best_effort: bool = False):
    glosses = store.load(lemmas)
    known_misses = miss_store.load(gloss_lang, lemmas)
    pending = [lemma for lemma in lemmas if lemma not in glosses and lemma not in known_misses]
    if limit > 0:
        pending = pending[:limit]
    print(f"[fetch] 词条 {len(lemmas)}，已有 {len(glosses)}，未收录 {len(known_misses)}，"
          f"本次查询 {len(pending)}")
    if not pending:
        return glosses

    fetched = 0
    total_missed = 0
    missed = []
    batch = {}
    try:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {pool.submit(client.query, lemma, gloss_lang): lemma for lemma in pending}
            for future in as_completed(futures):
                lemma = futures[future]
                try:
                    results = future.result()
                except DictError:
                    for item in futures:
                        item.cancel()
                    raise
                except Exception as err:  # 单个词失败按未收录处理
                    print(f"[warn] 查询 {lemma} 失败：{err}")
                    results = []
                if results:
                    batch[lemma] = build_glossary(results[0], gloss_lang)
                    fetched += 1
                else:
                    missed.append(lemma)
                    total_missed += 1
                done = fetched + total_missed
                if done % PROGRESS_EVERY == 0:
                    flush_batch(store, glosses, batch)
                    miss_store.add(gloss_lang, missed)
                    missed = []
                    print(f"[fetch] {done}/{len(pending)}")
        flush_batch(store, glosses, batch)
        miss_store.add(gloss_lang, missed)
    except DictError as err:
        flush_batch(store, glosses, batch)
        miss_store.add(gloss_lang, missed)
        if best_effort and err.code in ("dict.quota_exceeded", "dict.unavailable"):
            print(f"[warn] 查询中止（{err.code}），使用已取得的 {len(glosses)} 个释义继续")
            return glosses
        raise SystemExit(f"[error] 词典查询中止：{err.code} {err}") from err
    print(f"[fetch] 完成：新增 {fetched}，未收录 {total_missed}")
    return glosses


def write_epub(book: Path, out_dir: Path, work_dir: Path, index, glosses: dict,
               gloss_lang: str, level: int) -> Path:
    output = out_dir / f"{book.stem}.wordwise.epub"
    stats = annotate_epub(
        str(book), str(output), str(work_dir / "annotate-extract"),
        index, glosses, gloss_lang, level,
    )
    print(f"[epub] 注释 {stats['annotations']} 处，词条 {stats['lemmas']} 个")
    return output


def write_kindle(book: Path, out_dir: Path, work_dir: Path, mobi, segments, glosses: dict,
                 store: KlldStore, gloss_lang: str) -> Path:
    conn = create_lang_layer(mobi.asin, mobi.acr, mobi.revision)
    inserted = 0
    for segment_start, escaped, hits in segments:
        for hit in hits:
            gloss = glosses.get(hit.lemma)
            if gloss is None:
                continue
            located = locate_hit(segment_start, escaped, hit, mobi.codec)
            if located is None:
                continue
            insert_gloss(conn, located[0], located[1], hit.difficulty, gloss.number)
            inserted += 1
    store.ensure()
    stage = work_dir / "stage"
    os.makedirs(stage, exist_ok=True)
    book_name = f"{book.stem}.azw3"
    shutil.copyfile(work_dir / "source.azw3", stage / book_name)
    sdr_dir = stage / f"{book.stem}.sdr"
    os.makedirs(sdr_dir, exist_ok=True)
    save_lang_layer(conn, str(sdr_dir / sidecar_filename(mobi.asin)))
    dict_name = "kll.en.zh.klld" if gloss_lang == "zh" else "kll.en.en.klld"
    shutil.copyfile(store.path, stage / dict_name)
    (stage / "README.txt").write_text(install_text(book_name, dict_name), encoding="utf-8")
    output = out_dir / f"{book.stem}.wordwise.zip"
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(stage))
    print(f"[kindle] 写入 {inserted} 条注释，ASIN={mobi.asin}")
    return output


def install_text(book_name: str, dict_name: str) -> str:
    return (
        "安装步骤\n\n"
        f"1. 把 {book_name} 复制到 Kindle 的 documents 目录。\n"
        f"2. 把同名的 .sdr 文件夹复制到 documents 目录，与 {book_name} 放在一起。\n"
        f"3. 把 {dict_name} 复制到 Kindle 的 system/kll 目录，替换前先备份。\n"
        "4. 弹出 Kindle 并重启。\n"
        "5. 打开书，在阅读设置里把 Word Wise 语言设为中文，然后开启 Word Wise。\n"
    )


def main() -> int:
    args = build_parser().parse_args()
    book = Path(args.book).expanduser().resolve()
    if not book.is_file():
        print(f"[error] 找不到书籍：{book}")
        return 1
    suffix = book.suffix.lower()
    if suffix not in (".epub", ".azw3"):
        print(f"[error] 只支持 EPUB 或 AZW3，当前是 {suffix or '无扩展名'}")
        return 1
    out_dir = Path(args.output_dir).expanduser().resolve()
    os.makedirs(out_dir, exist_ok=True)
    cache_dir = out_dir / ".cache"
    os.makedirs(cache_dir, exist_ok=True)

    token = args.token or os.environ.get("MYDICT_TOKEN") or settings.default_token()
    client = DictClient(args.dict_base, token)
    print(f"[dict] 服务 {args.dict_base}  释义语言 {args.gloss}")

    dictionaries = []
    if not args.skip_check:
        try:
            dictionaries = client.list_dictionaries()
        except DictError as err:
            print(f"[error] 无法访问词典服务：{err.code} {err}")
            return 1
        if not has_language(dictionaries, args.gloss):
            pairs = sorted({(item.get("lang_from"), item.get("lang_to"))
                            for item in dictionaries if isinstance(item, dict)})
            print(f"[error] 服务中没有 en→{settings.GLOSS_TO_DICT_LANG[args.gloss]} 词典，"
                  f"可用：{pairs}")
            return 2
        print(f"[dict] 可用词典 {len(dictionaries)} 个")

    index = LemmaIndex(str(ROOT / "backend" / "data" / "lemma_index.db"))
    store = KlldStore(str(cache_dir / f"kll.en.{args.gloss}.klld"), args.gloss, "mydict")
    miss_store = MissStore(str(cache_dir / "misses.db"))
    work_dir = Path(tempfile.mkdtemp(prefix="wordwise-test-", dir=str(out_dir)))
    try:
        print("[scan] 正在匹配单词…")
        if suffix == ".epub":
            hits = scan_epub(book, work_dir, index, args.level)
            mobi = segments = None
        else:
            mobi, segments, hits = scan_azw3(book, work_dir, index, args.level)
        lemmas = list(dict.fromkeys(hit.lemma for hit in hits))
        print(f"[scan] 注释位置 {len(hits)}，去重词条 {len(lemmas)}")
        if not hits:
            print("[error] 没有匹配到可注释的单词，试试调高 --level")
            return 2

        if args.preview:
            known = store.load(lemmas)
            misses = miss_store.load(args.gloss, lemmas)
            print(f"[preview] 已有释义 {len(known)}，未收录 {len(misses)}，"
                  f"需查询 {len(lemmas) - len(known) - len(misses)}")
            return 0

        glosses = fetch_glosses(client, args.gloss, lemmas, store, miss_store,
                                args.workers, args.limit, args.best_effort)
        valid = {lemma: glosses[lemma] for lemma in lemmas if lemma in glosses}
        if not valid:
            print("[error] 没有任何词条取得释义，无法生成注解")
            return 2
        if args.limit > 0:
            print(f"[info] --limit {args.limit}：只注释已取得释义的 {len(valid)} 个词条")

        if suffix == ".epub":
            output = write_epub(book, out_dir, work_dir, index, valid, args.gloss, args.level)
        else:
            output = write_kindle(book, out_dir, work_dir, mobi, segments, valid,
                                  store, args.gloss)
        print(f"[done] {output}")
        return 0
    except (EpubError, zipfile.BadZipFile) as err:
        code = getattr(err, "code", "format.unsupported")
        print(f"[error] {code} {err}")
        return 1
    except DictError as err:
        print(f"[error] {err.code} {err}")
        return 1
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
