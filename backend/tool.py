import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote

from tornado.ioloop import IOLoop

from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.services import AsyncService
from webserver.toolbox.base_tool import BaseTool

from . import settings
from .dict_client import DictClient, DictError
from .epub_annotate import EpubError, annotate_epub
from .gloss import build_glossary
from .klld import KlldStore, MissStore
from .lemma_index import LemmaIndex
from .lang_layer import create_lang_layer, insert_gloss, save_lang_layer, sidecar_filename
from .mobi_text import BookTextError, iter_segments, locate_hit, prepare_azw3
from .text_match import match_text

TOOL_ID = settings.TOOL_ID
LOG = "[wordwise]"
FETCH_WORKERS = 4
PROGRESS_EVERY = 50

_TASK_LOCK = threading.Lock()
_CLEANUP_LOCK = threading.Lock()
_RECOVER_LOCK = threading.Lock()
_CONFIG_LOCK = threading.Lock()
TASK_RETENTION_SECONDS = 6 * 3600
_PROCESS_STARTED = int(time.time())
_RECOVERED = False


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _data_root() -> str:
    return os.path.join(BaseTool.TOOL_DATA_ROOT, TOOL_ID)


def _tasks_dir() -> str:
    path = os.path.join(_data_root(), settings.TASKS_DIR)
    os.makedirs(path, exist_ok=True)
    return path


def _task_path(task_id: str) -> str:
    return os.path.join(_tasks_dir(), f"{task_id}.json")


def _read_task(task_id: str) -> dict:
    with open(_task_path(task_id), "r", encoding="utf-8") as stream:
        return json.load(stream)


def _write_task(task: dict) -> None:
    with _TASK_LOCK:
        path = _task_path(task["task_id"])
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as stream:
            json.dump(task, stream, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def _recover_interrupted_tasks() -> None:
    global _RECOVERED
    if _RECOVERED:
        return
    with _RECOVER_LOCK:
        if _RECOVERED:
            return
        _RECOVERED = True
        recovered = 0
        try:
            names = os.listdir(_tasks_dir())
        except OSError as err:
            logging.warning("%s recover scan failed: %s", LOG, err)
            return
        for name in names:
            if not name.endswith(".json"):
                continue
            task_id = name[:-5]
            try:
                task = _read_task(task_id)
            except (OSError, ValueError):
                continue
            if task.get("state") != "running":
                continue
            stamp = task.get("updated_at") or task.get("created_at") or 0
            if stamp >= _PROCESS_STARTED:
                continue
            _update_task(
                task_id, state="failed",
                message="task.interrupted", error="service restarted",
            )
            recovered += 1
        if recovered:
            logging.warning("%s recovered %s interrupted tasks", LOG, recovered)


def _cleanup_tasks(api) -> None:
    cutoff = time.time() - TASK_RETENTION_SECONDS
    removed = 0
    with _CLEANUP_LOCK:
        for name in os.listdir(_tasks_dir()):
            if not name.endswith(".json"):
                continue
            task_id = name[:-5]
            try:
                task = _read_task(task_id)
            except (OSError, ValueError):
                continue
            if task.get("state") not in ("done", "failed"):
                continue
            stamp = task.get("updated_at") or task.get("created_at")
            if not stamp:
                try:
                    stamp = os.path.getmtime(_task_path(task_id))
                except OSError:
                    continue
            if stamp >= cutoff:
                continue
            try:
                work_dir = api.storage.get_work_dir(task_id)
                if os.path.isdir(work_dir):
                    shutil.rmtree(work_dir)
                os.unlink(_task_path(task_id))
                removed += 1
            except OSError as err:
                logging.warning("%s cleanup task %s failed: %s", LOG, task_id, err)
    if removed:
        logging.info("%s cleanup removed %s expired tasks", LOG, removed)


def _load_config() -> dict:
    path = os.path.join(_data_root(), "config.json")
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return settings.normalize_config(json.load(stream))
    except (OSError, ValueError):
        return settings.normalize_config({})


def _save_config(config: dict) -> None:
    root = _data_root()
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, "config.json")
    tmp = path + ".tmp"
    with _CONFIG_LOCK:
        with open(tmp, "w", encoding="utf-8") as stream:
            json.dump(config, stream, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def _safe_title(title: str) -> str:
    value = re.sub(r'[\\/:*?"<>|]', "_", (title or "book").strip())
    return value or "book"


def _client(config: dict) -> DictClient:
    base, token = settings.resolve_dict(config)
    try:
        return DictClient(base, token)
    except ValueError as err:
        raise ToolError("dict.bad_address", str(err)) from err


def _language_of(metadata) -> str:
    languages = list(getattr(metadata, "languages", None) or [])
    return languages[0] if languages else ""


def _parse_job_params(body: dict) -> dict:
    try:
        book_id = int(body.get("book_id"))
    except (TypeError, ValueError) as err:
        raise ToolError("params.invalid", "invalid book_id") from err
    fmt = str(body.get("fmt") or "").upper()
    if fmt not in settings.FORMAT_TARGETS:
        raise ToolError("params.invalid", "invalid fmt")
    target = str(body.get("target") or settings.FORMAT_TARGETS[fmt])
    if target not in settings.TARGETS:
        raise ToolError("params.invalid", "invalid target")
    if settings.FORMAT_TARGETS[fmt] != target:
        raise ToolError(
            "format.convert_required",
            "convert the book to the target format before processing",
        )
    try:
        difficulty = int(body.get("difficulty", 5))
    except (TypeError, ValueError) as err:
        raise ToolError("params.invalid", "invalid difficulty") from err
    if difficulty < settings.DIFFICULTY_MIN or difficulty > settings.DIFFICULTY_MAX:
        raise ToolError("params.invalid", "difficulty out of range")
    gloss_lang = str(body.get("gloss_lang") or "zh")
    if gloss_lang not in settings.GLOSS_LANGS:
        raise ToolError("params.invalid", "invalid gloss_lang")
    return {
        "book_id": book_id,
        "fmt": fmt,
        "target": target,
        "difficulty": difficulty,
        "gloss_lang": gloss_lang,
        "import_to_library": body.get("import_to_library", True) is not False,
    }


def _segment_hits(html: bytes, codec: str, index, difficulty: int, progress=None):
    segments = []
    hits = []
    total = max(1, len(html))
    last = -1
    for start, escaped, plain in iter_segments(html, codec):
        matched = match_text(plain, index, difficulty)
        if matched:
            segments.append((start, escaped, matched))
            hits.extend(matched)
        if progress:
            percent = min(100, int(start * 100 / total))
            if percent >= last + 2:
                last = percent
                progress(start, total)
    if progress:
        progress(total, total)
    return segments, hits


def _unique_lemmas(hits: list) -> list:
    return list(dict.fromkeys(hit.lemma for hit in hits))


class WordwiseTool(BaseTool):
    service_item_name = "生词注释生成器"

    @staticmethod
    def info():
        return {
            "tool_id": TOOL_ID,
            "name": "生词注释生成器",
            "description": "为英文 EPUB/AZW3 生成 Kindle Word Wise 生词注释，并为 EPUB 生成注音脚注版",
            "revision": "0.1.0",
            "author": "PoxenStudio",
            "publish_date": "2026-12-10",
            "repo_url": "https://github.com/PoxenStudio/mybooks-wordwise",
        }

    @AsyncService.register_function
    def list_books(self, page: int = 1, num: int = 50, search: str = "") -> dict:
        _recover_interrupted_tasks()
        query = (search or "").strip()
        ids = self.api.calibre.search_ids(query) if query else self.api.calibre.all_book_ids()
        timestamps = self.api.calibre.get_field_map("timestamp", ids) if ids else {}
        ids = sorted(
            ids,
            key=lambda book_id: (
                timestamps.get(book_id) is not None,
                timestamps.get(book_id) or 0,
                book_id,
            ),
            reverse=True,
        )
        num = max(1, min(int(num or 50), 200))
        page = max(1, int(page or 1))
        total = len(ids)
        page_ids = ids[(page - 1) * num:(page - 1) * num + num]
        titles = authors = formats = languages = covers = {}
        if page_ids:
            titles = self.api.calibre.get_field_map("title", page_ids)
            authors = self.api.calibre.get_field_map("authors", page_ids)
            formats = self.api.calibre.get_field_map("formats", page_ids)
            languages = self.api.calibre.get_field_map("languages", page_ids)
            try:
                covers = self.api.calibre.get_field_map("cover", page_ids)
            except KeyError:
                covers = {}
        items = []
        for book_id in page_ids:
            fmt_list = [str(fmt).upper() for fmt in (formats.get(book_id) or [])]
            supported = [fmt for fmt in fmt_list if fmt in settings.FORMAT_TARGETS]
            if not supported:
                continue
            format_info = []
            for fmt in fmt_list[:3]:
                size = 0
                path = self.api.calibre.format_abspath(book_id, fmt)
                if path:
                    try:
                        size = os.path.getsize(path)
                    except OSError:
                        pass
                format_info.append({"name": fmt, "size": size})
            timestamp = timestamps.get(book_id)
            items.append({
                "id": book_id,
                "title": titles.get(book_id) or "",
                "author": ", ".join(authors.get(book_id) or []),
                "formats": supported,
                "format_info": format_info,
                "language": (list(languages.get(book_id) or [""]) or [""])[0],
                "has_cover": bool(covers.get(book_id, True)),
                "timestamp": timestamp.isoformat() if hasattr(timestamp, "isoformat") else "",
            })
        return {"items": items, "total": total, "page": page, "num": num}

    @AsyncService.register_function
    def resolve_source(self, book_id: int, fmt: str) -> dict:
        path = self.api.calibre.format_abspath(book_id, fmt)
        if not path or not os.path.isfile(path):
            raise ToolError("format.unsupported", "book format not found")
        try:
            metadata = self.api.calibre.get_metadata(book_id)
        except Exception as err:
            raise ToolError("book.not_found", str(err)) from err
        return {
            "path": path,
            "title": metadata.title or "",
            "authors": list(metadata.authors or []),
            "language": _language_of(metadata),
        }

    @AsyncService.register_function
    def import_epub(self, user_id: int, epub_path: str, title: str, authors: list) -> int:
        return self.api.calibre.import_file(
            user_id, epub_path, title, authors, delete_after_import=False
        )

    def preview(self, params: dict, config: dict) -> dict:
        logging.info(
            "%s preview book=%s fmt=%s target=%s level=%s gloss=%s",
            LOG, params["book_id"], params["fmt"], params["target"],
            params["difficulty"], params["gloss_lang"],
        )
        client = _client(config)
        if not client.has_dictionary(params["gloss_lang"]):
            raise ToolError("dict.no_dictionary", "no dictionary for gloss language")
        source = self.resolve_source(params["book_id"], params["fmt"])
        work_dir = self.api.storage.get_work_dir("preview-" + uuid.uuid4().hex)
        try:
            copy_path = os.path.join(work_dir, "source." + params["fmt"].lower())
            shutil.copyfile(source["path"], copy_path)
            index = LemmaIndex()
            if params["fmt"] == "AZW3":
                book = prepare_azw3(copy_path, source["title"], source["authors"])
                _segments, hits = _segment_hits(book.html, book.codec, index, params["difficulty"])
            else:
                hits = _preview_epub_hits(copy_path, index, params["difficulty"])
            lemmas = _unique_lemmas(hits)
            store = KlldStore(
                os.path.join(_data_root(), settings.KLLD_BY_GLOSS[params["gloss_lang"]]),
                params["gloss_lang"],
            )
            cached = len(store.existing(lemmas))
            misses = MissStore(os.path.join(_data_root(), settings.MISSES_DB)).load(
                params["gloss_lang"], lemmas
            )
            logging.info(
                "%s preview done occurrences=%s lemmas=%s cached=%s",
                LOG, len(hits), len(lemmas), cached,
            )
            return {
                "occurrences": len(hits),
                "lemmas": len(lemmas),
                "cached": cached,
                "to_fetch": len(lemmas) - cached - len(misses),
                "language": source["language"],
            }
        except (BookTextError, EpubError) as err:
            raise ToolError(err.code, str(err)) from err
        except zipfile.BadZipFile as err:
            raise ToolError("format.unsupported", str(err)) from err
        except DictError as err:
            raise ToolError(err.code, str(err)) from err
        except Exception as err:
            logging.error("%s preview failed: %s", LOG, err, exc_info=True)
            raise ToolError("internal", str(err)) from err
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def run_task(self, task_id: str) -> None:
        try:
            task = _read_task(task_id)
            config = _load_config()
            work_dir = self.api.storage.get_work_dir(task_id)
            self._run_task(task, config, work_dir)
        except ToolError as err:
            logging.error("%s task %s failed: %s", LOG, task_id, err.code)
            _update_task(task_id, state="failed", message=err.code, error=str(err))
        except (BookTextError, EpubError) as err:
            logging.error("%s task %s failed: %s", LOG, task_id, err.code)
            _update_task(task_id, state="failed", message=err.code, error=str(err))
        except Exception as err:
            logging.error("%s task %s crashed: %s", LOG, task_id, err, exc_info=True)
            _update_task(task_id, state="failed", message="internal", error=str(err))
        finally:
            try:
                _cleanup_tasks(self.api)
            except Exception as err:
                logging.warning("%s cleanup failed: %s", LOG, err)

    def _run_task(self, task: dict, config: dict, work_dir: str) -> None:
        task_id = task["task_id"]
        started = time.time()

        def stage(name: str, done: int = 0, total: int = 0):
            _update_task(task_id, state="running", stage=name, done=done, total=total, message="")
            logging.info("%s task %s stage %s %s/%s", LOG, task_id, name, done, total)

        stage("extract")
        last_report = [0.0]

        def report(done: int, total: int):
            now = time.time()
            if done < total and now - last_report[0] < 0.5:
                return
            last_report[0] = now
            _update_task(
                task_id, state="running", stage="extract", done=done, total=total
            )

        source = self.resolve_source(task["book_id"], task["fmt"])
        logging.info(
            "%s task %s source fmt=%s path=%s",
            LOG, task_id, task["fmt"], source["path"],
        )
        ext = task["fmt"].lower()
        copy_path = os.path.join(work_dir, f"source.{ext}")
        shutil.copyfile(source["path"], copy_path)

        index = LemmaIndex()
        if task["fmt"] == "AZW3":
            book = prepare_azw3(copy_path, source["title"], source["authors"])
            segments, hits = _segment_hits(
                book.html, book.codec, index, task["difficulty"], progress=report
            )
        else:
            segments = None
            hits = _preview_epub_hits(
                copy_path, index, task["difficulty"], progress=report
            )
        lemmas = _unique_lemmas(hits)
        if not hits:
            raise ToolError("book.no_match", "no matched words")
        logging.info(
            "%s task %s matched segments=%s hits=%s lemmas=%s",
            LOG, task_id, len(segments or []), len(hits), len(lemmas),
        )
        _update_task(
            task_id, state="running", stage="match", done=len(hits), total=len(hits),
            occurrences=len(hits), lemmas=len(lemmas),
        )

        gloss_lang = task["gloss_lang"]
        store = KlldStore(
            os.path.join(_data_root(), settings.KLLD_BY_GLOSS[gloss_lang]), gloss_lang
        )
        glosses, sense_ids = self._fetch_glosses(task, config, lemmas, store)
        if glosses is None:
            return

        stage("write")
        store.ensure()
        if task["fmt"] == "AZW3":
            files = self._write_kindle(task, book, segments, glosses, work_dir)
        else:
            files = self._write_epub(task, copy_path, work_dir, index, glosses)

        total_klld = store.count()
        missing = len([lemma for lemma in lemmas if lemma not in glosses])
        result = {
            "occurrences": len(hits),
            "lemmas": len(lemmas),
            "cached": task.get("cached", 0),
            "fetched": task.get("fetched", 0),
            "missing": missing,
            "klld_total": total_klld,
            "download_token": task["download_token"],
            "files": files,
            "language": source["language"],
        }
        _update_task(
            task_id, state="done", stage="write", done=1, total=1, message="",
            result=result, finished_at=int(time.time()),
        )
        logging.info("%s task %s done in %.1fs", LOG, task_id, time.time() - started)

    def _fetch_glosses(self, task: dict, config: dict, lemmas: list, store: KlldStore):
        task_id = task["task_id"]
        gloss_lang = task["gloss_lang"]
        existing = store.load(lemmas)
        miss_store = MissStore(os.path.join(_data_root(), settings.MISSES_DB))
        known_misses = miss_store.load(gloss_lang, lemmas)
        pending = [lemma for lemma in lemmas if lemma not in existing and lemma not in known_misses]
        task["cached"] = len(existing)
        _update_task(
            task_id, state="running", stage="fetch", done=0, total=len(pending),
            cached=len(existing), fetched=0,
        )
        client = _client(config)
        glosses = dict(existing)
        fetched = 0
        missed = []
        batch = {}
        source_label = ""
        try:
            if pending:
                with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
                    futures = {pool.submit(client.query, lemma, gloss_lang): lemma for lemma in pending}
                    for future in as_completed(futures):
                        lemma = futures[future]
                        try:
                            results = future.result()
                        except DictError:
                            for item in futures:
                                item.cancel()
                            raise
                        except Exception as err:
                            logging.warning("%s query %s failed: %s", LOG, lemma, err)
                            results = []
                        if results:
                            gloss = build_glossary(results[0], gloss_lang)
                            batch[lemma] = gloss
                            source_label = gloss.source_label or source_label
                            fetched += 1
                        else:
                            missed.append(lemma)
                        done = fetched + len(missed)
                        if done % PROGRESS_EVERY == 0:
                            _flush_batch(store, glosses, batch, source_label)
                            miss_store.add(gloss_lang, missed)
                            missed = []
                            _update_task(task_id, done=done, total=len(pending), fetched=fetched)
                            logging.info(
                                "%s task %s fetched %s/%s", LOG, task_id, done, len(pending)
                            )
                _flush_batch(store, glosses, batch, source_label)
                miss_store.add(gloss_lang, missed)
        except DictError as err:
            _flush_batch(store, glosses, batch, source_label)
            miss_store.add(gloss_lang, missed)
            state = "paused" if err.code in ("dict.quota_exceeded", "dict.unavailable") else "failed"
            logging.warning("%s task %s %s: %s", LOG, task_id, state, err.code)
            _update_task(task_id, state=state, message=err.code, fetched=fetched)
            return None, None

        task["fetched"] = fetched
        _update_task(task_id, fetched=fetched, done=len(pending), total=len(pending))
        return glosses, {}

    def _write_kindle(self, task, book, segments, glosses, work_dir) -> list:
        conn = create_lang_layer(book.asin, book.acr, book.revision)
        inserted = 0
        for segment_start, escaped, hits in segments:
            for hit in hits:
                gloss = glosses.get(hit.lemma)
                if gloss is None:
                    continue
                located = locate_hit(segment_start, escaped, hit, book.codec)
                if located is None:
                    continue
                start, end = located
                insert_gloss(conn, start, end, hit.difficulty, gloss.number)
                inserted += 1
        title = _safe_title(task.get("title") or "book")
        out_dir = os.path.join(work_dir, "output")
        if os.path.isdir(out_dir):
            shutil.rmtree(out_dir)
        os.makedirs(out_dir)
        book_name = f"{title}.azw3"
        shutil.copyfile(os.path.join(work_dir, "source.azw3"), os.path.join(out_dir, book_name))
        sdr_dir = os.path.join(out_dir, f"{title}.sdr")
        os.makedirs(sdr_dir, exist_ok=True)
        save_lang_layer(conn, os.path.join(sdr_dir, sidecar_filename(book.asin)))
        dict_name = (
            settings.KINDLE_DICT_NAME if task["gloss_lang"] == "zh"
            else settings.KINDLE_DICT_NAME_EN
        )
        dict_path = os.path.join(_data_root(), settings.KLLD_BY_GLOSS[task["gloss_lang"]])
        if os.path.isfile(dict_path):
            shutil.copyfile(dict_path, os.path.join(out_dir, dict_name))
        with open(os.path.join(out_dir, "README.txt"), "w", encoding="utf-8") as stream:
            stream.write(_install_text(book_name, dict_name))
        zip_name = f"{title}.wordwise.zip"
        zip_path = os.path.join(work_dir, zip_name)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for root, _dirs, names in os.walk(out_dir):
                for name in names:
                    full = os.path.join(root, name)
                    archive.write(full, os.path.relpath(full, out_dir))
        logging.info("%s task %s glosses=%s", LOG, task["task_id"], inserted)
        return [{"name": zip_name, "path": os.path.relpath(zip_path, work_dir)}]

    def _write_epub(self, task, source_path, work_dir, index, glosses) -> list:
        title = _safe_title(task.get("title") or "book")
        out_name = f"{title}.wordwise.epub"
        out_path = os.path.join(work_dir, out_name)
        extract_dir = os.path.join(work_dir, "extract")
        stats = annotate_epub(
            source_path, out_path, extract_dir, index, glosses,
            task["gloss_lang"], task["difficulty"],
        )
        files = [{"name": out_name, "path": os.path.relpath(out_path, work_dir)}]
        if task.get("import_to_library"):
            try:
                book_id = self.import_epub(
                    task["user_id"], out_path, task.get("title") or title, task.get("authors") or []
                )
                files[0]["imported_book_id"] = book_id
            except Exception as err:
                logging.warning("%s import failed: %s", LOG, err)
                files[0]["import_failed"] = str(err)
        logging.info("%s task %s epub %s", LOG, task["task_id"], stats)
        return files


def _flush_batch(store: KlldStore, glosses: dict, batch: dict, source_label: str) -> None:
    if not batch:
        return
    ids = store.append(batch)
    for lemma, gloss in batch.items():
        glosses[lemma] = gloss
        if lemma in ids:
            gloss.number = ids[lemma]
    batch.clear()


def _update_task(task_id: str, **changes) -> None:
    task = _read_task(task_id)
    task.update(changes)
    task["updated_at"] = int(time.time())
    _write_task(task)


def _install_text(book_name: str, dict_name: str) -> str:
    return (
        "安装步骤\n\n"
        f"1. 把 {book_name} 复制到 Kindle 的 documents 目录。\n"
        f"2. 把同名的 .sdr 文件夹复制到 documents 目录，与 {book_name} 放在一起。\n"
        f"3. 把 {dict_name} 复制到 Kindle 的 system/kll 目录，替换同名文件（先备份）。\n"
        "4. 弹出 Kindle 并重启。\n"
        "5. 打开这本书，在阅读设置里把 Word Wise 的语言设为中文，然后打开 Word Wise。\n"
    )


def _preview_epub_hits(path: str, index, difficulty: int, progress=None) -> list:
    import zipfile as _zipfile

    from .epub_annotate import _detect_encoding, _read_opf, _segments, _spine_files

    extract_dir = os.path.join(os.path.dirname(path), "preview-extract")
    if os.path.isdir(extract_dir):
        shutil.rmtree(extract_dir)
    os.makedirs(extract_dir)
    try:
        with _zipfile.ZipFile(path) as archive:
            archive.extractall(extract_dir)
        opf_root, opf_path = _read_opf(extract_dir)
        spine = list(_spine_files(opf_root, opf_path, extract_dir))
        sizes = []
        for xhtml in spine:
            try:
                sizes.append(os.path.getsize(xhtml))
            except OSError:
                sizes.append(0)
        total_bytes = sum(sizes) or len(spine)
        if progress:
            progress(0, total_bytes)
        hits = []
        done_bytes = 0
        last_report = 0
        for number, xhtml in enumerate(spine):
            with open(xhtml, "rb") as stream:
                raw = stream.read()
            text = raw.decode(_detect_encoding(raw), errors="replace")
            text_size = max(1, len(text))
            for start, _raw, plain in _segments(text):
                hits.extend(match_text(plain, index, difficulty))
                if progress:
                    position = done_bytes + int(sizes[number] * start / text_size)
                    if position - last_report >= max(1, total_bytes // 100):
                        last_report = position
                        progress(position, total_bytes)
            done_bytes += sizes[number]
            if progress:
                progress(done_bytes, total_bytes)
        return hits
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)


def _body(handler) -> dict:
    try:
        body = json.loads(handler.request.body or b"{}")
    except (TypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


class BooksHandler(BaseHandler):
    @js
    @is_admin
    async def get(self):
        try:
            data = await self.run_calibre_read_async(
                WordwiseTool().list_books,
                self.get_argument("page", "1"),
                self.get_argument("num", "50"),
                self.get_argument("search", ""),
            )
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": "invalid paging"}
        return {"err": "ok", "data": data}


class SettingsHandler(BaseHandler):
    @js
    @is_admin
    async def get(self):
        config = _load_config()
        data = dict(config)
        data["dict_token"] = settings.mask_token(config["dict_token"])
        data["has_token"] = bool(config["dict_token"])
        return {"err": "ok", "data": data}

    @js
    @is_admin
    async def post(self):
        body = _body(self)
        current = _load_config()
        token = body.get("dict_token")
        if isinstance(token, str) and token.strip() and not token.strip().startswith("****"):
            current["dict_token"] = token.strip()
        if "dict_base" in body:
            try:
                current["dict_base"] = settings.normalize_base_url(str(body["dict_base"]))
            except ValueError:
                return {"err": "params.invalid", "msg": "invalid dict base url"}
        for key in ("difficulty", "gloss_lang", "target", "dict_mode", "import_to_library"):
            if key in body:
                current[key] = body[key]
        current = settings.normalize_config(current)
        try:
            _save_config(current)
        except OSError as err:
            return {"err": "internal", "msg": str(err)}
        return {"err": "ok", "data": {"dict_token": settings.mask_token(current["dict_token"])}}


class PreviewHandler(BaseHandler):
    @js
    @is_admin
    async def post(self):
        _recover_interrupted_tasks()
        try:
            params = _parse_job_params(_body(self))
        except ToolError as err:
            return {"err": err.code, "msg": str(err)}
        config = _load_config()
        try:
            data = await IOLoop.current().run_in_executor(
                None, WordwiseTool().preview, params, config
            )
        except ToolError as err:
            return {"err": err.code, "msg": str(err)}
        return {"err": "ok", "data": data}


class StartHandler(BaseHandler):
    @js
    @is_admin
    async def post(self):
        _recover_interrupted_tasks()
        try:
            params = _parse_job_params(_body(self))
        except ToolError as err:
            return {"err": err.code, "msg": str(err)}
        config = _load_config()
        try:
            client = _client(config)
            available = await IOLoop.current().run_in_executor(
                None, client.has_dictionary, params["gloss_lang"]
            )
            if not available:
                return {"err": "dict.no_dictionary", "msg": "no dictionary"}
            source = await IOLoop.current().run_in_executor(
                None, WordwiseTool().resolve_source, params["book_id"], params["fmt"]
            )
        except ToolError as err:
            return {"err": err.code, "msg": str(err)}
        except DictError as err:
            return {"err": err.code, "msg": str(err)}
        if _running_task_for_book(params["book_id"]):
            return {"err": "task.running", "msg": "task already running"}

        task_id = secrets.token_hex(8)
        task = dict(params)
        task.update({
            "task_id": task_id,
            "title": source["title"],
            "authors": source["authors"],
            "language": source["language"],
            "user_id": self.current_user.id,
            "state": "running",
            "stage": "extract",
            "done": 0,
            "total": 0,
            "message": "",
            "download_token": secrets.token_urlsafe(16),
            "created_at": int(time.time()),
        })
        _write_task(task)
        logging.info(
            "%s start task=%s book=%s fmt=%s target=%s level=%s gloss=%s",
            LOG, task_id, params["book_id"], params["fmt"], params["target"],
            params["difficulty"], params["gloss_lang"],
        )
        worker = threading.Thread(
            target=WordwiseTool().run_task, args=(task_id,), name=f"wordwise-{task_id}", daemon=True
        )
        worker.start()
        return {"err": "ok", "data": {"task_id": task_id}}


class ProgressHandler(BaseHandler):
    @js
    @is_admin
    async def get(self):
        _recover_interrupted_tasks()
        task_id = self.get_argument("task_id", "")
        if not re.fullmatch(r"[0-9a-f]{16}", task_id or ""):
            return {"err": "params.invalid", "msg": "invalid task_id"}
        try:
            task = _read_task(task_id)
        except (OSError, ValueError):
            return {"err": "task.not_found", "msg": "task not found"}
        return {"err": "ok", "data": task}


class ResumeHandler(BaseHandler):
    @js
    @is_admin
    async def post(self):
        _recover_interrupted_tasks()
        task_id = str(_body(self).get("task_id") or "")
        if not re.fullmatch(r"[0-9a-f]{16}", task_id):
            return {"err": "params.invalid", "msg": "invalid task_id"}
        try:
            task = _read_task(task_id)
        except (OSError, ValueError):
            return {"err": "task.not_found", "msg": "task not found"}
        if task.get("state") not in ("paused", "failed"):
            return {"err": "params.invalid", "msg": "task is not resumable"}
        if _running_task_for_book(task["book_id"], exclude_id=task_id):
            return {"err": "task.running", "msg": "task already running"}
        _update_task(task_id, state="running", message="", error="")
        logging.info("%s resume task=%s", LOG, task_id)
        threading.Thread(
            target=WordwiseTool().run_task, args=(task_id,), name=f"wordwise-{task_id}", daemon=True
        ).start()
        return {"err": "ok", "data": {"task_id": task_id}}


class DownloadHandler(BaseHandler):
    async def get(self):
        if not self.current_user:
            self.set_status(403)
            return self.write('{"err": "user.need_login"}')
        if not self.admin_user:
            self.set_status(403)
            return self.write('{"err": "permission.not_admin"}')
        token = self.get_argument("token", "")
        name = settings.safe_name(self.get_argument("name", ""))
        if not token or not name:
            self.set_status(400)
            return self.write('{"err": "params.invalid"}')
        entry = _find_download(token, name)
        if entry is None:
            self.set_status(404)
            return self.write('{"err": "task.not_found"}')
        work_dir = os.path.abspath(WordwiseTool().api.storage.get_work_dir(entry["task_id"]))
        path = os.path.abspath(os.path.join(work_dir, entry["path"]))
        if not path.startswith(work_dir + os.sep) or not os.path.isfile(path):
            self.set_status(404)
            return self.write('{"err": "task.not_found"}')
        if name.lower().endswith(".zip"):
            content_type = "application/zip"
        elif name.lower().endswith(".epub"):
            content_type = "application/epub+zip"
        else:
            content_type = "application/octet-stream"
        self.set_header("Content-Type", content_type)
        self.set_header(
            "Content-Disposition",
            "attachment; filename*=UTF-8''" + quote(name),
        )
        logging.info("%s download task=%s name=%s", LOG, entry["task_id"], name)
        with open(path, "rb") as stream:
            while True:
                chunk = stream.read(1024 * 256)
                if not chunk:
                    break
                self.write(chunk)


def _running_task_for_book(book_id: int, exclude_id: str = None):
    for entry in os.listdir(_tasks_dir()):
        if not entry.endswith(".json"):
            continue
        task_id = entry[:-5]
        if exclude_id and task_id == exclude_id:
            continue
        try:
            task = _read_task(task_id)
        except (OSError, ValueError):
            continue
        if task.get("book_id") == book_id and task.get("state") in ("running", "paused"):
            return task
    return None


def _find_download(token: str, name: str):
    for entry in os.listdir(_tasks_dir()):
        if not entry.endswith(".json"):
            continue
        try:
            task = _read_task(entry[:-5])
        except (OSError, ValueError):
            continue
        result = task.get("result") or {}
        if task.get("download_token") != token or not result.get("files"):
            continue
        for item in result["files"]:
            if item.get("name") == name:
                return {"path": item["path"], "task_id": task["task_id"]}
    return None
