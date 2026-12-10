import sqlite3

METADATA_ROWS = [
    ("acr", ""),
    ("targetLanguages", "en"),
    ("sidecarRevision", "9"),
    ("bookRevision", ""),
    ("sourceLanguage", "en"),
    ("enDictionaryVersion", "2016-09-14"),
    ("enDictionaryRevision", "57"),
    ("enDictionaryId", "kll.en.en"),
    ("sidecarFormat", "1.0"),
]

SCHEMA = """
CREATE TABLE metadata (key TEXT, value TEXT);
CREATE TABLE glosses (
    start INTEGER PRIMARY KEY,
    end INTEGER,
    difficulty INTEGER,
    sense_id INTEGER,
    low_confidence BOOLEAN);
"""


def create_lang_layer(asin: str, acr: str, revision: str) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    rows = [(key, acr if key == "acr" else revision if key == "bookRevision" else value)
            for key, value in METADATA_ROWS]
    conn.executemany("INSERT INTO metadata VALUES (?, ?)", rows)
    return conn


def insert_gloss(conn: sqlite3.Connection, start: int, end, difficulty: int, sense_id: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO glosses (start, end, difficulty, sense_id, low_confidence)"
        " VALUES (?, ?, ?, ?, 0)",
        (start, end, difficulty, sense_id),
    )


def save_lang_layer(conn: sqlite3.Connection, path: str) -> None:
    conn.commit()
    destination = sqlite3.connect(path)
    try:
        with destination:
            conn.backup(destination)
    finally:
        destination.close()
        conn.close()


def sidecar_filename(asin: str) -> str:
    return f"LanguageLayer.en.{asin}.kll"
