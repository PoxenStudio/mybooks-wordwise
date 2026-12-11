import os
import sqlite3
import threading


class LemmaIndex:
    def __init__(self, path: str = None):
        self.path = path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "data", "lemma_index.db"
        )
        self._local = threading.local()
        self._meta = None
        self._forms = None

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            if not os.path.isfile(self.path):
                raise FileNotFoundError(self.path)
            conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
            self._local.conn = conn
        return conn

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
        self._forms = None

    def meta(self, key: str, default=None):
        if self._meta is None:
            self._meta = dict(self._conn().execute("SELECT key, value FROM meta"))
        return self._meta.get(key, default)

    @property
    def max_phrase_words(self) -> int:
        try:
            return max(1, int(self.meta("max_phrase_words", "1")))
        except (TypeError, ValueError):
            return 1

    def _load_forms(self) -> dict:
        rows = self._conn().execute(
            """
            SELECT f.form, f.lemma, l.difficulty, l.pos
            FROM forms f JOIN lemmas l ON l.lemma = f.lemma
            ORDER BY f.form, CASE WHEN f.lemma = f.form THEN 0 ELSE 1 END, f.lemma
            """
        )
        forms = {}
        for form, lemma, difficulty, pos in rows:
            forms.setdefault(form, (lemma, difficulty, pos or ""))
        return forms

    def lookup(self, form: str) -> list:
        rows = self._conn().execute(
            """
            SELECT f.lemma, l.difficulty, l.pos
            FROM forms f JOIN lemmas l ON l.lemma = f.lemma
            WHERE f.form = ?
            ORDER BY CASE WHEN f.lemma = ? THEN 0 ELSE 1 END, f.lemma
            """,
            (form, form),
        )
        return [(lemma, difficulty, pos or "") for lemma, difficulty, pos in rows]

    def resolve(self, form: str):
        if self._forms is None:
            self._forms = self._load_forms()
        return self._forms.get(form)
