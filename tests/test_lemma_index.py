import os
import sqlite3
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.lemma_index import LemmaIndex


class LemmaIndexTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = LemmaIndex(os.path.join(ROOT, "backend", "data", "lemma_index.db"))

    @classmethod
    def tearDownClass(cls):
        cls.index.close()

    def test_lemma_scale(self):
        conn = self.index._conn()
        count = conn.execute("SELECT count(*) FROM lemmas").fetchone()[0]
        self.assertEqual(count, 40361)
        levels = conn.execute("SELECT min(difficulty), max(difficulty) FROM lemmas").fetchone()
        self.assertEqual(levels, (1, 5))
        self.assertGreaterEqual(self.index.max_phrase_words, 5)

    def test_inflected_form_resolves_to_lemma(self):
        resolved = self.index.resolve("appellations")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved[0], "appellation")
        self.assertEqual(resolved[1], 3)

    def test_prefers_lemma_equal_to_form(self):
        resolved = self.index.resolve("forswearing")
        self.assertEqual(resolved[0], "forswearing")

    def test_unknown_form_returns_none(self):
        self.assertIsNone(self.index.resolve("zzzznotaword"))

    def test_multi_word_form(self):
        conn = sqlite3.connect(self.index.path)
        try:
            row = conn.execute(
                "SELECT form FROM forms WHERE form LIKE '% %' AND form NOT LIKE '%/%'"
                " AND form NOT LIKE '%(%' GROUP BY form ORDER BY length(form) LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        self.assertIsNotNone(self.index.resolve(row[0]))

    def test_resolve_loads_forms_once(self):
        class CountingIndex(LemmaIndex):
            def __init__(self, path):
                super().__init__(path)
                self.lookups = 0

            def lookup(self, form):
                self.lookups += 1
                return super().lookup(form)

        index = CountingIndex(self.index.path)
        try:
            self.assertIsNone(index._forms)
            self.assertIsNotNone(index.resolve("appellations"))
            forms = index._forms
            self.assertIsNotNone(forms)
            self.assertIsNotNone(index.resolve("appellations"))
            self.assertIsNone(index.resolve("zzzznotaword"))
            self.assertIs(index._forms, forms)
            self.assertEqual(index.lookups, 0)
        finally:
            index.close()


if __name__ == "__main__":
    unittest.main()
