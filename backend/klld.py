import base64
import datetime
import os
import shutil
import sqlite3
import tempfile
import threading

from . import settings
from .gloss import Glossary

_LOCK = threading.Lock()
_MISS_LOCK = threading.Lock()

KLLD_SCHEMA = """
CREATE TABLE pos_types (id integer NOT NULL DEFAULT 0, label varchar(100), PRIMARY KEY (id));
CREATE TABLE sources (id integer NOT NULL DEFAULT 0, label varchar(200), PRIMARY KEY (id));
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE lemmas (id INTEGER PRIMARY KEY, lemma TEXT);
CREATE TABLE senses (
    id INTEGER PRIMARY KEY,
    display_lemma_id INTEGER,
    term_id INTEGER,
    term_lemma_id INTEGER,
    pos_type INTEGER,
    source_id INTEGER,
    sense_number REAL,
    synset_id INTEGER,
    corpus_count INTEGER,
    full_def TEXT,
    short_def TEXT,
    example_sentence TEXT);
"""

SOURCE_LABELS = {0: "", 1: "Merriam-Webster", 2: "", 3: "", 4: "", 5: ""}


def _b64(text: str) -> str:
    return base64.b64encode((text or "").encode("utf-8")).decode("ascii")


def _unb64(text: str) -> str:
    try:
        return base64.b64decode(text or "").decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return ""


def _metadata(gloss_lang: str) -> list:
    return [
        ("maxTermLength", "3"),
        ("termTerminatorList", ', ; . " \' ! ?'),
        ("definitionLanguage", gloss_lang),
        ("id", f"cn-kll.en.{gloss_lang}"),
        ("lemmaLanguage", "en"),
        ("version", datetime.date.today().isoformat()),
        ("revision", "52"),
        ("tokenSeparator", ""),
        ("encoding", "1"),
    ]


def _create_schema(conn: sqlite3.Connection, gloss_lang: str, source_label: str) -> None:
    conn.executescript(KLLD_SCHEMA)
    conn.executemany("INSERT INTO pos_types VALUES (?, ?)", settings.POS_TYPES)
    labels = dict(SOURCE_LABELS)
    labels[3] = source_label or ""
    conn.executemany("INSERT INTO sources VALUES (?, ?)", list(labels.items()))
    conn.executemany("INSERT INTO metadata VALUES (?, ?)", _metadata(gloss_lang))


def _atomic_update(path: str, gloss_lang: str, source_label: str, action):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".klld-", suffix=".db", dir=directory)
    os.close(fd)
    try:
        if os.path.isfile(path):
            shutil.copyfile(path, tmp_path)
            conn = sqlite3.connect(tmp_path)
        else:
            os.unlink(tmp_path)
            conn = sqlite3.connect(tmp_path)
            _create_schema(conn, gloss_lang, source_label)
            conn.commit()
        try:
            result = action(conn)
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp_path, path)
        tmp_path = None
        return result
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


class KlldStore:
    def __init__(self, path: str, gloss_lang: str, source_label: str = ""):
        self.path = path
        self.gloss_lang = gloss_lang
        self.source_label = source_label or "mydict"

    def count(self) -> int:
        if not os.path.isfile(self.path):
            return 0
        conn = sqlite3.connect(self.path)
        try:
            return int(conn.execute("SELECT count(*) FROM lemmas").fetchone()[0])
        finally:
            conn.close()

    def ensure(self) -> None:
        if os.path.isfile(self.path):
            return
        with _LOCK:
            _atomic_update(self.path, self.gloss_lang, self.source_label, lambda conn: None)

    def existing(self, lemmas: list) -> dict:
        if not os.path.isfile(self.path) or not lemmas:
            return {}
        result = {}
        conn = sqlite3.connect(self.path)
        try:
            values = list(dict.fromkeys(lemmas))
            for start in range(0, len(values), 500):
                chunk = values[start:start + 500]
                marks = ",".join("?" for _ in chunk)
                for lemma, sense_id in conn.execute(
                    f"SELECT lemmas.lemma, senses.id FROM lemmas"
                    f" JOIN senses ON senses.term_lemma_id = lemmas.id"
                    f" WHERE lemmas.lemma IN ({marks})",
                    chunk,
                ):
                    result.setdefault(lemma, sense_id)
        finally:
            conn.close()
        return result

    def load(self, lemmas: list) -> dict:
        if not os.path.isfile(self.path) or not lemmas:
            return {}
        result = {}
        conn = sqlite3.connect(self.path)
        try:
            values = list(dict.fromkeys(lemmas))
            for start in range(0, len(values), 500):
                chunk = values[start:start + 500]
                marks = ",".join("?" for _ in chunk)
                for lemma, sense_id, short_def, full_def, pos_type in conn.execute(
                    f"SELECT lemmas.lemma, senses.id, senses.short_def,"
                    f" senses.full_def, senses.pos_type FROM lemmas"
                    f" JOIN senses ON senses.term_lemma_id = lemmas.id"
                    f" WHERE lemmas.lemma IN ({marks})",
                    chunk,
                ):
                    if lemma in result:
                        continue
                    result[lemma] = Glossary(
                        phonetic="",
                        short_def=_unb64(short_def),
                        full_def=_unb64(full_def),
                        pos_type=pos_type or 7,
                        number=sense_id,
                    )
        finally:
            conn.close()
        return result

    def append(self, entries: dict) -> dict:
        if not entries:
            return {}
        with _LOCK:
            def action(conn):
                max_id = conn.execute("SELECT coalesce(max(id), 0) FROM lemmas").fetchone()[0]
                max_sense = conn.execute("SELECT coalesce(max(id), 0) FROM senses").fetchone()[0]
                conn.execute(
                    "UPDATE sources SET label = ? WHERE id = 3", (self.source_label,)
                )
                conn.execute(
                    "UPDATE metadata SET value = ? WHERE key = 'version'",
                    (datetime.date.today().isoformat(),),
                )
                result = {}
                for lemma, gloss in entries.items():
                    max_id += 1
                    max_sense += 1
                    conn.execute("INSERT INTO lemmas (id, lemma) VALUES (?, ?)", (max_id, lemma))
                    conn.execute(
                        "INSERT INTO senses (id, display_lemma_id, term_id, term_lemma_id,"
                        " pos_type, source_id, sense_number, synset_id, corpus_count,"
                        " full_def, short_def, example_sentence)"
                        " VALUES (?, ?, ?, ?, ?, 3, 1.0, NULL, 0, ?, ?, NULL)",
                        (
                            max_sense,
                            max_id,
                            max_id,
                            max_id,
                            gloss.pos_type,
                            _b64(gloss.full_def),
                            _b64(gloss.short_def),
                        ),
                    )
                    result[lemma] = max_sense
                return result

            return _atomic_update(self.path, self.gloss_lang, self.source_label, action)


class MissStore:
    def __init__(self, path: str):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS misses ("
            "lemma TEXT, gloss_lang TEXT, queried_on TEXT,"
            " PRIMARY KEY (lemma, gloss_lang))"
        )
        return conn

    def load(self, gloss_lang: str, lemmas: list) -> set:
        if not lemmas:
            return set()
        with _MISS_LOCK:
            conn = self._connect()
            try:
                found = set()
                values = list(dict.fromkeys(lemmas))
                for start in range(0, len(values), 500):
                    chunk = values[start:start + 500]
                    marks = ",".join("?" for _ in chunk)
                    for (lemma,) in conn.execute(
                        f"SELECT lemma FROM misses WHERE gloss_lang = ?"
                        f" AND lemma IN ({marks})",
                        [gloss_lang] + chunk,
                    ):
                        found.add(lemma)
                return found
            finally:
                conn.close()

    def add(self, gloss_lang: str, lemmas: list) -> None:
        if not lemmas:
            return
        today = datetime.date.today().isoformat()
        with _MISS_LOCK:
            conn = self._connect()
            try:
                conn.executemany(
                    "INSERT OR IGNORE INTO misses (lemma, gloss_lang, queried_on)"
                    " VALUES (?, ?, ?)",
                    [(lemma, gloss_lang, today) for lemma in lemmas],
                )
                conn.commit()
            finally:
                conn.close()
