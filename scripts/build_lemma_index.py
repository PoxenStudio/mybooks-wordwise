"""生成随包分发的词形索引 backend/data/lemma_index.db。

数据来源：
  --json  Proficiency 的 en/kindle_enabled_lemmas.json（词目、难度、词性）
  --db    Proficiency 发布包内的 kindle_en_en_v1.db（词形表）

用法：
  python3 scripts/build_lemma_index.py \\
      --json /path/kindle_enabled_lemmas.json \\
      --db /path/kindle_en_en_v1.db \\
      --out backend/data/lemma_index.db
"""
import argparse
import json
import os
import sqlite3
import sys
import tempfile


def load_lemmas(json_path: str) -> dict:
    with open(json_path, "r", encoding="utf-8") as stream:
        raw = json.load(stream)
    lemmas = {}
    for lemma, value in raw.items():
        key = lemma.lower().replace("\u2019", "'")
        if key in lemmas:
            continue
        try:
            difficulty = int(value[0])
            pos = str(value[2]) if len(value) > 2 else ""
        except (IndexError, TypeError, ValueError):
            continue
        lemmas[key] = (pos, difficulty)
    return lemmas


def load_forms(db_path: str, lemmas: dict) -> dict:
    conn = sqlite3.connect(db_path)
    try:
        group_lemmas = {}
        for lemma, group_id in conn.execute(
            "SELECT lower(lemma), form_group_id FROM senses"
            " WHERE enabled = 1 AND form_group_id IS NOT NULL"
        ):
            if lemma in lemmas and group_id:
                group_lemmas.setdefault(group_id, set()).add(lemma)
        forms = {lemma: set() for lemma in lemmas}
        for form, group_id in conn.execute("SELECT form, form_group_id FROM forms"):
            if not form:
                continue
            lowered = form.lower().replace("\u2019", "'")
            for lemma in group_lemmas.get(group_id, ()):
                forms[lemma].add(lowered)
    finally:
        conn.close()
    return {lemma: values for lemma, values in forms.items() if values}


def write_index(out_path: str, lemmas: dict, forms: dict) -> tuple:
    directory = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".lemma_index-", suffix=".db", dir=directory)
    os.close(fd)
    os.unlink(tmp_path)
    conn = sqlite3.connect(tmp_path)
    try:
        conn.executescript(
            """
            CREATE TABLE lemmas (
                lemma TEXT PRIMARY KEY,
                pos TEXT,
                difficulty INTEGER
            );
            CREATE TABLE forms (
                form TEXT,
                lemma TEXT,
                PRIMARY KEY (form, lemma)
            );
            CREATE TABLE meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        conn.executemany(
            "INSERT INTO lemmas (lemma, pos, difficulty) VALUES (?, ?, ?)",
            [(lemma, pos, difficulty) for lemma, (pos, difficulty) in lemmas.items()],
        )
        rows = []
        max_words = 1
        for lemma, values in forms.items():
            values.add(lemma)
            for form in values:
                rows.append((form, lemma))
                max_words = max(max_words, len(form.split()))
        conn.executemany("INSERT OR IGNORE INTO forms (form, lemma) VALUES (?, ?)", rows)
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                ("lemma_count", str(len(lemmas))),
                ("form_rows", str(len(rows))),
                ("max_phrase_words", str(max_words)),
                ("source", "Proficiency v1.2.1"),
            ],
        )
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp_path, out_path)
    return len(lemmas), len(rows), max_words


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", required=True, help="kindle_enabled_lemmas.json")
    parser.add_argument("--db", required=True, help="kindle_en_en_v1.db")
    parser.add_argument("--out", default="backend/data/lemma_index.db")
    args = parser.parse_args()

    lemmas = load_lemmas(args.json)
    forms = load_forms(args.db, lemmas)
    lemma_count, form_rows, max_words = write_index(args.out, lemmas, forms)
    print(f"lemmas={lemma_count} form_rows={form_rows} max_phrase_words={max_words}")
    print(f"written: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
